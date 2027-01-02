"""Market prices and price alerts.

Crypto comes from BingX perpetual futures (where he trades), in USD; stocks, indices, FX and gold from
Yahoo Finance; BTC dominance from CoinGecko. A background thread keeps a live board (BingX every second,
the rest every minute) that feeds the HUD and the price alerts, so tools answer instantly.
"""
import json
import re
import threading
import time
import urllib.parse
import urllib.request

from .. import config, storage, words
from ..claims import claim, did, live
from ..log import log

ALL_TICKERS = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
ONE_TICKER = ALL_TICKERS + "?symbol=%s-USDT"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=1d"
ALERTS = "price_alerts.json"

NAMES = {"sp500": "^GSPC", "s&p500": "^GSPC", "s&p 500": "^GSPC", "nasdaq": "^IXIC", "dow": "^DJI",
         "bist100": "XU100.IS", "bist 100": "XU100.IS", "usdtry": "USDTRY=X", "eurtry": "EURTRY=X",
         "eurusd": "EURUSD=X", "gold": "GC=F", "oil": "CL=F"}
HUD = [("BTC", "bingx", "BTC"), ("ETH", "bingx", "ETH"), ("BTC.D", "dominance", ""),
       ("USD/TRY", "yahoo", "USDTRY=X"), ("EUR/TRY", "yahoo", "EURTRY=X"), ("NASDAQ", "yahoo", "^IXIC"),
       ("S&P 500", "yahoo", "^GSPC"), ("SOL", "bingx", "SOL"), ("BNB", "bingx", "BNB"), ("XRP", "bingx", "XRP"),
       ("DOGE", "bingx", "DOGE"), ("ADA", "bingx", "ADA"), ("TRX", "bingx", "TRX"), ("AVAX", "bingx", "AVAX"),
       ("LINK", "bingx", "LINK"), ("TON", "bingx", "TON"), ("SUI", "bingx", "SUI"), ("DOT", "bingx", "DOT"),
       ("LTC", "bingx", "LTC"), ("BCH", "bingx", "BCH"), ("NEAR", "bingx", "NEAR"), ("APT", "bingx", "APT"),
       ("1000PEPE", "bingx", "1000PEPE"), ("BIST100", "yahoo", "XU100.IS"), ("GOLD", "yahoo", "GC=F")]

_board = {"crypto": {}, "crypto_t": 0.0, "slow": {}}     # crypto: {"BTC": (price, change%)}
_yahoo_cache = {}


