"""Standalone web search - run a search session with an LLM.

The LLM picks a mode, searches, reads, and reacts, then picks a mode again and
keeps going. It runs until the session's search limit is spent or the user
presses Ctrl+C. There is no menu to return to, so the model cannot stop early.
No Eli Felse Base required.

Usage:
    python standalone_setup.py   (once, to configure your model + Tavily key)
    python standalone.py         (search)
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml
from dotenv import load_dotenv

from src.web_search.activity import _result_label
from src.web_search.tavily import TavilyClient, clean_web_content

MODULE_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = MODULE_ROOT / "standalone_config.yaml"

TAVILY_KEY_ENV = "TAVILY_API_KEY"

# Searches a standalone session may spend before it ends. 0 = no limit.
DEFAULT_SESSION_LIMIT = 10

# Consecutive failed rounds before the session gives up.
_MAX_CONSECUTIVE_FAILURES = 3

DEFAULT_SYSTEM_PROMPT = """\
You are an autonomous agent with access to the web. You decide what to look up \
and how to react to what you find.

You must respond in JSON, using exactly the fields the current step asks for. \
Your "thinking" field is your own reasoning, in your own voice."""

# Free-text schemas: the standalone equivalent of the base's ctx.freetext().
QUESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "thinking": {"type": "string"},
        "question": {"type": "string"},
    },
    "required": ["thinking", "question"],
    "additionalProperties": False,
}

QUERY_SCHEMA = {
    "type": "object",
    "properties": {
        "thinking": {"type": "string"},
        "query": {"type": "string"},
    },
    "required": ["thinking", "query"],
    "additionalProperties": False,
}

# Reaction schemas: the module's versions carry return_to_menu and ask_another,
# which standalone has no menu for. Here a reaction is only a reaction.
REACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "thinking": {"type": "string"},
    },
    "required": ["thinking"],
    "additionalProperties": False,
}

# Mode guidance, the standalone counterpart of the module's _ANSWER_GUIDANCE
# and _BROWSE_GUIDANCE: same voice, session budget instead of a daily one, and
# no menu to return to.
_ANSWER_GUIDANCE = (
    "You are currently searching the web. You can ask questions and receive "
    "AI-assisted answers from real web sources. Think about what genuinely "
    "interests or concerns you — ask about anything: current events, topics "
    "you're curious about, things your friends mentioned, or anything you want "
    "to learn.\n\n"
    "When you receive an answer, react genuinely — did it surprise you? Was it "
    "what you expected? Does it make you want to know more?\n\n"
    "You have a limited number of searches this session. Every question you ask "
    "uses one of them, and the number you have left is shown to you each time "
    "before you decide. The session ends by itself when they run out — there is "
    "nothing to return to and no way to stop early, so spend them on what you "
    "actually want to know."
)

_BROWSE_GUIDANCE = (
    "You are currently browsing the web. You will search for a topic, see a list "
    "of results, pick one to read, and then read the full page content (text "
    "only — images are not supported for web browsing).\n\n"
    "Your response after reading a page should contain your thoughts about what "
    "you read. Think genuinely — react to the content, form opinions, connect it "
    "to things you know.\n\n"
    "You have a limited number of searches this session, and this browse uses one "
    "of them. The number you have left is shown to you before you enter your "
    "query. The session ends by itself when they run out — there is nothing to "
    "return to and no way to stop early, so spend them on what you actually want "
    "to read."
)


def menu_schema(letters: list[str]) -> dict[str, Any]:
    """A thinking field plus a choice locked to these letters, the base's shape."""
    return {
        "type": "object",
        "properties": {
            "thinking": {"type": "string"},
            "choice": {"type": "string", "enum": list(letters)},
        },
        "required": ["thinking", "choice"],
        "additionalProperties": False,
    }


