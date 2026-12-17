import { useState, type FormEvent } from 'react';
import type { ReconciliationSummary, StageRequirementInfo } from '../types/game';

interface FinanceAndStagesProps {
  storeCash: number;
  reconciliation: ReconciliationSummary;
  stages: StageRequirementInfo[];
  busy: boolean;
  onWithdraw: (amount: number, note?: string) => Promise<void>;
  onUpgradeStage: (target: 'shop' | 'chain') => Promise<void>;
}

function formatMoney(value: number): string {
  return `${value.toLocaleString('ru-RU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ₽`;
}

export function FinanceAndStages({
  storeCash,
  reconciliation,
  stages,
  busy,
  onWithdraw,
  onUpgradeStage,
}: FinanceAndStagesProps) {
  const [amount, setAmount] = useState('500');
  const [note, setNote] = useState('');

  async function handleWithdrawSubmit(e: FormEvent) {
    e.preventDefault();
    const numeric = Number(amount);
    if (!Number.isFinite(numeric) || numeric <= 0) return;
    await onWithdraw(numeric, note.trim() || undefined);
    setNote('');
  }

  return (
    <section className="finance-stages-grid">
      {/* 1. Вывод средств владельцу */}
      <div className="panel">
        <h2 className="panel-title">Вывод средств владельцу</h2>
        <p className="panel-hint">
          Перевод денег из кассы бизнеса в личный кошелёк владельца. Не входит в
          расходы и не занижает чистую прибыль магазина.
        </p>
        <form className="inline-form" onSubmit={handleWithdrawSubmit}>
          <label className="field">
            <span>Сумма (₽)</span>
            <input
              type="number"
              min="1"
              step="0.01"
              max={storeCash}
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              required
            />
          </label>
          <label className="field field-grow">
            <span>Комментарий</span>
            <input
              type="text"
              placeholder="Например: личный доход за неделю"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <button
            type="submit"
            className="btn btn-secondary"
            disabled={busy || storeCash <= 0}
          >
            Вывести
          </button>
        </form>
      </div>

      {/* 2. Этапы развития */}
      <div className="panel">
        <h2 className="panel-title">Развитие бизнеса</h2>
        <div className="stages-list">
          {stages.map((st) => (
            <div
              key={st.stage}
              className={`stage-card ${st.already_unlocked ? 'stage-done' : ''}`}
            >
              <div className="stage-card-head">
                <strong>{st.title}</strong>
                {st.already_unlocked ? (
                  <span className="pill pill-green">Открыто</span>
                ) : (
                  <span className="pill">
                    Стоимость: {formatMoney(st.requirements.upgrade_cost)}
                  </span>
                )}
              </div>

              {!st.already_unlocked && (
                <>
                  <ul className="stage-checks">
                    <li className={st.requirements.cash_met ? 'check-ok' : 'check-wait'}>
                      Касса: {formatMoney(st.requirements.current_store_cash)} /{' '}
                      {formatMoney(st.requirements.min_store_cash)}
                    </li>
                    <li className={st.requirements.sales_met ? 'check-ok' : 'check-wait'}>
                      Продаж: {st.requirements.current_sales_count} /{' '}
                      {st.requirements.min_sales_count}
                    </li>
                  </ul>
                  <ul className="stage-unlocks">
                    {st.unlocks.map((u) => (
                      <li key={u}>{u}</li>
                    ))}
                  </ul>
                  <button
                    className="btn btn-primary"
                    disabled={busy || !st.can_upgrade}
                    onClick={() => onUpgradeStage(st.stage)}
                  >
                    {st.can_upgrade ? 'Открыть этап' : 'Условия не выполнены'}
                  </button>
                </>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* 3. Сверка балансов */}
      <div className="panel panel-full">
        <div className="panel-head-row">
          <h2 className="panel-title">Финансовая сверка (Ledger Reconciliation)</h2>
          <span
            className={`pill ${reconciliation.is_balanced ? 'pill-green' : 'pill-red'}`}
          >
            {reconciliation.is_balanced ? 'OK: расхождений нет' : 'Внимание: есть расхождение'}
          </span>
        </div>
        <p className="panel-hint">{reconciliation.expense_formula}</p>

        <div className="reconcile-grid">
          <div className="reconcile-row">
            <span>Стартовый капитал</span>
            <strong>{formatMoney(reconciliation.initial_store_cash)}</strong>
          </div>
          <div className="reconcile-row">
            <span>Выручка (SALE)</span>
            <strong className="text-green">
              +{formatMoney(reconciliation.total_revenue)}
            </strong>
          </div>
          <div className="reconcile-row">
            <span>Закупки (ручные + авто)</span>
            <strong className="text-red">
              -{formatMoney(reconciliation.total_purchases)}
            </strong>
          </div>
          <div className="reconcile-row">
            <span>Расширение (UPGRADE)</span>
            <strong className="text-red">
              -{formatMoney(reconciliation.total_upgrades)}
            </strong>
          </div>
          <div className="reconcile-row">
            <span>Вывод владельцу (WITHDRAWAL)</span>
            <strong>-{formatMoney(reconciliation.total_withdrawals)}</strong>
          </div>
          <div className="reconcile-row">
            <span>Расчётная касса / Факт</span>
            <strong>
              {formatMoney(reconciliation.expected_store_cash)} /{' '}
              {formatMoney(reconciliation.actual_store_cash)}{' '}
              <small>
                (Δ {formatMoney(reconciliation.store_cash_diff)})
              </small>
            </strong>
          </div>
          <div className="reconcile-row">
            <span>Расчётный кошелёк владельца / Факт</span>
            <strong>
              {formatMoney(reconciliation.expected_owner_cash)} /{' '}
              {formatMoney(reconciliation.actual_owner_cash)}{' '}
              <small>
                (Δ {formatMoney(reconciliation.owner_cash_diff)})
              </small>
            </strong>
          </div>
        </div>
      </div>
    </section>
  );
}