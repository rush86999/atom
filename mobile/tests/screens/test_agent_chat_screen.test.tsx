/**
 * AgentChatScreen Tests
 *
 * Comprehensive test suite for AgentChatScreen component covering:
 * - Rendering with agent data
 * - Message sending and receiving
 * - Durable history loading
 * - Episode context display
 * - Navigation interactions
 * - Loading and failure states
 *
 * The screen uses the signed-in REST chat API
 * (POST /api/chat/message and GET /api/chat/history/{session_id}), so this
 * suite follows the same AuthContext and agentService fixture conventions as
 * the focused AgentChatScreen tests.
 *
 * @see src/screens/agent/AgentChatScreen.tsx
 */

import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react-native';
import { Alert } from 'react-native';

// Mock navigation (params are mutable so per-test agent/session ids work)
const mockNavigation = {
  goBack: jest.fn(),
  navigate: jest.fn(),
  push: jest.fn(),
  replace: jest.fn(),
  reset: jest.fn(),
  dispatch: jest.fn(),
  isFocused: jest.fn(() => true),
  canGoBack: jest.fn(() => true),
  getId: jest.fn(),
  getParent: jest.fn(),
  setOptions: jest.fn(),
};

const mockRoute: {
  params: { agentId?: string; sessionId?: string };
} = {
  params: {
    agentId: 'agent-123',
    sessionId: undefined,
  },
};

jest.mock('@react-navigation/native', () => ({
  useRoute: () => mockRoute,
  useNavigation: () => mockNavigation,
  RouteProp: jest.fn(),
  NavigationProp: jest.fn(),
}));

// The screen requires the signed-in user from AuthContext.
let mockAuthUser: any = { id: 'user-1', email: 'test@example.com' };

jest.mock('../../src/contexts/AuthContext', () => ({
  useAuth: () => ({ user: mockAuthUser }),
}));

const buildChatResponse = (overrides: Record<string, any> = {}) => ({
  success: true,
  message: 'Hello! How can I help you?',
  session_id: 'session-123',
  intent: 'general',
  confidence: 0.9,
  suggested_actions: [],
  requires_confirmation: false,
  next_steps: [],
  timestamp: '2024-01-01T00:00:00Z',
  metadata: {},
  reasoning: null,
  execution_id: 'exec-1',
  ...overrides,
});

let mockRequestIdCounter = 0;
const mockCreateChatRequestId = jest.fn(() => `request-${++mockRequestIdCounter}`);

const mockGetAgent = jest.fn(() =>
  Promise.resolve({
    success: true,
    data: {
      id: 'agent-123',
      name: 'Test Agent',
      description: 'Test agent description',
      maturity_level: 'AUTONOMOUS',
      status: 'online',
      confidence_score: 0.95,
      created_at: '2024-01-01T00:00:00Z',
    },
  })
);

const mockGetAvailableAgents = jest.fn(() =>
  Promise.resolve({
    success: true,
    data: [
      {
        id: 'agent-123',
        name: 'Test Agent',
        maturity_level: 'AUTONOMOUS',
        status: 'online',
      },
    ],
  })
);

const mockSendMessage = jest.fn(() =>
  Promise.resolve({
    success: true,
    data: buildChatResponse(),
  })
);

const mockGetChatHistory = jest.fn(() =>
  Promise.resolve({
    success: true,
    data: {
      session_id: 'session-123',
      timestamp: '2024-01-01T00:00:02Z',
      messages: [],
    },
  })
);

const mockGetEpisodeContext = jest.fn(() =>
  Promise.resolve({
    success: true,
    data: [],
  })
);

// Mock agentService with the canonical REST chat contracts.
jest.mock('../../src/services/agentService', () => ({
  agentService: {
    getAgent: (agentId: string) => mockGetAgent(agentId),
    getAvailableAgents: () => mockGetAvailableAgents(),
    sendMessage: (params: any) => mockSendMessage(params),
    getChatHistory: (sessionId: string, userId?: string) =>
      mockGetChatHistory(sessionId, userId),
    getEpisodeContext: (agentId: string, query: string, limit: number) =>
      mockGetEpisodeContext(agentId, query, limit),
  },
  createChatRequestId: () => mockCreateChatRequestId(),
}));

