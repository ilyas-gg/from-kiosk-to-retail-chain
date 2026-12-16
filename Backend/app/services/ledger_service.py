from decimal import Decimal, ROUND_HALF_UP
from typing import Any
import uuid
import json
import psycopg

MONEY_Q = Decimal("0.01")


def money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(MONEY_Q, rounding=ROUND_HALF_UP)


def get_active_session(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM game_sessions ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise ValueError("Активная игровая сессия не найдена")
    return dict(row)


def get_store_stock_map(conn: psycopg.Connection[Any], store_id: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT product_id, quantity FROM store_inventory WHERE store_id = %(store_id)s",
        {"store_id": store_id},
    ).fetchall()
    return {r["product_id"]: int(r["quantity"]) for r in rows}


def record_operation(
    conn: psycopg.Connection[Any],
    *,
    session_id: int,
    store_id: str,
    day: int,
    op_type: str,
    items: list[dict[str, Any]],
    total_amount: Decimal,
    store_cash_before: Decimal,
    store_cash_after: Decimal,
    owner_cash_before: Decimal,
    owner_cash_after: Decimal,
    stock_before: dict[str, int],
    stock_after: dict[str, int],
    is_auto: bool = False,
    note: str | None = None,
) -> dict[str, Any]:
    op_id = f"op_{uuid.uuid4().hex[:12]}"
    snapshot = {
        "store_cash_before": str(money(store_cash_before)),
        "store_cash_after": str(money(store_cash_after)),
        "owner_cash_before": str(money(owner_cash_before)),
        "owner_cash_after": str(money(owner_cash_after)),
        "stock_before": stock_before,
        "stock_after": stock_after,
    }

    op_row = conn.execute(
        """
        INSERT INTO operations (
            id, session_id, store_id, day, op_type, is_auto, note, total_amount, snapshot
        )
        VALUES (
            %(id)s, %(session_id)s, %(store_id)s, %(day)s, %(op_type)s,
            %(is_auto)s, %(note)s, %(total_amount)s, %(snapshot)s::jsonb
        )
        RETURNING *
        """,
        {
            "id": op_id,
            "session_id": session_id,
            "store_id": store_id,
            "day": day,
            "op_type": op_type,
            "is_auto": is_auto,
            "note": note,
            "total_amount": money(total_amount),
            "snapshot": json.dumps(snapshot, ensure_ascii=False),
        },
    ).fetchone()
    assert op_row is not None

    saved_items: list[dict[str, Any]] = []
    for item in items:
        qty = int(item["quantity"])
        unit_price = money(item["unit_price"])
        line_total = money(unit_price * qty)
        conn.execute(
            """
            INSERT INTO operation_items (
                operation_id, product_id, product_name, quantity, unit_price, line_total
            )
            VALUES (
                %(operation_id)s, %(product_id)s, %(product_name)s,
                %(quantity)s, %(unit_price)s, %(line_total)s
            )
            """,
            {
                "operation_id": op_id,
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "quantity": qty,
                "unit_price": unit_price,
                "line_total": line_total,
            },
        )
        saved_items.append(
            {
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "quantity": qty,
                "unit_price": float(unit_price),
                "line_total": float(line_total),
            }
        )

    result = dict(op_row)
    result["total_amount"] = float(result["total_amount"])
    result["snapshot"] = snapshot
    result["items"] = saved_items
    return result


def reconcile_ledger(conn: psycopg.Connection[Any], session_id: int) -> dict[str, Any]:
    session = conn.execute(
        "SELECT * FROM game_sessions WHERE id = %(session_id)s",
        {"session_id": session_id},
    ).fetchone()
    if session is None:
        raise ValueError("Сессия не найдена")

    rows = conn.execute(
        """
        SELECT op_type, COALESCE(SUM(total_amount), 0) AS sum_amount
        FROM operations
        WHERE session_id = %(session_id)s
        GROUP BY op_type
        """,
        {"session_id": session_id},
    ).fetchall()

    sums_by_type: dict[str, Decimal] = {r["op_type"]: money(r["sum_amount"]) for r in rows}

    total_revenue = sums_by_type.get("SALE", Decimal("0.00"))
    total_purchases = money(
        sums_by_type.get("PURCHASE", Decimal("0.00"))
        + sums_by_type.get("AUTO_PURCHASE", Decimal("0.00"))
    )
    total_upgrades = sums_by_type.get("UPGRADE", Decimal("0.00"))
    total_withdrawals = sums_by_type.get("WITHDRAWAL", Decimal("0.00"))

    # Расходы бизнеса включают закупки и расходы на расширение,
    # но НЕ включают вывод средств владельцу (WITHDRAWAL).
    total_expenses = money(total_purchases + total_upgrades)
    net_profit = money(total_revenue - total_expenses)

    initial_cash = money(session["initial_store_cash"])
    expected_store_cash = money(
        initial_cash + total_revenue - total_purchases - total_upgrades - total_withdrawals
    )
    expected_owner_cash = money(total_withdrawals)

    actual_store_cash = money(session["store_cash"])
    actual_owner_cash = money(session["owner_cash"])

    store_cash_diff = money(actual_store_cash - expected_store_cash)
    owner_cash_diff = money(actual_owner_cash - expected_owner_cash)

    return {
        "session_id": session_id,
        "initial_store_cash": float(initial_cash),
        "total_revenue": float(total_revenue),
        "total_purchases": float(total_purchases),
        "total_upgrades": float(total_upgrades),
        "total_expenses": float(total_expenses),
        "total_withdrawals": float(total_withdrawals),
        "net_profit": float(net_profit),
        "expected_store_cash": float(expected_store_cash),
        "actual_store_cash": float(actual_store_cash),
        "store_cash_diff": float(store_cash_diff),
        "expected_owner_cash": float(expected_owner_cash),
        "actual_owner_cash": float(actual_owner_cash),
        "owner_cash_diff": float(owner_cash_diff),
        "is_balanced": store_cash_diff == Decimal("0.00") and owner_cash_diff == Decimal("0.00"),
        "expense_formula": "Расходы = Закупки (ручные и авто) + Расходы на расширение. Вывод владельцу учитывается отдельно и не занижает прибыль магазина.",
    }