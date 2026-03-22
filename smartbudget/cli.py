"""SmartBudget CLI — Typer-based command interface.

This CLI is the data toolkit for the SmartBudget AI agent.
LLM operations (receipt extraction, categorisation fallback, meal suggestions)
are handled by the agent itself — these commands handle data ops only.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from smartbudget import __version__
from smartbudget.config.loader import load_settings
from smartbudget.db.connection import get_connection, init_db

app = typer.Typer(name="smartbudget", help="Grocery receipt scanning & budget tracking")
console = Console()


def _setup():
    """Load settings, connect DB, return (settings, conn)."""
    settings = load_settings()
    conn = get_connection(settings.db_path)
    init_db(conn)
    return settings, conn


@app.command()
def status():
    """Show current spending vs budget."""
    from smartbudget.budget import get_budget_status

    settings, conn = _setup()
    weekly, monthly = get_budget_status(conn, settings)

    console.print(f"\n[bold]SmartBudget Status[/bold]  ({datetime.now().strftime('%Y-%m-%d')})\n")

    for bs in [weekly, monthly]:
        pct = bs.percent_used * 100
        color = "green" if pct < 50 else "yellow" if pct < 80 else "red"
        bar_filled = int(pct / 5)
        bar = f"[{color}]{'█' * min(bar_filled, 20)}{'░' * max(0, 20 - bar_filled)}[/{color}]"

        console.print(f"  {bs.period.capitalize():8s}  {bar}  {pct:5.1f}%")
        console.print(f"           {bs.spent:,.0f} / {bs.budget:,.0f} NOK  (remaining: {bs.remaining:,.0f})")
        console.print()


@app.command()
def ingest(receipt_json: str = typer.Argument(..., help="JSON string or path to JSON file")):
    """Ingest a receipt from agent-extracted JSON.

    The AI agent extracts receipt data from images using vision,
    then passes the JSON here for storage and categorisation.
    """
    from smartbudget.categoriser import categorise_items
    from smartbudget.db.queries import insert_receipt
    from smartbudget.extractor import parse_extraction_response, validate_receipt

    settings, conn = _setup()

    # Accept JSON string or file path
    json_path = Path(receipt_json)
    if json_path.exists():
        raw = json_path.read_text()
    else:
        raw = receipt_json

    receipt = parse_extraction_response(raw)
    if receipt is None:
        console.print("[red]Failed to parse receipt JSON.[/red]")
        raise typer.Exit(1)

    warnings = validate_receipt(receipt)
    for w in warnings:
        console.print(f"[yellow]Warning: {w}[/yellow]")

    unknowns = categorise_items(receipt, settings, conn)
    receipt_id = insert_receipt(conn, receipt)

    console.print(f"\n[green]Receipt #{receipt_id} saved[/green]")
    console.print(f"  Merchant: {receipt.merchant}")
    console.print(f"  Date:     {receipt.date.strftime('%Y-%m-%d')}")
    console.print(f"  Items:    {len(receipt.items)}")
    console.print(f"  Total:    {receipt.total:,.2f} NOK")

    if receipt.items:
        table = Table(title="Items")
        table.add_column("Item", style="cyan")
        table.add_column("Qty", justify="right")
        table.add_column("Price", justify="right")
        table.add_column("Category", style="dim")
        for item in receipt.items:
            table.add_row(
                item.name, f"{item.quantity:.0f}",
                f"{item.total_price:.2f}", item.category or "—",
            )
        console.print(table)

    if unknowns:
        console.print(f"\n[yellow]{len(unknowns)} items need agent categorisation:[/yellow]")
        for name in unknowns:
            console.print(f"  - {name}")

    # Output structured result for agent parsing
    result = {
        "receipt_id": receipt_id,
        "items": len(receipt.items),
        "total": receipt.total,
        "unknowns": unknowns,
        "warnings": warnings,
    }
    console.print(f"\n__RESULT__:{json.dumps(result)}")


@app.command(name="import-csv")
def import_csv_cmd(
    csv_source: str = typer.Argument(..., help="Path to CSV file or raw CSV content"),
):
    """Import transactions from a credit card / bank CSV export.

    Handles Norwegian bank formats (Morrow, DNB, Sbanken, etc.)
    with auto-detection of columns and delimiters.
    """
    from smartbudget.csv_import import import_csv

    settings, conn = _setup()

    csv_path = Path(csv_source)
    if csv_path.exists():
        try:
            content = csv_path.read_text(encoding="utf-8-sig")  # Handle BOM
        except UnicodeDecodeError:
            content = csv_path.read_text(encoding="latin-1")
        source_name = csv_path.name
    else:
        content = csv_source
        source_name = "csv_paste"

    receipt_ids, unknowns, warnings = import_csv(content, settings, conn, source_name)

    for w in warnings:
        console.print(f"[yellow]Warning: {w}[/yellow]")

    if not receipt_ids:
        console.print("[red]No transactions imported.[/red]")
        raise typer.Exit(1)

    # Count total items
    from smartbudget.db.queries import get_receipt
    total_items = 0
    total_amount = 0.0
    for rid in receipt_ids:
        r = get_receipt(conn, rid)
        if r:
            total_items += len(r.items)
            total_amount += r.total

    console.print(f"\n[green]Imported {total_items} transactions across {len(receipt_ids)} days[/green]")
    console.print(f"  Total: {total_amount:,.2f} NOK")

    if unknowns:
        console.print(f"\n[yellow]{len(unknowns)} items need agent categorisation:[/yellow]")
        for name in unknowns[:20]:
            console.print(f"  - {name}")
        if len(unknowns) > 20:
            console.print(f"  ... and {len(unknowns) - 20} more")

    result = {
        "receipt_ids": receipt_ids,
        "transactions": total_items,
        "total_nok": total_amount,
        "unknowns": unknowns,
        "warnings": warnings,
    }
    console.print(f"\n__RESULT__:{json.dumps(result)}")


@app.command()
def categorise(
    categories_json: str = typer.Argument(..., help="JSON dict of {item_name: category}"),
):
    """Apply agent-provided categories to unknown items.

    The agent categorises unknown items and passes the
    results here for DB persistence.
    """
    from smartbudget.categoriser import apply_agent_categories

    _settings, conn = _setup()

    cat_path = Path(categories_json)
    if cat_path.exists():
        raw = cat_path.read_text()
    else:
        raw = categories_json

    try:
        categories = json.loads(raw)
    except json.JSONDecodeError:
        console.print("[red]Invalid JSON.[/red]")
        raise typer.Exit(1)

    count = apply_agent_categories(conn, categories)
    console.print(f"[green]Categorised {count} items.[/green]")

    # Update existing unknown line items with new categories
    for item_name, category in categories.items():
        conn.execute(
            "UPDATE line_items SET category = ? WHERE LOWER(name) = ? AND category = 'unknown'",
            (category, item_name.lower().strip()),
        )
    conn.commit()


@app.command()
def unknowns():
    """List items that need agent categorisation."""
    from smartbudget.categoriser import get_unknown_items

    _settings, conn = _setup()
    items = get_unknown_items(conn)

    if not items:
        console.print("[green]No unknown items — all categorised.[/green]")
        return

    console.print(f"[yellow]{len(items)} items need categorisation:[/yellow]")
    for name in items:
        console.print(f"  - {name}")

    # Output for agent parsing
    console.print(f"\n__RESULT__:{json.dumps(items)}")


@app.command()
def budget(
    action: str = typer.Argument("show", help="'set' or 'show'"),
    amount: Optional[float] = typer.Argument(None, help="Budget amount in NOK (for 'set')"),
    period: str = typer.Option("monthly", "--period", "-p", help="'weekly' or 'monthly'"),
):
    """Set or show budget thresholds."""
    from smartbudget.db.queries import set_budget as db_set_budget, get_active_budget

    _settings, conn = _setup()

    if action == "set":
        if amount is None:
            console.print("[red]Usage: smartbudget budget set <amount>[/red]")
            raise typer.Exit(1)
        db_set_budget(conn, period, amount)
        console.print(f"[green]{period.capitalize()} budget set to {amount:,.0f} NOK[/green]")
    else:
        for p in ["weekly", "monthly"]:
            b = get_active_budget(conn, p)
            if b:
                console.print(f"  {p.capitalize():8s}: {b:,.0f} NOK")
            else:
                console.print(f"  {p.capitalize():8s}: [dim]not set[/dim]")


@app.command()
def history(
    days: int = typer.Option(30, "--days", "-d", help="Number of days to show"),
):
    """Show receipt history."""
    from smartbudget.db.queries import list_receipts

    _settings, conn = _setup()
    since = datetime.now() - timedelta(days=days)
    receipts = list_receipts(conn, since=since)

    if not receipts:
        console.print("[dim]No receipts found.[/dim]")
        return

    table = Table(title=f"Receipts (last {days} days)")
    table.add_column("#", justify="right", style="dim")
    table.add_column("Date")
    table.add_column("Merchant", style="cyan")
    table.add_column("Total", justify="right", style="green")

    for r in receipts:
        table.add_row(
            str(r.id), r.date.strftime("%Y-%m-%d"),
            r.merchant, f"{r.total:,.2f}",
        )
    console.print(table)


@app.command()
def review(
    days: int = typer.Option(30, "--days", "-d", help="Number of days to review"),
):
    """Show spending report by category."""
    from smartbudget.reporter import generate_report

    settings, conn = _setup()
    report = generate_report(conn, settings, days=days)
    console.print(report)


@app.command()
def context():
    """Output meal suggestion context for the agent.

    The agent reads this context and generates meal suggestions,
    then the user (or agent) can log them via 'log-meals'.
    """
    from smartbudget.suggestions import build_suggestion_context

    settings, conn = _setup()
    ctx = build_suggestion_context(settings, conn)

    if not ctx["has_data"]:
        console.print("[dim]Not enough purchase data for suggestions yet.[/dim]")
        return

    console.print("[bold]Recent Purchases:[/bold]")
    console.print(ctx["recent_text"])
    console.print()
    console.print("[bold]Top Preferences:[/bold]")
    console.print(ctx["preferences_text"])

    # Machine-readable output for agent
    console.print(f"\n__CONTEXT__:{json.dumps({'recent': ctx['recent_text'], 'preferences': ctx['preferences_text']})}")


@app.command(name="log-meals")
def log_meals_cmd(
    meals_json: str = typer.Argument(..., help="JSON array of meal suggestions from agent"),
):
    """Log agent-generated meal suggestions to the database."""
    from smartbudget.suggestions import parse_suggestions, log_meals
    from smartbudget.db.queries import get_recent_items

    settings, conn = _setup()

    meals_path = Path(meals_json)
    if meals_path.exists():
        raw = meals_path.read_text()
    else:
        raw = meals_json

    meals = parse_suggestions(raw)
    if not meals:
        console.print("[red]Failed to parse meal suggestions.[/red]")
        raise typer.Exit(1)

    recent = get_recent_items(conn)
    log_meals(conn, meals, recent)

    for i, meal in enumerate(meals, 1):
        console.print(f"[bold cyan]{i}. {meal.name}[/bold cyan]")
        console.print(f"   {meal.description}")
        console.print(f"   [dim]Ingredients: {', '.join(meal.estimated_ingredients)}[/dim]")
        console.print(f"   [dim]Why: {meal.reasoning}[/dim]")
        console.print()

    console.print(f"[green]Logged {len(meals)} meal suggestions.[/green]")


@app.command()
def alerts():
    """Check and display budget threshold alerts."""
    from smartbudget.budget import check_thresholds

    settings, conn = _setup()
    alert_msgs = check_thresholds(conn, settings)

    if not alert_msgs:
        console.print("[green]All budgets within limits.[/green]")
    else:
        for msg in alert_msgs:
            console.print(f"[red bold]⚠ {msg}[/red bold]")


@app.command()
def selftest():
    """Run built-in self-tests."""
    import subprocess
    import sys

    settings = load_settings()
    script = settings.resolve_path("scripts/selftest.py")
    if not script.exists():
        console.print("[red]selftest.py not found[/red]")
        raise typer.Exit(1)
    result = subprocess.run([sys.executable, str(script)])
    raise typer.Exit(result.returncode)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-v", help="Show version"),
):
    """SmartBudget — grocery receipt scanning & budget tracking."""
    if version:
        console.print(f"smartbudget {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        status()
