import type { ReconciliationSummary, SessionInfo } from '../types/game';

interface KpiHeaderProps {
  session: SessionInfo;
  reconciliation: ReconciliationSummary;
  busy: boolean;
  onSimulate: (days: number) => void;
  onResetGame: () => void;
}

const STAGE_LABELS: Record<SessionInfo['stage'], string> = {
  kiosk: 'Ларёк',
  shop: 'Магазин',
  chain: 'Торговая сеть',
};

function formatMoney(value: number): string {
  return `${value.toLocaleString('ru-RU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ₽`;
}

export function KpiHeader({
  session,
  reconciliation,
  busy,
  onSimulate,
  onResetGame,
}: KpiHeaderProps) {
  return (
    <header className="kpi-header">
      <div className="kpi-top-row">
        <div>
          <span className="stage-badge">{STAGE_LABELS[session.stage]}</span>
          <h1 className="app-title">От ларька до торговой сети</h1>
        </div>
        <div className="kpi-actions">
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => onSimulate(1)}
          >
            +1 день
          </button>
          <button
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => onSimulate(5)}
          >
            +5 дней
          </button>
          <button
            className="btn btn-ghost-danger"
            disabled={busy}
            onClick={onResetGame}
          >
            Сброс игры
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">День симуляции</span>
          <strong className="kpi-value">#{session.current_day}</strong>
          <span className="kpi-sub">Продаж: {session.sales_count}</span>
        </div>

        <div className="kpi-card kpi-card-accent">
          <span className="kpi-label">Касса бизнеса</span>
          <strong className="kpi-value">{formatMoney(session.store_cash)}</strong>
          <span className="kpi-sub">На старте: {formatMoney(session.initial_store_cash)}</span>
        </div>

        <div className="kpi-card">
          <span className="kpi-label">Кошелёк владельца</span>
          <strong className="kpi-value">{formatMoney(session.owner_cash)}</strong>
          <span className="kpi-sub">Выведено отдельно от расходов</span>
        </div>

        <div className="kpi-card">
          <span className="kpi-label">Выручка</span>
          <strong className="kpi-value text-green">
            {formatMoney(reconciliation.total_revenue)}
          </strong>
          <span className="kpi-sub">Расходы: {formatMoney(reconciliation.total_expenses)}</span>
        </div>

        <div className="kpi-card">
          <span className="kpi-label">Чистая прибыль</span>
          <strong
            className={`kpi-value ${
              reconciliation.net_profit >= 0 ? 'text-green' : 'text-red'
            }`}
          >
            {formatMoney(reconciliation.net_profit)}
          </strong>
          <span className="kpi-sub">
            {reconciliation.is_balanced ? 'Баланс сходится' : 'Есть расхождение'}
          </span>
        </div>
      </div>
    </header>
  );
}