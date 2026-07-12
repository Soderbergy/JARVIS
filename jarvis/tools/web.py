"""Web search and page fetch, so Jarvis can answer current-events questions.

Uses DuckDuckGo via the ``ddgs`` library (no API key required). Claude reads the
returned result snippets and answers in its own words.
"""

from __future__ import annotations

import html
import logging
import re

from jarvis.tools.base import tool

log = logging.getLogger(__name__)

_HEADERS = {"User-Agent": "Mozilla/5.0 (JARVIS voice assistant)"}
_TIMEOUT = 8


@tool(
    "web_search",
    "Search the web for current information (news, facts, prices, people). "
    "Returns short result snippets to answer from. Use when the answer likely "
    "changed since your training or needs a source.",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "The search query."}
        },
        "required": ["query"],
    },
)
def web_search(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "No search query was given."
    try:
        from ddgs import DDGS

        results = DDGS().text(q, max_results=5)
    except Exception as exc:  # noqa: BLE001
        log.exception("Web search failed")
        return f"I couldn't complete the search: {exc}"

    if not results:
        return "I didn't find anything useful for that."
    snippets = [f"{r.get('title', '')}: {r.get('body', '')}".strip() for r in results]
    return "Top results: " + " | ".join(s for s in snippets if s)


@tool(
    "fetch_page",
    "Fetch a web page by URL and return its readable text (truncated). "
    "Use to read an article the user names or a link from a prior search.",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The full URL to fetch."}
        },
        "required": ["url"],
    },
)
def fetch_page(url: str) -> str:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return "Please provide a full http(s) URL."
    import requests

    try:
        r = requests.get(u, headers=_HEADERS, timeout=_TIMEOUT)
        text = _strip_html(r.text)
        return text[:4000] if text else "The page had no readable text."
    except Exception as exc:  # noqa: BLE001
        log.exception("Fetch failed")
        return f"I couldn't fetch that page: {exc}"


def _strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()