# ---------------------------------------------------------------- sources
def _get(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 jarvis/2"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def _pct(v):
    try:
        return float(str(v).replace("%", ""))
    except (TypeError, ValueError):
        return 0.0


def _all_crypto():
    out = {}
    for t in _get(ALL_TICKERS).get("data") or []:
        s = str(t.get("symbol", ""))
        if s.endswith("-USDT"):
            try:
                out[s[:-5]] = (float(t["lastPrice"]), _pct(t.get("priceChangePercent")))
            except (KeyError, TypeError, ValueError):
                pass
    if not out:
        raise RuntimeError("BingX returned no tickers")
    return out


def _yahoo(ticker, max_age=60):
    hit = _yahoo_cache.get(ticker)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    d = _get(YAHOO % urllib.parse.quote(ticker))["chart"]["result"][0]
    price = float(d["meta"]["regularMarketPrice"])
    closes = [c for c in (d.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c]
    prev = closes[-2] if len(closes) >= 2 else d["meta"].get("chartPreviousClose")
    val = (price, (price / float(prev) - 1) * 100 if prev else 0.0, d["meta"].get("currency", ""))
    _yahoo_cache[ticker] = (time.time(), val)
    return val


def crypto(sym):
    """(price USD, 24h change %) from BingX, or raises."""
    s = re.sub(r"[^A-Z0-9]", "", (sym or "").upper())
    s = re.sub(r"(USDT|USD)$", "", s) or s
    if time.time() - _board["crypto_t"] < 5 and s in _board["crypto"]:
        return _board["crypto"][s]
    d = _get(ONE_TICKER % s)
    data = d.get("data")
    if str(d.get("code")) != "0" or not data:
        raise LookupError("BingX has no %s-USDT market" % s)
    data = data[0] if isinstance(data, list) else data
    return float(data["lastPrice"]), _pct(data.get("priceChangePercent"))


def quote(symbol):
    """{'symbol','price','change','currency','source'} for crypto, stocks, indices, FX, commodities."""
    raw = (symbol or "").strip()
    key = raw.lower()
    if key not in NAMES and re.fullmatch(r"[A-Za-z0-9]{2,10}", raw):
        try:
            p, c = crypto(raw)
            return {"symbol": raw.upper(), "price": p, "change": c, "currency": "USD", "source": "BingX"}
        except LookupError:
            pass
    ticker = NAMES.get(key, raw.upper())
    p, c, cur = _yahoo(ticker)
    return {"symbol": ticker, "price": p, "change": c, "currency": cur or "", "source": "Yahoo"}


def fmt_price(p):
    if p >= 1000:
        return "{:,.2f}".format(p)
    if p >= 1:
        return "%.2f" % p
    return ("%.8f" % p).rstrip("0")


def _fmt(q):
    return "%s: %s %s (%+.2f%% 24h, %s)" % (q["symbol"], fmt_price(q["price"]), q["currency"], q["change"], q["source"])


# ---------------------------------------------------------------- tools
def get_crypto_price(symbol: str) -> str:
    """Current price of a cryptocurrency in US dollars from BingX (where he trades), with the 24h change.
    symbol: BTC, ETH, SOL ..."""
    try:
        p, c = crypto(symbol)
        return "%s on BingX: $%s (%+.2f%% in 24h)" % (symbol.upper(), fmt_price(p), c)
    except Exception as e:
        return "PRICE FAILED for %s: %s" % (symbol, str(e)[:100])


def get_stock_price(symbol: str) -> str:
    """Current price and daily change of a stock, index, currency pair or commodity. symbol: a ticker such as
    AAPL, NVDA, THYAO.IS (Borsa Istanbul ends with .IS) or a name: sp500, nasdaq, dow, bist100, usdtry,
    eurtry, eurusd, gold, oil."""
    try:
        return _fmt(quote(symbol)) + " (stock data may be delayed)"
    except Exception as e:
        return "PRICE FAILED for %s: %s" % (symbol, str(e)[:100])


def market_overview() -> str:
    """Overview of the main markets: BTC, ETH, BTC dominance, S&P 500, Nasdaq, BIST 100, USD/TRY, EUR/TRY, gold."""
    rows = market_board()
    keep = {"BTC", "ETH", "BTC.D", "S&P 500", "NASDAQ", "BIST100", "USD/TRY", "EUR/TRY", "GOLD"}
    lines = ["%s: %s%s" % (r["symbol"], r["price"], "" if r["change_pct"] is None else " (%+.2f%%)" % r["change_pct"])
             for r in rows or [] if r["symbol"] in keep]
    return "\n".join(lines) if lines else "MARKET DATA FAILED: no source answered."


# ---------------------------------------------------------------- alerts
def set_price_alert(symbol: str, condition: str, value: float) -> str:
    """Create a price alert (he gets a WhatsApp message when it triggers). symbol: BTC, ETH, AAPL, bist100,
    usdtry ... condition: above, below, or moves_percent (moves up or down by value percent from now).
    value: the price or the percent."""
    cond = condition.strip().lower()
    if cond not in ("above", "below", "moves_percent"):
        return "Error: condition must be above, below or moves_percent"
    try:
        q = quote(symbol)
    except Exception as e:
        return "ALERT NOT SET: no price found for %s (%s)" % (symbol, str(e)[:80])
    with storage.lock(ALERTS):
        items = storage.load(ALERTS, [])
        nid = max([i["id"] for i in items] + [0]) + 1
        items.append({"id": nid, "symbol": symbol.strip(), "cond": cond, "value": float(value), "base": q["price"],
                      "done": False, "tr": words.turkish()})
        storage.save(ALERTS, items)
    return "Alert %d set: %s %s %s. Price now: %s" % (nid, q["symbol"], cond.replace("_", " "), value, _fmt(q))


def list_price_alerts() -> str:
    """List his active price alerts with their numbers."""
    items = [i for i in storage.load(ALERTS, []) if not i.get("done")]
    return "\n".join("%d: %s %s %s" % (i["id"], i["symbol"], i["cond"].replace("_", " "), i["value"])
                     for i in items) or "No active price alerts."


def remove_price_alert(alert_id: int) -> str:
    """Remove a price alert by its number (call list_price_alerts first if you do not know it)."""
    aid = int(alert_id)
    with storage.lock(ALERTS):
        items = storage.load(ALERTS, [])
        keep = [i for i in items if i["id"] != aid]
        storage.save(ALERTS, keep)
    return "Alert %d removed." % aid if len(keep) != len(items) else (
        "FAILED - no alert with that number. There are:\n" + list_price_alerts())


def _alert(it, q):
    """"BTC is above 90,000 now, sir: 90,012.40 USD (+1.20% in 24h)", in the language in which he asked for it."""
    tr, level = it.get("tr"), "%g" % it["value"] if it["cond"] == "moves_percent" else fmt_price(it["value"]).removesuffix(".00")
    say = {"above": ("%s, %s seviyesinin üstüne çıktı efendim", "%s is above %s now, sir"),
           "below": ("%s, %s seviyesinin altına indi efendim", "%s is below %s now, sir"),
           "moves_percent": ("%s yüzde %s oynadı efendim", "%s has moved %s percent, sir")}[it["cond"]][not tr]
    swap = str.maketrans(",.", ".,") if tr else {}                              # 90.012,40
    return config.URGENT + "%s: %s %s (%s%% %s)." % (say % (q["symbol"], level.translate(swap)), fmt_price(q["price"]).translate(swap),
            q["currency"],
                                                     ("%+.2f" % q["change"]).translate(swap), "24 saatte" if tr else "in 24h")


def _check_alerts(ctx):
    items = [i for i in storage.load(ALERTS, []) if not i.get("done")]
    hits = []
    for it in items:
        try:
            q = quote(it["symbol"])
        except Exception:
            continue
        p = q["price"]
        if ((it["cond"] == "above" and p >= it["value"]) or (it["cond"] == "below" and p <= it["value"]) or
                (it["cond"] == "moves_percent" and it["base"] and abs(p / it["base"] - 1) * 100 >= it["value"])):
            hits.append((it, q))
    # an alert is finished only once WhatsApp took the message; otherwise it is tried again
    ids = {it["id"] for it, q in hits
           if ctx.notify(_alert(it, q)) is not False}
    if not ids:
        return
    with storage.lock(ALERTS):
        cur = storage.load(ALERTS, [])
        for c in cur:
            if c["id"] in ids:
                c["done"] = True
        storage.save(ALERTS, cur)


# ---------------------------------------------------------------- live board + loops
def _refresh_slow():
    for label, src, key in HUD:
        try:
            if src == "yahoo":
                p, c, _ = _yahoo(key, max_age=50)
                _board["slow"][label] = (p, c)
            elif src == "dominance":
                d = _get("https://api.coingecko.com/api/v3/global")["data"]
                _board["slow"][label] = (float(d["market_cap_percentage"]["btc"]), None)
        except Exception as e:
            log("market", label, "unavailable:", str(e)[:80])


def market_board():
    out = []
    for label, src, key in HUD:
        v = _board["crypto"].get(key) if src == "bingx" else _board["slow"].get(label)
        if v:
            price = ("%.1f%%" % v[0]) if src == "dominance" else fmt_price(v[0])
            out.append({"symbol": label, "price": price, "change_pct": None if v[1] is None else round(v[1], 2)})
    return out or None


def _loop(ctx):
    slow_at = alerts_at = 0.0
    while True:
        try:
            _board["crypto"], _board["crypto_t"] = _all_crypto(), time.time()
        except Exception as e:
            log("market", "BingX tickers:", str(e)[:100])
        if time.time() - slow_at > 60:
            slow_at = time.time()
            _refresh_slow()
        if time.time() - alerts_at > 5:
            alerts_at = time.time()
            try:
                _check_alerts(ctx)
            except Exception as e:
                log("market", "alert check:", str(e)[:100])
        time.sleep(1)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="market").start()


TOOLS = [get_crypto_price, get_stock_price, market_overview, set_price_alert, list_price_alerts, remove_price_alert]
STATUS = {"market": market_board}
RULE = ("PRICES: for crypto use get_crypto_price (BingX, USD); for stocks, indices, FX and gold use get_stock_price; "
        "for a broad picture use market_overview. Mention once, briefly, that stock data may be delayed.")
CLAIMS = [claim(r"(?:price )?alerts?", {"set_price_alert", "remove_price_alert", "list_price_alerts"}),
          did(r"(?:price )?alerts?|alarm\w*", {"set_price_alert", "remove_price_alert", "set_reminder", "remind_at", "cancel_reminder"})]
READS = {"get_crypto_price", "get_stock_price", "market_overview", "list_price_alerts"}
ASSETS = r"(?:btc|eth|sol|xrp|doge|bitcoin|ethereum|crypto|coins?|stocks?|nasdaq|s&p|bist|gold|dollar|euro|lira)"
LIVE = live(r"\b(?:%s\b.{0,25}\bprices?|prices?\b.{0,25}\b%s|price of|trading at|fiyat\w*|exchange rate|döviz|(?:dolar|euro) kur\w*|"
            r"kur\b|my (?:price )?alerts?|%s\b.{0,12}\b(?:ka[çc]\b|ne kadar|ne durumda|now\b)|(?:how much is|where is|how(?:'s| is)) "
            r"(?:the )?%s)" % (
                (ASSETS,) * 4))
