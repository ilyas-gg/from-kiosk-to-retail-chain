import { useState } from 'react';
import type { OperationRow, OperationType } from '../types/game';

interface OperationsJournalProps {
  operations: OperationRow[];
  search: string;
  opType: OperationType | '';
  onSearchChange: (value: string) => void;
  onOpTypeChange: (value: OperationType | '') => void;
}

const OP_TYPE_LABELS: Record<OperationType, string> = {
  SALE: 'Продажа',
  PURCHASE: 'Закупка',
  AUTO_PURCHASE: 'Автозакупка',
  WITHDRAWAL: 'Вывод владельцу',
  UPGRADE: 'Расширение',
};

function formatMoney(value: number | string): string {
  const num = typeof value === 'string' ? Number(value) : value;
  return `${(Number.isFinite(num) ? num : 0).toLocaleString('ru-RU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ₽`;
}

export function OperationsJournal({
  operations,
  search,
  opType,
  onSearchChange,
  onOpTypeChange,
}: OperationsJournalProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);

  return (
    <section className="panel">
      <div className="panel-head-row">
        <h2 className="panel-title">Журнал операций</h2>
        <div className="filters-row">
          <input
            type="search"
            placeholder="Поиск по товару, заметке или ID..."
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
          />
          <select
            value={opType}
            onChange={(e) => onOpTypeChange(e.target.value as OperationType | '')}
          >
            <option value="">Все операции</option>
            <option value="SALE">Продажи</option>
            <option value="PURCHASE">Ручные закупки</option>
            <option value="AUTO_PURCHASE">Автозакупки</option>
            <option value="WITHDRAWAL">Вывод владельцу</option>
            <option value="UPGRADE">Расширение</option>
          </select>
        </div>
      </div>

      {operations.length === 0 ? (
        <p className="empty-state">Операций по выбранным условиям пока нет.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>День</th>
                <th>Тип</th>
                <th>Состав / Комментарий</th>
                <th>Сумма</th>
                <th>Снимок</th>
              </tr>
            </thead>
            <tbody>
              {operations.map((op) => {
                const isOpen = expandedId === op.id;
                const itemsSummary =
                  op.items.length > 0
                    ? op.items
                        .map((i) => `${i.product_name} × ${i.quantity}`)
                        .join(', ')
                    : op.note || '—';

                return (
                  <>
                    <tr key={op.id}>
                      <td>#{op.day}</td>
                      <td>
                        <span className={`op-badge op-${op.op_type.toLowerCase()}`}>
                          {OP_TYPE_LABELS[op.op_type]}
                        </span>
                      </td>
                      <td>
                        <div>{itemsSummary}</div>
                        {op.note && op.items.length > 0 && (
                          <small className="cell-sub">{op.note}</small>
                        )}
                      </td>
                      <td>
                        <strong>{formatMoney(op.total_amount)}</strong>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => setExpandedId(isOpen ? null : op.id)}
                        >
                          {isOpen ? 'Скрыть' : 'Было → Стало'}
                        </button>
                      </td>
                    </tr>
                    {isOpen && (
                      <tr key={`${op.id}-snap`} className="snapshot-row">
                        <td colSpan={5}>
                          <div className="snapshot-box">
                            <div>
                              <strong>Касса бизнеса:</strong>{' '}
                              {formatMoney(op.snapshot.store_cash_before)} →{' '}
                              {formatMoney(op.snapshot.store_cash_after)}
                            </div>
                            <div>
                              <strong>Кошелёк владельца:</strong>{' '}
                              {formatMoney(op.snapshot.owner_cash_before)} →{' '}
                              {formatMoney(op.snapshot.owner_cash_after)}
                            </div>
                            <div>
                              <strong>Остатки (до → после):</strong>{' '}
                              {Object.keys(op.snapshot.stock_after).length === 0
                                ? 'без изменений'
                                : Object.entries(op.snapshot.stock_after)
                                    .map(([prodId, afterQty]) => {
                                      const beforeQty =
                                        op.snapshot.stock_before[prodId] ?? 0;
                                      return `${prodId}: ${beforeQty} → ${afterQty}`;
                                    })
                                    .join(' | ')}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}