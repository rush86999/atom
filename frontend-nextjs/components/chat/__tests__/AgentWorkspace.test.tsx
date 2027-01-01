/**
 * AgentWorkspace Component Tests
 *
 * Covers the REAL AgentWorkspace (components/chat/AgentWorkspace.tsx):
 * - Workspace layout renders Tasks / Artifacts / Browser View tabs
 * - Idle and empty states
 * - agent_step_update: flat + nested payload shapes, step-1 resets the run,
 *   duplicate-step dedup, status -> running, Live badge when connected
 * - agent_status_change: flat + nested status + agent id
 * - canvas:update / canvas:present auto-switch to the Artifacts tab (unless
 *   the action is "close")
 * - Manual tab switching, clear-steps button, maximize/minimize toggle
 *
 * CanvasHost and ArtifactSidebar are mocked (they are covered by their own
 * suites); useWebSocket is mocked with a mutable state object so tests can
 * drive workspace events deterministically.
 */

import React from 'react';
import { renderWithProviders, screen, fireEvent, waitFor } from '../../../tests/test-utils';
import AgentWorkspace from '../AgentWorkspace';
import { wsMock } from '../../../tests/helpers/wsMock';

let mockWsState: { lastMessage: any; isConnected: boolean } = {
  lastMessage: null,
  isConnected: false,
};

let mockFetchSessionTrace: jest.Mock;
let mockSubmitStepFeedback: jest.Mock;
const mockUseActionProposals = jest.fn();
jest.mock('@/hooks/useActionProposals', () => ({
  useActionProposals: (...args: any[]) => mockUseActionProposals(...args),
}));
jest.mock('@/lib/agent-trace-api', () => ({
  fetchSessionTrace: (...args: any[]) => mockFetchSessionTrace(...args),
  submitStepFeedback: (...args: any[]) => mockSubmitStepFeedback(...args),
}));

// AgentWorkspace reads frames through the socket's `onMessage` listener: the
// `lastMessage` state slot coalesces a burst, and a run's `agent_step_update`
// frames arrive as a burst, so the trace used to render with holes in it. The
// mock therefore delivers to listeners, and `seed` replays the frame a test
// staged in `mockWsState` before mount — mirroring a frame that arrived just
// before the component subscribed.
jest.mock('@/hooks/useWebSocket', () => {
  const mock = require('../../../tests/helpers/wsMock').createWebSocketMock({
    get isConnected() { return mockWsState.isConnected; },
    seed: () => mockWsState.lastMessage,
  });
  return { useWebSocket: mock };
});

jest.mock('../canvas-host', () => ({
  CanvasHost: ({ lastMessage }: { lastMessage: any }) => (
    <div data-testid="mock-canvas-host">
      {lastMessage ? lastMessage.type : 'no-message'}
    </div>
  ),
}));

jest.mock('../ArtifactSidebar', () => ({
  ArtifactSidebar: ({ onSelectArtifact }: { onSelectArtifact?: (id: string) => void }) => (
    <div data-testid="mock-artifact-sidebar">
      Sidebar
      <button data-testid="pick-artifact" onClick={() => onSelectArtifact?.('art-1')}>
        Pick
      </button>
    </div>
  ),
}));

beforeEach(() => {
  mockUseActionProposals.mockReturnValue({
    pendingCount: null,
    isPending: true,
    isError: false,
  });
});

