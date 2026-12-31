/**
 * GlobalChatWidget Component Tests
 *
 * Tests verify the real GlobalChatWidget component
 * (components/GlobalChatWidget.tsx):
 * - floating launcher button opens the chat popover with the welcome message
 * - new session id persisted to localStorage when none exists
 * - sending a message POSTs /api/chat/message (user_id, session_id, context)
 *   and renders the assistant reply with model/provider
 * - failed message POST shows the error toast and a sorry bubble
 * - pending approval fetch shows the HITL banner; approve/reject POSTs the
 *   decision via apiClient and clears the banner
 * - WebSocket: subscribes to workspace:default when connected; agent_step_update
 *   appends a reasoning step; hitl_paused shows the banner; hitl_decision clears it
 * - session history: existing atom_chat_session_id loads /api/chat/history/:sid
 * - New Chat resets the session and messages
 * - suggested actions render as buttons; view_template navigates to the
 *   marketplace with the template id
 *
 * APIs: POST /api/chat/message, GET /api/chat/history/:sid,
 *       GET /api/agents/approvals/pending (same-origin fetch via proxy),
 *       POST /api/agents/approvals/:id (apiClient)
 */
import React from 'react';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { renderWithProviders as render } from '../../tests/test-utils';
import '@testing-library/jest-dom';
import { rest } from 'msw';
import { server } from '@/tests/mocks/server';

const mockToast = jest.fn();
jest.mock('@/components/ui/use-toast', () => ({
  useToast: (): any => ({ toast: mockToast, dismiss: jest.fn(), toasts: [] }),
  ToastProvider: ({ children }: { children: React.ReactNode }) => children,
}));

const mockPush = jest.fn();
let mockRouterPathname = '/';
jest.mock('next/router', () => ({
  useRouter: () => ({
    route: mockRouterPathname,
    pathname: mockRouterPathname,
    query: {},
    asPath: '/dashboard',
    push: mockPush,
    replace: jest.fn(),
    reload: jest.fn(),
    back: jest.fn(),
    prefetch: jest.fn().mockResolvedValue(undefined),
    beforePopState: jest.fn(),
    events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
  }),
}));

const mockApiPost = jest.fn();
jest.mock('../../lib/api-client', () => ({
  apiClient: {
    post: mockApiPost,
    fetch: (url: any, init?: any) => global.fetch(url, init),
  },
}));

// The widget reads frames through the socket's `onMessage` listener — the
// `lastMessage` state slot coalesces a burst, and a turn's reply arrives as one
// — so the mock delivers to listeners as well as the slot, and `isConnected`
// stays live from `wsState`.
jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: require('../../tests/helpers/wsMock').createWebSocketMock({
    isConnectedOf: () => wsState.isConnected,
    subscribe: (channel: string) => wsState.subscribe(channel),
  }),
}));

jest.mock('@/components/Voice/VoiceInput', () => ({
  VoiceInput: () => <div data-testid="voice-input" />,
}));

jest.mock('@/lib/user-role', () => ({
  ...jest.requireActual('@/lib/user-role'),
  useUserRole: () => ({
    role: 'team_lead', userId: null, level: 4,
    isSupervisor: true, isAdmin: false, loading: false,
  }),
}));

import { GlobalChatWidget } from '../GlobalChatWidget';
import { wsMock } from '../../tests/helpers/wsMock';

const wsState = {
  isConnected: false,
  lastMessage: null as any,
  streamingContent: new Map<string, string>(),
  subscribe: jest.fn(),
  unsubscribe: jest.fn(),
  disconnect: jest.fn(),
  sendMessage: jest.fn(),
  reconnectAttempts: 0,
};

// The floating launcher and the send button are icon-only buttons without an
// accessible label; open them via CSS selectors and drive sends with Enter.
const openChat = () => {
  fireEvent.click(document.querySelector('button.rounded-full') as HTMLElement);
};

