/**
 * Agent Service Tests
 *
 * Tests for agent API communication service:
 * - Agent list retrieval with authentication
 * - Agent detail retrieval
 * - Sending agent messages with streaming responses
 * - Offline handling (queue when offline, sync when reconnected)
 * - Request/response validation
 * - Error handling for 401 (auth error), 500, network errors
 *
 * Note: Uses global mocks from jest.setup.js
 */

import { agentService, CHAT_MESSAGE_TIMEOUT_MS } from '../../services/agentService';
import { AgentMaturity, AgentStatus } from '../../types/agent';
import { apiService } from '../../services/api';

// Mock the apiService
jest.mock('../../services/api');

// Mock fetch
global.fetch = jest.fn();

describe('AgentService', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    // Reset global mocks
    (global as any).__resetAsyncStorageMock?.();
  });

  // ========================================================================
  // Agent List Retrieval Tests
  // ========================================================================

  describe('getAgents', () => {
    const envelope = <T>(data: T) => ({
      success: true,
      data,
      message: 'Retrieved agents',
    });

    test('unwraps the BaseAPIRouter envelope and preserves the real list', async () => {
      const rawAgents = [
        {
          id: 'agent_1',
          name: 'Test Agent 1',
          description: 'A test automation agent',
          status: 'AUTONOMOUS',
          category: 'automation',
          last_run: '2026-01-01T12:00:00Z',
        },
        {
          id: 'agent_2',
          name: 'Test Agent 2',
          description: 'A runtime-status agent',
          status: 'online',
        },
      ];

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope(rawAgents),
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(true);
      expect(result.data).toHaveLength(2);
      expect(result.data?.[0]).toMatchObject({
        id: 'agent_1',
        name: 'Test Agent 1',
        description: 'A test automation agent',
        category: 'automation',
        maturity_level: AgentMaturity.AUTONOMOUS,
        // A canonical tier is maturity, not availability.
        status: AgentStatus.UNKNOWN,
        last_execution_at: '2026-01-01T12:00:00Z',
      });
      // Runtime label is availability, not maturity.
      expect(result.data?.[1].maturity_level).toBe(AgentMaturity.UNKNOWN);
      expect(result.data?.[1].status).toBe(AgentStatus.ONLINE);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('accepts direct array payloads without double-wrapping', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: [{ id: 'agent_1', name: 'Test Agent', status: 'SUPERVISED' }],
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(true);
      expect(result.data?.[0]).toMatchObject({
        id: 'agent_1',
        maturity_level: AgentMaturity.SUPERVISED,
        status: AgentStatus.UNKNOWN,
      });
    });

    test('sends category, the only server-supported filter', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([]),
      });

      await agentService.getAgents({ category: 'research' });

      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: { category: 'research' },
      });
    });

    test('applies maturity filtering locally without inventing query params', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([
          { id: 'agent_1', name: 'Autonomous', status: 'AUTONOMOUS' },
          { id: 'agent_2', name: 'Supervised', status: 'SUPERVISED' },
        ]),
      });

      const result = await agentService.getAgents({
        maturity: AgentMaturity.AUTONOMOUS,
      });

      expect(result.success).toBe(true);
      expect(result.data?.map((agent) => agent.id)).toEqual(['agent_1']);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('availability filtering only matches real availability values', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([
          { id: 'agent_1', name: 'Online', status: 'online' },
          { id: 'agent_2', name: 'Student', status: 'STUDENT' },
        ]),
      });

      const result = await agentService.getAgents({ status: AgentStatus.ONLINE });

      expect(result.success).toBe(true);
      expect(result.data?.map((agent) => agent.id)).toEqual(['agent_1']);
      // The tier row must not be treated as offline/unknown availability.
      expect(result.data?.[0].maturity_level).toBe(AgentMaturity.UNKNOWN);
    });

    test('applies capability filtering only when capabilities were reported', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([
          {
            id: 'agent_1',
            name: 'Agent One',
            status: 'AUTONOMOUS',
            capabilities: [
              { name: 'browser_automation', description: '', enabled: true },
            ],
          },
          { id: 'agent_2', name: 'Agent Two', status: 'AUTONOMOUS' },
        ]),
      });

      const result = await agentService.getAgents({
        capability: 'browser_automation',
      });

      expect(result.data?.map((agent) => agent.id)).toEqual(['agent_1']);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('applies search locally', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([
          { id: 'agent_1', name: 'Test Agent', description: 'automation' },
          { id: 'agent_2', name: 'Other Agent', description: 'research' },
        ]),
      });

      const result = await agentService.getAgents({ search_query: 'test agent' });

      expect(result.data?.map((agent) => agent.id)).toEqual(['agent_1']);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('applies sorting locally', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([
          { id: 'zebra', name: 'Zebra', status: 'INTERN' },
          { id: 'alpha', name: 'Alpha', status: 'INTERN' },
        ]),
      });

      const result = await agentService.getAgents({
        sort_by: 'name',
        sort_order: 'asc',
      });

      expect(result.data?.map((agent) => agent.name)).toEqual(['Alpha', 'Zebra']);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('does not send unsupported filters to the catalogue endpoint', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: envelope([]),
      });

      await agentService.getAgents({
        maturity: AgentMaturity.AUTONOMOUS,
        status: AgentStatus.ONLINE,
        capability: 'browser_automation',
        search_query: 'test',
        sort_by: 'name',
        sort_order: 'asc',
      });

      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('surfaces an enveloped failure', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: {
          success: false,
          error: { message: 'Agent catalogue unavailable' },
        },
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Agent catalogue unavailable');
    });

    test('should handle API error', async () => {
      const errorMessage = 'Network error';

      (apiService.get as jest.Mock).mockRejectedValue(new Error(errorMessage));

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe(errorMessage);
    });

    test('should return default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch agents');
    });
  });

  // ========================================================================
  // Agent Detail Retrieval Tests
  // ========================================================================

  describe('getAgent', () => {
    test('unwraps and normalizes the mounted detail endpoint', async () => {
      const mockAgent = {
        id: 'agent_1',
        name: 'Test Agent',
        description: 'Detail agent',
        status: 'AUTONOMOUS',
        category: 'automation',
        confidence_score: 0.9,
        version: 3,
        last_run: '2026-01-01T00:00:00Z',
        module_path: 'agents.test',
        class_name: 'TestAgent',
      };

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: {
          success: true,
          data: mockAgent,
          message: 'Agent retrieved successfully',
        },
      });

      const result = await agentService.getAgent('agent_1');

      expect(result.success).toBe(true);
      expect(result.data).toMatchObject({
        id: 'agent_1',
        name: 'Test Agent',
        description: 'Detail agent',
        category: 'automation',
        maturity_level: AgentMaturity.AUTONOMOUS,
        status: AgentStatus.UNKNOWN,
        confidence_score: 0.9,
        version: 3,
        last_execution_at: '2026-01-01T00:00:00Z',
        module_path: 'agents.test',
        class_name: 'TestAgent',
      });
      // The detail projection does not provide capabilities; do not invent them.
      expect(result.data?.capabilities).toBeUndefined();
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/agent_1');
    });

    test('keeps the raw status for transparency', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: { success: true, data: { id: 'agent_1', name: 'A', status: 'running' } },
      });

      const result = await agentService.getAgent('agent_1');

      expect(result.data?.raw_status).toBe('running');
      expect(result.data?.status).toBe('running');
      expect(result.data?.maturity_level).toBe(AgentMaturity.UNKNOWN);
    });

    test('should handle agent not found', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: false,
        error: 'Agent not found',
      });

      const result = await agentService.getAgent('non_existent');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Agent not found');
    });

    test('should handle network error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error('Network error'));

      const result = await agentService.getAgent('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Network error');
    });
  });

  // ========================================================================
  // Chat Session Tests
  // ========================================================================

  describe('Chat Sessions', () => {
    test('should fetch recent chat sessions', async () => {
      const mockSessions = [
        {
          id: 'session_1',
          agent_id: 'agent_1',
          created_at: '2026-01-01T00:00:00Z',
        },
        {
          id: 'session_2',
          agent_id: 'agent_2',
          created_at: '2026-01-02T00:00:00Z',
        },
      ];

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: mockSessions,
      });

      const result = await agentService.getChatSessions(20);

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockSessions);
      expect(apiService.get).toHaveBeenCalledWith('/api/chat/sessions', {
        params: { limit: 20 },
      });
    });

    test('should fetch chat session by ID', async () => {
      const mockSession = {
        id: 'session_1',
        agent_id: 'agent_1',
        messages: [],
      };

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: mockSession,
      });

      const result = await agentService.getChatSession('session_1');

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockSession);
      expect(apiService.get).toHaveBeenCalledWith('/api/chat/sessions/session_1');
    });

    test('should create new chat session', async () => {
      const mockSession = {
        id: 'new_session_1',
        agent_id: 'agent_1',
        created_at: '2026-01-01T00:00:00Z',
      };

      (apiService.post as jest.Mock).mockResolvedValue({
        success: true,
        data: mockSession,
      });

      const result = await agentService.createChatSession('agent_1');

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockSession);
      expect(apiService.post).toHaveBeenCalledWith('/api/chat/sessions', {
        agent_id: 'agent_1',
      });
    });

    test('should delete chat session', async () => {
      (apiService.delete as jest.Mock).mockResolvedValue({
        success: true,
        data: undefined,
      });

      const result = await agentService.deleteChatSession('session_1');

      expect(result.success).toBe(true);
      expect(apiService.delete).toHaveBeenCalledWith('/api/chat/sessions/session_1');
    });

    test('should handle session not found error', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: false,
        error: 'Session not found',
      });

      const result = await agentService.getChatSession('non_existent');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Session not found');
    });
  });

  // ========================================================================
  // Send Message Tests
  // ========================================================================

  describe('sendMessage', () => {
    const buildChatResponse = (overrides: Record<string, any> = {}) => ({
      success: true,
      message: 'Hello! How can I help you?',
      session_id: 'session_1',
      intent: 'general',
      confidence: 0.92,
      suggested_actions: [],
      requires_confirmation: false,
      next_steps: [],
      timestamp: '2026-01-01T00:00:00Z',
      ...overrides,
    });

    test('should send a signed message through POST /api/chat/message', async () => {
      const mockResponse = buildChatResponse();

      (apiService.post as jest.Mock).mockResolvedValue({
        success: true,
        data: mockResponse,
      });

      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Hello, agent!',
        userId: 'user_1',
        sessionId: 'session_1',
        requestId: 'request_1',
        context: { platform: 'mobile' },
      });

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockResponse);
      expect(apiService.post).toHaveBeenCalledWith(
        '/api/chat/message',
        {
          message: 'Hello, agent!',
          user_id: 'user_1',
          agent_id: 'agent_1',
          request_id: 'request_1',
          session_id: 'session_1',
          context: { platform: 'mobile' },
        },
        { timeout: CHAT_MESSAGE_TIMEOUT_MS }
      );
    });

    test('should omit empty/new session ids and mint a request id', async () => {
      const mockResponse = buildChatResponse({ session_id: 'new_session_1' });

      (apiService.post as jest.Mock).mockResolvedValue({
        success: true,
        data: mockResponse,
      });

      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Test message',
        userId: 'user_1',
        sessionId: 'new',
      });

      expect(result.success).toBe(true);

      const [url, payload, config] = (apiService.post as jest.Mock).mock.calls[0];
      expect(url).toBe('/api/chat/message');
      expect(payload).toMatchObject({
        message: 'Test message',
        user_id: 'user_1',
        agent_id: 'agent_1',
      });
      expect(payload.request_id).toEqual(expect.any(String));
      expect(payload).not.toHaveProperty('session_id');
      expect(config).toEqual({ timeout: CHAT_MESSAGE_TIMEOUT_MS });
    });

    test('should require a signed-in user id before calling the API', async () => {
      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Test',
        userId: '',
      });

      expect(result.success).toBe(false);
      expect(result.error).toBe(
        'A signed-in user is required to send a chat message.'
      );
      expect(apiService.post).not.toHaveBeenCalled();
    });

    test('should handle send message error', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(
        new Error('Failed to send message')
      );

      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Test',
        userId: 'user_1',
      });

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to send message');
    });

    test('should normalize a structured detail error from a failed request', async () => {
      (apiService.post as jest.Mock).mockResolvedValue({
        success: false,
        error: {
          detail: 'Request id was already used for a different message.',
        },
      });

      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Test',
        userId: 'user_1',
        requestId: 'request_1',
      });

      expect(result.success).toBe(false);
      expect(result.error).toBe(
        'Request id was already used for a different message.'
      );
    });
  });

  // ========================================================================
  // Episode Context Tests
  // ========================================================================

  describe('getEpisodeContext', () => {
    test('should fetch episode context successfully', async () => {
      const mockContext = [
        {
          episode_id: 'ep_1',
          summary: 'Previous interaction',
          relevance_score: 0.95,
        },
      ];

      (apiService.post as jest.Mock).mockResolvedValue({
        success: true,
        data: mockContext,
      });

      const result = await agentService.getEpisodeContext('agent_1', 'test query', 5);

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockContext);
      expect(apiService.post).toHaveBeenCalledWith(
        '/api/episodes/retrieve/contextual',
        {
          agent_id: 'agent_1',
          query: 'test query',
          limit: 5,
          include_canvas_context: true,
          include_feedback_context: true,
        }
      );
    });

    test('should use default limit if not provided', async () => {
      (apiService.post as jest.Mock).mockResolvedValue({
        success: true,
        data: [],
      });

      await agentService.getEpisodeContext('agent_1', 'test query');

      expect(apiService.post).toHaveBeenCalledWith(
        '/api/episodes/retrieve/contextual',
        {
          agent_id: 'agent_1',
          query: 'test query',
          limit: 5,
          include_canvas_context: true,
          include_feedback_context: true,
        }
      );
    });

    test('should handle episode context error', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(
        new Error('Failed to fetch episodes')
      );

      const result = await agentService.getEpisodeContext('agent_1', 'test');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch episodes');
    });
  });

  // ========================================================================
  // Agent Capabilities Tests
  // ========================================================================

  describe('getAgentCapabilities', () => {
    test('should fetch agent capabilities successfully', async () => {
      const mockCapabilities = [
        'browser_automation',
        'canvas_presentations',
        'device_control',
      ];

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: mockCapabilities,
      });

      const result = await agentService.getAgentCapabilities('agent_1');

      expect(result.success).toBe(true);
      expect(result.data).toEqual(mockCapabilities);
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/agent_1/capabilities');
    });

    test('should handle capabilities fetch error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(
        new Error('Failed to fetch capabilities')
      );

      const result = await agentService.getAgentCapabilities('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch capabilities');
    });
  });

  // ========================================================================
  // Available Agents Tests
  // ========================================================================

  describe('getAvailableAgents', () => {
    test('uses the mounted catalogue endpoint and returns a selectable array', async () => {
      const rawAgents = [
        { id: 'agent_1', name: 'Mobile Agent 1', status: 'STUDENT' },
        { id: 'agent_2', name: 'Mobile Agent 2', status: 'online' },
      ];

      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: {
          success: true,
          data: rawAgents,
          message: 'Retrieved 2 agents',
        },
      });

      const result = await agentService.getAvailableAgents();

      expect(result.success).toBe(true);
      expect(Array.isArray(result.data)).toBe(true);
      expect(result.data).toHaveLength(2);
      expect(result.data?.[0]).toMatchObject({
        id: 'agent_1',
        name: 'Mobile Agent 1',
        maturity_level: AgentMaturity.STUDENT,
        status: AgentStatus.UNKNOWN,
      });
      // This is the exact shape AgentChatScreen selects via response.data[0].
      expect(result.data?.[0].id).toBe('agent_1');
      expect(apiService.get).toHaveBeenCalledWith('/api/agents/');
    });

    test('does not treat the envelope itself as the agent list', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: {
          success: true,
          data: [],
          message: 'Retrieved 0 agents',
        },
      });

      const result = await agentService.getAvailableAgents();

      expect(result.success).toBe(true);
      expect(result.data).toEqual([]);
    });

    test('should handle available agents error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(
        new Error('Failed to fetch available agents')
      );

      const result = await agentService.getAvailableAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch available agents');
    });
  });

  // ========================================================================
  // Offline Handling Tests
  // ========================================================================

  describe('Offline Handling', () => {
    test('should queue request when offline', async () => {
      // TODO: Implement offline queue handling
      // This test is a placeholder for future offline functionality
      // For now, we just verify the service returns an error when offline

      (apiService.get as jest.Mock).mockRejectedValue(
        new Error('Network request failed')
      );

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toContain('Network request failed');
    });

    // NOTE: Additional offline tests to implement when offline queue is added:
    // - test('should queue requests when NetInfo shows disconnected')
    // - test('should sync queued requests when reconnected')
    // - test('should handle queue size limits')
    // - test('should persist queue to AsyncStorage')
  });

  // ========================================================================
  // Error Handling Tests
  // ========================================================================

  describe('Error Handling', () => {
    test('should handle 401 authentication error', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: false,
        error: 'Authentication required',
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Authentication required');
    });

    test('should handle 500 server error', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: false,
        error: 'Internal server error',
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Internal server error');
    });

    test('should handle network timeout', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(
        new Error('Request timeout')
      );

      const result = await agentService.getAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Request timeout');
    });

    test('should handle malformed response', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({
        success: true,
        data: null,
      });

      const result = await agentService.getAgents();

      expect(result.success).toBe(true);
      expect(result.data).toBeNull();
    });
  });

  // ========================================================================
  // Coverage Wave Additions (branch completion)
  // ========================================================================

  describe('Coverage Wave Additions', () => {
    test('getAgents omits maturity_level and status when set to ALL', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({ success: true, data: [] });

      await agentService.getAgents({ maturity: 'ALL', status: 'ALL' });

      expect(apiService.get).toHaveBeenCalledWith('/api/agents/', {
        params: {},
      });
    });

    test('getChatSessions uses default limit of 20 when no argument passed', async () => {
      (apiService.get as jest.Mock).mockResolvedValue({ success: true, data: [] });

      await agentService.getChatSessions();

      expect(apiService.get).toHaveBeenCalledWith('/api/chat/sessions', {
        params: { limit: 20 },
      });
    });

    test('getChatSessions returns default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getChatSessions();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch chat sessions');
    });

    test('getChatSession returns default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getChatSession('session_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch chat session');
    });

    test('getAgent returns default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getAgent('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch agent');
    });

    test('sendMessage returns default error message on unknown error', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.sendMessage({
        agentId: 'agent_1',
        message: 'Test',
        userId: 'user_1',
      });

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to send message');
    });

    test('getEpisodeContext returns default error message on unknown error', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getEpisodeContext('agent_1', 'test');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch episode context');
    });

    test('createChatSession handles error with message', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(new Error('create failed'));

      const result = await agentService.createChatSession('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('create failed');
    });

    test('createChatSession returns default error message on unknown error', async () => {
      (apiService.post as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.createChatSession('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to create chat session');
    });

    test('deleteChatSession returns default error message on unknown error', async () => {
      (apiService.delete as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.deleteChatSession('session_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to delete chat session');
    });

    test('getAgentCapabilities returns default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getAgentCapabilities('agent_1');

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch agent capabilities');
    });

    test('getAvailableAgents returns default error message on unknown error', async () => {
      (apiService.get as jest.Mock).mockRejectedValue(new Error());

      const result = await agentService.getAvailableAgents();

      expect(result.success).toBe(false);
      expect(result.error).toBe('Failed to fetch available agents');
    });
  });

  // ========================================================================
  // Streaming Tests (TODO)
  // ========================================================================

  describe('Streaming Responses', () => {
    test('TODO: should handle streaming responses', () => {
      // TODO: Implement streaming response tests
      // Streaming responses are not yet implemented in agentService
      // When implemented, test:
      // - Server-Sent Events (SSE) handling
      // - Chunked response parsing
      // - Stream interruption and resume
      // - Progress callbacks
      expect(true).toBe(true);
    });
  });
});
