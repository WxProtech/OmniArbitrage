import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.opinion import OpinionConnector

async def find_opinion_topic():
    config = load_config()
    op = OpinionConnector(config.platforms.opinion)
    print("🔌 Initializing Opinion connector...")
    await op.initialize()
    
    print("\n🔍 Fetching ALL Opinion markets with topicId=332...")
    try:
        all_markets = []
        for page in range(1, 10):
            # Pass topicId as kwarg, and type="multi"
            markets = await op.get_markets(active_only=True, limit=20, page=page, topicId="332", type="multi")
            if not markets: break
            all_markets.extend(markets)
            print(f"   Page {page} (Multi): Fetched {len(markets)} markets...")
        
            print(f"✅ Found {len(all_markets)} markets for topicId 332.")
            
            with open("opinion_markets.txt", "w") as f:
                for m in all_markets:
                    f.write(f"{m.question} | ID: {m.market_id} | Outcomes: {[o.name for o in m.outcomes]}\n")
            
            print("📝 Dumped all markets to opinion_markets.txt")
        else:
            print("❌ No markets found for topicId 332")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    
    await op.close()

if __name__ == "__main__":
    asyncio.run(find_opinion_topic())
