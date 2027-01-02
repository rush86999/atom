/**
 * useChatInterface Hook Tests
 *
 * The real useChatInterface hook calls apiClient (axios, baseURL
 * http://127.0.0.1:8000) via a dynamic import of lib/api-client for history,
 * sending messages, renaming sessions, and feedback.
 *
 * The old suite tried to intercept those axios requests with a second MSW
 * setupServer whose wildcard handlers never matched, so every API call hung
 * and timed out. We mock lib/api-client directly instead.
 */

import { renderHook, act, waitFor } from '@testing-library/react';
import { useChatInterface } from '../useChatInterface';

// Mutable WebSocket-hook state: tests drive lastMessage/isConnected into the
// hook by reassigning this object and re-rendering (the hook reads it fresh
// on every render via the mocked useWebSocket).
let mockWsState: any = {
  isConnected: false,
  lastMessage: null,
  streamingContent: '',
  subscribe: jest.fn(),
};

// Stable toast mock: a per-call jest.fn() inside useToast() would change the
// toast identity on every render, so calls recorded by an older render's toast
// would be invisible via result.current.toast after a re-render.
const mockToastFn = jest.fn();

// Mock dependencies
// WebSocket event delivery. The hook registers through the socket's
// `onMessage` listener (the lossless path — a single `lastMessage` state slot
// coalesces a token burst, so it cannot express "these 5 frames arrived").
// `emit` therefore hands the frame to every registered listener, which is
// exactly what useWebSocket does on the wire.
const wsListeners = new Set<(m: any) => void>();
const emit = (frame: any) => {
  act(() => { wsListeners.forEach((h) => h(frame)); });
};
const onMessage = (handler: (m: any) => void) => {
  wsListeners.add(handler);
  return () => { wsListeners.delete(handler); };
};

jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: () => ({ ...mockWsState, onMessage }),
}));

jest.mock('@/components/ui/use-toast', () => ({
  useToast: () => ({
    toast: mockToastFn,
  }),
}));

jest.mock('@/hooks/useFileUpload', () => ({
  useFileUpload: () => ({
    uploadFile: jest.fn(),
    isUploading: false,
  }),
}));

// Mock the apiClient the hook imports dynamically from lib/api-client.
jest.mock('../../../lib/api-client', () => ({
  apiClient: {
    get: jest.fn(),
    post: jest.fn(),
    patch: jest.fn(),
  },
}));

import { apiClient } from '../../../lib/api-client';
const mockGet = apiClient.get as jest.Mock;
const mockPost = apiClient.post as jest.Mock;
const mockPatch = apiClient.patch as jest.Mock;