describe('AgentWorkspace', () => {
  beforeEach(() => {
    mockWsState = { lastMessage: null, isConnected: false };
  });

  // Test 1: renders workspace layout with expected sections
  test('renders workspace layout with expected sections', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(container.textContent).toContain('Agent Workspace');
    expect(container.textContent).toContain('Tasks');
    expect(container.textContent).toContain('Artifacts');
    expect(container.textContent).toContain('Browser View');
  });

  test('shows the pending proposal count from the typed query', async () => {
    mockUseActionProposals.mockReturnValue({
      pendingCount: 2,
      isPending: false,
      isError: false,
    });
    renderWithProviders(<AgentWorkspace sessionId={null} initialAgentId="agent-1" />);

    expect(await screen.findByTestId('pending-proposals-chip')).toHaveTextContent('2 pending proposals');
  });

  // Test 2: handles loading state initially
  test('shows idle status initially', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(container.textContent).toContain('Agent Status:');
  });

  // Test 3: handles empty state with no steps
  test('handles empty state with no execution steps', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(container.textContent).toContain('No execution steps yet');
  });

  // Test 4: renders without errors
  test('renders without errors', () => {
    expect(() => renderWithProviders(<AgentWorkspace sessionId={null} />)).not.toThrow();
  });

  // Test 5: renders maximize/minimize button
  test('renders maximize/minimize button', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    const buttons = container.querySelectorAll('button');
    expect(buttons.length).toBeGreaterThan(0);
  });

  // Test 6: displays proper layout structure
  test('displays proper layout structure', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(container.querySelector('.h-full.flex.flex-col')).toBeInTheDocument();
  });

  test('shows the Live badge when the websocket is connected', () => {
    mockWsState = { lastMessage: null, isConnected: true };
    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByText('Live')).toBeInTheDocument();
  });
});

