"""UBR Desk: a TradingView-style watchlist and chart app that runs on your own PC.

  Double-click "0 - START HERE - UBR Desk.bat", or:  C:\\venvs\\swing\\Scripts\\python.exe desk_app.py

It starts a small local server at http://127.0.0.1:8765 (reachable only from this PC) and opens it in your browser.
Folders, watchlists and indicator settings are saved in desk_data.json next to this file (never committed).
Prices come from Yahoo Finance (end of day, hourly bars for the last ~2 years) and are cached per day in cache/.
"""
import json
from urllib.parse import unquote
import os
import pickle
import subprocess
import threading
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import yfinance as yf

import investright as IR
from data import slot

ROOT = Path(__file__).parent
WEB = ROOT / "desk"
STORE = ROOT / "desk_data.json"
CACHE = ROOT / "cache" / "desk"
CACHE.mkdir(parents=True, exist_ok=True)
HOST, PORT = "127.0.0.1", 8765
LOCK = threading.RLock()
MEM: dict = {}


# ----------------------------------------------------------------------------------------- symbols
def norm(sym: str) -> str:
    """HFCL -> HFCL.NS ; CFF.BO, ^NSEI, OBSCP-SM.NS kept as they are."""
    s = sym.strip().upper()
    if not s:
        return s
    if s.startswith("^") or "." in s or "=" in s:
        return s
    return s + ".NS"


def _names() -> pd.DataFrame:
    rows = []
    f = ROOT / "nifty500.csv"
    if f.exists():
        n = pd.read_csv(f)
        rows += [dict(t=f"{s}.NS", s=s, n=c, x=f"NSE · {cap}") for s, c, cap in zip(n.Symbol, n["Company Name"], n.Cap)]
    f = ROOT / "my_stocks.csv"
    if f.exists():
        m = pd.read_csv(f, dtype=str).fillna("")
        rows += [dict(t=norm(s), s=s, n=nm or s, x="my stocks") for s, nm in zip(m.Symbol, m.Name)]
    rows += [dict(t=t, s=s, n=n, x="index") for t, s, n in [
        ("^NSEI", "NIFTY", "NIFTY 50"), ("^NSEBANK", "BANKNIFTY", "NIFTY Bank"), ("^BSESN", "SENSEX", "BSE Sensex"),
        ("^CNXIT", "NIFTYIT", "NIFTY IT"), ("^CNXPHARMA", "NIFTYPHARMA", "NIFTY Pharma"), ("^CNXAUTO", "NIFTYAUTO", "NIFTY Auto"),
        ("^NSMIDCP", "NIFTYNXT50", "NIFTY Next 50"), ("NIFTYMIDCAP150.NS", "MIDCAP150", "NIFTY Midcap 150"),
        ("^CNXSC", "SMALLCAP", "NIFTY Smallcap 100")]]
    return pd.DataFrame(rows).drop_duplicates("t")


NAMES = _names()
NAME_OF = dict(zip(NAMES.t, NAMES.n))


def search(q: str) -> list:
    q = q.strip().upper()
    if not q:
        return []
    hit = NAMES[NAMES.s.str.upper().str.startswith(q) | NAMES.n.str.upper().str.contains(q, regex=False)]
    hit = hit.assign(o=~hit.s.str.upper().str.startswith(q)).sort_values(["o", "s"]).head(15)
    out = [dict(t=r.t, s=r.s, n=r.n, x=r.x) for r in hit.itertuples()]
    if len(out) < 5:                                   # anything else Yahoo knows on NSE / BSE
        try:
            for x in yf.Search(q, max_results=8).quotes:
                t = x.get("symbol", "")
                if (t.endswith(".NS") or t.endswith(".BO")) and t not in {o["t"] for o in out}:
                    out.append(dict(t=t, s=t.rsplit(".", 1)[0], n=x.get("shortname") or x.get("longname") or t,
                                    x="BSE" if t.endswith(".BO") else "NSE"))
        except Exception:
            pass
    if not out:
        out.append(dict(t=norm(q), s=q, n="(try this symbol)", x="NSE"))
    return out


