from decimal import Decimal
from typing import Any
import psycopg

from app.services.ledger_service import (
    get_store_stock_map,
    money,
    record_operation,
)


def run_automation_rules(
    conn: psycopg.Connection[Any],
    *,
    session: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    session_id = int(session["id"])
    day = int(session["current_day"])
    store_cash = money(session["store_cash"])
    owner_cash = money(session["owner_cash"])

    rules = conn.execute(
        """
        SELECT r.*, p.name AS product_name, inv.quantity, inv.buy_price
        FROM automation_rules r
        JOIN stores s ON s.id = r.store_id
        JOIN products p ON p.id = r.product_id
        JOIN store_inventory inv ON inv.store_id = r.store_id AND inv.product_id = r.product_id
        WHERE r.session_id = %(session_id)s
          AND r.enabled = TRUE
          AND s.unlocked = TRUE
        ORDER BY r.id
        """,
        {"session_id": session_id},
    ).fetchall()

    created_ops: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []

    for rule in rules:
        current_qty = int(rule["quantity"])
        threshold = int(rule["min_stock_threshold"])
        desired_qty = int(rule["order_quantity"])
        buy_price = money(rule["buy_price"])

        if current_qty > threshold or desired_qty <= 0 or buy_price <= Decimal("0.00"):
            continue

        max_affordable_qty = int(store_cash // buy_price)
        actual_qty = min(desired_qty, max_affordable_qty)

        if actual_qty <= 0:
            summary = (
                f"День {day}: пропущен автозаказ «{rule['product_name']}» "
                f"(остаток {current_qty} <= {threshold}). Не хватает денег: нужно от {buy_price}, "
                f"в кассе {store_cash}."
            )
            conn.execute(
                """
                UPDATE automation_rules
                SET last_triggered_day = %(day)s, last_summary = %(summary)s
                WHERE id = %(id)s
                """,
                {"id": rule["id"], "day": day, "summary": summary},
            )
            events.append(
                {
                    "rule_id": rule["id"],
                    "store_id": rule["store_id"],
                    "product_id": rule["product_id"],
                    "status": "SKIPPED_NO_FUNDS",
                    "summary": summary,
                }
            )
            continue

        total_cost = money(buy_price * actual_qty)
        stock_before = get_store_stock_map(conn, rule["store_id"])
        cash_before = store_cash
        store_cash = money(store_cash - total_cost)
        next_qty = current_qty + actual_qty

        conn.execute(
            """
            UPDATE store_inventory
            SET quantity = %(quantity)s
            WHERE store_id = %(store_id)s AND product_id = %(product_id)s
            """,
            {
                "quantity": next_qty,
                "store_id": rule["store_id"],
                "product_id": rule["product_id"],
            },
        )

        stock_after = dict(stock_before)
        stock_after[rule["product_id"]] = next_qty

        is_partial = actual_qty < desired_qty
        note = (
            f"Частичный автозаказ ({actual_qty} из {desired_qty} шт.) из-за остатка средств в кассе"
            if is_partial
            else f"Автозаказ при остатке {current_qty} <= {threshold}"
        )

        op = record_operation(
            conn,
            session_id=session_id,
            store_id=rule["store_id"],
            day=day,
            op_type="AUTO_PURCHASE",
            items=[
                {
                    "product_id": rule["product_id"],
                    "product_name": rule["product_name"],
                    "quantity": actual_qty,
                    "unit_price": buy_price,
                    "line_total": total_cost,
                }
            ],
            total_amount=total_cost,
            store_cash_before=cash_before,
            store_cash_after=store_cash,
            owner_cash_before=owner_cash,
            owner_cash_after=owner_cash,
            stock_before=stock_before,
            stock_after=stock_after,
            is_auto=True,
            note=note,
        )
        created_ops.append(op)

        summary = (
            f"День {day}: автозакуплено «{rule['product_name']}» {actual_qty} шт. "
            f"за {total_cost} (остаток был {current_qty} <= {threshold})."
            + (" Закуплено частично из-за нехватки денег." if is_partial else "")
        )
        conn.execute(
            """
            UPDATE automation_rules
            SET last_triggered_day = %(day)s, last_summary = %(summary)s
            WHERE id = %(id)s
            """,
            {"id": rule["id"], "day": day, "summary": summary},
        )
        events.append(
            {
                "rule_id": rule["id"],
                "store_id": rule["store_id"],
                "product_id": rule["product_id"],
                "status": "PARTIAL" if is_partial else "EXECUTED",
                "summary": summary,
            }
        )

    updated_session = conn.execute(
        """
        UPDATE game_sessions
        SET store_cash = %(store_cash)s, updated_at = NOW()
        WHERE id = %(session_id)s
        RETURNING *
        """,
        {"store_cash": store_cash, "session_id": session_id},
    ).fetchone()
    assert updated_session is not None

    return dict(updated_session), created_ops, events