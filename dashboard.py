import os
import requests
import streamlit as st
import pandas as pd

for env_path in ["/etc/secrets/.env", ".env"]:
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ[k.strip()] = v.strip().strip('"').strip("'")

API_KEY = os.environ.get("ALPACA_API_KEY", "").strip()
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "").strip()
BASE_URL = "https://paper-api.alpaca.markets"
HEADERS = {"APCA-API-KEY-ID": API_KEY, "APCA-SECRET-KEY": SECRET_KEY}

st.set_page_config(page_title="Trade2 Live", layout="wide")
st.title("Trade2 Live Monitor")

acct = requests.get(f"{BASE_URL}/v2/account", headers=HEADERS, timeout=10).json()
if "cash" not in acct:
    st.error(f"Alpaca API error: {acct}")
    st.stop()

positions = requests.get(f"{BASE_URL}/v2/positions", headers=HEADERS, timeout=10).json()
orders = requests.get(f"{BASE_URL}/v2/orders?status=all&limit=20", headers=HEADERS, timeout=10).json()

c1, c2, c3 = st.columns(3)
c1.metric("Paper Cash", f"${float(acct.get('cash', 0)):,.2f}")
c2.metric("Portfolio Value", f"${float(acct.get('portfolio_value', 0)):,.2f}")
c3.metric("Open Positions", len(positions) if isinstance(positions, list) else 0)

st.subheader("Open Positions")
if isinstance(positions, list) and positions:
    df_pos = pd.DataFrame(positions)[["symbol", "qty", "avg_entry_price", "current_price", "unrealized_pl", "unrealized_plpc"]]
    st.dataframe(df_pos, use_container_width=True)
else:
    st.write("No open positions.")

st.subheader("Recent Orders")
if isinstance(orders, list) and orders:
    df_ord = pd.DataFrame(orders)[["created_at", "symbol", "side", "notional", "status"]]
    st.dataframe(df_ord, use_container_width=True)
else:
    st.write("No recent orders.")
