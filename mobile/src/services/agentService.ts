/**
 * Agent Service
 * Handles agent-related API calls for mobile app
 */

import { apiService } from './api';
import { normalizeSessionId } from '../utils/sessionId';
import { ApiResponse } from '../types/common';
import {
  Agent,
  AgentAvailability,
  AgentCapability,
  AgentFilters,
  AgentMaturity,
  AgentStatus,
  ChatSession,
  EpisodeContext,
} from '../types/agent';

/**
 * BaseAPIRouter success responses are envelopes:
 *   { success: true, data: <payload>, message: "..." }
 *
 * apiService.get already places the HTTP body in `response.data`, so without
 * unwrapping this envelope every caller would see `{ success, data }` as the
 * agent list itself. Older/direct payloads are still accepted.
 */
type CatalogueEnvelope<T> = {
  success?: boolean;
  data?: T;
  message?: string;
  error?: unknown;
};

const MATURITY_BY_VALUE: Record<string, AgentMaturity> = {
  STUDENT: AgentMaturity.STUDENT,
  INTERN: AgentMaturity.INTERN,
  SUPERVISED: AgentMaturity.SUPERVISED,
  AUTONOMOUS: AgentMaturity.AUTONOMOUS,
};

// Runtime/availability labels the catalogue may legitimately put in the
// AgentRegistry.status column. Maturity tiers are intentionally NOT here.
const AVAILABILITY_VALUES = new Set<string>([
  AgentStatus.ONLINE,
  AgentStatus.OFFLINE,
  AgentStatus.BUSY,
  AgentStatus.MAINTENANCE,
  AgentStatus.UNKNOWN,
  'idle',
  'running',
  'failed',
  'success',
]);

function hasOwn(value: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(value, key);
}

function isCatalogueEnvelope(value: unknown): value is CatalogueEnvelope<unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  // BaseAPIRouter always marks its envelopes with `success`. Requiring that
  // marker avoids mistaking a real list (an array) or a bare agent for an
  // envelope. Success bodies carry data; failures carry error/message.
  return (
    hasOwn(candidate, 'success') &&
    (hasOwn(candidate, 'data') ||
      hasOwn(candidate, 'error') ||
      hasOwn(candidate, 'message'))
  );
}

function envelopeErrorMessage(envelope: CatalogueEnvelope<unknown>, fallback: string): string {
  const error = envelope.error;
  if (typeof error === 'string' && error.trim()) {
    return error;
  }
  if (error && typeof error === 'object') {
    const message = (error as Record<string, unknown>).message;
    if (typeof message === 'string' && message.trim()) {
      return message;
    }
  }
  if (typeof envelope.message === 'string' && envelope.message.trim()) {
    return envelope.message;
  }
  return fallback;
}

function unwrapCatalogueResponse<T>(
  response: ApiResponse<unknown>,
  fallbackError: string,
): ApiResponse<T> {
  if (!response || response.success === false) {
    return (response || { success: false, error: fallbackError }) as ApiResponse<T>;
  }

  const payload = response.data;
  if (isCatalogueEnvelope(payload)) {
    if (payload.success === false) {
      return {
        success: false,
        error: envelopeErrorMessage(payload, fallbackError),
      };
    }
    return { success: true, data: payload.data as T };
  }

  return { success: true, data: payload as T };
}

function firstNonEmptyString(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === 'string' && value.length > 0) {
      return value;
    }
  }
  return undefined;
}

function normalizeMaturity(raw: unknown): AgentMaturity {
  if (typeof raw !== 'string') {
    return AgentMaturity.UNKNOWN;
  }
  return MATURITY_BY_VALUE[raw.trim().toUpperCase()] || AgentMaturity.UNKNOWN;
}

function normalizeAvailability(raw: unknown): AgentAvailability {
  if (typeof raw !== 'string') {
    return AgentStatus.UNKNOWN;
  }
  const value = raw.trim().toLowerCase();
  return AVAILABILITY_VALUES.has(value)
    ? (value as AgentAvailability)
    : AgentStatus.UNKNOWN;
}

