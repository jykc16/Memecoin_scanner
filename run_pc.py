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

scanner.tg_send("💻 Memecoin scanner started on PC ✅ · every %d min%s" % (SCAN_EVERY_MIN, " · 🧪 paper trading ON" if PAPER_TRADING else ""))
while True:
    t0 = time.time()
    try:
        scanner.main()
    except Exception:
        traceback.print_exc()
    wait = max(10, SCAN_EVERY_MIN * 60 - (time.time() - t0))
    print(f"Next scan in {wait/60:.1f} min  (close this window to stop)\n")
    time.sleep(wait)