// Mock react-native-paper
jest.mock('react-native-paper', () => ({
  Icon: 'Icon',
  MD3Colors: {
    primary50: '#2196F3',
    secondary50: '#FF9800',
    error50: '#f44336',
    secondary20: '#E0E0E0',
  },
}));

import { AgentChatScreen } from '../../src/screens/agent/AgentChatScreen';

function createDeferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

beforeEach(() => {
  // Fake timers are enabled globally by jest.setup.js; keeping them here also
  // prevents the screen's timers from leaking a real handle at shutdown.
  jest.useFakeTimers();
  jest.clearAllMocks();
  mockRoute.params = { agentId: 'agent-123', sessionId: undefined };
  mockAuthUser = { id: 'user-1', email: 'test@example.com' };
  mockRequestIdCounter = 0;
});

afterEach(() => {
  jest.useRealTimers();
  jest.clearAllTimers();
});

describe('AgentChatScreen - Rendering', () => {
  // Test 1: Renders loading state initially
  it('should render loading state initially', () => {
    const { getByText } = render(<AgentChatScreen />);

    expect(getByText('Loading agent...')).toBeTruthy();
  });

  // Test 2: Renders agent info after loading
  it('should render agent info after loading', async () => {
    const { getByText, queryByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(queryByText('Loading agent...')).toBeNull();
    });

    await waitFor(() => {
      expect(getByText('Test Agent')).toBeTruthy();
    });
  });

  // Test 3: Displays maturity badge
  it('should display maturity badge', async () => {
    const { getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByText(/AUTONOMOUS/)).toBeTruthy();
    });
  });

  // Test 4: Displays status badge
  it('should display status badge', async () => {
    const { getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByText('online')).toBeTruthy();
    });
  });

  // Test 5: Shows empty state when no messages
  it('should show empty state when no messages', async () => {
    const { getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByText(/Start a conversation with/)).toBeTruthy();
    });
  });

  // Test 6: Renders input field
  it('should render input field', async () => {
    const { getByPlaceholderText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });
  });

  // Test 7: Renders send button
  it('should render send button', async () => {
    const { getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      const sendButton = getByTestId('send-message-button');
      expect(sendButton).toBeTruthy();
    });
  });
});

describe('AgentChatScreen - Message Sending', () => {
  // Test 1: Sends message when send button pressed
  it('should send message when send button pressed', async () => {
    const { getByPlaceholderText, getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Hello agent');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(input.props.value).toBe('');
    });

    // The turn travels through the signed REST chat contract.
    expect(mockSendMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        agentId: 'agent-123',
        message: 'Hello agent',
        userId: 'user-1',
        sessionId: undefined,
        requestId: 'request-1',
        context: expect.objectContaining({
          platform: 'mobile',
          current_page: '/agent-chat',
        }),
      })
    );
  });

  // Test 2: Does not send empty message
  it('should not send empty message', async () => {
    const { getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    expect(mockSendMessage).not.toHaveBeenCalled();
  });

  // Test 3: Adds user message to chat
  it('should add user message to chat', async () => {
    const { getByPlaceholderText, getByText, getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Test message');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(getByText('Test message')).toBeTruthy();
    });
  });

  // Test 4: Disables send button while sending
  it('should disable send button while sending', async () => {
    const pending = createDeferred<{
      success: boolean;
      data?: any;
      error?: string;
    }>();
    mockSendMessage.mockReturnValueOnce(pending.promise);

    const { getByPlaceholderText, getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Test message');

    const sendButton = getByTestId('send-message-button');

    await act(async () => {
      fireEvent.press(sendButton);
    });

    // Button and input should be disabled while the turn is in flight.
    await waitFor(() => {
      const currentSendButton = screen.getByTestId('send-message-button');
      expect(
        currentSendButton.props.accessibilityState?.disabled ??
          currentSendButton.props.disabled
      ).toBe(true);
      expect(getByPlaceholderText('Type a message...').props.editable).toBe(false);
    });

    await act(async () => {
      pending.resolve({ success: true, data: buildChatResponse() });
    });

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...').props.editable).toBe(true);
    });
  });

  // Test 5: Handles message sending error
  it('should handle message sending error', async () => {
    mockSendMessage.mockRejectedValueOnce(new Error('Network error'));

    const { getByPlaceholderText, getByTestId, getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Test message');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    // REST failures render as typed failures rather than a generic alert.
    await waitFor(() => {
      expect(getByText('Network error')).toBeTruthy();
      expect(getByTestId('message-failure')).toBeTruthy();
      expect(getByText('Request failed: transport_error')).toBeTruthy();
    });

    expect(Alert.alert).not.toHaveBeenCalled();
  });
});

