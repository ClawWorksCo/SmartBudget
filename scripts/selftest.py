#!/usr/bin/env python3
"""SmartBudget self-test — runs real code paths, no API calls, no mocks."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

# Ensure project root is on path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ── Test Framework ────────────────────────────────────────

TESTS: list[tuple[str, callable]] = []
PASS = 0
FAIL = 0
SKIP = 0

RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
BOLD = "\033[1m"
RESET = "\033[0m"


def test(name: str | None = None):
    """Decorator to register a test function."""
    def decorator(func):
        label = name or func.__name__.replace("_", " ").title()
        TESTS.append((label, func))
        return func
    return decorator


def run_tests():
    global PASS, FAIL, SKIP
    print(f"\n{BOLD}SmartBudget Self-Test{RESET}")
    print(f"{'=' * 50}\n")

    start = time.time()
    for label, func in TESTS:
        try:
            result = func()
            if result == "SKIP":
                SKIP += 1
                print(f"  {YELLOW}SKIP{RESET}  {label}")
            else:
                PASS += 1
                print(f"  {GREEN}PASS{RESET}  {label}")
        except Exception as e:
            FAIL += 1
            print(f"  {RED}FAIL{RESET}  {label}: {e}")

    elapsed = time.time() - start
    total = PASS + FAIL + SKIP
    print(f"\n{'=' * 50}")
    color = GREEN if FAIL == 0 else RED
    print(f"{color}{BOLD}{PASS}/{total} passed{RESET} ({SKIP} skipped) in {elapsed:.1f}s\n")
    return FAIL == 0


# ══════════════════════════════════════════════════════════
# Phase 1: Foundation
# ══════════════════════════════════════════════════════════

@test("Config: settings.yaml loads")
def test_config_loads():
    from smartbudget.config.loader import load_settings
    settings = load_settings(PROJECT_ROOT)
    assert settings.budget.monthly_nok > 0, "monthly budget should be positive"
    assert settings.budget.weekly_nok > 0, "weekly budget should be positive"
    assert settings.categories_file, "categories file should be set"


@test("Config: categories.json loads")
def test_categories_load():
    from smartbudget.config.loader import load_categories, load_settings
    settings = load_settings(PROJECT_ROOT)
    lookup = load_categories(settings)
    assert len(lookup) > 100, f"expected >100 items, got {len(lookup)}"
    assert lookup.get("melk") == "dairy", f"melk should be dairy, got {lookup.get('melk')}"
    assert lookup.get("kyllingfilet") == "meat", f"kyllingfilet should be meat"
    assert lookup.get("brokkoli") == "vegetables", f"brokkoli should be vegetables"


@test("Config: project root detection")
def test_project_root():
    from smartbudget.config.loader import find_project_root
    root = find_project_root()
    assert (root / "pyproject.toml").exists(), "should find pyproject.toml"


@test("DB: initialises with WAL mode")
def test_db_init():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        conn = get_connection(db_path)
        version = init_db(conn)
        assert version >= 1, f"schema version should be >= 1, got {version}"
        # Verify WAL mode
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal", f"expected WAL mode, got {mode}"
        # Verify tables exist
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        for expected in ["receipts", "line_items", "item_categories", "budgets", "preferences"]:
            assert expected in tables, f"missing table: {expected}"
        conn.close()


@test("DB: schema versioning")
def test_schema_version():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.schema import SCHEMA_VERSION
        conn = get_connection(db_path)
        init_db(conn)
        row = conn.execute("SELECT MAX(version) as v FROM schema_version").fetchone()
        assert row[0] == SCHEMA_VERSION, f"version mismatch: {row[0]} != {SCHEMA_VERSION}"
        # Re-init should be idempotent
        init_db(conn)
        conn.close()


@test("DB: receipt CRUD")
def test_receipt_crud():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, get_receipt, list_receipts
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        receipt = Receipt(
            merchant="Rema 1000",
            date=datetime(2026, 3, 1, 14, 30),
            total=245.80,
            items=[
                LineItem(name="melk", quantity=2, unit_price=19.90, total_price=39.80, category="dairy"),
                LineItem(name="brød", quantity=1, unit_price=32.00, total_price=32.00, category="bakery"),
                LineItem(name="kyllingfilet", quantity=1, unit_price=89.90, total_price=89.90, category="meat"),
            ],
            source_file="test.jpg",
        )

        rid = insert_receipt(conn, receipt)
        assert rid > 0, "should return positive ID"

        fetched = get_receipt(conn, rid)
        assert fetched is not None, "should find receipt"
        assert fetched.merchant == "Rema 1000"
        assert len(fetched.items) == 3
        assert fetched.items[0].name == "melk"

        all_receipts = list_receipts(conn)
        assert len(all_receipts) == 1

        conn.close()


@test("DB: spending queries")
def test_spending():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, get_spending, get_spending_by_category
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime.now()
        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=now, total=150.0,
            items=[
                LineItem(name="melk", quantity=1, unit_price=20.0, total_price=20.0, category="dairy"),
                LineItem(name="epler", quantity=1, unit_price=30.0, total_price=30.0, category="fruit"),
            ],
        ))
        insert_receipt(conn, Receipt(
            merchant="Rema 1000", date=now, total=200.0,
            items=[
                LineItem(name="kylling", quantity=1, unit_price=90.0, total_price=90.0, category="meat"),
            ],
        ))

        week_ago = now - timedelta(days=7)
        total = get_spending(conn, week_ago, now)
        assert total == 350.0, f"expected 350.0, got {total}"

        by_cat = get_spending_by_category(conn, week_ago, now)
        assert "dairy" in by_cat
        assert by_cat["dairy"] == 20.0

        conn.close()


@test("DB: budget set/get")
def test_budget():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import set_budget, get_active_budget

        conn = get_connection(db_path)
        init_db(conn)

        assert get_active_budget(conn, "monthly") is None
        set_budget(conn, "monthly", 8000)
        assert get_active_budget(conn, "monthly") == 8000
        set_budget(conn, "monthly", 9000)
        assert get_active_budget(conn, "monthly") == 9000

        conn.close()


@test("DB: category upsert/get")
def test_categories_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import upsert_category, get_category

        conn = get_connection(db_path)
        init_db(conn)

        assert get_category(conn, "melk") is None
        upsert_category(conn, "melk", "dairy", "lookup")
        assert get_category(conn, "melk") == "dairy"
        upsert_category(conn, "melk", "beverages", "llm")
        assert get_category(conn, "melk") == "beverages"

        conn.close()


@test("Models: Receipt total matching")
def test_receipt_totals():
    from smartbudget.models import Receipt, LineItem
    r = Receipt(
        merchant="Test", date=datetime.now(), total=100.0,
        items=[
            LineItem(name="a", quantity=1, unit_price=60.0, total_price=60.0),
            LineItem(name="b", quantity=1, unit_price=39.5, total_price=39.5),
        ],
    )
    assert r.items_total == 99.5
    assert r.total_matches  # within 2 NOK

    r2 = Receipt(
        merchant="Test", date=datetime.now(), total=100.0,
        items=[
            LineItem(name="a", quantity=1, unit_price=50.0, total_price=50.0),
        ],
    )
    assert not r2.total_matches  # 50 vs 100


# ══════════════════════════════════════════════════════════
# Phase 2: Receipt Pipeline
# ══════════════════════════════════════════════════════════

@test("Categoriser: JSON lookup works")
def test_categoriser_lookup():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.config.loader import load_categories, load_settings
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.categoriser import categorise_item

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)
        lookup = load_categories(settings)

        assert categorise_item("melk", settings, conn, lookup) == "dairy"
        assert categorise_item("kyllingfilet", settings, conn, lookup) == "meat"
        assert categorise_item("brokkoli", settings, conn, lookup) == "vegetables"
        assert categorise_item("laksfilet", settings, conn, lookup) == "fish"

        conn.close()


@test("Categoriser: regex rules work")
def test_categoriser_rules():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.categoriser import categorise_item
        from smartbudget.config.loader import load_settings

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        # These aren't in the JSON lookup but should match rules
        assert categorise_item("stor kyllingbryst", settings, conn, {}) == "meat"
        assert categorise_item("fersk laks", settings, conn, {}) == "fish"
        assert categorise_item("grovbrød med frø", settings, conn, {}) == "bakery"
        assert categorise_item("coca cola", settings, conn, {}) == "beverages"

        conn.close()


@test("Extractor: JSON parsing works")
def test_extractor_parse():
    from smartbudget.extractor import parse_extraction_response

    raw = json.dumps({
        "merchant": "Rema 1000",
        "date": "2026-03-01",
        "items": [
            {"name": "melk", "quantity": 2, "unit_price": 19.90, "total_price": 39.80},
            {"name": "brød", "quantity": 1, "unit_price": 32.00, "total_price": 32.00},
        ],
        "total": 71.80,
        "currency": "NOK",
    })

    receipt = parse_extraction_response(raw, "test.jpg")
    assert receipt is not None
    assert receipt.merchant == "Rema 1000"
    assert len(receipt.items) == 2
    assert receipt.items[0].name == "melk"
    assert receipt.total == 71.80
    assert receipt.total_matches


@test("Extractor: handles markdown-wrapped JSON")
def test_extractor_markdown():
    from smartbudget.extractor import parse_extraction_response

    raw = '```json\n{"merchant":"Kiwi","date":"2026-03-01","items":[],"total":0,"currency":"NOK"}\n```'
    receipt = parse_extraction_response(raw)
    assert receipt is not None
    assert receipt.merchant == "Kiwi"


@test("Extractor: rejects invalid JSON")
def test_extractor_invalid():
    from smartbudget.extractor import parse_extraction_response
    assert parse_extraction_response("not json at all") is None
    assert parse_extraction_response("[]") is None  # array not object


# ══════════════════════════════════════════════════════════
# Phase 3: Budget Tracking
# ══════════════════════════════════════════════════════════

@test("Budget: weekly/monthly calculation")
def test_budget_calc():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.budget import get_budget_status
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2, 12, 0)  # Monday
        insert_receipt(conn, Receipt(merchant="Kiwi", date=now, total=500.0))

        weekly, monthly = get_budget_status(conn, settings, now)
        assert weekly.spent == 500.0
        assert weekly.budget == settings.budget.weekly_nok
        assert monthly.spent == 500.0
        assert monthly.budget == settings.budget.monthly_nok
        assert weekly.percent_used == 500.0 / settings.budget.weekly_nok

        conn.close()


@test("Budget: threshold alerts")
def test_budget_thresholds():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.budget import check_thresholds
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2, 12, 0)
        # Spend over 80% of weekly (default 2000)
        insert_receipt(conn, Receipt(merchant="Rema", date=now, total=1700.0))

        alerts = check_thresholds(conn, settings, now)
        assert len(alerts) > 0, "should trigger at least one alert"
        # 1700/2000 = 85%, crosses 50% and 80% thresholds; highest triggered is reported
        assert any("%" in a for a in alerts), f"expected threshold alert, got: {alerts}"

        conn.close()


@test("Reporter: generates markdown")
def test_reporter():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.reporter import generate_report
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt, LineItem

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2, 12, 0)
        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=now, total=200.0,
            items=[LineItem(name="melk", quantity=1, unit_price=20, total_price=20, category="dairy")],
        ))

        report = generate_report(conn, settings, days=30, now=now)
        assert "# Spending Report" in report
        assert "Budget Status" in report
        assert "Kiwi" in report

        conn.close()


# ══════════════════════════════════════════════════════════
# Phase 4: Meal Intelligence
# ══════════════════════════════════════════════════════════

@test("Preferences: frequency score")
def test_frequency_score():
    from smartbudget.preferences import calculate_frequency_score
    assert calculate_frequency_score(10, 10) == 1.0
    assert calculate_frequency_score(5, 10) == 0.5
    assert calculate_frequency_score(0, 10) == 0.0
    assert calculate_frequency_score(0, 0) == 0.0


@test("Preferences: recency score (exponential decay)")
def test_recency_score():
    from smartbudget.preferences import calculate_recency_score
    now = datetime(2026, 3, 2)
    # Just purchased
    assert calculate_recency_score(now, now) > 0.99
    # 14 days ago (half-life) — should be ~0.5
    two_weeks = now - timedelta(days=14)
    score = calculate_recency_score(two_weeks, now)
    assert 0.45 < score < 0.55, f"expected ~0.5, got {score}"
    # 28 days ago — should be ~0.25
    four_weeks = now - timedelta(days=28)
    score = calculate_recency_score(four_weeks, now)
    assert 0.2 < score < 0.3, f"expected ~0.25, got {score}"


@test("Preferences: co-occurrence matrix")
def test_co_occurrence():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.preferences import build_co_occurrence_matrix
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        # Receipt 1: melk + brød
        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=datetime(2026, 3, 1), total=50,
            items=[
                LineItem(name="melk", quantity=1, unit_price=20, total_price=20),
                LineItem(name="brød", quantity=1, unit_price=30, total_price=30),
            ],
        ))
        # Receipt 2: melk + brød + ost (melk+brød again)
        insert_receipt(conn, Receipt(
            merchant="Rema", date=datetime(2026, 3, 2), total=80,
            items=[
                LineItem(name="melk", quantity=1, unit_price=20, total_price=20),
                LineItem(name="brød", quantity=1, unit_price=30, total_price=30),
                LineItem(name="ost", quantity=1, unit_price=50, total_price=50),
            ],
        ))

        matrix = build_co_occurrence_matrix(conn)
        assert matrix["melk"]["brød"] == 2, f"melk+brød should be 2, got {matrix['melk']['brød']}"
        assert matrix["melk"]["ost"] == 1
        assert matrix["brød"]["ost"] == 1

        conn.close()


@test("Preferences: full update cycle")
def test_preference_update():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, get_top_preferences
        from smartbudget.preferences import update_preferences
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2)
        for i in range(5):
            insert_receipt(conn, Receipt(
                merchant="Kiwi", date=now - timedelta(days=i), total=50,
                items=[
                    LineItem(name="melk", quantity=1, unit_price=20, total_price=20, category="dairy"),
                ],
            ))
        insert_receipt(conn, Receipt(
            merchant="Rema", date=now, total=30,
            items=[
                LineItem(name="brød", quantity=1, unit_price=30, total_price=30, category="bakery"),
            ],
        ))

        count = update_preferences(conn, now)
        assert count == 2, f"expected 2 items, got {count}"

        prefs = get_top_preferences(conn, limit=5)
        assert len(prefs) == 2
        # melk should score higher (more frequent + recent)
        assert prefs[0].item_name == "melk", f"expected melk first, got {prefs[0].item_name}"

        conn.close()


@test("Suggestions: parse valid JSON response")
def test_suggestions_parse():
    from smartbudget.suggestions import parse_suggestions
    raw = json.dumps([
        {
            "name": "Kyllingwok",
            "description": "Quick stir-fry with chicken and vegetables",
            "estimated_ingredients": ["kyllingfilet", "brokkoli", "paprika", "ris"],
            "reasoning": "Uses recently purchased chicken and vegetables",
        },
        {
            "name": "Laksepasta",
            "description": "Creamy salmon pasta",
            "estimated_ingredients": ["laks", "pasta", "fløte"],
            "reasoning": "Salmon was purchased recently",
        },
    ])
    meals = parse_suggestions(raw)
    assert len(meals) == 2
    assert meals[0].name == "Kyllingwok"
    assert "kyllingfilet" in meals[0].estimated_ingredients


@test("Suggestions: handles bad JSON gracefully")
def test_suggestions_bad_json():
    from smartbudget.suggestions import parse_suggestions
    assert parse_suggestions("not json") == []
    assert parse_suggestions("{}") == []  # not an array


@test("Suggestions: build context from DB")
def test_suggestion_context():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.suggestions import build_suggestion_context
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt, LineItem

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        now = datetime.now()
        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=now, total=100,
            items=[
                LineItem(name="kylling", quantity=1, unit_price=90, total_price=90, category="meat"),
                LineItem(name="ris", quantity=1, unit_price=30, total_price=30, category="grains"),
            ],
        ))

        ctx = build_suggestion_context(settings, conn)
        assert ctx["has_data"]
        assert "kylling" in ctx["recent_text"]

        conn.close()


@test("Categoriser: apply_agent_categories persists")
def test_agent_categories():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import get_category
        from smartbudget.categoriser import apply_agent_categories

        conn = get_connection(db_path)
        init_db(conn)

        count = apply_agent_categories(conn, {"grandiosa": "frozen", "kvikk lunsj": "snacks"})
        assert count == 2
        assert get_category(conn, "grandiosa") == "frozen"
        assert get_category(conn, "kvikk lunsj") == "snacks"

        conn.close()


@test("Extractor: validate_receipt catches issues")
def test_validate_receipt():
    from smartbudget.extractor import validate_receipt
    from smartbudget.models import Receipt, LineItem

    # Good receipt
    r = Receipt(merchant="Kiwi", date=datetime(2026, 3, 1), total=50.0,
                items=[LineItem(name="melk", quantity=1, unit_price=50, total_price=50)])
    assert validate_receipt(r) == []

    # Bad: no items
    r2 = Receipt(merchant="Kiwi", date=datetime(2026, 3, 1), total=50.0)
    warnings = validate_receipt(r2)
    assert any("no line items" in w for w in warnings)

    # Bad: total mismatch
    r3 = Receipt(merchant="Kiwi", date=datetime(2026, 3, 1), total=100.0,
                 items=[LineItem(name="melk", quantity=1, unit_price=20, total_price=20)])
    warnings = validate_receipt(r3)
    assert any("differs" in w for w in warnings)


@test("Watcher: list_pending finds images")
def test_watcher_list():
    with tempfile.TemporaryDirectory() as tmpdir:
        from smartbudget.watcher import list_pending
        from smartbudget.config.models import SmartBudgetSettings, WatchSettings

        incoming = Path(tmpdir) / "incoming"
        incoming.mkdir()
        (incoming / "receipt1.jpg").write_text("fake")
        (incoming / "receipt2.png").write_text("fake")
        (incoming / "notes.txt").write_text("not an image")

        settings = SmartBudgetSettings(
            watch=WatchSettings(incoming_dir=str(incoming)),
            project_root=tmpdir,
        )

        pending = list_pending(settings)
        assert len(pending) == 2
        names = {p.name for p in pending}
        assert "receipt1.jpg" in names
        assert "receipt2.png" in names


# ══════════════════════════════════════════════════════════
# Phase 5: CSV Import
# ══════════════════════════════════════════════════════════

@test("CSV: detect delimiter (semicolon)")
def test_csv_delimiter():
    from smartbudget.csv_import import _detect_delimiter
    assert _detect_delimiter("Dato;Beskrivelse;Beløp\n01.03.2026;Rema 1000;-234,50") == ";"
    assert _detect_delimiter("Date,Description,Amount\n2026-03-01,Rema 1000,-234.50") == ","
    assert _detect_delimiter("Date\tDescription\tAmount\n2026-03-01\tRema\t-234.50") == "\t"


@test("CSV: parse Norwegian amounts")
def test_csv_amounts():
    from smartbudget.csv_import import _parse_norwegian_amount
    assert _parse_norwegian_amount("234,56") == 234.56
    assert _parse_norwegian_amount("1.234,56") == 1234.56
    assert _parse_norwegian_amount("-234,56") == -234.56
    assert _parse_norwegian_amount("1,234.56") == 1234.56
    assert _parse_norwegian_amount("234.56") == 234.56
    assert _parse_norwegian_amount("  1 234,56  ") == 1234.56
    assert _parse_norwegian_amount("") == 0.0
    assert _parse_norwegian_amount("NOK 500,00") == 500.0
    # Unicode minus (U+2212) used by Morrow
    assert _parse_norwegian_amount("\u2212249,00") == -249.0
    assert _parse_norwegian_amount("\u22125000,00") == -5000.0


@test("CSV: parse Norwegian dates (incl. timestamps)")
def test_csv_dates():
    from smartbudget.csv_import import _parse_date
    d1 = _parse_date("01.03.2026")
    assert d1 is not None and d1.day == 1 and d1.month == 3 and d1.year == 2026
    d2 = _parse_date("2026-03-01")
    assert d2 is not None and d2.day == 1 and d2.month == 3
    d3 = _parse_date("01.03.26")
    assert d3 is not None and d3.day == 1 and d3.month == 3
    # Morrow format with timestamp
    d4 = _parse_date("02.03.2026 09:04:49")
    assert d4 is not None and d4.day == 2 and d4.month == 3 and d4.year == 2026
    assert d4.hour == 9 and d4.minute == 4
    assert _parse_date("not a date") is None


@test("CSV: detect columns (Norwegian headers)")
def test_csv_columns():
    from smartbudget.csv_import import _detect_columns
    cols = _detect_columns(["Dato", "Beskrivelse", "Beløp", "Kategori"])
    assert cols["date"] == 0
    assert cols["description"] == 1
    assert cols["amount"] == 2
    assert cols["category"] == 3
    # English headers
    cols2 = _detect_columns(["Date", "Description", "Amount"])
    assert cols2["date"] == 0
    assert cols2["description"] == 1
    assert cols2["amount"] == 2


@test("CSV: full parse pipeline")
def test_csv_parse():
    from smartbudget.csv_import import parse_csv
    csv_content = """Dato;Beskrivelse;Beløp