describe('useChatInterface', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    wsListeners.clear();
    mockWsState = {
      isConnected: false,
      lastMessage: null,
      streamingContent: '',
      subscribe: jest.fn(),
    };

    // Default GET behavior: history + session-title background fetch.
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                message: 'Hello',
                response: { message: 'Hi there!', suggested_actions: [] },
                timestamp: '2024-01-01T00:00:00Z',
              },
            ],
          },
        });
      }
      if (url.includes('/api/chat/sessions/')) {
        return Promise.resolve({
          status: 200,
          data: { title: 'Test Session' },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    // Default POST behavior: /api/chat/message succeeds and /api/chat/feedback
    // succeeds.
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            message: 'Test response',
            session_id: 'test-session-123',
          },
        });
      }
      if (url === '/api/chat/feedback') {
        return Promise.resolve({ status: 200, data: { success: true } });
      }
      return Promise.resolve({ data: { success: true } });
    });

    mockPatch.mockImplementation(() =>
      Promise.resolve({ data: { success: true } })
    );
  });

  // Test 1: initializes with default state
  test('initializes with default state', () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    expect(result.current.input).toBe('');
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.messages).toHaveLength(1); // Welcome message
    expect(result.current.messages[0].type).toBe('assistant');
    expect(result.current.sessionTitle).toBe('New Chat');
  });

  // Test 2: loads session history when sessionId provided
  test('loads session history when sessionId provided', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'test-session-123', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.length).toBeGreaterThan(0);
    });

    await waitFor(() => {
      expect(result.current.sessionTitle).toBe('Test Session');
    });
  });

  // Test 3: sends message successfully
  test('sends message successfully', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'test-session', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Test message');
    });

    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content === 'Test message')).toBe(true);
    });

    expect(result.current.input).toBe('');
  });

  // Test 4: does not send empty message
  test('does not send empty message', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    const initialLength = result.current.messages.length;

    await act(async () => {
      await result.current.handleSend();
    });

    expect(result.current.messages.length).toBe(initialLength);
  });

  // Test 5: stops message processing
  test('stops message processing', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.handleStop();
    });

    expect(result.current.isProcessing).toBe(false);
    expect(result.current.messages.some(m => m.content.includes('stopped by user'))).toBe(true);
  });

  // Test 6: handles title editing
  test('handles title editing', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'test-session', initialAgentId: null })
    );

    await act(async () => {
      result.current.setIsEditingTitle(true);
      result.current.setTempTitle('New Title');
    });

    await act(async () => {
      await result.current.handleTitleSave();
    });

    expect(result.current.isEditingTitle).toBe(false);
    expect(result.current.sessionTitle).toBe('New Title');
  });

  // Test 7: handles feedback submission
  test('handles feedback submission', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      await result.current.handleFeedback('msg-123', 'thumbs_up', 'Great!');
    });

    // Should not throw error
    expect(result.current.toast).toHaveBeenCalled();
  });

  // Test 8: updates input value
  test('updates input value', () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    act(() => {
      result.current.setInput('New input');
    });

    expect(result.current.input).toBe('New input');
  });

  // Test 9: toggles voice mode
  test('toggles voice mode', () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    expect(result.current.isVoiceModeOpen).toBe(false);

    act(() => {
      result.current.setIsVoiceModeOpen(true);
    });

    expect(result.current.isVoiceModeOpen).toBe(true);
  });

  // Test 10: handles active attachments
  test('handles active attachments', () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    const attachment = { id: '1', title: 'test.pdf' };

    act(() => {
      result.current.setActiveAttachments([attachment]);
    });

    expect(result.current.activeAttachments).toEqual([attachment]);
  });

  // Test 11: handles API error on message send
  test('handles API error on message send', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({ data: { success: false, error: 'API error' } });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'test-session', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Test message');
    });

    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content.includes('error'))).toBe(true);
    });

    expect(result.current.isProcessing).toBe(false);
  });

  // Test 12: handles session creation callback
  test('handles session creation callback', async () => {
    const onSessionCreated = jest.fn();

    const { result } = renderHook(() =>
      useChatInterface({
        sessionId: 'old-session',
        initialAgentId: null,
        onSessionCreated
      })
    );

    await act(async () => {
      result.current.setInput('New chat message');
    });

    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      expect(onSessionCreated).toHaveBeenCalledWith('test-session-123');
    });
  });

  // Test 13: does not update title with empty string
  test('does not update title with empty string', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'test-session', initialAgentId: null })
    );

    // Wait for the background session-title fetch to resolve so originalTitle
    // reflects the loaded title before the empty save attempt.
    await waitFor(() => {
      expect(result.current.sessionTitle).toBe('Test Session');
    });
    const originalTitle = result.current.sessionTitle;

    await act(async () => {
      result.current.setIsEditingTitle(true);
      result.current.setTempTitle('   ');
    });

    await act(async () => {
      await result.current.handleTitleSave();
    });

    expect(result.current.sessionTitle).toBe(originalTitle);
    expect(result.current.isEditingTitle).toBe(false);
  });

  // Test 14: handles feedback API error
  test('handles feedback API error', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/feedback') {
        return Promise.reject(new Error('Failed to submit feedback'));
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      await result.current.handleFeedback('msg-123', 'thumbs_down');
    });

    // Should show error toast
    expect(result.current.toast).toHaveBeenCalled();
  });

  // Test 15: loads messages on mount with new session
  test('loads messages on mount with new session', () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    expect(result.current.messages.length).toBe(1);
    expect(result.current.messages[0].content).toContain('Hello');
    expect(result.current.sessionTitle).toBe('New Chat');
  });

  // Test 16: history items whose response is an object (not a string)
  test('parses history items with object responses', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                message: 'Hi',
                response: { message: 'Object reply', suggested_actions: ['act'] },
                timestamp: '2024-01-01T00:00:00Z',
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 's1', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content === 'Object reply')).toBe(true);
    });

    const assistant = result.current.messages.find(m => m.type === 'assistant' && m.content === 'Object reply');
    expect(assistant?.actions).toEqual(['act']);
  });

  // Test 16b: canonical signed history rows carry the nested assistant turn,
  // its model/provider, durable execution identity, actions, sources, and
  // reasoning without flattening any of them away.
  test('loads canonical signed history rows with response metadata', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                id: 'turn-1',
                role: 'user',
                timestamp: '2026-09-01T00:00:00Z',
                message: 'Canonical question',
                execution_id: 'exec-1',
                reasoning: 'Checked the calendar before answering',
                response: {
                  message: 'Canonical answer',
                  success: true,
                  outcome: 'completed',
                  model: 'deepseek-v4',
                  provider: 'opencode-go',
                  suggested_actions: [{ type: 'view_template', label: 'View Template' }],
                  metadata: {
                    document_sources: [
                      { resource_id: 'doc-1', file_name: 'notes.md' },
                    ],
                  },
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'signed-session', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content === 'Canonical answer')).toBe(true);
    });

    const user = result.current.messages.find(m => m.type === 'user' && m.content === 'Canonical question');
    const assistant = result.current.messages.find(m => m.type === 'assistant' && m.content === 'Canonical answer');

    expect(user?.id).toBe('turn-1');
    expect(assistant).toMatchObject({
      id: 'turn-1',
      model: 'deepseek-v4',
      provider: 'opencode-go',
      executionId: 'exec-1',
      reasoning: 'Checked the calendar before answering',
      actions: [{ type: 'view_template', label: 'View Template' }],
      documentSources: [{ resourceId: 'doc-1', fileName: 'notes.md' }],
    });
    expect(assistant?.reasoningTrace?.[0].thought).toBe('Checked the calendar before answering');
  });

  // Test 16c: a canonical signed failure reuses the existing error message
  // type and preserves the backend's failure classification.
  test('loads a failed canonical history response as an error message', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                id: 'turn-failed',
                role: 'user',
                timestamp: '2026-09-01T00:00:00Z',
                message: 'Why did it stop?',
                response: {
                  message: 'This turn ran past its time budget.',
                  success: false,
                  outcome: 'failed',
                  failure_reason: 'turn_budget_exceeded',
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'signed-failure', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some(
        m => m.type === 'error' && m.content === 'This turn ran past its time budget.'
      )).toBe(true);
    });

    const failed = result.current.messages.find(m => m.type === 'error');
    expect(failed?.errorCode).toBe('turn_budget_exceeded');
    expect(failed?.model).toBeUndefined();
    expect(failed?.provider).toBeUndefined();
  });

  // Test 16d: a persisted error_code takes precedence over the fallback
  // failure_reason/outcome classification for an outcome-failed turn.
  test('prefers persisted error_code over fallback failure classification', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                id: 'turn-outcome-failed',
                role: 'user',
                timestamp: '2026-09-02T00:00:00Z',
                message: 'Did the objective complete?',
                response: {
                  message: 'The turn objective was not met.',
                  success: false,
                  outcome: 'failed',
                  error_code: 'turn_objective_not_met',
                  failure_reason: 'fallback_failure_reason',
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'outcome-failed', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some(
        m => m.type === 'error' && m.content === 'The turn objective was not met.'
      )).toBe(true);
    });

    const failed = result.current.messages.find(m => m.type === 'error');
    expect(failed?.errorCode).toBe('turn_objective_not_met');
  });

  // Test 17: a 403 history error drops the stale session pointer and starts fresh
  test('clears the stale session pointer on 403 history errors', async () => {
    const onSessionCreated = jest.fn();
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.reject({ response: { status: 403 } });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    // Note: jsdom's localStorage is a Proxy — its methods cannot be spied
    // (jest.spyOn returns the raw function). The behavioral contract is the
    // fresh-session callback, asserted below.
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'stale-session', initialAgentId: null, onSessionCreated })
    );

    await waitFor(() => {
      expect(onSessionCreated).toHaveBeenCalledWith('new');
    });

    expect(mockToastFn).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Could not load history' })
    );
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 18: a generic history failure toasts without clearing the session
  test('toasts when history loading fails for non-403 errors', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.reject(new Error('network'));
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 's1', initialAgentId: null })
    );

    await waitFor(() => {
      expect(mockToastFn).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Could not load history' })
      );
    });

  });

  // Test 19: rename failures surface an error toast
  test('toasts an error when renaming the session fails', async () => {
    mockPatch.mockRejectedValue(new Error('rename failed'));

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 's1', initialAgentId: null })
    );

    await act(async () => {
      result.current.setIsEditingTitle(true);
      result.current.setTempTitle('New Name');
    });

    await act(async () => {
      await result.current.handleTitleSave();
    });

    expect(mockToastFn).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Error', variant: 'error' })
    );
    expect(result.current.isEditingTitle).toBe(false);
  });

  // Test 20: known provider/model recovery codes surface the provider banner
  test.each([
    {
      errorCode: 'no_llm_provider',
      recoveryUrl: '/settings/billing?reason=credits',
      message: 'You need an AI provider to do this.',
      expectedRecoveryUrl: '/settings/billing?reason=credits',
      expectedMessage: 'You need an AI provider to do this.',
      expectedMessageId: 'no-provider',
    },
    {
      errorCode: 'no_suitable_configured_model',
      recoveryUrl: '/settings/providers',
      message: undefined,
      expectedRecoveryUrl: '/settings/ai',
      expectedMessage: 'No enabled model can handle chat replies. Choose a chat-capable model in AI settings.',
      expectedMessageId: 'no-suitable-configured-model',
    },
  ])('surfaces $errorCode errors as a provider banner', async ({
    errorCode,
    recoveryUrl,
    message,
    expectedRecoveryUrl,
    expectedMessage,
    expectedMessageId,
  }) => {
    const onSessionCreated = jest.fn();
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            error_code: errorCode,
            ...(message ? { message } : {}),
            recovery_url: recoveryUrl,
            session_id: 'sess-9',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null, onSessionCreated })
    );

    await act(async () => {
      result.current.setInput('Write a plan');
    });
    let sendResult = true;
    await act(async () => {
      sendResult = await result.current.handleSend();
    });

    expect(sendResult).toBe(false);
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(result.current.providerError).toEqual({
      message: expectedMessage,
      recovery_url: expectedRecoveryUrl,
      error_code: errorCode,
    });
    expect(onSessionCreated).toHaveBeenCalledWith('sess-9');
    const refusal = result.current.messages.find(
      m => m.type === 'system' && m.content === expectedMessage
    );
    expect(refusal).toBeDefined();
    expect(refusal?.id.startsWith(`${expectedMessageId}-`)).toBe(true);
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 20b: repeated refused submissions get distinct per-turn message ids
  test('gives repeated provider banner refusals distinct message ids', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            error_code: 'no_llm_provider',
            message: 'You need an AI provider to do this.',
            recovery_url: '/settings/billing?reason=credits',
            session_id: 'sess-refused',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Write a plan');
    });
    await act(async () => {
      await result.current.handleSend();
    });
    await act(async () => {
      result.current.setInput('Write a plan');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const refusals = result.current.messages.filter(
      m => m.type === 'system' && m.content === 'You need an AI provider to do this.'
    );
    expect(refusals).toHaveLength(2);
    expect(new Set(refusals.map(m => m.id)).size).toBe(2);
    expect(result.current.providerError).toEqual({
      message: 'You need an AI provider to do this.',
      recovery_url: '/settings/billing?reason=credits',
      error_code: 'no_llm_provider',
    });
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 21: budget_exceeded appends an error-type message
  test('surfaces budget_exceeded as an error message', async () => {
    const onSessionCreated = jest.fn();
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            error_code: 'budget_exceeded',
            message: 'Budget limit reached',
            session_id: 'sess-b',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null, onSessionCreated })
    );

    await act(async () => {
      result.current.setInput('Go');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(onSessionCreated).toHaveBeenCalledWith('sess-b');
    expect(result.current.messages.some(m => m.type === 'error' && m.content.includes('Budget'))).toBe(true);
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 21b: turn_budget_exceeded renders a retryable error, not an empty reply
  test('surfaces turn_budget_exceeded as an error message', async () => {
    const onSessionCreated = jest.fn();
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: false,
            error_code: 'turn_budget_exceeded',
            message: 'This turn ran past its time budget before a reply could be generated. Please try again.',
            session_id: 'sess-tb',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null, onSessionCreated })
    );

    await act(async () => {
      result.current.setInput('Do a very slow thing');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(onSessionCreated).toHaveBeenCalledWith('sess-tb');
    expect(
      result.current.messages.some(
        m => m.type === 'error' && m.content.includes('time budget')
      )
    ).toBe(true);
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 22: a rejected send appends the generic error message
  test('appends a system error message when the chat API rejects', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.reject(new Error('connection refused'));
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 's1', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Hi');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content.includes('encountered an error'))).toBe(true);
    });
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 23: clearProviderError clears the banner
  test('clearProviderError clears the provider banner', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            error_code: 'no_llm_provider',
            message: 'You need an AI provider',
            recovery_url: '/settings/ai',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Hi');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(result.current.providerError).not.toBeNull();

    act(() => {
      result.current.clearProviderError();
    });

    expect(result.current.providerError).toBeNull();
  });

  // Test 24: handleRegenerate re-sends the original prompt and flags the old
  // response with an implicit thumbs_down
  test('regenerates by re-sending the original prompt', async () => {
    jest.useFakeTimers();
    try {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Original question');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const assistantMsg = result.current.messages.find(m => m.type === 'assistant' && m.id !== 'welcome');
    expect(assistantMsg).toBeDefined();

    // Advance the mocked clock so the regenerated exchange gets fresh ids
    // (message ids are Date.now()-based and would collide within the same ms).
    await act(async () => {
      jest.setSystemTime(Date.now() + 1000);
    });
    await act(async () => {
      await result.current.handleRegenerate(assistantMsg!.id);
    });

    // Implicit negative feedback recorded for the regenerated answer.
    expect(mockPost).toHaveBeenCalledWith(
      '/api/chat/feedback',
      expect.objectContaining({ feedback: 'thumbs_down', comment: 'regenerated' })
    );
    // The old exchange (user + assistant) was replayed: the final assistant
    // message is a fresh response, not the stale one.
    const finalAssistant = result.current.messages[result.current.messages.length - 1];
    expect(finalAssistant.type).toBe('assistant');
    expect(finalAssistant.id).not.toBe(assistantMsg!.id);
    expect(result.current.messages.some(m => m.type === 'user' && m.content === 'Original question')).toBe(true);
    } finally {
      jest.useRealTimers();
    }
  });

  // Test 25: regenerate is a no-op for unknown ids
  test('regenerate is a no-op for unknown message ids', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    await act(async () => {
      await result.current.handleRegenerate('does-not-exist');
    });

    expect(mockPost).not.toHaveBeenCalledWith('/api/chat/feedback', expect.anything());
    expect(result.current.messages.length).toBe(1); // welcome only
  });

  // Test 26: regenerate is a no-op when no user message precedes the target
  test('regenerate is a no-op when no user message precedes', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    // The welcome message is an assistant message with no user message before it.
    await act(async () => {
      await result.current.handleRegenerate('welcome');
    });

    expect(mockPost).not.toHaveBeenCalledWith('/api/chat/feedback', expect.anything());
    expect(result.current.messages.length).toBe(1);
  });

  // Test 27: a failed regenerate restores the original exchange
  test('restores the original exchange when regeneration fails', async () => {
    let sendCount = 0;
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        sendCount += 1;
        if (sendCount === 2) {
          return Promise.reject(new Error('regeneration failed'));
        }
        return Promise.resolve({
          data: { success: true, message: 'First response', session_id: 'test-session' },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Keep me');
    });
    await act(async () => {
      await result.current.handleSend();
    });
    const originalAssistant = result.current.messages.find(m => m.type === 'assistant' && m.id !== 'welcome');

    await act(async () => {
      await result.current.handleRegenerate(originalAssistant!.id);
    });

    // The original exchange is preserved after the failed re-generation.
    expect(result.current.messages.some(m => m.id === originalAssistant!.id)).toBe(true);
    expect(mockToastFn).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Regenerate failed', variant: 'error' })
    );
  });

  // Test 28: handleStop aborts the in-flight request and cancels on the backend
  test('handleStop aborts the in-flight request and notifies the backend', async () => {
    let capturedSignal: AbortSignal | undefined;
    mockPost.mockImplementation((url: string, _body?: any, config?: any) => {
      if (url === '/api/chat/message') {
        capturedSignal = config?.signal;
        return new Promise((resolve) => {
          // Never resolves on its own; the test stops the request.
          setTimeout(() => resolve({ data: { success: true, message: 'late' } }), 1000);
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 's1', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Do work');
    });
    let sendPromise: Promise<boolean>;
    act(() => {
      sendPromise = result.current.handleSend();
    });
    // Flush the dynamic-import microtask so the AbortController is armed.
    await act(async () => {});

    await act(async () => {
      await result.current.handleStop();
    });

    expect(capturedSignal?.aborted).toBe(true);
    expect(result.current.messages.some(m => m.content.includes('stopped by user'))).toBe(true);
    expect(result.current.isProcessing).toBe(false);

    // The backend cancel endpoint was hit.
    expect(mockPost).toHaveBeenCalledWith('/api/chat/cancel/s1');

    await act(async () => {
      await sendPromise;
    });
  });

  // Test 29: streaming:start/complete drive the stream lifecycle
  test('streaming start and complete append the assistant message', async () => {
    const { result, rerender } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    emit({ type: 'streaming:start', id: 'stream-1' });

    await waitFor(() => {
      expect(result.current.currentStreamId).toBe('stream-1');
    });

    emit({ type: 'streaming:complete', id: 'stream-1', content: 'Streamed answer' });

    await waitFor(() => {
      expect(result.current.messages.some(m => m.type === 'assistant' && m.content === 'Streamed answer')).toBe(true);
    });
    expect(result.current.currentStreamId).toBeNull();
    expect(result.current.isProcessing).toBe(false);
  });

  // Test 30: streaming:complete does not duplicate a REST-fulfilled reply
  test('streaming complete skips append when REST already fulfilled', async () => {
    const { result, rerender } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('REST answer');
    });
    await act(async () => {
      await result.current.handleSend();
    });
    const countAfterREST = result.current.messages.length;

    emit({ type: 'streaming:start', id: 's-2' });
    emit({ type: 'streaming:complete', id: 's-2', content: 'Dup' });

    // No duplicate assistant message appended.
    expect(result.current.messages.length).toBe(countAfterREST);
    expect(result.current.messages.some(m => m.content === 'Dup')).toBe(false);
  });

  // Test 31: a mismatched streaming:complete must NOT resolve the local turn.
  //
  // INVERTED. This test used to assert the opposite — that a completion for a
  // stream this panel never started clears its spinner. That behaviour IS the
  // cross-turn defect: two turns can overlap on one session (two tabs, or an
  // API client driving the same conversation), and one turn's completion
  // ending the other's spinner hides a still-running answer behind a dead
  // composer. The local turn is released by its OWN POST resolving, or by the
  // shared request deadline — never by somebody else's event.
  test('mismatched streaming complete does NOT reset processing', async () => {
    let resolveSend: (v: any) => void = () => {};
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return new Promise((resolve) => {
          resolveSend = resolve;
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    emit({ type: 'streaming:start', id: 'expected' });
    await waitFor(() => {
      expect(result.current.currentStreamId).toBe('expected');
    });

    await act(async () => {
      result.current.setInput('x');
    });
    let sendPromise: Promise<boolean>;
    act(() => {
      sendPromise = result.current.handleSend();
    });
    expect(result.current.isProcessing).toBe(true);

    // A completion for a stream this panel did not start...
    emit({ type: 'streaming:complete', id: 'other-stream' });
    // ...and one whose stream id was lost in transit entirely.
    emit({ type: 'streaming:complete' });

    // The local turn is still running: its spinner must survive both.
    expect(result.current.isProcessing).toBe(true);

    // Only its own POST resolution ends it. Wait until the POST is actually
    // in flight before resolving it.
    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      );
    });
    await act(async () => {
      resolveSend({ data: { success: true, message: 'late', session_id: 'new' } });
      await sendPromise;
    });
    await waitFor(() => {
      expect(result.current.isProcessing).toBe(false);
    });
  });

  // Test 32: agent_step_update appends reasoning traces and status
  test('agent step updates append reasoning traces to the latest assistant message', async () => {
    const { result, rerender } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Investigate');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    emit({
      type: 'agent_step_update',
      data: {
        step: { step: 1, thought: 'Checking', action: { tool: 'web_search' }, output: 'found' },
        execution_id: 'step-exec-1',
        session_id: 'test-session-123',
      },
    });

    expect(result.current.statusMessage).toBe('Executing web_search...');

    const lastAssistant = [...result.current.messages].reverse().find(m => m.type === 'assistant');
    expect(lastAssistant?.reasoningTrace?.length).toBe(1);
    expect(lastAssistant?.reasoningTrace?.[0].action).toEqual({ tool: 'web_search' });
  });

  // Test 33: hitl_paused / hitl_decision manage the approval state
  test('hitl messages set and clear the pending approval', async () => {
    const { result, rerender } = renderHook(() =>
      useChatInterface({ sessionId: 'new', initialAgentId: null })
    );

    emit({ type: 'hitl_paused', session_id: 'test-session-123', action_id: 'act-1', tool: 'finance_tool', reason: 'Needs approval' });

    expect(result.current.pendingApproval).toEqual({
      action_id: 'act-1',
      tool: 'finance_tool',
      reason: 'Needs approval',
    });
    expect(result.current.statusMessage).toBe('Waiting for approval...');

    emit({ type: 'hitl_decision', session_id: 'test-session-123' });

    expect(result.current.pendingApproval).toBeNull();
    expect(result.current.statusMessage).toBe('Resuming execution...');
  });

  // Test 34: subscribing to the workspace channel when connected
  test('subscribes to the workspace channel once connected', () => {
    const { result, rerender } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    expect(mockWsState.subscribe).not.toHaveBeenCalled();

    mockWsState = { ...mockWsState, isConnected: true };
    rerender();

    expect(mockWsState.subscribe).toHaveBeenCalledWith('workspace:default');
  });

  // Test 35: the shared 300s deadline clears processing when no response arrives
  test('safety-net timeout clears processing after 300 seconds', async () => {
    jest.useFakeTimers();
    try {
      let resolveSend: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((resolve) => {
            resolveSend = resolve;
          });
        }
        return Promise.resolve({ status: 200, data: { success: true } });
      });

      const { result } = renderHook(() =>
        useChatInterface({ sessionId: 's1', initialAgentId: null })
      );

      await act(async () => {
        result.current.setInput('Slow');
      });
      let sendPromise: Promise<boolean>;
      // Async act flushes the dynamic-import microtask so the shared deadline
      // timer is armed before we advance the fake clock.
      await act(async () => {
        sendPromise = result.current.handleSend();
      });

      expect(result.current.isProcessing).toBe(true);

      act(() => {
        jest.advanceTimersByTime(300000);
      });

      expect(result.current.isProcessing).toBe(false);

      // Resolve the hung request so no dangling promise remains.
      await act(async () => {
        resolveSend({ data: { success: true, message: 'late', session_id: 's1' } });
        await sendPromise;
      });
    } finally {
      jest.useRealTimers();
    }
  });
});

