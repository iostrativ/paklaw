"""KP Code indexing: index eligible KP laws with KP territorial scope."""
from __future__ import annotations

import csv
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from services.ingestion.index_pakistancode import (
    SourceRecord,
    _database_connection,
    _embed_provisions,
    _ensure_source,
    _existing_version_status,
    _index_source,
    _set_indexing_status,
    parse_provisions,
)


KP_CODE_HOME = "https://kpcode.kp.gov.pk/"


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required ingestion manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def select_sources(
    downloads_manifest: Path = Path("data/manifests/kp_downloads_converted.csv"),
    extraction_manifest: Path = Path("data/manifests/kp_extracted.csv"),
    raw_dir: Path = Path("data/raw/kpcode"),
) -> list[SourceRecord]:
    latest_downloads: dict[str, dict[str, str]] = {}
    for row in _read_rows(downloads_manifest):
        filename = row.get("filename", "")
        if filename and row.get("landing_url", "").startswith(KP_CODE_HOME):
            latest_downloads[filename] = row

    latest_extractions: dict[str, dict[str, str]] = {}
    for row in _read_rows(extraction_manifest):
        filename = row.get("filename", "")
        if filename:
            latest_extractions[filename] = row

    records: list[SourceRecord] = []
    for filename, download in latest_downloads.items():
        extraction = latest_extractions.get(filename)
        if (
            download.get("status") != "DOWNLOADED"
            or not extraction
            or extraction.get("quality_status") != "TEXT_READY"
            or extraction.get("title_match_status") != "MATCHED"
            or extraction.get("indexing_status") == "PARSER_REVIEW_REQUIRED"
        ):
            continue
        if extraction.get("sha256") != download.get("sha256"):
            continue
        pdf_path = raw_dir / filename
        text_path = Path(extraction.get("txt_path", ""))
        if not pdf_path.is_file() or not text_path.is_file():
            continue
        retrieved_at = datetime.fromisoformat(download["downloaded_at"].replace("Z", "+00:00"))
        records.append(
            SourceRecord(
                title=download["title"],
                filename=filename,
                checksum=download["sha256"],
                source_url=download["url"],
                retrieved_at=retrieved_at,
                repealed=False,
                pdf_path=pdf_path,
                text_path=text_path,
                institution="KP Code — Government of Khyber Pakhtunkhwa",
                source_homepage=KP_CODE_HOME,
                territorial_extent="Khyber Pakhtunkhwa",
                federal=False,
                extraction_confidence=0.75,
            )
        )
    return sorted(records, key=lambda record: record.filename.casefold())


def index_kpcode(
    dry_run: bool = False,
    limit: Optional[int] = None,
    downloads_manifest: Path = Path("data/manifests/kp_downloads_converted.csv"),
    extraction_manifest: Path = Path("data/manifests/kp_extracted.csv"),
    raw_dir: Path = Path("data/raw/kpcode"),
) -> dict[str, int]:
    records = select_sources(downloads_manifest, extraction_manifest, raw_dir)
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be greater than zero.")
        records = records[:limit]
    if not records:
        raise RuntimeError("No eligible KP Code text records were found.")

    parsed = []
    parse_failures = []
    for record in records:
        provisions = parse_provisions(
            record.text_path.read_text(encoding="utf-8"),
            record.title,
            source_namespace="kpcode",
        )
        if provisions:
            parsed.append((record, provisions))
        else:
            parse_failures.append(record)

    counts = {
        "eligible": len(records),
        "selected": len(parsed),
        "indexed": 0,
        "already_indexed": 0,
        "provisions": sum(len(provisions) for _, provisions in parsed),
        "chunks": sum(
            len(provision.chunks) for _, provisions in parsed for provision in provisions
        ),
        "parse_review_required": len(parse_failures),
    }

    if dry_run:
        for record in parse_failures[:10]:
            print(f"Parser review required: {record.title} ({record.filename})")
        print(
            f"KP Code dry run: {counts['eligible']} eligible PDFs; "
            f"{counts['selected']} parseable documents, {counts['provisions']} provisions, "
            f"{counts['chunks']} chunks; {counts['parse_review_required']} require parser review."
        )
        return counts

    from dotenv import load_dotenv

    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")
    connection = _database_connection()
    try:
        for record in parse_failures:
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "PARSER_REVIEW_REQUIRED",
                "No numbered provisions were detected; held out to avoid incomplete or fabricated citations.",
            )
        cursor = connection.cursor()
        try:
            source_id = _ensure_source(
                cursor,
                institution="KP Code — Government of Khyber Pakhtunkhwa",
                homepage=KP_CODE_HOME,
            )
            connection.commit()
        finally:
            cursor.close()

        for index, (record, provisions) in enumerate(parsed, 1):
            existing_status = _existing_version_status(connection, record)
            if existing_status == "already_indexed":
                counts["already_indexed"] += 1
                _set_indexing_status(
                    extraction_manifest,
                    record.filename,
                    "INDEXED",
                    "Already indexed from KP Code; source currentness has not been independently verified.",
                )
                continue
            print(f"Embedding and indexing KP Code {index}/{len(parsed)}: {record.title}")
            flat_chunks, vectors = _embed_provisions(provisions, base_url, api_key, model)
            status = _index_source(connection, source_id, record, provisions, flat_chunks, vectors)
            counts[status] = counts.get(status, 0) + 1
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "INDEXED",
                "Indexed from KP Code; source currentness and legal force have not been independently verified.",
            )
    finally:
        connection.close()
    return counts