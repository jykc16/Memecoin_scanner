# Solana memecoin scanner -> Telegram. Runs one scan per GitHub Actions run.
# Signals: Stochastic (5,3,2) %K at/below 20 (oversold) on 5m / 15m / 1h + big-drop alerts.
import os, json, time, html, requests, pandas as pd
from datetime import datetime, timezone, timedelta

# ================= CONFIG =================
TG_TOKEN   = os.environ.get("TG_TOKEN", "")
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "")

# Same filters as your DexScreener link
DEXES     = {"pumpswap", "raydium"}
MIN_LIQ   = 20_000
MIN_FDV   = 100_000
MIN_AGE_H = 24
MIN_VOL24 = 100_000

# "Active" coin = still trading right now (on top of the DexScreener filters above)
MIN_VOL_1H   = 10_000   # at least $10K volume in the last hour
MIN_TXNS_1H  = 100      # at least 100 buys+sells in the last hour
MIN_TXNS_5M  = 5        # at least 5 buys+sells in the last 5 minutes

TRENDING_PAGES = 3      # 20 pools per page (GeckoTerminal trending, 6h)
MAX_TOKENS     = 25     # max coins to check per scan
COOLDOWN_MIN   = 60     # don't re-alert the same coin within this time

# Stochastic (5,3,2) = %K length 5, %K smoothing 3, %D smoothing 2
STOCH_K, STOCH_SMOOTH, STOCH_D = 5, 3, 2
STOCH_OVERSOLD   = 20   # BUY = %K crosses above %D from this level or below
STOCH_OVERBOUGHT = 80
STOCH_LOOKBACK   = 3    # cross must be within the last N closed candles
MIN_BUY_RATIO    = 1.0  # 1h buys / sells (DexScreener)
VOL_SPIKE_X      = 1.5  # info only

# Big drop alert (separate from BUY signal)
DROP_ALERT   = True
DROP_5M_PCT  = -10      # alert if price fell this % or more in the last 5 minutes
DROP_1H_PCT  = -15      # alert if price fell this % or more in the last 1 hour
DROP_SINCE_LAST_PCT = -15   # alert if price fell this % since the previous scan (catches drops between scans)

TIMEFRAMES = {"5m": ("minute", 5), "15m": ("minute", 15), "1h": ("hour", 1)}
STATE_FILE = "alerts.json"

S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
GT, DS = "https://api.geckoterminal.com/api/v2", "https://api.dexscreener.com"

# ---------- API helpers ----------
_last_gt = 0.0
def gt_get(path, params=None):
    global _last_gt
    for _ in range(3):
        wait = 2.2 - (time.time() - _last_gt)
        if wait > 0: time.sleep(wait)
        _last_gt = time.time()
        try:
            r = S.get(GT + path, params=params, timeout=20)
            if r.status_code == 429: time.sleep(20); continue
            if r.ok: return r.json()
            print("GT HTTP", r.status_code, path[:70])
        except requests.RequestException as e:
            print("GT error:", e)
    return {}

def ds_get(url):
    try:
        r = S.get(url, timeout=20)
        if not r.ok: print("DS HTTP", r.status_code, url[:70])
        return r.json() if r.ok else None
    except requests.RequestException as e:
        print("DS error:", e); return None

def trending_pool_addrs():
    addrs = []
    for p in range(1, TRENDING_PAGES + 1):
        j = gt_get("/networks/solana/trending_pools", {"duration": "6h", "page": p})
        addrs += [d["attributes"]["address"] for d in j.get("data", [])]
    return list(dict.fromkeys(addrs))

def ds_pairs(pair_addrs):
    out = []
    for i in range(0, len(pair_addrs), 30):
        j = ds_get(f"{DS}/latest/dex/pairs/solana/{','.join(pair_addrs[i:i+30])}")
        out += (j or {}).get("pairs") or []
    return out

def ds_boosted_pairs():
    j = ds_get(f"{DS}/token-boosts/top/v1") or []
    toks = list(dict.fromkeys(t["tokenAddress"] for t in j if t.get("chainId") == "solana"))
    out = []
    for i in range(0, len(toks), 30):
        out += ds_get(f"{DS}/tokens/v1/solana/{','.join(toks[i:i+30])}") or []
    return out

# ---------- Filters ----------
def passes(p):
    if p.get("chainId") != "solana" or p.get("dexId") not in DEXES: return False
    liq  = (p.get("liquidity") or {}).get("usd") or 0
    fdv  = p.get("fdv") or 0
    vol  = (p.get("volume") or {}).get("h24") or 0
    born = p.get("pairCreatedAt") or 0
    age_h = (time.time() * 1000 - born) / 3.6e6 if born else 0
    return (liq >= MIN_LIQ and fdv >= MIN_FDV and vol >= MIN_VOL24 and age_h >= MIN_AGE_H
            and is_active(p))

def is_active(p):
    v1h = (p.get("volume") or {}).get("h1") or 0
    tx = p.get("txns") or {}
    t1h = sum((tx.get("h1") or {}).get(k, 0) for k in ("buys", "sells"))
    t5m = sum((tx.get("m5") or {}).get(k, 0) for k in ("buys", "sells"))
    return v1h >= MIN_VOL_1H and t1h >= MIN_TXNS_1H and t5m >= MIN_TXNS_5M

def get_candidates():
    pairs = ds_pairs(trending_pool_addrs()) + ds_boosted_pairs()
    best = {}
    for p in filter(passes, pairs):
        k = p["baseToken"]["address"]
        if k not in best or p["liquidity"]["usd"] > best[k]["liquidity"]["usd"]:
            best[k] = p
    ranked = sorted(best.values(), key=lambda p: (p.get("volume") or {}).get("h6") or 0, reverse=True)
    return ranked[:MAX_TOKENS]

# ---------- Chart analysis ----------
def candles(pool, tf):
    kind, agg = TIMEFRAMES[tf]
    j = gt_get(f"/networks/solana/pools/{pool}/ohlcv/{kind}",
               {"aggregate": agg, "limit": 100, "currency": "usd"})
    rows = ((j.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"]).sort_values("t").reset_index(drop=True)
    return df.iloc[:-1]   # closed candles only

def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, 1e-12))

def stoch(df):
    h, l, c = (df[x].astype(float) for x in ("h", "l", "c"))
    ll, hh = l.rolling(STOCH_K).min(), h.rolling(STOCH_K).max()
    raw = 100 * (c - ll) / (hh - ll).replace(0, float("nan"))
    k = raw.rolling(STOCH_SMOOTH).mean()
    return k, k.rolling(STOCH_D).mean()

def analyze(df):
    if len(df) < 30: return None
    c = df["c"].astype(float); v = df["v"].astype(float)
    k, d = stoch(df)
    if pd.isna(k.iloc[-1]) or pd.isna(d.iloc[-1]): return None
    buy = False
    for i in range(1, STOCH_LOOKBACK + 1):
        if (k.iloc[-i-1] <= d.iloc[-i-1] and k.iloc[-i] > d.iloc[-i]
                and min(k.iloc[-i-1], d.iloc[-i-1]) <= STOCH_OVERSOLD):
            buy = True; break
    e9, e21 = c.ewm(span=9, adjust=False).mean(), c.ewm(span=21, adjust=False).mean()
    vavg = v.iloc[-21:-1].mean()
    return {
        "buy": bool(buy),
        "oversold": bool(k.iloc[-1] <= STOCH_OVERSOLD),
        "confirm": bool(k.iloc[-1] > d.iloc[-1] and k.iloc[-1] < STOCH_OVERBOUGHT),
        "k": float(k.iloc[-1]), "d": float(d.iloc[-1]),
        "rsi": float(rsi(c).iloc[-1]),
        "ema_up": bool(e9.iloc[-1] > e21.iloc[-1]),
        "vol_x": float(v.iloc[-1] / vavg) if vavg else 0.0,
    }

# ---------- Support zones ----------
# Support = price level where several swing lows bounced (like ADAM ~150-175K),
# or an old swing high that price broke above and is now retesting (like AgenC ~2.2-2.4M).
SUPPORT_TFS     = ("15m", "1h")  # candles used to find zones (15m ≈ last 25h, 1h ≈ last 4 days)
PIVOT_N         = 3     # swing low/high = lowest/highest of 3 candles each side
ZONE_PCT        = 4     # levels within 4% of each other form one zone
MIN_TOUCHES     = 2     # zone needs at least 2 bounces (a broken old high counts as 2)
NEAR_PCT        = 3     # "at support" = price inside the zone or up to 3% above it
BELOW_PCT       = 3     # ...or dipped up to 3% below it (wick into support)
BUY_NEEDS_SUPPORT = True  # paper BUY only at a support zone + 5m oversold
SUPPORT_OVERSOLD_BUY = True   # ON: Support + oversold, uptrend version (backtest: highest win rate 95%)

