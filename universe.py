"""Sector universe for the swing screener.

Each sector holds liquid NSE large/mid caps (roughly NIFTY 200 members).
Edit freely: add or remove symbols (NSE symbol without suffix).
Exchange suffix: ".NS" = NSE, ".BO" = BSE (same company, BSE price feed).
"""

SECTORS = {
    "Banking & Finance": [
        "HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK",
        "BANKBARODA", "PNB", "FEDERALBNK", "IDFCFIRSTB", "AUBANK", "CANBK",
        "BAJFINANCE", "BAJAJFINSV", "CHOLAFIN", "SHRIRAMFIN", "MUTHOOTFIN",
        "LICHSGFIN", "PFC", "RECLTD",
    ],
    "Information Technology": [
        "TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTM", "PERSISTENT",
        "COFORGE", "MPHASIS", "OFSS", "KPITTECH", "TATAELXSI", "LTTS",
        "CYIENT", "SONATSOFTW", "BSOFT", "ZENSARTECH", "MASTEK",
    ],
    "Pharma & Healthcare": [
        "SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN", "AUROPHARMA",
        "TORNTPHARM", "ZYDUSLIFE", "ALKEM", "BIOCON", "GLENMARK", "IPCALAB",
        "LAURUSLABS", "APOLLOHOSP", "MAXHEALTH", "FORTIS", "MANKIND", "ABBOTINDIA",
    ],
    "Automobile": [
        "MARUTI", "M&M", "TMPV", "BAJAJ-AUTO", "EICHERMOT", "HEROMOTOCO",
        "TVSMOTOR", "ASHOKLEY", "BOSCHLTD", "MOTHERSON", "BHARATFORG", "MRF",
        "BALKRISIND", "APOLLOTYRE", "EXIDEIND", "SONACOMS", "TIINDIA", "ESCORTS",
    ],
    "FMCG & Consumer": [
        "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "DABUR", "MARICO",
        "GODREJCP", "COLPAL", "TATACONSUM", "VBL", "UBL", "UNITDSPR",
        "EMAMILTD", "PGHH", "TITAN", "TRENT", "DMART", "JUBLFOOD",
    ],
    "Energy, Oil & Gas": [
        "RELIANCE", "ONGC", "IOC", "BPCL", "HINDPETRO", "GAIL", "PETRONET",
        "OIL", "IGL", "MGL", "CASTROLIND", "COALINDIA", "NTPC", "POWERGRID",
        "TATAPOWER", "ADANIGREEN", "NHPC", "JSWENERGY",
    ],
    "Metals & Mining": [
        "TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "SAIL", "JINDALSTEL",
        "NMDC", "NATIONALUM", "HINDZINC", "APLAPOLLO", "RATNAMANI", "WELCORP",
        "JSL", "HINDCOPPER", "MOIL", "GPIL",
    ],
    "Capital Goods & Infra": [
        "LT", "SIEMENS", "ABB", "BHEL", "BEL", "HAL", "CUMMINSIND", "THERMAX",
        "POLYCAB", "KEI", "HAVELLS", "CGPOWER", "BDL", "IRB", "NCC",
        "KEC", "RVNL", "IRCON",
    ],
    "Cement, Realty & Materials": [
        "ULTRACEMCO", "AMBUJACEM", "SHREECEM", "ACC", "DALBHARAT", "RAMCOCEM",
        "JKCEMENT", "DLF", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "PHOENIXLTD",
        "LODHA", "BRIGADE", "PIDILITIND", "ASIANPAINT", "BERGEPAINT", "GRASIM",
    ],
    "Chemicals & Telecom/Media": [
        "SRF", "PIIND", "UPL", "DEEPAKNTR", "AARTIIND", "NAVINFLUOR", "TATACHEM",
        "ATUL", "COROMANDEL", "CHAMBLFERT", "BHARTIARTL", "IDEA", "INDUSTOWER",
        "TATACOMM", "SUNTV", "ZEEL", "PVRINOX", "NAUKRI",
    ],
}

BENCHMARK = "^NSEI"  # NIFTY 50, used for relative strength


def to_ticker(symbol: str, exchange: str = "NSE") -> str:
    return f"{symbol}.{'NS' if exchange == 'NSE' else 'BO'}"