# ------------------------------------------------------------------------------------------- data
def _clean(df) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):          # (field, ticker) or (ticker, field) depending on the call
        lv = [i for i in range(df.columns.nlevels) if "Close" in set(df.columns.get_level_values(i))]
        df.columns = df.columns.get_level_values(lv[0] if lv else -1)
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])


def _remember(kind: str, key: str, t: str, df: pd.DataFrame):
    """Save bars to disk and drop this ticker's older copies."""
    name = t.replace("^", "_")
    for old in CACHE.glob(f"{kind}_*.pkl"):
        if old.name.split("_", 2)[2] == f"{name}.pkl":
            old.unlink(missing_ok=True)
    (CACHE / f"{kind}_{key}_{name}.pkl").write_bytes(pickle.dumps(df))


def forming(last: pd.Timestamp, tf: str) -> bool:
    """Is the last bar still being built? (its low/high/close can change, so it can't confirm anything)"""
    n = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
    done, today = slot()[-1] in "yz", n.normalize()
    if tf == "1W":
        return last.to_period("W-SUN") == n.to_period("W-SUN") and not (n.weekday() > 4 or (n.weekday() == 4 and done))
    if tf == "1M":
        nxt = today + pd.offsets.BDay(1)
        return last.to_period("M") == n.to_period("M") and not (nxt.month != n.month and (done or n.weekday() > 4))
    return last.normalize() == today and not done


def daily_from_hourly(t: str) -> pd.DataFrame:
    """Yahoo has no daily history for many SME-board stocks, only hourly bars: build the days from those."""
    h = hourly(t)
    if not len(h):
        return pd.DataFrame()
    d = h.groupby(h.index.normalize()).agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"),
                                           Close=("Close", "last"), Volume=("Volume", "sum"))
    try:                                                # the official daily bars, where there are any
        x = _clean(yf.download(t, period="5d", interval="1d", auto_adjust=True, progress=False))
        x.index = pd.DatetimeIndex(x.index).tz_localize(None).normalize()
        d = pd.concat([d[~d.index.isin(x.index)], x]).sort_index()
    except Exception:
        pass
    return d


def daily(tickers: list[str]) -> dict:
    """10 years of daily bars per ticker, cached in memory and on disk (refreshed after the close)."""
    today = slot()
    out, need = {}, []
    for t in tickers:
        k = ("d", t, today)
        f = CACHE / f"d_{today}_{t.replace('^', '_')}.pkl"
        if k in MEM:
            out[t] = MEM[k]
        elif f.exists():
            out[t] = MEM[k] = pickle.loads(f.read_bytes())
        else:
            need.append(t)
    for i in range(0, len(need), 80):
        part = need[i:i + 80]
        try:
            raw = yf.download(part, period="10y", interval="1d", group_by="ticker", auto_adjust=True,
                              progress=False, threads=True)
        except Exception:
            raw = None
        for t in part:
            try:
                df = _clean(raw[t] if len(part) > 1 else raw) if raw is not None else pd.DataFrame()
            except (KeyError, ValueError):
                df = pd.DataFrame()
            if len(df) < 5 and t.endswith(("-SM.NS", "-ST.NS")):
                df = daily_from_hourly(t)
            out[t] = df
            if len(df):                                 # don't remember failures, so a retry can succeed
                MEM[("d", t, today)] = df
                _remember("d", today, t, df)
    return out


def hourly(t: str) -> pd.DataFrame:
    today = slot(live=True)
    k = ("h", t, today)
    f = CACHE / f"h_{today}_{t.replace('^', '_')}.pkl"
    if k in MEM:
        return MEM[k]
    if f.exists():
        MEM[k] = pickle.loads(f.read_bytes())
        return MEM[k]
    try:
        for per in ("730d", "3mo", "1mo"):              # some SME stocks refuse the long period
            df = _clean(yf.download(t, period=per, interval="60m", auto_adjust=True, progress=False))
            if len(df):
                break
    except Exception:
        df = pd.DataFrame()
    if len(df) and df.index.tz is not None:
        df.index = df.index.tz_convert("Asia/Kolkata").tz_localize(None)
    if len(df):
        MEM[k] = df
        _remember("h", today, t, df)
    return df


