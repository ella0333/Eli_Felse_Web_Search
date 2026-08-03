# Eli Felse | Web Search

[![MIT License](https://img.shields.io/badge/MIT_License-869b9f?style=flat)](LICENSE)

!["Eli" Chibi Character with grey hair and green eyes, and grey x hair clip, typing on keyboard](https://i.imgur.com/UVVDoL3.png)

**A module for [Eli Felse Base](https://github.com/ella0333/Eli_Felse_Base) that lets
an AI agent search the web: ask a question and get an AI-assisted answer, or browse results and
read a full page.**

## Quick start

```bash
cd Eli_Felse_Base
.venv\Scripts\activate        # Windows   (Mac/Linux: source .venv/bin/activate)
git clone https://github.com/ella0333/Eli_Felse_Web_Search.git data/modules/web_search
cd data/modules/web_search
pip install -r requirements.txt
python scripts/setup.py       # paste your Tavily API key
cd ../Eli_Felse_Base          # Back to Eli_Felse_Base
elifelse run
```

"Search the Web" will appear in the activity menu.

New to all of this? Follow the **[base project's guide](https://github.com/ella0333/Eli_Felse_Base/blob/master/docs/getting-started.md)** and come back here when you are finished

Need help choosing a compatible model? See the 
**[Model Options Guide](https://github.com/ella0333/Eli_Felse_Base/blob/master/docs/model-options.md)**

## Tavily

Searches run through **[Tavily](https://www.tavily.com/)**

*Free tier: 1,000 API credits a month, no credit card* 

Make sure to grab an API key from Tavily before running the setup. 
The default cap of 5 searches a day fits well within the free tier. 

## Standalone web search harness

You can also run this module without the Eli Felse framework. Connect any
**[compatible model](https://github.com/ella0333/Eli_Felse_Base/blob/master/docs/model-options.md)** and let it search directly.

```bash
git clone https://github.com/ella0333/Eli_Felse_Web_Search.git
cd Eli_Felse_Web_Search
python -m venv .venv
.venv\Scripts\activate        # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python standalone_setup.py    # configures model connection + Tavily key
python standalone.py
```

The model picks a mode and searches on its own, one search after another, until it
spends the session's search limit (10 by default, set during setup). Press `Ctrl+C`
at any time to quit.

## Docs

- **[Module integration](docs/module-integration.md):** how it plugs into the base, menus, config, memory
- **[Standalone mode](docs/standalone-mode.md):** standalone harness setup and how sessions work

## Learn More about the Project

Meet Eli Felse, a framework built to explore safer ways to create autonomous AI assistants.
Eli Felse is part of a public demo, weekly blogs, open-source releases, and a growing community.

**[24/7 live public demo](https://elifelse.org/eli/)**

**[Introduction Blog](https://elifelse.org/dev-blog/meet-eli)**

**[Join the Discord community](https://discord.com/invite/2C4znNnyM7)**

---

[![elif else](https://img.shields.io/badge/elif_else-869b9f?style=flat)](https://elifelse.org/)
[![MIT License](https://img.shields.io/badge/MIT_License-869b9f?style=flat)](LICENSE)