01.03.2026;REMA 1000 OSLO;-245,50
01.03.2026;KIWI MAJORSTUEN;-89,90
02.03.2026;MENY STORO;-312,00
"""
    receipts, warnings = parse_csv(csv_content, "test.csv")
    assert len(receipts) == 2, f"expected 2 receipts (2 dates), got {len(receipts)}"
    # First day: 2 transactions
    day1 = [r for r in receipts if r.date.day == 1][0]
    assert len(day1.items) == 2
    assert day1.total == 245.50 + 89.90
    # Second day: 1 transaction
    day2 = [r for r in receipts if r.date.day == 2][0]
    assert len(day2.items) == 1
    assert day2.total == 312.0
    # Item names should be lowered
    assert day1.items[0].name == "rema 1000 oslo"


@test("CSV: import pipeline stores to DB")
def test_csv_import():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import list_receipts
        from smartbudget.csv_import import import_csv
        from smartbudget.config.loader import load_settings

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        csv_content = "Dato;Tekst;Beløp\n01.03.2026;REMA 1000;-150,00\n02.03.2026;KIWI;-80,00\n"
        ids, unknowns, warnings = import_csv(csv_content, settings, conn, "test.csv")

        assert len(ids) == 2, f"expected 2 receipt IDs, got {len(ids)}"
        all_receipts = list_receipts(conn)
        assert len(all_receipts) == 2

        conn.close()


@test("CSV: Morrow CC format (timestamps, Unicode minus, quoted amounts)")
def test_csv_morrow():
    from smartbudget.csv_import import parse_csv
    csv_content = (
        'Transaksjonsdato,Bokf\u00f8ringsdato,Beskrivelse,Mottakers kontonummer,'
        'KID eller melding,Bel\u00f8p,Bel\u00f8p i valuta,Utsatt,Utsatt periode,Utl\u00f8psdato\n'
        '02.03.2026 09:04:49,,Reservert - Revolut**5997*,,,"\u22122000,00","2000,00",Nei,,,\n'
        '28.02.2026 10:22:40,02.03.2026,OPENAI *CHATGPT SUBSCR,,,"\u2212249,00","249,00",Nei,,,\n'
        '24.02.2026 17:40:19,26.02.2026,GROS CIDAC S.R.L. A S.,,,"\u2212293,93","25,56 (kurs: 11,49961)",Nei,,,\n'
        '15.02.2026 14:30:00,17.02.2026,REMA 1000 OSLO,,,"\u2212245,50","245,50",Nei,,,\n'
        '10.01.2026 12:00:00,12.01.2026,Innbetaling,,,"+5000,00","5000,00",Nei,,,\n'
    )
    receipts, warnings = parse_csv(csv_content, "morrow.csv")
    # Should parse all 4 expense rows (innbetaling is positive so should also be included)
    assert len(receipts) >= 4, f"expected >=4 day-receipts, got {len(receipts)}: warnings={warnings}"
    # Check that Morrow dates with timestamps parsed correctly
    all_items = [item for r in receipts for item in r.items]
    names = [i.name for i in all_items]
    assert any("openai" in n for n in names), f"should find OPENAI transaction, got {names}"
    assert any("rema" in n for n in names), f"should find REMA transaction, got {names}"


@test("CSV: handles empty/minimal CSV")
def test_csv_empty():
    from smartbudget.csv_import import parse_csv
    receipts, warnings = parse_csv("Dato;Beskrivelse;Beløp\n", "empty.csv")
    assert len(receipts) == 0
    assert len(warnings) > 0, "should have warnings for empty CSV"


# ══════════════════════════════════════════════════════════
# Phase 6: Coverage for uncovered paths
# ══════════════════════════════════════════════════════════

@test("DB: get_recent_items returns items within window")
def test_get_recent_items():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, get_recent_items
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime.now()
        old = now - timedelta(days=10)

        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=now, total=50,
            items=[LineItem(name="melk", quantity=1, unit_price=20, total_price=20, category="dairy")],
        ))
        insert_receipt(conn, Receipt(
            merchant="Rema", date=old, total=30,
            items=[LineItem(name="brød", quantity=1, unit_price=30, total_price=30, category="bakery")],
        ))

        recent = get_recent_items(conn, days=3)
        names = [r["name"] for r in recent]
        assert "melk" in names, "recent item should be included"
        assert "brød" not in names, "old item should be excluded"

        all_recent = get_recent_items(conn, days=30)
        names_all = [r["name"] for r in all_recent]
        assert "brød" in names_all, "old item should appear with 30-day window"

        conn.close()


@test("DB: log_suggestion and log_alert return valid IDs")
def test_log_functions():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import log_suggestion, log_alert
        from smartbudget.models import MealSuggestion

        conn = get_connection(db_path)
        init_db(conn)

        meals = [MealSuggestion(
            name="Kyllingwok",
            description="Quick stir-fry",
            estimated_ingredients=["kylling", "brokkoli"],
            reasoning="Uses recent purchases",
        )]
        sid = log_suggestion(conn, meals, ["kylling", "brokkoli"])
        assert sid > 0, f"should return positive suggestion ID, got {sid}"

        aid = log_alert(conn, "weekly_80pct", "Weekly 80% alert", 0.80, 0.85)
        assert aid > 0, f"should return positive alert ID, got {aid}"

        # Second suggestion gets higher ID
        sid2 = log_suggestion(conn, meals, [])
        assert sid2 > sid, "IDs should be monotonically increasing"

        conn.close()


@test("Budget: week bounds are Monday-Sunday")
def test_week_bounds():
    from smartbudget.budget import _week_bounds

    # 2026-03-02 is a Monday
    monday = datetime(2026, 3, 2, 12, 0)
    start, end = _week_bounds(monday)
    assert start.weekday() == 0, f"week start should be Monday, got weekday {start.weekday()}"
    assert start.hour == 0 and start.minute == 0, "start should be midnight"
    assert end.weekday() == 6, f"week end should be Sunday, got weekday {end.weekday()}"
    assert end.hour == 23 and end.minute == 59, "end should be 23:59"

    # 2026-03-06 is a Friday — week should still start on Monday
    friday = datetime(2026, 3, 6, 10, 0)
    start_f, end_f = _week_bounds(friday)
    assert start_f == start, f"Friday's week should start same Monday, got {start_f}"
    assert end_f == end, f"Friday's week should end same Sunday, got {end_f}"


@test("Budget: month bounds cover full month")
def test_month_bounds():
    from smartbudget.budget import _month_bounds

    # March 2026
    mid_march = datetime(2026, 3, 15)
    start, end = _month_bounds(mid_march)
    assert start.day == 1 and start.month == 3
    assert end.month == 3 and end.day == 31

    # December wraps to next year
    dec = datetime(2026, 12, 15)
    start_d, end_d = _month_bounds(dec)
    assert start_d.month == 12 and start_d.day == 1
    assert end_d.month == 12 and end_d.day == 31 and end_d.year == 2026


@test("Preferences: purchase_count is accurate after repeated update_preferences calls")
def test_preference_count_stability():
    """Calling update_preferences multiple times should not inflate purchase_count."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.preferences import update_preferences
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2)
        insert_receipt(conn, Receipt(
            merchant="Kiwi", date=now, total=20,
            items=[LineItem(name="melk", quantity=1, unit_price=20, total_price=20)],
        ))

        # Call update_preferences three times — count should stay 1
        update_preferences(conn, now)
        update_preferences(conn, now)
        update_preferences(conn, now)

        row = conn.execute("SELECT purchase_count FROM preferences WHERE item_name = 'melk'").fetchone()
        assert row is not None, "melk should be in preferences"
        assert row["purchase_count"] == 1, f"purchase_count should be 1, got {row['purchase_count']}"

        conn.close()


