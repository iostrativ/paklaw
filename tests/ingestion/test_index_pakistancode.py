import csv
import os

import requests

from services.ingestion.index_pakistancode import (
    _set_indexing_status,
    embedding_vectors,
    parse_provisions,
    select_sources,
)


def test_manifest_status_replace_retries_transient_permission_error(tmp_path, monkeypatch):
    manifest = tmp_path / "extracted.csv"
    with manifest.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["filename", "indexing_status", "reason"])
        writer.writeheader()
        writer.writerow({"filename": "law.pdf", "indexing_status": "NOT_INDEXED", "reason": ""})

    original_replace = os.replace
    calls = []
    delays = []

    def replace_with_transient_lock(source, destination):
        calls.append((source, destination))
        if len(calls) == 1:
            raise PermissionError("temporary file lock")
        original_replace(source, destination)

    monkeypatch.setattr("services.ingestion.index_pakistancode.os.replace", replace_with_transient_lock)
    monkeypatch.setattr("services.ingestion.index_pakistancode.time.sleep", delays.append)

    _set_indexing_status(manifest, "law.pdf", "INDEXED", "Ready")

    with manifest.open(newline="", encoding="utf-8") as file:
        row = next(csv.DictReader(file))
    assert len(calls) == 2
    assert delays == [0.1]
    assert row["indexing_status"] == "INDEXED"
    assert row["reason"] == "Ready"


def test_embedding_vectors_retries_transient_gateway_errors(monkeypatch):
    responses = [502, 200]
    delays = []
    calls = []

    class Response:
        def __init__(self, status_code):
            self.status_code = status_code
            self.headers = {}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return {"data": [{"index": 0, "embedding": [0.25] * 2000}]}

    def post(*args, **kwargs):
        calls.append((args, kwargs))
        return Response(responses.pop(0))

    monkeypatch.setattr("services.ingestion.index_pakistancode.requests.post", post)
    monkeypatch.setattr("services.ingestion.index_pakistancode.time.sleep", delays.append)

    vectors = embedding_vectors(["question"], "https://example.test/v1", "key", "model")

    assert len(calls) == 2
    assert delays == [1]
    assert vectors == [[0.25] * 2000]


def test_parse_provisions_skips_contents_and_uses_statutory_body():
    text = """CONTENTS
1.
Short title
2.
Definitions
ACT NO. I OF 2020
1. Short title.__ This Act may be called the Example Act.
(1) It applies throughout the stated territory.
2. Definitions.__ In this Act, unless the context otherwise requires:
(a) "Authority" means the statutory authority.
"""

    provisions = parse_provisions(text, "Example Act, 2020")

    assert [item.provision_id for item in provisions] == [
        "pakistancode:example-act-2020:section:1",
        "pakistancode:example-act-2020:section:2",
    ]
    assert "This Act may be called" in provisions[0].text
    assert "Short title\n2." not in provisions[0].text
    assert provisions[0].heading.startswith("Short title")


def test_parse_provisions_splits_long_sections_without_dropping_text():
    text = "ACT NO. I OF 2020\n1. Long section.__ " + ("legal words " * 600)

    provisions = parse_provisions(text, "Example Act, 2020")

    assert len(provisions) == 1
    assert len(provisions[0].chunks) > 1
    assert all(len(chunk) < 2800 for chunk in provisions[0].chunks)


def test_parse_provisions_handles_common_ocr_heading_errors_without_false_sections():
    text = """ACT NO. XXVII OF 2026
AN
ACT
L
Short title and commencement.—(1) This Act may be called the Example Act.
2. Amendment of section 5.—The existing provision is amended.
4A, Track access.—The inserted article is quoted inside the amendment clause.
17, Provincial and Regional Board.—The Council shall establish a board.
2002, the Board shall exercise its functions under this section.
"""

    provisions = parse_provisions(text, "Example Amendment Act, 2026")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
        "17",
    ]
    assert "Short title and commencement" in provisions[0].text
    assert "Track access" in provisions[1].text
    assert "2002, the Board" in provisions[2].text


def test_parse_provisions_keeps_lettered_sections_in_amendment_named_laws():
    text = """ACT NO. I OF 1908
1. Short title.—This Act may be called the Criminal Law Amendment Act.
17. Penalties.—Whoever commits an offence shall be punished.
17A. Investigation.—An officer may investigate the offence.
"""

    provisions = parse_provisions(text, "Criminal Law Amendment Act, 1908")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "17",
        "17A",
    ]


def test_parse_provisions_keeps_inserted_article_inside_amendment_clause():
    text = """ACT NO. I OF 2025
1. Short title.—This Ordinance may be called the Example Ordinance.
2. Amendment of Article 1.—In the principal Order, for Article 1, the following shall be substituted.
3. ° Insertion of Article 4A.—In the said Order, after Article 4, the following shall be inserted:
4A, Track access.—For the purposes of this Article, track access means access to the rail network.
4. Amendment of Article 2.—In the principal Order, Article 2 is amended.
"""

    provisions = parse_provisions(text, "Example (Amendment) Ordinance, 2025")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
        "3",
        "4",
    ]
    assert "Track access" in provisions[2].text


def test_parse_provisions_ignores_four_digit_gazette_reference_years():
    text = """ACT NO. I OF 1924
1. Short title.—This Act may be called the Example Act.
1937, Pt. I. p. 1499.
2. Application.—This Act applies to the stated territory.
"""

    provisions = parse_provisions(text, "Example Act, 1924")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
    ]


