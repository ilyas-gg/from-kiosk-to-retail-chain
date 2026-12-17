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


def _window_bounds(day: int, window_days: int) -> tuple[int, int]:
    window = max(1, window_days)
    return day - window + 1, day


def recompute_product_demand(
    conn: psycopg.Connection[Any],
    *,
    inventory_row: dict[str, Any],
    day: int,
    session_config: dict[str, Any],
) -> dict[str, Any]:
    """Пересчитывает коэффициент по событиям окна. Прошлые операции не трогает."""
    window_days = int(session_config["adaptation_window_days"])
    start_day, end_day = _window_bounds(day, window_days)
    sales_step = mult(session_config["sales_step"])
    batch_size = max(1, int(session_config["sales_batch_size"]))
    penalty = mult(session_config["missed_sale_penalty"])
    min_mult = mult(session_config["min_multiplier"])
    max_mult = mult(session_config["max_multiplier"])

    stats = conn.execute(
        """
        SELECT COALESCE(SUM(sold_qty), 0) AS sold,
               COALESCE(SUM(missed_qty), 0) AS missed,
               COALESCE(SUM(CASE WHEN missed_qty > 0 THEN 1 ELSE 0 END), 0) AS miss_days
        FROM demand_events
        WHERE session_id = %(session_id)s
          AND store_id = %(store_id)s
          AND product_id = %(product_id)s
          AND day BETWEEN %(start_day)s AND %(end_day)s
        """,
        {
            "session_id": inventory_row["session_id"]
            if "session_id" in inventory_row
            else session_config["id"],
            "store_id": inventory_row["store_id"],
            "product_id": inventory_row["product_id"],
            "start_day": start_day,
            "end_day": end_day,
        },
    ).fetchone()
    assert stats is not None

    sold = int(stats["sold"])
    missed = int(stats["missed"])
    miss_days = int(stats["miss_days"])
    steps = sold // batch_size
    growth = mult(sales_step * steps)
    penalty_total = mult(penalty * miss_days)
    raw = Decimal("1.00") + growth - penalty_total
    next_mult = clamp_multiplier(raw, min_mult, max_mult)

    if sold == 0 and miss_days == 0:
        reason = (
            f"Базовый коэффициент 1.00: в окне {window_days} дн. "
            f"(дни {start_day}–{end_day}) нет продаж и дефицита."
        )
    else:
        reason = (
            f"Окно {window_days} дн. ({start_day}–{end_day}): продано {sold} шт. "
            f"→ +{growth} ({steps}×{sales_step} за каждые {batch_size} шт.); "
            f"дней с дефицитом {miss_days} (упущено {missed} шт.) → −{penalty_total}. "
            f"Итог ×{next_mult}. На уже проведённые операции не влияет."
        )

    updated = conn.execute(
        """
        UPDATE store_inventory
        SET demand_multiplier = %(demand_multiplier)s,
            recent_sales_count = %(recent_sales_count)s,
            missed_sales_count = %(missed_sales_count)s,
            adaptation_reason = %(adaptation_reason)s
        WHERE id = %(id)s
        RETURNING *
        """,
        {
            "id": inventory_row["id"],
            "demand_multiplier": next_mult,
            "recent_sales_count": sold,
            "missed_sales_count": missed,
            "adaptation_reason": reason,
        },
    ).fetchone()
    assert updated is not None
    return dict(updated)


def record_demand_and_adapt(
    conn: psycopg.Connection[Any],
    *,
    inventory_row: dict[str, Any],
    day: int,
    sold_qty: int,
    missed_qty: int,
    session_config: dict[str, Any],
) -> dict[str, Any]:
    """Запоминает сигнал дня и сразу обновляет коэффициент для следующих дней."""
    if sold_qty <= 0 and missed_qty <= 0:
        return inventory_row

    session_id = int(session_config["id"])
    conn.execute(
        """
        INSERT INTO demand_events (
            session_id, store_id, product_id, day, sold_qty, missed_qty
        )
        VALUES (
            %(session_id)s, %(store_id)s, %(product_id)s, %(day)s, %(sold_qty)s, %(missed_qty)s
        )
        """,
        {
            "session_id": session_id,
            "store_id": inventory_row["store_id"],
            "product_id": inventory_row["product_id"],
            "day": day,
            "sold_qty": max(0, sold_qty),
            "missed_qty": max(0, missed_qty),
        },
    )
    row = dict(inventory_row)
    row["session_id"] = session_id
    return recompute_product_demand(conn, inventory_row=row, day=day, session_config=session_config)


def reset_adaptation_parameters(
    conn: psycopg.Connection[Any],
    *,
    session_id: int,
) -> int:
    """Сбрасывает коэффициенты. Журнал операций остаётся как был."""
    conn.execute(
        "DELETE FROM demand_events WHERE session_id = %(session_id)s",
        {"session_id": session_id},
    )
    cursor = conn.execute(
        """
        UPDATE store_inventory
        SET demand_multiplier = 1.00,
            recent_sales_count = 0,
            missed_sales_count = 0,
            adaptation_reason = 'Базовый коэффициент 1.00 (коэффициенты сброшены, операции не изменены)'
        WHERE store_id IN (
            SELECT id FROM stores WHERE session_id = %(session_id)s
        )
        """,
        {"session_id": session_id},
    )
    return int(cursor.rowcount or 0)
