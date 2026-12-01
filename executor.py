import os
import time
import threading
import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

COINS = {
    "BTC/USD": {"pair": "XBTUSD", "decimals": 2},
    "ETH/USD": {"pair": "ETHUSD", "decimals": 2},
    "SOL/USD": {"pair": "SOLUSD", "decimals": 2},
    "DOGE/USD": {"pair": "DOGEUSD", "decimals": 6},
    "SHIB/USD": {"pair": "SHIBUSD", "decimals": 8},
}

TRADE_SIZE = 20.00
JUMP_TRIGGER = 0.0015  # +0.15% 15m move triggers buy
TAKE_PROFIT = 0.015    # +1.5% take profit
STOP_LOSS = 0.010      # -1.0% stop loss

state = {
    "cash": 100.00,
    "positions": {},
    "trades": [],
    "markers": {sym: [] for sym in COINS},
    "scanner": {},
    "candles": {sym: [] for sym in COINS},
    "book": {sym: {"asks": [], "bids": []} for sym in COINS},
    "last_scan": "Starting...",
}
lock = threading.Lock()


def scan_loop():
    while True:
        for sym, cfg in COINS.items():
            pair = cfg["pair"]
            try:
                # 1. Fetch 15m OHLC candles
                ohlc_res = requests.get(
                    f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=15",
                    timeout=8,
                ).json().get("result", {})
                raw_candles = next((v for v in ohlc_res.values() if isinstance(v, list)), [])
                if len(raw_candles) >= 2:
                    formatted = [
                        {
                            "time": int(c[0]),
                            "open": float(c[1]),
                            "high": float(c[2]),
                            "low": float(c[3]),
                            "close": float(c[4]),
                        }
                        for c in raw_candles[-80:]
                    ]
                    prev_close = formatted[-2]["close"]
                    price = formatted[-1]["close"]
                    candle_time = formatted[-1]["time"]
                    jump_pct = (price - prev_close) / prev_close
                else:
                    continue

                # 2. Fetch live Level 2 order book depth
                depth_res = requests.get(
                    f"https://api.kraken.com/0/public/Depth?pair={pair}&count=8",
                    timeout=8,
                ).json().get("result", {})
                book_data = next((v for v in depth_res.values() if isinstance(v, dict)), {})
                asks = [[float(a[0]), float(a[1])] for a in book_data.get("asks", [])[:7]]
                bids = [[float(b[0]), float(b[1])] for b in book_data.get("bids", [])[:7]]

                with lock:
                    state["candles"][sym] = formatted
                    state["book"][sym] = {"asks": list(reversed(asks)), "bids": bids}

                    # Check exits
                    if sym in state["positions"]:
                        pos = state["positions"][sym]
                        pnl_pct = (price - pos["entry"]) / pos["entry"]
                        if pnl_pct >= TAKE_PROFIT or pnl_pct <= -STOP_LOSS:
                            proceeds = pos["qty"] * price
                            pnl_usd = proceeds - pos["cost"]
                            state["cash"] += proceeds
                            is_tp = pnl_pct >= TAKE_PROFIT
                            label = "TP +1.5%" if is_tp else "SL -1.0%"
                            state["trades"].insert(0, {
                                "time": time.strftime("%I:%M:%S %p"),
                                "side": f"SELL ({label})",
                                "coin": sym,
                                "price": price,
                                "pnl": pnl_usd,
                            })
                            state["markers"][sym].append({
                                "time": candle_time,
                                "position": "aboveBar",
                                "color": "#00ff88" if is_tp else "#ff4d6d",
                                "shape": "arrowDown",
                                "text": label,
                            })
                            del state["positions"][sym]

                    # Aggressive +0.15% entry
                    elif jump_pct >= JUMP_TRIGGER and state["cash"] >= TRADE_SIZE:
                        qty = TRADE_SIZE / price
                        state["cash"] -= TRADE_SIZE
                        state["positions"][sym] = {
                            "qty": qty,
                            "entry": price,
                            "cost": TRADE_SIZE,
                        }
                        state["trades"].insert(0, {
                            "time": time.strftime("%I:%M:%S %p"),
                            "side": "BUY (+0.15%)",
                            "coin": sym,
                            "price": price,
                            "pnl": 0.0,
                        })
                        state["markers"][sym].append({
                            "time": candle_time,
                            "position": "belowBar",
                            "color": "#00e5ff",
                            "shape": "arrowUp",
                            "text": "BUY $20",
                        })

                    state["scanner"][sym] = {
                        "price": price,
                        "jump_pct": jump_pct * 100,
                        "in_trade": sym in state["positions"],
                        "decimals": cfg["decimals"],
                    }
                    state["last_scan"] = time.strftime("%I:%M:%S %p")
            except Exception:
                pass
        time.sleep(10)


