import { useEffect, useState, type FormEvent } from 'react';
import type {
  AdaptationConfig,
  AutomationRuleRow,
  StoreInfo,
} from '../types/game';

interface AutomationAndAdaptationProps {
  stores: StoreInfo[];
  rules: AutomationRuleRow[];
  adaptationConfig: AdaptationConfig;
  busy: boolean;
  onCreateRule: (payload: {
    store_id: string;
    product_id: string;
    min_stock_threshold: number;
    order_quantity: number;
  }) => Promise<void>;
  onToggleRule: (ruleId: string, enabled: boolean) => Promise<void>;
  onResetAdaptation: () => Promise<void>;
}

export function AutomationAndAdaptation({
  stores,
  rules,
  adaptationConfig,
  busy,
  onCreateRule,
  onToggleRule,
  onResetAdaptation,
}: AutomationAndAdaptationProps) {
  const unlockedStores = stores.filter((s) => s.unlocked);
  const [storeId, setStoreId] = useState(unlockedStores[0]?.id ?? '');
  const [productId, setProductId] = useState('');
  const [minThreshold, setMinThreshold] = useState('4');
  const [orderQty, setOrderQty] = useState('12');

  const activeStore =
    unlockedStores.find((s) => s.id === storeId) ?? unlockedStores[0];

  useEffect(() => {
    if (!activeStore && unlockedStores[0]) {
      setStoreId(unlockedStores[0].id);
      return;
    }
    if (activeStore && activeStore.inventory.length > 0) {
      const exists = activeStore.inventory.some((i) => i.product_id === productId);
      if (!exists) {
        setProductId(activeStore.inventory[0].product_id);
      }
    }
  }, [activeStore, unlockedStores, productId]);

  async function handleCreateRule(e: FormEvent) {
    e.preventDefault();
    if (!activeStore || !productId) return;
    await onCreateRule({
      store_id: activeStore.id,
      product_id: productId,
      min_stock_threshold: Math.max(0, Math.floor(Number(minThreshold) || 0)),
      order_quantity: Math.max(1, Math.floor(Number(orderQty) || 1)),
    });
  }

  return (
    <section className="split-grid">
      {/* Правила автозаказа */}
      <div className="panel">
        <h2 className="panel-title">Автоматизация (правила автозаказа)</h2>
        <p className="panel-hint">
          При наступлении нового дня правила проверяют остатки: при нехватке денег
          заказ выполняется частично или пропускается с объяснением причины.
        </p>

        <form className="inline-form" onSubmit={handleCreateRule}>
          <label className="field">
            <span>Точка</span>
            <select
              value={activeStore?.id ?? ''}
              onChange={(e) => setStoreId(e.target.value)}
            >
              {unlockedStores.map((st) => (
                <option key={st.id} value={st.id}>
                  {st.name}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            <span>Товар</span>
            <select
              value={productId}
              onChange={(e) => setProductId(e.target.value)}
            >
              {(activeStore?.inventory ?? []).map((inv) => (
                <option key={inv.product_id} value={inv.product_id}>
                  {inv.product_name}
                </option>
              ))}
            </select>
          </label>

          <label className="field field-narrow">
            <span>Порог ≤</span>
            <input
              type="number"
              min="0"
              value={minThreshold}
              onChange={(e) => setMinThreshold(e.target.value)}
              required
            />
          </label>

          <label className="field field-narrow">
            <span>Закупить</span>
            <input
              type="number"
              min="1"
              value={orderQty}
              onChange={(e) => setOrderQty(e.target.value)}
              required
            />
          </label>

          <button type="submit" className="btn btn-primary" disabled={busy}>
            + Правило
          </button>
        </form>

        <div className="rules-list">
          {rules.length === 0 ? (
            <p className="empty-state">Правил автозаказа пока нет.</p>
          ) : (
            rules.map((r) => (
              <div key={r.id} className="rule-card">
                <div className="rule-top">
                  <div>
                    <strong>{r.product_name}</strong> · <small>{r.store_name}</small>
                    <div className="rule-spec">
                      Если остаток ≤ <strong>{r.min_stock_threshold}</strong> шт. →
                      заказать <strong>{r.order_quantity}</strong> шт.
                    </div>
                  </div>
                  <button
                    type="button"
                    className={`btn btn-sm ${r.enabled ? 'btn-secondary' : 'btn-primary'}`}
                    disabled={busy}
                    onClick={() => onToggleRule(r.id, !r.enabled)}
                  >
                    {r.enabled ? 'Выключить' : 'Включить'}
                  </button>
                </div>
                {r.last_summary && (
                  <p className="rule-log">
                    Последний статус (день #{r.last_triggered_day}): {r.last_summary}
                  </p>
                )}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Адаптация спроса */}
      <div className="panel">
        <div className="panel-head-row">
          <div>
            <h2 className="panel-title">Адаптация спроса</h2>
            <p className="panel-hint">
              Окно: {adaptationConfig.window_days} дн. · Шаг +{adaptationConfig.sales_step} за{' '}
              {adaptationConfig.sales_batch_size} продаж · Штраф за дефицит -
              {adaptationConfig.missed_sale_penalty}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={onResetAdaptation}
          >
            Сбросить параметры
          </button>
        </div>

        <div className="adaptation-list">
          {unlockedStores.flatMap((st) =>
            st.inventory.map((inv) => (
              <div key={`${st.id}-${inv.product_id}`} className="adapt-item">
                <div className="adapt-item-head">
                  <span>
                    <strong>{inv.product_name}</strong>{' '}
                    <small>({st.name})</small>
                  </span>
                  <span className="pill">×{inv.demand_multiplier.toFixed(2)}</span>
                </div>
                <p className="adapt-reason">{inv.adaptation_reason}</p>
              </div>
            ))
          )}
        </div>
      </div>
    </section>
  );
}