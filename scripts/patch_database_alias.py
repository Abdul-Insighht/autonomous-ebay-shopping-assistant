with open('artemis/memory/database.py', 'r', encoding='utf-8') as f:
    text = f.read()

has_crlf = '\r\n' in text
text_lf = text.replace('\r\n', '\n')

old_store = '''    def store_catalog_cache(self, intent_id: str, query_version: int, items: List[Dict[str, Any]], ttl_seconds: float = 900.0) -> None:'''

new_store = '''    def save_catalog_cache(self, intent_id: str, query_version: int, items: List[Dict[str, Any]], ttl_seconds: float = 900.0) -> None:
        """Alias for store_catalog_cache."""
        return self.store_catalog_cache(intent_id, query_version, items, ttl_seconds)

    def store_catalog_cache(self, intent_id: str, query_version: int, items: List[Dict[str, Any]], ttl_seconds: float = 900.0) -> None:'''

assert old_store in text_lf, 'old_store not found'
text_lf = text_lf.replace(old_store, new_store)

final = text_lf.replace('\n', '\r\n') if has_crlf else text_lf

with open('artemis/memory/database.py', 'w', encoding='utf-8') as f:
    f.write(final)

print("Added save_catalog_cache alias in database.py")

