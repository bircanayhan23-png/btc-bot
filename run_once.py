import os
import btc_signal_bot as bot

if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
    bot.send("✅ Test: Der BTC-Bot läuft in der Cloud.")
bot.check_once({"last_ts": 0, "sig_ts": 0, "sig_dir": ""})
