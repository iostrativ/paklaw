import hashlib
import io
from pathlib import Path

import pytest

from services.ingestion.punjabcode import (
    BASE_URL,
    AcquisitionError,
    HttpStatusError,
    ListingEntry,
    PunjabCodeDownloader,
    SubordinateEntry,
    _normal_title,
    _safe_pdf_url,
    parse_catalog_page,
    parse_detail_page,
    parse_subordinate_response,
)


def test_catalog_parser_collects_detail_links_and_next_page():
    source = """
    <a href="/en/show_article/abc">Example Act, 2025</a>
    <a href="https://example.com/en/show_article/nope">External Act</a>
    <a href="/en/alphabetical/all/100/100">Next<i>›</i></a>
    """

    entries, next_url = parse_catalog_page(source)

    assert [(entry.title, entry.landing_url) for entry in entries] == [
        ("Example Act, 2025", f"{BASE_URL}/en/show_article/abc")
    ]
    assert next_url == f"{BASE_URL}/en/alphabetical/all/100/100"


def test_detail_parser_finds_linked_pdfs_and_rejects_external_hosts():
    source = """
    <h1>Example Act, 2025</h1>
    <a href="/uploads/articles/example.pdf">Download</a>
    <a href="https://example.com/uploads/articles/other.pdf">Other PDF</a>
    """

    title, links, subordinate_entries = parse_detail_page(
        source, BASE_URL + "/en/show_article/abc"
    )

    assert title == "Example Act, 2025"
    assert [link.url for link in links] == [
        f"{BASE_URL}/uploads/articles/example.pdf",
        "https://example.com/uploads/articles/other.pdf",
    ]
    assert _safe_pdf_url(links[0].url)
    assert not _safe_pdf_url(links[1].url)
    assert subordinate_entries == []


def test_detail_parser_finds_subordinate_legislation_entries():
    source = """
    <h2>Example Act, 2025</h2>
    <a href="/uploads/articles/example.pdf">Download</a>
    <a href="#" class="subordinate_article_cls" id="encoded-id">Example Rules, 2026</a>
    """

    title, links, subordinate_entries = parse_detail_page(
        source, BASE_URL + "/en/show_article/abc"
    )

    assert title == "Example Act, 2025"
    assert len(links) == 1
    assert subordinate_entries == [SubordinateEntry("encoded-id", "Example Rules, 2026")]


def test_subordinate_response_resolves_only_official_pdf_and_title():
    entry = SubordinateEntry("encoded-id", "Example Rules, 2026")
    body = b'{"status":"success","article":{"article_pdf_file":"rules.pdf","article_title_english":"Example Rules, 2026"}}'

    link = parse_subordinate_response(body, entry)

    assert link.url == f"{BASE_URL}/uploads/articles/rules.pdf"
    assert link.title == "Example Rules, 2026"
    assert link.role == "subordinate_legislation"


def test_subordinate_response_rejects_external_pdf_path():
    entry = SubordinateEntry("encoded-id", "Example Rules, 2026")
    body = b'{"status":"success","article":{"article_pdf_file":"https://example.com/rules.pdf"}}'

    with pytest.raises(AcquisitionError, match="outside the official"):
        parse_subordinate_response(body, entry)


def test_title_match_tolerates_catalog_replacement_character():
    assert _normal_title("ADMINISTRATOR GENERAL�S ACT, 1913") == _normal_title(
        "Administrator General's Act, 1913"
    )


def test_downloaded_pdf_is_signature_checked_and_checksummed(tmp_path: Path):
    content = b"%PDF-1.7\nexample law"

    class FakeResponse(io.BytesIO):
        status = 200
        headers = {
            "Content-Type": "application/pdf",
            "Content-Length": str(len(content)),
            "ETag": '"source-etag"',
            "Last-Modified": "Mon, 01 Jan 2026 00:00:00 GMT",
        }

        def geturl(self):
            return f"{BASE_URL}/uploads/articles/example.pdf"

    downloader = PunjabCodeDownloader(root=tmp_path, sleep=lambda _: None)
    downloader._can_fetch = lambda _: True
    downloader._open = lambda request, url: FakeResponse(content)

    result = downloader._download_pdf(
        f"{BASE_URL}/uploads/articles/example.pdf",
        entry=ListingEntry("Example Act, 2025", f"{BASE_URL}/en/show_article/abc"),
    )

    assert result["sha256"] == hashlib.sha256(content).hexdigest()
    assert (tmp_path / "data" / "raw" / "punjabcode" / result["filename"]).read_bytes() == content


def test_invalid_pdf_signature_is_not_saved(tmp_path: Path):
    class FakeResponse(io.BytesIO):
        status = 200
        headers = {"Content-Type": "application/pdf"}

        def geturl(self):
            return f"{BASE_URL}/uploads/articles/example.pdf"

    downloader = PunjabCodeDownloader(root=tmp_path, sleep=lambda _: None)
    downloader._can_fetch = lambda _: True
    downloader._open = lambda request, url: FakeResponse(b"not a PDF")

    with pytest.raises(AcquisitionError, match="PDF signature"):
        downloader._download_pdf(
            f"{BASE_URL}/uploads/articles/example.pdf",
            entry=ListingEntry("Example Act, 2025", f"{BASE_URL}/en/show_article/abc"),
        )

    assert not list((tmp_path / "data" / "raw" / "punjabcode").glob("*.pdf"))


def test_robots_4xx_is_treated_as_unavailable(tmp_path: Path):
    downloader = PunjabCodeDownloader(root=tmp_path, sleep=lambda _: None)
    downloader._request = lambda *_: (_ for _ in ()).throw(
        HttpStatusError(403, "https://punjabcode.punjab.gov.pk/robots.txt")
    )

    assert downloader._can_fetch(f"{BASE_URL}/en/get_laws")


def test_request_delay_cannot_be_lowered_below_one_second(tmp_path: Path):
    with pytest.raises(ValueError, match="one second"):
        PunjabCodeDownloader(root=tmp_path, delay=0.5, sleep=lambda _: None)
