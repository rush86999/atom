/**
 * ChatHistorySidebar Component Tests
 *
 * Tests verify ChatHistorySidebar renders session list, handles empty
 * states, and shows loading state.
 *
 * Source: components/chat/ChatHistorySidebar.tsx
 *
 * Real behavior (verified against source):
 * - Fetches `/api/chat/sessions?user_id=default_user` on mount via
 *   apiClient (axios), NOT raw fetch — so the old `global.fetch = jest.fn()`
 *   mock never reached the component.
 * - Expects the endpoint to return `{ sessions: [...] }`.
 * - UI: "New Chat" button, "Search chats..." input, "Loading history...",
 *   "No chat history." empty state.
 *
 * The request must be stubbed via MSW so axios/XHR is intercepted. Setting
 * `global.fetch = jest.fn()` here breaks MSW interception.
 */

import React from 'react';
import { renderWithProviders, screen, fireEvent, waitFor } from '../../../tests/test-utils';
import ChatHistorySidebar from '../ChatHistorySidebar';
import { server } from '@/tests/mocks/server';
import { rest } from 'msw';

const dateStr = '2026-08-01T10:00:00.000Z';

// axios requests go to the backend baseURL (http://127.0.0.1:8000), so match
// the path against any origin rather than the relative localhost URL.
const mockSessions = (sessions: unknown[]) => {
  server.use(
    rest.get('*/api/chat/sessions', (req, res, ctx) => res(ctx.json({ sessions })))
  );
};