/**
 * Train-from-chat: the backend attaches `metadata.teaching` to the turn
 * (a `/teach` confirmation, or a detected directive awaiting one click).
 * The hook must carry it onto the assistant message so any surface using
 * the shared ChatMessage renders the notice.
 */
describe('useChatInterface teach-from-chat metadata', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockWsState = {
      isConnected: false,
      lastMessage: null,
      streamingContent: '',
      subscribe: jest.fn(),
    };
    mockGet.mockImplementation(() => Promise.resolve({ status: 200, data: { messages: [] } }));
  });

  test('maps metadata.teaching onto the assistant message', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            message: '✓ Learned — Learner will apply this from now on.',
            session_id: 's-teach',
            metadata: {
              teaching: {
                status: 'saved',
                lesson: 'Always CC the lead on quotes',
                message: '✓ Learned.',
                agent: { id: 'a1', name: 'Learner', status: 'student' },
              },
            },
          },
        });
      }
      return Promise.resolve({ data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: 'a1' })
    );

    await act(async () => {
      result.current.setInput('/teach Always CC the lead on quotes');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      const taught = result.current.messages.find(m => m.teaching);
      expect(taught?.teaching?.status).toBe('saved');
      expect(taught?.teaching?.lesson).toBe('Always CC the lead on quotes');
    });
  });

  test('leaves teaching undefined on an ordinary reply', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: { success: true, message: 'Here you go.', session_id: 's1', metadata: {} },
        });
      }
      return Promise.resolve({ data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('What is the status?');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content === 'Here you go.')).toBe(true);
    });
    expect(result.current.messages.every(m => !m.teaching)).toBe(true);
  });
});

