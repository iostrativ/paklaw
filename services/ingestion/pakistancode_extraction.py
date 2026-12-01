"""Extract and quality-check downloaded Pakistan Code PDFs without OCR."""

from __future__ import annotations

import csv
import hashlib
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import fitz


EXTRACTION_FIELDS = (
    "filename",
    "sha256",
    "titles",
    "pdf_urls",
    "landing_urls",
    "txt_path",
    "extracted_at",
    "page_count",
    "nonempty_pages",
    "page_text_ratio",
    "character_count",
    "word_count",
    "replacement_character_count",
    "quality_status",
    "title_match_status",
    "indexing_status",
    "reason",
)


@dataclass(frozen=True)
class QualityResult:
    nonempty_pages: int
    page_text_ratio: float
    character_count: int
    word_count: int
    replacement_character_count: int
    quality_status: str
    indexing_status: str
    reason: str


def assess_text_quality(page_texts: list[str]) -> QualityResult:
    page_count = len(page_texts)
    nonempty_pages = sum(bool(text.strip()) for text in page_texts)
    page_text_ratio = nonempty_pages / page_count if page_count else 0.0
    text = "\n".join(page_texts)
    character_count = len(text.strip())
    word_count = len(text.split())
    replacement_character_count = text.count("\ufffd")
    replacement_ratio = replacement_character_count / max(character_count, 1)
    normalized_text = re.sub(r"[^a-z]+", " ", text.casefold()).strip()

    if normalized_text == "this law has been repealed":
        return QualityResult(
            nonempty_pages=nonempty_pages,
            page_text_ratio=page_text_ratio,
            character_count=character_count,
            word_count=word_count,
            replacement_character_count=replacement_character_count,
            quality_status="REPEALED_NOTICE",
            indexing_status="NOT_INDEXED",
            reason="PDF contains only the explicit notice 'This law has been repealed'; "
            "it is not the text of the law.",
        )

    reasons = []
    if word_count < 100:
        reasons.append(f"only {word_count} extracted words (minimum 100 for staging readiness)")
    if character_count < 500:
        reasons.append(f"only {character_count} extracted characters (minimum 500)")
    if page_text_ratio < 0.5:
        reasons.append(f"text found on {page_text_ratio:.0%} of pages (minimum 50%)")
    if replacement_ratio > 0.01:
        reasons.append(f"{replacement_ratio:.1%} replacement characters in extracted text")

    if reasons:
        return QualityResult(
            nonempty_pages=nonempty_pages,
            page_text_ratio=page_text_ratio,
            character_count=character_count,
            word_count=word_count,
            replacement_character_count=replacement_character_count,
            quality_status="OCR_REQUIRED",
            indexing_status="NOT_INDEXED",
            reason="Low-quality or incomplete text extraction; review the PDF and OCR need. "
            + "; ".join(reasons),
        )

    return QualityResult(
        nonempty_pages=nonempty_pages,
        page_text_ratio=page_text_ratio,
        character_count=character_count,
        word_count=word_count,
        replacement_character_count=replacement_character_count,
        quality_status="TEXT_READY",
        indexing_status="NOT_INDEXED",
        reason="Text extraction passed the mechanical quality gate; legal status and content "
        "still require review before indexing.",
    )


def assess_title_match(titles: set[str], text: str, quality_status: str) -> str:
    if quality_status == "REPEALED_NOTICE":
        return "NOT_APPLICABLE"
    normalized_text = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    if not normalized_text:
        return "UNVERIFIABLE"
    for title in titles:
        base_title = re.split(r"\s*\(", title, maxsplit=1)[0].strip()
        normalized_title = " ".join(re.findall(r"[a-z0-9]+", base_title.casefold()))
        if normalized_title and normalized_title in normalized_text:
            return "MATCHED"
    return "REVIEW_REQUIRED"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".extract-", dir=str(path.parent))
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