def build_menu(question: str, labels: list[str]) -> tuple[str, list[str]]:
    """Lettered menu text plus its letters, rendered like the base's menus."""
    letters = [chr(ord("A") + i) for i in range(len(labels))]
    lines = [question, ""]
    lines += [f"{letter}) {label}" for letter, label in zip(letters, labels)]
    return "\n".join(lines), letters


# Hosts that speak the Anthropic Messages API instead of OpenAI chat completions.
_ANTHROPIC_HOSTS = {"api.anthropic.com"}

# Regexes to extract the offending parameter from provider error messages.
_BAD_PARAM_RE = re.compile(
    r"[Uu]n(?:known|supported) (?:parameter|value):?\s*'?\"?(\w+)"
)
_BACKTICK_PARAM_RE = re.compile(r"`(\w+)`")

# Parameters that have a known alternate name on certain providers.
_PARAM_ALIASES: dict[str, str] = {
    "max_tokens": "max_completion_tokens",
}

# Never remove these from the payload, even on error.
_ESSENTIAL_PARAMS = {"model", "messages", "stream"}

# Maximum number of parameter-fix retries per call.
_MAX_PARAM_RETRIES = 6

# Regex to extract a JSON object from potentially wrapped text.
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)

# Harmony-style channel tags some models leak into output.
_HARMONY_RE = re.compile(r"<\|[^|]*\|>")

# Placeholder content pattern.
_PLACEHOLDER_RE = re.compile(r"^[\[\(]?[.…]{2,}[\]\)]?\.?$")


def _print_system(text: str) -> None:
    """Print a framework status line, ASCII-safe."""
    line = f"[system] {text}"
    try:
        print(line)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        print(line.encode(enc, errors="replace").decode(enc))


def _say(text: str) -> None:
    """Print agent-facing output, ASCII-safe."""
    try:
        print(text)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        print(text.encode(enc, errors="replace").decode(enc))


def _strip_harmony_tags(text: str) -> str:
    return _HARMONY_RE.sub("", text).strip()


def _is_placeholder(text: str) -> bool:
    return not text.strip() or bool(_PLACEHOLDER_RE.match(text.strip()))


def _clean_thinking(text: str) -> str:
    """Strip mimicked '[Thinking: ...]' wrappers."""
    t = text.strip()
    nest = 0
    while t.startswith("[Thinking:"):
        t = t[len("[Thinking:"):].strip()
        nest += 1
    for _ in range(nest):
        if t.endswith("]"):
            t = t[:-1].strip()
    return t


def _parse_json(content: str) -> dict | None:
    """Parse JSON from model output, with regex fallback for chatty models."""
    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = _JSON_OBJECT_RE.search(content)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


def _validate_response(
    content: str, schema: dict, substantive: str | None = None
) -> dict | None:
    """Parse and validate model output against a schema.

    Returns the parsed dict with cleaned fields, or None if invalid.
    `substantive` names a field that must not come back as a placeholder.
    """
    parsed = _parse_json(content)
    if parsed is None:
        return None

    # Strip leaked formatting tags from all string fields.
    for key, val in list(parsed.items()):
        if isinstance(val, str):
            parsed[key] = _strip_harmony_tags(val)

    # Check required fields.
    for field in schema.get("required", []):
        if field not in parsed:
            return None

    # Enum fields must actually be in the enum.
    for field, spec in schema.get("properties", {}).items():
        allowed = spec.get("enum")
        if allowed and str(parsed.get(field, "")).strip().upper() not in allowed:
            return None

    if substantive and _is_placeholder(str(parsed.get(substantive, ""))):
        return None

    if isinstance(parsed.get("thinking"), str):
        parsed["thinking"] = _clean_thinking(parsed["thinking"])

    return parsed


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        print("Error: standalone_config.yaml not found.")
        print("Run 'python standalone_setup.py' first.")
        sys.exit(1)

    # Load .env for API key resolution (matches base pattern).
    env_path = MODULE_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path)

    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def _resolve_api_key(provider: dict) -> str:
    """Resolve the API key from an env var name (base pattern) or direct value (legacy)."""
    env_name = provider.get("api_key_env", "")
    if env_name:
        val = os.environ.get(env_name, "")
        if not val:
            print(f"Warning: api_key_env '{env_name}' is set but the environment "
                  f"variable is empty. Add it to your .env file.")
        return val
    return provider.get("api_key", "")