describe('AgentChatScreen - Message Display', () => {
  // Test 1: Displays user messages on right
  it('should display user messages on right', async () => {
    const { getByPlaceholderText, getByTestId, getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'User message');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(getByText('User message')).toBeTruthy();
    });
  });

  // Test 2: Displays assistant messages on left
  it('should display assistant messages on left', async () => {
    mockSendMessage.mockResolvedValueOnce({
      success: true,
      data: buildChatResponse({ message: 'Assistant response' }),
    });

    const { getByPlaceholderText, getByTestId, getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Hello');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(getByText('Assistant response')).toBeTruthy();
    });
  });

  // Test 3: Displays message timestamps
  it('should display message timestamps', async () => {
    const { getByPlaceholderText, getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Test');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      // Both the user turn and the assistant reply render a localized time.
      const timestampRegex = /\d{1,2}:\d{2}/;
      expect(screen.getAllByText(timestampRegex).length).toBeGreaterThan(0);
    });
  });
});

describe('AgentChatScreen - Navigation', () => {
  // Test 1: Goes back when back button pressed
  it('should go back when back button pressed', async () => {
    const { getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      const backButton = getByTestId('back-button');
      fireEvent.press(backButton);
    });

    expect(mockNavigation.goBack).toHaveBeenCalled();
  });
});

describe('AgentChatScreen - Episode Context', () => {
  // Test 1: Displays episode context when available
  it('should display episode context when available', async () => {
    mockGetEpisodeContext.mockResolvedValueOnce({
      success: true,
      data: [
        {
          id: 'episode-1',
          title: 'Previous conversation',
          summary: 'Discussed the previous task',
          created_at: '2024-01-01T00:00:00Z',
          relevance_score: 0.9,
        },
      ],
    });

    const { getByPlaceholderText, getByTestId, getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Continue our conversation');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(mockGetEpisodeContext).toHaveBeenCalledWith(
        'agent-123',
        'Continue our conversation',
        3
      );
      expect(getByText('Relevant Context')).toBeTruthy();
      expect(getByText('Previous conversation')).toBeTruthy();
    });
  });

  // Test 2: Closes episode context when close pressed
  it('should close episode context when close pressed', async () => {
    mockGetEpisodeContext.mockResolvedValueOnce({
      success: true,
      data: [
        {
          id: 'episode-1',
          title: 'Previous conversation',
          summary: 'Discussed the previous task',
          created_at: '2024-01-01T00:00:00Z',
          relevance_score: 0.9,
        },
      ],
    });

    const { getByPlaceholderText, getByTestId, getByText, queryByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Continue');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(getByText('Relevant Context')).toBeTruthy();
    });

    const closeButton = getByTestId('episode-close-button');
    fireEvent.press(closeButton);

    await waitFor(() => {
      expect(queryByText('Relevant Context')).toBeNull();
    });
  });
});

