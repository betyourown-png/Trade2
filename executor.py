import osimport os
import json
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

# SWING SETTINGS ($20.00 DOLLAR TARGETS + INSTANT /PING)
STARTING_CASH = 1000.00
ALLOCATION_PCT = 0.50    # Deploy 50% ($500) per entry so a 4% move hits +$20.00
MAX_STACK_PER_COIN = 1   # 1 concentrated position per coin (up to 2 coins active)
JUMP_TRIGGER = 0.0003    # +0.03% 1-minute tick triggers entry
TAKE_PROFIT_USD = 20.00  # Hold until position hits +$20.00 profit
STOP_LOSS_USD = 20.00    # Hold through noise down to -$20.00 loss
TRAIL_ARM_USD = 12.00    # Arm trailing stop once profit hits +$12.00
TRAIL_DROP_USD = 5.00    # Exit if profit drops $5.00 from its peak (locks in +$7+)
COOLDOWN_SEC = 20        # 20s cooldown between buys
STATE_FILE = "trade2_state.json"


def load_saved_state():
    default = {
        "cash": STARTING_CASH,
        "positions": {},
        "trades": [],
        "markers": {sym: [] for sym in COINS},
        "scanner": {},
        "candles": {sym: [] for sym in COINS},
        "book": {sym: {"asks": [], "bids": []} for sym in COINS},
        "last_buy_ts": {sym: 0.0 for sym in COINS},
        "last_scan": "Starting...",
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                saved = json.load(f)
            default["cash"] = float(saved.get("cash", STARTING_CASH))
            default["positions"] = saved.get("positions", {})
            default["trades"] = saved.get("trades", [])[:30]
        except Exception:
            pass
    return default


def save_state():
    try:
        snapshot = {
            "cash": state["cash"],
            "positions": state["positions"],
            "trades": state["trades"][:30],
        }
        with open(STATE_FILE, "w") as f:
            json.dump(snapshot, f)
    except Exception:
        pass


state = load_saved_state()
lock = threading.Lock()


def scan_loop():
    while True:
        for sym, cfg in COINS.items():
            pair = cfg["pair"]
            try:
                # 1. Fetch 1-MINUTE OHLC candles
                ohlc_res = requests.get(
                    f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=1",
                    timeout=6,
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
                        for c in raw_candles[-90:]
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
                    timeout=6,
                ).json().get("result", {})
                book_data = next((v for v in depth_res.values() if isinstance(v, dict)), {})
                asks = [[float(a[0]), float(a[1])] for a in book_data.get("asks", [])[:7]]
                bids = [[float(b[0]), float(b[1])] for b in book_data.get("bids", [])[:7]]

                changed = False
                with lock:
                    state["candles"][sym] = formatted
                    state["book"][sym] = {"asks": list(reversed(asks)), "bids": bids}

                    # 3. Manage open positions using $20.00 dollar targets
                    open_list = state["positions"].get(sym, [])
                    remaining = []
                    for pos in open_list:
                        if price > pos["peak"]:
                            pos["peak"] = price
                        pnl_usd = (pos["qty"] * price) - pos["cost"]
                        peak_pnl_usd = (pos["qty"] * pos["peak"]) - pos["cost"]
                        pullback_usd = peak_pnl_usd - pnl_usd

                        hit_tp = pnl_usd >= TAKE_PROFIT_USD
                        hit_sl = pnl_usd <= -STOP_LOSS_USD
                        hit_trail = peak_pnl_usd >= TRAIL_ARM_USD and pullback_usd >= TRAIL_DROP_USD

                        if hit_tp or hit_sl or hit_trail:
                            proceeds = pos["qty"] * price
                            state["cash"] += proceeds
                            changed = True
                            reason = "TP +$20" if hit_tp else ("TRAIL" if hit_trail else "SL -$20")
                            state["trades"].insert(0, {
                                "time": time.strftime("%I:%M:%S %p"),
                                "side": f"SELL ({reason})",
                                "coin": sym,
                                "price": price,
                                "pnl": pnl_usd,
                                "cost": pos["cost"],
                            })
                            state["markers"][sym].append({
                                "time": candle_time,
                                "position": "aboveBar",
                                "color": "#00ff88" if pnl_usd >= 0 else "#ff4d6d",
                                "shape": "arrowDown",
                                "text": reason,
                            })
                        else:
                            remaining.append(pos)
                    state["positions"][sym] = remaining

                    # 4. Entry logic
                    now = time.time()
                    can_stack = len(remaining) < MAX_STACK_PER_COIN
                    cooldown_ok = (now - state["last_buy_ts"][sym]) >= COOLDOWN_SEC
                    if jump_pct >= JUMP_TRIGGER and can_stack and cooldown_ok and state["cash"] >= 50.00:
                        bet = round(max(50.00, state["cash"] * ALLOCATION_PCT), 2)
                        bet = min(bet, state["cash"])
                        qty = bet / price
                        state["cash"] -= bet
                        state["last_buy_ts"][sym] = now
                        state["positions"].setdefault(sym, []).append({
                            "qty": qty,
                            "entry": price,
                            "peak": price,
                            "cost": bet,
                        })
                        changed = True
                        state["trades"].insert(0, {
                            "time": time.strftime("%I:%M:%S %p"),
                            "side": f"BUY #{len(state['positions'][sym])}",
                            "coin": sym,
                            "price": price,
                            "pnl": 0.0,
                            "cost": bet,
                        })
                        state["markers"][sym].append({
                            "time": candle_time,
                            "position": "belowBar",
                            "color": "#00e5ff",
                            "shape": "arrowUp",
                            "text": f"BUY ${bet:.0f}",
                        })

                    state["scanner"][sym] = {
                        "price": price,
                        "jump_pct": jump_pct * 100,
                        "stack": len(state["positions"].get(sym, [])),
                        "decimals": cfg["decimals"],
                    }
                    state["last_scan"] = time.strftime("%I:%M:%S %p")
                    if changed:
                        save_state()
            except Exception:
                pass
        time.sleep(4)


@app.route("/ping")
def ping():
    return "ok", 200


@app.route("/api/state")
def api_state():
    sym = request.args.get("coin", "BTC/USD")
    if sym not in COINS:
        sym = "BTC/USD"
    with lock:
        open_val = 0.0
        positions_list = []
        for s, pos_group in state["positions"].items():
            cur = state["scanner"].get(s, {}).get("price")
            for idx, pos in enumerate(pos_group, start=1):
                c_price = cur if cur is not None else pos["entry"]
                open_val += pos["qty"] * c_price
                positions_list.append({
                    "coin": f"{s} #{idx}",
                    "entry": pos["entry"],
                    "current": c_price,
                    "pnl": (c_price - pos["entry"]) * pos["qty"],
                    "decimals": COINS[s]["decimals"],
                })
        total_equity = state["cash"] + open_val
        return jsonify({
            "cash": state["cash"],
            "equity": total_equity,
            "starting_cash": STARTING_CASH,
            "last_scan": state["last_scan"],
            "scanner": state["scanner"],
            "positions": positions_list,
            "trades": state["trades"][:30],
            "candles": state["candles"].get(sym, []),
            "markers": state["markers"].get(sym, []),
            "book": state["book"].get(sym, {"asks": [], "bids": []}),
            "decimals": COINS[sym]["decimals"],
        })


@app.route("/api/reset")
def api_reset():
    with lock:
        state["cash"] = STARTING_CASH
        state["positions"] = {}
        state["trades"] = []
        save_state()
    return jsonify({"status": "reset", "cash": STARTING_CASH})


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Trade2 Turbo Swing</title>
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
    border-radius: 3px; margin-bottom: 2px;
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
  .neutral { color: var(--cyan); }
  .badge-live { color: var(--green); font-size: 11px; }
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <div class="brand">TRADE2.2 TURBO <span>● $20 SWING MODE</span></div>
      <div style="font-size:11px;color:var(--muted)" id="scanTime">Connecting to Kraken 1m feed...</div>
    </div>
    <div class="metrics">
      <div><div class="metric-label">Total Equity</div><div class="metric-val pos" id="equity">$1000.00</div></div>
      <div><div class="metric-label">Paper Cash</div><div class="metric-val" id="cash">$1000.00</div></div>
      <div><div class="metric-label">Net P&L</div><div class="metric-val" id="netPnl">+$0.00</div></div>
    </div>
  </div>

  <div class="tabs" id="coinTabs"></div>

  <div class="grid">
    <div class="panel">
      <div class="panel-title">
        <span id="chartHeader">BTC/USD • 1M CANDLESTICKS & FILLS</span>
        <span class="badge-live">TP +$20 / TRAIL -$5 (ARM +$12) / SL -$20</span>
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
      <div class="panel-title"><span>OPEN POSITIONS (50% EQUITY)</span></div>
      <table>
        <thead><tr><th>COIN</th><th>ENTRY</th><th>LIVE</th><th>UNREALIZED</th></tr></thead>
        <tbody id="posBody"><tr><td colspan="4" style="color:var(--muted)">Hunting +0.03% 1m ticks...</td></tr></tbody>
      </table>
    </div>
    <div class="panel">
      <div class="panel-title"><span>RAPID EXECUTION LOG</span></div>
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

      document.getElementById("scanTime").textContent = `Last 1m scan: ${data.last_scan} • Auto-refresh 3s`;
      document.getElementById("equity").textContent = `$${data.equity.toFixed(2)}`;
      document.getElementById("cash").textContent = `$${data.cash.toFixed(2)}`;
      const baseCash = data.starting_cash || 1000;
      const net = data.equity - baseCash;
      const netEl = document.getElementById("netPnl");
      netEl.textContent = `${net >= 0 ? "+" : ""}$${net.toFixed(2)}`;
      netEl.className = `metric-val ${net >= 0 ? "pos" : "neg"}`;

      const tabsEl = document.getElementById("coinTabs");
      tabsEl.innerHTML = "";
      Object.entries(data.scanner).forEach(([sym, info]) => {
        const btn = document.createElement("button");
        btn.className = `tab ${sym === selectedCoin ? "active" : ""}`;
        const sign = info.jump_pct >= 0 ? "+" : "";
        const dots = "●".repeat(info.stack || 0);
        btn.textContent = `${sym} (${sign}${info.jump_pct.toFixed(2)}%) ${dots}`;
        btn.onclick = () => { selectedCoin = sym; refresh(); };
        tabsEl.appendChild(btn);
      });

      document.getElementById("chartHeader").textContent = `${selectedCoin} • 1M CANDLESTICKS & FILLS`;
      if (data.candles && data.candles.length) {
        candleSeries.setData(data.candles);
        if (typeof candleSeries.setMarkers === "function") {
          candleSeries.setMarkers(data.markers || []);
        }
      }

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
        posBody.innerHTML = `<tr><td colspan="4" style="color:var(--muted)">Hunting +0.03% 1m ticks...</td></tr>`;
      }

      const logBody = document.getElementById("logBody");
      if (data.trades.length) {
        logBody.innerHTML = data.trades.map(t => {
          const isBuy = t.side.startsWith("BUY");
          const cls = isBuy ? "neutral" : (t.pnl >= 0 ? "pos" : "neg");
          const val = isBuy ? `OPEN ($${t.cost.toFixed(0)})` : `${t.pnl >= 0 ? "+" : ""}$${t.pnl.toFixed(2)}`;
          return `
            <tr>
              <td>${t.time}</td>
              <td class="${isBuy ? "pos" : ""}">${t.side}</td>
              <td>${t.coin}</td>
              <td>$${t.price}</td>
              <td class="${cls}">${val}</td>
            </tr>
          `;
        }).join("");
      }
    } catch (e) {}
  }

  refresh();
  setInterval(refresh, 3000);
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
import json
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

