import { useCallback, useEffect, useState } from 'react';
import { ApiError, gameApi } from './api/client';
import { AutomationAndAdaptation } from './components/AutomationAndAdaptation';
import { FinanceAndStages } from './components/FinanceAndStages';
import { KpiHeader } from './components/KpiHeader';
import { OperationsJournal } from './components/OperationsJournal';
import { StoreAndInventory } from './components/StoreAndInventory';
import type { GameStateResponse, OperationType } from './types/game';
import './App.css';

export function App() {
  const [state, setState] = useState<GameStateResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  const [selectedStoreId, setSelectedStoreId] = useState('');
  const [search, setSearch] = useState('');
  const [opType, setOpType] = useState<OperationType | ''>('');

  const loadState = useCallback(
    async (opts?: { search?: string; opType?: OperationType | '' }) => {
      const qSearch = opts?.search !== undefined ? opts.search : search;
      const qType = opts?.opType !== undefined ? opts.opType : opType;
      const data = await gameApi.getState({
        search: qSearch,
        opType: qType,
      });
      setState(data);
      const firstUnlocked = data.stores.find((s) => s.unlocked);
      if (
        firstUnlocked &&
        (!selectedStoreId ||
          !data.stores.some((s) => s.id === selectedStoreId && s.unlocked))
      ) {
        setSelectedStoreId(firstUnlocked.id);
      }
    },
    [search, opType, selectedStoreId]
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        setLoading(true);
        await loadState();
      } catch (err) {
        if (active) {
          setErrorMsg(
            err instanceof Error
              ? err.message
              : 'Не удалось загрузить состояние игры с сервера'
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadState]);

  async function runAction<T>(
    action: () => Promise<{ state: GameStateResponse } & T>,
    successText?: string
  ) {
    setBusy(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await action();
      setState(res.state);
      const firstUnlocked = res.state.stores.find((s) => s.unlocked);
      if (firstUnlocked && !selectedStoreId) {
        setSelectedStoreId(firstUnlocked.id);
      }
      if (successText) setNoticeMsg(successText);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg(
          err instanceof Error ? err.message : 'Произошла непредвиденная ошибка'
        );
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleSimulate(days: number) {
    await runAction(async () => {
      const res = await gameApi.simulateDays(days);
      const skipped = res.simulation.automation_events.filter(
        (e) => e.status === 'SKIPPED_NO_FUNDS'
      ).length;
      return {
        state: res.state,
        msg:
          `Просимулировано дней: ${days} (текущий день #${res.simulation.current_day}).` +
          (skipped > 0 ? ` Пропущено автозаказов из-за нехватки денег: ${skipped}.` : ''),
      };
    });
  }

  if (loading && !state) {
    return (
      <main className="page-shell">
        <div className="panel">Загрузка данных из базы PostgreSQL...</div>
      </main>
    );
  }

  if (!state) {
    return (
      <main className="page-shell">
        <div className="panel alert-error">
          <strong>Ошибка запуска:</strong> {errorMsg || 'Нет данных состояния'}
        </div>
      </main>
    );
  }

  return (
    <main className="page-shell">
      <KpiHeader
        session={state.session}
        reconciliation={state.reconciliation}
        busy={busy}
        onSimulate={handleSimulate}
        onResetGame={() =>
          runAction(() => gameApi.resetGame(), 'Новая сессия успешно создана.')
        }
      />

      {errorMsg && (
        <div className="alert alert-error" role="alert">
          {errorMsg}
        </div>
      )}
      {noticeMsg && (
        <div className="alert alert-ok" role="status">
          {noticeMsg}
        </div>
      )}

      <StoreAndInventory
        stores={state.stores}
        selectedStoreId={selectedStoreId}
        onSelectStore={setSelectedStoreId}
        busy={busy}
        onPurchase={(stId, prodId, qty) =>
          runAction(
            () => gameApi.purchase(stId, prodId, qty),
            `Закуплено ${qty} шт.`
          )
        }
        onManualSale={(stId, prodId, qty) =>
          runAction(
            () => gameApi.manualSale(stId, prodId, qty),
            `Продано ${qty} шт.`
          )
        }
      />

      <FinanceAndStages
        storeCash={state.session.store_cash}
        reconciliation={state.reconciliation}
        stages={state.stages}
        busy={busy}
        onWithdraw={(amount, note) =>
          runAction(
            () => gameApi.withdraw(amount, note),
            `Переведено владельцу ${amount.toFixed(2)} ₽.`
          )
        }
        onUpgradeStage={(target) =>
          runAction(
            () => gameApi.upgradeStage(target),
            `Этап «${target}» успешно открыт!`
          )
        }
      />

      <AutomationAndAdaptation
        stores={state.stores}
        rules={state.rules}
        adaptationConfig={state.session.adaptation_config}
        busy={busy}
        onCreateRule={(payload) =>
          runAction(() => gameApi.createRule(payload), 'Правило автозаказа добавлено.')
        }
        onToggleRule={(ruleId, enabled) =>
          runAction(
            () => gameApi.updateRule(ruleId, { enabled }),
            enabled ? 'Правило включено.' : 'Правило выключено.'
          )
        }
        onResetAdaptation={() =>
          runAction(
            () => gameApi.resetAdaptation(),
            'Коэффициенты и счётчики адаптации сброшены к базовым.'
          )
        }
      />

      <OperationsJournal
        operations={state.operations}
        search={search}
        opType={opType}
        onSearchChange={(val) => {
          setSearch(val);
          void loadState({ search: val, opType });
        }}
        onOpTypeChange={(val) => {
          setOpType(val);
          void loadState({ search, opType: val });
        }}
      />
    </main>
  );
}

export default App;