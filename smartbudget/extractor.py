"""Receipt extraction — parsing and validation.

The actual vision extraction is performed by the AI agent (LLM).
This module handles parsing the agent's JSON output and validating it.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from smartbudget.models import LineItem, Receipt


def parse_extraction_response(raw_text: str, source_file: str = "") -> Optional[Receipt]:
    """Parse JSON from the agent's receipt extraction into a Receipt.

    The agent looks at the receipt image and outputs JSON.
    This function validates and converts that JSON into data models.

    Expected JSON format:
    {
      "merchant": "Store name",
      "date": "YYYY-MM-DD",
      "items": [{"name": "...", "quantity": 1.0, "unit_price": 29.90, "total_price": 29.90}],
      "total": 245.80,
      "currency": "NOK"
    }
    """
    # Strip markdown code fences if present
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:]).strip()
        if text.endswith("```"):
            text = text[:-3].strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None

    if not isinstance(data, dict):
        return None

    try:
        items = []
        for item_data in data.get("items", []):
            items.append(LineItem(
                name=item_data["name"].lower().strip(),
                quantity=float(item_data.get("quantity", 1.0)),
                unit_price=float(item_data["unit_price"]),
                total_price=float(item_data["total_price"]),
            ))

        date_str = data.get("date", datetime.now().strftime("%Y-%m-%d"))
        receipt = Receipt(
            merchant=data.get("merchant", "Unknown"),
            date=datetime.fromisoformat(date_str),
            total=float(data["total"]),
            currency=data.get("currency", "NOK"),
            items=items,
            source_file=source_file,
            raw_text=raw_text,
        )

        # Confidence: lower if totals don't match
        if not receipt.total_matches:
            receipt.extraction_confidence = 0.7

        return receipt
    except (KeyError, ValueError, TypeError):
        return None


def validate_receipt(receipt: Receipt) -> list[str]:
    """Validate a parsed receipt. Returns list of warnings (empty = OK)."""
    warnings = []

    if not receipt.items:
        warnings.append("Receipt has no line items")

    if receipt.total <= 0:
        warnings.append(f"Total is non-positive: {receipt.total}")

    if not receipt.total_matches:
        diff = abs(receipt.items_total - receipt.total)
        warnings.append(f"Items total ({receipt.items_total:.2f}) differs from receipt total ({receipt.total:.2f}) by {diff:.2f} NOK")

    # Strip tzinfo before comparison — datetime.fromisoformat on Python 3.11+
    # can return timezone-aware datetimes; comparing them to naive datetime.now()
    # raises TypeError.
    receipt_date_naive = receipt.date.replace(tzinfo=None) if receipt.date.tzinfo else receipt.date
    if receipt_date_naive > datetime.now():
        warnings.append(f"Receipt date is in the future: {receipt.date}")

    for item in receipt.items:
        if item.total_price < 0:
            warnings.append(f"Negative price for '{item.name}': {item.total_price}")

    return warnings


def format_extraction_prompt(image_path: Path) -> str:
    """Format instructions for the AI agent to extract a receipt.

    The agent will see the image directly (multimodal) and use these
    instructions to produce structured JSON output.
    """
    return f"""Look at this receipt image and extract all data as JSON.

Return ONLY valid JSON with this exact structure:
{{
  "merchant": "Store name (normalised, e.g. 'Rema 1000', 'Kiwi', 'Coop Extra')",
  "date": "YYYY-MM-DD",
  "items": [
    {{
      "name": "item name in Norwegian (lowercase)",
      "quantity": 1.0,
      "unit_price": 29.90,
      "total_price": 29.90
    }}
  ],
  "total": 245.80,
  "currency": "NOK"
}}

Rules:
- All prices in NOK
- Item names in Norwegian, lowercase
- quantity defaults to 1.0 if not shown
- total_price = quantity × unit_price
- Include ALL items on the receipt
- Do NOT include discounts as separate items — apply them to the item price
- Pant (bottle deposits) → separate item with name "pant"

Source file: {image_path.name}"""