/**
 * Opened from a goal run ("Chat with this agent"): the run id must ride in the
 * request context so a /teach here scopes the lesson to the goal being worked
 * — deterministic, no inference.
 */
describe('useChatInterface goal-run context', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockWsState = {
      isConnected: false, lastMessage: null, streamingContent: '', subscribe: jest.fn(),
    };
    mockGet.mockImplementation(() => Promise.resolve({ status: 200, data: { messages: [] } }));
    mockPost.mockImplementation(() => Promise.resolve({
      data: { success: true, message: 'ok', session_id: 's1' },
    }));
  });

  test('carries goal_run_id into the chat context', async () => {
    const { result } = renderHook(() => useChatInterface({
      sessionId: null, initialAgentId: 'a1', initialGoalRunId: 'run-1',
    }));

    await act(async () => { result.current.setInput('/teach Be concise'); });
    await act(async () => { await result.current.handleSend(); });

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
      '/api/chat/message',
      expect.objectContaining({
        context: expect.objectContaining({
          agent_id: 'a1', goal_run_id: 'run-1',
        }),
      }),
      expect.anything(),
    ));
  });

  test('omits goal_run_id when the chat has no run context', async () => {
    const { result } = renderHook(() => useChatInterface({
      sessionId: null, initialAgentId: 'a1',
    }));

    await act(async () => { result.current.setInput('hello'); });
    await act(async () => { await result.current.handleSend(); });

    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    const ctx = mockPost.mock.calls[0][1].context;
    expect(ctx).not.toHaveProperty('goal_run_id');
  });
});

