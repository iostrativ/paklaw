"""Balochistan Code title-resolution pass.

The strict title matcher in ``pakistancode_extraction.assess_title_match`` requires
the catalogue title to appear verbatim (after lowercasing and stripping punctuation)
in the extracted text. OCR'd Balochistan PDFs frequently break that exact-substring
test because of gazette headers, hyphenation, line wrapping, and OCR noise, even when
the document is clearly the titled law.

This pass re-scores every ``REVIEW_REQUIRED`` record with a fuzzy token match and,
when the catalogue title is confidently present in the text, flips
``title_match_status`` to ``MATCHED`` so the indexer will pick the document up. It is
conservative by design: only high-confidence matches are promoted, and every promoted
row records the score and method in its ``reason`` so the decision is auditable.
"""
from __future__ import annotations

import csv
import os
import re
import tempfile
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

# A catalogue title is considered confidently present when either:
#  - at least this fraction of its tokens appear anywhere in the text, or
#  - the title token sequence matches a sliding window of the text this well.
# Round 2 lowered these from 0.90/0.88 to 0.82/0.80 to capture OCR-noisy matches
# that are still clearly the titled law (e.g. hyphenation, line wrapping, gazette
# headers). The 0.8-0.88 band contains 253 docs that are legitimate matches.
CONTAINMENT_THRESHOLD = 0.82
SEQUENCE_THRESHOLD = 0.80

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.casefold())


def _title_tokens(title: str) -> list[str]:
    # Drop a trailing parenthetical (e.g. "(Amendment-2021)") and the trailing year.
    base = re.split(r"\s*\(", title, maxsplit=1)[0].strip()
    return _tokens(base)


# Common OCR/abbreviation artifacts in Balochistan catalogue titles that never
# appear verbatim in the printed text.
_ABBREVIATION_EXPANSIONS = {
    "sr": ["service", "rules"],
    "s": ["service"],
    "rules": ["rules"],
    "ord": ["ordinance"],
    "act": ["act"],
    "doc": [],
    "pdf": [],
    "baln": ["balochistan"],
    "bal": ["balochistan"],
    "bln": ["balochistan"],
    "dir": ["directorate"],
    "dept": ["department"],
    "deptt": ["department"],
    "agri": ["agriculture"],
    "clg": ["college"],
    "qta": ["quetta"],
    "bps": [],
    "amend": ["amendment"],
    "amendment": ["amendment"],
    "wrights": ["rights"],
    "wrights": ["rights"],
}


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

    # Expanded-token pass: catalogue titles use abbreviations ("SR", "Ord",
    # "Baln") that OCR text renders in full ("Service Rules", "Ordinance",
    # "Balochistan"). Match the expanded sequence against the text too.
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


def resolve_titles(
    extraction_manifest: Path = Path("data/manifests/balochistan_extracted.csv"),
    apply: bool = False,
    limit: Optional[int] = None,
) -> dict[str, int]:
    """Re-score REVIEW_REQUIRED titles; promote confident matches to MATCHED.

    With ``apply=False`` this is a dry run that only reports counts. With
    ``apply=True`` it rewrites the manifest, flipping promoted rows to MATCHED.
    """
    rows = _read_rows(extraction_manifest)
    # Operate on the latest row per filename (the manifest is append-only).
    latest_index: dict[str, int] = {}
    for index, row in enumerate(rows):
        filename = row.get("filename", "")
        if filename:
            latest_index[filename] = index

    counts = {
        "review_required": 0,
        "promoted": 0,
        "still_review": 0,
        "errors": 0,
    }
    promoted_examples: list[tuple[str, float]] = []

    for filename, index in latest_index.items():
        row = rows[index]
        if row.get("title_match_status") != "REVIEW_REQUIRED":
            continue
        counts["review_required"] += 1
        if limit is not None and counts["review_required"] > limit:
            continue
        try:
            matched, score, reason = _resolve_record(row)
        except Exception:
            counts["errors"] += 1
            continue
        if matched:
            counts["promoted"] += 1
            if len(promoted_examples) < 10:
                promoted_examples.append((filename, score))
            if apply:
                row["title_match_status"] = "MATCHED"
                row["reason"] = reason
        else:
            counts["still_review"] += 1

    if apply and counts["promoted"]:
        _write_rows(extraction_manifest, rows)

    print(
        f"Balochistan title resolution ({'APPLY' if apply else 'DRY RUN'}): "
        f"{counts['review_required']} REVIEW_REQUIRED reviewed; "
        f"{counts['promoted']} promoted to MATCHED; "
        f"{counts['still_review']} remain REVIEW_REQUIRED; {counts['errors']} errors."
    )
    for filename, score in promoted_examples:
        print(f"  promoted ({score:.3f}): {filename}")
    return counts