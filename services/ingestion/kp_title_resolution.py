"""KP Code title-resolution pass.

The strict title matcher in ``pakistancode_extraction.assess_title_match`` requires
the catalogue title to appear verbatim (after lowercasing and stripping punctuation)
in the extracted text. KP catalogue titles frequently fail that test because of
HTML entities in catalogue titles (``&#039;``, ``&amp;``), bracketed province
substitutions (``THE [KHYBER PAKHTUNKHWA] ...``), and line wrapping in the
extracted text, even when the document is clearly the titled law.

This pass re-scores every ``REVIEW_REQUIRED`` record with a fuzzy token match and,
when the catalogue title is confidently present in the text, flips
``title_match_status`` to ``MATCHED`` so the indexer will pick the document up.
It is conservative by design: only high-confidence matches are promoted, and
every promoted row records the score and method in its ``reason``.

The pass runs in deterministic parts (default 10) so each batch can be reviewed
before the next one starts.
"""
from __future__ import annotations

import csv
import html
import os
import re
import tempfile
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

# Same thresholds as the Balochistan pass (round 2 values): a catalogue title is
# considered confidently present when either at least this fraction of its tokens
# appear anywhere in the text, or the title token sequence matches a sliding
# window of the text this well.
CONTAINMENT_THRESHOLD = 0.82
SEQUENCE_THRESHOLD = 0.80

DEFAULT_PARTS = 10

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# KP catalogue titles use bracketed province substitutions and abbreviations that
# never appear verbatim in the printed text.
_ABBREVIATION_EXPANSIONS = {
    "ord": ["ordinance"],
    "act": ["act"],
    "amp": ["and"],
    "kp": ["khyber", "pakhtunkhwa"],
    "nwfp": ["federally", "administered", "tribal"],
    "fata": ["federally", "administered", "tribal", "areas"],
    "amend": ["amendment"],
    "amendment": ["amendment"],
    "dev": ["development"],
    "dept": ["department"],
    "univ": ["university"],
    "coll": ["college"],
    "estt": ["establishment"],
}


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.casefold())


def _clean_title(title: str) -> str:
    # Decode HTML entities from the catalogue ("&#039;" -> "'", "&amp;" -> "&"),
    # then drop bracketed substitutions ("[KHYBER PAKHTUNKHWA]") and a trailing
    # parenthetical (e.g. "(Amendment-2021)").
    decoded = html.unescape(title)
    decoded = re.sub(r"\[[^\]]*\]", " ", decoded)
    return re.split(r"\s*\(", decoded, maxsplit=1)[0].strip()


def _title_tokens(title: str) -> list[str]:
    return _tokens(_clean_title(title))


def _expand_tokens(tokens: list[str]) -> list[str]:
    expanded: list[str] = []
    for token in tokens:
        expansions = _ABBREVIATION_EXPANSIONS.get(token)
        if expansions:
            expanded.extend(expansions)
        expanded.append(token)
    return expanded


