# Run the memecoin scanner on your own Windows PC, nonstop.
# 1) Paste your Telegram bot token and chat ID below (keep the quotes).
# 2) Double-click start_scanner.bat
# Do NOT upload this file back to GitHub after adding your token.
import os, time, traceback, threading

TG_TOKEN   = "PASTE_YOUR_BOT_TOKEN_HERE"
TG_CHAT_ID = "PASTE_YOUR_CHAT_ID_HERE"
SETUP_ALERTS   = False      # False = Telegram shows only paper BUY / ADD / SELL
PAPER_TRADING  = True       # fake trades with real prices (settings in paper.py)
POSITION_CHECK_SEC = 1      # check open paper coins for TP / add / stop loss / pump exit every 1 second
SCAN_EVERY_MIN = 5          # a new scan starts every 5 minutes (or right after the last one if it took longer)

# Token can also live in telegram.txt (line 1 = token, line 2 = chat ID), so updating run_pc.py
# never wipes it. The bot creates telegram.txt for you the first time it starts.
_cfg = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram.txt")
if "PASTE" in TG_TOKEN and os.path.exists(_cfg):
    _l = [x.strip() for x in open(_cfg, encoding="utf-8").read().splitlines() if x.strip()]
    if len(_l) >= 2: TG_TOKEN, TG_CHAT_ID = _l[0], _l[1]
TG_TOKEN, TG_CHAT_ID = TG_TOKEN.strip(), str(TG_CHAT_ID).strip()
if "PASTE" not in TG_TOKEN and not os.path.exists(_cfg):
    open(_cfg, "w", encoding="utf-8").write(f"{TG_TOKEN}\n{TG_CHAT_ID}\n")
import requests as _rq
if "PASTE" in TG_TOKEN or "PASTE" in TG_CHAT_ID:
    print("\n[ERROR] Open run_pc.py in Notepad and paste your bot token and chat ID inside the quotes.\n")
    input("Press Enter to close..."); raise SystemExit
try:
    _me = _rq.get(f"https://api.telegram.org/bot{TG_TOKEN}/getMe", timeout=15).json()
except Exception as e:
    _me = {"ok": True}; print("Could not reach Telegram to check the token:", e)
if not _me.get("ok"):
    print("\n[ERROR] Telegram says the bot token is wrong:", _me.get("description"))
    print("Copy the token again from @BotFather (send /mybots -> your bot -> API Token)")
    print("and paste it into run_pc.py inside the quotes, with no spaces.\n")
    input("Press Enter to close..."); raise SystemExit
print("Telegram bot OK:", (_me.get("result") or {}).get("username", ""))
os.environ["TG_TOKEN"], os.environ["TG_CHAT_ID"] = TG_TOKEN, TG_CHAT_ID
os.environ["PAPER_TRADING"] = "1" if PAPER_TRADING else "0"
os.environ["SEND_SETUP_ALERTS"] = "1" if SETUP_ALERTS else "0"
os.chdir(os.path.dirname(os.path.abspath(__file__)))   # keep alerts.json next to this file
import scanner

import requests
DAILY_SUMMARY_HOUR = 21     # daily P&L summary at 9pm (Malaysia time); None to turn off
_offset = None

def check_commands(wait=0):
    """Reply to /pnl typed in Telegram."""
    global _offset
    try:
        r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates",
                         params={"timeout": wait, "offset": _offset}, timeout=wait + 15).json()
    except Exception:
        time.sleep(5); return
    if not r.get("ok"):
        print("Telegram getUpdates error:", r.get("description")); time.sleep(10); return
    for u in r.get("result", []):
        _offset = u["update_id"] + 1
        m = u.get("message") or {}
        chat_id = str((m.get("chat") or {}).get("id"))
        txt = (m.get("text") or "").strip().lower()
        if chat_id != str(TG_CHAT_ID).strip():
            print(f"Ignored message from chat {chat_id} (TG_CHAT_ID is {TG_CHAT_ID})")
            continue
        print("Command:", txt)
        if txt.startswith("/pnl") or txt in ("pnl", "p&l", "summary"):
            try:
                import paper
                scanner.tg_send(paper.report() if PAPER_TRADING else "Paper trading is OFF")
            except Exception as e:
                scanner.tg_send(f"Error making report: {e}")
        elif txt.startswith("/history") or txt.startswith("/trades") or txt.startswith("/open"):
            try:
                import paper
                scanner.tg_send(paper.history())
            except Exception as e:
                scanner.tg_send(f"Error making history: {e}")
        elif txt.startswith("/learned"):
            try:
                import paper
                scanner.tg_send(paper.learned())
            except Exception as e: scanner.tg_send(f"Error: {e}")
        elif txt.startswith("/closeall"):
            try: scanner.manual_close(None)
            except Exception as e: scanner.tg_send(f"Error closing: {e}")
        elif txt.startswith("/close"):
            parts = (m.get("text") or "").split()
            if len(parts) < 2:
                scanner.tg_send("Use /close SYMBOL (example: /close PUNCH) or /closeall")
            else:
                try: scanner.manual_close(parts[1])
                except Exception as e: scanner.tg_send(f"Error closing: {e}")
        elif txt.startswith("/update"):
            threading.Thread(target=self_update, daemon=True).start()
        elif txt.startswith("/restart"):
            scanner.tg_send("🔄 Restarting the bot (back in about 30 sec)..."); time.sleep(2); os._exit(3)
        elif txt.startswith("/help") or txt == "/start":
            scanner.tg_send("Commands:\n/pnl - profit & loss summary\n/history - coins holding now + last closed trades\n"
                            "/setups - buy setups and rules in use now\n/why - why the bot is not buying\n"
                            "/skip NAME or ADDRESS - never buy a coin · /unskip · /skips\n"
                            "/settings - see settings · /set NAME VALUE - change one (e.g. /set reserve 3)\n"
                            "/backtest - run the backtest · /gridtest - grid scalping test\n/update - download the newest bot from GitHub and restart\n/restart - restart the bot\n"
                            "/forget - remove a coin from the learned patterns\n"
                            "/gridpnl - grid paper bot result · /gridoff · /gridon · /gridclose SYMBOL\n"
                            "/close SYMBOL - sell one coin now\n/closeall - sell every open coin now\n/learned - patterns learned from stop losses")
        elif txt.startswith("/"):                  # newer commands live in scanner.py (no run_pc.py update needed)
            try:
                reply = scanner.handle_command(txt) if hasattr(scanner, "handle_command") else None
                if reply: scanner.tg_send(reply)
            except Exception as e: scanner.tg_send(f"Error: {e}")

