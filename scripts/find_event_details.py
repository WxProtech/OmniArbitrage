import asyncio
import aiohttp
import json

async def find_polymarket_event():
    slug = "what-price-will-bitcoin-hit-in-february-2026"
    url = f"https://gamma-api.polymarket.com/events?slug={slug}"
    
    print(f"🔍 Fetching Polymarket Event: {slug}")
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                print(f"❌ Error: {resp.status} {await resp.text()}")
                return
            
            data = await resp.json()
            if not data:
                print("❌ No event found.")
                return
            
            event = data[0]
            print(f"✅ Event Found: {event.get('title')}")
            print(f"   ID: {event.get('id')}")
            
            # Markets are usually in 'markets' field of event
            markets = event.get('markets', [])
            print(f"   Contains {len(markets)} markets:")
            for m in markets:
                print(f"   - {m.get('question')}")
                print(f"     ID: {m.get('conditionId')}")
                print(f"     Slug: {m.get('slug')}")
                print(f"     Outcomes: {m.get('outcomes')}")


async def find_opinion_market():
    # Opinion doesn't have public docs for "topicId" -> markets mapping easily accessible via simple ID fetch if it's not a market ID.
    # But let's try searching "February" matches.
    pass

if __name__ == "__main__":
    asyncio.run(find_polymarket_event())
