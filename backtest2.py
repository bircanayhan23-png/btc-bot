import btc_signal_bot as bot
import strategy
import backtest as bt

VARIANTS = [
    ("1 Basis (alle Signale)", {}),
    ("2 Trendfilter", {"trend": True}),
    ("3 Trend + mind. 2 Signale", {"trend": True, "min_signals": 2}),
    ("4 Trend, SL 3xATR, CRV 1.5", {"trend": True, "atr": 3.0, "rr": 1.5}),
    ("5 Trend, nur Pullback+Breakout", {"trend": True, "allowed": ["RSI-Pullback", "Donchian"]}),
    ("6 wie 5, SL 3xATR, CRV 1.5", {"trend": True, "allowed": ["RSI-Pullback", "Donchian"], "atr": 3.0, "rr": 1.5}),
]


def simulate(ind, cfg, lo, hi):
    bot.ATR_MULT = cfg.get("atr", 2.0)
    bot.RR = cfg.get("rr", 2.0)
    n = len(ind["close"])
    pnls = []
    i = lo
    while i < min(hi, n - 1):
        sigs = strategy.get_signals(ind, i, cfg)
        dirs = {d for _, d in sigs}
        if not sigs or len(dirs) > 1:
            i += 1
            continue
        direction = dirs.pop()
        plan = bot.build_plan(ind["close"][i], ind["atr"][i], direction, False)
        fees = plan["size"] * bt.FEE_SIDE * 2
        end = min(i + bt.MAX_HOLD, n - 1)
        exit_i, pnl = end, None
        for j in range(i + 1, end + 1):
            hi_, lo_ = ind["high"][j], ind["low"][j]
            if direction == "LONG":
                hit_sl, hit_tp = lo_ <= plan["sl"], hi_ >= plan["tp"]
            else:
                hit_sl, hit_tp = hi_ >= plan["sl"], lo_ <= plan["tp"]
            if hit_sl:
                exit_i, pnl = j, -plan["loss"] - fees
                break
            if hit_tp:
                exit_i, pnl = j, plan["gain"] - fees
                break
        if pnl is None:
            move = (ind["close"][exit_i] - plan["entry"]) / plan["entry"]
            move = move if direction == "LONG" else -move
            pnl = plan["size"] * move - fees
        pnls.append(pnl)
        i = exit_i + 1
    return pnls


def summary(p):
    if not p:
        return 0, 0.0, 0.0
    wins = sum(x for x in p if x > 0)
    losses = -sum(x for x in p if x <= 0)
    pf = wins / losses if losses else 99.0
    return len(p), pf, sum(p)


def main():
    c, src = bt.fetch_history(bt.DAYS)
    ind = bot.add_indicators(c)
    n = len(ind["close"])
    start = 250
    mid = (start + n) // 2
    lines = [f"🧪 Varianten-Test BTC 1h ({src})",
             f"Z1 (Training): {bt.day(c['ts'][start])} bis {bt.day(c['ts'][mid])}",
             f"Z2 (Test, ungesehen): {bt.day(c['ts'][mid])} bis {bt.day(c['ts'][-1])}",
             ""]
    for name, cfg in VARIANTS:
        a = summary(simulate(ind, cfg, start, mid))
        b = summary(simulate(ind, cfg, mid, n - 1))
        ok = a[1] >= 1.2 and b[1] >= 1.2 and a[0] >= 40 and b[0] >= 40
        lines += [name,
                  f"Z1: {a[0]} Trades | PF {a[1]:.2f} | {a[2]:+.0f}$",
                  f"Z2: {b[0]} Trades | PF {b[1]:.2f} | {b[2]:+.0f}$",
                  "✅ in beiden Zeiträumen gut" if ok else "❌ nicht überzeugend",
                  ""]
    lines += ["✅ = PF mind. 1.2 und mind. 40 Trades in Z1 und Z2.",
              "Nur Varianten mit ✅ sind eine Überlegung wert."]
    text = "\n".join(lines)
    print(text)
    if bot.TOKEN and bot.CHAT_ID:
        bot.send("<pre>" + text + "</pre>")


if __name__ == "__main__":
    main()