@app.route("/api/state")
def api_state():
    sym = request.args.get("coin", "BTC/USD")
    if sym not in COINS:
        sym = "BTC/USD"
    with lock:
        open_val = sum(
            pos["qty"] * state["scanner"].get(s, {}).get("price", pos["entry"])
            for s, pos in state["positions"].items()
        )
        total_equity = state["cash"] + open_val
        positions_list = []
        for s, pos in state["positions"].items():
            cur = state["scanner"].get(s, {}).get("price", pos["entry"])
            positions_list.append({
                "coin": s,
                "entry": pos["entry"],
                "current": cur,
                "pnl": (cur - pos["entry"]) * pos["qty"],
                "decimals": COINS[s]["decimals"],
            })
        return jsonify({
            "cash": state["cash"],
            "equity": total_equity,
            "last_scan": state["last_scan"],
            "scanner": state["scanner"],
            "positions": positions_list,
            "trades": state["trades"][:25],
            "candles": state["candles"].get(sym, []),
            "markers": state["markers"].get(sym, []),
            "book": state["book"].get(sym, {"asks": [], "bids": []}),
            "decimals": COINS[sym]["decimals"],
        })


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Trade2 Pro Terminal</title>
<script src="https://unpkg.com/lightweight-charts@5.0.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
  :root {
    --bg: #080b10;
    --panel: #0f141d;
    --border: #1e2736;
    --green: #00ff88;
    --red: #ff4d6d;
    --cyan: #00e5ff;
    --text: #e2e8f0;
    --muted: #7a899e;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace; }
  body { background: var(--bg); color: var(--text); padding: 10px; }
  .topbar {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 14px; margin-bottom: 10px; gap: 10px;
  }
  .brand { font-weight: 800; font-size: 16px; color: var(--green); letter-spacing: 0.5px; }
  .brand span { color: var(--cyan); font-size: 12px; margin-left: 6px; }
  .metrics { display: flex; gap: 18px; flex-wrap: wrap; }
  .metric-label { font-size: 10px; color: var(--muted); text-transform: uppercase; }
  .metric-val { font-size: 16px; font-weight: 700; }
  .tabs { display: flex; gap: 6px; margin-bottom: 10px; overflow-x: auto; }
  .tab {
    background: var(--panel); border: 1px solid var(--border); color: var(--muted);
    padding: 7px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer;
  }
  .tab.active { border-color: var(--green); color: var(--green); background: rgba(0,255,136,0.08); }
  .grid { display: grid; grid-template-columns: 2fr 1fr; gap: 10px; margin-bottom: 10px; }
  @media (max-width: 820px) { .grid { grid-template-columns: 1fr; } }
  .panel {
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 10px;
  }
  .panel-title {
    font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase;
    margin-bottom: 8px; display: flex; justify-content: space-between;
  }
  #chart { width: 100%; height: 320px; }
  .dom-row {
    display: flex; justify-content: space-between; font-size: 12px; padding: 3px 6px;
    border-radius: 3px; margin-bottom: 2px; position: relative;
  }
  .ask { color: var(--red); background: rgba(255,77,109,0.08); }
  .bid { color: var(--green); background: rgba(0,255,136,0.08); }
  .spread-bar { text-align: center; font-size: 11px; color: var(--cyan); padding: 4px 0; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); margin: 4px 0; }
  .bottom-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  @media (max-width: 820px) { .bottom-grid { grid-template-columns: 1fr; } }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th { text-align: left; color: var(--muted); font-size: 10px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }
  td { padding: 6px 0; border-bottom: 1px solid rgba(30,39,54,0.6); }
  .pos { color: var(--green); }
  .neg { color: var(--red); }
  .badge-live { color: var(--green); font-size: 11px; }
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <div class="brand">TRADE2.2 TERMINAL <span>● SCALPER +0.15%</span></div>
      <div style="font-size:11px;color:var(--muted)" id="scanTime">Connecting to Kraken feed...</div>
    </div>
    <div class="metrics">
      <div><div class="metric-label">Total Equity</div><div class="metric-val pos" id="equity">$100.00</div></div>
      <div><div class="metric-label">Paper Cash</div><div class="metric-val" id="cash">$100.00</div></div>
      <div><div class="metric-label">Net P&L</div><div class="metric-val" id="netPnl">+$0.00</div></div>
    </div>
  </div>

  <div class="tabs" id="coinTabs"></div>

  <div class="grid">
    <div class="panel">
      <div class="panel-title">
        <span id="chartHeader">BTC/USD • 15M CANDLESTICKS & EXECUTIONS</span>
        <span class="badge-live">TP +1.5% / SL -1.0%</span>
      </div>
      <div id="chart"></div>
    </div>
    <div class="panel">
      <div class="panel-title"><span>ORDER BOOK LADDER (L2)</span><span>SIZE</span></div>
      <div id="domContainer"></div>
    </div>
  </div>

  <div class="bottom-grid">
    <div class="panel">
      <div class="panel-title"><span>OPEN POSITIONS ($20/TRADE)</span></div>
      <table>
        <thead><tr><th>COIN</th><th>ENTRY</th><th>LIVE</th><th>UNREALIZED</th></tr></thead>
        <tbody id="posBody"><tr><td colspan="4" style="color:var(--muted)">Scanning for +0.15% move...</td></tr></tbody>
      </table>
    </div>
    <div class="panel">
      <div class="panel-title"><span>EXECUTION LOG</span></div>
      <table>
        <thead><tr><th>TIME</th><th>SIDE</th><th>COIN</th><th>PRICE</th><th>P&L</th></tr></thead>
        <tbody id="logBody"><tr><td colspan="5" style="color:var(--muted)">No fills yet...</td></tr></tbody>
      </table>
    </div>
  </div>

