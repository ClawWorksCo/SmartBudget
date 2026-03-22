"""Database query functions for SmartBudget."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Optional

from smartbudget.models import (
    ItemPreference,
    LineItem,
    MealSuggestion,
    Receipt,
)


# ── Receipts ──────────────────────────────────────────────

def insert_receipt(conn: sqlite3.Connection, receipt: Receipt) -> int:
    """Insert a receipt and its line items. Returns receipt ID."""
    cursor = conn.execute(
        """INSERT INTO receipts (merchant, date, total, currency, source_file, raw_text, extraction_confidence)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            receipt.merchant,
            receipt.date.isoformat(),
            receipt.total,
            receipt.currency,
            receipt.source_file,
            receipt.raw_text,
            receipt.extraction_confidence,
        ),
    )
    receipt_id = cursor.lastrowid
    for item in receipt.items:
        conn.execute(
            """INSERT INTO line_items (receipt_id, name, quantity, unit_price, total_price, category, confidence)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (receipt_id, item.name, item.quantity, item.unit_price,
             item.total_price, item.category, item.confidence),
        )
    conn.commit()
    return receipt_id


def get_receipt(conn: sqlite3.Connection, receipt_id: int) -> Optional[Receipt]:
    """Fetch a receipt by ID with its line items."""
    row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    if not row:
        return None

    items_rows = conn.execute(
        "SELECT * FROM line_items WHERE receipt_id = ? ORDER BY id", (receipt_id,)
    ).fetchall()

    items = [
        LineItem(
            id=r["id"], receipt_id=r["receipt_id"], name=r["name"],
            quantity=r["quantity"], unit_price=r["unit_price"],
            total_price=r["total_price"], category=r["category"],
            confidence=r["confidence"],
        )
        for r in items_rows
    ]

    return Receipt(
        id=row["id"], merchant=row["merchant"],
        date=datetime.fromisoformat(row["date"]),
        total=row["total"], currency=row["currency"],
        source_file=row["source_file"] or "",
        raw_text=row["raw_text"] or "",
        extraction_confidence=row["extraction_confidence"],
        items=items,
    )


def list_receipts(
    conn: sqlite3.Connection,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = 50,
) -> list[Receipt]:
    """List receipts with optional date filtering (without line items for speed)."""
    query = "SELECT * FROM receipts WHERE 1=1"
    params: list = []
    if since:
        query += " AND date >= ?"
        params.append(since.isoformat())
    if until:
        query += " AND date <= ?"
        params.append(until.isoformat())
    query += " ORDER BY date DESC LIMIT ?"
    params.append(limit)

    rows = conn.execute(query, params).fetchall()
    return [
        Receipt(
            id=r["id"], merchant=r["merchant"],
            date=datetime.fromisoformat(r["date"]),
            total=r["total"], currency=r["currency"],
            source_file=r["source_file"] or "",
        )
        for r in rows
    ]


# ── Spending ──────────────────────────────────────────────

def get_spending(
    conn: sqlite3.Connection,
    since: datetime,
    until: datetime,
) -> float:
    """Get total spending in a date range."""
    row = conn.execute(
        "SELECT COALESCE(SUM(total), 0) as total FROM receipts WHERE date >= ? AND date <= ?",
        (since.isoformat(), until.isoformat()),
    ).fetchone()
    return row["total"]


def get_spending_by_category(
    conn: sqlite3.Connection,
    since: datetime,
    until: datetime,
) -> dict[str, float]:
    """Get spending broken down by category in a date range."""
    rows = conn.execute(
        """SELECT COALESCE(li.category, 'uncategorised') as cat,
                  SUM(li.total_price) as total
           FROM line_items li
           JOIN receipts r ON li.receipt_id = r.id
           WHERE r.date >= ? AND r.date <= ?
           GROUP BY cat ORDER BY total DESC""",
        (since.isoformat(), until.isoformat()),
    ).fetchall()
    return {r["cat"]: r["total"] for r in rows}


# ── Budgets ───────────────────────────────────────────────

def set_budget(conn: sqlite3.Connection, period: str, amount: float) -> None:
    """Set (insert) a new budget for a period."""
    conn.execute(
        "INSERT INTO budgets (period, amount) VALUES (?, ?)", (period, amount)
    )
    conn.commit()


def get_active_budget(conn: sqlite3.Connection, period: str) -> Optional[float]:
    """Get the most recent budget amount for a period."""
    row = conn.execute(
        "SELECT amount FROM budgets WHERE period = ? ORDER BY effective_from DESC, id DESC LIMIT 1",
        (period,),
    ).fetchone()
    return row["amount"] if row else None


# ── Item Categories ───────────────────────────────────────

def upsert_category(
    conn: sqlite3.Connection, item_name: str, category: str, source: str = "lookup"
) -> None:
    """Insert or update an item→category mapping."""
    conn.execute(
        """INSERT INTO item_categories (item_name, category, source)
           VALUES (?, ?, ?)
           ON CONFLICT(item_name) DO UPDATE SET category=excluded.category, source=excluded.source""",
        (item_name.lower(), category, source),
    )
    conn.commit()


def get_category(conn: sqlite3.Connection, item_name: str) -> Optional[str]:
    """Look up the category for an item."""
    row = conn.execute(
        "SELECT category FROM item_categories WHERE item_name = ?",
        (item_name.lower(),),
    ).fetchone()
    return row["category"] if row else None


# ── Preferences ───────────────────────────────────────────

def upsert_preference(conn: sqlite3.Connection, pref: ItemPreference) -> None:
    """Insert or update a preference record."""
    last_purchased_iso = (
        pref.last_purchased.isoformat() if pref.last_purchased else None
    )
    conn.execute(
        """INSERT INTO preferences (item_name, category, purchase_count, last_purchased,
                                    frequency_score, recency_score, combined_score, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
           ON CONFLICT(item_name) DO UPDATE SET
               category=excluded.category,
               purchase_count=excluded.purchase_count,
               last_purchased=excluded.last_purchased,
               frequency_score=excluded.frequency_score,
               recency_score=excluded.recency_score,
               combined_score=excluded.combined_score,
               updated_at=datetime('now')""",
        (pref.item_name, pref.category, pref.purchase_count, last_purchased_iso,
         pref.frequency_score, pref.recency_score, pref.combined_score),
    )
    conn.commit()


def get_top_preferences(
    conn: sqlite3.Connection, limit: int = 20
) -> list[ItemPreference]:
    """Get top items by combined preference score."""
    rows = conn.execute(
        "SELECT * FROM preferences ORDER BY combined_score DESC LIMIT ?", (limit,)
    ).fetchall()
    return [
        ItemPreference(
            item_name=r["item_name"], category=r["category"] or "",
            frequency_score=r["frequency_score"], recency_score=r["recency_score"],
            combined_score=r["combined_score"],
            purchase_count=r["purchase_count"],
            last_purchased=(
                datetime.fromisoformat(r["last_purchased"])
                if r["last_purchased"] else None
            ),
        )
        for r in rows
    ]


# ── Recent Items (for meal suggestions) ──────────────────

def get_recent_items(
    conn: sqlite3.Connection, days: int = 3
) -> list[dict]:
    """Get items purchased in the last N days."""
    rows = conn.execute(
        """SELECT li.name, li.category, li.total_price, r.date, r.merchant
           FROM line_items li
           JOIN receipts r ON li.receipt_id = r.id
           WHERE r.date >= date('now', ? || ' days')
           ORDER BY r.date DESC""",
        (f"-{days}",),
    ).fetchall()
    return [dict(r) for r in rows]


# ── Suggestions Log ──────────────────────────────────────

def log_suggestion(
    conn: sqlite3.Connection,
    meals: list[MealSuggestion],
    based_on_items: list[str],
) -> int:
    """Log a meal suggestion set."""
    meals_json = json.dumps([
        {"name": m.name, "description": m.description,
         "ingredients": m.estimated_ingredients, "reasoning": m.reasoning}
        for m in meals
    ])
    cursor = conn.execute(
        "INSERT INTO suggestions_log (meals_json, based_on_items) VALUES (?, ?)",
        (meals_json, json.dumps(based_on_items)),
    )
    conn.commit()
    return cursor.lastrowid


# ── Alerts Log ────────────────────────────────────────────

def log_alert(
    conn: sqlite3.Connection,
    alert_type: str,
    message: str,
    threshold: float,
    current_value: float,
) -> int:
    """Log a budget alert."""
    cursor = conn.execute(
        "INSERT INTO alerts_log (alert_type, message, threshold, current_value) VALUES (?, ?, ?, ?)",
        (alert_type, message, threshold, current_value),
    )
    conn.commit()
    return cursor.lastrowid
