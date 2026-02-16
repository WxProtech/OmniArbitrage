import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.opinion import OpinionConnector

async def find_all_opinion():
    config = load_config()
    op = OpinionConnector(config.platforms.opinion)
    print("🔌 Initializing Opinion connector...")
    await op.initialize()
    
    print("\n🔍 Searching ALL Opinion markets for 'Bitcoin' AND 'Price'...")
    try:
        count = 0
        for page in range(1, 30): # Search deeper
            markets = await op.get_markets(active_only=True, limit=20, page=page)
            if not markets: break
            
            for m in markets:
                q = m.question.lower()
                if "bitcoin" in q and "price" in q:
                    print(f"🎯 FOUND: {m.question} (ID: {m.market_id})")
                    print(f"   Outcomes: {[o.name for o in m.outcomes]}")
                    count += 1
        
        if count == 0:
            print("❌ No markets found with 'Bitcoin' and 'Price'")

    except Exception as e:
        print(f"❌ Error: {e}")
    
    await op.close()

if __name__ == "__main__":
    asyncio.run(find_all_opinion())