function normalizeCapabilities(raw: unknown): AgentCapability[] | undefined {
  if (!Array.isArray(raw)) {
    return undefined;
  }
  const capabilities: AgentCapability[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') {
      continue;
    }
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.name !== 'string' || !candidate.name) {
      continue;
    }
    // A capability is only usable for filtering when its enabled state is
    // actually present. Never invent a boolean for a bare string capability.
    if (typeof candidate.enabled !== 'boolean') {
      continue;
    }
    capabilities.push({
      name: candidate.name,
      enabled: candidate.enabled,
    });
  }
  return capabilities.length > 0 ? capabilities : undefined;
}

function normalizeAgent(raw: unknown): Agent {
  const source =
    raw && typeof raw === 'object' && !Array.isArray(raw)
      ? (raw as Record<string, any>)
      : {};
  const rawStatus = source.status;
  const explicitMaturity = normalizeMaturity(source.maturity_level);
  const explicitAvailability = normalizeAvailability(source.availability);
  const confidenceScore =
    typeof source.confidence_score === 'number' &&
    Number.isFinite(source.confidence_score)
      ? source.confidence_score
      : undefined;
  const version =
    typeof source.version === 'number' && Number.isFinite(source.version)
      ? source.version
      : undefined;

  return {
    id: source.id == null ? '' : String(source.id),
    name: typeof source.name === 'string' ? source.name : '',
    description: firstNonEmptyString(source.description),
    category: firstNonEmptyString(source.category),
    // Prefer an already-declared maturity, then a canonical tier carried by
    // the legacy `status` column. Runtime labels never become a tier.
    maturity_level:
      explicitMaturity !== AgentMaturity.UNKNOWN
        ? explicitMaturity
        : normalizeMaturity(rawStatus),
    // Similarly, a backend tier must not be presented as availability.
    status:
      explicitAvailability !== AgentStatus.UNKNOWN
        ? explicitAvailability
        : normalizeAvailability(rawStatus),
    raw_status: typeof rawStatus === 'string' ? rawStatus : undefined,
    capabilities: normalizeCapabilities(source.capabilities),
    created_at: firstNonEmptyString(source.created_at),
    version,
    confidence_score: confidenceScore,
    last_execution_at: firstNonEmptyString(
      source.last_execution_at,
      source.last_run,
    ),
    module_path: firstNonEmptyString(source.module_path),
    class_name: firstNonEmptyString(source.class_name),
    configuration:
      source.configuration &&
      typeof source.configuration === 'object' &&
      !Array.isArray(source.configuration)
        ? source.configuration
        : undefined,
    schedule_config:
      source.schedule_config === null
        ? null
        : source.schedule_config &&
            typeof source.schedule_config === 'object' &&
            !Array.isArray(source.schedule_config)
          ? source.schedule_config
          : undefined,
  };
}

function timestampValue(value: string | undefined): number | null {
  if (!value) {
    return null;
  }
  const timestamp = new Date(value).getTime();
  return Number.isFinite(timestamp) ? timestamp : null;
}

function compareOptionalNumbers(
  a: number | null,
  b: number | null,
  direction: number,
): number {
  // Missing values always sort last, regardless of ascending/descending.
  if (a === null && b === null) {
    return 0;
  }
  if (a === null) {
    return 1;
  }
  if (b === null) {
    return -1;
  }
  return (a - b) * direction;
}

