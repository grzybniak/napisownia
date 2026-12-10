#!/usr/bin/env python3
"""Import lyric files from piosenki/ into the Napisownia SQLite database.

Each ``*.txt`` file == one song.  Format (as shipped):

    TYTUŁ: <tytuł>
    ===================================

    <linia slajdu>
    <linia slajdu>

    ---

    <kolejny slajd>
    ...

Rules applied:
  * title = the "TYTUŁ:" line when present, else the file name (no .txt).
  * blocks are separated by lines of only "===" / "---" (>=3 chars). A
    "Ref." marker anywhere in a block marks it as a chorus (refren);
    otherwise it is a verse (zwrotka).
  * every block becomes one SlideTable row; empty blocks are skipped.
  * control characters are stripped from each line: C0/C1 (\\x00-\\x1f
    except \\n, \\x7f) plus \\xa0 etc.; tabs -> space; leading/trailing
    whitespace per line collapsed.
  * import is idempotent by cleaned, case-insensitive title: a file whose
    title already exists is reported as SKIPPED and not duplicated.

Usage:
    python scripts/import_piosenki.py [--dir piosenki] [--db ./data/napisownia.db]
    python scripts/import_piosenki.py --check      # dry run, print parse report
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from napisownia.core.config import get_settings  # noqa: E402
from napisownia.core.db import init_db  # noqa: E402
from napisownia.domain import SlideType  # noqa: E402
from napisownia.services import catalog  # noqa: E402

# control chars to strip (everything non-printable except newline)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# a separator line: only dashes / equals / a run of "ref." is not a separator
_SEP = re.compile(r"^[-=]{3,}$")
# leading "Ref." / "Ref" chorus marker (possibly indented, case-insensitive)
_CHORUS = re.compile(r"^\s*ref\.", re.IGNORECASE)
# a leading "[tag]" line inside a block: [zwrotka]/[refren]/[most]/[inna]
_TAG_LINE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_TAG_TYPE = {
    "zwrotka": SlideType.VERSE.value,
    "refren": SlideType.CHORUS.value,
    "most": SlideType.BRIDGE.value,
    "inna": SlideType.OTHER.value,
    "verse": SlideType.VERSE.value,
    "chorus": SlideType.CHORUS.value,
    "bridge": SlideType.BRIDGE.value,
    "other": SlideType.OTHER.value,
}
_TITLE = re.compile(r"^\s*TYTU[ŁL]\s*[:=]\s*(.+)$", re.IGNORECASE)


def clean_line(line: str) -> str:
    """Strip control chars, convert tabs, normalise whitespace on one line."""
    line = line.replace("\t", " ")
    # unify NBSP / other Unicode spaces to a normal space BEFORE collapse
    line = line.replace("\xa0", " ").replace("\u2007", " ").replace("\u202f", " ")
    line = _CONTROL.sub("", line)
    line = re.sub(r"\s+", " ", line)
    return line.strip()


def clean_title(raw: str) -> str:
    raw = clean_line(raw)
    raw = unicodedata.normalize("NFC", raw)
    return raw.strip()


def title_for(path: str, raw_title: str) -> str:
    """Title = parsed TYTUŁ line when present, otherwise the file stem."""
    if raw_title:
        return clean_title(raw_title)
    stem = os.path.splitext(os.path.basename(path))[0]
    return clean_title(stem)


def parse_file(path: str):
    """Return (title, [ (text, slide_type_value), ... ], report_dict)."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        data = fh.read()

    lines = data.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    raw_title = ""
    body_start = 0
    # find first title line (only the leading header can carry it)
    for i, ln in enumerate(lines):
        m = _TITLE.match(ln)
        if m:
            raw_title = m.group(1)
            # skip the title line and its underline of "==="
            body_start = i + 1
            if body_start < len(lines) and _SEP.match(lines[body_start]):
                body_start += 1
            break

    title = title_for(path, raw_title)

    # split body into blocks on separator lines
    blocks: list[list[str]] = []
    cur: list[str] = []
    sep_count = 0
    for ln in lines[body_start:]:
        if _SEP.match(ln.strip()):
            sep_count += 1
            if cur:
                blocks.append(cur)
                cur = []
            continue
        cur.append(ln)
    if cur:
        blocks.append(cur)

    slides: list[tuple[str, str]] = []
    empty_blocks = 0
    chorus_seen = False
    tag_count = 0
    for blk in blocks:
        cleaned = [clean_line(x) for x in blk]
        nonempty = [c for c in cleaned if c]
        # a leading "[tag]" line sets the block's type and is consumed (like the
        # editor): [zwrotka]/[refren]/[most]/[inna]; unknown tags are kept as text
        sltype: str | None = None
        if nonempty:
            m = _TAG_LINE.match(nonempty[0])
            if m and m.group(1).lower() in _TAG_TYPE:
                sltype = _TAG_TYPE[m.group(1).lower()]
                nonempty = nonempty[1:]
        text = "\n".join(nonempty)
        if not text:
            empty_blocks += 1
            continue
        if sltype is None:
            # legacy: a "Ref." marker anywhere marks the block as a chorus
            is_chorus = any(_CHORUS.search(c) for c in nonempty)
            sltype = SlideType.CHORUS.value if is_chorus else SlideType.VERSE.value
            if is_chorus:
                chorus_seen = True
        else:
            tag_count += 1
            if sltype == SlideType.CHORUS.value:
                chorus_seen = True
        slides.append((text, sltype))

    report = {
        "title": title,
        "file": os.path.basename(path),
        "blocks": len(blocks),
        "slides": len(slides),
        "empty_blocks": empty_blocks,
        "separator_lines": sep_count,
        "tags": tag_count,
        "chorus_seen": chorus_seen,
    }
    return title, slides, report


