import json
from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api import answer


class FakeChatResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "answer": "Fixture response for API contract testing.",
                        "citations": ["article:25", "article:not-retrieved"],
                        "disclaimer": "Fixture disclaimer.",
                    })
                }
            }]
        }


def test_ask_returns_retrieved_sources_and_filters_unknown_citations():
    retrieved_sources = [{
        "provision_id": "article:25",
        "heading": "Fixture heading",
        "text": "Fixture provision text.",
        "chunk_text": "Fixture excerpt from the indexed database.",
        "similarity": 0.9,
        "document_title": "Fixture legal document",
        "source_url": "https://example.test/fixture.pdf",
        "institution": "Fixture institution",
        "publication_date": date(2025, 1, 1),
        "effective_period": "Fixture period",
        "document_status": "active",
        "version_status": "published",
        "under_review": False,
        "retrieved_at": datetime(2025, 1, 2, tzinfo=timezone.utc),
    }]

    with patch.object(answer, "embed_text", return_value=[0.1]), \
            patch.object(answer, "retrieve_evidence", return_value=retrieved_sources), \
            patch.object(answer.requests, "post", return_value=FakeChatResponse()):
        response = answer.ask(answer.AskRequest(question="Fixture question", jurisdiction="Punjab"))

    assert response.citations == ["article:25"]
    assert "no Punjab-specific provision was retrieved" in response.answer
    assert len(response.sources) == 1
    assert response.sources[0].provision_id == "article:25"
    assert response.sources[0].excerpt == "Fixture excerpt from the indexed database."
    assert response.sources[0].source_url == "https://example.test/fixture.pdf"


def test_title_matching_supports_law_names_and_common_aliases():
    patterns = answer.title_match_patterns(
        "What does the oil and gas act say, and what is PECA?"
    )

    assert "%oil%gas%" in patterns
    assert "%prevention%electronic%crimes%" in patterns


def test_lexical_query_expands_arrest_terms_to_detention_procedure():
    query = answer.lexical_query("What are my rights if I am arrested?")

    assert "rights" in query
    assert "custody" in query
    assert "magistrate" in query
    assert "bail" in query


def test_prompt_warns_when_retrieved_source_is_under_review():
    prompt = answer.build_system_prompt([{
        "provision_id": "pakistancode:example:section:1",
        "document_title": "Example Act",
        "heading": "Example provision",
        "chunk_text": "Example legal text.",
        "under_review": True,
    }])

    assert "UNDER REVIEW; currentness not verified" in prompt
    assert "do not describe it as current law" in prompt


def test_ask_does_not_call_chat_when_retrieval_returns_no_evidence():
    with patch.object(answer, "embed_text", return_value=[0.1]), \
            patch.object(answer, "retrieve_evidence", return_value=[]), \
            patch.object(answer.requests, "post") as chat_request:
        with pytest.raises(HTTPException) as error:
            answer.ask(answer.AskRequest(question="What does the law say?"))

    assert error.value.status_code == 404
    chat_request.assert_not_called()


def test_ask_rejects_unknown_jurisdictions_before_embedding():
    with patch.object(answer, "embed_text") as embedding:
        with pytest.raises(HTTPException) as error:
            answer.ask(answer.AskRequest(question="What does the law say?", jurisdiction="Atlantis"))

    assert error.value.status_code == 422
    embedding.assert_not_called()


def test_ask_always_discloses_punjab_code_legal_status_notice():
    evidence = [{
        "provision_id": "punjabcode:example:section:1",
        "document_title": "Example Act",
        "heading": "Example section",
        "text": "The Act applies.",
        "chunk_text": "The Act applies.",
        "similarity": 0.9,
        "source_url": "https://punjabcode.punjab.gov.pk/uploads/articles/example.pdf",
        "institution": "Punjab Code — Government of Punjab",
        "publication_date": None,
        "effective_period": None,
        "document_status": "under_review",
        "version_status": "official_source_under_review",
        "under_review": True,
        "retrieved_at": None,
        "jurisdiction": "Punjab",
        "territorial_extent": "Punjab",
        "federal": False,
    }]
    with patch.object(answer, "embed_text", return_value=[0.1]), \
            patch.object(answer, "retrieve_evidence", return_value=evidence), \
            patch.object(answer.requests, "post", return_value=FakeChatResponse()):
        response = answer.ask(answer.AskRequest(question="Fixture question", jurisdiction="Punjab"))

    assert "verify current legal force against the relevant Gazette" in response.answer
    assert response.sources[0].jurisdiction == "Punjab"


def test_prompt_prioritizes_selected_jurisdiction_and_limits_comparisons_to_evidence():
    prompt = answer.build_system_prompt([], jurisdiction="Punjab")

    assert "Explain relevant local evidence first" in prompt
    assert "Compare another jurisdiction only when the retrieved evidence includes a source for it" in prompt
    assert "checking the relevant Gazette" in prompt


def test_retrieval_prioritizes_selected_territory_then_federal_sources():
    class Cursor:
        query = ""
        parameters = ()

        def execute(self, query, parameters):
            self.query = query
            self.parameters = parameters

        def fetchall(self):
            return []

        def close(self):
            pass

    class Connection:
        def __init__(self):
            self.db_cursor = Cursor()

        def cursor(self):
            return self.db_cursor

        def close(self):
            pass

    connection = Connection()
    with patch.object(answer, "get_db_conn", return_value=connection):
        answer.retrieve_evidence([0.1], 5, "labor rights", jurisdiction="Punjab")

    assert "COALESCE(d.territorial_extent, '') ILIKE %s THEN 0" in connection.db_cursor.query
    assert "WHEN d.federal IS TRUE THEN 1" in connection.db_cursor.query
    assert "CASE WHEN r.jurisdiction_priority IN (0, 1) THEN 2 ELSE 1 END" in connection.db_cursor.query
    assert "%Punjab%" in connection.db_cursor.parameters


def test_evidence_retrieval_excludes_sources_requiring_source_review():
    class Cursor:
        query = ""

        def execute(self, query, parameters):
            self.query = query

        def fetchall(self):
            return []

        def close(self):
            pass

    class Connection:
        def __init__(self):
            self.db_cursor = Cursor()

        def cursor(self):
            return self.db_cursor

        def close(self):
            pass

    connection = Connection()
    with patch.object(answer, "get_db_conn", return_value=connection):
        evidence = answer.retrieve_evidence([0.1], 5, "source review")

    assert evidence == []
    assert connection.db_cursor.query.count(
        "COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'"
    ) == 3


def test_prompt_keeps_amendment_scope_and_under_review_status_visible():
    prompt = answer.build_system_prompt([{
        "provision_id": "national-assembly:crpc-amendment:section:1",
        "document_title": "CrPC (Amendment) Act, 2026",
        "heading": "Extent",
        "chunk_text": (
            "Islamabad Capital Territory only. Official Gazette amendment "
            "instrument; not a consolidated version of the principal Act."
        ),
        "under_review": True,
    }])

    assert "Islamabad Capital Territory only" in prompt
    assert "not a consolidated version" in prompt
    assert "UNDER REVIEW; currentness not verified" in prompt
