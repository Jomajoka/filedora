"""The agent loop: let a model use the file tools to answer one question.

Everything the model sends is untrusted. Each reply must hold exactly one call to a known tool
with valid arguments; anything else is invalid output, answered with a short error and one of a
small number of repair attempts. Tools run through the file policy, and their results go back
to the model as tool messages. The run ends on a valid ``finish`` or at a limit.

The final hits are built from the engine's own records of what the searches returned, for the
IDs the model chose. Paths, dates and snippets never come from model text.

Tool results sent to the model show each path relative to its approved folder (for example
``Notes/Recipes/dal.md``), so the model never sees where the folder is, or the user's name in
it. Results returned to the user keep the full path.

This module never imports a particular model server's types; it only uses ``ModelClient``.
"""

import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, get_args

from filedora.clock import Clock
from filedora.engine.limits import AGENT_LIMITS, TOOL_LIMITS, AgentLimits
from filedora.engine.prompts import system_prompt
from filedora.models.base import (
    Message,
    ModelClient,
    ModelError,
    ModelReply,
    ModelTimeout,
    ToolCall,
)
from filedora.policy.access import SAFETY_SKIPS, FilePolicy
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.read import read_file
from filedora.tools.schemas import (
    TOOL_ARGS,
    TOOL_SPECS,
    FinishArgs,
    ReadFileArgs,
    SearchFilesArgs,
    SearchTextArgs,
    parse_args,
)
from filedora.tools.search import search_files, search_text
from filedora.types import (
    AgentResult,
    AgentStats,
    AgentStatus,
    AgentWarning,
    FileRecord,
    ReadResponse,
    SearchHit,
    SearchResponse,
    ToolError,
    ToolName,
    TraceEvent,
    TraceStatus,
)

_WARNING_ORDER: tuple[AgentWarning, ...] = get_args(AgentWarning)


def run_agent(
    question: str,
    *,
    model: ModelClient,
    policy: FilePolicy,
    clock: Clock,
    limits: AgentLimits = AGENT_LIMITS,
    tool_limits: ToolLimits = TOOL_LIMITS,
    monotonic: Callable[[], float] = time.monotonic,
    on_trace: Callable[[TraceEvent], None] | None = None,
) -> AgentResult:
    """Answer ``question`` from the files ``policy`` allows.

    ``monotonic`` times the run and its limits; give ``policy`` the same clock. ``on_trace``
    receives one content-free event per model request.
    """
    run = _Run(question, model, policy, clock, limits, tool_limits, monotonic, on_trace)
    with run.ctx:  # Stops the PDF worker when the run ends, however it ends.
        return run.run()


