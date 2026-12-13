#!/usr/bin/env python3
import os
import time
import json
import math
import html
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

import requests

# ---------------- Einstellungen ----------------
TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

STAKE = 50.0            # Einsatz (Margin) in $
MAX_LOSS_USD = 3.0      # max. Verlust pro Trade in $ (6 % vom Einsatz)
MAX_LEVERAGE = 5        # Hebel-Obergrenze
ATR_MULT = 2.0          # SL-Abstand = 2 x ATR(14)
RR = 2.0                # Chance-Risiko: TP = 2 x SL-Abstand
COOLDOWN_CANDLES = 3    # gleiche Richtung frühestens nach 3 Kerzen (3h) erneut
NEWS_HOURS = 6          # Nachrichten der letzten X Stunden
NEWS_CONFLICT = "reduce"  # "reduce" = Hebel halbieren + Warnung, "skip" = Signal unterdrücken
STATE_FILE = "bot_state.json"

POS_WORDS = ["etf approval", "etf inflow", "inflows", "rate cut", "dovish", "adoption",
             "record high", "all-time high", "rally", "surge", "soars", "bullish",
             "approved", "buys bitcoin", "reserve", "easing"]
NEG_WORDS = ["hack", "exploit", "ban", "crackdown", "lawsuit", "sues", "rate hike",
             "hawkish", "outflows", "plunge", "crash", "selloff", "sell-off",
             "bearish", "liquidations", "fraud", "bankruptcy", "tariff", "rejected"]

FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://news.google.com/rss/search?q=bitcoin+OR+fed+rate+OR+SEC+crypto+when:6h&hl=en-US&gl=US&ceid=US:en",
]