# Dip buy: 1h price drop, bought only if the 1h trend is still UP or price is at SUPPORT
DIP_BUY       = True    # ON  (backtest #2: 1h dip 10-20%)
BIG_DROP_BUY  = False   # OFF (1h drop >20% at support)
DIP_MIN_PCT   = 10      # 1h drop of at least 10%...
DIP_MAX_PCT   = 20      # 10-20% drop: buy if 1h uptrend OR at support
                        # more than 20% drop: buy ONLY if price is at a support zone

# Sudden drop: price falls fast within the last few 5m candles (buy only if uptrend or support)
SUDDEN_DROP     = True    # ON  (backtest #1)
SUDDEN_PCT      = 10    # fell 10%+ from the high of...
SUDDEN_CANDLES  = 3     # ...the last 3 closed 5m candles (about 15 minutes)

# Scalp: fast momentum breakout on 5m, quick in and out (exit rules in paper.py)
SCALP           = False   # scalping turned off
SCALP_VOL_X     = 2.0   # last closed 5m candle volume >= 2x the average of the 20 before it
SCALP_BREAK_N   = 12    # and it closed above the highest high of the previous 12 x 5m candles (1 hour)
SCALP_MAX_1H    = 30    # skip if already up more than 30% in 1h (too late, chasing the top)
SCALP_MIN_BUYS  = 1.2   # 5m buys must be at least 1.2x sells

def scalp_signal(df5, df15, p):
    if df5 is None or len(df5) < 25 or df15 is None or len(df15) < 25: return None
    c, h, v = (df5[x].astype(float) for x in ("c", "h", "v"))
    vavg = v.iloc[-21:-1].mean()
    vol_x = v.iloc[-1] / vavg if vavg else 0
    breakout = c.iloc[-1] > h.iloc[-SCALP_BREAK_N - 1:-1].max()
    c15 = df15["c"].astype(float)
    trend = c15.ewm(span=9, adjust=False).mean().iloc[-1] > c15.ewm(span=21, adjust=False).mean().iloc[-1]
    m5 = (p.get("txns") or {}).get("m5") or {}
    buys_ok = m5.get("buys", 0) >= SCALP_MIN_BUYS * max(1, m5.get("sells", 0))
    h1 = float((p.get("priceChange") or {}).get("h1") or 0)
    if vol_x >= SCALP_VOL_X and breakout and trend and buys_ok and h1 <= SCALP_MAX_1H:
        return {"vol_x": vol_x}
    return None

# Pump then pull back: price pumped, now retraced into the 38%-62% "golden" zone of the pump
PUMP_PULLBACK   = True    # ON  (backtest #3)

# Trend pullback (like DREGG / Jesus / JOB charts): strong run-up, now pulled back onto a support
# that still has another support below it
TREND_PULLBACK  = True
TP_LOOKBACK     = 96    # look at the last 96 x 15m candles (24 hours)
TP_MIN_RUN      = 50    # the coin ran up at least +50% (low -> high) in that time
TP_PULL_MIN     = 12    # and is now at least 12% below that high...
TP_PULL_MAX     = 50    # ...but not more than 50% below it (deeper = trend broken)

# Avoid "bleeding" charts (like Punch / LOOKSMAX): big spike, then a long slide with lower highs.
# Blocks ALL buy setups on that coin.
BLEED_FILTER    = True
SWING_6H_MAX    = 80     # skip coins whose high/low in the last 6h differ by more than 80% (wild coins). 0 = off

def swing_6h(dfs):
    """(highest / lowest price in the last 6 hours - 1) in %, from 5m candles (or 15m)."""
    for tf, n in (("5m", 72), ("15m", 24)):
        d = dfs.get(tf)
        if d is not None and len(d) >= n // 2:
            w = d.iloc[-n:]; lo = float(w["l"].astype(float).min())
            return (float(w["h"].astype(float).max()) / lo - 1) * 100 if lo > 0 else 0
    return 0
BLEED_SUPPORT_BUY = False  # OFF: backtest (0.3% fee, 12h exit) - same P&L, bigger drop, fewer trades. True = buy bleeding coins on support
BLEED_MAX_DD    = 50    # price more than 50% below the highest high of the last 3 days
BLEED_LOOKBACK_H = 72

def fingerprint(p, dfs, price):
    """Numbers that describe the chart at entry (used to learn which charts lose)."""
    d5, d15, d1h = dfs.get("5m"), dfs.get("15m"), dfs.get("1h")
    def chg(df, n):
        if df is None or len(df) <= n: return 0.0
        old = float(df["c"].iloc[-n - 1]); return (price / old - 1) * 100 if old else 0.0
    peak_src = d1h if d1h is not None and len(d1h) >= 24 else d15
    peak = float(peak_src["h"].iloc[-72:].max()) if peak_src is not None and len(peak_src) else price
    ema50 = e_gap = 0.0
    if d1h is not None and len(d1h) >= 50:
        c = d1h["c"].astype(float)
        e21, e50 = c.ewm(span=21, adjust=False).mean().iloc[-1], c.ewm(span=50, adjust=False).mean().iloc[-1]
        ema50 = (price / e50 - 1) * 100; e_gap = (e21 / e50 - 1) * 100
    vol = float(d15["c"].astype(float).pct_change().iloc[-24:].std() * 100) if d15 is not None and len(d15) > 25 else 0.0
    k5 = 50.0
    if d5 is not None and len(d5) > 10:
        k, _ = stoch(d5); k5 = float(k.iloc[-1]) if not pd.isna(k.iloc[-1]) else 50.0
    vtrend = 1.0
    if d15 is not None and len(d15) > 30:
        v = d15["v"].astype(float); prior = v.iloc[-28:-4].mean()
        vtrend = float(v.iloc[-4:].mean() / prior) if prior else 1.0
    tx = (p.get("txns") or {}).get("h1") or {}
    bs = (tx.get("buys", 0) + 1) / (tx.get("sells", 0) + 1)
    return [round(x, 3) for x in (chg(d5, 12), chg(d15, 24), chg(d15, 96), (1 - price / peak) * 100 if peak else 0,
                                  ema50, e_gap, vol, k5, min(vtrend, 5), min(bs, 5))]

