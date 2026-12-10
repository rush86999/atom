/**
 * Agent Chat Screen
 * Signed-in chat interface for interacting with agents over the REST chat API
 */

import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TextInput,
  TouchableOpacity,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  ActivityIndicator,
  Alert,
} from 'react-native';
import { useRoute, useNavigation, RouteProp } from '@react-navigation/native';
import { Icon, MD3Colors } from 'react-native-paper';
import {
  agentService,
  ChatHistoryResponse,
  ChatHistoryResponseMessage,
  ChatMessageResponse,
  createChatRequestId,
} from '../../services/agentService';
import { normalizeSessionId } from '../../utils/sessionId';
import { useAuth } from '../../contexts/AuthContext';
import { Agent, ChatMessage, AgentMaturity, EpisodeContext } from '../../types/agent';

type RouteParams = {
  AgentChat: {
    agentId?: string;
    sessionId?: string;
  };
};

/**
 * Mobile chat bubble with the turn status returned by /api/chat/message.
 * These fields are display-only: the client never turns them into an
 * approval action or an execution claim of its own.
 */
type AgentChatMessage = ChatMessage & {
  success?: boolean;
  is_error?: boolean;
  error_code?: string;
  failure_reason?: string;
  outcome?: string;
  requires_confirmation?: boolean;
  recovery_url?: string;
  reasoning?: string;
  execution_id?: string;
  suggested_actions?: unknown[];
  next_steps?: unknown[];
  model?: string;
  provider?: string;
  memory_context?: string;
};

function responseIsFailure(data: ChatMessageResponse): boolean {
  return data.success === false || data.outcome === 'failed';
}

function makeFailureMessage(
  content: string,
  requestId: string,
  errorCode?: string
): AgentChatMessage {
  return {
    id: `failure_${errorCode || 'request'}_${requestId}`,
    role: 'assistant',
    content,
    timestamp: new Date().toISOString(),
    success: false,
    is_error: true,
    error_code: errorCode,
  };
}

function mapHistoryToMessages(history: ChatHistoryResponse): AgentChatMessage[] {
  const mapped: AgentChatMessage[] = [];

  (history.messages || []).forEach(
    (entry: ChatHistoryResponseMessage, index: number) => {
      const timestamp = entry.timestamp || new Date().toISOString();

      if (entry.role === 'user') {
        const content = typeof entry.message === 'string' ? entry.message : '';
        if (!content) return;
        mapped.push({
          id: entry.id || `history_user_${index}`,
          role: 'user',
          content,
          timestamp,
        });
        return;
      }

      if (entry.role !== 'assistant') return;

      const response = entry.response;
      const responseObject =
        response && typeof response === 'object' ? response : null;
      const content =
        typeof response === 'string' ? response : responseObject?.message;
      if (typeof content !== 'string' || !content) return;

      const metadata =
        responseObject?.metadata && typeof responseObject.metadata === 'object'
          ? responseObject.metadata
          : undefined;
      const isFailure =
        responseObject?.success === false ||
        responseObject?.outcome === 'failed' ||
        Boolean(responseObject?.error_code);

      mapped.push({
        id: entry.id || `history_assistant_${index}`,
        role: 'assistant',
        content,
        timestamp,
        success: responseObject?.success ?? undefined,
        is_error: isFailure,
        error_code: responseObject?.error_code ?? undefined,
        failure_reason: responseObject?.failure_reason ?? undefined,
        outcome: responseObject?.outcome ?? undefined,
        reasoning: entry.reasoning ?? undefined,
        execution_id: entry.execution_id ?? undefined,
        metadata: metadata
          ? (metadata as unknown as ChatMessage['metadata'])
          : undefined,
      });
    }
  );

  return mapped;
}

