"""Forensic & quality fundamentals from annual statements (Yahoo Finance, last 4-5 fiscal years).

Per stock:
  * Piotroski F-Score (0-9)        financial strength checklist
  * Altman Z''-Score (EM version)  bankruptcy risk; > 2.6 safe, 1.1-2.6 grey, < 1.1 distress
  * Beneish M-Score (8 variables)  earnings-manipulation risk; > -1.78 = red flag
  * Earnings quality               3-year operating cash flow / net income, accrual ratio
  * DuPont (5-step)                ROE = tax burden × interest burden × EBIT margin × asset turnover × leverage
  * ROIC vs a 12% hurdle           NOPAT / (debt + equity − cash)

Banks, NBFCs and insurers have no current assets / gross profit lines, so Altman, Beneish and some F-Score
items are skipped for them (marked "n/a"). Statements are cached for a week.

IMPORTANT: Yahoo only keeps the latest ~4 annual statements, so these scores cannot be backtested over
10 years without look-ahead bias. They are shown as quality / red-flag context, not used as buy signals.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

CACHE = Path(__file__).parent / "cache"
CACHE.mkdir(exist_ok=True)
HURDLE = 0.12   # rough Indian cost of capital: ~7% risk-free + ~5-6% equity risk premium

ALIASES = {
    "rev": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "gp": ["Gross Profit"],
    "ni": ["Net Income", "Net Income Common Stockholders"],
    "ebit": ["EBIT", "Operating Income"],
    "pretax": ["Pretax Income"],
    "tax": ["Tax Provision"],
    "sga": ["Selling General And Administration"],
    "dep": ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement"],
    "ta": ["Total Assets"],
    "ca": ["Current Assets"],
    "cl": ["Current Liabilities"],
    "tl": ["Total Liabilities Net Minority Interest"],
    "re": ["Retained Earnings"],
    "eq": ["Stockholders Equity", "Common Stock Equity"],
    "ltd": ["Long Term Debt", "Long Term Debt And Capital Lease Obligation"],
    "debt": ["Total Debt"],
    "cash": ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"],
    "rec": ["Accounts Receivable", "Receivables"],
    "ppe": ["Net PPE"],
    "sec": ["Available For Sale Securities", "Investments And Advances", "Other Short Term Investments"],
    "shares": ["Ordinary Shares Number", "Share Issued"],
    "cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure"],
}


def _series(df: pd.DataFrame, key: str) -> pd.Series:
    for name in ALIASES[key]:
        if name in df.index:
            s = pd.to_numeric(df.loc[name], errors="coerce")
            if s.notna().any():
                return s
    return pd.Series(dtype=float)


def _fetch(t: str) -> dict:
    try:
        tk = yf.Ticker(t)
        frames = [tk.income_stmt, tk.balance_sheet, tk.cashflow]
    except Exception:
        return {}
    out = {}
    for df in frames:
        if df is None or df.empty:
            continue
        df = df.loc[:, sorted(df.columns, reverse=True)]            # newest first
        for k in ALIASES:
            if k in out:
                continue
            s = _series(df, k)
            if len(s):
                out[k] = {str(c.date()): (None if pd.isna(v) else float(v)) for c, v in s.items()}
    return out


def get_statements(tickers: list[str], refresh: bool = False) -> dict:
    y, w, _ = date.today().isocalendar()
    key = CACHE / f"statements_{y}w{w:02d}.json"
    cached = json.loads(key.read_text()) if key.exists() and not refresh else {}
    missing = [t for t in tickers if t not in cached]
    if missing:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for t, st in zip(missing, ex.map(_fetch, missing)):
                cached[t] = st
        key.write_text(json.dumps(cached))
    return {t: cached.get(t, {}) for t in tickers}


# ---------------------------------------------------------------------------- scores
def _years(st: dict) -> list[str]:
    ys = set()
    for k in ("ni", "ta", "rev"):
        ys |= set(st.get(k, {}))
    return sorted(ys, reverse=True)


def _v(st, k, y):
    v = st.get(k, {}).get(y)
    return np.nan if v is None else float(v)


def _div(a, b):
    return a / b if b not in (0, None) and np.isfinite(b) and np.isfinite(a) else np.nan


def piotroski(st: dict, financial: bool = False) -> tuple[float, int]:
    """Returns (score, number of tests that could be computed).
    For lenders, operating cash flow includes loan growth and leverage is the business model, so the
    cash-flow and leverage tests are skipped and the score is rescaled to 9."""
    ys = _years(st)
    if len(ys) < 3:
        return np.nan, 0
    y0, y1, y2 = ys[:3]
    v = lambda k, y: _v(st, k, y)
    roa0, roa1 = _div(v("ni", y0), v("ta", y1)), _div(v("ni", y1), v("ta", y2))
    tests = [
        v("ni", y0) > 0 if np.isfinite(v("ni", y0)) else None,
        v("cfo", y0) > 0 if np.isfinite(v("cfo", y0)) else None,
        roa0 > roa1 if np.isfinite(roa0) and np.isfinite(roa1) else None,
        v("cfo", y0) > v("ni", y0) if np.isfinite(v("cfo", y0)) and np.isfinite(v("ni", y0)) else None,
    ]
    if financial:
        tests[1] = tests[3] = None
    lev0, lev1 = _div(v("ltd", y0), v("ta", y0)), _div(v("ltd", y1), v("ta", y1))
    lev0 = 0.0 if np.isnan(lev0) and np.isfinite(v("ta", y0)) else lev0
    lev1 = 0.0 if np.isnan(lev1) and np.isfinite(v("ta", y1)) else lev1
    tests.append(lev0 <= lev1 if np.isfinite(lev0) and np.isfinite(lev1) and not financial else None)
    cr0, cr1 = _div(v("ca", y0), v("cl", y0)), _div(v("ca", y1), v("cl", y1))
    tests.append(cr0 > cr1 if np.isfinite(cr0) and np.isfinite(cr1) else None)
    sh0, sh1 = v("shares", y0), v("shares", y1)
    tests.append(sh0 <= sh1 * 1.01 if np.isfinite(sh0) and np.isfinite(sh1) else None)
    gm0, gm1 = _div(_gp(st, y0), v("rev", y0)), _div(_gp(st, y1), v("rev", y1))
    tests.append(gm0 > gm1 if np.isfinite(gm0) and np.isfinite(gm1) else None)
    at0, at1 = _div(v("rev", y0), v("ta", y1)), _div(v("rev", y1), v("ta", y2))
    tests.append(at0 > at1 if np.isfinite(at0) and np.isfinite(at1) else None)
    done = [t for t in tests if t is not None]
    if len(done) < (4 if financial else 6):
        return np.nan, len(done)
    # scale to 9 when a test can't be computed (e.g. banks have no current ratio / gross margin)
    return round(sum(done) * 9 / len(done), 1), len(done)


def _gp(st, y):
    g = _v(st, "gp", y)
    if np.isnan(g):
        g = _v(st, "rev", y) - _v(st, "cogs", y)
    return g


def altman_z(st: dict, financial: bool) -> float:
    """Altman Z'' for emerging markets / non-manufacturers (book equity, no market value)."""
    if financial:
        return np.nan
    ys = _years(st)
    if not ys:
        return np.nan
    y = ys[0]
    ta = _v(st, "ta", y)
    x1 = _div(_v(st, "ca", y) - _v(st, "cl", y), ta)
    x2 = _div(_v(st, "re", y), ta)
    x3 = _div(_v(st, "ebit", y), ta)
    x4 = _div(_v(st, "eq", y), _v(st, "tl", y))
    if not all(np.isfinite([x1, x2, x3, x4])):
        return np.nan
    return round(3.25 + 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4, 2)


def beneish_m(st: dict, financial: bool) -> float:
    if financial:
        return np.nan
    ys = _years(st)
    if len(ys) < 2:
        return np.nan
    t, p = ys[0], ys[1]
    v = lambda k, y: _v(st, k, y)
    rev_t, rev_p = v("rev", t), v("rev", p)
    dsri = _div(_div(v("rec", t), rev_t), _div(v("rec", p), rev_p))
    gmi = _div(_div(_gp(st, p), rev_p), _div(_gp(st, t), rev_t))

    def aq(y):
        return 1 - _div(v("ca", y) + v("ppe", y) + np.nan_to_num(v("sec", y)), v("ta", y))
    aqi = _div(aq(t), aq(p))
    sgi = _div(rev_t, rev_p)
    depr = lambda y: _div(v("dep", y), v("dep", y) + v("ppe", y))
    depi = _div(depr(p), depr(t))
    sgai = _div(_div(v("sga", t), rev_t), _div(v("sga", p), rev_p))
    lev = lambda y: _div(v("cl", y) + np.nan_to_num(v("ltd", y)), v("ta", y))
    lvgi = _div(lev(t), lev(p))
    tata = _div(v("ni", t) - v("cfo", t), v("ta", t))
    x = dict(dsri=dsri, gmi=gmi, aqi=aqi, sgi=sgi, depi=depi, sgai=sgai, lvgi=lvgi, tata=tata)
    # neutral value (1, or 0 for TATA) when a single input is missing
    core = ["dsri", "gmi", "sgi", "tata"]
    if not all(np.isfinite(x[k]) for k in core):
        return np.nan
    for k in x:
        if not np.isfinite(x[k]):
            x[k] = 0.0 if k == "tata" else 1.0
    m = (-4.84 + 0.920 * x["dsri"] + 0.528 * x["gmi"] + 0.404 * x["aqi"] + 0.892 * x["sgi"] + 0.115 * x["depi"]
         - 0.172 * x["sgai"] + 4.679 * x["tata"] - 0.327 * x["lvgi"])
    return round(m, 2)


def earnings_quality(st: dict) -> tuple[float, float]:
    """(3-year CFO / net income, latest accrual ratio = (NI − CFO) / avg total assets)."""
    ys = _years(st)[:3]
    ni = np.nansum([_v(st, "ni", y) for y in ys])
    cfo = np.nansum([_v(st, "cfo", y) for y in ys])
    cfo_ni = round(cfo / ni, 2) if ni > 0 and np.isfinite(cfo) and cfo != 0 else np.nan
    if len(ys) < 2:
        return cfo_ni, np.nan
    y0, y1 = ys[0], ys[1]
    acc = _div(_v(st, "ni", y0) - _v(st, "cfo", y0), (_v(st, "ta", y0) + _v(st, "ta", y1)) / 2)
    return cfo_ni, round(acc, 3) if np.isfinite(acc) else np.nan


def dupont(st: dict) -> dict:
    ys = _years(st)
    if len(ys) < 2:
        return {}
    y0, y1 = ys[0], ys[1]
    v = lambda k, y: _v(st, k, y)
    avg_ta = (v("ta", y0) + v("ta", y1)) / 2
    avg_eq = (v("eq", y0) + v("eq", y1)) / 2
    d = dict(TaxBurden=_div(v("ni", y0), v("pretax", y0)), InterestBurden=_div(v("pretax", y0), v("ebit", y0)),
             EBITMargin=_div(v("ebit", y0), v("rev", y0)), AssetTurnover=_div(v("rev", y0), avg_ta),
             Leverage=_div(avg_ta, avg_eq))
    d["ROE"] = _div(v("ni", y0), avg_eq)
    return {k: (round(x, 3) if np.isfinite(x) else np.nan) for k, x in d.items()}


def roic(st: dict, financial: bool) -> float:
    if financial:
        return np.nan
    ys = _years(st)
    if not ys:
        return np.nan
    y = ys[0]
    rate = _div(_v(st, "tax", y), _v(st, "pretax", y))
    rate = 0.25 if not np.isfinite(rate) or not 0 <= rate <= 0.5 else rate
    nopat = _v(st, "ebit", y) * (1 - rate)
    ic = np.nan_to_num(_v(st, "debt", y)) + _v(st, "eq", y) - np.nan_to_num(_v(st, "cash", y))
    r = _div(nopat, ic) if ic > 0 else np.nan
    return round(r, 3) if np.isfinite(r) else np.nan


def analyse(tickers: list[str], sector_of: dict, refresh: bool = False) -> pd.DataFrame:
    """One row per ticker with every score, a 0-100 QualityScore and red flags."""
    stmts = get_statements(tickers, refresh)
    rows = []
    for t in tickers:
        st = stmts.get(t) or {}
        fin = sector_of.get(t, "").startswith("Banking") or "ca" not in st
        f, ftests = piotroski(st, fin)
        z = altman_z(st, fin)
        m = beneish_m(st, fin)
        cfo_ni, accr = earnings_quality(st) if not fin else (np.nan, np.nan)
        dp = dupont(st)
        ri = roic(st, fin)
        flags, q, w = [], 0.0, 0.0
        if np.isfinite(f):
            q += f / 9 * 40; w += 40
            if f <= 3: flags.append(f"Weak Piotroski {f:g}/9")
        if np.isfinite(z):
            q += np.clip((z - 1.1) / (2.6 - 1.1), 0, 1) * 15; w += 15
            if z < 1.1: flags.append(f"Altman distress Z={z}")
        if np.isfinite(m):
            q += (0 if m > -1.78 else 15); w += 15
            if m > -1.78: flags.append(f"Beneish red flag M={m}")
        if np.isfinite(cfo_ni):
            q += np.clip(cfo_ni / 1.0, 0, 1) * 15; w += 15
            if cfo_ni < 0.5: flags.append(f"Low cash conversion {cfo_ni:.2f}×")
        if np.isfinite(ri):
            q += np.clip(ri / (2 * HURDLE), 0, 1) * 15; w += 15
        elif np.isfinite(dp.get("ROE", np.nan)):
            q += np.clip(dp["ROE"] / 0.24, 0, 1) * 15; w += 15
        rows.append(dict(Ticker=t, FScore=f, AltmanZ=z, BeneishM=m, CFO_NI=cfo_ni, Accruals=accr, ROIC=ri,
                         ROIC_Spread=round(ri - HURDLE, 3) if np.isfinite(ri) else np.nan,
                         **{f"DuPont_{k}": v for k, v in dp.items()},
                         QualityScore=round(q / w * 100, 0) if w >= 40 else np.nan,
                         QualityFlags="; ".join(flags), Financial=fin))
    return pd.DataFrame(rows).set_index("Ticker")


def zone(z) -> str:
    if z is None or not np.isfinite(z):
        return "n/a"
    return "safe" if z > 2.6 else "grey" if z >= 1.1 else "distress"


def badge_text(r) -> str:
    """Short text for report cards, e.g. 'F 7/9 · Z safe · M ok · CFO 1.1×'."""
    if r is None:
        return ""
    parts = []
    if np.isfinite(r.FScore): parts.append(f"F {r.FScore:g}/9")
    if np.isfinite(r.AltmanZ): parts.append(f"Z {zone(r.AltmanZ)}")
    if np.isfinite(r.BeneishM): parts.append("M ⚠" if r.BeneishM > -1.78 else "M ok")
    if np.isfinite(r.CFO_NI): parts.append(f"CFO {r.CFO_NI:.1f}×")
    if np.isfinite(r.ROIC): parts.append(f"ROIC {r.ROIC * 100:.0f}%")
    return " · ".join(parts)