def bleeding(df15, df1h, price):
    """Return a reason string if the coin is a dumped/bleeding chart, else None."""
    if price <= 0: return None
    base = df1h if df1h is not None and len(df1h) >= 24 else df15
    if base is None or len(base) < 20: return None
    d = base.iloc[-BLEED_LOOKBACK_H:] if base is df1h else base.iloc[-96:]
    peak = d["h"].astype(float).max()
    dd = (1 - price / peak) * 100
    if dd >= BLEED_MAX_DD:
        return f"-{dd:.0f}% from peak"
    if df1h is not None and len(df1h) >= 60:                      # 1h downtrend: lower highs, below EMA50
        c = df1h["c"].astype(float)
        e21, e50 = c.ewm(span=21, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
        if e21.iloc[-1] < e50.iloc[-1] and e50.iloc[-1] < e50.iloc[-10] and price < e50.iloc[-1]:
            return "1h downtrend"
    return None

def trend_pullback(df15, df1h, price):
    if df15 is None or len(df15) < 40 or price <= 0: return None
    d = df15.iloc[-TP_LOOKBACK:]
    h, l = d["h"].astype(float).values, d["l"].astype(float).values
    ih = int(h.argmax())
    if ih == 0: return None
    low, high = l[:ih + 1].min(), h[ih]
    run = (high / low - 1) * 100
    pull = (1 - price / high) * 100
    if run < TP_MIN_RUN or not (TP_PULL_MIN <= pull <= TP_PULL_MAX): return None
    if price <= low + 0.25 * (high - low): return None         # gave back most of the run = trend broken
    return {"run": run, "pull": pull, "high": high, "low": low}
PUMP_MIN_PCT    = 30    # pump of at least +30% (low -> high)...
PUMP_TF         = 5     # candle size in minutes for this setup: 5 or 15 (/set pumptf)
PUMP_HOURS      = 6     # ...within the last 6 hours
FIB_MIN, FIB_MAX = 0.382, 0.618   # pulled back 38%-62% of the pump (more = pump failed, skip)

def sudden_drop(df5, price):
    if df5 is None or len(df5) < SUDDEN_CANDLES or price <= 0: return None
    hi = df5["h"].astype(float).iloc[-SUDDEN_CANDLES:].max()
    chg = (price / hi - 1) * 100
    return chg if chg <= -SUDDEN_PCT else None

def pump_pullback(df5, df15, price):
    df, n = (df5, PUMP_HOURS * 12) if PUMP_TF == 5 else (df15, PUMP_HOURS * 4)
    if (df is None or len(df) < n) and PUMP_TF == 5:       # not enough 5m candles: use 15m for this coin
        df, n = df15, PUMP_HOURS * 4
    if df is None or len(df) < n or price <= 0: return None
    d = df.iloc[-n:]
    h, l = d["h"].astype(float).values, d["l"].astype(float).values
    ih = int(h.argmax())
    if ih == 0: return None
    il = int(l[:ih + 1].argmin())
    low, high = l[il], h[ih]
    pump = (high / low - 1) * 100
    if pump < PUMP_MIN_PCT or price >= high: return None
    retr = (high - price) / (high - low)
    if FIB_MIN <= retr <= FIB_MAX:
        return {"pump": pump, "retr": retr * 100, "low": low, "high": high}
    return None

SUPPORT_NEEDS_UPTREND = True   # only buy support when the trend is up (EMA21 > EMA50, EMA50 rising)
SUPPORT_NEEDS_BACKUP  = False  # (the tested uptrend version doesn't need a support below)

# Rug check (RugCheck public API) before every paper buy
RUG_CHECK       = True
RUG_BLOCK_WORDS = ("mint authority", "freeze authority", "lp unlocked", "copycat", "large lp unlocked")
_rug_cache = {}

def rug_ok(mint):
    """(ok, reason). Blocks rugged tokens and 'danger' risks like live mint/freeze authority or unlocked LP."""
    if not RUG_CHECK: return True, ""
    hit = _rug_cache.get(mint)
    if hit and time.time() - hit[0] < 3600: return hit[1], hit[2]
    try:
        r = S.get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary", timeout=15)
        if not r.ok:
            print("RugCheck unavailable for", mint[:8], r.status_code); return True, "rugcheck unavailable"
        j = r.json()
    except Exception as e:
        print("RugCheck error:", e); return True, "rugcheck unavailable"
    bad = [x.get("name", "") for x in (j.get("risks") or [])
           if x.get("level") == "danger" and any(w in x.get("name", "").lower() for w in RUG_BLOCK_WORDS)]
    if j.get("rugged"): bad.insert(0, "rugged")
    res = (not bad, ", ".join(bad))
    _rug_cache[mint] = (time.time(), *res)
    return res

def uptrend_1h(df, df_fallback=None):
    """Uptrend = EMA21 above EMA50 and EMA50 rising. Young coins without 60 x 1h candles use 15m."""
    if (df is None or len(df) < 60) and df_fallback is not None: df = df_fallback
    if df is None or len(df) < 60: return False
    c = df["c"].astype(float)
    e21, e50 = c.ewm(span=21, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    return bool(e21.iloc[-1] > e50.iloc[-1] and e50.iloc[-1] > e50.iloc[-10])

def _pivots(df):
    lo, hi = df["l"].astype(float).values, df["h"].astype(float).values
    c = df["c"].astype(float).values
    levels = []
    for i in range(PIVOT_N, len(df) - PIVOT_N):
        w = slice(i - PIVOT_N, i + PIVOT_N + 1)
        if lo[i] == lo[w].min() and lo[i] < lo[i - 1]:
            levels.append((lo[i], 1, "bounce"))
        if hi[i] == hi[w].max() and hi[i] > hi[i - 1] and (c[i + 1:] > hi[i] * 1.02).any():   # old high that got broken
            levels.append((hi[i], 2, "flip"))
    return levels

def find_support(dfs, price):
    """Return the support zone the price is sitting on, or None."""
    levels = []
    for df in dfs:
        if df is not None and len(df) > 2 * PIVOT_N + 5:
            levels += _pivots(df)
    if not levels or price <= 0: return None
    levels.sort(key=lambda x: x[0])
    zones, cur = [], [levels[0]]
    for lv in levels[1:]:
        if lv[0] <= cur[0][0] * (1 + ZONE_PCT / 100): cur.append(lv)
        else: zones.append(cur); cur = [lv]
    zones.append(cur)
    valid = []
    for z in zones:
        touches = sum(w for _, w, _ in z)
        if touches >= MIN_TOUCHES:
            kind = "flip" if any(k == "flip" for *_, k in z) else "bounce"
            valid.append({"low": z[0][0], "high": z[-1][0], "touches": touches, "kind": kind})
    best = None
    for z in valid:
        if z["low"] * (1 - BELOW_PCT / 100) <= price <= z["high"] * (1 + NEAR_PCT / 100):
            if best is None or z["touches"] > best["touches"]: best = dict(z)
    if best:                                           # next support zone underneath (None = last support)
        below = [z for z in valid if z["high"] < best["low"] * (1 - BELOW_PCT / 100)]
        best["below"] = max(below, key=lambda z: z["high"]) if below else None
    return best

LADDER          = False  # Support ladder setup (/set ladder on)
LADDER_DROP     = 5      # price must be down at least 5% in the last hour
LADDER_LEG      = 15     # the coin must have run up 15%+ from the final support before pulling back
LADDER_MIN_ROOM = 6      # final support must be 6-30% under support 1
LADDER_MAX_ROOM = 30

def support_ladder(df15, df1h, price):
    """Pulled back onto support 1, with a support 2 under it and a final support (the low where the last run-up started).
    Returns {"s1", "s2" (or None), "final"} or None."""
    if df15 is None or len(df15) < 60 or price <= 0: return None
    d = df15.iloc[-96:]                                    # last 24 hours
    lo, hi = d["l"].astype(float).values, d["h"].astype(float).values
    i = int(lo.argmin()); final = float(lo[i])
    if final <= 0 or i > len(lo) - 8 or (hi[i:].max() / final - 1) * 100 < LADDER_LEG: return None   # needs low first, then a run-up
    lv = [(float(x), w) for df in (df15, df1h) if df is not None and len(df) > 2 * PIVOT_N + 5 for x, w, _ in _pivots(df)]
    near = [x for x, _ in lv if x * 0.98 <= price <= x * 1.015]
    s1 = max(near, key=lambda x: (sum(w for y, w in lv if abs(y / x - 1) <= 0.015), -abs(price / x - 1)), default=None)
    if s1 is None or sum(w for y, w in lv if abs(y / s1 - 1) <= 0.015) < 2: return None               # touched once only
    room = (1 - final / s1) * 100
    if not LADDER_MIN_ROOM <= room <= LADDER_MAX_ROOM: return None
    mid = [x for x, _ in lv if final * 1.03 <= x <= s1 * 0.975]
    return {"s1": s1, "s2": max(mid) if mid else None, "final": final}

def support_text(z):
    kind = "old high → support" if z["kind"] == "flip" else f"{z['touches']} bounces"
    b = z.get("below")
    nxt = f"\n   next support below ${b['low']:.8g}–${b['high']:.8g}" if b else "\n   ⚠️ last support (nothing below)"
    return f"📍 <b>At support</b> ${z['low']:.8g}–${z['high']:.8g} ({kind})" + nxt

# ---------- Telegram ----------
# Setup alerts (oversold, pump pullback, drop...). Setups keep working for paper trading;
# this only decides whether their alerts are sent. False = Telegram gets only BUY / ADD / SELL.
SEND_SETUP_ALERTS = os.environ.get("SEND_SETUP_ALERTS", "0") == "1"   # default OFF

def alert(text):
    if SEND_SETUP_ALERTS: tg_send(text)

def tg_send(text):
    try:
        r = S.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                   json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML",
                         "disable_web_page_preview": True}, timeout=20)
        if not r.ok: print("Telegram error:", r.text)
    except requests.RequestException as e:
        print("Telegram error:", e)

def fmt_usd(x):
    x = float(x or 0)
    return f"${x/1e6:.2f}M" if x >= 1e6 else f"${x/1e3:.1f}K" if x >= 1e3 else f"${x:.2f}"

