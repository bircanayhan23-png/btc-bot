import os
import time
from datetime import datetime, timezone

import requests

import btc_signal_bot as bot

FEE_SIDE = 0.0005   # 0,05 % pro Seite
MAX_HOLD = 48       # max. Haltedauer in Kerzen (48h)
DAYS = int(os.environ.get("DAYS", "730"))


def to_candles(rows):
    rows = sorted({int(r[0]): r for r in rows}.values(), key=lambda r: int(r[0]))
    return {
        "ts": [int(r[0]) for r in rows],
        "open": [float(r[1]) for r in rows],
        "high": [float(r[2]) for r in rows],
        "low": [float(r[3]) for r in rows],
        "close": [float(r[4]) for r in rows],
    }


def from_binance(base, days):
    end = int(time.time() * 1000)
    t = end - days * 86400 * 1000
    rows = []
    while t < end:
        r = requests.get(base + "/api/v3/klines",
                         params={"symbol": "BTCUSDT", "interval": "1h",
                                 "startTime": t, "limit": 1000}, timeout=20)
        r.raise_for_status()
        d = r.json()
        if not d:
            break
        rows += [[x[0] // 1000, x[1], x[2], x[3], x[4]] for x in d]
        t = d[-1][0] + 3600 * 1000
        time.sleep(0.2)
    return rows


def from_bitstamp(days):
    end = int(time.time())
    t = end - days * 86400
    rows = []
    while t < end:
        r = requests.get("https://www.bitstamp.net/api/v2/ohlc/btcusd/",
                         params={"step": 3600, "limit": 1000, "start": t}, timeout=20)
        r.raise_for_status()
        d = r.json()["data"]["ohlc"]
        if not d:
            break
        rows += [[int(x["timestamp"]), x["open"], x["high"], x["low"], x["close"]] for x in d]
        nt = int(d[-1]["timestamp"]) + 3600
        if nt <= t:
            break
        t = nt
        time.sleep(0.2)
    return rows


def fetch_history(days):
    sources = [
        ("Binance", lambda: from_binance("https://api.binance.com", days)),
        ("Binance.US", lambda: from_binance("https://api.binance.us", days)),
        ("Bitstamp", lambda: from_bitstamp(days)),
    ]
    for name, fn in sources:
        try:
            rows = fn()
            if len(rows) > 1000:
                print("Datenquelle:", name)
                return to_candles(rows[:-1]), name
        except Exception as e:
            print(name, "fehlgeschlagen:", e)
    raise SystemExit("Keine Datenquelle erreichbar")


def run(c):
    ind = bot.add_indicators(c)
    n = len(ind["close"])
    trades = []
    i = 250
    while i < n - 1:
        sigs = bot.detect_signals(ind, i)
        dirs = {d for _, d in sigs}
        if not sigs or len(dirs) > 1:
            i += 1
            continue
        direction = dirs.pop()
        plan = bot.build_plan(ind["close"][i], ind["atr"][i], direction, False)
        size = plan["size"]
        fees = size * FEE_SIDE * 2

        end = min(i + MAX_HOLD, n - 1)
        result, exit_i, pnl = "TIMEOUT", end, None
        for j in range(i + 1, end + 1):
            hi, lo = ind["high"][j], ind["low"][j]
            if direction == "LONG":
                hit_sl, hit_tp = lo <= plan["sl"], hi >= plan["tp"]
            else:
                hit_sl, hit_tp = hi >= plan["sl"], lo <= plan["tp"]
            if hit_sl:
                result, exit_i, pnl = "SL", j, -plan["loss"] - fees
                break
            if hit_tp:
                result, exit_i, pnl = "TP", j, plan["gain"] - fees
                break
        if pnl is None:
            move = (ind["close"][exit_i] - plan["entry"]) / plan["entry"]
            move = move if direction == "LONG" else -move
            pnl = size * move - fees

        trades.append({"ts": ind["ts"][i], "dir": direction, "signals": [s for s, _ in sigs],
                       "result": result, "pnl": pnl})
        i = exit_i + 1
    return trades


def stats(t):
    if not t:
        return "keine Trades"
    wins = [x["pnl"] for x in t if x["pnl"] > 0]
    losses = [x["pnl"] for x in t if x["pnl"] <= 0]
    total = sum(x["pnl"] for x in t)
    pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else 99.0
    eq = peak = dd = 0.0
    for x in t:
        eq += x["pnl"]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    return (f"{len(t)} Trades | Treffer {len(wins) / len(t) * 100:.0f} % | "
            f"PnL {total:+.1f}$ | PF {pf:.2f} | MaxDD {dd:.1f}$")


def day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def main():
    c, src = fetch_history(DAYS)
    t = run(c)
    lines = [f"📊 Backtest BTC 1h ({src})",
             f"{day(c['ts'][0])} bis {day(c['ts'][-1])}, 50$ Einsatz pro Trade",
             "", "GESAMT:", stats(t)]
    if t:
        lines += ["", "LONG:", stats([x for x in t if x["dir"] == "LONG"]),
                  "", "SHORT:", stats([x for x in t if x["dir"] == "SHORT"]),
                  "", "Pro Signal:"]
        for n in sorted({s for x in t for s in x["signals"]}):
            lines += [n, stats([x for x in t if n in x["signals"]])]
        res = {}
        for x in t:
            res[x["result"]] = res.get(x["result"], 0) + 1
        lines += ["", f"Ausgänge: {res}"]
    lines += ["", "PF = Profit Factor (über 1.3 gut), MaxDD = größter Rückgang."]
    text = "\n".join(lines)
    print(text)
    if bot.TOKEN and bot.CHAT_ID:
        bot.send("<pre>" + text + "</pre>")


if __name__ == "__main__":
    main()
