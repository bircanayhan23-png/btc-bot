import btc_signal_bot as bot

_orig = bot.detect_signals

# Einstellungen für den Live-Bot (später hier ändern)
# {} = alle Signale wie bisher. Beispiele:
# {"trend": True}                       nur in Richtung EMA200-Trend
# {"trend": True, "min_signals": 2}     dazu mind. 2 Signale gleichzeitig
# {"trend": True, "atr": 3.0, "rr": 1.5}  anderer SL (3 x ATR) und CRV 1:1.5
# {"allowed": ["RSI-Pullback", "Donchian"]}  nur diese Signalarten
CONFIG = {}


def get_signals(ind, i, cfg):
    sigs = _orig(ind, i)
    if cfg.get("allowed"):
        sigs = [s for s in sigs if any(s[0].startswith(a) for a in cfg["allowed"])]
    if cfg.get("trend"):
        up = ind["close"][i] > ind["ema200"][i]
        sigs = [s for s in sigs if (s[1] == "LONG") == up]
    if len(sigs) < cfg.get("min_signals", 1):
        return []
    return sigs


def apply(cfg=None):
    cfg = CONFIG if cfg is None else cfg
    bot.ATR_MULT = cfg.get("atr", 2.0)
    bot.RR = cfg.get("rr", 2.0)
    bot.detect_signals = lambda ind, i: get_signals(ind, i, cfg)