def build_msg(p, res, buy_ratio, os_tfs, zone=None):
    b = p["baseToken"]; pc = p.get("priceChange") or {}
    icon = "🔥🔥" if len(os_tfs) == 3 else "🔥" if len(os_tfs) == 2 else "🟡"
    head = f"{icon} <b>OVERSOLD {' + '.join(os_tfs)}</b>" + ("  🎯" if zone else "")
    lines = [f"{head}  Stoch({STOCH_K},{STOCH_SMOOTH},{STOCH_D}) %K ≤ {STOCH_OVERSOLD}",
             f"<b>{html.escape(b['symbol'])}</b> · {html.escape(b['name'])} · {p['dexId']}",
             f"Price: ${float(p.get('priceUsd') or 0):.8g}",
             f"MC/FDV: {fmt_usd(p.get('marketCap') or p.get('fdv'))} | Liq: {fmt_usd(p['liquidity']['usd'])}",
             f"Vol 24h: {fmt_usd(p['volume'].get('h24'))} | 1h Buy/Sell: {buy_ratio:.2f}",
             f"Δ 5m {pc.get('m5', 0)}% · 1h {pc.get('h1', 0)}% · 6h {pc.get('h6', 0)}% · 24h {pc.get('h24', 0)}%",
             ""]
    for tf, a in res.items():
        if not a: lines.append(f"{tf}: no data"); continue
        tags = ("🟡 oversold" if a["oversold"] else "🟢 K above D" if a["confirm"] else "🔴") + (" · cross up" if a["buy"] else "") + \
               (" · EMA↑" if a["ema_up"] else "") + \
               (f" · ⚡vol x{a['vol_x']:.1f}" if a["vol_x"] >= VOL_SPIKE_X else "")
        lines.append(f"<code>{tf:>3}</code> K {a['k']:.0f} / D {a['d']:.0f} · {tags} · RSI {a['rsi']:.0f}")
    if zone: lines += ["", support_text(zone)]
    lines += ["",
              f"<code>{b['address']}</code>",
              f"<a href='https://dexscreener.com/solana/{p['pairAddress']}'>DexScreener</a> · "
              f"<a href='https://solscan.io/token/{b['address']}'>Solscan</a> · "
              f"<a href='https://rugcheck.xyz/tokens/{b['address']}'>RugCheck</a>",
              "<i>Not financial advice. DYOR.</i>"]
    return "\n".join(lines)

def build_drop_msg(p, m5, h1, since=None):
    b = p["baseToken"]; pc = p.get("priceChange") or {}
    why = []
    if m5 <= DROP_5M_PCT: why.append(f"5m {m5:+.1f}%")
    if h1 <= DROP_1H_PCT: why.append(f"1h {h1:+.1f}%")
    if since: why.append(f"{since[0]:+.1f}% since last scan ({since[1]:.0f} min ago)")
    tx = (p.get("txns") or {}).get("h1") or {}
    return "\n".join([
        f"🔻 <b>DROP ALERT</b>  {' · '.join(why)}",
        f"<b>{html.escape(b['symbol'])}</b> · {html.escape(b['name'])} · {p['dexId']}",
        f"Price: ${float(p.get('priceUsd') or 0):.8g}",
        f"MC/FDV: {fmt_usd(p.get('marketCap') or p.get('fdv'))} | Liq: {fmt_usd((p.get('liquidity') or {}).get('usd'))}",
        f"1h Buys/Sells: {tx.get('buys', 0)}/{tx.get('sells', 0)}",
        f"Δ 5m {pc.get('m5', 0)}% · 1h {pc.get('h1', 0)}% · 6h {pc.get('h6', 0)}% · 24h {pc.get('h24', 0)}%",
        "",
        f"<code>{b['address']}</code>",
        f"<a href='https://dexscreener.com/solana/{p['pairAddress']}'>DexScreener</a> · "
        f"<a href='https://rugcheck.xyz/tokens/{b['address']}'>RugCheck</a>",
    ])

# ---------- Cooldown memory (kept between runs by GitHub cache) ----------
def load_state():
    try: st = json.load(open(STATE_FILE))
    except Exception: st = {}
    if "alerts" not in st: st = {"alerts": st, "prices": {}}   # old format
    return st["alerts"], st.get("prices", {})

def save_state(alerts, prices):
    now = time.time()
    alerts = {k: v for k, v in alerts.items() if now - v < 24 * 3600}
    prices = {k: v for k, v in prices.items() if now - v[0] < 24 * 3600}
    json.dump({"alerts": alerts, "prices": prices}, open(STATE_FILE, "w"))

# ---------- Paper trading (PC only: set PAPER_TRADING=1) ----------
PAPER_TRADING = os.environ.get("PAPER_TRADING") == "1"

def _px(p):
    """(price, pair, liquidity USD, SOL price USD, market cap USD) for paper trading."""
    import paper
    return (float(p.get("priceUsd") or 0), p["pairAddress"], (p.get("liquidity") or {}).get("usd"), paper._sol_usd(p),
            p.get("marketCap") or p.get("fdv"))

def paper_link(pair, tok):
    return f"<a href='https://dexscreener.com/solana/{pair}'>DexScreener</a> · <code>{tok}</code>"

_grid_retry = 0
def grid():
    """The grid paper bot (gridbot.py), or None. Downloads the file once if /update didn't know about it yet."""
    global _grid_retry
    if not os.path.exists("gridbot.py"):
        if time.time() < _grid_retry: return None
        _grid_retry = time.time() + 300
        try:
            r = requests.get("https://raw.githubusercontent.com/jykc16/Memecoin_scanner/main/gridbot.py", timeout=30)
            r.raise_for_status(); compile(r.text, "gridbot.py", "exec")
            open("gridbot.py", "w", encoding="utf-8", newline="\n").write(r.text)
        except Exception as e: print("Could not get gridbot.py:", e); return None
    import gridbot
    return gridbot

def check_grid(pairs=None):
    """Grid bot: sell at target / add lots. A problem here never stops the main bot."""
    try:
        g = grid()
        want = set(g.pairs()) if g else set()
        if not want: return
        if pairs is None: pairs = ds_pairs(list(want))
        g.check({p["baseToken"]["address"]: _px(p) for p in pairs if p["pairAddress"] in want}, tg_send, paper_link, MIN_LIQ)
    except Exception as e: print("GRID error:", type(e).__name__, e)

def open_grid(calm):
    """Grid bot: start on new coins after a scan. Same filters as the main bot, including 'skip wild coins'."""
    if not PAPER_TRADING: return
    try:
        g, sk = grid(), _load_skips()
        fresh = {p["pairAddress"]: p for p in ds_pairs([p["pairAddress"] for p in calm])} if g and calm else {}
        if g: g.open_new([fresh[p["pairAddress"]] for p in calm if p["pairAddress"] in fresh and passes(fresh[p["pairAddress"]])],
                         _px, lambda b: is_skipped(b, sk), rug_ok)
    except Exception as e: print("GRID error:", type(e).__name__, e)

def grid_pairs():
    try: g = grid(); return g.pairs() if g else []
    except Exception as e: print("GRID error:", type(e).__name__, e); return []

def check_open_positions():
    """Fast check of coins the paper wallet holds: TP / add / stop loss, using DexScreener prices only."""
    import paper
    held = paper._load()["open"]
    mine = {o["pair"] for o in held.values()}
    both = list(mine | set(grid_pairs()))              # one price request for both bots
    if not both: return 0
    got = ds_pairs(both)
    check_grid(got)
    if not held: return 0
    pairs = [p for p in got if p["pairAddress"] in mine]
    prices = {p["baseToken"]["address"]: _px(p) for p in pairs}
    active = {p["baseToken"]["address"] for p in pairs if passes(p)}
    paper.update([], prices, tg_send, paper_link, active)
    return len(held)

def manual_close(which=None):
    """Telegram /closeall or /close SYMBOL: sell at the latest DexScreener price."""
    import paper
    held = paper._load()["open"]
    pairs = ds_pairs([o["pair"] for o in held.values()])
    prices = {p["baseToken"]["address"]: _px(p) for p in pairs}
    paper.close_positions(prices, tg_send, paper_link, which)