describe('ChatHistorySidebar', () => {
  const mockOnSelectSession = jest.fn();

  // Test 1: renders sidebar with new chat button
  test('renders sidebar with new chat button', () => {
    mockSessions([]);

    const { container } = renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(container.textContent).toContain('New Chat');
  });

  // Test 2: shows search input
  test('shows search input', () => {
    mockSessions([]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(screen.getByPlaceholderText('Search chats...')).toBeInTheDocument();
  });

  // Test 3: empty state shows placeholder
  test('empty state shows placeholder', async () => {
    mockSessions([]);

    const { container } = renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    await waitFor(() => {
      expect(container.textContent).toContain('No chat history.');
    });
  });

  // Test 4: loading state shows loading indicator
  test('loading state shows loading indicator', () => {
    // Delay the response so loading remains visible at assertion time.
    server.use(
      rest.get('*/api/chat/sessions', (req, res, ctx) =>
        res(ctx.delay(5000), ctx.json({ sessions: [] }))
      )
    );

    const { container } = renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(container.textContent).toContain('Loading history...');
  });

  // Test 5: renders without errors
  test('renders without errors', () => {
    mockSessions([]);

    expect(() =>
      renderWithProviders(
        <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
      )
    ).not.toThrow();
  });

  // Test 6: renders sessions from an array response with title/preview/date
  test('renders sessions with title, preview and date', async () => {
    mockSessions([
      {
        session_id: 's-1',
        title: 'Launch planning',
        history: [{ message: 'We ship the announcement on Monday morning.' }],
        last_updated: dateStr,
      },
      {
        session_id: 's-2',
        title: 'Bug triage',
        history: [{ message: 'Fixed the login flow' }],
        created_at: '2026-07-20T10:00:00.000Z',
      },
      { session_id: 's-3', message_count: 12 },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(await screen.findByText('Launch planning')).toBeInTheDocument();
    expect(screen.getByText('Bug triage')).toBeInTheDocument();
    expect(screen.getByText(new Date(dateStr).toLocaleDateString())).toBeInTheDocument();
    expect(screen.getByText('We ship the announcement on Monday morning.')).toBeInTheDocument();
    // No title/history/date → fallbacks: Untitled Chat, "N messages", Unknown
    expect(screen.getByText('Untitled Chat')).toBeInTheDocument();
    expect(screen.getByText('12 messages')).toBeInTheDocument();
    expect(screen.getByText('Unknown')).toBeInTheDocument();
  });

  // Test 7: supports dict-shaped sessions {session_id: {...}}
  test('renders sessions returned as a dict keyed by session id', async () => {
    mockSessions({
      's-1': { title: 'Dict session', history: [{ message: 'hello' }], last_active: dateStr },
      's-2': { title: 'Another one', history: [{ message: 'world' }], last_updated: dateStr },
    } as any);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(await screen.findByText('Dict session')).toBeInTheDocument();
    expect(screen.getByText('Another one')).toBeInTheDocument();
  });

  // Test 8: filters out sessions with id "new" (reserved sentinel)
  test('filters out the "new" sentinel session', async () => {
    mockSessions([
      { session_id: 'new', title: 'Fake new chat' },
      { session_id: 'real-1', title: 'Real session', history: [{ message: 'hi' }], last_updated: dateStr },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    await screen.findByText('Real session');
    expect(screen.queryByText('Fake new chat')).not.toBeInTheDocument();
  });

  // Test 9: derives title and preview from the last history message
  test('derives title and preview from the last history message', async () => {
    mockSessions([
      {
        session_id: 's-1',
        history: [{ message: 'Let me check the numbers and get back to you' }],
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(await screen.findByText('Let me check the numbers and get back to...')).toBeInTheDocument();
    expect(screen.getByText('Let me check the numbers and get back to you')).toBeInTheDocument();
  });

  // Test 10: clicking a session selects it
  test('selects a session on click', async () => {
    mockSessions([
      { session_id: 's-1', title: 'Click me', history: [{ message: 'hi' }], last_updated: dateStr },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    fireEvent.click(await screen.findByText('Click me'));
    expect(mockOnSelectSession).toHaveBeenCalledWith('s-1');
  });

  // Test 11: highlights the selected session
  test('highlights the selected session', async () => {
    mockSessions([
      { session_id: 's-1', title: 'Selected one', history: [{ message: 'hi' }], last_updated: dateStr },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId="s-1" onSelectSession={mockOnSelectSession} />
    );

    const row = (await screen.findByText('Selected one')).closest('.cursor-pointer') as HTMLElement;
    expect(row).toHaveClass('border-indigo-500/30');
    expect(row).toHaveClass('bg-slate-800');
  });

  // Test 12: search filters by title
  test('filters sessions by search query', async () => {
    mockSessions([
      { session_id: 's-1', title: 'Launch planning', history: [{ message: 'a' }], last_updated: dateStr },
      { session_id: 's-2', title: 'Bug triage', history: [{ message: 'b' }], last_updated: dateStr },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );
    await screen.findByText('Launch planning');

    fireEvent.change(screen.getByPlaceholderText('Search chats...'), {
      target: { value: 'launch' },
    });
    expect(screen.getByText('Launch planning')).toBeInTheDocument();
    expect(screen.queryByText('Bug triage')).not.toBeInTheDocument();
  });

  // Test 13: search matches previews and shows "No matches found." otherwise
  test('matches preview text and shows the no-matches empty state', async () => {
    mockSessions([
      { session_id: 's-1', title: 'Unrelated', history: [{ message: 'remember to review the Q3 numbers' }], last_updated: dateStr },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );
    await screen.findByText('Unrelated');

    fireEvent.change(screen.getByPlaceholderText('Search chats...'), {
      target: { value: 'Q3 numbers' },
    });
    expect(screen.getByText('Unrelated')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('Search chats...'), {
      target: { value: 'zzz-no-match' },
    });
    expect(screen.getByText('No matches found.')).toBeInTheDocument();
  });

  // Test 14: empty history array renders the empty state
  test('shows "No chat history." for an empty sessions array', async () => {
    mockSessions([]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    await waitFor(() => {
      expect(screen.getByText('No chat history.')).toBeInTheDocument();
    });
  });

  // Test 15: a 2xx response with an empty session list is the normal
  // fresh-user case — it renders the empty state and must NOT log a
  // console.error (the old "Unexpected status 200" log tripped the Next.js
  // dev overlay over the whole page in dev). True HTTP failures (4xx/5xx)
  // throw in apiClient and are covered by the next test.
  test('empty session list under a 2xx status is not an error', async () => {
    server.use(
      rest.get('*/api/chat/sessions', (req, res, ctx) => res(ctx.status(201), ctx.json({ sessions: [] })))
    );
    const consoleSpy = jest.spyOn(console, 'error').mockImplementation();

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    await waitFor(() => {
      expect(screen.getByText('No chat history.')).toBeInTheDocument();
    });
    expect(consoleSpy).not.toHaveBeenCalled();

    consoleSpy.mockRestore();
  });

  // Test 16: request failure (5xx) falls back to the empty state
  // NOTE: 5xx errors pass through the apiClient retry interceptor (1s/2s
  // exponential backoff), so the empty state takes ~3s to settle.
  test('handles request failures gracefully', async () => {
    server.use(
      rest.get('*/api/chat/sessions', (req, res, ctx) => res(ctx.status(500)))
    );
    const consoleSpy = jest.spyOn(console, 'error').mockImplementation();

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    await waitFor(
      () => {
        expect(screen.getByText('No chat history.')).toBeInTheDocument();
      },
      { timeout: 10000 }
    );
    expect(consoleSpy).toHaveBeenCalledWith('Error fetching chat history:', expect.anything());

    consoleSpy.mockRestore();
  });

  // Test 17: "New Chat" button selects the new-chat sentinel
  test('new chat button selects the "new" sentinel', async () => {
    mockSessions([]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    fireEvent.click(screen.getByRole('button', { name: /new chat/i }));
    expect(mockOnSelectSession).toHaveBeenCalledWith('new');
  });

  // Test 18: explicit title wins over display_title; display_title is the
  // fallback when there is no custom title, even with no history rows.
  test('prefers explicit title, then display_title, and shows singular/plural message_count', async () => {
    mockSessions([
      {
        session_id: 's-1',
        title: 'Custom title',
        display_title: 'First user prompt',
        message_count: 2,
        last_updated: dateStr,
      },
      {
        session_id: 's-2',
        display_title: 'Only one prompt',
        message_count: 1,
        last_updated: dateStr,
      },
      {
        session_id: 's-3',
        message_count: 0,
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    expect(await screen.findByText('Custom title')).toBeInTheDocument();
    expect(screen.queryByText('First user prompt')).not.toBeInTheDocument();
    expect(screen.getByText('2 messages')).toBeInTheDocument();
    expect(screen.getByText('Only one prompt')).toBeInTheDocument();
    expect(screen.getByText('1 message')).toBeInTheDocument();
    expect(screen.getByText('Untitled Chat')).toBeInTheDocument();
    expect(screen.getByText('0 messages')).toBeInTheDocument();
  });

  // Test 19: bumping refreshKey re-fetches and updates title/count once the
  // durable reply has been persisted (empty existing session -> populated).
  test('refreshKey reloads the sidebar after a durable first reply', async () => {
    let requestCount = 0;
    server.use(
      rest.get('*/api/chat/sessions', (req, res, ctx) => {
        requestCount += 1;
        return res(ctx.json({
          sessions: requestCount === 1
            ? [{ session_id: 's-1', message_count: 0, last_updated: dateStr }]
            : [{
              session_id: 's-1',
              display_title: 'First question',
              message_count: 2,
              last_updated: dateStr,
            }],
        }));
      })
    );

    const { rerender } = renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} refreshKey={0} />
    );

    expect(await screen.findByText('Untitled Chat')).toBeInTheDocument();
    expect(screen.getByText('0 messages')).toBeInTheDocument();

    rerender(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} refreshKey={1} />
    );

    expect(await screen.findByText('First question')).toBeInTheDocument();
    expect(screen.getByText('2 messages')).toBeInTheDocument();
    expect(requestCount).toBe(2);
  });

  // Test 20: the title owns the full row width, wraps up to three lines with
  // overflow-wrap:anywhere, and date/actions live together on a separate line.
  test('gives the title full row width with a 3-line wrap and moves date/actions to a separate line', async () => {
    const longUnbrokenTitle = 'Supercalifragilisticexpialidocious'.repeat(5);
    mockSessions([
      {
        session_id: 's-1',
        title: longUnbrokenTitle,
        message_count: 3,
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    const title = await screen.findByText(longUnbrokenTitle);
    const selectButton = title.closest('button') as HTMLButtonElement;
    expect(selectButton).not.toBeNull();
    expect(selectButton).toHaveClass('w-full', 'min-w-0', 'max-w-full');

    expect(title).toHaveClass(
      'block',
      'w-full',
      'min-w-0',
      'max-w-full',
      'line-clamp-3',
      '[overflow-wrap:anywhere]'
    );
    expect(title.style.overflowWrap).toBe('anywhere');

    const row = selectButton.closest('[data-testid]') as HTMLElement;
    expect(row).toHaveClass('w-full', 'min-w-0', 'max-w-full', 'overflow-hidden');

    const date = screen.getByText(new Date(dateStr).toLocaleDateString());
    const forkButton = screen.getByRole('button', { name: /fork this chat/i });
    const deleteButton = screen.getByRole('button', { name: /delete this chat/i });

    // Date and actions are outside the selection button, sharing one line.
    expect(selectButton.contains(date)).toBe(false);
    expect(selectButton.contains(forkButton)).toBe(false);
    expect(selectButton.contains(deleteButton)).toBe(false);
    expect(date.parentElement?.parentElement).toBe(forkButton.parentElement?.parentElement);
    expect(forkButton.parentElement).toContainElement(deleteButton);

    // Native buttons are never nested (selection is the title button only).
    expect(row.querySelectorAll('button button')).toHaveLength(0);
    const rowButtons = Array.from(row.querySelectorAll('button'));
    rowButtons.forEach((button) => {
      expect(button.parentElement?.closest('button')).toBeNull();
    });
  });

  // Test 21: the message count is its own legible metadata item (not hidden
  // inside the faded preview), and screen readers get it via the select button.
  test('keeps the message count visible, legible, and described by the selection button', async () => {
    mockSessions([
      {
        session_id: 's-1',
        title: 'Counted chat',
        history: [{ message: 'Latest reply preview' }],
        message_count: 7,
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    const title = await screen.findByText('Counted chat');
    const count = screen.getByText('7 messages');
    const date = screen.getByText(new Date(dateStr).toLocaleDateString());

    expect(count).toHaveClass('text-xs', 'font-medium', 'text-slate-300', 'whitespace-nowrap');
    expect(count).not.toHaveClass('opacity-60');
    expect(count.closest('button')).toBeNull();

    const selectButton = title.closest('button') as HTMLButtonElement;
    const describedBy = selectButton.getAttribute('aria-describedby');
    expect(describedBy).toBeTruthy();
    const meta = describedBy ? document.getElementById(describedBy) : null;
    expect(meta).not.toBeNull();
    expect(meta).toContainElement(count);
    expect(meta).toContainElement(date);
    expect(selectButton).toHaveAccessibleName('Counted chat');
  });

  // Test 22: selection is a focusable native button with valid type and
  // selected-state semantics, independent from the sibling action buttons.
  test('selects sessions through a focusable native button without nested buttons', async () => {
    mockSessions([
      {
        session_id: 's-1',
        title: 'Keyboard chat',
        history: [{ message: 'hi' }],
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId="s-1" onSelectSession={mockOnSelectSession} />
    );

    const title = await screen.findByText('Keyboard chat');
    const selectButton = title.closest('button') as HTMLButtonElement;

    expect(selectButton.tagName).toBe('BUTTON');
    expect(selectButton).toHaveAttribute('type', 'button');
    expect(selectButton).toHaveAttribute('aria-current', 'true');
    expect(selectButton.tabIndex).toBe(0);

    selectButton.focus();
    expect(selectButton).toHaveFocus();
    fireEvent.click(selectButton);
    expect(mockOnSelectSession).toHaveBeenCalledWith('s-1');

    const forkButton = screen.getByRole('button', { name: /fork this chat/i });
    const deleteButton = screen.getByRole('button', { name: /delete this chat/i });
    expect(selectButton.contains(forkButton)).toBe(false);
    expect(selectButton.contains(deleteButton)).toBe(false);
  });

  // Test 23: the whole row is still clickable (metadata/preview select too).
  test('clicking the metadata line still selects the session', async () => {
    mockSessions([
      {
        session_id: 's-1',
        title: 'Row click chat',
        history: [{ message: 'hi' }],
        last_updated: dateStr,
      },
    ]);

    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={mockOnSelectSession} />
    );

    const title = await screen.findByText('Row click chat');
    const date = screen.getByText(new Date(dateStr).toLocaleDateString());
    fireEvent.click(date);
    expect(mockOnSelectSession).toHaveBeenCalledWith('s-1');

    mockOnSelectSession.mockClear();
    const row = title.closest('[data-testid]') as HTMLElement;
    fireEvent.click(row);
    expect(mockOnSelectSession).toHaveBeenCalledWith('s-1');
  });
});

describe('ChatHistorySidebar desktop collapse', () => {
  const session = {
    session_id: 's-1',
    title: 'Searchable chat',
    history: [{ message: 'hello' }],
    last_updated: dateStr,
  };

  const CollapsibleHarness = ({ initialCollapsed = false }: { initialCollapsed?: boolean }) => {
    const [collapsed, setCollapsed] = React.useState(initialCollapsed);
    return (
      <ChatHistorySidebar
        selectedSessionId={null}
        onSelectSession={jest.fn()}
        collapsed={collapsed}
        onToggleCollapsed={() => setCollapsed((value) => !value)}
      />
    );
  };

  test('uses one persistent toggle with aria state, icons, and a mounted hidden content region', async () => {
    mockSessions([session]);
    const { container } = renderWithProviders(<CollapsibleHarness />);

    await screen.findByText('Searchable chat');
    const toggle = screen.getByRole('button', { name: 'Collapse chat list' });
    expect(toggle).toHaveAttribute('type', 'button');
    expect(toggle).toHaveAttribute('title', 'Collapse chat list');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveClass('shrink-0');
    expect(container.querySelector('.lucide-panel-left-close')).not.toBeNull();
    expect(container.querySelector('.lucide-panel-left-open')).toBeNull();

    const contentId = toggle.getAttribute('aria-controls');
    expect(contentId).toBeTruthy();
    const content = document.getElementById(contentId as string) as HTMLElement;
    expect(content).not.toBeNull();
    expect(content).toBeVisible();
    expect(content).toContainElement(screen.getByPlaceholderText('Search chats...'));
    expect(content).toContainElement(screen.getByText('Searchable chat'));

    const search = screen.getByPlaceholderText('Search chats...');
    fireEvent.change(search, { target: { value: 'search' } });
    expect(search).toHaveValue('search');

    toggle.focus();
    fireEvent.click(toggle);

    // Same toggle node, relabelled, still focused.
    expect(screen.getByRole('button', { name: 'Expand chat list' })).toBe(toggle);
    expect(toggle).toHaveAttribute('aria-label', 'Expand chat list');
    expect(toggle).toHaveAttribute('title', 'Expand chat list');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAttribute('aria-controls', contentId);
    expect(toggle).toHaveFocus();
    expect(container.querySelector('.lucide-panel-left-open')).not.toBeNull();
    expect(container.querySelector('.lucide-panel-left-close')).toBeNull();

    // Content stays mounted but hidden; list search/value are retained.
    expect(document.getElementById(contentId as string)).toBe(content);
    expect(content).not.toBeVisible();
    expect(content).toHaveAttribute('hidden');
    expect(screen.queryByRole('button', { name: /new chat/i })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search chats...')).toBe(search);
    expect(search).toHaveValue('search');

    // Expanding restores the list with the same search still applied.
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-label', 'Collapse chat list');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveFocus();
    expect(content).toBeVisible();
    expect(content).not.toHaveAttribute('hidden');
    expect(screen.getByPlaceholderText('Search chats...')).toBe(search);
    expect(screen.getByPlaceholderText('Search chats...')).toHaveValue('search');
    expect(screen.getByText('Searchable chat')).toBeInTheDocument();
  });

  test('starts collapsed as a 44px rail when asked and expands via the toggle', async () => {
    mockSessions([session]);
    const onToggle = jest.fn();
    const { container } = renderWithProviders(
      <ChatHistorySidebar
        selectedSessionId={null}
        onSelectSession={jest.fn()}
        collapsed
        onToggleCollapsed={onToggle}
      />
    );

    const toggle = screen.getByRole('button', { name: 'Expand chat list' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAttribute('title', 'Expand chat list');
    expect(container.querySelector('.lucide-panel-left-open')).not.toBeNull();
    // Collapsed rail defers to the page's theme-aware surface (dark/light).
    expect(container.querySelector('.bg-transparent')).not.toBeNull();
    expect(toggle.className).toContain('dark:text-slate-300');

    const contentId = toggle.getAttribute('aria-controls') as string;
    const content = document.getElementById(contentId) as HTMLElement;
    expect(content).not.toBeVisible();
    expect(screen.getByPlaceholderText('Search chats...')).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  test('reserves header room for the toggle so New Chat fits at the 180px minimum width', () => {
    mockSessions([]);
    renderWithProviders(
      <ChatHistorySidebar
        selectedSessionId={null}
        onSelectSession={jest.fn()}
        onToggleCollapsed={jest.fn()}
      />
    );

    const newChat = screen.getByRole('button', { name: /new chat/i });
    expect(newChat).toHaveClass('min-w-0', 'w-full');
    expect(newChat.parentElement).toHaveClass('min-w-0', 'pr-12');
    const label = screen.getByText('New Chat');
    expect(label).toHaveClass('min-w-0', 'truncate');

    const toggle = screen.getByRole('button', { name: 'Collapse chat list' });
    expect(toggle).toHaveClass('absolute', 'shrink-0', 'h-10', 'w-10');
  });

  test('omits the desktop toggle when no collapse handler is provided (mobile drawer)', () => {
    mockSessions([]);
    renderWithProviders(
      <ChatHistorySidebar selectedSessionId={null} onSelectSession={jest.fn()} />
    );

    expect(screen.queryByRole('button', { name: /chat list/i })).not.toBeInTheDocument();
    const newChat = screen.getByRole('button', { name: /new chat/i });
    expect(newChat.parentElement).not.toHaveClass('pr-12');
  });
});