def _rows(df: pd.DataFrame, intraday: bool) -> list:
    out = []
    for ts, r in df.iterrows():
        tm = int((ts - pd.Timestamp("1970-01-01")).total_seconds()) if intraday else ts.strftime("%Y-%m-%d")
        out.append([tm, round(float(r.Open), 2), round(float(r.High), 2), round(float(r.Low), 2),
                    round(float(r.Close), 2), int(r.Volume) if np.isfinite(r.Volume) else 0])
    return out


def bars(t: str, tf: str) -> dict:
    if tf in ("1h", "4h"):
        df = hourly(t)
        if len(df) and tf == "4h":                      # NSE session split 09:15-13:15 and 13:15-15:30
            key = df.index.normalize() + pd.to_timedelta(np.where(df.index.hour * 60 + df.index.minute < 13 * 60 + 15, 0, 1), "h")
            df = df.groupby(key).agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"),
                                     Close=("Close", "last"), Volume=("Volume", "sum"), _t=("Open", lambda s: s.index[0]))
            df = df.set_index("_t")
        return dict(t=t, tf=tf, intraday=True, forming=bool(len(df)) and forming(df.index[-1], tf), bars=_rows(df, True))
    df = daily([t])[t]
    if len(df) and tf in ("1W", "1M"):
        key = df.index.to_period("W-SUN" if tf == "1W" else "M")
        df = df.groupby(key).agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"),
                                 Close=("Close", "last"), Volume=("Volume", "sum"), _t=("Open", lambda s: s.index[0]))
        df = df.set_index("_t")
    return dict(t=t, tf=tf, intraday=False, forming=bool(len(df)) and forming(df.index[-1], tf), bars=_rows(df, False))


def _rsi(c: pd.Series, n=14) -> float:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    r = 100 - 100 / (1 + up / dn)
    return r.iloc[-1]


NAMES_FILE = CACHE.parent / "desk_names.json"
EXTRA_NAMES = json.loads(NAMES_FILE.read_text(encoding="utf-8")) if NAMES_FILE.exists() else {}


def fill_names(tickers: list[str]):
    """Company names for symbols outside the NIFTY 500 list, looked up once on Yahoo and remembered."""
    miss = [t for t in tickers if t not in NAME_OF and t not in EXTRA_NAMES]
    if not miss:
        return
    from concurrent.futures import ThreadPoolExecutor

    def one(t):
        try:
            i = yf.Ticker(t).info or {}
            return t, i.get("longName") or i.get("shortName") or t
        except Exception:
            return t, t
    with ThreadPoolExecutor(max_workers=8) as ex:
        EXTRA_NAMES.update(dict(ex.map(one, miss)))
    NAMES_FILE.write_text(json.dumps(EXTRA_NAMES), encoding="utf-8")


def quotes(tickers: list[str]) -> dict:
    D = daily(tickers)
    fill_names(tickers)
    out = {}
    for t in tickers:
        df = D.get(t)
        if df is None or len(df) < 2:
            out[t] = dict(t=t, n=NAME_OF.get(t) or EXTRA_NAMES.get(t, t), ok=False)
            continue
        c, v = df.Close, df.Volume
        last = float(c.iloc[-1])
        ch = lambda k: (last / float(c.iloc[-1 - k]) - 1) * 100 if len(c) > k else None
        sma = lambda k: (last / float(c.tail(k).mean()) - 1) * 100 if len(c) >= k else None
        hi = float(df.High.tail(252).max())
        q = dict(t=t, n=NAME_OF.get(t) or EXTRA_NAMES.get(t, t), ok=True, date=df.index[-1].strftime("%Y-%m-%d"), last=round(last, 2),
                 d1=ch(1), w1=ch(5), m1=ch(21), m3=ch(63), y1=ch(252), rsi=_rsi(c), sma50=sma(50), sma200=sma(200),
                 hi52=(last / hi - 1) * 100 if hi else None,
                 volx=float(v.iloc[-1] / v.tail(20).mean()) if v.tail(20).mean() else None,
                 closes=[round(float(x), 2) for x in c.tail(60)])
        out[t] = {k: (round(x, 2) if isinstance(x, float) and np.isfinite(x) else (None if isinstance(x, float) else x))
                  for k, x in q.items()}
    return out