describe('useChatInterface partial outcomes', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    wsListeners.clear();
    mockWsState = {
      isConnected: false,
      lastMessage: null,
      streamingContent: '',
      subscribe: jest.fn(),
    };
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/sessions/')) {
        return Promise.resolve({ status: 200, data: { title: 'Test Session' } });
      }
      return Promise.resolve({ status: 200, data: { messages: [] } });
    });
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/feedback') {
        return Promise.resolve({ status: 200, data: { success: true } });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });
  });

  test('marks a successful live partial response while preserving its content', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            outcome: 'partial',
            message: 'Useful partial live draft',
            session_id: 'live-partial',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Draft the answer');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const assistant = result.current.messages.find(
      m => m.type === 'assistant' && m.content === 'Useful partial live draft'
    );
    expect(assistant).toBeDefined();
    expect(assistant?.outcome).toBe('partial');
    expect(result.current.isProcessing).toBe(false);
  });

  test.each([
    {
      label: 'complete outcome',
      responseData: { success: true, outcome: 'completed', message: 'Complete live reply' },
    },
    {
      label: 'legacy response without outcome',
      responseData: { success: true, message: 'Legacy live reply' },
    },
  ])('omits the partial marker for a live $label', async ({ responseData }) => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: { ...responseData, session_id: 'live-non-partial' },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Answer normally');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const assistant = result.current.messages.find(
      m => m.type === 'assistant' && m.content === responseData.message
    );
    expect(assistant).toBeDefined();
    expect(assistant).not.toHaveProperty('outcome');
  });

  test('does not mark a live failure as partial', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: false,
            outcome: 'partial',
            error_code: 'outcome_unconfirmed',
            message: 'The turn failed after a partial draft.',
            session_id: 'live-failed-partial',
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput('Do the work');
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const failed = result.current.messages.find(
      m => m.content === 'The turn failed after a partial draft.'
    );
    expect(failed?.type).toBe('error');
    expect(failed).not.toHaveProperty('outcome');
    expect(result.current.messages.some(m => m.outcome === 'partial')).toBe(false);
  });

  test('maps partial only onto nonfailed saved assistant history rows', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                id: 'saved-partial',
                message: 'First question',
                timestamp: '2026-09-01T00:00:00Z',
                response: {
                  message: 'Saved partial answer with draft details',
                  success: true,
                  outcome: 'partial',
                },
              },
              {
                id: 'saved-partial-object',
                message: 'Second question',
                timestamp: '2026-09-01T00:01:00Z',
                response: {
                  message: { message: 'Nested saved partial answer' },
                  success: true,
                  outcome: 'partial',
                },
              },
              {
                id: 'saved-complete',
                message: 'Third question',
                timestamp: '2026-09-01T00:02:00Z',
                response: {
                  message: 'Saved complete answer',
                  success: true,
                  outcome: 'completed',
                },
              },
              {
                id: 'saved-legacy',
                message: 'Fourth question',
                timestamp: '2026-09-01T00:03:00Z',
                response: { message: 'Saved legacy answer' },
              },
              {
                id: 'saved-failed-partial',
                message: 'Fifth question',
                timestamp: '2026-09-01T00:04:00Z',
                response: {
                  message: 'Saved failed partial answer',
                  success: false,
                  outcome: 'partial',
                  failure_reason: 'outcome_unconfirmed',
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'partial-history', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some(m => m.content === 'Saved legacy answer')).toBe(true);
    });

    const byContent = (content: string) => result.current.messages.find(m => m.content === content);

    expect(byContent('Saved partial answer with draft details')).toMatchObject({
      type: 'assistant',
      content: 'Saved partial answer with draft details',
      outcome: 'partial',
    });
    expect(byContent('Nested saved partial answer')).toMatchObject({
      type: 'assistant',
      outcome: 'partial',
    });
    expect(byContent('Saved complete answer')).not.toHaveProperty('outcome');
    expect(byContent('Saved legacy answer')).not.toHaveProperty('outcome');

    const failed = byContent('Saved failed partial answer');
    expect(failed?.type).toBe('error');
    expect(failed?.errorCode).toBe('outcome_unconfirmed');
    expect(failed).not.toHaveProperty('outcome');
    for (const user of result.current.messages.filter(m => m.type === 'user')) {
      expect(user).not.toHaveProperty('outcome');
    }
  });
});

