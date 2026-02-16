import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.opinion import OpinionConnector

async def find_opinion_market():
    config = load_config()
    op = OpinionConnector(config.platforms.opinion)
    print("🔌 Initializing Opinion connector...")
    await op.initialize()
    
    print("\n🔍 Searching Opinion for 'Bitcoin' + 'February'...")
    found_count = 0
    
    try:
        # Fetch first 20 pages (coverage ~400 markets)
        for page in range(1, 21):
            markets = await op.get_markets(active_only=True, limit=20, page=page)
            if not markets: break
            
            for m in markets:
                # Check for relevant keywords
                q = m.question.lower()
                if "bitcoin" in q and "february" in q:
                    print(f"\n🎯 FOUND MATCH:")
                    print(f"   Question: {m.question}")
                    print(f"   ID: {m.market_id}")
                    print(f"   Outcomes: {[o.name for o in m.outcomes]}")
                    print(f"   End: {m.end_time}")
                    found_count += 1
                elif "bitcoin" in q:
                     # Debug print potential close matches
                     # print(f"   ? {m.question} ({m.market_id})")
                     pass
                     
        if found_count == 0:
            print("❌ No matches found for 'Bitcoin' + 'February'")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    
    await op.close()

if __name__ == "__main__":
    asyncio.run(find_opinion_market())
