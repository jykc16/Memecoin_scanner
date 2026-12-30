# Paper trading (no real money). Uses real DexScreener prices.
# Rules: buy ENTRY_SOL on an oversold signal; add ADD_SOL every time price drops
# DCA_STEP_PCT below the last buy; sell everything when price is TP_MIN_PCT..TP_MAX_PCT
# above the AVERAGE price (trailing between them). Stop loss when a coin is down STOP_LOSS_SOL.
# Starts with a START_BALANCE fake wallet; no buy or add without enough fake SOL.
import json, os, time, html, threading
from datetime import datetime, timezone, timedelta
MYT = timezone(timedelta(hours=8))

ENTRY_SOL     = 1.0     # first buy (5 coins x 1 SOL = 5 SOL, 5 SOL reserved for adds)
ADD_SOL       = 1.0     # each average-down buy
DCA_STEP_PCT  = 10      # add again after every 10% drop from the last buy price
MAX_ADDS      = 5       # max average-down buys per coin (limited by the 6 SOL reserve)
TP_FIXED      = True    # True = sell as soon as the coin is +TP_MIN_PCT (sudden pumps of +10% go to pump mode)
SUPPORT_BREAK_PCT = 3   # Support + oversold coins: cut at once if price falls 3% under the support zone (0 = off)
LADDER_BREAK_PCT  = 3   # Support ladder coins: cut when price falls 3% under the final support
TP_MIN_PCT    = 5       # fixed take-profit: +5% over average price
TP_TRAIL_AFTER = 0      # 0 = sell at +5%. e.g. 3 = after +5%, hold and sell 3% below the peak (never under +5%)
TP_MAX_PCT    = 10      # (only used when TP_FIXED = False: trailing zone +5..+10%)
TP_TRAIL_PCT  = 2       # (only used when TP_FIXED = False)
MAX_OPEN      = 5       # max coins held at the same time
START_BALANCE = 10.0    # fake SOL wallet to start with
STOP_LOSS_SOL = 2.0     # cut a coin when its loss reaches 2 SOL (rug guard; -1 SOL cut averaged-down coins too early)
MC_CUT_USD    = 0       # OFF: backtest showed the $100K market-cap cut causes extra losing cuts
DAILY_TARGET_SOL = 2.0  # once today's closed profit reaches 2 SOL, no new coins until tomorrow (MY time)
DAILY_LOSS_LIMIT_SOL = 0    # 0 = OFF (no daily loss limit)
# Scalp trades: fast in and out, no averaging down
SCALP_SOL      = 1.0    # size of a scalp buy
SCALP_TP_PCT   = 4      # sell at +4%
SCALP_SL_PCT   = 3      # sell at -3%
SCALP_MAX_MIN  = 30     # sell whatever the result after 30 minutes
TIME_LIMIT_H  = 12      # after 12h, sell as soon as the coin is back to break-even (backtest: best realistic result)
SL_COOLDOWN_H = 12      # after ANY losing trade, don't buy that coin again for 12h (/set cooldown X, 0 = no wait)
PRIORITY      = []      # no setup priority (e.g. ["Pump pullback"] to give it free slots first)
# Sudden pump: normal coins sell at +5%. If a coin JUMPS fast through +5%, hold it and sell near the peak.
RUNNER         = True
RUNNER_JUMP    = 6      # "sudden" = price up 6%+ within the last ~5 minutes...
RUNNER_START   = 5      # ...when it reaches the +5% take-profit
RUNNER_MAX     = 0      # 0 = no upper limit
RUNNER_TRAIL   = 3      # sell when price drops 3% from its peak (checked every second)...
RUNNER_HALF    = 0      # sell this % of the coin at once when a sudden pump starts, let the rest ride. 0 = off, 50 = half
RUNNER_FLOOR   = 5      # ...but never below +5%
RUNNER_TARGET  = 30     # (only used when RUNNER_TRAIL = 0: old rules)
RUNNER_GIVEBACK = 25    # (only used when RUNNER_TRAIL = 0: old rules)
RESERVE_SOL   = 3.0     # new coins never use this last 3 SOL; it is kept for averaging down
MIN_OS_TFS    = 1       # how many timeframes must be oversold to buy (1 = any of 5m/15m/1h)
FEE_PCT       = 0.3     # DEX fee per buy and per sell (Raydium / PumpSwap pools are about 0.25%)
STATE_FILE    = "paper_trades.json"

def _load():
    try: st = json.load(open(STATE_FILE))
    except Exception: st = {"open": {}, "closed": []}
    if "cash" not in st:                              # start (or upgrade old file) with a fake wallet
        st["cash"] = START_BALANCE + sum(c["pnl_sol"] for c in st["closed"]) \
                     - sum(o["sol_in"] for o in st["open"].values())
    return st

def _equity(st):
    return st["cash"] + sum(o["tokens"] * (o.get("now") or o["last_buy"]) * (1 - FEE_PCT / 100)
                            for o in st["open"].values())

