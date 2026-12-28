"""Answer generation endpoint for legal questions.

Workflow:
1. Receive a user question via POST JSON `{ "question": "..." }`.
2. Embed the query using the Paranine embedding model (same as /search).
3. Retrieve the top N provision chunks via the reduced‑dim vector index.
4. Build a system prompt that instructs the LLM to:
   - Answer in plain English.
   - Cite only the provision IDs supplied as evidence.
   - Return a JSON object with fields:
       * answer (string)
       * citations (list of provision_id strings)
       * disclaimer (string)
   - Never fabricate a citation.
5. Call the Paranine chat completion endpoint.
6. Parse the returned JSON (fallback to raw text on parse error).
7. Return the structured response.
"""

import os, json, re, urllib.parse
from datetime import date, datetime
from typing import List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
import requests, psycopg2

router = APIRouter()

# Load environment (same logic as api/main.py)
from pathlib import Path
env_path = Path('.env')
if env_path.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_path)
    except Exception:
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                k, v = line.split('=', 1)
                os.environ[k.strip()] = v.strip()

BASE_URL = os.getenv('PARANINE_BASE_URL')
API_KEY = os.getenv('PARANINE_API_KEY')
EMB_MODEL = os.getenv('PARANINE_EMBEDDING_MODEL') or 'paranine/qwen3-embedding'
CHAT_MODEL = os.getenv('PARANINE_CHAT_MODEL') or 'paranine/gpt-oss-120b(high)'

DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
parsed = urllib.parse.urlparse(DB_URL)
conninfo = (
    f"host={parsed.hostname} "
    f"port={parsed.port or 5432} "
    f"dbname={parsed.path.lstrip('/')} "
    f"user={parsed.username} "
    f"password={parsed.password}"
)

class AskRequest(BaseModel):
    question: str
    top_k: int = 10  # cap on distinct jurisdiction sources returned
    jurisdiction: Optional[str] = None


JURISDICTIONS = {
    "Federal",
    "Punjab",
    "Sindh",
    "Khyber Pakhtunkhwa",
    "Balochistan",
}

class SourceResult(BaseModel):
    provision_id: str
    document_title: Optional[str] = None
    jurisdiction: Optional[str] = None
    heading: Optional[str] = None
    excerpt: str
    source_url: Optional[str] = None
    institution: Optional[str] = None
    publication_date: Optional[date] = None
    effective_period: Optional[str] = None
    document_status: Optional[str] = None
    version_status: Optional[str] = None
    under_review: Optional[bool] = None
    retrieved_at: Optional[datetime] = None

class AskResponse(BaseModel):
    answer: str
    citations: List[str]
    disclaimer: str
    sources: List[SourceResult] = Field(default_factory=list)

def get_db_conn():
    return psycopg2.connect(conninfo)

def embed_text(text: str) -> List[float]:
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    payload = {"model": EMB_MODEL, "input": text}
    try:
        resp = requests.post(f"{BASE_URL}/embeddings", json=payload, headers=headers, timeout=30, verify=False)
        resp.raise_for_status()
        vec = resp.json()["data"][0]["embedding"]
        # Truncate to 2000 for the reduced column
        return vec[:2000]
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Embedding service error: {e}")

def title_match_patterns(question: str) -> List[str]:
    words = [
        word for word in re.findall(r"[a-z0-9]+", question.casefold())
        if word not in {
            "a", "an", "and", "are", "about", "does", "for", "from", "how",
            "is", "law", "of", "or", "please", "section", "the", "what",
            "which", "who", "why", "with",
        }
    ]
    patterns = set()
    for window_size in (4, 3, 2):
        for start in range(max(0, len(words) - window_size + 1)):
            phrase = words[start:start + window_size]
            if len(phrase) == window_size:
                patterns.add("%" + "%".join(phrase) + "%")

    aliases = {
        "cpc": "%code%civil%procedure%",
        "crpc": "%code%criminal%procedure%",
        "fia": "%federal%investigation%agency%",
        "ogra": "%oil%gas%regulatory%authority%",
        "peca": "%prevention%electronic%crimes%",
        "ppc": "%pakistan%penal%code%",
        "qso": "%qanun%shahadat%",
    }
    for word in words:
        if word in aliases:
            patterns.add(aliases[word])
    return sorted(patterns)


