import { useEffect, useState, type FormEvent } from 'react';
import type { StoreInfo } from '../types/game';

interface StoreAndInventoryProps {
  stores: StoreInfo[];
  selectedStoreId: string;
  onSelectStore: (storeId: string) => void;
  busy: boolean;
  onPurchase: (storeId: string, productId: string, quantity: number) => Promise<void>;
  onManualSale: (storeId: string, productId: string, quantity: number) => Promise<void>;
}

function formatMoney(value: number): string {
  return `${value.toLocaleString('ru-RU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ₽`;
}

export function StoreAndInventory({
  stores,
  selectedStoreId,
  onSelectStore,
  busy,
  onPurchase,
  onManualSale,
}: StoreAndInventoryProps) {
  const unlockedStores = stores.filter((s) => s.unlocked);
  const activeStore =
    unlockedStores.find((s) => s.id === selectedStoreId) ?? unlockedStores[0];

  const [productId, setProductId] = useState('');
  const [quantity, setQuantity] = useState('5');
  const [mode, setMode] = useState<'purchase' | 'sale'>('purchase');

  useEffect(() => {
    if (!activeStore || activeStore.inventory.length === 0) return;
    const exists = activeStore.inventory.some((item) => item.product_id === productId);
    if (!exists) {
      setProductId(activeStore.inventory[0].product_id);
    }
  }, [activeStore, productId]);

  if (!activeStore) {
    return null;
  }

  const selectedItem =
    activeStore.inventory.find((i) => i.product_id === productId) ??
    activeStore.inventory[0];

  const parsedQty = Math.max(1, Math.floor(Number(quantity) || 1));
  const unitPrice = selectedItem
    ? mode === 'purchase'
      ? selectedItem.buy_price
      : selectedItem.sell_price
    : 0;
  const previewTotal = unitPrice * parsedQty;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !activeStore) return;
    if (mode === 'purchase') {
      await onPurchase(activeStore.id, selectedItem.product_id, parsedQty);
    } else {
      await onManualSale(activeStore.id, selectedItem.product_id, parsedQty);
    }
  }

  return (
    <section className="panel">
      <div className="panel-head-row">
        <div>
          <h2 className="panel-title">Точки продаж и остатки на полках</h2>
          <p className="panel-hint">
            {activeStore.name} · {activeStore.district}
          </p>
        </div>

        <div className="store-tabs">
          {stores.map((st) => (
            <button
              key={st.id}
              type="button"
              disabled={!st.unlocked}
              className={`tab-btn ${st.id === activeStore.id ? 'tab-active' : ''} ${
                !st.unlocked ? 'tab-locked' : ''
              }`}
              onClick={() => st.unlocked && onSelectStore(st.id)}
              title={
                st.unlocked
                  ? st.name
                  : `Откроется на следующем этапе (стоимость: ${formatMoney(st.open_cost)})`
              }
            >
              {st.name} {!st.unlocked && '🔒'}
            </button>
          ))}
        </div>
      </div>

      {/* Визуальная сцена полок по текущим остаткам */}
      <div className="shelves-visual">
        {activeStore.inventory.map((item) => {
          const fillPct = Math.min(100, Math.round((item.quantity / 25) * 100));
          const isLow = item.quantity <= 3;
          return (
            <div
              key={item.product_id}
              className={`shelf-slot ${isLow ? 'shelf-low' : ''}`}
            >
              <div className="shelf-slot-top">
                <span className="shelf-name">{item.product_name}</span>
                <strong>{item.quantity} шт.</strong>
              </div>
              <div className="shelf-bar-track" aria-hidden="true">
                <div
                  className="shelf-bar-fill"
                  style={{ width: `${fillPct}%` }}
                />
              </div>
              <div className="shelf-meta">
                <span>Закуп: {formatMoney(item.buy_price)}</span>
                <span>Продажа: {formatMoney(item.sell_price)}</span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Форма ручной закупки или продажи */}
      <form className="inline-form op-form" onSubmit={handleSubmit}>
        <div className="mode-switch">
          <button
            type="button"
            className={`btn btn-sm ${mode === 'purchase' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => setMode('purchase')}
          >
            Закупить
          </button>
          <button
            type="button"
            className={`btn btn-sm ${mode === 'sale' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => setMode('sale')}
          >
            Продать
          </button>
        </div>

        <label className="field field-grow">
          <span>Товар</span>
          <select
            value={selectedItem?.product_id ?? ''}
            onChange={(e) => setProductId(e.target.value)}
          >
            {activeStore.inventory.map((item) => (
              <option key={item.product_id} value={item.product_id}>
                {item.product_name} (остаток: {item.quantity} шт.)
              </option>
            ))}
          </select>
        </label>

        <label className="field field-narrow">
          <span>Кол-во</span>
          <input
            type="number"
            min="1"
            max="1000"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            required
          />
        </label>

        <div className="op-preview">
          <span>Итого:</span>
          <strong>{formatMoney(previewTotal)}</strong>
        </div>

        <button type="submit" className="btn btn-primary" disabled={busy || !selectedItem}>
          {mode === 'purchase' ? 'Оформить закупку' : 'Провести продажу'}
        </button>
      </form>
    </section>
  );
}