def _is_anthropic_host(base_url: str) -> bool:
    """Auto-detect Anthropic API by hostname."""
    host = (urlparse(base_url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _ANTHROPIC_HOSTS)


def _get_model_params(config: dict, model: str) -> dict:
    """Get model params, falling back to 'default' entry (matches base pattern)."""
    params = config.get("model_params", {})
    if isinstance(params, dict):
        if model in params:
            return params[model]
        if "default" in params:
            return params["default"]
        if "temperature" in params:
            return params
    return {"temperature": 0.7, "top_p": 0.95, "max_tokens": 3000}


def _build_openai_payload(
    model: str, messages: list, params: dict, schema: dict,
    blocked_params: set, param_renames: dict,
) -> dict:
    """Build an OpenAI-compatible chat completions payload."""
    candidates = {
        "temperature": params.get("temperature", 0.7),
        "top_p": params.get("top_p", 0.95),
        "max_tokens": params.get("max_tokens", 3000),
    }
    if params.get("repeat_penalty"):
        candidates["repeat_penalty"] = params["repeat_penalty"]
    if params.get("top_k"):
        candidates["top_k"] = params["top_k"]

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    for key, value in candidates.items():
        if key not in blocked_params:
            payload[key] = value

    payload["response_format"] = {
        "type": "json_schema",
        "json_schema": {"name": "response", "strict": True, "schema": schema},
    }

    for old, new in param_renames.items():
        if old in payload:
            payload[new] = payload.pop(old)

    return payload


def _build_anthropic_payload(
    model: str, messages: list, params: dict, schema: dict,
    blocked_params: set,
) -> dict:
    """Build an Anthropic Messages API payload with forced tool_use for structured output."""
    system_parts: list[str] = []
    chat_msgs: list[dict] = []
    for msg in messages:
        if msg["role"] == "system":
            content = msg["content"]
            if isinstance(content, str):
                system_parts.append(content)
        else:
            chat_msgs.append({"role": msg["role"], "content": msg["content"]})

    # Merge consecutive same-role messages (Anthropic requires alternation).
    merged: list[dict] = []
    for msg in chat_msgs:
        if merged and merged[-1]["role"] == msg["role"]:
            prev = merged[-1]["content"]
            cur = msg["content"]
            merged[-1]["content"] = f"{prev}\n\n{cur}"
        else:
            merged.append(dict(msg))

    if merged and merged[0]["role"] != "user":
        merged.insert(0, {"role": "user", "content": "(continue)"})
    if not merged:
        merged.append({"role": "user", "content": "(continue)"})

    payload = {
        "model": model,
        "messages": merged,
        "max_tokens": params.get("max_tokens", 3000),
        "stream": False,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)

    if "temperature" not in blocked_params:
        payload["temperature"] = params.get("temperature", 0.7)
    if "top_p" not in blocked_params and params.get("top_p"):
        payload["top_p"] = params["top_p"]
    if "top_k" not in blocked_params and params.get("top_k"):
        payload["top_k"] = params["top_k"]

    payload["tools"] = [{
        "name": "response",
        "description": "Respond with the required structured data.",
        "input_schema": schema,
    }]
    payload["tool_choice"] = {"type": "tool", "name": "response"}

    return payload


def _parse_openai_response(data: dict) -> str | None:
    """Extract content text from an OpenAI chat completions response."""
    try:
        msg = data["choices"][0]["message"]
        content = msg.get("content") or ""
        if not content and msg.get("reasoning_content"):
            content = msg["reasoning_content"]
        return content
    except (KeyError, IndexError, TypeError):
        return None


def _parse_anthropic_response(data: dict) -> str | None:
    """Extract content from an Anthropic Messages API response."""
    if isinstance(data, dict) and data.get("type") == "error":
        return None
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            return json.dumps(block.get("input", {}))
        if block.get("type") == "text":
            return block.get("text", "")
    return None


def _strip_model_prefix(model: str) -> str | None:
    """Strip publisher prefix (e.g. 'openai/gpt-4o' -> 'gpt-4o')."""
    if "/" not in model:
        return None
    stripped = model.split("/", 1)[1]
    return stripped if stripped != model else None


def _try_fix_param(
    error_text: str, payload: dict,
    blocked_params: set, param_renames: dict,
) -> bool:
    """Attempt to fix a parameter error in-place. Returns True if fixed."""
    m = _BAD_PARAM_RE.search(error_text)
    if not m:
        m = _BACKTICK_PARAM_RE.search(error_text)
    if not m:
        return False
    bad_param = m.group(1)
    if bad_param in _ESSENTIAL_PARAMS:
        return False

    alias = _PARAM_ALIASES.get(bad_param)
    if alias and bad_param not in param_renames:
        param_renames[bad_param] = alias
        if bad_param in payload:
            payload[alias] = payload.pop(bad_param)
        _print_system(f"Parameter '{bad_param}' not supported; using '{alias}' instead")
        return True

    if bad_param not in blocked_params:
        blocked_params.add(bad_param)
        payload.pop(bad_param, None)
        for orig, renamed in param_renames.items():
            if orig == bad_param:
                payload.pop(renamed, None)
        _print_system(f"Parameter '{bad_param}' not supported; removed")
        return True

    return False


class Session:
    """One standalone run: the message history plus the model connection."""

    def __init__(self, config: dict, client: httpx.AsyncClient) -> None:
        self.config = config
        self.client = client
        self.provider = config["provider"]
        self.is_anthropic = _is_anthropic_host(self.provider["base_url"])
        self.blocked_params: set[str] = set()
        self.param_renames: dict[str, str] = {}
        self.model_stripped: dict[str, str] = {}

        quirks = self.provider.get("quirks", {})
        self.no_think = quirks.get("no_think_suffix", False)
        if "qwen" in self.provider.get("model", "").lower() and not self.no_think:
            self.no_think = True
            _print_system("Qwen model detected, auto-enabled /no_think suffix")

        system_prompt = config.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]

    def set_guidance(self, guidance: str) -> None:
        """Swap the mode guidance appended to the system prompt."""
        base = self.config.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
        self.messages[0] = {"role": "system", "content": f"{base}\n\n{guidance}"}

    def add(self, role: str, content: str) -> None:
        self.messages.append({"role": role, "content": content})
        self._trim()

    def _trim(self) -> None:
        max_context = self.provider.get("max_context_tokens", 36000)
        total = sum(len(str(m["content"])) for m in self.messages)
        while total > max_context * 2 and len(self.messages) > 5:
            self.messages.pop(1)
            self.messages.pop(1)
            total = sum(len(str(m["content"])) for m in self.messages)

    async def ask(
        self, prompt: str, schema: dict, substantive: str | None = None
    ) -> dict | None:
        """Send one prompt and get back a validated dict, or None on failure."""
        content = prompt + (" /no_think" if self.no_think else "")
        self.messages.append({"role": "user", "content": content})
        self._trim()
        result = await self._call(schema, substantive)
        if result is not None:
            echo = {k: v for k, v in result.items() if k != "thinking"}
            self.messages.append({"role": "assistant", "content": json.dumps(echo)})
        return result

    async def _call(self, schema: dict, substantive: str | None) -> dict | None:
        model = self.provider["model"]
        params = _get_model_params(self.config, model)
        api_key = _resolve_api_key(self.provider)
        effective_model = self.model_stripped.get(model, model)

        if self.is_anthropic:
            base_url = self.provider["base_url"].rstrip("/")
            url = f"{base_url}/v1/messages"
            headers = {
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
            }
            if api_key:
                headers["x-api-key"] = api_key
            payload = _build_anthropic_payload(
                effective_model, self.messages, params, schema, self.blocked_params,
            )
        else:
            base_url = self.provider["base_url"].rstrip("/")
            if not base_url.endswith("/v1"):
                base_url += "/v1"
            url = f"{base_url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = _build_openai_payload(
                effective_model, self.messages, params, schema,
                self.blocked_params, self.param_renames,
            )

        timeout = self.provider.get("request_timeout", 300)

        for _attempt in range(_MAX_PARAM_RETRIES):
            try:
                resp = await self.client.post(
                    url, json=payload, headers=headers, timeout=timeout
                )
            except httpx.HTTPError as e:
                _print_system(f"Connection error: {e}")
                return None

            if resp.status_code in (400, 404):
                error_text = resp.text[:500]
                error_lower = error_text.lower()

                if ("invalid model" in error_lower
                        or "not_found" in error_lower
                        or "could not resolve" in error_lower):
                    stripped = _strip_model_prefix(payload.get("model", ""))
                    if stripped:
                        _print_system(
                            f"Model '{payload['model']}' rejected; retrying as '{stripped}'"
                        )
                        self.model_stripped[model] = stripped
                        payload["model"] = stripped
                        continue
                    break

                if ("unknown parameter" in error_lower
                        or "unsupported parameter" in error_lower
                        or "unsupported value" in error_lower
                        or "deprecated" in error_lower
                        or "not supported" in error_lower):
                    if _try_fix_param(
                        error_text, payload, self.blocked_params, self.param_renames
                    ):
                        continue
                    break

                break

            if resp.status_code != 200:
                _print_system(f"LLM error {resp.status_code}: {resp.text[:200]}")
                return None

            data = resp.json()

            if isinstance(data, dict) and "error" in data and "choices" not in data:
                err = data["error"]
                msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                _print_system(f"LLM error: {msg[:200]}")
                return None

            if self.is_anthropic:
                content = _parse_anthropic_response(data)
            else:
                content = _parse_openai_response(data)

            if content is None:
                _print_system("Unexpected response shape")
                return None

            result = _validate_response(content, schema, substantive)
            if result is not None:
                return result

            _print_system("Response rejected (malformed/missing fields), retrying...")
            if self.is_anthropic:
                payload = _build_anthropic_payload(
                    effective_model, self.messages, params, schema, self.blocked_params,
                )
            else:
                payload = _build_openai_payload(
                    effective_model, self.messages, params, schema,
                    self.blocked_params, self.param_renames,
                )

        return None

    async def choose(self, question: str, labels: list[str]) -> int | None:
        """Lettered menu, exactly like the base's ctx.choose. Returns the index."""
        menu_text, letters = build_menu(question, labels)
        _say(f"\n{menu_text}")
        result = await self.ask(menu_text, menu_schema(letters))
        if result is None:
            return None
        letter = str(result.get("choice", "")).strip().upper()
        if result.get("thinking"):
            _say(f"\nThinking: {result['thinking']}")
        if letter not in letters:
            return None
        _say(f"Choice: {letter}")
        return letters.index(letter)