def _prepare_manifest(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("w", encoding="utf-8", newline="") as target:
            csv.DictWriter(target, fieldnames=EXTRACTION_FIELDS).writeheader()
        return

    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames == list(EXTRACTION_FIELDS):
            return
        old_rows = list(reader)
    fd, temp_name = tempfile.mkstemp(prefix=".extracted-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=EXTRACTION_FIELDS)
            writer.writeheader()
            for row in old_rows:
                writer.writerow({field: row.get(field, "") for field in EXTRACTION_FIELDS})
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def _load_download_metadata(path: Path) -> dict[str, dict[str, set[str]]]:
    grouped: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"hashes": set(), "titles": set(), "pdf_urls": set(), "landing_urls": set()}
    )
    if not path.is_file():
        raise FileNotFoundError(f"Download manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            filename = row.get("filename", "")
            if not filename or row.get("status") != "DOWNLOADED":
                continue
            item = grouped[filename]
            if row.get("sha256"):
                item["hashes"].add(row["sha256"])
            if row.get("title"):
                item["titles"].add(row["title"])
            if row.get("url"):
                item["pdf_urls"].add(row["url"])
            if row.get("landing_url"):
                item["landing_urls"].add(row["landing_url"])
    return grouped


def _append_row(path: Path, row: dict[str, object]) -> None:
    with path.open("a", encoding="utf-8", newline="") as target:
        csv.DictWriter(target, fieldnames=EXTRACTION_FIELDS).writerow(row)
        target.flush()
        os.fsync(target.fileno())


def extract_pakistancode_pdfs(
    raw_dir: Path = Path("data/raw/pakistancode"),
    output_dir: Path = Path("data/extracted/pakistancode"),
    manifest_path: Path = Path("data/manifests/extracted.csv"),
    downloads_manifest: Path = Path("data/manifests/downloads.csv"),
    limit: int | None = None,
) -> dict[str, int]:
    """Extract unique PDFs to staging and append per-file quality results."""
    pdfs = sorted(raw_dir.glob("*.pdf"))
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be greater than zero.")
        pdfs = pdfs[:limit]
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"Pakistan Code PDF directory not found: {raw_dir}")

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
            print(f"Extracting Pakistan Code PDF {index}/{len(pdfs)}")

        source = metadata.get(pdf_path.name)
        if source is None or not source["hashes"]:
            counts["missing_metadata"] += 1
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name,
                    "",
                    source or {},
                    "",
                    0,
                    None,
                    "FAILED",
                    "UNVERIFIABLE",
                    "NOT_INDEXED",
                    "No successful download record with checksum exists.",
                ),
            )
            continue
        if len(source["hashes"]) != 1:
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name,
                    "",
                    source,
                    "",
                    0,
                    None,
                    "FAILED",
                    "UNVERIFIABLE",
                    "NOT_INDEXED",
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
                source["titles"],
                text,
                quality.quality_status,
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
                    pdf_path.name,
                    actual_hash,
                    source,
                    str(text_path),
                    page_count,
                    quality,
                    quality.quality_status,
                    title_match_status,
                    quality.indexing_status,
                    quality.reason,
                ),
            )
        except (OSError, RuntimeError, ValueError, fitz.FileDataError) as exc:
            counts["failed"] += 1
            _append_row(
                manifest_path,
                _manifest_row(
                    pdf_path.name,
                    expected_hash,
                    source,
                    "",
                    0,
                    None,
                    "FAILED",
                    "UNVERIFIABLE",
                    "NOT_INDEXED",
                    str(exc),
                ),
            )

    return counts


def _manifest_row(
    filename: str,
    checksum: str,
    source: dict[str, set[str]],
    text_path: str,
    page_count: int,
    quality: QualityResult | None,
    quality_status: str,
    title_match_status: str,
    indexing_status: str,
    reason: str,
) -> dict[str, object]:
    return {
        "filename": filename,
        "sha256": checksum,
        "titles": " | ".join(sorted(source.get("titles", set()))),
        "pdf_urls": " | ".join(sorted(source.get("pdf_urls", set()))),
        "landing_urls": " | ".join(sorted(source.get("landing_urls", set()))),
        "txt_path": text_path,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "page_count": page_count,
        "nonempty_pages": quality.nonempty_pages if quality else 0,
        "page_text_ratio": f"{quality.page_text_ratio:.4f}" if quality else "",
        "character_count": quality.character_count if quality else 0,
        "word_count": quality.word_count if quality else 0,
        "replacement_character_count": quality.replacement_character_count if quality else 0,
        "quality_status": quality_status,
        "title_match_status": title_match_status,
        "indexing_status": indexing_status,
        "reason": reason,
    }
