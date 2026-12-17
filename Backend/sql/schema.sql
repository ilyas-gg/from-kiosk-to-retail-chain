CREATE TABLE IF NOT EXISTS game_sessions (
    id SERIAL PRIMARY KEY,
    current_day INTEGER NOT NULL DEFAULT 1 CHECK (current_day >= 1),
    stage VARCHAR(16) NOT NULL DEFAULT 'kiosk' CHECK (stage IN ('kiosk', 'shop', 'chain')),
    initial_store_cash NUMERIC(12, 2) NOT NULL DEFAULT 10000.00 CHECK (initial_store_cash >= 0),
    store_cash NUMERIC(12, 2) NOT NULL DEFAULT 10000.00 CHECK (store_cash >= 0),
    owner_cash NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (owner_cash >= 0),
    adaptation_window_days INTEGER NOT NULL DEFAULT 7,
    sales_step NUMERIC(6, 2) NOT NULL DEFAULT 0.05,
    sales_batch_size INTEGER NOT NULL DEFAULT 5,
    missed_sale_penalty NUMERIC(6, 2) NOT NULL DEFAULT 0.10,
    min_multiplier NUMERIC(6, 2) NOT NULL DEFAULT 0.50,
    max_multiplier NUMERIC(6, 2) NOT NULL DEFAULT 2.00,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS products (
    id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    default_buy_price NUMERIC(10, 2) NOT NULL CHECK (default_buy_price > 0),
    default_sell_price NUMERIC(10, 2) NOT NULL CHECK (default_sell_price > 0),
    base_demand INTEGER NOT NULL CHECK (base_demand > 0),
    unlocked_at_stage VARCHAR(16) NOT NULL CHECK (unlocked_at_stage IN ('kiosk', 'shop', 'chain'))
);

CREATE TABLE IF NOT EXISTS stores (
    id VARCHAR(64) PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    district VARCHAR(120) NOT NULL,
    unlocked BOOLEAN NOT NULL DEFAULT FALSE,
    open_cost NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (open_cost >= 0)
);

CREATE TABLE IF NOT EXISTS store_inventory (
    id SERIAL PRIMARY KEY,
    store_id VARCHAR(64) NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    product_id VARCHAR(64) NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    buy_price NUMERIC(10, 2) NOT NULL CHECK (buy_price > 0),
    sell_price NUMERIC(10, 2) NOT NULL CHECK (sell_price > 0),
    demand_multiplier NUMERIC(6, 2) NOT NULL DEFAULT 1.00,
    adaptation_reason TEXT NOT NULL DEFAULT 'Базовый коэффициент 1.00',
    recent_sales_count INTEGER NOT NULL DEFAULT 0 CHECK (recent_sales_count >= 0),
    missed_sales_count INTEGER NOT NULL DEFAULT 0 CHECK (missed_sales_count >= 0),
    UNIQUE (store_id, product_id)
);

CREATE TABLE IF NOT EXISTS operations (
    id VARCHAR(64) PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    store_id VARCHAR(64) NOT NULL REFERENCES stores(id),
    day INTEGER NOT NULL CHECK (day >= 1),
    op_type VARCHAR(24) NOT NULL CHECK (
        op_type IN ('OPENING', 'PURCHASE', 'AUTO_PURCHASE', 'SALE', 'WITHDRAWAL', 'UPGRADE')
    ),
    is_auto BOOLEAN NOT NULL DEFAULT FALSE,
    note TEXT,
    total_amount NUMERIC(12, 2) NOT NULL CHECK (total_amount >= 0),
    snapshot JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS operation_items (
    id SERIAL PRIMARY KEY,
    operation_id VARCHAR(64) NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    product_id VARCHAR(64) NOT NULL REFERENCES products(id),
    product_name VARCHAR(120) NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(10, 2) NOT NULL CHECK (unit_price >= 0),
    line_total NUMERIC(12, 2) NOT NULL CHECK (line_total >= 0)
);

CREATE TABLE IF NOT EXISTS automation_rules (
    id VARCHAR(64) PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    store_id VARCHAR(64) NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    product_id VARCHAR(64) NOT NULL REFERENCES products(id),
    min_stock_threshold INTEGER NOT NULL CHECK (min_stock_threshold >= 0),
    order_quantity INTEGER NOT NULL CHECK (order_quantity > 0),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    last_triggered_day INTEGER,
    last_summary TEXT
);

CREATE TABLE IF NOT EXISTS demand_events (
    id SERIAL PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    store_id VARCHAR(64) NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    product_id VARCHAR(64) NOT NULL REFERENCES products(id),
    day INTEGER NOT NULL CHECK (day >= 1),
    sold_qty INTEGER NOT NULL DEFAULT 0 CHECK (sold_qty >= 0),
    missed_qty INTEGER NOT NULL DEFAULT 0 CHECK (missed_qty >= 0)
);

CREATE INDEX IF NOT EXISTS idx_operations_session_day ON operations(session_id, day DESC);
CREATE INDEX IF NOT EXISTS idx_operations_store_type ON operations(store_id, op_type);
CREATE INDEX IF NOT EXISTS idx_inventory_store ON store_inventory(store_id);
CREATE INDEX IF NOT EXISTS idx_demand_events_window
    ON demand_events(session_id, store_id, product_id, day);

-- CREATE TABLE не обновляет уже созданное ограничение, поэтому правило типов
-- приводится явно при каждом запуске.
ALTER TABLE operations DROP CONSTRAINT IF EXISTS operations_op_type_check;
ALTER TABLE operations ADD CONSTRAINT operations_op_type_check CHECK (
    op_type IN ('OPENING', 'PURCHASE', 'AUTO_PURCHASE', 'SALE', 'WITHDRAWAL', 'UPGRADE')
);