"""
HDFC Securities InvestRight connection: READ ONLY.

It can do three things and nothing else: finish a login, read last prices, read holdings.
There is no order code here, and _call() refuses any endpoint that is not in ALLOWED.

You log in on HDFC's own page; this program never sees your password, PIN or OTP.
API key and secret, and the day's access token, live in %LOCALAPPDATA%\\UBRDesk
(outside OneDrive and outside the git repo).

Docs: https://developer.hdfcsec.com/ir-docs/docs/intro
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

BASE = "https://developer.hdfcsec.com/oapi/v1"
ALLOWED = {("POST", "/access-token"), ("PUT", "/fetch-ltp"), ("GET", "/portfolio/holdings")}
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "UBRDesk"
KEYS, TOKEN, MASTER = HOME / "investright.env", HOME / "investright_token.json", HOME / "investright_master.csv"
UA = {"User-Agent": "Mozilla/5.0"}
BATCH = 10               # stocks per price request: the service refuses more ("maximum 10 items allowed")
MIN_GAP = 4              # seconds: a price younger than this is served from memory
LOGIN_WINDOW = 15 * 60   # a login must come back within this time

TEMPLATE = """# UBR Desk: InvestRight API keys. Get them at https://developer.hdfcsec.com/
# Paste each value after the = sign, save (Ctrl+S) and close. Never share this file or its contents.
# Do NOT put your trading password, PIN or OTP here.
INVESTRIGHT_API_KEY=
INVESTRIGHT_API_SECRET=
"""

_lock = threading.RLock()
_prices: dict[str, dict] = {}
_map: dict | None = None
_login_at = 0.0
_error = ""
_reply = ""              # HDFC's own short reason for the last refusal
NO_KEYS = "Add your API key and secret first."


class BrokerError(Exception):
    """Message is safe to show: it never contains a key or a token."""


# ------------------------------------------------------------------------------------------ keys and token
def ensure_keys_file() -> Path:
    HOME.mkdir(parents=True, exist_ok=True)
    if not KEYS.exists():
        KEYS.write_text(TEMPLATE, encoding="utf-8")
    return KEYS


def keys() -> tuple[str, str]:
    d = {}
    if KEYS.exists():
        for ln in KEYS.read_text(encoding="utf-8-sig").splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.split("=", 1)
                d[k.strip()] = v.strip().strip("\"'")
    return d.get("INVESTRIGHT_API_KEY", ""), d.get("INVESTRIGHT_API_SECRET", "")


def _expiry(tok: str) -> float:
    try:
        p = tok.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["exp"])
    except Exception:
        return time.time() + 8 * 3600


def token() -> str:
    try:
        d = json.loads(TOKEN.read_text(encoding="utf-8"))
        return d["token"] if d["exp"] > time.time() + 30 else ""
    except Exception:
        return ""


def disconnect():
    with _lock:
        TOKEN.unlink(missing_ok=True)
        _prices.clear()


def status() -> dict:
    global _error
    k, s = keys()
    if k and s and _error == NO_KEYS:
        _error = ""
    t = token()
    return {"keys": bool(k and s), "connected": bool(t), "error": _error,
            "until": time.strftime("%d %b %H:%M", time.localtime(_expiry(t))) if t else ""}


# ------------------------------------------------------------------------------------------ calls
def _call(method: str, path: str, params: dict | None = None, body: dict | None = None, auth=True):
    global _error, _reply
    if (method, path) not in ALLOWED:
        raise BrokerError("Blocked: this connection is read-only.")
    head = dict(UA)
    if auth:
        t = token()
        if not t:
            raise BrokerError("Not logged in to InvestRight.")
        head["Authorization"] = t
    try:
        r = requests.request(method, BASE + path, params={"api_key": keys()[0], **(params or {})}, json=body,
                             headers=head, timeout=12, allow_redirects=False)
    except requests.RequestException as e:           # the original text holds the URL, and so the key
        _error = f"Could not reach InvestRight ({type(e).__name__})."
        raise BrokerError(_error) from None
    if r.status_code == 401 and auth:
        disconnect()
        _error = "The InvestRight login has expired. Log in again."
        raise BrokerError(_error)
    if not 200 <= r.status_code < 300:               # a login answers 201 Created
        try:
            _reply = str(r.json().get("error", ""))[:80]
        except (ValueError, AttributeError):
            _reply = ""
        _error = f"InvestRight answered with error {r.status_code}" + (
            " (check the API key and secret, and whether your app needs a registered IP address)." if r.status_code in (400, 401, 403) else ".")
        raise BrokerError(_error)
    try:
        out = r.json()
    except ValueError:
        _error = "InvestRight sent an answer that could not be read."
        raise BrokerError(_error) from None
    _error = ""
    return out


def login_url() -> str:
    global _login_at
    k, s = keys()
    if not (k and s):
        raise BrokerError(NO_KEYS)
    _login_at = time.time()
    return f"{BASE}/login?" + urlencode({"api_key": k})


def request_token_from(text: str) -> str:
    """Accepts the bare token or the whole address the login page sent you back to."""
    text = (text or "").strip()
    if "=" in text:
        q = parse_qs((urlparse(text).query or text).replace("+", "%2B"))      # a + in the code is a +, not a space
        for k in ("request_token", "requestToken", "requesttoken"):
            if q.get(k):
                return q[k][0].strip()
        return ""
    return text


def finish_login(request_token: str):
    global _login_at, _error
    if not request_token:
        raise BrokerError("The login came back without a request token.")
    if time.time() - _login_at > LOGIN_WINDOW:
        raise BrokerError("No login was started from UBR Desk in the last 15 minutes. Press Log in again.")
    try:
        d = _call("POST", "/access-token", {"request_token": request_token}, {"apiSecret": keys()[1]}, auth=False)
    except BrokerError as e:
        # checked against the real service: a wrong secret says "invalid login attempt", a bad code "invalid credentials"
        if _reply == "invalid credentials":
            _error = "HDFC refused the login code: it is too old or was already used. Log in again and paste the new address straight away."
        elif _reply == "invalid login attempt":
            _error = "HDFC refused the API secret. Check it in the key file."
        else:
            raise
        raise BrokerError(_error) from None
    d = d.get("data", d) if isinstance(d.get("data", d), dict) else d
    t = d.get("accessToken") or d.get("access_token")
    if not t:
        raise BrokerError("InvestRight did not send an access token.")
    _login_at = 0.0
    HOME.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(json.dumps({"token": t, "exp": _expiry(t)}), encoding="utf-8")


# ------------------------------------------------------------------------------------------ stock codes
def _master_text() -> str:
    if MASTER.exists() and time.time() - MASTER.stat().st_mtime < 7 * 86400:
        return MASTER.read_text(encoding="utf-8")
    try:                                             # public list, no login needed
        r = requests.get(BASE + "/security-master", headers=UA, timeout=(10, 60))
        r.raise_for_status()
        lines = r.text.splitlines()
        keep = [lines[0]] + [x for x in lines[1:] if ",EQUITY," in x]
        if len(keep) < 1000:
            raise ValueError("short list")
        HOME.mkdir(parents=True, exist_ok=True)
        MASTER.write_text("\n".join(keep), encoding="utf-8")
        return "\n".join(keep)
    except Exception:
        if MASTER.exists():
            return MASTER.read_text(encoding="utf-8")
        raise BrokerError("Could not download InvestRight's stock-code list.") from None


def _base(sid: str) -> str:
    """TRELTDEQNR in the stock list is TRELTDEQ in holdings, and RKFAL is RKFALSM."""
    sid = sid.strip().upper()
    for suf in ("EQNR", "EQ", "SM", "ST"):
        if sid.endswith(suf) and len(sid) > len(suf) + 1:
            return sid[:-len(suf)]
    return sid


def codes() -> dict:
    """{'tok': {(exchange, symbol): token}, 'sec': {base of security_id: {exchange: symbol}}}"""
    global _map
    with _lock:
        if _map is None:
            tok, sec = {}, {}
            for r in csv.DictReader(io.StringIO(_master_text())):
                if r["instrument_segment"] != "EQUITY":
                    continue
                ex, sy, sid, k = r["exchange"], r["symbol_name"].strip().upper(), r["security_id"], r["exch_security_id"]
                # bonds and fund units are filed under the company's own symbol: RECLTD is also REC826N8NR
                if not sy or not k.isdigit() or (sid.endswith("NR") and not sid.endswith("EQNR")):
                    continue
                tok.setdefault((ex, sy), []).append((k, sid))
                sec.setdefault(_base(sid), {})[ex] = sy
            pick = {}
            for a, b in tok.items():
                eq = [x for x in b if x[1].endswith("EQNR")] or b               # MUTHOOTFIN: the share, not its bond
                if len({x[0] for x in eq}) == 1:                                # still unclear: leave it on Yahoo
                    pick[a] = eq[0][0]
            tok = pick
            _map = {"tok": tok, "sec": sec}
        return _map


def code_for(t: str) -> tuple[str, str] | None:
    """Yahoo ticker -> (exchange, InvestRight token)."""
    t = t.upper()
    ex = "NSE" if t.endswith(".NS") else "BSE" if t.endswith(".BO") else None
    if not ex:
        return None                                  # indices stay on Yahoo
    s = t[:-3]
    for suf in ("-SM", "-ST", "-BE", "-BZ"):
        s = s[:-3] if s.endswith(suf) else s
    if ex == "BSE" and s.isdigit():
        return ex, s
    k = codes()["tok"].get((ex, s))
    return (ex, k) if k else None


# ------------------------------------------------------------------------------------------ prices and holdings
def ltp(tickers: list[str]) -> dict:
    """{ticker: {'ltp', 'prev', 'at'}} for the tickers InvestRight knows."""
    with _lock:
        now = time.time()
        want = {t: c for t in dict.fromkeys(tickers) if (c := code_for(t))}
        need = [t for t in want if now - _prices.get(t, {}).get("at", 0) > MIN_GAP]
        for i in range(0, len(need), BATCH):
            part = need[i:i + BATCH]
            back = {want[t]: t for t in part}
            d = _call("PUT", "/fetch-ltp", body={"data": [{"exchange": want[t][0], "token": want[t][1]} for t in part]})
            for x in d.get("data") or []:
                t = back.get((x.get("exchange"), str(x.get("token"))))
                try:
                    p, prev = float(x["ltp"]), float(x.get("prev_close") or 0)
                except (KeyError, TypeError, ValueError):
                    continue
                if t and p > 0:
                    _prices[t] = {"ltp": p, "prev": prev or None, "at": time.time()}
        return {t: _prices[t] for t in want if t in _prices}


def holdings() -> tuple[list[dict], list[str]]:
    """([{'sym','ex','qty','price'}], names that could not be matched). Lots of one stock are merged."""
    rows = _call("GET", "/portfolio/holdings").get("data") or []
    sec, out, miss = codes()["sec"], {}, []
    by_no = {(ex, no): sy for (ex, sy), no in codes()["tok"].items()}
    for r in rows:
        try:
            q, p = int(float(r["quantity"])), float(r["average_price"])
        except (KeyError, TypeError, ValueError):
            q = 0
        if q <= 0:
            continue
        b = _base(r.get("security_id") or "")
        n = re.fullmatch(r"(NSE|BSE)\D*(\d+)", str(r.get("instrument_token") or ""))      # NSEENL1964 = NSE code 1964: exact
        sy = by_no.get((n[1], n[2])) if n else None
        m = {n[1]: sy} if sy else sec.get(b) or {ex: b for ex in ("NSE", "BSE") if (ex, b) in codes()["tok"]}
        if not m:
            miss.append(r.get("company_name") or r.get("isin") or "unknown")
            continue
        ex = "NSE" if "NSE" in m else "BSE"
        o = out.setdefault((ex, m[ex]), {"sym": m[ex], "ex": ex, "qty": 0, "cost": 0.0})
        o["qty"] += q
        o["cost"] += q * p
    return [{"sym": o["sym"], "ex": o["ex"], "qty": o["qty"], "price": round(o["cost"] / o["qty"], 2)} for o in out.values()], miss
