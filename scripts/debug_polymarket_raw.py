
import asyncio
import aiohttp
import json
import logging

# Basic logging setup
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"

async def fetch_market_raw(market_slug_or_id: str):
    """Fetch raw JSON for a market to inspect Token IDs."""
    async with aiohttp.ClientSession() as session:
        # DEBUG: Fetch the exact event slug used in the script
        target_slug = "what-price-will-bitcoin-hit-in-february-2026"
        url = f"https://gamma-api.polymarket.com/events?slug={target_slug}"
        print(f"Fetching event: {url}")
        
        async with session.get(url) as resp:
            if resp.status != 200:
                print(f"Error: {resp.status}")
                return
            data = await resp.json()
            
            if not data:
                print("❌ Event not found")
                return
                
            event = data[0]
            print(f"✅ Event Found: {event.get('title')} (ID: {event.get('id')})")
            markets = event.get('markets', [])
            print(f"Contains {len(markets)} markets.")
            
            # Print specifically the ones with "70,000" or "Dip"
            for m in markets:
                q = m.get("question", "")
                if "70,000" in q:
                    print(f"\n--- Market: {q} ---")
                    print(f"Condition ID: {m.get('conditionId')}")
                    print(f"Asset/Token ID: {m.get('clobTokenIds')}")
                    print(f"Active: {m.get('active')}")
                    print(f"Closed: {m.get('closed')}")
                    
                    # Print full raw output for this one to be sure
                    print(f"RAW: {json.dumps(m)}")
            return
            return

if __name__ == "__main__":
    asyncio.run(fetch_market_raw("bitcoin"))
