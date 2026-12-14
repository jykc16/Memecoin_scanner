# Paper trading (no real money). Uses real DexScreener prices.
# Rules: buy ENTRY_SOL on an oversold signal; add ADD_SOL every time price drops
# DCA_STEP_PCT below the last buy; sell everything when price is TP_MIN_PCT..TP_MAX_PCT
# above the AVERAGE price (trailing between them). No stop loss.
import json, time, html

ENTRY_SOL     = 0.5     # first buy
ADD_SOL       = 0.5     # each average-down buy
DCA_STEP_PCT  = 10      # add again after every 10% drop from the last buy price
MAX_ADDS      = 5       # max average-down buys per coin (total = 0.5 + 5 x 0.5 = 3 SOL)
TP_MIN_PCT    = 5       # take-profit zone starts at +5% over average price
TP_MAX_PCT    = 10      # always sell at +10%
TP_TRAIL_PCT  = 2       # inside the zone, sell if price falls 2% from its peak
MAX_OPEN      = 5       # max coins held at the same time
MIN_OS_TFS    = 1       # how many timeframes must be oversold to buy (1 = any of 5m/15m/1h)
FEE_PCT       = 1.0     # assumed fee + slippage per buy and per sell
STATE_FILE    = "paper_trades.json"

def _load():
    try: return json.load(open(STATE_FILE))
    except Exception: return {"open": {}, "closed": []}

def _save(st):
    json.dump(st, open(STATE_FILE, "w"), indent=1)

def _summary(st):
    closed = st["closed"]
    wins = sum(1 for c in closed if c["pnl_sol"] > 0)
    total = sum(c["pnl_sol"] for c in closed)
    in_use = sum(o["sol_in"] for o in st["open"].values())
    return (f"📒 Closed {len(closed)} ({wins} win) · P&L {total:+.3f} SOL · "
            f"Open {len(st['open'])} using {in_use:.1f} SOL")

def _buy(pos, price, sol):
    tokens = sol * (1 - FEE_PCT / 100) / price
    pos["tokens"] += tokens; pos["sol_in"] += sol
    pos["avg"] = pos["sol_in"] / pos["tokens"]          # break-even price incl. fees
    pos["last_buy"] = price

def update(signals, prices, send, link):
    """signals: list of (pair, oversold_tfs). prices: {token: (price, pair)} for every coin we can see."""
    st = _load(); now = time.time()

    # 1) manage open positions
    for tok, pos in list(st["open"].items()):
        if tok not in prices: continue
        price, pair = prices[tok]
        if price <= 0: continue
        gain = (price * (1 - FEE_PCT / 100) / pos["avg"] - 1) * 100
        pos["peak"] = max(pos.get("peak", -999), gain)
        # sell at +TP_MAX, or after reaching +TP_MIN when price pulls back TP_TRAIL from its peak (still in profit)
        sell = gain >= TP_MAX_PCT or (pos["peak"] >= TP_MIN_PCT and 0 < gain <= pos["peak"] - TP_TRAIL_PCT)
        if sell:
            out = pos["tokens"] * price * (1 - FEE_PCT / 100)
            pnl = out - pos["sol_in"]
            st["closed"].append({"sym": pos["sym"], "sol_in": pos["sol_in"], "pnl_sol": pnl,
                                 "gain_pct": gain, "adds": pos["adds"], "opened": pos["opened"], "closed": now})
            del st["open"][tok]
            hrs = (now - pos["opened"]) / 3600
            send(f"✅ <b>PAPER SELL</b> {html.escape(pos['sym'])}  {gain:+.1f}%\n"
                 f"In {pos['sol_in']:.1f} SOL ({pos['adds']} adds) · P&L {pnl:+.3f} SOL · held {hrs:.1f}h\n"
                 f"{link(pair, tok)}\n{_summary(st)}")
            continue
        drop = (price / pos["last_buy"] - 1) * 100
        if drop <= -DCA_STEP_PCT and pos["adds"] < MAX_ADDS:
            _buy(pos, price, ADD_SOL); pos["adds"] += 1; pos["peak"] = -999
            send(f"➕ <b>PAPER ADD</b> {html.escape(pos['sym'])}  {drop:.1f}% from last buy\n"
                 f"Add #{pos['adds']} · {ADD_SOL} SOL · total in {pos['sol_in']:.1f} SOL\n"
                 f"New avg (break-even) ${pos['avg']:.8g} · now ${price:.8g}\n"
                 f"{link(pair, tok)}")

    # 2) new entries
    for p, tfs in signals:
        tok = p["baseToken"]["address"]
        if tok in st["open"] or len(st["open"]) >= MAX_OPEN or len(tfs) < MIN_OS_TFS: continue
        price = float(p.get("priceUsd") or 0)
        if price <= 0: continue
        pos = {"sym": p["baseToken"]["symbol"], "pair": p["pairAddress"], "tokens": 0.0, "sol_in": 0.0,
               "avg": 0.0, "last_buy": price, "adds": 0, "opened": now, "peak": -999}
        _buy(pos, price, ENTRY_SOL)
        st["open"][tok] = pos
        send(f"🧪 <b>PAPER BUY</b> {html.escape(pos['sym'])}  {ENTRY_SOL} SOL @ ${price:.8g}\n"
             f"Oversold: {' + '.join(tfs)} · TP +{TP_MIN_PCT}–{TP_MAX_PCT}% · add every −{DCA_STEP_PCT}%\n"
             f"{link(p['pairAddress'], tok)}\n{_summary(st)}")

    _save(st)
    return st
