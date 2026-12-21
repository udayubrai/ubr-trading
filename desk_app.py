"""UBR Desk: a TradingView-style watchlist and chart app that runs on your own PC.

  Double-click "0 - UBR Desk (app).bat", or:  C:\\venvs\\swing\\Scripts\\python.exe desk_app.py

It starts a small local server at http://127.0.0.1:8765 (reachable only from this PC) and opens it in your browser.
Folders, watchlists and indicator settings are saved in desk_data.json next to this file (never committed).
Prices come from Yahoo Finance (end of day, hourly bars for the last ~2 years) and are cached per day in cache/.
"""
import json
import pickle
import threading
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).parent
WEB = ROOT / "desk"
STORE = ROOT / "desk_data.json"
CACHE = ROOT / "cache" / "desk"
CACHE.mkdir(parents=True, exist_ok=True)
HOST, PORT = "127.0.0.1", 8765
LOCK = threading.RLock()
MEM: dict = {}
RUN = {"proc": None}            # background run of evaluate_lists.py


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


def daily(tickers: list[str]) -> dict:
    """10 years of daily bars per ticker, cached in memory and on disk for the day."""
    today = date.today().isoformat()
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
            out[t] = df
            if len(df):                                 # don't remember failures, so a retry can succeed
                MEM[("d", t, today)] = df
                (CACHE / f"d_{today}_{t.replace('^', '_')}.pkl").write_bytes(pickle.dumps(df))
    return out


def hourly(t: str) -> pd.DataFrame:
    today = date.today().isoformat()
    k = ("h", t, today)
    f = CACHE / f"h_{today}_{t.replace('^', '_')}.pkl"
    if k in MEM:
        return MEM[k]
    if f.exists():
        MEM[k] = pickle.loads(f.read_bytes())
        return MEM[k]
    try:
        df = _clean(yf.download(t, period="730d", interval="60m", auto_adjust=True, progress=False))
    except Exception:
        df = pd.DataFrame()
    if len(df) and df.index.tz is not None:
        df.index = df.index.tz_convert("Asia/Kolkata").tz_localize(None)
    if len(df):
        MEM[k] = df
        f.write_bytes(pickle.dumps(df))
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
        return dict(t=t, tf=tf, intraday=True, bars=_rows(df, True))
    df = daily([t])[t]
    if len(df) and tf in ("1W", "1M"):
        key = df.index.to_period("W-SUN" if tf == "1W" else "M")
        df = df.groupby(key).agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"),
                                 Close=("Close", "last"), Volume=("Volume", "sum"), _t=("Open", lambda s: s.index[0]))
        df = df.set_index("_t")
    return dict(t=t, tf=tf, intraday=False, bars=_rows(df, False))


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
            if u.path == "/api/store":
                return self._send(200, load_store())
            if u.path == "/api/search":
                return self._send(200, search(q.get("q", "")))
            if u.path == "/api/bars":
                return self._send(200, bars(norm(q["t"]), q.get("tf", "1D")))
            if u.path == "/api/rules":
                f = CACHE / "rules.json"
                d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
                return self._send(200, {"rules": d, "running": RUN["proc"] is not None and RUN["proc"].poll() is None})
            if u.path == "/api/quotes":
                ts = [norm(t) for t in q.get("t", "").split(",") if t.strip()]
                return self._send(200, quotes(ts))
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
                if RUN["proc"] is None or RUN["proc"].poll() is not None:
                    import subprocess
                    import sys
                    RUN["proc"] = subprocess.Popen([sys.executable, str(ROOT / "evaluate_lists.py"), "--no-open"], cwd=ROOT,
                                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self._send(200, {"running": True})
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


def main():
    global PORT
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    PORT = a.port
    srv = ThreadingHTTPServer((HOST, PORT), H)
    url = f"http://{HOST}:{PORT}/"
    print(f"UBR Desk running at {url}  (close this window to stop)")
    if not a.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
