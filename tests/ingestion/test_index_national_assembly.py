import csv
import hashlib
import json

import pytest

from services.ingestion.index_national_assembly import (
    _contextualize_amendment,
    _contextualize_procedural_rules,
    select_national_assembly_amendments,
    select_national_assembly_publications,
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


def test_select_national_assembly_publications_skips_quarantined_sources(tmp_path):
    raw_dir = tmp_path / "raw"
    extracted_dir = tmp_path / "extracted"
    raw_dir.mkdir()
    extracted_dir.mkdir()
    eligible_content = b"%PDF-1.7 verified rules"
    quarantined_content = b"%PDF-1.7 review required"
    eligible_hash = hashlib.sha256(eligible_content).hexdigest()
    quarantined_hash = hashlib.sha256(quarantined_content).hexdigest()
    (raw_dir / "rules.pdf").write_bytes(eligible_content)
    (raw_dir / "committee.pdf").write_bytes(quarantined_content)
    (extracted_dir / "rules.txt").write_text(
        "1. Short title and commencement.\n",
        encoding="utf-8",
    )
    (extracted_dir / "committee.txt").write_text(
        "1. Short title and commencement.\n",
        encoding="utf-8",
    )

    sources = tmp_path / "sources.jsonl"
    sources.write_text(
        "\n".join(json.dumps(item) for item in [
            {
                "title": "National Assembly Rules, 2026",
                "institution": "National Assembly of Pakistan",
                "pdf_url": "https://www.na.gov.pk/uploads/documents/rules.pdf",
                "filename": "rules.pdf",
                "sha256": eligible_hash,
                "acquisition_status": "DOWNLOADED",
                "legal_status": "NATIONAL_ASSEMBLY_PROCEDURAL_RULES",
                "retrieved_at": "2026-12-01T10:00:00+00:00",
            },
            {
                "title": "Committee Rules, 2020",
                "institution": "National Assembly of Pakistan",
                "pdf_url": "https://www.na.gov.pk/uploads/documents/committee.pdf",
                "filename": "committee.pdf",
                "sha256": quarantined_hash,
                "acquisition_status": "DOWNLOADED",
                "legal_status": "NATIONAL_ASSEMBLY_COMMITTEE_RULES",
            },
        ]) + "\n",
        encoding="utf-8",
    )
    extraction = tmp_path / "extracted.csv"
    with extraction.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["filename", "quality_status", "title_match_status", "indexing_status"],
        )
        writer.writeheader()
        writer.writerow({
            "filename": "rules.pdf",
            "quality_status": "TEXT_READY",
            "title_match_status": "MATCHED",
            "indexing_status": "NOT_INDEXED",
        })
        writer.writerow({
            "filename": "committee.pdf",
            "quality_status": "TEXT_READY",
            "title_match_status": "MATCHED",
            "indexing_status": "SOURCE_REVIEW_REQUIRED",
        })

    records = select_national_assembly_publications(
        sources_manifest=sources,
        extraction_manifest=extraction,
        raw_dir=raw_dir,
        extracted_dir=extracted_dir,
    )

    assert [record.filename for record in records] == ["rules.pdf"]
    assert records[0].document_type == "rules"


def test_procedural_rules_use_rule_ids_and_citation_labels():
    provision = Provision(
        provision_id="pakistancode:example:section:2",
        heading="Definitions",
        text="2. Definitions.",
        chunks=("Example Rules\nSection 2: Definitions\n2. Definitions.",),
    )

    result = _contextualize_procedural_rules("Example Rules, 2026", [provision])

    assert result[0].provision_id == "national-assembly:example-rules-2026:rule:2"
    assert result[0].chunks == ("Example Rules\nRule 2: Definitions\n2. Definitions.",)