def test_parse_provisions_ignores_forms_references_and_schedule_rows():
    text = """ACT NO. I OF 1961
1. Short title.—This Act may be called the Example Act.
18.
(Signature)
510, Pakistan Penal Code.
34, Lawrence Road, Lahore.
(392.0 km) of a highway route.
2. Application.—This Act applies to the stated territory.
"""

    provisions = parse_provisions(text, "Example Act, 1961")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
    ]


def test_parse_provisions_indexes_schedule_without_treating_its_items_as_sections():
    text = """ACT NO. I OF 1972
1. Short title.—This Ordinance may be called the Example Ordinance.
2. Amendment of certain laws.—The laws in the Schedule are amended as specified.
THE SCHEDULE
[See section 2]
1. In section 4, the words "old text" shall be omitted.
81. In section 204, the following words shall be substituted.
"""

    provisions = parse_provisions(text, "Example Ordinance, 1972")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
        "schedule",
    ]
    assert "81. In section 204" in provisions[2].text
    assert provisions[2].chunks[0].startswith("Example Ordinance, 1972\nTHE SCHEDULE")


def test_parse_provisions_does_not_treat_sentence_case_schedule_reference_as_heading():
    text = """ACT NO. I OF 2020
1. Short title.—This Act may be called the Example Act.
second schedule to be triable.
2. Application.—This Act applies throughout Pakistan.
"""

    provisions = parse_provisions(text, "Example Act, 2020")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == ["1", "2"]


def test_parse_provisions_does_not_index_omitted_schedule_rows_as_sections():
    text = """ACT NO. I OF 1990
1. Short title.—This Act may be called the Example Act.
[81.
***] omitted
[82.
***] omitted
2. Application.—This Act applies throughout Pakistan.
"""

    provisions = parse_provisions(text, "Example Act, 1990")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == ["1", "2"]


def test_parse_provisions_strips_ocr_footnote_prefixes_from_section_numbers():
    text = """ORDINANCE NO. XII OF 1972
1. Short title and commencement.—This Ordinance may be called the Example Ordinance.
2. Amendment of certain laws.—The laws in the Schedule are amended.
1[3. Appeal to High Court in certain cases.—An appeal shall lie.
4[4. Computation of period of limitation.—The period shall be excluded.
5[5. Saving.—The pending proceedings shall continue.
THE SCHEDULE
[See section 2]
1. In section 4, the words "old text" shall be omitted.
"""

    provisions = parse_provisions(text, "Example Ordinance, 1972")

    assert [item.provision_id.rsplit(":", 1)[-1] for item in provisions] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "schedule",
    ]


def test_source_selection_requires_exact_target_title_and_ready_text(tmp_path):
    extracted_dir = tmp_path / "extracted"
    raw_dir = tmp_path / "raw"
    extracted_dir.mkdir()
    raw_dir.mkdir()
    for name in ("right.pdf", "corporate.pdf", "scan.pdf", "repealed.pdf", "review.pdf"):
        (extracted_dir / f"{name[:-4]}.txt").write_text("law text", encoding="utf-8")
        (raw_dir / name).write_bytes(b"%PDF-1.7")

    downloads = tmp_path / "downloads.csv"
    with downloads.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=[
            "title", "filename", "status", "sha256", "url", "downloaded_at",
        ])
        writer.writeheader()
        writer.writerows([
            {
                "title": "Right of Access to Information Act, 2017",
                "filename": "right.pdf",
                "status": "DOWNLOADED",
                "sha256": "a" * 64,
                "url": "https://pakistancode.gov.pk/pdffiles/right.pdf",
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "title": "Corporate Restructuring Companies Act, 2016",
                "filename": "corporate.pdf",
                "status": "DOWNLOADED",
                "sha256": "b" * 64,
                "url": "https://pakistancode.gov.pk/pdffiles/corporate.pdf",
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "title": "Pakistan Penal Code (PPC), 1860",
                "filename": "scan.pdf",
                "status": "DOWNLOADED",
                "sha256": "c" * 64,
                "url": "https://pakistancode.gov.pk/pdffiles/scan.pdf",
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "title": "Example Act, 1950 (Repealed by Act No. II of 2001)",
                "filename": "repealed.pdf",
                "status": "DOWNLOADED",
                "sha256": "d" * 64,
                "url": "https://pakistancode.gov.pk/pdffiles/repealed.pdf",
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "title": "Example Source Under Review, 1950",
                "filename": "review.pdf",
                "status": "DOWNLOADED",
                "sha256": "e" * 64,
                "url": "https://pakistancode.gov.pk/pdffiles/review.pdf",
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
        ])

    extraction = tmp_path / "extracted.csv"
    with extraction.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["filename", "quality_status", "indexing_status"])
        writer.writeheader()
        writer.writerows([
            {"filename": "right.pdf", "quality_status": "TEXT_READY", "indexing_status": "NOT_INDEXED"},
            {"filename": "corporate.pdf", "quality_status": "TEXT_READY", "indexing_status": "NOT_INDEXED"},
            {"filename": "scan.pdf", "quality_status": "OCR_REQUIRED", "indexing_status": "NOT_INDEXED"},
            {"filename": "repealed.pdf", "quality_status": "TEXT_READY", "indexing_status": "NOT_INDEXED"},
            {"filename": "review.pdf", "quality_status": "TEXT_READY", "indexing_status": "SOURCE_REVIEW_REQUIRED"},
        ])

    records = select_sources(downloads, extraction, extracted_dir, raw_dir)

    assert [record.title for record in records] == [
        "Right of Access to Information Act, 2017",
    ]

    all_records = select_sources(downloads, extraction, extracted_dir, raw_dir, all_eligible=True)
    assert len(all_records) == 3
    repealed_record = next(record for record in all_records if record.filename == "repealed.pdf")
    assert repealed_record.repealed is True
    assert all(record.filename != "review.pdf" for record in all_records)
