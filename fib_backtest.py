import os
import btc_signal_bot as bot
import backtest as bt

DAYS = int(os.environ.get("DAYS", "1460"))
L = 5               # Swing-Fenster (Kerzen links/rechts)
MIN_LEG_ATR = 3.0   # Bewegung muss mind. 3 x ATR groß sein
MAX_HOLD = 60       # max. Haltedauer in Kerzen
MIN_TRADES = 30
STAKE, MAX_LOSS, MAX_LEV = 50.0, 3.0, 5

TFS = [("1h", 3600), ("4h", 14400), ("1D", 86400)]
VARIANTS = [
    ("A Golden Zone, TP Swing", {"trend": False, "tp": "swing"}),
    ("B wie A + Trendfilter", {"trend": True, "tp": "swing"}),
    ("C Trend, TP 1.272", {"trend": True, "tp": "ext"}),
]


def resample(c, sec):
    out = {k: [] for k in ("ts", "open", "high", "low", "close")}
    cur = None
    for k in range(len(c["ts"])):
        b = c["ts"][k] // sec
        if b != cur:
            cur = b
            out["ts"].append(b * sec)
            out["open"].append(c["open"][k])
            out["high"].append(c["high"][k])
            out["low"].append(c["low"][k])
            out["close"].append(c["close"][k])
        else:
            out["high"][-1] = max(out["high"][-1], c["high"][k])
            out["low"][-1] = min(out["low"][-1], c["low"][k])
            out["close"][-1] = c["close"][k]
    return {k: v[:-1] for k, v in out.items()}   # unfertige Kerze weg


def find_trades(ind, cfg, lo, hi):
    H, W, C, O = ind["high"], ind["low"], ind["close"], ind["open"]
    A, E = ind["atr"], ind["ema200"]
    n = len(C)
    lastH = lastL = None
    used = set()
    skip = -1
    pnls = []
    for i in range(2 * L, n - 1):
        k = i - L
        wh, wl = H[k - L:k + L + 1], W[k - L:k + L + 1]
        ph, pl = H[k] == max(wh), W[k] == min(wl)
        if ph and not pl:
            lastH = (k, H[k])
        elif pl and not ph:
            lastL = (k, W[k])
        if not (lastH and lastL):
            continue
        up = lastH[0] > lastL[0]          # letzte Bewegung war aufwärts
        hp, lp = lastH[1], lastL[1]
        R = hp - lp
        leg = (lastL[0], lastH[0])
        if leg in used or R <= 0:
            continue
        if up and ((H[i] > hp) or C[i] < lp):
            used.add(leg)
            continue
        if (not up) and ((W[i] < lp) or C[i] > hp):
            used.add(leg)
            continue
        if i <= skip or i < lo or i >= hi or R < MIN_LEG_ATR * A[i]:
            continue
        if up:
            lv = lambda r: hp - r * R
            if cfg["trend"] and not C[i] > E[i]:
                continue
            if not (W[i] <= lv(0.5) and lv(0.618) <= C[i] <= lv(0.382) and C[i] > O[i]):
                continue
            d, entry, sl = "LONG", C[i], lv(0.786) - 0.3 * A[i]
            tp = hp if cfg["tp"] == "swing" else hp + 0.272 * R
        else:
            lv = lambda r: lp + r * R
            if cfg["trend"] and not C[i] < E[i]:
                continue
            if not (H[i] >= lv(0.5) and lv(0.382) <= C[i] <= lv(0.618) and C[i] < O[i]):
                continue
            d, entry, sl = "SHORT", C[i], lv(0.786) + 0.3 * A[i]
            tp = lp if cfg["tp"] == "swing" else lp - 0.272 * R
        used.add(leg)
        risk, reward = abs(entry - sl), abs(tp - entry)
        if risk <= 0 or reward / risk < 1.2:
            continue
        if (d == "LONG" and not sl < entry < tp) or (d == "SHORT" and not tp < entry < sl):
            continue
        sl_pct, tp_pct = risk / entry, reward / entry
        lev = max(1, int(min(MAX_LOSS / (STAKE * sl_pct), MAX_LEV, 1 / (2.5 * sl_pct))))
        size = STAKE * lev
        fees = size * bt.FEE_SIDE * 2
        end = min(i + MAX_HOLD, n - 1)
        exit_i, pnl = end, None
        for j in range(i + 1, end + 1):
            if d == "LONG":
                hit_sl, hit_tp = W[j] <= sl, H[j] >= tp
            else:
                hit_sl, hit_tp = H[j] >= sl, W[j] <= tp
            if hit_sl:
                exit_i, pnl = j, -size * sl_pct - fees
                break
            if hit_tp:
                exit_i, pnl = j, size * tp_pct - fees
                break
        if pnl is None:
            move = (C[exit_i] - entry) / entry
            pnl = size * (move if d == "LONG" else -move) - fees
        pnls.append(pnl)
        skip = exit_i
    return pnls


def summary(p):
    if not p:
        return 0, 0.0, 0.0
    wins = sum(x for x in p if x > 0)
    losses = -sum(x for x in p if x <= 0)
    return len(p), (wins / losses if losses else 99.0), sum(p)


def main():
    c, src = bt.fetch_history(DAYS)
    lines = [f"📐 Fibonacci-Test BTC ({src})",
             f"{bt.day(c['ts'][0])} bis {bt.day(c['ts'][-1])}, Z1 = 1. Hälfte, Z2 = 2. Hälfte", ""]
    for tf, sec in TFS:
        ind = bot.add_indicators(resample(c, sec))
        n = len(ind["close"])
        start = 250
        mid = (start + n) // 2
        lines.append(f"=== {tf} ({n} Kerzen) ===")
        for name, cfg in VARIANTS:
            a = summary(find_trades(ind, cfg, start, mid))
            b = summary(find_trades(ind, cfg, mid, n - 1))
            if a[0] < MIN_TRADES or b[0] < MIN_TRADES:
                verdict = "⚠️ zu wenige Trades"
            elif a[1] >= 1.2 and b[1] >= 1.2:
                verdict = "✅ in beiden Hälften gut"
            else:
                verdict = "❌ nicht überzeugend"
            lines += [name,
                      f"Z1: {a[0]} Tr | PF {a[1]:.2f} | {a[2]:+.0f}$",
                      f"Z2: {b[0]} Tr | PF {b[1]:.2f} | {b[2]:+.0f}$",
                      verdict]
        lines.append("")
    lines.append("✅ = PF mind. 1.2 und mind. 30 Trades in beiden Hälften.")
    text = "\n".join(lines)
    print(text)
    if bot.TOKEN and bot.CHAT_ID:
        bot.send("<pre>" + text + "</pre>")


if __name__ == "__main__":
    main()
