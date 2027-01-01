/**
 * TURN-BINDING tests for useChatInterface.
 *
 * THE EVENT CONTRACT, as actually produced. The main chat's only POST is
 * `/api/chat/message`, handled by `integrations/chat_orchestrator.py`, which
 * broadcasts to the `user:{user_id}` channel (auto-subscribed by
 * `core/websockets.py::connect`, so every socket receives it):
 *
 *   {"type":"chat_token",     "data":{session_id, execution_id, delta}}
 *   {"type":"chat_token_done", "data":{session_id, execution_id, content, elapsed_s}}
 *   {"type":"chat_heartbeat",  "data":{session_id, execution_id, elapsed_ms}}
 *   {"type":"agent_step_update","data":{step, agent_id, execution_id, session_id}}
 *
 * It does NOT emit `streaming:start|update|complete` — those come from
 * `core/agent_execution_service.py` and `core/atom_agent_endpoints.py`, a
 * different subsystem. Only `pages/canvas/[id].tsx` consumes `chat_token*`
 * today, so the main chat received every token of every reply and discarded
 * them all, rendering nothing until the POST resolved.
 *
 * THE HARNESS models the real hook's delivery precisely, because the delivery
 * is the defect:
 *   - `emitBurst` publishes N frames inside ONE act(), so React coalesces the
 *     `lastMessage` STATE slot — a consumer reading that slot sees only the
 *     final frame. This is production behaviour, not a test artifact.
 *   - the same burst calls every `onMessage` listener synchronously, in
 *     arrival order, exactly as `useWebSocket` does.
 * A consumer therefore has to choose the lossless path deliberately.
 */
import { StrictMode, createElement, useCallback, useState } from 'react';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useChatInterface } from '../useChatInterface';
import { messageRenderKey } from '../../../components/chat/MessageList';

/** Bridge between the tests and the mocked socket hook. */
const bridge: {
  setLastMessage: ((m: any) => void) | null;
  setConnected: ((c: boolean) => void) | null;
  listeners: Set<(m: any) => void>;
  subscribeCalls: string[];
  listenerCount: () => number;
} = {
  setLastMessage: null,
  setConnected: null,
  listeners: new Set(),
  subscribeCalls: [],
  listenerCount: () => bridge.listeners.size,
};

jest.mock('@/hooks/useWebSocket', () => {
  const react = jest.requireActual('react') as typeof import('react');
  return {
    useWebSocket: () => {
      const [lastMessage, setLastMessage] = react.useState<any>(null);
      const [isConnected, setIsConnected] = react.useState(false);
      bridge.setLastMessage = setLastMessage;
      bridge.setConnected = setIsConnected;
      const onMessage = react.useCallback((handler: (m: any) => void) => {
        bridge.listeners.add(handler);
        return () => { bridge.listeners.delete(handler); };
      }, []);
      return {
        isConnected,
        lastMessage,
        streamingContent: new Map<string, string>(),
        subscribe: (channel: string) => { bridge.subscribeCalls.push(channel); },
        unsubscribe: () => {},
        onMessage,
        sendMessage: () => {},
        disconnect: () => {},
      };
    },
  };
});

const mockToastFn = jest.fn();
jest.mock('@/components/ui/use-toast', () => ({ useToast: () => ({ toast: mockToastFn }) }));
jest.mock('@/hooks/useFileUpload', () => ({
  useFileUpload: () => ({ uploadFile: jest.fn(), isUploading: false }),
}));
jest.mock('../../../lib/api-client', () => ({
  apiClient: { get: jest.fn(), post: jest.fn(), patch: jest.fn() },
}));

import { apiClient } from '../../../lib/api-client';
const mockGet = apiClient.get as jest.Mock;
const mockPost = apiClient.post as jest.Mock;
const mockPatch = apiClient.patch as jest.Mock;

const SESSION = 'sess-1';

/** Deliver ONE frame. */
const emit = (frame: any) => {
  act(() => {
    bridge.setLastMessage?.(frame);
    bridge.listeners.forEach((h) => h(frame));
  });
};

/**
 * Deliver a burst of frames that lands faster than React can commit — the
 * shape of a real token stream. The state slot collapses to the last frame;
 * every listener still sees all of them.
 */
const emitBurst = (frames: any[]) => {
  act(() => {
    for (const frame of frames) {
      bridge.setLastMessage?.(frame);
      bridge.listeners.forEach((h) => h(frame));
    }
  });
};

const token = (executionId: string, delta: string, sessionId = SESSION) => ({
  type: 'chat_token',
  data: { session_id: sessionId, execution_id: executionId, delta },
});
const tokenDone = (executionId: string, content: string, sessionId = SESSION) => ({
  type: 'chat_token_done',
  data: { session_id: sessionId, execution_id: executionId, content, elapsed_s: 1.2 },
});

/** Assistant messages that carry answer text (not placeholders). */
const answers = (result: { current: any }) =>
  result.current.messages.filter((m: any) => m.type === 'assistant' && typeof m.content === 'string');

const findByExecution = (result: { current: any }, executionId: string) =>
  result.current.messages.find((m: any) => m.executionId === executionId);

const mountChat = (props: any = {}) =>
  renderHook(() => useChatInterface({ sessionId: SESSION, initialAgentId: null, ...props }));