<script>
  let selectedCoin = "BTC/USD";
  const chartEl = document.getElementById("chart");
  const chart = LightweightCharts.createChart(chartEl, {
    layout: { background: { color: "#0f141d" }, textColor: "#94a3b8" },
    grid: { vertLines: { color: "#161e2b" }, horzLines: { color: "#161e2b" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#1e2736" },
    rightPriceScale: { borderColor: "#1e2736" },
  });
  const candleSeries = chart.addSeries(LightweightCharts.CandlestickSeries, {
    upColor: "#00ff88", downColor: "#ff4d6d",
    borderUpColor: "#00ff88", borderDownColor: "#ff4d6d",
    wickUpColor: "#00ff88", wickDownColor: "#ff4d6d",
  });

  window.addEventListener("resize", () => {
    chart.applyOptions({ width: chartEl.clientWidth });
  });

  async function refresh() {
    try {
      const res = await fetch(`/api/state?coin=${encodeURIComponent(selectedCoin)}`);
      const data = await res.json();

      document.getElementById("scanTime").textContent = `Last Kraken scan: ${data.last_scan} • Auto-refresh 5s`;
      document.getElementById("equity").textContent = `$${data.equity.toFixed(2)}`;
      document.getElementById("cash").textContent = `$${data.cash.toFixed(2)}`;
      const net = data.equity - 100;
      const netEl = document.getElementById("netPnl");
      netEl.textContent = `${net >= 0 ? "+" : ""}$${net.toFixed(2)}`;
      netEl.className = `metric-val ${net >= 0 ? "pos" : "neg"}`;

      // Render coin tabs
      const tabsEl = document.getElementById("coinTabs");
      tabsEl.innerHTML = "";
      Object.entries(data.scanner).forEach(([sym, info]) => {
        const btn = document.createElement("button");
        btn.className = `tab ${sym === selectedCoin ? "active" : ""}`;
        const sign = info.jump_pct >= 0 ? "+" : "";
        btn.textContent = `${sym} (${sign}${info.jump_pct.toFixed(2)}%) ${info.in_trade ? "●" : ""}`;
        btn.onclick = () => { selectedCoin = sym; refresh(); };
        tabsEl.appendChild(btn);
      });

      // Update chart
      document.getElementById("chartHeader").textContent = `${selectedCoin} • 15M CANDLESTICKS & EXECUTIONS`;
      if (data.candles && data.candles.length) {
        candleSeries.setData(data.candles);
        if (typeof candleSeries.setMarkers === "function") {
          candleSeries.setMarkers(data.markers || []);
        }
      }

      // Render Order Book Ladder
      const domEl = document.getElementById("domContainer");
      const dec = data.decimals || 2;
      let domHtml = "";
      (data.book.asks || []).forEach(([p, q]) => {
        domHtml += `<div class="dom-row ask"><span>$${p.toFixed(dec)}</span><span>${q.toFixed(3)}</span></div>`;
      });
      const livePrice = data.scanner[selectedCoin]?.price || 0;
      domHtml += `<div class="spread-bar">LAST: $${livePrice.toFixed(dec)}</div>`;
      (data.book.bids || []).forEach(([p, q]) => {
        domHtml += `<div class="dom-row bid"><span>$${p.toFixed(dec)}</span><span>${q.toFixed(3)}</span></div>`;
      });
      domEl.innerHTML = domHtml;

      // Open Positions
      const posBody = document.getElementById("posBody");
      if (data.positions.length) {
        posBody.innerHTML = data.positions.map(p => `
          <tr>
            <td><strong>${p.coin}</strong></td>
            <td>$${p.entry.toFixed(p.decimals)}</td>
            <td>$${p.current.toFixed(p.decimals)}</td>
            <td class="${p.pnl >= 0 ? "pos" : "neg"}">${p.pnl >= 0 ? "+" : ""}$${p.pnl.toFixed(2)}</td>
          </tr>
        `).join("");
      } else {
        posBody.innerHTML = `<tr><td colspan="4" style="color:var(--muted)">Scanning for +0.15% move...</td></tr>`;
      }

      // Execution Log
      const logBody = document.getElementById("logBody");
      if (data.trades.length) {
        logBody.innerHTML = data.trades.map(t => `
          <tr>
            <td>${t.time}</td>
            <td class="${t.side.startsWith("BUY") ? "pos" : ""}">${t.side}</td>
            <td>${t.coin}</td>
            <td>$${t.price}</td>
            <td class="${t.pnl >= 0 ? "pos" : "neg"}">${t.side.startsWith("BUY") ? "-$20.00" : (t.pnl >= 0 ? "+" : "") + "$" + t.pnl.toFixed(2)}</td>
          </tr>
        `).join("");
      }
    } catch (e) {}
  }

  refresh();
  setInterval(refresh, 5000);
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return HTML_PAGE


if __name__ == "__main__":
    threading.Thread(target=scan_loop, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
