from decimal import Decimal, ROUND_HALF_UP
from typing import Any
import psycopg

MULT_Q = Decimal("0.01")


def mult(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(MULT_Q, rounding=ROUND_HALF_UP)


def clamp_multiplier(value: Decimal, min_mult: Decimal, max_mult: Decimal) -> Decimal:
    if value < min_mult:
        return mult(min_mult)
    if value > max_mult:
        return mult(max_mult)
    return mult(value)


def apply_sales_signal(
    conn: psycopg.Connection[Any],
    *,
    inventory_row: dict[str, Any],
    sold_qty: int,
    session_config: dict[str, Any],
) -> dict[str, Any]:
    if sold_qty <= 0:
        return inventory_row

    batch_size = int(session_config["sales_batch_size"])
    sales_step = mult(session_config["sales_step"])
    min_mult = mult(session_config["min_multiplier"])
    max_mult = mult(session_config["max_multiplier"])
    window_days = int(session_config["adaptation_window_days"])

    current_mult = mult(inventory_row["demand_multiplier"])
    recent_sales = int(inventory_row["recent_sales_count"]) + sold_qty

    steps = recent_sales // batch_size
    remainder_sales = recent_sales % batch_size

    next_mult = current_mult
    reason = str(inventory_row["adaptation_reason"])

    if steps > 0:
        delta = mult(sales_step * steps)
        next_mult = clamp_multiplier(current_mult + delta, min_mult, max_mult)
        actual_delta = mult(next_mult - current_mult)
        reason = (
            f"Рост спроса +{actual_delta} (за {steps * batch_size} продаж, "
            f"окно {window_days} дн.)"
        )

    updated = conn.execute(
        """
        UPDATE store_inventory
        SET demand_multiplier = %(demand_multiplier)s,
            recent_sales_count = %(recent_sales_count)s,
            adaptation_reason = %(adaptation_reason)s
        WHERE id = %(id)s
        RETURNING *
        """,
        {
            "id": inventory_row["id"],
            "demand_multiplier": next_mult,
            "recent_sales_count": remainder_sales,
            "adaptation_reason": reason,
        },
    ).fetchone()
    assert updated is not None
    return dict(updated)


def apply_missed_sale_signal(
    conn: psycopg.Connection[Any],
    *,
    inventory_row: dict[str, Any],
    missed_qty: int,
    session_config: dict[str, Any],
) -> dict[str, Any]:
    if missed_qty <= 0:
        return inventory_row

    penalty = mult(session_config["missed_sale_penalty"])
    min_mult = mult(session_config["min_multiplier"])
    max_mult = mult(session_config["max_multiplier"])

    current_mult = mult(inventory_row["demand_multiplier"])
    next_missed = int(inventory_row["missed_sales_count"]) + missed_qty
    next_mult = clamp_multiplier(current_mult - penalty, min_mult, max_mult)
    actual_delta = mult(next_mult - current_mult)

    reason = (
        f"Снижение спроса {actual_delta} из-за дефицита при обращении "
        f"(всего упущено: {next_missed} шт.)"
    )

    updated = conn.execute(
        """
        UPDATE store_inventory
        SET demand_multiplier = %(demand_multiplier)s,
            missed_sales_count = %(missed_sales_count)s,
            adaptation_reason = %(adaptation_reason)s
        WHERE id = %(id)s
        RETURNING *
        """,
        {
            "id": inventory_row["id"],
            "demand_multiplier": next_mult,
            "missed_sales_count": next_missed,
            "adaptation_reason": reason,
        },
    ).fetchone()
    assert updated is not None
    return dict(updated)


def reset_adaptation_parameters(
    conn: psycopg.Connection[Any],
    *,
    session_id: int,
) -> int:
    """Сбрасывает коэффициенты и счётчики адаптации к базовым без изменения прошлых операций."""
    cursor = conn.execute(
        """
        UPDATE store_inventory
        SET demand_multiplier = 1.00,
            recent_sales_count = 0,
            missed_sales_count = 0,
            adaptation_reason = 'Базовый коэффициент 1.00 (параметры сброшены)'
        WHERE store_id IN (
            SELECT id FROM stores WHERE session_id = %(session_id)s
        )
        """,
        {"session_id": session_id},
    )
    return int(cursor.rowcount or 0)