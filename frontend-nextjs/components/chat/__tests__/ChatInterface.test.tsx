/**
 * ChatInterface Component Tests
 *
 * Tests verify ChatInterface renders main chat container, wires message
 * list and input together, and handles loading/empty/connected states.
 *
 * Source: components/chat/ChatInterface.tsx (112 lines, 0% coverage)
 */

import React from 'react';
import { fireEvent, waitFor } from '@testing-library/react';
import { renderWithProviders } from '../../../tests/test-utils';
import ChatInterface from '../ChatInterface';

let mockProviderError: { message: string; recovery_url: string; error_code: string } | null = null;
let mockChatState: Record<string, any> = {};

const mockHandleSend = jest.fn();
const mockSetInput = jest.fn();
const mockSetActiveAttachments = jest.fn();
const mockSetPendingImages = jest.fn();
const renderAssignmentPanel = ({ chatDraft, agentId }: any) => (
  <div data-testid="assignment-panel" data-agent-id={agentId ?? ''}>
    {JSON.stringify(chatDraft)}
  </div>
);
const mockAssignmentPanel = jest.fn(renderAssignmentPanel);

// Mock hooks
jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: (): any => ({
    lastMessage: null,
    isConnected: false,
  }),
}));

jest.mock('@/hooks/chat/useChatInterface', () => ({
  useChatInterface: (): any => ({
    input: '',
    setInput: mockSetInput,
    isProcessing: false,
    statusMessage: '',
    messages: [],
    sessionTitle: 'New Chat',
    isEditingTitle: false,
    setIsEditingTitle: jest.fn(),
    tempTitle: '',
    setTempTitle: jest.fn(),
    messagesEndRef: { current: null },
    isVoiceModeOpen: false,
    setIsVoiceModeOpen: jest.fn(),
    activeAttachments: [],
    setActiveAttachments: mockSetActiveAttachments,
    pendingImages: [],
    setPendingImages: mockSetPendingImages,
    isUploading: false,
    streamingContent: new Map(),
    currentStreamId: null,
    backgroundRun: null,
    handleSend: mockHandleSend,
    handleStop: jest.fn(),
    handleTitleSave: jest.fn(),
    handleFeedback: jest.fn(),
    handleRegenerate: jest.fn(),
    uploadFile: jest.fn(),
    toast: jest.fn(),
    ...mockChatState,
    providerError: mockProviderError,
  }),
}));

jest.mock('@/components/assignments/AssignmentPanel', () => ({
  AssignmentPanel: (props: any) => mockAssignmentPanel(props),
}));

// Mock child components
jest.mock('../ChatHeader', () => ({
  ChatHeader: () => <div data-testid="chat-header">Session: New Chat</div>,
}));

jest.mock('../MessageList', () => ({
  MessageList: () => <div data-testid="message-list">Messages</div>,
}));

jest.mock('../ChatInput', () => ({
  ChatInput: () => <div data-testid="chat-input">Input</div>,
}));

jest.mock('@/components/Voice/VoiceModeOverlay', () => ({
  VoiceModeOverlay: (): any => null,
}));

