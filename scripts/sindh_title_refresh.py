"""Re-run Sindh fuzzy title resolution on the latest manifest rows only.

The extraction/OCR manifests are append-only; older rows for the same filename
can carry stale REVIEW_REQUIRED statuses. This pass rebuilds the manifest so
each filename keeps only its latest row, then re-scores REVIEW_REQUIRED rows
with the fuzzy matcher (manual adjudications included).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.ingestion.sindh_title_resolution import (
    _read_rows,
    _write_rows,
    _resolve_record,
    _apply_manual,
)
from services.ingestion.kp_title_resolution import CONTAINMENT_THRESHOLD, SEQUENCE_THRESHOLD

MANIFEST = Path("data/manifests/sindh_extracted.csv")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    rows = _read_rows(MANIFEST)
    latest: dict[str, dict[str, str]] = {}
    for row in rows:
        filename = row.get("filename", "")
        if filename:
            latest[filename] = row
    deduped = sorted(latest.values(), key=lambda r: r["filename"].casefold())
    print(f"Rows: {len(rows)} -> latest-per-file: {len(deduped)}")

    review = [r for r in deduped if r.get("title_match_status") == "REVIEW_REQUIRED"]
    promoted = 0
    still = 0
    for row in review:
        manual = _apply_manual(row)
        if manual is not None:
            promote, note = manual
            if promote:
                promoted += 1
                if args.apply:
                    row["title_match_status"] = "MATCHED"
                    row["reason"] = note
                print(f"  promoted (manual): {row['filename']}")
            else:
                still += 1
                if args.apply:
                    row["reason"] = note
                print(f"  still review (manual): {row['filename']}")
            continue
        matched, score, reason = _resolve_record(row)
        if matched:
            promoted += 1
            if args.apply:
                row["title_match_status"] = "MATCHED"
                row["reason"] = reason
            print(f"  promoted ({score:.3f}): {row['filename']}")
        else:
            still += 1
            if args.apply:
                row["reason"] = reason
            print(f"  still review ({score:.3f}): {row['filename']}")

    print(f"REVIEW_REQUIRED: {len(review)}; promoted: {promoted}; still: {still}")
    if args.apply:
        _write_rows(MANIFEST, deduped)
        print(f"Manifest rewritten with {len(deduped)} latest rows.")
    else:
        print("Dry run — manifest not modified.")


if __name__ == "__main__":
    main()