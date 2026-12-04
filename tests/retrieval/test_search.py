import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient
from api import main
from api.main import app

client = TestClient(app)

def test_search_returns_results():
    response = client.get("/search", params={"q": "freedom"})
    assert response.status_code == 200
    results = response.json()
    # Should return a list of provision dicts
    assert isinstance(results, list)
    if results:
        first = results[0]
        assert "provision_id" in first
        assert "chunk_text" in first
        assert isinstance(first["similarity"], float)


def test_search_excludes_sources_requiring_source_review():
    class EmbeddingResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"embedding": [0.1] * 2000}]}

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
    with patch.object(main.requests, "post", return_value=EmbeddingResponse()), \
            patch.object(main, "get_db_conn", return_value=connection):
        results = main.search("source review")

    assert results == []
    assert "COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'" in connection.db_cursor.query
