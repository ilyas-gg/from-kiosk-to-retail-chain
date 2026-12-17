import type {
  GameStateResponse,
  OperationType,
  SimulationRunResponse,
} from '../types/game';

const API_BASE =
  (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/+$/, '') ||
  'http://localhost:8000';

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? String(data.detail)
        : `Ошибка запроса (${response.status})`;
    throw new ApiError(detail, response.status);
  }

  return data as T;
}

export const gameApi = {
  getState(filters?: {
    storeId?: string;
    opType?: OperationType | '';
    search?: string;
    limit?: number;
  }): Promise<GameStateResponse> {
    const params = new URLSearchParams();
    if (filters?.storeId) params.set('store_id', filters.storeId);
    if (filters?.opType) params.set('op_type', filters.opType);
    if (filters?.search?.trim()) params.set('search', filters.search.trim());
    if (filters?.limit) params.set('limit', String(filters.limit));
    const qs = params.toString();
    return requestJson<GameStateResponse>(`/api/state${qs ? `?${qs}` : ''}`);
  },

  purchase(storeId: string, productId: string, quantity: number) {
    return requestJson<{ operation: unknown; state: GameStateResponse }>(
      '/api/operations/purchase',
      {
        method: 'POST',
        body: JSON.stringify({ store_id: storeId, product_id: productId, quantity }),
      }
    );
  },

  manualSale(storeId: string, productId: string, quantity: number) {
    return requestJson<{ operation: unknown; state: GameStateResponse }>(
      '/api/operations/sale',
      {
        method: 'POST',
        body: JSON.stringify({ store_id: storeId, product_id: productId, quantity }),
      }
    );
  },

  withdraw(amount: number, note?: string) {
    return requestJson<{ operation: unknown; state: GameStateResponse }>(
      '/api/operations/withdraw',
      {
        method: 'POST',
        body: JSON.stringify({ amount, note: note || null }),
      }
    );
  },

  upgradeStage(targetStage: 'shop' | 'chain') {
    return requestJson<{ operation: unknown; state: GameStateResponse }>(
      '/api/stage/upgrade',
      {
        method: 'POST',
        body: JSON.stringify({ target_stage: targetStage }),
      }
    );
  },

  simulateDays(days: number, seed?: number) {
    return requestJson<{
      simulation: SimulationRunResponse;
      state: GameStateResponse;
    }>('/api/simulation/run', {
      method: 'POST',
      body: JSON.stringify({ days, seed: seed ?? null }),
    });
  },

  createRule(payload: {
    store_id: string;
    product_id: string;
    min_stock_threshold: number;
    order_quantity: number;
    enabled?: boolean;
  }) {
    return requestJson<{ rule_id: string; state: GameStateResponse }>(
      '/api/automation/rules',
      {
        method: 'POST',
        body: JSON.stringify({ ...payload, enabled: payload.enabled ?? true }),
      }
    );
  },

  updateRule(
    ruleId: string,
    payload: {
      min_stock_threshold?: number;
      order_quantity?: number;
      enabled?: boolean;
    }
  ) {
    return requestJson<{ state: GameStateResponse }>(
      `/api/automation/rules/${encodeURIComponent(ruleId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },

  resetAdaptation() {
    return requestJson<{ updated_items: number; state: GameStateResponse }>(
      '/api/adaptation/reset',
      { method: 'POST' }
    );
  },

  resetGame() {
    return requestJson<{ session_id: number; state: GameStateResponse }>(
      '/api/reset',
      { method: 'POST' }
    );
  },
};