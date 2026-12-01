import json
from datetime import date, datetime, timezone
from unittest.mock import patch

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
        response = answer.ask(answer.AskRequest(question="Fixture question"))

    assert response.citations == ["article:25"]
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