def lexical_query(question: str) -> str:
    stop_words = {
        "a", "am", "an", "and", "are", "about", "be", "can", "do", "does",
        "for", "from", "have", "how", "i", "if", "in", "is", "it", "me",
        "my", "of", "on", "or", "please", "say", "section", "the", "this",
        "to", "was", "what", "when", "where", "which", "who", "why", "with",
        "would", "article", "act", "law",
    }
    terms = {
        term for term in re.findall(r"[a-z0-9]+", question.casefold())
        if term not in stop_words and len(term) > 2
    }
    if terms.intersection({"arrest", "arrested", "arresting", "detain", "detained", "detention"}):
        terms.update({"arrest", "detain", "detention", "custody", "magistrate", "bail"})
    if terms.intersection({"divorce", "divorced", "marriage", "married", "talaq", "dower", "maintenance"}):
        terms.update({"dissolution", "marriage", "family", "courts", "muslim", "personal", "law"})
    if terms.intersection({"custody", "guardianship", "guardian", "wards"}):
        terms.update({"guardians", "wards", "custody", "family", "courts"})
    # Drop generic terms that are substrings of a more specific retained term
    # (e.g. "right" inside "rights") so broad matches cannot crowd out the
    # topic-bearing term.
    specific = {
        term for term in terms
        if not any(other != term and term in other for other in terms)
    }
    terms = specific or terms
    # Rank terms by specificity so rare, topic-bearing terms (e.g. "divorce")
    # are matched before generic ones (e.g. "rights") in lexical ranking.
    weights = {term: len(term) + (2 if term in specific else 0) for term in terms}
    ordered = sorted(terms, key=lambda term: (-weights[term], term))
    return " | ".join(ordered)

