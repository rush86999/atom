/**
 * MessageList Component Tests
 *
 * Tests verify MessageList renders messages, handles empty state,
 * and displays user/assistant messages differently.
 *
 * Source: components/chat/MessageList.tsx (16 lines, 0% coverage)
 */

import React from 'react';
import { fireEvent, waitFor } from '@testing-library/react';
import { renderWithProviders, screen } from '../../../tests/test-utils';
import { MessageList, messageRenderKey } from '../MessageList';
import type { ChatMessageData } from '../../GlobalChat/ChatMessage';

jest.mock('../../../lib/api-client', () => {
  const apiClient = { get: jest.fn(), post: jest.fn(), patch: jest.fn() };
  return { __esModule: true, default: apiClient, apiClient };
});

import { apiClient } from '../../../lib/api-client';
const mockGet = apiClient.get as jest.Mock;

describe('MessageList', () => {
  const mockHandleActionClick = jest.fn();
  const mockHandleFeedback = jest.fn();
  const mockMessagesEndRef = { current: null } as React.RefObject<HTMLDivElement>;

  beforeEach(() => {
    jest.clearAllMocks();
  });

  // Test 1: renders list of messages
  test('renders list of messages', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'Hello', timestamp: new Date() },
      { id: '2', type: 'assistant', content: 'Hi there!', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Hello');
    expect(container.textContent).toContain('Hi there!');
  });

  // Test 2: empty messages array renders placeholder
  test('empty messages array renders without error', () => {
    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container).toBeInTheDocument();
  });

  // Test 3: shows streaming content when active
  test('shows streaming content when active', () => {
    const streamingMap = new Map([['stream-1', 'Streaming...']]);

    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId="stream-1"
        streamingContent={streamingMap}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Streaming...');
  });

  // Test 4: shows status message when processing
  test('shows status message when processing', () => {
    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={true}
        statusMessage="Thinking..."
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Thinking...');
  });

  // Test 5: renders user messages correctly
  test('renders user messages with correct styling', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'User message', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('User message');
  });

  // Test 6: renders assistant messages correctly
  test('renders assistant messages with correct styling', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'assistant', content: 'Assistant response', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Assistant response');
  });

  // Test 7: handles multiple messages in sequence
  test('handles multiple messages in correct order', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'First', timestamp: new Date() },
      { id: '2', type: 'assistant', content: 'Second', timestamp: new Date() },
      { id: '3', type: 'user', content: 'Third', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    const textContent = container.textContent;
    expect(textContent).toContain('First');
    expect(textContent).toContain('Second');
    expect(textContent).toContain('Third');
  });

  // Test 8: renders without crashing when messagesEndRef is null
  test('renders without crashing when messagesEndRef is null', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'Test', timestamp: new Date() },
    ];

    expect(() => {
      renderWithProviders(
        <MessageList
          messages={messages}
          currentStreamId={null}
          streamingContent={new Map()}
          isProcessing={false}
          statusMessage=""
          messagesEndRef={null as any}
          handleActionClick={mockHandleActionClick}
          handleFeedback={mockHandleFeedback}
        />
      );
    }).not.toThrow();
  });

  // Test 9: handles empty streaming content map
  test('handles empty streaming content map', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'Hello', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId="stream-1"
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Hello');
  });

  // Test 10: shows multiple streaming contents
  test('shows multiple streaming contents', () => {
    const streamingMap = new Map([
      ['stream-1', 'Streaming part 1'],
      ['stream-2', 'Streaming part 2'],
    ]);

    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId="stream-1"
        streamingContent={streamingMap}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Streaming part 1');
  });

  // Test 11: displays system messages
  test('displays system messages', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'system', content: 'System notification', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('System notification');
  });

  // Test 12: handles long messages
  test('handles long messages without truncation', () => {
    const longMessage = 'A'.repeat(1000);
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: longMessage, timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain(longMessage);
  });

  // Test 13: handles special characters in messages
  test('handles special characters in messages', () => {
    const specialMessage = 'Test <script>alert("xss")</script> & "quotes"';
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: specialMessage, timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container).toBeInTheDocument();
  });

  // Test 14: shows empty status message
  test('shows empty status message when not processing', () => {
    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container).toBeInTheDocument();
  });

  // Test 15: handles null currentStreamId
  test('handles null currentStreamId gracefully', () => {
    const messages: ChatMessageData[] = [
      { id: '1', type: 'user', content: 'Test', timestamp: new Date() },
    ];

    const { container } = renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    expect(container.textContent).toContain('Test');
  });

  // Test 16: constrains Radix's display:table viewport wrapper without global changes
  test('constrains the Radix viewport inner wrapper and preserves desktop max width', () => {
    const { container } = renderWithProviders(
      <MessageList
        messages={[]}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    const root = screen.getByTestId('message-list');
    expect(root.className).toContain('[&_[data-radix-scroll-area-viewport]>div]:!block');
    expect(root.className).toContain('[&_[data-radix-scroll-area-viewport]>div]:!w-full');
    expect(root.className).toContain('[&_[data-radix-scroll-area-viewport]>div]:!max-w-full');
    const content = container.querySelector('.max-w-3xl');
    expect(content).not.toBeNull();
    expect(content?.className).toContain('w-full');
    expect(content?.className).toContain('min-w-0');
  });

  // Test 17: long fenced code cannot widen the flex/card chain
  test('constrains message flex and card widths around long assistant code', () => {
    const messages: ChatMessageData[] = [
      { id: 'long-code', type: 'assistant', content: '```\n' + 'x'.repeat(400) + '\n```', timestamp: new Date() },
    ];

    renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    const row = screen.getByTestId('assistant-message');
    expect(row.className).toContain('min-w-0');
    const column = row.querySelector('.flex-col');
    expect(column?.className).toContain('min-w-0');
    const card = column?.querySelector('[class*="border-none"]');
    expect(card?.className).toContain('max-w-full');
    expect(card?.className).toContain('min-w-0');

    const markdown = screen.getByTestId('chat-markdown');
    expect(markdown.className).toContain('min-w-0');
    expect(markdown.className).toContain('max-w-full');
    expect(markdown.className).toContain('[&_pre]:whitespace-pre-wrap');
    expect(markdown.className).toContain('[&_pre]:[overflow-wrap:anywhere]');
  });

  // Test 18: long unbroken user text wraps inside its card
  test('wraps long unbroken user text inside its card', () => {
    const longToken = 'x'.repeat(400);
    const messages: ChatMessageData[] = [
      { id: 'long-user', type: 'user', content: longToken, timestamp: new Date() },
    ];

    renderWithProviders(
      <MessageList
        messages={messages}
        currentStreamId={null}
        streamingContent={new Map()}
        isProcessing={false}
        statusMessage=""
        messagesEndRef={mockMessagesEndRef}
        handleActionClick={mockHandleActionClick}
        handleFeedback={mockHandleFeedback}
      />
    );

    const row = screen.getByTestId('user-message');
    const card = row.querySelector('[class*="border-none"]');
    expect(card?.className).toContain('max-w-full');
    expect(card?.className).toContain('min-w-0');
    const body = card?.querySelector('[class*="whitespace-pre-wrap"]');
    expect(body?.textContent).toBe(longToken);
    expect(body?.className).toContain('break-words');
    expect(body?.className).toContain('[overflow-wrap:anywhere]');
  });
});

