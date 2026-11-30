"""Check that a change does not remove or newly skip any security test.

Compares two copies of ``tests/security``: BASE (the main branch) and HEAD (the pull request).
The files are parsed, never imported or run.

Fails (exit code 1) when HEAD:
- removes or renames a test, or deletes or moves a test file;
- adds or changes a ``skip``, ``skipif``, ``xfail`` or ``importorskip`` on an existing test,
  class or file, or changes a skip marker kept in a variable (such as ``windows_only``);
- changes a ``conftest.py``, which can deselect tests;
- has a file that cannot be parsed.

New tests may carry skip markers (for example a Linux-only rule): they add coverage.
Fewer ``assert`` lines or fewer parametrize cases in a test give a warning, not a failure.
With ``--approved`` (the maintainer's label), problems are listed but the check passes.
"""

import argparse
import ast
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

LABEL = "security-tests-approved"
SKIP_WORDS = frozenset({"skip", "skipif", "xfail", "importorskip"})
CHECK_CALLS = frozenset({"raises", "warns", "fail"})


@dataclass
class CaseInfo:
    skips: Counter[str] = field(default_factory=Counter)
    checks: int = 0
    cases: int = 0


@dataclass
class FileInfo:
    tests: dict[str, CaseInfo] = field(default_factory=dict)
    module_skips: Counter[str] = field(default_factory=Counter)
    aliases: dict[str, str] = field(default_factory=dict)


class GuardError(Exception):
    """A file that cannot be checked."""


def mentions_skip(node: ast.AST, aliases: set[str]) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr in SKIP_WORDS:
            return True
        if isinstance(child, ast.Name) and (child.id in SKIP_WORDS or child.id in aliases):
            return True
    return False


def call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def count_cases(decorator: ast.expr) -> int:
    if not (isinstance(decorator, ast.Call) and call_name(decorator) == "parametrize"):
        return 0
    if len(decorator.args) < 2:
        return 0
    values = decorator.args[1]
    if isinstance(values, ast.List | ast.Tuple | ast.Set):
        return len(values.elts)
    return 0


def describe_test(
    function: ast.FunctionDef | ast.AsyncFunctionDef, inherited: Counter[str], aliases: set[str]
) -> CaseInfo:
    info = CaseInfo(skips=Counter(inherited))
    for decorator in function.decorator_list:
        if mentions_skip(decorator, aliases):
            info.skips[ast.unparse(decorator)] += 1
        info.cases += count_cases(decorator)
    for node in ast.walk(function):
        if isinstance(node, ast.Assert):
            info.checks += 1
        elif isinstance(node, ast.Call):
            name = call_name(node)
            if name in SKIP_WORDS:
                info.skips[ast.unparse(node)] += 1
            elif name in CHECK_CALLS:
                info.checks += 1
    return info


def class_skips(node: ast.ClassDef, aliases: set[str]) -> Counter[str]:
    skips: Counter[str] = Counter()
    for decorator in node.decorator_list:
        if mentions_skip(decorator, aliases):
            skips[ast.unparse(decorator)] += 1
    for statement in node.body:
        if isinstance(statement, ast.Assign) and mentions_skip(statement.value, aliases):
            skips[ast.unparse(statement)] += 1
    return skips


def collect_class(
    node: ast.ClassDef, prefix: str, inherited: Counter[str], aliases: set[str], into: FileInfo
) -> None:
    if not node.name.startswith("Test"):
        return
    skips = inherited + class_skips(node, aliases)
    for statement in node.body:
        name = f"{prefix}{node.name}::"
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            if statement.name.startswith("test"):
                into.tests[name + statement.name] = describe_test(statement, skips, aliases)
        elif isinstance(statement, ast.ClassDef):
            collect_class(statement, name, skips, aliases, into)


def describe_file(path: Path) -> FileInfo:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
        raise GuardError(f"cannot be parsed ({exc.__class__.__name__})") from exc

    info = FileInfo()
    for statement in tree.body:
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id != "pytestmark"
            and mentions_skip(statement.value, set())
        ):
            info.aliases[statement.targets[0].id] = ast.unparse(statement.value)
    aliases = set(info.aliases)

    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            if statement.name.startswith("test"):
                info.tests[statement.name] = describe_test(statement, Counter(), aliases)
        elif isinstance(statement, ast.ClassDef):
            collect_class(statement, "", Counter(), aliases, info)
        elif skips_module(statement):
            info.module_skips[ast.unparse(statement)] += 1
    return info


