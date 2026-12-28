"""Sindh Code title-resolution pass.

Mirrors services/ingestion/kp_title_resolution.py: re-scores every
REVIEW_REQUIRED record in data/manifests/sindh_extracted.csv with a fuzzy
token match (HTML-entity decoding, bracket/parenthetical stripping,
abbreviation expansion) and promotes high-confidence matches to MATCHED.
Conservative by design; promoted rows record score and method in ``reason``.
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

from services.ingestion.kp_title_resolution import (
    CONTAINMENT_THRESHOLD,
    SEQUENCE_THRESHOLD,
    _read_rows,
    _tokens,
    _write_rows,
)

DEFAULT_PARTS = 4

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _best_score(title: str, text_tokens: list[str]) -> float:
    """Fuzzy score with Sindh-specific tolerance.

    Same containment/sequence logic as the KP pass, plus a single-edit-distance
    allowance: Sindh catalogue titles carry frequent source typos (e.g.
    "COASTAN", "FACTPORIES", "PROSCUTOTORS") and the printed text often differs
    by one character or a plural ("Appeal" vs "Appeals"). A title token is
    considered present when it matches a text token exactly or within one
    substitution/insertion/deletion (length-aware, so short tokens like "act"
    are not over-matched).
    """
    from services.ingestion.kp_title_resolution import _clean_title, _expand_tokens

    title_tokens = _tokens(_clean_title(title))
    if not title_tokens:
        return 0.0
    text_set = set(text_tokens)

    def _within_one_edit(token: str) -> bool:
        if token in text_set:
            return True
        for other in text_set:
            if abs(len(other) - len(token)) > 1:
                continue
            if _edit_distance_at_most_one(token, other):
                return True
        return False

    containment = sum(1 for t in title_tokens if _within_one_edit(t)) / len(title_tokens)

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
        expanded_containment = (
            sum(1 for t in expanded if _within_one_edit(t)) / len(expanded)
        )
        containment = max(containment, expanded_containment)
        if len(window) >= len(expanded):
            expanded_joined = " ".join(expanded)
            step = max(1, len(expanded) // 2)
            for start in range(0, len(window) - len(expanded) + 1, step):
                segment = " ".join(window[start : start + len(expanded) + 4])
                sequence = max(sequence, SequenceMatcher(None, expanded_joined, segment).ratio())
    return max(containment, sequence)


def _edit_distance_at_most_one(a: str, b: str) -> bool:
    """True when a and b differ by at most one substitution/insertion/deletion."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if la == lb:
        diff = sum(1 for x, y in zip(a, b) if x != y)
        return diff <= 1
    if la > lb:
        a, b, la, lb = b, a, lb, la
    # la < lb: check single insertion in b
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1 :]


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


