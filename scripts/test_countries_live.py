import os, sys, asyncio
sys.path.insert(0, os.path.abspath('.'))
from backend.ebay.browse_client import BrowseClient

async def test_country(product, country_code):
    filter_param = f"itemLocationCountry:{country_code}"
    res = await BrowseClient.search(params={'q': product, 'filter': filter_param, 'limit': '5'})
    items = res.get('items', [])
    print(f"\n==========================================")
    print(f"Product: '{product}' | Country: {country_code}")
    print(f"API Verified Results Found: {len(items)} (Total in API: {res.get('total', 0)})")
    for idx, it in enumerate(items[:3], 1):
        title = it.get('title', '')[:50]
        price = it.get('price', {}).get('value')
        seller = it.get('seller', {}).get('username')
        loc = it.get('itemLocation', {}).get('country')
        print(f"  #{idx} {title} | ${price} | Seller: {seller} | Country: {loc}")
    return items

async def main():
    # Test 1: Japan
    await test_country("Seiko watch", "JP")
    # Test 2: Germany
    await test_country("Leica camera", "DE")
    # Test 3: Pakistan
    await test_country("Cricket bat", "PK")
    # Test 4: United Kingdom
    await test_country("Barbour jacket", "GB")

if __name__ == '__main__':
    asyncio.run(main())

