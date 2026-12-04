"""Rate-limited acquisition of Punjab Code laws and linked PDF documents."""

from __future__ import annotations

import csv
import hashlib
import http.cookiejar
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
from typing import Callable


BASE_URL = "https://punjabcode.punjab.gov.pk"
CATALOG_URL = f"{BASE_URL}/en/get_laws"
ROBOTS_URL = f"{BASE_URL}/robots.txt"
USER_AGENT = "PakRightsLegalResearch/1.0"
HOST = "punjabcode.punjab.gov.pk"
NOTICE = (
    "Punjab Code's disclaimer says website content is informational and may "
    "contain errors; verify against the relevant Gazette."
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
        super().__init__(f"HTTP {status} for {url}: {reason}".rstrip())


@dataclass(frozen=True)
class ListingEntry:
    title: str
    landing_url: str


@dataclass(frozen=True)
class PdfLink:
    url: str
    label: str
    title: str = ""
    role: str = "catalogued_law"


@dataclass(frozen=True)
class SubordinateEntry:
    article_id: str
    title: str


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
        self.pdf_links: list[PdfLink] = []
        self.headings: list[str] = []
        self._heading_depth = 0
        self._heading_text: list[str] = []
        self._anchor_href: str | None = None
        self._anchor_id: str | None = None
        self._anchor_class = ""
        self._anchor_text: list[str] = []
        self.subordinate_articles: list[SubordinateEntry] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"h1", "h2"}:
            self._heading_depth += 1
            self._heading_text = []
        if tag == "a":
            anchor_attrs = dict(attrs)
            self._anchor_href = anchor_attrs.get("href")
            self._anchor_id = anchor_attrs.get("id")
            self._anchor_class = anchor_attrs.get("class", "") or ""
            self._anchor_text = []

    def handle_data(self, data: str) -> None:
        if not data.strip():
            return
        text = data.strip()
        if self._heading_depth:
            self._heading_text.append(text)
        if self._anchor_href is not None:
            self._anchor_text.append(text)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"h1", "h2"} and self._heading_depth:
            self.headings.append(" ".join(self._heading_text))
            self._heading_depth -= 1
            self._heading_text = []
        if tag == "a" and self._anchor_href is not None:
            if ".pdf" in self._anchor_href.lower():
                self.pdf_links.append(PdfLink(self._anchor_href, " ".join(self._anchor_text)))
            if (
                "subordinate_article_cls" in self._anchor_class.split()
                and self._anchor_id
            ):
                self.subordinate_articles.append(
                    SubordinateEntry(self._anchor_id, " ".join(self._anchor_text))
                )
            self._anchor_href = None
            self._anchor_id = None
            self._anchor_class = ""
            self._anchor_text = []


class _OfficialRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        if (urllib.parse.urlparse(new_url).hostname or "").lower() != HOST:
            raise AcquisitionError("Refusing redirect outside the official Punjab Code domain.")
        if urllib.parse.urlparse(new_url).scheme != "https":
            raise AcquisitionError("Refusing non-HTTPS redirect.")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normal_title(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _slug(value: str, limit: int = 100) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return value[:limit].rstrip("_") or "punjab_code_law"


def _safe_page_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == HOST
        and parsed.path.startswith("/en/")
    )


def _safe_pdf_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == HOST
        and parsed.path.lower().startswith("/uploads/articles/")
        and parsed.path.lower().endswith(".pdf")
    )


def parse_catalog_page(source: str, base_url: str = CATALOG_URL) -> tuple[list[ListingEntry], str]:
    parser = _AnchorParser()
    parser.feed(source)
    entries: dict[str, ListingEntry] = {}
    next_url = ""
    for href, label in parser.anchors:
        url = urllib.parse.urljoin(base_url, href)
        if "/en/show_article/" in urllib.parse.urlparse(url).path and _safe_page_url(url):
            entries[url] = ListingEntry(label.strip(), url)
        elif label.strip().casefold().startswith("next") and _safe_page_url(url):
            next_url = url
    return list(entries.values()), next_url


def parse_detail_page(
    source: str, base_url: str
) -> tuple[str, list[PdfLink], list[SubordinateEntry]]:
    parser = _DetailParser()
    parser.feed(source)
    links: list[PdfLink] = []
    seen: set[str] = set()
    for link in parser.pdf_links:
        url = urllib.parse.urljoin(base_url, link.url)
        if url not in seen:
            links.append(PdfLink(url, link.label))
            seen.add(url)
    title = next((heading.strip() for heading in parser.headings if heading.strip()), "")
    return title, links, parser.subordinate_articles


