from decimal import Decimal
import random
from typing import Any
import psycopg

from app.services.adaptation_service import (
    mult,
    recompute_product_demand,
    record_demand_and_adapt,
)
from app.services.automation_service import run_automation_rules
from app.services.ledger_service import (
    get_active_session,
    get_store_stock_map,
    money,
    record_operation,
)

STAGE_RANK: dict[str, int] = {
    "kiosk": 1,
    "shop": 2,
    "chain": 3,
}


def is_product_available_for_stage(unlocked_at_stage: str, current_stage: str) -> bool:
    return STAGE_RANK.get(current_stage, 1) >= STAGE_RANK.get(unlocked_at_stage, 1)


def simulate_days(
    conn: psycopg.Connection[Any],
    *,
    days: int = 1,
    seed: int | None = None,
) -> dict[str, Any]:
    if days < 1 or days > 30:
        raise ValueError("Количество дней для симуляции должно быть от 1 до 30")

    rng = random.Random(seed)
    session = get_active_session(conn)
    session_id = int(session["id"])

    all_operations: list[dict[str, Any]] = []
    automation_events: list[dict[str, Any]] = []
    missed_demand_total = 0

    for _ in range(days):
        session, auto_ops, auto_ev = run_automation_rules(conn, session=session)
        all_operations.extend(auto_ops)
        automation_events.extend(auto_ev)

        current_day = int(session["current_day"])
        current_stage = str(session["stage"])
        store_cash = money(session["store_cash"])
        owner_cash = money(session["owner_cash"])

        unlocked_stores = conn.execute(
            """
            SELECT * FROM stores
            WHERE session_id = %(session_id)s AND unlocked = TRUE
            ORDER BY id
            """,
            {"session_id": session_id},
        ).fetchall()

        for store in unlocked_stores:
            store_id = str(store["id"])
            stock_before = get_store_stock_map(conn, store_id)
            stock_after = dict(stock_before)

            inv_rows = conn.execute(
                """
                SELECT inv.*, p.name AS product_name, p.base_demand, p.unlocked_at_stage
                FROM store_inventory inv
                JOIN products p ON p.id = inv.product_id
                WHERE inv.store_id = %(store_id)s
                ORDER BY p.id
                """,
                {"store_id": store_id},
            ).fetchall()

            sold_items: list[dict[str, Any]] = []
            day_revenue = Decimal("0.00")

            for inv in inv_rows:
                if not is_product_available_for_stage(str(inv["unlocked_at_stage"]), current_stage):
                    continue

                # Утром окно сдвигается: вчерашние сигналы ещё влияют, сегодняшних ещё нет.
                inv_state = recompute_product_demand(
                    conn,
                    inventory_row=dict(inv),
                    day=current_day,
                    session_config=session,
                )

                base_demand = int(inv_state["base_demand"])
                demand_mult = mult(inv_state["demand_multiplier"])
                # Небольшой случайный разброс потока покупателей вокруг адаптированного спроса
                jitter = Decimal(str(rng.uniform(0.7, 1.3)))
                raw_desired = Decimal(base_demand) * demand_mult * jitter
                desired_qty = max(1, int(raw_desired.quantize(Decimal("1"))))

                current_qty = int(inv_state["quantity"])
                sold_qty = min(current_qty, desired_qty)
                missed_qty = max(0, desired_qty - sold_qty)
                missed_demand_total += missed_qty

                if sold_qty > 0:
                    sell_price = money(inv_state["sell_price"])
                    line_total = money(sell_price * sold_qty)
                    day_revenue = money(day_revenue + line_total)
                    next_qty = current_qty - sold_qty

                    conn.execute(
                        """
                        UPDATE store_inventory
                        SET quantity = %(quantity)s
                        WHERE id = %(id)s
                        """,
                        {"quantity": next_qty, "id": inv_state["id"]},
                    )
                    stock_after[inv_state["product_id"]] = next_qty
                    inv_state["quantity"] = next_qty

                    sold_items.append(
                        {
                            "product_id": inv_state["product_id"],
                            "product_name": inv_state["product_name"],
                            "quantity": sold_qty,
                            "unit_price": sell_price,
                            "line_total": line_total,
                        }
                    )

                # Коэффициент после этого вызова изменит спрос следующих дней, не этот чек.
                record_demand_and_adapt(
                    conn,
                    inventory_row=inv_state,
                    day=current_day,
                    sold_qty=sold_qty,
                    missed_qty=missed_qty,
                    session_config=session,
                )

            if sold_items and day_revenue > Decimal("0.00"):
                cash_before = store_cash
                store_cash = money(store_cash + day_revenue)

                op = record_operation(
                    conn,
                    session_id=session_id,
                    store_id=store_id,
                    day=current_day,
                    op_type="SALE",
                    items=sold_items,
                    total_amount=day_revenue,
                    store_cash_before=cash_before,
                    store_cash_after=store_cash,
                    owner_cash_before=owner_cash,
                    owner_cash_after=owner_cash,
                    stock_before=stock_before,
                    stock_after=stock_after,
                    is_auto=True,
                    note=f"Поток продаж за игровой день #{current_day} ({store['name']})",
                )
                all_operations.append(op)

        next_day = current_day + 1
        updated = conn.execute(
            """
            UPDATE game_sessions
            SET current_day = %(next_day)s,
                store_cash = %(store_cash)s,
                updated_at = NOW()
            WHERE id = %(session_id)s
            RETURNING *
            """,
            {
                "next_day": next_day,
                "store_cash": store_cash,
                "session_id": session_id,
            },
        ).fetchone()
        assert updated is not None
        session = dict(updated)

    return {
        "days_simulated": days,
        "current_day": int(session["current_day"]),
        "store_cash": float(session["store_cash"]),
        "operations_created": len(all_operations),
        "missed_demand_units": missed_demand_total,
        "automation_events": automation_events,
        "operations": all_operations,
    }