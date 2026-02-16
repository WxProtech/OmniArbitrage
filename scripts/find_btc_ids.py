import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.polymarket import PolymarketConnector
from omni_arb.connectors.opinion import OpinionConnector

async def main():
    config = load_config()
    poly = PolymarketConnector(config.platforms.polymarket)
    op = OpinionConnector(config.platforms.opinion)
    
    print("🔌 Initializing...")
    await poly.initialize()
    await op.initialize()
    
    # Polymarket Search
    print("\n🔍 Searching Polymarket for 'Bitcoin' + '2026'...")
    try:
        # Try specific slug first
        slug = "what-price-will-bitcoin-hit-in-february-2026"
        m = await poly.get_market(slug)
        if m:
             print(f"  🎯 Found by slug: {m.question}")
             print(f"     ID: {m.market_id}")
             print(f"     Outcomes: {[o.name for o in m.outcomes]}")
        else:
            # Fallback to search
            markets = await poly.get_markets(limit=500, active_only=True)
            for m in markets:
                if "Bitcoin" in m.question and "2026" in m.question:
                    print(f"  🎯 Found: {m.question}")
                    print(f"     ID: {m.market_id}")
                    print(f"     Outcomes: {[o.name for o in m.outcomes]}")
    except Exception as e:
        print(f"Poly error: {e}")

    # Opinion Search
    print("\n🔍 Searching Opinion for 'Bitcoin' + '2026'...")
    try:
        # Iterate first few pages
        found = False
        for page in range(1, 10):
            markets = await op.get_markets(limit=20, page=page)
            if not markets: break
            for m in markets:
                if "Bitcoin" in m.question and "2026" in m.question:
                    print(f"  🎯 Found: {m.question}")
                    print(f"     ID: {m.market_id}")
                    print(f"     Outcomes: {[o.name for o in m.outcomes]}")
                    found = True
        
        # Also try getting ID 332 directly just in case
        try:
            m = await op.get_market("332")
            if m:
                print(f"  🎯 Found by ID 332: {m.question}")
                print(f"     Outcomes: {[o.name for o in m.outcomes]}")
        except:
            pass

    except Exception as e:
        print(f"Op error: {e}")

    await poly.close()
    await op.close()

if __name__ == "__main__":
    asyncio.run(main())
