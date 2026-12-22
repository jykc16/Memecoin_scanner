# Grid / range scalping backtest on 1-minute candles.
# Idea: when a coin moves sideways in a tight range, buy near the bottom of the range and sell a few % higher.
# Run: double-click run_grid_test.bat, or type /gridtest in Telegram.
import os, time, pickle, itertools
import pandas as pd
import scanner as s
import backtest as bt

SIZE_SOL     = 0.5     # each scalp buy
FEE_PCT      = 0.3     # DEX fee per buy and per sell
LOOK_MIN     = 60      # range = high/low of the last 60 one-minute candles
MAX_WIDTH    = 12      # skip ranges wider than 12% (not sideways)
BUY_ZONE     = 0.25    # buy when price is in the bottom 25% of the range
MAX_HOLD_MIN = 60      # sell whatever the result after 60 minutes
COOLDOWN_MIN = 60      # after a stop, wait 60 minutes before scalping that coin again
PAGES        = 3       # 3 x 1000 one-minute candles = about 2 days per coin
CACHE_HOURS  = 24

# Settings to compare: every mix of these is tested
TP_TESTS     = [2, 3, 4]     # sell at +X% above the buy price (round-trip costs are about 1-1.6%)
WIDTH_TESTS  = [3, 5, 7]     # range must be at least X% wide
STOP_TESTS   = [2, 4]        # stop if price falls X% below the range bottom
SHOW_TOP     = 8             # best 8 settings shown for each fill type
SLIP_TESTS   = [("paper (fees only)", 0.0), ("realistic (0.5% slip)", 0.5), ("good fills (0.2% slip)", 0.2)]