def load_cleaned_title_key(title: str) -> str:
    return re.sub(r"\s+", " ", title.casefold()).strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="Import piosenki/*.txt into the DB")
    ap.add_argument("--dir", default="piosenki")
    ap.add_argument("--db", default=None, help="SQLite path (default: from settings)")
    ap.add_argument("--check", action="store_true", help="dry run only")
    args = ap.parse_args()

    if args.db is None:
        db_path = get_settings().db_path
    else:
        db_path = args.db

    files = sorted(
        f for f in os.listdir(args.dir)
        if f.lower().endswith(".txt") and os.path.isfile(os.path.join(args.dir, f))
    )
    print(f"directory: {args.dir}  ({len(files)} .txt files)")
    print(f"database : {db_path}  (exists: {os.path.exists(db_path)})")
    print("-" * 70)

    sessionmaker = None if args.check else init_db(db_path)
    existing_titles: set[str] = set()
    if not args.check and sessionmaker is not None:
        with sessionmaker() as s:
            existing_titles = {
                load_cleaned_title_key(r.title or "") for r in catalog.list_songs(s)
            }

    imported, skipped_dup, empty = 0, 0, 0
    anomalies: list[str] = []

    for fn in files:
        path = os.path.join(args.dir, fn)
        try:
            title, slides, rep = parse_file(path)
        except Exception as exc:  # never abort the whole batch on one bad file
            print(f"!! FAIL  {fn}: {exc!r}")
            anomalies.append(f"FAIL {fn}: {exc!r}")
            continue

        if not title:
            print(f"SKIP  {fn}: no title parseable")
            continue

        key = load_cleaned_title_key(title)
        if key in existing_titles:
            skipped_dup += 1
            if not args.check:
                continue
            print(f"SKIP-DUP  {fn} ({title!r} already in DB)")
            continue

        # flag files whose first block looks like it lost its leading letter
        # (lowercase start on a Polish-lyric line) — purely diagnostic
        if slides and slides[0][0][:1].islower():
            anomalies.append(f"{fn}: first block starts lowercase -> {slides[0][0]!r} (maybe lost leading char)")

        if rep["empty_blocks"] and not slides:
            empty += 1

        if not args.check:
            with sessionmaker() as s:
                song = catalog.create_song(s, title=title)
                for text, stype in slides:
                    catalog.add_slide(s, song.id, text=text, stype=stype)
                existing_titles.add(key)
            imported += 1
            print(f"OK   {fn:50s} -> {title!r}  ({len(slides)} slajdów)")
        else:
            print(f"DRY  {fn:50s} -> {title!r}  ({len(slides)} slajdów, 'refren'={rep['chorus_seen']})")

    print("-" * 70)
    print(f"PLIKI={len(files)}  Zaimportowane={imported}  Pominięte-zduba={skipped_dup}  "
          f"Puste={empty}")
    if anomalies:
        print(f"\n!! UWAGI ({len(anomalies)}):")
        for a in anomalies[:40]:
            print("  -", a)
        if len(anomalies) > 40:
            print(f"  ... i {len(anomalies) - 40} więcej")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