def retrieve_evidence(
    query_vec: List[float],
    top_k: int,
    question: str = "",
    jurisdiction: Optional[str] = None,
):
    sql = """
        WITH vector_candidates AS (
            SELECT c.id AS chunk_id,
                   c.embedding_reduced <=> %s::vector AS distance,
                   row_number() OVER (
                       PARTITION BY p.provision_id ORDER BY c.embedding_reduced <=> %s::vector
                   ) AS chunk_rank
            FROM chunks c
            JOIN provisions p ON p.id = c.provision_id
            LEFT JOIN document_versions dv ON dv.id = p.document_version_id
            LEFT JOIN documents d ON d.id = dv.document_id
            WHERE c.embedding_reduced IS NOT NULL
              AND COALESCE(d.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(dv.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'
        ),
        vector_hits AS (
            SELECT chunk_id, row_number() OVER (ORDER BY distance) AS hit_rank
            FROM vector_candidates
            WHERE chunk_rank = 1
            ORDER BY distance
            LIMIT 30
        ),
        lexical_query AS (
            SELECT to_tsquery('english', %s) AS terms
        ),
        lexical_candidates AS (
            SELECT c.id AS chunk_id,
                   ts_rank_cd(
                       to_tsvector('english', concat_ws(' ', d.title, p.heading, c.chunk_text)),
                       q.terms
                   ) AS relevance,
                   row_number() OVER (
                       PARTITION BY p.provision_id
                       ORDER BY ts_rank_cd(
                           to_tsvector('english', concat_ws(' ', d.title, p.heading, c.chunk_text)),
                           q.terms
                       ) DESC
                   ) AS chunk_rank
            FROM chunks c
            JOIN provisions p ON p.id = c.provision_id
            LEFT JOIN document_versions dv ON dv.id = p.document_version_id
            LEFT JOIN documents d ON d.id = dv.document_id
            CROSS JOIN lexical_query q
            WHERE to_tsvector(
                      'english',
                      concat_ws(' ', d.title, p.heading, c.chunk_text)
                  ) @@ q.terms
              AND c.embedding_reduced IS NOT NULL
              AND COALESCE(d.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(dv.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'
        ),
        lexical_hits AS (
            SELECT chunk_id, row_number() OVER (ORDER BY relevance DESC) AS hit_rank
            FROM lexical_candidates
            WHERE chunk_rank = 1
              AND relevance >= 1.6
            ORDER BY relevance DESC
            LIMIT 30
        ),
        title_candidates AS (
            SELECT c.id AS chunk_id,
                   c.embedding_reduced <=> %s::vector AS distance,
                   row_number() OVER (
                       PARTITION BY p.provision_id ORDER BY c.embedding_reduced <=> %s::vector
                   ) AS chunk_rank
            FROM chunks c
            JOIN provisions p ON p.id = c.provision_id
            LEFT JOIN document_versions dv ON dv.id = p.document_version_id
            LEFT JOIN documents d ON d.id = dv.document_id
            WHERE d.title ILIKE ANY(%s)
              AND c.embedding_reduced IS NOT NULL
              AND COALESCE(d.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(dv.status, '') NOT ILIKE '%%repeal%%'
              AND COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'
        ),
        title_hits AS (
            SELECT chunk_id, row_number() OVER (ORDER BY distance) AS hit_rank
            FROM title_candidates
            WHERE chunk_rank = 1
            ORDER BY distance
            LIMIT 15
        ),
        candidate_scores AS (
            SELECT chunk_id, 1.0 / (60 + hit_rank) AS score FROM vector_hits
            UNION ALL
            SELECT chunk_id, 2.0 / (60 + hit_rank) AS score FROM lexical_hits
            UNION ALL
            SELECT chunk_id, 1.5 / (60 + hit_rank) AS score FROM title_hits
        ),
        ranked_chunks AS (
            SELECT chunk_id, SUM(score) AS fusion_score
            FROM candidate_scores
            GROUP BY chunk_id
        ),
        ranked_provisions AS (
            SELECT r.chunk_id, r.fusion_score,
                   row_number() OVER (
                       PARTITION BY p.provision_id ORDER BY r.fusion_score DESC, c.id
                   ) AS provision_rank
            FROM ranked_chunks r
            JOIN chunks c ON c.id = r.chunk_id
            JOIN provisions p ON p.id = c.provision_id
        ),
        jurisdiction_ranked AS (
            SELECT r.chunk_id,
                   r.fusion_score,
                   CASE
                       WHEN %s <> '' AND COALESCE(d.territorial_extent, '') ILIKE %s THEN 0
                       WHEN d.federal IS TRUE THEN 1
                       ELSE 2
                   END AS jurisdiction_priority,
                   row_number() OVER (
                       PARTITION BY CASE
                           WHEN d.federal IS TRUE AND COALESCE(d.territorial_extent, '') <> ''
                               THEN 'Federal: ' || d.territorial_extent
                           WHEN d.federal IS TRUE THEN 'Federal'
                           ELSE COALESCE(NULLIF(d.territorial_extent, ''), 'Not specified')
                       END
                       ORDER BY r.fusion_score DESC, c.id
                   ) AS jurisdiction_rank
            FROM ranked_provisions r
            JOIN chunks c ON c.id = r.chunk_id
            JOIN provisions p ON p.id = c.provision_id
            LEFT JOIN document_versions dv ON dv.id = p.document_version_id
            LEFT JOIN documents d ON d.id = dv.document_id
            WHERE r.provision_rank = 1
        ),
        selected_evidence AS (
            SELECT r.chunk_id, r.jurisdiction_priority, r.jurisdiction_rank,
                   row_number() OVER (
                       ORDER BY r.jurisdiction_priority, r.fusion_score DESC
                   ) AS overall_rank
            FROM jurisdiction_ranked r
            WHERE r.jurisdiction_rank <=
                CASE WHEN r.jurisdiction_priority IN (0, 1) THEN 2 ELSE 1 END
        )
        SELECT p.provision_id, p.heading, p.text, c.chunk_text,
               1 - (c.embedding_reduced <=> %s::vector) AS similarity,
               d.title, dv.source_url, ls.institution, dv.publication_date,
               dv.effective_period, d.status, dv.status, dv.under_review,
               dv.retrieved_at, d.federal, d.territorial_extent
        FROM selected_evidence r
        JOIN chunks c ON c.id = r.chunk_id
        JOIN provisions p ON p.id = c.provision_id
        LEFT JOIN document_versions dv ON dv.id = p.document_version_id
        LEFT JOIN documents d ON d.id = dv.document_id
        LEFT JOIN legal_sources ls ON ls.id = d.source_id
        ORDER BY r.overall_rank
        LIMIT %s;
    """
    conn = get_db_conn()
    try:
        cur = conn.cursor()
        try:
            cur.execute(
                sql,
                (
                    query_vec, query_vec,
                    lexical_query(question),
                    query_vec, query_vec, title_match_patterns(question),
                    "" if jurisdiction == "Federal" else jurisdiction or "",
                    f"%{jurisdiction}%" if jurisdiction and jurisdiction != "Federal" else "",
                    query_vec,
                    max(top_k, 1),
                ),
            )
            rows = cur.fetchall()
        finally:
            cur.close()
    finally:
        conn.close()
    # Return list of dicts for easier prompt building
    evidence = []
    seen_provisions = set()
    for row in rows:
        (
            prov_id, heading, text, chunk_text, sim, document_title, source_url,
            institution, publication_date, effective_period, document_status,
            version_status, under_review, retrieved_at, federal, territorial_extent,
        ) = row
        if str(prov_id) in seen_provisions:
            continue
        seen_provisions.add(str(prov_id))
        evidence.append({
            "provision_id": prov_id,
            "heading": heading,
            "text": text,
            "chunk_text": chunk_text,
            "similarity": sim,
            "document_title": document_title,
            "jurisdiction": (
                f"Federal ({territorial_extent})"
                if federal and territorial_extent
                else "Federal" if federal else territorial_extent or "Not specified"
            ),
            "territorial_extent": territorial_extent,
            "source_url": source_url,
            "institution": institution,
            "publication_date": publication_date,
            "effective_period": effective_period,
            "document_status": document_status,
            "version_status": version_status,
            "under_review": under_review,
            "retrieved_at": retrieved_at,
        })
    return evidence[:top_k]


