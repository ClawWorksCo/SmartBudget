"""Data models for SmartBudget."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class LineItem:
    """A single item on a receipt."""
    name: str
    quantity: float
    unit_price: float
    total_price: float
    category: Optional[str] = None
    confidence: float = 1.0
    id: Optional[int] = None
    receipt_id: Optional[int] = None


@dataclass
class Receipt:
    """A parsed grocery receipt."""
    merchant: str
    date: datetime
    total: float
    currency: str = "NOK"
    items: list[LineItem] = field(default_factory=list)
    source_file: str = ""
    raw_text: str = ""
    extraction_confidence: float = 1.0
    id: Optional[int] = None

    @property
    def items_total(self) -> float:
        """Sum of all line item totals."""
        return sum(item.total_price for item in self.items)

    @property
    def total_matches(self) -> bool:
        """Check if item sum roughly matches receipt total (within 2 NOK)."""
        return abs(self.items_total - self.total) < 2.0


@dataclass
class BudgetStatus:
    """Current budget status for a time period."""
    period: str  # "weekly" or "monthly"
    spent: float
    budget: float
    remaining: float
    percent_used: float
    start_date: datetime
    end_date: datetime

    @property
    def over_budget(self) -> bool:
        return self.spent > self.budget


@dataclass
class MealSuggestion:
    """A suggested meal based on purchase history."""
    name: str
    description: str
    estimated_ingredients: list[str]
    reasoning: str
    estimated_cost: Optional[float] = None


@dataclass
class ItemPreference:
    """Learned preference for an item."""
    item_name: str
    category: str
    frequency_score: float  # How often purchased (normalised 0-1)
    recency_score: float  # Exponential decay from last purchase
    combined_score: float  # Weighted combination
    purchase_count: int = 0  # Actual purchase count from line_items
    last_purchased: Optional[datetime] = None  # Date of most recent purchase
