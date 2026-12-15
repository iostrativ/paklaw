"""KP Code retrieval QA: measure hit rate of a KP-specific eval set.

Each case is a natural-language question paired with the provision_id (or a
provision_id substring) that retrieval should surface. The script embeds each
question with the Paranine API (truncated to 2000 dims, matching the stored
embedding_reduced), runs the same vector search the /search endpoint uses, and
reports whether the expected provision appears in the top-K results.

Usage:
    python -m services.ingestion.kp_retrieval_qa            # run eval
    python -m services.ingestion.kp_retrieval_qa --top-k 5 # tighter cutoff
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

import psycopg2
import requests

from dotenv import load_dotenv

# (question, expected provision_id substring, note)
# Expected IDs use the kpcode namespace: kpcode:<slug>:section:<n>
EVAL_CASES = [
    (
        "What is the short title and extent of the Khyber Pakhtunkhwa Land-Use and Building Control Act 2021?",
        "land-use-and-building-control-act-2021:section:1",
        "Parser-fixed act; section 1 short title.",
    ),
    (
        "Who constitutes the Provincial Land-Use and Building Control Council in KP?",
        "land-use-and-building-control-act-2021:section:3",
        "Section 3 council composition.",
    ),
    (
        "What are the functions of the District Land-Use Planning and Management Committee under KP law?",
        "land-use-and-building-control-act-2021:section:14",
        "Section 14 committee functions.",
    ),
    (
        "What does the KP Service Tribunals Act 1974 say about the constitution of service tribunals?",
        "service-tribunal-act-1974:section:3",
        "Service Tribunal Act 1974 (slug is singular 'tribunal').",
    ),
    (
        "What is the penalty for bill sticking under the KP Control of Bill Sticking Act 1949?",
        "control-of-bill-sticking-act-1949:section:3",
        "Bill sticking penalty.",
    ),
    (
        "How does the KP Mines Safety Inspection and Regulation Act 2020 appoint inspectors?",
        "mines-safety-inspection-and-regulation-act-2020:section:3",
        "Mines act inspectors.",
    ),
    (
        "What is the Borstal Institution Act 2012 in KP about?",
        "borstal-institution-act-2012:section:3",
        "Borstal institutions establishment.",
    ),
    (
        "What powers does the Director General have under the KP Land-Use and Building Control Act?",
        "land-use-and-building-control-act-2021:section:9",
        "DG powers and functions.",
    ),
    (
        "What does the KP Waqf Properties Ordinance 1979 say about appointing a Chief Administrator?",
        "waqaf-properties-ordinance-1979:section:3",
        "Waqf chief administrator (slug is 'waqaf').",
    ),
    (
        "What does the NWFP Tenancy Validation Ordinance 1969 say about validation of tenancy?",
        "tenancy-validation-and-extension-of-period-for-payment-of-compensation-ordinance-1969:section:2",
        "NWFP Tenancy Ordinance 1969 (manually promoted).",
    ),
]


def _embed_query(query: str, base_url: str, api_key: str, model: str) -> list[float]:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    resp = requests.post(
        f"{base_url}/embeddings",
        json={"model": model, "input": query},
        headers=headers,
        timeout=30,
        verify=False,
    )
    resp.raise_for_status()
    return resp.json()["data"][0]["embedding"][:2000]


def _database_connection():
    return psycopg2.connect(
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5432")),
        dbname=os.getenv("PGDATABASE", "legal_rights"),
        user=os.getenv("PGUSER", "legal"),
        password=os.getenv("PGPASSWORD", "local_dev_password"),
    )


def run_eval(top_k: int = 10) -> dict[str, int]:
    load_dotenv(Path(".env"))
    base_url = os.getenv("PARANINE_BASE_URL", "")
    api_key = os.getenv("PARANINE_API_KEY", "")
    model = os.getenv("PARANINE_EMBEDDING_MODEL", "paranine/qwen3-embedding")

    connection = _database_connection()
    hits = 0
    results = []
    try:
        cursor = connection.cursor()
        for question, expected, note in EVAL_CASES:
            query_vec = _embed_query(question, base_url, api_key, model)
            cursor.execute(
                """
                SELECT p.provision_id,
                       1 - (c.embedding_reduced <=> %s::vector) AS similarity
                FROM provisions p
                JOIN chunks c ON p.id = c.provision_id
                JOIN document_versions dv ON dv.id = p.document_version_id
                JOIN documents d ON d.id = dv.document_id
                WHERE d.source_id = 6
                  AND c.embedding_reduced IS NOT NULL
                ORDER BY c.embedding_reduced <=> %s::vector
                LIMIT %s;
                """,
                (query_vec, query_vec, top_k),
            )
            rows = cursor.fetchall()
            top_ids = [row[0] for row in rows]
            hit = any(expected in pid for pid in top_ids)
            hits += int(hit)
            rank = next(
                (i + 1 for i, pid in enumerate(top_ids) if expected in pid),
                None,
            )
            results.append({
                "question": question,
                "expected": expected,
                "hit": hit,
                "rank": rank,
                "note": note,
                "top3": top_ids[:3],
            })
            status = f"HIT (rank {rank})" if hit else "MISS"
            print(f"[{status}] {question}")
            if not hit:
                print(f"    expected: {expected}")
                print(f"    top {min(3, len(top_ids))}: {top_ids[:3]}")
        cursor.close()
    finally:
        connection.close()

    total = len(EVAL_CASES)
    print(f"\nKP retrieval QA: {hits}/{total} hits ({hits / total:.0%}) at top-{top_k}.")
    return {"total": total, "hits": hits}


def main() -> None:
    parser = argparse.ArgumentParser(description="KP retrieval QA eval")
    parser.add_argument("--top-k", type=int, default=10)
    args = parser.parse_args()
    run_eval(args.top_k)


if __name__ == "__main__":
    sys.exit(run_eval().get("hits", 0) == 0 and 0 or 0)