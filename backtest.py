# ============================================================================
#  BACKTEST - test buy setups on real recent candles (GeckoTerminal)
#  Run:  double-click run_backtest.bat   (or: python backtest.py)
#
#  1) Choose which setups to test in SETUPS below (put # in front to skip one)
#  2) Change the trade rules in RULES if you want to compare (e.g. MAX_ADDS 2 vs 5)
# ============================================================================
SETUPS = [
    "SUPPORT_UPTREND",   # Support + 5m oversold + uptrend (EMA21 > EMA50)
    "DIP_SMALL",         # 1h drop 5-10%, uptrend only (EMA21 above EMA50, EMA50 rising)
    "LADDER",            # Support ladder: buy at support 1, 2 and the final one, cut 3% under the final
    "SUPPORT_RETEST",    # pumped above an old high, pulled back to it (now support), 5m oversold. Cut if it breaks
    "SUPPORT_BACKUP",    # Support + 5m oversold + another support below (CURRENT bot)
    "SUPPORT_PLAIN",     # Support + 5m oversold, no extra filter (original)
    "PUMP_PULLBACK",     # Pumped +30% in 6h, pulled back 38-62% (CURRENT bot)
    "TREND_PULLBACK",    # Ran +50% in 24h, pulled back 12-55% onto support with support below (NEW)
    "DIP_1H",            # 1h drop 10-20% with uptrend or support
    "BIG_DROP_1H",       # 1h drop more than 20%, at support only
    "SUDDEN_DROP",       # -10% in about 15 min with uptrend or support
    "SCALP",             # 5m volume breakout, TP +4% / SL -3% / 30 min, no adds
    "BLEED_SUPPORT",     # bleeding coin, 5m oversold, on support with another support below (NEW)
]

RULES = {
    "ENTRY_SOL": 1.0,    # first buy
    "ADD_SOL":   1.0,    # each average-down buy
    "MAX_ADDS":  5,      # max adds per coin (try 2 to compare)
    "STEP_PCT":  10,     # add after every -10% from the last buy
    "TP_FIXED":  True,   # True = sell at +TP_MIN right away (False = trailing +5..+10%)
    "TP_MIN":    5,      # take-profit +5%
    "TP_MAX":    10,     # always sell at +10%
    "TRAIL":     2,      # inside the zone, sell after a 2% pullback from the peak
    "SL_SOL":    0,      # SOL stop loss per coin (0 = off)
    "MC_CUT":    100000, # cut loss when the coin's market cap falls below this (0 = off)
    "FEE_PCT":   0.3,    # fee + slippage per buy and per sell
    "COOLDOWN_H": 12,    # no re-buy for 12h after a stop loss
}
# Sudden pump mode (same as paper.py): jump 8%+ in ~5 min while at +10% -> let it run (MAX 0 = no limit)
RUNNER = {"JUMP": 6, "START": 5, "MAX": 0, "TARGET": 30, "FLOOR": 5, "GIVEBACK": 25}   # same as the live bot
SCALP_RULES = {"SIZE": 1.0, "TP": 4, "SL": 3, "MAX_MIN": 30}

# ---- Full wallet test: replays the real bot (10 SOL wallet, 4 coins max, 6 SOL reserve,
#      daily target, daily loss limit) on all coins together, once per value below ----
WALLET_TEST       = True
WALLET_SETUPS     = ["SUDDEN_DROP", "DIP_1H", "PUMP_PULLBACK", "TREND_PULLBACK", "SUPPORT_UPTREND"]   # setups the bot uses now
DAILY_LOSS_TESTS  = [0]          # daily loss limits to compare (SOL); 0 = off. e.g. [0, 1.0, 2.0]
SL_TESTS          = [None]       # (kept for old settings; risk profiles below decide the stop loss)

# ---- Risk profiles to compare: how much to add, and when to cut ----
# MAX_ADDS = adds per coin · STEP_PCT = add after every -X% from the last buy
# CUT_PCT  = cut if price falls X% below the FIRST buy (0 = off) · SL_SOL = cut at -X SOL (0 = off)
# MC_CUT   = cut if market cap falls below this USD (0 = off)
# COOL_LOSS = no re-buy for 12h after ANY losing trade (live bot since 20 Dec 2026; False = only after a stop loss)
# PUMP: OFF = sell at +5% even in a sudden pump · GAP = pump exits filled X% worse than the rule (live ones slipped a lot)
_BASE = {"MAX_ADDS": 5, "STEP_PCT": 10, "CUT_PCT": 0, "SL_SOL": 2.0, "MC_CUT": 0, "TIME_EXIT_H": 12,
         "PUMP": {"TRAIL": 3, "FLOOR": 5}, "MAX_SW6h": 80, "COOL_LOSS": True}
