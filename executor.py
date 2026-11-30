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

API_KEY = (os.environ.get("ALPACA_API_KEY") or "").strip()
SECRET_KEY = (os.environ.get("ALPACA_SECRET_KEY") or "").strip()
print("RAW KEY:", repr(API_KEY), flush=True)
print("RAW SECRET:", repr(SECRET_KEY), flush=True)
BASE_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets/v1beta3/crypto/us"

HEADERS = {
    "APCA-API-KEY-ID": API_KEY,
    "APCA-SECRET-KEY": SECRET_KEY,
}

SYMBOLS = ["BTC/USD", "ETH/USD", "DOGE/USD", "SOL/USD", "SHIB/USD"]
RISK_PCT = 0.025        # 2.5% per-trade risk limit
JUMP_THRESHOLD = 0.05   # 5% jump in 15 minutes
TAKE_PROFIT = 0.15      # 15% take-profit
STOP_LOSS = 0.10        # 10% stop-loss

def get_account_cash():
    r = requests.get(f"{BASE_URL}/v2/account", headers=HEADERS, timeout=10)
    r.raise_for_status()
    return float(r.json()["cash"])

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
    payload = {
        "symbol": symbol,
        "notional": round(dollar_amount, 2),
        "side": "buy",
        "type": "market",
        "time_in_force": "gtc",
    }
    r = requests.post(f"{BASE_URL}/v2/orders", headers=HEADERS, json=payload, timeout=10)
    r.raise_for_status()
    return r.json()

def run():
    print("Trade2 Worker Live - Connecting to Alpaca Paper...", flush=True)
    while True:
        try:
            cash = get_account_cash()
            print(f"Account Cash: ${cash:.2f}", flush=True)
            for sym in SYMBOLS:
                pct, price = check_15m_jump(sym)
                if pct >= JUMP_THRESHOLD:
                    stake = cash * RISK_PCT
                    if stake >= 1.0:
                        print(f"JUMP DETECTED {sym}: +{pct*100:.2f}% @ ${price} | Buying ${stake:.2f}", flush=True)
                        place_buy_order(sym, stake)
        except Exception as e:
            print(f"Loop Error: {e}", flush=True)
        time.sleep(60)

if __name__ == "__main__":
    run()
