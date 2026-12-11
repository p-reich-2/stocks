#!/usr/bin/env python3
"""Update data.json from Yahoo Finance via yfinance (no API key).
Every run: prices, day change, pre/after-hours.  Daily (after 4:30pm ET): 30-day closes,
52-week range, P/E, forward P/E, PEG.  Hourly: latest news.
Outside weekday 4am-8pm ET only crypto (symbols ending in -USD) is refreshed."""
import json, os, sys, time, datetime as dt
from zoneinfo import ZoneInfo
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ET = ZoneInfo("America/New_York")
now = dt.datetime.now(dt.timezone.utc)
now_et = now.astimezone(ET)
NOW = int(now.timestamp())
FORCE = os.environ.get("FORCE") == "1"

def load(p, d):
    try:
        with open(os.path.join(ROOT, p)) as f: return json.load(f)
    except Exception: return d

cfg = load("tickers.json", {"portfolio": [], "watchlist": []})
old = load("data.json", {})
old_t = old.get("tickers", {})

market_hours = now_et.weekday() < 5 and 4 <= now_et.hour < 20
def last_daily_boundary():
    b = now_et.replace(hour=16, minute=30, second=0, microsecond=0)
    if now_et < b: b -= dt.timedelta(days=1)
    return int(b.timestamp())
DAILY_DUE = last_daily_boundary()

def num(x, nd=2):
    try:
        if x is None: return None
        x = float(x)
        if x != x: return None
        return round(x, nd)
    except Exception: return None

def news_item(t):
    try:
        items = t.news or []
    except Exception: return None
    best = None
    for it in items:
        c = it.get("content") or it
        title = c.get("title"); pub = c.get("pubDate") or c.get("displayTime")
        if not title or not pub: continue
        try: ts = int(dt.datetime.fromisoformat(pub.replace("Z", "+00:00")).timestamp())
        except Exception: continue
        url = ((c.get("clickThroughUrl") or {}).get("url") or (c.get("canonicalUrl") or {}).get("url"))
        if not url: continue
        src = (c.get("provider") or {}).get("displayName") or "Yahoo Finance"
        if best is None or ts > best["ts"]:
            best = {"title": title, "source": src, "ts": ts, "url": url}
    return best

def process(entry, listname):
    sym = entry["symbol"]
    prev = old_t.get(sym, {})
    rec = dict(prev)
    rec.update({"symbol": sym, "name": entry.get("name") or prev.get("name") or sym,
                "na_valuation": bool(entry.get("na_valuation")), "list": listname})
    crypto = sym.endswith("-USD")
    if not market_hours and not crypto and not FORCE and prev.get("price") is not None:
        return rec
    t = yf.Ticker(sym)
    info = {}
    try: info = t.info or {}
    except Exception as e: print(sym, "info error:", e, file=sys.stderr)

    price = num(info.get("regularMarketPrice") or info.get("currentPrice"))
    pc = num(info.get("regularMarketPreviousClose") or info.get("previousClose"))
    if price is None:
        try:
            fi = t.fast_info
            price = num(fi.get("lastPrice")); pc = pc or num(fi.get("previousClose"))
        except Exception as e: print(sym, "fast_info error:", e, file=sys.stderr)
    if price is not None:
        rec["price"] = price
        rec["prev_close"] = pc
        if pc:
            rec["chg"] = num(price - pc); rec["chg_pct"] = num((price - pc) / pc * 100)
        rec["price_at"] = NOW
        state = info.get("marketState") or ""
        rec["state"] = state
        ext = None
        pre, post = num(info.get("preMarketPrice")), num(info.get("postMarketPrice"))
        if not crypto:
            if state in ("PRE", "PREPRE") and pre: ext = ("Pre-market", pre)
            elif state in ("POST", "POSTPOST", "CLOSED") and post: ext = ("After-hours", post)
        if ext:
            rec["ext"] = {"label": ext[0], "price": ext[1],
                          "chg_pct": num((ext[1] - price) / price * 100) if price else None}
        else: rec.pop("ext", None)
    if info.get("longName") and not entry.get("name"): rec["name"] = info["longName"]

    # daily block
    if FORCE or prev.get("daily_at", 0) < DAILY_DUE or not prev.get("chart"):
        try:
            h = t.history(period="2mo", interval="1d", auto_adjust=False)
            cutoff = (now - dt.timedelta(days=30)).replace(tzinfo=None)
            h = h[h.index.tz_localize(None) >= cutoff]["Close"].dropna()
            if len(h) >= 5:
                rec["chart"] = {"d": [x.strftime("%Y-%m-%d") for x in h.index],
                                "c": [round(float(v), 2) for v in h.values]}
        except Exception as e: print(sym, "history error:", e, file=sys.stderr)
        rec["hi52"] = num(info.get("fiftyTwoWeekHigh")) or prev.get("hi52")
        rec["lo52"] = num(info.get("fiftyTwoWeekLow")) or prev.get("lo52")
        if entry.get("na_valuation"):
            rec["pe"] = rec["fpe"] = rec["peg"] = None
        else:
            rec["pe"] = num(info.get("trailingPE")); rec["fpe"] = num(info.get("forwardPE"))
            rec["peg"] = num(info.get("trailingPegRatio") if info.get("trailingPegRatio") is not None else info.get("pegRatio"))
        rec["daily_at"] = NOW
    # hourly news
    if FORCE or NOW - prev.get("news_at", 0) > 55 * 60 or not prev.get("news"):
        n = news_item(t)
        if n: rec["news"] = n
        rec["news_at"] = NOW
    return rec

out = {}
for lst in ("portfolio", "watchlist"):
    for e in cfg.get(lst, []):
        try: out[e["symbol"]] = process(e, lst)
        except Exception as ex:
            print(e["symbol"], "failed:", ex, file=sys.stderr)
            out[e["symbol"]] = old_t.get(e["symbol"], {"symbol": e["symbol"], "name": e.get("name", e["symbol"]), "list": lst})
        time.sleep(0.3)

data = {"generated_at": NOW,
        "portfolio": [e["symbol"] for e in cfg.get("portfolio", [])],
        "watchlist": [e["symbol"] for e in cfg.get("watchlist", [])],
        "tickers": out}
path = os.path.join(ROOT, "data.json")
new_s = json.dumps(data, separators=(",", ":"), sort_keys=False)
prev_cmp = dict(old); prev_cmp.pop("generated_at", None)
new_cmp = dict(data); new_cmp.pop("generated_at", None)
if prev_cmp != new_cmp or not old:
    with open(path, "w") as f: f.write(new_s)
    print("data.json updated")
else:
    print("no change")
