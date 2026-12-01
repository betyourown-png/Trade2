import time
import requests
import streamlit as st
import pandas as pd

st.set_page_config(page_title="Trade2 Live Action", layout="wide")

if "cash" not in st.session_state:
    st.session_state.cash = 100.00
    st.session_state.positions = {}
    st.session_state.trades = []

COINS = {
    "BTC/USD": ("XXBTZUSD", "XBTUSD"),
    "ETH/USD": ("XETHZUSD", "ETHUSD"),
    "SOL/USD": ("SOLUSD", "SOLUSD"),
    "DOGE/USD": ("XDGUSD", "DOGEUSD"),
    "SHIB/USD": ("SHIBUSD", "SHIBUSD"),
}

RISK_PCT = 0.025
JUMP_TRIGGER = 0.05
TAKE_PROFIT = 0.15
STOP_LOSS = 0.10

rows = []
for name, (ticker_key, ohlc_pair) in COINS.items():
    try:
        ohlc = requests.get(
            f"https://api.kraken.com/0/public/OHLC?pair={ohlc_pair}&interval=15",
            timeout=8,
        ).json().get("result", {})
        candles = next((v for k, v in ohlc.items() if isinstance(v, list)), [])
        if len(candles) >= 2:
            prev_close = float(candles[-2][4])
            price = float(candles[-1][4])
            jump_pct = (price - prev_close) / prev_close
        else:
            continue

        # Check exits on open position
        if name in st.session_state.positions:
            pos = st.session_state.positions[name]
            pnl_pct = (price - pos["entry"]) / pos["entry"]
            if pnl_pct >= TAKE_PROFIT or pnl_pct <= -STOP_LOSS:
                proceeds = pos["qty"] * price
                st.session_state.cash += proceeds
                reason = "TAKE PROFIT (+15%)" if pnl_pct >= TAKE_PROFIT else "STOP LOSS (-10%)"
                st.session_state.trades.insert(0, {
                    "Time": time.strftime("%H:%M:%S"),
                    "Side": f"SELL ({reason})",
                    "Coin": name,
                    "Price": f"${price:,.6f}",
                    "P&L": f"${proceeds - pos['cost']:+.2f}",
                })
                del st.session_state.positions[name]

        # Check 5% 15-min jump entry
        elif jump_pct >= JUMP_TRIGGER and st.session_state.cash >= 2.50:
            spend = round(st.session_state.cash * RISK_PCT, 2)
            qty = spend / price
            st.session_state.cash -= spend
            st.session_state.positions[name] = {"qty": qty, "entry": price, "cost": spend}
            st.session_state.trades.insert(0, {
                "Time": time.strftime("%H:%M:%S"),
                "Side": "BUY (5% JUMP)",
                "Coin": name,
                "Price": f"${price:,.6f}",
                "P&L": f"-${spend:.2f} deployed",
            })

        rows.append({
            "Coin": name,
            "Live Price": f"${price:,.6f}" if price < 1 else f"${price:,.2f}",
            "15m Move": f"{jump_pct * 100:+.2f}%",
            "Status": "IN TRADE" if name in st.session_state.positions else ("HOT (>3%)" if jump_pct >= 0.03 else "SCANNING"),
        })
    except Exception:
        pass

open_val = sum(
    pos["qty"] * float(next(r["Live Price"].replace("$", "").replace(",", "") for r in rows if r["Coin"] == sym))
    for sym, pos in st.session_state.positions.items()
    if any(r["Coin"] == sym for r in rows)
)
total_val = st.session_state.cash + open_val

st.title("⚡ Trade2 Live Action Engine")
st.caption(f"Last scan: {time.strftime('%I:%M:%S %p')} • Auto-scanning every 15s • Zero API Keys")

c1, c2, c3 = st.columns(3)
c1.metric("Paper Cash", f"${st.session_state.cash:,.2f}")
c2.metric("Total Portfolio", f"${total_val:,.2f}", f"{total_val - 100:+.2f}")
c3.metric("Active Trades", len(st.session_state.positions))

st.subheader("Live 15-Minute Scanner")
st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

if st.session_state.positions:
    st.subheader("Open Positions")
    pos_rows = []
    for sym, pos in st.session_state.positions.items():
        cur = float(next(r["Live Price"].replace("$", "").replace(",", "") for r in rows if r["Coin"] == sym))
        pnl = (cur - pos["entry"]) * pos["qty"]
        pos_rows.append({"Coin": sym, "Entry": f"${pos['entry']:,.6f}", "Current": f"${cur:,.6f}", "Unrealized P&L": f"${pnl:+.2f}"})
    st.dataframe(pd.DataFrame(pos_rows), use_container_width=True, hide_index=True)

st.subheader("Trade Execution Log")
if st.session_state.trades:
    st.dataframe(pd.DataFrame(st.session_state.trades), use_container_width=True, hide_index=True)
else:
    st.info("Scanning all 5 coins live — waiting for a +5.00% 15-minute jump to fire first buy order.")

time.sleep(15)
st.rerun()