class _Run:
    def __init__(
        self,
        question: str,
        model: ModelClient,
        policy: FilePolicy,
        clock: Clock,
        limits: AgentLimits,
        tool_limits: ToolLimits,
        monotonic: Callable[[], float],
        on_trace: Callable[[TraceEvent], None] | None,
    ) -> None:
        self.model = model
        self.limits = limits
        self.monotonic = monotonic
        self.on_trace = on_trace
        self.roots = policy.roots
        self.started = monotonic()
        self.deadline = self.started + limits.run_timeout_seconds
        self.ctx = ToolContext(
            policy=policy,
            clock=clock,
            limits=tool_limits,
            deadline=self.deadline,
            monotonic=monotonic,
        )
        self.messages: list[Message] = [
            Message(role="system", content=system_prompt(clock.now(), max_turns=limits.max_turns)),
            Message(role="user", content=question),
        ]
        self.hits: dict[str, SearchHit] = {}
        """The latest search hit for every file ID shown to the model."""
        self.skipped: dict[str, int] = {}
        self.warnings: set[AgentWarning] = {"folders_unavailable"} if policy.unavailable else set()
        self.calls_made: set[str] = set()
        self.turns = 0
        self.tool_calls = 0
        self.invalid_outputs = 0
        self.repairs_used = 0

    def run(self) -> AgentResult:
        while self.turns < self.limits.max_turns:
            remaining = self.deadline - self.monotonic()
            if remaining <= 0:
                return self._result("timeout")
            self.turns += 1
            step_started = self.monotonic()
            try:
                reply = self.model.chat(
                    self.messages,
                    TOOL_SPECS,
                    timeout=min(self.limits.request_timeout_seconds, remaining),
                )
            except ModelTimeout:
                self._trace(step_started, None, 0, "timeout")
                return self._result("timeout")
            except ModelError:
                self._trace(step_started, None, 0, "model_error")
                return self._result("model_error")
            finished = self._step(reply, step_started)
            if finished is not None:
                return finished
        return self._result("step_limit")

    def _step(self, reply: ModelReply, step_started: float) -> AgentResult | None:
        """Handle one reply. Returns the result if the run is over."""
        self.messages.append(
            Message(role="assistant", content=reply.content, tool_calls=reply.tool_calls)
        )
        if len(reply.tool_calls) != 1:
            problem = "Your reply had no tool call."
            if reply.tool_calls:
                problem = "Your reply had more than one tool call."
            error = ToolError(
                code="invalid_reply", message=f"{problem} Call exactly one tool, or finish."
            )
            return self._invalid(step_started, None, 0, error, None)

        call = reply.tool_calls[0]
        name = _known_tool(call.name)
        raw = decode_arguments(call.arguments)
        count = len(raw) if isinstance(raw, dict) else 0
        if name is None:
            error = ToolError(
                code="unknown_tool",
                message=f"There is no such tool. Use one of: {', '.join(TOOL_ARGS)}.",
            )
            return self._invalid(step_started, None, 0, error, call)
        args = parse_args(TOOL_ARGS[name], raw)
        if isinstance(args, ToolError):
            return self._invalid(step_started, name, count, args, call)

        if isinstance(args, FinishArgs):
            unseen = [file_id for file_id in args.file_ids if file_id not in self.hits]
            if unseen:
                error = ToolError(
                    code="unknown_file_id",
                    message=(
                        f"No search in this run returned {', '.join(unseen)}. "
                        "Finish with IDs from your search results."
                    ),
                )
                return self._invalid(step_started, name, count, error, call)
            self.tool_calls += 1
            self._trace(step_started, name, count, "ok")
            hits = tuple(self.hits[file_id] for file_id in args.file_ids)
            return self._result("ok" if hits else "no_matches", hits=hits, note=args.note)

        key = json.dumps([name, args.model_dump(mode="json")], sort_keys=True)
        if key in self.calls_made:
            self._answer(
                call,
                ToolError(
                    code="repeated_call",
                    message=(
                        "You already made this exact call, and its result is above. "
                        "Change the arguments, or finish."
                    ),
                ),
            )
            self._trace(step_started, name, count, "repeated_call")
            return None
        self.calls_made.add(key)
        self.tool_calls += 1
        result = self._run_tool(args)
        self._answer(call, result)
        self._trace(
            step_started, name, count, "tool_error" if isinstance(result, ToolError) else "ok"
        )
        return None

    def _run_tool(self, args: object) -> SearchResponse | ReadResponse | ToolError:
        if isinstance(args, ReadFileArgs):
            return read_file(self.ctx, args)
        if isinstance(args, SearchTextArgs):
            response = search_text(self.ctx, args)
        elif isinstance(args, SearchFilesArgs):
            response = search_files(self.ctx, args)
        else:
            raise TypeError(f"no tool for {type(args).__name__}")
        for hit in response.hits:
            self.hits[hit.file.file_id] = hit
        if response.truncated:
            self.warnings.add("search_truncated")
        for reason, count in response.skipped_counts.items():
            # Every search rescans the folders, so keep the largest count, not the sum.
            self.skipped[reason] = max(count, self.skipped.get(reason, 0))
            if reason not in SAFETY_SKIPS:
                self.warnings.add("files_missed")
        return response

    def _invalid(
        self,
        step_started: float,
        tool: ToolName | None,
        count: int,
        error: ToolError,
        call: ToolCall | None,
    ) -> AgentResult | None:
        self.invalid_outputs += 1
        if call is None:
            self.messages.append(Message(role="user", content=error_json(error)))
        else:
            self._answer(call, error)
        self._trace(step_started, tool, count, "invalid_output")
        if self.repairs_used >= self.limits.max_repairs:
            return self._result("invalid_model_output")
        self.repairs_used += 1
        return None

    def _answer(self, call: ToolCall, result: SearchResponse | ReadResponse | ToolError) -> None:
        if isinstance(result, ToolError):
            content = error_json(result)
        else:
            content = self._for_model(result).model_dump_json()
        self.messages.append(Message(role="tool", tool_name=call.name, content=content))

    def _for_model(self, result: SearchResponse | ReadResponse) -> SearchResponse | ReadResponse:
        """The result with each path made relative to its approved folder."""
        if isinstance(result, ReadResponse):
            return result.model_copy(update={"file": self._relative(result.file)})
        hits = tuple(
            hit.model_copy(update={"file": self._relative(hit.file)}) for hit in result.hits
        )
        return result.model_copy(update={"hits": hits})

    def _relative(self, record: FileRecord) -> FileRecord:
        return record.model_copy(update={"path": model_path(record.path, self.roots)})

    def _trace(
        self, step_started: float, tool: ToolName | None, count: int, status: TraceStatus
    ) -> None:
        if self.on_trace is None:
            return
        elapsed = max(0.0, self.monotonic() - step_started)
        self.on_trace(
            TraceEvent(
                step=self.turns,
                tool=tool,
                argument_count=count,
                status=status,
                duration_ms=elapsed * 1000,
            )
        )

    def _result(
        self,
        status: AgentStatus,
        *,
        hits: tuple[SearchHit, ...] = (),
        note: str | None = None,
    ) -> AgentResult:
        return AgentResult(
            status=status,
            hits=hits,
            note=note,
            warnings=tuple(w for w in _WARNING_ORDER if w in self.warnings),
            skipped_counts=dict(sorted(self.skipped.items())),
            stats=AgentStats(
                turns=self.turns,
                tool_calls=self.tool_calls,
                invalid_outputs=self.invalid_outputs,
                repairs_used=self.repairs_used,
                duration_seconds=max(0.0, self.monotonic() - self.started),
            ),
        )


def model_path(path: str, roots: Sequence[Path]) -> str:
    """``path`` as the model sees it: the approved folder's name, then the path inside it.

    Only path arithmetic, no file access. A path outside every folder (which the policy never
    returns) shows only its file name.
    """
    full = Path(path)
    for root in roots:
        if full.is_relative_to(root):
            return PurePosixPath(root.name, *full.relative_to(root).parts).as_posix()
    return full.name


def _known_tool(name: str) -> ToolName | None:
    for known in TOOL_ARGS:
        if known == name:
            return known
    return None


def decode_arguments(arguments: Any) -> Any:
    """Arguments sent as JSON text are decoded; anything else is checked as it is."""
    if not isinstance(arguments, str):
        return arguments
    try:
        return json.loads(arguments)
    except (ValueError, RecursionError):
        return arguments


def error_json(error: ToolError) -> str:
    return json.dumps({"error": error.model_dump()})
