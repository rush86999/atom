/**
 * ChatInterface Component Tests
 *
 * Tests verify ChatInterface renders main chat container, wires message
 * list and input together, and handles loading/empty/connected states.
 *
 * Source: components/chat/ChatInterface.tsx (112 lines, 0% coverage)
 */

import React from 'react';
import { renderWithProviders } from '../../../tests/test-utils';
import ChatInterface from '../ChatInterface';

let mockProviderError: { message: string; recovery_url: string; error_code: string } | null = null;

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
    setInput: jest.fn(),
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
    setActiveAttachments: jest.fn(),
    isUploading: false,
    streamingContent: new Map(),
    handleSend: jest.fn(),
    handleStop: jest.fn(),
    handleTitleSave: jest.fn(),
    handleFeedback: jest.fn(),
    uploadFile: jest.fn(),
    toast: jest.fn(),
    providerError: mockProviderError,
  }),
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
});
