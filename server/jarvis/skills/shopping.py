"""What he has to buy, and that he is told when he stands in a shop.

The list: he says it in passing ("sütüm bitmiş", "I need to buy bread") and crosses it off the same way ("aldım"). It stands in every prompt
and in the Today box. When he stays about three minutes in or next to a supermarket, he is written what is on it; when he has not looked at
that after two minutes and is still there, he is called (reminders.py and phone.py do both). When he has left, he is asked once whether he
got everything.

The shops come from OpenStreetMap: all supermarkets of the area he is in (a square of about 5 km) are fetched once and kept for a month. So
no map service is told where exactly he is or when he goes shopping, and it works at once when he stands there."""
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request

from .. import holidays, storage, words
from ..claims import did, sentences, state
from ..log import log
from . import reminders, where

LIST, SHOPS = "shopping.json", "shops.json"
MOST, LONGEST = 50, 60                          # things on the list, and letters of one
STANDS = 180                                    # seconds in one spot before he is "in" a shop
WAIT = 120                                      # seconds he has to look at the message before he is called
ONCE = 90 * 60                                  # so long he is not written about the list again
ASK_AFTER = 180                                 # seconds after he has left the shop
CELL, EDGE = .05, .006                          # degrees: the squares in which shops are fetched, and how far they overlap
MONTH = 30 * 86400
KINDS = "supermarket|convenience|general"
SERVERS = ("https://overpass.private.coffee/api/interpreter", "https://overpass-api.de/api/interpreter")


def _load():
    st = storage.load(LIST, {})
    for key, empty in (("items", []), ("told", None), ("tr", False)):
        st.setdefault(key, empty)
    return st


def _change(fn):
    with storage.lock(LIST):
        st = _load()
        out = fn(st)
        storage.save(LIST, st)
    return out


# ---------------------------------------------------------------- the list
def _low(text):
    return " ".join(re.findall(r"\w+", str(text).replace("İ", "i").lower().replace("ı", "i")))


def _split(things):
    out = [" ".join(re.sub(r"[*_`<>\[\]{}|]", " ", x).split())[:LONGEST] for x in re.split(r"[,;\n]+| (?:and|ve) ", str(things))]
    return [x for x in out if _low(x)][:20]


_FILL = re.compile(r"\d\w*|the|some|our|my|a|of|bir|biraz|litre|liters?|litres?|kilo|kg|paket|adet|[şs]i[şs]e|bottles?|packs?|dozen|"
                   r"d[üu]zine")
_END = re.compile(r"(?:l[ae]r)?(?:[yns]?[iuü])?(?:m|n|n[iu])?|e?s")            # süt-ü, yumurta-lar-ı, su-yu, egg-s
_SOFT = {"k": "ğ", "p": "b", "t": "d", "ç": "c"}                                # ekmek, ekmeğ-i


def _words(text):
    some = _low(text).split()
    return [w for w in some if not _FILL.fullmatch(w)] or some


def _alike(a, b):
    a, b = sorted((a, b), key=len)
    return a == b or any(b.startswith(x) and _END.fullmatch(b[len(x):]) for x in (a, a[:-1] + _SOFT.get(a[-1], a[-1])))


def _on_it(items, thing):
    """What he means of the list: first by its very words, then with another ending ("sütü aldım", "got the eggs")."""
    want = _words(thing)

    def inside(one, two, same):
        return all(any(same(x, y) for y in two) for x in one)
    for whole in (True, False):                                                 # "milk" is the milk, and only without one the whole milk
        for same in (str.__eq__, _alike):
            hits = [i for i in items for has in [_words(i["text"])] for a, b in [(inside(want, has, same), inside(has, want, same))]
                    if (a and b if whole else a or b)]
            if hits:
                return hits
    return []


def _names(st=None):
    return [i["text"] for i in (st or _load())["items"]]


def need_to_buy(things: str) -> str:
    """Put things from the supermarket on his shopping list: when he says that one is finished or missing or that he has to buy it, also in
    passing ("sütüm bitmiş", "I am out of coffee", "markete gidince ekmek hatırlat"). things: separated by commas, in his words, without
    "buy". You tell him about them when he stands in a supermarket."""
    new = _split(things)
    if not new:
        return "Error: name the things."

    new = list({_low(x): x for x in new}.values())

    def add(st):
        have = {_low(i["text"]) for i in st["items"]}
        for x in new:
            if _low(x) not in have and len(st["items"]) < MOST:
                have.add(_low(x))
                st["items"].append({"text": x, "t": time.time()})
        st["tr"] = words.turkish()
        return "On his shopping list now: %s.%s" % (", ".join(_names(st)), "" if where._load()["fix"] else (
            " (His phone does not tell where he is right now, so you cannot remind him at the shop.)"))
    said, what = _change(add), words.and_(x[:1].lower() + x[1:] for x in new)
    if not where._load()["fix"]:
        return words.done(said, ["Aklımda efendim: %s." % what], ["I'll keep it in mind, sir: %s." % what])
    return words.done(said, ["Markete girince hatırlatırım efendim: %s." % what, "Aklımda efendim: %s. Marketteyken söylerim." % what],
                      [words.up("%s. I'll remind you at the shop, sir." % what),
                              "I'll bring up the %s when you're at the shop, sir." % what])