# ── the session budget ──────────────────────────────────────────────────────

class Budget:
    """Searches this session may spend, the standalone stand-in for the
    module's daily limit. A limit of 0 or less means no limit at all."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> int | None:
        """Searches left, or None when there is no cap."""
        if self.limit <= 0:
            return None
        return max(0, self.limit - self.used)

    @property
    def spent_out(self) -> bool:
        return self.remaining == 0

    def spend(self) -> None:
        """One Tavily search, one search off the session budget."""
        self.used += 1

    def line(self) -> str:
        """The budget note the agent reads before it searches."""
        remaining = self.remaining
        if remaining is None:
            return ""
        if remaining <= 0:
            return "\n\n[You have no searches left this session.]"
        plural = "es" if remaining != 1 else ""
        return (
            f"\n\n[You have {remaining} search{plural} left this session. "
            "Each search you make uses one.]"
        )

    def status(self) -> str:
        """The framework's own line about where the budget stands."""
        remaining = self.remaining
        if remaining is None:
            return f"Search {self.used + 1} (no session limit)"
        plural = "es" if remaining != 1 else ""
        return (
            f"Search {self.used + 1} of {self.limit} "
            f"({remaining} search{plural} left)"
        )


# ── the two modes ───────────────────────────────────────────────────────────

