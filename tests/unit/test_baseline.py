"""The keyword-search baseline, on generated dummy folders with a fixed clock."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from filedora.clock import FixedClock
from filedora.engine.limits import TOOL_LIMITS
from filedora.policy.access import FilePolicy
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.types import SearchResponse
from tests.fixtures import make_tree, set_modified

IST = timezone(timedelta(hours=5, minutes=30))


def at(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=IST)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "internship.md": "Interview with the design team",
            "design-review.txt": "Internship design review notes",
            "trip.md": "Packing list",
            "photos/internship-day.jpg": "not a photo",
            "big.md": "internship " * 50,
        },
    )
    set_modified(root / "internship.md", at("2026-10-15"))
    set_modified(root / "design-review.txt", at("2026-11-01"))
    set_modified(root / "trip.md", at("2026-11-20"))
    set_modified(root / "photos" / "internship-day.jpg", at("2026-11-25"))
    set_modified(root / "big.md", at("2026-01-01"))
    return root.resolve()


def search(folder: Path, words: list[str], limits: ToolLimits = TOOL_LIMITS) -> SearchResponse:
    ctx = ToolContext(
        policy=FilePolicy([str(folder)]), clock=FixedClock(at("2026-11-29")), limits=limits
    )
    return keyword_search(ctx, words)


def names(response: SearchResponse) -> list[str]:
    return [hit.file.name for hit in response.hits]


def test_ranks_by_distinct_words_then_newest(notes: Path) -> None:
    response = search(notes, ["internship", "design"])
    # design-review.txt and internship.md match both words; newer first. Then one-word matches,
    # newest first: the photo (by name) and big.md (many repeats still count once).
    assert names(response) == [
        "design-review.txt",
        "internship.md",
        "internship-day.jpg",
        "big.md",
    ]


def test_matched_on_says_name_and_or_text(notes: Path) -> None:
    hits = {hit.file.name: hit for hit in search(notes, ["internship", "design"]).hits}
    assert hits["internship.md"].matched_on == ("name", "text")
    assert hits["internship-day.jpg"].matched_on == ("name",)
    assert hits["big.md"].matched_on == ("text",)


def test_non_text_files_match_by_name_only(notes: Path) -> None:
    assert names(search(notes, ["photo"])) == []
    assert names(search(notes, ["day"])) == ["internship-day.jpg"]


def test_snippets_show_lines_with_matched_words(notes: Path) -> None:
    hits = {hit.file.name: hit for hit in search(notes, ["design", "zebra"]).hits}
    assert [(s.line_number, s.text) for s in hits["internship.md"].snippets] == [
        (1, "Interview with the design team")
    ]
    assert hits["design-review.txt"].snippets[0].text == "Internship design review notes"


def test_name_only_match_has_no_snippets(notes: Path) -> None:
    (hit,) = search(notes, ["day"]).hits
    assert hit.snippets == ()


def test_no_match_is_an_empty_response(notes: Path) -> None:
    response = search(notes, ["zebra"])
    assert response.hits == ()
    assert response.truncated is False


def test_results_over_the_limit_are_truncated(notes: Path) -> None:
    response = search(notes, ["internship"], replace(TOOL_LIMITS, max_results=2))
    assert len(response.hits) == 2
    assert response.truncated is True


def test_large_and_unreadable_files_are_counted(notes: Path) -> None:
    (notes / "internship-latin1.txt").write_bytes("internship café".encode("latin-1"))
    response = search(notes, ["internship"], replace(TOOL_LIMITS, max_file_bytes=200))
    assert "big.md" not in names(response)
    assert "internship-latin1.txt" in names(response)  # still matches by name
    assert response.skipped_counts == {"not_text": 1, "too_large": 1}


def test_deadline_marks_the_search_truncated(notes: Path) -> None:
    ctx = ToolContext(
        policy=FilePolicy([str(notes)]), clock=FixedClock(at("2026-11-29")), limits=TOOL_LIMITS
    )
    ctx.deadline = ctx.monotonic() - 1
    assert keyword_search(ctx, ["internship"]).truncated is True


def test_matching_is_case_insensitive_whole_word(notes: Path) -> None:
    # Both are named "internship": a name match outranks a single mention in the text.
    assert names(search(notes, ["INTERNSHIP"]))[:2] == ["internship-day.jpg", "internship.md"]
    assert search(notes, ["INTERN"]).hits == ()  # part of a word is not a match


@pytest.fixture
def mixed(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Mixed",
        {
            "soup.md": "Carrot soup\nThen the car wash on Friday.",
            "TaxReturn2025.txt": "Filed in April.",
            "bills.txt": "Two Invoices from the print shop.",
            "trip-photo.jpg": "not a photo",
            "trip.md": "Trip notes",
            "trip.pdf": "not read: an invalid PDF",
            "日報.txt": "今月の報告書です",
        },
    )
    for i, name in enumerate(sorted(path.name for path in root.iterdir())):
        set_modified(root / name, at("2026-11-01") + timedelta(days=i))
    return root.resolve()


def search_with(
    folder: Path, words: list[str], types: frozenset[str] = frozenset()
) -> SearchResponse:
    ctx = ToolContext(
        policy=FilePolicy([str(folder)]), clock=FixedClock(at("2026-11-29")), limits=TOOL_LIMITS
    )
    with ctx:
        return keyword_search(ctx, words, types=types)


def test_part_of_a_word_does_not_match_but_the_whole_word_does(mixed: Path) -> None:
    response = search_with(mixed, ["car"])
    assert names(response) == ["soup.md"]
    # The snippet shows the line with the word "car", not the "Carrot" line before it.
    assert [s.text for s in response.hits[0].snippets] == ["Then the car wash on Friday."]


def test_plural_matches_singular(mixed: Path) -> None:
    assert names(search_with(mixed, ["invoice"])) == ["bills.txt"]


def test_name_words_split_on_case_and_digits(mixed: Path) -> None:
    for words in (["tax", "return"], ["taxreturn2025"], ["2025"]):
        assert names(search_with(mixed, words)) == ["TaxReturn2025.txt"], words


def test_type_words_put_that_kind_of_file_first_without_dropping_others(mixed: Path) -> None:
    plain = names(search_with(mixed, ["trip"]))
    assert plain == ["trip.md", "trip.pdf", "trip-photo.jpg"]  # trip.md: in name and text
    photos = names(search_with(mixed, ["trip"], types=frozenset({"jpg"})))
    assert photos == ["trip-photo.jpg", "trip.md", "trip.pdf"]


def test_scripts_without_spaces_match_inside_words(mixed: Path) -> None:
    response = search_with(mixed, ["報告"])
    assert names(response) == ["日報.txt"]
    assert [s.text for s in response.hits[0].snippets] == ["今月の報告書です"]


def ranked(tmp_path: Path, files: dict[str, str], words: list[str]) -> list[str]:
    root = make_tree(tmp_path / "allowed" / "Ranked", files)
    for i, name in enumerate(sorted(files)):
        set_modified(root / name, at("2026-11-01") + timedelta(days=i))
    return names(search_with(root.resolve(), words))


def test_a_rare_word_outranks_a_common_one(tmp_path: Path) -> None:
    files = {f"note-{i}.md": f"Some file number {i}" for i in range(8)}
    files["garden.md"] = "Plant basil soon"
    files["zz-readme.md"] = "this file"  # Shorter and newer: only rarity can put basil first.
    order = ranked(tmp_path, files, ["file", "basil"])
    assert order[0] == "garden.md"  # "basil" is in one file, "file" in nine


def test_a_short_text_outranks_a_long_one_with_the_same_match(tmp_path: Path) -> None:
    files = {  # The long file is newer: only the length rule puts the short one first.
        "a-short.md": "basil pesto",
        "b-long.md": "pesto basil " + "filler words here " * 40,
        "c-other.md": "nothing to see",
    }
    assert ranked(tmp_path, files, ["basil"])[:2] == ["a-short.md", "b-long.md"]


def test_repeats_count_but_less_and_less(tmp_path: Path) -> None:
    files = {  # Same length; the one-mention file is newer.
        "a-thrice.md": "basil basil basil in this short one",
        "b-once.md": "basil and more words in this note",
        "c-other.md": "nothing to see here",
    }
    assert ranked(tmp_path, files, ["basil"])[:2] == ["a-thrice.md", "b-once.md"]
    # However often a word repeats in the text, a file named with it ranks first.
    files = {"basil.md": "a note", "z-many.md": "basil " * 100, "other.md": "nothing"}
    assert ranked(tmp_path / "named", files, ["basil"])[0] == "basil.md"


def test_matching_more_of_the_words_ranks_higher(tmp_path: Path) -> None:
    files = {
        "a-all.md": "We move the harbor launch to september",
        "b-rare.md": "september",
        **{f"c-{i}.md": f"harbor launch move notes {i}" for i in range(4)},
    }
    order = ranked(tmp_path, files, ["move", "harbor", "launch", "september"])
    assert order[0] == "a-all.md"


def test_equal_scores_go_newest_first_then_by_path(tmp_path: Path) -> None:
    files = {"a.md": "basil", "b.md": "basil", "c.md": "basil"}
    assert ranked(tmp_path, files, ["basil"]) == ["c.md", "b.md", "a.md"]