# ------------------------------------------------------------------------------------------ InvestRight (read only)
def live(tickers: list[str]) -> dict:
    """Live prices from InvestRight. A price far from Yahoo's last one is held back: it may be the wrong security."""
    if not IR.token():
        return {"connected": False, "prices": {}, "held": []}
    got, D, ok, held = IR.ltp(tickers), daily(tickers), {}, []
    for t, x in got.items():
        df = D.get(t)
        ref = float(df.Close.iloc[-1]) if df is not None and len(df) else None
        if ref and abs(x["ltp"] / ref - 1) > 0.25:
            held.append(t)
        else:
            ok[t] = x
    return {"connected": True, "prices": ok, "held": held, "time": datetime.now().strftime("%H:%M:%S")}


def sync_holdings() -> dict:
    """Copy quantity and average cost from InvestRight into Invest Right > Equity portfolio. Never removes a stock."""
    rows, miss = IR.holdings()
    if not rows:
        raise IR.BrokerError("InvestRight returned no holdings, so the list was left as it is.")
    found = {}
    with LOCK:
        have = {IR.code_for(i["t"]): i["t"] for f in load_store()["folders"] for l in f["lists"] for i in l["items"] if IR.code_for(i["t"])}
    for r in rows:                                     # may search Yahoo, so done outside the lock
        code = IR.code_for(r["sym"] + (".NS" if r["ex"] == "NSE" else ".BO"))
        t = have.get(code) if code else None
        if not t:
            suf = [".NS", "-SM.NS", "-ST.NS"] if r["ex"] == "NSE" else [".BO"]
            hits = {h["t"] for h in search(r["sym"])}
            t = next((r["sym"] + s for s in suf if r["sym"] + s in hits), r["sym"] + suf[0])
        found[t] = r
    with LOCK:
        st = load_store()
        f = next((x for x in st["folders"] if x["name"] == "Invest Right"), None)
        if f is None:
            f = {"name": "Invest Right", "lists": []}
            st["folders"].insert(1, f)
            if st.get("active", [0, 0])[0] >= 1:
                st["active"][0] += 1
        l = next((x for x in f["lists"] if x["name"] == "Equity portfolio"), None)
        if l is None:
            l = {"name": "Equity portfolio", "items": []}
            f["lists"].append(l)
        old, new, chg = {i["t"]: i for i in l["items"]}, [], 0
        for t, r in found.items():
            if t in old:
                chg += (old[t].get("qty"), old[t].get("price")) != (r["qty"], r["price"])
                old[t].update(qty=r["qty"], price=r["price"])
            else:
                new.append(t)
                l["items"].append(dict(t=t, added=date.today().isoformat(), price=r["price"], qty=r["qty"]))
        st["rev"] = st.get("rev", 0) + 1
        save_store(st)
    return {"n": len(found), "changed": chg, "new": new, "gone": [t for t in old if t not in found], "unmatched": miss}


# ------------------------------------------------------------------------------------------ store
def load_store() -> dict:
    if STORE.exists():
        return json.loads(STORE.read_text(encoding="utf-8"))
    return seed_store()


def save_store(d: dict):
    with LOCK:
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(STORE)


