"""Web search through Tavily (free plan: 1,000 searches a month), with DuckDuckGo as a weak backup.
Gemini's own Google Search grounding is not used: the free Gemini plan has no quota for it."""
import html
import json
import re
import time
import urllib.parse
import urllib.request

from .. import config
from ..claims import live
from ..log import log

KEY_FILE = config.secret_path("tavily.key")
_cache = {}


def _tavily(q):
    key = open(KEY_FILE, encoding="utf-8").read().strip()
    body = json.dumps({"query": q, "max_results": 5, "include_answer": True, "search_depth": "basic"}).encode()
    req = urllib.request.Request("https://api.tavily.com/search", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    d = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
    rows = ["- %s: %s" % ((r.get("title") or "").strip(), (r.get("content") or "").strip()[:400])
            for r in (d.get("results") or [])[:5]]
    if not rows and not d.get("answer"):
        raise RuntimeError("no results")
    return ("Summary: " + d["answer"].strip() + "\n" if d.get("answer") else "") + "\n".join(rows)


def _ddg(q):
    req = urllib.request.Request("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(q),
                                 headers={"User-Agent": "Mozilla/5.0 jarvis/2"})
    page = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "replace")
    clean = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
    titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', page, re.S)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S)
    rows = ["- %s: %s" % (clean(t), clean(snippets[i]) if i < len(snippets) else "") for i, t in enumerate(titles[:5])]
    if not rows:
        raise RuntimeError("no results")
    return "\n".join(rows)


def web_search(query: str) -> str:
    """Search the internet for current facts you cannot know for sure: news, sports results and fixtures, who
    holds a role now, product prices and releases, opening hours, events, rules, or anything he asks you to
    search or look up. Not for crypto prices, weather, BingX or his own data (they have their own tools).
    query: a short self-contained question in English, with place and time when relevant."""
    q = (query or "").strip()
    if not q:
        return "No query given."
    dated = ("Today is %s. These pages were written on other days: their 'today'/'tomorrow' are relative to "
             "when they were written.\n" % config.today_text())
    hit = _cache.get(q.lower())
    if hit and time.time() - hit[0] < 300:
        return dated + hit[1]
    t0 = time.time()
    for name, fn in (("tavily", _tavily), ("ddg", _ddg)):
        try:
            out = "Search results for: %s\n%s" % (q, fn(q))
            log("web", "%s %.1fs: %s" % (name, time.time() - t0, q[:80]))
            _cache[q.lower()] = (time.time(), out)
            return dated + out
        except Exception as e:
            log("web", name, "failed:", str(e)[:120])
    return "SEARCH FAILED: nothing could be fetched. Tell him you could not check this online; do not guess."


TOOLS = [web_search]
READS = {"web_search"}
RULE = ("WEB: for anything that depends on current facts (sports fixtures and results, who holds a role, product "
        "prices, events, rules) you MUST call web_search and answer with the concrete facts it returns.")
LIVE = live(r"\b(?:search (?:the web|online|for)|look (?:it )?up|google it|araştır|next match|fixture|who won|final score)\b")
