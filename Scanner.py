# scanner.py - Watches market data & flags 5% pumps

import time
import requests
from config import PUMP_TRIGGER_PCT, TIMEFRAME

def scan_for_pumps():
    # Placeholder for your exchange fetch logic
    # In production, this pulls 15m candles via ccxt or API
    print(f"Scanning for {PUMP_TRIGGER_PCT*100}% pumps on {TIMEFRAME}...")
    
    # For testing, return a sample pumped coin
    pumped_coins = [
        {"symbol": "MEMEUSDT", "change_pct": 0.07, "price": 0.00021}
    ]
    return pumped_coins