describe('AgentWorkspace event handling', () => {
  beforeEach(() => {
    mockWsState = { lastMessage: null, isConnected: false };
  });

  test('renders a step update and sets status to running', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        step: { step: 1, thought: 'Searching docs', action: 'search', observation: 'Found 3 results' },
      },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByText('Step 1')).toBeInTheDocument();
    expect(screen.getByText('search')).toBeInTheDocument();
    expect(screen.getByText('Searching docs')).toBeInTheDocument();
    expect(screen.getByText('Found 3 results')).toBeInTheDocument();
    expect(screen.getByText('Execution Steps (1)')).toBeInTheDocument();
    expect(screen.getByText(/Agent Status: running/)).toBeInTheDocument();
    expect(screen.getByText(/Processing step 1/)).toBeInTheDocument();
  });

  test('handles nested data.step payloads', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        data: { step: { step: 1, thought: 'Nested thought' } },
      },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByText('Nested thought')).toBeInTheDocument();
    expect(screen.getByText('Execution Steps (1)')).toBeInTheDocument();
  });

  test('uses the raw data object as the step when step is not nested', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        data: { step: 1, thought: 'Flat data step' },
      },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByText('Flat data step')).toBeInTheDocument();
    expect(screen.getByText('Step 1')).toBeInTheDocument();
  });

  test('appends sequential steps and deduplicates repeat step numbers', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'agent_step_update', step: { step: 1, thought: 'One' } },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (1)')).toBeInTheDocument();

    wsMock().emit({ type: 'agent_step_update', step: { step: 2, thought: 'Two' } });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (2)')).toBeInTheDocument();
    expect(screen.getByText('Two')).toBeInTheDocument();

    // Duplicate step 2 must NOT be appended again
    wsMock().emit({ type: 'agent_step_update', step: { step: 2, thought: 'Two' } });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (2)')).toBeInTheDocument();
  });

  test('a step 1 message starts a fresh run and clears previous steps', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'agent_step_update', step: { step: 1, thought: 'One' } },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);
    wsMock().emit({ type: 'agent_step_update', step: { step: 2, thought: 'Two' } });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (2)')).toBeInTheDocument();

    wsMock().emit({ type: 'agent_step_update', step: { step: 1, thought: 'Fresh start' } });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (1)')).toBeInTheDocument();
    expect(screen.getByText('Fresh start')).toBeInTheDocument();
    expect(screen.queryByText('Two')).not.toBeInTheDocument();
  });

  test('agent_status_change updates the status (flat and nested)', () => {
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({ type: 'agent_status_change', status: 'completed' });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText(/Agent Status: completed/)).toBeInTheDocument();

    wsMock().emit({ type: 'agent_status_change', data: { status: 'failed' } });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText(/Agent Status: failed/)).toBeInTheDocument();
  });

  test('agent_status_change ignores another session and accepts the current one', async () => {
    mockFetchSessionTrace = jest.fn().mockResolvedValue({ runs: [], session_id: 'session-a' });
    const onRunSettled = jest.fn();
    const workspace = () => <AgentWorkspace sessionId="session-a" onRunSettled={onRunSettled} />;
    const { rerender } = renderWithProviders(workspace());
    await screen.findByText('Execution Steps (0)');

    wsMock().emit({
      type: 'agent_status_change',
      status: 'failed',
      session_id: 'session-b',
      agent_id: 'agent-b',
    });
    rerender(workspace());
    expect(screen.getByText(/Agent Status: idle/)).toBeInTheDocument();
    expect(onRunSettled).not.toHaveBeenCalled();

    wsMock().emit({
      type: 'agent_status_change',
      status: 'completed',
      session_id: 'session-a',
      agent_id: 'agent-a',
    });
    rerender(workspace());
    expect(screen.getByText(/Agent Status: completed/)).toBeInTheDocument();
    expect(onRunSettled).toHaveBeenCalledTimes(1);
  });

  test('wrapped agent_status_change from another session leaves the headline and agent unchanged', async () => {
    mockFetchSessionTrace = jest.fn().mockResolvedValue({ runs: [], session_id: 'session-a' });
    mockUseActionProposals.mockClear();

    const workspace = () => (
      <AgentWorkspace sessionId="session-a" initialAgentId="agent-a" />
    );
    const { rerender } = renderWithProviders(workspace());
    await screen.findByText('Execution Steps (0)');

    const agentPassedToProposals = () => {
      const calls = mockUseActionProposals.mock.calls;
      return calls[calls.length - 1]?.[0]?.agentId;
    };
    expect(agentPassedToProposals()).toBe('agent-a');
    expect(screen.getByText(/Agent Status: idle/)).toBeInTheDocument();

    wsMock().emit({
      type: 'agent_status_change',
      session_id: 'session-b',
      data: { status: 'failed', agent_id: 'agent-b' },
    });
    rerender(workspace());

    expect(screen.getByText(/Agent Status: idle/)).toBeInTheDocument();
    expect(agentPassedToProposals()).toBe('agent-a');
  });


  test('canvas:update auto-switches to the artifacts tab', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'canvas:update', data: { action: 'present', component: 'markdown' } },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByTestId('mock-canvas-host')).toBeInTheDocument();
    expect(screen.getByTestId('mock-artifact-sidebar')).toBeInTheDocument();
    expect(screen.queryByText('Execution Steps (0)')).not.toBeInTheDocument();
  });

  test('canvas:present also auto-switches to the artifacts tab', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'canvas:present', data: { action: 'show' } },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByTestId('mock-canvas-host')).toBeInTheDocument();
  });

  test('sidebar selection no longer logs — rendering is owned by ArtifactSidebar', () => {
    // The old wiring logged the selection and dropped it. Selection now
    // renders the canvas into the host inside ArtifactSidebar itself
    // (syncCanvasFromStore, covered by ArtifactSidebar.test.tsx), so
    // AgentWorkspace passes no callback and clicking emits no console noise.
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'canvas:present', data: { action: 'show' } },
    };
    const consoleSpy = jest.spyOn(console, 'log').mockImplementation(() => {});
    renderWithProviders(<AgentWorkspace sessionId={null} />);

    fireEvent.click(screen.getByTestId('pick-artifact'));
    expect(consoleSpy).not.toHaveBeenCalledWith('Selected artifact:', 'art-1');
    consoleSpy.mockRestore();
  });

  test('a presented canvas occupies layout and the sidebar keeps its pane', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'canvas:present', data: { action: 'show' } },
    };
    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByTestId('mock-canvas-host')).toBeInTheDocument();
    expect(screen.getByTestId('mock-artifact-sidebar')).toBeInTheDocument();
  });

  test('canvas:update with action close does not switch tabs', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'canvas:update', data: { action: 'close' } },
    };

    renderWithProviders(<AgentWorkspace sessionId={null} />);

    expect(screen.getByText('Execution Steps (0)')).toBeInTheDocument();
    expect(screen.queryByTestId('mock-canvas-host')).not.toBeInTheDocument();
  });
});

