from decimal import Decimal
from typing import Any
import uuid
from fastapi import APIRouter, HTTPException, Query
import psycopg

from app.core.db import create_initial_session, get_connection, seed_products
from app.models.schemas import (
    CreateRuleRequest,
    ManualSaleRequest,
    PurchaseRequest,
    SimulateDaysRequest,
    UpdateRuleRequest,
    UpgradeStageRequest,
    WithdrawRequest,
)
from app.services.adaptation_service import reset_adaptation_parameters
from app.services.ledger_service import (
    get_active_session,
    get_store_stock_map,
    money,
    reconcile_ledger,
    record_operation,
)
from app.services.simulation_service import simulate_days

router = APIRouter(prefix="/api", tags=["game"])

STAGE_ORDER = {"kiosk": 1, "shop": 2, "chain": 3}

STAGE_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "shop": {
        "from_stage": "kiosk",
        "min_store_cash": Decimal("12000.00"),
        "min_sales_count": 5,
        "upgrade_cost": Decimal("10000.00"),
        "store_id_prefix": "store_shop_",
        "title": "Переход в формат Магазин",
        "unlocks": [
            "Открывается «Минимаркет «Сосед»»",
            "Доступны товары категорий «Выпечка» и «Молоко/йогурты»",
            "Удобнее масштабировать запасы и правила автозаказа",
        ],
    },
    "chain": {
        "from_stage": "shop",
        "min_store_cash": Decimal("50000.00"),
        "min_sales_count": 15,
        "upgrade_cost": Decimal("40000.00"),
        "store_id_prefix": "store_chain_",
        "title": "Переход в формат Торговая сеть",
        "unlocks": [
            "Открывается «Супермаркет «Сеть №3»»",
            "Доступны товары «Товары для дома и бытхимия»",
            "Единый учёт и фильтрация операций по всем точкам сети",
        ],
    },
}


