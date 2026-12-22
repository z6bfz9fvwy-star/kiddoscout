from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Dict, List


def parse_rss_items(data: bytes) -> List[Dict[str, object]]:
    """Return RSS <item>s as dicts of child-tag → text (categories collected as a list)."""
    root = ET.fromstring(data)
    items = []
    for it in root.iter("item"):
        d: Dict[str, object] = {"categories": []}
        for child in it:
            tag = child.tag.split("}", 1)[-1]
            text = (child.text or "").strip()
            if tag == "category":
                d["categories"].append(text)  # type: ignore[union-attr]
            else:
                d[tag] = text
        items.append(d)
    return items
