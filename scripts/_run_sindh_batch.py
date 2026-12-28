"""One-off runner: index a slice of the Sindh eligible list, skipping checksum
duplicates already present in the DB under a different title.

Usage: python scripts/_run_sindh_batch.py <offset> <limit>
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from services.ingestion.index_sindhcode import select_sources, SINDH_CODE_HOME
from services.ingestion.index_pakistancode import (
    _database_connection,
    _embed_provisions,
    _ensure_source,
    _index_source,
    _set_indexing_status,
    parse_provisions,
)

EXTRACTION_MANIFEST = Path("data/manifests/sindh_extracted.csv")


def _db_title_for_checksum(connection, checksum: str):
    cursor = connection.cursor()
    try:
        cursor.execute(
            """SELECT d.title FROM document_versions dv
               JOIN documents d ON d.id = dv.document_id
               WHERE dv.checksum = %s ORDER BY dv.id LIMIT 1""",
            (checksum,),
        )
        row = cursor.fetchone()
        return row[0] if row else None
    finally:
        cursor.close()


def main() -> None:
    offset = int(sys.argv[1])
    limit = int(sys.argv[2])
    records = select_sources()[offset : offset + limit]
    if not records:
        raise RuntimeError("No records in slice.")

    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")

    parsed = []
    skipped_dup = []
    parse_failures = []
    for record in records:
        provisions = parse_provisions(
            record.text_path.read_text(encoding="utf-8"),
            record.title,
            source_namespace="sindhcode",
        )
        if provisions:
            parsed.append((record, provisions))
        else:
            parse_failures.append(record)

    connection = _database_connection()
    try:
        cursor = connection.cursor()
        try:
            source_id = _ensure_source(
                cursor,
                institution="Sindh Code — Government of Sindh",
                homepage=SINDH_CODE_HOME,
            )
            connection.commit()
        finally:
            cursor.close()

        indexed = 0
        already = 0
        provisions_total = 0
        chunks_total = 0
        for record, provisions in parsed:
            db_title = _db_title_for_checksum(connection, record.checksum)
            if db_title is not None and db_title != record.title:
                skipped_dup.append((record, db_title))
                _set_indexing_status(
                    EXTRACTION_MANIFEST,
                    record.filename,
                    "INDEXED",
                    f"Duplicate of '{db_title}' already indexed (same checksum); skipped to avoid duplicate document.",
                )
                continue
            flat_chunks, vectors = _embed_provisions(provisions, base_url, api_key, model)
            status = _index_source(connection, source_id, record, provisions, flat_chunks, vectors)
            if status == "already_indexed":
                already += 1
            else:
                indexed += 1
            provisions_total += len(provisions)
            chunks_total += sum(len(p.chunks) for p in provisions)
            _set_indexing_status(
                EXTRACTION_MANIFEST,
                record.filename,
                "INDEXED",
                "Indexed from Sindh Code; source currentness and legal force have not been independently verified.",
            )

        for record in parse_failures:
            _set_indexing_status(
                EXTRACTION_MANIFEST,
                record.filename,
                "PARSER_REVIEW_REQUIRED",
                "No numbered provisions were detected; held out to avoid incomplete or fabricated citations.",
            )

        print(f"SLICE offset={offset} limit={limit}")
        print(f"  parsed: {len(parsed)}  parse_failures: {len(parse_failures)}")
        print(f"  indexed: {indexed}  already_indexed: {already}  skipped_duplicate: {len(skipped_dup)}")
        print(f"  provisions: {provisions_total}  chunks: {chunks_total}")
        for record, db_title in skipped_dup:
            print(f"  DUP: {record.filename[:55]} -> DB title: {db_title[:60]}")
        for record in parse_failures:
            print(f"  PARSE_REVIEW: {record.title[:60]}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()