def candles_1m(pool):
    out, before = [], None
    for _ in range(PAGES):
        p = {"aggregate": 1, "limit": 1000, "currency": "usd"}
        if before: p["before_timestamp"] = before
        j = s.gt_get(f"/networks/solana/pools/{pool}/ohlcv/minute", p)
        rows = ((j.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        if not rows: break
        out += rows; before = int(min(r[0] for r in rows))
        if len(rows) < 1000: break
    if not out: return None
    df = pd.DataFrame(out, columns=["t", "o", "h", "l", "c", "v"]).astype(float)
    df = df.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    return df.iloc[:-1]

def load():
    if os.path.exists("grid_cache.pkl"):
        try:
            ts, data = pickle.load(open("grid_cache.pkl", "rb"))
            if time.time() - ts < CACHE_HOURS * 3600 and data:
                print(f"Using cached 1m candles ({len(data)} coins). Delete grid_cache.pkl for fresh data.\n")
                return data
        except Exception: pass
    coins = bt.universe(); data = []
    print(f"Downloading 1-minute candles for {len(coins)} coins (about 7 sec each)...")
    for n, p in enumerate(coins, 1):
        sym = p["baseToken"]["symbol"]
        try: df = candles_1m(p["pairAddress"])
        except Exception as e: df = None; print(" ", sym, "error", e)
        ok = df is not None and len(df) >= 300
        print(f"{n:>2}. {sym:<12} {len(df) if df is not None else 0} candles {'ok' if ok else 'skipped'}")
        if ok:
            hi = df["h"].rolling(LOOK_MIN).max().shift(1); lo = df["l"].rolling(LOOK_MIN).min().shift(1)
            hi2 = df["h"].rolling(LOOK_MIN).max().shift(LOOK_MIN + 1); lo2 = df["l"].rolling(LOOK_MIN).min().shift(LOOK_MIN + 1)
            data.append((sym, (p.get("liquidity") or {}).get("usd") or bt.ASSUMED_LIQ,
                         df[["t", "o", "h", "l", "c"]].values, hi.values, lo.values, hi2.values, lo2.values))
    pickle.dump((time.time(), data), open("grid_cache.pkl", "wb"))
    return data

def run_coin(c, tp, wmin, stop, slip, sol_usd):
    sym, liq, a, hi, lo, hi2, lo2 = c
    fee = FEE_PCT / 100
    cost = min(0.5, SIZE_SOL * sol_usd / (liq / 2)) + slip / 100
    res = []; pos = None; wait = 0
    for i in range(2 * LOOK_MIN + 2, len(a)):
        t, o, h, l, cl = a[i]
        if pos:
            px0, r_lo, t0 = pos; fill = None
            stop_px = r_lo * (1 - stop / 100)
            if l <= stop_px: fill, kind = min(o, stop_px), "stop"
            elif h >= px0 * (1 + tp / 100): fill, kind = px0 * (1 + tp / 100), "tp"
            elif t - t0 >= MAX_HOLD_MIN * 60: fill, kind = cl, "time"
            if fill:
                tokens = SIZE_SOL * (1 - fee) / (px0 * (1 + cost))
                pnl = tokens * fill * (1 - cost) * (1 - fee) - SIZE_SOL
                res.append((pnl, kind)); pos = None
                if kind == "stop": wait = t + COOLDOWN_MIN * 60
            continue
        if t < wait: continue
        H, L, H2, L2 = hi[i], lo[i], hi2[i], lo2[i]
        if not (H > 0 and L > 0 and H2 > 0 and L2 > 0): continue
        width = (H / L - 1) * 100
        if width < wmin or width > MAX_WIDTH: continue
        if H2 > H * 1.03 or L2 < L * 0.97: continue          # the hour before was inside the same range = sideways
        if L <= cl <= L + BUY_ZONE * (H - L) and cl * (1 + tp / 100) < H * 1.01:
            pos = (cl, L, t)
    return res

def main(report=print):
    t0 = time.time()
    data = load()
    if not data: report("No coins with 1-minute candles."); return
    su = bt.sol_price()
    hours = sum((c[2][-1][0] - c[2][0][0]) / 3600 for c in data) / len(data)
    lines = [f"GRID SCALP TEST · {len(data)} coins · about {hours:.0f}h of 1m candles each · {SIZE_SOL:g} SOL per buy · "
             f"fee {FEE_PCT}% · SOL ${su:.0f}", ""]
    best = {}
    for label, slip in SLIP_TESTS:
        lines.append(f"== {label} ==")
        lines.append(f"{'TP%':>4}{'width':>6}{'stop':>5}{'trades':>7}{'win%':>6}{'stops':>6}{'P&L SOL':>9}{'worst':>7}")
        rows = []
        for tp, wmin, stop in itertools.product(TP_TESTS, WIDTH_TESTS, STOP_TESTS):
            r = [x for c in data for x in run_coin(c, tp, wmin, stop, slip, su)]
            n = len(r); w = sum(1 for p, _ in r if p > 0)
            tot = sum(p for p, _ in r); st = sum(1 for _, k in r if k == "stop")
            worst = min([p for p, _ in r], default=0)
            rows.append((tot, tp, wmin, stop, n, w, st, worst))
        for tot, tp, wmin, stop, n, w, st, worst in sorted(rows, reverse=True)[:SHOW_TOP]:
            lines.append(f"{tp:>4g}{wmin:>5g}%{stop:>4g}%{n:>7}{w/max(1,n)*100:>5.0f}%{st:>6}{tot:>+9.2f}{worst:>+7.2f}")
        best[label] = rows and max(rows)
        lines.append("")
    b = best.get(SLIP_TESTS[1][0])
    if b and b[0] > 0:
        lines.append(f"⭐ Best realistic: TP {b[1]:g}% · range ≥{b[2]:g}% · stop {b[3]:g}% → {b[0]:+.2f} SOL, "
                     f"{b[5]/max(1,b[4])*100:.0f}% win, {b[4]} trades")
    else:
        lines.append("❌ No setting made a profit with realistic fills. Grid scalping doesn't beat the fees on these coins.")
    lines.append(f"Took {(time.time()-t0)/60:.1f} min")
    report("\n".join(lines))

if __name__ == "__main__":
    main()
    input("\nPress Enter to close...")


# ================= LOT GRID: small buys every -X%, each buy sells at +Y% from its own price =================
# Start with one small buy. Every time price falls STEP% below the last buy, buy another small lot.
# Each lot sells on its own when price is TP% above that lot's buy price. When all lots are sold, start again.
# Lots still held at the end are counted at the last price (that is where the hidden losses are).
LOT_TESTS = [  # (how it sells, size SOL, step %, TP %, max lots)
    # each = every lot sells alone at +TP% over its own price · all = everything sells together at +TP% over the average
    # Step test: same rules as the grid paper bot, max 1 SOL per coin (10 x 0.1), only the step changes
    ("all", 0.1, 2, 8, 10), ("all", 0.1, 3, 8, 10), ("all", 0.1, 4, 8, 10),
    ("all", 0.1, 5, 8, 10), ("all", 0.1, 7, 8, 10), ("all", 0.1, 10, 8, 10),
    ("each", 0.1, 5, 8, 10), ("each", 0.1, 10, 8, 10),
]

def run_all(c, size, step, tp, maxlots, slip, sol_usd):
    """Average down with small lots, then sell everything together at +TP% over the average price."""
    sym, liq, a, *_ = c
    fee = FEE_PCT / 100
    def cost(sol): return min(0.5, sol * sol_usd / (liq / 2)) + slip / 100
    sold, last, tb, n, tok, peak = [], None, 0, 0, 0.0, 0
    def out(px): v = tok * px; return v * (1 - cost(v)) * (1 - fee)
    for t, o, h, l, cl in a:
        if n and tb < t:                     # not in a candle where it also bought
            px = (n * size / tok) * (1 + tp / 100)
            if h >= px: sold.append(out(px) - n * size); n, tok, last = 0, 0.0, None
        if last is None:
            last, tb, n = cl, t, 1; tok = size * (1 - fee) / (cl * (1 + cost(size)))
        else:
            while n < maxlots and l <= last * (1 - step / 100):
                last *= 1 - step / 100; n += 1; tb = t
                tok += size * (1 - fee) / (last * (1 + cost(size)))
        peak = max(peak, n)
    return sold, (out(a[-1][4]) - n * size if n else 0), n, peak

def run_lots(c, size, step, tp, maxlots, slip, sol_usd):
    sym, liq, a, *_ = c
    fee = FEE_PCT / 100
    cost = min(0.5, size * sol_usd / (liq / 2)) + slip / 100
    lots, sold, last = [], [], None          # lots: (buy price, candle time)
    peak_lots = 0
    for t, o, h, l, cl in a:
        keep = []
        for px, tb in lots:                  # sell any lot that reached +TP% (not in the candle it was bought)
            if tb < t and h >= px * (1 + tp / 100):
                sp = px * (1 + tp / 100)
                sold.append(size * ((sp * (1 - cost) * (1 - fee)) / (px * (1 + cost)) * (1 - fee) - 1))
            else: keep.append((px, tb))
        lots = keep
        if not lots: last = None
        if last is None:                     # start (or restart) the grid with one lot at this price
            lots.append((cl, t)); last = cl
            peak_lots = max(peak_lots, 1)
            continue                         # bought at this candle's close: its low already happened, so no adds yet
        while len(lots) < maxlots and l <= last * (1 - step / 100):
            last *= 1 - step / 100; lots.append((last, t))
        peak_lots = max(peak_lots, len(lots))
    end = a[-1][4]
    held = sum(size * ((end * (1 - cost) * (1 - fee)) / (px * (1 + cost)) * (1 - fee) - 1) for px, _ in lots)
    return sold, held, len(lots), peak_lots

def lot_main(report=print):
    t0 = time.time()
    data = load()
    if not data: report("No coins with 1-minute candles."); return
    su = bt.sol_price()
    hours = sum((c[2][-1][0] - c[2][0][0]) / 3600 for c in data) / len(data)
    lines = [f"LOT GRID TEST · {len(data)} coins · about {hours:.0f}h of 1m candles · max {LOT_TESTS[0][4]} lots per coin", ""]
    for label, slip in SLIP_TESTS[1:2] + SLIP_TESTS[:1]:
        lines.append(f"== {label} ==")
        lines.append(f"{'sell':<5}{'lot':>4}{'step':>5}{'TP':>4}{'sells':>6}{'sold P&L':>9}{'held P&L':>9}{'TOTAL':>8}{'stuck':>6}{'need':>6}")
        for how, size, step, tp, mx in LOT_TESTS:
            sold, held, stuck, peak, need = [], 0, 0, 0, 0
            for c in data:
                s_, h_, n_, p_ = (run_all if how == 'all' else run_lots)(c, size, step, tp, mx, slip, su)
                sold += s_; held += h_; stuck += n_; peak = max(peak, p_); need += p_ * size
            tot = sum(sold) + held
            lines.append(f"{how:<5}{size:>4g}{step:>4g}%{tp:>3g}%{len(sold):>6}{sum(sold):>+9.2f}{held:>+9.2f}{tot:>+8.2f}{stuck*size:>6.1f}{need:>6.1f}")
        lines.append("")
    lines.append("sell each = every lot alone at +TP% · sell all = everything together at +TP% over the average")
    lines.append("sold P&L = profit from lots that hit TP · held P&L = lots still open at the end, at the last price")
    lines.append("stuck = SOL still in open lots at the end · need = SOL needed if every coin's grid hit its worst point")
    lines.append(f"Took {(time.time()-t0)/60:.1f} min")
    report("\n".join(lines))


# ================= ONE-COIN GRID: the whole wallet on one coin, many small layers (/onegrid) =================
# Each layer buys when price falls to it and sells one gap higher. When every layer is sold, the grid moves up.
# Every coin is tested on its own, as if it was the only coin you picked. No stop loss.
ONE_TESTS = [  # (SOL per layer, gap %, layers)
    (0.633, 3.5, 15), (0.475, 2.25, 20), (0.38, 1.75, 25), (0.475, 5, 20), (0.475, 8, 20),
]
BIG_COINS = ["EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",   # WIF
             "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",   # BONK
             "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"]   # POPCAT

def seen_tokens():
    """Coins the bots signalled or traded before, including ones that crashed since. A fairer test than today's trending list."""
    import json, glob, re
    out = {"9pxxZhzPLxn8ANm5oYd5zeMMBnW6K6uLWqHTTwGCpump", "ZEZr9GMaP65S7a4mYMmVgxJaQGtkdpxEW4hp3UQpump",    # INSTAR, PEARL
           "FeR8VBqNRSUD5NtXAj2n3j1dAHkZHfyDktKuLXD4pump", "A18VntAwxRJnEoa4mgwoBxFrLcnBmL3WHZcpB5Zspump",    # jellyjelly, BANTHROPIC
           "jnBQ9iMRbJDWWTTXQYGy6tsDMb3pqkrvtnC8xMjSRAY", "AGaMrsHMrdAJ6ZdFLQirUtFidMzAL8qufVfaDqnTpump"}     # CLANKER, RATTLE
    for f in (glob.glob("*.json") + glob.glob(os.path.join("backup", "*.json"))):
        if "settings" in f: continue
        try: txt = open(f, encoding="utf-8").read()
        except Exception: continue
        if len(txt) < 5_000_000: out |= set(re.findall(r'"([1-9A-HJ-NP-Za-km-z]{32,44})(?=[":])', txt))
    return out - {"So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"}   # not SOL / USDC

def one_load():
    if os.path.exists("onegrid_cache.pkl"):
        try:
            ts, data = pickle.load(open("onegrid_cache.pkl", "rb"))
            if time.time() - ts < CACHE_HOURS * 3600 and data: return data
        except Exception: pass
    now = {p["baseToken"]["address"]: p for p in bt.universe()}
    toks = list(dict.fromkeys(BIG_COINS + sorted(seen_tokens()) + list(now)))
    best = {}
    for i in range(0, len(toks), 30):
        for p in s.ds_get(f"{s.DS}/tokens/v1/solana/{','.join(toks[i:i+30])}") or []:
            k = p["baseToken"]["address"]; vol = (p.get("volume") or {}).get("h24") or 0
            if k not in toks or (p.get("quoteToken") or {}).get("symbol") not in ("SOL", "WSOL", "USDC"): continue
            if k not in BIG_COINS and p.get("dexId") not in s.DEXES: continue
            if k not in best or vol > ((best[k].get("volume") or {}).get("h24") or 0): best[k] = p
    seen, data = seen_tokens(), []
    print(f"Downloading 5-minute candles for {len(best)} coins...")
    for n, (k, p) in enumerate(best.items(), 1):
        try: d = bt.ohlcv(p["pairAddress"], "minute", 5)
        except Exception as e: print(" ", p["baseToken"]["symbol"], "error", e); continue
        born = (p.get("pairCreatedAt") or 0) / 1000
        d = d[d["t"] >= born + 24 * 3600]              # the bot never buys coins younger than 24h
        grp = "big" if k in BIG_COINS else "seen" if k in seen else "now"
        print(f"{n:>3}. {p['baseToken']['symbol']:<12} {len(d)} candles ({grp})")
        if len(d) >= 100:
            data.append((p["baseToken"]["symbol"].strip(), grp, (p.get("liquidity") or {}).get("usd") or 0,
                         d[["t", "o", "h", "l", "c"]].values))
    pickle.dump((time.time(), data), open("onegrid_cache.pkl", "wb"))
    return data

def run_one(a, liq, size, gap, layers, slip, sol_usd):
    fee = FEE_PCT / 100; g = gap / 100
    cost = min(0.5, size * sol_usd / (max(liq, s.MIN_LIQ) / 2)) + slip / 100
    val = lambda sp, bp: size * (sp * (1 - cost) * (1 - fee) / (bp * (1 + cost)) * (1 - fee) - 1)
    top, held, pnl, sells = a[0][4], {0: a[0][0]}, 0.0, 0       # held: {layer: time bought}
    for t, o, h, l, c in a[1:]:
        sold = set()
        for k in list(held):
            bp = top * (1 - g) ** k
            if h >= bp / (1 - g): pnl += val(bp / (1 - g), bp); sells += 1; del held[k]; sold.add(k)
        if not held: top, held = c, {0: t}; continue            # all sold: restart at this candle's close
        for k in range(layers):
            if k not in held and k not in sold and l <= top * (1 - g) ** k <= max(o, h): held[k] = t
    return pnl, sum(val(a[-1][4], top * (1 - g) ** k) for k in held), sells

def one_main(report=print):
    import statistics as st
    t0 = time.time(); data = one_load()
    if not data: report("No coins with candles."); return
    su = bt.sol_price()
    L = [f"ONE-COIN GRID · {len(data)} coins, each tested alone · up to 3.5 days · no stop loss · realistic fills"]
    names = {"seen": "COINS THE BOT SAW BEFORE (crashed ones included)", "now": "TRENDING NOW (looks better than reality)",
             "big": "BIG COINS"}
    for grp in ("seen", "now", "big"):
        X = [x for x in data if x[1] == grp]
        if not X: continue
        L += ["", f"== {names[grp]}: {len(X)} ==", f"{'lot':>5}{'gap':>6}{'lay':>4}{'avg':>7}{'mid':>7}{'won':>7}{'worst':>7}"]
        for size, gap, n in ONE_TESTS:
            r = {f"{i}{x[0]}": sum(run_one(x[3], x[2], size, gap, n, 0.5 if grp != "big" else 0.2, su)[:2]) for i, x in enumerate(X)}
            v = list(r.values())
            L.append(f"{size:>5.2f}{gap:>5g}%{n:>4}{st.mean(v):>+7.2f}{st.median(v):>+7.2f}{str(sum(q > 0 for q in v)) + '/' + str(len(v)):>7}{min(v):>+7.2f}")
    L += ["", "avg = average SOL result per coin · mid = the typical coin · won = coins that ended in profit",
          "worst = the worst single coin. Coins still held count at the last price.", f"Took {(time.time()-t0)/60:.1f} min"]
    report("\n".join(L))
