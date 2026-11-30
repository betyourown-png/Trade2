import time
import requests

# --- STRATEGY CONFIGURATION ---
STARTING_BALANCE = 100.00
RISK_PER_TRADE = 0.025      # 2.5% position size
JUMP_THRESHOLD = 0.05       # 5.0% 15-minute jump trigger
TAKE_PROFIT = 0.15          # 15.0% profit target
STOP_LOSS = 0.10            # 10.0% stop loss
POLL_SECONDS = 60           # Check every 60 seconds

# Kraken public pairs mapped to clean display names
PAIRS = {
    "XXBTZUSD": "BTC/USD",
    "XETHZUSD": "ETH/USD",
    "XDGUSD":   "DOGE/USD",
    "SOLUSD":   "SOL/USD",
    "SHIBUSD":  "SHIB/USD",
}

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"

cash = STARTING_BALANCE
positions = {}  # {pair: {"entry": float, "qty": float, "usd": float}}


def get_15m_candles(kraken_pair):
    """Fetch the latest 15-minute candles from Kraken's keyless public API."""
    resp = requests.get(
        KRAKEN_OHLC_URL,
        params={"pair": kraken_pair, "interval": 15},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("error"):
        raise RuntimeError(f"Kraken API error: {payload['error']}")
    result = payload["result"]
    pair_key = next(k for k in result.keys() if k != "last")
    return result[pair_key]


def run_bot():
    global cash
    print(f"Trade2.2 Paper Engine Live (Keyless Kraken Feed) | Bankroll: ${cash:.2f}", flush=True)

    while True:
        try:
            for kraken_pair, symbol in PAIRS.items():
                candles = get_15m_candles(kraken_pair)
                if len(candles) < 2:
                    continue

                # Each candle: [time, open, high, low, close, vwap, volume, count]
                prev_close = float(candles[-2][4])
                curr_price = float(candles[-1][4])
                pct_change = (curr_price - prev_close) / prev_close

                # 1. Manage open position (Take-Profit / Stop-Loss)
                if symbol in positions:
                    pos = positions[symbol]
                    pnl_pct = (curr_price - pos["entry"]) / pos["entry"]

                    if pnl_pct >= TAKE_PROFIT or pnl_pct <= -STOP_LOSS:
                        exit_value = pos["qty"] * curr_price
                        profit = exit_value - pos["usd"]
                        cash += exit_value
                        reason = "TAKE PROFIT" if pnl_pct >= TAKE_PROFIT else "STOP LOSS"
                        print(
                            f"[{reason}] Sold {symbol} @ ${curr_price:.6f} | "
                            f"PnL: ${profit:+.2f} ({pnl_pct*100:+.2f}%) | Cash: ${cash:.2f}",
                            flush=True,
                        )
                        del positions[symbol]

                # 2. Check for 5% 15-minute jump entry
                elif pct_change >= JUMP_THRESHOLD and cash >= 1.00:
                    bet_size = cash * RISK_PER_TRADE
                    if bet_size >= 0.50:
                        qty = bet_size / curr_price
                        cash -= bet_size
                        positions[symbol] = {
                            "entry": curr_price,
                            "qty": qty,
                            "usd": bet_size,
                        }
                        print(
                            f"[BUY TRIGGER] {symbol} jumped {pct_change*100:.2f}% in 15m! "
                            f"Bought ${bet_size:.2f} @ ${curr_price:.6f} | Cash left: ${cash:.2f}",
                            flush=True,
                        )

            print(
                f"Heartbeat OK | Cash: ${cash:.2f} | Open Positions: {len(positions)}",
                flush=True,
            )

        except Exception as e:
            print(f"Loop Error: {e}", flush=True)

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    run_bot()
