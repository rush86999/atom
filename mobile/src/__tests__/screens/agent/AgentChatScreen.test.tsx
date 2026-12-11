/**
 * AgentChatScreen Component Tests
 *
 * Tests for the signed-in REST chat interface: one-turn submission,
 * durable history loading, approval/typed-error rendering, episode context,
 * governance badges, and unrelated rendering behavior.
 */

import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react-native';
import { Alert, StyleSheet } from 'react-native';
import { mockPlatform, restorePlatform } from '../../helpers/testUtils';

// Mock React Navigation (params are mutable so per-test agent/session ids work)
const mockNavigation = {
  navigate: jest.fn(),
  goBack: jest.fn(),
  setOptions: jest.fn(),
  reset: jest.fn(),
};

const mockRouteParams: any = {
  agentId: 'agent-123',
  sessionId: undefined,
};

jest.mock('@react-navigation/native', () => ({
  useNavigation: () => mockNavigation,
  useRoute: () => ({
    params: mockRouteParams,
  }),
}));

// The screen now requires the signed-in user from AuthContext.
let mockAuthUser: any = { id: 'user-1', email: 'test@example.com' };

jest.mock('../../../contexts/AuthContext', () => ({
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

// Mock agentService
const mockGetAgent = jest.fn<
  Promise<{ success: boolean; data?: any; error?: string }>,
  [string]
>(() =>
  Promise.resolve({
    success: true,
    data: {
      id: 'agent-123',
      name: 'Test Agent',
      description: 'A test agent for automation',
      maturity_level: 'AUTONOMOUS',
      status: 'online',
      confidence_score: 0.95,
      created_at: '2024-01-01T00:00:00Z',
    },
  })
);

const mockGetAvailableAgents = jest.fn<
  Promise<{ success: boolean; data?: any; error?: string }>,
  []
>(() =>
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

const mockSendMessage = jest.fn<
  Promise<{ success: boolean; data?: any; error?: string }>,
  [any]
>(() =>
  Promise.resolve({
    success: true,
    data: buildChatResponse(),
  })
);

const mockGetChatHistory = jest.fn<
  Promise<{ success: boolean; data?: any; error?: string }>,
  [string, string?]
>(() =>
  Promise.resolve({
    success: true,
    data: {
      session_id: 'session-1',
      timestamp: '2024-01-01T00:00:02Z',
      messages: [
        {
          id: 'msg-0',
          role: 'user',
          message: 'Hello',
          timestamp: '2024-01-01T00:00:00Z',
        },
        {
          id: 'msg-1',
          role: 'assistant',
          response: {
            message: 'Hi there!',
            success: true,
            outcome: 'completed',
          },
          timestamp: '2024-01-01T00:00:01Z',
        },
      ],
    },
  })
);

const mockGetEpisodeContext = jest.fn<
  Promise<{ success: boolean; data?: any; error?: string }>,
  [string, string, number]
>(() =>
  Promise.resolve({
    success: true,
    data: [],
  })
);

jest.mock('../../../services/agentService', () => ({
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

import { AgentChatScreen } from '../../../screens/agent/AgentChatScreen';

function createDeferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('AgentChatScreen', () => {
  beforeEach(() => {
    mockPlatform('ios');
    jest.clearAllMocks();
    jest.useFakeTimers();
    mockRouteParams.agentId = 'agent-123';
    mockRouteParams.sessionId = undefined;
    mockAuthUser = { id: 'user-1', email: 'test@example.com' };
    mockRequestIdCounter = 0;
  });

  afterEach(() => {
    restorePlatform();
    jest.useRealTimers();
    jest.clearAllTimers();
  });

  const renderChat = () => render(<AgentChatScreen />);

  const waitForAgent = async () => {
    await waitFor(() => {
      expect(screen.getByText('Test Agent')).toBeTruthy();
    });
  };

  const typeAndSend = async (text: string) => {
    const input = screen.getByPlaceholderText(/type a message/i);
    fireEvent.changeText(input, text);
    fireEvent.press(screen.getByTestId('send-message-button'));
    await act(async () => {});
  };

  describe('Screen Rendering', () => {
    it('renders loading state initially', async () => {
      const { getByText } = renderChat();

      await waitFor(() => {
        expect(getByText('Loading agent...')).toBeTruthy();
      });
    });

    it('renders chat interface with agent name', async () => {
      renderChat();

      await waitForAgent();
    });

    it('renders empty state when no messages', async () => {
      renderChat();

      await waitFor(() => {
        expect(screen.getByText(/Start a conversation with/)).toBeTruthy();
        expect(screen.getByText(/A test agent for automation/)).toBeTruthy();
      });
    });

    it('renders agent maturity badge', async () => {
      renderChat();

      await waitFor(() => {
        expect(screen.getByText('AUTONOMOUS')).toBeTruthy();
      });
    });

    it('renders agent status badge', async () => {
      renderChat();

      await waitFor(() => {
        expect(screen.getByText('online')).toBeTruthy();
      });
    });
  });

  describe('Agent Loading', () => {
    it('shows error alert when agent fetch fails with a server error', async () => {
      mockGetAgent.mockResolvedValueOnce({ success: false, error: 'Agent missing' });

      renderChat();

      await waitFor(() => {
        expect(Alert.alert).toHaveBeenCalledWith('Error', 'Agent missing');
      });
    });

    it('shows error alert when agent fetch throws', async () => {
      mockGetAgent.mockRejectedValueOnce(new Error('Network down'));

      renderChat();

      await waitFor(() => {
        expect(Alert.alert).toHaveBeenCalledWith('Error', 'Failed to load agent');
      });
    });

    it('loads available agents when no agentId is provided', async () => {
      mockRouteParams.agentId = undefined;

      renderChat();

      await waitFor(() => {
        expect(mockGetAvailableAgents).toHaveBeenCalled();
        expect(screen.getByText('Test Agent')).toBeTruthy();
      });
    });

    it('shows empty state when no agents are available', async () => {
      mockRouteParams.agentId = undefined;
      mockGetAvailableAgents.mockResolvedValueOnce({ success: true, data: [] });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('Select Agent')).toBeTruthy();
        expect(screen.getByText(/Start a conversation with the agent/)).toBeTruthy();
      });
    });

    it('logs an error when the available-agents fetch throws', async () => {
      mockRouteParams.agentId = undefined;
      const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
      mockGetAvailableAgents.mockRejectedValueOnce(new Error('boom'));

      renderChat();

      await waitFor(() => {
        expect(errorSpy).toHaveBeenCalled();
        expect(screen.getByText('Select Agent')).toBeTruthy();
      });
      errorSpy.mockRestore();
    });
  });

  describe('Session Loading', () => {
    it('loads and renders durable chat history when sessionId is provided', async () => {
      mockRouteParams.sessionId = 'session-1';

      renderChat();

      await waitFor(() => {
        expect(mockGetChatHistory).toHaveBeenCalledWith('session-1', 'user-1');
        expect(screen.getByText('Hello')).toBeTruthy();
        expect(screen.getByText('Hi there!')).toBeTruthy();
      });
    });

    it('renders persisted history failures without claiming success', async () => {
      mockRouteParams.sessionId = 'session-1';
      mockGetChatHistory.mockResolvedValueOnce({
        success: true,
        data: {
          session_id: 'session-1',
          timestamp: '2024-01-01T00:00:02Z',
          messages: [
            {
              id: 'msg-0',
              role: 'user',
              message: 'Run the report',
              timestamp: '2024-01-01T00:00:00Z',
            },
            {
              id: 'msg-1',
              role: 'assistant',
              response: {
                message: 'The report could not be generated.',
                success: false,
                error_code: 'report_failed',
                outcome: 'failed',
                failure_reason: 'The data source is unavailable.',
              },
              timestamp: '2024-01-01T00:00:01Z',
            },
          ],
        },
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('The report could not be generated.')).toBeTruthy();
        expect(screen.getByTestId('message-failure')).toBeTruthy();
        expect(screen.getByText('Request failed: report_failed')).toBeTruthy();
        expect(screen.getByText('The data source is unavailable.')).toBeTruthy();
        expect(screen.getByText('Outcome: failed')).toBeTruthy();
      });
    });

    it('surfaces history ownership failures in the history banner', async () => {
      mockRouteParams.sessionId = 'session-1';
      mockGetChatHistory.mockResolvedValueOnce({
        success: false,
        error: 'Access denied: this session belongs to another account.',
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByTestId('history-error')).toBeTruthy();
        expect(
          screen.getByText('Access denied: this session belongs to another account.')
        ).toBeTruthy();
      });
    });

    it('surfaces thrown history load failures in the history banner', async () => {
      mockRouteParams.sessionId = 'session-1';
      mockGetChatHistory.mockRejectedValueOnce(new Error('History unavailable'));

      renderChat();

      await waitFor(() => {
        expect(screen.getByTestId('history-error')).toBeTruthy();
        expect(screen.getByText('History unavailable')).toBeTruthy();
      });
    });
  });

  describe('Input Handling', () => {
    it('renders text input field', async () => {
      renderChat();

      await waitForAgent();

      expect(screen.getByPlaceholderText(/type a message/i)).toBeTruthy();
    });

    it('enforces max length limit on the input', async () => {
      renderChat();

      await waitForAgent();

      const input = screen.getByPlaceholderText(/type a message/i);
      expect(input.props.maxLength).toBe(2000);
    });

    it('disables input and keeps an in-flight turn honest', async () => {
      const pending = createDeferred<{
        success: boolean;
        data?: any;
        error?: string;
      }>();
      mockSendMessage.mockReturnValueOnce(pending.promise);

      renderChat();

      await waitForAgent();

      const input = screen.getByPlaceholderText(/type a message/i);
      expect(input.props.editable).toBe(true);

      fireEvent.changeText(input, 'Hello');
      fireEvent.press(screen.getByTestId('send-message-button'));

      await waitFor(() => {
        expect(screen.getByPlaceholderText(/type a message/i).props.editable).toBe(false);
      });

      expect(screen.getByText('Hello')).toBeTruthy();
      expect(screen.queryByText('Hello! How can I help you?')).toBeNull();
      expect(screen.queryByTestId('approval-required')).toBeNull();

      await act(async () => {
        pending.resolve({ success: true, data: buildChatResponse() });
      });

      await waitFor(() => {
        expect(screen.getByText('Hello! How can I help you?')).toBeTruthy();
        expect(screen.getByPlaceholderText(/type a message/i).props.editable).toBe(true);
      });
    });
  });

  describe('Send Button Behavior', () => {
    it('disables send button when input is empty', async () => {
      renderChat();

      await waitForAgent();

      const sendButton = screen.getByTestId('send-message-button');
      expect(sendButton.props.accessibilityState?.disabled ?? sendButton.props.disabled).toBe(true);
    });

    it('does not send when input is whitespace only', async () => {
      renderChat();

      await waitForAgent();

      fireEvent.changeText(screen.getByPlaceholderText(/type a message/i), '   ');
      fireEvent.press(screen.getByTestId('send-message-button'));

      expect(mockSendMessage).not.toHaveBeenCalled();
    });

    it('clears input and appends the user message after sending', async () => {
      renderChat();

      await waitForAgent();

      const input = screen.getByPlaceholderText(/type a message/i);
      fireEvent.changeText(input, 'Hello there');
      fireEvent.press(screen.getByTestId('send-message-button'));

      await waitFor(() => {
        expect(input.props.value).toBe('');
        expect(screen.getByText('Hello there')).toBeTruthy();
      });
    });
  });

  describe('Message Submission (signed REST)', () => {
    it('submits one signed turn through agentService with a stable request id', async () => {
      renderChat();

      await waitForAgent();

      await typeAndSend('Hi agent');

      await waitFor(() => {
        expect(mockSendMessage).toHaveBeenCalledTimes(1);
      });

      expect(mockSendMessage).toHaveBeenCalledWith(
        expect.objectContaining({
          agentId: 'agent-123',
          message: 'Hi agent',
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

    it('renders the signed REST reply and reuses its session id on the next turn', async () => {
      renderChat();

      await waitForAgent();

      await typeAndSend('First turn');

      await waitFor(() => {
        expect(screen.getByText('Hello! How can I help you?')).toBeTruthy();
      });

      await typeAndSend('Second turn');

      await waitFor(() => {
        expect(mockSendMessage).toHaveBeenCalledTimes(2);
      });

      expect(mockSendMessage.mock.calls[1][0]).toEqual(
        expect.objectContaining({
          message: 'Second turn',
          sessionId: 'session-123',
          requestId: 'request-2',
        })
      );
    });

    it('guards against double submission of the same turn', async () => {
      const pending = createDeferred<{
        success: boolean;
        data?: any;
        error?: string;
      }>();
      mockSendMessage.mockReturnValueOnce(pending.promise);

      renderChat();

      await waitForAgent();

      const input = screen.getByPlaceholderText(/type a message/i);
      fireEvent.changeText(input, 'Only once');
      const sendButton = screen.getByTestId('send-message-button');

      fireEvent.press(sendButton);
      fireEvent.press(sendButton);

      await waitFor(() => {
        expect(mockSendMessage).toHaveBeenCalledTimes(1);
      });

      await act(async () => {
        pending.resolve({ success: true, data: buildChatResponse() });
      });

      await waitFor(() => {
        expect(screen.getByText('Hello! How can I help you?')).toBeTruthy();
      });
    });

    it('surfaces approval-required replies without claiming the action ran', async () => {
      mockSendMessage.mockResolvedValueOnce({
        success: true,
        data: buildChatResponse({
          message: 'I can delete those records once you approve.',
          requires_confirmation: true,
          suggested_actions: [
            { type: 'delete_records', requires_confirmation: true },
          ],
          outcome: 'pending_approval',
        }),
      });

      renderChat();

      await waitForAgent();

      await typeAndSend('Delete the records');

      await waitFor(() => {
        expect(screen.getByText('I can delete those records once you approve.')).toBeTruthy();
        expect(screen.getByTestId('approval-required')).toBeTruthy();
        expect(screen.getByText(/Approval required\. This action has not run/)).toBeTruthy();
        expect(screen.getByText('Outcome: pending_approval')).toBeTruthy();
      });

      expect(screen.queryByTestId('message-failure')).toBeNull();
    });

    it('renders structured server failures with their error fields', async () => {
      mockSendMessage.mockResolvedValueOnce({
        success: true,
        data: buildChatResponse({
          success: false,
          message: 'The workflow could not be started.',
          session_id: 'session-failed',
          error_code: 'workflow_start_failed',
          failure_reason: 'Missing credentials.',
          outcome: 'failed',
          recovery_url: 'https://example.com/recover',
          execution_id: 'exec-failed',
        }),
      });

      renderChat();

      await waitForAgent();

      await typeAndSend('Start the workflow');

      await waitFor(() => {
        expect(screen.getByText('The workflow could not be started.')).toBeTruthy();
        expect(screen.getByTestId('message-failure')).toBeTruthy();
        expect(screen.getByText('Request failed: workflow_start_failed')).toBeTruthy();
        expect(screen.getByText('Missing credentials.')).toBeTruthy();
        expect(screen.getByText('Outcome: failed')).toBeTruthy();
        expect(screen.getByText('Recovery: https://example.com/recover')).toBeTruthy();
      });
    });

    it('renders transport failures as typed failures instead of alerts', async () => {
      mockSendMessage.mockResolvedValueOnce({ success: false, error: 'Rate limited' });

      renderChat();

      await waitForAgent();

      await typeAndSend('Fail me');

      await waitFor(() => {
        expect(screen.getByText('Rate limited')).toBeTruthy();
        expect(screen.getByTestId('message-failure')).toBeTruthy();
        expect(screen.getByText('Request failed: transport_error')).toBeTruthy();
      });

      expect(Alert.alert).not.toHaveBeenCalled();
    });

    it('renders thrown send failures as typed failures', async () => {
      mockSendMessage.mockRejectedValueOnce(new Error('network down'));

      renderChat();

      await waitForAgent();

      await typeAndSend('Crash me');

      await waitFor(() => {
        expect(screen.getByText('network down')).toBeTruthy();
        expect(screen.getByTestId('message-failure')).toBeTruthy();
        expect(screen.getByText('Request failed: transport_error')).toBeTruthy();
      });
    });

    it('refuses to send without a signed-in user id', async () => {
      mockAuthUser = null;

      renderChat();

      await waitForAgent();

      await typeAndSend('No auth');

      await waitFor(() => {
        expect(screen.getByText(/Sign in again before sending a message/)).toBeTruthy();
        expect(screen.getByText('Request failed: auth_required')).toBeTruthy();
      });

      expect(mockSendMessage).not.toHaveBeenCalled();
    });
  });

  describe('Episode Context', () => {
    it('fetches and displays episode context after sending a message', async () => {
      mockGetEpisodeContext.mockResolvedValueOnce({
        success: true,
        data: [
          {
            id: 'ep-1',
            title: 'Sales Pipeline Review',
            summary: 'Reviewed Q3 pipeline',
            created_at: '2024-01-01T00:00:00Z',
            relevance_score: 0.87,
          },
        ],
      });

      renderChat();

      await waitForAgent();

      await typeAndSend('What did we do last time?');

      await waitFor(() => {
        expect(mockGetEpisodeContext).toHaveBeenCalledWith('agent-123', 'What did we do last time?', 3);
        expect(screen.getByText('Relevant Context')).toBeTruthy();
        expect(screen.getByText('Sales Pipeline Review')).toBeTruthy();
        expect(screen.getByText('87%')).toBeTruthy();
      });
    });

    it('logs when an episode chip is tapped', async () => {
      const logSpy = jest.spyOn(console, 'log').mockImplementation(() => {});
      mockGetEpisodeContext.mockResolvedValueOnce({
        success: true,
        data: [
          {
            id: 'ep-1',
            title: 'Sales Pipeline Review',
            summary: 'Reviewed Q3 pipeline',
            created_at: '2024-01-01T00:00:00Z',
            relevance_score: 0.87,
          },
        ],
      });

      renderChat();

      await waitForAgent();

      await typeAndSend('Remind me of context');

      await waitFor(() => {
        expect(screen.getByText('Sales Pipeline Review')).toBeTruthy();
      });

      fireEvent.press(screen.getByText('Sales Pipeline Review'));

      expect(logSpy).toHaveBeenCalledWith('Episode tapped:', 'ep-1');
      logSpy.mockRestore();
    });

    it('hides the episode panel when close is pressed', async () => {
      mockGetEpisodeContext.mockResolvedValueOnce({
        success: true,
        data: [
          {
            id: 'ep-1',
            title: 'Sales Pipeline Review',
            summary: 'Reviewed Q3 pipeline',
            created_at: '2024-01-01T00:00:00Z',
            relevance_score: 0.87,
          },
        ],
      });

      renderChat();

      await waitForAgent();

      await typeAndSend('Show me context');

      await waitFor(() => {
        expect(screen.getByText('Relevant Context')).toBeTruthy();
      });

      fireEvent.press(screen.getByTestId('episode-close-button'));

      await waitFor(() => {
        expect(screen.queryByText('Relevant Context')).toBeNull();
      });
    });

    it('does not show episodes when context is empty', async () => {
      renderChat();

      await waitForAgent();

      await typeAndSend('No context please');

      await waitFor(() => {
        expect(screen.queryByText('Relevant Context')).toBeNull();
      });
    });

    it('logs an error when episode context fetch fails', async () => {
      const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
      mockGetEpisodeContext.mockRejectedValueOnce(new Error('boom'));

      renderChat();

      await waitForAgent();

      await typeAndSend('Context fail');

      await waitFor(() => {
        expect(errorSpy).toHaveBeenCalled();
      });
      errorSpy.mockRestore();
    });
  });

  describe('Header Actions', () => {
    it('navigates back when back button pressed', async () => {
      renderChat();

      await waitForAgent();

      fireEvent.press(screen.getByTestId('back-button'));
      expect(mockNavigation.goBack).toHaveBeenCalled();
    });
  });

  describe('Governance Badges', () => {
    it('shows correct badge for AUTONOMOUS agent', async () => {
      renderChat();

      await waitFor(() => {
        expect(screen.getByText('AUTONOMOUS')).toBeTruthy();
      });
    });

    it('renders INTERN agent with blue maturity badge', async () => {
      mockGetAgent.mockResolvedValueOnce({
        success: true,
        data: {
          id: 'agent-123',
          name: 'Intern Agent',
          description: 'Learning',
          maturity_level: 'INTERN',
          status: 'offline',
          confidence_score: 0.6,
          created_at: '2024-01-01T00:00:00Z',
        },
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('INTERN')).toBeTruthy();
        expect(screen.getByText('offline')).toBeTruthy();
      });

      const badgeText = screen.getByText('INTERN');
      const parent = badgeText.parent;
      const badge = parent && parent.parent;
      const flattened = StyleSheet.flatten(badge?.props.style);
      expect(flattened && flattened.backgroundColor).toBe('#2196F3');
    });

    it('renders STUDENT agent with grey maturity badge', async () => {
      mockGetAgent.mockResolvedValueOnce({
        success: true,
        data: {
          id: 'agent-123',
          name: 'Student Agent',
          description: 'Training',
          maturity_level: 'STUDENT',
          status: 'maintenance',
          confidence_score: 0.4,
          created_at: '2024-01-01T00:00:00Z',
        },
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('STUDENT')).toBeTruthy();
      });

      const badgeText = screen.getByText('STUDENT');
      const flattened = StyleSheet.flatten(badgeText.parent?.parent?.props.style);
      expect(flattened.backgroundColor).toBe('#9E9E9E');
    });

    it('renders SUPERVISED agent with orange maturity badge', async () => {
      mockGetAgent.mockResolvedValueOnce({
        success: true,
        data: {
          id: 'agent-123',
          name: 'Supervised Agent',
          description: 'Supervised',
          maturity_level: 'SUPERVISED',
          status: 'busy',
          confidence_score: 0.75,
          created_at: '2024-01-01T00:00:00Z',
        },
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('SUPERVISED')).toBeTruthy();
        expect(screen.getByText('busy')).toBeTruthy();
      });

      const badgeText = screen.getByText('SUPERVISED');
      const flattened = StyleSheet.flatten(badgeText.parent?.parent?.props.style);
      expect(flattened.backgroundColor).toBe('#FF9800');
    });

    it('renders unknown maturity with the default grey color', async () => {
      mockGetAgent.mockResolvedValueOnce({
        success: true,
        data: {
          id: 'agent-123',
          name: 'Unknown Agent',
          description: 'Unknown',
          maturity_level: 'WEIRD' as any,
          status: 'unknown-status' as any,
          confidence_score: 0.5,
          created_at: '2024-01-01T00:00:00Z',
        },
      });

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('WEIRD')).toBeTruthy();
      });

      const badgeText = screen.getByText('WEIRD');
      const flattened = StyleSheet.flatten(badgeText.parent?.parent?.props.style);
      expect(flattened.backgroundColor).toBe('#9E9E9E');
    });
  });

  describe('Edge Cases', () => {
    it('handles very long messages', async () => {
      renderChat();

      await waitForAgent();

      const input = screen.getByPlaceholderText(/type a message/i);
      const longMessage = 'a'.repeat(1999);
      fireEvent.changeText(input, longMessage);

      expect(input.props.value).toBe(longMessage);
    });

    it('renders message timestamps in HH:MM format', async () => {
      mockRouteParams.sessionId = 'session-1';

      renderChat();

      await waitFor(() => {
        expect(screen.getByText('Hi there!')).toBeTruthy();
      });

      // Both session messages render a localized time
      const times = screen.getAllByText(/\d{1,2}:\d{2}/);
      expect(times.length).toBe(2);
    });
  });
});
