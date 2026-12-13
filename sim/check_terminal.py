"""Check that JavaScript's static DOM references exist in the terminal markup."""

import re
from collections import Counter
from pathlib import Path

html = Path(__file__).with_name("orderbook_ui.html").read_text(encoding="utf-8")
ids = re.findall(r'\bid="([^"]+)"', html)
references = set(re.findall(r"getElementById\('([^']+)'\)", html))
missing = sorted(references - set(ids))
duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
assert not missing, f"Missing IDs: {missing}"
assert not duplicates, f"Duplicate IDs: {duplicates}"
assert html.count("<!DOCTYPE html>") == 1
assert html.count("</html>") == 1
print(f"Terminal markup check passed ({len(ids)} unique IDs, {len(references)} references)")