describe('AgentWorkspace interactions', () => {
  beforeEach(() => {
    mockWsState = { lastMessage: null, isConnected: false };
  });

  test('switches tabs manually', () => {
    renderWithProviders(<AgentWorkspace sessionId={null} />);

    fireEvent.click(screen.getByText('Browser View'));
    expect(screen.getByText(/Browser view will appear here/)).toBeInTheDocument();

    fireEvent.click(screen.getByText('Artifacts'));
    expect(screen.getByTestId('mock-canvas-host')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Tasks'));
    expect(screen.getByText('Execution Steps (0)')).toBeInTheDocument();
  });

  test('clears steps and resets status via the trash button', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: { type: 'agent_step_update', step: { step: 1, thought: 'One' } },
    };
    renderWithProviders(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Execution Steps (1)')).toBeInTheDocument();

    const trashButton = screen.getAllByRole('button').find(b => b.querySelector('.lucide-trash-2'))!;
    fireEvent.click(trashButton);

    expect(screen.getByText('Execution Steps (0)')).toBeInTheDocument();
    expect(screen.getByText(/No execution steps yet/)).toBeInTheDocument();
    expect(screen.getByText(/Agent Status: idle/)).toBeInTheDocument();
  });

  test('maximizes and restores the workspace layout', () => {
    const { container } = renderWithProviders(<AgentWorkspace sessionId={null} />);
    expect(container.querySelector('.fixed.inset-0')).toBeNull();

    fireEvent.click(screen.getAllByRole('button').find(b => b.querySelector('.lucide-maximize-2'))!);
    expect(container.querySelector('.fixed.inset-0')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button').find(b => b.querySelector('.lucide-minimize-2'))!);
    expect(container.querySelector('.fixed.inset-0')).toBeNull();
  });

  test('no trash button when there are no steps', () => {
    renderWithProviders(<AgentWorkspace sessionId={null} />);
    expect(screen.queryAllByRole('button').some(b => b.querySelector('.lucide-trash-2'))).toBe(false);
  });
});

describe('AgentWorkspace trace pipeline', () => {
  beforeEach(() => {
    mockWsState = { lastMessage: null, isConnected: false };
    mockFetchSessionTrace = jest.fn().mockResolvedValue({ runs: [], session_id: null });
    mockSubmitStepFeedback = jest.fn().mockResolvedValue(undefined);
  });

  test('normalizes the backend `output` key to observation', () => {
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        execution_id: 'exec-a', session_id: 's1', agent_id: 'atom_main',
        step: { step: 1, thought: 'Think', action: 'search', output: 'Found it' },
      },
    });

    expect(screen.getByText('Found it')).toBeInTheDocument();
    expect(screen.getByText('search')).toBeInTheDocument();
  });

  test('drops events that belong to a different chat session', async () => {
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: { execution_id: 'exec-b', session_id: 'other-session', step: { step: 1, thought: 'Not mine' } },
    });
    await waitFor(() => expect(screen.getByText(/No execution steps yet/)).toBeInTheDocument());
    expect(screen.queryByText('Not mine')).not.toBeInTheDocument();
  });

  test('groups steps by execution id and archives the earlier run', () => {
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({
      type: 'agent_step_update',
      data: { execution_id: 'exec-1', step: { step: 1, thought: 'First run step' } },
    });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('First run step')).toBeInTheDocument();

    // a new execution id starts a fresh current run; the old one is archived
    wsMock().emit({
      type: 'agent_step_update',
      data: { execution_id: 'exec-2', step: { step: 1, thought: 'Second run step' } },
    });
    rerender(<AgentWorkspace sessionId={null} />);
    expect(screen.getByText('Second run step')).toBeInTheDocument();
    expect(screen.queryByText('First run step')).not.toBeInTheDocument(); // collapsed
    expect(screen.getByText('Previous runs (1)')).toBeInTheDocument();
    expect(screen.getByText(/exec-1/)).toBeInTheDocument();
  });

  test('run lifecycle status events fire activity and settled callbacks', () => {
    const onAgentActivity = jest.fn();
    const onRunSettled = jest.fn();
    const { rerender } = renderWithProviders(
      <AgentWorkspace sessionId={null} onAgentActivity={onAgentActivity} onRunSettled={onRunSettled} />
    );

    wsMock().emit({
      type: 'agent_status_change',
      data: { status: 'running', execution_id: 'exec-7', agent_id: 'atom_main' },
    });
    rerender(
      <AgentWorkspace sessionId={null} onAgentActivity={onAgentActivity} onRunSettled={onRunSettled} />
    );
    expect(onAgentActivity).toHaveBeenCalledWith('run_start');

    wsMock().emit({
      type: 'agent_status_change',
      data: { status: 'success', execution_id: 'exec-7' },
    });
    rerender(
      <AgentWorkspace sessionId={null} onAgentActivity={onAgentActivity} onRunSettled={onRunSettled} />
    );
    expect(onRunSettled).toHaveBeenCalledTimes(1);
  });

  test('history restore merges persisted runs into the timeline', async () => {
    mockFetchSessionTrace.mockResolvedValue({
      runs: [
        {
          execution_id: 'hist-1',
          agent_id: 'atom_main',
          status: 'completed',
          input_summary: 'older task',
          started_at: '2026-08-28T09:00:00Z',
          steps: [
            { step_number: 1, thought: 'older thought', observation: 'older result' },
          ],
        },
        {
          execution_id: 'hist-2',
          agent_id: 'atom_main',
          status: 'completed',
          input_summary: 'past task',
          started_at: '2026-08-28T10:00:00Z',
          steps: [
            { step_number: 1, thought: 'old thought', observation: 'old result', feedback_score: -1 },
          ],
        },
      ],
      session_id: 's1',
    });
    renderWithProviders(<AgentWorkspace sessionId="s1" />);

    // newest persisted run is the current run
    await waitFor(() => expect(screen.getByText('old thought')).toBeInTheDocument());
    expect(screen.getByText(/hist-2/)).toBeInTheDocument();
    expect(screen.getByText('Previous runs (1)')).toBeInTheDocument();
    // persisted thumbs-down feedback is restored on the step
    expect(screen.getByLabelText('Thumbs down').className).toContain('text-red-400');
    expect(mockFetchSessionTrace).toHaveBeenCalledWith('s1');

    // expand the archived run to inspect its trace
    fireEvent.click(screen.getByText(/hist-1/));
    expect(screen.getByText('older thought')).toBeInTheDocument();
  });

  test('step feedback posts through the trace API with run linkage', async () => {
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        execution_id: 'exec-fb', agent_id: 'atom_main', session_id: 's1',
        step: { step: 2, thought: 'Plan', action: 'query', observation: 'rows' },
      },
    });

    fireEvent.click(screen.getByLabelText('Thumbs up'));
    await waitFor(() =>
      expect(mockSubmitStepFeedback).toHaveBeenCalledWith(
        expect.objectContaining({
          agentId: 'atom_main',
          runId: 'exec-fb',
          executionId: 'exec-fb',
          stepNumber: 2,
          feedbackType: 'thumbs_up',
        })
      )
    );
  });

  // ── F2/F3: correction request + honest verification surfaces ───────────
  test('report problem form is prefilled and records a REQUEST, not a repair', async () => {
    mockSubmitStepFeedback.mockResolvedValue({
      id: 'fb-1',
      feedback_id: 'fb-1',
      correction_status: 'recorded',
      correction_audit_id: 'aud-1',
      applied: false,
      verified: false,
    });
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        execution_id: 'exec-corr', agent_id: 'atom_main', session_id: 's1',
        step: {
          step: 3,
          thought: 'Send the report',
          action: 'send_email',
          observation: 'Sent to wrong recipient',
          verified: 'unverified',
          verification_evidence: 'provider receipt: message-id 123',
        },
      },
    });

    // Verification is explicit, not hidden behind a generic success.
    expect(await screen.findByTestId('step-unverified')).toBeInTheDocument();
    expect(screen.getByTestId('step-verification-evidence')).toHaveTextContent(
      'provider receipt: message-id 123'
    );

    fireEvent.click(screen.getByLabelText('Report a problem'));
    const form = await screen.findByTestId('step-report-form');
    expect(form).toHaveTextContent('Step 3');
    expect(form).toHaveTextContent('send_email');
    // The task context is prefilled — only the reason is asked for.
    expect(screen.getByTestId('step-report-reason')).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('step-report-detail'), {
      target: { value: 'wrong recipient' },
    });
    fireEvent.click(screen.getByTestId('step-report-submit'));

    await waitFor(() =>
      expect(mockSubmitStepFeedback).toHaveBeenCalledWith(
        expect.objectContaining({
          agentId: 'atom_main',
          runId: 'exec-corr',
          executionId: 'exec-corr',
          stepNumber: 3,
          subjectStepNumber: 3,
          correctionRequested: true,
          correctionReason: 'Wrong action taken',
          feedbackType: 'thumbs_down',
        })
      )
    );
    expect(await screen.findByTestId('step-report-result')).toHaveTextContent(
      'Nothing was applied or verified.'
    );
  });

  test('report problem shows honest unsupported status for an unowned run', async () => {
    mockSubmitStepFeedback.mockRejectedValue({ response: { status: 404 } });
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        execution_id: 'exec-foreign', agent_id: 'atom_main', session_id: 's1',
        step: { step: 1, thought: 'Work', action: 'read', observation: 'ok' },
      },
    });

    fireEvent.click(screen.getByLabelText('Report a problem'));
    fireEvent.click(await screen.findByTestId('step-report-submit'));

    expect(await screen.findByTestId('step-report-result')).toHaveTextContent(
      'not in your authorized audit scope'
    );
  });

  test('report problem refuses a live (unpersisted) step without faking a link', async () => {
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        step: { step: 1, thought: 'Streaming', action: 'read', observation: 'ok' },
      },
    });

    fireEvent.click(screen.getByLabelText('Report a problem'));
    fireEvent.click(await screen.findByTestId('step-report-submit'));

    expect(await screen.findByTestId('step-report-result')).toHaveTextContent(
      'not stored in a durable run yet'
    );
    expect(mockSubmitStepFeedback).not.toHaveBeenCalled();
  });

  test('report problem does not hide an audit-link write failure', async () => {
    mockSubmitStepFeedback.mockResolvedValue({
      id: 'fb-2',
      feedback_id: 'fb-2',
      correction_status: 'feedback_recorded_audit_unavailable',
      correction_audit_id: null,
      applied: false,
      verified: false,
    });
    renderWithProviders(<AgentWorkspace sessionId="s1" />);
    wsMock().emit({
      type: 'agent_step_update',
      data: {
        execution_id: 'exec-linkfail', agent_id: 'atom_main', session_id: 's1',
        step: { step: 1, thought: 'Work', action: 'read', observation: 'ok' },
      },
    });

    fireEvent.click(screen.getByLabelText('Report a problem'));
    fireEvent.click(await screen.findByTestId('step-report-submit'));

    expect(await screen.findByTestId('step-report-result')).toHaveTextContent(
      'audit link could not be recorded'
    );
  });

  test('collapsed rail renders, badges unread steps, and expands on click', () => {
    const onToggleCollapsed = jest.fn();
    const { rerender } = renderWithProviders(
      <AgentWorkspace sessionId="s1" collapsed onToggleCollapsed={onToggleCollapsed} />
    );
    // A step arrives while the rail is collapsed.
    wsMock().emit({
      type: 'agent_step_update',
      data: { execution_id: 'exec-r', step: { step: 1, thought: 'rail step' } },
    });

    expect(screen.getByTestId('workspace-rail')).toBeInTheDocument();
    expect(screen.getByLabelText('1 unread steps')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Expand agent workspace'));
    expect(onToggleCollapsed).toHaveBeenCalledTimes(1);

    // expanded → rail disappears, unread resets
    rerender(<AgentWorkspace sessionId={null} collapsed={false} onToggleCollapsed={onToggleCollapsed} />);
    expect(screen.queryByTestId('workspace-rail')).not.toBeInTheDocument();
  });

  test('auto-hide preference toggle renders and calls back', () => {
    const onAutoHideToggle = jest.fn();
    const { rerender } = renderWithProviders(
      <AgentWorkspace sessionId={null} autoHide onAutoHideToggle={onAutoHideToggle} />
    );
    expect(screen.getByLabelText('Toggle auto-hide')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Toggle auto-hide'));
    expect(onAutoHideToggle).toHaveBeenCalledWith(false);

    rerender(<AgentWorkspace sessionId={null} autoHide={false} onAutoHideToggle={onAutoHideToggle} />);
    expect(screen.getByLabelText('Toggle auto-hide').className).not.toContain('text-indigo-400');
  });

  test('manual collapse button in the header collapses the panel', () => {
    const onToggleCollapsed = jest.fn();
    renderWithProviders(
      <AgentWorkspace sessionId={null} onToggleCollapsed={onToggleCollapsed} />
    );
    fireEvent.click(screen.getByLabelText('Collapse workspace'));
    expect(onToggleCollapsed).toHaveBeenCalledTimes(1);
  });
});