def bought(things: str) -> str:
    """Cross things off his shopping list when he says he has them, bought them or no longer needs them. things: separated by commas, as
    they stand on the list, or "all" when he got everything."""
    gone = _split(things)

    def drop(st):
        if [_low(x) for x in gone] in (["all"], ["everything"], ["hepsi"], ["hepsini"]):
            off = st["items"]
        else:
            off = [i for x in gone for i in _on_it(st["items"], x)]
        st["items"] = [i for i in st["items"] if i not in off]
        if st["told"]:
            st["told"]["asked"] = True                       # he has said it himself
        left = ", ".join(_names(st)) or "nothing"
        return "Crossed off: %s. Still on the list: %s." % (", ".join(dict.fromkeys(i["text"] for i in off)), left) if off else \
            "Nothing like that is on his shopping list. On it: %s." % left
    said = _change(drop)
    left = _names()
    if not said.startswith("Crossed"):
        return said
    if not left:
        return words.done(said, ["Güzel, listede bir şey kalmadı efendim.", "Tamamdır efendim, hepsi alındı."],
                          ["Then that's everything, sir.", "Good, nothing left to buy, sir."])
    return words.done(said, ["Güzel. Geriye %s kaldı efendim." % words.and_(left)], ["Good. That leaves %s, sir." % words.and_(left)])


def shopping_list() -> str:
    """What is on his shopping list. Use for every question about what he has to buy or needs from the shop."""
    return "His shopping list: %s." % ", ".join(_names()) if _names() else "His shopping list is empty."


# ---------------------------------------------------------------- the shops of the area
def _cell(spot):
    return "%d %d" % (math.floor(spot["lat"] / CELL), math.floor(spot["lon"] / CELL))


def _rows(d):
    """[{"name", "kind", "box": [south, west, north, east], "hours", "street"}] from an answer of Overpass."""
    if "runtime error" in str(d.get("remark", "")):
        raise ValueError(str(d["remark"])[:120])
    out = []
    for e in d["elements"]:
        tags, b, c = e.get("tags") or {}, e.get("bounds"), e.get("center") or e
        if not re.fullmatch(KINDS, tags.get("shop", "")):
            continue
        try:
            box = [float(b[k]) for k in ("minlat", "minlon", "maxlat", "maxlon")] if b else [float(c["lat"]), float(c["lon"])] * 2
        except (KeyError, TypeError, ValueError):
            continue
        street = " ".join(x for x in (tags.get("addr:street"), tags.get("addr:housenumber")) if x)
        out.append({"name": (tags.get("name") or tags.get("brand") or tags.get("operator") or "")[:60], "kind": tags["shop"], "box": box,
                    "hours": tags.get("opening_hours", "")[:120], "street": street[:80]})
    return out


def _fetch(cell):
    """The shops of one square. He asks for the whole square, never for the spot he stands in."""
    s, w = (int(x) * CELL for x in cell.split())
    ask = '[out:json][timeout:25];nwr["shop"~"^(%s)$"](%.3f,%.3f,%.3f,%.3f);out bb;' % (
        KINDS, s - EDGE, w - EDGE, s + CELL + EDGE, w + CELL + EDGE)
    trouble = None
    for url in SERVERS:
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": ask}).encode(), headers={
                "User-Agent": "pocket-jarvis/2 (a personal assistant, one small question a month)", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return _rows(json.loads(r.read(8_000_000).decode("utf-8")))
        except Exception as e:
            trouble = e
            log("shopping", "no shops from", url.split("/")[2], repr(e)[:120])
    raise trouble


_next_try = {}


def _learn(spot, now):
    """Fetch the shops around him if they are not known yet or have got old."""
    cell, shops = _cell(spot), storage.load(SHOPS, {})
    if cell in shops and now - shops[cell]["t"] < (MONTH if shops[cell]["rows"] else 86400) or now < _next_try.get(cell, 0):
        return
    _next_try[cell] = now + 600
    rows = _fetch(cell)
    with storage.lock(SHOPS):
        shops = storage.load(SHOPS, {})
        shops[cell] = {"t": now, "rows": rows}
        storage.save(SHOPS, dict(sorted(shops.items(), key=lambda x: -x[1]["t"])[:12]))
    log("shopping", "%d shops in this part of the town" % len(rows))