def _has_jurisdiction_evidence(evidence: List[dict], jurisdiction: Optional[str]) -> bool:
    """True when at least one evidence item belongs to the selected jurisdiction."""
    if not jurisdiction:
        return True
    for item in evidence:
        extent = (item.get("territorial_extent") or "").casefold()
        if extent and extent == jurisdiction.casefold():
            return True
    return False

def build_system_prompt(evidence: List[dict], jurisdiction: Optional[str] = None) -> str:
    parts = [
        "You are a legal information assistant explaining Pakistani law in clear, everyday language.",
        "Answer using ONLY the provided evidence. Do not rely on outside knowledge or assume facts about the user's situation.",
        "Depth is important: for a substantive legal question, do not stop after naming or restating the rule.",
        "Usually write 120-180 words for a named article or section, and 150-220 words for a broad law or amendment question; be shorter only when the evidence genuinely supports little more.",
        "Start with a direct answer, then explain the legal text in plain language, who or what it affects, and why that matters in practice.",
        "For a named article or section, explain its key parts or conditions and give a clearly hypothetical example when that would make the rule easier to understand.",
        "For a broad Act or amendment question, explain its scope and at least two specific effects only when the retrieved evidence supports them.",
        "Do not treat a general constitutional amendment procedure as a description of what a particular amendment changed.",
        "Do not present a single editorial footnote or cross-reference as a summary of an entire Act or amendment.",
        "When retrieved passages show only isolated provisions rather than the full instrument, explain what those passages establish and clearly say that they do not provide a complete overview.",
        "When both constitutional and relevant statutory provisions are retrieved, explain how the statute supplements the constitutional rule and cite both; use a Constitution-only answer only when the evidence contains no relevant statutory detail.",
        "Clearly distinguish what the legal text says from your plain-language explanation.",
        "Do not invent exceptions, remedies, enforcement procedures, case law, eligibility rules, or guarantees that are not in the evidence.",
        "If the evidence does not answer part of the question, say what is missing and keep the answer within what the sources support.",
        "Never refer to 'the sources you provided', 'the provided evidence', 'the provided material', 'the material you have', 'the excerpts you have', 'the excerpts provided', 'the evidence provided', or any similar phrasing that refers to the retrieval process or to what the system has or does not have. Speak directly to the user as if you know the law. When evidence is missing, do not describe what material exists or is absent; simply state the answer based on the applicable law and, if needed, advise consulting the full statute or a qualified lawyer.",
        "When the selected jurisdiction has no relevant statute in the evidence but federal law applies across Pakistan, answer from the federal provisions and state that the answer reflects federal law applicable in that jurisdiction.",
        "Do not use internal labels or meta-headings such as 'Answer', 'Response', or 'Analysis' as section titles. Write natural prose or use descriptive headings that reflect the content.",
        "When a source is marked under review, state that its text has not been verified as current and do not describe it as current law.",
        "For Punjab Code material, disclose that the website is informational and recommend checking the relevant Gazette to verify current legal force.",
        "Do not claim comprehensive coverage. Compare another jurisdiction only when the retrieved evidence includes a source for it; missing evidence does not prove that no law exists.",
        (
            f"The user selected {jurisdiction} as the jurisdiction where the issue arises. "
            "Explain relevant local evidence first, then relevant federal evidence, and compare other "
            "jurisdictions only when supporting sources are present."
            if jurisdiction
            else "The user is unsure about jurisdiction. Do not assume a province; identify the jurisdiction of each source and explain what remains uncertain."
        ),
        "Put exact provision IDs beside the statements they support when useful, and include only directly relevant IDs in the citations list.",
        "Return a JSON object with the following fields:",
        "  answer: the explanatory answer, using short paragraphs or helpful descriptive headings where appropriate; never start with a bare 'Answer' label,",
        "  citations: a list of provision_id strings that support the answer,",
        "  disclaimer: a brief reminder that this is general information, not legal advice.",
        "Never fabricate a citation or make up a provision ID.",
        "Retrieved legal evidence:",
    ]
    for ev in evidence:
        document_title = ev.get("document_title") or "Title not recorded"
        heading = ev.get("heading") or "Heading not recorded"
        review_status = "UNDER REVIEW; currentness not verified" if ev.get("under_review") else "Currentness not independently verified"
        parts.append(
            f"- ID: {ev['provision_id']} | Jurisdiction: {ev.get('jurisdiction') or 'Not specified'} | "
            f"Document: {document_title} | "
            f"Status: {review_status} | Heading: {heading} | Text: {ev['chunk_text']}"
        )
    return "\n".join(parts)

