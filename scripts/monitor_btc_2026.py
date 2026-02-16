#!/usr/bin/env python3
"""
Monitor Bitcoin 2026 Price Prediction events.
Focuses on Polymarket Event: "What price will Bitcoin hit in February?"
Updated to retrieve raw Opinion market data (for NO tokens) and calculate actionable arbitrage (Yes+No combination).
Includes Feishu notifications for profitable opportunities.
"""

import asyncio
import sys
import aiohttp
import re
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import logging

# Data directory
DATA_DIR = Path(__file__).parent.parent / "data"
DATA_FILE = DATA_DIR / "btc_2026_arb.jsonl"
LOG_FILE = DATA_DIR / "monitor_btc_2026.log"

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector
from omni_arb.utils.notifications import send_feishu_message

# Silence py_clob_client logs
logging.getLogger('py_clob_client').setLevel(logging.WARNING)

# Hardcoded for robustness
POLY_EVENT_SLUG = "what-price-will-bitcoin-hit-in-february-2026"
OPINION_MARKET_ID = "332"

# Notification Cooldown Management
class NotificationCooldown:
    def __init__(self, cooldown_seconds=300): # 15 minutes default
        self.last_sent = {} # {strategy_key: timestamp}
        self.cooldown = timedelta(seconds=cooldown_seconds)

    def should_send(self, key, current_profit):
        now = datetime.now(timezone.utc)
        last_time, last_profit = self.last_sent.get(key, (datetime.min.replace(tzinfo=timezone.utc), -999.0))
        
        # If enough time has passed
        if now - last_time > self.cooldown:
            return True
        
        # Or if profit improved significantly (e.g. by 2% or 0.02)
        if current_profit > last_profit + 0.02:
            return True
            
        return False

    def update(self, key, profit):
        self.last_sent[key] = (datetime.now(timezone.utc), profit)

def setup_logging():
    """Setup dual logging to console and file."""
    logger = logging.getLogger("monitor_btc_2026")
    logger.setLevel(logging.INFO)
    
    # Clear existing handlers
    if logger.handlers:
        logger.handlers.clear()
        
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    
    # File Handler
    fh = logging.FileHandler(LOG_FILE)
    fh.setFormatter(formatter)
    logger.addHandler(fh)
    
    # Console Handler (Optional, if we want logs in stdout too, 
    # but print statements are already used for the table)
    # ch = logging.StreamHandler()
    # ch.setFormatter(formatter)
    # logger.addHandler(ch)
    
    return logger

async def get_polymarket_markets_by_event(connector, event_slug):
    """Fetch all markets for a given event slug via Gamma API."""
    print(f"🔍 Fetching Polymarket Event: {event_slug}")
    url = f"https://gamma-api.polymarket.com/events?slug={event_slug}"
    
    async with aiohttp.ClientSession() as session:
        for attempt in range(3):
            try:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        print(f"❌ Poly API Error: {resp.status}")
                        await asyncio.sleep(2)
                        continue
                    
                    data = await resp.json()
                    if not data:
                        return []
                    
                    event = data[0]
                    print(f"✅ Polymarket Event Found: {event.get('title')} (ID: {event.get('id')})")
                    return event.get('markets', [])
            except Exception as e:
                print(f"⚠️ Attempt {attempt+1}/3 failed: {e}")
                await asyncio.sleep(2)
        return []

def parse_poly_question(q):
    """Parse 'Will Bitcoin reach $100,000...' -> ('Reach', 100000)"""
    q = q.replace(",", "")
    if "reach" in q.lower():
        match = re.search(r'\$(\d+)', q)
        if match: return ("Reach", int(match.group(1)))
    if "dip" in q.lower():
        match = re.search(r'\$(\d+)', q)
        if match: return ("Dip", int(match.group(1)))
    return (None, None)

def parse_opinion_outcome(name):
    """Parse '↑ 100,000' -> ('Reach', 100000)"""
    name = name.replace(",", "")
    if "↑" in name:
        match = re.search(r'(\d+)', name)
        if match: return ("Reach", int(match.group(1)))
    if "↓" in name:
        match = re.search(r'(\d+)', name)
        if match: return ("Dip", int(match.group(1)))
    return (None, None)

