"""Optional Claude Messages API helper (only used when ``ANTHROPIC_API_KEY`` is set).

Raw HTTP via urllib because the pipeline is standard-library only (no SDK can be installed
in the zero-dependency CI job). Uses structured outputs (``output_config.format``) so the
response is schema-valid JSON.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .http import fetch

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
MODEL = "claude-haiku-5-5"
# Hard per-build cap on API requests (cost guard; see README for the estimate).
MAX_REQUESTS_PER_BUILD = 40


class LLMBudgetExceeded(Exception):
    pass


class LLMClient:
    def __init__(self, api_key: str, max_requests: int = MAX_REQUESTS_PER_BUILD, model: str = MODEL):
        self.api_key = api_key
        self.max_requests = max_requests
        self.model = model
        self.requests = 0

    def json_call(self, system: str, user: str, schema: Dict[str, Any], max_tokens: int = 8000) -> Any:
        if self.requests >= self.max_requests:
            raise LLMBudgetExceeded(f"LLM request cap {self.max_requests} reached")
        self.requests += 1
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            "messages": [{"role": "user", "content": user}],
        }
        raw = fetch(API_URL, timeout=120, retries=2, data=json.dumps(body).encode("utf-8"), headers={
            "x-api-key": self.api_key,
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        })
        resp = json.loads(raw)
        if resp.get("stop_reason") in ("refusal", "max_tokens"):
            raise ValueError(f"LLM stop_reason={resp.get('stop_reason')}")
        text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
        return json.loads(text)


def client_from_env(env: Dict[str, str]) -> Optional[LLMClient]:
    key = env.get("ANTHROPIC_API_KEY", "").strip()
    return LLMClient(key) if key else None


TRANSLATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["i", "title", "summary"],
        "properties": {"i": {"type": "integer"}, "title": {"type": "string"}, "summary": {"type": "string"}}}}},
}

TRANSLATE_SYSTEM = (
    "You translate US family-event listings into natural Simplified Chinese for parents. "
    "Keep every place name in English exactly as written: cities (Austin, Round Rock, Kyle…), libraries, "
    "branches, parks, museums and venues — never transliterate them into Chinese characters. "
    "Keep it concise; do not add facts. "
    "Return an empty summary string when the input summary is empty."
)


def translate_batch(client: LLMClient, items: List[Dict[str, str]]) -> Dict[int, Dict[str, str]]:
    """items: [{"i": n, "title": en, "summary": en}] → {n: {"title": zh, "summary": zh}}."""
    user = "Translate each item's title and summary:\n" + json.dumps(items, ensure_ascii=False)
    out = client.json_call(TRANSLATE_SYSTEM, user, TRANSLATE_SCHEMA)
    return {it["i"]: {"title": it["title"].strip(), "summary": it["summary"].strip()} for it in out.get("items", [])
            if isinstance(it.get("i"), int)}
