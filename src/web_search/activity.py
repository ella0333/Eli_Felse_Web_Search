"""Web Search Activity - the Eli Felse module interface.

Registers as a drop-in activity. Provides:
- A main-menu entry showing how many searches are left today
- A sub-menu with the two modes: ask a question, or browse webpages
- Q&A mode: the agent asks, Tavily answers, the agent reacts and may ask again
- Browse mode: the agent searches, picks a result, reads the page, reacts
- A results menu that drops any page that fails to load and re-offers the rest
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tavily import API_KEY_ENV, TavilyClient, clean_web_content

if TYPE_CHECKING:
    from elifelse.activities.ctx import ActivityContext
    from elifelse.persona import Persona

try:
    from elifelse.activities.base import Activity
except ImportError:
    # Standalone mode - provide a stub
    class Activity:
        key = ""
        menu_label = ""
        requires = []
        requires_base = ""
        schemas = {}
        isolate_context = False
        memory_rules = ""
        survey = None

        def get_menu_label(self, ctx): return self.menu_label
        def get_status(self, ctx): return ""
        def get_prompt(self, persona): return ""
        def available(self, ctx): return True
        async def startup(self, ctx): pass
        async def run(self, ctx): pass

try:
    from elifelse.textutils import print_system
except ImportError:
    def print_system(text: str) -> None:
        print(f"[system] {text}")


MODULE_ROOT = Path(__file__).resolve().parent.parent.parent

# Config defaults (activities.web_search in config.yaml)
DEFAULT_DAILY_LIMIT = 5
DEFAULT_MAX_RESULTS = 5        # browse mode: results offered in the menu
DEFAULT_ANSWER_RESULTS = 3     # Q&A mode: sources behind the answer
DEFAULT_MAX_PAGE_CHARS = 15000

# ~~~ module schemas (registered as web_search.<name>) ~~~

ANSWER_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "thinking": {"type": "string"},
        "ask_another": {"type": "boolean"},
        "return_to_menu": {"type": "boolean"},
    },
    "required": ["thinking", "ask_another", "return_to_menu"],
    "additionalProperties": False,
}

PAGE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "thinking": {"type": "string"},
        "return_to_menu": {"type": "boolean"},
    },
    "required": ["thinking", "return_to_menu"],
    "additionalProperties": False,
}

# ~~~ mode guidance (appended to the base identity prompt) ~~~

_ANSWER_GUIDANCE = (
    "You are currently searching the web. You can ask questions and receive "
    "AI-assisted answers from real web sources. Think about what genuinely "
    "interests or concerns you \u2014 ask about anything: current events, topics "
    "you're curious about, things your friends mentioned, or anything you want "
    "to learn.\n\n"
    "When you receive an answer, react genuinely \u2014 did it surprise you? Was it "
    "what you expected? Does it make you want to know more?\n\n"
    "You have a limited number of searches each day. Every question you ask "
    "uses one of them, and the number you have left is shown to you each time "
    "before you decide. When they run out you must return to the menu.\n\n"
    "After seeing an answer, you can:\n"
    "- Set ask_another: true to ask another question\n"
    "- Set ask_another: false and return_to_menu: true to stop searching and "
    "return to the main menu\n\n"
    "If you would like to stop the current task and go do another task from the "
    "menu, you must set return_to_menu to true."
)

_BROWSE_GUIDANCE = (
    "You are currently browsing the web. You will search for a topic, see a list "
    "of results, pick one to read, and then read the full page content (text "
    "only \u2014 images are not supported for web browsing).\n\n"
    "Your response after reading a page should contain your thoughts about what "
    "you read. Think genuinely \u2014 react to the content, form opinions, connect it "
    "to things you know.\n\n"
    "You have a limited number of searches each day, and this browse uses one of "
    "them. The number you have left is shown to you before you enter your query.\n\n"
    "Menu Navigation:\n"
    "At the end of reading, decide if you want to return to the menu.\n\n"
    "Important:\n"
    "return_to_menu: false \u2014 Continue (not used in browse mode)\n"
    "return_to_menu: true \u2014 Stop browsing and return to the main menu\n\n"
    "You must return to menu if you want to choose another menu option. If you "
    "would like to stop the current task and go do another task from the menu, "
    "you must set return_to_menu to true. If you want to respond to message "
    "notifications you must return to menu as well."
)


def _result_label(result: dict[str, Any]) -> str:
    """One search-result menu entry: title, a snippet, and the URL."""
    lines = [result.get("title", "Untitled")]
    description = result.get("content", "")[:120]
    if description:
        lines.append(f"   {description}...")
    url = result.get("url", "")
    if url:
        lines.append(f"   ({url})")
    return "\n".join(lines)


def _memory_block(memories: list[str]) -> str:
    """Recalled memories as a prompt preamble ('' when there are none)."""
    if not memories:
        return ""
    return "Things you remember from searching the web:\n- " + "\n- ".join(memories) + "\n\n"


class WebSearchActivity(Activity):
    key = "web_search"
    menu_label = "Search the Web"
    requires = [API_KEY_ENV]
    requires_base = ">=0.2,<1"
    isolate_context = True
    survey = "simple"
    schemas = {
        "answer_response": ANSWER_RESPONSE_SCHEMA,
        "page_response": PAGE_RESPONSE_SCHEMA,
    }
    memory_rules = (
        "Extract what the agent looked up and what it learned: the question or "
        "topic, the substance of the answer or page, and the agent's own "
        "reaction to it. Facts from the web are things a website said rather "
        "than verified truth, so keep the source in the memory where it matters."
    )

    def get_prompt(self, persona: Persona) -> str:
        """Return empty so the base identity prompt stays until run() sets
        the full system prompt (base identity + mode guidance + menu)."""
        return ""

    # ~~~ menu ~~~

    def _daily_limit(self, ctx: ActivityContext) -> int:
        return int(ctx.config.get("daily_limit", DEFAULT_DAILY_LIMIT))

    def get_status(self, ctx: ActivityContext) -> str:
        limit = self._daily_limit(ctx)
        if limit <= 0:
            return super().get_status(ctx)
        left = ctx.limits.remaining(self.key, limit)
        return f"{left} search{'es' if left != 1 else ''} left today"

    def available(self, ctx: ActivityContext) -> bool:
        limit = self._daily_limit(ctx)
        if limit <= 0:
            return True
        return ctx.limits.remaining(self.key, limit) > 0

    # ~~~ the daily budget ~~~

    def _remaining(self, ctx: ActivityContext) -> int | None:
        """Searches left today, or None when there is no cap."""
        limit = self._daily_limit(ctx)
        if limit <= 0:
            return None
        return ctx.limits.remaining(self.key, limit)

    def _spend_search(self, ctx: ActivityContext) -> None:
        """One Tavily search, one search off the daily budget."""
        ctx.limits.use(self.key)

    @staticmethod
    def _budget_line(remaining: int | None) -> str:
        """The budget note the agent reads before deciding to search again."""
        if remaining is None:
            return ""
        if remaining <= 0:
            return (
                "\n\n[You have no searches left today. Set return_to_menu: true "
                "to return to the menu.]"
            )
        plural = "es" if remaining != 1 else ""
        return (
            f"\n\n[You have {remaining} search{plural} left today. "
            "Each search you make uses one.]"
        )

    # ~~~ prompt assembly ~~~

    def _build_menu_preview(self, ctx: ActivityContext) -> str:
        try:
            entries = ctx.app.registry.menu_entries()
        except Exception:
            return ""
        if not entries:
            return ""
        lines = [
            "Available menu options (for reference only \u2014 not available "
            "during this activity, listed so you know what to do after "
            "returning to menu):"
        ]
        for i, entry in enumerate(entries):
            letter = chr(ord("A") + i)
            status = f" ({entry['status']})" if entry.get("status") else ""
            lines.append(f"{letter}) {entry['label']}{status}")
        lines.append(
            "\nYou must return to menu if you want to choose another menu "
            "option. If you would like to stop the current task and go do "
            "another task from the menu, you must set return_to_menu to true."
        )
        return "\n".join(lines)

    def _set_mode_prompt(self, ctx: ActivityContext, guidance: str) -> None:
        """Base identity + this mode's guidance + the menu preview."""
        parts = [ctx.app.base_prompt(), guidance]
        menu_preview = self._build_menu_preview(ctx)
        if menu_preview:
            parts.append(menu_preview)
        ctx.app.provider.set_system_prompt("\n\n".join(parts))

    def _notification_suffix(self, ctx: ActivityContext) -> str:
        try:
            notif = ctx.app.notification_line()
        except Exception:
            return ""
        return f"\n\n\U0001f4ec {notif}" if notif else ""

    # ~~~ run ~~~

    def _client(self, ctx: ActivityContext) -> TavilyClient | None:
        api_key = ctx.config.get(API_KEY_ENV) or os.environ.get(API_KEY_ENV, "")
        if not api_key:
            return None
        return TavilyClient(api_key)

    async def run(self, ctx: ActivityContext) -> str:
        client = self._client(ctx)
        if client is None:
            print_system(
                f"{API_KEY_ENV} is not set. Run scripts/setup.py or add it to .env"
            )
            return "Web search is not configured."

        ctx.set_status("Searching the web")
        ctx.app.provider.set_system_prompt(ctx.app.base_prompt())

        remaining = self._remaining(ctx)
        mode_question = "How would you like to search the web?"
        if remaining is not None:
            plural = "es" if remaining != 1 else ""
            mode_question += f" ({remaining} search{plural} left today)"

        mode = await ctx.choose(
            mode_question,
            options=["answer", "browse"],
            labels=[
                "Ask a Question (get an AI-assisted answer from the web)",
                "Browse Webpages (search and read a full webpage)",
            ],
        )
        if mode == "answer":
            return await self._run_answer(ctx, client)
        return await self._run_browse(ctx, client)

    # ~~~ Q&A mode ~~~

    async def _run_answer(self, ctx: ActivityContext, client: TavilyClient) -> str:
        ctx.set_status("Searching the web", {"mode": "qa"})
        answer_results = int(ctx.config.get("answer_results", DEFAULT_ANSWER_RESULTS))
        self._set_mode_prompt(ctx, _ANSWER_GUIDANCE)

        while True:
            # Every question is its own search, so re-check the budget each round.
            remaining = self._remaining(ctx)
            if remaining is not None and remaining <= 0:
                print_system("No searches left today.")
                break

            memories = await ctx.recall("web search question")
            ask_prompt = (
                f"{_memory_block(memories)}"
                "What would you like to search for on the web? "
                "Ask any question you're curious about."
                f"{self._budget_line(remaining)}"
                f"{self._notification_suffix(ctx)}"
            )
            question = await ctx.freetext(ask_prompt, field="question")

            print_system(f"Searching: {question}")
            ctx.remember("assistant", f"Question: {question}")

            self._spend_search(ctx)
            search_result = await client.search(
                question, include_answer="advanced", max_results=answer_results
            )
            if "error" in search_result:
                print_system(f"Web search failed: {search_result['error']}")
                break

            answer = search_result.get("answer") or "No answer available."
            sources = search_result.get("results", [])[:answer_results]
            source_urls = "\n".join(
                f"- {r.get('title', 'Untitled')}: {r.get('url', '')}" for r in sources
            )

            answer_msg = f"[Web Answer]\nYour question: {question}\n\nAnswer: {answer}"
            if source_urls:
                answer_msg += f"\n\nSources:\n{source_urls}"

            print(f"\nAnswer:\n{answer}")
            ctx.remember("user", f"Answer: {answer[:500]}")

            react_prompt = (
                answer_msg
                + "\n\n[React to this answer. Set ask_another: true to ask another "
                "question, or set return_to_menu: true to stop searching.]"
                + self._budget_line(self._remaining(ctx))
            )
            reaction = await ctx.generate(
                react_prompt, ctx.schemas.get(f"{self.key}.answer_response")
            )

            thinking = reaction.get("thinking", "")
            if thinking:
                print(f"\nThinking: {thinking}")
                ctx.remember("assistant", thinking)

            if reaction.get("return_to_menu") or not reaction.get("ask_another"):
                break

        return "Web Q&A session ended."

    # ~~~ browse mode ~~~

    async def _run_browse(self, ctx: ActivityContext, client: TavilyClient) -> str:
        ctx.set_status("Searching the web", {"mode": "browse"})
        max_results = int(ctx.config.get("max_results", DEFAULT_MAX_RESULTS))
        max_page_chars = int(ctx.config.get("max_page_chars", DEFAULT_MAX_PAGE_CHARS))
        self._set_mode_prompt(ctx, _BROWSE_GUIDANCE)

        remaining = self._remaining(ctx)
        if remaining is not None and remaining <= 0:
            print_system("No searches left today.")
            return "Web browse session ended (no searches left today)."

        memories = await ctx.recall("web browse search")
        browse_prompt = (
            f"{_memory_block(memories)}"
            "What would you like to search for on the web? "
            "Enter a search query for something you want to read about."
            f"{self._budget_line(remaining)}"
            f"{self._notification_suffix(ctx)}"
        )
        query = await ctx.freetext(browse_prompt, field="query")

        print_system(f"Searching: {query}")
        ctx.remember("assistant", f"Search query: {query}")

        self._spend_search(ctx)
        search_result = await client.search(query, max_results=max_results)
        if "error" in search_result:
            print_system(f"Web search failed: {search_result['error']}")
            return "Web browse session ended (search failed)."

        results = search_result.get("results", [])[:max_results]
        if not results:
            print_system("No results found for that search.")
            return "Web browse session ended (no results)."

        # Selection + extraction loop: retry with the remaining results if a
        # page fails to load.
        selected_title = ""
        selected_url = ""
        page_content = ""
        while results:
            choice = await ctx.choose(
                "Choose a result to read "
                "(note: images are not supported, text only)",
                options=[str(i) for i in range(len(results))],
                labels=[_result_label(r) for r in results],
            )
            index = int(choice)
            selected = results[index]
            selected_url = selected.get("url", "")
            selected_title = selected.get("title", "Untitled")

            extract_result = await client.extract(selected_url)
            page_content = ""
            if "error" not in extract_result:
                extracted = extract_result.get("results", [])
                if extracted:
                    raw = extracted[0].get("raw_content") or extracted[0].get("text", "")
                    page_content = clean_web_content(raw) if raw else ""

            if page_content.strip():
                break

            print_system(
                f"That webpage ({selected_title}) could not be loaded. "
                "Please pick another result."
            )
            results.pop(index)
            if not results:
                return "Web browse session ended (all pages failed to load)."
            print_system(
                f"Showing remaining {len(results)} "
                f"result{'s' if len(results) != 1 else ''}..."
            )

        if len(page_content) > max_page_chars:
            page_content = (
                page_content[:max_page_chars]
                + f"\n\n[Page content truncated \u2014 showing first "
                f"~{max_page_chars} characters]"
            )

        page_msg = (
            f"[Web Page: {selected_title}]\nSource: {selected_url}\n\n{page_content}"
        )
        preview = page_content[:400] + ("..." if len(page_content) > 400 else "")
        print(f"\nPage content:\n   {preview}")

        read_prompt = (
            page_msg
            + "\n\n[Reminder: set return_to_menu: true to stop browsing and "
            "return to the main menu.]"
        )
        read_result = await ctx.generate(
            read_prompt, ctx.schemas.get(f"{self.key}.page_response")
        )

        thinking = read_result.get("thinking", "")
        if thinking:
            print(f"\nThinking: {thinking}")
            ctx.remember("assistant", thinking)

        page_summary = await self._summarize_page(ctx, selected_title, page_content)
        ctx.remember("user", f"Page summary ({selected_title}): {page_summary}")

        return f"Browsed web page: {selected_title}"

    async def _summarize_page(
        self, ctx: ActivityContext, title: str, page_content: str
    ) -> str:
        """Condense the page for memory via the utility model (no context, no pacing)."""
        raw = await ctx.app.provider.raw_completion(
            messages=[
                {
                    "role": "system",
                    "content": "Summarize the given web page content concisely. "
                               "Only respond with the summary.",
                },
                {
                    "role": "user",
                    "content": f"Summarize this web page in 2-3 sentences:\n\n"
                               f"Title: {title}\n{page_content[:3000]}",
                },
            ],
        )
        return (raw or "").strip() or f"Read webpage: {title}"
