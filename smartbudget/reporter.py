"""Spending reports — markdown formatted summaries."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from smartbudget.budget import get_budget_status
from smartbudget.config.models import SmartBudgetSettings
from smartbudget.db.queries import get_spending_by_category, list_receipts


def generate_report(
    conn: sqlite3.Connection,
    settings: SmartBudgetSettings,
    days: int = 30,
    now: datetime | None = None,
) -> str:
    """Generate a markdown spending report."""
    now = now or datetime.now()
    since = now - timedelta(days=days)

    weekly, monthly = get_budget_status(conn, settings, now)
    categories = get_spending_by_category(conn, since, now)
    receipts = list_receipts(conn, since=since)

    lines = [
        f"# Spending Report — Last {days} Days",
        f"Generated: {now.strftime('%Y-%m-%d %H:%M')}",
        "",
        "## Budget Status",
        "",
        f"| Period  | Spent      | Budget     | Remaining  | Used  |",
        f"|---------|------------|------------|------------|-------|",
        f"| Weekly  | {weekly.spent:>8,.0f} kr | {weekly.budget:>8,.0f} kr | {weekly.remaining:>8,.0f} kr | {weekly.percent_used*100:>4.0f}% |",
        f"| Monthly | {monthly.spent:>8,.0f} kr | {monthly.budget:>8,.0f} kr | {monthly.remaining:>8,.0f} kr | {monthly.percent_used*100:>4.0f}% |",
        "",
    ]

    if categories:
        lines.extend([
            "## Spending by Category",
            "",
            "| Category       | Amount     | Share |",
            "|----------------|------------|-------|",
        ])
        total = sum(categories.values())
        for cat, amount in categories.items():
            pct = (amount / total * 100) if total > 0 else 0
            lines.append(f"| {cat:<14s} | {amount:>8,.0f} kr | {pct:>4.0f}% |")
        lines.append("")

    if receipts:
        lines.extend([
            "## Recent Receipts",
            "",
            "| Date       | Merchant         | Total      |",
            "|------------|------------------|------------|",
        ])
        for r in receipts[:20]:
            lines.append(
                f"| {r.date.strftime('%Y-%m-%d')} | {r.merchant:<16s} | {r.total:>8,.0f} kr |"
            )
        lines.append("")

    if not receipts:
        lines.append("*No receipts recorded in this period.*\n")

    return "\n".join(lines)
