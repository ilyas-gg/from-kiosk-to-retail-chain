export type StageId = 'kiosk' | 'shop' | 'chain';

export type OperationType =
  | 'PURCHASE'
  | 'AUTO_PURCHASE'
  | 'SALE'
  | 'WITHDRAWAL'
  | 'UPGRADE';

export interface AdaptationConfig {
  window_days: number;
  sales_step: number;
  sales_batch_size: number;
  missed_sale_penalty: number;
  min_multiplier: number;
  max_multiplier: number;
}

export interface SessionInfo {
  id: number;
  current_day: number;
  stage: StageId;
  initial_store_cash: number;
  store_cash: number;
  owner_cash: number;
  sales_count: number;
  adaptation_config: AdaptationConfig;
}

export interface StoreInventoryRow {
  id: number;
  store_id: string;
  product_id: string;
  product_name: string;
  quantity: number;
  buy_price: number;
  sell_price: number;
  demand_multiplier: number;
  adaptation_reason: string;
  recent_sales_count: number;
  missed_sales_count: number;
  base_demand: number;
  unlocked_at_stage: StageId;
}

export interface StoreInfo {
  id: string;
  session_id: number;
  name: string;
  district: string;
  unlocked: boolean;
  open_cost: number;
  inventory: StoreInventoryRow[];
}

export interface OperationItemRow {
  id?: number;
  product_id: string;
  product_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface OperationSnapshot {
  store_cash_before: string;
  store_cash_after: string;
  owner_cash_before: string;
  owner_cash_after: string;
  stock_before: Record<string, number>;
  stock_after: Record<string, number>;
}

export interface OperationRow {
  id: string;
  session_id: number;
  store_id: string;
  day: number;
  op_type: OperationType;
  is_auto: boolean;
  note: string | null;
  total_amount: number;
  snapshot: OperationSnapshot;
  created_at: string | null;
  items: OperationItemRow[];
}

export interface AutomationRuleRow {
  id: string;
  session_id: number;
  store_id: string;
  store_name: string;
  product_id: string;
  product_name: string;
  min_stock_threshold: number;
  order_quantity: number;
  enabled: boolean;
  last_triggered_day: number | null;
  last_summary: string | null;
}

export interface StageRequirementInfo {
  stage: 'shop' | 'chain';
  title: string;
  already_unlocked: boolean;
  can_upgrade: boolean;
  requirements: {
    min_store_cash: number;
    current_store_cash: number;
    cash_met: boolean;
    min_sales_count: number;
    current_sales_count: number;
    sales_met: boolean;
    upgrade_cost: number;
  };
  unlocks: string[];
}

export interface ReconciliationSummary {
  session_id: number;
  initial_store_cash: number;
  total_revenue: number;
  total_purchases: number;
  total_upgrades: number;
  total_expenses: number;
  total_withdrawals: number;
  net_profit: number;
  expected_store_cash: number;
  actual_store_cash: number;
  store_cash_diff: number;
  expected_owner_cash: number;
  actual_owner_cash: number;
  owner_cash_diff: number;
  is_balanced: boolean;
  expense_formula: string;
}

export interface GameStateResponse {
  session: SessionInfo;
  products: unknown[];
  stores: StoreInfo[];
  operations: OperationRow[];
  rules: AutomationRuleRow[];
  stages: StageRequirementInfo[];
  reconciliation: ReconciliationSummary;
}

export interface SimulationRunResponse {
  days_simulated: number;
  current_day: number;
  store_cash: number;
  operations_created: number;
  missed_demand_units: number;
  automation_events: Array<{
    rule_id: string;
    store_id: string;
    product_id: string;
    status: 'EXECUTED' | 'PARTIAL' | 'SKIPPED_NO_FUNDS';
    summary: string;
  }>;
  operations: OperationRow[];
}