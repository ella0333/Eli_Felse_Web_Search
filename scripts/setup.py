#!/usr/bin/env python3
"""Web Search module setup - interactive wizard.

Matches the style of the base's `elifelse init` wizard. Asks for your Tavily
API key, checks it with one live search, and appends it to the base's .env
file. The key is never written to a config file.
"""

import json
import os
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

MODULE_ROOT = Path(__file__).resolve().parent.parent
BASE_ROOT = MODULE_ROOT.parent.parent.parent  # data/modules/web_search -> base root
BASE_CONFIG = BASE_ROOT / "config.yaml"

API_KEY_ENV = "TAVILY_API_KEY"
TAVILY_SEARCH = "https://api.tavily.com/search"

DEFAULT_DAILY_LIMIT = 5


# ── IO helpers (mirrors base WizardIO) ──────────────────────────────────────

def say(msg: str) -> None:
    print(f"[system] {msg}")


def text(prompt: str, default: str = "", show_default: bool = True) -> str:
    suffix = f" ({default})" if default and show_default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer or default


def yesno(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        answer = input(f"{prompt} ({hint}): ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        say("please answer y or n")


def integer(prompt: str, default: int, minimum: int = 0) -> int:
    while True:
        answer = input(f"{prompt} ({default}): ").strip()
        if not answer:
            return default
        if answer.isdigit() and int(answer) >= minimum:
            return int(answer)
        say(f"please enter a whole number >= {minimum}")


# ── Tavily check ────────────────────────────────────────────────────────────

def check_key(api_key: str) -> bool:
    """One basic search (1 credit) to confirm the key works."""
    payload = json.dumps({
        "query": "what is the capital of France",
        "max_results": 1,
        "search_depth": "basic",
    }).encode()
    req = Request(TAVILY_SEARCH, data=payload, headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    })
    try:
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
        return bool(data.get("results"))
    except (URLError, json.JSONDecodeError, OSError) as e:
        say(f"Tavily request failed: {e}")
        return False


# ── .env ────────────────────────────────────────────────────────────────────

def env_path() -> Path:
    """The base's .env when installed as a drop-in, otherwise the module's own."""
    if BASE_CONFIG.exists() or (BASE_ROOT / "pyproject.toml").exists():
        return BASE_ROOT / ".env"
    return MODULE_ROOT / ".env"


def write_env_key(api_key: str) -> None:
    path = env_path()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if API_KEY_ENV in existing:
        say(f"{path} already has {API_KEY_ENV}, leaving it unchanged")
        say(f"edit {path} by hand if you want to replace the key")
        return
    with path.open("a", encoding="utf-8") as f:
        if existing and not existing.endswith("\n"):
            f.write("\n")
        f.write(f"{API_KEY_ENV}={api_key}\n")
    say(f"wrote your Tavily key to {path}")


# ── Main wizard ─────────────────────────────────────────────────────────────

def main():
    say("Web Search setup - one key, then you're running.")
    say("Tavily has a free tier: 1,000 API credits a month, no credit card.")
    say("Grab a key at https://www.tavily.com/ and paste it below.")
    say("")

    existing_key = os.environ.get(API_KEY_ENV, "")
    if existing_key:
        say(f"{API_KEY_ENV} is already set in your environment")
        api_key = existing_key
        if not yesno("Use the existing key?", default=True):
            api_key = text("Tavily API key")
    else:
        say("It will be stored in .env, never in a config file.")
        api_key = text("Tavily API key")

    if not api_key:
        say("a Tavily API key is required")
        sys.exit(1)

    say("")
    say("checking your key (this uses 1 of your credits)...")
    if check_key(api_key):
        say("key works")
    else:
        say("could not validate the key, check it and try again")
        if not yesno("Continue anyway?", default=False):
            sys.exit(1)

    say("")
    say("The agent gets a daily search cap so it can't burn through your")
    say("credits in one afternoon. 5 a day sits well inside the free tier.")
    say("Set 0 for no cap.")
    daily_limit = integer("Searches per day", default=DEFAULT_DAILY_LIMIT)

    write_env_key(api_key)

    say("")
    if daily_limit != DEFAULT_DAILY_LIMIT:
        say("add this to your config.yaml to use the cap you picked:")
        say("  activities:")
        say("    web_search:")
        say(f"      daily_limit: {daily_limit}")
        say("")
    say("Done. Start the agent with:  elifelse run")
    say("'Search the Web' will appear in the activity menu.")


if __name__ == "__main__":
    main()
