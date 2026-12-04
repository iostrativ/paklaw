import csv

from services.ingestion.index_punjabcode import PUNJAB_CODE_HOME, select_sources
from services.ingestion.index_pakistancode import parse_provisions


def test_select_sources_requires_verified_punjab_pdf_and_text(tmp_path):
    raw_dir = tmp_path / "raw"
    extracted_dir = tmp_path / "extracted"
    raw_dir.mkdir()
    extracted_dir.mkdir()
    filename = "example_act.pdf"
    (raw_dir / filename).write_bytes(b"%PDF-1.7")
    text_path = extracted_dir / "example_act.txt"
    text_path.write_text("1. Short title. The Act may be cited as the Example Act.", encoding="utf-8")

    downloads = tmp_path / "downloads.csv"
    with downloads.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(
            target,
            fieldnames=["url", "filename", "sha256", "downloaded_at", "status", "title", "landing_url"],
        )
        writer.writeheader()
        writer.writerow({
            "url": "https://punjabcode.punjab.gov.pk/uploads/articles/example_act.pdf",
            "filename": filename,
            "sha256": "abc123",
            "downloaded_at": "2026-01-02T03:04:05+00:00",
            "status": "DOWNLOADED",
            "title": "Example Act, 2025",
            "landing_url": PUNJAB_CODE_HOME + "en/show_article/example",
        })
        writer.writerow({
            "url": "https://www.pakistancode.gov.pk/pdffiles/example.pdf",
            "filename": "federal.pdf",
            "sha256": "fed123",
            "downloaded_at": "2026-01-02T03:04:05+00:00",
            "status": "DOWNLOADED",
            "title": "Federal Act, 2025",
            "landing_url": "https://www.pakistancode.gov.pk/alpha/example",
        })

    extracted = tmp_path / "extracted.csv"
    with extracted.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(
            target,
            fieldnames=[
                "filename", "sha256", "txt_path", "quality_status",
                "title_match_status", "indexing_status",
            ],
        )
        writer.writeheader()
        writer.writerow({
            "filename": filename,
            "sha256": "abc123",
            "txt_path": str(text_path),
            "quality_status": "TEXT_READY",
            "title_match_status": "MATCHED",
            "indexing_status": "NOT_INDEXED",
        })

    records = select_sources(downloads, extracted, raw_dir)

    assert len(records) == 1
    assert records[0].title == "Example Act, 2025"
    assert records[0].federal is False
    assert records[0].territorial_extent == "Punjab"


def test_punjab_provision_ids_use_a_separate_namespace():
    provisions = parse_provisions(
        "ACT NO. I OF 2025\n1. Short title.__ This Act may be called the Example Act.",
        "Example Act, 2025",
        source_namespace="punjabcode",
    )

    assert provisions[0].provision_id == "punjabcode:example-act-2025:section:1"