export function applyAgentFilters(
  agents: Agent[],
  filters?: AgentFilters,
): Agent[] {
  if (!filters) {
    return agents;
  }

  let result = agents;
  const query = filters.search_query?.trim().toLowerCase();
  if (query) {
    result = result.filter((agent) => {
      const description = (agent.description || '').toLowerCase();
      return (
        agent.name.toLowerCase().includes(query) ||
        description.includes(query) ||
        (agent.capabilities || []).some((capability) =>
          capability.name.toLowerCase().includes(query),
        )
      );
    });
  }

  if (filters.maturity && filters.maturity !== 'ALL') {
    result = result.filter(
      (agent) => agent.maturity_level === filters.maturity,
    );
  }

  if (filters.status && filters.status !== 'ALL') {
    result = result.filter((agent) => agent.status === filters.status);
  }

  if (filters.capability) {
    result = result.filter((agent) =>
      (agent.capabilities || []).some(
        (capability) =>
          capability.name === filters.capability && capability.enabled,
      ),
    );
  }

  if (filters.sort_by) {
    const direction =
      filters.sort_order === 'desc'
        ? -1
        : filters.sort_order === 'asc'
          ? 1
          : filters.sort_by === 'name'
            ? 1
            : -1;
    result = [...result].sort((a, b) => {
      switch (filters.sort_by) {
        case 'name':
          return a.name.localeCompare(b.name) * direction;
        case 'created_at':
          return compareOptionalNumbers(
            timestampValue(a.created_at),
            timestampValue(b.created_at),
            direction,
          );
        case 'last_execution':
          return compareOptionalNumbers(
            timestampValue(a.last_execution_at),
            timestampValue(b.last_execution_at),
            direction,
          );
        default:
          return 0;
      }
    });
  }

  return result;
}

/**
 * Match the web chat hook's transport bounds. The default 30s API timeout is
 * shorter than the backend's own turn budget, so a slow but valid turn would
 * be reported as a network failure before the server could answer it.
 */
export const CHAT_MESSAGE_TIMEOUT_MS = 300000;
export const CHAT_HISTORY_TIMEOUT_MS = 8000;

/** Request body accepted by POST /api/chat/message (chat_routes.py). */
export interface ChatMessageRequest {
  message: string;
  user_id: string;
  session_id?: string;
  images?: string[];
  context?: Record<string, unknown>;
  agent_id?: string;
  request_id?: string;
}

/** Response body returned by POST /api/chat/message (chat_routes.py). */
export interface ChatMessageResponse {
  success: boolean;
  message: string;
  session_id: string;
  intent: string;
  confidence: number;
  suggested_actions: unknown[];
  requires_confirmation: boolean;
  next_steps: unknown[];
  timestamp: string;
  metadata?: Record<string, unknown> | null;
  memory_context?: string | null;
  model?: string | null;
  provider?: string | null;
  reasoning?: string | null;
  execution_id?: string | null;
  error_code?: string | null;
  failure_reason?: string | null;
  recovery_url?: string | null;
  outcome?: string | null;
}

/**
 * Exact per-message shape returned by GET /api/chat/history/{session_id}.
 *
 * User rows carry `message`; assistant rows carry `response.message` plus the
 * persisted turn status. The endpoint does not return `agent_id`, so history
 * cannot restore which agent originally served a reopened conversation.
 */
export interface ChatHistoryResponseMessage {
  id: string;
  role: 'user' | 'assistant' | string;
  message?: string | null;
  response?: {
    message?: string | null;
    success?: boolean | null;
    error_code?: string | null;
    outcome?: string | null;
    failure_reason?: string | null;
    metadata?: {
      document_sources?: unknown[];
      [key: string]: unknown;
    } | null;
  } | string | null;
  timestamp?: string | null;
  reasoning?: string | null;
  workbook_result?: unknown;
  execution_id?: string | null;
}

export interface ChatHistoryResponse {
  session_id: string;
  messages: ChatHistoryResponseMessage[];
  timestamp: string;
}

export interface SendChatMessageParams {
  agentId: string;
  message: string;
  /** Real signed-in user id from AuthContext. Required by the request schema. */
  userId: string;
  sessionId?: string;
  /** Mint once for a submitted turn; reuse only if retrying that same turn. */
  requestId?: string;
  context?: Record<string, unknown>;
  images?: string[];
}

/** Stable request id for a single submitted chat turn. */
export function createChatRequestId(): string {
  const cryptoObject =
    typeof globalThis !== 'undefined' ? (globalThis as any).crypto : undefined;
  if (cryptoObject && typeof cryptoObject.randomUUID === 'function') {
    return cryptoObject.randomUUID();
  }
  return `req_${Date.now()}_${Math.random().toString(36).slice(2)}`;
}

