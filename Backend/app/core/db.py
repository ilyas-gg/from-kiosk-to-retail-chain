from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator
import psycopg
from psycopg.rows import dict_row

from app.core.config import BACKEND_DIR, get_settings
from app.services.ledger_service import get_store_stock_map, record_operation

SCHEMA_PATH = BACKEND_DIR / "sql" / "schema.sql"

STARTER_PRODUCTS: list[dict[str, Any]] = [
    {
        "id": "water",
        "name": "Вода минеральная 0.5л",
        "default_buy_price": Decimal("25.00"),
        "default_sell_price": Decimal("55.00"),
        "base_demand": 8,
        "unlocked_at_stage": "kiosk",
    },
    {
        "id": "snacks",
        "name": "Снеки и орешки",
        "default_buy_price": Decimal("45.00"),
        "default_sell_price": Decimal("95.00"),
        "base_demand": 6,
        "unlocked_at_stage": "kiosk",
    },
    {
        "id": "coffee",
        "name": "Кофе растворимый / стаканчик",
        "default_buy_price": Decimal("40.00"),
        "default_sell_price": Decimal("110.00"),
        "base_demand": 5,
        "unlocked_at_stage": "kiosk",
    },
    {
        "id": "bakery",
        "name": "Выпечка и круассаны",
        "default_buy_price": Decimal("50.00"),
        "default_sell_price": Decimal("115.00"),
        "base_demand": 7,
        "unlocked_at_stage": "shop",
    },
    {
        "id": "dairy",
        "name": "Молоко и йогурты",
        "default_buy_price": Decimal("60.00"),
        "default_sell_price": Decimal("120.00"),
        "base_demand": 6,
        "unlocked_at_stage": "shop",
    },
    {
        "id": "household",
        "name": "Товары для дома и бытхимия",
        "default_buy_price": Decimal("120.00"),
        "default_sell_price": Decimal("230.00"),
        "base_demand": 4,
        "unlocked_at_stage": "chain",
    },
]

INITIAL_KIOSK_STOCK: dict[str, int] = {
    "water": 15,
    "snacks": 10,
    "coffee": 8,
}


@contextmanager
def get_connection() -> Iterator[psycopg.Connection[Any]]:
    settings = get_settings()
    conn = psycopg.connect(settings.database_url, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def seed_products(conn: psycopg.Connection[Any]) -> None:
    for prod in STARTER_PRODUCTS:
        conn.execute(
            """
            INSERT INTO products (
                id, name, default_buy_price, default_sell_price, base_demand, unlocked_at_stage
            )
            VALUES (%(id)s, %(name)s, %(default_buy_price)s, %(default_sell_price)s, %(base_demand)s, %(unlocked_at_stage)s)
            ON CONFLICT (id) DO UPDATE SET
                name = EXCLUDED.name,
                default_buy_price = EXCLUDED.default_buy_price,
                default_sell_price = EXCLUDED.default_sell_price,
                base_demand = EXCLUDED.base_demand,
                unlocked_at_stage = EXCLUDED.unlocked_at_stage
            """,
            prod,
        )


def create_initial_session(conn: psycopg.Connection[Any]) -> int:
    settings = get_settings()
    initial_cash = Decimal(str(settings.initial_store_cash)).quantize(Decimal("0.01"))

    row = conn.execute(
        """
        INSERT INTO game_sessions (
            current_day, stage, initial_store_cash, store_cash, owner_cash,
            adaptation_window_days
        )
        VALUES (1, 'kiosk', %(cash)s, %(cash)s, 0.00, 7)
        RETURNING id
        """,
        {"cash": initial_cash},
    ).fetchone()
    assert row is not None
    session_id: int = row["id"]

    stores_to_create = [
        {
            "id": f"store_kiosk_{session_id}",
            "session_id": session_id,
            "name": "Ларёк у остановки",
            "district": "Жилой квартал",
            "unlocked": True,
            "open_cost": Decimal("0.00"),
        },
        {
            "id": f"store_shop_{session_id}",
            "session_id": session_id,
            "name": "Минимаркет «Сосед»",
            "district": "Проспект Мира",
            "unlocked": False,
            "open_cost": Decimal("10000.00"),
        },
        {
            "id": f"store_chain_{session_id}",
            "session_id": session_id,
            "name": "Супермаркет «Сеть №3»",
            "district": "Деловой центр",
            "unlocked": False,
            "open_cost": Decimal("40000.00"),
        },
    ]

    for st in stores_to_create:
        conn.execute(
            """
            INSERT INTO stores (id, session_id, name, district, unlocked, open_cost)
            VALUES (%(id)s, %(session_id)s, %(name)s, %(district)s, %(unlocked)s, %(open_cost)s)
            """,
            st,
        )

    for prod in STARTER_PRODUCTS:
        qty = INITIAL_KIOSK_STOCK.get(prod["id"], 0)
        conn.execute(
            """
            INSERT INTO store_inventory (
                store_id, product_id, quantity, buy_price, sell_price,
                demand_multiplier, adaptation_reason
            )
            VALUES (
                %(store_id)s, %(product_id)s, %(quantity)s, %(buy_price)s, %(sell_price)s,
                1.00, 'Базовый коэффициент 1.00'
            )
            """,
            {
                "store_id": f"store_kiosk_{session_id}",
                "product_id": prod["id"],
                "quantity": qty,
                "buy_price": prod["default_buy_price"],
                "sell_price": prod["default_sell_price"],
            },
        )

    kiosk_id = f"store_kiosk_{session_id}"
    stock_after = get_store_stock_map(conn, kiosk_id)
    stock_before = {product_id: 0 for product_id in stock_after}
    opening_items = [
        {
            "product_id": prod["id"],
            "product_name": prod["name"],
            "quantity": INITIAL_KIOSK_STOCK[prod["id"]],
            "unit_price": Decimal("0.00"),
            "line_total": Decimal("0.00"),
        }
        for prod in STARTER_PRODUCTS
        if INITIAL_KIOSK_STOCK.get(prod["id"], 0) > 0
    ]
    record_operation(
        conn,
        session_id=session_id,
        store_id=kiosk_id,
        day=1,
        op_type="OPENING",
        items=opening_items,
        total_amount=Decimal("0.00"),
        store_cash_before=initial_cash,
        store_cash_after=initial_cash,
        owner_cash_before=Decimal("0.00"),
        owner_cash_after=Decimal("0.00"),
        stock_before=stock_before,
        stock_after=stock_after,
        is_auto=False,
        note="Стартовые остатки ларька. Деньги кассы не меняются: товар уже был на полке.",
    )

    return session_id


def init_database() -> None:
    settings = get_settings()
    with get_connection() as conn:
        if settings.auto_apply_schema and SCHEMA_PATH.exists():
            ddl_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            conn.execute(ddl_sql)

        seed_products(conn)

        existing = conn.execute(
            "SELECT id FROM game_sessions ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if existing is None:
            create_initial_session(conn)