async def main():
    config = load_config()
    poly = PolymarketConnector(config.platforms.polymarket)
    op = OpinionConnector(config.platforms.opinion)
    logger = setup_logging()
    notifier = NotificationCooldown()
    
    print("🔌 Initializing connectors...")
    await poly.initialize()
    await op.initialize()
    
    try:
        # 1. Poly Markets
        poly_markets_data = await get_polymarket_markets_by_event(poly, POLY_EVENT_SLUG)
        if not poly_markets_data:
            print("❌ Could not find Polymarket event.")
            return

        # 2. Opinion Market (Raw Fetch for NO Tokens)
        print(f"🔍 Fetching Opinion Raw Market {OPINION_MARKET_ID}...")
        # Use our new raw fetch method or manually fetch if client update not propagated
        if hasattr(op, 'get_raw_categorical_market'):
             op_raw = await op.get_raw_categorical_market(OPINION_MARKET_ID)
        else:
             print("⚠️ 'get_raw_categorical_market' not found, falling back to basic fetch (No 'NO' token support).")
             op_raw = None

        op_map = {} # Key -> {yes: id, no: id}
        if op_raw and op_raw.child_markets:
            print(f"✅ Opinion Market Found: {op_raw.market_title}")
            for child in op_raw.child_markets:
                key = parse_opinion_outcome(child.market_title)
                if key[0]:
                    op_map[key] = {
                        "yes": child.yes_token_id,
                        "no": child.no_token_id
                    }
            print(f"   Mapped {len(op_map)} Opinion outcomes (with No tokens).")
        else:
            print("❌ Failed to map Opinion markets with NO tokens.")
            return

        # 3. Monitor Loop with Depth Analysis
        print("\n👁 Starting monitoring loop (Ctrl+C to stop)...")
        print(f"Feishu Notifications: {'ENABLED' if config.notifications.enabled and config.notifications.feishu_webhook else 'DISABLED'}")
        print(f"{'Question':<45} | {'PolyYES':<8} | {'OpYES':<8} | {'Strategy':<25} | {'Cost':<6} | {'Profit':<6} | {'MaxVol':<6}")
        print("-" * 130)
        
        cycle_id = 0
        while True:
            cycle_id += 1
            cycle_start = datetime.now(timezone.utc)
            timestamp = cycle_start.strftime("%H:%M:%S")
            logger.info("cycle_id=%s event=cycle_start timestamp=%s", cycle_id, timestamp)
            
            # Poly markets list
            for m_data in poly_markets_data:
                q = m_data.get('question')
                
                # Check if market is closed/resolved
                if m_data.get('closed'):
                    print(f"{q:<45} | {'Resolved':<8} | {'--':<8} | {'--':<25} | {'--':<6} | {'--':<6} | {'--':<6}")
                    continue

                poly_key = parse_poly_question(q)
                
                # Get Token IDs
                poly_cond_id = m_data.get('conditionId')
                poly_tokens_raw = m_data.get('clobTokenIds', '[]')
                if isinstance(poly_tokens_raw, str):
                    poly_tokens = json.loads(poly_tokens_raw)
                else:
                    poly_tokens = poly_tokens_raw
                    
                poly_outcomes = json.loads(m_data.get('outcomes', '["No", "Yes"]'))
                
                poly_no_id = None
                poly_yes_id = None
                
                if len(poly_tokens) == 2:
                    if poly_outcomes[0] == "No":
                         poly_no_id = poly_tokens[0]
                         poly_yes_id = poly_tokens[1]
                    else:
                         poly_yes_id = poly_tokens[0]
                         poly_no_id = poly_tokens[1]
                else:
                    pass
                
                # Opinion Token IDs
                op_tokens = op_map.get(poly_key)
                if not op_tokens: continue 
                
                # 4. Fetch Order Books (If IDs available)
                if poly_yes_id and op_tokens:
                    
                    p_yes_ask = None
                    p_yes_vol = 0.0
                    p_no_ask = None
                    p_no_vol = 0.0
                    o_yes_ask = None
                    o_yes_vol = 0.0
                    o_no_ask = None
                    o_no_vol = 0.0

                    # Fetch Poly Yes
                    try:
                        p_yes_book = await poly.get_order_book(poly_yes_id)
                        if p_yes_book and p_yes_book.asks:
                            p_yes_ask = float(p_yes_book.asks[0].price)
                            p_yes_vol = float(p_yes_book.asks[0].size)
                    except: pass 

                    # Fetch Poly No
                    try:
                        p_no_book = await poly.get_order_book(poly_no_id)
                        if p_no_book and p_no_book.asks:
                            p_no_ask = float(p_no_book.asks[0].price)
                            p_no_vol = float(p_no_book.asks[0].size)
                    except: pass

                    # Fetch Op Yes
                    try:
                        o_yes_book = await op.get_order_book(op_tokens['yes'])
                        if o_yes_book and o_yes_book.asks:
                            o_yes_ask = float(o_yes_book.asks[0].price)
                            o_yes_vol = float(o_yes_book.asks[0].size)
                    except: pass

                    # Fetch Op No
                    try:
                        o_no_book = await op.get_order_book(op_tokens['no'])
                        if o_no_book and o_no_book.asks:
                            o_no_ask = float(o_no_book.asks[0].price)
                            o_no_vol = float(o_no_book.asks[0].size)
                    except: pass
                    
                    # Calculate Strategies
                    # Strategy A: Buy Poly YES + Buy Op NO
                    cost_A = 999.0
                    profit_A = -999.0
                    max_vol_A = 0.0
                    
                    if p_yes_ask is not None and o_no_ask is not None:
                        cost_A = p_yes_ask + o_no_ask
                        max_vol_A = min(p_yes_vol, o_no_vol)
                        profit_A = 1.0 - cost_A
                    
                    # Strategy B: Buy Poly NO + Buy Op YES
                    cost_B = 999.0
                    profit_B = -999.0
                    max_vol_B = 0.0
                    
                    if p_no_ask is not None and o_yes_ask is not None:
                        cost_B = p_no_ask + o_yes_ask
                        max_vol_B = min(p_no_vol, o_yes_vol)
                        profit_B = 1.0 - cost_B
                    
                    best_strat = "--"
                    best_profit = -999.0
                    best_cost = 0.0
                    best_vol = 0.0
                    
                    # Determine best strategy (even if negative) or missing data
                    if profit_A > -900 and profit_B > -900:
                        if profit_A > profit_B:
                            best_strat = "Buy PolyYES + OpNO"
                            best_profit = profit_A
                            best_cost = cost_A
                            best_vol = max_vol_A
                        else:
                            best_strat = "Buy PolyNO + OpYES"
                            best_profit = profit_B
                            best_cost = cost_B
                            best_vol = max_vol_B
                    elif profit_A > -900:
                         best_strat = "Buy PolyYES + OpNO"
                         best_profit = profit_A
                         best_cost = cost_A
                         best_vol = max_vol_A
                    elif profit_B > -900:
                         best_strat = "Buy PolyNO + OpYES"
                         best_profit = profit_B
                         best_cost = cost_B
                         best_vol = max_vol_B
                    else:
                        best_strat = "No Liquidity"

                    if best_strat == "No Liquidity":
                         if p_yes_ask is None and p_no_ask is None:
                             best_strat += " (Poly Empty)"
                         elif o_yes_ask is None and o_no_ask is None:
                             best_strat += " (Op Empty)"
                    
                    # Display
                    poly_yes_disp = f"{p_yes_ask:.3f}" if p_yes_ask is not None else "NA"
                    op_yes_disp = f"{o_yes_ask:.3f}" if o_yes_ask is not None else "NA"
                    
                    profit_disp = "--"
                    if best_profit > -900:
                        profit_disp = f"{best_profit:.3f}"
                        if best_profit > 0: profit_disp += " 💰"
                        elif best_profit > -0.05: profit_disp += " 👀"
                    
                    cost_disp = f"{best_cost:.3f}" if best_cost < 900 else "NA"

                    print(f"{q:<45} | {poly_yes_disp:<8} | {op_yes_disp:<8} | {best_strat:<25} | {cost_disp:<6}  | {profit_disp:<6} | {best_vol:.1f}")

                    # JSONL Log
                    try:
                        record = {
                            "cycle_id": cycle_id,
                            "cycle_start_time": cycle_start.isoformat(),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "question": q,
                            "strategy": best_strat,
                            "cost": best_cost,
                            "profit": best_profit,
                            "max_vol": best_vol,
                            "poly_yes_ask": p_yes_ask,
                            "poly_no_ask": p_no_ask,
                            "op_yes_ask": o_yes_ask,
                            "op_no_ask": o_no_ask
                        }
                        # Always log to file logger (even if no liquidity)
                        logger.info(json.dumps(record, ensure_ascii=False))

                        # Only save profitable to JSONL
                        if best_profit > 0:
                            with open(DATA_FILE, "a") as f:
                                f.write(json.dumps(record) + "\n")
                                
                            # Send Notification
                            if config.notifications.enabled and config.notifications.feishu_webhook:
                                # Create a unique key for this strategy/question to track cooldowns
                                strat_key = f"{q}_{best_strat}"
                                if notifier.should_send(strat_key, best_profit):
                                    msg_title = f"💰 **Arbitrage Opportunity Detected** 💰"
                                    msg_content = (
                                        f"**Market**: {q}\n"
                                        f"**Strategy**: {best_strat}\n"
                                        f"**Profit**: {best_profit:.3f} per share ({(best_profit*100):.1f}%)\n"
                                        f"**Cost**: ${best_cost:.3f}\n"
                                        f"**Size**: {best_vol:.1f} shares\n"
                                        f"**Time**: {timestamp} UTC"
                                    )
                                    await send_feishu_message(
                                        config.notifications.feishu_webhook, 
                                        msg_title, 
                                        msg_content
                                    )
                                    notifier.update(strat_key, best_profit)
                                    logger.info(f"Notification sent for {q}")

                    except Exception as e:
                        logger.error("Failed to log arb: %s", e)
            
            # Since we do full fetching, sleep longer
            print(f"\n[{timestamp}] Cycle #{cycle_id} complete. Sleeping 10s...")
            await asyncio.sleep(10)

    except KeyboardInterrupt:
        print("\n🛑 Monitoring stopped.")
    except Exception as e:
        print(f"\n❌ Error: {e}")
        logger.exception("Fatal error in monitoring loop")
    finally:
        await poly.close()
        await op.close()

if __name__ == "__main__":
    asyncio.run(main())
