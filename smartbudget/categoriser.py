"""3-tier item categorisation: DB cache → JSON lookup → regex rules.

LLM categorisation (tier 3) is handled by the AI agent directly.
Unknown items are tagged "unknown" and the agent batch-categorises them.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Optional

from smartbudget.config.loader import load_categories
from smartbudget.config.models import SmartBudgetSettings
from smartbudget.db.queries import get_category, upsert_category
from smartbudget.models import Receipt


# ── Tier 2: Regex Rules ──────────────────────────────────

RULES: list[tuple[str, str]] = [
    # Dairy patterns
    (r"\b(melk|yoghurt|skyr|ost|smør|fløte|rømme|egg)\b", "dairy"),
    # Meat patterns
    (r"\b(kylling\w*|svin\w*|storfe|lam\w*|kjøtt\w*|bacon|pølse\w*|skinke|biff|koteletter?)\b", "meat"),
    # Fish patterns
    (r"\b(laks|torsk|sei|reker|fisk|ørret|tunfisk|makrell)\b", "fish"),
    # Fruit patterns
    (r"\b(eple|banan|appelsin|druer?|bær|jordbær|blåbær|mango|ananas|pære)\b", "fruit"),
    # Vegetable patterns
    (r"\b(potet|gulrot|løk|tomat|agurk|paprika|brokkoli|blomkål|salat|spinat|sopp)\b", "vegetables"),
    # Bakery patterns
    (r"\b(brød|grovbrød|loff|rundstykke|boller?|croissant|kake)\b", "bakery"),
    # Grain patterns
    (r"\b(ris|pasta|spaghetti|nudler?|mel|havregryn|müsli|tortilla|taco)\b", "grains"),
    # Beverage patterns
    (r"\b(juice|brus|cola|vann|kaffe|te|øl|vin|solo|fanta|farris)\b", "beverages"),
    # Frozen patterns
    (r"\b(frossen|frosne|is\b|iskrem|pinneis|frossenpizza)\b", "frozen"),
    # Snack patterns
    (r"\b(chips|popcorn|sjokolade|godteri|kjeks|nøtter)\b", "snacks"),
    # Household patterns
    (r"\b(tørkepapir|toalettpapir|oppvask|vaske|rengjøring|søppelpose|folie)\b", "household"),
    # Personal care
    (r"\b(sjampo|tannkrem|deodorant|såpe|plaster)\b", "personal_care"),
    # Pant
    (r"\bpant\b", "pant"),
]


def _match_rules(item_name: str) -> Optional[str]:
    """Tier 2: Match item name against regex rules."""
    name_lower = item_name.lower()
    for pattern, category in RULES:
        if re.search(pattern, name_lower):
            return category
    return None


def categorise_item(
    item_name: str,
    settings: SmartBudgetSettings,
    conn: sqlite3.Connection,
    lookup: Optional[dict[str, str]] = None,
) -> str:
    """Categorise a single item using local-only strategy.

    1. DB cache (catches prior agent-categorised items)
    2. JSON lookup (fast, ~200 items)
    3. Regex rules (pattern matching)
    4. Returns "unknown" — agent will batch-categorise unknowns later
    """
    name_lower = item_name.lower().strip()

    # Check DB cache first (catches prior LLM results from agent)
    cached = get_category(conn, name_lower)
    if cached:
        return cached

    # Tier 1: Flat JSON lookup
    if lookup:
        cat = lookup.get(name_lower)
        if cat:
            upsert_category(conn, name_lower, cat, source="lookup")
            return cat

    # Tier 2: Regex rules
    cat = _match_rules(name_lower)
    if cat:
        upsert_category(conn, name_lower, cat, source="rules")
        return cat

    # Unknown — agent will handle in batch
    return "unknown"


def categorise_items(
    receipt: Receipt,
    settings: SmartBudgetSettings,
    conn: sqlite3.Connection,
) -> list[str]:
    """Categorise all items on a receipt (mutates in place).

    Returns list of item names that couldn't be categorised locally
    (need agent LLM categorisation).
    """
    lookup = load_categories(settings)
    unknowns = []
    for item in receipt.items:
        item.category = categorise_item(item.name, settings, conn, lookup)
        if item.category == "unknown":
            unknowns.append(item.name)
    return unknowns


def apply_agent_categories(
    conn: sqlite3.Connection,
    categories: dict[str, str],
) -> int:
    """Apply categories provided by the AI agent.

    The agent categorises unknown items and passes back a dict
    of {item_name: category}. This persists them to the DB.

    Returns the number of items categorised.
    """
    count = 0
    for item_name, category in categories.items():
        upsert_category(conn, item_name.lower().strip(), category, source="agent")
        count += 1
    return count


def get_unknown_items(conn: sqlite3.Connection) -> list[str]:
    """Get all items in line_items that have category='unknown'."""
    rows = conn.execute(
        "SELECT DISTINCT name FROM line_items WHERE category = 'unknown' ORDER BY name"
    ).fetchall()
    return [r["name"] for r in rows]