def skips_module(statement: ast.stmt) -> bool:
    """Whether a top-level statement can skip the whole file."""
    if isinstance(statement, ast.Import | ast.ImportFrom):
        return False
    if isinstance(statement, ast.Assign):
        # `pytestmark = ...` marks every test; `x = pytest.importorskip(...)` skips the file.
        sets_pytestmark = any(
            isinstance(target, ast.Name) and target.id == "pytestmark"
            for target in statement.targets
        )
        return sets_pytestmark or any(
            isinstance(node, ast.Call) and call_name(node) == "importorskip"
            for node in ast.walk(statement.value)
        )
    # For example `pytest.skip(..., allow_module_level=True)`, possibly inside an `if`.
    return any(
        isinstance(node, ast.Call) and call_name(node) in SKIP_WORDS for node in ast.walk(statement)
    )


def python_files(folder: Path) -> dict[str, Path]:
    return {path.relative_to(folder).as_posix(): path for path in sorted(folder.rglob("*.py"))}


def compare(base: Path, head: Path) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    base_files = python_files(base)
    head_files = python_files(head)

    for name in sorted(base_files.keys() | head_files.keys()):
        if Path(name).name != "conftest.py":
            continue
        base_path = base_files.get(name)
        head_path = head_files.get(name)
        base_bytes = base_path.read_bytes() if base_path else None
        head_bytes = head_path.read_bytes() if head_path else None
        if base_bytes != head_bytes:
            problems.append(f"{name}: conftest.py added, changed or removed (it can skip tests)")

    head_info: dict[str, FileInfo] = {}
    for name, path in head_files.items():
        try:
            head_info[name] = describe_file(path)
        except GuardError as exc:
            problems.append(f"{name}: {exc}")

    for name, path in base_files.items():
        try:
            old = describe_file(path)
        except GuardError:
            continue  # main itself must parse; nothing to compare against
        new = head_info.get(name)
        if new is None:
            if name not in head_files:
                problems.extend(
                    f"{name}::{test}: removed (file deleted or moved)" for test in old.tests
                )
            continue

        added_module = new.module_skips - old.module_skips
        problems.extend(f"{name}: new file-level skip: {text}" for text in added_module)
        for alias, value in old.aliases.items():
            if alias in new.aliases and new.aliases[alias] != value:
                problems.append(f"{name}: skip marker {alias} changed to: {new.aliases[alias]}")

        for test, before in old.tests.items():
            after = new.tests.get(test)
            if after is None:
                problems.append(f"{name}::{test}: removed or renamed")
                continue
            for text in after.skips - before.skips:
                problems.append(f"{name}::{test}: new or changed skip: {text}")
            if after.checks < before.checks:
                warnings.append(f"{name}::{test}: fewer checks ({before.checks} -> {after.checks})")
            if after.cases < before.cases:
                warnings.append(
                    f"{name}::{test}: fewer parametrize cases ({before.cases} -> {after.cases})"
                )
    return problems, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", type=Path, help="tests/security from the main branch")
    parser.add_argument("head", type=Path, help="tests/security from the pull request")
    parser.add_argument(
        "--approved", action="store_true", help=f"the pull request has the {LABEL} label"
    )
    args = parser.parse_args(argv)
    for folder in (args.base, args.head):
        if not folder.is_dir():
            print(f"Not a folder: {folder}", file=sys.stderr)
            return 2

    problems, warnings = compare(args.base, args.head)
    if warnings:
        print("Warning: these security tests may check less than before. Please review them:")
        for line in warnings:
            print(f"  - {line}")
        print()
    if not problems:
        print("No security tests were removed or skipped.")
        return 0

    print("This change removes, renames or newly skips security tests:")
    for line in problems:
        print(f"  - {line}")
    print()
    if args.approved:
        print(f"The maintainer approved this with the {LABEL} label, so the check passes.")
        return 0
    print(
        "This needs the maintainer's approval. Explain each change in the pull request "
        f"description; if they agree, they will add the {LABEL} label. "
        "Contributors don't need to do anything else."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
