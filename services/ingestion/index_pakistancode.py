"""Index a curated set of extracted Pakistan Code laws for legal retrieval."""

from __future__ import annotations

import csv
import os
import re
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import psycopg2
import requests
from psycopg2.extras import execute_values


PAKISTAN_CODE_HOME = "https://www.pakistancode.gov.pk/"
TARGETS = (
    ("right of access to information act 2017", "Right of Access to Information Act, 2017"),
    ("national commission for human rights act 2012", "National Commission for Human Rights Act, 2012"),
    ("torture and custodial death prevention and punishment act 2022", "Torture and Custodial Death (Prevention and Punishment) Act, 2022"),
    ("right to free and compulsory education act 2012", "Right to Free and Compulsory Education Act, 2012"),
    ("pakistan penal code ppc 1860", "Pakistan Penal Code, 1860"),
    ("code of criminal procedure crpc 1898", "Code of Criminal Procedure, 1898"),
    ("qanun e shahadat order 1984", "Qanun-e-Shahadat Order, 1984"),
    ("prevention of electronic crimes act 2016", "Prevention of Electronic Crimes Act, 2016"),
    ("federal investigation agency act fia 1974", "Federal Investigation Agency Act, 1974"),
    ("muslim family laws ordinance 1961", "Muslim Family Laws Ordinance, 1961"),
    ("family courts act 1964", "Family Courts Act, 1964"),
    ("dissolution of muslim marriages act 1939", "Dissolution of Muslim Marriages Act, 1939"),
    ("guardians and wards act 1890", "Guardians and Wards Act, 1890"),
    ("contract act 1872", "Contract Act, 1872"),
    ("specific relief act 1877", "Specific Relief Act, 1877"),
    ("code of civil procedure cpc 1908", "Code of Civil Procedure, 1908"),
    ("limitation act 1908", "Limitation Act, 1908"),
    ("transfer of property act 1882", "Transfer of Property Act, 1882"),
    ("protection against harassment of women at the work place act 2010", "Protection Against Harassment of Women at the Workplace Act, 2010"),
    ("electronic transactions ordinance 2002", "Electronic Transactions Ordinance, 2002"),
    ("pakistan citizenship act 1951", "Pakistan Citizenship Act, 1951"),
    ("national database and registration authority ordinance nadra 2000", "National Database and Registration Authority Ordinance, 2000"),
    ("companies act 2017", "Companies Act, 2017"),
    ("oil and gas regulatory authority ogra ordinance 2002", "Oil and Gas Regulatory Authority Ordinance, 2002"),
    ("natural gas regulatory authority ordinance 2000", "Natural Gas Regulatory Authority Ordinance, 2000"),
    ("petroleum act 1934", "Petroleum Act, 1934"),
    ("gas infrastructure development cess act 2015", "Gas Infrastructure Development Cess Act, 2015"),
    ("gas theft control and recovery act 2016", "Gas (Theft Control and Recovery) Act, 2016"),
    ("oil and gas regulatory authority amendment ordinance 2026", "Oil and Gas Regulatory Authority (Amendment) Ordinance, 2026"),
)
SECTION_HEADING = re.compile(
    r"^\s*\W*(?:\d+\[)?(\d+[A-Za-z]?|[lLI])(?:\.\s*|,\s+(?=[A-Z]))(.*?)\s*$"
)
# OCR'd Balochistan gazettes often interleave the margin heading column with the
# body column, so the section number lands mid-line after heading words
# ("Short title and 1, (1) This Ordinance...") or alone at line start
# ("1 (1) This Act may be called..."). Both patterns require the number to be
# followed by substantive text, and the parser keeps the longest candidate per
# number, so stray matches are outvoted by real section lines.
INLINE_HEADING_NUMBER = re.compile(
    r"^\s*[A-Za-z‘'“\"(][^\d]*?\s(\d{1,3}[A-Za-z]?)\s*[.,]\s+\S"
)
BARE_NUMBER_LINE = re.compile(r"^\s*(\d{1,3}[A-Za-z]?)\s+(?=[({‘'“A-Z])")
# Gazette footnotes start with a bare number followed by an annotation keyword
# ("1 Substituted vide ...", "2 See ...", "3 ibid", "4 Supra", "5 Note:"). These
# must not be treated as section headings.
FOOTNOTE_NUMBER_LINE = re.compile(
    r"^\s*\d{1,3}[A-Za-z]?\s+(?:Substituted|Inserted|Omitted|Repealed|See|ibid|Ibid|"
    r"Supra|infra|Note|Notes|Vide|vide)\b",
)