export function AgentChatScreen() {
  const route = useRoute<RouteProp<RouteParams, 'AgentChat'>>();
  const navigation = useNavigation();

  const { agentId: initialAgentId, sessionId: initialSessionId } = route.params || {};
  const { user } = useAuth();
  const signedInUserId = user?.id?.trim() ?? '';
  const initialRouteSessionId = normalizeSessionId(initialSessionId);

  const [agent, setAgent] = useState<Agent | null>(null);
  const [messages, setMessages] = useState<AgentChatMessage[]>([]);
  const [inputMessage, setInputMessage] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isSending, setIsSending] = useState(false);
  const [currentAgentId, setCurrentAgentId] = useState<string | null>(initialAgentId || null);
  const [currentSessionId, setCurrentSessionId] = useState<string | undefined>(
    initialRouteSessionId
  );
  const [episodeContext, setEpisodeContext] = useState<EpisodeContext[]>([]);
  const [showEpisodes, setShowEpisodes] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const flatListRef = useRef<FlatList>(null);
  // Ref-based guard: state updates are async, so a fast double tap can enter
  // sendMessage twice before `isSending` re-renders. The ref closes that gap.
  const sendingRef = useRef(false);

  /**
   * Load agent data
   */
  useEffect(() => {
    if (currentAgentId) {
      loadAgent(currentAgentId);
    } else {
      loadAvailableAgents();
    }
  }, [currentAgentId]);

  /**
   * Load chat session if provided
   *
   * Only the session id handed in through the route is auto-loaded. The
   * session id set after a successful send is already reflected in `messages`
   * — reloading it from the server would overwrite the visible conversation
   * (and race server-side persistence), wiping messages the user just sent.
   */
  const routeSessionIdRef = useRef(initialRouteSessionId ?? null);

  useEffect(() => {
    if (currentSessionId && currentSessionId === routeSessionIdRef.current) {
      loadSession(currentSessionId);
    }
  }, [currentSessionId, signedInUserId]);

  /**
   * Load agent details
   */
  const loadAgent = async (agentId: string) => {
    try {
      const response = await agentService.getAgent(agentId);
      if (response.success && response.data) {
        setAgent(response.data);
      } else {
        Alert.alert('Error', response.error || 'Failed to load agent');
      }
    } catch (error) {
      Alert.alert('Error', 'Failed to load agent');
    } finally {
      setIsLoading(false);
    }
  };

  /**
   * Load available agents (for agent selection)
   */
  const loadAvailableAgents = async () => {
    try {
      const response = await agentService.getAvailableAgents();
      if (response.success && response.data && response.data.length > 0) {
        // Auto-select first available agent
        setAgent(response.data[0]);
        setCurrentAgentId(response.data[0].id);
      }
    } catch (error) {
      console.error('Failed to load agents:', error);
    } finally {
      setIsLoading(false);
    }
  };

  /**
   * Load a reopened chat from GET /api/chat/history/{session_id}.
   *
   * The endpoint's durable owner check is the authority: a foreign session is
   * a 403, not a conversation to display. Its exact row shape is
   * `{id, role, message, response, timestamp, ...}` where user text lives in
   * `message` and assistant text lives in `response.message`.
   */
  const loadSession = async (sessionId: string) => {
    if (!signedInUserId) {
      setHistoryError('Sign in again to load this conversation.');
      return;
    }

    try {
      const response = await agentService.getChatHistory(
        sessionId,
        signedInUserId
      );
      if (!response.success || !response.data) {
        const errorMessage =
          response.error || 'Failed to load conversation history.';
        setHistoryError(errorMessage);
        // Do not keep an unverified/foreign session id around for the next
        // send when the server explicitly denied read access.
        if (/access denied|forbidden|another account/i.test(errorMessage)) {
          setCurrentSessionId(undefined);
          routeSessionIdRef.current = null;
        }
        return;
      }
      setHistoryError(null);
      setMessages(mapHistoryToMessages(response.data));
    } catch (error: any) {
      setHistoryError(
        error?.message || 'Failed to load conversation history.'
      );
    }
  };

  /**
   * Fetch episode context
   */
  const fetchEpisodeContext = async (query: string) => {
    if (!currentAgentId) return;

    try {
      const response = await agentService.getEpisodeContext(currentAgentId, query, 3);
      if (response.success && response.data) {
        setEpisodeContext(response.data);
        if (response.data.length > 0) {
          setShowEpisodes(true);
        }
      }
    } catch (error) {
      console.error('Failed to fetch episode context:', error);
    }
  };

  /**
   * Send one chat turn through /api/chat/message.
   *
   * The same REST endpoint is used whether or not a streaming socket exists:
   * the mobile Socket.IO contract does not exist on this backend, and the old
   * mobile-only chat route is not present in chat_routes.py.
   */
  const sendMessage = async () => {
    const messageText = inputMessage.trim();
    if (!messageText || sendingRef.current || !currentAgentId) return;

    if (!signedInUserId) {
      setMessages((prev) => [
        ...prev,
        makeFailureMessage(
          'Sign in again before sending a message. The chat request requires your signed-in user ID.',
          createChatRequestId(),
          'auth_required'
        ),
      ]);
      return;
    }

    sendingRef.current = true;
    setIsSending(true);

    // One stable idempotency key for this submitted turn. A new turn (even
    // with the same text) mints a new id; only a transport retry of THIS turn
    // may reuse it.
    const requestId = createChatRequestId();
    const userMessage: AgentChatMessage = {
      id: `user_${requestId}`,
      role: 'user',
      content: messageText,
      timestamp: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMessage]);
    setInputMessage('');
    setHistoryError(null);

    try {
      // Preserve the episode-context panel; its failure never blocks chat.
      await fetchEpisodeContext(messageText);

      const response = await agentService.sendMessage({
        agentId: currentAgentId,
        message: messageText,
        userId: signedInUserId,
        sessionId: currentSessionId,
        requestId,
        context: {
          current_page: '/agent-chat',
          platform: 'mobile',
          conversation_history: [...messages, userMessage]
            .slice(-5)
            .map((entry) => ({
              role: entry.role === 'user' ? 'user' : 'assistant',
              content: entry.content,
            })),
        },
      });

      if (!response.success || !response.data) {
        setMessages((prev) => [
          ...prev,
          makeFailureMessage(
            response.error || 'Failed to send message.',
            requestId,
            'transport_error'
          ),
        ]);
        return;
      }

      const data = response.data;

      // Adopt the server's real conversation identity even when the turn
      // itself failed, so a reload keeps the persisted exchange.
      const nextSessionId = normalizeSessionId(data.session_id);
      if (nextSessionId) {
        setCurrentSessionId(nextSessionId);
      }

      if (responseIsFailure(data)) {
        setMessages((prev) => [
          ...prev,
          {
            id: `failure_${data.error_code || 'request'}_${
              data.execution_id || requestId
            }`,
            role: 'assistant',
            content:
              typeof data.message === 'string' && data.message.trim()
                ? data.message
                : 'The request failed, but the server did not provide a failure message.',
            timestamp: data.timestamp || new Date().toISOString(),
            success: false,
            is_error: true,
            error_code: data.error_code || undefined,
            failure_reason: data.failure_reason || undefined,
            outcome: data.outcome || undefined,
            recovery_url: data.recovery_url || undefined,
            execution_id: data.execution_id || undefined,
            requires_confirmation: data.requires_confirmation === true,
            reasoning: data.reasoning || undefined,
          },
        ]);
        return;
      }

      if (!data.message || !data.message.trim()) {
        setMessages((prev) => [
          ...prev,
          makeFailureMessage(
            'The server returned no reply text for this turn. No completed answer was received.',
            requestId,
            'empty_reply'
          ),
        ]);
        return;
      }

      const requiresConfirmation = data.requires_confirmation === true;
      setMessages((prev) => [
        ...prev,
        {
          id: `assistant_${data.execution_id || requestId}`,
          role: 'assistant',
          content: data.message,
          timestamp: data.timestamp || new Date().toISOString(),
          success: true,
          is_error: false,
          error_code: data.error_code || undefined,
          failure_reason: data.failure_reason || undefined,
          outcome: data.outcome || undefined,
          requires_confirmation: requiresConfirmation,
          recovery_url: data.recovery_url || undefined,
          execution_id: data.execution_id || undefined,
          reasoning: data.reasoning || undefined,
          suggested_actions: data.suggested_actions,
          next_steps: data.next_steps,
          model: data.model || undefined,
          provider: data.provider || undefined,
          memory_context: data.memory_context || undefined,
          agent_id: currentAgentId,
          agent_name: agent?.name,
          metadata: data.metadata
            ? (data.metadata as unknown as ChatMessage['metadata'])
            : undefined,
        },
      ]);
    } catch (error: any) {
      setMessages((prev) => [
        ...prev,
        makeFailureMessage(
          error?.message || 'Failed to send message.',
          requestId,
          'transport_error'
        ),
      ]);
    } finally {
      sendingRef.current = false;
      setIsSending(false);
    }
  };

  /**
   * Render message
   */
  const renderMessage = useCallback(({ item }: { item: AgentChatMessage }) => {
    const isUser = item.role === 'user';
    const isFailure = Boolean(item.is_error);
    const approvalRequired = Boolean(item.requires_confirmation);

    return (
      <View
        style={[
          styles.messageContainer,
          isUser ? styles.userMessageContainer : styles.assistantMessageContainer,
        ]}
      >
        {!isUser && item.agent_name && (
          <Text style={styles.agentName}>{item.agent_name}</Text>
        )}

        <View
          style={[
            styles.messageBubble,
            isUser ? styles.userMessageBubble : styles.assistantMessageBubble,
            !isUser && isFailure && styles.failureMessageBubble,
          ]}
        >
          <Text style={[styles.messageText, isUser ? styles.userMessageText : styles.assistantMessageText]}>
            {item.content}
          </Text>
        </View>

        {/* Typed failure from the server / transport. Never dressed up as success. */}
        {!isUser && isFailure && (
          <View style={styles.failureNotice} testID="message-failure">
            <Icon source="alert-circle" size={16} color={MD3Colors.error50} />
            <View style={styles.noticeBody}>
              <Text style={styles.failureNoticeTitle}>
                {item.error_code ? `Request failed: ${item.error_code}` : 'Request failed'}
              </Text>
              {item.failure_reason ? (
                <Text style={styles.noticeText}>{item.failure_reason}</Text>
              ) : null}
              {item.outcome ? (
                <Text style={styles.noticeText}>Outcome: {item.outcome}</Text>
              ) : null}
              {item.recovery_url ? (
                <Text style={styles.noticeText}>Recovery: {item.recovery_url}</Text>
              ) : null}
            </View>
          </View>
        )}

        {/* Approval is surfaced, never auto-confirmed by this client. */}
        {!isUser && approvalRequired && (
          <View style={styles.approvalNotice} testID="approval-required">
            <Icon source="shield-alert" size={16} color={MD3Colors.error50} />
            <Text style={styles.approvalNoticeText}>
              Approval required. This action has not run and will not proceed
              until you confirm it.
            </Text>
          </View>
        )}

        {!isUser &&
          !isFailure &&
          item.outcome &&
          item.outcome !== 'completed' && (
            <Text style={styles.outcomeText}>Outcome: {item.outcome}</Text>
          )}

        {/* Governance Badge */}
        {!isUser && !isFailure && item.governance_badge && (
          <View style={styles.governanceBadge}>
            <Icon
              source={
                item.governance_badge.maturity === AgentMaturity.AUTONOMOUS
                  ? 'check-circle'
                  : item.governance_badge.maturity === AgentMaturity.SUPERVISED
                    ? 'eye'
                    : 'school'
              }
              size={16}
              color={
                item.governance_badge.maturity === AgentMaturity.AUTONOMOUS
                  ? MD3Colors.primary50
                  : MD3Colors.secondary50
              }
            />
            <Text style={styles.governanceBadgeText}>{item.governance_badge.maturity}</Text>
            {item.governance_badge.requires_supervision && (
              <Icon source="shield-alert" size={14} color={MD3Colors.error50} />
            )}
          </View>
        )}

        <Text style={styles.timestamp}>
          {new Date(item.timestamp).toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
          })}
        </Text>
      </View>
    );
  }, []);

  /**
   * Render episode context chip
   */
  const renderEpisodeChip = (episode: EpisodeContext) => (
    <TouchableOpacity
      key={episode.id}
      style={styles.episodeChip}
      onPress={() => {
        // Could navigate to episode detail screen
        console.log('Episode tapped:', episode.id);
      }}
    >
      <Icon source="history" size={14} color={MD3Colors.primary50} />
      <Text style={styles.episodeChipText}>{episode.title}</Text>
      <Text style={styles.episodeRelevance}>{Math.round(episode.relevance_score * 100)}%</Text>
    </TouchableOpacity>
  );

  if (isLoading) {
    return (
      <View style={styles.loadingContainer}>
        <ActivityIndicator size="large" color={MD3Colors.primary50} />
        <Text style={styles.loadingText}>Loading agent...</Text>
      </View>
    );
  }

  return (
    <KeyboardAvoidingView
      style={styles.container}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      keyboardVerticalOffset={Platform.OS === 'ios' ? 90 : 0}
    >
      {/* Header */}
      <View style={styles.header}>
        <TouchableOpacity onPress={() => navigation.goBack()} testID="back-button">
          <Icon source="arrow-left" size={24} color="#000" />
        </TouchableOpacity>

        <View style={styles.headerCenter}>
          <Text style={styles.headerTitle}>{agent?.name || 'Select Agent'}</Text>
          {agent && (
            <View style={styles.headerBadges}>
              <View
                style={[
                  styles.maturityBadge,
                  { backgroundColor: getMaturityColor(agent.maturity_level) },
                ]}
              >
                <Text style={styles.maturityBadgeText}>{agent.maturity_level}</Text>
              </View>
              <View style={[styles.statusBadge, { backgroundColor: getStatusColor(agent.status) }]}>
                <Text style={styles.statusBadgeText}>{agent.status}</Text>
              </View>
            </View>
          )}
        </View>

        <TouchableOpacity onPress={() => {}}>
          <Icon source="cog" size={24} color="#000" />
        </TouchableOpacity>
      </View>

      {/* Episode Context */}
      {showEpisodes && episodeContext.length > 0 && (
        <View style={styles.episodeContainer}>
          <View style={styles.episodeHeader}>
            <Icon source="brain" size={16} color={MD3Colors.primary50} />
            <Text style={styles.episodeHeaderTitle}>Relevant Context</Text>
            <TouchableOpacity onPress={() => setShowEpisodes(false)} testID="episode-close-button">
              <Icon source="close" size={16} color="#000" />
            </TouchableOpacity>
          </View>
          <View style={styles.episodeChips}>{episodeContext.map(renderEpisodeChip)}</View>
        </View>
      )}

      {/* History ownership / shape failure */}
      {historyError && (
        <View style={styles.historyErrorBanner} testID="history-error">
          <Icon source="alert-circle" size={14} color={MD3Colors.error50} />
          <Text style={styles.historyErrorText}>{historyError}</Text>
        </View>
      )}

      {/* Messages */}
      <FlatList
        ref={flatListRef}
        data={messages}
        renderItem={renderMessage}
        keyExtractor={(item) => item.id}
        contentContainerStyle={styles.messagesList}
        onContentSizeChange={() => flatListRef.current?.scrollToEnd({ animated: true })}
        onLayout={() => flatListRef.current?.scrollToEnd({ animated: true })}
        ListEmptyComponent={
          <View style={styles.emptyContainer}>
            <Icon source="robot" size={64} color={MD3Colors.secondary20} />
            <Text style={styles.emptyText}>Start a conversation with {agent?.name || 'the agent'}</Text>
            <Text style={styles.emptySubtext}>
              {agent?.description || 'Ask me anything about your workflows and automations'}
            </Text>
          </View>
        }
      />

      {/* Input */}
      <View style={styles.inputContainer}>
        <TextInput
          style={styles.input}
          value={inputMessage}
          onChangeText={setInputMessage}
          placeholder="Type a message..."
          placeholderTextColor="#999"
          multiline
          maxLength={2000}
          editable={!isSending}
        />

        <TouchableOpacity
          style={[styles.sendButton, (!inputMessage.trim() || isSending) && styles.sendButtonDisabled]}
          onPress={sendMessage}
          disabled={!inputMessage.trim() || isSending}
          testID="send-message-button"
        >
          {isSending ? (
            <ActivityIndicator size="small" color="#fff" />
          ) : (
            <Icon source="send" size={20} color="#fff" />
          )}
        </TouchableOpacity>
      </View>
    </KeyboardAvoidingView>
  );
}

