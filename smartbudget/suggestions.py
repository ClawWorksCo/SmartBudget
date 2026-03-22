"""Meal suggestion support — data prep and response parsing.

The actual meal generation is done by the AI agent (LLM).
This module prepares the data context and parses the agent's response.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Optional

from smartbudget.config.models import SmartBudgetSettings
from smartbudget.db.queries import get_recent_items, get_top_preferences, log_suggestion
from smartbudget.models import MealSuggestion
from smartbudget.preferences import update_preferences


def build_suggestion_context(
    settings: SmartBudgetSettings,
    conn: sqlite3.Connection,
    days: int = 3,
) -> dict:
    """Build the data context for meal suggestions.

    Returns a dict with recent_items and preferences that the
    AI agent uses to generate meal ideas.
    """
    update_preferences(conn)

    recent = get_recent_items(conn, days=days)
    preferences = get_top_preferences(conn, limit=15)

    recent_text = "\n".join(
        f"- {item['name']} ({item['category'] or '?'}) — {item['total_price']:.0f} NOK"
        for item in recent
    ) or "No recent purchases"

    pref_text = "\n".join(
        f"- {p.item_name} ({p.category}) — score: {p.combined_score:.2f}"
        for p in preferences
    ) or "No preference data yet"

    return {
        "recent_items": recent,
        "preferences": preferences,
        "recent_text": recent_text,
        "preferences_text": pref_text,
        "has_data": bool(recent or preferences),
    }


def format_suggestion_prompt(context: dict) -> str:
    """Format the meal suggestion prompt for the AI agent."""
    return f"""Based on these recent grocery purchases, suggest 3 practical weeknight dinner ideas.

Recently purchased items:
{context['recent_text']}

Top preferred items (frequently bought):
{context['preferences_text']}

Rules:
- Suggest 3 different dinner ideas
- Use ingredients that were recently purchased or are commonly on hand
- Meals should be practical weeknight dinners (30-60 min prep)
- Consider Norwegian food culture but include international dishes too
- Estimate which purchased items each meal would use

Return JSON array:
[
  {{
    "name": "Meal name",
    "description": "Brief description (1-2 sentences)",
    "estimated_ingredients": ["ingredient1", "ingredient2"],
    "reasoning": "Why this meal fits the current groceries"
  }}
]"""


def parse_suggestions(raw_text: str) -> list[MealSuggestion]:
    """Parse the agent's meal suggestion response into MealSuggestion objects."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:]).strip()
        if text.endswith("```"):
            text = text[:-3].strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []

    if not isinstance(data, list):
        return []

    meals = []
    for item in data[:3]:
        try:
            meals.append(MealSuggestion(
                name=item["name"],
                description=item.get("description", ""),
                estimated_ingredients=item.get("estimated_ingredients", []),
                reasoning=item.get("reasoning", ""),
            ))
        except (KeyError, TypeError):
            continue

    return meals


def log_meals(
    conn: sqlite3.Connection,
    meals: list[MealSuggestion],
    recent_items: list[dict],
) -> Optional[int]:
    """Log a suggestion set to the database."""
    if not meals:
        return None
    based_on = [item["name"] for item in recent_items]
    return log_suggestion(conn, meals, based_on)
