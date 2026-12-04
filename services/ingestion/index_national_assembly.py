"""Index National Assembly Gazette amendments and reviewed publications."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from services.ingestion.index_pakistancode import (
    Provision,
    SourceRecord,
    _database_connection,
    _embed_provisions,
    _ensure_source,
    _existing_version_status,
    _index_source,
    _load_rows,
    _parse_datetime,
    _set_indexing_status,
    parse_provisions,
)


NATIONAL_ASSEMBLY_HOME = "https://www.na.gov.pk/en/acts.php"
AMENDMENT_CONTEXT = (
    "Official Gazette amendment instrument; this is not a consolidated version of "
    "the principal Act. Commencement and the current consolidated wording have not "
    "been independently verified."
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _contextualize_amendment(
    title: str,
    provisions: Sequence[Provision],
) -> List[Provision]:
    context = AMENDMENT_CONTEXT
    territorial_extent = None
    if "code of criminal procedure (amendment) act, 2026" in title.casefold():
        territorial_extent = "Islamabad Capital Territory only."
        context = f"{territorial_extent} {context}"

    return [
        Provision(
            provision_id=provision.provision_id,
            heading=provision.heading,
            text=provision.text,
            chunks=tuple(f"{context}\n{chunk}" for chunk in provision.chunks),
        )
        for provision in provisions
    ]


def select_national_assembly_amendments(
    sources_manifest: Path = Path("data/manifests/sources.jsonl"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    raw_dir: Path = Path("data/raw/national_assembly"),
    extracted_dir: Path = Path("data/extracted/national_assembly"),
) -> List[SourceRecord]:
    """Select checksum-verified amendment PDFs with reviewed text extraction."""
    extracted = {
        row.get("filename", ""): row
        for row in _load_rows(extraction_manifest)
    }
    if not sources_manifest.is_file():
        raise FileNotFoundError(f"Source manifest not found: {sources_manifest}")

    selected = {}
    with sources_manifest.open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            metadata = json.loads(line)
            if (
                metadata.get("institution") != "National Assembly of Pakistan"
                or metadata.get("acquisition_status") != "DOWNLOADED"
                or not metadata.get("legal_status", "").startswith(
                    "AMENDMENT_ACT_PUBLISHED_ON_NA_ACTS_LIST"
                )
            ):
                continue

            title = metadata.get("title", "").strip()
            filename = metadata.get("filename", "").strip()
            checksum = metadata.get("sha256", "").strip().lower()
            source_url = metadata.get("pdf_url", "").strip()
            if not title or not filename or Path(filename).name != filename:
                raise ValueError(f"Invalid amendment metadata on source-manifest line {line_number}.")
            if not re.fullmatch(r"[a-f0-9]{64}", checksum):
                raise ValueError(f"Invalid SHA-256 for National Assembly PDF {filename}.")
            if urlparse(source_url).hostname not in {"na.gov.pk", "www.na.gov.pk"}:
                raise ValueError(f"Unexpected official-source URL for {filename}: {source_url}")

            pdf_path = raw_dir / filename
            text_path = extracted_dir / f"{Path(filename).stem}.txt"
            extraction = extracted.get(filename)
            if not pdf_path.is_file() or not text_path.is_file():
                raise FileNotFoundError(f"Required source files are missing for {filename}.")
            if not extraction or extraction.get("quality_status") != "TEXT_READY":
                raise RuntimeError(f"National Assembly amendment text is not TEXT_READY: {filename}.")
            actual_checksum = _sha256_file(pdf_path)
            if actual_checksum != checksum:
                raise ValueError(f"SHA-256 mismatch for National Assembly PDF {filename}.")

            territorial_extent = None
            if "code of criminal procedure (amendment) act, 2026" in title.casefold():
                territorial_extent = "Islamabad Capital Territory"

            selected[filename] = SourceRecord(
                title=title,
                filename=filename,
                checksum=checksum,
                source_url=source_url,
                retrieved_at=_parse_datetime(metadata.get("retrieved_at", "")),
                repealed=False,
                pdf_path=pdf_path,
                text_path=text_path,
                institution="National Assembly of Pakistan",
                source_homepage=NATIONAL_ASSEMBLY_HOME,
                territorial_extent=territorial_extent,
                extraction_confidence=0.65,
            )
    return sorted(selected.values(), key=lambda record: record.title.casefold())


def _contextualize_procedural_rules(
    title: str,
    provisions: Sequence[Provision],
) -> List[Provision]:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    contextualized = []
    for provision in provisions:
        if provision.provision_id.endswith(":schedule"):
            provision_id = f"national-assembly:{slug}:schedule"
        else:
            match = re.search(r":section:([^:]+)$", provision.provision_id)
            if not match:
                raise ValueError(f"Unexpected provision ID for procedural rules: {provision.provision_id}")
            number = match.group(1)
            provision_id = f"national-assembly:{slug}:rule:{number}"
        chunks = tuple(
            re.sub(r"\bSection (?=[\dA-Za-z]+:)", "Rule ", chunk, count=1)
            for chunk in provision.chunks
        )
        contextualized.append(Provision(
            provision_id=provision_id,
            heading=provision.heading,
            text=provision.text,
            chunks=chunks,
        ))
    return contextualized


def select_national_assembly_publications(
    sources_manifest: Path = Path("data/manifests/sources.jsonl"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    raw_dir: Path = Path("data/raw/national_assembly"),
    extracted_dir: Path = Path("data/extracted/national_assembly"),
) -> List[SourceRecord]:
    """Select reviewed, checksum-verified National Assembly publications."""
    extracted = {
        row.get("filename", ""): row
        for row in _load_rows(extraction_manifest)
    }
    if not sources_manifest.is_file():
        raise FileNotFoundError(f"Source manifest not found: {sources_manifest}")

    selected = {}
    with sources_manifest.open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            metadata = json.loads(line)
            legal_status = metadata.get("legal_status", "")
            if (
                metadata.get("institution") != "National Assembly of Pakistan"
                or metadata.get("acquisition_status") != "DOWNLOADED"
                or not legal_status.startswith("NATIONAL_ASSEMBLY_")
            ):
                continue

            title = metadata.get("title", "").strip()
            filename = metadata.get("filename", "").strip()
            checksum = metadata.get("sha256", "").strip().lower()
            source_url = metadata.get("pdf_url", "").strip()
            if not title or not filename or Path(filename).name != filename:
                raise ValueError(f"Invalid publication metadata on source-manifest line {line_number}.")
            if not re.fullmatch(r"[a-f0-9]{64}", checksum):
                raise ValueError(f"Invalid SHA-256 for National Assembly PDF {filename}.")
            if urlparse(source_url).hostname not in {"na.gov.pk", "www.na.gov.pk"}:
                raise ValueError(f"Unexpected official-source URL for {filename}: {source_url}")

            extraction = extracted.get(filename)
            if (
                not extraction
                or extraction.get("quality_status") != "TEXT_READY"
                or extraction.get("title_match_status") != "MATCHED"
                or extraction.get("indexing_status") in {
                    "PARSER_REVIEW_REQUIRED",
                    "SOURCE_REVIEW_REQUIRED",
                }
            ):
                continue

            pdf_path = raw_dir / filename
            text_path = extracted_dir / f"{Path(filename).stem}.txt"
            if not pdf_path.is_file() or not text_path.is_file():
                raise FileNotFoundError(f"Required source files are missing for {filename}.")
            actual_checksum = _sha256_file(pdf_path)
            if actual_checksum != checksum:
                raise ValueError(f"SHA-256 mismatch for National Assembly PDF {filename}.")

            document_type = "rules" if "RULES" in legal_status else "statute"
            selected[filename] = SourceRecord(
                title=title,
                filename=filename,
                checksum=checksum,
                source_url=source_url,
                retrieved_at=_parse_datetime(metadata.get("retrieved_at", "")),
                repealed=False,
                pdf_path=pdf_path,
                text_path=text_path,
                institution="National Assembly of Pakistan",
                source_homepage=NATIONAL_ASSEMBLY_HOME,
                extraction_confidence=0.75,
                document_type=document_type,
            )
    return sorted(selected.values(), key=lambda record: record.title.casefold())


def index_national_assembly_amendments(
    dry_run: bool = False,
    sources_manifest: Path = Path("data/manifests/sources.jsonl"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    raw_dir: Path = Path("data/raw/national_assembly"),
    extracted_dir: Path = Path("data/extracted/national_assembly"),
) -> dict:
    records = select_national_assembly_amendments(
        sources_manifest=sources_manifest,
        extraction_manifest=extraction_manifest,
        raw_dir=raw_dir,
        extracted_dir=extracted_dir,
    )
    if not records:
        raise RuntimeError("No National Assembly Gazette amendment records were found.")

    parsed: List[Tuple[SourceRecord, List[Provision]]] = []
    counts = {
        "eligible": len(records),
        "selected": 0,
        "indexed": 0,
        "already_indexed": 0,
        "provisions": 0,
        "chunks": 0,
    }
    for record in records:
        provisions = parse_provisions(
            record.text_path.read_text(encoding="utf-8"),
            record.title,
        )
        if not provisions:
            raise RuntimeError(
                f"No numbered amendment clauses were parsed from {record.filename}."
            )
        provisions = _contextualize_amendment(record.title, provisions)
        parsed.append((record, provisions))
        counts["provisions"] += len(provisions)
        counts["chunks"] += sum(len(provision.chunks) for provision in provisions)

    counts["selected"] = len(parsed)
    if dry_run:
        print(
            f"Dry run: {counts['eligible']} verified amendments; "
            f"{counts['provisions']} clauses, {counts['chunks']} chunks."
        )
        for record, provisions in parsed:
            print(f"{record.title}: {len(provisions)} clauses")
        return counts


    from dotenv import load_dotenv

    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")
    connection = _database_connection()
    try:
        cursor = connection.cursor()
        try:
            source_id = _ensure_source(
                cursor,
                "National Assembly of Pakistan",
                NATIONAL_ASSEMBLY_HOME,
            )
            connection.commit()
        finally:
            cursor.close()

        for index, (record, provisions) in enumerate(parsed, 1):
            status = _existing_version_status(connection, record)
            if status == "already_indexed":
                counts["already_indexed"] += 1
            else:
                print(f"Embedding and indexing {index}/{len(parsed)}: {record.title}")
                flat_chunks, vectors = _embed_provisions(
                    provisions,
                    base_url,
                    api_key,
                    model,
                )
                status = _index_source(
                    connection,
                    source_id,
                    record,
                    provisions,
                    flat_chunks,
                    vectors,
                )
                counts[status] += 1

            if record.territorial_extent:
                cursor = connection.cursor()
                try:
                    cursor.execute(
                        """UPDATE documents SET territorial_extent = %s
                           WHERE source_id = %s AND title = %s""",
                        (record.territorial_extent, source_id, record.title),
                    )
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
                finally:
                    cursor.close()

            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "INDEXED",
                "Indexed as a separate official Gazette amendment; not consolidated "
                "into the principal Act. Current legal effect remains under review.",
            )
            print(f"  {status}: {len(provisions)} clauses")
    finally:
        connection.close()
    return counts


def index_national_assembly_publications(
    dry_run: bool = False,
    sources_manifest: Path = Path("data/manifests/sources.jsonl"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    raw_dir: Path = Path("data/raw/national_assembly"),
    extracted_dir: Path = Path("data/extracted/national_assembly"),
) -> dict:
    records = select_national_assembly_publications(
        sources_manifest=sources_manifest,
        extraction_manifest=extraction_manifest,
        raw_dir=raw_dir,
        extracted_dir=extracted_dir,
    )
    if not records:
        raise RuntimeError("No reviewed National Assembly publication records were found.")

    parsed = []
    for record in records:
        provisions = parse_provisions(
            record.text_path.read_text(encoding="utf-8"),
            record.title,
        )
        if not provisions:
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "PARSER_REVIEW_REQUIRED",
                "No numbered provisions were detected; skipped to avoid incomplete or fabricated citations.",
            )
            continue
        if record.document_type == "rules":
            provisions = _contextualize_procedural_rules(record.title, provisions)
        parsed.append((record, provisions))

    counts = {
        "eligible": len(records),
        "selected": len(parsed),
        "indexed": 0,
        "already_indexed": 0,
        "provisions": sum(len(provisions) for _, provisions in parsed),
        "chunks": sum(
            len(provision.chunks)
            for _, provisions in parsed
            for provision in provisions
        ),
    }
    if dry_run:
        print(
            f"Dry run: {counts['eligible']} reviewed publications; "
            f"{counts['selected']} parseable documents, {counts['provisions']} provisions, "
            f"{counts['chunks']} chunks."
        )
        for record, provisions in parsed:
            print(f"{record.title}: {len(provisions)} provisions ({record.document_type})")
        return counts

    from dotenv import load_dotenv

    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")
    connection = _database_connection()
    try:
        cursor = connection.cursor()
        try:
            source_id = _ensure_source(
                cursor,
                "National Assembly of Pakistan",
                NATIONAL_ASSEMBLY_HOME,
            )
            connection.commit()
        finally:
            cursor.close()

        for index, (record, provisions) in enumerate(parsed, 1):
            status = _existing_version_status(connection, record)
            if status == "already_indexed":
                counts["already_indexed"] += 1
            else:
                print(f"Embedding and indexing {index}/{len(parsed)}: {record.title}")
                flat_chunks, vectors = _embed_provisions(
                    provisions,
                    base_url,
                    api_key,
                    model,
                )
                status = _index_source(
                    connection,
                    source_id,
                    record,
                    provisions,
                    flat_chunks,
                    vectors,
                )
                counts[status] += 1
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "INDEXED",
                "Indexed checksum-verified National Assembly text; legal force and currentness remain under review.",
            )
    finally:
        connection.close()
    return counts
