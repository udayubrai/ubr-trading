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

