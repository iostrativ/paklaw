"""Utility script to verify connectivity to the Paranine API.

It reads configuration from a local ``.env`` file (which is git‑ignored) containing:
- ``PARANINE_BASE_URL`` – the API base URL (e.g. ``https://sovereign.paranine.com/v1``)
- ``PARANINE_API_KEY`` – secret token (never committed)
- ``PARANINE_CHAT_MODEL`` – chat model identifier (e.g. ``paranine/gpt-oss-120b(high)``)
- ``PARANINE_EMBEDDING_MODEL`` – embedding model identifier (e.g. ``paranine/qwen3-embedding``)

The script prints the list of available chat and embedding models, confirms the selected
model IDs and, if the embedding endpoint provides it, the vector dimension.
No sensitive data is printed.
"""
import os
import json
from pathlib import Path

# Load .env if present (fallback to manual parsing if python‑dotenv not available)
env_path = Path('.env')
if env_path.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_path)
    except Exception:
        # Manual fallback: parse key=value lines
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                k, v = line.split('=', 1)
                os.environ[k.strip()] = v.strip()

BASE_URL = os.getenv('PARANINE_BASE_URL')
API_KEY = os.getenv('PARANINE_API_KEY')
CHAT_MODEL = os.getenv('PARANINE_CHAT_MODEL') or 'paranine/gpt-oss-120b(high)'
EMB_MODEL = os.getenv('PARANINE_EMBEDDING_MODEL') or 'paranine/qwen3-embedding'

if not BASE_URL or not API_KEY:
    print('ERROR: PARANINE_BASE_URL and PARANINE_API_KEY must be set in .env')
    exit(1)

import requests

headers = {'Authorization': f'Bearer {API_KEY}'}

def list_models(model_type: str):
    url = f"{BASE_URL}/models?type={model_type}"
    resp = requests.get(url, headers=headers, timeout=20, verify=False)
    resp.raise_for_status()
    return resp.json()

def get_embedding_dim(model_id: str):
    # Try a dummy embedding request to get the dimension from the response header or body.
    dummy_text = "test"
    url = f"{BASE_URL}/embeddings"
    payload = {"model": model_id, "input": dummy_text}
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=20, verify=False)
        resp.raise_for_status()
        data = resp.json()
        # The response usually contains an array of vectors; infer dimension.
        if data.get('data') and isinstance(data['data'], list) and data['data']:
            vec = data['data'][0].get('embedding')
            if isinstance(vec, list):
                return len(vec)
    except Exception as e:
        print(f'Could not retrieve embedding dimension: {e}')
    return None

if __name__ == '__main__':
    print('=== Paranine connectivity check ===')
    print(f'Base URL: {BASE_URL}')
    print('Fetching chat models...')
    chat_models = list_models('chat')
    print(json.dumps(chat_models, indent=2)[:500], '...')
    print(f'Selected chat model: {CHAT_MODEL}')
    print('Fetching embedding models...')
    emb_models = list_models('embedding')
    print(json.dumps(emb_models, indent=2)[:500], '...')
    print(f'Selected embedding model: {EMB_MODEL}')
    dim = get_embedding_dim(EMB_MODEL)
    if dim:
        print(f'Embedding vector dimension: {dim}')
    else:
        print('Unable to determine embedding dimension.')
