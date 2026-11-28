# agent.py - Evaluates flagged coins & decides trade actions

import time

def evaluate_coin(coin_data):
    # Placeholder for Gemini analysis logic
    print(f"Evaluating {coin_data['symbol']} at ${coin_data['price']}...")
    
    # For testing, we'll instruct it to buy the pumped coin
    decision = {
        "action": "BUY",
        "reason": "5% pump in 15m",

        "confidence": "HIGH"
    }
    print(f"Decision: {decision}")
    return decision