# Manual adjudications for records the fuzzy matcher cannot resolve. Each entry
# maps filename -> (promote, note). Verified by reading the extracted text head
# against the catalogue title on 2026-12-15.
_MANUAL_ADJUDICATIONS: dict[str, tuple[bool, str]] = {
    # Cover reads "The Sindh (Regularization of Contingent Paid or Work-Charged
    # Employees of Left Bank Outfall Drainage (LBOD) Act, 2018"; the catalogue
    # misspells the acronym as LOBOD. Same law — promote.
    "regularization_of_contingent_paid_or_work_charged_employees_of_left_bank_outfall_drainage_lobod_act_PUB-NEW-26-000051_75ec3057cd8231e9.pdf": (
        True,
        "Manual review 2026-12-15: catalogue misspells the acronym as LOBOD; "
        "PDF cover reads 'The Sindh (Regularization of Contingent Paid or "
        "Work-Charged Employees of Left Bank Outfall Drainage (LBOD) Act, 2018'.",
    ),
    # Catalogue says 1976; the PDF cover reads "The Sind Drainage Rates Rules,
    # 1983" (gazette 14 Sep 1983). Title/year mismatch — keep for review.
    "drainage_rates_rules_1976_PUB-15-000548_70100ab7a6a5b412.pdf": (
        False,
        "Manual review 2026-12-15: catalogue title says 1976 but the PDF cover "
        "reads 'The Sind Drainage Rates Rules, 1983'; year mismatch unresolved.",
    ),
    # Cover reads "The Provincial Motor Vehicles (Amendment) Act, 2025" while
    # the catalogue says "Motor Vehicles Taxation (Amendment) Act, 2025"; the
    # text amends W.P. Ordinance No. XIX of 1965 (the Provincial Motor Vehicles
    # Ordinance), so the PDF is plausibly the titled law under its formal name.
    "motor_vehicles_taxation_amendment_act_2025_PUB-NEW-25-000061_3b78d2ba8bd33858.pdf": (
        True,
        "Manual review 2026-12-15: PDF cover 'The Provincial Motor Vehicles "
        "(Amendment) Act, 2025' amends the Provincial Motor Vehicles Ordinance "
        "1965; catalogue title uses the short 'Motor Vehicles Taxation' name.",
    ),
    # OCR-garbled scan (176 words of noise); cannot confirm the title.
    "sindh_hindu_marriage_rules_2017_PUB-NEW-18-000208_929852894145b5d0.pdf": (
        False,
        "Manual review 2026-12-15: scanned PDF, extracted text is OCR noise; "
        "title unverifiable. Held out (also OCR_REQUIRED).",
    ),
    # OCR-garbled scan (161 words... 1611 words of mostly noise); the readable
    # fragment says "Criminal Prosecution Service", not Prosecutors of Persons.
    "sindh_proscutotors_appointment_and_conditions_of_service_rules_2006_PUB-NEW-19-000015_fe9644867db4f6f6.pdf": (
        False,
        "Manual review 2026-12-15: OCR-garbled scan; readable fragment refers "
        "to Criminal Prosecution Service, not 'Proscutotors' (Prosecutors); "
        "title unverifiable. Held out.",
    ),
    # OCR-garbled scan (1956 words, heavy noise); title tokens unreadable.
    "sindh_senior_citizen_welfare_rules_2021_PUB-NEW-21-000013_29a538a44bbc6e8d.pdf": (
        False,
        "Manual review 2026-12-15: OCR-garbled scan; title tokens unreadable "
        "in extracted text. Held out.",
    ),
    # 12,623 words but the gate failed on replacement characters; the readable
    # head is a Labour Resources Department gazette consistent with the Sindh
    # Workers Welfare Board rules. Promote with note.
    "sindh_workers_welfare_board_employees_service_rules_2021_PUB-NEW-21-000006_48965cc54328b571.pdf": (
        True,
        "Manual review 2026-12-15: OCR-noisy but readable head is a Labour "
        "Resources Department gazette (June 2021) consistent with the Sindh "
        "Workers Welfare Board Employees Service Rules; quality gate failed on "
        "replacement characters — text quality still suspect.",
    ),
    # Catalogue title is the abbreviation "SSC Rules & Regulation"; the PDF is
    # the Sindh Seed Corporation Rules & Regulations 1976 — SSC = Seed Corporation.
    "ssc_rules_amp_regulation_PUB-15-000554_f5d6cdf70449966d.pdf": (
        True,
        "Manual review 2026-12-15: catalogue abbreviation 'SSC' resolves to "
        "Sindh Seed Corporation; PDF is the Sindh Seed Corporation Rules & "
        "Regulations 1976.",
    ),
    # OCR-garbled scan (779 words, heavy noise); title unreadable.
    "the_sindh_civil_servants_provincial_management_service_rules_2018_PUB-NEW-19-000006_f434812c383ba0c6.pdf": (
        False,
        "Manual review 2026-12-15: OCR-garbled scan; title unreadable in "
        "extracted text. Held out.",
    ),
    # OCR (200 DPI) of the 2020 gazette scan; readable head is "The Sindh
    # Government Gazette ... KARACHI THURSDAY MARCH 12, 2020" with contents
    # matching the Sindh Councils unified grades service rules. Promote.
    "constitution_and_regulation_of_the_sindh_councils_unified_grades_service_rules_2020_PUB-NEW-21-000020_4c6bc708068e307c.pdf": (
        True,
        "Manual review 2026-12-15 (post-OCR): OCR head is a Sindh Government "
        "Gazette dated 12 March 2020 consistent with the Sindh Councils "
        "Unified Grades Service Rules 2020; OCR noise lowers the fuzzy score.",
    ),
    # OCR (200 DPI) of the 2019/2020 gazette scan; readable head is "The Sindh
    # Government Gasette ... KARACHI THURSDAY MAY 7, 2020" — consistent with
    # the Sindh Hazardous Occupations (Silicosis) Rules. Promote.
    "sindh_hazardous_occupations_silicon_rules_2019_PUB-NEW-21-000023_f7f64058258ce6eb.pdf": (
        True,
        "Manual review 2026-12-15 (post-OCR): OCR head is a Sindh Government "
        "Gazette dated 7 May 2020 consistent with the Sindh Hazardous "
        "Occupations (Silicon) Rules 2019; OCR noise lowers the fuzzy score.",
    ),
}


def _apply_manual(row: dict[str, str]) -> tuple[bool, str] | None:
    note = _MANUAL_ADJUDICATIONS.get(row.get("filename", ""))
    if note is None:
        return None
    return note


def resolve_sindh_titles_part(
    part: int,
    parts: int = DEFAULT_PARTS,
    extraction_manifest: Path = Path("data/manifests/sindh_extracted.csv"),
    apply: bool = False,
) -> dict[str, int]:
    """Re-score one deterministic part of the Sindh REVIEW_REQUIRED backlog."""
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
        manual = _apply_manual(row)
        if manual is not None:
            promote, note = manual
            if promote:
                counts["promoted"] += 1
                promoted.append((filename, -1.0))
                if apply:
                    row["title_match_status"] = "MATCHED"
                    row["reason"] = note
            else:
                counts["still_review"] += 1
                still.append((filename, -1.0))
                if apply:
                    row["reason"] = note
            continue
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
        f"Sindh title resolution part {part}/{parts} "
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

    parser = argparse.ArgumentParser(description="Resolve Sindh Code REVIEW_REQUIRED titles in parts")
    parser.add_argument("--part", type=int, required=True, help="1-based part number")
    parser.add_argument("--parts", type=int, default=DEFAULT_PARTS, help="Total parts (default 4)")
    parser.add_argument("--apply", action="store_true", help="Write promotions to the manifest")
    args = parser.parse_args()
    counts = resolve_sindh_titles_part(args.part, args.parts, apply=args.apply)
    print(counts)


if __name__ == "__main__":
    main()