@test("CSV: duplicate import of same file does not deduplicate (no constraint)")
def test_csv_duplicate_import():
    """Importing the same CSV twice creates duplicate receipts — document this behaviour."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import list_receipts
        from smartbudget.csv_import import import_csv
        from smartbudget.config.loader import load_settings

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        csv_content = "Dato;Tekst;Beløp\n01.03.2026;REMA 1000;-150,00\n"
        import_csv(csv_content, settings, conn, "test.csv")
        import_csv(csv_content, settings, conn, "test.csv")

        all_receipts = list_receipts(conn)
        # Two imports → two receipts (no deduplication exists)
        assert len(all_receipts) == 2, (
            f"expected 2 receipts after double import (no dedup), got {len(all_receipts)}"
        )

        conn.close()


@test("Watcher: archive_file moves to dated subdirectory")
def test_archive_file():
    with tempfile.TemporaryDirectory() as tmpdir:
        from smartbudget.watcher import archive_file
        from smartbudget.config.models import SmartBudgetSettings, WatchSettings, DatabaseSettings

        src = Path(tmpdir) / "receipt.jpg"
        src.write_text("fake image")

        archive_dir = Path(tmpdir) / "archive"
        settings = SmartBudgetSettings(
            watch=WatchSettings(archive_dir=str(archive_dir)),
            project_root=tmpdir,
        )

        date = datetime(2026, 3, 2)
        dest = archive_file(src, settings, date)

        assert not src.exists(), "source file should be moved"
        assert dest.exists(), "destination file should exist"
        assert "2026-03" in str(dest), f"should be in 2026-03 folder, got {dest}"


# ══════════════════════════════════════════════════════════

@test("Prompts: all prompt files exist")
def test_prompts_exist():
    prompts_dir = PROJECT_ROOT / "config" / "prompts"
    for name in ["extract_receipt.txt", "categorise_item.txt", "suggest_meals.txt"]:
        path = prompts_dir / name
        assert path.exists(), f"missing prompt: {name}"
        content = path.read_text()
        assert len(content) > 50, f"prompt {name} seems too short"


# ══════════════════════════════════════════════════════════
# Phase 7: Regression tests for fixed bugs
# ══════════════════════════════════════════════════════════

@test("Extractor: markdown fence with trailing newline")
def test_extractor_markdown_trailing_newline():
    """LLM responses often end with a trailing newline after the closing fence."""
    from smartbudget.extractor import parse_extraction_response
    raw = '```json\n{"merchant":"Kiwi","date":"2026-03-01","items":[],"total":0,"currency":"NOK"}\n```\n'
    receipt = parse_extraction_response(raw)
    assert receipt is not None, "should parse JSON with trailing newline after closing fence"
    assert receipt.merchant == "Kiwi"


@test("Suggestions: markdown fence with trailing newline")
def test_suggestions_markdown_trailing_newline():
    """parse_suggestions should handle trailing newline after closing fence."""
    from smartbudget.suggestions import parse_suggestions
    raw = '```json\n[{"name":"Kyllingwok","description":"Wok","estimated_ingredients":["kylling"],"reasoning":"r"}]\n```\n'
    meals = parse_suggestions(raw)
    assert len(meals) == 1, "should parse meal suggestion with trailing newline after closing fence"
    assert meals[0].name == "Kyllingwok"


@test("Extractor: validate_receipt catches future date")
def test_validate_future_date():
    from smartbudget.extractor import validate_receipt
    from smartbudget.models import Receipt, LineItem
    future = datetime.now() + timedelta(days=365)
    r = Receipt(merchant="Kiwi", date=future, total=50.0,
                items=[LineItem(name="melk", quantity=1, unit_price=50, total_price=50)])
    warnings = validate_receipt(r)
    assert any("future" in w for w in warnings), f"should warn about future date, got: {warnings}"


@test("Extractor: validate_receipt catches negative item price")
def test_validate_negative_price():
    from smartbudget.extractor import validate_receipt
    from smartbudget.models import Receipt, LineItem
    r = Receipt(merchant="Kiwi", date=datetime(2026, 3, 1), total=-5.0,
                items=[LineItem(name="rabatt", quantity=1, unit_price=-5, total_price=-5)])
    warnings = validate_receipt(r)
    assert any("Negative" in w or "non-positive" in w for w in warnings), f"got: {warnings}"


@test("Categoriser: DB cache hit avoids re-lookup")
def test_categoriser_cache_hit():
    """Second call for same item should hit DB cache, not re-run lookup/rules."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import upsert_category
        from smartbudget.categoriser import categorise_item
        from smartbudget.config.loader import load_settings

        settings = load_settings(PROJECT_ROOT)
        conn = get_connection(db_path)
        init_db(conn)

        # Pre-seed the DB cache with a category that overrides JSON/rules
        upsert_category(conn, "melk", "beverages", "test")  # wrong category on purpose

        # Should get "beverages" from cache, not "dairy" from lookup
        result = categorise_item("melk", settings, conn, {})
        assert result == "beverages", f"should return cached 'beverages', got '{result}'"

        conn.close()


