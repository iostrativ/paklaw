"""OCR extraction for Balochistan Code PDFs that lack a text layer.

Processes the OCR_REQUIRED rows of data/manifests/balochistan_extracted.csv in
deterministic batches (default 20 parts of ~43 documents), renders each page at
200 DPI with PyMuPDF, OCRs it with Tesseract, and rewrites the manifest row when
the OCR text passes the same mechanical quality gate used for native text.
"""
from __future__ import annotations

import csv
import io
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import fitz
import pytesseract
from PIL import Image

from services.ingestion.pakistancode_extraction import (
    EXTRACTION_FIELDS,
    assess_text_quality,
    assess_title_match,
)

TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
OCR_DPI = 200
DEFAULT_PARTS = 20

EXTRACTION_MANIFEST = Path("data/manifests/balochistan_extracted.csv")
RAW_DIR = Path("data/raw/balochistancode")
OUTPUT_DIR = Path("data/extracted/balochistancode")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".ocr-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as target:
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def _rewrite_manifest(path: Path, rows: list[dict[str, str]]) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=".extracted-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=EXTRACTION_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in EXTRACTION_FIELDS})
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def _ocr_pdf(pdf_path: Path) -> tuple[str, int]:
    document = fitz.open(str(pdf_path))
    try:
        page_texts = []
        for page in document:
            pix = page.get_pixmap(dpi=OCR_DPI)
            image = Image.open(io.BytesIO(pix.tobytes("png")))
            page_texts.append(pytesseract.image_to_string(image))
        return "\n".join(page_texts), document.page_count
    finally:
        document.close()


def _load_manifest(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def ocr_balochistan_part(
    part: int,
    parts: int = DEFAULT_PARTS,
    manifest_path: Path = EXTRACTION_MANIFEST,
    raw_dir: Path = RAW_DIR,
    output_dir: Path = OUTPUT_DIR,
) -> dict[str, int]:
    """OCR one deterministic part of the OCR_REQUIRED backlog."""
    if part < 1 or part > parts:
        raise ValueError(f"Part must be between 1 and {parts}.")
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

    rows = _load_manifest(manifest_path)
    ocr_rows = sorted(
        (row for row in rows if row.get("quality_status") == "OCR_REQUIRED"),
        key=lambda row: row["filename"].casefold(),
    )
    if not ocr_rows:
        return {"part": part, "processed": 0, "text_ready": 0, "still_ocr_required": 0, "failed": 0}

    part_size = -(-len(ocr_rows) // parts)
    start = (part - 1) * part_size
    batch = ocr_rows[start:start + part_size]
    if not batch:
        return {"part": part, "processed": 0, "text_ready": 0, "still_ocr_required": 0, "failed": 0}

    counts = {
        "part": part,
        "processed": len(batch),
        "text_ready": 0,
        "still_ocr_required": 0,
        "failed": 0,
        "pages_ocrd": 0,
    }
    by_filename = {row["filename"]: row for row in rows}

    for index, row in enumerate(batch, 1):
        filename = row["filename"]
        pdf_path = raw_dir / filename
        print(f"[part {part}] OCR {index}/{len(batch)}: {filename}")
        if not pdf_path.is_file():
            counts["failed"] += 1
            row["quality_status"] = "FAILED"
            row["reason"] = "PDF missing from raw directory during OCR pass."
            continue
        try:
            text, page_count = _ocr_pdf(pdf_path)
            counts["pages_ocrd"] += page_count
            quality = assess_text_quality(text.splitlines())
            title_match = assess_title_match(
                {t for t in row.get("titles", "").split(" | ") if t},
                text,
                quality.quality_status,
            )
            text_path = output_dir / f"{pdf_path.stem}.txt"
            _atomic_write_text(text_path, text)
            row["txt_path"] = str(text_path)
            row["extracted_at"] = datetime.now(timezone.utc).isoformat()
            row["page_count"] = str(page_count)
            row["nonempty_pages"] = str(quality.nonempty_pages)
            row["page_text_ratio"] = f"{quality.page_text_ratio:.4f}"
            row["character_count"] = str(quality.character_count)
            row["word_count"] = str(quality.word_count)
            row["replacement_character_count"] = str(quality.replacement_character_count)
            row["quality_status"] = quality.quality_status
            row["title_match_status"] = title_match
            row["indexing_status"] = quality.indexing_status
            row["reason"] = "OCR (Tesseract, 200 DPI): " + quality.reason
            if quality.quality_status == "TEXT_READY":
                counts["text_ready"] += 1
            else:
                counts["still_ocr_required"] += 1
        except Exception as exc:  # noqa: BLE001 - per-document resilience
            counts["failed"] += 1
            row["quality_status"] = "FAILED"
            row["reason"] = f"OCR failed: {exc}"

    _rewrite_manifest(manifest_path, rows)
    print(
        f"[part {part}] done: {counts['processed']} processed, "
        f"{counts['text_ready']} TEXT_READY, {counts['still_ocr_required']} still OCR_REQUIRED, "
        f"{counts['failed']} failed, {counts['pages_ocrd']} pages OCRd."
    )
    return counts


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")
    import argparse

    parser = argparse.ArgumentParser(description="OCR Balochistan Code PDFs in deterministic parts")
    parser.add_argument("--part", type=int, required=True, help="1-based part number")
    parser.add_argument("--parts", type=int, default=DEFAULT_PARTS, help="Total parts (default 20)")
    args = parser.parse_args()
    counts = ocr_balochistan_part(args.part, args.parts)
    print(counts)


if __name__ == "__main__":
    main()