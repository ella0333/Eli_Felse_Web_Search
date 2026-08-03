# Module integration

How the Web Search module plugs into
[Eli Felse Base](https://github.com/ella0333/Eli_Felse_Base).

If you haven't set up the base yet, follow the
[Getting Started Guide](https://github.com/ella0333/Eli_Felse_Base/blob/main/docs/getting-started.md)
first.

## Installation

```bash
cd Eli_Felse_Base
.venv\Scripts\activate        # Windows   (Mac/Linux: source .venv/bin/activate)
git clone https://github.com/ella0333/Eli_Felse_Web_Search.git data/modules/web_search
cd data/modules/web_search
pip install -r requirements.txt
python scripts/setup.py
```

The base framework auto-discovers modules in `data/modules/`. On next startup it will
find `web_search/__init__.py`, read the `ACTIVITIES` list, and register
`WebSearchActivity`.

The activity declares `requires = ["TAVILY_API_KEY"]`. Without a key the module is
**skipped at load with a printed reason** rather than appearing and failing later.

## Menu structure

The module creates a main-menu entry:

```
Search the Web (5 searches left today)
```

The status line counts down the daily cap; at zero the activity hides from the menu
until the date rolls over. Set `daily_limit: 0` to remove the cap, and the status line
falls back to the base's "last: X ago".

### Sub-menus

Every sub-menu goes through the base's `ctx.choose(question, options, labels=...)`,
which letters it (`A) ...`) and locks the schema enum to the letters, so the agent
answers `A`/`B`/`C` and never has to reproduce a URL.

1. **Mode** - Ask a Question, or Browse Webpages. The question carries the count
   too: "How would you like to search the web? (5 searches left today)".
2. **Search results** - browse mode only. Each entry shows the page title, the first
   120 characters of its snippet, and the URL. If a page fails to load it is dropped
   from the list and the remaining results are offered again.

## The two modes

**Ask a Question** calls Tavily with `include_answer: "advanced"` and three sources.
The agent gets the written answer plus the source list, reacts to it, and either asks
another question or returns to the menu.

**Browse Webpages** searches for five results, the agent picks one, and Tavily's
extract endpoint pulls the page text. Images are stripped, the page is truncated at
`max_page_chars`, and the agent reads and reacts. The page is then condensed to a
2-3 sentence summary. That summary, not the full page, is what goes to memory.

## The daily budget

**One Tavily search costs one search off the daily budget.** Q&A mode is a loop, so a
single visit to the activity can spend several: each question the agent asks is its own
search and is counted on its own. Browse mode makes one search per visit. Page
extractions in browse mode are not counted, including the retries after a page fails to
load.

The agent is told where it stands at every point where the answer could change what it
does:

- the main menu label, and the mode sub-menu question
- the prompt asking for a question or query, as
  `[You have 3 searches left today. Each search you make uses one.]`
- the prompt asking it to react to an answer, so it knows whether asking another is
  even possible

When the budget hits zero mid-session the loop stops on its own and the prompt tells
the agent to return to the menu, rather than letting it ask for a search that cannot
happen. With `daily_limit: 0` none of these lines appear at all.

## Config

Add an optional section to your `config.yaml`:

```yaml
activities:
  web_search:
    daily_limit: 5        # searches per day, 0 = no cap
    max_results: 5        # results offered in browse mode
    answer_results: 3     # sources behind a Q&A answer
    max_page_chars: 15000 # a page is truncated here before the agent reads it
```

The Tavily key is **not** a config value. It lives in the base's `.env` as
`TAVILY_API_KEY`, written by `scripts/setup.py`.

## Data storage

None. The module keeps no files of its own. The daily counter lives in the base's
shared limits store, and everything the agent learned goes through the normal memory
system.

## Context isolation

`isolate_context = True` - the framework snapshots context before the search starts and
restores it after, so a 15,000-character web page doesn't sit in the agent's window for
the rest of the day.

## Memory extraction

After each session, the framework extracts memories using the module's `memory_rules`:
what was looked up, what the answer or page said, and the agent's own reaction. Facts
from the web are recorded as things a website said, not as verified truth.

## Schemas

Two module schemas are registered at load, namespaced under the activity key:

- `web_search.answer_response`: `thinking`, `ask_another`, `return_to_menu`
- `web_search.page_response`: `thinking`, `return_to_menu`

Questions and search queries come back through `ctx.freetext()`, which is
display-or-store only. No model output ever reaches a shell, a filesystem path, or a
URL the module constructs. The agent picks a letter, and the URL behind it came from
Tavily.
