import os
import time
import threading
from datetime import datetime, timezone
import requests
from flask import Flask, jsonify, render_template_string

# --- STRATEGY CONFIGURATION ---
STARTING_BALANCE = 100.00
RISK_PER_TRADE = 0.025      # 2.5% position size
JUMP_THRESHOLD = 0.05       # 5.0% 15-minute jump trigger
TAKE_PROFIT = 0.15          # 15.0% profit target
STOP_LOSS = 0.10            # 10.0% stop loss
POLL_SECONDS = 60           # Scan every 60 seconds

PAIRS = {
    "XXBTZUSD": "BTC/USD",
    "XETHZUSD": "ETH/USD",
    "XDGUSD":   "DOGE/USD",
    "SOLUSD":   "SOL/USD",
    "SHIBUSD":  "SHIB/USD",
}

KRAKEN_OHLC_URL = "https://api.kraken.com/0/public/OHLC"

state_lock = threading.Lock()
state = {
    "cash": STARTING_BALANCE,
    "starting_balance": STARTING_BALANCE,
    "wins": 0,
    "losses": 0,
    "skipped": 0,
    "positions": {},
    "latest_prices": {},
    "equity_history": [
        {"time": datetime.now(timezone.utc).strftime("%H:%M"), "equity": STARTING_BALANCE, "event": "START"}
    ],
    "logs": [],
    "agents": {
        "scanner": "Scanning 5 pairs (15m)",
        "forecaster": "Awaiting +5.0% jump",
        "risk": "2.5% size | +15%/-10%",
    },
}


def add_log(agent, message, level="info"):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    entry = {"time": ts, "agent": agent, "message": message, "level": level}
    print(f"[{ts}] {agent}: {message}", flush=True)
    with state_lock:
        state["logs"].insert(0, entry)
        state["logs"] = state["logs"][:60]


def get_15m_candles(kraken_pair):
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


def compute_total_equity():
    total = state["cash"]
    for sym, pos in state["positions"].items():
        price = state["latest_prices"].get(sym, pos["entry"])
        total += pos["qty"] * price
    return total