def parse_subordinate_response(
    body: bytes,
    entry: SubordinateEntry,
) -> PdfLink:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AcquisitionError("Subordinate-legislation endpoint returned invalid JSON.") from exc
    article = payload.get("article") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or payload.get("status") != "success" or not isinstance(article, dict):
        raise AcquisitionError("Punjab Code did not return subordinate-legislation metadata.")
    filename = article.get("article_pdf_file")
    title = article.get("article_title_english")
    if not isinstance(filename, str) or not filename.strip():
        raise AcquisitionError("Punjab Code subordinate record has no PDF filename.")
    url = urllib.parse.urljoin(f"{BASE_URL}/uploads/articles/", filename)
    if not _safe_pdf_url(url):
        raise AcquisitionError("Subordinate PDF URL is outside the official Punjab Code uploads path.")
    return PdfLink(
        url=url,
        label=entry.title,
        title=title.strip() if isinstance(title, str) and title.strip() else entry.title,
        role="subordinate_legislation",
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PunjabCodeDownloader:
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
        self.raw_dir = root / "data" / "raw" / "punjabcode"
        self.pages_dir = self.raw_dir / "pages"
        self.manifest_dir = root / "data" / "manifests"
        self.sources_path = self.manifest_dir / "sources.jsonl"
        self.downloads_path = self.manifest_dir / "downloads.csv"
        self._last_request: float | None = None
        self._robots: urllib.robotparser.RobotFileParser | None = None
        self._known_downloads = self._load_downloads_manifest()
        self._known_files_by_sha = self._load_known_hashes()
        self._ensure_downloads_header()
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            _OfficialRedirectHandler(),
            urllib.request.HTTPCookieProcessor(self._cookie_jar),
        )

    def _wait(self) -> None:
        now = time.monotonic()
        if self._last_request is not None:
            remaining = self.delay - (now - self._last_request)
            if remaining > 0:
                self.sleep(remaining)
        self._last_request = time.monotonic()

    def _open(self, request: urllib.request.Request, url: str):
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
        raise last_error or AcquisitionError(f"Request failed for {url}")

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
            if (urllib.parse.urlparse(final_url).hostname or "").lower() != HOST:
                raise AcquisitionError("Redirected outside the official Punjab Code domain.")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                raise AcquisitionError(f"Response exceeds {max_bytes} byte limit.")
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise AcquisitionError(f"Response exceeds {max_bytes} byte limit.")
            return ResponseData(body, final_url, response.status, response.headers)

    def _load_robots(self) -> None:
        try:
            response = self._request(ROBOTS_URL, 1024 * 1024)
        except HttpStatusError as exc:
            if 400 <= exc.status < 500:
                # RFC 9309 treats a 4xx robots response as unavailable.
                self._robots = urllib.robotparser.RobotFileParser()
                self._robots.parse([])
                return
            raise
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(ROBOTS_URL)
        parser.parse(response.body.decode("utf-8", "replace").splitlines())
        self._robots = parser

    def _can_fetch(self, url: str) -> bool:
        if self._robots is None:
            self._load_robots()
        return bool(self._robots and self._robots.can_fetch(USER_AGENT, url))

    def _catalog_entries(self, limit: int | None = None) -> list[ListingEntry]:
        if limit is not None and limit < 1:
            raise ValueError("Limit must be greater than zero.")
        entries: dict[str, ListingEntry] = {}
        current_url = CATALOG_URL
        visited: set[str] = set()
        while current_url and current_url not in visited and len(visited) < 100:
            if not self._can_fetch(current_url):
                raise HttpStatusError(403, current_url, "Disallowed by robots.txt")
            response = self._request(current_url, 15 * 1024 * 1024)
            if response.status != 200:
                raise HttpStatusError(response.status, current_url)
            if not response.headers.get("Content-Type", "").lower().startswith("text/html"):
                raise AcquisitionError("Punjab Code catalog did not return HTML.")
            visited.add(current_url)
            page_entries, next_url = parse_catalog_page(
                response.body.decode("utf-8", "replace"), response.url
            )
            for entry in page_entries:
                entries.setdefault(entry.landing_url, entry)
            if limit is not None and len(entries) >= limit:
                break
            current_url = next_url if next_url not in visited else ""
        if not entries:
            raise AcquisitionError("No law detail links were found in the official Punjab Code catalog.")
        return list(entries.values())[:limit] if limit is not None else list(entries.values())

    def _load_downloads_manifest(self) -> set[tuple[str, str]]:
        if not self.downloads_path.is_file():
            return set()
        with self.downloads_path.open("r", encoding="utf-8-sig", newline="") as source:
            return {
                (row.get("url", ""), row.get("filename", ""))
                for row in csv.DictReader(source)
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

    def _save_page(self, entry: ListingEntry, body: bytes) -> Path:
        name = f"{_slug(entry.title)}_{hashlib.sha256(entry.landing_url.encode()).hexdigest()[:10]}.html"
        path = self.pages_dir / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        return path

    def _download_pdf(self, url: str, entry: ListingEntry) -> dict[str, str]:
        if not _safe_pdf_url(url):
            raise AcquisitionError("PDF link is outside the approved Punjab Code uploads path.")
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
                if not _safe_pdf_url(final_url):
                    raise AcquisitionError("PDF redirect is outside the approved Punjab Code uploads path.")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
                    raise AcquisitionError(f"Unexpected PDF content type: {content_type or 'missing'}")
                declared_length = response.headers.get("Content-Length")
                if declared_length and int(declared_length) > self.max_pdf_bytes:
                    raise AcquisitionError(f"PDF exceeds {self.max_pdf_bytes} byte limit.")

                self.raw_dir.mkdir(parents=True, exist_ok=True)
                fd, temp_name = tempfile.mkstemp(prefix=".punjabcode-", suffix=".part", dir=str(self.raw_dir))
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

    def _fetch_subordinate_pdf(
        self,
        page_body: bytes,
        page_url: str,
        entry: SubordinateEntry,
    ) -> PdfLink:
        endpoint = f"{BASE_URL}/en/get_selected_article"
        if not self._can_fetch(endpoint):
            raise HttpStatusError(403, endpoint, "Disallowed by robots.txt")
        page_html = page_body.decode("utf-8", "replace")
        token_match = re.search(r"\btoken_hash\s*=\s*['\"]([^'\"]+)['\"]", page_html)
        if not token_match:
            raise AcquisitionError("Punjab Code detail page did not expose its CSRF token.")
        body = urllib.parse.urlencode({
            "article_id_encoded": entry.article_id,
            "csrf_beta_token": token_match.group(1),
        }).encode("ascii")
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Referer": page_url,
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        with self._open(request, endpoint) as response:
            final_url = urllib.parse.urlparse(response.geturl())
            if final_url.scheme != "https" or (final_url.hostname or "").lower() != HOST:
                raise AcquisitionError("Subordinate-legislation request redirected outside Punjab Code.")
            if final_url.path != "/en/get_selected_article":
                raise AcquisitionError("Subordinate-legislation request redirected to an unexpected page.")
            response_body = response.read(2 * 1024 * 1024 + 1)
            if len(response_body) > 2 * 1024 * 1024:
                raise AcquisitionError("Subordinate-legislation response exceeded the size limit.")
            return parse_subordinate_response(response_body, entry)

    def _record_page_failure(
        self, entry: ListingEntry, status: str, reason: str, http_status: str = ""
    ) -> None:
        self._append_source(
            {
                "title": entry.title,
                "landing_url": entry.landing_url,
                "institution": "Punjab Code — Government of Punjab",
                "jurisdiction": "Punjab",
                "source_type": "Punjab Code",
                "source_status": "UNDER_REVIEW",
                "site_notice": NOTICE,
                "acquisition_status": status,
                "reason": reason,
                "retrieved_at": _now(),
            }
        )
        self._append_download(
            self._manifest_row(entry.landing_url, entry, status, http_status=http_status, reason=reason)
        )

    def _record_pdf(
        self,
        entry: ListingEntry,
        page_path: Path,
        source_title: str,
        pdf: PdfLink,
        attachment_index: int,
        status: str,
        *,
        filename: str = "",
        sha256: str = "",
        etag: str = "",
        last_modified: str = "",
        reason: str = "",
    ) -> None:
        document_title = pdf.title or source_title
        self._append_source(
            {
                "title": document_title or entry.title,
                "source_title": document_title,
                "parent_title": source_title,
                "document_role": pdf.role,
                "landing_url": entry.landing_url,
                "pdf_url": pdf.url,
                "pdf_link_label": pdf.label,
                "attachment_index": attachment_index,
                "page_snapshot": str(page_path),
                "institution": "Punjab Code — Government of Punjab",
                "jurisdiction": "Punjab",
                "source_type": "Punjab Code",
                "source_status": "UNDER_REVIEW",
                "site_notice": NOTICE,
                "acquisition_status": status,
                "filename": filename,
                "sha256": sha256,
                "etag": etag,
                "last_modified": last_modified,
                "reason": reason,
                "retrieved_at": _now(),
            }
        )

    def _record_subordinate_failure(
        self,
        parent: ListingEntry,
        page_path: Path,
        source_title: str,
        subordinate: SubordinateEntry,
        status: str,
        reason: str,
        http_status: str = "",
    ) -> None:
        lookup_url = f"{BASE_URL}/en/get_selected_article"
        self._append_source(
            {
                "title": subordinate.title,
                "parent_title": source_title,
                "source_article_id": subordinate.article_id,
                "document_role": "subordinate_legislation",
                "landing_url": parent.landing_url,
                "article_lookup_url": lookup_url,
                "page_snapshot": str(page_path),
                "institution": "Punjab Code — Government of Punjab",
                "jurisdiction": "Punjab",
                "source_type": "Punjab Code",
                "source_status": "UNDER_REVIEW",
                "site_notice": NOTICE,
                "acquisition_status": status,
                "reason": reason,
                "retrieved_at": _now(),
            }
        )
        self._append_download(
            self._manifest_row(
                lookup_url,
                ListingEntry(subordinate.title, parent.landing_url),
                status,
                http_status=http_status,
                reason=reason,
            )
        )

    def _process_pdf(
        self,
        parent: ListingEntry,
        page_path: Path,
        source_title: str,
        pdf: PdfLink,
        attachment_index: int,
        counts: dict[str, int],
    ) -> bool:
        entry = ListingEntry(pdf.title or source_title, parent.landing_url)
        existing_filename = next(
            (
                filename
                for known_url, filename in self._known_downloads
                if known_url == pdf.url and (self.raw_dir / filename).is_file()
            ),
            "",
        )
        if existing_filename:
            checksum = _sha256_file(self.raw_dir / existing_filename)
            self._record_pdf(
                parent,
                page_path,
                source_title,
                pdf,
                attachment_index,
                "DOWNLOADED",
                filename=existing_filename,
                sha256=checksum,
                reason="Already downloaded and checksum verified; no PDF request made.",
            )
            counts["already_present"] += 1
            if pdf.role == "subordinate_legislation":
                counts["subordinate_already_present"] += 1
            return False
        try:
            result = self._download_pdf(pdf.url, entry)
            self._append_download(
                self._manifest_row(**result, entry=entry, status="DOWNLOADED")
            )
            self._known_downloads.add((pdf.url, result["filename"]))
            self._record_pdf(
                parent,
                page_path,
                source_title,
                pdf,
                attachment_index,
                "DOWNLOADED",
                filename=result["filename"],
                sha256=result["sha256"],
                etag=result["etag"],
                last_modified=result["last_modified"],
            )
            counts["downloaded"] += 1
            if pdf.role == "subordinate_legislation":
                counts["subordinate_downloaded"] += 1
        except HttpStatusError as exc:
            status = "BLOCKED" if exc.status in {401, 403, 429} else "FAILED"
            self._append_download(
                self._manifest_row(
                    pdf.url, entry, status, http_status=str(exc.status), reason=str(exc)
                )
            )
            self._record_pdf(
                parent, page_path, source_title, pdf, attachment_index, status, reason=str(exc)
            )
            counts[status.lower()] += 1
            return exc.status in {401, 403, 429}
        except AcquisitionError as exc:
            self._append_download(self._manifest_row(pdf.url, entry, "FAILED", reason=str(exc)))
            self._record_pdf(
                parent, page_path, source_title, pdf, attachment_index, "FAILED", reason=str(exc)
            )
            counts["failed"] += 1
        return False

    def download(self, limit: int | None = None) -> dict[str, int]:
        entries = self._catalog_entries(limit=limit)
        counts = {
            "discovered": len(entries),
            "downloaded": 0,
            "already_present": 0,
            "subordinate_discovered": 0,
            "subordinate_downloaded": 0,
            "subordinate_already_present": 0,
            "failed": 0,
            "blocked": 0,
            "rejected": 0,
        }
        blocked_reason = ""
        for index, entry in enumerate(entries):
            if index % 25 == 0:
                print(f"Processing Punjab Code entry {index + 1}/{len(entries)}", flush=True)
            if blocked_reason:
                self._record_page_failure(entry, "BLOCKED", blocked_reason)
                counts["blocked"] += 1
                continue
            try:
                if not _safe_page_url(entry.landing_url):
                    raise AcquisitionError("Law detail URL is outside the official Punjab Code path.")
                if not self._can_fetch(entry.landing_url):
                    raise HttpStatusError(403, entry.landing_url, "Disallowed by robots.txt")
                page = self._request(entry.landing_url, 10 * 1024 * 1024)
                if not page.headers.get("Content-Type", "").lower().startswith("text/html"):
                    raise AcquisitionError("Punjab Code detail page did not return HTML.")
            except HttpStatusError as exc:
                status = "BLOCKED" if exc.status in {401, 403, 429} else "FAILED"
                self._record_page_failure(entry, status, str(exc), str(exc.status))
                counts[status.lower()] += 1
                if exc.status in {401, 403, 429}:
                    blocked_reason = f"Stopped after HTTP {exc.status}; no further requests were sent."
                continue
            except AcquisitionError as exc:
                self._record_page_failure(entry, "FAILED", str(exc))
                counts["failed"] += 1
                continue

            source_title, pdf_links, subordinate_entries = parse_detail_page(
                page.body.decode("utf-8", "replace"), page.url
            )
            if not source_title or _normal_title(source_title) != _normal_title(entry.title):
                reason = f"Listing/detail title mismatch: listing={entry.title!r}, detail={source_title!r}"
                self._save_page(entry, page.body)
                self._record_page_failure(entry, "REJECTED", reason, str(page.status))
                counts["rejected"] += 1
                continue

            page_path = self._save_page(entry, page.body)
            approved = [link for link in pdf_links if _safe_pdf_url(link.url)]
            rejected_links = [link for link in pdf_links if not _safe_pdf_url(link.url)]
            if rejected_links:
                self._record_page_failure(
                    entry,
                    "REJECTED",
                    f"Skipped {len(rejected_links)} PDF link(s) outside the official uploads path.",
                    str(page.status),
                )
                counts["rejected"] += len(rejected_links)
            if not approved and not rejected_links:
                self._record_page_failure(
                    entry, "FAILED", "No official PDF link was found.", str(page.status)
                )
                counts["failed"] += 1

            for attachment_index, pdf in enumerate(approved, start=1):
                if self._process_pdf(
                    entry, page_path, source_title, pdf, attachment_index, counts
                ):
                    blocked_reason = "Stopped after an access block or rate limit; no further requests were sent."
                    break
            if blocked_reason:
                continue

            counts["subordinate_discovered"] += len(subordinate_entries)
            for subordinate in subordinate_entries:
                try:
                    pdf = self._fetch_subordinate_pdf(page.body, page.url, subordinate)
                except HttpStatusError as exc:
                    status = "BLOCKED" if exc.status in {401, 403, 429} else "FAILED"
                    self._record_subordinate_failure(
                        entry,
                        page_path,
                        source_title,
                        subordinate,
                        status,
                        str(exc),
                        str(exc.status),
                    )
                    counts[status.lower()] += 1
                    if exc.status in {401, 403, 429}:
                        blocked_reason = (
                            f"Stopped after HTTP {exc.status}; no further requests were sent."
                        )
                        break
                    continue
                except AcquisitionError as exc:
                    self._record_subordinate_failure(
                        entry, page_path, source_title, subordinate, "FAILED", str(exc)
                    )
                    counts["failed"] += 1
                    continue
                if self._process_pdf(
                    entry,
                    page_path,
                    source_title,
                    pdf,
                    len(approved) + 1,
                    counts,
                ):
                    blocked_reason = "Stopped after an access block or rate limit; no further requests were sent."
                    break
        return counts


def download(limit: int | None = None, delay: float = 1.0, root: Path = Path(".")) -> dict[str, int]:
    return PunjabCodeDownloader(root=root, delay=delay).download(limit=limit)