describe('AgentWorkspace structured action payloads', () => {
  beforeEach(() => {
    mockWsState = { lastMessage: null, isConnected: false };
  });

  test('renders a structured {tool, params} action without crashing', () => {
    // Regression: the backend emits action as a structured object
    // ({tool, params}); rendering it as a React child threw
    // "Objects are not valid as a React child" on every chat turn.
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        step: {
          step: 1,
          thought: 'Planning the send',
          action: { tool: 'canvas_action_planner', params: { action: 'send_email' } },
          action_input: { action: 'send_email', to: ['a@b.com'] },
          observation: 'Planned send_email to a@b.com',
        },
      },
    };

    expect(() => renderWithProviders(<AgentWorkspace sessionId={null} />)).not.toThrow();

    expect(screen.getByText('Step 1')).toBeInTheDocument();
    // The badge shows the tool NAME, not [object Object]
    expect(screen.getByText('canvas_action_planner')).toBeInTheDocument();
    // The params object is stringified into the input line (not [object Object])
    expect(screen.getByText(/\{"action":"send_email","to":\["a@b.com"\]\}/)).toBeInTheDocument();
    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
  });

  // ── maturity_update: live learning/maturity surface ────────────────────
  test('maturity_update renders tier + confidence after a step named the agent', () => {
    // The strip keys off the ACTIVE agent — establish it via a step event.
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        agent_id: 'agent-1',
        step: { step: 1, thought: 'Working' },
      },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({
      type: 'maturity_update',
      data: {
        agent_id: 'agent-1',
        confidence: 0.62,
        previous_confidence: 0.57,
        tier: 'intern',
        previous_tier: 'student',
        transition: true,
        source: 'feedback',
      },
    });
    rerender(<AgentWorkspace sessionId={null} />);

    const strip = screen.getByTestId('maturity-strip');
    expect(strip.textContent).toContain('intern');
    expect(strip.textContent).toContain('62%');
    expect(strip.textContent).toContain('promoted: student → intern');
  });

  test('confidence-only maturity_update shows the bar without a promotion line', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        agent_id: 'agent-2',
        step: { step: 1, thought: 'Working' },
      },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({
      type: 'maturity_update',
      data: { agent_id: 'agent-2', confidence: 0.51, tier: 'intern', source: 'outcome' },
    });
    rerender(<AgentWorkspace sessionId={null} />);

    const strip = screen.getByTestId('maturity-strip');
    expect(strip.textContent).toContain('51%');
    expect(screen.queryByTestId('maturity-transition')).not.toBeInTheDocument();
  });

  test('maturity_update for a different agent does not hijack the strip', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        agent_id: 'agent-1',
        step: { step: 1, thought: 'Working' },
      },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({
      type: 'maturity_update',
      data: { agent_id: 'agent-other', confidence: 0.9, tier: 'autonomous', transition: true },
    });
    rerender(<AgentWorkspace sessionId={null} />);

    expect(screen.queryByTestId('maturity-strip')).not.toBeInTheDocument();
  });

  test('maturity_update without a numeric confidence is ignored', () => {
    mockWsState = {
      isConnected: false,
      lastMessage: {
        type: 'agent_step_update',
        agent_id: 'agent-1',
        step: { step: 1, thought: 'Working' },
      },
    };
    const { rerender } = renderWithProviders(<AgentWorkspace sessionId={null} />);

    wsMock().emit({
      type: 'maturity_update',
      data: { agent_id: 'agent-1', confidence: null, tier: 'intern' },
    });
    rerender(<AgentWorkspace sessionId={null} />);

    expect(screen.queryByTestId('maturity-strip')).not.toBeInTheDocument();
  });
});
