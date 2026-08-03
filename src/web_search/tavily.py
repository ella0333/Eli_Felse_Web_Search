"""Tavily API client: the two endpoints this module uses.

`search` backs both modes (with an AI-written answer in Q&A mode, without one
in browse mode) and `extract` pulls the readable text out of a chosen page.

Both retry three times with a widening backoff and return either the parsed
JSON body or `{"error": "..."}`. Callers check for the key rather than catching
exceptions, so a dead network is just another thing the agent reads.
"""

from __future__ import annotations

import asyncio
import re
import sys
from typing import Any

import httpx

API_BASE = "https://api.tavily.com"
API_KEY_ENV = "TAVILY_API_KEY"

REQUEST_TIMEOUT = 30
MAX_RETRIES = 3

# Image stripping: extracted pages are text-only for the agent.
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_DATA_URI_RE = re.compile(r"data:image/[^;\s]+;base64,[A-Za-z0-9+/=]+")
_HTML_IMG_RE = re.compile(r"<img[^>]*>")
_REPEATED_IMAGE_RE = re.compile(r"(\(image\)\s*){2,}")
_BLANK_LINES_RE = re.compile(r"\n{3,}")

try:
    from elifelse.textutils import print_system
except ImportError:
    # Standalone mode - no base framework installed.
    def print_system(text: str) -> None:
        line = f"[system] {text}"
        try:
            print(line)
        except UnicodeEncodeError:
            enc = sys.stdout.encoding or "ascii"
            print(line.encode(enc, errors="replace").decode(enc))


def clean_web_content(text: str) -> str:
    """Strip images, base64 data, and markdown image tags from extracted text."""
    text = _MARKDOWN_IMAGE_RE.sub("(image)", text)
    text = _DATA_URI_RE.sub("(image)", text)
    text = _HTML_IMG_RE.sub("(image)", text)
    text = _REPEATED_IMAGE_RE.sub("(image)\n", text)
    text = _BLANK_LINES_RE.sub("\n\n", text)
    return text.strip()


class TavilyClient:
    """Thin async wrapper around the Tavily search and extract endpoints."""

    def __init__(self, api_key: str, timeout: int = REQUEST_TIMEOUT) -> None:
        self.api_key = api_key
        self.timeout = timeout

    async def search(
        self,
        query: str,
        include_answer: str | None = None,
        max_results: int = 5,
    ) -> dict[str, Any]:
        """Search the web. `include_answer="advanced"` adds a written answer."""
        payload: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
        }
        if include_answer:
            payload["include_answer"] = include_answer
        return await self._post("/search", payload, "search")

    async def extract(self, url: str) -> dict[str, Any]:
        """Pull the readable text out of one page."""
        payload = {"urls": url, "format": "text", "extract_depth": "basic"}
        return await self._post("/extract", payload, "extract")

    async def _post(
        self, endpoint: str, payload: dict[str, Any], label: str
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        for attempt in range(MAX_RETRIES):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(
                        f"{API_BASE}{endpoint}", headers=headers, json=payload
                    )
                    resp.raise_for_status()
                    return resp.json()
            except Exception as e:
                print_system(
                    f"Tavily {label} error (attempt {attempt + 1}/{MAX_RETRIES}): {e}"
                )
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(2 * (attempt + 1))
                else:
                    return {"error": str(e)}
        return {"error": f"Tavily {label} failed after retries"}