def seed_store() -> dict:
    """First run: build folders from what this project already knows about you."""
    today = date.today().isoformat()
    item = lambda t: dict(t=norm(t), added=today, price=None)
    folders = []
    port = []
    for f in sorted((ROOT.parents[2] / "Automus" / "Edge").glob("**/holdings-*.xlsx"))[-1:]:
        try:
            from analyse_holdings import BSE_ONLY, read_kite
            H = read_kite(f)
            port = [item(BSE_ONLY.get(b, b)) for b in H.Base]
        except Exception:
            port = []
    if port:
        folders.append(dict(name="Portfolio", lists=[dict(name="Kite holdings", items=port)]))
    ideas = []
    f = ROOT / "my_stocks.csv"
    if f.exists():
        ideas.append(dict(name="My stocks", items=[item(s) for s in pd.read_csv(f, dtype=str).Symbol]))
    orders = sorted((ROOT / "reports").glob("invest_orders_*.csv"))
    if orders:
        o = pd.read_csv(orders[-1])
        ideas.append(dict(name="Accumulator buys", items=[item(t) for t in o.Ticker]))
    folders.append(dict(name="Ideas", lists=ideas or [dict(name="Watchlist 1", items=[])]))
    folders.append(dict(name="Indices", lists=[dict(name="India", items=[item(t) for t in
                    ["^NSEI", "^NSEBANK", "^BSESN", "^CNXIT", "^CNXPHARMA", "^CNXAUTO", "^CNXSC"]])]))
    d = dict(folders=folders, active=[0, 0], prefs={})
    # record the price on the day each symbol was added, for "since added" tracking
    allt = sorted({i["t"] for fo in folders for li in fo["lists"] for i in li["items"]})
    q = quotes(allt)
    for fo in folders:
        for li in fo["lists"]:
            for i in li["items"]:
                i["price"] = q.get(i["t"], {}).get("last")
    save_store(d)
    return d



# ----------------------------------------------------------------------------------------- reports hub
REPORTS = ROOT / "reports"


def kite_xlsx():
    fs = sorted((ROOT.parents[2] / "Automus" / "Edge").glob("**/holdings-*.xlsx"), key=lambda f: f.stat().st_mtime)
    return str(fs[-1]) if fs else None


TOOLS = [  # key, name, what it does, report file pattern, command (after python)
    ("accumulator", "Quality Accumulator", "Your main system: today's buy / add / sell list, top-20 mid & small cap compounders, "
     "dip ladder, backtests. Run after 3:30 pm.", "invest_2*.html", ["invest.py", "--unit", "5000", "--no-open"]),
    ("lists", "Watchlist rules check", "Every stock in your UBR Desk lists scored with the same rules (BUY / NEAR / WAIT / AVOID).",
     "lists_*.html", ["evaluate_lists.py", "--no-open"]),
    ("holdings", "Kite holdings analysis", "Your latest Kite holdings export checked against the rules: keep, add, or exit at review.",
     "holdings_*.html", ["analyse_holdings.py", "<xlsx>", "--no-open"]),
    ("momentum", "Momentum Rotation (lump sum)", "Older lump-sum system: 18-stock momentum portfolio and its orders.",
     "momentum_daily_*.html", ["daily.py", "--capital", "1000000", "--no-open"]),
    ("backtest", "Momentum Rotation backtest", "Momentum system backtest + 12-month paper trade.",
     "momentum_backtest_*.html", ["backtest.py", "--capital", "1000000", "--months", "12", "--no-open"]),
]
RUNS: dict = {}


def run_status(key):
    pr = RUNS.get(key)
    if pr is None:
        return "idle", ""
    if pr.poll() is None:
        return "running", ""
    if pr.returncode == 0:
        return "done", ""
    log = CACHE / f"run_{key}.log"
    tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:] if log.exists() else []
    return "failed", " | ".join(tail)[-300:]