def build_full_state(
    conn: psycopg.Connection[Any],
    *,
    store_id: str | None = None,
    op_type: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    session = get_active_session(conn)
    session_id = int(session["id"])

    products = [
        {
            **dict(p),
            "default_buy_price": float(p["default_buy_price"]),
            "default_sell_price": float(p["default_sell_price"]),
        }
        for p in conn.execute("SELECT * FROM products ORDER BY unlocked_at_stage, id").fetchall()
    ]

    stores_rows = conn.execute(
        "SELECT * FROM stores WHERE session_id = %(session_id)s ORDER BY open_cost, id",
        {"session_id": session_id},
    ).fetchall()

    stores: list[dict[str, Any]] = []
    for st in stores_rows:
        st_id = str(st["id"])
        inv_rows = conn.execute(
            """
            SELECT inv.*, p.name AS product_name, p.base_demand, p.unlocked_at_stage
            FROM store_inventory inv
            JOIN products p ON p.id = inv.product_id
            WHERE inv.store_id = %(store_id)s
            ORDER BY p.name
            """,
            {"store_id": st_id},
        ).fetchall()
        inventory = [
            {
                **dict(r),
                "buy_price": float(r["buy_price"]),
                "sell_price": float(r["sell_price"]),
                "demand_multiplier": float(r["demand_multiplier"]),
            }
            for r in inv_rows
        ]
        stores.append(
            {
                **dict(st),
                "open_cost": float(st["open_cost"]),
                "inventory": inventory,
            }
        )

    where_clauses = ["o.session_id = %(session_id)s"]
    params: dict[str, Any] = {"session_id": session_id, "limit": limit}

    if store_id:
        where_clauses.append("o.store_id = %(store_id)s")
        params["store_id"] = store_id
    if op_type:
        where_clauses.append("o.op_type = %(op_type)s")
        params["op_type"] = op_type
    if search and search.strip():
        where_clauses.append(
            """
            (
                LOWER(o.id) LIKE %(q)s
                OR LOWER(COALESCE(o.note, '')) LIKE %(q)s
                OR EXISTS (
                    SELECT 1 FROM operation_items oi
                    WHERE oi.operation_id = o.id AND LOWER(oi.product_name) LIKE %(q)s
                )
            )
            """
        )
        params["q"] = f"%{search.strip().lower()}%"

    ops_rows = conn.execute(
        f"""
        SELECT o.*
        FROM operations o
        WHERE {' AND '.join(where_clauses)}
        ORDER BY o.day DESC, o.created_at DESC
        LIMIT %(limit)s
        """,
        params,
    ).fetchall()

    operations: list[dict[str, Any]] = []
    for op in ops_rows:
        items_rows = conn.execute(
            "SELECT * FROM operation_items WHERE operation_id = %(op_id)s ORDER BY id",
            {"op_id": op["id"]},
        ).fetchall()
        operations.append(
            {
                **dict(op),
                "total_amount": float(op["total_amount"]),
                "created_at": op["created_at"].isoformat() if op["created_at"] else None,
                "items": [
                    {
                        **dict(i),
                        "unit_price": float(i["unit_price"]),
                        "line_total": float(i["line_total"]),
                    }
                    for i in items_rows
                ],
            }
        )

    rules = [
        dict(r)
        for r in conn.execute(
            """
            SELECT r.*, p.name AS product_name, s.name AS store_name
            FROM automation_rules r
            JOIN products p ON p.id = r.product_id
            JOIN stores s ON s.id = r.store_id
            WHERE r.session_id = %(session_id)s
            ORDER BY r.id
            """,
            {"session_id": session_id},
        ).fetchall()
    ]

    sales_count_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM operations WHERE session_id = %(session_id)s AND op_type = 'SALE'",
        {"session_id": session_id},
    ).fetchone()
    sales_count = int(sales_count_row["cnt"]) if sales_count_row else 0

    reconciliation = reconcile_ledger(conn, session_id)

    stages_info = []
    for target_key, req in STAGE_REQUIREMENTS.items():
        cash_ok = money(session["store_cash"]) >= req["min_store_cash"]
        sales_ok = sales_count >= req["min_sales_count"]
        already_unlocked = STAGE_ORDER.get(str(session["stage"]), 1) >= STAGE_ORDER[target_key]
        stages_info.append(
            {
                "stage": target_key,
                "title": req["title"],
                "already_unlocked": already_unlocked,
                "can_upgrade": (not already_unlocked) and cash_ok and sales_ok,
                "requirements": {
                    "min_store_cash": float(req["min_store_cash"]),
                    "current_store_cash": float(session["store_cash"]),
                    "cash_met": cash_ok,
                    "min_sales_count": req["min_sales_count"],
                    "current_sales_count": sales_count,
                    "sales_met": sales_ok,
                    "upgrade_cost": float(req["upgrade_cost"]),
                },
                "unlocks": req["unlocks"],
            }
        )

    return {
        "session": {
            "id": session_id,
            "current_day": int(session["current_day"]),
            "stage": str(session["stage"]),
            "initial_store_cash": float(session["initial_store_cash"]),
            "store_cash": float(session["store_cash"]),
            "owner_cash": float(session["owner_cash"]),
            "sales_count": sales_count,
            "adaptation_config": {
                "window_days": int(session["adaptation_window_days"]),
                "sales_step": float(session["sales_step"]),
                "sales_batch_size": int(session["sales_batch_size"]),
                "missed_sale_penalty": float(session["missed_sale_penalty"]),
                "min_multiplier": float(session["min_multiplier"]),
                "max_multiplier": float(session["max_multiplier"]),
            },
        },
        "products": products,
        "stores": stores,
        "operations": operations,
        "rules": rules,
        "stages": stages_info,
        "reconciliation": reconciliation,
    }