def setups_text():
    import paper as P
    on = lambda x: "✅" if x else "❌"
    lines = ["⚙️ <b>SETUPS IN USE</b>", "",
             "<b>Buy setups</b>",
             f"{on(SUDDEN_DROP)} ⚡ Sudden drop: -{SUDDEN_PCT}% in ~15 min, with uptrend or support",
             f"{on(DIP_BUY)} 📉 1h dip {DIP_MIN_PCT}-{DIP_MAX_PCT}%, with uptrend or support",
             f"{on(DIP_BUY and BIG_DROP_BUY)} 📉 1h big drop over {DIP_MAX_PCT}%, at support only",
             f"{on(PUMP_PULLBACK)} 🚀 Pump pullback: +{PUMP_MIN_PCT}% in {PUMP_HOURS}h, pulled back {FIB_MIN*100:.0f}-{FIB_MAX*100:.0f}% ({PUMP_TF}m candles)",
             f"{on(TREND_PULLBACK)} 📈 Trend pullback: +{TP_MIN_RUN}% in 24h, -{TP_PULL_MIN}-{TP_PULL_MAX}% from high, on support with support below",
             f"{on(SUPPORT_OVERSOLD_BUY)} 🎯 Support + 5m oversold"
             + (" + uptrend" if SUPPORT_NEEDS_UPTREND else "") + (" + support below" if SUPPORT_NEEDS_BACKUP else ""),
             f"{on(LADDER)} 🪜 Support ladder: 1h drop {LADDER_DROP:g}%+ onto support, buy again at the next supports, cut {P.LADDER_BREAK_PCT:g}% under the last",
             f"{on(SCALP)} ⚡ Scalp",
             f"{on(BLEED_FILTER and BLEED_SUPPORT_BUY)} 🩸 Bleed dip on support: bleeding coin, 5m oversold, on support with support below", "",
             "<b>Filters</b>",
             f"{on(SWING_6H_MAX)} 🎢 Skip wild coins: 6h high/low swing over {SWING_6H_MAX:g}%",
             f"{on(RUG_CHECK)} 🛡 Rug check · {on(BLEED_FILTER)} 🩸 Bleeding charts (over {BLEED_MAX_DD}% below 3d peak or 1h downtrend)",
             f"{on(P.LEARN)} 🧠 Learn from losing trades · ✅ Active coins (1h vol ≥ ${MIN_VOL_1H/1000:.0f}K, ≥{MIN_TXNS_1H} trades)",
             f"DexScreener: liq ≥ ${MIN_LIQ/1000:.0f}K · FDV ≥ ${MIN_FDV/1000:.0f}K · age ≥ {MIN_AGE_H}h · 24h vol ≥ ${MIN_VOL24/1000:.0f}K", "",
             "<b>Trade rules</b>",
             f"Entry {P.ENTRY_SOL:g} SOL · add {P.ADD_SOL:g} SOL every -{P.DCA_STEP_PCT}% (max {P.MAX_ADDS})",
             ("TP +%g%%" % P.TP_MIN_PCT if P.TP_FIXED else f"TP +{P.TP_MIN_PCT}-{P.TP_MAX_PCT}%")
             + (f" · 🚀 sudden pump (+{P.RUNNER_JUMP}% in 5 min): " + (f"sell {P.RUNNER_HALF:g}% at once, " if P.RUNNER_HALF else "") + f"hold{' the rest' if P.RUNNER_HALF else ''}, sell {P.RUNNER_TRAIL}% below the peak" if P.RUNNER else ""),
             ((f"Stop loss -{P.STOP_LOSS_SOL:g} SOL/coin · " if P.STOP_LOSS_SOL else "No SOL stop loss · ")
              + (f"cut loss if MC under ${P.MC_CUT_USD/1000:.0f}K · " if P.MC_CUT_USD else "")
              + (f"no re-buy {P.SL_COOLDOWN_H:g}h after any losing trade" if P.SL_COOLDOWN_H else "can re-buy right after a loss")),
             f"Max {P.MAX_OPEN} coins · {P.RESERVE_SOL:g} SOL reserve · daily +{P.DAILY_TARGET_SOL:g} target"
             + (f" / -{P.DAILY_LOSS_LIMIT_SOL:g} loss limit" if P.DAILY_LOSS_LIMIT_SOL else " · no daily loss limit"),
             f"{on(P.REALISTIC)} Realistic fills: price impact from liquidity + {P.SLIPPAGE_PCT}% slippage + {P.FEE_PCT}% fee each way"]
    return "\n".join(lines)

_bt_running = {"on": False}

def _run_backtest_job():
    """Runs backtest.py's wallet test on the PC and sends a compact result to Telegram."""
    import importlib, io, contextlib, traceback
    try:
        import backtest as bt
        importlib.reload(bt)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            data = bt.load_data()
            sigs = [bt.signals(d5, d15, d1h) for _, d5, d15, d1h in data]
        if not data:
            tg_send("🧪 Backtest: no coin data could be downloaded."); return
        rows = []
        for real in bt.COST_TESTS:
            for pname0, prof in bt.PROFILES:
              for slabel, sset in getattr(bt, "SETUP_SETS", [("bot", None)]):
                pname = f"{pname0} | {slabel}"
                r = bt.wallet_test(data, sigs, (bt.DAILY_LOSS_TESTS or [0])[0], None,
                                   (bt.RUNNER_TESTS or [True])[-1], (bt.BLEED_TESTS or [True])[-1], real, prof, (), sset)
                rows.append((real, pname, r))
        days = sum((d5["t"].iloc[-1] - d5["t"].iloc[0]) / 86400 for _, d5, _, _ in data) / len(data)
        lines = [f"🧪 <b>BACKTEST</b> · {len(data)} coins · ~{days:.1f} days · setups: {', '.join(bt.WALLET_SETUPS)}"]
        for real in bt.COST_TESTS:
            lines += ["", "<b>" + ("REALISTIC fills" if real else "Paper fills") + "</b>"]
            for rr, pname, r in rows:
                if rr != real: continue
                lines.append(f"<b>{html.escape(pname)}</b>\n   P&L {r['pnl']:+.2f} · win {r['wins']/max(1,r['trades'])*100:.0f}% "
                             f"({r['trades']}) · cuts {r['sl']} · max drop {-r['dd']:+.2f} · days {r['green']}/{r['red']}")
        use = [x for x in rows if x[0] == (True in bt.COST_TESTS) and x[2]["pnl"] > 0 and "| best" not in x[1]]   # never pick a best-case row
        if use:
            score = lambda r: r["pnl"] / max(0.5, r["dd"]) + r["wins"] / max(1, r["trades"])
            best = max(use, key=lambda x: score(x[2]))
            lines += ["", f"⭐ <b>Steadiest profitable:</b> {html.escape(best[1])}"]
        else:
            lines += ["", "⚠️ No setting was profitable in the worst case."]
        tg_send("\n".join(lines)[:4000])
    except Exception as e:
        traceback.print_exc(); tg_send(f"🧪 Backtest error: {e}")
    finally:
        _bt_running["on"] = False

# ---------- /set: change settings from Telegram (saved in settings.json, kept after restarts) ----------
SETTINGS_FILE = "settings.json"
SET_NUM = {   # name: (module, variable, what it is)
    "reserve":  ("paper", "RESERVE_SOL",      "SOL kept for adds only"),
    "tp":       ("paper", "TP_MIN_PCT",       "take profit % (minimum)"),
    "tptrail":  ("paper", "TP_TRAIL_AFTER",   "every coin: after TP, sell X% below the peak (0 = off)"),
    "pumptrail":("paper", "RUNNER_TRAIL",     "sudden pump: sell X% below the peak"),
    "pumphalf": ("paper", "RUNNER_HALF",      "sudden pump: sell X% of the coin at the start, the rest rides (0 = off, 50 = half)"),
    "pumpjump": ("paper", "RUNNER_JUMP",      "sudden pump = up X% within 5 min"),
    "entry":    ("paper", "ENTRY_SOL",        "first buy SOL"),
    "add":      ("paper", "ADD_SOL",          "each add SOL"),
    "maxcoins": ("paper", "MAX_OPEN",         "max coins at once"),
    "maxadds":  ("paper", "MAX_ADDS",         "max adds per coin"),
    "step":     ("paper", "DCA_STEP_PCT",     "add after every -X%"),
    "cut":      ("paper", "STOP_LOSS_SOL",    "cut a coin at -X SOL (0 = off)"),
    "target":   ("paper", "DAILY_TARGET_SOL", "daily profit target SOL"),
    "timeexit": ("paper", "TIME_LIMIT_H",     "break-even exit after X hours (0 = off)"),
    "cooldown": ("paper", "SL_COOLDOWN_H",    "hours to wait before re-buying a coin after a loss (0 = no wait)"),
    "minliq":   ("scanner", "MIN_LIQ",        "min pool liquidity $"),
    "swing6h":  ("scanner", "SWING_6H_MAX",   "skip coins with 6h swing over X% (0 = off)"),
    "ladderdrop": ("scanner", "LADDER_DROP",  "Support ladder: 1h drop of at least X%"),
    "pumptf":   ("scanner", "PUMP_TF",        "Pump pullback candle size in minutes: 5 or 15"),
    "supportbreak": ("paper", "SUPPORT_BREAK_PCT", "Support + oversold: cut if X% under the support (0 = off)"),
}
SET_SWITCH = {  # name: (variable, setup)
    "sudden":  ("SUDDEN_DROP",          "Sudden drop"),
    "dip":     ("DIP_BUY",              "1h dip"),
    "pump":    ("PUMP_PULLBACK",        "Pump pullback"),
    "trend":   ("TREND_PULLBACK",       "Trend pullback"),
    "support": ("SUPPORT_OVERSOLD_BUY", "Support + oversold"),
    "ladder":  ("LADDER",               "Support ladder"),
    "learn":   ("LEARN",                "Skip coins that look like past losers"),
}