function getErrorMessage(error: any, fallback: string): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message;
    if (typeof detail.detail === 'string' && detail.detail.trim()) return detail.detail;
    if (typeof detail.error === 'string' && detail.error.trim()) return detail.error;
    if (
      detail.error &&
      typeof detail.error === 'object' &&
      typeof detail.error.message === 'string' &&
      detail.error.message.trim()
    ) {
      return detail.error.message;
    }
  }
  if (typeof error?.message === 'string' && error.message.trim()) return error.message;
  return fallback;
}

/**
 * apiService flattens transport failures into `error`, but FastAPI's `detail`
 * can itself be an object (for example the 409 request-id conflict envelope).
 * Coerce that into human-readable text before it reaches a message bubble.
 */
function normalizeApiError(error: unknown, fallback: string): string {
  if (typeof error === 'string' && error.trim()) return error;
  if (error && typeof error === 'object') {
    return getErrorMessage(
      { response: { data: { detail: error } } },
      fallback
    );
  }
  return fallback;
}

class AgentService {
  /**
   * Get list of agents with optional filtering
   */
  async getAgents(filters?: AgentFilters): Promise<ApiResponse<Agent[]>> {
    try {
      // The mounted catalogue endpoint only supports `category` server-side.
      // Do not send maturity/status/capability/search/sort parameters it
      // silently ignores; apply the filters we can prove from real fields
      // below.
      const params: Record<string, string> = {};
      if (filters?.category) {
        params.category = filters.category;
      }

      const response = await apiService.get<unknown>('/api/agents/', { params });
      const unwrapped = unwrapCatalogueResponse<unknown>(
        response,
        'Failed to fetch agents',
      );
      if (!unwrapped.success) {
        return unwrapped as ApiResponse<Agent[]>;
      }

      const payload = unwrapped.data;
      if (!Array.isArray(payload)) {
        // Preserve the honest "no usable payload" result instead of turning
        // a contract failure into an empty-but-successful catalogue.
        return { success: true, data: null as unknown as Agent[] };
      }

      const agents = payload.map(normalizeAgent);
      return { success: true, data: applyAgentFilters(agents, filters) };
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch agents',
      };
    }
  }

  /**
   * Get agent by ID
   */
  async getAgent(agentId: string): Promise<ApiResponse<Agent>> {
    try {
      const response = await apiService.get<unknown>(
        `/api/agents/${agentId}`,
      );
      const unwrapped = unwrapCatalogueResponse<unknown>(
        response,
        'Failed to fetch agent',
      );
      if (!unwrapped.success) {
        return unwrapped as ApiResponse<Agent>;
      }

      if (
        !unwrapped.data ||
        typeof unwrapped.data !== 'object' ||
        Array.isArray(unwrapped.data)
      ) {
        return {
          success: true,
          data: unwrapped.data as unknown as Agent,
        };
      }

      return { success: true, data: normalizeAgent(unwrapped.data) };
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch agent',
      };
    }
  }

  /**
   * Get recent chat sessions
   */
  async getChatSessions(limit: number = 20): Promise<ApiResponse<ChatSession[]>> {
    try {
      const response = await apiService.get<ChatSession[]>('/api/chat/sessions', {
        params: { limit },
      });
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch chat sessions',
      };
    }
  }

  /**
   * Get chat session by ID
   */
  async getChatSession(sessionId: string): Promise<ApiResponse<ChatSession>> {
    try {
      const response = await apiService.get<ChatSession>(`/api/chat/sessions/${sessionId}`);
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch chat session',
      };
    }
  }

  /**
   * Load a session's durable history.
   *
   * GET /api/chat/history/{session_id} authenticates with the bearer token and
   * enforces the durable session owner (403 for another user's session). The
   * optional user_id mirrors the web client, but the authenticated principal
   * remains the authority on the server.
   */
  async getChatHistory(
    sessionId: string,
    userId?: string
  ): Promise<ApiResponse<ChatHistoryResponse>> {
    const normalizedSessionId = normalizeSessionId(sessionId);
    if (!normalizedSessionId) {
      return {
        success: false,
        error: 'A valid session ID is required to load chat history.',
      };
    }

    try {
      const config: any = { timeout: CHAT_HISTORY_TIMEOUT_MS };
      if (userId) {
        config.params = { user_id: userId };
      }
      const response = await apiService.get<ChatHistoryResponse>(
        `/api/chat/history/${encodeURIComponent(normalizedSessionId)}`,
        config
      );
      if (!response.success && typeof response.error !== 'string') {
        return {
          success: false,
          error: normalizeApiError(
            response.error,
            'Failed to load chat history'
          ),
        };
      }
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: getErrorMessage(error, 'Failed to load chat history'),
      };
    }
  }

  /**
   * Send a chat turn through the same signed-in endpoint the web client uses:
   * POST /api/chat/message. The selected agent travels as the top-level
   * `agent_id`, and the signed-in user id satisfies the request schema.
   */
  async sendMessage(
    params: SendChatMessageParams
  ): Promise<ApiResponse<ChatMessageResponse>> {
    const userId = params.userId?.trim() ?? '';
    if (!userId) {
      return {
        success: false,
        error: 'A signed-in user is required to send a chat message.',
      };
    }
    if (!params.agentId) {
      return {
        success: false,
        error: 'Select an agent before sending a message.',
      };
    }

    const payload: ChatMessageRequest = {
      message: params.message,
      user_id: userId,
      agent_id: params.agentId,
      request_id: params.requestId || createChatRequestId(),
    };

    const sessionId = normalizeSessionId(params.sessionId);
    if (sessionId) payload.session_id = sessionId;
    if (params.context) payload.context = params.context;
    if (params.images && params.images.length > 0) {
      payload.images = params.images.slice(0, 2);
    }

    try {
      const response = await apiService.post<ChatMessageResponse>(
        '/api/chat/message',
        payload,
        { timeout: CHAT_MESSAGE_TIMEOUT_MS }
      );
      if (!response.success && typeof response.error !== 'string') {
        return {
          success: false,
          error: normalizeApiError(response.error, 'Failed to send message'),
        };
      }
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: getErrorMessage(error, 'Failed to send message'),
      };
    }
  }

  /**
   * Get episode context for a message
   */
  async getEpisodeContext(
    agentId: string,
    query: string,
    limit: number = 5
  ): Promise<ApiResponse<EpisodeContext[]>> {
    try {
      const response = await apiService.post<EpisodeContext[]>('/api/episodes/retrieve/contextual', {
        agent_id: agentId,
        query,
        limit,
        include_canvas_context: true,
        include_feedback_context: true,
      });
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch episode context',
      };
    }
  }

  /**
   * Create new chat session
   */
  async createChatSession(agentId: string): Promise<ApiResponse<ChatSession>> {
    try {
      const response = await apiService.post<ChatSession>('/api/chat/sessions', {
        agent_id: agentId,
      });
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to create chat session',
      };
    }
  }

  /**
   * Delete chat session
   */
  async deleteChatSession(sessionId: string): Promise<ApiResponse<void>> {
    try {
      const response = await apiService.delete<void>(`/api/chat/sessions/${sessionId}`);
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to delete chat session',
      };
    }
  }

  /**
   * Get agent capabilities
   */
  async getAgentCapabilities(agentId: string): Promise<ApiResponse<string[]>> {
    try {
      const response = await apiService.get<string[]>(`/api/agents/${agentId}/capabilities`);
      return response;
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch agent capabilities',
      };
    }
  }

  /**
   * Get available agents for quick select
   */
  async getAvailableAgents(): Promise<ApiResponse<Agent[]>> {
    try {
      // /api/agents/mobile/list was never mounted. Selection uses the same
      // mounted catalogue endpoint as the list screen.
      const response = await apiService.get<unknown>('/api/agents/');
      const unwrapped = unwrapCatalogueResponse<unknown>(
        response,
        'Failed to fetch available agents',
      );
      if (!unwrapped.success) {
        return unwrapped as ApiResponse<Agent[]>;
      }

      const payload = unwrapped.data;
      if (!Array.isArray(payload)) {
        return { success: true, data: null as unknown as Agent[] };
      }

      return { success: true, data: payload.map(normalizeAgent) };
    } catch (error: any) {
      return {
        success: false,
        error: error.message || 'Failed to fetch available agents',
      };
    }
  }
}

// Export singleton instance
export const agentService = new AgentService();
export default agentService;