describe('GlobalChatWidget', () => {
  let postedMessages: any[];

  beforeEach(() => {
    jest.clearAllMocks();
    mockRouterPathname = '/';
    postedMessages = [];
    wsState.isConnected = false;
    wsState.lastMessage = null;
    localStorage.clear();

    server.resetHandlers();
    server.use(
      rest.post('/api/chat/message', async (req, res, ctx) => {
        postedMessages.push(req.body);
        return res(
          ctx.status(200),
          ctx.json({
            success: true,
            message: 'I created the task for you.',
            model: 'deepseek-v4',
            provider: 'opencode-go',
            suggested_actions: ['View Template'],
          })
        );
      }),
      rest.get('/api/chat/history/:sid', (req, res, ctx) => {
        return res(
          ctx.status(200),
          ctx.json({
            messages: [
              { id: 'h1', role: 'user', content: 'Old question', timestamp: '2026-08-01T00:00:00.000Z' },
              { id: 'h2', role: 'assistant', content: 'Old answer', timestamp: '2026-08-01T00:00:00.000Z' },
            ],
          })
        );
      }),
       rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
         return res(ctx.status(200), ctx.json([]));
       }),
       rest.get('*/api/maturity/proposals', (req, res, ctx) => {
         return res(ctx.status(200), ctx.json({ proposals: [] }));
       })
    );

    mockApiPost.mockResolvedValue({ data: { success: true } });
  });

  it('opens the chat on button click and shows the welcome message', async () => {
    render(<GlobalChatWidget />);

    openChat();

    expect(await screen.findByText('ATOM Assistant')).toBeInTheDocument();
    expect(screen.getByText(/Hi! I am your Universal ATOM Assistant/)).toBeInTheDocument();
    expect(screen.getByText(/What would you like to do/)).toBeInTheDocument();
    expect(localStorage.getItem('atom_chat_session_id')).toMatch(/^session_/);
  });

  it('omits the floating launcher on a Canvas detail page', () => {
    mockRouterPathname = '/canvas/[id]';
    render(<GlobalChatWidget />);

    expect(screen.queryByRole('button', { name: /open atom assistant/i })).not.toBeInTheDocument();
    expect(document.querySelector('button.rounded-full')).not.toBeInTheDocument();
  });

  it('keeps the floating launcher on the canvas gallery page', () => {
    mockRouterPathname = '/canvas';
    render(<GlobalChatWidget />);

    expect(screen.getByRole('button', { name: 'Open ATOM Assistant' })).toBeInTheDocument();
    expect(document.querySelector('button.rounded-full')).toBeInTheDocument();
  });

  it('sends a message and renders the assistant reply', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Create a task' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    expect(await screen.findByText('I created the task for you.')).toBeInTheDocument();
    expect(screen.getByText('Create a task')).toBeInTheDocument();

    await waitFor(() => {
      expect(postedMessages).toHaveLength(1);
    });
    const body = postedMessages[0] as any;
    expect(body.message).toBe('Create a task');
    expect(body.user_id).toBe('anonymous');
    expect(body.session_id).toMatch(/^session_/);
    expect(body.context.current_page).toBe('/dashboard');
    expect(Array.isArray(body.context.conversation_history)).toBe(true);

    expect(screen.getByText('via opencode-go/deepseek-v4')).toBeInTheDocument();
    expect(screen.getByText('View Template')).toBeInTheDocument();
  });

  it('marks live partial responses without carrying the marker to later completed replies', async () => {
    server.use(
      rest.post('/api/chat/message', (req, res, ctx) => {
        const partial = (req.body as any).message === 'Partial live';
        return res(
          ctx.status(200),
          ctx.json({
            success: true,
            message: partial ? 'Partial live answer' : 'Completed live answer',
            outcome: partial ? 'partial' : 'completed',
          })
        );
      })
    );

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    const send = async (text: string, answer: string) => {
      fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
        target: { value: text },
      });
      fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
        key: 'Enter',
      });
      await screen.findByText(answer);
    };

    await send('Partial live', 'Partial live answer');
    expect(screen.getAllByRole('status', { name: /Partially complete/i })).toHaveLength(1);

    await send('Completed live', 'Completed live answer');
    expect(screen.getAllByRole('status', { name: /Partially complete/i })).toHaveLength(1);
  });

  it('shows the error toast and a sorry bubble when the message POST fails', async () => {
    server.use(
      rest.post('/api/chat/message', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Doomed message' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to process message. Please try again.',
        })
      );
    });
    expect(await screen.findByText('Sorry, I encountered an error. Please try again.')).toBeInTheDocument();
  });

  it('subscribes to the workspace channel when the WebSocket connects', async () => {
    wsState.isConnected = true;
    render(<GlobalChatWidget />);

    await waitFor(() => {
      expect(wsState.subscribe).toHaveBeenCalledWith('workspace:default');
    });
  });

  it('appends a reasoning step to the last assistant message on agent_step_update', async () => {
    const { rerender } = render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    wsMock().emit({
      type: 'agent_step_update',
      data: {
        step: { step: 1, thought: 'Searching memory for context', action: 'memory_query' },
        execution_id: 'exec-1',
      },
    });

    const toggle = await screen.findByRole('button', { name: /reasoning process \(1 steps\)/i });
    fireEvent.click(toggle);
    expect(await screen.findByText('Searching memory for context')).toBeInTheDocument();
  });

  it('shows the HITL approval banner on hitl_paused and clears it on hitl_decision', async () => {
    const { rerender } = render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    wsMock().emit({ type: 'hitl_paused', action_id: 'a-1', tool: 'send_email', reason: 'Email needs approval' });

    expect(await screen.findByText('Approval Required')).toBeInTheDocument();
    expect(screen.getByText(/send_email/)).toBeInTheDocument();
    expect(screen.getByText(/Email needs approval/)).toBeInTheDocument();
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Approval Required' })
    );

    wsMock().emit({ type: 'hitl_decision', action_id: 'a-1' });
    await waitFor(() => {
      expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
    });
  });

  it('shows the pending approval banner from the API and approves it', async () => {
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
        return res(
          ctx.status(200),
          ctx.json([{ id: 'p-1', action_type: 'send_email', reason: 'Customer email' }])
        );
      })
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Approval Required')).toBeInTheDocument();
    expect(screen.getByText(/send_email/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /approve/i }));

    await waitFor(() => {
      expect(mockApiPost).toHaveBeenCalledWith('/api/agents/approvals/p-1', {
        decision: 'approved',
      }, { retry: false });
    });
    await waitFor(() => {
      expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
    });
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Action approved' }));
  });

  it('surfaces the typed action-proposal count', async () => {
    server.use(
      rest.get('*/api/maturity/proposals', (req, res, ctx) =>
        res(ctx.status(200), ctx.json({
          proposals: [{
            id: 'ap-1',
            title: 'Review the lead',
            status: 'pending_approval',
          }],
        }))
      )
    );

    render(<GlobalChatWidget />);
    expect(await screen.findByTestId('approval-indicator')).toBeInTheDocument();
    openChat();
    expect(await screen.findByText(/1 data-trigger proposal is held/)).toBeInTheDocument();
    expect(screen.getByText(/Review the lead/)).toBeInTheDocument();
  });

  it('rejects the pending approval via the API', async () => {
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
        return res(
          ctx.status(200),
          ctx.json([{ id: 'p-2', action_type: 'send_email', reason: 'Spam' }])
        );
      })
    );

    render(<GlobalChatWidget />);
    openChat();

    await screen.findByText('Approval Required');
    fireEvent.click(screen.getByRole('button', { name: /reject/i }));

    await waitFor(() => {
      expect(mockApiPost).toHaveBeenCalledWith('/api/agents/approvals/p-2', {
        decision: 'rejected',
      }, { retry: false });
    });
  });

  it('loads session history for an existing session id', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-123');

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Old question')).toBeInTheDocument();
    expect(screen.getByText('Old answer')).toBeInTheDocument();
  });

  it('loads canonical signed history rows with nested response metadata', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-signed');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) =>
        res(
          ctx.status(200),
          ctx.json({
            messages: [
              {
                id: 'turn-1',
                role: 'user',
                timestamp: '2026-09-01T00:00:00.000Z',
                message: 'Signed question',
                execution_id: 'exec-signed-1',
                reasoning: 'Checked the calendar before answering',
                response: {
                  message: 'Signed answer',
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
          })
        )
      )
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Signed question')).toBeInTheDocument();
    expect(screen.getByText('Signed answer')).toBeInTheDocument();
    expect(screen.getByTitle('Actual answering provider/model')).toHaveTextContent(
      'via opencode-go/deepseek-v4'
    );
    expect(screen.getByRole('button', { name: /view template/i })).toBeInTheDocument();
    expect(within(screen.getByTestId('sources-supplied')).getByText('notes.md')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /reasoning process \(1 steps\)/i }));
    expect(await screen.findByText('Checked the calendar before answering')).toBeInTheDocument();
  });

  it('marks nonfailed canonical history responses with an explicit partial outcome only', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-partial-history');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) =>
        res(
          ctx.status(200),
          ctx.json({
            messages: [
              {
                id: 'turn-partial',
                role: 'user',
                timestamp: '2026-09-01T00:00:00.000Z',
                message: 'Partial question',
                response: {
                  message: 'Partial history answer',
                  success: true,
                  outcome: 'partial',
                },
              },
              {
                id: 'turn-failed-partial',
                role: 'user',
                timestamp: '2026-09-01T00:00:00.000Z',
                message: 'Failed question',
                response: {
                  message: 'Failed despite partial marker',
                  success: false,
                  outcome: 'partial',
                  failure_reason: 'turn_budget_exceeded',
                },
              },
              {
                id: 'turn-completed',
                role: 'user',
                timestamp: '2026-09-01T00:00:00.000Z',
                message: 'Completed question',
                response: {
                  message: 'Completed history answer',
                  success: true,
                  outcome: 'completed',
                },
              },
            ],
          })
        )
      )
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Partial history answer')).toBeInTheDocument();
    expect(await screen.findByText('Completed history answer')).toBeInTheDocument();
    expect(screen.getAllByRole('status', { name: /Partially complete/i })).toHaveLength(1);
    const errorBubble = await screen.findByTestId('chat-error-message');
    expect(within(errorBubble).getByText('Failed despite partial marker')).toBeInTheDocument();
    expect(within(errorBubble).queryByRole('status', { name: /Partially complete/i })).not.toBeInTheDocument();
  });

  it('marks flattened assistant history rows only when their explicit outcome is partial', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-flat-partial-history');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) =>
        res(
          ctx.status(200),
          ctx.json({
            messages: [
              {
                id: 'flat-partial',
                role: 'assistant',
                content: 'Flattened partial answer',
                outcome: 'partial',
                timestamp: '2026-09-01T00:00:00.000Z',
              },
              {
                id: 'flat-user-partial',
                role: 'user',
                content: 'Flattened user question',
                outcome: 'partial',
                timestamp: '2026-09-01T00:00:00.000Z',
              },
              {
                id: 'flat-pending',
                role: 'assistant',
                content: 'Flattened pending answer',
                outcome: 'pending',
                timestamp: '2026-09-01T00:00:00.000Z',
              },
              {
                id: 'flat-completed',
                role: 'assistant',
                content: 'Flattened completed answer',
                outcome: 'completed',
                timestamp: '2026-09-01T00:00:00.000Z',
              },
            ],
          })
        )
      )
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Flattened partial answer')).toBeInTheDocument();
    expect(screen.getByText('Flattened user question')).toBeInTheDocument();
    expect(screen.getByText('Flattened pending answer')).toBeInTheDocument();
    expect(screen.getByText('Flattened completed answer')).toBeInTheDocument();
    expect(screen.getAllByRole('status', { name: /Partially complete/i })).toHaveLength(1);
  });

  it('renders a failed canonical history response as the existing error message', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-signed-failure');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) =>
        res(
          ctx.status(200),
          ctx.json({
            messages: [
              {
                id: 'turn-failed',
                role: 'user',
                timestamp: '2026-09-01T00:00:00.000Z',
                message: 'Why did it stop?',
                response: {
                  message: 'This turn ran past its time budget.',
                  success: false,
                  outcome: 'failed',
                  failure_reason: 'turn_budget_exceeded',
                },
              },
            ],
          })
        )
      )
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(await screen.findByText('Why did it stop?')).toBeInTheDocument();
    const errorBubble = await screen.findByTestId('chat-error-message');
    expect(within(errorBubble).getByText('Error')).toBeInTheDocument();
    expect(within(errorBubble).getByText('This turn ran past its time budget.')).toBeInTheDocument();
  });

  it('drops a 403 stale session id and switches to a fresh session', async () => {
    // History for the persisted id is rejected (owned by another account).
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) =>
        res(ctx.status(403), ctx.json({ detail: 'Access denied' }))
      )
    );
    localStorage.setItem('atom_chat_session_id', 'stale-sess-403');

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText(/Hi! I am your Universal ATOM Assistant/);

    // The stale id must be gone from storage AND from component state: the
    // next send must carry a fresh session id, not the rejected one.
    await waitFor(() => {
      const stored = localStorage.getItem('atom_chat_session_id');
      expect(stored).toBeTruthy();
      expect(stored).toMatch(/^session_/);
      expect(stored).not.toBe('stale-sess-403');
    });

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Hi again' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    await waitFor(() => {
      expect(postedMessages).toHaveLength(1);
    });
    const body = postedMessages[0] as any;
    expect(body.session_id).toMatch(/^session_/);
    expect(body.session_id).not.toBe('stale-sess-403');
    expect(body.session_id).toBe(localStorage.getItem('atom_chat_session_id'));
  });

  it('starts a new chat session on the New Chat button', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.click(screen.getByTitle('New Chat'));

    expect(await screen.findByText(/New session started/)).toBeInTheDocument();
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'New Chat' }));
  });

  it('triggers a generic action toast when a suggested action is clicked', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Show me a template' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    // Suggested actions from /api/chat/message carry only a label (no
    // templateId/workflowId), so the widget falls through to the generic
    // action toast rather than navigating.
    const actionBtn = await screen.findByRole('button', { name: /view template/i });
    fireEvent.click(actionBtn);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Action Triggered',
          description: 'Processing action: View Template',
        })
      );
    });
    expect(mockPush).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Extended coverage: feedback, regenerate, close, network failures
