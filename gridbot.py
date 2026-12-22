# GRID PAPER BOT: a second paper wallet that runs next to the main bot (fake money, real prices).
# Buys a small lot, buys another lot every time price falls STEP_PCT% below the last buy,
# then sells EVERYTHING in that coin when price is TP_PCT% above the average price. There is NO stop loss.
# Telegram: /gridpnl · /gridoff · /gridon · /gridclose SYMBOL · /gridclose all
import json, os, time, html, threading
import paper as P

START_BALANCE = 10.0
LOT_SOL   = 0.1     # each buy
STEP_PCT  = 5       # buy another lot every -5% from the last buy
TP_PCT    = 8       # sell all at +8% over the average price
MAX_LOTS  = 10      # max 10 lots = 1 SOL in one coin
MAX_COINS = 10      # max 10 coins = 10 SOL
FILE      = "grid_trades.json"

_lock = threading.RLock()
_st = None

def state():
    global _st
    if _st is None:
        if os.path.exists(FILE): _st = json.load(open(FILE, encoding="utf-8"))
        else: _st = {"open": {}, "closed": [], "cash": START_BALANCE, "on": True, "started": time.time()}
    return _st

def _save():
    with open(FILE + ".tmp", "w", encoding="utf-8") as f: json.dump(_st, f, indent=1)
    os.replace(FILE + ".tmp", FILE)

def pairs():
    with _lock: return [o["pair"] for o in state()["open"].values()]

def _market(pos, px):
    price, _, liq, su = px[:4]
    pos["now"] = price
    if liq is not None: pos["liq"] = liq
    if su: pos["sol_usd"] = su

def _value(pos): return P._sell_out(pos, pos.get("now") or pos["last_buy"])

def _equity(st): return st["cash"] + sum(_value(o) for o in st["open"].values())

def _buy_lot(st, pos, price):
    P._buy(pos, price, LOT_SOL); pos["lots"] += 1; st["cash"] -= LOT_SOL

def _sell(st, tok, why, send, link):
    pos = st["open"].pop(tok)
    out = _value(pos); pnl = out - pos["sol_in"]; st["cash"] += out
    st["closed"].append({"sym": pos["sym"], "tok": tok, "pnl": pnl, "sol_in": pos["sol_in"], "lots": pos["lots"],
                         "why": why, "opened": pos["opened"], "closed": time.time()})
    _save()
    send(f"{'🟩' if pnl > 0 else '🟥'} <b>GRID SELL{' (closed by you)' if why == 'manual' else ''}</b> {html.escape(pos['sym'])}  "
         f"{pnl / pos['sol_in'] * 100:+.1f}%\n"
         f"In {pos['sol_in']:.1f} SOL ({pos['lots']} lots) · P&amp;L {pnl:+.3f} SOL · held {(time.time()-pos['opened'])/3600:.1f}h\n"
         f"{link(pos['pair'], tok)}\n"
         f"🕸 Grid wallet {_equity(st):.2f} SOL (start {START_BALANCE:g}) · {len(st['open'])} coins open")

def check(prices, send, link, min_liq=0):
    """prices: {token: (price, pair, liquidity, SOL price, market cap)}. Sell at TP, or add a lot after a drop."""
    with _lock:
        st = state()
        for tok, pos in list(st["open"].items()):
            px = prices.get(tok)
            if not px or px[0] <= 0: continue
            _market(pos, px); price = px[0]
            if price >= pos["avg"] * (1 + TP_PCT / 100):
                _sell(st, tok, "TP", send, link); continue
            if (pos["lots"] < MAX_LOTS and price <= pos["last_buy"] * (1 - STEP_PCT / 100)
                    and st["cash"] >= LOT_SOL - 1e-9 and (px[2] or 0) >= min_liq):   # never add when liquidity left the pool
                _buy_lot(st, pos, price); _save()

def open_new(cands, px, skipped, rug_ok):
    """After each scan: start a grid on trending coins that passed the filters (busiest first)."""
    with _lock:
        st = state()
        if not st.get("on", True): return
        held = set(st["open"])
    for p in cands:
        tok = p["baseToken"]["address"]
        if tok in held or skipped(p["baseToken"]): continue
        with _lock:
            if len(st["open"]) >= MAX_COINS or st["cash"] < LOT_SOL - 1e-9: return
        ok, _ = rug_ok(tok)                                  # network call: outside the lock
        x = px(p)
        if not ok or x[0] <= 0: continue
        with _lock:
            pos = {"sym": p["baseToken"]["symbol"].strip(), "pair": x[1], "tokens": 0.0, "sol_in": 0.0, "lots": 0,
                   "opened": time.time()}
            _market(pos, x); _buy_lot(st, pos, x[0])
            st["open"][tok] = pos; _save()

def report():
    with _lock:
        st = state(); cl = st["closed"]
        eq = _equity(st); done = sum(c["pnl"] for c in cl); wins = sum(1 for c in cl if c["pnl"] > 0)
        used = sum(o["sol_in"] for o in st["open"].values())
        day = [c for c in cl if time.time() - c["closed"] < 86400]
        L = [f"🕸 <b>GRID PAPER BOT</b>{'' if st.get('on', True) else ' · ⏸ no new coins'}",
             f"<b>Real result: {eq - START_BALANCE:+.3f} SOL</b> (wallet {eq:.2f}, start {START_BALANCE:g})",
             f"Sold: {len(cl)} trades · {wins} win · {done:+.3f} SOL",
             f"Still holding: {eq - START_BALANCE - done:+.3f} SOL if sold now",
             f"Last 24h: {len(day)} trades · {sum(c['pnl'] for c in day):+.3f} SOL",
             f"Using {used:.1f} SOL · free {st['cash']:.2f} · running {(time.time()-st['started'])/86400:.1f} days", "",
             f"<b>Open coins ({len(st['open'])}/{MAX_COINS})</b>"]
        for o in sorted(st["open"].values(), key=lambda o: _value(o) - o["sol_in"]):
            v = _value(o)
            L.append(f"• {html.escape(o['sym'])}: {o['lots']}/{MAX_LOTS} lots · {(v / o['sol_in'] - 1) * 100:+.1f}% · "
                     f"{v - o['sol_in']:+.3f} SOL · {(time.time()-o['opened'])/3600:.0f}h")
        L += ["", f"Rules: {LOT_SOL:g} SOL lots · buy every -{STEP_PCT}% · sell all at +{TP_PCT}% over average · no stop loss · skips wild coins"]
        return "\n".join(L)

def command(txt, send, link, fetch):
    """fetch(): refresh prices of the coins the grid holds."""
    cmd, _, arg = txt.strip().partition(" "); arg = arg.strip().lstrip("$").lower()
    if cmd == "/gridpnl": return report()
    if cmd in ("/gridoff", "/gridon"):
        with _lock: state()["on"] = cmd == "/gridon"; _save()
        return ("▶️ Grid bot can open new coins." if cmd == "/gridon"
                else "⏸ Grid bot will not open new coins. Open coins still get lots and still sell at the target. Undo: /gridon")
    if cmd == "/gridclose":
        if not arg: return "Use /gridclose SYMBOL or /gridclose all"
        fetch()
        with _lock:
            st = state()
            hit = [t for t, o in st["open"].items() if arg in ("all", o["sym"].lower(), t.lower())]
            for t in hit: _sell(st, t, "manual", send, link)
        return None if hit else "The grid bot is not holding that coin. See /gridpnl"
    return None