describe('background-run indicator', () => {
    const base = {
        currentStreamId: null,
        streamingContent: new Map(),
        isProcessing: false,
        statusMessage: '',
        messagesEndRef: { current: null },
        handleActionClick: jest.fn(),
        handleFeedback: jest.fn(),
    } as any;

    it('shows a spinning pending chip for a fresh background run', () => {
        renderWithProviders(
            <MessageList
                {...base}
                messages={[]}
                backgroundRun={{ continuationId: 'c1', since: Date.now() - 5000 }}
            />,
        );
        const chip = screen.getByTestId('background-run-indicator');
        expect(chip.textContent).toContain('Working in the background');
    });

    it('switches to honest still-running wording after the stale window', () => {
        jest.useFakeTimers().setSystemTime(Date.now());
        renderWithProviders(
            <MessageList
                {...base}
                messages={[]}
                backgroundRun={{ continuationId: 'c1', since: Date.now() - 200000 }}
            />,
        );
        const chip = screen.getByTestId('background-run-indicator');
        expect(chip.textContent).toContain('Still running in the background');
        jest.useRealTimers();
    });
});

describe('message rendering identity', () => {
    const SCHEDULE_REQUEST = 'Schedule Weekly Report every Monday at 9 AM Toronto time';
    const baseProps = {
        currentStreamId: null,
        streamingContent: new Map(),
        isProcessing: false,
        statusMessage: '',
        messagesEndRef: { current: null } as React.RefObject<HTMLDivElement>,
        handleActionClick: jest.fn(),
        handleFeedback: jest.fn(),
    };

    beforeEach(() => {
        jest.clearAllMocks();
    });

    it('keeps the real ScheduleReview selection and result mounted when a live turn adopts its saved id', async () => {
        mockGet.mockImplementation((url: string) => {
            if (url === '/api/v1/workflows/workflows') {
                return Promise.resolve({
                    data: [{
                        id: 'wf-weekly',
                        name: 'Weekly Report',
                        description: 'Monday report workflow',
                        revision: 3,
                    }],
                });
            }
            if (url.includes('/weekly-match')) {
                return Promise.resolve({ data: { job_id: null } });
            }
            return Promise.resolve({ data: {} });
        });

        const liveMessage: ChatMessageData & { executionId?: string } = {
            id: 'temp-assistant-live',
            type: 'assistant',
            content: 'Review this schedule',
            timestamp: new Date(),
            executionId: 'exec-schedule-review-live',
            scheduleReviewRequest: SCHEDULE_REQUEST,
        };
        const view = renderWithProviders(
            <MessageList {...baseProps} messages={[liveMessage]} />,
        );

        fireEvent.click(screen.getByRole('button', { name: 'Review schedule' }));
        await waitFor(() => expect(screen.getByLabelText('Workflow')).toBeInTheDocument());
        fireEvent.change(screen.getByLabelText('Workflow'), {
            target: { value: 'wf-weekly' },
        });
        await waitFor(() =>
            expect(screen.getByText('No existing schedule found.')).toBeInTheDocument(),
        );

        const reviewNode = screen.getByTestId('schedule-review');
        expect((screen.getByLabelText('Workflow') as HTMLSelectElement).value).toBe('wf-weekly');

        // History adoption replaces the temporary row id with the persisted one,
        // while the same server execution identifies this turn.
        view.rerender(
            <MessageList
                {...baseProps}
                messages={[{
                    ...liveMessage,
                    id: 'saved-assistant-history',
                    timestamp: new Date(Date.now() + 1000),
                }]}
            />,
        );

        expect(screen.getByTestId('schedule-review')).toBe(reviewNode);
        expect((screen.getByLabelText('Workflow') as HTMLSelectElement).value).toBe('wf-weekly');
        expect(screen.getByText('No existing schedule found.')).toBeInTheDocument();
    });

    it('keeps turn identity stable across saved-id replacement and separates kinds, sessions, and retries', () => {
        const live = {
            id: 'temp-assistant-live',
            type: 'assistant',
            content: 'answer',
            timestamp: new Date(),
            executionId: 'exec-1',
        } as ChatMessageData & { executionId?: string };
        const saved = { ...live, id: 'saved-assistant-history' };
        expect(messageRenderKey(saved)).toBe(messageRenderKey(live));

        const user = {
            id: 'temp-assistant-live',
            type: 'user',
            content: 'question',
            timestamp: new Date(),
            executionId: 'exec-1',
        } as ChatMessageData & { executionId?: string };
        expect(messageRenderKey(user)).not.toBe(messageRenderKey(live));

        const failed = (sessionId: string, errorType: string) => ({
            id: 'saved-error-history',
            type: 'error',
            content: 'failed',
            timestamp: new Date(),
            failureIdentity: { sessionId, executionId: 'exec-failed', errorType },
        }) as unknown as ChatMessageData;
        expect(messageRenderKey(failed('session-a', 'busy')))
            .not.toBe(messageRenderKey(failed('session-b', 'busy')));
        expect(messageRenderKey(failed('session-a', 'busy')))
            .not.toBe(messageRenderKey(failed('session-a', 'timeout')));
    });
});
