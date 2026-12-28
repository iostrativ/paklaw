"""Extract and quality-check downloaded Sindh Code PDFs (no OCR).

Mirrors services/ingestion/pakistancode_extraction.py: checksum verification
against the download status manifest, mechanical quality gate, title-match
assessment, per-file rows appended to data/manifests/sindh_extracted.csv.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.ingestion.pakistancode_extraction import (
    _append_row,
    _load_download_metadata,
    _manifest_row,
    _prepare_manifest,
    _sha256_file,
    _atomic_write_text,
    assess_text_quality,
    assess_title_match,
)
import fitz


def extract_sindh_pdfs(
    raw_dir: Path = Path("data/raw/sindhcode"),
    output_dir: Path = Path("data/extracted/sindhcode"),
    manifest_path: Path = Path("data/manifests/sindh_extracted.csv"),
    downloads_manifest: Path = Path("data/manifests/sindh_downloads_status.csv"),
    limit: int | None = None,
) -> dict[str, int]:
    pdfs = sorted(raw_dir.glob("*.pdf"))
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be greater than zero.")
        pdfs = pdfs[:limit]
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"Sindh Code PDF directory not found: {raw_dir}")

    metadata = _load_download_metadata(downloads_manifest)
    _prepare_manifest(manifest_path)
    counts = {
        "processed": len(pdfs),
        "text_ready": 0,
        "ocr_required": 0,
        "repealed_notice": 0,
        "title_review": 0,
        "failed": 0,
        "missing_metadata": 0,
    }

    for index, pdf_path in enumerate(pdfs, 1):
        if index == 1 or index % 50 == 0:
            print(f"Extracting Sindh Code PDF {index}/{len(pdfs)}", flush=True)

        source = metadata.get(pdf_path.name)
        if source is None or not source["hashes"]:
            counts["missing_metadata"] += 1
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name, "", source or {}, "", 0, None,
                    "FAILED", "UNVERIFIABLE", "NOT_INDEXED",
                    "No successful download record with checksum exists.",
                ),
            )
            continue
        if len(source["hashes"]) != 1:
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name, "", source, "", 0, None,
                    "FAILED", "UNVERIFIABLE", "NOT_INDEXED",
                    "Download manifest contains conflicting checksums for this file.",
                ),
            )
            continue

        expected_hash = next(iter(source["hashes"]))
        try:
            actual_hash = _sha256_file(pdf_path)
            if actual_hash != expected_hash:
                raise ValueError(
                    f"Checksum mismatch: manifest={expected_hash}, actual={actual_hash}"
                )
            with fitz.open(str(pdf_path)) as document:
                page_count = document.page_count
                page_texts = [page.get_text("text") for page in document]
            quality = assess_text_quality(page_texts)
            text = "\n".join(page_texts)
            title_match_status = assess_title_match(
                source["titles"], text, quality.quality_status,
            )
            if title_match_status == "REVIEW_REQUIRED":
                counts["title_review"] += 1
            text_path = output_dir / f"{pdf_path.stem}.txt"
            _atomic_write_text(text_path, text)
            if quality.quality_status == "TEXT_READY":
                counts["text_ready"] += 1
            elif quality.quality_status == "REPEALED_NOTICE":
                counts["repealed_notice"] += 1
            else:
                counts["ocr_required"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name, actual_hash, source, str(text_path),
                    page_count, quality, quality.quality_status,
                    title_match_status, quality.indexing_status, quality.reason,
                ),
            )
        except (OSError, RuntimeError, ValueError, fitz.FileDataError) as exc:
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name, expected_hash, source, "", 0, None,
                    "FAILED", "UNVERIFIABLE", "NOT_INDEXED", str(exc),
                ),
            )

    return counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    counts = extract_sindh_pdfs(limit=args.limit)
    print("\n=== Summary ===")
    for key, value in counts.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()