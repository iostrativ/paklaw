"""Rate-limited acquisition of laws listed on Pakistan Code."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable


BASE_URL = "https://www.pakistancode.gov.pk"
INDEX_URL = f"{BASE_URL}/alpha/sHyuRiF.php"
ROBOTS_URL = f"{BASE_URL}/robots.txt"
USER_AGENT = "PakistanLegalRightsMVP/1.0"
ALLOWED_HOSTS = {"pakistancode.gov.pk", "www.pakistancode.gov.pk"}
NOTICE = (
    "Pakistan Code states that website content is currently under review and "
    "users should refer to relevant Gazette notifications where in doubt."
)
MANIFEST_FIELDS = (
    "url",
    "filename",
    "sha256",
    "downloaded_at",
    "status",
    "title",
    "landing_url",
    "http_status",
    "content_type",
    "etag",
    "last_modified",
    "reason",
)


class AcquisitionError(Exception):
    """Expected source, network, or content validation failure."""


class HttpStatusError(AcquisitionError):
    def __init__(self, status: int, url: str, reason: str = "") -> None:
        self.status = status
        self.url = url
        self.reason = reason
        super().__init__(f"HTTP {status} for {url}: {reason}".rstrip())


@dataclass(frozen=True)
class ListingEntry:
    title: str
    landing_url: str


@dataclass
class ResponseData:
    body: bytes
    url: str
    status: int
    headers: object


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None and data.strip():
            self._text.append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((self._href, " ".join(self._text)))
            self._href = None
            self._text = []


class _DetailParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pdf_links: list[str] = []
        self.headings: list[str] = []
        self.text: list[str] = []
        self._heading_depth = 0
        self._heading_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"h1", "h2"}:
            self._heading_depth += 1
            self._heading_text = []
        if tag == "a":
            href = dict(attrs).get("href")
            if href and ".pdf" in href.lower():
                self.pdf_links.append(href)

    def handle_data(self, data: str) -> None:
        if data.strip():
            text = data.strip()
            self.text.append(text)
            if self._heading_depth:
                self._heading_text.append(text)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"h1", "h2"} and self._heading_depth:
            self.headings.append(" ".join(self._heading_text))
            self._heading_depth -= 1
            self._heading_text = []


class _OfficialRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        parsed = urllib.parse.urlparse(new_url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
            raise AcquisitionError("Refusing redirect outside the official Pakistan Code domain.")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normal_title(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return " ".join(value.split()).casefold()


def _safe_official_url(url: str, *, pdf: bool = False) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        return False
    if pdf and not parsed.path.lower().startswith("/pdffiles/"):
        return False
    if not pdf and not parsed.path.startswith("/alpha/"):
        return False
    return True


def parse_listing(html: str, base_url: str = INDEX_URL) -> list[ListingEntry]:
    parser = _AnchorParser()
    parser.feed(html)
    found: dict[str, ListingEntry] = {}
    for href, title in parser.anchors:
        url = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(url)
        if (
            not _safe_official_url(url)
            or not re.search(r"-sg-j{10,}$", parsed.path)
            or parsed.path.endswith("/alpha/index.php")
        ):
            continue
        found[url] = ListingEntry(title=title.strip(), landing_url=url)
    return list(found.values())


def _slug(value: str, limit: int = 100) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return (value[:limit].rstrip("_") or "pakistan_code_law")


def _has_review_notice(text: Iterable[str]) -> bool:
    normalized = " ".join(" ".join(text).split()).casefold()
    return "currently under review" in normalized


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".pakcode-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


class PakistanCodeDownloader:
    def __init__(
        self,
        root: Path = Path("."),
        delay: float = 1.0,
        max_pdf_bytes: int = 100 * 1024 * 1024,
        timeout: int = 45,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if delay < 1.0:
            raise ValueError("The per-request delay cannot be less than one second.")
        self.root = root
        self.delay = delay
        self.max_pdf_bytes = max_pdf_bytes
        self.timeout = timeout
        self.sleep = sleep
        self.raw_dir = root / "data" / "raw" / "pakistancode"
        self.pages_dir = self.raw_dir / "pages"
        self.manifest_dir = root / "data" / "manifests"
        self.sources_path = self.manifest_dir / "sources.jsonl"
        self.downloads_path = self.manifest_dir / "downloads.csv"
        self._last_request: float | None = None
        self._robots: urllib.robotparser.RobotFileParser | None = None
        self._known_downloads = self._load_downloads_manifest()
        self._known_files_by_sha = self._load_known_hashes()
        self._ensure_downloads_header()
        self._opener = urllib.request.build_opener(_OfficialRedirectHandler())

    def _wait(self) -> None:
        now = time.monotonic()
        if self._last_request is not None:
            remaining = self.delay - (now - self._last_request)
            if remaining > 0:
                self.sleep(remaining)
        self._last_request = time.monotonic()

    def _request(self, url: str, max_bytes: int) -> ResponseData:
        if urllib.parse.urlparse(url).scheme != "https":
            raise AcquisitionError("Refusing non-HTTPS URL.")
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/pdf,application/octet-stream,*/*;q=0.1",
            },
        )
        with self._open(request, url) as response:
            final_url = response.geturl()
            if (urllib.parse.urlparse(final_url).hostname or "").lower() not in ALLOWED_HOSTS:
                raise AcquisitionError("Redirected outside the Pakistan Code domain.")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                raise AcquisitionError(f"Response exceeds {max_bytes} byte limit.")
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise AcquisitionError(f"Response exceeds {max_bytes} byte limit.")
            return ResponseData(body, final_url, response.status, response.headers)

    def _open(self, request, url: str):
        last_error: AcquisitionError | None = None
        for attempt in range(3):
            self._wait()
            try:
                return self._opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code in {500, 502, 503, 504} and attempt < 2:
                    self.sleep(2**attempt)
                    last_error = HttpStatusError(exc.code, url, str(exc.reason))
                    continue
                raise HttpStatusError(exc.code, url, str(exc.reason)) from exc
            except urllib.error.URLError as exc:
                last_error = AcquisitionError(f"Request failed for {url}: {exc.reason}")
                if attempt < 2:
                    self.sleep(2**attempt)
                    continue
                raise last_error from exc
            except TimeoutError as exc:
                last_error = AcquisitionError(f"Request timed out for {url}")
                if attempt < 2:
                    self.sleep(2**attempt)
                    continue
                raise last_error from exc
        if last_error is None:
            raise AcquisitionError(f"Request failed for {url}")
        raise last_error

    def _load_robots(self) -> None:
        response = self._request(ROBOTS_URL, 1024 * 1024)
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(ROBOTS_URL)
        parser.parse(response.body.decode("utf-8", "replace").splitlines())
        self._robots = parser

    def _can_fetch(self, url: str) -> bool:
        if self._robots is None:
            self._load_robots()
        return bool(self._robots and self._robots.can_fetch(USER_AGENT, url))

    def _fetch_index(self) -> list[ListingEntry]:
        if not self._can_fetch(INDEX_URL):
            raise HttpStatusError(403, INDEX_URL, "Disallowed by robots.txt")
        response = self._request(INDEX_URL, 15 * 1024 * 1024)
        if response.status != 200:
            raise HttpStatusError(response.status, INDEX_URL)
        if not response.headers.get("Content-Type", "").lower().startswith("text/html"):
            raise AcquisitionError("Pakistan Code listing did not return HTML.")
        index_digest = hashlib.sha256(response.body).hexdigest()
        _atomic_write(
            self.pages_dir / f"catalogue_{index_digest[:16]}.html",
            response.body,
        )
        entries = parse_listing(response.body.decode("utf-8", "replace"), response.url)
        if not entries:
            raise AcquisitionError("No law detail links were found on the official listing.")
        return entries

    def _load_downloads_manifest(self) -> set[tuple[str, str]]:
        if not self.downloads_path.is_file():
            return set()
        with self.downloads_path.open("r", encoding="utf-8-sig", newline="") as source:
            rows = csv.DictReader(source)
            return {
                (row.get("url", ""), row.get("filename", ""))
                for row in rows
                if row.get("status") == "DOWNLOADED" and row.get("url") and row.get("filename")
            }

    def _load_known_hashes(self) -> dict[str, str]:
        known: dict[str, str] = {}
        if not self.downloads_path.is_file():
            return known
        with self.downloads_path.open("r", encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                filename = row.get("filename", "")
                checksum = row.get("sha256", "")
                if (
                    row.get("status") == "DOWNLOADED"
                    and filename
                    and checksum
                    and (self.raw_dir / filename).is_file()
                ):
                    known.setdefault(checksum, filename)
        return known

    def _ensure_downloads_header(self) -> None:
        self.manifest_dir.mkdir(parents=True, exist_ok=True)
        if not self.downloads_path.exists():
            with self.downloads_path.open("w", encoding="utf-8", newline="") as target:
                csv.DictWriter(target, fieldnames=MANIFEST_FIELDS).writeheader()
            return
        with self.downloads_path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            old_fields = reader.fieldnames or []
            if list(old_fields) == list(MANIFEST_FIELDS):
                return
            old_rows = list(reader)
        fd, temp_name = tempfile.mkstemp(prefix=".downloads-", dir=str(self.manifest_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=MANIFEST_FIELDS)
                writer.writeheader()
                for row in old_rows:
                    writer.writerow({field: row.get(field, "") for field in MANIFEST_FIELDS})
            os.replace(temp_name, self.downloads_path)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise

    def _append_download(self, record: dict[str, str]) -> None:
        with self.downloads_path.open("a", encoding="utf-8", newline="") as target:
            csv.DictWriter(target, fieldnames=MANIFEST_FIELDS).writerow(record)

    def _append_source(self, record: dict[str, object]) -> None:
        self.manifest_dir.mkdir(parents=True, exist_ok=True)
        with self.sources_path.open("a", encoding="utf-8", newline="\n") as target:
            target.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _manifest_row(
        self,
        url: str,
        entry: ListingEntry,
        status: str,
        *,
        filename: str = "",
        sha256: str = "",
        http_status: str = "",
        content_type: str = "",
        etag: str = "",
        last_modified: str = "",
        reason: str = "",
    ) -> dict[str, str]:
        return {
            "url": url,
            "filename": filename,
            "sha256": sha256,
            "downloaded_at": _now(),
            "status": status,
            "title": entry.title,
            "landing_url": entry.landing_url,
            "http_status": http_status,
            "content_type": content_type,
            "etag": etag,
            "last_modified": last_modified,
            "reason": reason,
        }

    def discover(self, limit: int | None = None) -> list[ListingEntry]:
        entries = self._fetch_index()
        if limit is not None:
            if limit < 1:
                raise ValueError("Limit must be greater than zero.")
            entries = entries[:limit]
        for entry in entries:
            if not entry.title:
                self._record_page_failure(
                    entry,
                    "REJECTED",
                    "Catalogue link has no visible title; detail page was not fetched.",
                )
                continue
            self._append_source(
                {
                    "title": entry.title,
                    "landing_url": entry.landing_url,
                    "institution": "Ministry of Law and Justice — Pakistan Code",
                    "jurisdiction": "Federal listing; territorial application not independently verified",
                    "source_status": "DISCOVERED",
                    "site_notice": NOTICE,
                    "discovered_at": _now(),
                }
            )
        return entries

    def _download_pdf(self, url: str, entry: ListingEntry) -> dict[str, str]:
        if not _safe_official_url(url, pdf=True):
            raise AcquisitionError("PDF link is outside the approved Pakistan Code PDF path.")
        if not self._can_fetch(url):
            raise HttpStatusError(403, url, "Disallowed by robots.txt")

        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/pdf"},
        )
        temp_path: Path | None = None
        try:
            with self._open(request, url) as response:
                final_url = response.geturl()
                if not _safe_official_url(final_url, pdf=True):
                    raise AcquisitionError("PDF redirect is outside the approved Pakistan Code PDF path.")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
                    raise AcquisitionError(f"Unexpected PDF content type: {content_type or 'missing'}")
                declared_length = response.headers.get("Content-Length")
                if declared_length and int(declared_length) > self.max_pdf_bytes:
                    raise AcquisitionError(f"PDF exceeds {self.max_pdf_bytes} byte limit.")

                self.raw_dir.mkdir(parents=True, exist_ok=True)
                fd, temp_name = tempfile.mkstemp(prefix=".pakcode-", suffix=".part", dir=str(self.raw_dir))
                temp_path = Path(temp_name)
                digest = hashlib.sha256()
                total = 0
                with os.fdopen(fd, "wb") as target:
                    first = response.read(5)
                    if not first.startswith(b"%PDF-"):
                        raise AcquisitionError("Response does not have a PDF signature.")
                    target.write(first)
                    digest.update(first)
                    total += len(first)
                    while True:
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > self.max_pdf_bytes:
                            raise AcquisitionError(f"PDF exceeds {self.max_pdf_bytes} byte limit.")
                        target.write(chunk)
                        digest.update(chunk)
                    target.flush()
                    os.fsync(target.fileno())

                checksum = digest.hexdigest()
                filename = self._known_files_by_sha.get(checksum, "")
                destination = self.raw_dir / filename if filename else None
                if destination is not None and destination.is_file():
                    temp_path.unlink()
                else:
                    filename = f"{_slug(entry.title)}_{checksum[:16]}.pdf"
                    destination = self.raw_dir / filename
                    if destination.exists() and _sha256_file(destination) != checksum:
                        filename = f"{_slug(entry.title)}_{checksum}.pdf"
                        destination = self.raw_dir / filename
                    if destination.exists():
                        temp_path.unlink()
                    else:
                        os.replace(temp_path, destination)
                    self._known_files_by_sha[checksum] = filename
                temp_path = None
                return {
                    "url": url,
                    "filename": filename,
                    "sha256": checksum,
                    "http_status": str(response.status),
                    "content_type": content_type,
                    "etag": response.headers.get("ETag", ""),
                    "last_modified": response.headers.get("Last-Modified", ""),
                    "reason": "",
                }
        except urllib.error.HTTPError as exc:
            raise HttpStatusError(exc.code, url, str(exc.reason)) from exc
        except urllib.error.URLError as exc:
            raise AcquisitionError(f"Request failed for {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise AcquisitionError(f"Request timed out for {url}") from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _save_page(self, entry: ListingEntry, body: bytes) -> Path:
        page_name = f"{_slug(entry.title)}_{hashlib.sha256(entry.landing_url.encode()).hexdigest()[:10]}.html"
        path = self.pages_dir / page_name
        if not path.exists():
            _atomic_write(path, body)
        return path

    def download(self, limit: int | None = None) -> dict[str, int]:
        entries = self._fetch_index()
        if limit is not None:
            if limit < 1:
                raise ValueError("Limit must be greater than zero.")
            entries = entries[:limit]

        counts = {
            "discovered": len(entries),
            "downloaded": 0,
            "already_present": 0,
            "failed": 0,
            "blocked": 0,
            "rejected": 0,
        }
        blocked_reason = ""

        for index, entry in enumerate(entries):
            if index % 25 == 0:
                print(f"Processing Pakistan Code entry {index + 1}/{len(entries)}")
            if not entry.title:
                self._record_page_failure(
                    entry,
                    "REJECTED",
                    "Catalogue link has no visible title; detail page was not fetched.",
                )
                counts["rejected"] += 1
                continue
            if blocked_reason:
                self._record_page_failure(entry, "BLOCKED", blocked_reason)
                counts["blocked"] += 1
                continue
            try:
                if not self._can_fetch(entry.landing_url):
                    raise HttpStatusError(403, entry.landing_url, "Disallowed by robots.txt")
                page = self._request(entry.landing_url, 10 * 1024 * 1024)
                if page.status != 200:
                    raise HttpStatusError(page.status, entry.landing_url)
                if not page.headers.get("Content-Type", "").lower().startswith("text/html"):
                    raise AcquisitionError("Pakistan Code detail page did not return HTML.")
            except HttpStatusError as exc:
                status = "BLOCKED" if exc.status in {401, 403, 429} else "FAILED"
                self._record_page_failure(entry, status, str(exc), str(exc.status))
                counts[status.lower()] += 1
                if exc.status in {401, 403, 429}:
                    blocked_reason = (
                        f"Stopped after HTTP {exc.status}; no further requests were sent to Pakistan Code."
                    )
                continue
            except AcquisitionError as exc:
                self._record_page_failure(entry, "FAILED", str(exc))
                counts["failed"] += 1
                continue

            parser = _DetailParser()
            page_text = page.body.decode("utf-8", "replace")
            parser.feed(page_text)
            source_title = next((heading for heading in parser.headings if heading.strip()), "")
            if not source_title or _normal_title(source_title) != _normal_title(entry.title):
                reason = f"Listing/detail title mismatch: listing={entry.title!r}, detail={source_title!r}"
                self._save_page(entry, page.body)
                self._record_page_failure(entry, "REJECTED", reason, str(page.status))
                counts["rejected"] += 1
                continue

            page_path = self._save_page(entry, page.body)
            pdf_urls: list[str] = []
            for href in parser.pdf_links:
                url = urllib.parse.urljoin(page.url, href)
                if url not in pdf_urls:
                    pdf_urls.append(url)
            pdf_urls = [url for url in pdf_urls if _safe_official_url(url, pdf=True)]
            review_notice = _has_review_notice(parser.text)

            if not pdf_urls:
                self._append_source(
                    self._source_record(
                        entry,
                        page_path,
                        "FAILED",
                        source_title,
                        review_notice,
                        reason="No official Pakistan Code PDF link was found.",
                    )
                )
                self._append_download(
                    self._manifest_row(
                        entry.landing_url,
                        entry,
                        "FAILED",
                        http_status=str(page.status),
                        reason="No official Pakistan Code PDF link was found.",
                    )
                )
                counts["failed"] += 1
                continue

            for pdf_url in pdf_urls:
                existing_filename = next(
                    (
                        filename
                        for known_url, filename in self._known_downloads
                        if known_url == pdf_url and (self.raw_dir / filename).is_file()
                    ),
                    "",
                )
                if existing_filename:
                    existing_sha256 = _sha256_file(self.raw_dir / existing_filename)
                    self._append_source(
                        self._source_record(
                            entry,
                            page_path,
                            "DOWNLOADED",
                            source_title,
                            review_notice,
                            pdf_url=pdf_url,
                            filename=existing_filename,
                            sha256=existing_sha256,
                            reason="Already downloaded and checksum verified; no PDF request made.",
                        )
                    )
                    counts["already_present"] += 1
                    continue
                try:
                    result = self._download_pdf(pdf_url, entry)
                    self._append_download(self._manifest_row(**result, entry=entry, status="DOWNLOADED"))
                    self._known_downloads.add((pdf_url, result["filename"]))
                    counts["downloaded"] += 1
                    self._append_source(
                        self._source_record(
                            entry,
                            page_path,
                            "DOWNLOADED",
                            source_title,
                            review_notice,
                            pdf_url=pdf_url,
                            filename=result["filename"],
                            sha256=result["sha256"],
                            etag=result["etag"],
                            last_modified=result["last_modified"],
                        )
                    )
                except HttpStatusError as exc:
                    status = "BLOCKED" if exc.status in {401, 403, 429} else "FAILED"
                    self._append_download(
                        self._manifest_row(
                            pdf_url,
                            entry,
                            status,
                            http_status=str(exc.status),
                            reason=str(exc),
                        )
                    )
                    self._append_source(
                        self._source_record(
                            entry, page_path, status, source_title, review_notice, pdf_url=pdf_url, reason=str(exc)
                        )
                    )
                    counts[status.lower()] += 1
                    if exc.status in {401, 403, 429}:
                        blocked_reason = (
                            f"Stopped after HTTP {exc.status}; no further requests were sent to Pakistan Code."
                        )
                        break
                except AcquisitionError as exc:
                    self._append_download(
                        self._manifest_row(pdf_url, entry, "FAILED", reason=str(exc))
                    )
                    self._append_source(
                        self._source_record(
                            entry, page_path, "FAILED", source_title, review_notice, pdf_url=pdf_url, reason=str(exc)
                        )
                    )
                    counts["failed"] += 1

        return counts

    def _source_record(
        self,
        entry: ListingEntry,
        page_path: Path,
        status: str,
        source_title: str,
        review_notice: bool,
        *,
        pdf_url: str = "",
        filename: str = "",
        sha256: str = "",
        etag: str = "",
        last_modified: str = "",
        reason: str = "",
    ) -> dict[str, object]:
        return {
            "title": entry.title,
            "source_title": source_title,
            "landing_url": entry.landing_url,
            "pdf_url": pdf_url,
            "page_snapshot": str(page_path),
            "institution": "Ministry of Law and Justice — Pakistan Code",
            "jurisdiction": "Federal listing; territorial application not independently verified",
            "source_status": "UNDER_REVIEW" if review_notice else "NOT_STATED_BY_SOURCE",
            "site_notice": NOTICE if review_notice else "",
            "acquisition_status": status,
            "filename": filename,
            "sha256": sha256,
            "etag": etag,
            "last_modified": last_modified,
            "reason": reason,
            "retrieved_at": _now(),
        }

    def _record_page_failure(
        self, entry: ListingEntry, status: str, reason: str, http_status: str = ""
    ) -> None:
        self._append_source(
            {
                "title": entry.title,
                "landing_url": entry.landing_url,
                "institution": "Ministry of Law and Justice — Pakistan Code",
                "jurisdiction": "Federal listing; territorial application not independently verified",
                "source_status": "UNDER_REVIEW",
                "site_notice": NOTICE,
                "acquisition_status": status,
                "reason": reason,
                "retrieved_at": _now(),
            }
        )
        self._append_download(
            self._manifest_row(
                entry.landing_url,
                entry,
                status,
                http_status=http_status,
                reason=reason,
            )
        )


def discover(limit: int | None = None, delay: float = 1.0, root: Path = Path(".")) -> list[ListingEntry]:
    return PakistanCodeDownloader(root=root, delay=delay).discover(limit=limit)


def download(limit: int | None = None, delay: float = 1.0, root: Path = Path(".")) -> dict[str, int]:
    return PakistanCodeDownloader(root=root, delay=delay).download(limit=limit)