@test("DB: list_receipts respects limit")
def test_list_receipts_limit():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, list_receipts
        from smartbudget.models import Receipt

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime.now()
        for i in range(5):
            insert_receipt(conn, Receipt(merchant=f"Store{i}", date=now - timedelta(days=i), total=100.0))

        limited = list_receipts(conn, limit=3)
        assert len(limited) == 3, f"expected 3 with limit=3, got {len(limited)}"

        conn.close()


# ══════════════════════════════════════════════════════════
# Phase 8: Bug fix regression tests
# ══════════════════════════════════════════════════════════

@test("DB: get_top_preferences returns correct purchase_count")
def test_get_top_preferences_purchase_count():
    """get_top_preferences was dropping purchase_count, always returning 0."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt, get_top_preferences
        from smartbudget.preferences import update_preferences
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)

        now = datetime(2026, 3, 2)
        # Insert 2 receipts with melk and 1 with smør
        for i in range(2):
            insert_receipt(conn, Receipt(
                merchant="Kiwi", date=now - timedelta(days=i), total=20,
                items=[LineItem(name="melk", quantity=1, unit_price=20, total_price=20)],
            ))
        insert_receipt(conn, Receipt(
            merchant="Rema", date=now, total=15,
            items=[LineItem(name="smør", quantity=1, unit_price=15, total_price=15)],
        ))

        update_preferences(conn, now)

        prefs = get_top_preferences(conn)
        by_name = {p.item_name: p for p in prefs}

        assert "melk" in by_name, "melk should be in preferences"
        assert by_name["melk"].purchase_count == 2, (
            f"melk purchase_count should be 2, got {by_name['melk'].purchase_count}"
        )
        assert by_name["smør"].purchase_count == 1, (
            f"smør purchase_count should be 1, got {by_name['smør'].purchase_count}"
        )

        conn.close()


@test("Watcher: fail_file handles filename collision without overwrite")
def test_fail_file_collision():
    """fail_file should not silently overwrite an existing file in failed/."""
    with tempfile.TemporaryDirectory() as tmpdir:
        from smartbudget.watcher import fail_file
        from smartbudget.config.models import SmartBudgetSettings, WatchSettings, DatabaseSettings

        failed_dir = Path(tmpdir) / "failed"
        failed_dir.mkdir()
        settings = SmartBudgetSettings(
            watch=WatchSettings(failed_dir=str(failed_dir)),
            project_root=tmpdir,
        )

        # Create two source files with the same name in different dirs
        src1 = Path(tmpdir) / "bad_receipt.jpg"
        src1.write_text("image one")
        dest1 = fail_file(src1, settings)
        assert dest1.exists()
        assert dest1.read_text() == "image one"

        src2 = Path(tmpdir) / "bad_receipt.jpg"
        src2.write_text("image two")
        dest2 = fail_file(src2, settings)
        assert dest2.exists()
        assert dest2.read_text() == "image two"

        # Both files should be preserved — collision avoided
        assert dest1 != dest2, "dest paths must differ to avoid overwrite"
        assert dest1.read_text() == "image one", "original file must not be overwritten"


@test("Budget: alerts not re-logged when called multiple times same day")
def test_alert_dedup():
    """check_thresholds should write at most one alerts_log row per threshold per day."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.budget import check_thresholds
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt, LineItem

        conn = get_connection(db_path)
        init_db(conn)
        settings = load_settings(PROJECT_ROOT)

        now = datetime.now()
        # Spend way over budget so all thresholds fire
        big = Receipt(
            merchant="Megastore", date=now, total=10000.0,
            items=[LineItem(name="alting", quantity=1, unit_price=10000, total_price=10000)],
        )
        insert_receipt(conn, big)

        # Call check_thresholds three times (simulating running `smartbudget alerts` repeatedly)
        msgs1 = check_thresholds(conn, settings, now)
        msgs2 = check_thresholds(conn, settings, now)
        msgs3 = check_thresholds(conn, settings, now)

        assert msgs1, "should return alert messages on first call"
        assert msgs2, "should still return messages on repeat calls (CLI display)"

        # alerts_log must have exactly one row per alert_type for today
        rows = conn.execute(
            "SELECT alert_type, COUNT(*) as n FROM alerts_log GROUP BY alert_type"
        ).fetchall()
        for row in rows:
            assert row["n"] == 1, (
                f"alert_type '{row['alert_type']}' logged {row['n']} times, expected 1"
            )

        conn.close()