# Support retest coins are also cut when a 5m candle closes ZONE_BREAK% under their support zone
# Each setting is tested twice. "worst" = sudden pumps sell at +5% only. "best" = sudden pumps sell 3% below the exact
# top of every 5m candle, which nobody can do live. The real result is somewhere in between.
_W = {**_BASE, "ZONE_BREAK": 3, "PUMP": {"OFF": True}}
_B = {**_BASE, "ZONE_BREAK": 3}
PROFILES = [("2 adds, cut -1 | worst", {**_W, "MAX_ADDS": 2, "SL_SOL": 1.0}),
            ("2 adds, cut -1 | best",  {**_B, "MAX_ADDS": 2, "SL_SOL": 1.0}),
            ("2 adds, cut -2 | worst", {**_W, "MAX_ADDS": 2, "SL_SOL": 2.0}),
            ("2 adds, cut -2 | best",  {**_B, "MAX_ADDS": 2, "SL_SOL": 2.0})]

RUNNER_TESTS      = [True]       # sudden pump mode (no limit). [False, True] compares off/on
BLEED_TESTS       = [True]        # "avoid bleeding charts" filter. [False, True] compares off/on
EXTRA_TESTS       = [()]          # extra setups to add, e.g. [(), ("BLEED_SUPPORT",)]
# Setup sets to compare in the wallet test (label, setups). Remove a line to skip it.
SETUP_SETS = [
    ("1h dip + pump pullback",  ["DIP_1H", "PUMP_PULLBACK"]),
    ("dip + pump + 5-10% dip",  ["DIP_1H", "PUMP_PULLBACK", "DIP_SMALL"]),
    ("5-10% dip only",          ["DIP_SMALL"]),
    ("dip + pump + ladder",     ["DIP_1H", "PUMP_PULLBACK", "LADDER"]),
    ("ladder only",             ["LADDER"]),
]

COST_TESTS        = [True]        # [False, True] shows both. False = paper (fee only), True = realistic (price impact + slippage)
SLIPPAGE_PCT      = 0.5           # extra slippage per buy and per sell in realistic mode
ASSUMED_LIQ       = 30000         # liquidity (USD) used for coins from an old cache without liquidity data
SOL_USD_FALLBACK  = 150           # only used if the live SOL price can't be fetched
WALLET = {"START": 10.0, "MAX_OPEN": 5, "RESERVE": 3.0, "DAILY_TARGET": 2.0}
SETUP_TABLE       = True         # False = skip the per-setup table and only run the wallet test

CACHE_HOURS = 6   # re-use downloaded candles for 6 hours, so a second run takes ~1 minute

PAGES     = 6     # trending pages to collect coins from (20 pools each)
MAX_COINS = 50    # max coins to test (each coin takes ~7 seconds to download)
# ============================================================================

import os, time, pickle
from datetime import datetime, timezone, timedelta
MYT = timezone(timedelta(hours=8))
os.environ.setdefault("TG_TOKEN", "x"); os.environ.setdefault("TG_CHAT_ID", "1")
import pandas as pd
import scanner as s

NAMES = {
    "SUPPORT_UPTREND": "Support + oversold + uptrend",
    "DIP_SMALL":       "1h dip 5-10% + uptrend",
    "LADDER":          "Support ladder",
    "SUPPORT_RETEST":  "Support retest (cut if broken)",
    "SUPPORT_BACKUP":  "Support + oversold + not last support",
    "SUPPORT_PLAIN":   "Support + oversold (original)",
    "PUMP_PULLBACK":   "Pump pullback",
    "TREND_PULLBACK":  "Trend pullback on support",
    "DIP_1H":          "1h dip 10-20%",
    "BIG_DROP_1H":     "1h big drop >20%",
    "SUDDEN_DROP":     "Sudden drop",
    "SCALP":           "Scalp",
    "BLEED_SUPPORT":   "Bleed dip on support",
}