describe('useChatInterface — turn binding', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    bridge.listeners.clear();
    bridge.subscribeCalls.length = 0;
    bridge.setLastMessage = null;
    bridge.setConnected = null;

    mockGet.mockImplementation((url: string) => {
      if (url.includes('/api/chat/history/')) return Promise.resolve({ status: 200, data: { messages: [] } });
      if (url.includes('/api/chat/sessions/')) return Promise.resolve({ status: 200, data: { title: 'S' } });
      return Promise.resolve({ status: 200, data: {} });
    });
    mockPost.mockImplementation((url: string) => {
      if (url === '/api/chat/message') {
        return Promise.resolve({ data: { success: true, message: 'REST answer', session_id: SESSION } });
      }
      return Promise.resolve({ data: { success: true } });
    });
    mockPatch.mockImplementation(() => Promise.resolve({ data: { success: true } }));
  });

  describe('lossless token delivery', () => {
    it('renders every frame of a burst, in order, with nothing dropped', () => {
      const { result } = mountChat();
      const N = 50;
      const frames = Array.from({ length: N }, (_, i) => token('exec-1', `<${i + 1}>`));
      emitBurst(frames);

      const bubble = findByExecution(result, 'exec-1');
      expect(bubble).toBeDefined();
      const expected = frames.map((f) => f.data.delta).join('');
      expect(bubble.content).toBe(expected);
    });

    it('registers exactly one listener and releases it on unmount', () => {
      const { unmount } = mountChat();
      expect(bridge.listenerCount()).toBe(1);
      unmount();
      expect(bridge.listenerCount()).toBe(0);
    });

    it('subscribes to the workspace channel once connected', () => {
      const { result } = mountChat();
      act(() => { bridge.setConnected?.(true); });
      expect(bridge.subscribeCalls).toContain('workspace:default');
      void result;
    });

    it('a reconnect does not multiply listeners or duplicate frames', () => {
      const { result } = mountChat();
      expect(bridge.listenerCount()).toBe(1);

      // Socket drops and comes back: the hook instance (and therefore its one
      // registration) survives, and isConnected cycles false → true.
      act(() => { bridge.setConnected?.(false); });
      act(() => { bridge.setConnected?.(true); });
      act(() => { bridge.setConnected?.(false); });
      act(() => { bridge.setConnected?.(true); });
      expect(bridge.listenerCount()).toBe(1);

      // The post-reconnect resubscribe must not multiply delivery.
      emitBurst([token('exec-r', 'once '), token('exec-r', 'only')]);
      const bubble = findByExecution(result, 'exec-r');
      expect(bubble.content).toBe('once only');
      expect(
        result.current.messages.filter((m: any) => m.executionId === 'exec-r'),
      ).toHaveLength(1);
    });
  });

  describe('overlapping executions', () => {
    it('routes each frame to its own turn, never interleaving the text', () => {
      const { result } = mountChat();
      // Two turns on the SAME session overlap (second tab, or a client driving
      // the same conversation). Every frame carries its own execution id.
      emitBurst([
        token('exec-A', 'A1'),
        token('exec-B', 'B1'),
        token('exec-A', 'A2'),
        token('exec-B', 'B2'),
        token('exec-A', 'A3'),
      ]);

      expect(findByExecution(result, 'exec-A')?.content).toBe('A1A2A3');
      expect(findByExecution(result, 'exec-B')?.content).toBe('B1B2');
    });

    it('a completion only finalizes its own turn', () => {
      const { result } = mountChat();
      emitBurst([token('exec-A', 'A text'), token('exec-B', 'B text')]);
      emit(tokenDone('exec-A', 'A final'));

      const a = findByExecution(result, 'exec-A');
      const b = findByExecution(result, 'exec-B');
      expect(a.content).toBe('A final');
      expect(a.streaming).not.toBe(true);
      // B is still mid-turn: it must not be finalized by A's completion.
      expect(b.streaming).toBe(true);
      expect(b.content).toBe('B text');
    });

    it('ignores frames belonging to a different session', () => {
      const { result } = mountChat();
      emit(token('exec-1', 'mine', SESSION));
      emit(token('exec-1', 'theirs', 'other-session'));
      expect(findByExecution(result, 'exec-1')?.content).toBe('mine');
    });
  });

  describe('finalization', () => {
    it('a late token cannot corrupt the finalized answer', () => {
      const { result } = mountChat();
      emitBurst([token('exec-1', 'Hello ')]);
      emit(token('exec-1', 'world'));
      emit(tokenDone('exec-1', 'Hello world'));
      const afterDone = answers(result).map((m: any) => m.content);
      expect(afterDone).toContain('Hello world');

      // The socket flushes a frame it had already buffered.
      emit(token('exec-1', ' GARBAGE'));

      const finalBubble = findByExecution(result, 'exec-1');
      expect(finalBubble.content).toBe('Hello world');
      expect(finalBubble.streaming).not.toBe(true);
      // No stray extra bubble was materialized.
      expect(answers(result).filter((m: any) => String(m.content).includes('GARBAGE'))).toHaveLength(0);
    });

    it('a duplicate completion does not produce a second bubble', () => {
      const { result } = mountChat();
      emitBurst([token('exec-1', 'once')]);
      emit(tokenDone('exec-1', 'once'));
      emit(tokenDone('exec-1', 'once'));
      emit(tokenDone('exec-1', 'once'));

      const matching = answers(result).filter((m: any) => m.content === 'once');
      expect(matching).toHaveLength(1);
    });

    it('a late completion does not resurrect a finished turn as streaming', () => {
      const { result } = mountChat();
      emit(token('exec-1', 'done text'));
      emit(tokenDone('exec-1', 'done text'));
      // A stale re-fire of an early frame after finalization.
      emit(token('exec-1', 'more'));
      expect(findByExecution(result, 'exec-1')?.streaming).not.toBe(true);
    });
  });

  describe('the local turn spinner', () => {
    it('a foreign streaming:complete does not clear the local spinner', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('hello'); });
      // Start a local turn and keep the POST in flight.
      let resolvePost: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(result.current.isProcessing).toBe(true));

      // A completion for a stream that is NOT this chat's turn arrives —
      // another surface, a stale generation, or a legacy event.
      emit({ type: 'streaming:complete', id: 'some-other-stream', content: 'not mine' });
      emit({ type: 'streaming:complete', id: undefined, content: 'unidentifiable' });

      // The local turn is still running; its spinner must survive.
      expect(result.current.isProcessing).toBe(true);

      await act(async () => {
        resolvePost({ data: { success: true, message: 'local answer', session_id: SESSION } });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
    });

    it('a foreign streaming:complete does not append a foreign answer', () => {
      const { result } = mountChat();
      emit({ type: 'streaming:complete', id: 'not-our-stream', content: 'somebody else’s reply' });
      expect(
        answers(result).some((m: any) => String(m.content).includes('somebody else')),
      ).toBe(false);
    });
  });

  describe('retryable provider saturation', () => {
    const BUSY =
      '[Error: All LLM providers are busy serving another request. Please retry in a moment.]';

    it('renders model_busy as an error bubble without a setup banner or paid retry', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('hello'); });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: false,
              message: BUSY,
              session_id: SESSION,
              execution_id: 'exec-busy',
              error_code: 'model_busy',
              failure_reason: 'model_busy',
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });

      await act(async () => { await result.current.handleSend(); });

      // No provider setup/top-up banner for a busy model.
      expect(result.current.providerError).toBeNull();
      // The failed turn is an error bubble, not an assistant answer.
      const errorBubble = result.current.messages.find(
        (m: any) => m.type === 'error' && m.errorCode === 'model_busy',
      );
      expect(errorBubble).toBeDefined();
      expect(errorBubble.content).toBe(BUSY);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === BUSY,
        ),
      ).toBe(false);
      expect(result.current.isProcessing).toBe(false);
      // Exactly one chat POST for the user's turn — no automatic paid retry.
      expect(
        mockPost.mock.calls.filter(([url]) => url === '/api/chat/message'),
      ).toHaveLength(1);
    });

    it('replaces a streamed busy frame with the retryable error bubble', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('hello'); });
      let resolvePost: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });

      act(() => { void result.current.handleSend(); });
      emitBurst([
        token('exec-busy-stream', BUSY),
        tokenDone('exec-busy-stream', BUSY),
      ]);
      // The reserved streamed frame is already an error bubble, not an
      // assistant answer, before the POST resolves.
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'model_busy',
        ),
      ).toBe(true);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === BUSY,
        ),
      ).toBe(false);

      await act(async () => {
        resolvePost({
          data: {
            success: false,
            message: BUSY,
            session_id: SESSION,
            execution_id: 'exec-busy-stream',
            error_code: 'model_busy',
            failure_reason: 'model_busy',
          },
        });
      });

      await waitFor(() =>
        expect(
          result.current.messages.filter(
            (m: any) => m.type === 'error' && m.errorCode === 'model_busy',
          ),
        ).toHaveLength(1),
      );
      // The reserved frame is not left behind as a normal assistant answer.
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === BUSY,
        ),
      ).toBe(false);
    });

    it('keeps an earlier history bubble with the exact busy text while the current turn settles', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [{
                id: 'history-busy-1',
                message: 'earlier question',
                response: { message: BUSY },
              }],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() =>
        expect(
          result.current.messages.some(
            (m: any) => m.id === 'history-busy-1' && m.content === BUSY,
          ),
        ).toBe(true),
      );

      await act(async () => { result.current.setInput('hello'); });
      let resolvePost: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });

      act(() => { void result.current.handleSend(); });
      emitBurst([
        token('exec-busy-history', BUSY),
        tokenDone('exec-busy-history', BUSY),
      ]);

      // The streamed frame's own placeholder is replaced, but the earlier
      // history bubble with the same text is not removed by text matching.
      expect(
        result.current.messages.some(
          (m: any) => m.id === 'history-busy-1' && m.content === BUSY,
        ),
      ).toBe(true);

      await act(async () => {
        resolvePost({
          data: {
            success: false,
            message: BUSY,
            session_id: SESSION,
            execution_id: 'exec-busy-history',
            error_code: 'model_busy',
            failure_reason: 'model_busy',
          },
        });
      });

      await waitFor(() =>
        expect(
          result.current.messages.some(
            (m: any) => m.id === 'history-busy-1' && m.content === BUSY,
          ),
        ).toBe(true),
      );
      expect(
        result.current.messages.filter(
          (m: any) => m.type === 'error' && m.errorCode === 'model_busy',
        ),
      ).toHaveLength(1);
    });

    it.each([
      ['history lands first', 'history-first'],
      ['the success POST lands first', 'post-first'],
    ])('converges a successful REST reply with durable history when %s while keeping same-text turns', async (_label: string, order: string) => {
      const ANSWER = 'Same reply';
      const teaching = {
        status: 'suggested', lesson: 'Confirm service scope', message: 'Review before saving',
      };
      const durableSuccess = (id: string, executionId?: string) => ({
        id,
        ...(executionId ? { execution_id: executionId } : {}),
        response: { message: ANSWER, success: true },
      });
      const history = {
        status: 200,
        data: {
          messages: [
            durableSuccess('durable-success-current', 'exec-success-identity'),
            durableSuccess('durable-success-other', 'exec-success-other'),
            durableSuccess('earlier-success-text'),
          ],
        },
      };
      let resolveHistory: (v: any) => void = () => {};
      const pendingHistory = new Promise<any>((res) => { resolveHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return order === 'history-first' ? Promise.resolve(history) : pendingHistory;
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      if (order === 'history-first') {
        await waitFor(() => expect(answers(result)).toHaveLength(3));
      }

      await act(async () => { result.current.setInput('hello'); });
      let resolvePost: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });

      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      ));

      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: ANSWER,
            session_id: SESSION,
            execution_id: 'exec-success-identity',
            metadata: { teaching },
          },
        });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      if (order === 'post-first') {
        await waitFor(() => expect(answers(result)).toHaveLength(1));
        const beforeHistory = answers(result);
        expect(beforeHistory[0].content).toBe(ANSWER);
        expect(beforeHistory[0].executionId).toBe('exec-success-identity');
        await act(async () => { resolveHistory(history); });
      }

      await waitFor(() => expect(
        answers(result).map((m: any) => m.id).sort(),
      ).toEqual([
        'durable-success-current',
        'durable-success-other',
        'earlier-success-text',
      ]));
      emitBurst([
        token('exec-success-identity', 'late chunk'),
        tokenDone('exec-success-identity', 'late answer'),
      ]);
      expect(answers(result).map((m: any) => ({ id: m.id, content: m.content, teaching: m.teaching }))).toEqual([
        { id: 'durable-success-current', content: ANSWER, teaching },
        { id: 'durable-success-other', content: ANSWER, teaching: undefined },
        { id: 'earlier-success-text', content: ANSWER, teaching: undefined },
      ]);
    });

    it.each([
      ['history lands first', 'history-first'],
      ['the busy POST lands first', 'post-first'],
    ])('converges model_busy with durable history when %s while keeping distinct busy rows', async (_label: string, order: string) => {
      const durableBusy = (id: string, executionId: string) => ({
        id,
        execution_id: executionId,
        response: {
          message: BUSY,
          success: false,
          error_code: 'model_busy',
          failure_reason: 'model_busy',
        },
      });
      const history = {
        status: 200,
        data: {
          messages: [
            durableBusy('durable-busy-current', 'exec-busy-identity'),
            durableBusy('durable-busy-other', 'exec-busy-other'),
            {
              id: 'earlier-busy-text',
              message: 'earlier question',
              response: { message: BUSY },
            },
          ],
        },
      };
      let resolveHistory: (v: any) => void = () => {};
      const pendingHistory = new Promise<any>((res) => { resolveHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return order === 'history-first' ? Promise.resolve(history) : pendingHistory;
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      if (order === 'history-first') {
        await waitFor(() => expect(
          result.current.messages.filter((m: any) => m.type === 'error'),
        ).toHaveLength(2));
      }

      await act(async () => { result.current.setInput('hello'); });
      let resolvePost: (v: any) => void = () => {};
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });

      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      ));
      emitBurst([
        token('exec-busy-identity', BUSY),
        tokenDone('exec-busy-identity', BUSY),
      ]);

      await act(async () => {
        resolvePost({
          data: {
            success: false,
            message: BUSY,
            session_id: SESSION,
            execution_id: 'exec-busy-identity',
            error_code: 'model_busy',
            failure_reason: 'model_busy',
          },
        });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      if (order === 'post-first') {
        const beforeHistory = result.current.messages.filter(
          (m: any) => m.type === 'error' && m.errorCode === 'model_busy',
        );
        expect(beforeHistory).toHaveLength(1);
        expect(beforeHistory[0].id).toBe('model-busy-exec-busy-identity');
        await act(async () => { resolveHistory(history); });
      }

      await waitFor(() => expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(2));

      const failures = result.current.messages.filter((m: any) => m.type === 'error');
      expect(failures.map((m: any) => m.id).sort()).toEqual([
        'durable-busy-current',
        'durable-busy-other',
      ]);
      expect(failures.every((m: any) => m.errorCode === 'model_busy')).toBe(true);
      expect(new Set(failures.map((m: any) => m.id)).size).toBe(failures.length);
      expect(
        result.current.messages.some(
          (m: any) => m.id === 'earlier-busy-text' && m.content === BUSY,
        ),
      ).toBe(true);
      expect(result.current.providerError).toBeNull();
      expect(
        mockPost.mock.calls.filter(([url]) => url === '/api/chat/message'),
      ).toHaveLength(1);
    });
  });

  describe('reasoning-step placement', () => {
    const stepFrame = (executionId: string, thought: string, sessionId = SESSION) => ({
      type: 'agent_step_update',
      data: {
        step: { step: 1, thought, observation: `obs:${thought}`, session_id: sessionId },
        agent_id: 'agent-1',
        execution_id: executionId,
        session_id: sessionId,
      },
    });

    it('attaches a step to the execution it names, not the newest finished reply', () => {
      const { result } = mountChat();
      // Turn 1 is complete; its assistant bubble is the newest one.
      emitBurst([token('exec-1', 'first reply')]);
      emit(tokenDone('exec-1', 'first reply'));

      // Turn 2's reasoning arrives before turn 2 has any text. Appending to
      // "the latest assistant message" would file turn 2's trace under turn
      // 1's answer.
      emit(stepFrame('exec-2', 'planning turn two'));
      emit(token('exec-2', 'second reply'));

      const t1 = findByExecution(result, 'exec-1');
      const t2 = findByExecution(result, 'exec-2');
      expect(t1.reasoningTrace ?? []).toHaveLength(0);
      expect(t2.reasoningTrace).toHaveLength(1);
      expect(t2.reasoningTrace[0].thought).toBe('planning turn two');
    });

    it('buffers a step when the turn has no bubble yet and flushes it on the first token', () => {
      const { result } = mountChat();
      emit(stepFrame('exec-9', 'thinking hard'));
      emit(token('exec-9', 'the answer'));
      const bubble = findByExecution(result, 'exec-9');
      expect(bubble.content).toBe('the answer');
      expect(bubble.reasoningTrace).toHaveLength(1);
    });

    it('does not duplicate a buffered step across re-renders', () => {
      const { result } = mountChat();
      emit(stepFrame('exec-7', 'step one'));
      emit(stepFrame('exec-7', 'step two'));
      emit(token('exec-7', 'answer'));
      const bubble = findByExecution(result, 'exec-7');
      expect(bubble.reasoningTrace.map((s: any) => s.thought)).toEqual(['step one', 'step two']);
    });

    it('ignores a step for another session', () => {
      const { result } = mountChat();
      emit(stepFrame('exec-1', 'mine', SESSION));
      emit(stepFrame('exec-1', 'theirs', 'other-session'));
      emit(token('exec-1', 'answer'));
      const bubble = findByExecution(result, 'exec-1');
      expect((bubble.reasoningTrace ?? []).map((s: any) => s.thought)).toEqual(['mine']);
    });
  });

  describe('HTTP / final-event convergence', () => {
    it('the stream and the POST response converge on one assistant bubble', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('question'); });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({ data: { success: true, message: 'full answer', session_id: SESSION } });
        }
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });

      // Tokens land while the POST is in flight.
      emitBurst([token('exec-http', 'full '), token('exec-http', 'answer')]);
      await act(async () => { await Promise.resolve(); });
      emit(tokenDone('exec-http', 'full answer'));
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      const withText = answers(result).filter((m: any) => String(m.content).includes('full answer'));
      expect(withText).toHaveLength(1);
    });

    it('keeps the streamed text when the POST response is identical', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('q'); });
      act(() => { void result.current.handleSend(); });
      emitBurst([token('exec-x', 'streamed '), token('exec-x', 'reply')]);
      emit(tokenDone('exec-x', 'streamed reply'));
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(answers(result).filter((m: any) => m.content === 'streamed reply').length)
        .toBeLessThanOrEqual(1);
    });
  });

  describe('authoritative HTTP result gates streamed drafts', () => {
    const startPendingTurn = async (result: { current: any }) => {
      await act(async () => { result.current.setInput('question'); });
      let resolvePost!: (v: any) => void;
      const pendingPost = new Promise<any>((res) => { resolvePost = res; });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') return pendingPost;
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });
      await waitFor(() =>
        expect(mockPost).toHaveBeenCalledWith('/api/chat/message', expect.anything(), expect.anything()),
      );
      return (data: any) => resolvePost(data);
    };

    it('keeps the composer locked and the streamed draft pending until the POST settles', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      emitBurst([
        token('exec-pending', 'draft '),
        token('exec-pending', 'answer'),
      ]);
      emit(tokenDone('exec-pending', 'draft answer'));

      // `chat_token_done` ended the websocket stream, not the turn: the draft
      // is not a persisted answer yet and the composer must stay locked.
      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).toBe('Checking answer...');
      const draft = findByExecution(result, 'exec-pending');
      expect(draft.content).toBe('draft answer');
      expect(draft.streaming).not.toBe(true);
      expect(draft.pending).toBe(true);

      await act(async () => {
        resolvePost({ data: { success: true, message: 'draft answer', session_id: SESSION } });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      // The authoritative response converges on the same bubble exactly once.
      const settled = result.current.messages.filter(
        (m: any) => m.executionId === 'exec-pending',
      );
      expect(settled).toHaveLength(1);
      expect(settled[0].content).toBe('draft answer');
      expect(settled[0].pending).not.toBe(true);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
    });

    it('converges on one bubble when the done frame and the POST settle in the same batch', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      await act(async () => {
        bridge.listeners.forEach((h) => h(token('exec-same-batch', 'final ')));
        bridge.listeners.forEach((h) => h(tokenDone('exec-same-batch', 'final draft')));
        resolvePost({ data: { success: true, message: 'final draft', session_id: SESSION } });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      const bubbles = result.current.messages.filter(
        (m: any) => m.executionId === 'exec-same-batch',
      );
      expect(bubbles).toHaveLength(1);
      expect(bubbles[0].content).toBe('final draft');
      expect(bubbles[0].pending).not.toBe(true);
    });

    it('does not mark or settle another execution’s stream while the POST is in flight', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      // First frame binds this panel's own execution.
      emit(token('exec-mine', 'mine'));
      // A second turn on the same session (other tab) completes independently.
      emitBurst([
        token('exec-other', 'other '),
        tokenDone('exec-other', 'other answer'),
      ]);

      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      expect(findByExecution(result, 'exec-other')?.content).toBe('other answer');
      expect(findByExecution(result, 'exec-other')?.pending).not.toBe(true);

      await act(async () => {
        resolvePost({ data: { success: true, message: 'mine', session_id: SESSION } });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(findByExecution(result, 'exec-mine')?.content).toBe('mine');
      expect(findByExecution(result, 'exec-other')?.content).toBe('other answer');
    });

    it('clears the checking status and discards the draft when the POST reports failure', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      emitBurst([
        token('exec-review-fail', 'optimistic draft'),
        tokenDone('exec-review-fail', 'optimistic draft'),
      ]);
      expect(result.current.statusMessage).toBe('Checking answer...');

      await act(async () => {
        resolvePost({
          data: {
            success: false,
            message: 'Request incomplete',
            session_id: SESSION,
            execution_id: 'exec-review-fail',
            error_code: 'outcome_unconfirmed',
            failure_reason: 'outcome_unconfirmed',
          },
        });
      });
      await waitFor(() => expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toBe(true));

      expect(result.current.isProcessing).toBe(false);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      expect(findByExecution(result, 'exec-review-fail')).toBeUndefined();
      expect(result.current.messages.some((m: any) => m.pending === true)).toBe(false);
      expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(1);
    });

    it('handleStop discards the unverified draft and keeps the stop notice; late frames cannot resurrect or re-lock', async () => {
      const { result } = mountChat();
      // An earlier confirmed turn must survive this stop.
      emitBurst([token('exec-stop-earlier', 'confirmed earlier answer')]);
      emit(tokenDone('exec-stop-earlier', 'confirmed earlier answer'));

      await startPendingTurn(result);

      emitBurst([
        token('exec-stop', 'partial'),
        tokenDone('exec-stop', 'partial'),
      ]);
      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).toBe('Checking answer...');

      await act(async () => { await result.current.handleStop(); });
      expect(result.current.isProcessing).toBe(false);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      expect(findByExecution(result, 'exec-stop')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === 'partial',
        ),
      ).toBe(false);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'system' && m.content === '🚫 Agent execution stopped by user.',
        ),
      ).toBe(true);
      expect(findByExecution(result, 'exec-stop-earlier')?.content).toBe('confirmed earlier answer');

      // Frames flushed after the stop are still for the aborted turn and must
      // neither recreate the provisional answer nor re-lock the composer.
      emitBurst([token('exec-stop', ' late'), tokenDone('exec-stop', 'partial late')]);
      expect(result.current.isProcessing).toBe(false);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      expect(findByExecution(result, 'exec-stop')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && String(m.content).includes('partial'),
        ),
      ).toBe(false);
    });

    it('handleStop before React commits a queued token leaves no leaked draft', async () => {
      const { result } = mountChat();
      await startPendingTurn(result);

      let stopPromise!: Promise<void>;
      // Queue the token's React update and stop before that batch commits.
      await act(async () => {
        bridge.listeners.forEach((h) => h(token('exec-stop-queued', 'leaked draft')));
        stopPromise = result.current.handleStop();
      });
      await act(async () => { await stopPromise; });

      expect(result.current.isProcessing).toBe(false);
      expect(findByExecution(result, 'exec-stop-queued')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && String(m.content).includes('leaked draft'),
        ),
      ).toBe(false);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'system' && m.content === '🚫 Agent execution stopped by user.',
        ),
      ).toBe(true);

      emitBurst([
        token('exec-stop-queued', ' late'),
        tokenDone('exec-stop-queued', 'leaked draft late'),
      ]);
      expect(findByExecution(result, 'exec-stop-queued')).toBeUndefined();
      expect(result.current.isProcessing).toBe(false);
    });

    it('a legacy streaming:complete while the POST is pending cannot unlock or append an answer', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      emit({ type: 'streaming:start', id: 'legacy-pending' });
      emit({ type: 'streaming:complete', id: 'legacy-pending', content: 'legacy false answer' });

      // The legacy completion must not clear the lock, change the checking
      // status, or surface its content as this turn's completed answer.
      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).toBe('Checking answer...');
      expect(result.current.currentStreamId).toBeNull();
      expect(answers(result).some((m: any) => m.content === 'legacy false answer')).toBe(false);

      await act(async () => {
        resolvePost({ data: { success: true, message: 'authoritative answer', session_id: SESSION } });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(answers(result).some((m: any) => m.content === 'authoritative answer')).toBe(true);
      expect(answers(result).some((m: any) => m.content === 'legacy false answer')).toBe(false);

      // A late legacy completion for the discarded id cannot settle again.
      emit({ type: 'streaming:complete', id: 'legacy-pending', content: 'legacy false answer' });
      expect(answers(result).some((m: any) => m.content === 'legacy false answer')).toBe(false);
    });
  });

  describe('structured failure after a streamed draft', () => {
    const failedResponse = (overrides: Record<string, any> = {}) => ({
      data: {
        success: false,
        message: 'The model returned no content; this turn failed.',
        session_id: SESSION,
        error_code: 'outcome_unconfirmed',
        failure_reason: 'outcome_unconfirmed',
        ...overrides,
      },
    });

    /** Start a turn whose POST stays in flight; return its resolver. */
    const startPendingTurn = async (result: { current: any }) => {
      await act(async () => { result.current.setInput('question'); });
      let resolvePost!: (v: any) => void;
      const pendingPost = new Promise<any>((res) => { resolvePost = res; });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return pendingPost;
        }
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });
      // handleSend loads api-client with a dynamic import, so the POST is not
      // issued synchronously. Wait until the mock has actually been reached
      // before handing the resolver to the test; otherwise it resolves the
      // no-op and the real request hangs until the test times out.
      await waitFor(() =>
        expect(mockPost).toHaveBeenCalledWith('/api/chat/message', expect.anything(), expect.anything()),
      );
      return (data: any) => resolvePost(data);
    };

    it('removes only this turn’s streamed draft, keeps one truthful error and an earlier draft', async () => {
      const { result } = mountChat();
      // An earlier, unrelated streamed assistant draft in the same session.
      emitBurst([token('exec-earlier', 'earlier draft')]);
      emit(tokenDone('exec-earlier', 'earlier draft'));

      const resolvePost = await startPendingTurn(result);
      emitBurst([
        token('exec-draft', 'partial draft'),
        tokenDone('exec-draft', 'partial draft'),
      ]);
      expect(findByExecution(result, 'exec-draft')?.content).toBe('partial draft');

      await act(async () => {
        resolvePost(failedResponse({ execution_id: 'exec-draft' }));
      });

      await waitFor(() => expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toBe(true));

      expect(findByExecution(result, 'exec-draft')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === 'partial draft',
        ),
      ).toBe(false);
      // The earlier draft is not swept up by text/type matching.
      expect(findByExecution(result, 'exec-earlier')?.content).toBe('earlier draft');

      const failures = result.current.messages.filter((m: any) => m.type === 'error');
      expect(failures).toHaveLength(1);
      expect(failures[0].content).toBe('The model returned no content; this turn failed.');
      expect(failures[0].errorCode).toBe('outcome_unconfirmed');
      expect(result.current.isProcessing).toBe(false);
    });

    it.each([
      ['omits the execution id', undefined],
      ['names a different execution id', 'exec-http-failure'],
    ])('still removes the bound draft when the failure response %s', async (_label: string | undefined, httpExecutionId: string | undefined) => {
      const { result } = mountChat();
      if (httpExecutionId) {
        // Another turn's completed draft already occupies the id this failure
        // response mentions. It is not this turn's bubble and must survive.
        emitBurst([token(httpExecutionId, 'other turn draft')]);
        emit(tokenDone(httpExecutionId, 'other turn draft'));
      }
      const resolvePost = await startPendingTurn(result);
      emitBurst([
        token('exec-bound-draft', 'bound draft'),
        tokenDone('exec-bound-draft', 'bound draft'),
      ]);
      expect(findByExecution(result, 'exec-bound-draft')?.content).toBe('bound draft');

      await act(async () => {
        resolvePost(failedResponse({
          ...(httpExecutionId ? { execution_id: httpExecutionId } : {}),
        }));
      });

      await waitFor(() => expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toBe(true));

      expect(findByExecution(result, 'exec-bound-draft')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && m.content === 'bound draft',
        ),
      ).toBe(false);
      if (httpExecutionId) {
        // A response id that differs from the bound id must not delete the
        // unrelated turn that actually owns that id.
        expect(findByExecution(result, httpExecutionId)?.content).toBe('other turn draft');
      }
    });

    it('removes a draft whose token update was still queued when the failure lands', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);

      // Token and failure land in the same React batch: the removal must see
      // the queued draft (functional update), not the previous render's list.
      await act(async () => {
        bridge.listeners.forEach((h) => h(token('exec-queued', 'queued draft')));
        resolvePost(failedResponse({ execution_id: 'exec-queued' }));
      });

      await waitFor(() => expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toBe(true));
      expect(findByExecution(result, 'exec-queued')).toBeUndefined();
      expect(
        result.current.messages.filter(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toHaveLength(1);
    });

    it('a late done frame cannot resurrect the discarded draft', async () => {
      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);
      emitBurst([token('exec-late', 'stale draft')]);

      await act(async () => {
        resolvePost(failedResponse({ execution_id: 'exec-late' }));
      });
      await waitFor(() => expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toBe(true));
      expect(findByExecution(result, 'exec-late')).toBeUndefined();

      // The socket flushes a completion it buffered before the POST returned.
      emit(tokenDone('exec-late', 'stale draft'));

      expect(findByExecution(result, 'exec-late')).toBeUndefined();
      expect(
        result.current.messages.filter(
          (m: any) => m.type === 'error' && m.errorCode === 'outcome_unconfirmed',
        ),
      ).toHaveLength(1);
    });

    it('converges a POST failure with history that landed first by execution identity and keeps unrelated failures', async () => {
      const failureText = 'The model returned no content; this turn failed.';
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                {
                  id: 'durable-fail-meta',
                  execution_id: 'exec-meta-bound',
                  response: {
                    message: failureText,
                    success: false,
                    error_code: 'outcome_unconfirmed',
                    failure_reason: 'outcome_unconfirmed',
                  },
                },
                {
                  id: 'durable-unrelated',
                  response: {
                    message: failureText,
                    success: false,
                    error_code: 'outcome_unconfirmed',
                    failure_reason: 'outcome_unconfirmed',
                  },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() => expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(2));

      const resolvePost = await startPendingTurn(result);
      emitBurst([
        token('exec-meta-bound', 'draft'),
        tokenDone('exec-meta-bound', 'draft'),
      ]);
      await act(async () => {
        resolvePost(failedResponse({
          message: failureText,
          execution_id: 'exec-meta-bound',
        }));
      });
      await waitFor(() => expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(2));

      const failures = result.current.messages.filter((m: any) => m.type === 'error');
      expect(findByExecution(result, 'exec-meta-bound')?.type).toBe('error');
      expect(failures.some((m: any) => m.id === 'durable-unrelated')).toBe(true);
      expect(failures.some((m: any) => m.id === 'durable-fail-meta')).toBe(true);
    });

    it('converges a POST failure with history that landed after it by execution plus error type and keeps unrelated failures', async () => {
      const failureText = 'The model returned no content; this turn failed.';
      let resolveHistory!: (v: any) => void;
      const pendingHistory = new Promise<any>((res) => { resolveHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) return pendingHistory;
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      const resolvePost = await startPendingTurn(result);
      emitBurst([
        token('exec-fail', 'draft'),
        tokenDone('exec-fail', 'draft'),
      ]);
      await act(async () => {
        resolvePost(failedResponse({ message: failureText, execution_id: 'exec-fail' }));
      });
      await waitFor(() => expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(1));

      await act(async () => {
        resolveHistory({
          status: 200,
          data: {
            messages: [
              {
                id: 'durable-fail-exec',
                execution_id: 'exec-fail',
                response: {
                  message: failureText,
                  success: false,
                  error_code: 'outcome_unconfirmed',
                  failure_reason: 'outcome_unconfirmed',
                },
              },
              {
                id: 'durable-unrelated-exec',
                execution_id: 'exec-other',
                response: {
                  message: failureText,
                  success: false,
                  error_code: 'outcome_unconfirmed',
                  failure_reason: 'outcome_unconfirmed',
                },
              },
            ],
          },
        });
      });
      await waitFor(() => expect(
        result.current.messages.filter((m: any) => m.type === 'error'),
      ).toHaveLength(2));

      const failures = result.current.messages.filter((m: any) => m.type === 'error');
      expect(failures.some((m: any) => m.id === 'durable-fail-exec')).toBe(true);
      expect(failures.some((m: any) => m.id === 'durable-unrelated-exec')).toBe(true);
    });
  });

  describe('legacy streaming:* compatibility', () => {
    it('still surfaces currentStreamId and streamingContent for the legacy stream', () => {
      const { result } = mountChat();
      emit({ type: 'streaming:start', id: 'legacy-1' });
      expect(result.current.currentStreamId).toBe('legacy-1');
    });

    it('a matching streaming:complete still resolves the legacy turn', () => {
      const { result } = mountChat();
      emit({ type: 'streaming:start', id: 'legacy-1' });
      emit({ type: 'streaming:complete', id: 'legacy-1', content: 'legacy answer' });
      expect(result.current.currentStreamId).toBeNull();
      expect(answers(result).some((m: any) => m.content === 'legacy answer')).toBe(true);
    });
  });

  describe('document sources from metadata', () => {
    it('maps only valid document_sources from the immediate HTTP response', async () => {
      const { result } = mountChat();
      await act(async () => { result.current.setInput('q'); });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: 'answer with sources',
              session_id: SESSION,
              metadata: {
                document_sources: [
                  { resource_id: 'doc/1', file_name: 'Brief.pdf' },
                  { resource_id: 'doc 2', file_name: 'Notes.txt' },
                  { resource_id: '', file_name: 'empty.pdf' },
                  { resource_id: 'missing-name' },
                  { resource_id: 7, file_name: 'numeric.pdf' },
                  null,
                ],
              },
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });

      await act(async () => { await result.current.handleSend(); });

      const answer = answers(result).find((m: any) => m.content === 'answer with sources');
      expect(answer?.documentSources).toEqual([
        { resourceId: 'doc/1', fileName: 'Brief.pdf' },
        { resourceId: 'doc 2', fileName: 'Notes.txt' },
      ]);
    });

    it('maps only valid document_sources from saved history', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [{
                id: 'h1',
                message: 'question',
                response: {
                  message: 'history answer',
                  metadata: {
                    document_sources: [
                      { resource_id: 'hist-1', file_name: 'History.pdf' },
                      { resource_id: '', file_name: 'bad.pdf' },
                      { resource_id: 'hist-2' },
                    ],
                  },
                },
              }],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() => {
        expect(answers(result).some((m: any) => m.content === 'history answer')).toBe(true);
      });
      const answer = answers(result).find((m: any) => m.content === 'history answer');
      expect(answer?.documentSources).toEqual([
        { resourceId: 'hist-1', fileName: 'History.pdf' },
      ]);
    });
  });

  describe('shared 300-second request deadline', () => {
    afterEach(() => {
      jest.useRealTimers();
    });

    /** Flush the initial history effect before a fake-timer test starts a turn. */
    const mountSettledChat = async () => {
      const rendered = mountChat();
      for (let i = 0; i < 20; i += 1) {
        await act(async () => { await Promise.resolve(); });
      }
      return rendered;
    };

    /** Start a turn whose POST stays pending, flushing the dynamic import. */
    const startPendingTurn = async (result: { current: any }) => {
      await act(async () => { result.current.setInput('question'); });
      let resolvePost!: (v: any) => void;
      let rejectPost!: (e: any) => void;
      const pendingPost = new Promise<any>((res, rej) => {
        resolvePost = res;
        rejectPost = rej;
      });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') return pendingPost;
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });
      for (let i = 0; i < 20; i += 1) {
        if (mockPost.mock.calls.some(([url]) => url === '/api/chat/message')) break;
        await act(async () => { await Promise.resolve(); });
      }
      expect(mockPost).toHaveBeenCalledWith('/api/chat/message', expect.anything(), expect.anything());
      return { resolvePost, rejectPost };
    };

    it('accepts a valid response after 150 seconds without timing out', async () => {
      jest.useFakeTimers();
      const { result } = await mountSettledChat();
      const { resolvePost } = await startPendingTurn(result);
      const postCall = mockPost.mock.calls.find(([url]) => url === '/api/chat/message');
      expect(postCall?.[2]?.timeout).toBe(300000);

      emitBurst([
        token('exec-slow', 'slow '),
        tokenDone('exec-slow', 'slow answer'),
      ]);
      act(() => { jest.advanceTimersByTime(150000); });

      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).toBe('Checking answer...');
      expect(findByExecution(result, 'exec-slow')?.pending).toBe(true);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && /timed out/i.test(String(m.content)),
        ),
      ).toBe(false);

      await act(async () => {
        resolvePost({ data: { success: true, message: 'slow answer', session_id: SESSION } });
        for (let i = 0; i < 10; i += 1) await Promise.resolve();
      });

      expect(result.current.isProcessing).toBe(false);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      const settled = findByExecution(result, 'exec-slow');
      expect(settled?.content).toBe('slow answer');
      expect(settled?.pending).not.toBe(true);
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'error' && /timed out/i.test(String(m.content)),
        ),
      ).toBe(false);
    });

    it('discards an unconfirmed streamed draft, shows an incomplete notice, and rejects late frames and results', async () => {
      jest.useFakeTimers();
      const { result } = await mountSettledChat();

      // An earlier, confirmed turn must survive this turn's timeout.
      emitBurst([token('exec-timeout-earlier', 'confirmed earlier answer')]);
      emit(tokenDone('exec-timeout-earlier', 'confirmed earlier answer'));

      const { resolvePost } = await startPendingTurn(result);
      emitBurst([
        token('exec-timeout', 'provisional draft'),
        tokenDone('exec-timeout', 'provisional draft'),
      ]);
      expect(result.current.isProcessing).toBe(true);
      expect(result.current.statusMessage).toBe('Checking answer...');
      expect(findByExecution(result, 'exec-timeout')?.pending).toBe(true);

      act(() => { jest.advanceTimersByTime(300000); });

      // The draft was never confirmed saved: it is gone, not silently finalized.
      expect(result.current.isProcessing).toBe(false);
      expect(result.current.statusMessage).not.toBe('Checking answer...');
      expect(findByExecution(result, 'exec-timeout')).toBeUndefined();
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && String(m.content).includes('provisional draft'),
        ),
      ).toBe(false);
      expect(result.current.messages.some((m: any) => m.pending === true)).toBe(false);

      const notice = result.current.messages.find(
        (m: any) => m.type === 'error' && /timed out/i.test(String(m.content)),
      );
      expect(notice).toBeDefined();
      expect(notice.content).toMatch(/incomplete/i);
      expect(notice.content).toMatch(/300 seconds/i);
      expect(notice.content).not.toMatch(/120 seconds/i);
      expect(notice.content).toMatch(/history/i);
      expect(notice.content).toMatch(/retry/i);
      expect(findByExecution(result, 'exec-timeout-earlier')?.content).toBe('confirmed earlier answer');

      // Late token frames for the timed-out execution cannot resurrect the draft.
      emitBurst([
        token('exec-timeout', ' late'),
        tokenDone('exec-timeout', 'provisional draft late'),
      ]);
      expect(findByExecution(result, 'exec-timeout')).toBeUndefined();
      expect(result.current.isProcessing).toBe(false);

      // The late HTTP success is stale and must not settle or append an answer.
      await act(async () => {
        resolvePost({ data: { success: true, message: 'stale saved answer', session_id: SESSION } });
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(
        result.current.messages.some(
          (m: any) => m.type === 'assistant' && String(m.content).includes('stale saved answer'),
        ),
      ).toBe(false);
      expect(result.current.isProcessing).toBe(false);
      expect(result.current.messages.filter((m: any) => m.type === 'error')).toHaveLength(1);
      expect(findByExecution(result, 'exec-timeout-earlier')?.content).toBe('confirmed earlier answer');
    });

    it('ignores a late POST rejection after the timeout without adding an error or re-locking', async () => {
      jest.useFakeTimers();
      const { result } = await mountSettledChat();
      const { rejectPost } = await startPendingTurn(result);
      emitBurst([
        token('exec-timeout-reject', 'provisional draft'),
        tokenDone('exec-timeout-reject', 'provisional draft'),
      ]);

      act(() => { jest.advanceTimersByTime(300000); });
      expect(result.current.messages.filter((m: any) => m.type === 'error')).toHaveLength(1);

      await act(async () => {
        rejectPost(new Error('aborted after timeout'));
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(result.current.messages.filter((m: any) => m.type === 'error')).toHaveLength(1);
      expect(result.current.isProcessing).toBe(false);
      expect(findByExecution(result, 'exec-timeout-reject')).toBeUndefined();
    });
  });

  describe('new session adoption and genuine session switches', () => {
    const WELCOME_ID = 'welcome';
    const PROVISIONAL_ANSWER = 'Provisional streamed draft';
    const FINAL_ANSWER = 'Final confirmed answer';

    /** A parent that applies onSessionCreated back into the sessionId prop. */
    const mountDynamicChat = (initialSessionId: string | null) =>
      renderHook(() => {
        const [sessionId, setSessionId] = useState<string | null>(initialSessionId);
        const onSessionCreated = useCallback((next: string) => setSessionId(next), []);
        const chat = useChatInterface({
          sessionId,
          initialAgentId: null,
          onSessionCreated,
        });
        return { ...chat, sessionId, setSessionId };
      });

    const startPendingPost = async (result: { current: any }, prompt: string) => {
      await act(async () => { result.current.setInput(prompt); });
      let resolvePost!: (v: any) => void;
      const pendingPost = new Promise<any>((res) => { resolvePost = res; });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') return pendingPost;
        return Promise.resolve({ data: { success: true } });
      });
      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      ));
      return (data: any) => resolvePost(data);
    };

    /** Real history shape: one user row (no execution id) and one assistant
     * row carrying the response and execution id, with distinct row ids. */
    const durableTurn = (
      userId: string,
      assistantId: string,
      prompt: string,
      answer: string,
      executionId: string,
    ) => [
      { id: userId, role: 'user', message: prompt },
      {
        id: assistantId,
        role: 'assistant',
        execution_id: executionId,
        response: { message: answer, success: true },
      },
    ];

    const historyResponse = (messages: any[]) => ({
      status: 200,
      data: { messages },
    });

    const userPrompts = (result: { current: any }) =>
      result.current.messages
        .filter((m: any) => m.type === 'user')
        .map((m: any) => m.content);

    const assistantAnswers = (result: { current: any }) =>
      result.current.messages
        .filter((m: any) => m.type === 'assistant' && m.id !== WELCOME_ID)
        .map((m: any) => m.content);

    it('keeps one prompt and one final answer across streamed first-turn adoption and history reload', async () => {
      const prompt = 'First question';
      const executionId = 'exec-adopt';
      const durableRows = durableTurn(
        'history-user-first',
        'history-assistant-first',
        prompt,
        FINAL_ANSWER,
        executionId,
      );
      let resolveAdoptionHistory!: (v: any) => void;
      const adoptionHistory = new Promise<any>((res) => { resolveAdoptionHistory = res; });
      let serveReload = false;
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return serveReload
            ? Promise.resolve(historyResponse(durableRows))
            : adoptionHistory;
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'First chat' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result, unmount } = mountDynamicChat('new');
      const resolvePost = await startPendingPost(result, prompt);

      // The stream's first frame adopts the real session; the parent echoes it
      // back as a sessionId prop change while the turn is still in flight.
      emit(token(executionId, 'Provisional ', 'real-session'));
      await waitFor(() => expect(result.current.sessionId).toBe('real-session'));

      expect(userPrompts(result)).toEqual([prompt]);
      expect(assistantAnswers(result)).toEqual(['Provisional ']);
      expect(result.current.isProcessing).toBe(true);

      emitBurst([
        token(executionId, 'streamed ', 'real-session'),
        token(executionId, 'draft', 'real-session'),
        tokenDone(executionId, PROVISIONAL_ANSWER, 'real-session'),
      ]);
      expect(findByExecution(result, executionId)?.content).toBe(PROVISIONAL_ANSWER);

      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: FINAL_ANSWER,
            session_id: 'real-session',
            execution_id: executionId,
            suggested_actions: ['Review sources'],
          },
        });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      // Deliver the adopted session's two-row history whenever (or whether) it
      // was requested; message integrity must not depend on a refetch.
      await act(async () => {
        resolveAdoptionHistory(historyResponse(durableRows));
        await Promise.resolve();
        await Promise.resolve();
        await new Promise((resolve) => setTimeout(resolve, 0));
      });

      expect(userPrompts(result)).toEqual([prompt]);
      expect(assistantAnswers(result)).toEqual([FINAL_ANSWER]);
      expect(result.current.messages.filter((m: any) => m.type === 'user')).toHaveLength(1);
      expect(result.current.messages.filter(
        (m: any) => m.type === 'assistant' && m.id !== WELCOME_ID,
      )).toHaveLength(1);
      expect(result.current.messages.some(
        (m: any) => typeof m.content === 'string' && m.content.includes(PROVISIONAL_ANSWER),
      )).toBe(false);
      expect(result.current.isProcessing).toBe(false);

      // The live turn's suggested actions survive durable history catching up
      // with the same final text, even though history does not persist them.
      const liveAnswer = result.current.messages.find(
        (m: any) => m.type === 'assistant' && m.content === FINAL_ANSWER,
      );
      expect(liveAnswer?.actions).toEqual(['Review sources']);

      // Reopen the adopted conversation from persisted history.
      unmount();
      serveReload = true;
      const reloaded = mountDynamicChat('real-session');
      await waitFor(() => expect(assistantAnswers(reloaded.result)).toEqual([FINAL_ANSWER]));

      expect(userPrompts(reloaded.result)).toEqual([prompt]);
      expect(assistantAnswers(reloaded.result)).toEqual([FINAL_ANSWER]);
      expect(reloaded.result.current.messages.some(
        (m: any) => typeof m.content === 'string' && m.content.includes(PROVISIONAL_ANSWER),
      )).toBe(false);
    });

    it('keeps one prompt and one answer when the first send is REST-only without an execution id or stream', async () => {
      const prompt = 'REST only question';
      const durableRows = durableTurn(
        'history-user-rest',
        'history-assistant-rest',
        prompt,
        FINAL_ANSWER,
        'exec-rest-durable',
      );
      let resolveAdoptionHistory!: (v: any) => void;
      const adoptionHistory = new Promise<any>((res) => { resolveAdoptionHistory = res; });
      let serveReload = false;
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return serveReload
            ? Promise.resolve(historyResponse(durableRows))
            : adoptionHistory;
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'REST chat' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result, unmount } = mountDynamicChat('new');
      const resolvePost = await startPendingPost(result, prompt);

      // No token frames: adoption and the answer come from the REST POST alone,
      // whose successful response carries no execution id.
      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: FINAL_ANSWER,
            session_id: 'rest-session',
          },
        });
      });
      await waitFor(() => expect(result.current.sessionId).toBe('rest-session'));
      await waitFor(() => expect(result.current.isProcessing).toBe(false));

      expect(userPrompts(result)).toEqual([prompt]);
      expect(assistantAnswers(result)).toEqual([FINAL_ANSWER]);

      await act(async () => {
        resolveAdoptionHistory(historyResponse(durableRows));
        await Promise.resolve();
        await Promise.resolve();
        await new Promise((resolve) => setTimeout(resolve, 0));
      });

      expect(userPrompts(result)).toEqual([prompt]);
      expect(assistantAnswers(result)).toEqual([FINAL_ANSWER]);
      expect(result.current.messages.filter((m: any) => m.type === 'user')).toHaveLength(1);
      expect(result.current.messages.filter(
        (m: any) => m.type === 'assistant' && m.id !== WELCOME_ID,
      )).toHaveLength(1);

      unmount();
      serveReload = true;
      const reloaded = mountDynamicChat('rest-session');
      await waitFor(() => expect(assistantAnswers(reloaded.result)).toEqual([FINAL_ANSWER]));

      expect(userPrompts(reloaded.result)).toEqual([prompt]);
      expect(assistantAnswers(reloaded.result)).toEqual([FINAL_ANSWER]);
    });

    it('still clears and reloads history on a genuine switch after adoption', async () => {
      const adoptedPrompt = 'Adopted question';
      const adoptedExecution = 'exec-adopt-switch';
      const otherPrompt = 'Other question';
      const otherAnswer = 'Other saved answer';
      let resolveAdoptedHistory!: (v: any) => void;
      const adoptedHistory = new Promise<any>((res) => { resolveAdoptedHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/other-session')) {
          return Promise.resolve(historyResponse(durableTurn(
            'other-user-row',
            'other-assistant-row',
            otherPrompt,
            otherAnswer,
            'exec-other-durable',
          )));
        }
        if (url.includes('/api/chat/history/')) return adoptedHistory;
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountDynamicChat('new');
      const resolvePost = await startPendingPost(result, adoptedPrompt);
      emit(token(adoptedExecution, 'Provisional ', 'adopted-session'));
      await waitFor(() => expect(result.current.sessionId).toBe('adopted-session'));
      emit(tokenDone(adoptedExecution, PROVISIONAL_ANSWER, 'adopted-session'));
      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: FINAL_ANSWER,
            session_id: 'adopted-session',
            execution_id: adoptedExecution,
          },
        });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(userPrompts(result)).toEqual([adoptedPrompt]);
      expect(assistantAnswers(result)).toEqual([FINAL_ANSWER]);

      await act(async () => { result.current.setSessionId('other-session'); });
      await waitFor(() => expect(assistantAnswers(result)).toEqual([otherAnswer]));

      expect(userPrompts(result)).toEqual([otherPrompt]);
      expect(assistantAnswers(result)).toEqual([otherAnswer]);
      expect(result.current.messages.some(
        (m: any) => typeof m.content === 'string' && (
          m.content.includes(adoptedPrompt)
          || m.content.includes(FINAL_ANSWER)
          || m.content.includes(PROVISIONAL_ANSWER)
        ),
      )).toBe(false);
      expect(result.current.isProcessing).toBe(false);

      // Neither a late adopted-session history response nor a late frame for
      // the old conversation can re-enter the newly selected one.
      await act(async () => {
        resolveAdoptedHistory(historyResponse(durableTurn(
          'adopted-user-row',
          'adopted-assistant-row',
          adoptedPrompt,
          FINAL_ANSWER,
          adoptedExecution,
        )));
        await Promise.resolve();
        await Promise.resolve();
      });
      emit(tokenDone(adoptedExecution, 'Adopted answer late', 'adopted-session'));
      expect(userPrompts(result)).toEqual([otherPrompt]);
      expect(assistantAnswers(result)).toEqual([otherAnswer]);
      expect(result.current.messages.some(
        (m: any) => m.content === 'Adopted answer late',
      )).toBe(false);
    });

    it('invalidates a pending turn from the previous session on a genuine switch', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/session-a')) {
          return Promise.resolve(historyResponse(durableTurn(
            'a-earlier-user',
            'a-earlier-assistant',
            'Earlier A question',
            'Earlier A answer',
            'exec-a-earlier',
          )));
        }
        if (url.includes('/api/chat/history/session-b')) {
          return Promise.resolve(historyResponse(durableTurn(
            'b-user-row',
            'b-assistant-row',
            'B question',
            'B saved answer',
            'exec-b-durable',
          )));
        }
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve(historyResponse([]));
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountDynamicChat('session-a');
      await waitFor(() => expect(assistantAnswers(result)).toEqual(['Earlier A answer']));

      const resolvePost = await startPendingPost(result, 'Question on A');
      emit(token('exec-old', 'A draft', 'session-a'));
      expect(findByExecution(result, 'exec-old')?.content).toBe('A draft');
      expect(userPrompts(result)).toEqual(['Earlier A question', 'Question on A']);

      await act(async () => { result.current.setSessionId('session-b'); });
      await waitFor(() => expect(assistantAnswers(result)).toEqual(['B saved answer']));
      expect(userPrompts(result)).toEqual(['B question']);

      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: 'Leaked A answer',
            session_id: 'session-a',
            execution_id: 'exec-old',
          },
        });
        await Promise.resolve();
      });
      expect(result.current.messages.some(
        (m: any) => m.content === 'Question on A'
          || m.content === 'Leaked A answer'
          || m.content === 'A draft'
          || m.content === 'Earlier A question'
          || m.content === 'Earlier A answer',
      )).toBe(false);
      expect(userPrompts(result)).toEqual(['B question']);
      expect(assistantAnswers(result)).toEqual(['B saved answer']);
      expect(result.current.isProcessing).toBe(false);
    });

    it('does not restore old messages or warn when a regenerate is aborted by a genuine session switch', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/session-a')) {
          return Promise.resolve(historyResponse(durableTurn(
            'a-user-row',
            'a-assistant-row',
            'A question',
            'A answer',
            'exec-a-durable',
          )));
        }
        if (url.includes('/api/chat/history/session-b')) {
          return Promise.resolve(historyResponse(durableTurn(
            'b-user-row',
            'b-assistant-row',
            'B question',
            'B answer',
            'exec-b-durable',
          )));
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountDynamicChat('session-a');
      await waitFor(() => expect(assistantAnswers(result)).toEqual(['A answer']));

      let rejectPost!: (e: any) => void;
      const pendingPost = new Promise<any>((_res, rej) => { rejectPost = rej; });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') return pendingPost;
        return Promise.resolve({ data: { success: true } });
      });

      let regenerate!: Promise<void>;
      act(() => { regenerate = result.current.handleRegenerate('a-assistant-row'); });
      await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      ));

      await act(async () => { result.current.setSessionId('session-b'); });
      await waitFor(() => expect(assistantAnswers(result)).toEqual(['B answer']));

      await act(async () => {
        rejectPost(new Error('aborted by session switch'));
        await regenerate;
      });

      expect(userPrompts(result)).toEqual(['B question']);
      expect(assistantAnswers(result)).toEqual(['B answer']);
      expect(result.current.messages.some(
        (m: any) => m.content === 'A question' || m.content === 'A answer',
      )).toBe(false);
      expect(mockToastFn).not.toHaveBeenCalledWith(expect.objectContaining({
        title: 'Regenerate failed',
      }));
    });
  });

  describe('agent greeting', () => {
    it('shows the agent greeting under StrictMode effect replay after cleanup cancels the first fetch', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/agents/agent-greet')) {
          return Promise.resolve({
            status: 200,
            data: { display_name: 'Ada', category: 'Research' },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = renderHook(
        () => useChatInterface({ sessionId: null, initialAgentId: 'agent-greet' }),
        { wrapper: ({ children }) => createElement(StrictMode, null, children) },
      );

      await waitFor(() => expect(result.current.messages).toEqual([
        expect.objectContaining({
          id: 'welcome',
          content: "Hello! I'm Ada, your Research hire. How can I help you today?",
        }),
      ]));
    });
  });

  describe('schedule review over normal chat', () => {
    const SCHEDULE_REQUEST = 'Schedule Weekly Report every Monday at 9 AM Toronto time';

    const mountSettledChat = async () => {
      const rendered = mountChat();
      await act(async () => {
        for (let i = 0; i < 20; i += 1) await Promise.resolve();
      });
      return rendered;
    };

    const scheduleReviews = (result: { current: any }) =>
      result.current.messages.filter((m: any) => m.scheduleReviewRequest);

    const chatPosts = () =>
      mockPost.mock.calls.filter(([url]) => url === '/api/chat/message');

    it('sends a qualifying explicit plain-text request as a normal chat POST with schedule_review context', async () => {
      const REVIEW_MESSAGE = 'Here is the schedule request to review. Nothing has been scheduled.';
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: REVIEW_MESSAGE,
              session_id: SESSION,
              execution_id: 'exec-schedule-review',
              metadata: { schedule_review_request: SCHEDULE_REQUEST },
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();
      mockGet.mockClear();
      mockPost.mockClear();
      mockPatch.mockClear();

      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      let sent = false;
      await act(async () => { sent = await result.current.handleSend(); });

      expect(sent).toBe(true);
      expect(result.current.input).toBe('');
      expect(result.current.isProcessing).toBe(false);
      expect(chatPosts()).toHaveLength(1);
      const body = chatPosts()[0][1];
      expect(body.message).toBe(SCHEDULE_REQUEST);
      expect(body.context.schedule_review).toBe(true);

      const reviews = scheduleReviews(result);
      expect(reviews).toHaveLength(1);
      expect(reviews[0].type).toBe('assistant');
      expect(reviews[0].content).toBe(REVIEW_MESSAGE);
      expect(reviews[0].scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(reviews[0].executionId).toBe('exec-schedule-review');
      expect(reviews[0].content).not.toMatch(/local and unsaved/i);
      expect(mockPatch).not.toHaveBeenCalled();
      expect(mockGet.mock.calls.some(([url]) => String(url).includes('/api/v1/workflows'))).toBe(false);
    });

    it.each([
      ['missing', undefined],
      ['non-string', 42],
      ['empty string', ''],
      ['unrelated text', 'What is on my calendar?'],
    ])('does not restore a review from a %s metadata marker or from message text', async (_label, marker) => {
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: 'Ordinary model reply',
              session_id: SESSION,
              ...(marker !== undefined
                ? { metadata: { schedule_review_request: marker } }
                : {}),
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();

      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => { await result.current.handleSend(); });

      expect(chatPosts()).toHaveLength(1);
      expect(chatPosts()[0][1].context.schedule_review).toBe(true);
      expect(answers(result).some((m: any) => m.content === 'Ordinary model reply')).toBe(true);
      expect(scheduleReviews(result)).toHaveLength(0);
    });

    it('keeps ordinary plain text on normal chat without schedule_review context', async () => {
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: { success: true, message: 'Nothing scheduled today.', session_id: SESSION },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();

      await act(async () => { result.current.setInput('What is on my calendar?'); });
      await act(async () => { await result.current.handleSend(); });

      expect(chatPosts()).toHaveLength(1);
      expect(chatPosts()[0][1].message).toBe('What is on my calendar?');
      expect(chatPosts()[0][1].context.schedule_review).toBeUndefined();
      expect(answers(result).some((m: any) => m.content === 'Nothing scheduled today.')).toBe(true);
      expect(scheduleReviews(result)).toHaveLength(0);
    });

    it('preserves attachments and images without marking schedule_review', async () => {
      const { result } = await mountSettledChat();
      mockPost.mockClear();

      const attachments = [{ id: 'att-1', name: 'Plan.pdf' }];
      await act(async () => {
        result.current.setActiveAttachments(attachments);
        result.current.setInput(SCHEDULE_REQUEST);
      });
      await act(async () => { await result.current.handleSend(); });

      expect(chatPosts()).toHaveLength(1);
      expect(chatPosts()[0][1].message).toBe(SCHEDULE_REQUEST);
      expect(chatPosts()[0][1].context.attachments).toEqual(attachments);
      expect(chatPosts()[0][1].context.schedule_review).toBeUndefined();
      expect(scheduleReviews(result)).toHaveLength(0);

      mockPost.mockClear();
      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => {
        await result.current.handleSend(undefined, ['data:image/png;base64,AAAA']);
      });

      expect(chatPosts()).toHaveLength(1);
      expect(chatPosts()[0][1].images).toEqual(['data:image/png;base64,AAAA']);
      expect(chatPosts()[0][1].context.schedule_review).toBeUndefined();
      expect(scheduleReviews(result)).toHaveLength(0);
    });

    it('excludes schedule_review when regenerating the original prompt', async () => {
      let messagePosts = 0;
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          messagePosts += 1;
          return Promise.resolve({
            data: messagePosts === 1
              ? {
                success: true,
                message: 'Review this schedule',
                session_id: SESSION,
                execution_id: 'exec-sched-first',
                metadata: { schedule_review_request: SCHEDULE_REQUEST },
              }
              : {
                success: true,
                message: 'Regenerated ordinary answer',
                session_id: SESSION,
                execution_id: 'exec-sched-second',
              },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();

      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => { await result.current.handleSend(); });
      const review = scheduleReviews(result)[0];
      expect(review).toBeDefined();

      await act(async () => { await result.current.handleRegenerate(review.id); });

      expect(chatPosts()).toHaveLength(2);
      expect(chatPosts()[1][1].message).toBe(SCHEDULE_REQUEST);
      expect(chatPosts()[1][1].context.schedule_review).toBeUndefined();
      expect(answers(result).some((m: any) => m.content === 'Regenerated ordinary answer')).toBe(true);
      expect(scheduleReviews(result)).toHaveLength(0);
    });

    it('restores a schedule review on history refresh only from a valid typed marker', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'sched-user', message: SCHEDULE_REQUEST },
                {
                  id: 'sched-assistant',
                  execution_id: 'exec-history-sched',
                  response: {
                    message: 'Saved review turn',
                    success: true,
                    metadata: { schedule_review_request: SCHEDULE_REQUEST },
                  },
                },
                { id: 'ordinary-user', message: SCHEDULE_REQUEST },
                {
                  id: 'ordinary-assistant',
                  response: { message: 'Plain model answer' },
                },
                { id: 'bad-type-user', message: SCHEDULE_REQUEST },
                {
                  id: 'bad-type-assistant',
                  response: {
                    message: 'Number marker reply',
                    metadata: { schedule_review_request: 7 },
                  },
                },
                { id: 'bad-text-user', message: SCHEDULE_REQUEST },
                {
                  id: 'bad-text-assistant',
                  response: {
                    message: 'Unrelated marker reply',
                    metadata: { schedule_review_request: 'Make me a sandwich' },
                  },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = await mountSettledChat();
      await waitFor(() => expect(
        result.current.messages.some((m: any) => m.id === 'sched-assistant'),
      ).toBe(true));

      const restored = result.current.messages.find((m: any) => m.id === 'sched-assistant');
      expect(restored.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(restored.content).toBe('Saved review turn');
      expect(scheduleReviews(result)).toHaveLength(1);
      expect(result.current.messages.find((m: any) => m.id === 'ordinary-assistant').scheduleReviewRequest)
        .toBeUndefined();
      expect(result.current.messages.find((m: any) => m.id === 'bad-type-assistant').scheduleReviewRequest)
        .toBeUndefined();
      expect(result.current.messages.find((m: any) => m.id === 'bad-text-assistant').scheduleReviewRequest)
        .toBeUndefined();
      expect(scheduleReviews(result).map((m: any) => m.id)).toEqual(['sched-assistant']);
    });

    it('keeps the live review marker through session adoption, history convergence, and reload', async () => {
      const EXECUTION_ID = 'exec-sched-adopt';
      const LIVE_SESSION = 'sched-session';
      const LIVE_ANSWER = 'Live review answer';
      const DURABLE_ANSWER = 'Saved review answer';
      let resolveAdoptionHistory!: (v: any) => void;
      const adoptionHistory = new Promise<any>((res) => { resolveAdoptionHistory = res; });
      const durableRows = () => [
        { id: 'sched-adopt-user', message: SCHEDULE_REQUEST },
        {
          id: 'sched-adopt-assistant',
          execution_id: EXECUTION_ID,
          response: {
            message: DURABLE_ANSWER,
            success: true,
            metadata: { schedule_review_request: SCHEDULE_REQUEST },
          },
        },
      ];
      let serveReload = false;
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return serveReload
            ? Promise.resolve({ status: 200, data: { messages: durableRows() } })
            : adoptionHistory;
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'New Chat', title_is_default: true } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });
      let resolvePost!: (v: any) => void;
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });

      const { result, unmount } = renderHook(() => {
        const [sessionId, setSessionId] = useState<string | null>('new');
        const onSessionCreated = useCallback((next: string) => setSessionId(next), []);
        const chat = useChatInterface({ sessionId, initialAgentId: null, onSessionCreated });
        return { ...chat, sessionId };
      });
      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(chatPosts()).toHaveLength(1));

      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: LIVE_ANSWER,
            session_id: LIVE_SESSION,
            execution_id: EXECUTION_ID,
            metadata: { schedule_review_request: SCHEDULE_REQUEST },
          },
        });
      });
      await waitFor(() => expect(result.current.sessionId).toBe(LIVE_SESSION));
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(scheduleReviews(result)).toHaveLength(1);
      expect(scheduleReviews(result)[0].scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(result.current.sessionTitle).toBe(SCHEDULE_REQUEST);
      const liveReview = scheduleReviews(result)[0];
      const liveRenderKey = messageRenderKey(liveReview);
      expect(liveReview.id).not.toBe('sched-adopt-assistant');

      await act(async () => {
        resolveAdoptionHistory({ status: 200, data: { messages: durableRows() } });
        await Promise.resolve();
        await Promise.resolve();
      });
      await waitFor(() => expect(
        result.current.messages.some((m: any) => m.id === 'sched-adopt-assistant'),
      ).toBe(true));
      expect(result.current.messages.filter((m: any) => m.type === 'user')).toHaveLength(1);
      expect(scheduleReviews(result)).toHaveLength(1);
      expect(scheduleReviews(result)[0].scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      const adoptedReview = result.current.messages.find(
        (m: any) => m.id === 'sched-adopt-assistant',
      );
      expect(adoptedReview.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(adoptedReview.executionId).toBe(EXECUTION_ID);
      expect(messageRenderKey(adoptedReview)).toBe(liveRenderKey);

      unmount();
      serveReload = true;
      const reloaded = mountChat({ sessionId: LIVE_SESSION });
      await waitFor(() => expect(
        reloaded.result.current.messages.some((m: any) => m.id === 'sched-adopt-assistant'),
      ).toBe(true));
      expect(scheduleReviews(reloaded.result)).toHaveLength(1);
      expect(scheduleReviews(reloaded.result)[0].scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(reloaded.result.current.messages.find((m: any) => m.id === 'sched-adopt-assistant').content)
        .toBe(DURABLE_ANSWER);
    });

    it('carries a valid schedule_review_message_id from an immediate review response only alongside a valid request', async () => {
      const MESSAGE_ID = '11111111-1111-4111-8111-111111111111';
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: 'Linked review ready',
              session_id: SESSION,
              execution_id: 'exec-linked-review',
              metadata: {
                schedule_review_request: SCHEDULE_REQUEST,
                schedule_review_message_id: MESSAGE_ID,
              },
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();
      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => { await result.current.handleSend(); });

      const review = scheduleReviews(result).find(
        (m: any) => m.executionId === 'exec-linked-review',
      );
      expect(review?.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(review?.scheduleReviewMessageId).toBe(MESSAGE_ID);
      expect(chatPosts()).toHaveLength(1);
      expect(chatPosts()[0][1].context.schedule_review_message_id).toBeUndefined();
    });

    it.each([
      ['without a valid request', { schedule_review_message_id: '11111111-1111-4111-8111-111111111111' }, undefined, undefined],
      ['with a non-UUID id', { schedule_review_request: SCHEDULE_REQUEST, schedule_review_message_id: 'assistant-row-1' }, SCHEDULE_REQUEST, undefined],
      ['with a non-string id', { schedule_review_request: SCHEDULE_REQUEST, schedule_review_message_id: 42 }, SCHEDULE_REQUEST, undefined],
    ])('drops metadata.schedule_review_message_id %s', async (_label: string, metadata: Record<string, unknown>, expectedRequest: string | undefined, expectedId: string | undefined) => {
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: 'Review metadata check',
              session_id: SESSION,
              execution_id: 'exec-review-meta',
              metadata,
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });
      const { result } = await mountSettledChat();
      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => { await result.current.handleSend(); });

      const review = result.current.messages.find(
        (m: any) => m.executionId === 'exec-review-meta',
      );
      expect(review?.scheduleReviewRequest).toBe(expectedRequest);
      expect(review?.scheduleReviewMessageId).toBe(expectedId);
    });

    it('restores schedule_review_message_id from history only alongside a valid typed request', async () => {
      const MESSAGE_ID = '22222222-2222-4222-8222-222222222222';
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                {
                  id: 'linked-history-assistant',
                  execution_id: 'exec-history-linked',
                  response: {
                    message: 'Saved linked review',
                    success: true,
                    metadata: {
                      schedule_review_request: SCHEDULE_REQUEST,
                      schedule_review_message_id: MESSAGE_ID,
                    },
                  },
                },
                {
                  id: 'invalid-id-history-assistant',
                  response: {
                    message: 'Saved review with invalid id',
                    metadata: {
                      schedule_review_request: SCHEDULE_REQUEST,
                      schedule_review_message_id: 'not-a-uuid',
                    },
                  },
                },
                {
                  id: 'orphan-id-history-assistant',
                  response: {
                    message: 'Saved reply with orphan id',
                    metadata: { schedule_review_message_id: MESSAGE_ID },
                  },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = await mountSettledChat();
      await waitFor(() => expect(
        result.current.messages.some((m: any) => m.id === 'linked-history-assistant'),
      ).toBe(true));

      const linked = result.current.messages.find(
        (m: any) => m.id === 'linked-history-assistant',
      );
      expect(linked.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(linked.scheduleReviewMessageId).toBe(MESSAGE_ID);
      const invalidId = result.current.messages.find(
        (m: any) => m.id === 'invalid-id-history-assistant',
      );
      expect(invalidId.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(invalidId.scheduleReviewMessageId).toBeUndefined();
      const orphan = result.current.messages.find(
        (m: any) => m.id === 'orphan-id-history-assistant',
      );
      expect(orphan.scheduleReviewRequest).toBeUndefined();
      expect(orphan.scheduleReviewMessageId).toBeUndefined();
    });

    it('keeps schedule_review_message_id when the live response and durable history merge', async () => {
      const MESSAGE_ID = '33333333-3333-4333-8333-333333333333';
      let resolveHistory!: (v: any) => void;
      const pendingHistory = new Promise<any>((res) => { resolveHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) return pendingHistory;
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'S' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return Promise.resolve({
            data: {
              success: true,
              message: 'Merged review answer',
              session_id: SESSION,
              execution_id: 'exec-review-merge',
              metadata: { schedule_review_request: SCHEDULE_REQUEST },
            },
          });
        }
        return Promise.resolve({ data: { success: true } });
      });

      const { result } = await mountSettledChat();
      await act(async () => { result.current.setInput(SCHEDULE_REQUEST); });
      await act(async () => { await result.current.handleSend(); });

      await act(async () => {
        resolveHistory({
          status: 200,
          data: {
            messages: [{
              id: 'durable-linked-review',
              execution_id: 'exec-review-merge',
              response: {
                message: 'Merged review answer',
                success: true,
                metadata: {
                  schedule_review_request: SCHEDULE_REQUEST,
                  schedule_review_message_id: MESSAGE_ID,
                },
              },
            }],
          },
        });
        await Promise.resolve();
        await Promise.resolve();
      });
      await waitFor(() => expect(
        result.current.messages.some((m: any) => m.id === 'durable-linked-review'),
      ).toBe(true));
      const merged = result.current.messages.find(
        (m: any) => m.id === 'durable-linked-review',
      );
      expect(merged.scheduleReviewRequest).toBe(SCHEDULE_REQUEST);
      expect(merged.scheduleReviewMessageId).toBe(MESSAGE_ID);
    });
  });

  describe('header title fallback and durable history refresh', () => {
    it('uses a short normalized first user prompt when the session has no custom title', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'title-user', message: '  Plan\n\tmy   week  ' },
                {
                  id: 'title-assistant',
                  execution_id: 'exec-title',
                  response: { message: 'Sure', success: true },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: '' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() =>
        expect(result.current.messages.some((m: any) => m.id === 'title-assistant')).toBe(true),
      );
      await waitFor(() => expect(result.current.sessionTitle).toBe('Plan my week'));
    });

    it('keeps an explicit custom title over the first prompt', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'custom-user', message: 'First prompt' },
                {
                  id: 'custom-assistant',
                  execution_id: 'exec-custom-title',
                  response: { message: 'Answer', success: true },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: 'My custom title' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() => expect(result.current.sessionTitle).toBe('My custom title'));
    });

    it('ignores a default New Chat placeholder from the session endpoint and shows the first user prompt', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'default-title-user', message: 'Actual first prompt' },
                {
                  id: 'default-title-assistant',
                  execution_id: 'exec-default-title',
                  response: { message: 'Answer', success: true },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({
            status: 200,
            data: { title: 'New Chat', title_is_default: true },
          });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() =>
        expect(result.current.messages.some((m: any) => m.id === 'default-title-assistant')).toBe(true),
      );
      await waitFor(() =>
        expect(mockGet.mock.calls.some(([url]) => String(url).includes('/api/chat/sessions/'))).toBe(true),
      );
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(result.current.sessionTitle).toBe('Actual first prompt');
    });

    it('preserves an explicit custom New Chat title when it is not the default placeholder', async () => {
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'custom-new-chat-user', message: 'First prompt' },
                {
                  id: 'custom-new-chat-assistant',
                  execution_id: 'exec-custom-new-chat',
                  response: { message: 'Answer', success: true },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({
            status: 200,
            data: { title: 'New Chat', title_is_default: false },
          });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result } = mountChat();
      await waitFor(() => expect(result.current.sessionTitle).toBe('New Chat'));
      await waitFor(() =>
        expect(mockGet.mock.calls.some(([url]) => String(url).includes('/api/chat/sessions/'))).toBe(true),
      );
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(result.current.sessionTitle).toBe('New Chat');
    });

    it('never uses the synthetic welcome or a previous conversation as the fallback title', async () => {
      let resolveBetaHistory!: (v: any) => void;
      const pendingBetaHistory = new Promise<any>((res) => { resolveBetaHistory = res; });
      mockGet.mockImplementation((url: string) => {
        if (url.includes('/api/chat/history/sess-alpha')) {
          return Promise.resolve({
            status: 200,
            data: {
              messages: [
                { id: 'alpha-user', message: 'Alpha question' },
                {
                  id: 'alpha-assistant',
                  execution_id: 'exec-alpha',
                  response: { message: 'Alpha answer', success: true },
                },
              ],
            },
          });
        }
        if (url.includes('/api/chat/history/sess-beta')) return pendingBetaHistory;
        if (url.includes('/api/chat/sessions/')) {
          return Promise.resolve({ status: 200, data: { title: '' } });
        }
        return Promise.resolve({ status: 200, data: {} });
      });

      const { result, rerender } = renderHook(
        ({ sid }: { sid: string | null }) =>
          useChatInterface({ sessionId: sid, initialAgentId: null }),
        { initialProps: { sid: 'sess-alpha' as string | null } },
      );
      await waitFor(() => expect(result.current.sessionTitle).toBe('Alpha question'));

      act(() => { rerender({ sid: 'sess-beta' }); });
      expect(result.current.sessionTitle).not.toBe('Alpha question');
      expect(result.current.sessionTitle).toBe('Current Session');

      await act(async () => {
        resolveBetaHistory({
          status: 200,
          data: {
            messages: [
              { id: 'beta-user', message: 'Beta question' },
              {
                id: 'beta-assistant',
                execution_id: 'exec-beta',
                response: { message: 'Beta answer', success: true },
              },
            ],
          },
        });
        await Promise.resolve();
        await Promise.resolve();
      });
      await waitFor(() => expect(result.current.sessionTitle).toBe('Beta question'));

      const fresh = mountChat({ sessionId: null });
      await waitFor(() =>
        expect(fresh.result.current.messages.some((m: any) => m.id === 'welcome')).toBe(true),
      );
      expect(fresh.result.current.sessionTitle).toBe('New Chat');
    });

    it('notifies the parent on a durable reply for an existing session, not on streamed tokens', async () => {
      const onSessionCreated = jest.fn();
      const { result } = mountChat({ onSessionCreated });
      await waitFor(() =>
        expect(mockGet.mock.calls.some(([url]) => String(url).includes('/api/chat/history/'))).toBe(true),
      );
      onSessionCreated.mockClear();

      emitBurst([
        token('exec-existing-session', 'partial '),
        token('exec-existing-session', 'draft'),
      ]);
      emit(tokenDone('exec-existing-session', 'partial draft'));
      expect(onSessionCreated).not.toHaveBeenCalledWith(SESSION);

      let resolvePost!: (v: any) => void;
      mockPost.mockImplementation((url: string) => {
        if (url === '/api/chat/message') {
          return new Promise((res) => { resolvePost = res; });
        }
        return Promise.resolve({ data: { success: true } });
      });
      await act(async () => { result.current.setInput('Follow up question'); });
      act(() => { void result.current.handleSend(); });
      await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
        '/api/chat/message', expect.anything(), expect.anything(),
      ));
      expect(onSessionCreated).not.toHaveBeenCalledWith(SESSION);

      await act(async () => {
        resolvePost({
          data: {
            success: true,
            message: 'Durable answer',
            session_id: SESSION,
            execution_id: 'exec-existing-session',
          },
        });
      });
      await waitFor(() => expect(result.current.isProcessing).toBe(false));
      expect(onSessionCreated).toHaveBeenCalledWith(SESSION);
    });
  });
});