describe('AgentChatScreen - Error Handling', () => {
  // Test 1: Handles agent loading error
  it('should handle agent loading error', async () => {
    mockGetAgent.mockRejectedValueOnce(new Error('Failed to load'));

    render(<AgentChatScreen />);

    await waitFor(() => {
      expect(Alert.alert).toHaveBeenCalledWith(
        'Error',
        'Failed to load agent'
      );
    });
  });

  // Test 2: Handles session loading error gracefully
  it('should handle session loading error gracefully', async () => {
    mockRoute.params = { agentId: 'agent-123', sessionId: 'session-error' };
    mockGetChatHistory.mockRejectedValueOnce(new Error('Session error'));

    const { getByPlaceholderText, getByTestId, getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
      expect(getByTestId('history-error')).toBeTruthy();
      expect(getByText('Session error')).toBeTruthy();
    });
  });

  // Test 3: Handles episode context error gracefully
  it('should handle episode context error gracefully', async () => {
    const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    mockGetEpisodeContext.mockRejectedValueOnce(new Error('Episode error'));

    const { getByPlaceholderText, getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    fireEvent.changeText(input, 'Test');

    await act(async () => {
      const sendButton = getByTestId('send-message-button');
      fireEvent.press(sendButton);
    });

    await waitFor(() => {
      expect(errorSpy).toHaveBeenCalled();
    });

    errorSpy.mockRestore();
  });
});

describe('AgentChatScreen - Edge Cases', () => {
  // Test 1: Handles no agent ID
  it('should handle no agent ID', async () => {
    mockRoute.params = {};

    const { getByText } = render(<AgentChatScreen />);

    // With no agent ID the screen falls back to the available agents list
    // and auto-selects the first one
    await waitFor(() => {
      expect(mockGetAvailableAgents).toHaveBeenCalled();
      expect(getByText('Test Agent')).toBeTruthy();
    });
  });

  // Test 2: Handles session ID
  it('should handle session ID', async () => {
    mockRoute.params = {
      agentId: 'agent-123',
      sessionId: 'session-123',
    };

    mockGetChatHistory.mockResolvedValueOnce({
      success: true,
      data: {
        session_id: 'session-123',
        timestamp: '2024-01-01T00:00:02Z',
        messages: [
          {
            id: 'msg-1',
            role: 'user',
            message: 'Previous message',
            timestamp: '2024-01-01T00:00:00Z',
          },
          {
            id: 'msg-2',
            role: 'assistant',
            response: {
              message: 'Previous reply',
              success: true,
              outcome: 'completed',
            },
            timestamp: '2024-01-01T00:00:01Z',
          },
        ],
      },
    });

    const { getByText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(mockGetChatHistory).toHaveBeenCalledWith('session-123', 'user-1');
      expect(getByText('Previous message')).toBeTruthy();
      expect(getByText('Previous reply')).toBeTruthy();
    });
  });

  // Test 3: Handles long message truncation
  it('should handle long message truncation', async () => {
    const { getByPlaceholderText } = render(<AgentChatScreen />);

    await waitFor(() => {
      expect(getByPlaceholderText('Type a message...')).toBeTruthy();
    });

    const input = getByPlaceholderText('Type a message...');
    const longMessage = 'a'.repeat(2000);

    fireEvent.changeText(input, longMessage);

    // Input is capped at 2000 chars
    expect(input.props.maxLength).toBe(2000);
    expect(input.props.value).toBe(longMessage);
  });
});

describe('AgentChatScreen - Accessibility', () => {
  // Test 1: Has accessible input field
  it('should have accessible input field', async () => {
    const { getByPlaceholderText } = render(<AgentChatScreen />);

    await waitFor(() => {
      const input = getByPlaceholderText('Type a message...');
      expect(input).toBeTruthy();
    });
  });

  // Test 2: Has accessible send button
  it('should have accessible send button', async () => {
    const { getByTestId } = render(<AgentChatScreen />);

    await waitFor(() => {
      const sendButton = getByTestId('send-message-button');
      expect(sendButton).toBeTruthy();
    });
  });
});
