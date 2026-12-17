from typing import Any
import psycopg

from app.services.adaptation_service import record_demand_and_adapt
from app.services.ledger_service import get_store_stock_map, money, record_operation
from app.services.simulation_service import is_product_available_for_stage

STAGE_LABELS = {
    "kiosk": "Ларёк",
    "shop": "Магазин",
    "chain": "Торговая сеть",
}


class TradeError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _load_inventory(
    conn: psycopg.Connection[Any],
    *,
    session_id: int,
    store_id: str,
    product_id: str,
) -> dict[str, Any]:
    inv = conn.execute(
        """
        SELECT inv.*, p.name AS product_name, p.unlocked_at_stage, s.unlocked
        FROM store_inventory inv
        JOIN products p ON p.id = inv.product_id
        JOIN stores s ON s.id = inv.store_id
        WHERE inv.store_id = %(store_id)s
          AND inv.product_id = %(product_id)s
          AND s.session_id = %(session_id)s
        """,
        {
            "store_id": store_id,
            "product_id": product_id,
            "session_id": session_id,
        },
    ).fetchone()
    if inv is None or not inv["unlocked"]:
        raise TradeError("Магазин или товар недоступен", status=404)
    return dict(inv)


def _ensure_stage_allows(inv: dict[str, Any], session_stage: str) -> None:
    product_stage = str(inv["unlocked_at_stage"])
    if is_product_available_for_stage(product_stage, session_stage):
        return
    raise TradeError(
        f"«{inv['product_name']}» недоступен на этапе «{STAGE_LABELS.get(session_stage, session_stage)}». "
        f"Он откроется на этапе «{STAGE_LABELS.get(product_stage, product_stage)}»."
    )


def purchase_goods(
    conn: psycopg.Connection[Any],
    *,
    session: dict[str, Any],
    store_id: str,
    product_id: str,
    quantity: int,
) -> dict[str, Any]:
    session_id = int(session["id"])
    store_cash = money(session["store_cash"])
    owner_cash = money(session["owner_cash"])
    inv = _load_inventory(conn, session_id=session_id, store_id=store_id, product_id=product_id)
    _ensure_stage_allows(inv, str(session["stage"]))

    buy_price = money(inv["buy_price"])
    total_cost = money(buy_price * quantity)
    if store_cash < total_cost:
        raise TradeError(
            f"Недостаточно средств в кассе магазина для закупки: нужно {total_cost}, "
            f"доступно {store_cash}. Уменьшите партию или пополните баланс продажами."
        )

    stock_before = get_store_stock_map(conn, store_id)
    next_qty = int(inv["quantity"]) + quantity
    stock_after = dict(stock_before)
    stock_after[product_id] = next_qty
    next_store_cash = money(store_cash - total_cost)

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
    return record_operation(
        conn,
        session_id=session_id,
        store_id=store_id,
        day=int(session["current_day"]),
        op_type="PURCHASE",
        items=[
            {
                "product_id": product_id,
                "product_name": inv["product_name"],
                "quantity": quantity,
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


def sell_goods(
    conn: psycopg.Connection[Any],
    *,
    session: dict[str, Any],
    store_id: str,
    product_id: str,
    quantity: int,
) -> dict[str, Any]:
    session_id = int(session["id"])
    store_cash = money(session["store_cash"])
    owner_cash = money(session["owner_cash"])
    inv = _load_inventory(conn, session_id=session_id, store_id=store_id, product_id=product_id)
    _ensure_stage_allows(inv, str(session["stage"]))

    current_qty = int(inv["quantity"])
    if current_qty < quantity:
        raise TradeError(
            f"Нельзя продать {quantity} шт. «{inv['product_name']}»: на остатке всего {current_qty} шт."
        )

    sell_price = money(inv["sell_price"])
    total_revenue = money(sell_price * quantity)
    stock_before = get_store_stock_map(conn, store_id)
    next_qty = current_qty - quantity
    stock_after = dict(stock_before)
    stock_after[product_id] = next_qty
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

    inv["quantity"] = next_qty
    record_demand_and_adapt(
        conn,
        inventory_row=inv,
        day=int(session["current_day"]),
        sold_qty=quantity,
        missed_qty=0,
        session_config=session,
    )

    return record_operation(
        conn,
        session_id=session_id,
        store_id=store_id,
        day=int(session["current_day"]),
        op_type="SALE",
        items=[
            {
                "product_id": product_id,
                "product_name": inv["product_name"],
                "quantity": quantity,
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
