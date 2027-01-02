"""News headlines from Google News RSS (free, no key)."""
import datetime
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from .. import config
from ..claims import live

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) JarvisBot/2.0"}
GN = "https://news.google.com/rss"
TR_LOC = "&hl=tr&gl=TR&ceid=TR:tr"
US_LOC = "&hl=en-US&gl=US&ceid=US:en"


def _fetch(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _search_url(query, loc):
    return GN + "/search?q=" + urllib.parse.quote(query) + loc


TOPICS = {
    "turkey": GN + "/headlines/section/topic/NATION?hl=tr&gl=TR&ceid=TR:tr",
    "turkey_markets": _search_url("Borsa Istanbul OR BIST 100 OR borsa when:1d", TR_LOC),
    "us": GN + "/headlines/section/topic/NATION?hl=en-US&gl=US&ceid=US:en",
    "us_markets": _search_url("Wall Street OR stock market OR S&P 500 when:1d", US_LOC),
    "world": GN + "/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en",
    "crypto": _search_url("bitcoin OR ethereum OR crypto when:1d", US_LOC),
}


def _read_feed(url, limit):
    root = ET.fromstring(_fetch(url))
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        age = ""
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate") or "")
            hrs = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600
            age = (str(int(hrs)) + "h ago") if hrs >= 1 else "under 1h ago"
        except Exception:
            pass
        items.append((title, source, age, link))
        if len(items) >= limit:
            break
    return items


def _format_news(label, items, turkish, with_links):
    lines = []
    for i, (t, s, a, l) in enumerate(items):
        meta = ", ".join(x for x in (s, a) if x)
        line = str(i + 1) + ". " + t + (" (" + meta + ")" if meta else "")
        if with_links:
            line += " " + l
        lines.append(line)
    note = " Write this answer in Turkish." if turkish else ""
    return "Headlines for " + label + "." + note + "\n" + "\n".join(lines)


def get_news(topic: str = "world", max_items: int = 6, with_links: bool = False) -> str:
    """Get the latest news headlines. topic: one of turkey, turkey_markets (Borsa Istanbul news), us,
    us_markets, world, crypto. max_items: number of headlines, 1 to 10. with_links: include links only if the
    user asks for them."""
    key = topic.strip().lower().replace(" ", "_")
    if key not in TOPICS:
        return "Unknown topic. Use one of: " + ", ".join(TOPICS)
    n = max(1, min(int(max_items), 10))
    try:
        items = _read_feed(TOPICS[key], n)
    except Exception as e:
        return "NEWS FAILED: " + str(e)[:150]
    if not items:
        return "No headlines found."
    return "Today is %s.\n" % config.today_text() + _format_news(key, items, key.startswith("turkey"), with_links)


def search_news(query: str, country: str = "US", max_items: int = 6, with_links: bool = False) -> str:
    """Search recent news about any subject. query: what to search for. country: US for English results or TR
    for Turkish results. max_items: 1 to 10. with_links: include links only if the user asks."""
    tr = country.strip().upper() == "TR"
    url = _search_url(query + " when:2d", TR_LOC if tr else US_LOC)
    n = max(1, min(int(max_items), 10))
    try:
        items = _read_feed(url, n)
    except Exception as e:
        return "NEWS FAILED: " + str(e)[:150]
    if not items:
        return "No recent news found for that search."
    return _format_news(query, items, tr, with_links)


TOOLS = [get_news, search_news]
READS = {"get_news", "search_news"}
RULE = ("NEWS: use get_news or search_news for headlines. Present Turkish news (topics turkey, turkey_markets or "
        "country TR) in Turkish. For 'what is going on with a market' give the price and the latest headlines.")
LIVE = live(r"\b(?:news|headlines?|haber\w*|gündem)\b")
