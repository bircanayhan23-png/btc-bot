import os
import btc_signal_bot as bot
import backtest as bt

DAYS = int(os.environ.get("DAYS", "1460"))
MIN_GAP = 0.001     # Gap mind. 0.1 % vom Preis
BODY_MIN = 0.6      # mittlere Kerze: Körper mind. 60 % der Kerzenlänge
BUFFER = 0.0005     # SL 0.05 % hinter dem Level
MAX_WAIT = 20       # Order gilt max. 20 Kerzen
MAX_HOLD = 60       # max. Haltedauer nach Einstieg
MIN_TRADES = 30
STAKE, MAX_LOSS, MAX_LEV = 50.0, 3.0, 5

TFS = [("1h", 3600), ("4h", 14400)]
VARIANTS = [
    ("A Einstieg Kante, SL Gap, TP 2R", {"depth": 0.0, "sl": "gap", "rr": 2.0}),
    ("B Einstieg Mitte, SL Gap, TP 2R", {"depth": 0.5, "sl": "gap", "rr": 2.0}),
    ("C Einstieg Mitte, SL Kerze 1, TP 2R", {"depth": 0.5, "sl": "c1", "rr": 2.0}),
    ("D Einstieg Kante, SL Gap, TP 3R", {"depth": 0.0, "sl": "gap", "rr": 3.0}),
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
    return {k: v[:-1] for k, v in out.items()}


def find_trades(c, cfg, lo, hi):
    H, L, C, O = c["high"], c["low"], c["close"], c["open"]
    n = len(C)
    pnls = []
    i = max(lo, 2)
    while i < min(hi, n - 1):
        h1, l1, h3, l3 = H[i - 2], L[i - 2], H[i], L[i]
        body, rng = abs(C[i - 1] - O[i - 1]), H[i - 1] - L[i - 1]
        d = None
        if h1 < l3:
            d, gb, gt = "LONG", h1, l3
        elif l1 > h3:
            d, gb, gt = "SHORT", h3, l1
        if d is None or rng <= 0 or body / rng < BODY_MIN or (gt - gb) / C[i] < MIN_GAP:
            i += 1
            continue
        gap = gt - gb
        if d == "LONG":
            entry, far = gt - cfg["depth"] * gap, gb
            sl = (gb if cfg["sl"] == "gap" else l1) * (1 - BUFFER)
        else:
            entry, far = gb + cfg["depth"] * gap, gt
            sl = (gt if cfg["sl"] == "gap" else h1) * (1 + BUFFER)
        risk = abs(entry - sl)
        if risk <= 0:
            i += 1
            continue
        tp = entry + cfg["rr"] * risk if d == "LONG" else entry - cfg["rr"] * risk
        sl_pct = risk / entry
        lev = max(1, int(min(MAX_LOSS / (STAKE * sl_pct), MAX_LEV, 1 / (2.5 * sl_pct))))
        size = STAKE * lev
        fees = size * bt.FEE_SIDE * 2

        fill = None
        for j in range(i + 1, min(i + MAX_WAIT, n - 1) + 1):
            touched = L[j] <= entry if d == "LONG" else H[j] >= entry
            if touched:
                fill = j
                break
            if (d == "LONG" and C[j] < far) or (d == "SHORT" and C[j] > far):
                break          # Gap wurde durchbrochen -> ungültig
        if fill is None:
            i += 1
            continue

        end = min(fill + MAX_HOLD, n - 1)
        exit_i, pnl = end, None
        for j in range(fill, end + 1):
            hit_sl = L[j] <= sl if d == "LONG" else H[j] >= sl
            hit_tp = (j > fill) and (H[j] >= tp if d == "LONG" else L[j] <= tp)
            if hit_sl:
                exit_i, pnl = j, -size * sl_pct - fees
                break
            if hit_tp:
                exit_i, pnl = j, size * sl_pct * cfg["rr"] - fees
                break
        if pnl is None:
            move = (C[exit_i] - entry) / entry
            pnl = size * (move if d == "LONG" else -move) - fees
        pnls.append(pnl)
        i = exit_i + 1
    return pnls


def summary(p):
    if not p:
        return 0, 0.0, 0.0
    wins = sum(x for x in p if x > 0)
    losses = -sum(x for x in p if x <= 0)
    return len(p), (wins / losses if losses else 99.0), sum(p)


def main():
    c, src = bt.fetch_history(DAYS)
    lines = [f"🧱 FVG-Test BTC ({src})",
             f"{bt.day(c['ts'][0])} bis {bt.day(c['ts'][-1])}, Z1 = 1. Hälfte, Z2 = 2. Hälfte", ""]
    for tf, sec in TFS:
        d = resample(c, sec)
        n = len(d["close"])
        mid = n // 2
        lines.append(f"=== {tf} ({n} Kerzen) ===")
        for name, cfg in VARIANTS:
            a = summary(find_trades(d, cfg, 2, mid))
            b = summary(find_trades(d, cfg, mid, n - 1))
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
