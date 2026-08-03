# Standalone mode

Let an LLM search the web without the full Eli Felse framework.

## Setup

```bash
git clone https://github.com/ella0333/Eli_Felse_Web_Search.git
cd Eli_Felse_Web_Search
python -m venv .venv
.venv\Scripts\activate        # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python standalone_setup.py
```

The standalone setup wizard asks for your Tavily API key, spends one credit checking
that it works, and then configures your model connection.

Tavily has a free tier: 1,000 API credits a month, no credit card. Get a key at
[tavily.com](https://www.tavily.com/).

### standalone_setup.py

Configures your LLM connection. Creates `standalone_config.yaml` with:

- **Provider**: LM Studio, Ollama, OpenRouter, OpenAI, or custom URL
- **API key**: required for cloud providers, usually empty for local
- **Model name**: the exact model ID your backend serves
- **Max context tokens**: how much history to keep (default 36000)
- **Max page characters**: how much of a web page the model reads (default 15000)
- **Searches per session**: how many searches a run may spend before it stops
  (default 10, `0` for no limit)
- **System prompt**: who the model is while it searches (default provided)

Both keys go to `.env`: the Tavily key as `TAVILY_API_KEY`, the model key under
whatever env-var name the config references. Neither is ever written to the config
file.

The same model requirements apply as
[Eli Felse Base](https://github.com/ella0333/Eli_Felse_Base) - any model that supports
OpenAI-compatible chat completions will work. See the
[Model Options Guide](https://github.com/ella0333/Eli_Felse_Base/blob/main/docs/model-options.md)
for recommendations. Recommended: 8B+ parameter models with good instruction following.

## Searching

```bash
python standalone.py
```

The model runs the session itself, one search after another:

1. Picks a mode from a lettered menu: ask a question, or browse webpages
2. **Ask a Question**: writes a question, reads Tavily's answer and sources, and reacts
3. **Browse Webpages**: writes a search query, picks a result from the menu, reads the
   extracted page text, and reacts
4. Goes back to step 1 with one fewer search left

Press **Ctrl+C** at any time to quit.

## The session limit

Standalone has no menu to return to, so the model cannot end a run. What ends it is
the session limit: `web_search.session_limit`, set during setup and editable in
`standalone_config.yaml`. Every question and every browse spends one search off it,
which is also one Tavily credit.

The model is told how many searches it has left before each one, the same way the
module tells it about the daily limit inside the framework. Set the limit to `0` for
no cap, and the run continues until you stop it.

The daily limit (`activities.web_search.daily_limit`) belongs to the framework, not
to standalone; the two are separate settings and standalone never reads the daily one.

## How it ends

A run ends when:
- The session limit is spent
- Three rounds in a row fail (no valid response from the model, or a failed search)
- You press Ctrl+C

A single failed round does not end the run. A search that returns nothing, a page
that will not load, or a malformed response costs that round and the next one starts
fresh.

## Config format

```yaml
provider:
  base_url: "http://127.0.0.1:1234"
  api_key_env: ""            # name of the env var holding the key ("" = local)
  model: "qwen3-8b"
  max_context_tokens: 36000
  request_timeout: 300

model_params:
  default:
    temperature: 0.7
    top_p: 0.95
    max_tokens: 3000

web_search:
  tavily_api_key_env: "TAVILY_API_KEY"
  session_limit: 10          # searches per run (0 = no limit)
  max_results: 5
  answer_results: 3
  max_page_chars: 15000

system_prompt: ""            # empty = use default
```

## Menus match the framework

Every choice the model makes is a lettered menu with the letters as the schema enum,
the same frame the base uses. The model answers `A` or `B`; the standalone runner maps
that back to the mode or the result. A URL is never something the model types.

The one thing standalone drops is `return_to_menu`. Inside the framework the model
uses it to hand control back to the activity menu, and the module's response schemas
carry it. Standalone has nowhere to hand control back to, so its reaction schema is
just a `thinking` field and the mode guidance tells the model the run ends on its own.

## Context management

The standalone runner keeps a rolling conversation history. When it exceeds
approximately `max_context_tokens * 2` characters (rough estimate at 3 chars/token),
older exchanges are trimmed from the front while keeping the system prompt and
most recent turns.