def ohlcv(pool, kind, agg):
    j = s.gt_get(f"/networks/solana/pools/{pool}/ohlcv/{kind}", {"aggregate": agg, "limit": 1000, "currency": "usd"})
    rows = ((j.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"]).astype(float).sort_values("t").reset_index(drop=True)
    return df.iloc[:-1]

def base_ok(p):
    if p.get("chainId") != "solana" or p.get("dexId") not in s.DEXES: return False
    liq = (p.get("liquidity") or {}).get("usd") or 0
    born = p.get("pairCreatedAt") or 0
    age_h = (time.time() * 1000 - born) / 3.6e6 if born else 0
    return (liq >= s.MIN_LIQ and (p.get("fdv") or 0) >= s.MIN_FDV
            and ((p.get("volume") or {}).get("h24") or 0) >= s.MIN_VOL24 and age_h >= s.MIN_AGE_H)

def universe():
    addrs = []
    for pg in range(1, PAGES + 1):
        j = s.gt_get("/networks/solana/trending_pools", {"duration": "6h", "page": pg})
        addrs += [d["attributes"]["address"] for d in j.get("data", [])]
    pairs = s.ds_pairs(list(dict.fromkeys(addrs))) + s.ds_boosted_pairs()
    best = {}
    for p in filter(base_ok, pairs):
        k = p["baseToken"]["address"]
        if k not in best or p["liquidity"]["usd"] > best[k]["liquidity"]["usd"]: best[k] = p
    return list(best.values())[:MAX_COINS]

def scalp_hist(d5i, a15):
    """Scalp entry from candles only (historical buy/sell counts are not available)."""
    if len(d5i) < 25 or len(a15) < 25: return False
    c, h, v = d5i["c"], d5i["h"], d5i["v"]
    vavg = v.iloc[-21:-1].mean()
    if not vavg or v.iloc[-1] / vavg < s.SCALP_VOL_X: return False
    if c.iloc[-1] <= h.iloc[-s.SCALP_BREAK_N - 1:-1].max(): return False
    c15 = a15["c"]
    if c15.ewm(span=9, adjust=False).mean().iloc[-1] <= c15.ewm(span=21, adjust=False).mean().iloc[-1]: return False
    h1 = (c.iloc[-1] / c.iloc[-13] - 1) * 100 if len(c) > 13 else 0
    return h1 <= s.SCALP_MAX_1H

RETEST_ABOVE = 15   # Support retest: price must have been 15%+ above the zone in the last 6h (pumped, then came back)

def signals(d5, d15, d1h):
    """For every 5m candle: which setups would buy here? Uses only candles closed at that time."""
    want = set(SETUPS)
    k, _ = s.stoch(d5)
    k15, _ = s.stoch(d15)
    t15c = (d15["t"] + 900).values; t1hc = (d1h["t"] + 3600).values
    out = {x: [] for x in want}
    for i in range(60, len(d5)):
        now = d5["t"].iloc[i] + 300
        n15 = int((t15c <= now).sum()); n1h = int((t1hc <= now).sum())
        a15 = d15.iloc[max(0, n15 - 100):n15]; a1h = d1h.iloc[max(0, n1h - 100):n1h]
        if len(a15) < 25: continue
        price = d5["c"].iloc[i]
        if len(a1h) >= 24: out.setdefault("_ch24", {})[i] = (price / a1h["c"].iloc[-24] - 1) * 100
        for nm, n in (("_sw15", 3), ("_sw1h", 12), ("_sw6h", 72)):    # swing = highest / lowest in the window
            w = d5.iloc[max(0, i - n + 1):i + 1]
            out.setdefault(nm, {})[i] = (w["h"].max() / w["l"].min() - 1) * 100
        cache = {}
        def zone():
            if "z" not in cache: cache["z"] = s.find_support([a15, a1h], price)
            return cache["z"]
        def up():
            if "u" not in cache: cache["u"] = s.uptrend_1h(a1h if len(a1h) >= 60 else None, a15)
            return cache["u"]
        oversold = not pd.isna(k.iloc[i]) and k.iloc[i] <= s.STOCH_OVERSOLD
        if oversold and n15 > 0 and not pd.isna(k15.iloc[n15 - 1]) and k15.iloc[n15 - 1] <= s.STOCH_OVERSOLD:
            out.setdefault("_os15", set()).add(i)
        bleed_now = s.bleeding(a15, a1h if len(a1h) >= 24 else None, price)
        if bleed_now: out.setdefault("_bleed", set()).add(i)
        if "BLEED_SUPPORT" in want and bleed_now and oversold and zone() and zone().get("below"):
            out["BLEED_SUPPORT"].append(i)
        if oversold and want & {"SUPPORT_UPTREND", "SUPPORT_BACKUP", "SUPPORT_PLAIN"} and zone():
            if "SUPPORT_PLAIN" in want: out["SUPPORT_PLAIN"].append(i)
            if "SUPPORT_BACKUP" in want and zone().get("below"): out["SUPPORT_BACKUP"].append(i)
            if "SUPPORT_UPTREND" in want and up():
                out["SUPPORT_UPTREND"].append(i); out.setdefault("_zlo", {})[i] = zone()["low"]
        if "SUPPORT_RETEST" in want and oversold and zone() and zone()["kind"] == "flip" and price >= zone()["low"]:
            if d5["h"].iloc[max(0, i - 72):i + 1].max() >= zone()["high"] * (1 + RETEST_ABOVE / 100):
                out["SUPPORT_RETEST"].append(i); out.setdefault("_zlo", {})[i] = zone()["low"]
        if "TREND_PULLBACK" in want and s.trend_pullback(a15, a1h if len(a1h) >= 50 else None, price):
            z = zone()
            if z and z.get("below"): out["TREND_PULLBACK"].append(i)
        if "PUMP_PULLBACK" in want and s.pump_pullback(d5.iloc[max(0, i - 99):i + 1], a15, price):
            out["PUMP_PULLBACK"].append(i)
        if want & {"DIP_1H", "BIG_DROP_1H", "LADDER", "DIP_SMALL"} and i >= 12:
            h1 = (price / d5["c"].iloc[i - 12] - 1) * 100
            if "DIP_1H" in want and -s.DIP_MAX_PCT <= h1 <= -s.DIP_MIN_PCT and (up() or zone()):
                out["DIP_1H"].append(i)
            if "DIP_SMALL" in want and -s.DIP_MIN_PCT < h1 <= -5 and up(): out["DIP_SMALL"].append(i)
            if "LADDER" in want and h1 <= -s.LADDER_DROP:
                lad = s.support_ladder(a15, a1h, price)
                if lad: out["LADDER"].append(i); out.setdefault("_lad", {})[i] = [x for x in (lad["s2"], lad["final"]) if x]
            if "BIG_DROP_1H" in want and h1 < -s.DIP_MAX_PCT and zone():
                out["BIG_DROP_1H"].append(i)
        if "SUDDEN_DROP" in want and s.sudden_drop(d5.iloc[:i + 1], price) is not None and (up() or zone()):
            out["SUDDEN_DROP"].append(i)
        if "SCALP" in want and scalp_hist(d5.iloc[max(0, i - 40):i + 1], a15):
            out["SCALP"].append(i)
    return out

def simulate(d5, entries, scalp=False):
    """Trade each entry with the paper rules, one position at a time per coin."""
    R = RULES; fee = R["FEE_PCT"] / 100
    trades, busy_until, blocked_until = [], -1, -1
    for i in entries:
        if i <= busy_until or d5["t"].iloc[i] < blocked_until: continue
        px = d5["c"].iloc[i]
        size = SCALP_RULES["SIZE"] if scalp else R["ENTRY_SOL"]
        tokens = size * (1 - fee) / px; sol_in = size; last = px; adds = 0; peak = -999; res = None
        for j in range(i + 1, len(d5)):
            o, h, l, c = (d5[x].iloc[j] for x in ("o", "h", "l", "c"))
            avg = sol_in / tokens
            if scalp:
                g = lambda p: (p * (1 - fee) / avg - 1) * 100
                if g(l) <= -SCALP_RULES["SL"]:
                    fill = min(o, avg * (1 - SCALP_RULES["SL"] / 100) / (1 - fee)); res = ("SL", fill, j); break
                if g(h) >= SCALP_RULES["TP"]:
                    fill = avg * (1 + SCALP_RULES["TP"] / 100) / (1 - fee); res = ("TP", fill, j); break
                if (d5["t"].iloc[j] - d5["t"].iloc[i]) / 60 >= SCALP_RULES["MAX_MIN"]:
                    res = ("TIME", c, j); break
                continue
            while adds < R["MAX_ADDS"] and l <= last * (1 - R["STEP_PCT"] / 100):
                last *= 1 - R["STEP_PCT"] / 100; tokens += R["ADD_SOL"] * (1 - fee) / last
                sol_in += R["ADD_SOL"]; adds += 1
            p_sl = (sol_in - R["SL_SOL"]) / (tokens * (1 - fee)) if R["SL_SOL"] else 0
            if p_sl and l <= p_sl: res = ("SL", min(o, p_sl), j); break
            avg = sol_in / tokens
            g_hi = (h * (1 - fee) / avg - 1) * 100
            if R.get("TP_FIXED") and g_hi >= R["TP_MIN"]:
                res = ("TP", avg * (1 + R["TP_MIN"] / 100) / (1 - fee), j); break
            if g_hi >= R["TP_MAX"]:
                res = ("TP", avg * (1 + R["TP_MAX"] / 100) / (1 - fee), j); break
            peak = max(peak, g_hi)
            g_c = (c * (1 - fee) / avg - 1) * 100
            if peak >= R["TP_MIN"] and 0 < g_c <= peak - R["TRAIL"]: res = ("TP", c, j); break
        if res is None:
            c = d5["c"].iloc[-1]
            trades.append({"exit": "OPEN", "pnl": tokens * c * (1 - fee) - sol_in, "sol_in": sol_in, "adds": adds,
                           "hours": (d5["t"].iloc[-1] - d5["t"].iloc[i]) / 3600})
            break
        kind, fill, j = res
        trades.append({"exit": kind, "pnl": tokens * fill * (1 - fee) - sol_in, "sol_in": sol_in, "adds": adds,
                       "hours": (d5["t"].iloc[j] - d5["t"].iloc[i]) / 3600})
        busy_until = j
        if kind == "SL": blocked_until = d5["t"].iloc[j] + R["COOLDOWN_H"] * 3600
    return trades

def load_data():
    """Download candles for all coins (or re-use the cache from a recent run)."""
    global LIQS
    if os.path.exists("bt_cache.pkl"):
        try:
            ts, data, *rest = pickle.load(open("bt_cache.pkl", "rb"))
            LIQS = rest[0] if rest else {}
            MCS.update(rest[1] if len(rest) > 1 else {})
            if time.time() - ts < CACHE_HOURS * 3600 and data:
                print(f"Using cached candles from {(time.time()-ts)/60:.0f} min ago ({len(data)} coins). "
                      f"Delete bt_cache.pkl to download fresh data.\n")
                return data
        except Exception: pass
    coins = universe(); data = []
    print(f"Downloading candles for {len(coins)} coins (about 10 sec each)...")
    for n, p in enumerate(coins, 1):
        pool, sym = p["pairAddress"], p["baseToken"]["symbol"]
        d5, d15, d1h = ohlcv(pool, "minute", 5), ohlcv(pool, "minute", 15), ohlcv(pool, "hour", 1)
        ok = len(d5) >= 100 and len(d15) >= 40
        print(f"{n:>2}. {sym:<12} {'ok' if ok else 'skipped (not enough candles)'}")
        if ok:
            data.append((sym, d5, d15, d1h)); LIQS[sym] = (p.get("liquidity") or {}).get("usd")
            MCS[sym] = ((p.get("marketCap") or p.get("fdv") or 0), float(d5["c"].iloc[-1]))
    pickle.dump((time.time(), data, LIQS, MCS), open("bt_cache.pkl", "wb"))
    return data

def setup_table(data, sigs):
    allt = {x: [] for x in SETUPS}; days = []
    for (sym, d5, d15, d1h), sig in zip(data, sigs):
        days.append((d5["t"].iloc[-1] - d5["t"].iloc[0]) / 86400)
        for x in SETUPS:
            allt[x] += [dict(t, coin=sym) for t in simulate(d5, sig[x], scalp=(x == "SCALP"))]
    print(f"\n========== SETUP RESULTS  ({len(days)} coins, ~{sum(days)/max(1,len(days)):.1f} days each) ==========")
    print(f"{'Setup':<38}{'Trades':>7}{'Win%':>6}{'SL':>4}{'Realized':>10}{'Open':>6}{'TOTAL':>9}{'Per trade':>10}")
    rows = []
    for x in SETUPS:
        tr = allt[x]; closed = [t for t in tr if t["exit"] != "OPEN"]; op = [t for t in tr if t["exit"] == "OPEN"]
        wins = sum(1 for t in closed if t["pnl"] > 0); sl = sum(1 for t in closed if t["exit"] == "SL")
        realized = sum(t["pnl"] for t in closed); total = realized + sum(t["pnl"] for t in op)
        rows.append((total, x))
        print(f"{NAMES[x]:<38}{len(tr):>7}{wins/max(1,len(closed))*100:>5.0f}%{sl:>4}{realized:>+10.2f}{len(op):>6}"
              f"{total:>+9.2f}{total/max(1,len(tr)):>+10.3f}")
    rows.sort(reverse=True)
    if rows: print(f"\nBest by TOTAL SOL: {NAMES[rows[0][1]]}")
    print("TOTAL = realized + still-open trades valued at the last price. Each coin tested on its own (no wallet limits).")

SOL_POOL = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"   # Raydium SOL/USDC
SOL_HIST = None

def sol_history():
    """SOL price, 15m candles, for the 'skip if SOL is dumping' test. Cached like the coin candles."""
    global SOL_HIST
    if SOL_HIST is not None: return SOL_HIST
    try:
        ts, df = pickle.load(open("sol_cache.pkl", "rb"))
        if time.time() - ts < CACHE_HOURS * 3600 and len(df): SOL_HIST = df; return df
    except Exception: pass
    try:
        df = ohlcv(SOL_POOL, "minute", 15)
        pickle.dump((time.time(), df), open("sol_cache.pkl", "wb"))
    except Exception as e:
        print("Could not get SOL price history:", e); df = pd.DataFrame(columns=["t", "c"])
    SOL_HIST = df
    return df

def sol_dump_times(pct):
    """Set of 15m close times where SOL fell more than pct% over the last hour."""
    df = sol_history()
    if len(df) < 5: return None
    ch = (df["c"] / df["c"].shift(4) - 1) * 100
    return {int(t) + 900 for t, x in zip(df["t"], ch) if x <= -pct}

LIQS = {}
MCS = {}       # sym -> (market cap now, last close) to estimate market cap at any candle
SOL_USD = None

def sol_price():
    global SOL_USD
    if SOL_USD: return SOL_USD
    try:
        j = s.ds_get(f"{s.DS}/tokens/v1/solana/So11111111111111111111111111111111111111112") or []
        usdc = [p for p in j if (p.get("quoteToken") or {}).get("symbol") in ("USDC", "USDT")]
        SOL_USD = float((usdc or j)[0]["priceUsd"])
    except Exception:
        SOL_USD = SOL_USD_FALLBACK
    return SOL_USD

def wallet_test(data, sigs, loss_limit, sl_sol=None, runner=False, bleed=False, real=False, profile=None, extra=(), setups=None):
    """Replay the bot on all coins together, candle by candle."""
    R = dict(RULES); fee = R["FEE_PCT"] / 100; W = dict(WALLET)
    if profile:
        R.update(profile)
        W.update({k: profile[k] for k in ("MAX_OPEN", "RESERVE") if k in profile})
    if sl_sol is not None: R["SL_SOL"] = sl_sol
    bars = {}                                    # time -> list of (coin idx, row idx)
    for ci, (_, d5, _, _) in enumerate(data):
        for ri, t in enumerate(d5["t"].values): bars.setdefault(t, []).append((ci, ri))
    entries = {}                                 # (coin idx, row idx) -> setup
    dumps = sol_dump_times(R["SOL_DROP"]) if R.get("SOL_DROP") else None
    for ci, sig in enumerate(sigs):
        if R.get("MIN_LIQ") and (LIQS.get(data[ci][0]) or 0) < R["MIN_LIQ"]: continue
        bad = sig.get("_bleed", set()) if bleed else set()
        os15 = sig.get("_os15", set()); ch24 = sig.get("_ch24", {})
        sw = {k: sig.get("_sw" + k, {}) for k in ("15", "1h", "6h")}
        tt = data[ci][1]["t"].values
        for x in list(setups or WALLET_SETUPS) + list(extra):
            for ri in sig.get(x, []):
                if ri in bad and x != "BLEED_SUPPORT": continue
                if R.get("NEED_15M") and ri not in os15: continue
                if R.get("MAX_24H") and ch24.get(ri, 0) > R["MAX_24H"]: continue   # already pumped too much
                if any(R.get("MAX_SW" + k) and sw[k].get(ri, 0) > R["MAX_SW" + k] for k in sw): continue   # wild swing
                if dumps is not None:
                    close = int(tt[ri]) + 300
                    if (close - close % 900) in dumps: continue     # last closed 15m candle shows SOL dumping
                entries.setdefault((ci, ri), x)
    su = sol_price() if real else 0
    def cost(ci, sol):                           # price impact + slippage (fraction) for a trade of `sol` SOL
        if not real: return 0.0
        liq = LIQS.get(data[ci][0]) or ASSUMED_LIQ
        return min(0.5, sol * su / (liq / 2)) + SLIPPAGE_PCT / 100
    cash = W["START"]; open_ = {}; closed = []; block = {}
    day_pnl = {}; stopped = set(); target = set(); peak_eq = cash; max_dd = 0.0
    def day_of(t): return datetime.fromtimestamp(t + 300, MYT).strftime("%Y-%m-%d")
    for t in sorted(bars):
        d = day_of(t)
        for ci, ri in bars[t]:                   # 1) manage open coin on this candle
            if ci not in open_: continue
            pos = open_[ci]; d5 = data[ci][1]
            o, h, l, c = (d5[x].iloc[ri] for x in ("o", "h", "l", "c"))
            pos["now"] = c
            n_adds = pos["adds"]
            while pos.get("lad") and l <= pos["lad"][0] and cash >= R["ADD_SOL"]:      # ladder: add at its support lines
                px = pos["lad"].pop(0)
                pos["tokens"] += R["ADD_SOL"] * (1 - fee) / (px * (1 + cost(ci, R["ADD_SOL"])))
                pos["sol_in"] += R["ADD_SOL"]; pos["adds"] += 1; cash -= R["ADD_SOL"]
            while pos["setup"] != "LADDER" and pos["adds"] < R["MAX_ADDS"] and l <= pos["last"] * (1 - R["STEP_PCT"] / 100) and cash >= R["ADD_SOL"]:
                pos.setdefault("lots", []).append((pos["last"], t))   # level the add was made from
                pos["last"] *= 1 - R["STEP_PCT"] / 100
                tk = R["ADD_SOL"] * (1 - fee) / (pos["last"] * (1 + cost(ci, R["ADD_SOL"])))
                pos["tokens"] += tk; pos["lots"][-1] = (pos["last"], t, tk, pos["lots"][-1][0])
                pos["sol_in"] += R["ADD_SOL"]
                pos["adds"] += 1; cash -= R["ADD_SOL"]
            if pos["adds"] > n_adds: h = c   # bought more in this candle: its high may have come first
            up = R.get("SCALE_OUT")                  # sell back the last add when price is UP% above where it was bought
            while up and len(pos.get("lots") or []) > R.get("KEEP_ADDS", 0) and pos["lots"][-1][1] < t and h >= pos["lots"][-1][0] * (1 + up / 100):
                lp, lt, tk, prev = pos["lots"].pop()
                px = lp * (1 + up / 100); val = tk * px
                out = val * (1 - cost(ci, val)) * (1 - fee); cash += out
                pos["part"] = pos.get("part", 0) + out - R["ADD_SOL"]
                pos["tokens"] -= tk; pos["sol_in"] -= R["ADD_SOL"]; pos["adds"] -= 1
                pos["last"] = prev; pos["scaled"] = pos.get("scaled", 0) + 1
            avg = pos["sol_in"] / pos["tokens"]; fill = kind = None
            gp = lambda p: (p * (1 - fee) / avg - 1) * 100
            px_at = lambda g: avg * (1 + g / 100) / (1 - fee)
            prev_l = data[ci][1]["l"].iloc[ri - 1] if ri > 0 else l
            PM = R.get("PUMP", {})                       # pump-mode exit variant from the profile
            if runner and not PM.get("OFF") and not pos.get("runner") and gp(h) >= RUNNER["START"] and h / min(l, prev_l) - 1 >= RUNNER["JUMP"] / 100:
                pos["runner"] = True; pos["rpeak"] = gp(h); pos["rnew"] = True
                if PM.get("HALF"):                       # sell half right away at +START%
                    half = pos["tokens"] / 2; px = px_at(RUNNER["START"]); val = half * px
                    out = val * (1 - cost(ci, val)) * (1 - fee); cash += out
                    pos["part"] = pos.get("part", 0) + out - pos["sol_in"] / 2
                    pos["tokens"] -= half; pos["sol_in"] /= 2
                    avg = pos["sol_in"] / pos["tokens"]
            if pos.get("runner"):
                pos["rpeak"] = max(pos["rpeak"], gp(h)); rp = pos["rpeak"]
                if PM.get("TRAIL"):                      # sell when it falls TRAIL% (of price) from the peak
                    floor = max(PM.get("FLOOR", 3), rp - PM["TRAIL"])
                else:
                    floor = RUNNER["FLOOR"] if rp < RUNNER["TARGET"] else max(RUNNER["FLOOR"], rp * (1 - RUNNER["GIVEBACK"] / 100))
                if RUNNER["MAX"] and gp(h) >= RUNNER["MAX"]: fill, kind = px_at(RUNNER["MAX"]), "PUMP"
                elif gp(l) <= floor:      # on the candle pump mode started, the open was before the pump: sell at the floor
                    fill, kind = (px_at(floor) if pos.get("rnew") else min(o, px_at(floor))), "PUMP"
                pos["rnew"] = False
                if kind and PM.get("GAP"): fill *= 1 - PM["GAP"] / 100   # price fell faster than the bot could sell
                if kind:
                    val = pos["tokens"] * fill
                    out = val * (1 - cost(ci, val)) * (1 - fee); pnl = out - pos["sol_in"] + pos.get("part", 0); cash += out
                    closed.append({"pnl": pnl, "exit": kind, "setup": pos["setup"], "day": d})
                    day_pnl[d] = day_pnl.get(d, 0) + pnl; del open_[ci]
                    if R.get("COOL_LOSS") and pnl < 0: block[ci] = t + R["COOLDOWN_H"] * 3600
                continue
            mc_now, c_last = MCS.get(data[ci][0], (0, 0))
            p_mc = R["MC_CUT"] * c_last / mc_now if R.get("MC_CUT") and mc_now and c_last else 0
            p_sl = (pos["sol_in"] - R["SL_SOL"]) / (pos["tokens"] * (1 - fee)) if R["SL_SOL"] else 0
            p_cut = pos["first"] * (1 - R["CUT_PCT"] / 100) if R.get("CUT_PCT") else 0
            if pos["setup"] == "LADDER": p_cut = pos["fin"] * 0.97       # 3% under the final support
            lvl = max(p_sl, p_mc, p_cut)                 # whichever cut is hit first (highest price)
            if lvl and l <= lvl: fill, kind = min(o, lvl), "SL"
            elif R.get("ZONE_BREAK") and pos.get("zlo") and c < pos["zlo"] * (1 - R.get("ZONE_BREAK", 3) / 100):
                fill, kind = c, "SL"                     # support broke (5m close under it): cut loss
            else:
                g_hi = (h * (1 - fee) / avg - 1) * 100
                tr = R.get("TP_TRAIL_AFTER")
                if R.get("TP_FIXED") and tr and (pos.get("tpk") is not None or g_hi >= R["TP_MIN"]):
                    new = pos.get("tpk") is None             # +TP_MIN reached: let it run, sell TR% below the peak
                    pos["tpk"] = max(pos.get("tpk") or g_hi, g_hi)
                    floor = max(R["TP_MIN"], pos["tpk"] - tr)
                    if gp(l) <= floor: fill, kind = (px_at(floor) if new else min(o, px_at(floor))), "TP"
                elif R.get("TP_FIXED") and g_hi >= R["TP_MIN"]: fill, kind = avg * (1 + R["TP_MIN"] / 100) / (1 - fee), "TP"
                elif g_hi >= R["TP_MAX"]: fill, kind = avg * (1 + R["TP_MAX"] / 100) / (1 - fee), "TP"
                else:
                    pos["peak"] = max(pos["peak"], g_hi)
                    g_c = (c * (1 - fee) / avg - 1) * 100
                    if pos["peak"] >= R["TP_MIN"] and 0 < g_c <= pos["peak"] - R["TRAIL"]: fill, kind = c, "TP"
                    elif R.get("TIME_EXIT_H") and t - pos["t0"] >= R["TIME_EXIT_H"] * 3600 and g_c >= 0:
                        fill, kind = c, "TIME"                  # held too long: sell at break-even or better
                    elif R.get("LATE_H") and t - pos["t0"] >= R["LATE_H"] * 3600 and g_c >= -R["LATE_LOSS"]:
                        fill, kind = c, "TIME"                  # held very long: accept a small loss to free the SOL
                    elif R.get("MAX_HOLD_H") and t - pos["t0"] >= R["MAX_HOLD_H"] * 3600:
                        fill, kind = c, "TIME"                  # hard limit: sell whatever the price
            if kind:
                val = pos["tokens"] * fill
                out = val * (1 - cost(ci, val)) * (1 - fee); pnl = out - pos["sol_in"] + pos.get("part", 0); cash += out
                closed.append({"pnl": pnl, "exit": kind, "setup": pos["setup"], "day": d})
                day_pnl[d] = day_pnl.get(d, 0) + pnl
                if kind == "SL" or (R.get("COOL_LOSS") and pnl < 0): block[ci] = t + R["COOLDOWN_H"] * 3600
                del open_[ci]
        today = day_pnl.get(d, 0)                # 2) daily stops
        if today >= W["DAILY_TARGET"]: target.add(d)
        if loss_limit and today <= -loss_limit: stopped.add(d)
        if d not in target and d not in stopped:
            for ci, ri in bars[t]:               # 3) new entries at this candle's close
                x = entries.get((ci, ri))
                if not x or ci in open_ or len(open_) >= W["MAX_OPEN"] or block.get(ci, 0) > t: continue
                if cash - R["ENTRY_SOL"] < W["RESERVE"]: continue
                px = data[ci][1]["c"].iloc[ri]
                open_[ci] = {"tokens": R["ENTRY_SOL"] * (1 - fee) / (px * (1 + cost(ci, R["ENTRY_SOL"]))),
                             "sol_in": R["ENTRY_SOL"], "last": px, "first": px, "t0": t,
                             "adds": 0, "peak": -999, "setup": x, "now": px,
                             "zlo": sigs[ci].get("_zlo", {}).get(ri) if x in ("SUPPORT_RETEST", "SUPPORT_UPTREND") else None}
                if x == "LADDER": open_[ci]["lad"] = list(sigs[ci]["_lad"][ri]); open_[ci]["fin"] = open_[ci]["lad"][-1]
                cash -= R["ENTRY_SOL"]
        eq = cash + sum(p["tokens"] * p["now"] * (1 - fee) for p in open_.values())
        peak_eq = max(peak_eq, eq); max_dd = max(max_dd, peak_eq - eq)
    eq = cash + sum(p["tokens"] * p["now"] * (1 - fee) for p in open_.values())
    wins = sum(1 for c in closed if c["pnl"] > 0); sl = sum(1 for c in closed if c["exit"] == "SL")
    days = sorted(set(day_of(t) for t in bars))
    best = max([c["pnl"] for c in closed], default=0)
    return {"best": best, "pumps": sum(1 for c in closed if c["exit"] == "PUMP"), "limit": loss_limit, "final": eq, "pnl": eq - W["START"], "trades": len(closed), "wins": wins, "sl": sl,
            "open": len(open_), "stopped": len(stopped), "target": len(target), "days": len(days), "dd": max_dd,
            "green": sum(1 for d in days if day_pnl.get(d, 0) > 0), "red": sum(1 for d in days if day_pnl.get(d, 0) < 0)}

def main():
    t0 = time.time()
    data = load_data()
    print("Finding signals...")
    sigs = [signals(d5, d15, d1h) for _, d5, d15, d1h in data]
    if SETUP_TABLE: setup_table(data, sigs)
    if WALLET_TEST:
        print(f"\n========== WALLET TEST  (setups: {', '.join(NAMES[x] for x in WALLET_SETUPS)}) ==========")
        print(f"Start {WALLET['START']:g} SOL · max {WALLET['MAX_OPEN']} coins · reserve {WALLET['RESERVE']:g} · "
              f"daily target +{WALLET['DAILY_TARGET']:g} · entry {RULES['ENTRY_SOL']:g} · add {RULES['ADD_SOL']:g} "
              f"(max {RULES['MAX_ADDS']})\n")
        print(f"{'Fills':<11}{'Test | setups':<46}{'End wallet':>11}{'P&L':>8}{'Trades':>8}{'Win%':>6}{'SL':>4}"
              f"{'Green/Red days':>16}{'Loss-stop days':>16}{'Target days':>13}{'Max drop':>10}{'Pump exits':>12}{'Best trade':>12}")
        ranking = []
        for real in COST_TESTS:
         for bf in BLEED_TESTS:
          for rn in RUNNER_TESTS:
           for pname0, prof in PROFILES:
            for lim in DAILY_LOSS_TESTS:
             for extra in EXTRA_TESTS:
              for slabel, sset in SETUP_SETS:
               pname = f"{pname0[:26]:<26} | {slabel}" + (" +bleed" if extra else "")
               r = wallet_test(data, sigs, lim, None, rn, bf, real, prof, extra, sset)
               ranking.append((real, pname, r))
               print(f"{'REALISTIC' if real else 'paper':<11}{pname:<46}{r['final']:>10.2f} {r['pnl']:>+8.2f}{r['trades']:>8}"
                    f"{r['wins']/max(1,r['trades'])*100:>5.0f}%{r['sl']:>4}{str(r['green'])+'/'+str(r['red']):>16}"
                    f"{r['stopped']:>16}{r['target']:>13}{-r['dd']:>+10.2f}{r['pumps']:>12}{r['best']:>+12.2f}")
        use = [x for x in ranking if x[0] == (True in COST_TESTS)]
        steady = [x for x in use if x[2]["pnl"] > 0 and "| best" not in x[1]]   # never pick a best-case row
        if steady:
            score = lambda r: r["pnl"] / max(0.5, r["dd"]) + (r["wins"] / max(1, r["trades"]))
            best = max(steady, key=lambda x: score(x[2]))
            r = best[2]
            print(f"\n⭐ STEADIEST PROFITABLE ({'realistic' if best[0] else 'paper'} fills): {best[1]}\n"
                  f"   P&L {r['pnl']:+.2f} SOL · win {r['wins']/max(1,r['trades'])*100:.0f}% · max drop {-r['dd']:+.2f} · "
                  f"green/red days {r['green']}/{r['red']}")
        else:
            print("\nNo risk profile was profitable with these fills.")
        if True in COST_TESTS:
            n_liq = sum(1 for x in data if LIQS.get(x[0]))
            print(f"\nRealistic = price impact from each pool's liquidity ({n_liq}/{len(data)} coins known, others "
                  f"${ASSUMED_LIQ/1000:.0f}K) + {SLIPPAGE_PCT}% slippage, SOL ${sol_price():.0f}.")
        print("End wallet includes open coins at the last price. Max drop = biggest fall from a wallet high.")
    print(f"\nTook {(time.time()-t0)/60:.1f} min")

if __name__ == "__main__":
    main()