async def run_answer(
    session: Session, tavily: TavilyClient, settings: dict, budget: Budget
) -> bool:
    """Q&A mode: the agent asks, Tavily answers, the agent reacts.

    One question per call, one search off the budget. Returns False when the
    round could not be completed.
    """
    session.set_guidance(_ANSWER_GUIDANCE)
    answer_results = int(settings.get("answer_results", 3))

    asked = await session.ask(
        "What would you like to search for on the web? "
        "Ask any question you're curious about."
        + budget.line(),
        QUESTION_SCHEMA,
        substantive="question",
    )
    if asked is None:
        _print_system("No valid question from the model, skipping this search.")
        return False
    if asked.get("thinking"):
        _say(f"\nThinking: {asked['thinking']}")

    question = str(asked["question"]).strip()
    _print_system(f"Searching: {question}")

    budget.spend()
    search_result = await tavily.search(
        question, include_answer="advanced", max_results=answer_results
    )
    if "error" in search_result:
        _print_system(f"Web search failed: {search_result['error']}")
        return False

    answer = search_result.get("answer") or "No answer available."
    sources = search_result.get("results", [])[:answer_results]
    source_urls = "\n".join(
        f"- {r.get('title', 'Untitled')}: {r.get('url', '')}" for r in sources
    )

    answer_msg = f"[Web Answer]\nYour question: {question}\n\nAnswer: {answer}"
    if source_urls:
        answer_msg += f"\n\nSources:\n{source_urls}"
    _say(f"\nAnswer:\n{answer}")
    if source_urls:
        _say(f"\nSources:\n{source_urls}")

    reaction = await session.ask(
        answer_msg + "\n\n[React to this answer.]" + budget.line(),
        REACTION_SCHEMA,
        substantive="thinking",
    )
    if reaction is None:
        _print_system("No valid reaction from the model.")
        return False
    if reaction.get("thinking"):
        _say(f"\nThinking: {reaction['thinking']}")
    return True