def _mod(name):
    import sys, paper
    return paper if name == "paper" else sys.modules[__name__]

def _switch_mod(k): return _mod("paper" if k == "learn" else "scanner")
def _switch_what(k): return SET_SWITCH[k][1] + ("" if k == "learn" else " setup")

def _load_settings():
    try: return json.load(open(SETTINGS_FILE, encoding="utf-8"))
    except Exception: return {}

def apply_settings():
    for k, v in _load_settings().items():
        try:
            if k in SET_NUM: m, var, _ = SET_NUM[k]; setattr(_mod(m), var, v)
            elif k in SET_SWITCH: setattr(_switch_mod(k), SET_SWITCH[k][0], bool(v))
        except Exception as e: print("Setting", k, "not applied:", e)

def settings_text():
    lines = ["⚙️ Settings now (change with /set NAME VALUE)"]
    saved = _load_settings()
    for k, (m, var, what) in SET_NUM.items():
        lines.append(f"{k} = {getattr(_mod(m), var, '?'):g} · {what}" + (" ✏️" if k in saved else ""))
    for k, (var, what) in SET_SWITCH.items():
        lines.append(f"{k} = {'on' if getattr(_switch_mod(k), var, False) else 'off'} · {_switch_what(k)}" + (" ✏️" if k in saved else ""))
    lines.append("✏️ = changed by /set · /set reset = back to file defaults")
    return "\n".join(lines)

def set_command(txt):
    p = txt.split()
    if len(p) == 2 and p[1] == "reset":
        if os.path.exists(SETTINGS_FILE): os.remove(SETTINGS_FILE)
        return "♻️ /set changes removed. Restarting to load the defaults..." , True
    if len(p) != 3:
        return "Use /set NAME VALUE, e.g. /set reserve 3 or /set sudden off\n\n" + settings_text(), False
    k, v = p[1], p[2]
    saved = _load_settings()
    if k in SET_NUM:
        try: val = float(v)
        except ValueError: return f"'{v}' is not a number.", False
        if val < 0 or (k in ("entry", "add", "maxcoins") and val <= 0): return "Value is too low.", False
        if k in ("maxcoins", "maxadds", "pumptf"): val = int(val)
        if k == "pumptf" and val not in (5, 15): return "Use /set pumptf 5 or /set pumptf 15", False
        if k == "pumphalf" and val > 90: return "Use 0 (off) to 90, e.g. /set pumphalf 50", False
        if k == "reserve" and val > 10: return "Reserve can't be more than the 10 SOL wallet.", False
        m, var, what = SET_NUM[k]; setattr(_mod(m), var, val); saved[k] = val
        msg = f"✅ {k} = {val:g} ({what})"
    elif k in SET_SWITCH:
        if v not in ("on", "off"): return f"Use /set {k} on or /set {k} off", False
        var, what = SET_SWITCH[k]; setattr(_switch_mod(k), var, v == "on"); saved[k] = (v == "on")
        msg = f"✅ {_switch_what(k)}: {v.upper()}"
    else:
        return f"Unknown setting '{k}'.\n\n" + settings_text(), False
    json.dump(saved, open(SETTINGS_FILE, "w", encoding="utf-8"), indent=1)
    return msg + "\nActive now and kept after restarts.", False

# ---------- /skip: coins the bot must never buy (saved in skip_coins.json, kept after restarts and /set reset) ----------
SKIP_FILE = "skip_coins.json"

def _load_skips():
    try: return json.load(open(SKIP_FILE, encoding="utf-8"))
    except Exception: return []

def is_skipped(tok, skips=None):
    """Match by coin name or contract address (Telegram commands arrive in lower case)."""
    skips = _load_skips() if skips is None else skips
    return (tok.get("symbol") or "").strip().lower() in skips or (tok.get("address") or "").lower() in skips

def skip_command(txt):
    cmd, _, name = txt.strip().lower().partition(" ")
    name = name.strip().lstrip("$"); skips = _load_skips(); e = html.escape
    if cmd == "/unskip" and name:
        if name not in skips: return f"{e(name.upper())} is not on the skip list."
        skips.remove(name); msg = f"✅ {e(name.upper())} removed. The bot can buy it again."
    elif cmd == "/skip" and name:
        if name not in skips: skips.append(name)
        msg = f"🚫 {e(name.upper())} will not be bought again. Undo: /unskip {e(name)}"
        import paper
        held = [o["sym"] for t, o in paper._load()["open"].items() if is_skipped({"symbol": o["sym"], "address": t}, [name])]
        if held: msg += f"\n⚠️ You still hold it and it can still get adds. Sell now: /close {e(held[0].strip())}"
    else:
        return ("🚫 Skip list: " + (", ".join(e(x.upper() if len(x) < 30 else x) for x in skips) or "empty")
                + "\n/skip NAME or /skip ADDRESS to add · /unskip NAME to remove")
    json.dump(skips, open(SKIP_FILE, "w", encoding="utf-8"), indent=1)
    return msg

def handle_command(txt):
    """Telegram commands handled here, so new ones only need scanner.py."""
    if txt.startswith("/resetwallet"):
        import paper as P
        if txt.split()[-1] != "yes":
            return ("⚠️ This starts a new 10 SOL paper wallet. Open coins are dropped and P&L starts from 0.\n"
                    "Old trades are saved in the backup folder. To confirm, type: /resetwallet yes")
        return P.reset_wallet()
    if txt.split()[0] == "/forget":
        import paper as P
        return P.forget(txt.partition(" ")[2])
    if txt.startswith("/why"):
        return why_text()
    if txt.split()[0] in ("/skip", "/unskip", "/skips"):
        return skip_command(txt)
    if txt.startswith("/settings"):
        return settings_text()
    if txt.startswith("/set ") or txt == "/set":
        msg, restart = set_command(txt)
        if restart:
            tg_send(msg); import time as _t; _t.sleep(2); os._exit(3)
        return msg
    if txt.startswith("/setups") or txt.startswith("/setup"):
        return setups_text()
    if txt.split()[0] in ("/gridpnl", "/gridoff", "/gridon", "/gridclose"):
        g = grid()
        if not g: return "Could not download the grid bot from GitHub. Try again in 5 minutes."
        return g.command(txt, tg_send, paper_link, check_grid)
    if txt.startswith("/onegrid"):
        if _bt_running["on"]: return "🧪 A test is already running, please wait."
        import threading
        if "fresh" in txt and os.path.exists("onegrid_cache.pkl"): os.remove("onegrid_cache.pkl")
        def job():
            try:
                import importlib, grid_test; importlib.reload(grid_test)
                grid_test.one_main(report=lambda t: tg_send("<pre>" + html.escape(t) + "</pre>"))
            except Exception as e: tg_send(f"One-coin grid test error: {html.escape(str(e))}")
            finally: _bt_running["on"] = False
        _bt_running["on"] = True
        threading.Thread(target=job, daemon=True).start()
        return "🧪 One-coin grid test started on this PC. The first run downloads candles and can take 30 min or more. Results will be sent here."
    if txt.startswith("/lotgrid"):
        if _bt_running["on"]: return "🧪 A test is already running, please wait."
        import threading
        if "fresh" in txt and os.path.exists("grid_cache.pkl"): os.remove("grid_cache.pkl")
        def job():
            try:
                import importlib, grid_test; importlib.reload(grid_test)
                grid_test.lot_main(report=lambda t: tg_send("<pre>" + html.escape(t) + "</pre>"))
            except Exception as e: tg_send(f"Lot grid test error: {html.escape(str(e))}")
            finally: _bt_running["on"] = False
        _bt_running["on"] = True
        threading.Thread(target=job, daemon=True).start()
        return ("🧪 Lot grid test started" + (" with saved data (about 1 min)." if os.path.exists("grid_cache.pkl")
                else " - downloading 1-minute candles (about 40 min).") + "\nResults will be sent here.")
    if txt.startswith("/gridtest"):
        if _bt_running["on"]: return "🧪 A test is already running, please wait."
        import threading
        if not os.path.exists("grid_test.py"): return "grid_test.py is not in the scanner folder. Type /update first."
        if "fresh" in txt and os.path.exists("grid_cache.pkl"): os.remove("grid_cache.pkl")
        def job():
            try:
                import importlib, grid_test; importlib.reload(grid_test)
                grid_test.main(report=lambda t: tg_send("<pre>" + html.escape(t) + "</pre>"))
            except Exception as e: tg_send(f"Grid test error: {html.escape(str(e))}")
            finally: _bt_running["on"] = False
        _bt_running["on"] = True
        threading.Thread(target=job, daemon=True).start()
        return ("🧪 Grid scalp test started" + (" with saved data (about 1 min)." if os.path.exists("grid_cache.pkl")
                else " - downloading 1-minute candles (about 15-20 min).") + "\nResults will be sent here.")
    if txt.startswith("/backtest"):
        if _bt_running["on"]: return "🧪 A backtest is already running, please wait."
        import threading
        if not os.path.exists("backtest.py"): return "backtest.py is not in the scanner folder."
        fresh = "fresh" in txt
        if fresh and os.path.exists("bt_cache.pkl"): os.remove("bt_cache.pkl")
        _bt_running["on"] = True
        threading.Thread(target=_run_backtest_job, daemon=True).start()
        cached = os.path.exists("bt_cache.pkl")
        return ("🧪 Backtest started" + (" with saved data (about 1-2 min)." if cached else
                " - downloading fresh data (about 30-40 min; new trades may be slower meanwhile).")
                + "\nResults will be sent here.")
    return ("❓ Unknown command. Type /help for the list.\n"
            "If you just typed /update, wait 5 min and /update again (GitHub can be a few minutes behind).")

