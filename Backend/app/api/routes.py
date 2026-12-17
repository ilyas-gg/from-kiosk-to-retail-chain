from decimal import Decimal
from typing import Any
import json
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
from app.services.simulation_service import is_product_available_for_stage, simulate_days
from app.services.trade_service import TradeError, purchase_goods, sell_goods

ALLOWED_OP_TYPES = {"OPENING", "PURCHASE", "AUTO_PURCHASE", "SALE", "WITHDRAWAL", "UPGRADE"}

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


def stock_lines_from_snapshot(snapshot: Any, names: dict[str, str]) -> list[dict[str, Any]]:
    if isinstance(snapshot, str):
        snapshot = json.loads(snapshot)
    if not isinstance(snapshot, dict):
        return []
    before = snapshot.get("stock_before") or {}
    after = snapshot.get("stock_after") or {}
    lines: list[dict[str, Any]] = []
    for product_id in sorted(set(before) | set(after)):
        before_qty = int(before.get(product_id, 0))
        after_qty = int(after.get(product_id, 0))
        if before_qty == after_qty:
            continue
        lines.append(
            {
                "product_id": product_id,
                "product_name": names.get(product_id, product_id),
                "before": before_qty,
                "after": after_qty,
            }
        )
    return lines


def operation_filter_sql(
    session_id: int,
    *,
    store_id: str | None,
    op_type: str | None,
    search: str | None,
    day_from: int | None,
    day_to: int | None,
) -> tuple[str, dict[str, Any]]:
    clauses = ["o.session_id = %(session_id)s"]
    params: dict[str, Any] = {"session_id": session_id}
    if store_id:
        clauses.append("o.store_id = %(store_id)s")
        params["store_id"] = store_id
    if op_type:
        clauses.append("o.op_type = %(op_type)s")
        params["op_type"] = op_type
    if day_from is not None:
        clauses.append("o.day >= %(day_from)s")
        params["day_from"] = day_from
    if day_to is not None:
        clauses.append("o.day <= %(day_to)s")
        params["day_to"] = day_to
    if search and search.strip():
        clauses.append(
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
    return " AND ".join(clauses), params


def summarize_operation_sums(sums_by_type: dict[str, Decimal]) -> dict[str, Any]:
    total_revenue = sums_by_type.get("SALE", Decimal("0.00"))
    total_purchases = money(
        sums_by_type.get("PURCHASE", Decimal("0.00"))
        + sums_by_type.get("AUTO_PURCHASE", Decimal("0.00"))
    )
    total_upgrades = sums_by_type.get("UPGRADE", Decimal("0.00"))
    total_withdrawals = sums_by_type.get("WITHDRAWAL", Decimal("0.00"))
    total_expenses = money(total_purchases + total_upgrades)
    return {
        "total_revenue": float(total_revenue),
        "total_purchases": float(total_purchases),
        "total_upgrades": float(total_upgrades),
        "total_withdrawals": float(total_withdrawals),
        "total_expenses": float(total_expenses),
        "net_result": float(money(total_revenue - total_expenses)),
    }


def build_full_state(
    conn: psycopg.Connection[Any],
    *,
    store_id: str | None = None,
    op_type: str | None = None,
    search: str | None = None,
    day_from: int | None = None,
    day_to: int | None = None,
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

    where_sql, params = operation_filter_sql(
        session_id,
        store_id=store_id,
        op_type=op_type,
        search=search,
        day_from=day_from,
        day_to=day_to,
    )
    list_params = {**params, "limit": limit}
    product_names = {str(p["id"]): str(p["name"]) for p in products}
    store_names = {str(st["id"]): str(st["name"]) for st in stores_rows}

    ops_rows = conn.execute(
        f"""
        SELECT o.*
        FROM operations o
        WHERE {where_sql}
        ORDER BY o.day DESC, o.created_at DESC
        LIMIT %(limit)s
        """,
        list_params,
    ).fetchall()

    matched_row = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM operations o WHERE {where_sql}",
        params,
    ).fetchone()
    matched = int(matched_row["cnt"]) if matched_row else 0

    sum_rows = conn.execute(
        f"""
        SELECT o.op_type, COALESCE(SUM(o.total_amount), 0) AS sum_amount
        FROM operations o
        WHERE {where_sql}
        GROUP BY o.op_type
        """,
        params,
    ).fetchall()
    journal_totals = summarize_operation_sums(
        {r["op_type"]: money(r["sum_amount"]) for r in sum_rows}
    )
    filters_active = bool(store_id or op_type or (search and search.strip()) or day_from or day_to)

    operations: list[dict[str, Any]] = []
    for op in ops_rows:
        items_rows = conn.execute(
            "SELECT * FROM operation_items WHERE operation_id = %(op_id)s ORDER BY id",
            {"op_id": op["id"]},
        ).fetchall()
        snapshot = op["snapshot"]
        operations.append(
            {
                **dict(op),
                "store_name": store_names.get(str(op["store_id"]), str(op["store_id"])),
                "total_amount": float(op["total_amount"]),
                "created_at": op["created_at"].isoformat() if op["created_at"] else None,
                "stock_lines": stock_lines_from_snapshot(snapshot, product_names),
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
        sequence_met = str(session["stage"]) == req["from_stage"]
        can_pay = money(session["store_cash"]) >= money(req["upgrade_cost"])
        stages_info.append(
            {
                "stage": target_key,
                "title": req["title"],
                "already_unlocked": already_unlocked,
                "can_upgrade": (not already_unlocked) and sequence_met and cash_ok and sales_ok and can_pay,
                "requirements": {
                    "min_store_cash": float(req["min_store_cash"]),
                    "current_store_cash": float(session["store_cash"]),
                    "cash_met": cash_ok,
                    "min_sales_count": req["min_sales_count"],
                    "current_sales_count": sales_count,
                    "sales_met": sales_ok,
                    "upgrade_cost": float(req["upgrade_cost"]),
                    "sequence_met": sequence_met,
                    "can_pay": can_pay,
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
        "journal": {
            "matched": matched,
            "shown": len(operations),
            "filters_active": filters_active,
            **journal_totals,
            "matches_ledger": (not filters_active)
            and journal_totals["total_revenue"] == reconciliation["total_revenue"]
            and journal_totals["total_purchases"] == reconciliation["total_purchases"]
            and journal_totals["total_upgrades"] == reconciliation["total_upgrades"]
            and journal_totals["total_withdrawals"] == reconciliation["total_withdrawals"],
        },
        "rules": rules,
        "stages": stages_info,
        "reconciliation": reconciliation,
    }


@router.get("/state")
def get_state(
    store_id: str | None = Query(default=None),
    op_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    day_from: int | None = Query(default=None, ge=1),
    day_to: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    if op_type and op_type not in ALLOWED_OP_TYPES:
        raise HTTPException(status_code=400, detail="Неизвестный тип операции")
    if day_from is not None and day_to is not None and day_from > day_to:
        raise HTTPException(status_code=400, detail="Начало периода позже его конца")
    with get_connection() as conn:
        return build_full_state(
            conn,
            store_id=store_id,
            op_type=op_type,
            search=search,
            day_from=day_from,
            day_to=day_to,
            limit=limit,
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
        try:
            op = purchase_goods(
                conn,
                session=session,
                store_id=payload.store_id,
                product_id=payload.product_id,
                quantity=payload.quantity,
            )
        except TradeError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        return {"operation": op, "state": build_full_state(conn)}


@router.post("/operations/sale")
def create_manual_sale(payload: ManualSaleRequest) -> dict[str, Any]:
    with get_connection() as conn:
        session = get_active_session(conn)
        try:
            op = sell_goods(
                conn,
                session=session,
                store_id=payload.store_id,
                product_id=payload.product_id,
                quantity=payload.quantity,
            )
        except TradeError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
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