"""Ask AI answer engines a question with web search on, and normalize the reply.

These are the providers' APIs, not their consumer apps: answers can differ from what a customer
sees in ChatGPT or Gemini. Google AI Overviews and Copilot have no API here; use the worksheet import.
Keys come from the client's `.env` or the process environment and are never printed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from http_client import request_with_retry

# USD per 1M input tokens, per 1M output tokens, per search. Checked 2026-12-23; re-check before quoting.
# Gemini uses the price that starts 2027-01-01 and ignores its free monthly searches.
PRICES = {
    "gpt-6.2-sol": (2.00, 10.00, 0.010),
    "gemini-3.8-flash": (1.50, 7.50, 0.014),
    "claude-opus-5-6": (4.00, 20.00, 0.010),
}


@dataclass
class Answer:
    text: str
    sources: List[str] = field(default_factory=list)
    model: str = ""
    cost_usd: Optional[float] = None  # None means unknown, never zero


def estimate_cost(model: str, tokens_in: Any, tokens_out: Any, searches: int) -> Optional[float]:
    if model not in PRICES or not isinstance(tokens_in, int) or not isinstance(tokens_out, int):
        return None
    p_in, p_out, p_search = PRICES[model]
    return round(tokens_in * p_in / 1e6 + tokens_out * p_out / 1e6 + searches * p_search, 5)


def _dedupe(urls: List[str]) -> List[str]:
    return list(dict.fromkeys(u for u in urls if u))


def _source(url: str, title: str) -> str:
    """Gemini can return a Google redirect link whose title holds the real domain."""
    host = urlparse(url).netloc
    if host.endswith("vertexaisearch.cloud.google.com") and "." in title and " " not in title:
        return "https://" + title
    return url


def _post(url: str, headers: Dict[str, str], body: Dict[str, Any]) -> Dict[str, Any]:
    # These calls change nothing on the provider's side, so repeating one is safe.
    resp = request_with_retry("POST", url, headers=headers, json=body, timeout=120, allow_post_retry=True)
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()


def _blocks(items: List[Dict[str, Any]], text_type: str) -> tuple[str, List[str]]:
    texts, urls = [], []
    for item in items:
        for block in item.get("content") or []:
            if block.get("type") == text_type:
                texts.append(block.get("text") or "")
                urls += [_source(a.get("url") or "", a.get("title") or "") for a in block.get("annotations") or []]
    return "\n".join(texts).strip(), urls


def ask_openai(prompt: str, loc: Dict[str, str], env: Dict[str, str]) -> Answer:
    model = env.get("OPENAI_MODEL") or "gpt-6.2-sol"
    data = _post(
        "https://api.openai.com/v1/responses",
        {"Authorization": f"Bearer {env['OPENAI_API_KEY']}"},
        {
            "model": model,
            "tools": [{"type": "web_search", "user_location": {"type": "approximate", **loc}}],
            "tool_choice": "required",
            "input": prompt,
        },
    )
    out = data.get("output") or []
    text, urls = _blocks([i for i in out if i.get("type") == "message"], "output_text")
    usage = data.get("usage") or {}
    searches = sum(1 for i in out if i.get("type") == "web_search_call")
    return Answer(text, _dedupe(urls), model, estimate_cost(model, usage.get("input_tokens"), usage.get("output_tokens"), searches))


def ask_gemini(prompt: str, loc: Dict[str, str], env: Dict[str, str]) -> Answer:
    model = env.get("GEMINI_MODEL") or "gemini-3.8-flash"
    data = _post(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        {"x-goog-api-key": env["GEMINI_API_KEY"], "Api-Revision": "2026-05-20"},
        {"model": model, "input": prompt, "tools": [{"type": "google_search"}]},
    )
    steps = data.get("steps") or []
    text, urls = _blocks([s for s in steps if s.get("type") == "model_output"], "text")
    usage = data.get("usage") or {}
    searches = sum(len((s.get("arguments") or {}).get("queries") or []) for s in steps if s.get("type") == "google_search_call")
    cost = estimate_cost(model, usage.get("total_input_tokens"), usage.get("total_output_tokens"), searches)
    return Answer(text, _dedupe(urls), model, cost)


def ask_perplexity(prompt: str, loc: Dict[str, str], env: Dict[str, str]) -> Answer:
    data = _post(
        "https://api.perplexity.ai/v1/agent",
        {"Authorization": f"Bearer {env['PERPLEXITY_API_KEY']}"},
        {"effort": env.get("PERPLEXITY_EFFORT") or "fast", "input": prompt},
    )
    out = data.get("output") or []
    text, urls = _blocks([i for i in out if i.get("type") == "message"], "output_text")
    if not urls:
        urls = [r.get("url") or "" for i in out if i.get("type") == "search_results" for r in i.get("results") or []]
    cost = ((data.get("usage") or {}).get("cost") or {})
    total = cost.get("total_cost") if isinstance(cost, dict) else None
    return Answer(text, _dedupe(urls), data.get("model") or "perplexity", float(total) if total is not None else None)


def ask_claude(prompt: str, loc: Dict[str, str], env: Dict[str, str]) -> Answer:
    import anthropic  # installed in the Docker image; other engines work without it

    model = env.get("CLAUDE_MODEL") or "claude-opus-5-6"
    client = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"], timeout=180.0)
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 3, "user_location": {"type": "approximate", **loc}}]
    messages: List[Dict[str, Any]] = [{"role": "user", "content": prompt}]
    texts: List[str] = []
    urls: List[str] = []
    used = [0, 0, 0]
    extra: Dict[str, Any] = {}
    fell_back = False
    for _ in range(5):
        resp = client.beta.messages.create(
            model=model, max_tokens=16000, tools=tools, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **extra,
        )
        for block in resp.content:
            fell_back = fell_back or block.type == "fallback"
            if block.type == "text":
                texts.append(block.text)
                urls += [getattr(c, "url", "") or "" for c in block.citations or []]
        used[0] += resp.usage.input_tokens
        used[1] += resp.usage.output_tokens
        used[2] += getattr(resp.usage.server_tool_use, "web_search_requests", 0) or 0
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": resp.content})
        if getattr(resp, "container", None):
            extra["container"] = resp.container.id
    if resp.stop_reason != "end_turn":
        raise RuntimeError(f"Claude stopped early: {resp.stop_reason}")
    cost = None if fell_back else estimate_cost(model, *used)
    return Answer("".join(texts).strip(), _dedupe(urls), resp.model, cost)


ENGINES: Dict[str, tuple[str, Callable[..., Answer]]] = {
    "chatgpt": ("OPENAI_API_KEY", ask_openai),
    "gemini": ("GEMINI_API_KEY", ask_gemini),
    "perplexity": ("PERPLEXITY_API_KEY", ask_perplexity),
    "claude": ("ANTHROPIC_API_KEY", ask_claude),
}


def load_keys(env_file: str = ".env") -> Dict[str, str]:
    """Client `.env` wins over the process environment (where agency-wide keys arrive)."""
    env = dict(os.environ)
    if os.path.exists(env_file):
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if sep and value.strip() and not key.startswith("#"):
                    env[key.strip()] = value.strip().strip("\"'")
    return env


def available(env: Dict[str, str]) -> List[str]:
    return [name for name, (key, _) in ENGINES.items() if env.get(key)]
