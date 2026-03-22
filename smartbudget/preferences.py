"""Preference engine — frequency, recency, and co-occurrence scoring."""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from datetime import datetime

from smartbudget.db.queries import upsert_preference
from smartbudget.models import ItemPreference


# Weights for combined score
FREQUENCY_WEIGHT = 0.4
RECENCY_WEIGHT = 0.6
RECENCY_HALF_LIFE_DAYS = 14  # Score halves every 14 days


def calculate_frequency_score(purchase_count: int, max_count: int) -> float:
    """Normalised frequency score (0-1)."""
    if max_count == 0:
        return 0.0
    return min(1.0, purchase_count / max_count)


def calculate_recency_score(last_purchased: datetime, now: datetime | None = None) -> float:
    """Exponential decay recency score (0-1)."""
    now = now or datetime.now()
    days_ago = (now - last_purchased).total_seconds() / 86400
    return math.exp(-0.693 * days_ago / RECENCY_HALF_LIFE_DAYS)


def build_co_occurrence_matrix(
    conn: sqlite3.Connection,
) -> dict[str, dict[str, int]]:
    """Build item co-occurrence matrix from receipts.

    Returns {item_a: {item_b: count}} where items appeared on the same receipt.
    """
    # Get all receipts with their items
    rows = conn.execute(
        """SELECT r.id as receipt_id, li.name
           FROM receipts r
           JOIN line_items li ON r.id = li.receipt_id
           ORDER BY r.id"""
    ).fetchall()

    # Group items by receipt
    receipt_items: dict[int, list[str]] = defaultdict(list)
    for row in rows:
        receipt_items[row["receipt_id"]].append(row["name"].lower())

    # Build co-occurrence
    matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for items in receipt_items.values():
        unique = list(set(items))
        for i, a in enumerate(unique):
            for b in unique[i + 1:]:
                matrix[a][b] += 1
                matrix[b][a] += 1

    return dict(matrix)


def update_preferences(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Recalculate all preference scores from purchase history.

    Returns the number of items scored.
    """
    now = now or datetime.now()

    # Get purchase stats per item.
    # Use a correlated subquery for category so we always get the value from
    # the most-recent purchase row rather than SQLite's undefined bare-column
    # behaviour (GROUP BY only guarantees aggregated columns are deterministic).
    rows = conn.execute(
        """SELECT LOWER(li.name) as name,
                  (SELECT li2.category
                   FROM line_items li2
                   JOIN receipts r2 ON li2.receipt_id = r2.id
                   WHERE LOWER(li2.name) = LOWER(li.name)
                   ORDER BY r2.date DESC LIMIT 1) as category,
                  COUNT(*) as purchase_count,
                  MAX(r.date) as last_purchased
           FROM line_items li
           JOIN receipts r ON li.receipt_id = r.id
           GROUP BY LOWER(li.name)"""
    ).fetchall()

    if not rows:
        return 0

    max_count = max(r["purchase_count"] for r in rows)

    for row in rows:
        freq = calculate_frequency_score(row["purchase_count"], max_count)
        last = datetime.fromisoformat(row["last_purchased"])
        recency = calculate_recency_score(last, now)
        combined = FREQUENCY_WEIGHT * freq + RECENCY_WEIGHT * recency

        pref = ItemPreference(
            item_name=row["name"].lower(),
            category=row["category"] or "",
            frequency_score=freq,
            recency_score=recency,
            combined_score=combined,
            purchase_count=row["purchase_count"],
            last_purchased=last,
        )
        upsert_preference(conn, pref)

    return len(rows)
