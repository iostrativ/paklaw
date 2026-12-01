import csv
import hashlib
import json

import pytest

from services.ingestion.index_national_assembly import (
    _contextualize_amendment,
    select_national_assembly_amendments,
)
from services.ingestion.index_pakistancode import Provision


def test_select_national_assembly_amendment_checks_source_and_checksum(tmp_path):
    raw_dir = tmp_path / "raw"
    extracted_dir = tmp_path / "extracted"
    raw_dir.mkdir()
    extracted_dir.mkdir()
    filename = "amendment.pdf"
    pdf_content = b"%PDF-1.7 official gazette"
    checksum = hashlib.sha256(pdf_content).hexdigest()
    (raw_dir / filename).write_bytes(pdf_content)
    (extracted_dir / "amendment.txt").write_text(
        "ACT NO. I OF 2026\n1. Short title.\n",
        encoding="utf-8",
    )

    sources = tmp_path / "sources.jsonl"
    sources.write_text(
        json.dumps({
            "title": "The Example Amendment Act, 2026",
            "institution": "National Assembly of Pakistan",
            "landing_url": "https://www.na.gov.pk/en/acts.php",
            "pdf_url": "https://www.na.gov.pk/uploads/documents/amendment.pdf",
            "filename": filename,
            "sha256": checksum,
            "acquisition_status": "DOWNLOADED",
            "legal_status": "AMENDMENT_ACT_PUBLISHED_ON_NA_ACTS_LIST",
            "retrieved_at": "2026-12-01T10:00:00+00:00",
        }) + "\n",
        encoding="utf-8",
    )
    extraction = tmp_path / "extracted.csv"
    with extraction.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["filename", "quality_status"])
        writer.writeheader()
        writer.writerow({"filename": filename, "quality_status": "TEXT_READY"})

    records = select_national_assembly_amendments(
        sources_manifest=sources,
        extraction_manifest=extraction,
        raw_dir=raw_dir,
        extracted_dir=extracted_dir,
    )

    assert len(records) == 1
    assert records[0].title == "The Example Amendment Act, 2026"
    assert records[0].institution == "National Assembly of Pakistan"
    assert records[0].checksum == checksum


def test_select_national_assembly_amendment_rejects_checksum_mismatch(tmp_path):
    raw_dir = tmp_path / "raw"
    extracted_dir = tmp_path / "extracted"
    raw_dir.mkdir()
    extracted_dir.mkdir()
    (raw_dir / "amendment.pdf").write_bytes(b"%PDF-1.7 changed")
    (extracted_dir / "amendment.txt").write_text("1. Short title.", encoding="utf-8")
    sources = tmp_path / "sources.jsonl"
    sources.write_text(
        json.dumps({
            "title": "The Example Amendment Act, 2026",
            "institution": "National Assembly of Pakistan",
            "pdf_url": "https://www.na.gov.pk/uploads/documents/amendment.pdf",
            "filename": "amendment.pdf",
            "sha256": "a" * 64,
            "acquisition_status": "DOWNLOADED",
            "legal_status": "AMENDMENT_ACT_PUBLISHED_ON_NA_ACTS_LIST",
        }) + "\n",
        encoding="utf-8",
    )
    extraction = tmp_path / "extracted.csv"
    with extraction.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["filename", "quality_status"])
        writer.writeheader()
        writer.writerow({"filename": "amendment.pdf", "quality_status": "TEXT_READY"})

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        select_national_assembly_amendments(
            sources_manifest=sources,
            extraction_manifest=extraction,
            raw_dir=raw_dir,
            extracted_dir=extracted_dir,
        )


def test_amendment_chunks_preserve_territorial_scope():
    provision = Provision(
        provision_id="example:section:2",
        heading="Amendment",
        text="Amended text",
        chunks=("Example amendment text",),
    )

    scoped = _contextualize_amendment(
        "The Code of Criminal Procedure (Amendment) Act, 2026 (Act No. XXXVI of 2026)",
        [provision],
    )

    assert len(scoped) == 1
    assert "Islamabad Capital Territory only" in scoped[0].chunks[0]
    assert "not a consolidated version" in scoped[0].chunks[0]
