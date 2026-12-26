import os, sys
sys.path.insert(0, os.path.abspath("."))
from dotenv import load_dotenv
load_dotenv()

import asyncio
from backend.ebay.browse_client import BrowseClient

async def main():
    res = await BrowseClient.search(params={"q": "Hp Laptop", "filter": "itemLocationCountry:PK", "limit": "10"})
    items = res.get('items', [])
    print(f'Total items: {len(items)}')
    sellers = []
    for it in items:
        seller = it.get('seller', {}).get('username')
        title = it.get('title', '')[:50]
        price = it.get('price', {}).get('value')
        loc = it.get('itemLocation', {})
        print(f'Title: {title} | Price: {price} | Seller: {seller} | Loc: {loc}')
        if seller:
            sellers.append(seller)
    print('Unique sellers:', list(dict.fromkeys(sellers)))

    res_mouse = await BrowseClient.search(params={"q": "wireless mouse", "filter": "itemLocationCountry:PK", "limit": "10"})
    mouse_items = res_mouse.get('items', [])
    print(f'\nTotal mouse items: {len(mouse_items)}')
    mouse_sellers = []
    for it in mouse_items[:5]:
        seller = it.get('seller', {}).get('username')
        title = it.get('title', '')[:50]
        price = it.get('price', {}).get('value')
        loc = it.get('itemLocation', {})
        print(f'Title: {title} | Price: {price} | Seller: {seller} | Loc: {loc}')
        if seller:
            mouse_sellers.append(seller)
    print('Unique mouse sellers:', list(dict.fromkeys(mouse_sellers)))

if __name__ == '__main__':
    asyncio.run(main())
