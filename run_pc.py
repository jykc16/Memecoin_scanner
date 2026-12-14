# Run the memecoin scanner on your own Windows PC, nonstop.
# 1) Paste your Telegram bot token and chat ID below (keep the quotes).
# 2) Double-click start_scanner.bat
# Do NOT upload this file back to GitHub after adding your token.
import os, time, traceback

TG_TOKEN   = "PASTE_YOUR_BOT_TOKEN_HERE"
TG_CHAT_ID = "PASTE_YOUR_CHAT_ID_HERE"
PAPER_TRADING  = True       # fake trades with real prices (settings in paper.py)
SCAN_EVERY_MIN = 5          # a new scan starts every 5 minutes (or right after the last one if it took longer)

os.environ["TG_TOKEN"], os.environ["TG_CHAT_ID"] = TG_TOKEN, TG_CHAT_ID
os.environ["PAPER_TRADING"] = "1" if PAPER_TRADING else "0"
os.chdir(os.path.dirname(os.path.abspath(__file__)))   # keep alerts.json next to this file
import scanner

import requests
DAILY_SUMMARY_HOUR = 21     # daily P&L summary at 9pm (Malaysia time); None to turn off
_offset = None

def check_commands():
    """Reply to /pnl typed in Telegram."""
    global _offset
    try:
        r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates",
                         params={"timeout": 0, "offset": _offset}, timeout=15).json()
    except Exception:
        return
    for u in r.get("result", []):
        _offset = u["update_id"] + 1
        m = u.get("message") or {}
        if str((m.get("chat") or {}).get("id")) != str(TG_CHAT_ID): continue
        txt = (m.get("text") or "").strip().lower()
        if txt.startswith("/pnl") or txt in ("pnl", "p&l", "summary"):
            import paper
            scanner.tg_send(paper.report() if PAPER_TRADING else "Paper trading is OFF")
        elif txt.startswith("/help") or txt == "/start":
            scanner.tg_send("Commands:\n/pnl - paper trading profit & loss summary")

def daily_summary():
    if not PAPER_TRADING or DAILY_SUMMARY_HOUR is None: return
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone(timedelta(hours=8)))
    flag = "last_summary.txt"
    try: last = open(flag).read().strip()
    except Exception: last = ""
    if now.hour >= DAILY_SUMMARY_HOUR and last != now.strftime("%Y-%m-%d"):
        import paper
        scanner.tg_send("🌙 Daily summary\n" + paper.report())
        open(flag, "w").write(now.strftime("%Y-%m-%d"))

check_commands()            # skip old messages sent while the scanner was off
scanner.tg_send("💻 Memecoin scanner started on PC ✅ · every %d min%s" % (SCAN_EVERY_MIN, " · 🧪 paper trading ON · type /pnl for P&L" if PAPER_TRADING else ""))
while True:
    t0 = time.time()
    try:
        scanner.main()
    except Exception:
        traceback.print_exc()
    daily_summary()
    wait = max(10, SCAN_EVERY_MIN * 60 - (time.time() - t0))
    print(f"Next scan in {wait/60:.1f} min  (close this window to stop)\n")
    end = time.time() + wait
    while time.time() < end:            # answer /pnl while waiting
        check_commands()
        time.sleep(10)