// ---------------------------------------------------------------------------
describe('GlobalChatWidget (extended coverage)', () => {
  let errorSpy: jest.SpyInstance;
  let warnSpy: jest.SpyInstance;
  let postedMessages: any[];

  const sendChatMessage = async (text: string) => {
    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: text },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });
    await screen.findByText('I created the task for you.');
  };

  beforeEach(() => {
    errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    warnSpy = jest.spyOn(console, 'warn').mockImplementation(() => {});
    mockRouterPathname = '/';
    postedMessages = [];
    wsState.isConnected = false;
    wsState.lastMessage = null;
    localStorage.clear();

    server.resetHandlers();
    server.use(
      rest.post('/api/chat/message', async (req, res, ctx) => {
        postedMessages.push(req.body);
        return res(
          ctx.status(200),
          ctx.json({
            success: true,
            message: 'I created the task for you.',
            model: 'deepseek-v4',
            provider: 'opencode-go',
            suggested_actions: [],
          })
        );
      }
      ),
      rest.get('/api/chat/history/:sid', (req, res, ctx) => {
        return res(ctx.status(200), ctx.json({ messages: [] }));
      }),
       rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
         return res(ctx.status(200), ctx.json([]));
       }),
       rest.get('*/api/maturity/proposals', (req, res, ctx) => {
         return res(ctx.status(200), ctx.json({ proposals: [] }));
       })
    );

    mockApiPost.mockResolvedValue({ data: { success: true } });
  });

  afterEach(() => {
    errorSpy.mockRestore();
    warnSpy.mockRestore();
  });

  it('submits thumbs up feedback with model identity', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    await sendChatMessage('Rate this');

    // The welcome message also renders feedback controls; target the reply (last).
    fireEvent.click(screen.getAllByRole('button', { name: 'Thumbs up' }).pop()!);

    await waitFor(() => {
      expect(mockApiPost).toHaveBeenCalledWith(
        '/api/chat/feedback',
        expect.objectContaining({
          feedback: 'thumbs_up',
          model: 'deepseek-v4',
          provider: 'opencode-go',
        })
      );
    });
    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Helpful' })
      );
    });
  });

  it('submits thumbs down feedback and a correction comment', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    await sendChatMessage('Rate badly');

    fireEvent.click(screen.getAllByRole('button', { name: 'Thumbs down' }).pop()!);
    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Flagged' })
      );
    });

    // open the comment box and submit a correction
    fireEvent.click(screen.getAllByRole('button', { name: 'Add comment' }).pop()!);
    const commentBox = await screen.findByPlaceholderText(
      /What was wrong or how can I improve/i
    );
    fireEvent.change(commentBox, { target: { value: 'Wrong answer' } });
    fireEvent.click(screen.getByRole('button', { name: /submit/i }));

    await waitFor(() => {
      expect(mockApiPost).toHaveBeenCalledWith(
        '/api/chat/feedback',
        expect.objectContaining({ feedback: 'thumbs_down', comment: 'Wrong answer' })
      );
    });
    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Correction Received' })
      );
    });
  });

  it('logs feedback failures without a toast', async () => {
    mockApiPost.mockRejectedValueOnce(new Error('feedback down'));

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');
    await sendChatMessage('Feedback will fail');

    fireEvent.click(screen.getAllByRole('button', { name: 'Thumbs up' }).pop()!);

    await waitFor(() => {
      expect(errorSpy).toHaveBeenCalledWith('Feedback failed', expect.anything());
    });
    expect(
      mockToast.mock.calls.some((c: any[]) => c[0]?.title === 'Helpful')
    ).toBe(false);
  });

  it('regenerates the previous exchange and records a negative signal', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    await sendChatMessage('Regenerate me');

    fireEvent.click(
      screen.getAllByRole('button', { name: 'Regenerate response' }).pop()!
    );

    await waitFor(() => {
      expect(mockApiPost).toHaveBeenCalledWith(
        '/api/chat/feedback',
        expect.objectContaining({ feedback: 'thumbs_down', comment: 'regenerated' })
      );
    });
    // the original prompt is re-sent
    await waitFor(() => {
      expect(postedMessages.length).toBe(2);
    });
    expect((postedMessages[1] as any).message).toBe('Regenerate me');
  });

  it('closes the popover via the header X button', async () => {
    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    const closeButton = document
      .querySelector('.lucide-x')
      ?.closest('button') as HTMLElement;
    fireEvent.click(closeButton);

    await waitFor(() => {
      expect(screen.queryByText('ATOM Assistant')).not.toBeInTheDocument();
    });
  });

  it('shows an error toast when the approval decision API fails', async () => {
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
        return res(
          ctx.status(200),
          ctx.json([{ id: 'p-9', action_type: 'delete_file', reason: 'Dangerous' }])
        );
      })
    );
    mockApiPost.mockResolvedValue({ data: { success: false, error: 'nope' } });

    render(<GlobalChatWidget />);
    openChat();

    fireEvent.click(await screen.findByRole('button', { name: /approve/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Decision confirmation unavailable', description: 'Refresh approvals and inspect the original task before trying again.' })
      );
    });
  });

  it('shows an error toast when the approval decision POST rejects', async () => {
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
        return res(
          ctx.status(200),
          ctx.json([{ id: 'p-8', action_type: 'delete_file', reason: 'Dangerous' }])
        );
      })
    );
    mockApiPost.mockRejectedValue(new Error('network down'));

    render(<GlobalChatWidget />);
    openChat();

    fireEvent.click(await screen.findByRole('button', { name: /reject/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Decision confirmation unavailable', description: 'Refresh approvals and inspect the original task before trying again.' })
      );
    });
  });

  it('logs a warning — never console.error — when the approvals fetch fails', async () => {
    // A background poll must never surface a runtime error (the Next dev
    // overlay shows console.error from components), but total silence makes
    // "approvals were never shown" undebuggable. The fetch settling is
    // observed deterministically via its diagnostic warning.
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res) => res.networkError('approvals down'))
    );

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    await waitFor(() => {
      expect(warnSpy).toHaveBeenCalledWith(
        '[ChatWidget] Pending approvals unreachable:',
        expect.anything()
      );
    });
    expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
    expect(errorSpy).not.toHaveBeenCalledWith(
      'Failed to fetch pending approvals:',
      expect.anything()
    );
  });

  it('distinguishes an expired token (401) from an empty queue in diagnostics', async () => {
    // An auth failure means UNKNOWN approvals, not "no approvals" — it gets
    // its own logged state even though the banner stays hidden.
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) =>
        res(ctx.status(401), ctx.json({ detail: 'Unauthorized' }))
      )
    );

    render(<GlobalChatWidget />);

    await waitFor(() => {
      expect(warnSpy).toHaveBeenCalledWith(
        expect.stringContaining('[ChatWidget] Pending approvals unauthorized (HTTP 401)')
      );
    });
    expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
  });

  it('surfaces pending approvals proactively on mount via the collapsed-widget badge', async () => {
    // Governance-first: an agent blocked mid-run waiting on approval is
    // visible without the user opening chat. The original cross-origin bug
    // was the transport, not the timing — the same-origin proxy keeps the
    // mount fetch cheap.
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) =>
        res(
          ctx.status(200),
          ctx.json([{ id: 'p-7', action_type: 'send_email', reason: 'Needs approval' }])
        )
      )
    );

    render(<GlobalChatWidget />);
    // Widget is still collapsed here.
    expect(await screen.findByTestId('approval-indicator')).toBeInTheDocument();

    openChat();
    expect(await screen.findByText('Approval Required')).toBeInTheDocument();
    expect(screen.queryByTestId('approval-indicator')).not.toBeInTheDocument();
  });

  it('treats a failed message POST as an error bubble', async () => {
    server.use(
      rest.post('/api/chat/message', (req, res) => res.networkError('boom'))
    );

    render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Will fail' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    expect(
      await screen.findByText('Sorry, I encountered an error. Please try again.')
    ).toBeInTheDocument();
  });

  it('falls back to the welcome message WITH a visible retry affordance when history fetch fails at the network level', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-netfail');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res) => res.networkError('boom'))
    );

    render(<GlobalChatWidget />);
    openChat();

    // fetchWithRetry re-attempts network failures (3 attempts, ~1.5s of
    // backoff) before giving up — the welcome message lands after the
    // retry window, not on the first failure.
    expect(
      await screen.findByText(/Hi! I am your Universal ATOM Assistant/, {}, { timeout: 5000 })
    ).toBeInTheDocument();
    // 2026-09-10: a backend restart used to leave the widget on a
    // welcome-only transcript that read as a wiped account. The failure
    // must now be visible with a retry affordance.
    expect(await screen.findByText(/Couldn't load chat history/)).toBeInTheDocument();
  });

  it('re-pulls history when the websocket reconnects after a backend restart', async () => {
    localStorage.setItem('atom_chat_session_id', 'sess-reconnect');
    let historyGets = 0;
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) => {
        historyGets += 1;
        return res(
          ctx.status(200),
          ctx.json({
            messages: [
              { role: 'user', content: 'hello from history', timestamp: new Date().toISOString() },
            ],
          })
        );
      })
    );

    const { rerender } = render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('hello from history');
    expect(historyGets).toBe(1); // mount hydration only

    // Initial socket connect — must NOT trigger a second pull.
    wsState.isConnected = true;
    rerender(<GlobalChatWidget />);
    await waitFor(() => expect(historyGets).toBe(1));

    // Backend restart: socket drops, then auto-reconnects.
    wsState.isConnected = false;
    rerender(<GlobalChatWidget />);
    wsState.isConnected = true;
    rerender(<GlobalChatWidget />);

    // The reconnect transition is the restart signal → history re-pulled.
    await waitFor(() => expect(historyGets).toBe(2));
    expect(await screen.findByText('hello from history')).toBeInTheDocument();
  });

  it('surfaces the retry affordance when the backend answers 503 for every attempt', async () => {
    // 2026-09-10 follow-up: a restart behind a proxy answers 502/503/504
    // instead of dropping the connection, so `fetchWithRetry` RETURNS a
    // Response rather than throwing. Treating only `res === null` as failure
    // rendered the welcome-only transcript with no error and no retry — the
    // exact symptom this fix exists to remove.
    localStorage.setItem('atom_chat_session_id', 'sess-503');
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) => res(ctx.status(503)))
    );

    render(<GlobalChatWidget />);
    openChat();

    expect(
      await screen.findByText(/Hi! I am your Universal ATOM Assistant/, {}, { timeout: 5000 })
    ).toBeInTheDocument();
    expect(await screen.findByText(/Couldn't load chat history/)).toBeInTheDocument();
  });

  it('queues the reconnect re-pull when it lands while the initial load is still in flight', async () => {
    // The restart can land mid-hydration. Bailing out of the reconnect
    // effect on `isLoading` dropped the reload on the floor, leaving the
    // stale/failed transcript in place until a manual page reload.
    localStorage.setItem('atom_chat_session_id', 'sess-slow');
    // Socket is already up at mount, so the FIRST observed value is the
    // mount connect (skipped) and the drop/reconnect below is a clean
    // single transition.
    wsState.isConnected = true;
    let historyGets = 0;
    server.use(
      rest.get('/api/chat/history/:sid', (req, res, ctx) => {
        historyGets += 1;
        return res(
          ctx.delay(300),
          ctx.status(200),
          ctx.json({
            messages: [
              { role: 'user', content: 'slow history', timestamp: new Date().toISOString() },
            ],
          })
        );
      })
    );

    const { rerender } = render(<GlobalChatWidget />);
    openChat();
    // Dispatched, and (thanks to ctx.delay) still in flight.
    await waitFor(() => expect(historyGets).toBe(1));

    // Backend restart while that fetch is running.
    wsState.isConnected = false;
    rerender(<GlobalChatWidget />);
    wsState.isConnected = true;
    rerender(<GlobalChatWidget />);

    // The reconnect must not be dropped — it queues exactly one follow-up.
    await waitFor(() => expect(historyGets).toBe(2), { timeout: 4000 });
    expect(await screen.findByText('slow history')).toBeInTheDocument();
  });

  /**
   * REWRITTEN. This test used to assert that a step arriving while a user
   * message is last leaves the transcript completely unchanged — i.e. the step
   * is buffered and never shown. That was the misattribution bug: the old rule
   * was "append to the last message if it is an assistant", and the only way
   * to avoid filing a new turn's step under the previous turn's answer was to
   * drop the step on the floor until the POST resolved — which, for a hanging
   * POST, is never.
   *
   * It now asserts what the fix guarantees: the step is NOT attached to the
   * user's message or to any earlier answer. It opens its OWN turn, attributed
   * to the execution the frame names.
   */
  it('attributes an agent step to its own turn, not to the trailing user message', async () => {
    // Make the chat POST hang so the last message stays the user's message.
    let resolvePost: () => void = () => {};
    server.use(
      rest.post('/api/chat/message', (req, res, ctx) => {
        return res(ctx.delay(5000), ctx.json({ success: true, message: 'late' }));
      })
    );

    const { rerender } = render(<GlobalChatWidget />);
    openChat();
    await screen.findByText('ATOM Assistant');

    fireEvent.change(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      target: { value: 'Pending message' },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/Ask ATOM to schedule meetings/), {
      key: 'Enter',
    });

    expect(await screen.findByText('Pending message')).toBeInTheDocument();

    wsMock().emit({
      type: 'agent_step_update',
      data: { step: { step: 1, thought: 'Ignored thought' }, execution_id: 'exec-x' },
    });

    // The user's message is untouched and no earlier answer absorbed the step.
    expect(screen.getByText('Pending message')).toBeInTheDocument();

    // The step is visible, on its own turn, attributed to the execution the
    // frame named — rather than dropped or spliced into a neighbouring bubble.
    const toggle = await screen.findByRole('button', { name: /reasoning process \(1 steps\)/i });
    fireEvent.click(toggle);
    expect(await screen.findByText('Ignored thought')).toBeInTheDocument();

    resolvePost();
  });

  it('clears a pending approval when the API reports an empty queue', async () => {
    // First load shows a pending approval, then re-opening clears it.
    // (The fetch fires when the popover opens, not on mount.)
    let approvals: any[] = [{ id: 'p-5', action_type: 'send_email', reason: 'Needs approval' }];
    server.use(
      rest.get('/api/agents/approvals/pending', (req, res, ctx) => {
        return res(ctx.status(200), ctx.json(approvals));
      })
    );

    render(<GlobalChatWidget />);
    openChat();
    expect(await screen.findByText('Approval Required')).toBeInTheDocument();

    approvals = [];

    const closeButton = document
      .querySelector('.lucide-x')
      ?.closest('button') as HTMLElement;
    fireEvent.click(closeButton);
    openChat();

    await waitFor(() => {
      expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
    });
  });
});