def _save(st):
    json.dump(st, open(STATE_FILE, "w"), indent=1)
    try:                                              # Excel-friendly history of closed trades
        with open("paper_history.csv", "w", encoding="utf-8-sig") as f:
            f.write("Opened,Closed,Coin,Setup,Exit,SOL in,Adds,Gain %,P&L SOL,Hours held,Planned %\n")
            for c in st["closed"]:
                f.write(f"{_t(c['opened'])},{_t(c['closed'])},{c['sym']},{c.get('setup', '?')},{c.get('reason', 'TP')},{c['sol_in']:.2f},{c['adds']},"
                        f"{c['gain_pct']:.2f},{c['pnl_sol']:.4f},{(c['closed']-c['opened'])/3600:.1f},{c.get('plan_pct', '')}\n")
    except Exception as e:
        print("CSV error:", e)

def _t(ts):
    return datetime.fromtimestamp(ts, MYT).strftime("%Y-%m-%d %H:%M")

def _sold_part(pos):
    """(profit already taken, SOL that part cost, its gain %) when some was sold at the start of a pump."""
    return pos.get("part", 0.0), pos.get("part_sol", 0.0), pos.get("part_gain", 0.0)

def _final(pos, out, gain):
    """Result of the whole coin, including a part sold earlier: (pnl, SOL in, gain %)."""
    part, psol, pgain = _sold_part(pos); tot = pos["sol_in"] + psol
    return out - pos["sol_in"] + part, tot, (gain * pos["sol_in"] + pgain * psol) / tot

def close_positions(prices, send, link, which=None):
    """Manually sell open paper coins at the current price. which=None closes all, else a symbol."""
    with _lock:
        st = _load(); now = time.time(); done = []
        for tok, pos in list(st["open"].items()):
            if which and pos["sym"].lower() != which.lower(): continue
            price = (prices.get(tok) or (pos.get("now") or pos["last_buy"], pos["pair"]))[0] or pos.get("now") or pos["last_buy"]
            out = _sell_out(pos, price)
            gain = (price * (1 - FEE_PCT / 100) / pos["avg"] - 1) * 100
            pnl, pos["sol_in"], gain = _final(pos, out, gain)
            st["cash"] += out
            st["closed"].append({"sym": pos["sym"], "sol_in": pos["sol_in"], "pnl_sol": pnl, "gain_pct": gain,
                                 "adds": pos["adds"], "opened": pos["opened"], "closed": now, "reason": "MANUAL",
                                 "setup": pos.get("setup", "?")})
            _remember(st, pos, pnl, st["closed"][-1].get("reason", ""))
            if pnl < 0: st.setdefault("sl_block", {})[tok] = now
            del st["open"][tok]
            done.append(f"• {html.escape(pos['sym'])} {gain:+.1f}% · {pnl:+.3f} SOL")
        _save(st)
    if not done:
        send("No open coin" + (f" named {html.escape(which)}" if which else "s") + " to close."); return
    send("✋ <b>MANUAL CLOSE</b>\n" + "\n".join(done) + f"\n{_summary(st)}")

def history(n=15):
    """Every open coin with its buys, plus the last n closed trades."""
    st = _load(); now = time.time()
    lines = [f"🗂 <b>PAPER TRADES</b> · wallet {_equity(st):.2f} SOL (start {START_BALANCE:g})", "",
             f"<b>Holding now ({len(st['open'])})</b>"]
    for o in st["open"].values():
        now_px = o.get("now") or o["last_buy"]
        pct = (o["tokens"] * now_px * (1 - FEE_PCT / 100) / o["sol_in"] - 1) * 100
        lines.append(f"• <b>{html.escape(o['sym'])}</b> bought {_t(o['opened'])} · {o['sol_in']:.1f} SOL "
                     f"({o['adds']} adds) · avg ${o['avg']:.8g} · now ${now_px:.8g} · <b>{pct:+.1f}%</b>")
    if not st["open"]: lines.append("none")
    lines += ["", f"<b>Last {min(n, len(st['closed']))} closed</b>"]
    for c in st["closed"][-n:][::-1]:
        icon = "✅" if c["pnl_sol"] > 0 else "🛑"
        lines.append(f"{icon} {html.escape(c['sym'])} · {_t(c['closed'])} · {c.get('reason', 'TP')} · "
                     f"{c['sol_in']:.1f} SOL in · {c['pnl_sol']:+.3f} SOL ({c['gain_pct']:+.1f}%)"
                     + (f" · planned {c['plan_pct']:+.1f}%" if "plan_pct" in c else ""))
    if not st["closed"]: lines.append("none yet")
    return "\n".join(lines)