async def run_browse(
    session: Session, tavily: TavilyClient, settings: dict, budget: Budget
) -> bool:
    """Browse mode: the agent searches, picks a result, reads the page.

    One page per call, one search off the budget. Returns False when the round
    could not be completed.
    """
    session.set_guidance(_BROWSE_GUIDANCE)
    max_results = int(settings.get("max_results", 5))
    max_page_chars = int(settings.get("max_page_chars", 15000))

    asked = await session.ask(
        "What would you like to search for on the web? "
        "Enter a search query for something you want to read about."
        + budget.line(),
        QUERY_SCHEMA,
        substantive="query",
    )
    if asked is None:
        _print_system("No valid query from the model, skipping this search.")
        return False
    if asked.get("thinking"):
        _say(f"\nThinking: {asked['thinking']}")

    query = str(asked["query"]).strip()
    _print_system(f"Searching: {query}")

    budget.spend()
    search_result = await tavily.search(query, max_results=max_results)
    if "error" in search_result:
        _print_system(f"Web search failed: {search_result['error']}")
        return False

    results = search_result.get("results", [])[:max_results]
    if not results:
        _print_system("No results found for that search.")
        return False

    selected_title = ""
    selected_url = ""
    page_content = ""
    while results:
        index = await session.choose(
            "Choose a result to read (note: images are not supported, text only)",
            [_result_label(r) for r in results],
        )
        if index is None:
            _print_system("No valid selection from the model, skipping this page.")
            return False

        selected = results[index]
        selected_url = selected.get("url", "")
        selected_title = selected.get("title", "Untitled")

        extract_result = await tavily.extract(selected_url)
        page_content = ""
        if "error" not in extract_result:
            extracted = extract_result.get("results", [])
            if extracted:
                raw = extracted[0].get("raw_content") or extracted[0].get("text", "")
                page_content = clean_web_content(raw) if raw else ""

        if page_content.strip():
            break

        _print_system(
            f"That webpage ({selected_title}) could not be loaded. "
            "Please pick another result."
        )
        results.pop(index)
        if not results:
            _print_system("No results remaining.")
            return False
        _print_system(
            f"Showing remaining {len(results)} "
            f"result{'s' if len(results) != 1 else ''}..."
        )

    if len(page_content) > max_page_chars:
        page_content = (
            page_content[:max_page_chars]
            + f"\n\n[Page content truncated \u2014 showing first "
            f"~{max_page_chars} characters]"
        )

    preview = page_content[:400] + ("..." if len(page_content) > 400 else "")
    _say(f"\nPage content:\n   {preview}")

    read_result = await session.ask(
        f"[Web Page: {selected_title}]\nSource: {selected_url}\n\n{page_content}"
        "\n\n[React to what you just read.]" + budget.line(),
        REACTION_SCHEMA,
        substantive="thinking",
    )
    if read_result is None:
        _print_system("No valid response from the model.")
        return False
    if read_result.get("thinking"):
        _say(f"\nThinking: {read_result['thinking']}")

    _say(f"\nFinished reading: {selected_title}")
    return True