def run_paper(cands, signals):
    import paper
    held = paper._load()["open"]
    safe, skips = [], _load_skips()
    for sig in signals:                                # rug check only coins we might actually buy
        mint, sym = sig[0]["baseToken"]["address"], sig[0]["baseToken"]["symbol"]
        if SCANS: SCANS[-1]["signals"].add(sym.strip())
        if mint in held: _note(sym, "already holding it"); continue
        if is_skipped(sig[0]["baseToken"], skips):
            _note(sym, "on your /skip list")
            print(f"SKIP LIST blocked {sig[0]['baseToken']['symbol']}"); continue
        ok, why = rug_ok(mint)
        if ok: safe.append(sig)
        else:
            _note(sym, f"rug check: {why}")
            print(f"RUG CHECK blocked {sig[0]['baseToken']['symbol']}: {why}")
    signals = safe
    prices = {p["baseToken"]["address"]: _px(p) for p in cands}
    active = set(prices)                               # passed all filters this scan
    held = paper._load()["open"]
    missing = [o["pair"] for t, o in held.items() if t not in prices]
    for p in ds_pairs(missing):                       # coins we hold that left the trending list
        prices[p["baseToken"]["address"]] = _px(p)
        if passes(p): active.add(p["baseToken"]["address"])
    paper.WHY.clear()
    st = paper.update(signals, prices, tg_send, paper_link, active)
    for sym, why in list(paper.WHY):
        if why is not None: _note(sym, why)
        elif SCANS: SCANS[-1]["bought"].append(sym)
    print("PAPER:", paper._summary(st))

# ---------- /why: what happened in the last scans (kept in memory, starts empty after a restart) ----------
SCANS = []          # last 36 scans = about 3 hours

def _note(sym, why):
    """Remember why a coin with a buy signal was not bought."""
    if SCANS: SCANS[-1]["blocks"].append((str(sym).strip(), why))

def why_text():
    now, e = time.time(), html.escape
    ago = lambda t: f"{(now - t) / 60:.0f} min ago"
    done = [x for x in SCANS if x.get("end")]
    if not done:
        return ("🔎 The first scan since the bot started is still running. Try /why again in a few minutes."
                if SCANS else "🔎 No scan has run yet. Try again in a few minutes.")
    x = done[-1]; lines = ["🔎 <b>WHY NO TRADE</b>", "", f"<b>Last scan</b>: finished {ago(x['end'])}"]
    if not SCANS[-1].get("end"): lines.append(f"New scan running now (started {ago(SCANS[-1]['start'])})")
    elif now - x["end"] > 15 * 60: lines.append("⚠️ No scan for over 15 min. Try /restart")
    if x.get("error"): lines.append(f"⚠️ The scan stopped with an error: {e(x['error'][:200])}")
    lines.append(f"Coins checked: {x['coins']} · with a buy signal: {len(x['signals'])} · bought: {len(x['bought'])}")
    if x["coins"] == 0 and not x.get("error"): lines.append("⚠️ No coin passed the basic filters, or the price sites did not answer")
    if x["nochart"]: lines.append(f"⚠️ No chart data for {x['nochart']} coins (price site too busy)")
    seen = list(dict.fromkeys(x["blocks"]))
    for sym, why in seen[:12]: lines.append(f"• {e(sym)}: {e(why)}")
    if not x["signals"] and x["coins"] and not x.get("error"): lines.append("• No coin has a buy setup right now")
    tot = {}
    for d in done:
        for sym, why in set(d["blocks"]): tot.setdefault(why.split(":")[0], set()).add(sym)
    lines += ["", f"<b>Since {ago(done[0]['start'])}</b>: {len(done)} scans · "
              f"{len(set(y for d in done for y in d['signals']))} coins with a signal · {sum(len(d['bought']) for d in done)} buys"]
    for why, syms in sorted(tot.items(), key=lambda k: -len(k[1])): lines.append(f"• {e(why)}: {len(syms)} coins")
    return "\n".join(lines)

def main():
    SCANS.append({"start": time.time(), "coins": 0, "nochart": 0, "signals": set(), "bought": [], "blocks": []})
    del SCANS[:-36]
    cur = SCANS[-1]
    try: _scan()
    except Exception as ex:
        cur["error"] = f"{type(ex).__name__}: {ex}"; raise
    finally: cur["end"] = time.time()

