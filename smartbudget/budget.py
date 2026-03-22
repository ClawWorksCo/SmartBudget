"""Budget tracking — weekly and monthly spend calculations."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from smartbudget.config.models import SmartBudgetSettings
from smartbudget.db.queries import get_active_budget, get_spending, log_alert
from smartbudget.models import BudgetStatus


def _week_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Get Monday-Sunday bounds for the current week."""
    now = now or datetime.now()
    start = now - timedelta(days=now.weekday())
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=6, hours=23, minutes=59, seconds=59)
    return start, end


def _month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Get first-last day bounds for the current month."""
    now = now or datetime.now()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # Last day of month
    if now.month == 12:
        end = now.replace(year=now.year + 1, month=1, day=1) - timedelta(seconds=1)
    else:
        end = now.replace(month=now.month + 1, day=1) - timedelta(seconds=1)
    return start, end


def get_budget_status(
    conn: sqlite3.Connection,
    settings: SmartBudgetSettings,
    now: datetime | None = None,
) -> tuple[BudgetStatus, BudgetStatus]:
    """Calculate current weekly and monthly budget status.

    Returns (weekly_status, monthly_status).
    """
    now = now or datetime.now()

    # Weekly
    w_start, w_end = _week_bounds(now)
    w_budget = get_active_budget(conn, "weekly") or settings.budget.weekly_nok
    w_spent = get_spending(conn, w_start, w_end)
    weekly = BudgetStatus(
        period="weekly",
        spent=w_spent,
        budget=w_budget,
        remaining=max(0, w_budget - w_spent),
        percent_used=w_spent / w_budget if w_budget > 0 else 0,
        start_date=w_start,
        end_date=w_end,
    )

    # Monthly
    m_start, m_end = _month_bounds(now)
    m_budget = get_active_budget(conn, "monthly") or settings.budget.monthly_nok
    m_spent = get_spending(conn, m_start, m_end)
    monthly = BudgetStatus(
        period="monthly",
        spent=m_spent,
        budget=m_budget,
        remaining=max(0, m_budget - m_spent),
        percent_used=m_spent / m_budget if m_budget > 0 else 0,
        start_date=m_start,
        end_date=m_end,
    )

    return weekly, monthly


def check_thresholds(
    conn: sqlite3.Connection,
    settings: SmartBudgetSettings,
    now: datetime | None = None,
) -> list[str]:
    """Check if any budget thresholds have been crossed. Returns alert messages."""
    weekly, monthly = get_budget_status(conn, settings, now)
    alerts = []

    today = (now or datetime.now()).strftime("%Y-%m-%d")
    for status in [weekly, monthly]:
        for threshold in sorted(settings.budget.alert_thresholds, reverse=True):
            if status.percent_used >= threshold:
                pct = int(threshold * 100)
                alert_type = f"{status.period}_{pct}pct"
                msg = (
                    f"{status.period.capitalize()} budget {pct}% alert: "
                    f"{status.spent:,.0f} / {status.budget:,.0f} NOK"
                )
                alerts.append(msg)
                # Only write to the log once per day per threshold to avoid
                # spamming alerts_log every time `smartbudget alerts` runs.
                already_logged = conn.execute(
                    "SELECT 1 FROM alerts_log WHERE alert_type = ? AND date(created_at, 'localtime') = ? LIMIT 1",
                    (alert_type, today),
                ).fetchone()
                if not already_logged:
                    log_alert(
                        conn,
                        alert_type=alert_type,
                        message=msg,
                        threshold=threshold,
                        current_value=status.percent_used,
                    )
                break  # Only log highest threshold crossed

    return alerts