@router.get("/state")
def get_state(
    store_id: str | None = Query(default=None),
    op_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    with get_connection() as conn:
        return build_full_state(
            conn, store_id=store_id, op_type=op_type, search=search, limit=limit
        )


@router.get("/reconciliation")
def get_reconciliation() -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        return reconcile_ledger(conn, int(session["id"]))


@router.post("/operations/purchase")
def create_purchase(payload: PurchaseRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])
        store_cash = money(session["store_cash"])
        owner_cash = money(session["owner_cash"])

        inv = conn.execute(
            """
            SELECT inv.*, p.name AS product_name, s.unlocked
            FROM store_inventory inv
            JOIN products p ON p.id = inv.product_id
            JOIN stores s ON s.id = inv.store_id
            WHERE inv.store_id = %(store_id)s
              AND inv.product_id = %(product_id)s
              AND s.session_id = %(session_id)s
            """,
            {
                "store_id": payload.store_id,
                "product_id": payload.product_id,
                "session_id": session_id,
            },
        ).fetchone()

        if inv is None or not inv["unlocked"]:
            raise HTTPException(status_code=404, detail="Магазин или товар недоступен")

        buy_price = money(inv["buy_price"])
        total_cost = money(buy_price * payload.quantity)

        if store_cash < total_cost:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Недостаточно средств в кассе магазина для закупки: нужно {total_cost}, "
                    f"доступно {store_cash}. Уменьшите партию или пополните баланс продажами."
                ),
            )

        stock_before = get_store_stock_map(conn, payload.store_id)
        next_qty = int(inv["quantity"]) + payload.quantity
        stock_after = dict(stock_before)
        stock_after[payload.product_id] = next_qty

        next_store_cash = money(store_cash - total_cost)

        conn.execute(
            """
            UPDATE store_inventory
            SET quantity = %(quantity)s
            WHERE id = %(id)s
            """,
            {"quantity": next_qty, "id": inv["id"]},
        )
        conn.execute(
            """
            UPDATE game_sessions
            SET store_cash = %(store_cash)s, updated_at = NOW()
            WHERE id = %(session_id)s
            """,
            {"store_cash": next_store_cash, "session_id": session_id},
        )

        op = record_operation(
            conn,
            session_id=session_id,
            store_id=payload.store_id,
            day=int(session["current_day"]),
            op_type="PURCHASE",
            items=[
                {
                    "product_id": payload.product_id,
                    "product_name": inv["product_name"],
                    "quantity": payload.quantity,
                    "unit_price": buy_price,
                    "line_total": total_cost,
                }
            ],
            total_amount=total_cost,
            store_cash_before=store_cash,
            store_cash_after=next_store_cash,
            owner_cash_before=owner_cash,
            owner_cash_after=owner_cash,
            stock_before=stock_before,
            stock_after=stock_after,
            is_auto=False,
            note="Ручная закупка партии у поставщика",
        )

        return {"operation": op, "state": build_full_state(conn)}


@router.post("/operations/sale")
def create_manual_sale(payload: ManualSaleRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])
        store_cash = money(session["store_cash"])
        owner_cash = money(session["owner_cash"])

        inv = conn.execute(
            """
            SELECT inv.*, p.name AS product_name, s.unlocked
            FROM store_inventory inv
            JOIN products p ON p.id = inv.product_id
            JOIN stores s ON s.id = inv.store_id
            WHERE inv.store_id = %(store_id)s
              AND inv.product_id = %(product_id)s
              AND s.session_id = %(session_id)s
            """,
            {
                "store_id": payload.store_id,
                "product_id": payload.product_id,
                "session_id": session_id,
            },
        ).fetchone()

        if inv is None or not inv["unlocked"]:
            raise HTTPException(status_code=404, detail="Магазин или товар недоступен")

        current_qty = int(inv["quantity"])
        if current_qty < payload.quantity:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Нельзя продать {payload.quantity} шт. «{inv['product_name']}»: "
                    f"на остатке всего {current_qty} шт."
                ),
            )

        sell_price = money(inv["sell_price"])
        total_revenue = money(sell_price * payload.quantity)
        stock_before = get_store_stock_map(conn, payload.store_id)
        next_qty = current_qty - payload.quantity
        stock_after = dict(stock_before)
        stock_after[payload.product_id] = next_qty
        next_store_cash = money(store_cash + total_revenue)

        conn.execute(
            "UPDATE store_inventory SET quantity = %(quantity)s WHERE id = %(id)s",
            {"quantity": next_qty, "id": inv["id"]},
        )
        conn.execute(
            """
            UPDATE game_sessions
            SET store_cash = %(store_cash)s, updated_at = NOW()
            WHERE id = %(session_id)s
            """,
            {"store_cash": next_store_cash, "session_id": session_id},
        )

        op = record_operation(
            conn,
            session_id=session_id,
            store_id=payload.store_id,
            day=int(session["current_day"]),
            op_type="SALE",
            items=[
                {
                    "product_id": payload.product_id,
                    "product_name": inv["product_name"],
                    "quantity": payload.quantity,
                    "unit_price": sell_price,
                    "line_total": total_revenue,
                }
            ],
            total_amount=total_revenue,
            store_cash_before=store_cash,
            store_cash_after=next_store_cash,
            owner_cash_before=owner_cash,
            owner_cash_after=owner_cash,
            stock_before=stock_before,
            stock_after=stock_after,
            is_auto=False,
            note="Ручная продажа покупателю",
        )

        return {"operation": op, "state": build_full_state(conn)}