# ---------- One scan ----------
def _scan():
    if not TG_TOKEN or not TG_CHAT_ID:
        print("Missing TG_TOKEN / TG_CHAT_ID secrets"); return
    last_alert, last_price = load_state()
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        tg_send("🤖 GitHub scanner running ✅ (manual test)")
    t0 = time.time()
    cands = get_candidates()
    print(f"[{datetime.now(timezone(timedelta(hours=8))):%Y-%m-%d %H:%M:%S}] {len(cands)} coins passed filters")
    calm = []                                          # coins the grid bot may start on (see open_grid)
    table, n_sent, signals = [], 0, []
    if SCANS: SCANS[-1]["coins"] = len(cands)
    for p in cands:
        tok = p["baseToken"]["address"]
        pc = p.get("priceChange") or {}
        m5, h1 = float(pc.get("m5") or 0), float(pc.get("h1") or 0)
        price = float(p.get("priceUsd") or 0)
        since = None
        prev = last_price.get(tok)
        if prev and prev[1] > 0 and price > 0 and time.time() - prev[0] < 3 * 3600:
            chg = (price / prev[1] - 1) * 100
            if chg <= DROP_SINCE_LAST_PCT:
                since = (chg, (time.time() - prev[0]) / 60)
        if price > 0: last_price[tok] = [time.time(), price]
        if DROP_ALERT and (m5 <= DROP_5M_PCT or h1 <= DROP_1H_PCT or since):
            key = tok + ":drop"
            if time.time() - last_alert.get(key, 0) > COOLDOWN_MIN * 60:
                alert(build_drop_msg(p, m5, h1, since))
                last_alert[key] = time.time(); n_sent += 1
        tx = (p.get("txns") or {}).get("h1") or {}
        buy_ratio = (tx.get("buys", 0) + 1) / (tx.get("sells", 0) + 1)
        res = {"5m": None, "15m": None, "1h": None}
        row = {"symbol": p["baseToken"]["symbol"], "buy/sell": round(buy_ratio, 2)}
        dfs = {}
        for tf in TIMEFRAMES:
            dfs[tf] = candles(p["pairAddress"], tf)
            res[tf] = analyze(dfs[tf])
        if SCANS and not len(dfs["5m"]): SCANS[-1]["nochart"] += 1
        sw6 = swing_6h(dfs)
        if sw6 > 0 and not (SWING_6H_MAX and sw6 > SWING_6H_MAX): calm.append(p)   # no chart or wild coin: not for the grid
        os_tfs = [tf for tf, a in res.items() if a and a["oversold"]]   # oversold on 5m / 15m / 1h
        ok = bool(os_tfs)
        dip = h1 <= -DIP_MIN_PCT if DIP_BUY else False
        big_dip = h1 < -DIP_MAX_PCT
        if big_dip and not BIG_DROP_BUY: dip = False
        zone = find_support([dfs[tf] for tf in SUPPORT_TFS], price) if (ok or dip) else None
        trend_up = uptrend_1h(dfs["1h"]) if dip and not big_dip else False   # big drop: support only
        if dip and (trend_up or zone):
            why = "uptrend" if trend_up else "support"
            if trend_up and zone: why = "uptrend + support"
            signals.append((p, [f"1h dip {h1:.0f}% ({why})"], zone))
            dkey = tok + ":dip"
            if time.time() - last_alert.get(dkey, 0) > COOLDOWN_MIN * 60:
                msg = (f"📉 <b>DIP BUY SETUP</b>  1h {h1:+.1f}% · {why}\n"
                       f"<b>{html.escape(p['baseToken']['symbol'])}</b> · price ${price:.8g} · "
                       f"MC {fmt_usd(p.get('marketCap') or p.get('fdv'))}\n"
                       + (support_text(zone) + "\n" if zone else "")
                       + ("📈 1h trend still up (EMA21 above EMA50)\n" if trend_up else "")
                       + f"<code>{tok}</code>\n<a href='https://dexscreener.com/solana/{p['pairAddress']}'>DexScreener</a>")
                alert(msg); last_alert[dkey] = time.time(); n_sent += 1
        # ---- sudden drop (5m) ----
        sd = sudden_drop(dfs["5m"], price) if SUDDEN_DROP else None
        if sd is not None:
            if zone is None: zone = find_support([dfs[tf] for tf in SUPPORT_TFS], price)
            up = uptrend_1h(dfs["1h"])
            if up or zone:
                why = " + ".join(x for x, y in (("uptrend", up), ("support", zone)) if y)
                signals.append((p, [f"sudden drop {sd:.0f}% in 15m ({why})"], zone))
                if time.time() - last_alert.get(tok + ":sudden", 0) > COOLDOWN_MIN * 60:
                    alert(f"⚡ <b>SUDDEN DROP BUY SETUP</b>  {sd:+.1f}% in ~15 min · {why}\n"
                            f"<b>{html.escape(p['baseToken']['symbol'])}</b> · price ${price:.8g} · "
                            f"MC {fmt_usd(p.get('marketCap') or p.get('fdv'))}\n"
                            + (support_text(zone) + "\n" if zone else "")
                            + f"<code>{tok}</code>\n<a href='https://dexscreener.com/solana/{p['pairAddress']}'>DexScreener</a>")
                    last_alert[tok + ":sudden"] = time.time(); n_sent += 1
        # ---- scalp: 5m volume breakout ----
        sc = scalp_signal(dfs["5m"], dfs["15m"], p) if SCALP else None
        if sc:
            signals.append((p, [f"scalp breakout vol x{sc['vol_x']:.1f}"], None))  # paper BUY candidate
            row["scalp"] = f"x{sc['vol_x']:.1f}"
        # ---- trend pullback onto support (15m / 1h) ----
        tpb = trend_pullback(dfs["15m"], dfs["1h"], price) if TREND_PULLBACK else None
        if tpb:
            z = zone if zone is not None else find_support([dfs[tf] for tf in SUPPORT_TFS], price)
            if z and z.get("below"):                               # on support, with more support below
                zone = z
                signals.append((p, [f"trend pullback: ran +{tpb['run']:.0f}%, now -{tpb['pull']:.0f}% from high, on support"], z))
                row["trend_pb"] = f"-{tpb['pull']:.0f}%"
        # ---- pump then pull back (PUMP_TF candles) ----
        pb = pump_pullback(dfs["5m"], dfs["15m"], price) if PUMP_PULLBACK else None
        if pb:
            if zone is None: zone = find_support([dfs[tf] for tf in SUPPORT_TFS], price)
            signals.append((p, [f"pump +{pb['pump']:.0f}% → pullback {pb['retr']:.0f}%"], zone))  # paper BUY candidate
            if time.time() - last_alert.get(tok + ":pump", 0) > COOLDOWN_MIN * 60:
                alert(f"🚀 <b>PUMP PULLBACK SETUP</b>  pumped +{pb['pump']:.0f}%, pulled back {pb['retr']:.0f}%\n"
                        f"<b>{html.escape(p['baseToken']['symbol'])}</b> · price ${price:.8g} · "
                        f"MC {fmt_usd(p.get('marketCap') or p.get('fdv'))}\n"
                        f"Pump ${pb['low']:.8g} → ${pb['high']:.8g} · buy zone 38–62% retrace\n"
                        + (support_text(zone) + "\n" if zone else "")
                        + f"<code>{tok}</code>\n<a href='https://dexscreener.com/solana/{p['pairAddress']}'>DexScreener</a>")
                last_alert[tok + ":pump"] = time.time(); n_sent += 1
        # ---- support ladder: buy at each support, cut under the last one ----
        lad = support_ladder(dfs["15m"], dfs["1h"], price) if LADDER and h1 <= -LADDER_DROP else None
        if lad:
            signals.append((p, [f"support ladder: 1h {h1:.0f}%"],
                            {"low": lad["s1"], "high": lad["s1"], "ladder": [x for x in (lad["s2"], lad["final"]) if x]}))
        row["setup"] = " ".join(x for x, y in (("SUDDEN", sd is not None), ("PUMP-PB", pb)) if y) or "-"
        # ---- support + 5m oversold (must stay above the bleeding filter and fingerprint below) ----
        if ok and "5m" in os_tfs and (zone or not BUY_NEEDS_SUPPORT):
            up = uptrend_1h(dfs["1h"], dfs["15m"]) if SUPPORT_NEEDS_UPTREND else True
            backup = (zone or {}).get("below") is not None if SUPPORT_NEEDS_BACKUP else True
            row["trend"] = "UP" if up else "down"
            row["backup"] = "yes" if backup else "LAST"
            if up and backup and SUPPORT_OVERSOLD_BUY:
                signals.append((p, os_tfs, zone))       # paper BUY candidates
        bl = bleeding(dfs["15m"], dfs["1h"], price) if BLEED_FILTER else None
        if bl:                                             # bleeding chart: drop every buy signal for this coin
            before = len(signals)
            if SCANS and any(x[0] is p for x in signals):
                SCANS[-1]["signals"].add(p["baseToken"]["symbol"].strip()); _note(p["baseToken"]["symbol"], f"bleeding chart: {bl}")
            signals = [x for x in signals if x[0] is not p]
            row["bleed"] = bl
            if len(signals) < before: print(f"BLEED FILTER skipped {p['baseToken']['symbol']}: {bl}")
            if BLEED_SUPPORT_BUY and res.get("5m") and res["5m"]["oversold"]:
                z = zone if zone is not None else find_support([dfs[tf] for tf in SUPPORT_TFS], price)
                if z and z.get("below"):                   # on support, and another support below it
                    signals.append((p, [f"bleed dip on support ({bl})"], z))
                    row["bleed"] = bl + " BUY-SUPPORT"
        if any(x[0] is p for x in signals):                # chart fingerprint for the "learn from losses" filter
            fp = fingerprint(p, dfs, price)
            signals = [(x[0], x[1], x[2] if len(x) > 2 else None, fp) if x[0] is p else x for x in signals]
        row["dip"] = (f"{h1:.0f}% " + ("UP" if trend_up else "") + ("SUP" if zone else "")) if dip else "-"
        row["support"] = f"{zone['low']:.3g}-{zone['high']:.3g}" if zone else "-"
        row.update({f"K/D_{tf}": f"{a['k']:.0f}/{a['d']:.0f}{' OS' if a['oversold'] else ''}" if a else "-"
                    for tf, a in res.items()})
        row["signal"] = ok
        table.append(row)
        if SWING_6H_MAX and any(x[0] is p for x in signals):
            sw = swing_6h(dfs)
            if sw > SWING_6H_MAX:                          # wild coin: drop every buy signal for it
                signals = [x for x in signals if x[0] is not p]
                if SCANS: SCANS[-1]["signals"].add(p["baseToken"]["symbol"].strip())
                _note(p["baseToken"]["symbol"], f"too wild: 6h swing {sw:.0f}%")
                print(f"SWING FILTER skipped {p['baseToken']['symbol']}: 6h swing {sw:.0f}%")
        key = tok + ":os:" + "+".join(os_tfs)        # new timeframe oversold = new alert
        if ok and time.time() - last_alert.get(key, 0) > COOLDOWN_MIN * 60:
            alert(build_msg(p, res, buy_ratio, os_tfs, zone))
            last_alert[key] = time.time(); n_sent += 1
    if table:
        print(pd.DataFrame(table).to_string(index=False))
    save_state(last_alert, last_price)
    if PAPER_TRADING:
        run_paper(cands, signals)
        open_grid(calm)
    print(f"Sent {n_sent} signal(s) · scan took {time.time()-t0:.0f}s")

if __name__ == "__main__":
    main()

try: apply_settings()          # /set changes saved earlier
except Exception as _e: print('settings.json not applied:', _e)