def _far(shop, spot):
    """Metres to the shop: to its walls where they are on the map, 0 inside."""
    s, w, n, e = shop["box"]
    return where._metres(spot, {"lat": min(max(spot["lat"], s), n), "lon": min(max(spot["lon"], w), e)})


def _near(spot):
    """[(metres, shop)], the nearest first."""
    rows = (storage.load(SHOPS, {}).get(_cell(spot)) or {"rows": []})["rows"]
    return sorted(((_far(r, spot), r) for r in rows), key=lambda x: x[0])


def nearest_shops() -> str:
    """The supermarkets nearest to him right now with the distance, the street, the opening hours and a link to the map. Use when he asks
    where he can buy something or whether a shop near him is open."""
    st = where._load()
    if not st["on"] or not st["fix"]:
        return "His phone does not tell where he is, so you do not know which shop is near."
    try:
        _learn(st["fix"], time.time())
    except Exception as e:
        log("shopping", "the map does not answer:", repr(e)[:120])
    near = [x for x in _near(st["fix"]) if x[0] < 3000][:5]
    if not near:
        return "No supermarket is known near him right now (the map service did not answer, or there is none)."
    out = ["%s, %d m%s, %s" % (_called(r), max(10, round(m, -1)), ", " + r["street"] if r["street"] else "",
                               "open %s" % r["hours"] if r["hours"] else "opening hours unknown") for m, r in near]
    b, free = near[0][1]["box"], holidays.soon(time.time(), 1)
    if free:
        out.append("TODAY IS A PUBLIC HOLIDAY (%s): these hours may not hold, say so." % free[0][2])
    return ("Tell him the nearest one and whether it is open at this hour of this day (a public holiday may change it). From "
            "OpenStreetMap, nearest first:\n%s\nMap of the first, only "
            "for a written answer: https://www.google.com/maps/search/?api=1&query=%.5f,%.5f" % (
                "\n".join(out), (b[0] + b[2]) / 2, (b[1] + b[3]) / 2))


def _called(shop):
    return shop["name"] or {"supermarket": "a supermarket"}.get(shop["kind"], "a small shop")


def forget():
    """He does not want his phone to be followed any more: where he shopped goes as well. The list stays."""
    _change(lambda st: st.update(told=None))
    storage.save(SHOPS, {})


# ---------------------------------------------------------------- is he in one
def at_shop(st, now):
    """The shop he has been standing in or next to for three minutes, or None. What speaks against it: a position too rough to tell, one
    that no second one has confirmed, a vehicle, and his own home or school next door unless he has just walked."""
    stay, ph, at = st["stay"], st["phone"], st["at"]
    if not st["on"] or not stay or now - stay["since"] < STANDS or stay["acc"] > 60 or now - stay["to"] > 45 * 60:
        return None
    if stay["to"] - stay["since"] < 100 and now - stay["to"] < 300:
        return None
    move, t = ph.get("move", [None, 0])
    if move == "in a vehicle" and t > stay["since"] - 600:
        return None
    near = _near(stay)
    if not near or near[0][0] > 25 + min(stay["acc"], 50) / 2:
        return None
    for p in st["places"]:
        if at and at["name"] == p["name"]:
            home, walked = where._metres(p, stay), ph.get("walked", [None, 0])[1] > stay["since"] - 1500
            if home < 45 + stay["acc"] / 2 or not walked and home < where.NEAR + stay["acc"] / 2:
                return None                                             # (an app that does not tell about walking: only farther away)
    return near[0][1]


def look(notify, now=None):
    """Every 20 seconds: is he in a shop and needs something, or has he just left one?"""
    now, st = now or time.time(), where._load()
    if not st["on"] or not st["fix"]:
        return
    _after(st, notify, now)
    mine = _load()
    things, told = _names(mine), mine["told"]
    if not things or told and now - told["t"] < ONCE:
        return
    shop = at_shop(st, now)
    if not shop:
        return
    spot, name, what = {k: st["stay"][k] for k in ("lat", "lon")}, shop["name"], ", ".join(things)
    if mine["tr"]:
        whole = "🛒 Markettesiniz efendim%s. Alınacaklar: %s." % (" (%s)" % name if name else "", what)
        text = "markettesiniz, alınacaklar: %s" % what
    else:
        whole = "🛒 You are at %s, sir. You still need: %s." % (name or "the shop", what)
        text = "you are at %s and still need %s" % (name or "the shop", what)
    _change(lambda s: s.update(told={"t": now, "shop": _called(shop), "spot": spot, "things": things}))
    reminders.say_now(text, whole, WAIT, spot)
    log("shopping", "he is in a shop, and %d things are on his list" % len(things))