# ── Phase 9: Bug-fix regression tests (2026-03-09) ────────

@test("Budget: check_thresholds reports highest threshold crossed, not lowest")
def test_threshold_highest_reported():
    """At 85% spend, the 80% alert should fire — not the 50% alert."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        from smartbudget.db.connection import get_connection, init_db
        from smartbudget.db.queries import insert_receipt
        from smartbudget.budget import check_thresholds
        from smartbudget.config.loader import load_settings
        from smartbudget.models import Receipt

        conn = get_connection(db_path)
        init_db(conn)
        settings = load_settings(PROJECT_ROOT)

        now = datetime.now()
        # 85% of default weekly budget (2000 NOK) → 1700 NOK
        insert_receipt(conn, Receipt(merchant="Rema", date=now, total=1700.0))

        alerts = check_thresholds(conn, settings, now)
        assert alerts, "should fire at least one alert at 85%"

        # Must report 80% (highest crossed), NOT 50%
        assert any("80%" in a for a in alerts), (
            f"expected '80%' alert at 85% spend, got: {alerts}"
        )
        assert not any("50%" in a for a in alerts), (
            f"should not report 50% when 80% threshold is the highest crossed: {alerts}"
        )

        conn.close()


@test("CSV: parse single-decimal Norwegian amounts (e.g. '234,5')")
def test_single_decimal_amount():
    """'234,5' should parse to 234.5, not 2345.0."""
    from smartbudget.csv_import import _parse_norwegian_amount

    assert _parse_norwegian_amount("234,5") == 234.5, (
        f"'234,5' should be 234.5, got {_parse_norwegian_amount('234,5')}"
    )
    assert _parse_norwegian_amount("1,5") == 1.5
    assert _parse_norwegian_amount("99,9") == 99.9
    # Standard 2-decimal still works
    assert _parse_norwegian_amount("234,56") == 234.56
    # 3-decimal (unusual but allowed)
    assert _parse_norwegian_amount("1,499") == 1.499


# ══════════════════════════════════════════════════════════
# Phase 10: Coverage additions
# ══════════════════════════════════════════════════════════

@test("DB: get_spending_by_category returns correct category totals")
def test_get_spending_by_category():
    from smartbudget.db.connection import get_connection, init_db
    from smartbudget.db.queries import get_spending_by_category, insert_receipt
    from smartbudget.models import LineItem, Receipt

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    try:
        conn = get_connection(db_path)
        init_db(conn)

        now = datetime.now()
        receipt = Receipt(
            merchant="Rema",
            date=now,
            total=95.0,
            items=[
                LineItem(name="melk", quantity=1, unit_price=20.0, total_price=20.0, category="dairy"),
                LineItem(name="brød", quantity=1, unit_price=30.0, total_price=30.0, category="bakery"),
                LineItem(name="kylling", quantity=1, unit_price=45.0, total_price=45.0, category="meat"),
            ],
        )
        insert_receipt(conn, receipt)

        since = now - timedelta(hours=1)
        until = now + timedelta(hours=1)
        cats = get_spending_by_category(conn, since, until)

        assert cats.get("dairy") == 20.0, f"dairy should be 20.0, got {cats.get('dairy')}"
        assert cats.get("bakery") == 30.0, f"bakery should be 30.0, got {cats.get('bakery')}"
        assert cats.get("meat") == 45.0, f"meat should be 45.0, got {cats.get('meat')}"
        # Must not include categories from outside the date range
        assert "uncategorised" not in cats, "no uncategorised items expected"
        conn.close()
    finally:
        db_path.unlink(missing_ok=True)


@test("Preferences: last_purchased reflects actual purchase date, not calculation time")
def test_last_purchased_is_actual_date():
    from smartbudget.db.connection import get_connection, init_db
    from smartbudget.db.queries import get_top_preferences, insert_receipt
    from smartbudget.models import LineItem, Receipt
    from smartbudget.preferences import update_preferences

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    try:
        conn = get_connection(db_path)
        init_db(conn)

        purchase_date = datetime(2025, 1, 15, 12, 0, 0)
        receipt = Receipt(
            merchant="Kiwi",
            date=purchase_date,
            total=29.9,
            items=[LineItem(name="yoghurt", quantity=1, unit_price=29.9, total_price=29.9)],
        )
        insert_receipt(conn, receipt)
        update_preferences(conn, now=datetime(2025, 2, 1))

        prefs = get_top_preferences(conn)
        assert prefs, "should have at least one preference"
        pref = next(p for p in prefs if p.item_name == "yoghurt")

        assert pref.last_purchased is not None, "last_purchased should be set"
        assert pref.last_purchased.date() == purchase_date.date(), (
            f"last_purchased should be {purchase_date.date()}, got {pref.last_purchased.date()}"
        )
        conn.close()
    finally:
        db_path.unlink(missing_ok=True)


@test("Extractor: validate_receipt handles timezone-aware dates without TypeError")
def test_validate_receipt_timezone_aware():
    from smartbudget.extractor import validate_receipt
    from smartbudget.models import LineItem, Receipt

    # Simulate Python 3.11+ parsing a timezone-aware date string
    try:
        tz_date = datetime.fromisoformat("2025-01-15T10:00:00+01:00")
    except ValueError:
        return "SKIP"  # Python 3.10 can't parse this — skip

    receipt = Receipt(
        merchant="Test",
        date=tz_date,
        total=50.0,
        items=[LineItem(name="melk", quantity=1, unit_price=50.0, total_price=50.0)],
    )
    # Must not raise TypeError: can't compare offset-naive and offset-aware datetimes
    warnings = validate_receipt(receipt)
    # 2025-01-15 is in the past, so no future-date warning expected
    assert not any("future" in w for w in warnings), f"unexpected future-date warning: {warnings}"


# ══════════════════════════════════════════════════════════

if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)
