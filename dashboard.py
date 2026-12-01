import requests
import streamlit as st
import pandas as pd

st.set_page_config(page_title="Trade2 Live", layout="wide")
st.title("Trade2 Live Monitor (Keyless Feed)")

PAIRS = {"BTC/USD": "XBTUSD", "ETH/USD": "ETHUSD", "SOL/USD": "SOLUSD", "DOGE/USD": "XDGUSD", "SHIB/USD": "SHIBUSD"}
res = requests.get("https://api.kraken.com/0/public/Ticker?pair=XBTUSD,ETHUSD,SOLUSD,XDGUSD,SHIBUSD", timeout=10).json().get("result", {})

rows = []
for name, code in PAIRS.items():
    for k, v in res.items():
        if code in k or name.replace("/", "") in k:
            rows.append({"Coin": name, "Price ($)": float(v["c"][0]), "24h High ($)": float(v["h"][1]), "24h Low ($)": float(v["l"][1])})
            break

c1, c2, c3 = st.columns(3)
c1.metric("Paper Cash", "$100.00")
c2.metric("Portfolio Value", "$100.00")
c3.metric("Tracked Coins", len(rows))

st.subheader("Live Market Prices")
st.dataframe(pd.DataFrame(rows), use_container_width=True)
