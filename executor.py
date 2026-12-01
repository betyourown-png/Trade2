import os
import time
import requests

for env_path in ["/etc/secrets/.env", ".env"]:
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    os.environ[k] = v

API_KEY = os.environ.get("ALPACA_API_KEY")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY")
BASE_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets/v1beta3/crypto/us"

HEADERS = {
    "APCA-API-KEY-ID": API_KEY,
    "APCA-SECRET-KEY": SECRET_KEY,
}

SYMBOLS = ["BTC/USD", "ETH/USD", "DOGE/USD", "SOL/USD", "SHIB/USD"]
RISK_PCT = 0.05        # 5% per-trade sizing (~$5 on $100 account)
JUMP_THRESHOLD = 0.008 # 0.8% jump in 15 minutes
TAKE_PROFIT = 0.03     # 3% take-profit target
STOP_LOSS = 0.015      # 1.5% stop-loss

def get_account_cash():
    r = requests.get(f"{BASE_URL}/v2/account", headers=HEADERS, timeout=10)
    r.raise_for_status()
    return float(r.json()["cash"])

def get_open_symbols():
    r = requests.get(f"{BASE_URL}/v2/positions", headers=HEADERS, timeout=10)
    r.raise_for_status()
    # Alpaca returns position symbols without slash (e.g., BTCUSD)
    return {pos["symbol"] for pos in r.json()}

def check_15m_jump(symbol):
    params = {"symbols": symbol, "timeframe": "15Min", "limit": 2}
    r = requests.get(f"{DATA_URL}/bars", headers=HEADERS, params=params, timeout=10)
    r.raise_for_status()
    bars = r.json().get("bars", {}).get(symbol, [])
    if len(bars) < 2:
        return 0.0, 0.0
    prev_close = bars[-2]["c"]
    curr_close = bars[-1]["c"]
    pct_change = (curr_close - prev_close) / prev_close
    return pct_change, curr_close

def place_buy_order(symbol, dollar_amount):
    order = {
        "symbol": symbol,
        "notional": round(dollar_amount, 2),
        "side": "buy",
        "type": "market",
        "time_in_force": "gtc",
    }
    r = requests.post(f"{BASE_URL}/v2/orders", json=order, headers=HEADERS, timeout=10)
    print(f"ORDER RESPONSE ({symbol}): {r.status_code} - {r.text}", flush=True)

if __name__ == "__main__":
    print("Trade2 Worker Live - Connecting to Alpaca Paper...", flush=True)
    if not API_KEY or not SECRET_KEY:
        print("ERROR: Missing ALPACA_API_KEY or ALPACA_SECRET_KEY in Render Environment!", flush=True)

    while True:
        try:
            cash = get_account_cash()
            held = get_open_symbols()
            print(f"--- Scan | Paper Cash: ${cash:.2f} | Held: {held or 'None'} ---", flush=True)
            for sym in SYMBOLS:
                pct, price = check_15m_jump(sym)
                print(f"{sym}: ${price:.6f} ({pct*100:+.2f}% / 15m)", flush=True)
                clean_sym = sym.replace("/", "")
                if pct >= JUMP_THRESHOLD and cash > 5 and clean_sym not in held:
                    trade_size = max(5.0, cash * RISK_PCT)
                    print(f"TRIGGER HIT on {sym}! Buying ${trade_size:.2f}...", flush=True)
                    place_buy_order(sym, trade_size)
        except Exception as e:
            print(f"Loop Error: {e}", flush=True)

        time.sleep(60)