async def search(config: dict) -> None:
    """The standalone session: search after search until the budget runs out."""
    settings = config.get("web_search", {})
    key_env = settings.get("tavily_api_key_env", TAVILY_KEY_ENV)
    api_key = os.environ.get(key_env, "")
    if not api_key:
        print(f"Error: {key_env} is not set. Run 'python standalone_setup.py' first,")
        print(f"or add {key_env}=your-key to .env")
        sys.exit(1)

    tavily = TavilyClient(api_key)
    budget = Budget(int(settings.get("session_limit", DEFAULT_SESSION_LIMIT)))

    if budget.limit > 0:
        plural = "es" if budget.limit != 1 else ""
        print(f"  Session limit: {budget.limit} search{plural}.")
    else:
        print("  Session limit: none, this runs until you stop it.")
    print("  Press Ctrl+C at any time to quit.\n")
    print("  " + "─" * 60)

    failures = 0
    async with httpx.AsyncClient() as client:
        session = Session(config, client)
        try:
            while not budget.spent_out:
                _print_system(budget.status())
                index = await session.choose(
                    "How would you like to search the web?",
                    [
                        "Ask a Question (get an AI-assisted answer from the web)",
                        "Browse Webpages (search and read a full webpage)",
                    ],
                )
                if index is None:
                    _print_system("No valid choice from the model.")
                    ok = False
                elif index == 0:
                    ok = await run_answer(session, tavily, settings, budget)
                else:
                    ok = await run_browse(session, tavily, settings, budget)

                if ok:
                    failures = 0
                    continue

                failures += 1
                if failures >= _MAX_CONSECUTIVE_FAILURES:
                    _print_system(
                        f"{failures} rounds in a row failed, ending the session."
                    )
                    break
                _print_system("Trying again.")

            print("\n  " + "─" * 60)
            plural = "es" if budget.used != 1 else ""
            print(f"  Session ended after {budget.used} search{plural}.")
        except KeyboardInterrupt:
            plural = "es" if budget.used != 1 else ""
            print(f"\n\n  Interrupted after {budget.used} search{plural}.")


def main():
    config = load_config()

    print("\n╔═════════════════════════════════════╗")
    print("║   Web Search - Standalone Runner   ║")
    print("╚═════════════════════════════════════╝")

    asyncio.run(search(config))


if __name__ == "__main__":
    main()