def trading_loop():
    add_log("SCANNER", "Trade2.2 Multi-Agent Engine Live (Keyless Kraken Feed)", "buy")

    while True:
        try:
            top_mover = ("", -999.0)

            for kraken_pair, symbol in PAIRS.items():
                candles = get_15m_candles(kraken_pair)
                if len(candles) < 2:
                    continue

                prev_close = float(candles[-2][4])
                curr_price = float(candles[-1][4])
                pct_change = (curr_price - prev_close) / prev_close

                with state_lock:
                    state["latest_prices"][symbol] = curr_price

                if pct_change > top_mover[1]:
                    top_mover = (symbol, pct_change)

                with state_lock:
                    pos = state["positions"].get(symbol)

                if pos:
                    pnl_pct = (curr_price - pos["entry"]) / pos["entry"]
                    if pnl_pct >= TAKE_PROFIT or pnl_pct <= -STOP_LOSS:
                        exit_val = pos["qty"] * curr_price
                        pnl_usd = exit_val - pos["usd"]
                        is_win = pnl_usd >= 0
                        tag = "TAKE PROFIT" if is_win else "STOP LOSS"

                        with state_lock:
                            state["cash"] += exit_val
                            if is_win:
                                state["wins"] += 1
                            else:
                                state["losses"] += 1
                            del state["positions"][symbol]
                            eq = compute_total_equity()
                            state["equity_history"].append({
                                "time": datetime.now(timezone.utc).strftime("%H:%M"),
                                "equity": round(eq, 2),
                                "event": "WIN" if is_win else "LOSS",
                            })
                            state["equity_history"] = state["equity_history"][-40:]
                            state["agents"]["risk"] = f"Closed {symbol} ({pnl_pct*100:+.1f}%)"

                        add_log(
                            "RISK MANAGER",
                            f"{tag}: Sold {symbol} @ ${curr_price:.6f} | {pnl_usd:+.2f} ({pnl_pct*100:+.2f}%)",
                            "buy" if is_win else "loss",
                        )

                elif pct_change >= JUMP_THRESHOLD:
                    with state_lock:
                        cash_avail = state["cash"]
                        bet_size = round(cash_avail * RISK_PER_TRADE, 2)

                    if bet_size >= 0.50 and cash_avail >= bet_size:
                        qty = bet_size / curr_price
                        with state_lock:
                            state["cash"] -= bet_size
                            state["positions"][symbol] = {
                                "entry": curr_price,
                                "qty": qty,
                                "usd": bet_size,
                            }
                            eq = compute_total_equity()
                            state["equity_history"].append({
                                "time": datetime.now(timezone.utc).strftime("%H:%M"),
                                "equity": round(eq, 2),
                                "event": "BUY",
                            })
                            state["equity_history"] = state["equity_history"][-40:]
                            state["agents"]["forecaster"] = f"Breakout {symbol} +{pct_change*100:.2f}%"
                            state["agents"]["risk"] = f"Entered ${bet_size:.2f} {symbol}"

                        add_log(
                            "FORECASTER",
                            f"Bought {symbol} @ ${curr_price:.6f} (+{pct_change*100:.2f}% 15m jump) | Size ${bet_size:.2f}",
                            "buy",
                        )
                    else:
                        with state_lock:
                            state["skipped"] += 1
                        add_log("RISK MANAGER", f"Skipped {symbol} (+{pct_change*100:.2f}%) -> Insufficient cash", "skip")

            with state_lock:
                eq = compute_total_equity()
                state["equity_history"].append({
                    "time": datetime.now(timezone.utc).strftime("%H:%M"),
                    "equity": round(eq, 2),
                    "event": "TICK",
                })
                state["equity_history"] = state["equity_history"][-40:]
                if top_mover[0]:
                    state["agents"]["scanner"] = f"Top: {top_mover[0]} ({top_mover[1]*100:+.2f}%)"

            add_log("SCANNER", f"Scan complete | Top 15m: {top_mover[0]} ({top_mover[1]*100:+.2f}%) | Equity: ${eq:.2f}", "info")

        except Exception as e:
            add_log("RISK MANAGER", f"Feed warning: {e}", "loss")

        time.sleep(POLL_SECONDS)


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Trade2.2 Terminal</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
  body { background:#0b0e14; color:#e6edf3; font-family:-apple-system,BlinkMacSystemFont,sans-serif; margin:0; padding:14px; }
  .card { background:#131822; border:1px solid #222a38; border-radius:16px; padding:16px; margin-bottom:12px; }
  .equity { font-size:38px; font-weight:800; letter-spacing:-1px; margin:2px 0 8px; }
  .pill { background:#103828; color:#2ee58f; font-weight:700; padding:3px 9px; border-radius:999px; font-size:13px; }
  .pill.neg { background:#3b161d; color:#ff5c77; }
  .stats { font-size:13px; color:#8b949e; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  .w { color:#2ee58f; font-weight:700; } .l { color:#ff5c77; font-weight:700; }
  .agents { display:grid; grid-template-columns:repeat(3,1fr); gap:8px; }
  .agent { background:#181f2c; border-radius:12px; padding:10px 8px; text-align:center; border:1px solid #263042; }
  .agent-name { font-size:10px; font-weight:800; letter-spacing:0.6px; color:#7aa2f7; margin-bottom:4px; }
  .agent-status { font-size:11px; color:#c9d1d9; line-height:1.25; }
  .log-row { font-size:12px; padding:7px 0; border-bottom:1px solid #1c222e; display:flex; gap:8px; }
  .tag { font-weight:800; font-size:10px; padding:2px 6px; border-radius:6px; white-space:nowrap; height:fit-content; }
  .tag.SCANNER { background:#1b2838; color:#58a6ff; }
  .tag.FORECASTER { background:#2d1f3d; color:#d2a8ff; }
  .tag.RISK { background:#153326; color:#3fb950; }
  .buy { color:#2ee58f; } .loss { color:#ff5c77; } .skip { color:#d29922; }
</style>
</head>
<body>
  <div class="card">
    <div style="font-size:12px;color:#8b949e;">TRADE2.2 LIVE EQUITY <span style="color:#2ee58f;">● LIVE</span></div>
    <div class="equity" id="eq">$100.00</div>
    <div class="stats">
      <span class="pill" id="mult">1.00x</span>
      <span id="pnl">+$0.00</span>
      <span><span class="w" id="wins">0W</span> <span class="l" id="losses">0L</span> <span id="skip">0 skipped</span></span>
    </div>
    <div style="height:150px;margin-top:12px;"><canvas id="chart"></canvas></div>
  </div>

  <div class="card">
    <div style="font-size:13px;font-weight:700;margin-bottom:10px;">Agents</div>
    <div class="agents">
      <div class="agent"><div class="agent-name">SCANNER</div><div class="agent-status" id="ag-scan">...</div></div>
      <div class="agent"><div class="agent-name">FORECASTER</div><div class="agent-status" id="ag-fore">...</div></div>
      <div class="agent"><div class="agent-name">RISK MANAGER</div><div class="agent-status" id="ag-risk">...</div></div>
    </div>
  </div>

  <div class="card">
    <div style="font-size:13px;font-weight:700;margin-bottom:6px;">Log</div>
    <div id="logs"></div>
  </div>

<script>
const ctx = document.getElementById('chart').getContext('2d');
const eqChart = new Chart(ctx, {
  type: 'line',
  data: { labels: [], datasets: [{ data: [], borderColor: '#2ee58f', backgroundColor: 'rgba(46,229,143,0.12)', fill: true, tension: 0.3, pointRadius: 3 }] },
  options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { display: false }, y: { grid: { color: '#1f2633' }, ticks: { color: '#8b949e', font: { size: 11 } } } } }
});

async function refresh() {
  const r = await fetch('/api/state');
  const d = await r.json();
  document.getElementById('eq').innerText = '$' + d.equity.toFixed(2);
  const diff = d.equity - d.starting_balance;
  const mult = d.equity / d.starting_balance;
  const pill = document.getElementById('mult');
  pill.innerText = mult.toFixed(2) + 'x';
  pill.className = diff >= 0 ? 'pill' : 'pill neg';
  document.getElementById('pnl').innerText = (diff >= 0 ? '+$' : '-$') + Math.abs(diff).toFixed(2);
  document.getElementById('wins').innerText = d.wins + 'W';
  document.getElementById('losses').innerText = d.losses + 'L';
  document.getElementById('skip').innerText = d.skipped + ' skipped';
  document.getElementById('ag-scan').innerText = d.agents.scanner;
  document.getElementById('ag-fore').innerText = d.agents.forecaster;
  document.getElementById('ag-risk').innerText = d.agents.risk;

  eqChart.data.labels = d.equity_history.map(p => p.time);
  eqChart.data.datasets[0].data = d.equity_history.map(p => p.equity);
  eqChart.update();

  document.getElementById('logs').innerHTML = d.logs.map(l => {
    const cls = l.agent.startsWith('RISK') ? 'RISK' : l.agent;
    return `<div class="log-row"><span style="color:#6e7681">${l.time}</span><span class="tag ${cls}">${l.agent}</span><span class="${l.level}">${l.message}</span></div>`;
  }).join('');
}
refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>
"""

app = Flask(__name__)


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/state")
def api_state():
    with state_lock:
        eq = compute_total_equity()
        return jsonify({
            "equity": eq,
            "cash": state["cash"],
            "starting_balance": state["starting_balance"],
            "wins": state["wins"],
            "losses": state["losses"],
            "skipped": state["skipped"],
            "agents": state["agents"],
            "equity_history": state["equity_history"],
            "logs": state["logs"][:25],
        })


if __name__ == "__main__":
    t = threading.Thread(target=trading_loop, daemon=True)
    t.start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
