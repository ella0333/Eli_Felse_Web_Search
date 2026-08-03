"""Standalone setup wizard - configure model connection for standalone searching.

Creates standalone_config.yaml (provider + model params + the per-session search
limit) and a .env file for API keys. Follows the same setup flow as
'elifelse init' in the base module: secrets live in .env, the config only
references env-var NAMES.

Run once before using standalone.py.
"""

import json
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

import yaml

MODULE_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = MODULE_ROOT / "standalone_config.yaml"
ENV_PATH = MODULE_ROOT / ".env"

TAVILY_KEY_ENV = "TAVILY_API_KEY"
TAVILY_SEARCH = "https://api.tavily.com/search"


# ── prompt helpers (same conventions as base WizardIO) ──────────────────────

def _say(text: str) -> None:
    """Print a setup line, matching the base wizard's style."""
    try:
        print(f"[system] {text}")
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        print(f"[system] {text}".encode(enc, errors="replace").decode(enc))


def _text(prompt: str, default: str = "", show_default: bool = True) -> str:
    suffix = f" ({default})" if default and show_default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer or default


def _yesno(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        answer = input(f"{prompt} ({hint}): ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        _say("please answer y or n")


def _integer(prompt: str, default: int | None = None, minimum: int = 0,
             show_default: bool = True) -> int:
    suffix = f" ({default})" if default is not None and show_default else ""
    while True:
        answer = input(f"{prompt}{suffix}: ").strip()
        if not answer and default is not None:
            return default
        if answer.lstrip("-").isdigit() and int(answer) >= minimum:
            return int(answer)
        _say(f"please enter a whole number >= {minimum}")


def _choice(prompt: str, options: list[tuple[str, str]], default: str) -> str:
    """options = [(key, label), ...]; returns the chosen key."""
    _say(prompt)
    for i, (_, label) in enumerate(options, 1):
        _say(f"  {i}. {label}")
    keys = [k for k, _ in options]
    default_num = keys.index(default) + 1
    while True:
        answer = input(f"choose 1-{len(options)} ({default_num}): ").strip()
        if not answer:
            return default
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return keys[int(answer) - 1]
        _say(f"please enter a number from 1 to {len(options)}")


# ── Tavily key ──────────────────────────────────────────────────────────────

def _check_tavily_key(api_key: str) -> bool:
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
        _say(f"Tavily request failed: {e}")
        return False


# ── .env writer (matches base _write_env_stub) ─────────────────────────────

def _write_env_value(env_path: Path, var_name: str, value: str) -> None:
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    if var_name in existing:
        _say(f"{env_path} already has {var_name} set.")
        return
    with env_path.open("a", encoding="utf-8") as f:
        if existing and not existing.endswith("\n"):
            f.write("\n")
        f.write(f"{var_name}={value}\n")
    _say(f"wrote {var_name} to {env_path}")


def _write_env_stub(env_path: Path, var_name: str) -> None:
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    if var_name in existing:
        _say(f"{env_path} already has {var_name} set.")
        return
    key = _text(
        f"Paste your model API key for {var_name} "
        "(will be stored in .env, never in config.yaml)"
    )
    if not key:
        _say(f"No key entered. Add it later to {env_path} as: {var_name}=your-key")
        key = "PASTE-YOUR-API-KEY-HERE"
    with env_path.open("a", encoding="utf-8") as f:
        if existing and not existing.endswith("\n"):
            f.write("\n")
        f.write(f"{var_name}={key}\n")
    if key == "PASTE-YOUR-API-KEY-HERE":
        _say(f"wrote {env_path}. Open it and replace the placeholder with your key")
    else:
        _say(f"wrote {env_path}")


# ── main wizard ─────────────────────────────────────────────────────────────

def main():
    _say("Web Search standalone setup. A few questions, then you're searching.")
    _say("(Press Enter to accept the suggested default.)")
    _say("")

    if CONFIG_PATH.exists():
        if not _yesno("standalone_config.yaml already exists. Overwrite it?", default=False):
            _say("left everything as it was; nothing written")
            return

    # ── Tavily key ───────────────────────────────────────────────────────
    _say("This module searches the web through Tavily.")
    _say("Tavily has a free tier: 1,000 API credits a month, no credit card.")
    _say("Grab a key at https://www.tavily.com/")
    tavily_key = _text("Tavily API key")
    if not tavily_key:
        _say("a Tavily API key is required")
        sys.exit(1)

    _say("checking your key (this uses 1 of your credits)...")
    if _check_tavily_key(tavily_key):
        _say("key works")
    elif not _yesno("Continue anyway?", default=False):
        sys.exit(1)

    # ── Provider: where does the model run? ──────────────────────────────
    _say("")
    kind = _choice(
        "Where does the model run?",
        [
            ("lmstudio", "LM Studio on this computer (local, free)"),
            ("ollama", "Ollama on this computer (local, free)"),
            ("cloud", "A paid API (OpenRouter, OpenAI, Anthropic, etc.)"),
        ],
        default="lmstudio",
    )

    defaults = {
        "lmstudio": "http://127.0.0.1:1234",
        "ollama": "http://127.0.0.1:11434",
        "cloud": "https://api.openai.com/v1",
    }
    hints = {
        "lmstudio": "  (In LM Studio: Developer tab, look for the server URL, e.g. http://127.0.0.1:1234)",
        "ollama": "  (Ollama's default is http://127.0.0.1:11434)",
    }
    if kind in hints:
        _say(hints[kind])

    base_url = _text("Server URL", default=defaults[kind])

    model = _text(
        "Model identifier (e.g. 'qwen3-8b', 'openai/gpt-4o-mini')",
        default="default" if kind != "cloud" else "",
    ) or "default"

    api_key_env = ""
    if kind == "cloud":
        api_key_env = "ELIFELSE_API_KEY"

    _say("")
    _say("Context clamp: how many tokens the framework reserves for every prompt.")
    _say("Set this at or below what your model/server actually supports.")
    _say("The default of 36000 works for most local setups. Raise or lower as needed.")
    max_context = _integer(
        "Context tokens (suggestion: 36000)", default=36000, minimum=2000,
        show_default=False,
    )

    _say("")
    _say("Web pages get truncated before they reach the model, so a long")
    _say("article can't blow past your context clamp.")
    max_page_chars = _integer("Characters of a page to read", default=15000, minimum=1000)

    _say("")
    _say("Session limit: how many searches the model may run before standalone.py")
    _say("stops on its own. The model searches back to back until it hits this,")
    _say("so the limit is what keeps a run from going forever.")
    _say("Every question and every browse spends one Tavily credit.")
    _say("Enter 0 for no limit (it will then run until you press Ctrl+C).")
    session_limit = _integer("Searches per session", default=10, minimum=0)

    # System prompt
    _say("")
    _say("The system prompt tells the model who it is while it searches.")
    use_default_prompt = _yesno("Use default system prompt?", default=True)

    system_prompt = ""
    if not use_default_prompt:
        _say("Enter your system prompt (end with an empty line):")
        lines = []
        while True:
            line = input("  ")
            if not line:
                break
            lines.append(line)
        system_prompt = "\n".join(lines)

    # ── Build and write config ───────────────────────────────────────────
    config = {
        "provider": {
            "kind": "openai_compat",
            "base_url": base_url,
            "api_key_env": api_key_env,
            "model": model,
            "max_context_tokens": max_context,
            "request_timeout": 300,
            "quirks": {
                "no_think_suffix": False,
            },
        },
        "model_params": {
            "default": {
                "temperature": 0.7,
                "top_p": 0.95,
                "max_tokens": 3000,
            },
        },
        "web_search": {
            "tavily_api_key_env": TAVILY_KEY_ENV,
            "session_limit": session_limit,
            "max_results": 5,
            "answer_results": 3,
            "max_page_chars": max_page_chars,
        },
        "system_prompt": system_prompt,
    }

    config_yaml = (
        "# Generated by standalone_setup.py. Safe to edit by hand.\n"
        + yaml.dump(config, default_flow_style=False, sort_keys=False)
    )
    CONFIG_PATH.write_text(config_yaml, encoding="utf-8")
    _say(f"wrote {CONFIG_PATH}")

    # ── API keys (.env) ──────────────────────────────────────────────────
    _write_env_value(ENV_PATH, TAVILY_KEY_ENV, tavily_key)
    if api_key_env:
        _say("")
        _say("One more key: the one for the model itself.")
        _say(f"This is your key for {base_url}, the paid API you chose above")
        _say("(OpenRouter, OpenAI, Anthropic, and so on). It is not your Tavily")
        _say("key, which is already saved.")
        _write_env_stub(ENV_PATH, api_key_env)

    _say("")
    if session_limit > 0:
        plural = "es" if session_limit != 1 else ""
        _say(f"Each run does {session_limit} search{plural} and then stops. Change")
        _say("web_search.session_limit in standalone_config.yaml to adjust it.")
    else:
        _say("Runs have no search limit; press Ctrl+C to stop one. Set")
        _say("web_search.session_limit in standalone_config.yaml to add a limit.")
    _say("Done. Start searching with:  python standalone.py")


if __name__ == "__main__":
    main()
