import csv
import hashlib
import io
import urllib.robotparser
from pathlib import Path
from urllib.request import Request

import pytest

from services.ingestion.pakistancode import (
    INDEX_URL,
    USER_AGENT,
    AcquisitionError,
    PakistanCodeDownloader,
    _OfficialRedirectHandler,
    _has_review_notice,
    ListingEntry,
    parse_listing,
)


def test_parse_listing_keeps_only_official_law_detail_links():
    html = """
    <a href="UY2FqaJw1-sg-jjjjjjjjjjjjj">Right to Information Act, 2017</a>
    <a href="https://example.com/alpha/UY2FqaJw1-sg-jjjjjjjjjjjjj">External</a>
    <a href="https://www.pakistancode.gov.pk/alpha/about.php">About</a>
    """

    entries = parse_listing(html)

    assert len(entries) == 1
    assert entries[0].title == "Right to Information Act, 2017"
    assert entries[0].landing_url == (
        "https://www.pakistancode.gov.pk/alpha/UY2FqaJw1-sg-jjjjjjjjjjjjj"
    )


def test_parse_listing_retains_titleless_official_links_for_rejection():
    html = '<a href="missing-title-sg-jjjjjjjjjjjjj"></a>'

    entries = parse_listing(html)

    assert len(entries) == 1
    assert entries[0].title == ""


def test_robots_rules_are_applied_to_the_declared_crawler():
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(["User-agent: googlebot", "Disallow: /pdffiles/"])
    pdf_url = "https://pakistancode.gov.pk/pdffiles/law.pdf"

    assert robots.can_fetch(USER_AGENT, pdf_url)
    assert not robots.can_fetch("googlebot", pdf_url)


def test_external_redirect_is_rejected():
    handler = _OfficialRedirectHandler()
    request = Request(INDEX_URL)

    with pytest.raises(AcquisitionError, match="outside the official"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "https://example.com/law.pdf",
        )


def test_existing_download_manifest_is_migrated_without_losing_rows(tmp_path: Path):
    manifest = tmp_path / "data" / "manifests" / "downloads.csv"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "url,filename,sha256,downloaded_at,status\n"
        "https://example.gov/law.pdf,law.pdf,abc,2026-01-01T00:00:00Z,DOWNLOADED\n",
        encoding="utf-8",
    )

    PakistanCodeDownloader(root=tmp_path, sleep=lambda _: None)

    with manifest.open("r", encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    assert rows[0]["url"] == "https://example.gov/law.pdf"
    assert rows[0]["filename"] == "law.pdf"
    assert rows[0]["status"] == "DOWNLOADED"
    assert rows[0]["title"] == ""


def test_request_delay_cannot_be_lowered_below_one_second(tmp_path: Path):
    with pytest.raises(ValueError, match="one second"):
        PakistanCodeDownloader(root=tmp_path, delay=0.5, sleep=lambda _: None)


def test_review_notice_detection_normalizes_html_whitespace():
    assert _has_review_notice(["Currently under\r\n", "review."])


def test_pdf_is_validated_checksummed_and_deduplicated(tmp_path: Path):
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
            return "https://pakistancode.gov.pk/pdffiles/law.pdf"

    downloader = PakistanCodeDownloader(root=tmp_path, sleep=lambda _: None)
    downloader._can_fetch = lambda _: True
    downloader._open = lambda request, url: FakeResponse(content)
    entry = ListingEntry("Example Act, 2026", "https://www.pakistancode.gov.pk/alpha/example")

    first = downloader._download_pdf("https://pakistancode.gov.pk/pdffiles/law.pdf", entry)
    second = downloader._download_pdf("https://pakistancode.gov.pk/pdffiles/duplicate.pdf", entry)

    assert first["sha256"] == hashlib.sha256(content).hexdigest()
    assert second["filename"] == first["filename"]
    assert len(list((tmp_path / "data" / "raw" / "pakistancode").glob("*.pdf"))) == 1