def _best_score(title: str, text_tokens: list[str]) -> float:
    title_tokens = _title_tokens(title)
    if not title_tokens:
        return 0.0
    text_set = set(text_tokens)
    containment = sum(1 for token in title_tokens if token in text_set) / len(title_tokens)

    joined = " ".join(title_tokens)
    window = text_tokens[:4000]
    sequence = 0.0
    if len(window) >= len(title_tokens):
        step = max(1, len(title_tokens) // 2)
        for start in range(0, len(window) - len(title_tokens) + 1, step):
            segment = " ".join(window[start : start + len(title_tokens) + 4])
            sequence = max(sequence, SequenceMatcher(None, joined, segment).ratio())

    expanded = _expand_tokens(title_tokens)
    if expanded != title_tokens:
        expanded_set = set(expanded)
        expanded_containment = (
            sum(1 for token in expanded if token in text_set) / len(expanded)
        )
        containment = max(containment, expanded_containment)
        if len(window) >= len(expanded):
            expanded_joined = " ".join(expanded)
            step = max(1, len(expanded) // 2)
            for start in range(0, len(window) - len(expanded) + 1, step):
                segment = " ".join(window[start : start + len(expanded) + 4])
                sequence = max(sequence, SequenceMatcher(None, expanded_joined, segment).ratio())
    return max(containment, sequence)


def _resolve_record(row: dict[str, str]) -> tuple[bool, float, str]:
    titles = [title.strip() for title in row.get("titles", "").split("|") if title.strip()]
    txt_path = row.get("txt_path", "")
    if not titles or not txt_path:
        return False, 0.0, "missing titles or text path"
    path = Path(txt_path)
    if not path.is_file():
        return False, 0.0, "extracted text file not found"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return False, 0.0, f"could not read text: {error}"
    text_tokens = _tokens(text[:20000])
    if not text_tokens:
        return False, 0.0, "no text tokens"

    best = 0.0
    best_title = ""
    for title in titles:
        score = _best_score(title, text_tokens)
        if score > best:
            best = score
            best_title = title

    if best >= CONTAINMENT_THRESHOLD or best >= SEQUENCE_THRESHOLD:
        return True, best, f"fuzzy title match {best:.3f} for '{best_title}'"
    return False, best, f"best fuzzy title score {best:.3f} below threshold"


def _write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    fieldnames = list(rows[0].keys())
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".titleres-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            target.flush()
            os.fsync(target.fileno())
        for attempt in range(5):
            try:
                os.replace(temp_name, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1 * (2 ** attempt))
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def resolve_kp_titles_part(
    part: int,
    parts: int = DEFAULT_PARTS,
    extraction_manifest: Path = Path("data/manifests/kp_extracted.csv"),
    apply: bool = False,
) -> dict[str, int]:
    """Re-score one deterministic part of the KP REVIEW_REQUIRED backlog.

    With ``apply=False`` this is a dry run that only reports counts. With
    ``apply=True`` it rewrites the manifest, flipping promoted rows to MATCHED.
    """
    if part < 1 or part > parts:
        raise ValueError(f"Part must be between 1 and {parts}.")
    rows = _read_rows(extraction_manifest)
    latest_index: dict[str, int] = {}
    for index, row in enumerate(rows):
        filename = row.get("filename", "")
        if filename:
            latest_index[filename] = index

    review_files = sorted(
        filename
        for filename, index in latest_index.items()
        if rows[index].get("title_match_status") == "REVIEW_REQUIRED"
    )
    if not review_files:
        return {
            "part": part,
            "review_required": 0,
            "promoted": 0,
            "still_review": 0,
            "errors": 0,
        }

    part_size = -(-len(review_files) // parts)
    start = (part - 1) * part_size
    batch = review_files[start : start + part_size]

    counts = {
        "part": part,
        "review_required": len(batch),
        "promoted": 0,
        "still_review": 0,
        "errors": 0,
    }
    promoted: list[tuple[str, float]] = []
    still: list[tuple[str, float]] = []

    for filename in batch:
        row = rows[latest_index[filename]]
        try:
            matched, score, reason = _resolve_record(row)
        except Exception:
            counts["errors"] += 1
            continue
        if matched:
            counts["promoted"] += 1
            promoted.append((filename, score))
            if apply:
                row["title_match_status"] = "MATCHED"
                row["reason"] = reason
        else:
            counts["still_review"] += 1
            still.append((filename, score))

    if apply and counts["promoted"]:
        _write_rows(extraction_manifest, rows)

    print(
        f"KP title resolution part {part}/{parts} "
        f"({'APPLY' if apply else 'DRY RUN'}): {counts['review_required']} reviewed; "
        f"{counts['promoted']} promoted to MATCHED; "
        f"{counts['still_review']} remain REVIEW_REQUIRED; {counts['errors']} errors."
    )
    for filename, score in promoted:
        print(f"  promoted ({score:.3f}): {filename}")
    for filename, score in still:
        print(f"  still review ({score:.3f}): {filename}")
    return counts


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Resolve KP Code REVIEW_REQUIRED titles in parts")
    parser.add_argument("--part", type=int, required=True, help="1-based part number")
    parser.add_argument("--parts", type=int, default=DEFAULT_PARTS, help="Total parts (default 10)")
    parser.add_argument("--apply", action="store_true", help="Write promotions to the manifest")
    args = parser.parse_args()
    counts = resolve_kp_titles_part(args.part, args.parts, apply=args.apply)
    print(counts)


if __name__ == "__main__":
    main()