"""Eli Felse Web Search - drop-in module entry point.

When installed at data/modules/web_search/, the base framework auto-discovers
this file and reads the ACTIVITIES list to register the activity.
"""

from .src.web_search.activity import WebSearchActivity

ACTIVITIES = [WebSearchActivity]
