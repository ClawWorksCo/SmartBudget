"""CSV import for credit card / bank statement transactions.

Handles Norwegian bank CSV exports (Morrow, DNB, Sbanken, etc.)
with flexible column detection.
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from smartbudget.categoriser import categorise_items
from smartbudget.config.models import SmartBudgetSettings
from smartbudget.db.queries import insert_receipt
from smartbudget.models import LineItem, Receipt


# Common column name patterns (Norwegian + English)
DATE_PATTERNS = [
    r"dato", r"date", r"bokf.rt", r"transaksjonsdato", r"valedato",
    r"transaction.?date", r"posting.?date",
]
DESC_PATTERNS = [
    r"beskrivelse", r"tekst", r"forklaring", r"description", r"text",
    r"merchant", r"butikk", r"melding", r"memo", r"detaljer",
    r"transaksjonstekst",
]
AMOUNT_PATTERNS = [
    r"bel.p", r"amount", r"sum", r"utgift", r"inn.?ut",
    r"debit", r"kredit", r"verdi",
]
CATEGORY_PATTERNS = [
    r"kategori", r"category", r"type",
]


def _match_column(header: str, patterns: list[str]) -> bool:
    """Check if a header matches any of the patterns."""
    h = header.lower().strip()
    return any(re.search(p, h) for p in patterns)


def _detect_columns(headers: list[str]) -> dict[str, Optional[int]]:
    """Auto-detect which column index maps to date/desc/amount/category."""
    result: dict[str, Optional[int]] = {
        "date": None, "description": None, "amount": None, "category": None,
    }
    for i, h in enumerate(headers):
        if result["date"] is None and _match_column(h, DATE_PATTERNS):
            result["date"] = i
        elif result["description"] is None and _match_column(h, DESC_PATTERNS):
            result["description"] = i
        elif result["amount"] is None and _match_column(h, AMOUNT_PATTERNS):
            result["amount"] = i
        elif result["category"] is None and _match_column(h, CATEGORY_PATTERNS):
            result["category"] = i
    return result


def _parse_norwegian_amount(text: str) -> float:
    """Parse a Norwegian-formatted amount (e.g. '1.234,56' or '-234,56' or '234.56')."""
    s = text.strip().replace(" ", "").replace("\xa0", "")
    # Normalise Unicode minus (U+2212) to ASCII minus
    s = s.replace("\u2212", "-")
    # Strip parenthesised foreign currency info like "(kurs: 11,49961)"
    s = re.sub(r"\(.*?\)", "", s).strip()
    # Remove currency symbols and letters
    s = re.sub(r"[A-Za-z]", "", s).strip()
    if not s:
        return 0.0

    # Norwegian format: 1.234,56 (dot as thousands, comma as decimal)
    if "," in s and "." in s:
        if s.rindex(",") > s.rindex("."):
            # 1.234,56 → Norwegian
            s = s.replace(".", "").replace(",", ".")
        else:
            # 1,234.56 → English
            s = s.replace(",", "")
    elif "," in s:
        # Could be "234,56" (Norwegian decimal) or "1,234" (English thousands)
        parts = s.split(",")
        if len(parts) == 2 and 1 <= len(parts[1]) <= 3:
            # Likely Norwegian decimal: 234,56
            s = s.replace(",", ".")
        else:
            # Likely English thousands: 1,234
            s = s.replace(",", "")

    try:
        return float(s)
    except ValueError:
        return 0.0


def _parse_date(text: str) -> Optional[datetime]:
    """Try multiple date formats common in Norwegian bank exports."""
    s = text.strip()
    formats = [
        "%d.%m.%Y %H:%M:%S",  # 02.03.2026 09:04:49 (Morrow)
        "%d.%m.%Y %H:%M",     # 02.03.2026 09:04
        "%d.%m.%Y",           # 01.03.2026
        "%d.%m.%y",            # 01.03.26
        "%Y-%m-%d %H:%M:%S",  # 2026-03-01 09:04:49
        "%Y-%m-%d",            # 2026-03-01
        "%d/%m/%Y",            # 01/03/2026
        "%d-%m-%Y",            # 01-03-2026
        "%d %b %Y",            # 01 Mar 2026
        "%Y%m%d",              # 20260301
    ]
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _detect_delimiter(text: str) -> str:
    """Detect CSV delimiter (semicolon common in Norwegian exports)."""
    first_line = text.split("\n")[0]
    semicolons = first_line.count(";")
    commas = first_line.count(",")
    tabs = first_line.count("\t")

    if semicolons > commas and semicolons > tabs:
        return ";"
    if tabs > commas and tabs > semicolons:
        return "\t"
    return ","


def parse_csv(
    content: str,
    source_name: str = "csv_import",
) -> tuple[list[Receipt], list[str]]:
    """Parse a CSV string into receipts grouped by date.

    Returns (receipts, warnings).
    Each row becomes a LineItem; rows are grouped into Receipts by date.
    """
    warnings: list[str] = []

    delimiter = _detect_delimiter(content)
    reader = csv.reader(io.StringIO(content), delimiter=delimiter)

    rows = list(reader)
    if len(rows) < 2:
        return [], ["CSV has fewer than 2 rows (need header + data)"]

    headers = rows[0]
    cols = _detect_columns(headers)

    if cols["date"] is None:
        warnings.append(f"Could not detect date column. Headers: {headers}")
        # Try first column as date
        cols["date"] = 0
    if cols["description"] is None:
        warnings.append(f"Could not detect description column. Headers: {headers}")
        # Try second column
        cols["description"] = 1 if len(headers) > 1 else 0
    if cols["amount"] is None:
        warnings.append(f"Could not detect amount column. Headers: {headers}")
        # Try last column
        cols["amount"] = len(headers) - 1

    # Parse rows into transactions
    transactions: list[dict] = []
    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(not cell.strip() for cell in row):
            continue  # Skip empty rows

        try:
            date_val = _parse_date(row[cols["date"]]) if cols["date"] < len(row) else None
            desc = row[cols["description"]].strip() if cols["description"] < len(row) else ""
            amount_str = row[cols["amount"]] if cols["amount"] < len(row) else "0"
            amount = _parse_norwegian_amount(amount_str)
            category = None
            if cols["category"] is not None and cols["category"] < len(row):
                category = row[cols["category"]].strip().lower() or None

            if date_val is None:
                warnings.append(f"Row {row_num}: could not parse date '{row[cols['date']]}'")
                continue
            if amount == 0:
                continue  # Skip zero-amount rows
            if not desc:
                desc = "Unknown transaction"

            # CC transactions are usually negative (expenses) — make positive
            if amount < 0:
                amount = abs(amount)

            transactions.append({
                "date": date_val,
                "description": desc,
                "amount": amount,
                "category": category,
            })
        except (IndexError, ValueError) as e:
            warnings.append(f"Row {row_num}: parse error — {e}")

    if not transactions:
        return [], warnings + ["No valid transactions found in CSV"]

    # Group by date → one Receipt per day
    by_date: dict[str, list[dict]] = {}
    for tx in transactions:
        key = tx["date"].strftime("%Y-%m-%d")
        by_date.setdefault(key, []).append(tx)

    receipts: list[Receipt] = []
    for date_str, txs in sorted(by_date.items()):
        items = []
        for tx in txs:
            items.append(LineItem(
                name=tx["description"].lower(),
                quantity=1.0,
                unit_price=tx["amount"],
                total_price=tx["amount"],
                category=tx["category"],
            ))

        day_total = sum(item.total_price for item in items)
        receipt = Receipt(
            merchant="CSV Import",
            date=txs[0]["date"],
            total=day_total,
            items=items,
            source_file=source_name,
        )
        receipts.append(receipt)

    return receipts, warnings


def import_csv(
    content: str,
    settings: SmartBudgetSettings,
    conn: sqlite3.Connection,
    source_name: str = "csv_import",
) -> tuple[list[int], list[str], list[str]]:
    """Full CSV import pipeline: parse → categorise → store.

    Returns (receipt_ids, unknowns, warnings).
    """
    receipts, warnings = parse_csv(content, source_name)

    all_ids: list[int] = []
    all_unknowns: list[str] = []

    for receipt in receipts:
        unknowns = categorise_items(receipt, settings, conn)
        all_unknowns.extend(unknowns)
        rid = insert_receipt(conn, receipt)
        all_ids.append(rid)

    return all_ids, list(set(all_unknowns)), warnings