def _after(st, notify, now):
    """He has left the shop: did he get it? Asked once, and not when he only passed by."""
    mine = _load()
    told = mine["told"]
    if not told or told.get("asked") or now - told["t"] > 4 * 3600:
        return
    gone = where.away_from(told["spot"])
    if gone is not True:
        if "gone" in told:
            _change(lambda s: s["told"].pop("gone", None))
        return
    if "gone" not in told:
        _change(lambda s: s["told"].update({"gone": now} if now - told["t"] >= 60 else {"asked": True}))
        return
    if now - told["gone"] < ASK_AFTER:
        return
    ask = "Hepsini aldınız mı efendim: %s?" if mine["tr"] else "Did you get everything, sir: %s?"
    if notify(ask % ", ".join(told["things"])) is False:
        return                                              # WhatsApp did not take it: in 20 seconds again
    _change(lambda s: s["told"].update(asked=True, question=now))


def NOW():
    now, st, mine = time.time(), where._load(), _load()
    shop, told, out = at_shop(st, now), mine["told"], []
    if shop:
        out.append("He is standing in or next to %s (%s) since %s." % (_called(shop), shop["kind"], where._clock(st["stay"]["since"])))
    if mine["items"]:
        out.append("HIS SHOPPING LIST: %s." % ", ".join(_names(mine)))
        if told and now - told["t"] < 6 * 3600:
            out.append("You told him so by yourself at %s, when he was at %s." % (where._clock(told["t"]), told["shop"]))
            if told.get("question"):
                out.append("At %s you asked him whether he got everything; he has not answered yet. A yes means bought(\"all\")." % (
                    where._clock(told["question"])))
    return " ".join(out)


def rows():
    """For the Today box of his window."""
    what = ", ".join(_names())
    return [("To buy", what if len(what) <= 28 else what[:26].rstrip(", ") + " …")] if what else []


def _loop(ctx):
    time.sleep(15)
    while True:
        try:
            st = where._load()
            if st["on"] and st["fix"] and time.time() - st["fix"]["t"] < 3600:
                try:
                    _learn(st["fix"], time.time())
                except Exception:
                    pass                                    # said in the log, tried again in ten minutes
            look(ctx.notify)
        except Exception as e:
            log("shopping", "loop error:", repr(e)[:150])
        time.sleep(20)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="shopping").start()


TOOLS = [need_to_buy, bought, shopping_list, nearest_shops]
_LIST = re.compile(r"\b(?:shopping list|what (?:do|did) i (?:need|have) to (?:buy|get)|what should i (?:buy|get) (?:at|from) the|"
                   r"al[ıi][şs]veri[şs] liste\w*|ne(?:ler)? (?:al(?:acakt[ıi]m|mam|acam|cakt[ıi]m)|eksik)\w*)", re.I)
_SHOP = re.compile(r"\b(?:nearest|closest|nearby)\b[^.?!]{0,30}\b(?:super ?market|market|shop|store|grocer\w*)\b|"
                   r"\bmarket (?:near|nearby|around)\b|"
                   r"\b(?:super ?market|grocery (?:shop|store)|shop)s?\b[^.?!]{0,25}\b(?:near|nearby|around|open|close)\b|"
                   r"\b(?:en yak[ıi]n|yak[ıi]n(?:[ıi]m)?da\w*|a[çc][ıi]k)\b[^.?!]{0,25}\bmarket\w*|"
                   r"\bmarket\w*\b[^.?!]{0,20}\b(?:a[çc][ıi]k|kapal[ıi])\b", re.I)
AHEAD = [(lambda text: bool(_LIST.search(text)), shopping_list), (lambda text: bool(_SHOP.search(text)), nearest_shops)]
RULE = ("SHOPPING: food, drink and household things that he is out of or has to buy go on his shopping list with need_to_buy at once, "
        "also when he only mentions it; a task or a reminder only when he calls it that. What no supermarket sells does not belong there. "
        "When he has bought something, cross it off with bought. You tell him about the list by yourself when he stands in a supermarket.")


class _OnTheList:
    """"It is on your list" is no lie when it stands there: he may say what he sees in his own notes ("markete gidiyorum")."""
    words = re.compile(r"\b(?:listeye|listene|listenize|listede|listenizde)\b|\bon (?:the|your) (?:shopping )?list\b", re.I)

    def search(self, text):
        there = [_low(x) for x in _names(_load())]
        return any(self.words.search(s) and not any(x in _low(s) for x in there) for s in sentences(text))


CLAIMS = [(_OnTheList(),
           {"need_to_buy", "bought", "shopping_list", "add_task", "list_tasks", "complete_task"}),
          state(r"shopping list|al[ıi][şs]veri[şs] liste\w*", {"need_to_buy", "bought", "shopping_list"}),
          did(r"shopping list|al[ıi][şs]veri[şs] liste\w*", {"need_to_buy", "bought"})]