class _OCRNumberMatch:
    """Mimics a regex match with group(1)=number and group(2)=rest-of-line text."""

    __slots__ = ("_number", "_rest")

    def __init__(self, number: str, rest: str):
        self._number = number
        self._rest = rest

    def group(self, index: int) -> str:
        if index == 1:
            return self._number
        return self._rest
# Parenthesized numbering: (i), (ii), (1), (2), etc. on their own line or with text.
PAREN_NUMBERING = re.compile(
    r"^\s*\(((?:i{1,3}|iv|v|vi{1,3}|ix|x|\d+))\)\s*(.*)$"
)
ROMAN_TO_ARABIC = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5",
    "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10",
}
SCHEDULE_HEADING = re.compile(
    r"^\s*(?:THE\s+)?(?:(?:FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|"
    r"NINTH|TENTH|ELEVENTH|TWELFTH|THIRTEENTH|FOURTEENTH|FIFTEENTH|"
    r"\d+|[IVXLCDM]+)\s+)?SCHEDULE(?:\s|$|[._:—-]).*$",
)
FORMAL_INSTRUMENT = re.compile(
    r"^\s*[*\d ]*(?:ACT|ORDINANCE|ORDER)\s+NO\.?\s+[A-Z0-9IVXLCM-]+(?:\s+OF\s+\d{4})?\s*$",
    re.IGNORECASE,
)
VECTOR_DIMENSION = 2000
EMBEDDING_BATCH_SIZE = 24
EMBEDDING_MAX_RETRIES = 4
MAX_CHUNK_CHARS = 2400
REFRESH_REVIEW_TITLE_MARKERS = {
    "coasting-vessels act": "OCR-derived section boundaries need manual verification.",
    "estacode": "Compiled reference text needs source-boundary review before rebuilding.",
}


@dataclass(frozen=True)
class SourceRecord:
    title: str
    filename: str
    checksum: str
    source_url: str
    retrieved_at: datetime
    repealed: bool
    pdf_path: Path
    text_path: Path
    institution: str = "Pakistan Code"
    source_homepage: str = PAKISTAN_CODE_HOME
    territorial_extent: Optional[str] = None
    federal: bool = True
    extraction_confidence: float = 0.75
    document_type: str = "statute"


@dataclass(frozen=True)
class Provision:
    provision_id: str
    heading: str
    text: str
    chunks: Tuple[str, ...]