# ---------------- Daten ----------------
def get_candles():
    """Letzte 1h-Kerzen, ohne die noch laufende Kerze."""
    try:
        r = requests.get("https://api.binance.com/api/v3/klines",
                         params={"symbol": "BTCUSDT", "interval": "1h", "limit": 500}, timeout=15)
        r.raise_for_status()
        rows = [[x[0] // 1000, x[1], x[2], x[3], x[4]] for x in r.json()]
    except Exception:
        # Fallback Kraken (falls Binance geblockt ist)
        r = requests.get("https://api.kraken.com/0/public/OHLC",
                         params={"pair": "XBTUSD", "interval": 60}, timeout=15)
        r.raise_for_status()
        data = r.json()["result"]
        key = [k for k in data if k != "last"][0]
        rows = [[x[0], x[1], x[2], x[3], x[4]] for x in data[key]]
    rows = rows[:-1]  # laufende Kerze entfernen
    return {
        "ts": [int(x[0]) for x in rows],
        "open": [float(x[1]) for x in rows],
        "high": [float(x[2]) for x in rows],
        "low": [float(x[3]) for x in rows],
        "close": [float(x[4]) for x in rows],
    }


# ---------------- Indikatoren ----------------
def ema(values, span):
    a = 2 / (span + 1)
    out = [values[0]]
    for x in values[1:]:
        out.append(a * x + (1 - a) * out[-1])
    return out


def wilder(values, n):
    a = 1 / n
    out = [values[0]]
    for x in values[1:]:
        out.append(a * x + (1 - a) * out[-1])
    return out


def add_indicators(c):
    close, high, low = c["close"], c["high"], c["low"]
    n = len(close)
    ind = dict(c)
    ind["ema20"] = ema(close, 20)
    ind["ema50"] = ema(close, 50)
    ind["ema200"] = ema(close, 200)

    e12, e26 = ema(close, 12), ema(close, 26)
    ind["macd"] = [a - b for a, b in zip(e12, e26)]
    ind["macd_sig"] = ema(ind["macd"], 9)

    gain = [0.0] + [max(close[i] - close[i - 1], 0) for i in range(1, n)]
    loss = [0.0] + [max(close[i - 1] - close[i], 0) for i in range(1, n)]
    ag, al = wilder(gain, 14), wilder(loss, 14)
    ind["rsi"] = [100.0 if al[i] == 0 else 100 - 100 / (1 + ag[i] / al[i]) for i in range(n)]

    tr = [high[0] - low[0]] + [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        for i in range(1, n)
    ]
    ind["atr"] = wilder(tr, 14)

    ind["don_up"] = [None] * n
    ind["don_lo"] = [None] * n
    for i in range(20, n):
        ind["don_up"][i] = max(high[i - 20:i])
        ind["don_lo"][i] = min(low[i - 20:i])
    return ind


def detect_signals(ind, i):
    """Signale für Kerze i (Liste von (Name, 'LONG'/'SHORT'))."""
    g = lambda k, j: ind[k][j]
    sigs = []

    ema_up = g("ema20", i - 1) <= g("ema50", i - 1) and g("ema20", i) > g("ema50", i)
    ema_dn = g("ema20", i - 1) >= g("ema50", i - 1) and g("ema20", i) < g("ema50", i)
    if ema_up: sigs.append(("EMA20/50-Kreuzung ↑", "LONG"))
    if ema_dn: sigs.append(("EMA20/50-Kreuzung ↓", "SHORT"))

    macd_up = g("macd", i - 1) <= g("macd_sig", i - 1) and g("macd", i) > g("macd_sig", i)
    macd_dn = g("macd", i - 1) >= g("macd_sig", i - 1) and g("macd", i) < g("macd_sig", i)
    if macd_up: sigs.append(("MACD-Kreuzung ↑", "LONG"))
    if macd_dn: sigs.append(("MACD-Kreuzung ↓", "SHORT"))

    # RSI-Pullback im Trend
    close, rsi = g("close", i), g("rsi", i)
    last5 = ind["rsi"][i - 5:i]
    up_trend = close > g("ema200", i) and g("ema50", i) > g("ema200", i)
    dn_trend = close < g("ema200", i) and g("ema50", i) < g("ema200", i)
    if up_trend and min(last5) < 40 and g("rsi", i - 1) <= 40 < rsi:
        sigs.append(("RSI-Pullback im Aufwärtstrend", "LONG"))
    if dn_trend and max(last5) > 60 and g("rsi", i - 1) >= 60 > rsi:
        sigs.append(("RSI-Pullback im Abwärtstrend", "SHORT"))

    # Donchian-Ausbruch (20)
    if g("don_up", i) is not None:
        if close > g("don_up", i): sigs.append(("Donchian-Ausbruch (20) ↑", "LONG"))
        if close < g("don_lo", i): sigs.append(("Donchian-Ausbruch (20) ↓", "SHORT"))

    # MACD + RSI-Bestätigung
    if macd_up and 50 < rsi < 70: sigs.append(("MACD ↑ + RSI-Bestätigung", "LONG"))
    if macd_dn and 30 < rsi < 50: sigs.append(("MACD ↓ + RSI-Bestätigung", "SHORT"))
    return sigs


# ---------------- Nachrichten ----------------
def get_news():
    """Einfacher Stimmungs-Score aus Schlagzeilen + Fear & Greed."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=NEWS_HOURS)
    heads, seen = [], set()
    for url in FEEDS:
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                pub = it.findtext("pubDate")
                try:
                    dt = parsedate_to_datetime(pub)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                except Exception:
                    continue
                if dt >= cutoff and title and title.lower() not in seen:
                    seen.add(title.lower())
                    heads.append(title)
        except Exception as e:
            print("Feed-Fehler:", url, e)

    score, hits = 0, []
    for h in heads:
        low = h.lower()
        s = sum(w in low for w in POS_WORDS) - sum(w in low for w in NEG_WORDS)
        if s != 0:
            score += s
            hits.append((abs(s), h))
    hits.sort(reverse=True)

    fng = None
    try:
        j = requests.get("https://api.alternative.me/fng/", timeout=10).json()
        fng = (int(j["data"][0]["value"]), j["data"][0]["value_classification"])
    except Exception:
        pass

    bias = "bullisch" if score >= 2 else "bärisch" if score <= -2 else "neutral"
    return {"score": score, "bias": bias, "headlines": [h for _, h in hits[:3]], "fng": fng}


# ---------------- Trade-Plan ----------------
def build_plan(entry, atr, direction, halve_leverage):
    sl_dist = atr * ATR_MULT
    sl_pct = sl_dist / entry
    if direction == "LONG":
        sl, tp = entry - sl_dist, entry + sl_dist * RR
    else:
        sl, tp = entry + sl_dist, entry - sl_dist * RR

    lev = MAX_LOSS_USD / (STAKE * sl_pct)             # Hebel passend zum Max-Verlust
    lev = min(lev, MAX_LEVERAGE, 1 / (2.5 * sl_pct))  # Liquidation weit hinter SL
    if halve_leverage:
        lev /= 2
    lev = max(1, math.floor(lev))

    size = STAKE * lev
    return {
        "entry": entry, "sl": sl, "tp": tp, "lev": lev, "size": size,
        "loss": size * sl_pct, "gain": size * sl_pct * RR, "sl_pct": sl_pct * 100,
    }


# ---------------- Telegram ----------------
def send(text):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML",
                            "disable_web_page_preview": True}, timeout=15)
    if not r.ok:
        print("Telegram-Fehler:", r.text)


def format_message(rsi, direction, sigs, plan, news, warn):
    emoji = "🟢" if direction == "LONG" else "🔴"
    f = lambda x: f"{x:,.0f}".replace(",", ".")
    lines = [
        f"{emoji} <b>BTC {direction}</b> (1h)",
        "",
        "<b>Signale:</b>",
        *[f"• {html.escape(n)}" for n, _ in sigs],
        "",
        f"<b>Einstieg:</b> ${f(plan['entry'])}",
        f"<b>Stop-Loss:</b> ${f(plan['sl'])} ({plan['sl_pct']:.2f} %)",
        f"<b>Take-Profit:</b> ${f(plan['tp'])} (CRV 1:{RR:g})",
        f"<b>Hebel:</b> {plan['lev']}x  (Position ${f(plan['size'])})",
        f"Bei ${STAKE:g} Einsatz: ca. -${plan['loss']:.2f} / +${plan['gain']:.2f}",
        "",
        f"RSI {rsi:.0f} | News: {news['bias']} ({news['score']:+d})"
        + (f" | Fear&Greed {news['fng'][0]} ({news['fng'][1]})" if news["fng"] else ""),
    ]
    for h in news["headlines"]:
        lines.append(f"📰 {html.escape(h[:110])}")
    if warn:
        lines += ["", "⚠️ <b>News widersprechen dem Signal – Hebel halbiert, Vorsicht!</b>"]
    lines += ["", "<i>Kein Finanzrat.</i>"]
    return "\n".join(lines)


# ---------------- Hauptschleife ----------------
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"last_ts": 0, "sig_ts": 0, "sig_dir": ""}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def check_once(state):
    ind = add_indicators(get_candles())
    i = len(ind["close"]) - 1
    ts = ind["ts"][i]
    if ts <= state["last_ts"]:
        return
    state["last_ts"] = ts
    save_state(state)

    sigs = detect_signals(ind, i)
    if not sigs:
        print(datetime.now(), "kein Signal")
        return
    dirs = {d for _, d in sigs}
    if len(dirs) > 1:
        print(datetime.now(), "widersprüchliche Signale – übersprungen")
        return
    direction = dirs.pop()

    if direction == state.get("sig_dir") and ts - state.get("sig_ts", 0) < COOLDOWN_CANDLES * 3600:
        print(datetime.now(), "Cooldown – gleiche Richtung übersprungen")
        return

    news = get_news()
    conflict = (direction == "LONG" and news["bias"] == "bärisch") or \
               (direction == "SHORT" and news["bias"] == "bullisch")
    if conflict and NEWS_CONFLICT == "skip":
        print(datetime.now(), "Signal wegen News unterdrückt")
        return

    plan = build_plan(ind["close"][i], ind["atr"][i], direction, halve_leverage=conflict)
    send(format_message(ind["rsi"][i], direction, sigs, plan, news, conflict))
    state["sig_ts"], state["sig_dir"] = ts, direction
    save_state(state)
    print(datetime.now(), "Signal gesendet:", direction)


def main():
    if not TOKEN or not CHAT_ID:
        raise SystemExit("TELEGRAM_TOKEN und TELEGRAM_CHAT_ID setzen!")
    state = load_state()
    send("✅ BTC-Signal-Bot gestartet (1h-Chart).")
    while True:
        try:
            check_once(state)
        except Exception as e:
            print("Fehler:", e)
        time.sleep(60)


if __name__ == "__main__":
    main()
