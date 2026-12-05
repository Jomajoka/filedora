"""Paths shown to the model are relative to the approved folder they were found in."""

from pathlib import Path

from filedora.engine.agent import model_path


def test_path_starts_with_the_approved_folders_name(tmp_path: Path) -> None:
    notes = tmp_path / "Notes"
    assert model_path(str(notes / "Recipes" / "dal.md"), [notes]) == "Notes/Recipes/dal.md"


def test_file_directly_in_the_folder(tmp_path: Path) -> None:
    notes = tmp_path / "Notes"
    assert model_path(str(notes / "todo.txt"), [notes]) == "Notes/todo.txt"


def test_the_right_folder_is_used(tmp_path: Path) -> None:
    notes, recipes = tmp_path / "Notes", tmp_path / "Recipes"
    assert model_path(str(recipes / "dal.md"), [notes, recipes]) == "Recipes/dal.md"


def test_prefix_siblings_are_not_confused(tmp_path: Path) -> None:
    notes, private = tmp_path / "Notes", tmp_path / "Notes-private"
    assert model_path(str(private / "a.md"), [notes, private]) == "Notes-private/a.md"


def test_a_path_outside_every_folder_shows_only_the_file_name(tmp_path: Path) -> None:
    notes = tmp_path / "Notes"
    shown = model_path(str(tmp_path / "elsewhere" / "secret.txt"), [notes])
    assert shown == "secret.txt"
    assert str(tmp_path) not in shown