/**
 * Get maturity level color
 */
function getMaturityColor(maturity: AgentMaturity): string {
  switch (maturity) {
    case AgentMaturity.AUTONOMOUS:
      return '#4CAF50';
    case AgentMaturity.SUPERVISED:
      return '#FF9800';
    case AgentMaturity.INTERN:
      return '#2196F3';
    case AgentMaturity.STUDENT:
      return '#9E9E9E';
    default:
      return '#9E9E9E';
  }
}

/**
 * Get status color
 */
function getStatusColor(status: string): string {
  switch (status) {
    case 'online':
      return '#4CAF50';
    case 'offline':
      return '#9E9E9E';
    case 'busy':
      return '#FF9800';
    case 'maintenance':
      return '#F44336';
    default:
      return '#9E9E9E';
  }
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#fff',
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
  },
  loadingText: {
    marginTop: 16,
    fontSize: 16,
    color: '#666',
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: '#e0e0e0',
  },
  headerCenter: {
    flex: 1,
    alignItems: 'center',
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: '#000',
  },
  headerBadges: {
    flexDirection: 'row',
    marginTop: 4,
  },
  maturityBadge: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 12,
    marginRight: 4,
  },
  maturityBadgeText: {
    fontSize: 10,
    fontWeight: '600',
    color: '#fff',
    textTransform: 'uppercase',
  },
  statusBadge: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 12,
  },
  statusBadgeText: {
    fontSize: 10,
    fontWeight: '600',
    color: '#fff',
  },
  episodeContainer: {
    backgroundColor: '#F5F5F5',
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderBottomWidth: 1,
    borderBottomColor: '#e0e0e0',
  },
  episodeHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: 8,
  },
  episodeHeaderTitle: {
    flex: 1,
    marginLeft: 8,
    fontSize: 12,
    fontWeight: '600',
    color: '#333',
  },
  episodeChips: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  episodeChip: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#fff',
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: '#e0e0e0',
  },
  episodeChipText: {
    marginLeft: 6,
    fontSize: 12,
    color: '#333',
    flex: 1,
  },
  episodeRelevance: {
    fontSize: 10,
    color: '#666',
    marginLeft: 6,
  },
  historyErrorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 16,
    paddingVertical: 8,
    backgroundColor: '#FFEBEE',
    gap: 6,
  },
  historyErrorText: {
    flex: 1,
    fontSize: 12,
    color: '#B71C1C',
  },
  messagesList: {
    padding: 16,
    flexGrow: 1,
  },
  messageContainer: {
    marginBottom: 16,
  },
  userMessageContainer: {
    alignItems: 'flex-end',
  },
  assistantMessageContainer: {
    alignItems: 'flex-start',
  },
  messageBubble: {
    maxWidth: '80%',
    padding: 12,
    borderRadius: 16,
  },
  userMessageBubble: {
    backgroundColor: '#2196F3',
    borderBottomRightRadius: 4,
  },
  assistantMessageBubble: {
    backgroundColor: '#F5F5F5',
    borderBottomLeftRadius: 4,
  },
  failureMessageBubble: {
    backgroundColor: '#FFEBEE',
    borderWidth: 1,
    borderColor: '#FFCDD2',
  },
  failureNotice: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    marginTop: 6,
    maxWidth: '80%',
    gap: 6,
  },
  approvalNotice: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    marginTop: 6,
    maxWidth: '80%',
    padding: 8,
    borderRadius: 8,
    backgroundColor: '#FFF3E0',
    gap: 6,
  },
  approvalNoticeText: {
    flex: 1,
    fontSize: 12,
    color: '#E65100',
    fontWeight: '600',
  },
  noticeBody: {
    flex: 1,
  },
  failureNoticeTitle: {
    fontSize: 12,
    fontWeight: '600',
    color: '#B71C1C',
  },
  noticeText: {
    fontSize: 11,
    color: '#8E0000',
    marginTop: 2,
  },
  outcomeText: {
    fontSize: 11,
    color: '#666',
    marginTop: 4,
  },
  agentName: {
    fontSize: 12,
    fontWeight: '600',
    color: '#333',
    marginBottom: 4,
  },
  messageText: {
    fontSize: 15,
    lineHeight: 20,
  },
  userMessageText: {
    color: '#fff',
  },
  assistantMessageText: {
    color: '#000',
  },
  governanceBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 6,
    gap: 4,
  },
  governanceBadgeText: {
    fontSize: 10,
    fontWeight: '600',
    color: '#666',
    textTransform: 'uppercase',
  },
  timestamp: {
    fontSize: 11,
    color: '#999',
    marginTop: 4,
  },
  emptyContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: 32,
  },
  emptyText: {
    fontSize: 18,
    fontWeight: '600',
    color: '#333',
    marginTop: 16,
  },
  emptySubtext: {
    fontSize: 14,
    color: '#666',
    marginTop: 8,
    textAlign: 'center',
  },
  connectionStatus: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 8,
    backgroundColor: '#FFF3E0',
    gap: 6,
  },
  connectionStatusText: {
    fontSize: 12,
    color: '#E65100',
  },
  inputContainer: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderTopWidth: 1,
    borderTopColor: '#e0e0e0',
    backgroundColor: '#fff',
  },
  input: {
    flex: 1,
    borderWidth: 1,
    borderColor: '#e0e0e0',
    borderRadius: 20,
    paddingHorizontal: 16,
    paddingVertical: 8,
    fontSize: 15,
    maxHeight: 100,
    backgroundColor: '#F5F5F5',
  },
  sendButton: {
    marginLeft: 8,
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: '#2196F3',
    justifyContent: 'center',
    alignItems: 'center',
  },
  sendButtonDisabled: {
    backgroundColor: '#BDBDBD',
  },
});