def _normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _load_rows(path: Path) -> List[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Required ingestion manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def select_sources(
    downloads_manifest: Path = Path("data/manifests/downloads.csv"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    extracted_dir: Path = Path("data/extracted/pakistancode"),
    raw_dir: Path = Path("data/raw/pakistancode"),
    all_eligible: bool = False,
) -> List[SourceRecord]:
    """Select exact, eligible target titles from the latest extraction records."""
    extracted = {}
    for row in _load_rows(extraction_manifest):
        extracted[row.get("filename", "")] = row

    selected = {}
    for row in _load_rows(downloads_manifest):
        title = row.get("title", "").strip()
        filename = row.get("filename", "").strip()
        if row.get("status") != "DOWNLOADED" or not title or not filename:
            continue
        normalized_title = _normalized(title)
        repealed = bool(re.search(r"\brepealed\s+by\b", title, re.IGNORECASE))
        if not all_eligible and ("repealed" in normalized_title or "repeal" in normalized_title):
            continue
        if not all_eligible and not any(
            _normalized(target) in normalized_title for target, _ in TARGETS
        ):
            continue
        extraction = extracted.get(filename)
        if not extraction or extraction.get("quality_status") != "TEXT_READY":
            continue
        if extraction.get("indexing_status") in {
            "PARSER_REVIEW_REQUIRED",
            "SOURCE_REVIEW_REQUIRED",
        }:
            continue
        checksum = row.get("sha256", "").strip()
        if not re.fullmatch(r"[a-fA-F0-9]{64}", checksum):
            continue
        pdf_url = row.get("url", "")
        if not pdf_url.startswith("https://www.pakistancode.gov.pk/") and not pdf_url.startswith("https://pakistancode.gov.pk/"):
            continue
        text_path = extracted_dir / f"{Path(filename).stem}.txt"
        pdf_path = raw_dir / filename
        if not text_path.is_file() or not pdf_path.is_file():
            continue
        retrieved_at = _parse_datetime(row.get("downloaded_at", ""))
        selected.setdefault(filename, SourceRecord(
            title=title,
            filename=filename,
            checksum=checksum,
            source_url=pdf_url,
            retrieved_at=retrieved_at,
            repealed=repealed,
            pdf_path=pdf_path,
            text_path=text_path,
        ))
    return sorted(selected.values(), key=lambda record: record.title.casefold())


def _parse_datetime(value: str) -> datetime:
    if value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _set_indexing_status(manifest_path: Path, filename: str, status: str, reason: str) -> None:
    rows = _load_rows(manifest_path)
    if not rows:
        raise RuntimeError(f"Extraction manifest is empty: {manifest_path}")
    fieldnames = list(rows[0].keys())
    matching = [index for index, row in enumerate(rows) if row.get("filename") == filename]
    if not matching:
        raise RuntimeError(f"Could not update extraction status for {filename}.")
    row = rows[matching[-1]]
    row["indexing_status"] = status
    row["reason"] = reason
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".indexed-", dir=str(manifest_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            target.flush()
            os.fsync(target.fileno())
        for attempt in range(5):
            try:
                os.replace(temp_name, manifest_path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1 * (2 ** attempt))
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


ENACTED_MARKER = re.compile(
    r"^\s*(?:It is hereby enacted|.*enacted by the (?:Provincial Assembly|Parliament)"
    r"|NOW, THEREFORE|.*following (?:Ordinance|Act|Order)\s*;)",
    re.IGNORECASE,
)


def _body_start(lines: Sequence[str], title: str) -> int:
    contents_positions = [
        index for index, line in enumerate(lines)
        if re.fullmatch(r"\s*CONTENTS\s*", line, re.IGNORECASE)
    ]
    search_start = contents_positions[0] + 1 if contents_positions else 0
    # Prefer the enactment clause ("It is hereby enacted ... as follows:") which
    # reliably marks the start of the operative body. Amendment acts reference other
    # instruments ("Act No. XXXVI of 2020") that FORMAL_INSTRUMENT would otherwise
    # match far into the document, skipping the real body.
    for index, line in enumerate(lines):
        if index >= search_start and ENACTED_MARKER.match(line):
            return index
    for index, line in enumerate(lines):
        if index >= search_start and FORMAL_INSTRUMENT.match(line):
            return index
    title_core = title.split("(", 1)[0].strip()
    normalized_title = _normalized(title_core)
    for index in range(search_start, len(lines)):
        combined = "".join(lines[index:index + 3])
        if normalized_title and normalized_title in _normalized(combined):
            return index
    for index in range(search_start, len(lines)):
        if re.match(r"^\s*AN\s+(?:ACT|ORDINANCE)\s*$", lines[index], re.IGNORECASE):
            return index
    return search_start


def _split_long_text(text: str, limit: int = MAX_CHUNK_CHARS) -> Tuple[str, ...]:
    pieces = []
    current = ""
    for paragraph in text.splitlines():
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        while len(paragraph) > limit:
            split_at = paragraph.rfind(" ", 0, limit + 1)
            if split_at < 1:
                split_at = limit
            piece, paragraph = paragraph[:split_at].strip(), paragraph[split_at:].strip()
            if current:
                pieces.append(current)
                current = ""
            pieces.append(piece)
        if not paragraph:
            continue
        candidate = f"{current}\n{paragraph}" if current else paragraph
        if len(candidate) > limit and current:
            pieces.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        pieces.append(current)
    return tuple(pieces)


def parse_provisions(
    text: str,
    title: str,
    source_namespace: str = "pakistancode",
) -> List[Provision]:
    """Parse numbered principal-law sections, excluding a leading contents page."""
    lines = text.splitlines()
    start = _body_start(lines, title)

    # Preprocess: merge parenthesized numbering markers with following text lines.
    # Handles (i)/(ii)/(iii) roman and (1)/(2)/(3) arabic numbering on separate lines.
    # A merged "(N)" sub-clause must not outvote a real top-level section "N." that
    # appears elsewhere in the document (e.g. KP gazettes where a long sub-clause run
    # is longer than the short real section). Track which numbers have a real bare or
    # inline section marker and skip merging parenthesized markers for those numbers.
    real_section_numbers = set()
    for line in lines:
        bare_marker = re.fullmatch(r"\s*(\d{1,3})\.\s*", line)
        if bare_marker:
            real_section_numbers.add(bare_marker.group(1))
            continue
        inline_marker = re.match(r"^\s*\d+\[(\d{1,3})\.\s+\S", line)
        if inline_marker:
            real_section_numbers.add(inline_marker.group(1))

    merged_lines: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        paren_match = PAREN_NUMBERING.match(line)
        if paren_match:
            marker = paren_match.group(1)
            inline_text = paren_match.group(2).strip()
            # Convert roman to arabic for consistent numbering
            if marker in ROMAN_TO_ARABIC:
                marker = ROMAN_TO_ARABIC[marker]
            if marker in real_section_numbers:
                # Keep the sub-clause marker as-is; it will not match SECTION_HEADING
                # because it stays parenthesized, so it cannot create a false section.
                merged_lines.append(line)
            elif inline_text:
                merged_lines.append(f"{marker}. {inline_text}")
            elif i + 1 < len(lines) and lines[i + 1].strip():
                merged_lines.append(f"{marker}. {lines[i + 1].strip()}")
                i += 1
            else:
                merged_lines.append(line)
        else:
            merged_lines.append(line)
        i += 1
    lines = merged_lines

    candidates: Dict[str, Tuple[int, str, str]] = {}
    current_number: Optional[str] = None
    current_heading = ""
    current_lines: List[str] = []
    current_start = 0
    in_schedule = False

    def save_current():
        if current_number is None:
            return
        section_text = "\n".join(current_lines).strip()
        if not section_text:
            return
        heading = current_heading
        if not heading:
            heading = next(
                (line.strip() for line in current_lines[1:] if line.strip()),
                f"Section {current_number}",
            )
        existing = candidates.get(current_number)
        if existing is None or len(section_text) > len(existing[1]):
            candidates[current_number] = (current_start, section_text, heading[:200])

    for line_index, line in enumerate(lines[start:], start):
        if not in_schedule and SCHEDULE_HEADING.match(line):
            save_current()
            current_number = "schedule"
            current_heading = line.strip() or "Schedule"
            current_lines = [line.strip()]
            current_start = line_index
            in_schedule = True
            continue
        if in_schedule:
            current_lines.append(line)
            continue
        if re.match(r"^\s*\(\s*\d+\.\d+\b", line):
            if current_number is not None:
                current_lines.append(line)
            continue
        match = SECTION_HEADING.match(line)
        if not match:
            # OCR'd two-column gazettes: heading words and the section number
            # share one line ("Short title and 1, (1) This Ordinance..."), or
            # the number starts the line bare ("1 (1) This Act may be called").
            inline_match = INLINE_HEADING_NUMBER.match(line)
            if inline_match:
                match = _OCRNumberMatch(inline_match.group(1), line[inline_match.end() - 1 :].strip())
            elif not FOOTNOTE_NUMBER_LINE.match(line):
                bare_match = BARE_NUMBER_LINE.match(line)
                if bare_match:
                    match = _OCRNumberMatch(bare_match.group(1), line[bare_match.end() - 1 :].strip())
        if not match and re.fullmatch(r"\s*[lLI]\s*", line):
            following_heading = next(
                (candidate.strip() for candidate in lines[line_index + 1:] if candidate.strip()),
                "",
            )
            if re.match(r"^Short titl[ec]\b", following_heading, re.IGNORECASE):
                line = "1."
                match = SECTION_HEADING.match(line)
        if match:
            number = match.group(1)
            if number in {"l", "L", "I"}:
                heading_preview = match.group(2).strip()
                if not heading_preview:
                    heading_preview = next(
                        (candidate.strip() for candidate in lines[line_index + 1:] if candidate.strip()),
                        "",
                    )
                if not re.match(r"^Short titl[ec]\b", heading_preview, re.IGNORECASE):
                    if current_number is not None:
                        current_lines.append(line)
                    continue
                number = "1"
            if len(number) >= 4 and number.isdigit():
                if current_number is not None:
                    current_lines.append(line)
                continue
            if number.isdigit() and number.startswith("0"):
                # Schedule-table rows like "01." are not principal-law sections.
                if current_number is not None:
                    current_lines.append(line)
                continue
            heading_preview = match.group(2).strip()
            if not heading_preview:
                heading_preview = next(
                    (candidate.strip() for candidate in lines[line_index + 1:] if candidate.strip()),
                    "",
                )
            comma_heading = re.match(r"^\s*\W*\d+[A-Za-z]?,\s+", line)
            if re.match(r"^\((?:seal|signature)(?:\.)?\)(?:\s|$)", heading_preview, re.IGNORECASE) or (
                comma_heading
                and (
                    re.match(r"^(?:Pakistan Penal Code|Ext\.|Pt\.|Art\.|Sch\.|Schedule\b)", heading_preview, re.IGNORECASE)
                    or re.search(r"\b(?:road|line|street)\s*,", heading_preview, re.IGNORECASE)
                )
            ) or re.match(r"^\W*(?:omitted|repealed)\b", heading_preview, re.IGNORECASE):
                if current_number is not None:
                    current_lines.append(line)
                continue
            amendment_clause = re.match(
                r"^\W*(?:amendment|insertion|substitution)\b",
                current_heading,
                re.IGNORECASE,
            )
            if (
                amendment_clause
                and re.fullmatch(r"\d+[A-Za-z]", number)
                and current_number is not None
            ):
                current_lines.append(line)
                continue
            save_current()
            current_number = number
            current_heading = match.group(2).split(".__", 1)[0].strip().rstrip("_").strip()[:200]
            current_lines = [line.strip()]
            current_start = line_index
        elif current_number is not None:
            current_lines.append(line)
    save_current()

    provisions = []
    for number, (position, section_text, heading) in sorted(
        candidates.items(), key=lambda item: item[1][0]
    ):
        provision_id = (
            f"{source_namespace}:{_slug(title)}:schedule"
            if number == "schedule"
            else f"{source_namespace}:{_slug(title)}:section:{number}"
        )
        chunks = _split_long_text(section_text)
        context_label = heading if number == "schedule" else f"Section {number}: {heading}"
        contextual_chunks = tuple(
            f"{title}\n{context_label}\n{chunk}".strip()
            for chunk in chunks
        )
        provisions.append(Provision(
            provision_id=provision_id,
            heading=heading or f"Section {number}",
            text=section_text,
            chunks=contextual_chunks,
        ))
    return provisions


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def embedding_vectors(texts: Sequence[str], base_url: str, api_key: str, model: str) -> List[List[float]]:
    if not base_url or not api_key or not model:
        raise RuntimeError("PARANINE_BASE_URL, PARANINE_API_KEY, and PARANINE_EMBEDDING_MODEL are required.")
    vectors = []
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = texts[offset:offset + EMBEDDING_BATCH_SIZE]
        for attempt in range(EMBEDDING_MAX_RETRIES + 1):
            try:
                response = requests.post(
                    f"{base_url.rstrip('/')}/embeddings",
                    json={"model": model, "input": list(batch)},
                    headers=headers,
                    timeout=120,
                )
            except (requests.ConnectionError, requests.Timeout):
                if attempt == EMBEDDING_MAX_RETRIES:
                    raise
                time.sleep(min(2 ** attempt, 30))
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == EMBEDDING_MAX_RETRIES:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 2 ** attempt
                except ValueError:
                    delay = 2 ** attempt
                time.sleep(min(max(delay, 0), 30))
                continue
            response.raise_for_status()
            break
        response.raise_for_status()
        data = response.json().get("data", [])
        if len(data) != len(batch):
            raise RuntimeError(
                f"Embedding service returned {len(data)} vectors for a batch of {len(batch)}."
            )
        data = sorted(data, key=lambda item: item.get("index", 0))
        for item in data:
            vector = item.get("embedding")
            if not isinstance(vector, list) or len(vector) < VECTOR_DIMENSION:
                raise RuntimeError("Embedding service returned a missing or undersized vector.")
            vectors.append([float(value) for value in vector[:VECTOR_DIMENSION]])
    return vectors


def _database_connection():
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights",
    )
    parsed = urllib.parse.urlparse(database_url)
    return psycopg2.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        dbname=parsed.path.lstrip("/"),
        user=parsed.username,
        password=parsed.password,
    )


def _ensure_source(
    cursor,
    institution: str = "Pakistan Code",
    homepage: str = PAKISTAN_CODE_HOME,
) -> int:
    cursor.execute(
        "SELECT id FROM legal_sources WHERE institution = %s AND homepage = %s ORDER BY id LIMIT 1",
        (institution, homepage),
    )
    row = cursor.fetchone()
    if row:
        return row[0]
    cursor.execute(
        "INSERT INTO legal_sources (institution, homepage, tier) VALUES (%s, %s, 1) RETURNING id",
        (institution, homepage),
    )
    return cursor.fetchone()[0]


def _existing_version_status(connection, record: SourceRecord) -> Optional[str]:
    cursor = connection.cursor()
    try:
        cursor.execute(
            """SELECT dv.id, dv.document_id, d.title
               FROM document_versions dv
               JOIN documents d ON d.id = dv.document_id
               WHERE dv.checksum = %s
               ORDER BY dv.id LIMIT 1""",
            (record.checksum,),
        )
        version = cursor.fetchone()
        if not version:
            return None
        version_id, document_id, title = version
        if title != record.title:
            raise RuntimeError(f"Checksum for {record.filename} is already linked to a different title.")
        cursor.execute(
            """SELECT count(c.id), count(c.id) FILTER (WHERE c.embedding_reduced IS NOT NULL)
               FROM provisions p LEFT JOIN chunks c ON c.provision_id = p.id
               WHERE p.document_version_id = %s""",
            (version_id,),
        )
        chunk_count, embedded_chunk_count = cursor.fetchone()
        if chunk_count and chunk_count == embedded_chunk_count:
            return "already_indexed"
        if chunk_count or embedded_chunk_count:
            raise RuntimeError(f"Existing version for {record.title} is incomplete; refusing duplicate or partial indexing.")
        return None
    finally:
        cursor.close()


def _embed_provisions(provisions: Sequence[Provision], base_url: str, api_key: str, model: str):
    flat_chunks = [chunk for provision in provisions for chunk in provision.chunks]
    vectors = embedding_vectors(flat_chunks, base_url, api_key, model)
    if len(vectors) != len(flat_chunks):
        raise RuntimeError("Embedding count did not match the extracted chunk count.")
    return flat_chunks, vectors


def _insert_provisions_and_chunks(
    cursor,
    version_id: int,
    record: SourceRecord,
    provisions: Sequence[Provision],
    flat_chunks: Sequence[str],
    vectors: Sequence[Sequence[float]],
) -> None:
    provision_rows = [
        (
            version_id,
            item.provision_id,
            item.heading,
            item.text,
            record.extraction_confidence,
        )
        for item in provisions
    ]
    inserted_provisions = execute_values(
        cursor,
        """INSERT INTO provisions
           (document_version_id, provision_id, heading, text, extraction_confidence)
           VALUES %s RETURNING id, provision_id""",
        provision_rows,
        template="(%s, %s, %s, %s, %s)",
        page_size=500,
        fetch=True,
    )
    provision_ids = {provision_id: row_id for row_id, provision_id in inserted_provisions}
    chunk_rows = []
    index = 0
    for provision in provisions:
        db_provision_id = provision_ids[provision.provision_id]
        for _chunk in provision.chunks:
            vector_text = "[" + ",".join(f"{value:.8f}" for value in vectors[index]) + "]"
            chunk_rows.append((db_provision_id, flat_chunks[index], vector_text))
            index += 1
    execute_values(
        cursor,
        """INSERT INTO chunks (provision_id, chunk_text, embedding_reduced)
           VALUES %s""",
        chunk_rows,
        template="(%s, %s, %s::vector)",
        page_size=32,
    )


def _existing_version_matches(
    connection,
    record: SourceRecord,
    provisions: Sequence[Provision],
) -> bool:
    cursor = connection.cursor()
    try:
        cursor.execute(
            """SELECT dv.id, d.title
               FROM document_versions dv
               JOIN documents d ON d.id = dv.document_id
               WHERE dv.checksum = %s
               ORDER BY dv.id LIMIT 1""",
            (record.checksum,),
        )
        version = cursor.fetchone()
        if not version:
            return False
        version_id, title = version
        if title != record.title:
            raise RuntimeError(f"Checksum for {record.filename} is already linked to a different title.")
        cursor.execute(
            """SELECT p.provision_id, p.heading, p.text, c.chunk_text
               FROM provisions p
               LEFT JOIN chunks c ON c.provision_id = p.id
               WHERE p.document_version_id = %s
               ORDER BY p.provision_id, c.id""",
            (version_id,),
        )
        stored = {}
        for provision_id, heading, text, chunk_text in cursor.fetchall():
            stored.setdefault(provision_id, [heading, text, []])
            if chunk_text is not None:
                stored[provision_id][2].append(chunk_text)
        expected = {
            provision.provision_id: [provision.heading, provision.text, list(provision.chunks)]
            for provision in provisions
        }
        return stored == expected
    finally:
        cursor.close()


def _refresh_indexed_source(
    connection,
    record: SourceRecord,
    provisions: Sequence[Provision],
    flat_chunks: Sequence[str],
    vectors: Sequence[Sequence[float]],
) -> str:
    cursor = connection.cursor()
    try:
        cursor.execute(
            """SELECT dv.id, dv.document_id, d.title
               FROM document_versions dv
               JOIN documents d ON d.id = dv.document_id
               WHERE dv.checksum = %s
               ORDER BY dv.id LIMIT 1""",
            (record.checksum,),
        )
        version = cursor.fetchone()
        if not version:
            raise RuntimeError(f"Cannot refresh missing indexed version for {record.title}.")
        version_id, document_id, title = version
        if title != record.title:
            raise RuntimeError(f"Checksum for {record.filename} is already linked to a different title.")
        cursor.execute(
            """DELETE FROM chunks c USING provisions p
               WHERE c.provision_id = p.id AND p.document_version_id = %s""",
            (version_id,),
        )
        cursor.execute(
            "DELETE FROM provisions WHERE document_version_id = %s",
            (version_id,),
        )
        _insert_provisions_and_chunks(
            cursor, version_id, record, provisions, flat_chunks, vectors
        )
        cursor.execute(
            "UPDATE documents SET ingest_status = 'INDEXED' WHERE id = %s",
            (document_id,),
        )
        connection.commit()
        return "refreshed"
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def _index_source(connection, source_id: int, record: SourceRecord, provisions: Sequence[Provision],
                  flat_chunks: Sequence[str], vectors: Sequence[Sequence[float]]) -> str:
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT id FROM documents WHERE source_id = %s AND title = %s ORDER BY id LIMIT 1",
            (source_id, record.title),
        )
        document = cursor.fetchone()
        if document:
            document_id = document[0]
        else:
            year_match = re.search(r"\b(?:18|19|20)\d{2}\b", record.title)
            cursor.execute(
                """INSERT INTO documents
                   (source_id, title, year, doc_type, federal, territorial_extent, status, ingest_status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'INDEXING')
                   RETURNING id""",
                (
                    source_id,
                    record.title,
                    int(year_match.group(0)) if year_match else None,
                    record.document_type,
                    record.federal,
                    record.territorial_extent,
                    "repealed_under_review" if record.repealed else "under_review",
                ),
            )
            document_id = cursor.fetchone()[0]

        cursor.execute(
            "SELECT id, document_id FROM document_versions WHERE checksum = %s ORDER BY id LIMIT 1",
            (record.checksum,),
        )
        existing_version = cursor.fetchone()
        if existing_version:
            version_id, existing_document_id = existing_version
            if existing_document_id != document_id:
                raise RuntimeError(f"Checksum for {record.filename} is already linked to a different title.")
            cursor.execute(
                """SELECT count(c.id), count(c.id) FILTER (WHERE c.embedding_reduced IS NOT NULL)
                   FROM provisions p LEFT JOIN chunks c ON c.provision_id = p.id
                   WHERE p.document_version_id = %s""",
                (version_id,),
            )
            chunk_count, embedded_chunk_count = cursor.fetchone()
            if chunk_count and chunk_count == embedded_chunk_count:
                connection.commit()
                return "already_indexed"
            if chunk_count or embedded_chunk_count:
                raise RuntimeError(f"Existing version for {record.title} is incomplete; refusing duplicate or partial indexing.")
        else:
            cursor.execute(
                """INSERT INTO document_versions
                   (document_id, source_url, retrieved_at, checksum, file_path, under_review, status)
                   VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                   RETURNING id""",
                (
                    document_id,
                    record.source_url,
                    record.retrieved_at,
                    record.checksum or None,
                    str(record.pdf_path),
                    "historical_repealed_under_review" if record.repealed else "official_source_under_review",
                ),
            )
            version_id = cursor.fetchone()[0]

        _insert_provisions_and_chunks(
            cursor, version_id, record, provisions, flat_chunks, vectors
        )
        cursor.execute(
            "UPDATE documents SET ingest_status = 'INDEXED' WHERE id = %s",
            (document_id,),
        )
        connection.commit()
        return "indexed"
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def index_pakistancode(
    dry_run: bool = False,
    all_eligible: bool = False,
    refresh_changed: bool = False,
    downloads_manifest: Path = Path("data/manifests/downloads.csv"),
    extraction_manifest: Path = Path("data/manifests/extracted.csv"),
    extracted_dir: Path = Path("data/extracted/pakistancode"),
) -> dict:
    records = select_sources(
        downloads_manifest,
        extraction_manifest,
        extracted_dir,
        all_eligible=all_eligible,
    )
    if not records:
        raise RuntimeError("No eligible Pakistan Code text records were found.")

    parsed = []
    parse_failures = []
    for record in records:
        text = record.text_path.read_text(encoding="utf-8")
        provisions = parse_provisions(text, record.title)
        if not provisions:
            parse_failures.append(record)
        else:
            parsed.append((record, provisions))

    counts = {
        "eligible": len(records),
        "selected": len(parsed),
        "indexed": 0,
        "refreshed": 0,
        "already_indexed": 0,
        "refresh_required": 0,
        "refresh_review_required": 0,
        "provisions": 0,
        "chunks": 0,
        "repealed": sum(record.repealed for record, _ in parsed),
        "parse_review_required": len(parse_failures),
    }
    for record, provisions in parsed:
        chunk_count = sum(len(provision.chunks) for provision in provisions)
        counts["provisions"] += len(provisions)
        counts["chunks"] += chunk_count
        if not all_eligible:
            print(f"{record.title}: {len(provisions)} sections, {chunk_count} chunks, under review")

    if dry_run:
        if refresh_changed:
            from dotenv import load_dotenv

            load_dotenv(Path(".env"))
            connection = _database_connection()
            try:
                cursor = connection.cursor()
                try:
                    cursor.execute("SET TRANSACTION READ ONLY")
                finally:
                    cursor.close()
                for record, provisions in parsed:
                    if _existing_version_status(connection, record) == "already_indexed" and not _existing_version_matches(
                        connection, record, provisions
                    ):
                        counts["refresh_required"] += 1
                        if any(marker in record.title.casefold() for marker in REFRESH_REVIEW_TITLE_MARKERS):
                            counts["refresh_review_required"] += 1
            finally:
                connection.rollback()
                connection.close()
        print(
            f"Dry run: {counts['eligible']} eligible PDFs; {counts['selected']} parseable documents, "
            f"{counts['provisions']} sections, {counts['chunks']} chunks; "
            f"{counts['repealed']} explicitly repealed titles and "
            f"{counts['parse_review_required']} documents need parser review; "
            f"{counts['refresh_required']} indexed versions differ from parser output "
            f"({counts['refresh_review_required']} held for manual source-boundary review)."
            if refresh_changed else
            f"Dry run: {counts['eligible']} eligible PDFs; {counts['selected']} parseable documents, "
            f"{counts['provisions']} sections, {counts['chunks']} chunks; "
            f"{counts['repealed']} explicitly repealed titles and "
            f"{counts['parse_review_required']} documents need parser review."
        )
        for record in parse_failures[:10]:
            print(f"Parser review required: {record.title} ({record.filename})")
        return counts

    from dotenv import load_dotenv

    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")
    connection = _database_connection()
    try:
        for record in parse_failures:
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "PARSER_REVIEW_REQUIRED",
                "No numbered sections were detected; skipped to avoid incomplete or fabricated provision citations.",
            )
        indexing_status_by_filename = {
            row.get("filename", ""): row.get("indexing_status", "")
            for row in _load_rows(extraction_manifest)
        }
        cursor = connection.cursor()
        try:
            source_id = _ensure_source(cursor)
            connection.commit()
        finally:
            cursor.close()

        for document_index, (record, provisions) in enumerate(parsed, 1):
            status = _existing_version_status(connection, record)
            if status == "already_indexed":
                if refresh_changed and not _existing_version_matches(connection, record, provisions):
                    counts["refresh_required"] += 1
                    review_marker = next(
                        (
                            marker for marker in REFRESH_REVIEW_TITLE_MARKERS
                            if marker in record.title.casefold()
                        ),
                        None,
                    )
                    if review_marker:
                        reason = REFRESH_REVIEW_TITLE_MARKERS[review_marker]
                        _set_indexing_status(
                            extraction_manifest,
                            record.filename,
                            "PARSER_REVIEW_REQUIRED",
                            reason,
                        )
                        counts["refresh_review_required"] += 1
                        print(f"  held for parser review: {record.title} ({reason})")
                        continue
                    print(f"Refreshing {document_index}/{len(parsed)}: {record.title}")
                    flat_chunks, vectors = _embed_provisions(provisions, base_url, api_key, model)
                    status = _refresh_indexed_source(
                        connection, record, provisions, flat_chunks, vectors
                    )
                    counts[status] += 1
                    _set_indexing_status(
                        extraction_manifest,
                        record.filename,
                        "INDEXED",
                        "Refreshed from checksum-verified Pakistan Code text; source remains under review and currentness has not been verified.",
                    )
                    indexing_status_by_filename[record.filename] = "INDEXED"
                    print(f"  refreshed: {len(provisions)} sections, {len(flat_chunks)} chunks")
                    continue
                counts[status] += 1
                if indexing_status_by_filename.get(record.filename) != "INDEXED":
                    _set_indexing_status(
                        extraction_manifest,
                        record.filename,
                        "INDEXED",
                        "Indexed from the official Pakistan Code text; source remains under review and currentness has not been verified.",
                    )
                    indexing_status_by_filename[record.filename] = "INDEXED"
                if document_index == 1 or document_index % 25 == 0:
                    print(f"Resumed {document_index}/{len(parsed)} documents.")
                continue
            print(f"Embedding and indexing {document_index}/{len(parsed)}: {record.title}")
            flat_chunks, vectors = _embed_provisions(provisions, base_url, api_key, model)
            status = _index_source(connection, source_id, record, provisions, flat_chunks, vectors)
            counts[status] += 1
            _set_indexing_status(
                extraction_manifest,
                record.filename,
                "INDEXED",
                "Indexed from the official Pakistan Code text; source remains under review and currentness has not been verified.",
            )
            indexing_status_by_filename[record.filename] = "INDEXED"
            print(f"  {status}: {len(provisions)} sections, {len(flat_chunks)} chunks")
    finally:
        connection.close()
    return counts