def report(st=None):
    """Full P&L summary for Telegram (/pnl and daily summary)."""
    st = st or _load(); now = time.time()
    closed = st["closed"]
    def block(name, rows):
        if not rows: return f"<b>{name}</b>: no closed trades"
        w = sum(1 for c in rows if c["pnl_sol"] > 0)
        return (f"<b>{name}</b>: {len(rows)} trades · {w} win ({w/len(rows)*100:.0f}%) · "
                f"P&L {sum(c['pnl_sol'] for c in rows):+.3f} SOL")
    today0 = datetime.now(MYT).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    t_pnl = sum(c["pnl_sol"] for c in closed if c["closed"] >= datetime.now(MYT).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    lines = ["📊 <b>PAPER TRADING P&L</b>",
             f"🎯 Today {t_pnl:+.3f} / {DAILY_TARGET_SOL:g} SOL target"
             + (" ✅ reached, no new coins today" if t_pnl >= DAILY_TARGET_SOL
                or st.get("target_day") == datetime.now(MYT).strftime("%Y-%m-%d") else ""),
             f"Wallet <b>{_equity(st):.2f} SOL</b> (start {START_BALANCE:g}, {(_equity(st)/START_BALANCE-1)*100:+.1f}%) · free {st['cash']:.2f} SOL",
             block("Today", [c for c in closed if c["closed"] >= today0]),
             block("7 days", [c for c in closed if c["closed"] >= now - 7 * 86400]),
             block("All time", closed)]
    if closed:
        best = max(closed, key=lambda c: c["pnl_sol"]); worst = min(closed, key=lambda c: c["pnl_sol"])
        avg_h = sum((c["closed"] - c["opened"]) / 3600 for c in closed) / len(closed)
        lines.append(f"Best {html.escape(best['sym'])} {best['pnl_sol']:+.3f} · "
                     f"Worst {html.escape(worst['sym'])} {worst['pnl_sol']:+.3f} · Avg hold {avg_h:.1f}h")
    if closed:
        lines += ["", "<b>By setup</b>"] + by_setup(closed)
    lines += ["", f"<b>Open positions ({len(st['open'])})</b>"]
    unreal = 0.0
    for o in st["open"].values():
        now_px = o.get("now") or o["last_buy"]
        val = o["tokens"] * now_px * (1 - FEE_PCT / 100)
        unreal += val - o["sol_in"] + o.get("part", 0)
        lines.append(f"• {html.escape(o['sym'])}: {o['sol_in']:.1f} SOL in · {o['adds']} adds · "
                     f"{(val / o['sol_in'] - 1) * 100:+.1f}% · {(now - o['opened']) / 3600:.0f}h")
    if not st["open"]: lines.append("none")
    else: lines.append(f"Unrealized P&L {unreal:+.3f} SOL")
    lines.append(f"\nIf you closed everything now: {sum(c['pnl_sol'] for c in closed) + unreal:+.3f} SOL")
    return "\n".join(lines)

# ---------- Learn from losses ----------
LEARN          = True    # skip coins that look like past losers (/set learn off). Trades are still remembered when off
LEARN_MIN_LOSSES = 2    # start filtering after 2 losing trades are remembered
LEARN_K        = 3      # compare with the 3 most similar past trades
LEARN_BAD_VOTES = 2     # skip if 2 of those 3 lost money...
LEARN_MAX_DIST = 1.5    # ...and they are this similar (smaller = must look more alike)
LEARN_TWIN_DIST = 0.6   # always skip if almost identical to a past losing trade
FP_NAMES = ["1h %", "6h %", "24h %", "below 3d peak %", "vs 1h EMA50 %", "EMA21-50 gap %",
            "15m volatility", "5m stoch", "volume trend", "buy/sell"]
FP_SCALE = [10, 20, 40, 25, 20, 10, 3, 30, 1.0, 0.5]

def _dist(a, b):
    return sum(((x - y) / s) ** 2 for x, y, s in zip(a, b, FP_SCALE)) ** 0.5

def _remember(st, pos, pnl, reason):
    if pos.get("fp"):
        st.setdefault("memory", []).append({"sym": pos["sym"], "fp": pos["fp"], "pnl": round(pnl, 4),
                                            "bad": pnl < 0, "reason": reason, "setup": pos.get("setup", "?")})
        st["memory"] = st["memory"][-300:]

def _lost(m):
    """A remembered trade is bad if it lost money (also fixes old memories that only counted stop losses)."""
    return m.get("pnl", 0) < 0

def _looks_bad(st, fp):
    """Return a reason if this chart looks like past losing trades, else None."""
    mem = [m for m in st.get("memory", []) if m.get("fp")]
    bad = [m for m in mem if _lost(m)]
    if not LEARN or not fp or not bad: return None
    near_bad = min(bad, key=lambda m: _dist(fp, m["fp"]))
    d_bad = _dist(fp, near_bad["fp"])
    if d_bad <= LEARN_TWIN_DIST:
        return f"looks like {near_bad['sym']} (lost {near_bad['pnl']:+.2f} SOL)"
    if len(bad) < LEARN_MIN_LOSSES: return None
    nearest = sorted(mem, key=lambda m: _dist(fp, m["fp"]))[:LEARN_K]
    votes = sum(1 for m in nearest if _lost(m))
    if votes >= LEARN_BAD_VOTES and d_bad <= LEARN_MAX_DIST:
        return f"similar to past losers ({', '.join(m['sym'] for m in nearest if _lost(m))})"
    return None

def learned():
    st = _load(); mem = st.get("memory", [])
    bad = [m for m in mem if _lost(m)]; good = [m for m in mem if not _lost(m)]
    lines = [f"🧠 <b>LEARNED PATTERNS</b>", f"Remembered {len(mem)} trades: {len(good)} good · {len(bad)} lost money",
             f"Skipped {st.get('learn_skips', 0)} buys that looked like losers"
             + ("" if len(bad) >= LEARN_MIN_LOSSES else f" (full filter starts after {LEARN_MIN_LOSSES} losing trades)")]
    for m in bad[-5:][::-1]:
        f = dict(zip(FP_NAMES, m["fp"]))
        lines.append(f"🛑 {html.escape(m['sym'])} ({m.get('setup','?')}, {m['pnl']:+.2f} SOL): 1h {f['1h %']:+.0f}% · 24h {f['24h %']:+.0f}% · "
                     f"{f['below 3d peak %']:.0f}% below peak · vs EMA50 {f['vs 1h EMA50 %']:+.0f}%")
    for x in st.get("learn_log", [])[-5:][::-1]:
        lines.append(f"⏭ skipped {html.escape(x)}")
    if bad: lines.append("\nRemove a coin: /forget SYMBOL · full list: /forget")
    return "\n".join(lines)

def forget(name=""):
    """/forget: list the losing coins. /forget SYMBOL: remove that coin's trades from the learned patterns. /forget all: clear it.
    Only the learning memory changes. P&L and trade history stay."""
    norm = lambda x: x.strip().lower().lstrip("$")
    with _lock:
        st = _load(); mem = st.get("memory", [])
        if not name.strip():
            n = {}
            for m in mem:
                if _lost(m): n[m["sym"].strip()] = n.get(m["sym"].strip(), 0) + 1
            if not n: return "🧠 No losing coins remembered."
            return ("🧠 <b>Losing coins the bot remembers</b>\n" + "\n".join(
                    f"• {html.escape(k)}: {v} losing trade{'s' if v > 1 else ''}" for k, v in sorted(n.items(), key=lambda x: -x[1]))
                    + "\n\nRemove one: /forget SYMBOL · remove everything: /forget all")
        every = norm(name) == "all"
        gone = [m for m in mem if every or norm(m["sym"]) == norm(name)]
        if not gone: return f"{html.escape(name)} is not in the learned patterns. See the list with /forget"
        st["memory"] = [] if every else [m for m in mem if norm(m["sym"]) != norm(name)]
        st["learn_log"] = [] if every else [x for x in st.get("learn_log", []) if norm(x.split(":")[0]) != norm(name)]
        _save(st)
    bad = sum(1 for m in gone if _lost(m))
    return (f"🧹 Removed {'everything' if every else html.escape(gone[0]['sym'])} from the learned patterns "
            f"({bad} losing, {len(gone) - bad} good trades).\nYour P&amp;L and history are not changed.")

def _summary(st):
    closed = st["closed"]
    wins = sum(1 for c in closed if c["pnl_sol"] > 0)
    total = sum(c["pnl_sol"] for c in closed)
    in_use = sum(o["sol_in"] for o in st["open"].values())
    return (f"📒 Wallet {_equity(st):.2f} SOL (start {START_BALANCE:g}) · free {st['cash']:.2f}\n"
            f"Closed {len(closed)} ({wins} win) · P&L {total:+.3f} SOL · "
            f"Open {len(st['open'])} using {in_use:.1f} SOL")

def _setup_name(tfs):
    t = " ".join(tfs)
    if "bleed dip" in t: return "Bleed dip on support"
    if "ladder" in t: return "Support ladder"
    if "scalp" in t: return "Scalp"
    if "trend pullback" in t: return "Trend pullback"
    if "pump" in t: return "Pump pullback"
    if "sudden" in t: return "Sudden drop"
    if "1h dip" in t:
        try: return "1h big drop >20%" if float(t.split("1h dip")[1].split("%")[0]) < -20 else "1h dip 10-20%"
        except Exception: return "1h dip"
    return "Support + oversold"

def by_setup(closed):
    rows = {}
    for c in closed:
        rows.setdefault(c.get("setup", "?"), []).append(c)
    out = []
    for name, rs in sorted(rows.items(), key=lambda x: -sum(c["pnl_sol"] for c in x[1])):
        w = sum(1 for c in rs if c["pnl_sol"] > 0)
        sl = sum(1 for c in rs if c.get("reason") == "SL")
        out.append(f"• {name}: {len(rs)} trades · win {w/len(rs)*100:.0f}% · SL {sl} · "
                   f"P&L {sum(c['pnl_sol'] for c in rs):+.3f} SOL")
    return out

# ---------- Realistic fills (price impact from pool liquidity + slippage) ----------
REALISTIC     = True    # True = fills include price impact and slippage, like a real Jupiter swap
SLIPPAGE_PCT  = 0.5     # extra slippage per buy and per sell (price moves while the swap confirms)

def _sol_usd(p):
    try:
        if (p.get("quoteToken") or {}).get("symbol", "").upper() in ("SOL", "WSOL"):
            return float(p["priceUsd"]) / float(p["priceNative"])
    except Exception: pass
    return None

def _impact(pos, sol):
    """Price impact (fraction) of trading `sol` SOL in this pool. Constant-product: size / half the liquidity."""
    liq, su = pos.get("liq"), pos.get("sol_usd")
    if not REALISTIC or not liq or not su: return 0.0
    return min(0.5, sol * su / (liq / 2))

def _sell_out(pos, price):
    """SOL received when selling the whole position at `price` (after impact, slippage and fee)."""
    val = pos["tokens"] * price
    cost = (_impact(pos, val) + SLIPPAGE_PCT / 100) if REALISTIC else 0.0
    return val * (1 - cost) * (1 - FEE_PCT / 100)

def _buy(pos, price, sol):
    cost = (_impact(pos, sol) + SLIPPAGE_PCT / 100) if REALISTIC else 0.0
    pos["impact_pct"] = round(cost * 100, 2)
    tokens = sol * (1 - FEE_PCT / 100) / (price * (1 + cost))
    pos["tokens"] += tokens; pos["sol_in"] += sol
    pos["avg"] = pos["sol_in"] / pos["tokens"]          # break-even price incl. fees
    pos["last_buy"] = price

WHY = []                    # (coin, reason it was not bought; None = bought), read by /why
_lock = threading.RLock()   # the scan and the fast price check both update the same file

def reset_wallet():
    """Start a fresh fake wallet. Old trades are kept in the backup folder; learned patterns are kept."""
    import shutil
    with _lock:
        st = _load()
        os.makedirs("backup", exist_ok=True)
        stamp = datetime.now(MYT).strftime("%Y%m%d-%H%M")
        for f in (STATE_FILE, "paper_history.csv"):
            if os.path.exists(f): shutil.copy(f, os.path.join("backup", f"{stamp}-{f}"))
        old = _equity(st); n = len(st["closed"]); opened = len(st["open"])
        new = {"open": {}, "closed": [], "cash": START_BALANCE}
        for k in ("memory", "learn_log", "learn_skips"):          # keep what the bot learned
            if k in st: new[k] = st[k]
        _save(new)
        return (f"♻️ <b>Paper wallet reset</b> to {START_BALANCE:g} SOL\n"
                f"Old wallet {old:.2f} SOL · {n} closed trades · {opened} open coins dropped\n"
                f"Old history saved in the backup folder ({stamp}). Learned patterns kept.")

def update(signals, prices, send, link, active=None):
    with _lock:
        return _update(signals, prices, send, link, active)

def _update(signals, prices, send, link, active=None):
    """signals: list of (pair, oversold_tfs). prices: {token: (price, pair)} for every coin we can see."""
    st = _load(); now = time.time()

    # 1) manage open positions
    for tok, pos in list(st["open"].items()):
        if tok not in prices: continue
        price, pair = prices[tok][0], prices[tok][1]
        if len(prices[tok]) > 2 and prices[tok][2]: pos["liq"] = prices[tok][2]
        if len(prices[tok]) > 3 and prices[tok][3]: pos["sol_usd"] = prices[tok][3]
        if len(prices[tok]) > 4 and prices[tok][4]: pos["mc"] = prices[tok][4]
        if price <= 0: continue
        pos["now"] = price
        gain = (price * (1 - FEE_PCT / 100) / pos["avg"] - 1) * 100
        pos["peak"] = max(pos.get("peak", -999), gain)
        hist = [x for x in pos.get("hist", []) if now - x[0] <= 330] + [[now, price]]
        pos["hist"] = hist                                  # prices of the last ~5 minutes
        if (RUNNER and not pos.get("runner") and gain >= RUNNER_START
                and price / min(x[1] for x in hist) - 1 >= RUNNER_JUMP / 100):
            pos["runner"] = True; pos["rpeak"] = gain
            sold = ""
            if RUNNER_HALF:                                # lock in part of the profit now, let the rest ride
                f = min(RUNNER_HALF, 95) / 100
                chunk = {**pos, "tokens": pos["tokens"] * f}
                got, cst = _sell_out(chunk, price), pos["sol_in"] * f
                pos["part"], pos["part_sol"], pos["part_gain"] = got - cst, cst, gain
                pos["tokens"] -= chunk["tokens"]; pos["sol_in"] -= cst; st["cash"] += got
                sold = f"\n💰 Sold {f * 100:.0f}% now: {got - cst:+.3f} SOL locked in. The rest rides."
            send(f"🚀 <b>SUDDEN PUMP</b> {html.escape(pos['sym'])}  {gain:+.1f}% · holding for the peak "
                 f"(sell {RUNNER_TRAIL:g}% below the top, never under +{RUNNER_FLOOR:g}%){sold}\n" + link(pair, tok))
        if RUNNER and pos.get("runner"):
            pos["rpeak"] = max(pos.get("rpeak", gain), gain)
            rp = pos["rpeak"]
            if RUNNER_TRAIL: floor = max(RUNNER_FLOOR, rp - RUNNER_TRAIL)
            else: floor = RUNNER_FLOOR if rp < RUNNER_TARGET else max(RUNNER_FLOOR, rp * (1 - RUNNER_GIVEBACK / 100))
            if (RUNNER_MAX and gain >= RUNNER_MAX) or gain <= floor:
                out = _sell_out(pos, price); last, part = gain, _sold_part(pos)[0]
                pnl, pos["sol_in"], gain = _final(pos, out, gain)
                st["cash"] += out
                st["closed"].append({"sym": pos["sym"], "sol_in": pos["sol_in"], "pnl_sol": pnl, "gain_pct": gain,
                                     "adds": pos["adds"], "opened": pos["opened"], "closed": now, "reason": "PUMP",
                                     "setup": pos.get("setup", "?"), "plan_pct": round(floor, 2), "peak_pct": round(rp, 2)})
                _remember(st, pos, pnl, st["closed"][-1].get("reason", ""))
                del st["open"][tok]
                if pnl < 0: st.setdefault("sl_block", {})[tok] = now   # price gapped down: don't re-buy for 12h
                send(f"🚀 <b>PAPER SELL (pump)</b> {html.escape(pos['sym'])}  {last:+.1f}% (planned {floor:+.1f}%, peak +{rp:.0f}%)\n"
                     + (f"First part {part:+.3f} SOL · last part {pnl - part:+.3f} SOL\n" if part else "") +
                     f"In {pos['sol_in']:.1f} SOL · P&L {pnl:+.3f} SOL · held {(now - pos['opened'])/3600:.1f}h\n"
                     f"{link(pair, tok)}\n{_summary(st)}")
            continue
        if pos.get("setup") == "Scalp":                    # scalp: fixed fast exits, no adds
            mins = (now - pos["opened"]) / 60
            why = ("TP" if gain >= SCALP_TP_PCT else "SL" if gain <= -SCALP_SL_PCT
                   else "TIME" if mins >= SCALP_MAX_MIN else None)
            if why:
                out = _sell_out(pos, price)
                pnl = out - pos["sol_in"]
                st["cash"] += out
                st["closed"].append({"sym": pos["sym"], "sol_in": pos["sol_in"], "pnl_sol": pnl, "gain_pct": gain,
                                     "adds": 0, "opened": pos["opened"], "closed": now, "reason": why, "setup": "Scalp"})
                _remember(st, pos, pnl, st["closed"][-1].get("reason", ""))
                del st["open"][tok]
                if why == "SL" or pnl < 0: st.setdefault("sl_block", {})[tok] = now
                icon = {"TP": "✅", "SL": "🛑", "TIME": "⏱"}[why]
                send(f"{icon} <b>SCALP {'SELL' if why != 'SL' else 'STOP LOSS'}</b> {html.escape(pos['sym'])}  "
                     f"{gain:+.1f}% · {mins:.0f} min\nP&L {pnl:+.3f} SOL\n{link(pair, tok)}\n{_summary(st)}")
            continue
        # sell at +TP_MAX, or after reaching +TP_MIN when price pulls back TP_TRAIL from its peak (still in profit)
        if TP_FIXED and TP_TRAIL_AFTER:                    # min +TP_MIN_PCT, then ride the pump
            if pos.get("tpk") is not None or gain >= TP_MIN_PCT:
                if pos.get("tpk") is None:
                    send(f"📈 <b>PAPER</b> {html.escape(pos['sym'])} hit +{gain:.1f}% · holding for more "
                         f"(sell {TP_TRAIL_AFTER:g}% below the peak, never under +{TP_MIN_PCT:g}%)\n{link(pair, tok)}")
                pos["tpk"] = max(pos.get("tpk") or gain, gain)
            sell = pos.get("tpk") is not None and gain <= max(TP_MIN_PCT, pos["tpk"] - TP_TRAIL_AFTER)
        elif TP_FIXED:
            sell = gain >= TP_MIN_PCT
        else:
            sell = gain >= TP_MAX_PCT or (pos["peak"] >= TP_MIN_PCT and 0 < gain <= pos["peak"] - TP_TRAIL_PCT)
        out = _sell_out(pos, price)
        mc_cut = bool(MC_CUT_USD and pos.get("mc") and pos["mc"] < MC_CUT_USD)
        zone_cut = bool(SUPPORT_BREAK_PCT and pos.get("zlo") and price < pos["zlo"] * (1 - SUPPORT_BREAK_PCT / 100))
        if pos.get("setup") == "Support ladder" and pos.get("zlo"):
            zone_cut = price < pos["zlo"] * (1 - LADDER_BREAK_PCT / 100)
        stop = (bool(STOP_LOSS_SOL) and out - pos["sol_in"] <= -STOP_LOSS_SOL) or mc_cut or zone_cut
        timeout = (not sell and not stop and TIME_LIMIT_H and now - pos["opened"] >= TIME_LIMIT_H * 3600
                   and out - pos["sol_in"] >= 0)
        if sell or stop or timeout:
            pnl, pos["sol_in"], gain = _final(pos, out, gain)
            st["cash"] += out
            st["closed"].append({"sym": pos["sym"], "sol_in": pos["sol_in"], "pnl_sol": pnl,
                                 "gain_pct": gain, "adds": pos["adds"], "opened": pos["opened"], "closed": now,
                                 "reason": "TP" if sell else "SL" if stop else "TIME", "setup": pos.get("setup", "?")})
            _remember(st, pos, pnl, st["closed"][-1].get("reason", ""))
            del st["open"][tok]
            if stop or pnl < 0: st.setdefault("sl_block", {})[tok] = now
            hrs = (now - pos["opened"]) / 3600
            title = ("✅ <b>PAPER SELL (TP)</b>" if sell
                     else f"🛑 <b>PAPER CUT LOSS (MC ${pos['mc']/1000:.0f}K, under ${MC_CUT_USD/1000:.0f}K)</b>" if stop and mc_cut
                     else f"🛑 <b>PAPER CUT LOSS (support ${pos['zlo']:.8g} broke)</b>" if stop and zone_cut
                     else "🛑 <b>PAPER STOP LOSS</b>" if stop
                     else f"⏱ <b>PAPER SELL (break-even after {TIME_LIMIT_H}h)</b>")
            send(f"{title} {html.escape(pos['sym'])}  {gain:+.1f}%\n"
                 f"In {pos['sol_in']:.1f} SOL ({pos['adds']} adds) · P&L {pnl:+.3f} SOL · held {hrs:.1f}h\n"
                 f"{link(pair, tok)}\n{_summary(st)}")
            continue
        drop = (price / pos["last_buy"] - 1) * 100
        still_active = active is None or tok in active        # no averaging down into a dead/rugged coin
        if pos.get("setup") == "Support ladder":              # adds only at its own support lines, never every -10%
            if pos.get("ladder") and price <= pos["ladder"][0] * 1.005 and still_active and st["cash"] >= ADD_SOL:
                line = pos["ladder"].pop(0)
                _buy(pos, price, ADD_SOL); pos["adds"] += 1; pos["peak"] = -999; st["cash"] -= ADD_SOL
                send(f"➕ <b>PAPER ADD</b> {html.escape(pos['sym'])}  at {'support 2' if pos['ladder'] else 'the final support'} ${line:.8g}\n"
                     f"{ADD_SOL:g} SOL · total in {pos['sol_in']:.1f} SOL · avg ${pos['avg']:.8g}\n"
                     f"Cut under ${pos['zlo'] * (1 - LADDER_BREAK_PCT / 100):.8g}\n{link(pair, tok)}")
            continue
        if drop <= -DCA_STEP_PCT and not still_active and not pos.get("warned_inactive"):
            pos["warned_inactive"] = True
            print(f"⏸ <b>PAPER</b> {html.escape(pos['sym'])} no longer active (low volume/liquidity) · "
                 f"no more adds, waiting for TP or stop loss")
        if drop <= -DCA_STEP_PCT and still_active and pos["adds"] < MAX_ADDS and st["cash"] >= ADD_SOL:
            _buy(pos, price, ADD_SOL); pos["adds"] += 1; pos["peak"] = -999
            st["cash"] -= ADD_SOL
            send(f"➕ <b>PAPER ADD</b> {html.escape(pos['sym'])}  {drop:.1f}% from last buy\n"
                 f"Add #{pos['adds']} · {ADD_SOL} SOL · total in {pos['sol_in']:.1f} SOL\n"
                 f"New avg (break-even) ${pos['avg']:.8g} · now ${price:.8g}\n"
                 f"{link(pair, tok)}")

    # 2) new entries (stop for the day once the daily target is reached)
    today0 = datetime.now(MYT).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    today_pnl = sum(c["pnl_sol"] for c in st["closed"] if c["closed"] >= today0)
    day = datetime.now(MYT).strftime("%Y-%m-%d")
    if DAILY_TARGET_SOL and (today_pnl >= DAILY_TARGET_SOL or st.get("target_day") == day):   # once hit, stay locked all day
        if st.get("target_day") != day:
            st["target_day"] = day
            send(f"🎯 <b>DAILY TARGET HIT</b>  +{today_pnl:.3f} SOL today (target {DAILY_TARGET_SOL:g})\n"
                 f"No new coins until tomorrow 12am. Open coins are still managed (TP / add / stop loss).\n"
                 f"{_summary(st)}")
        WHY.extend((x[0]["baseToken"]["symbol"], "daily target reached") for x in signals)
        signals = []
    if DAILY_LOSS_LIMIT_SOL and today_pnl <= -DAILY_LOSS_LIMIT_SOL:
        if st.get("loss_day") != day:
            st["loss_day"] = day
            send(f"⛔ <b>DAILY LOSS LIMIT HIT</b>  {today_pnl:+.3f} SOL today (limit -{DAILY_LOSS_LIMIT_SOL:g})\n"
                 f"No new coins until tomorrow 12am. Open coins are still managed.\n{_summary(st)}")
        WHY.extend((x[0]["baseToken"]["symbol"], "daily loss limit reached") for x in signals)
        signals = []
    blocks = {t: ts for t, ts in st.get("sl_block", {}).items() if now - ts < SL_COOLDOWN_H * 3600}
    st["sl_block"] = blocks
    rank = lambda sig: PRIORITY.index(_setup_name(sig[1])) if _setup_name(sig[1]) in PRIORITY else 99
    signals = sorted(signals, key=rank)
    for sig in signals:
        p, tfs = sig[0], sig[1]
        zone = sig[2] if len(sig) > 2 else None
        tok = p["baseToken"]["address"]
        no = lambda why: WHY.append((p["baseToken"]["symbol"], why))
        if tok in st["open"]: continue
        if len(st["open"]) >= MAX_OPEN: no(f"already holding the max {MAX_OPEN} coins"); continue
        if len(tfs) < MIN_OS_TFS: no("not enough timeframes oversold"); continue
        if tok in blocks: no(f"lost on it recently: {SL_COOLDOWN_H - (now - blocks[tok]) / 3600:.1f}h left"); continue                            # lost money on this coin recently
        fp = sig[3] if len(sig) > 3 else None
        why_bad = _looks_bad(st, fp)
        if why_bad:                                           # learned: this chart looks like past losers
            st["learn_skips"] = st.get("learn_skips", 0) + 1
            st.setdefault("learn_log", []).append(f"{p['baseToken']['symbol']}: {why_bad}")
            st["learn_log"] = st["learn_log"][-20:]
            no(f"learning filter: {why_bad}")
            print(f"LEARN FILTER skipped {p['baseToken']['symbol']}: {why_bad}")
            continue
        size = SCALP_SOL if _setup_name(tfs) == "Scalp" else ENTRY_SOL
        if st["cash"] - size < RESERVE_SOL: no("not enough free SOL above the reserve"); continue         # keep the reserve for averaging down
        price = float(p.get("priceUsd") or 0)
        if price <= 0: continue
        pos = {"sym": p["baseToken"]["symbol"], "pair": p["pairAddress"], "tokens": 0.0, "sol_in": 0.0,
               "avg": 0.0, "last_buy": price, "adds": 0, "opened": now, "peak": -999,
               "setup": _setup_name(tfs), "fp": fp,
               "zlo": zone["low"] if zone and _setup_name(tfs) == "Support + oversold" else None,
               "liq": (p.get("liquidity") or {}).get("usd"), "sol_usd": _sol_usd(p)}
        if pos["setup"] == "Support ladder":
            pos["ladder"] = list(zone["ladder"]); pos["zlo"] = pos["ladder"][-1]
        _buy(pos, price, size)
        st["cash"] -= size
        st["open"][tok] = pos
        WHY.append((pos["sym"], None))
        rules = (f"TP +{SCALP_TP_PCT}% · SL −{SCALP_SL_PCT}% · max {SCALP_MAX_MIN} min · no adds" if size == SCALP_SOL and pos["setup"] == "Scalp"
                 else (f"TP +{TP_MIN_PCT}% (sudden pump +{RUNNER_START}%: no limit)" if TP_FIXED else f"TP +{TP_MIN_PCT}–{TP_MAX_PCT}%")
                      + f" · add every −{DCA_STEP_PCT}% · "
                      + (f"SL −{STOP_LOSS_SOL:g} SOL" if STOP_LOSS_SOL else f"cut if MC under ${MC_CUT_USD/1000:.0f}K"))
        if pos["setup"] == "Support ladder":
            rules = (f"TP +{TP_MIN_PCT}% · buy again at " + " and ".join(f"${x:.8g}" for x in pos["ladder"])
                     + f" · cut under ${pos['zlo'] * (1 - LADDER_BREAK_PCT / 100):.8g}")
        title = "⚡ <b>SCALP BUY</b>" if pos["setup"] == "Scalp" else "🧪 <b>PAPER BUY</b>"
        send(f"{title} {html.escape(pos['sym'])}  {size:g} SOL @ ${price:.8g}"
             + (f" (impact+slip {pos.get('impact_pct', 0):.1f}%)" if REALISTIC else "") + "\n"
             f"{('📍 Support $%.8g–$%.8g · ' % (zone['low'], zone['high'])) if zone else ''}Reason: {' + '.join(tfs)} · {rules}\n"
             f"{link(p['pairAddress'], tok)}\n{_summary(st)}")

    _save(st)
    return st