@router.post("/operations/withdraw")
def withdraw_to_owner(payload: WithdrawRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])
        store_cash = money(session["store_cash"])
        owner_cash = money(session["owner_cash"])
        amount = money(payload.amount)

        if amount > store_cash:
            raise HTTPException(
                status_code=400,
                detail=f"Нельзя вывести {amount}: в кассе магазина доступно {store_cash}.",
            )

        primary_store = conn.execute(
            """
            SELECT id FROM stores
            WHERE session_id = %(session_id)s AND unlocked = TRUE
            ORDER BY open_cost, id LIMIT 1
            """,
            {"session_id": session_id},
        ).fetchone()
        store_id = str(primary_store["id"]) if primary_store else f"store_kiosk_{session_id}"

        stock_map = get_store_stock_map(conn, store_id)
        next_store_cash = money(store_cash - amount)
        next_owner_cash = money(owner_cash + amount)

        conn.execute(
            """
            UPDATE game_sessions
            SET store_cash = %(store_cash)s,
                owner_cash = %(owner_cash)s,
                updated_at = NOW()
            WHERE id = %(session_id)s
            """,
            {
                "store_cash": next_store_cash,
                "owner_cash": next_owner_cash,
                "session_id": session_id,
            },
        )

        op = record_operation(
            conn,
            session_id=session_id,
            store_id=store_id,
            day=int(session["current_day"]),
            op_type="WITHDRAWAL",
            items=[],
            total_amount=amount,
            store_cash_before=store_cash,
            store_cash_after=next_store_cash,
            owner_cash_before=owner_cash,
            owner_cash_after=next_owner_cash,
            stock_before=stock_map,
            stock_after=dict(stock_map),
            is_auto=False,
            note=payload.note or "Вывод средств владельцу (не входит в расходы бизнеса)",
        )

        return {"operation": op, "state": build_full_state(conn)}


@router.post("/stage/upgrade")
def upgrade_stage(payload: UpgradeStageRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])
        current_stage = str(session["stage"])
        target = payload.target_stage

        req = STAGE_REQUIREMENTS.get(target)
        if not req:
            raise HTTPException(status_code=400, detail="Неизвестный целевой этап")

        if STAGE_ORDER.get(current_stage, 1) >= STAGE_ORDER[target]:
            raise HTTPException(status_code=400, detail="Этот этап уже открыт")

        if current_stage != req["from_stage"]:
            raise HTTPException(
                status_code=400,
                detail=f"Нельзя перейти на этап «{target}» с этапа «{current_stage}»",
            )

        store_cash = money(session["store_cash"])
        owner_cash = money(session["owner_cash"])
        upgrade_cost = money(req["upgrade_cost"])

        sales_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM operations WHERE session_id = %(session_id)s AND op_type = 'SALE'",
            {"session_id": session_id},
        ).fetchone()
        sales_count = int(sales_row["cnt"]) if sales_row else 0

        if store_cash < req["min_store_cash"] or sales_count < req["min_sales_count"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Не выполнены условия перехода: нужно минимум {req['min_store_cash']} в кассе "
                    f"(сейчас {store_cash}) и {req['min_sales_count']} продаж (сейчас {sales_count})."
                ),
            )

        if store_cash < upgrade_cost:
            raise HTTPException(
                status_code=400,
                detail=f"Недостаточно средств на оплату расширения ({upgrade_cost}). Доступно: {store_cash}.",
            )

        target_store = conn.execute(
            """
            SELECT * FROM stores
            WHERE session_id = %(session_id)s AND id LIKE %(prefix)s
            LIMIT 1
            """,
            {"session_id": session_id, "prefix": f"{req['store_id_prefix']}%"},
        ).fetchone()
        if target_store is None:
            raise HTTPException(status_code=404, detail="Целевая торговая точка не найдена")

        target_store_id = str(target_store["id"])
        stock_before = get_store_stock_map(conn, target_store_id)

        conn.execute(
            "UPDATE stores SET unlocked = TRUE WHERE id = %(id)s",
            {"id": target_store_id},
        )

        # Заполняем полки новой точки всеми доступными к этому этапу товарами с нулевым остатком
        products = conn.execute("SELECT * FROM products").fetchall()
        for prod in products:
            exists = conn.execute(
                """
                SELECT id FROM store_inventory
                WHERE store_id = %(store_id)s AND product_id = %(product_id)s
                """,
                {"store_id": target_store_id, "product_id": prod["id"]},
            ).fetchone()
            if exists is None:
                conn.execute(
                    """
                    INSERT INTO store_inventory (
                        store_id, product_id, quantity, buy_price, sell_price,
                        demand_multiplier, adaptation_reason
                    )
                    VALUES (
                        %(store_id)s, %(product_id)s, 0, %(buy_price)s, %(sell_price)s,
                        1.00, 'Базовый коэффициент 1.00'
                    )
                    """,
                    {
                        "store_id": target_store_id,
                        "product_id": prod["id"],
                        "buy_price": prod["default_buy_price"],
                        "sell_price": prod["default_sell_price"],
                    },
                )

        stock_after = get_store_stock_map(conn, target_store_id)
        next_store_cash = money(store_cash - upgrade_cost)

        conn.execute(
            """
            UPDATE game_sessions
            SET stage = %(stage)s,
                store_cash = %(store_cash)s,
                updated_at = NOW()
            WHERE id = %(session_id)s
            """,
            {
                "stage": target,
                "store_cash": next_store_cash,
                "session_id": session_id,
            },
        )

        op = record_operation(
            conn,
            session_id=session_id,
            store_id=target_store_id,
            day=int(session["current_day"]),
            op_type="UPGRADE",
            items=[],
            total_amount=upgrade_cost,
            store_cash_before=store_cash,
            store_cash_after=next_store_cash,
            owner_cash_before=owner_cash,
            owner_cash_after=owner_cash,
            stock_before=stock_before,
            stock_after=stock_after,
            is_auto=False,
            note=f"{req['title']}: открыта точка «{target_store['name']}»",
        )

        return {"operation": op, "state": build_full_state(conn)}