const REVIEW_ONLY_PROMPT =
  'Review this schedule without running anything. Every Monday at 9 am Eastern, prepare an in-app weekly summary for a fictional Cedar Lab supervisor. Keep the plan for review. No email, outside contacts, or activation.';
const NAMED_SCHEDULE_PROMPT =
  'Schedule Weekly Report every Monday at 9 AM Toronto time.';
const REVIEW_MESSAGE_ID = '00000000-0000-4000-8000-000000000001';

describe('useChatInterface schedule review transport', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    wsListeners.clear();
    mockWsState = {
      isConnected: false,
      lastMessage: null,
      streamingContent: '',
      subscribe: jest.fn(),
    };
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({ status: 200, data: { messages: [] } });
      }
      if (url.includes('/api/chat/sessions/')) {
        return Promise.resolve({ status: 200, data: { title: 'Test Session' } });
      }
      return Promise.resolve({ status: 200, data: {} });
    });
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: { success: true, message: 'Review ready.', session_id: 's-review' },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });
  });

  test('stamps schedule_review for the regression review-only prompt without any workflow request or write', async () => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
    const [url, body] = mockPost.mock.calls[0];
    expect(url).toBe('/api/chat/message');
    expect(body.message).toBe(REVIEW_ONLY_PROMPT);
    expect(body.context.schedule_review).toBe(true);

    const requestedUrls = [
      ...mockGet.mock.calls.map((call) => call[0]),
      ...mockPost.mock.calls.map((call) => call[0]),
    ];
    expect(
      requestedUrls.some(
        (requestUrl) => typeof requestUrl === 'string' && requestUrl.startsWith('/api/v1/workflows'),
      ),
    ).toBe(false);
  });

  test('consumes the durable review-only marker from response metadata', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            message: 'This request is for review only.',
            session_id: 's-review-marker',
            metadata: {
              schedule_review_request: REVIEW_ONLY_PROMPT,
              schedule_review_message_id: REVIEW_MESSAGE_ID,
            },
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const assistant = result.current.messages.find(
      (message) => message.type === 'assistant' && message.content === 'This request is for review only.'
    );
    expect(assistant?.scheduleReviewRequest).toBe(REVIEW_ONLY_PROMPT);
    expect(assistant?.scheduleReviewMessageId).toBe(REVIEW_MESSAGE_ID);
  });

  test('does not infer a review marker from response prose or an invalid marker', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            message: REVIEW_ONLY_PROMPT,
            session_id: 's-prose-marker',
            metadata: {
              schedule_review_request: 'I will review this schedule without running anything.',
            },
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await result.current.handleSend();
    });

    const assistant = result.current.messages.find(
      (message) => message.type === 'assistant' && message.content === REVIEW_ONLY_PROMPT
    );
    expect(assistant).toBeDefined();
    expect(assistant).not.toHaveProperty('scheduleReviewRequest');
    expect(assistant).not.toHaveProperty('scheduleReviewMessageId');
  });

  test('hydrates a durable review-only marker from history and ignores prose-only rows', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) {
        return Promise.resolve({
          status: 200,
          data: {
            messages: [
              {
                id: 'turn-review',
                message: REVIEW_ONLY_PROMPT,
                timestamp: '2026-09-01T00:00:00Z',
                response: {
                  message: 'Saved review-only reply.',
                  success: true,
                  metadata: {
                    schedule_review_request: REVIEW_ONLY_PROMPT,
                    schedule_review_message_id: REVIEW_MESSAGE_ID,
                  },
                },
              },
              {
                id: 'turn-prose',
                message: 'Another question',
                timestamp: '2026-09-01T00:01:00Z',
                response: {
                  message: REVIEW_ONLY_PROMPT,
                  success: true,
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ status: 200, data: {} });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: 'review-history', initialAgentId: null })
    );

    await waitFor(() => {
      expect(result.current.messages.some((message) => message.content === 'Saved review-only reply.')).toBe(true);
    });

    const savedReview = result.current.messages.find(
      (message) => message.content === 'Saved review-only reply.'
    );
    expect(savedReview?.scheduleReviewRequest).toBe(REVIEW_ONLY_PROMPT);
    expect(savedReview?.scheduleReviewMessageId).toBe(REVIEW_MESSAGE_ID);

    const proseOnly = result.current.messages.find(
      (message) => message.type === 'assistant' && message.content === REVIEW_ONLY_PROMPT
    );
    expect(proseOnly).toBeDefined();
    expect(proseOnly).not.toHaveProperty('scheduleReviewRequest');
  });

  test('keeps named-schedule stamping and marker consumption as the control', async () => {
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({
          data: {
            success: true,
            message: 'Named review ready.',
            session_id: 's-named-review',
            metadata: {
              schedule_review_request: NAMED_SCHEDULE_PROMPT,
            },
          },
        });
      }
      return Promise.resolve({ status: 200, data: { success: true } });
    });

    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput(NAMED_SCHEDULE_PROMPT);
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(mockPost).toHaveBeenCalledWith(
      '/api/chat/message',
      expect.objectContaining({
        context: expect.objectContaining({ schedule_review: true }),
      }),
      expect.anything(),
    );
    const assistant = result.current.messages.find(
      (message) => message.type === 'assistant' && message.content === 'Named review ready.'
    );
    expect(assistant?.scheduleReviewRequest).toBe(NAMED_SCHEDULE_PROMPT);
  });

  test.each([
    ['ordinary chat', 'What is on my calendar today?'],
    ['plain review phrase without a qualifier', 'Review this schedule.'],
    ['quoted review-only text', '"Review this schedule without running anything."'],
    ['negated review-only text', 'Do not review this schedule without running anything.'],
    ['mixed review and email instruction', 'Review this schedule without running anything and send an email.'],
    ['mixed review and scheduling instruction', 'Review this schedule without running anything, then schedule Weekly Report every Monday at 9 AM Toronto time.'],
  ])('does not stamp schedule_review for %s', async (_label, prompt) => {
    const { result } = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );

    await act(async () => {
      result.current.setInput(prompt);
    });
    await act(async () => {
      await result.current.handleSend();
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
    const [, body] = mockPost.mock.calls[0];
    expect(body.context).not.toHaveProperty('schedule_review');
  });

  test('preserves the plain-text guard for images, pending images, and attachments', async () => {
    const imageResult = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );
    await act(async () => {
      imageResult.result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await imageResult.result.current.handleSend(undefined, ['data:image/png;base64,AAAA']);
    });
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost.mock.calls[0][1].context).not.toHaveProperty('schedule_review');
    expect(mockPost.mock.calls[0][1].images).toEqual(['data:image/png;base64,AAAA']);
    imageResult.unmount();

    jest.clearAllMocks();
    const pendingImageResult = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );
    await act(async () => {
      pendingImageResult.result.current.setPendingImages(['data:image/png;base64,BBBB']);
      pendingImageResult.result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await pendingImageResult.result.current.handleSend();
    });
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost.mock.calls[0][1].context).not.toHaveProperty('schedule_review');
    pendingImageResult.unmount();

    jest.clearAllMocks();
    const attachmentResult = renderHook(() =>
      useChatInterface({ sessionId: null, initialAgentId: null })
    );
    await act(async () => {
      attachmentResult.result.current.setActiveAttachments([{ id: 'attachment-1', title: 'notes.pdf' }]);
      attachmentResult.result.current.setInput(REVIEW_ONLY_PROMPT);
    });
    await act(async () => {
      await attachmentResult.result.current.handleSend();
    });
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost.mock.calls[0][1].context).not.toHaveProperty('schedule_review');
    attachmentResult.unmount();
  });
});
