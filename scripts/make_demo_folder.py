"""Create invented files for trying FileDora in a new or empty folder."""

import argparse
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path


def create_demo(root: Path, today: date) -> int:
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
    # The offer letter never says "internship": finding it from a question about one takes
    # understanding, not just matching words.
    pdfs = [
        (
            "Letters/offer-letter.pdf",
            first,
            [
                "Lantern Studio",
                "We are pleased to confirm your placement as a paper lantern apprentice.",
                "You will report to the workshop lead on the first Monday.",
            ],
        ),
        (
            "Travel/ferry-booking.pdf",
            last_month,
            [
                "Ferry booking",
                "Booking confirmed for the morning ferry to Cloudberry Isle.",
                "Two seats, window side.",
            ],
        ),
    ]
    if root.is_symlink() or root.is_junction():
        raise ValueError("destination must not be a link")
    if root.exists() and not root.is_dir():
        raise ValueError("destination is a file, not a folder")
    root.mkdir(exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("destination must be an empty folder")

    for folder in ("Notes", "Recipes", "Budget", "Travel", "Photos", "Letters"):
        (root / folder).mkdir()
    for name, day, content in files:
        path = root / name
        with path.open("x", encoding="utf-8") as handle:
            handle.write(content + "\n")
        stamp = datetime.combine(day, time(12)).timestamp()
        os.utime(path, (stamp, stamp))
    for name, day, lines in pdfs:
        path = root / name
        with path.open("xb") as binary:
            binary.write(_text_pdf(lines))
        stamp = datetime.combine(day, time(12)).timestamp()
        os.utime(path, (stamp, stamp))
    photo = root / "Photos/beach.jpg"
    with photo.open("xb") as binary:
        binary.write(b"\xff\xd8\xff\xd9")
    stamp = datetime.combine(today, time(12)).timestamp()
    os.utime(photo, (stamp, stamp))
    return len(files) + len(pdfs) + 1


def _text_pdf(lines: list[str]) -> bytes:
    """A one-page PDF showing ``lines`` in Helvetica. Plain text only: no brackets or slashes."""
    shown = []
    for line in lines:
        if any(char in line for char in "()\\") or not line.isascii():
            raise ValueError(f"unsupported character in demo PDF text: {line!r}")
        shown.append(f"({line}) Tj T*")
    content = ("BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(shown) + " ET").encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    parser.add_argument(
        "--today", type=date.fromisoformat, default=date.today(), metavar="YYYY-MM-DD"
    )
    args = parser.parse_args(argv)
    try:
        count = create_demo(Path(args.path), args.today)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Cannot create demo at destination {args.path}: {exc}", file=sys.stderr)
        return 2
    noun = "file" if count == 1 else "files"
    print(f"Created a demo folder with {count} {noun} at {args.path}")
    print(f"To try it, run: filedora folders add {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