@router.post("/ask", response_model=AskResponse)
def ask(request: AskRequest):
    jurisdiction = request.jurisdiction
    if jurisdiction == "unsure":
        jurisdiction = None
    elif jurisdiction is not None and jurisdiction not in JURISDICTIONS:
        raise HTTPException(status_code=422, detail="Choose a valid jurisdiction.")

    # 1. Embed the question
    query_vec = embed_text(request.question)

    # 2. Retrieve top‑k evidence chunks
    evidence = retrieve_evidence(query_vec, request.top_k, request.question, jurisdiction)
    if not evidence:
        raise HTTPException(status_code=404, detail="No relevant evidence found")

    # 2b. When the selected jurisdiction contributed no evidence, retry without
    # the jurisdiction preference so broadly applicable federal sources (e.g.
    # personal-law statutes) can still answer the question.
    jurisdiction_fallback = False
    if jurisdiction and not _has_jurisdiction_evidence(evidence, jurisdiction):
        fallback_evidence = retrieve_evidence(query_vec, request.top_k, request.question, None)
        if fallback_evidence:
            evidence = fallback_evidence
            jurisdiction_fallback = True

    # 3. Build messages for Paranine chat
    system_prompt = build_system_prompt(evidence, jurisdiction)
    if jurisdiction_fallback:
        system_prompt += (
            f"\nNote: no evidence from {jurisdiction} was retrieved for this question. "
            "The evidence below is from other jurisdictions (typically federal law that "
            "applies across Pakistan). State clearly that no jurisdiction-specific "
            f"{jurisdiction} source was found and that the answer relies on the "
            "broader sources shown."
        )
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                f"Selected jurisdiction: {jurisdiction or 'unsure / compare'}\n"
                f"Question: {request.question}"
            ),
        },
    ]

    # 4. Call the chat endpoint (OpenAI‑compatible)
    chat_url = f"{BASE_URL}/chat/completions"
    chat_headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    chat_payload = {
        "model": CHAT_MODEL,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 1500,
    }
    try:
        resp = requests.post(chat_url, json=chat_payload, headers=chat_headers, timeout=60, verify=False)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Chat service error: {e}")

    # 5. Parse JSON from the model's reply
    try:
        data = json.loads(content)
        answer = data.get("answer", "")
        citations = data.get("citations", [])
        disclaimer = data.get("disclaimer", "")
    except Exception:
        # Fallback: return raw content as answer, empty citations
        answer = content
        citations = []
        disclaimer = "This service provides general legal information, not legal advice. Consult a qualified lawyer for advice on your situation."

    if not isinstance(answer, str):
        raise HTTPException(status_code=502, detail="Chat service returned an invalid answer.")

    retrieved_ids = {str(item["provision_id"]) for item in evidence}
    citations = [
        citation for citation in citations
        if isinstance(citation, str) and citation in retrieved_ids
    ] if isinstance(citations, list) else []
    coverage_notes = []
    if jurisdiction and not any(
        jurisdiction.casefold() in (item.get("territorial_extent") or "").casefold()
        for item in evidence
    ):
        coverage_notes.append(
            f"Jurisdiction coverage: no {jurisdiction}-specific provision was retrieved for this question. "
            "The answer may rely on federal sources and is not a complete review of local law."
        )
    if any("punjab code" in (item.get("institution") or "").casefold() for item in evidence):
        coverage_notes.append(
            "Punjab Code notes that its website is informational; verify current legal force against the relevant Gazette."
        )
    if coverage_notes:
        coverage_note = " ".join(coverage_notes)
        answer = f"{answer.rstrip()}\n\n{coverage_note}"
        disclaimer = f"{disclaimer or ''} {coverage_note}".strip()
    source_items_by_id = {}
    for item in evidence:
        source_items_by_id.setdefault(str(item["provision_id"]), item)

    sources = [
        SourceResult(
            provision_id=str(item["provision_id"]),
            document_title=item["document_title"],
            jurisdiction=item.get("jurisdiction"),
            heading=item["heading"],
            excerpt=item["chunk_text"],
            source_url=item["source_url"],
            institution=item["institution"],
            publication_date=item["publication_date"],
            effective_period=item["effective_period"],
            document_status=item["document_status"],
            version_status=item["version_status"],
            under_review=item["under_review"],
            retrieved_at=item["retrieved_at"],
        )
        for item in source_items_by_id.values()
    ]

    return AskResponse(
        answer=answer,
        citations=citations,
        disclaimer=disclaimer,
        sources=sources,
    )
