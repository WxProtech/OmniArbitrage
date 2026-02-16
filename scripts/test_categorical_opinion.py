import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from omni_arb.utils.config import load_config
from omni_arb.connectors.opinion import OpinionConnector

async def main():
    config = load_config()
    op = OpinionConnector(config.platforms.opinion)
    print("🔌 Initializing Opinion connector...")
    await op.initialize()
    
    mid = "332"
    print(f"🔍 Fetching Categorical Market {mid}...")
    print(f"🔍 Fetching RAW Categorical Market {mid}...")
    try:
        raw_data = await op._api_request("GET", f"/market/categorical/{mid}")
        import json
        print(json.dumps(raw_data, indent=2))
        
        market = await op.get_categorical_market(mid)
        # ...
    except Exception as e:
        print(f"❌ Error: {e}")
        
    if market:
        print(f"✅ Found: {market.question} (ID: {market.market_id})")
        print(f"   Outcomes ({len(market.outcomes)}):")
        for o in market.outcomes:
            print(f"     - {o.name} (ID: {o.id})")
    else:
        print("❌ Not found or error.")
    
    await op.close()

if __name__ == "__main__":
    asyncio.run(main())