describe('ChatInterface', () => {
  beforeEach(() => {
    mockProviderError = null;
    mockChatState = {};
    jest.clearAllMocks();
    mockAssignmentPanel.mockImplementation(renderAssignmentPanel);
  });

  it('shows the billing recovery action without API key setup advice', () => {
    mockProviderError = {
      message: 'Your credits are exhausted.',
      recovery_url: '/settings/billing',
      error_code: 'no_llm_provider',
    };

    const { getByText, getByRole, queryByText } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(getByText('Your credits are exhausted.')).toBeTruthy();
    const link = getByRole('link', { name: /Review billing/ });
    expect(link.getAttribute('href')).toBe('/settings/billing');
    expect(queryByText(/Add an API key/i)).toBeNull();
    expect(queryByText(/enable local Ollama/i)).toBeNull();
  });

  it('shows AI settings review and eligibility guidance for an ineligible model', () => {
    mockProviderError = {
      message: 'The selected model does not support this task.',
      recovery_url: '/settings/ai?model=legacy',
      error_code: 'no_llm_provider',
    };

    const { getByText, getByRole, queryByText } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(getByText('The selected model does not support this task.')).toBeTruthy();
    const link = getByRole('link', { name: /AI settings/ });
    expect(link.getAttribute('href')).toBe('/settings/ai?model=legacy');
    expect(getByText('Check that an enabled local or hosted model can handle this task. A connection test only checks access.')).toBeTruthy();
    expect(queryByText(/Add an API key/i)).toBeNull();
    expect(queryByText(/Review billing/i)).toBeNull();
  });

  it('uses a neutral review action for other recovery URLs', () => {
    mockProviderError = {
      message: 'Provider configuration needs attention.',
      recovery_url: '/settings/providers',
      error_code: 'no_llm_provider',
    };

    const { getByText, getByRole, queryByText } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(getByText('Provider configuration needs attention.')).toBeTruthy();
    const link = getByRole('link', { name: /Review options/ });
    expect(link.getAttribute('href')).toBe('/settings/providers');
    expect(queryByText(/Add an API key/i)).toBeNull();
    expect(queryByText(/Review billing/i)).toBeNull();
    expect(queryByText(/connection test only checks access/i)).toBeNull();
  });

  // Test 1: renders the main chat container/layout
  test('renders the main chat container/layout', () => {
    const { container } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(container.querySelector('.flex.flex-col.h-full')).toBeInTheDocument();
  });

  // Test 2: renders with empty messages initially
  test('renders with empty messages initially', () => {
    const { container } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(container).toBeInTheDocument();
  });

  // Test 3: renders with sessionId prop
  test('renders with sessionId prop', () => {
    const { container } = renderWithProviders(<ChatInterface sessionId="session-123" />);

    expect(container).toBeInTheDocument();
  });

  // Test 4: renders without errors
  test('renders without errors', () => {
    expect(() => renderWithProviders(<ChatInterface sessionId={null} />)).not.toThrow();
  });

  // Test 5: has proper flex layout
  test('has proper flex layout', () => {
    const { container } = renderWithProviders(<ChatInterface sessionId={null} />);

    const mainContainer = container.querySelector('.flex.flex-col.h-full');
    expect(mainContainer).toBeInTheDocument();
  });

  // Test 6: renders child components
  test('renders child components', () => {
    const { container } = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(container.querySelector('[data-testid="chat-header"]')).toBeInTheDocument();
    expect(container.querySelector('[data-testid="message-list"]')).toBeInTheDocument();
    expect(container.querySelector('[data-testid="chat-input"]')).toBeInTheDocument();
  });

  test('shows Review as task only for a nonempty, non-slash draft', () => {
    mockChatState = { input: '' };
    const view = renderWithProviders(<ChatInterface sessionId={null} />);

    expect(view.queryByRole('button', { name: 'Review as task' })).toBeNull();

    for (const input of ['   ', '/help', '  /teach this chat']) {
      mockChatState = { input };
      view.rerender(<ChatInterface sessionId={null} />);
      expect(view.queryByRole('button', { name: 'Review as task' })).toBeNull();
    }

    mockChatState = { input: 'Draft the launch note' };
    view.rerender(<ChatInterface sessionId={null} />);
    expect(view.getAllByRole('button', { name: 'Review as task' })).toHaveLength(1);
  });

  test('opens AssignmentPanel with the exact draft and active attachment ids only', async () => {
    const draft = '  Draft the launch note\nKeep exact spacing  ';
    mockChatState = {
      input: draft,
      activeAttachments: [
        { id: 'doc-1', title: 'Brief' },
        { id: 'doc-2', title: 'Notes' },
      ],
    };

    const view = renderWithProviders(
      <ChatInterface sessionId="session-1" initialAgentId="agent-7" />
    );

    expect(view.queryByTestId('assignment-panel')).toBeNull();
    expect(view.queryByRole('dialog')).toBeNull();

    fireEvent.click(view.getByRole('button', { name: 'Review as task' }));

    await waitFor(() => expect(mockAssignmentPanel).toHaveBeenCalledTimes(1));
    const panelProps = mockAssignmentPanel.mock.calls[0][0];
    expect(panelProps.chatDraft).toEqual({
      objective: draft,
      documentIds: ['doc-1', 'doc-2'],
    });
    expect(panelProps.agentId).toBe('agent-7');
    expect(mockAssignmentPanel.mock.calls[0][0]).not.toHaveProperty('sessionId');

    // Opening is only a hand-off: nothing is sent, submitted, or cleared, and
    // the underlying chat stays mounted behind the overlay.
    expect(mockHandleSend).not.toHaveBeenCalled();
    expect(mockSetInput).not.toHaveBeenCalled();
    expect(mockSetActiveAttachments).not.toHaveBeenCalled();
    expect(mockSetPendingImages).not.toHaveBeenCalled();
    expect(view.getByTestId('chat-container')).toBeInTheDocument();
    expect(view.getByTestId('chat-input')).toBeInTheDocument();

    const dialog = view.getByRole('dialog', { name: 'Review as task' });
    expect(dialog).toBeInTheDocument();
    expect(dialog.className).toContain('max-h-');
    expect(dialog.className).toContain('overflow-hidden');

    fireEvent.click(view.getByRole('button', { name: 'Close' }));
    expect(view.queryByRole('dialog')).toBeNull();
    expect(view.queryByTestId('assignment-panel')).toBeNull();
    expect(mockHandleSend).not.toHaveBeenCalled();
  });

  test('closes the task review overlay with Escape', async () => {
    mockChatState = { input: 'Draft the launch note' };
    const view = renderWithProviders(<ChatInterface sessionId="session-1" />);

    fireEvent.click(view.getByRole('button', { name: 'Review as task' }));
    await waitFor(() => expect(view.getByTestId('assignment-panel')).toBeInTheDocument());

    fireEvent.keyDown(document, { key: 'Escape' });

    expect(view.queryByRole('dialog')).toBeNull();
    expect(view.queryByTestId('assignment-panel')).toBeNull();
  });

  const blockedReviewCases: Array<[string, Record<string, any>, Record<string, any>]> = [
    ['goal-scoped chat without goal scope', { initialGoalRunId: 'goal-run-1' }, {}],
    ['busy chat', {}, { isProcessing: true }],
    ['voice mode', {}, { isVoiceModeOpen: true }],
    ['pending images', {}, { pendingImages: ['data:image/png;base64,abc'] }],
    ['uploading', {}, { isUploading: true }],
    ['nonstring attachment ids', {}, { activeAttachments: [{ id: 42, title: 'Bad' }] }],
  ];

  test.each(blockedReviewCases)('blocks review when %s', (_label, props, state) => {
    mockChatState = { input: 'Draft the launch note', ...state };
    const view = renderWithProviders(
      <ChatInterface sessionId="session-1" initialAgentId="agent-7" {...props} />
    );

    const button = view.getByRole('button', { name: 'Review as task' });
    expect(button.hasAttribute('disabled')).toBe(true);
    fireEvent.click(button);

    expect(mockAssignmentPanel).not.toHaveBeenCalled();
    expect(view.queryByRole('dialog')).toBeNull();
    expect(mockHandleSend).not.toHaveBeenCalled();
  });

  test('closes the review and drops the snapshot when the session or agent changes', async () => {
    mockChatState = {
      input: 'Draft for session one',
      activeAttachments: [{ id: 'doc-1', title: 'Brief' }],
    };
    const view = renderWithProviders(
      <ChatInterface sessionId="session-1" initialAgentId="agent-1" />
    );

    fireEvent.click(view.getByRole('button', { name: 'Review as task' }));
    await waitFor(() => expect(view.getByTestId('assignment-panel')).toBeInTheDocument());

    // Session change closes immediately, even though the draft text is unchanged.
    view.rerender(<ChatInterface sessionId="session-2" initialAgentId="agent-1" />);
    expect(view.queryByRole('dialog')).toBeNull();
    expect(view.queryByTestId('assignment-panel')).toBeNull();

    mockChatState = { input: '' };
    view.rerender(<ChatInterface sessionId="session-2" initialAgentId="agent-1" />);
    expect(view.queryByRole('button', { name: 'Review as task' })).toBeNull();

    mockChatState = {
      input: 'Draft for session two',
      activeAttachments: [{ id: 'doc-2', title: 'Notes' }],
    };
    view.rerender(<ChatInterface sessionId="session-2" initialAgentId="agent-1" />);
    mockAssignmentPanel.mockClear();
    fireEvent.click(view.getByRole('button', { name: 'Review as task' }));
    await waitFor(() => expect(view.getByTestId('assignment-panel')).toBeInTheDocument());
    expect(mockAssignmentPanel).toHaveBeenLastCalledWith({
      chatDraft: { objective: 'Draft for session two', documentIds: ['doc-2'] },
      agentId: 'agent-1',
    });

    // Agent change closes and unmounts the panel; the old objective is not carried.
    mockChatState = { input: '' };
    view.rerender(<ChatInterface sessionId="session-2" initialAgentId="agent-2" />);
    expect(view.queryByRole('dialog')).toBeNull();
    expect(view.queryByTestId('assignment-panel')).toBeNull();
    expect(view.queryByRole('button', { name: 'Review as task' })).toBeNull();
    expect(mockAssignmentPanel).toHaveBeenCalledTimes(1);
  });
});
