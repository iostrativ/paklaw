import pytest
from fastapi.testclient import TestClient
from api.main import app

client = TestClient(app)

def test_ask_endpoint_basic():
    """Send a simple question and verify the response structure.
    The answer should be a string, citations a list, and disclaimer a non‑empty string.
    """
    response = client.post("/ask", json={"question": "What does article 1 say?"})
    assert response.status_code == 200, f"Unexpected status: {response.status_code} {response.text}"
    data = response.json()
    assert isinstance(data.get("answer"), str)
    assert isinstance(data.get("citations"), list)
    # Citations may be empty if the query does not match any provision
    assert isinstance(data["citations"], list)
    assert isinstance(data.get("disclaimer"), str) and data["disclaimer"]
