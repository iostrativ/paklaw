import pytest
from fastapi.testclient import TestClient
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