# ------------------------------------------------------------------ wide universe: NIFTY 500 (large + mid + small)
INDUSTRY_TO_SECTOR = {
    "Financial Services": "Banking & Finance", "Information Technology": "Information Technology",
    "Healthcare": "Pharma & Healthcare", "Automobile and Auto Components": "Automobile",
    "Fast Moving Consumer Goods": "FMCG & Consumer", "Consumer Services": "FMCG & Consumer",
    "Consumer Durables": "FMCG & Consumer", "Textiles": "FMCG & Consumer",
    "Power": "Energy, Oil & Gas", "Oil Gas & Consumable Fuels": "Energy, Oil & Gas",
    "Metals & Mining": "Metals & Mining", "Capital Goods": "Capital Goods & Infra",
    "Construction": "Capital Goods & Infra", "Services": "Capital Goods & Infra",
    "Realty": "Cement, Realty & Materials", "Construction Materials": "Cement, Realty & Materials",
    "Diversified": "Cement, Realty & Materials", "Chemicals": "Chemicals & Telecom/Media",
    "Telecommunication": "Chemicals & Telecom/Media", "Media Entertainment & Publication": "Chemicals & Telecom/Media",
}


def wide() -> "pd.DataFrame":
    """NIFTY 500 constituents (nifty500.csv, from NSE's index list) plus any extra names in SECTORS.
    Columns: Ticker, Name, Industry, Sector, Cap (Large = NIFTY 100, Mid = Midcap 150, Small = Smallcap 250)."""
    from pathlib import Path
    import pandas as pd
    df = pd.read_csv(Path(__file__).parent / "nifty500.csv")
    df = df.rename(columns={"Company Name": "Name"})
    df["Ticker"] = df.Symbol.map(to_ticker)
    df["Sector"] = df.Industry.map(INDUSTRY_TO_SECTOR).fillna("Capital Goods & Infra")
    extra = [dict(Ticker=to_ticker(s), Name=s, Industry=sec, Sector=sec, Cap="Other")
             for sec, names in SECTORS.items() for s in names if to_ticker(s) not in set(df.Ticker)]
    out = pd.concat([df[["Ticker", "Name", "Industry", "Sector", "Cap"]], pd.DataFrame(extra)], ignore_index=True)
    mine = my_stocks()
    if len(mine):
        out = out[~out.Ticker.isin(mine.Ticker)]
        out = pd.concat([out, mine.assign(Industry=mine.Sector)[["Ticker", "Name", "Industry", "Sector", "Cap"]]], ignore_index=True)
    return out


def my_stocks() -> "pd.DataFrame":
    """Your own stocks to always check (my_stocks.csv: Symbol, Name, Sector, SME). A Symbol with a dot is used as the
    Yahoo ticker as-is (e.g. CFF.BO for BSE); otherwise .NS is added (OBSCP-SM = NSE SME board)."""
    from pathlib import Path
    import pandas as pd
    f = Path(__file__).parent / "my_stocks.csv"
    if not f.exists():
        return pd.DataFrame(columns=["Ticker", "Name", "Sector", "Cap", "SME"])
    m = pd.read_csv(f, dtype=str).fillna("")
    m["Ticker"] = m.Symbol.str.strip().map(lambda s: s if "." in s else to_ticker(s))
    n500 = pd.read_csv(Path(__file__).parent / "nifty500.csv")
    cap = dict(zip(n500.Symbol.map(to_ticker), n500.Cap))
    m["Cap"] = [cap.get(t, "SME" if sme.lower() == "yes" else "Other") for t, sme in zip(m.Ticker, m.SME)]
    m["Sector"] = m.Sector.replace("", "Capital Goods & Infra")
    m["Name"] = [n or t for n, t in zip(m.Name, m.Ticker)]
    m["SME"] = m.SME.str.lower().eq("yes")
    return m[["Ticker", "Name", "Sector", "Cap", "SME"]]


def nifty200() -> set:
    """Yahoo tickers of the NIFTY 200 (100 large + top 100 mid caps), from nifty200.csv (NSE's index list)."""
    import pandas as pd
    from pathlib import Path
    f = Path(__file__).parent / "nifty200.csv"
    return set(pd.read_csv(f).Symbol.astype(str) + ".NS") if f.exists() else set()