@router.post("/simulation/run")
def run_simulation(payload: SimulateDaysRequest) -> dict[str, Any]:
    with get_connection() as conn:
        try:
            sim_result = simulate_days(conn, days=payload.days, seed=payload.seed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"simulation": sim_result, "state": build_full_state(conn)}


@router.post("/automation/rules")
def create_automation_rule(payload: CreateRuleRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])

        inv = conn.execute(
            """
            SELECT inv.id FROM store_inventory inv
            JOIN stores s ON s.id = inv.store_id
            WHERE inv.store_id = %(store_id)s
              AND inv.product_id = %(product_id)s
              AND s.session_id = %(session_id)s
            """,
            {
                "store_id": payload.store_id,
                "product_id": payload.product_id,
                "session_id": session_id,
            },
        ).fetchone()
        if inv is None:
            raise HTTPException(status_code=404, detail="Товар в указанном магазине не найден")

        rule_id = f"rule_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO automation_rules (
                id, session_id, store_id, product_id,
                min_stock_threshold, order_quantity, enabled
            )
            VALUES (
                %(id)s, %(session_id)s, %(store_id)s, %(product_id)s,
                %(min_stock_threshold)s, %(order_quantity)s, %(enabled)s
            )
            """,
            {
                "id": rule_id,
                "session_id": session_id,
                "store_id": payload.store_id,
                "product_id": payload.product_id,
                "min_stock_threshold": payload.min_stock_threshold,
                "order_quantity": payload.order_quantity,
                "enabled": payload.enabled,
            },
        )
        return {"rule_id": rule_id, "state": build_full_state(conn)}


@router.patch("/automation/rules/{rule_id}")
def update_automation_rule(rule_id: str, payload: UpdateRuleRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])

        existing = conn.execute(
            "SELECT * FROM automation_rules WHERE id = %(id)s AND session_id = %(session_id)s",
            {"id": rule_id, "session_id": session_id},
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Правило автоматизации не найдено")

        next_threshold = (
            payload.min_stock_threshold
            if payload.min_stock_threshold is not None
            else int(existing["min_stock_threshold"])
        )
        next_qty = (
            payload.order_quantity
            if payload.order_quantity is not None
            else int(existing["order_quantity"])
        )
        next_enabled = (
            payload.enabled if payload.enabled is not None else bool(existing["enabled"])
        )

        conn.execute(
            """
            UPDATE automation_rules
            SET min_stock_threshold = %(min_stock_threshold)s,
                order_quantity = %(order_quantity)s,
                enabled = %(enabled)s
            WHERE id = %(id)s
            """,
            {
                "id": rule_id,
                "min_stock_threshold": next_threshold,
                "order_quantity": next_qty,
                "enabled": next_enabled,
            },
        )
        return {"state": build_full_state(conn)}


@router.post("/adaptation/reset")
def reset_adaptation() -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        session_id = int(session["id"])
        updated_rows = reset_adaptation_parameters(conn, session_id=session_id)
        return {"updated_items": updated_rows, "state": build_full_state(conn)}


@router.post("/reset")
def reset_game() -> dict[str, Any]:
    with get_connection() as conn:
        seed_products(conn)
        conn.execute("DELETE FROM game_sessions")
        new_session_id = create_initial_session(conn)
        return {"session_id": new_session_id, "state": build_full_state(conn)}