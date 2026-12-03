"""Create invented files for trying FileDora in a new or empty folder."""

import argparse
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path


def create_demo(root: Path, today: date) -> int:
    """Create the demo folder and return the number of files written."""
    first = today.replace(day=1)
    yesterday = today - timedelta(days=1)
    last_month = first - timedelta(days=1)
    last_year = date(today.year - 1, 12, 31)
    files = [
        ("Notes/internship.md", last_month, "# Lantern workshop\nPlan a paper lantern internship."),
        ("Notes/meeting.txt", yesterday, "Workshop notes\nTest the folded paper hinges."),
        ("Notes/sketch.md", today, "# Sketch\nTry a six-sided paper shade."),
        ("Notes/.private-draft.md", today, "Hidden draft\nUnfinished lantern sketches."),
        ("Recipes/dal.md", first, "# Yellow dal\nSimmer lentils, then stir in toasted cumin."),
        ("Recipes/soup.txt", yesterday, "Green soup\nBlend the peas with a squeeze of lemon."),
        ("Recipes/bread.md", last_month, "# Seed loaf\nFold sunflower seeds into the dough."),
        ("Budget/supplies.txt", today, "Workshop budget\nSet aside twelve tokens for paper."),
        ("Budget/archive.md", last_year, "# Winter supplies\nFour rolls of ribbon remained."),
        ("Travel/itinerary.md", last_month, "# Cloudberry Isle\nWalk the blue pebble trail."),
        ("Travel/packing.txt", first, "Packing list\nBring a sketchbook and a rain cape."),
        ("Travel/journal.md", last_year, "# Glassleaf Bay\nThe ferry carried a tiny kite."),
        (".env", today, "API_KEY=example-not-a-real-key"),
    ]
    if root.is_symlink() or root.is_junction():
        raise ValueError("destination must not be a link")
    if root.exists() and not root.is_dir():
        raise ValueError("destination is a file, not a folder")
    root.mkdir(exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("destination must be an empty folder")

    for folder in ("Notes", "Recipes", "Budget", "Travel", "Photos"):
        (root / folder).mkdir()
    for name, day, content in files:
        path = root / name
        with path.open("x", encoding="utf-8") as handle:
            handle.write(content + "\n")
        stamp = datetime.combine(day, time(12)).timestamp()
        os.utime(path, (stamp, stamp))
    photo = root / "Photos/beach.jpg"
    with photo.open("xb") as binary:
        binary.write(b"\xff\xd8\xff\xd9")
    stamp = datetime.combine(today, time(12)).timestamp()
    os.utime(photo, (stamp, stamp))
    return len(files) + 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")  # Kept as typed, so the success message can show it unchanged.
    parser.add_argument(
        "--today", type=date.fromisoformat, default=date.today(), metavar="YYYY-MM-DD"
    )
    args = parser.parse_args(argv)
    try:
        count = create_demo(Path(args.path), args.today)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Cannot create demo at destination {Path(args.path)}: {exc}", file=sys.stderr)
        return 2
    noun = "file" if count == 1 else "files"
    print(f"Created a demo folder with {count} {noun} at {args.path}")
    print(f"To try it, run: filedora folders add {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