# HYPER-AGGRESSIVE 1M SCALPER SETTINGS (WIDE SWING EXITS + DISK PERSISTENCE)
STARTING_CASH = 1000.00
ALLOCATION_PCT = 0.25    # Deploy 25% of available cash per entry
MAX_STACK_PER_COIN = 2   # Allow pyramiding up to 2 entries per coin
JUMP_TRIGGER = 0.0003    # +0.03% 1-minute move triggers immediate buy
TAKE_PROFIT = 0.0125     # +1.25% momentum target
STOP_LOSS = 0.0150       # -1.50% room to breathe through noise
TRAIL_ARM = 0.0060       # Arm trailing stop once position hits +0.60%
TRAIL_DROP = 0.0050      # -0.50% pullback from peak triggers trailing exit
COOLDOWN_SEC = 20        # 20s cooldown per coin between stacked buys
STATE_FILE = "trade2_state.json"


def load_saved_state():
    default = {
        "cash": STARTING_CASH,
        "positions": {},
        "trades": [],
        "markers": {sym: [] for sym in COINS},
        "scanner": {},
        "candles": {sym: [] for sym in COINS},
        "book": {sym: {"asks": [], "bids": []} for sym in COINS},
        "last_buy_ts": {sym: 0.0 for sym in COINS},
        "last_scan": "Starting...",
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                saved = json.load(f)
            default["cash"] = float(saved.get("cash", STARTING_CASH))
            default["positions"] = saved.get("positions", {})
            default["trades"] = saved.get("trades", [])[:30]
        except Exception:
            pass
    return default


def save_state():
    try:
        snapshot = {
            "cash": state["cash"],
            "positions": state["positions"],
            "trades": state["trades"][:30],
        }
        with open(STATE_FILE, "w") as f:
            json.dump(snapshot, f)
    except Exception:
        pass


state = load_saved_state()
lock = threading.Lock()


def scan_loop():
    while True:
        for sym, cfg in COINS.items():
            pair = cfg["pair"]
            try:
                # 1. Fetch 1-MINUTE OHLC candles for rapid scalping
                ohlc_res = requests.get(
                    f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=1",
                    timeout=6,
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
                        for c in raw_candles[-90:]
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
                    timeout=6,
                ).json().get("result", {})
                book_data = next((v for v in depth_res.values() if isinstance(v, dict)), {})
                asks = [[float(a[0]), float(a[1])] for a in book_data.get("asks", [])[:7]]
                bids = [[float(b[0]), float(b[1])] for b in book_data.get("bids", [])[:7]]

                changed = False
                with lock:
                    state["candles"][sym] = formatted
                    state["book"][sym] = {"asks": list(reversed(asks)), "bids": bids}

                    # 3. Manage open positions (TP, SL, and Trailing Stop)
                    open_list = state["positions"].get(sym, [])
                    remaining = []
                    for pos in open_list:
                        if price > pos["peak"]:
                            pos["peak"] = price
                        pnl_pct = (price - pos["entry"]) / pos["entry"]
                        drop_from_peak = (pos["peak"] - price) / pos["peak"]

                        hit_tp = pnl_pct >= TAKE_PROFIT
                        hit_sl = pnl_pct <= -STOP_LOSS
                        hit_trail = pnl_pct >= TRAIL_ARM and drop_from_peak >= TRAIL_DROP

                        if hit_tp or hit_sl or hit_trail:
                            proceeds = pos["qty"] * price
                            pnl_usd = proceeds - pos["cost"]
                            state["cash"] += proceeds
                            changed = True
                            reason = "TP +1.25%" if hit_tp else ("TRAIL" if hit_trail else "SL -1.50%")
                            state["trades"].insert(0, {
                                "time": time.strftime("%I:%M:%S %p"),
                                "side": f"SELL ({reason})",
                                "coin": sym,
                                "price": price,
                                "pnl": pnl_usd,
                                "cost": pos["cost"],
                            })
                            state["markers"][sym].append({
                                "time": candle_time,
                                "position": "aboveBar",
                                "color": "#00ff88" if pnl_usd >= 0 else "#ff4d6d",
                                "shape": "arrowDown",
                                "text": reason,
                            })
                        else:
                            remaining.append(pos)
                    state["positions"][sym] = remaining

                    # 4. Aggressive entry + pyramiding
                    now = time.time()
                    can_stack = len(remaining) < MAX_STACK_PER_COIN
                    cooldown_ok = (now - state["last_buy_ts"][sym]) >= COOLDOWN_SEC
                    if jump_pct >= JUMP_TRIGGER and can_stack and cooldown_ok and state["cash"] >= 10.00:
                        bet = round(max(10.00, state["cash"] * ALLOCATION_PCT), 2)
                        bet = min(bet, state["cash"])
                        qty = bet / price
                        state["cash"] -= bet
                        state["last_buy_ts"][sym] = now
                        state["positions"].setdefault(sym, []).append({
                            "qty": qty,
                            "entry": price,
                            "peak": price,
                            "cost": bet,
                        })
                        changed = True
                        state["trades"].insert(0, {
                            "time": time.strftime("%I:%M:%S %p"),
                            "side": f"BUY #{len(state['positions'][sym])}",
                            "coin": sym,
                            "price": price,
                            "pnl": 0.0,
                            "cost": bet,
                        })
                        state["markers"][sym].append({
                            "time": candle_time,
                            "position": "belowBar",
                            "color": "#00e5ff",
                            "shape": "arrowUp",
                            "text": f"BUY ${bet:.0f}",
                        })

                    state["scanner"][sym] = {
                        "price": price,
                        "jump_pct": jump_pct * 100,
                        "stack": len(state["positions"].get(sym, [])),
                        "decimals": cfg["decimals"],
                    }
                    state["last_scan"] = time.strftime("%I:%M:%S %p")
                    if changed:
                        save_state()
            except Exception:
                pass
        time.sleep(4)


@app.route("/api/state")
def api_state():
    sym = request.args.get("coin", "BTC/USD")
    if sym not in COINS:
        sym = "BTC/USD"
    with lock:
        open_val = 0.0
        positions_list = []
        for s, pos_group in state["positions"].items():
            cur = state["scanner"].get(s, {}).get("price")
            for idx, pos in enumerate(pos_group, start=1):
                c_price = cur if cur is not None else pos["entry"]
                open_val += pos["qty"] * c_price
                positions_list.append({
                    "coin": f"{s} #{idx}",
                    "entry": pos["entry"],
                    "current": c_price,
                    "pnl": (c_price - pos["entry"]) * pos["qty"],
                    "decimals": COINS[s]["decimals"],
                })
        total_equity = state["cash"] + open_val
        return jsonify({
            "cash": state["cash"],
            "equity": total_equity,
            "starting_cash": STARTING_CASH,
            "last_scan": state["last_scan"],
            "scanner": state["scanner"],
            "positions": positions_list,
            "trades": state["trades"][:30],
            "candles": state["candles"].get(sym, []),
            "markers": state["markers"].get(sym, []),
            "book": state["book"].get(sym, {"asks": [], "bids": []}),
            "decimals": COINS[sym]["decimals"],
        })


@app.route("/api/reset")
def api_reset():
    with lock:
        state["cash"] = STARTING_CASH
        state["positions"] = {}
        state["trades"] = []
        save_state()
    return jsonify({"status": "reset", "cash": STARTING_CASH})


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Trade2 Turbo Scalper</title>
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
    border-radius: 3px; margin-bottom: 2px;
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
  .neutral { color: var(--cyan); }
  .badge-live { color: var(--green); font-size: 11px; }
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <div class="brand">TRADE2.2 TURBO <span>● 1M SCALPER +0.03%</span></div>
      <div style="font-size:11px;color:var(--muted)" id="scanTime">Connecting to Kraken 1m feed...</div>
    </div>
    <div class="metrics">
      <div><div class="metric-label">Total Equity</div><div class="metric-val pos" id="equity">$1000.00</div></div>
      <div><div class="metric-label">Paper Cash</div><div class="metric-val" id="cash">$1000.00</div></div>
      <div><div class="metric-label">Net P&L</div><div class="metric-val" id="netPnl">+$0.00</div></div>
    </div>
  </div>

  <div class="tabs" id="coinTabs"></div>

  <div class="grid">
    <div class="panel">
      <div class="panel-title">
        <span id="chartHeader">BTC/USD • 1M CANDLESTICKS & FILLS</span>
        <span class="badge-live">TP +1.25% / TRAIL -0.50% / SL -1.50%</span>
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
      <div class="panel-title"><span>OPEN STACKED POSITIONS (25% EQUITY)</span></div>
      <table>
        <thead><tr><th>COIN</th><th>ENTRY</th><th>LIVE</th><th>UNREALIZED</th></tr></thead>
        <tbody id="posBody"><tr><td colspan="4" style="color:var(--muted)">Hunting +0.03% 1m ticks...</td></tr></tbody>
      </table>
    </div>
    <div class="panel">
      <div class="panel-title"><span>RAPID EXECUTION LOG</span></div>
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

      document.getElementById("scanTime").textContent = `Last 1m scan: ${data.last_scan} • Auto-refresh 3s`;
      document.getElementById("equity").textContent = `$${data.equity.toFixed(2)}`;
      document.getElementById("cash").textContent = `$${data.cash.toFixed(2)}`;
      const baseCash = data.starting_cash || 1000;
      const net = data.equity - baseCash;
      const netEl = document.getElementById("netPnl");
      netEl.textContent = `${net >= 0 ? "+" : ""}$${net.toFixed(2)}`;
      netEl.className = `metric-val ${net >= 0 ? "pos" : "neg"}`;

      const tabsEl = document.getElementById("coinTabs");
      tabsEl.innerHTML = "";
      Object.entries(data.scanner).forEach(([sym, info]) => {
        const btn = document.createElement("button");
        btn.className = `tab ${sym === selectedCoin ? "active" : ""}`;
        const sign = info.jump_pct >= 0 ? "+" : "";
        const dots = "●".repeat(info.stack || 0);
        btn.textContent = `${sym} (${sign}${info.jump_pct.toFixed(2)}%) ${dots}`;
        btn.onclick = () => { selectedCoin = sym; refresh(); };
        tabsEl.appendChild(btn);
      });

      document.getElementById("chartHeader").textContent = `${selectedCoin} • 1M CANDLESTICKS & FILLS`;
      if (data.candles && data.candles.length) {
        candleSeries.setData(data.candles);
        if (typeof candleSeries.setMarkers === "function") {
          candleSeries.setMarkers(data.markers || []);
        }
      }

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
        posBody.innerHTML = `<tr><td colspan="4" style="color:var(--muted)">Hunting +0.03% 1m ticks...</td></tr>`;
      }

      const logBody = document.getElementById("logBody");
      if (data.trades.length) {
        logBody.innerHTML = data.trades.map(t => {
          const isBuy = t.side.startsWith("BUY");
          const cls = isBuy ? "neutral" : (t.pnl >= 0 ? "pos" : "neg");
          const val = isBuy ? `OPEN ($${t.cost.toFixed(0)})` : `${t.pnl >= 0 ? "+" : ""}$${t.pnl.toFixed(2)}`;
          return `
            <tr>
              <td>${t.time}</td>
              <td class="${isBuy ? "pos" : ""}">${t.side}</td>
              <td>${t.coin}</td>
              <td>$${t.price}</td>
              <td class="${cls}">${val}</td>
            </tr>
          `;
        }).join("");
      }
    } catch (e) {}
  }

  refresh();
  setInterval(refresh, 3000);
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