GITHUB_RAW = "https://raw.githubusercontent.com/jykc16/Memecoin_scanner/main/"
UPDATE_FILES = ["scanner.py", "paper.py", "backtest.py", "grid_test.py", "gridbot.py", "run_pc.py"]

def self_update():
    """/update: download the newest bot files from GitHub, keep a backup, then restart.
    Your token (telegram.txt), trades (paper_trades.json) and /set changes (settings.json) are never touched."""
    try:
        scanner.tg_send("⬇️ Downloading the newest bot files from GitHub...")
        new, changed = {}, []
        base = GITHUB_RAW                              # ask for the exact newest version: "main" can be 5 min old
        try:
            sha = requests.get("https://api.github.com/repos/jykc16/Memecoin_scanner/commits/main", timeout=20,
                               headers={"Accept": "application/vnd.github.sha"})
            if sha.ok and len(sha.text.strip()) == 40: base = GITHUB_RAW.replace("/main/", f"/{sha.text.strip()}/")
        except Exception as e: print("Could not ask GitHub for the newest version:", e)
        for f in UPDATE_FILES:
            if f == "run_pc.py" and not os.path.exists("telegram.txt"): continue   # token still only in run_pc.py
            r = requests.get(base + f, params={"t": int(time.time())}, timeout=30)
            if r.status_code != 200: raise RuntimeError(f"{f}: GitHub said {r.status_code}")
            txt = r.text
            compile(txt, f, "exec")                   # refuse a broken file
            old = open(f, encoding="utf-8").read() if os.path.exists(f) else ""
            if txt.replace("\r\n", "\n") != old.replace("\r\n", "\n"): new[f] = txt; changed.append(f)
        if not changed:
            scanner.tg_send("✅ Already up to date. Nothing changed."); return
        os.makedirs("backup", exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M")
        for f, txt in new.items():
            if os.path.exists(f): os.replace(f, os.path.join("backup", f"{stamp}-{f}"))
            open(f, "w", encoding="utf-8", newline="\n").write(txt)
        scanner.tg_send("✅ Updated: " + ", ".join(changed) + "\nOld files saved in the backup folder.\n"
                        "🔄 Restarting (back in about 30 sec)...")
        time.sleep(2); os._exit(3)
    except Exception as e:
        scanner.tg_send(f"❌ Update failed, nothing was changed: {e}")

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

def command_listener():     # runs in the background, answers /pnl within seconds, even during a scan
    while True:
        try: check_commands(wait=25)
        except Exception: traceback.print_exc(); time.sleep(5)

check_commands()            # skip old messages sent while the scanner was off
try:                        # show /pnl in the bot's menu button
    requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/setMyCommands", timeout=15,
                  json={"commands": [{"command": "pnl", "description": "Paper trading P&L summary"},
                                     {"command": "gridpnl", "description": "Grid paper bot result"},
                                     {"command": "history", "description": "Coins holding now + last trades"},
                                     {"command": "setups", "description": "Buy setups and rules in use now"},
                                     {"command": "why", "description": "Why the bot is not buying now"},
                                     {"command": "skips", "description": "Coins the bot must never buy"},
                                     {"command": "backtest", "description": "Run the backtest (/backtest fresh = new data)"},
                                     {"command": "gridtest", "description": "Grid scalping test (/gridtest fresh = new data)"},
                                     {"command": "settings", "description": "See settings (/set NAME VALUE to change)"},
                                     {"command": "update", "description": "Get the newest bot from GitHub + restart"},
                                     {"command": "learned", "description": "Chart patterns learned from losing trades"},
                                     {"command": "closeall", "description": "Sell every open paper coin now"},
                                     {"command": "close", "description": "Sell one coin: /close SYMBOL"}]})
except Exception: pass
threading.Thread(target=command_listener, daemon=True).start()

def position_monitor():     # runs in the background: TP / add / stop loss checked every POSITION_CHECK_SEC
    while True:
        time.sleep(POSITION_CHECK_SEC)
        try: scanner.check_open_positions()
        except Exception: traceback.print_exc()

if PAPER_TRADING:
    threading.Thread(target=position_monitor, daemon=True).start()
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
    time.sleep(wait)