def start_run(key):
    import subprocess
    import sys
    if RUNS.get(key) is not None and RUNS[key].poll() is None:
        return
    cmd = next(t[4] for t in TOOLS if t[0] == key)
    if "<xlsx>" in cmd:
        x = kite_xlsx()
        if not x:
            raise ValueError("no holdings-*.xlsx found in your Edge downloads folder")
        cmd = [x if c == "<xlsx>" else c for c in cmd]
    log = open(CACHE / f"run_{key}.log", "w", encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    RUNS[key] = subprocess.Popen([sys.executable, str(ROOT / cmd[0])] + cmd[1:], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                 env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def reports():
    out = []
    for key, name, desc, pat, _ in TOOLS:
        fs = sorted(REPORTS.glob(pat), key=lambda f: f.name, reverse=True)   # names end in the report date
        st, err = run_status(key)
        out.append(dict(key=key, name=name, desc=desc, status=st, err=err,
                        files=[dict(f=f.name, mtime=datetime.fromtimestamp(f.stat().st_mtime).strftime("%d %b %H:%M")) for f in fs[:12]]))
    return out


def monthly_list():
    """Create (or refresh) this month's watchlist in 'Monthly picks' from today's rule top 20."""
    import accumulate as A
    P, _ = A.load()
    S = A.compounder(P)
    r = S["rank"].iloc[-1]
    top = list(r[r <= A.AParams().watch].sort_values().index)
    q = quotes(top)
    name = datetime.now().strftime("%B %Y")
    today = date.today().isoformat()
    with LOCK:
        st = load_store()
        f = next((f for f in st["folders"] if f["name"] == "Monthly picks"), None)
        if f is None:
            f = dict(name="Monthly picks", lists=[])
            st["folders"].insert(1, f)
        L = next((l for l in f["lists"] if l["name"] == name), None)
        if L is None:
            L = dict(name=name, items=[])
            f["lists"].insert(0, L)
        have = {i["t"] for i in L["items"]}
        for t in top:
            if t not in have:
                L["items"].append(dict(t=t, added=today, price=q.get(t, {}).get("last"), note=f"rule rank {int(r[t])}"))
        st["rev"] = st.get("rev", 0) + 1
        save_store(st)
    return dict(list=name, n=len(L["items"]), added=len([t for t in top if t not in have]),
                fi=st["folders"].index(f), li=f["lists"].index(L))

# ----------------------------------------------------------------------------------------- server
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/ping":
                return self._send(200, {"app": "ubr-desk"})
            if u.path == "/api/live":
                return self._send(200, live([norm(t) for t in q.get("t", "").split(",") if t.strip()][:300]))
            if u.path == "/api/broker":
                return self._send(200, IR.status())
            if u.path == "/investright/login":
                try:
                    to = IR.login_url()
                except IR.BrokerError as e:
                    IR._error, to = str(e), "/?live=failed"
                self.send_response(302)
                self.send_header("Location", to)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if u.path == "/investright/callback":
                try:
                    IR.finish_login(IR.request_token_from(self.path))
                    to = "/?live=ok"
                except IR.BrokerError as e:
                    IR._error = str(e)
                    to = "/?live=failed"
                self.send_response(302)                  # leave the page whose address holds the token
                self.send_header("Location", to)
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if u.path == "/api/store":
                return self._send(200, load_store())
            if u.path == "/api/search":
                return self._send(200, search(q.get("q", "")))
            if u.path == "/api/bars":
                return self._send(200, bars(norm(q["t"]), q.get("tf", "1D")))
            if u.path == "/api/rules":
                f = CACHE / "rules.json"
                d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
                return self._send(200, {"rules": d, "running": run_status("lists")[0] == "running"})
            if u.path == "/api/quotes":
                ts = [norm(t) for t in q.get("t", "").split(",") if t.strip()]
                return self._send(200, quotes(ts))
            if u.path == "/api/reports":
                return self._send(200, reports())
            if u.path.startswith("/reports/"):
                f = (REPORTS / unquote(u.path[len("/reports/"):])).resolve()
                if REPORTS.resolve() not in f.parents or not f.is_file():
                    return self._send(404, {"error": "not found"})
                ct = {".html": "text/html; charset=utf-8", ".csv": "text/csv; charset=utf-8"}.get(f.suffix, "application/octet-stream")
                return self._send(200, f.read_bytes(), ct)
            path = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            f = (WEB / path).resolve()
            if WEB.resolve() not in f.parents or not f.is_file():
                return self._send(404, {"error": "not found"})
            ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream")
            return self._send(200, f.read_bytes(), ctype)
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if self.headers.get("Origin") not in (None, f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, {"error": "forbidden"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if u.path == "/api/rules/run":
                start_run("lists")
                return self._send(200, {"running": True})
            if u.path == "/api/broker/keys":             # opens on this PC, so the keys never pass through the browser
                subprocess.Popen(["notepad.exe", str(IR.ensure_keys_file())])
                return self._send(200, {"ok": True})
            if u.path == "/api/broker/token":
                IR.finish_login(IR.request_token_from(body.get("text", "")))
                return self._send(200, IR.status())
            if u.path == "/api/broker/logout":
                IR.disconnect()
                return self._send(200, IR.status())
            if u.path == "/api/broker/sync":
                return self._send(200, sync_holdings())
            if u.path == "/api/quit":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._send(200, {"ok": True})
            if u.path == "/api/run":
                start_run(body["key"])
                return self._send(200, {"running": True})
            if u.path == "/api/monthly":
                return self._send(200, monthly_list())
            if u.path == "/api/store":
                with LOCK:
                    cur = load_store()
                    if body.get("rev", 0) != cur.get("rev", 0):   # a stale tab must reload before it can save
                        return self._send(409, {"error": "lists changed elsewhere; reloaded", "rev": cur.get("rev", 0)})
                    body["rev"] = cur.get("rev", 0) + 1
                save_store(body)
                return self._send(200, {"ok": True, "rev": body["rev"]})
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})


def is_up(port) -> bool:
    from urllib.request import urlopen
    try:
        with urlopen(f"http://{HOST}:{port}/api/ping", timeout=2) as r:
            return json.load(r).get("app") == "ubr-desk"
    except Exception:
        return False


def start_background(port, open_page=True) -> int:
    """Start the server with no window (closing a console can't stop it), wait until it answers, open the page."""
    import subprocess
    import sys
    import time
    url, log = f"http://{HOST}:{port}/", CACHE / "server.log"
    if not is_up(port):
        exe = Path(sys.executable).with_name("pythonw.exe")
        cmd = [str(exe if exe.exists() else sys.executable), str(ROOT / "desk_app.py"), "--no-open", "--port", str(port)]
        flags = 0x00000008 | 0x00000200                    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        with open(log, "w", encoding="utf-8") as f:
            kw = dict(cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f, stderr=f, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            try:                                            # leave the launcher's job, so it outlives whatever started it
                pr = subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kw)
            except OSError:
                pr = subprocess.Popen(cmd, creationflags=flags, **kw)
        print("Starting UBR Desk...", flush=True)
        for _ in range(120):
            if is_up(port):
                break
            if pr.poll() is not None:
                break
            time.sleep(0.5)
        if not is_up(port):
            print("UBR Desk did not start. Last lines of the log:\n" + "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]))
            return 1
    print(f"UBR Desk is running at {url}  (in the background; you can close this window)")
    if open_page:
        webbrowser.open(url)
    return 0


def main():
    global PORT
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", action="store_true", help="run in the background with no window, then open the page")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    PORT = a.port
    if a.start:
        raise SystemExit(start_background(PORT, not a.no_open))
    url = f"http://{HOST}:{PORT}/"
    if is_up(PORT):                                         # Windows would let two servers share the port
        print(f"UBR Desk is already running at {url}")
        if not a.no_open:
            webbrowser.open(url)
        return
    srv = ThreadingHTTPServer((HOST, PORT), H)
    print(f"UBR Desk running at {url}", flush=True)
    if not a.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
