/**
 * TrainingPanel tests (canvas training surface)
 *
 * Mocks lib/maturity-api + api-client and verifies the in-canvas supervisor
 * journey contract: context-driven rendering (agent card, evidence, lesson
 * editor), teach, suggested task (training-chat convention), evidence-gated
 * completion, pending-proposal approval, graduation promote, and the
 * non-supervisor / no-agent degraded states.
 */

import React from 'react';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockApi = {
  getCanvasTrainingContext: jest.fn(),
  getAgentGraduationProgress: jest.fn(),
  getGraduationReadiness: jest.fn(),
  getTeachingHistory: jest.fn(),
  listTrainingProposals: jest.fn(),
  requestQualificationReview: jest.fn(),
  fetchSelfDirectedProgress: jest.fn(),
  teachAgent: jest.fn(),
  updateTrainingGuidance: jest.fn(),
  appendTrainingTask: jest.fn(),
  updateTeachingPoint: jest.fn(),
  deleteTeachingPoint: jest.fn(),
  completeTrainingSession: jest.fn(),
  approveTrainingProposal: jest.fn(),
  rejectTrainingProposal: jest.fn(),
  promoteAgent: jest.fn(),
  isQualificationReviewPending: (assessment: any) => Boolean(
    assessment?.review_action_id
  ) && assessment?.allowed !== true && (
    assessment?.state === 'unresolved_missing'
    || assessment?.state === 'unresolved_failed'
  ),
  qualificationStateLabel: (state: string) => ({
    valid: 'Qualified',
    unresolved_missing: 'Review needed',
    unresolved_failed: 'Review did not pass',
    unresolved_stale: 'Review needs refresh',
    unresolved_scope: 'Review scope changed',
    legacy_unassessed: 'Owner exception (unassessed)',
    manual_override: 'Owner override (unassessed)',
    system_exempt: 'System exception (unassessed)',
    configuration_required: 'Configuration required',
    not_required: 'Not required',
    unknown: 'Status unavailable',
  } as Record<string, string>)[state] || state,
};

jest.mock('@/lib/maturity-api', () => ({
  __esModule: true,
  ...mockApi,
}));

const mockPost = jest.fn();

jest.mock('@/lib/api-client', () => ({
  __esModule: true,
  apiClient: {
    post: (...args: unknown[]) => mockPost(...args),
  },
}));

const mockPlaybookApi = {
  listPlaybooks: jest.fn(),
  createPlaybook: jest.fn(),
  updatePlaybook: jest.fn(),
  approvePlaybook: jest.fn(),
  retirePlaybook: jest.fn(),
};

jest.mock('@/lib/playbook-api', () => ({
  __esModule: true,
  ...mockPlaybookApi,
}));

jest.mock('@/lib/identity', () => ({
  __esModule: true,
  getCurrentUserId: () => 'user-1',
}));

import { TrainingPanel } from '../TrainingPanel';

const EVIDENCE_OK = {
  episodes: 3,
  successes: 3,
  success_ratio: 1,
  window_started_at: null,
  required_episodes: 3,
};

const EVIDENCE_LOW = { ...EVIDENCE_OK, episodes: 1, successes: 1, success_ratio: 1 };

function makeContext(overrides: Record<string, unknown> = {}) {
  return {
    canvas_id: 'cv-1',
    agent: {
      id: 'agent-1',
      name: 'Hire One',
      tier: 'student',
      confidence: 0.3,
      domain: 'email',
    },
    linked_session: {
      id: 'sess-1',
      agent_id: 'agent-1',
      status: 'in_progress',
      started_at: null,
      completed_at: null,
      lesson_plan: { objective: 'Triage inbox', tasks: ['Read the inbox'] },
      supervisor_note: null,
      canvas_id: 'cv-1',
      promoted_to_intern: false,
      performance_score: null,
      evidence: EVIDENCE_OK,
    },
    pending_proposal: null,
    viewer_is_supervisor: true,
    ...overrides,
  };
}

beforeEach(() => {
  jest.resetAllMocks();
  mockPlaybookApi.listPlaybooks.mockResolvedValue([]);
  mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext());
  mockApi.listTrainingProposals.mockResolvedValue([]);
  mockApi.getAgentGraduationProgress.mockResolvedValue({
    current_tier: 'student',
    next_tier: 'intern',
    episode_count: 4,
    next_threshold_episodes: 10,
  });
  mockApi.fetchSelfDirectedProgress.mockRejectedValue(
    new Error('no self-directed progress')
  );
  mockApi.getGraduationReadiness.mockResolvedValue({
    ready: false,
    score: 41,
    gaps: ['needs more clean runs'],
    recommendation: 'Keep training',
    assessment: { allowed: true, required: true, state: 'valid' },
  });
  mockPost.mockResolvedValue({ data: { success: true, message: 'on it' } });
});

describe('TrainingPanel', () => {
  test('renders agent card, progress, evidence, and lesson editor for a supervisor', async () => {
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire One')
    );
    expect(screen.getByTestId('training-tier-badge')).toHaveTextContent('student');
    expect(screen.getByTestId('training-progress')).toHaveTextContent('4/10');
    expect(screen.getByTestId('session-evidence-counter')).toHaveTextContent('3');
    expect(screen.getByTestId('lesson-objective-input')).toHaveValue('Triage inbox');
    expect(screen.getByTestId('canvas-complete-training-form')).toBeInTheDocument();
    expect(screen.getByTestId('teach-section')).toBeInTheDocument();
    expect(screen.getByTestId('graduation-section')).toBeInTheDocument();
    expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledWith('cv-1', undefined);
  });

  test.each(['ok', 'skipped'])(
    'payment policy changes wait for review and send the format spec (%s)',
    async (status) => {
      const lesson = 'Approve parts invoices under the payment policy';
      mockApi.teachAgent.mockImplementation(
        async (_agentId, _lesson, _opts, _canvasId, opts) => ({
          status,
          format_spec: opts?.formatSpec,
        })
      );
      render(<TrainingPanel canvasId="cv-1" />);
      await waitFor(() => screen.getByTestId('teach-lesson-input'));

      fireEvent.click(screen.getByTestId('teach-applies-document'));
      fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
      fireEvent.change(screen.getByTestId('payment-policy-method'), {
        target: { value: 'credit_card' },
      });
      fireEvent.change(screen.getByTestId('payment-policy-currency'), {
        target: { value: 'CAD' },
      });
      fireEvent.change(screen.getByTestId('payment-policy-categories'), {
        target: { value: 'parts' },
      });
      fireEvent.change(screen.getByTestId('payment-policy-max-total'), {
        target: { value: '3000' },
      });
      fireEvent.change(screen.getByTestId('payment-policy-fee-threshold'), {
        target: { value: '1000' },
      });
      fireEvent.change(screen.getByTestId('payment-policy-fee-rate'), {
        target: { value: '2.4' },
      });
      fireEvent.change(screen.getByTestId('teach-lesson-input'), {
        target: { value: lesson },
      });
      fireEvent.click(screen.getByTestId('teach-submit'));

      await waitFor(() =>
        expect(screen.getByTestId('payment-policy-confirm')).toBeInTheDocument()
      );
      expect(mockApi.teachAgent).not.toHaveBeenCalled();

      fireEvent.click(screen.getByTestId('payment-policy-confirm'));

      await waitFor(() => expect(mockApi.teachAgent).toHaveBeenCalledTimes(1));
      const opts = mockApi.teachAgent.mock.calls[0][4];
      expect(opts?.formatSpec?.payment_policies?.credit_card).toEqual(
        expect.objectContaining({ fee_rate: '0.024', fee_from: '1000' })
      );
      if (status === 'ok') {
        await waitFor(() =>
          expect(screen.getByTestId('teach-lesson-input')).toHaveValue('')
        );
      } else {
        await waitFor(() =>
          expect(screen.getByTestId('teach-lesson-input')).toHaveValue(lesson)
        );
      }
    }
  );

  test('teach sends the lesson through the learning channel', async () => {
    mockApi.teachAgent.mockResolvedValue({ status: 'ok' });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('teach-lesson-input'));

    fireEvent.change(screen.getByTestId('teach-lesson-input'), {
      target: { value: 'Always cc the team lead on replies' },
    });
    fireEvent.click(screen.getByTestId('teach-submit'));

    await waitFor(() =>
      expect(mockApi.teachAgent).toHaveBeenCalledWith(
        'agent-1',
        'Always cc the team lead on replies',
        undefined,
        'cv-1',
        { asPlaybook: false, playbookCanvasType: undefined }
      )
    );
    await waitFor(() =>
      expect(screen.getByText(/confidence grew/)).toBeInTheDocument()
    );
  });

  test('teach with the playbook toggle ALSO drafts a playbook (P2)', async () => {
    mockApi.teachAgent.mockResolvedValue({ status: 'ok', playbook_id: 'pb-9' });
    render(<TrainingPanel canvasId="cv-1" canvasType="email" />);
    await waitFor(() => screen.getByTestId('teach-lesson-input'));

    fireEvent.change(screen.getByTestId('teach-lesson-input'), {
      target: { value: 'Always ask for the ROI table before quoting a price.' },
    });
    fireEvent.click(screen.getByLabelText('Save as playbook draft'));
    expect(screen.getByTestId('teach-as-playbook-canvas-type')).toHaveTextContent('email');
    fireEvent.click(screen.getByTestId('teach-submit'));

    await waitFor(() =>
      expect(mockApi.teachAgent).toHaveBeenCalledWith(
        'agent-1',
        'Always ask for the ROI table before quoting a price.',
        undefined,
        'cv-1',
        { asPlaybook: true, playbookCanvasType: 'email' }
      )
    );
    await waitFor(() =>
      expect(screen.getByText(/playbook draft created below/)).toBeInTheDocument()
    );
  });

  // Regression: the notice alone is not the journey — Journey A step 3 says
  // the draft APPEARS in the Playbooks ▸ Drafts queue below. PlaybookSection
  // self-fetches on mount only, so the teach handler must explicitly tell it
  // to reload; otherwise the UI keeps showing the stale empty queue (the
  // "Save as playbook did nothing" report).
  test('teach-as-playbook reloads the Playbooks queue and shows the new draft', async () => {
    const draft = {
      id: 'pb-9',
      name: 'Always ask for the ROI table',
      description: 'Captured from /teach (agent=agent-1)',
      trigger_canvas_type: 'email',
      trigger_keywords: [],
      steps: ['Always ask for the ROI table'],
      template_questions: [],
      source: 'taught' as const,
      approval_state: 'draft' as const,
      version: 1,
    };
    mockApi.teachAgent.mockResolvedValue({ status: 'ok', playbook_id: 'pb-9' });
    // Call 1: mount → empty queue. Call 2: post-teach reload → the draft.
    mockPlaybookApi.listPlaybooks
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([draft]);

    render(<TrainingPanel canvasId="cv-1" canvasType="email" />);
    await waitFor(() => screen.getByTestId('teach-lesson-input'));
    await waitFor(() => expect(screen.getByTestId('playbook-empty')).toBeInTheDocument());

    fireEvent.change(screen.getByTestId('teach-lesson-input'), {
      target: { value: 'Always ask for the ROI table' },
    });
    fireEvent.click(screen.getByLabelText('Save as playbook draft'));
    fireEvent.click(screen.getByTestId('teach-submit'));

    await waitFor(() => expect(mockPlaybookApi.listPlaybooks).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.getByTestId('playbook-name')).toHaveTextContent('Always ask for the ROI table')
    );
  });

  test('suggested task goes to the training chat and lands in the lesson plan', async () => {
    mockApi.appendTrainingTask.mockResolvedValue({
      success: true,
      lesson_plan: { tasks: ['Read the inbox', 'Supervisor task: Triage today’s inbox'] },
    });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('suggest-task-input'));

    fireEvent.change(screen.getByTestId('suggest-task-input'), {
      target: { value: 'Triage today’s inbox' },
    });
    fireEvent.click(screen.getByTestId('suggest-task-send'));

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
      '/api/chat/message',
      expect.objectContaining({
        message: 'Supervisor task: Triage today’s inbox',
        session_id: 'training-chat-sess-1',
        agent_id: 'agent-1',
        user_id: 'user-1',
      }),
      // Agent-loop calls take minutes, not the 10s axios default — the
      // per-request override from the timeout fix.
      { timeout: 120000, retry: false }
    ));
    await waitFor(() =>
      expect(mockApi.appendTrainingTask).toHaveBeenCalledWith(
        'sess-1',
        'Supervisor task: Triage today’s inbox',
        expect.stringContaining('Triage today’s inbox')
      )
    );
  });

  test('suggested task stays in the draft when the lesson append fails after delivery', async () => {
    mockApi.appendTrainingTask.mockRejectedValue(new Error('append failed'));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('suggest-task-input'));

    fireEvent.change(screen.getByTestId('lesson-tasks-input'), {
      target: { value: 'Read the inbox\nUnsaved lesson edit' },
    });
    fireEvent.change(screen.getByTestId('suggest-task-input'), {
      target: { value: 'Triage today’s inbox' },
    });
    fireEvent.click(screen.getByTestId('suggest-task-send'));

    await waitFor(() => expect(screen.getByTestId('suggest-task-input')).toHaveValue(''));
    await waitFor(() =>
      expect(screen.getByTestId('lesson-tasks-input')).toHaveValue(
        'Read the inbox\nUnsaved lesson edit\nSupervisor task: Triage today’s inbox'
      )
    );
    await waitFor(() =>
      expect(
        screen.getByText(/Task sent to .* but it was not saved to the lesson plan/i)
      ).toBeInTheDocument()
    );

    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockApi.appendTrainingTask).toHaveBeenCalledTimes(1);
  });

  test('a rejected task response keeps the typed task and does not append', async () => {
    mockPost.mockResolvedValueOnce({ status: 200, data: { success: false } });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('suggest-task-input'));

    fireEvent.change(screen.getByTestId('suggest-task-input'), {
      target: { value: 'Triage today’s inbox' },
    });
    fireEvent.click(screen.getByTestId('suggest-task-send'));

    await waitFor(() =>
      expect(screen.getByText(/Task send failed/i)).toBeInTheDocument()
    );
    expect(screen.getByTestId('suggest-task-input')).toHaveValue('Triage today’s inbox');
    expect(screen.getByTestId('lesson-tasks-input')).toHaveValue('Read the inbox');
    expect(mockApi.appendTrainingTask).not.toHaveBeenCalled();
  });

  test('supervisor feedback expands from the completed summary', async () => {
    const feedback = 'Strong triage.\nThiswordisverylongandshouldwrapinsidethepanelwithoutoverflowing.';
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({
        linked_session: {
          ...makeContext().linked_session!,
          status: 'completed',
          supervisor_feedback: feedback,
        },
      })
    );
    render(<TrainingPanel canvasId="cv-1" />);

    const summary = await screen.findByText('Supervisor feedback');
    const details = summary.closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');

    summary.click();
    expect(details).toHaveAttribute('open');

    const feedbackText = screen.getByTestId('supervisor-feedback-text');
    expect(feedbackText.textContent).toBe(feedback);
    expect(feedbackText.className).toContain('whitespace-pre-wrap');
    expect(feedbackText.className).toContain('break-words');
  });

  test('non-supervisor does not see supervisor feedback', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({
        viewer_is_supervisor: false,
        linked_session: {
          ...makeContext().linked_session!,
          status: 'completed',
          supervisor_feedback: 'Private supervisor note.',
        },
      })
    );
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() => screen.getByTestId('training-agent-name'));
    expect(screen.queryByTestId('supervisor-feedback')).not.toBeInTheDocument();
    expect(screen.queryByText('Supervisor feedback')).not.toBeInTheDocument();
    expect(screen.queryByText(/Private supervisor note/)).not.toBeInTheDocument();
  });

  test('completion is gated on recorded evidence', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({
        linked_session: { ...makeContext().linked_session!, evidence: EVIDENCE_LOW },
      })
    );
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() => screen.getByTestId('complete-session-button'));
    expect(screen.getByTestId('complete-session-button')).toBeDisabled();
    expect(mockApi.completeTrainingSession).not.toHaveBeenCalled();
  });

  test('completing the session surfaces the promotion result', async () => {
    mockApi.completeTrainingSession.mockResolvedValue({
      session_id: 'sess-1',
      promoted_to_intern: true,
      confidence_boost: 0.2,
      new_confidence: 0.5,
    });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('complete-session-button'));
    await waitFor(() =>
      expect(screen.getByTestId('complete-session-button')).not.toBeDisabled()
    );

    fireEvent.change(screen.getByTestId('complete-feedback-input'), {
      target: { value: 'Solid supervised pass' },
    });
    fireEvent.change(screen.getByTestId('complete-capabilities-input'), {
      target: { value: 'email triage, calendar' },
    });
    fireEvent.click(screen.getByTestId('complete-session-button'));

    await waitFor(() =>
      expect(mockApi.completeTrainingSession).toHaveBeenCalledWith('sess-1', {
        performance_score: 0.8,
        supervisor_feedback: 'Solid supervised pass',
        capabilities_developed: ['email triage', 'calendar'],
      })
    );
    await waitFor(() =>
      expect(screen.getByText(/promoted to INTERN/)).toBeInTheDocument()
    );
  });

  test('pending proposal can be approved without leaving the canvas', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ linked_session: null, pending_proposal: {
        id: 'prop-1',
        agent_id: 'agent-1',
        agent_name: 'Hire One',
        title: 'Training: email triage',
        description: null,
        status: 'pending_approval',
        capability_gaps: ['email'],
        learning_objectives: [],
        estimated_duration_hours: 4,
        created_at: null,
        approved_by: null,
        approved_at: null,
      } })
    );
    mockApi.approveTrainingProposal.mockResolvedValue({ session_id: 'sess-2', proposal_id: 'prop-1' });
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() => screen.getByTestId('pending-proposal-card'));
    fireEvent.click(screen.getByTestId('approve-proposal'));

    await waitFor(() =>
      expect(mockApi.approveTrainingProposal).toHaveBeenCalledWith('prop-1')
    );
    await waitFor(() => expect(screen.getByText(/Training approved/)).toBeInTheDocument());
  });

  test('qualification does not enable promotion when experience is insufficient', async () => {
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByText(/needs more clean runs/)).toBeInTheDocument();
    const button = screen.getByTestId('promote-agent-button');
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(confirm).not.toHaveBeenCalled();
    expect(mockApi.promoteAgent).not.toHaveBeenCalled();
  });

  test('promote asks for confirmation and calls the graduation endpoint', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true);
    mockApi.getGraduationReadiness.mockResolvedValue({
      ready: true, score: 90, gaps: [],
      assessment: { allowed: true, required: true, state: 'valid' },
    });
    mockApi.promoteAgent.mockResolvedValue({ agent_id: 'agent-1', new_maturity: 'intern', promoted: true });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('promote-agent-button'));

    expect(await screen.findByTestId('readiness-score')).toHaveTextContent('90/100');
    await waitFor(() =>
      expect(screen.getByTestId('promote-agent-button')).not.toBeDisabled()
    );
    fireEvent.click(screen.getByTestId('promote-agent-button'));

    await waitFor(() =>
      expect(mockApi.promoteAgent).toHaveBeenCalledWith('agent-1', 'intern')
    );
    await waitFor(() =>
      expect(screen.getByText(/graduated to INTERN/)).toBeInTheDocument()
    );
  });

  test('an unconfirmed promotion shows the next action without a graduation notice', async () => {
    jest.spyOn(window, 'confirm').mockReturnValue(true);
    let resolveReadiness: (value: unknown) => void = () => {};
    mockApi.getGraduationReadiness.mockReturnValue(new Promise((resolve) => {
      resolveReadiness = resolve;
    }));
    mockApi.promoteAgent.mockRejectedValue(new Error(
      'Promotion could not be confirmed. Refresh the agent status; do not repeat the request.'
    ));
    render(<TrainingPanel canvasId="cv-1" />);

    // Initial unknown readiness is not an actionable promotion.
    const initialButton = await screen.findByTestId('promote-agent-button');
    expect(initialButton).toBeDisabled();
    fireEvent.click(initialButton);
    expect(mockApi.promoteAgent).not.toHaveBeenCalled();

    await act(async () => {
      resolveReadiness({
        ready: true,
        score: 90,
        gaps: [],
        assessment: { allowed: true, required: true, state: 'valid' },
      });
    });
    await waitFor(() =>
      expect(screen.getByTestId('promote-agent-button')).not.toBeDisabled()
    );
    fireEvent.click(screen.getByTestId('promote-agent-button'));
    await waitFor(() => expect(screen.getByText(/Promotion could not be confirmed/)).toBeInTheDocument());
    expect(screen.queryByText(/graduated to INTERN/)).not.toBeInTheDocument();
    expect(mockApi.promoteAgent).toHaveBeenCalledTimes(1);
  });

  test('non-supervisor viewers get teach + progress only', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ viewer_is_supervisor: false })
    );
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() => screen.getByTestId('training-agent-name'));
    expect(screen.getByTestId('teach-section')).toBeInTheDocument();
    expect(screen.queryByTestId('canvas-complete-training-form')).not.toBeInTheDocument();
    expect(screen.queryByTestId('graduation-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('lesson-save')).not.toBeInTheDocument();
    // The lesson is still visible read-only.
    expect(screen.getByText(/Triage inbox/)).toBeInTheDocument();
    expect(mockApi.getGraduationReadiness).not.toHaveBeenCalled();
  });

  test('canvas with no linked agent renders the empty state', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ agent: null, linked_session: null })
    );
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() => screen.getByTestId('training-no-agent'));
    expect(screen.queryByTestId('teach-section')).not.toBeInTheDocument();
  });
});

describe('TrainingPanel teaching points', () => {
  test('renders the journal: count, taught/observed badges, newest first', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [
        { id: 'log:1', source: 'observation', topic: 'human_correction', text: 'Supervisor fixed the greeting.', learned_at: '2026-08-31T09:00:00+00:00' },
        { id: 'log:0', source: 'teacher', topic: 'email tone', text: 'Keep refund emails short.', learned_at: '2026-08-30T10:00:00+00:00' },
      ],
    }));
    render(<TrainingPanel canvasId="cv-1" />);

    await waitFor(() =>
      expect(screen.getByTestId('teaching-points-section')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-points-count')).toHaveTextContent('2 recorded');
    const points = screen.getAllByTestId('teaching-point');
    expect(points).toHaveLength(2);
    expect(points[0]).toHaveTextContent('observed');
    expect(points[0]).toHaveTextContent('human_correction');
    expect(points[1]).toHaveTextContent('taught');
    expect(points[1]).toHaveTextContent('Keep refund emails short.');
  });

  test('teaching points show the canvas they were taught on', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [
        {
          id: 'log:0',
          source: 'teacher',
          topic: 'budget',
          text: 'Costs always go in row 3.',
          learned_at: '2026-09-01T10:00:00+00:00',
          canvas: { canvas_id: 'cv-9', name: 'Q3 Budget', canvas_type: 'sheet', label: 'Sheet' },
        },
        { id: 'log:1', source: 'observation', topic: 'human_correction', text: 'No canvas on this one.', learned_at: '2026-08-31T09:00:00+00:00' },
      ],
    }));
    render(<TrainingPanel canvasId="cv-1" />);

    const points = await waitFor(() => screen.getAllByTestId('teaching-point'));
    expect(points[0]).toHaveTextContent('canvas "Q3 Budget" (Sheet)');
    expect(screen.getAllByTestId('teaching-point-canvas')).toHaveLength(1);
  });

  test('teaching a lesson refreshes the journal so the new point shows', async () => {
    mockApi.getCanvasTrainingContext
      .mockResolvedValueOnce(makeContext())            // initial: no points yet
      .mockResolvedValue(makeContext({                 // after teach: point landed
        teaching_points: [
          { id: 'log:0', source: 'teacher', topic: 'general', text: 'Always cc the team lead on replies', learned_at: '2026-08-31T12:00:00+00:00' },
        ],
      }));
    mockApi.teachAgent.mockResolvedValue({ status: 'ok' });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('teach-lesson-input'));
    // The journal shell (and supervisor History control) is present even
    // before any current points exist; only the point card appears after teach.
    expect(screen.getByTestId('teaching-points-section')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-points-count')).toHaveTextContent('0 recorded');
    expect(screen.queryByTestId('teaching-point')).not.toBeInTheDocument();

    fireEvent.change(screen.getByTestId('teach-lesson-input'), {
      target: { value: 'Always cc the team lead on replies' },
    });
    fireEvent.click(screen.getByTestId('teach-submit'));

    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Always cc the team lead on replies')
    );
  });

  test('a context refresh does not clobber unsaved lesson-plan edits', async () => {
    mockApi.teachAgent.mockResolvedValue({ status: 'ok' });
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => screen.getByTestId('lesson-objective-input'));

    // Supervisor types an unsaved edit…
    fireEvent.change(screen.getByTestId('lesson-objective-input'), {
      target: { value: 'Rewritten objective (unsaved)' },
    });
    // …then teach fires a background load() of the SAME session.
    fireEvent.change(screen.getByTestId('teach-lesson-input'), {
      target: { value: 'A brand new lesson for the hire' },
    });
    fireEvent.click(screen.getByTestId('teach-submit'));

    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );
    expect(screen.getByTestId('lesson-objective-input')).toHaveValue('Rewritten objective (unsaved)');
  });
});


describe('TrainingPanel teaching point editing', () => {
  const POINTS = {
    teaching_points: [
      { id: 'log:1', source: 'observation', topic: 'human_correction', text: 'Supervisor fixed the greeting.', learned_at: '2026-08-31T09:00:00+00:00' },
      { id: 'log:0', source: 'teacher', topic: 'email tone', text: 'Keep refund emails short.', learned_at: '2026-08-30T10:00:00+00:00' },
    ],
  };

  async function renderWithPoints(overrides: Record<string, unknown> = {}) {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ ...POINTS, ...overrides })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(2));
  }

  it('warns before saving an edited formula, reloads revision 2, and shows the review note', async () => {
    const original = {
      id: 'tp-formula-1',
      source: 'teacher',
      topic: 'formula',
      text: 'Use SUM for totals.',
      learned_at: '2026-08-30T10:00:00+00:00',
      edited_at: null as string | null,
      reviewed_formula: true,
      revision: 1,
    };
    const edited = {
      ...original,
      text: 'Use SUMIF for refund totals.',
      edited_at: '2026-09-02T12:00:00+00:00',
      revision: 2,
    };
    let currentPoints = [original];
    mockApi.getCanvasTrainingContext.mockImplementation(() =>
      Promise.resolve(makeContext({ teaching_points: currentPoints }))
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teaching-point')).toBeInTheDocument());

    expect(within(screen.getByTestId('teaching-points-section')).getByText('Revision 1')).toBeInTheDocument();
    const initialDetails = screen.getByTestId('teaching-point-details');
    expect(within(initialDetails).getByText(/tp-formula-1/)).toBeInTheDocument();
    expect(screen.queryByText('This formula revision needs approval.')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(
      screen.getByText(
        'Saving this correction stops automatic reuse until a mentor approves the formula again.'
      )
    ).toBeInTheDocument();

    currentPoints = [edited];
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Use SUMIF for refund totals.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(
        screen.getByText(
          'Formula correction saved. A mentor must approve the formula again before reuse.'
        )
      ).toBeInTheDocument()
    );
    await waitFor(() => expect(within(screen.getByTestId('teaching-points-section')).getByText('Revision 2')).toBeInTheDocument());
    expect(screen.getByText('This formula revision needs approval.')).toBeInTheDocument();
    const reloadedDetails = screen.getByTestId('teaching-point-details');
    expect(within(reloadedDetails).getByText(/tp-formula-1/)).toBeInTheDocument();
    expect(within(reloadedDetails).getByText(/Corrected /)).toBeInTheDocument();
  });

  it('keeps the generic notice and lesson details for an ordinary legacy control', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({
        teaching_points: [
          {
            id: 'log:0',
            source: 'teacher',
            topic: 'email tone',
            text: 'Keep refund emails short.',
            learned_at: '2026-08-30T10:00:00+00:00',
          },
        ],
      })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teaching-point')).toBeInTheDocument());

    expect(screen.queryByText('Lesson details')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-details')).not.toBeInTheDocument();
    expect(screen.queryByText(/log:0/)).not.toBeInTheDocument();
    expect(screen.queryByText('This formula revision needs approval.')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(
      screen.queryByText(
        'Saving this correction stops automatic reuse until a mentor approves the formula again.'
      )
    ).not.toBeInTheDocument();

    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Keep refund emails very short.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(screen.getByText('Teaching point corrected.')).toBeInTheDocument()
    );
    expect(
      screen.queryByText(
        'Formula correction saved. A mentor must approve the formula again before reuse.'
      )
    ).not.toBeInTheDocument();
  });

  it('corrects a taught lesson in place and refreshes the journal', async () => {
    await renderWithPoints();

    // Newest first: index 1 is the teacher lesson.
    fireEvent.click(screen.getAllByTestId('teaching-point-edit')[1]);
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Always CC the team lead on refund emails.' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-topic-input'), {
      target: { value: 'refund policy' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0', {
        text: 'Always CC the team lead on refund emails.',
        topic: 'refund policy',
      })
    );
    // The journal re-reads so the card shows the corrected rule.
    await waitFor(() => expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2));
  });

  it('observed points edit text only — their type is the classification', async () => {
    await renderWithPoints();

    fireEvent.click(screen.getAllByTestId('teaching-point-edit')[0]);
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue('Supervisor fixed the greeting.');
    expect(screen.queryByTestId('teaching-point-topic-input')).not.toBeInTheDocument();

    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Corrected: greet the customer by name.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:1', {
        text: 'Corrected: greet the customer by name.',
      })
    );
  });

  it('cancel discards the draft without calling the API', async () => {
    await renderWithPoints();

    fireEvent.click(screen.getAllByTestId('teaching-point-edit')[1]);
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'throw this away' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-cancel'));

    expect(screen.queryByTestId('teaching-point-text-input')).not.toBeInTheDocument();
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
    expect(screen.getAllByTestId('teaching-point')[0]).toHaveTextContent('Supervisor fixed the greeting.');
  });

  it('a supervisor withdraws a point through inline confirmation, not window.confirm', async () => {
    const confirm = jest.fn(() => true);
    window.confirm = confirm;
    await renderWithPoints();

    const deleteButtons = screen.getAllByTestId('teaching-point-delete');
    fireEvent.click(deleteButtons[1]);
    // Opening the confirmation is not destructive by itself.
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-point-withdraw-panel')).toHaveTextContent(
      'Hire One stops using it from the next turn on.'
    );
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveAttribute('maxLength', '500');

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-cancel'));
    expect(screen.queryByTestId('teaching-point-withdraw-panel')).not.toBeInTheDocument();
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();

    // Cancel did not withdraw; reopening and confirming does.
    fireEvent.click(screen.getAllByTestId('teaching-point-delete')[1]);
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));

    await waitFor(() =>
      expect(mockApi.deleteTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0')
    );
    expect(confirm).not.toHaveBeenCalled();
    expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2);
  });

  it('passes optional correction reason and expected revision when available', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'tp-1',
        source: 'teacher',
        topic: 'email tone',
        text: 'Keep refund emails short.',
        learned_at: '2026-08-30T10:00:00+00:00',
        revision: 3,
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(screen.getByTestId('teaching-point-reason-input')).toHaveAttribute('maxLength', '500');
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Keep refund emails short and polite.' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-reason-input'), {
      target: { value: '  Tone was too abrupt  ' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-1', {
        text: 'Keep refund emails short and polite.',
        topic: 'email tone',
        reason: 'Tone was too abrupt',
        expected_revision: 3,
      })
    );
  });

  it('passes optional withdrawal reason and expected revision when available', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'tp-2',
        source: 'teacher',
        topic: 'email tone',
        text: 'Keep refund emails short.',
        learned_at: '2026-08-30T10:00:00+00:00',
        revision: 2,
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: '  Superseded by new policy  ' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));

    await waitFor(() =>
      expect(mockApi.deleteTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-2', {
        reason: 'Superseded by new policy',
        expected_revision: 2,
      })
    );
  });

  it('keeps the correction draft on a stale 409 and reopens only after the refreshed point loads', async () => {
    const original = {
      id: 'tp-stale',
      source: 'teacher',
      topic: 'email tone',
      text: 'Keep refund emails short.',
      learned_at: '2026-08-30T10:00:00+00:00',
      revision: 4,
    };
    const changed = {
      ...original,
      text: 'Keep refund emails brief and polite.',
      revision: 5,
    };
    mockApi.getCanvasTrainingContext
      .mockResolvedValueOnce(makeContext({ teaching_points: [original] }))
      .mockResolvedValue(makeContext({ teaching_points: [changed] }));
    mockApi.updateTeachingPoint.mockRejectedValue(
      Object.assign(new Error('Revision changed elsewhere'), { status: 409, stale: true })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Stale overwrite attempt.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(screen.getByText('Revision changed elsewhere')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-edit-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-editor')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue('Stale overwrite attempt.');
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );

    fireEvent.click(await screen.findByTestId('teaching-point-reopen'));
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Keep refund emails brief and polite.'
    );
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
  });

  it('keeps the withdrawal panel on a stale 409 and reopens only after the refreshed point loads', async () => {
    const original = {
      id: 'tp-stale-withdraw',
      source: 'teacher',
      topic: 'email tone',
      text: 'Keep refund emails short.',
      learned_at: '2026-08-30T10:00:00+00:00',
      revision: 4,
    };
    const changed = {
      ...original,
      text: 'Keep refund emails brief and polite.',
      revision: 5,
    };
    mockApi.getCanvasTrainingContext
      .mockResolvedValueOnce(makeContext({ teaching_points: [original] }))
      .mockResolvedValue(makeContext({ teaching_points: [changed] }));
    mockApi.deleteTeachingPoint.mockRejectedValue(
      Object.assign(new Error('This teaching point changed since it was loaded.'), { status: 409 })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: 'Reason for the stale withdrawal.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));

    await waitFor(() =>
      expect(screen.getByText('This teaching point changed since it was loaded.')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-withdraw-panel')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Reason for the stale withdrawal.'
    );
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );

    fireEvent.click(await screen.findByTestId('teaching-point-withdraw-reopen'));
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue('');
    expect(screen.queryByTestId('teaching-point-withdraw-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).not.toBeDisabled();
  });

  it('an employee may edit but never sees the delete control', async () => {
    await renderWithPoints({ viewer_is_supervisor: false });

    expect(screen.getAllByTestId('teaching-point-edit')).toHaveLength(2);
    expect(screen.queryAllByTestId('teaching-point-delete')).toHaveLength(0);
  });

  it('saves only changed format keys and lets the backend keep unknown settings', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'document style',
        text: 'Use Arial 11 for documents.',
        format_spec: {
          font_name: 'Arial',
          font_size: 11,
          heading_order: ['Summary', 'Details'],
          table_columns: ['Item', 'Amount'],
          greeting: 'Dear customer',
          signature: 'The team',
          subject_prefix: '[Invoice]',
          line_spacing: 1.5,
        },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(screen.getByTestId('teaching-point-font_name')).toHaveValue('Arial');
    expect(screen.getByTestId('teaching-point-font_size')).toHaveValue('11');
    expect(screen.getByTestId('teaching-point-heading_order')).toHaveValue('Summary, Details');

    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Use Georgia 14 for documents.' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-font_name'), {
      target: { value: 'Georgia' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-font_size'), {
      target: { value: '14' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-heading_order'), {
      target: { value: 'Details, Summary' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0', {
        text: 'Use Georgia 14 for documents.',
        topic: 'document style',
        format_spec: {
          font_name: 'Georgia',
          font_size: 14,
          heading_order: ['Details', 'Summary'],
        },
      })
    );
    // Unknown and untouched keys are not rewritten by the panel.
    const patch = mockApi.updateTeachingPoint.mock.calls[0][2];
    expect(patch.format_spec).not.toHaveProperty('line_spacing');
    expect(patch.format_spec).not.toHaveProperty('greeting');
    expect(patch.format_spec).not.toHaveProperty('table_columns');
  });

  it('document font-only points show only the fields they actually have', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'document style',
        text: 'Use Georgia 14 for documents.',
        format_spec: { font_name: 'Georgia', font_size: 14 },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(screen.getByTestId('teaching-point-format-editor')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-font_name')).toHaveValue('Georgia');
    expect(screen.getByTestId('teaching-point-font_size')).toHaveValue('14');
    // Email keys belong to a different output type and were never taught here.
    expect(screen.queryByTestId('teaching-point-greeting')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-signature')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-subject_prefix')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-heading_order')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-table_columns')).not.toBeInTheDocument();
  });

  it('context-only points have no format editor', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'sales context',
        text: 'Only apply this to sales work.',
        context: { business_category: 'sales' },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(screen.queryByTestId('teaching-point-format-editor')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-font_name')).not.toBeInTheDocument();
  });

  it('rejects a comma-only list change instead of saving an empty array', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'document style',
        text: 'Order the summary before details.',
        format_spec: { heading_order: ['Summary', 'Details'] },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-heading_order'), {
      target: { value: ',' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(/cannot be blank/);
  });

  it('rejects noninteger and out-of-range font sizes without saving', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'document style',
        text: 'Use Arial 11 for documents.',
        format_spec: { font_name: 'Arial', font_size: 11 },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    const size = screen.getByTestId('teaching-point-font_size');
    for (const invalid of ['7', '33', '11.5', 'abc']) {
      fireEvent.change(size, { target: { value: invalid } });
      fireEvent.click(screen.getByTestId('teaching-point-save'));
      expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
    }
    expect(screen.getByRole('alert')).toHaveTextContent(/between 8 and 32/);
  });

  it('accepts the inclusive font-size bounds', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'document style',
        text: 'Use Arial 11 for documents.',
        format_spec: { font_name: 'Arial', font_size: 11 },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-font_size'), {
      target: { value: '8' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0', {
        text: 'Use Arial 11 for documents.',
        topic: 'document style',
        format_spec: { font_size: 8 },
      })
    );
  });

  it('keeps the ordinary text-only payload when the format is untouched', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'log:0',
        source: 'teacher',
        topic: 'email tone',
        text: 'Keep refund emails short.',
        format_spec: {
          font_name: 'Arial',
          font_size: 11,
          heading_order: ['Summary', 'Details'],
        },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Keep refund emails short and clear.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0', {
        text: 'Keep refund emails short and clear.',
        topic: 'email tone',
      })
    );
  });

  it('does not leak format drafts across cancel or point switching', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [
        { id: 'log:1', source: 'teacher', topic: 'doc a', text: 'Doc A', format_spec: { font_name: 'Arial', font_size: 11 } },
        { id: 'log:0', source: 'teacher', topic: 'doc b', text: 'Doc B', format_spec: { font_name: 'Georgia', font_size: 14 } },
      ],
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(2));

    fireEvent.click(screen.getAllByTestId('teaching-point-edit')[0]);
    fireEvent.change(screen.getByTestId('teaching-point-font_name'), {
      target: { value: 'Leaked font' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-font_size'), {
      target: { value: '20' },
    });

    // Cancel clears the draft; reopening shows the stored values again.
    fireEvent.click(screen.getByTestId('teaching-point-cancel'));
    fireEvent.click(screen.getAllByTestId('teaching-point-edit')[0]);
    expect(screen.getByTestId('teaching-point-font_name')).toHaveValue('Arial');
    expect(screen.getByTestId('teaching-point-font_size')).toHaveValue('11');

    // Switching directly to another point rebuilds from that point, not the draft.
    fireEvent.change(screen.getByTestId('teaching-point-font_name'), {
      target: { value: 'Leaked again' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    expect(screen.getByTestId('teaching-point-font_name')).toHaveValue('Georgia');
    expect(screen.getByTestId('teaching-point-font_size')).toHaveValue('14');
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
  });
});


describe('TrainingPanel teaching point refresh conflicts', () => {
  const ORIGINAL_POINT = {
    id: 'tp-refresh-1',
    source: 'teacher',
    topic: 'email tone',
    text: 'Keep refund emails short.',
    learned_at: '2026-08-30T10:00:00+00:00',
    revision: 1,
  };

  const CHANGED_POINT = {
    ...ORIGINAL_POINT,
    text: 'Keep refund emails brief and polite.',
    revision: 2,
  };

  const POSITIONAL_POINT = {
    id: 'log:0',
    source: 'teacher',
    topic: 'general',
    text: 'Keep refunds short.',
    learned_at: '2026-08-30T10:00:00+00:00',
  };

  let originalClipboard: PropertyDescriptor | undefined;

  beforeEach(() => {
    originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  });

  afterEach(() => {
    if (originalClipboard) {
      Object.defineProperty(navigator, 'clipboard', originalClipboard);
    } else {
      Reflect.deleteProperty(navigator, 'clipboard');
    }
  });

  function mockClipboard() {
    const writeText = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });
    return writeText;
  }

  function usePointList(getPoints: () => Array<Record<string, unknown>>) {
    mockApi.getCanvasTrainingContext.mockImplementation(() =>
      Promise.resolve(makeContext({
        teaching_points: getPoints().map((point) => ({ ...point })),
      }))
    );
  }

  it('blocks saving an edit when a refresh shows the original point changed, preserving the draft for copy', async () => {
    const writeText = mockClipboard();
    let points: Array<Record<string, unknown>> = [ORIGINAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Unsaved correction from revision one.' },
    });

    points = [CHANGED_POINT];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/changed after you opened it/i)
    );
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Unsaved correction from revision one.'
    );
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-point-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('Unsaved correction from revision one.');
      expect(screen.getByTestId('teaching-point-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });

    fireEvent.click(screen.getByTestId('teaching-point-reopen'));
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Keep refund emails brief and polite.'
    );
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();

    mockApi.updateTeachingPoint.mockResolvedValue(undefined);
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Correction on revision two.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));
    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-refresh-1', {
        text: 'Correction on revision two.',
        topic: 'email tone',
        expected_revision: 2,
      })
    );
  });

  it('keeps the original revision when saving an edit after an unchanged refresh', async () => {
    const points = [ORIGINAL_POINT];
    usePointList(() => points);
    mockApi.updateTeachingPoint.mockResolvedValue(undefined);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Edited after an unchanged refresh.' },
    });
    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(mockApi.getAgentGraduationProgress).toHaveBeenCalledTimes(2)
    );

    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-save')).not.toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-point-save'));
    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-refresh-1', {
        text: 'Edited after an unchanged refresh.',
        topic: 'email tone',
        expected_revision: 1,
      })
    );
  });

  it('blocks withdrawal when a refresh shows the original point changed, preserving the reason for copy', async () => {
    const writeText = mockClipboard();
    let points: Array<Record<string, unknown>> = [ORIGINAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: 'Superseded by policy update.' },
    });

    points = [CHANGED_POINT];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        /changed after you opened the withdrawal/i
      )
    );
    expect(screen.getByTestId('teaching-point-withdraw-panel')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Superseded by policy update.'
    );
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('Superseded by policy update.');
      expect(screen.getByTestId('teaching-point-withdraw-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-reopen'));
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue('');
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).not.toBeDisabled();
    mockApi.deleteTeachingPoint.mockResolvedValue(undefined);
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));
    await waitFor(() =>
      expect(mockApi.deleteTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-refresh-1', {
        expected_revision: 2,
      })
    );
  });

  it('keeps the original revision when withdrawing after an unchanged refresh', async () => {
    const point = { ...ORIGINAL_POINT, revision: 4 };
    const points = [point];
    usePointList(() => points);
    mockApi.deleteTeachingPoint.mockResolvedValue(undefined);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: '  Superseded by new policy  ' },
    });
    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(mockApi.getAgentGraduationProgress).toHaveBeenCalledTimes(2)
    );

    expect(screen.queryByTestId('teaching-point-withdraw-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).not.toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));
    await waitFor(() =>
      expect(mockApi.deleteTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-refresh-1', {
        reason: 'Superseded by new policy',
        expected_revision: 4,
      })
    );
  });

  it('blocks an edit when an unversioned positional id no longer matches the opened point', async () => {
    let points: Array<Record<string, unknown>> = [POSITIONAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refunds short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft against the original positional point.' },
    });

    points = [{ ...POSITIONAL_POINT, text: 'Another mentor replaced this slot.' }];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/changed after you opened it/i)
    );
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Draft against the original positional point.'
    );
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
  });

  it('keeps unversioned positional saves working after an unchanged refresh', async () => {
    const points = [POSITIONAL_POINT];
    usePointList(() => points);
    mockApi.updateTeachingPoint.mockResolvedValue(undefined);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refunds short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Corrected positional lesson.' },
    });
    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(mockApi.getAgentGraduationProgress).toHaveBeenCalledTimes(2)
    );

    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-save')).not.toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-point-save'));
    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'log:0', {
        text: 'Corrected positional lesson.',
      })
    );
  });

  it('blocks withdrawal when an unversioned positional id changed after refresh', async () => {
    let points: Array<Record<string, unknown>> = [POSITIONAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refunds short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    points = [{ ...POSITIONAL_POINT, text: 'Another mentor replaced this slot.' }];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        /changed after you opened the withdrawal/i
      )
    );
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();
  });

  it('blocks an edit when the original point is missing after refresh and keeps the draft copyable', async () => {
    const writeText = mockClipboard();
    let points: Array<Record<string, unknown>> = [ORIGINAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft for the removed point.' },
    });
    points = [];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByTestId('teaching-point-missing-editor')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-editor')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Draft for the removed point.'
    );
    expect(screen.getByRole('alert')).toHaveTextContent(/missing after refresh/i);
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-point-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('Draft for the removed point.');
      expect(screen.getByTestId('teaching-point-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });
    fireEvent.click(screen.getByTestId('teaching-point-cancel'));
    expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument();
  });

  it('blocks withdrawal when the original point is missing after refresh and keeps the reason copyable', async () => {
    const writeText = mockClipboard();
    let points: Array<Record<string, unknown>> = [ORIGINAL_POINT];
    usePointList(() => points);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: 'Reason for the removed point.' },
    });
    points = [];
    fireEvent.click(screen.getByTestId('training-refresh'));

    await waitFor(() =>
      expect(screen.getByTestId('teaching-point-missing-withdraw')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-withdraw-panel')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Reason for the removed point.'
    );
    expect(screen.getByRole('alert')).toHaveTextContent(/missing after refresh/i);
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('Reason for the removed point.');
      expect(screen.getByTestId('teaching-point-withdraw-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });
  });

  it('clears blocked edit state and draft when the selected agent changes', async () => {
    let agentOneChanged = false;
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) => {
      if (hint === 'agent-2') {
        return Promise.resolve(makeContext({
          agent: { id: 'agent-2', name: 'Hire Two', tier: 'student', confidence: 0.4, domain: 'email' },
          teaching_points: [{
            id: 'tp-agent-2',
            source: 'teacher',
            topic: 'general',
            text: 'Agent two lesson.',
            learned_at: '2026-08-30T10:00:00+00:00',
            revision: 1,
          }],
        }));
      }
      return Promise.resolve(makeContext({
        teaching_points: [{ ...(agentOneChanged ? CHANGED_POINT : ORIGINAL_POINT) }],
      }));
    });
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft for agent one.' },
    });
    agentOneChanged = true;
    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/changed after you opened it/i)
    );

    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Agent two lesson.')
    );
    await waitFor(() =>
      expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument()
    );
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
  });

  it('keeps a 409 correction blocked after an unchanged refresh, preserving draft and reason for copy or cancel', async () => {
    const writeText = mockClipboard();
    const points = [{ ...ORIGINAL_POINT, revision: 3 }];
    usePointList(() => points);
    mockApi.updateTeachingPoint.mockRejectedValue(
      Object.assign(new Error('Revision changed elsewhere'), { status: 409 })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft against revision three.' },
    });
    fireEvent.change(screen.getByTestId('teaching-point-reason-input'), {
      target: { value: 'Clarify refund policy.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(screen.getByText('Revision changed elsewhere')).toBeInTheDocument()
    );
    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );
    expect(screen.getByTestId('teaching-point-edit-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Draft against revision three.'
    );
    expect(screen.getByTestId('teaching-point-reason-input')).toHaveValue(
      'Clarify refund policy.'
    );
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('teaching-point-reopen')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teaching-point-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        'Draft against revision three.\nReason: Clarify refund policy.'
      );
      expect(screen.getByTestId('teaching-point-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });

    fireEvent.click(screen.getByTestId('teaching-point-cancel'));
    expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument();
    expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1);
  });

  it('keeps a 409 correction blocked without reopen when refresh fails, then reopens after a later successful refresh', async () => {
    mockApi.getCanvasTrainingContext
      .mockResolvedValueOnce(makeContext({ teaching_points: [{ ...ORIGINAL_POINT }] }))
      .mockRejectedValueOnce(new Error('Refresh unavailable'))
      .mockResolvedValue(makeContext({ teaching_points: [{ ...CHANGED_POINT }] }));
    mockApi.updateTeachingPoint.mockRejectedValue(
      Object.assign(new Error('Revision changed elsewhere'), { status: 409 })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft before a failed refresh.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(screen.getByText('Revision changed elsewhere')).toBeInTheDocument()
    );
    expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('teaching-point-edit-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Draft before a failed refresh.'
    );
    const save = screen.getByTestId('teaching-point-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('teaching-point-reopen')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point-reopen')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(
      'Draft before a failed refresh.'
    );
    expect(screen.getByTestId('teaching-point-save')).toBeDisabled();

    fireEvent.click(screen.getByTestId('teaching-point-reopen'));
    expect(screen.getByTestId('teaching-point-text-input')).toHaveValue(CHANGED_POINT.text);
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
  });

  it('keeps a 409 withdrawal blocked after an unchanged refresh, preserving the reason for copy and reopen', async () => {
    const writeText = mockClipboard();
    usePointList(() => [{ ...ORIGINAL_POINT, revision: 3 }]);
    mockApi.deleteTeachingPoint.mockRejectedValue(
      Object.assign(new Error('This teaching point changed since it was loaded.'), { status: 409 })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: 'Reason against revision three.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));

    await waitFor(() =>
      expect(
        screen.getByText('This teaching point changed since it was loaded.')
      ).toBeInTheDocument()
    );
    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );
    expect(screen.getByTestId('teaching-point-withdraw-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Reason against revision three.'
    );
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('teaching-point-withdraw-reopen')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-copy-draft'));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('Reason against revision three.');
      expect(screen.getByTestId('teaching-point-withdraw-copy-status')).toHaveTextContent(
        'Draft copied to clipboard.'
      );
    });

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-reopen'));
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue('');
    expect(screen.queryByTestId('teaching-point-withdraw-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).not.toBeDisabled();
  });

  it('keeps a 409 withdrawal blocked without reopen when refresh fails, then reopens after a later successful refresh', async () => {
    mockApi.getCanvasTrainingContext
      .mockResolvedValueOnce(makeContext({ teaching_points: [{ ...ORIGINAL_POINT }] }))
      .mockRejectedValueOnce(new Error('Refresh unavailable'))
      .mockResolvedValue(makeContext({ teaching_points: [{ ...CHANGED_POINT }] }));
    mockApi.deleteTeachingPoint.mockRejectedValue(
      Object.assign(new Error('This teaching point changed since it was loaded.'), { status: 409 })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-delete'));
    fireEvent.change(screen.getByTestId('teaching-point-withdraw-reason-input'), {
      target: { value: 'Reason before a failed refresh.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-withdraw-confirm'));

    await waitFor(() =>
      expect(
        screen.getByText('This teaching point changed since it was loaded.')
      ).toBeInTheDocument()
    );
    expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('teaching-point-withdraw-conflict')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Reason before a failed refresh.'
    );
    const confirm = screen.getByTestId('teaching-point-withdraw-confirm');
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(mockApi.deleteTeachingPoint).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('teaching-point-withdraw-reopen')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('training-refresh'));
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point-withdraw-reopen')).toBeInTheDocument()
    );
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue(
      'Reason before a failed refresh.'
    );
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).toBeDisabled();

    fireEvent.click(screen.getByTestId('teaching-point-withdraw-reopen'));
    expect(screen.getByTestId('teaching-point-withdraw-reason-input')).toHaveValue('');
    expect(screen.queryByTestId('teaching-point-withdraw-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-point-withdraw-confirm')).not.toBeDisabled();
  });

  it('ignores a late 409 correction rejection after the selected agent changes', async () => {
    let rejectOldSave: (error: unknown) => void = () => {};
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) => {
      if (hint === 'agent-2') {
        return Promise.resolve(makeContext({
          agent: { id: 'agent-2', name: 'Hire Two', tier: 'student', confidence: 0.4, domain: 'email' },
          teaching_points: [{
            id: 'tp-agent-2',
            source: 'teacher',
            topic: 'general',
            text: 'Agent two lesson.',
            learned_at: '2026-08-30T10:00:00+00:00',
            revision: 1,
          }],
        }));
      }
      return Promise.resolve(makeContext({
        teaching_points: [{ ...ORIGINAL_POINT }],
      }));
    });
    mockApi.updateTeachingPoint.mockReturnValue(
      new Promise((_resolve, reject) => {
        rejectOldSave = reject;
      })
    );
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft for agent one only.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));
    await waitFor(() => expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1));

    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Agent two lesson.')
    );

    await act(async () => {
      rejectOldSave(Object.assign(new Error('Revision changed elsewhere'), { status: 409 }));
    });

    expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two');
    expect(screen.getAllByTestId('teaching-point')).toHaveLength(1);
    expect(screen.getByTestId('teaching-point')).toHaveTextContent('Agent two lesson.');
    expect(screen.queryByText('Draft for agent one only.')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-reopen')).not.toBeInTheDocument();
    expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2);
  });

  it('ignores a late conflict refresh for the previous agent after switching agents', async () => {
    let resolveOldRefresh: (value: unknown) => void = () => {};
    let agentOneLoads = 0;
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) => {
      if (hint === 'agent-2') {
        return Promise.resolve(makeContext({
          agent: { id: 'agent-2', name: 'Hire Two', tier: 'student', confidence: 0.4, domain: 'email' },
          teaching_points: [{
            id: 'tp-agent-2',
            source: 'teacher',
            topic: 'general',
            text: 'Agent two lesson.',
            learned_at: '2026-08-30T10:00:00+00:00',
            revision: 1,
          }],
        }));
      }
      agentOneLoads += 1;
      if (agentOneLoads === 1) {
        return Promise.resolve(makeContext({
          teaching_points: [{ ...ORIGINAL_POINT }],
        }));
      }
      return new Promise((resolve) => {
        resolveOldRefresh = resolve;
      });
    });
    mockApi.updateTeachingPoint.mockRejectedValue(
      Object.assign(new Error('Revision changed elsewhere'), { status: 409 })
    );
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Keep refund emails short.')
    );

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Draft for agent one only.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));
    await waitFor(() =>
      expect(mockApi.getCanvasTrainingContext).toHaveBeenCalledTimes(2)
    );

    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    await waitFor(() =>
      expect(screen.getByTestId('teaching-point')).toHaveTextContent('Agent two lesson.')
    );

    await act(async () => {
      resolveOldRefresh(makeContext({
        teaching_points: [{ ...CHANGED_POINT }],
      }));
    });

    expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two');
    expect(screen.getAllByTestId('teaching-point')).toHaveLength(1);
    expect(screen.getByTestId('teaching-point')).toHaveTextContent('Agent two lesson.');
    expect(screen.queryByText(/Keep refund emails brief/)).not.toBeInTheDocument();
    expect(screen.queryByText('Draft for agent one only.')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-edit-conflict')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-point-reopen')).not.toBeInTheDocument();
  });
});


describe('TrainingPanel teaching history', () => {
  const HISTORY_EVENTS = [
    {
      id: 'evt-2',
      point_id: 'log:0',
      action: 'withdrawn' as const,
      actor_id: 'supervisor-9',
      at: '2026-09-02T12:30:00+00:00',
      reason: null,
      from_revision: 2,
      to_revision: null,
      before_text: 'Keep refund emails short.',
      after_text: null,
      source_run_id: 'run-1',
      changed_fields: [],
    },
    {
      id: 'evt-1',
      point_id: 'log:0',
      action: 'corrected' as const,
      actor_id: 'supervisor-7',
      at: '2026-09-01T09:15:00+00:00',
      reason: 'Tone was too abrupt',
      from_revision: 1,
      to_revision: 2,
      before_text: 'Never refund.',
      after_text: 'Refund under $20 without approval.',
      source_run_id: null,
      changed_fields: ['text', 'reason'],
    },
  ];

  const POINTS = {
    teaching_points: [
      {
        id: 'tp-1',
        source: 'teacher',
        topic: 'email tone',
        text: 'Keep refund emails short.',
        learned_at: '2026-08-30T10:00:00+00:00',
        revision: 1,
      },
    ],
  };

  it('shows a collapsed History button for supervisors even with no current points and loads on demand', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({ teaching_points: [] }));
    mockApi.getTeachingHistory.mockResolvedValue(HISTORY_EVENTS);
    render(<TrainingPanel canvasId="cv-1" />);

    const toggle = await screen.findByTestId('teaching-history-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByTestId('teaching-points-count')).toHaveTextContent('0 recorded');
    expect(screen.queryByTestId('teaching-history-panel')).not.toBeInTheDocument();
    expect(mockApi.getTeachingHistory).not.toHaveBeenCalled();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(mockApi.getTeachingHistory).toHaveBeenCalledWith('agent-1');
    await waitFor(() => expect(screen.getAllByTestId('teaching-history-event')).toHaveLength(2));

    const events = screen.getAllByTestId('teaching-history-event');
    expect(events[0]).toHaveTextContent('Withdrawn');
    expect(events[0]).toHaveTextContent('Revision 2 → withdrawn');
    expect(events[0]).toHaveTextContent('By supervisor-9');
    expect(events[0]).toHaveTextContent('Why: no reason provided');
    expect(events[0]).toHaveTextContent('Before: Keep refund emails short.');
    expect(events[0]).not.toHaveTextContent('After:');
    expect(within(events[0]).getByTestId('teaching-history-at')).toHaveAttribute(
      'datetime',
      '2026-09-02T12:30:00+00:00'
    );
    expect(within(events[0]).getByTestId('teaching-history-action').className).toMatch(/dark:/);

    expect(events[1]).toHaveTextContent('Corrected');
    expect(events[1]).toHaveTextContent('Revision 1 → 2');
    expect(events[1]).toHaveTextContent('By supervisor-7');
    expect(events[1]).toHaveTextContent('Why: Tone was too abrupt');
    expect(events[1]).toHaveTextContent('Before: Never refund.');
    expect(events[1]).toHaveTextContent('After: Refund under $20 without approval.');
    expect(events[1]).toHaveTextContent('Changed: text, reason');
    expect(events[1]).toHaveClass('min-w-0');

    // Collapsing hides the panel without discarding the loaded history.
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('teaching-history-panel')).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(await screen.findByTestId('teaching-history-panel')).toBeInTheDocument();
    expect(mockApi.getTeachingHistory).toHaveBeenCalledTimes(1);
  });

  it('links the source assignment with an encoded run id and keeps the point id under lesson details', async () => {
    const runId = 'run/2026 09';
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({ teaching_points: [] }));
    mockApi.getTeachingHistory.mockResolvedValue([
      {
        ...HISTORY_EVENTS[0],
        id: 'evt-3',
        point_id: 'log:0',
        source_run_id: runId,
      },
      HISTORY_EVENTS[1],
    ]);
    render(<TrainingPanel canvasId="cv-1" />);

    fireEvent.click(await screen.findByTestId('teaching-history-toggle'));
    await waitFor(() =>
      expect(screen.getAllByTestId('teaching-history-event')).toHaveLength(2)
    );

    const events = screen.getAllByTestId('teaching-history-event');
    expect(events[0].className).toContain('text-xs');
    expect(events[0].className).not.toContain('text-[10px]');

    const link = within(events[0]).getByRole('link', { name: 'Open source assignment' });
    expect(link).toHaveAttribute('href', `/assignments?run=${encodeURIComponent(runId)}`);
    expect(link).toHaveAttribute('href', '/assignments?run=run%2F2026%2009');
    expect(link.className).toContain('focus-visible:');

    expect(
      within(events[1]).queryByRole('link', { name: 'Open source assignment' })
    ).not.toBeInTheDocument();

    const details = within(events[0]).getByText('Lesson details').closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(within(details as HTMLElement).getByTestId('teaching-history-point-id')).toHaveTextContent(
      'Lesson ID: log:0'
    );
  });

  it('renders an empty-history state and retries after a load failure', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({ teaching_points: [] }));
    mockApi.getTeachingHistory
      .mockRejectedValueOnce(new Error('History unavailable'))
      .mockResolvedValueOnce([]);
    render(<TrainingPanel canvasId="cv-1" />);

    fireEvent.click(await screen.findByTestId('teaching-history-toggle'));
    expect(await screen.findByTestId('teaching-history-error')).toHaveTextContent('History unavailable');

    fireEvent.click(screen.getByTestId('teaching-history-retry'));
    await waitFor(() =>
      expect(screen.getByTestId('teaching-history-empty')).toHaveTextContent(
        'No corrections or withdrawals recorded yet.'
      )
    );
    expect(mockApi.getTeachingHistory).toHaveBeenCalledTimes(2);
  });

  it('does not show history controls to non-supervisors', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ ...POINTS, viewer_is_supervisor: false })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));
    expect(screen.queryByTestId('teaching-history-toggle')).not.toBeInTheDocument();
    expect(mockApi.getTeachingHistory).not.toHaveBeenCalled();
  });

  it('refreshes loaded history after a correction', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext(POINTS));
    mockApi.getTeachingHistory.mockResolvedValue([HISTORY_EVENTS[1]]);
    mockApi.updateTeachingPoint.mockResolvedValue(undefined);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getAllByTestId('teaching-point')).toHaveLength(1));
    expect(mockApi.getTeachingHistory).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-history-toggle'));
    await waitFor(() => expect(screen.getByTestId('teaching-history-event')).toBeInTheDocument());
    expect(mockApi.getTeachingHistory).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Keep refund emails short and kind.' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() =>
      expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-1', {
        text: 'Keep refund emails short and kind.',
        topic: 'email tone',
        expected_revision: 1,
      })
    );
    await waitFor(() => expect(mockApi.getTeachingHistory).toHaveBeenCalledTimes(2));
  });

  it('clears and ignores stale history when the agent changes mid-request', async () => {
    let resolveOld: (value: unknown) => void = () => {};
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) =>
      Promise.resolve(
        hint === 'agent-2'
          ? makeContext({
            agent: { id: 'agent-2', name: 'Hire Two', tier: 'student', confidence: 0.4, domain: 'email' },
          })
          : makeContext()
      )
    );
    mockApi.getTeachingHistory.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveOld = resolve;
      })
    );
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire One')
    );

    fireEvent.click(screen.getByTestId('teaching-history-toggle'));
    await waitFor(() => expect(mockApi.getTeachingHistory).toHaveBeenCalledWith('agent-1'));
    expect(screen.getByTestId('teaching-history-loading')).toBeInTheDocument();

    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    expect(screen.queryByTestId('teaching-history-panel')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-history-toggle')).toHaveAttribute('aria-expanded', 'false');

    mockApi.getTeachingHistory.mockResolvedValue([HISTORY_EVENTS[1]]);
    fireEvent.click(screen.getByTestId('teaching-history-toggle'));
    await waitFor(() => expect(mockApi.getTeachingHistory).toHaveBeenLastCalledWith('agent-2'));
    await waitFor(() =>
      expect(screen.getByTestId('teaching-history-event')).toHaveTextContent('supervisor-7')
    );

    // The old agent's late response must not replace the new agent's history.
    await act(async () => {
      resolveOld({ events: [HISTORY_EVENTS[0]] });
    });
    expect(screen.queryByText(/supervisor-9/)).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-history-event')).toHaveTextContent('supervisor-7');
  });
});


describe('Self-directed pathway card wiring', () => {
  const PROGRESS = {
    agent_id: 'agent-1',
    agent_name: 'Student Hire',
    tier: 'student',
    confidence: 0.6,
    episode_progress: 1,
    ready_for_review: true,
    assessment: { allowed: true, required: true, state: 'valid' },
    completed_sessions: 1,
    evidence: { episodes: 3, successes: 3, success_ratio: 1, required_episodes: 3 },
    readiness: { ready: true, pathway: 'mentor_taught', reason: null },
    recent_episodes: [],
    guidance: [
      { label: 'Real work recorded: 3/3 episodes', done: true, detail: 'd' },
      { label: 'Success ratio: 100% (needs >= 70%)', done: true, detail: 'd' },
    ],
  };

  function studentContext() {
    return makeContext({
      agent: { id: 'agent-1', name: 'Student Hire', tier: 'student' },
    });
  }

  it('renders the self-directed card for a STUDENT-tier hire', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(studentContext());
    mockApi.fetchSelfDirectedProgress.mockResolvedValue(PROGRESS);
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() =>
      expect(screen.getByTestId('self-directed-pathway-card')).toBeInTheDocument()
    );
    expect(screen.getByText('Verified episodes 3/3')).toBeInTheDocument();
    // promote rides on the existing graduation endpoint
    expect(mockApi.promoteAgent).not.toHaveBeenCalled();
  });

  it('shows work ready for review without offering promotion when the server reports gaps', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(studentContext());
    mockApi.fetchSelfDirectedProgress.mockResolvedValue(PROGRESS);
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByTestId('self-directed-ready')).toBeInTheDocument();
    expect(await screen.findByText(/needs more clean runs/)).toBeInTheDocument();
    expect(screen.queryByTestId('self-directed-promote-button')).not.toBeInTheDocument();
    expect(mockApi.promoteAgent).not.toHaveBeenCalled();
  });

  it('promote button calls the graduation promote endpoint with INTERN', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(studentContext());
    mockApi.fetchSelfDirectedProgress.mockResolvedValue(PROGRESS);
    mockApi.getGraduationReadiness.mockResolvedValue({
      ready: true, score: 90, gaps: [],
      assessment: { allowed: true, required: true, state: 'valid' },
    });
    mockApi.promoteAgent.mockResolvedValue({ promoted: true });
    render(<TrainingPanel canvasId="cv-1" />);
    const btn = await screen.findByTestId('self-directed-promote-button');
    window.confirm = jest.fn(() => true);
    fireEvent.click(btn);
    await waitFor(() =>
      expect(mockApi.promoteAgent).toHaveBeenCalledWith('agent-1', 'INTERN')
    );
  });
});


describe('Qualification assessment UI', () => {
  const internContext = () => makeContext({
    agent: { id: 'agent-1', name: 'Hire One', tier: 'intern', confidence: 0.6, domain: 'email' },
  });
  const assessment = (overrides: Record<string, unknown> = {}) => ({
    allowed: false,
    required: true,
    state: 'unresolved_missing',
    message: 'No scoped capability qualification receipt is recorded.',
    ...overrides,
  });
  const readiness = (overrides: Record<string, unknown> = {}) => ({
    ready: true,
    score: 90,
    gaps: [],
    assessment: assessment(),
    ...overrides,
  });

  beforeEach(() => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(internContext());
    mockApi.getGraduationReadiness.mockResolvedValue(readiness());
    mockApi.fetchSelfDirectedProgress.mockRejectedValue(new Error('no progress'));
  });

  it('missing assessment defaults to unknown and blocks promotion', async () => {
    mockApi.getGraduationReadiness.mockResolvedValue({ ready: true, score: 90, gaps: [] });
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByTestId('qualification-state')).toHaveTextContent('Status unavailable');
    expect(screen.getByTestId('promote-agent-button')).toBeDisabled();
  });

  it('pending review hides the request action and shows the queue', async () => {
    mockApi.getGraduationReadiness.mockResolvedValue(readiness({
      assessment: assessment({ review_action_id: 'review-1' }),
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByText(/Review pending in Approvals/)).toBeInTheDocument();
    expect(screen.queryByTestId('request-qualification-review')).not.toBeInTheDocument();
    expect(screen.getByTestId('promote-agent-button')).toBeDisabled();
  });

  it.each([
    ['unresolved_failed', 'Review did not pass'],
    ['unresolved_stale', 'Review needs refresh'],
  ])(
    '%s offers the explicit review action and stays blocked',
    async (state, label) => {
      let resolveReadiness: (value: unknown) => void = () => {};
      mockApi.getGraduationReadiness.mockReturnValue(new Promise((resolve) => {
        resolveReadiness = resolve;
      }));
      render(<TrainingPanel canvasId="cv-1" />);

      // Unknown-first must not offer a dispatchable review action.
      const initialRequest = await screen.findByTestId('request-qualification-review');
      expect(initialRequest).toBeDisabled();
      fireEvent.click(initialRequest);
      expect(mockApi.requestQualificationReview).not.toHaveBeenCalled();

      await act(async () => {
        resolveReadiness(readiness({ assessment: assessment({ state }) }));
      });
      await waitFor(() =>
        expect(screen.getByTestId('qualification-state')).toHaveTextContent(label)
      );
      expect(screen.getByTestId('request-qualification-review')).toBeDisabled();
      expect(screen.getByTestId('promote-agent-button')).toBeDisabled();
    },
  );

  it('explicit owner exception is honest and allows promotion', async () => {
    mockApi.getGraduationReadiness.mockResolvedValue(readiness({
      assessment: assessment({
        allowed: true,
        state: 'legacy_unassessed',
        exception: { kind: 'legacy_unassessed', reason: 'Owner approved continuity' },
      }),
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByText(/Owner exception: Owner approved continuity/)).toBeInTheDocument();
    expect(screen.getByTestId('promote-agent-button')).not.toBeDisabled();
    expect(screen.queryByTestId('request-qualification-review')).not.toBeInTheDocument();
  });

  it('valid assessment allows promotion without a second review', async () => {
    mockApi.getGraduationReadiness.mockResolvedValue(readiness({
      assessment: assessment({
        allowed: true,
        state: 'valid',
        candidate_capability_qualified: true,
        receipt_id: 'qualification:1',
        review_action_id: 'approved-review-1',
      }),
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByText(/Receipt: qualification:1/)).toBeInTheDocument();
    expect(screen.queryByText(/Review pending in Approvals/)).not.toBeInTheDocument();
    expect(screen.getByTestId('promote-agent-button')).not.toBeDisabled();
    expect(screen.queryByTestId('request-qualification-review')).not.toBeInTheDocument();
  });

  it('request uses only the selected task/output bundle', async () => {
    let resolveReadiness: (value: unknown) => void = () => {};
    mockApi.getGraduationReadiness.mockReturnValue(new Promise((resolve) => {
      resolveReadiness = resolve;
    }));
    mockApi.requestQualificationReview.mockResolvedValue({ action_id: 'review-1' });
    render(<TrainingPanel canvasId="cv-1" />);

    // The picker shell appears while readiness is still in flight, but it has
    // no evidence controls and no dispatchable request until the bundle loads.
    const initialPicker = await screen.findByTestId('qualification-evidence-picker');
    expect(within(initialPicker).queryAllByRole('checkbox')).toHaveLength(0);
    const initialRequest = screen.getByTestId('request-qualification-review');
    expect(initialRequest).toBeDisabled();
    fireEvent.click(initialRequest);
    expect(mockApi.requestQualificationReview).not.toHaveBeenCalled();

    await act(async () => {
      resolveReadiness(readiness({
        assessment_evidence: [
          {
            bundle_id: 'bundle:1',
            episode_id: 'ep-1',
            task_preview: 'Review invoice 1',
            output_preview: 'Decision: approve',
            evidence_refs: [
              { kind: 'agent_episode', id: 'ep-1' },
              { kind: 'agent_execution', id: 'exec-1' },
            ],
            source_revision: 'src-1',
          },
          {
            bundle_id: 'bundle:2',
            episode_id: 'ep-2',
            task_preview: 'Review invoice 2',
            output_preview: 'Decision: deny',
            evidence_refs: [
              { kind: 'agent_episode', id: 'ep-2' },
              { kind: 'agent_execution', id: 'exec-2' },
            ],
            source_revision: 'src-2',
          },
        ],
      }));
    });
    await waitFor(() => {
      const picker = screen.getByTestId('qualification-evidence-picker');
      expect(within(picker).getAllByRole('checkbox')).toHaveLength(2);
    });
    const picker = screen.getByTestId('qualification-evidence-picker');
    const checkboxes = within(picker).getAllByRole('checkbox');
    fireEvent.click(checkboxes[0]);
    const request = screen.getByTestId('request-qualification-review');
    await waitFor(() => expect(request).not.toBeDisabled());
    fireEvent.click(request);
    await waitFor(() => expect(mockApi.requestQualificationReview).toHaveBeenCalledWith(
      'agent-1',
      'SUPERVISED',
      [
        { kind: 'agent_episode', id: 'ep-1' },
        { kind: 'agent_execution', id: 'exec-1' },
      ],
    ));
  });

  it('a stale pending id is not shown as a current pending review', async () => {
    mockApi.getGraduationReadiness.mockResolvedValue(readiness({
      assessment: assessment({
        state: 'unresolved_stale',
        review_action_id: 'stale-review-1',
      }),
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    // The panel intentionally renders the "unknown" fallback while readiness
    // is in flight. Wait for the resolved stale state instead of asserting on
    // the first render of the element (the hosted CI timing exposed this).
    await waitFor(() =>
      expect(screen.getByTestId('qualification-state')).toHaveTextContent('Review needs refresh')
    );
    expect(screen.queryByText(/Review pending in Approvals/)).not.toBeInTheDocument();
    expect(screen.getByTestId('request-qualification-review')).toBeInTheDocument();
    expect(screen.getByTestId('promote-agent-button')).toBeDisabled();
  });

  it('deferred stale readiness shows unknown then the refresh-required state', async () => {
    let resolveReadiness: (value: unknown) => void = () => {};
    mockApi.getGraduationReadiness.mockReturnValue(new Promise((resolve) => {
      resolveReadiness = resolve;
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    // Unknown-first is intentional and is not the pending-review state.
    expect(await screen.findByTestId('qualification-state')).toHaveTextContent('Status unavailable');
    expect(screen.queryByText(/Review pending in Approvals/)).not.toBeInTheDocument();
    await act(async () => {
      resolveReadiness(readiness({
        assessment: assessment({
          state: 'unresolved_stale',
          review_action_id: 'stale-review-1',
        }),
      }));
    });
    await waitFor(() =>
      expect(screen.getByTestId('qualification-state')).toHaveTextContent('Review needs refresh')
    );
    expect(screen.queryByText(/Review pending in Approvals/)).not.toBeInTheDocument();
    expect(screen.getByTestId('request-qualification-review')).toBeInTheDocument();
    expect(screen.getByTestId('promote-agent-button')).toBeDisabled();
  });

  it('deferred readiness shows unknown then the valid state', async () => {
    let resolveReadiness: (value: unknown) => void = () => {};
    mockApi.getGraduationReadiness.mockReturnValue(new Promise((resolve) => {
      resolveReadiness = resolve;
    }));
    render(<TrainingPanel canvasId="cv-1" />);
    expect(await screen.findByTestId('qualification-state')).toHaveTextContent('Status unavailable');
    await act(async () => {
      resolveReadiness(readiness({
        assessment: assessment({ allowed: true, state: 'valid' }),
      }));
    });
    await waitFor(() => expect(screen.getByTestId('qualification-state')).toHaveTextContent('Qualified'));
  });
});


describe('TrainingPanel What Atom learned view', () => {
  const proposal = (overrides: Record<string, unknown> = {}) => ({
    id: 'prop-1',
    agent_id: 'agent-1',
    agent_name: 'Hire One',
    title: 'Dake freight formula proposal',
    description: 'Teach the reviewed workbook freight formula.',
    status: 'pending_approval',
    capability_gaps: ['freight'],
    learning_objectives: ['Read the Dake freight formula'],
    estimated_duration_hours: 2,
    created_at: '2026-10-01T10:00:00+00:00',
    approved_by: null,
    approved_at: null,
    ...overrides,
  });

  it('renders recorded journal guidance read-only with scope evidence and cross-links', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [
        {
          id: 'tp-dake-1',
          source: 'teacher',
          topic: 'freight',
          text: 'Use the Dake freight formula only for machinery quotes.',
          learned_at: '2026-10-01T10:00:00+00:00',
          revision: 2,
          scope: 'global',
          applies_to: ['document'],
          context: { task: 'quote' },
          canvas: { canvas_id: 'cv-1', name: 'Q4 quotes', canvas_type: 'document', label: 'Document' },
          reviewed_formula: true,
        },
        {
          id: 'tp-dake-2',
          source: 'observation',
          topic: 'human_correction',
          text: 'Supervisor fixed the freight cell citation.',
          learned_at: '2026-10-02T10:00:00+00:00',
        },
      ],
    }));
    render(<TrainingPanel canvasId="cv-1" />);

    const section = await screen.findByTestId('what-atom-learned');
    expect(within(section).getByText('What Atom learned')).toBeInTheDocument();
    expect(within(section).getByTestId('what-atom-learned-readonly')).toHaveTextContent('Read-only');
    expect(within(section).getByTestId('learned-journal-count')).toHaveTextContent(
      '2 in training journal'
    );

    const points = within(section).getAllByTestId('learned-journal-point');
    expect(points).toHaveLength(2);
    expect(points[0]).toHaveTextContent('Taught lesson');
    expect(points[0]).toHaveTextContent('Journal version 2');
    expect(points[0]).toHaveTextContent('Use the Dake freight formula only for machinery quotes.');
    expect(points[0]).not.toHaveTextContent('Scope: all work');
    expect(points[0]).toHaveTextContent('Applies to: document');
    expect(points[0]).not.toHaveTextContent('Context: task=quote');
    expect(within(points[0]).getAllByText('Task: quote')).toHaveLength(1);
    expect(points[0]).toHaveTextContent('Canvas "Q4 quotes" (Document)');
    expect(within(points[0]).getByTestId('learned-journal-formula-note')).toHaveTextContent(
      /approval is not inferred from this entry\. eligibility and approval live on the source assignment/i
    );
    expect(points[1]).toHaveTextContent('Observed correction');
    // The journal entry itself is never painted with an approved status.
    expect(within(points[0]).queryByText('Approved')).not.toBeInTheDocument();

    expect(within(section).getByTestId('learned-link-learning')).toHaveAttribute('href', '/learning');
    expect(within(section).getByTestId('learned-link-approvals')).toHaveAttribute('href', '/approvals');
    expect(within(section).getByTestId('learned-link-assignments')).toHaveAttribute(
      'href',
      '/assignments?agent=agent-1'
    );
    expect(within(section).getByTestId('learned-link-audit')).toHaveAttribute('href', '/audit-trail');
    expect(within(section).getByTestId('learned-link-journal')).toHaveAttribute('href', '#teaching-points');
    expect(within(section).getByTestId('learned-link-playbooks')).toHaveAttribute('href', '#playbook-section');

    const genericFallback = within(section).getByTestId('learned-freight-guidance');
    expect(within(genericFallback).getByText('Assignment evidence')).toBeInTheDocument();
    expect(within(section).getByTestId('learned-freight-unavailable')).toHaveTextContent(
      /journal entries alone do not approve a rule\. check the assignment for its scope and approval\./i
    );
    expect(genericFallback).not.toHaveTextContent(/freight/i);
    expect(within(section).getByTestId('learned-freight-assignments-link')).toHaveTextContent(
      'Review assignment evidence'
    );
    expect(within(section).getByTestId('learned-freight-assignments-link')).toHaveAttribute(
      'href',
      '/assignments?agent=agent-1'
    );
    expect(section.className).toContain('bg-card');
    expect(section.className).toContain('text-card-foreground');
    expect(section.className).toContain('border-border');
    expect(within(section).queryByRole('button', { name: /approve|reject|promote/i })).not.toBeInTheDocument();

    // Rendering the read-only view never drives any training/approval mutation.
    expect(mockApi.approveTrainingProposal).not.toHaveBeenCalled();
    expect(mockApi.rejectTrainingProposal).not.toHaveBeenCalled();
    expect(mockApi.promoteAgent).not.toHaveBeenCalled();
    expect(mockApi.teachAgent).not.toHaveBeenCalled();
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
    expect(mockApi.deleteTeachingPoint).not.toHaveBeenCalled();
  });

  it('separates pending, approved/executed, and other proposal records from the server', async () => {
    const pending = proposal({ id: 'prop-pending', title: 'Dake freight proposal pending' });
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ pending_proposal: pending })
    );
    mockApi.listTrainingProposals.mockResolvedValue([
      pending,
      proposal({
        id: 'prop-approved',
        title: 'Dake freight guidance approved',
        description: 'Scope: machinery quotes only.',
        status: 'approved',
        approved_by: 'ctx-lead',
        approved_at: '2026-10-02T10:00:00+00:00',
        canvas_url: '/canvas/cv-dake',
      }),
      proposal({
        id: 'prop-executed',
        title: 'Dake follow-up executed',
        status: 'executed',
        approved_by: 'ctx-lead',
        approved_at: '2026-10-03T10:00:00+00:00',
      }),
      proposal({
        id: 'prop-rejected',
        title: 'Dake rejected rule',
        status: 'rejected',
      }),
    ]);
    render(<TrainingPanel canvasId="cv-1" />);

    const section = await screen.findByTestId('what-atom-learned');
    await waitFor(() =>
      expect(mockApi.listTrainingProposals).toHaveBeenCalledWith({
        agentId: 'agent-1',
        limit: 50,
      })
    );

    const pendingGroup = within(section).getByTestId('learned-pending-proposals');
    await waitFor(() =>
      expect(within(pendingGroup).getByText('Dake freight proposal pending')).toBeInTheDocument()
    );
    // Context pending proposal and the server list entry are the same record.
    expect(within(pendingGroup).getAllByTestId('learned-proposal')).toHaveLength(1);
    expect(within(pendingGroup).getByTestId('learned-proposal-status')).toHaveTextContent(
      'Pending approval'
    );
    const pendingDetails = within(pendingGroup).getByTestId('learned-proposal-more');
    expect(pendingDetails.tagName).toBe('DETAILS');
    expect(pendingDetails).not.toHaveAttribute('open');
    expect(
      within(pendingGroup).getByText('Dake freight proposal pending').closest('details')
    ).toBeNull();

    const approvedGroup = within(section).getByTestId('learned-approved-proposals');
    const approvedRows = within(approvedGroup).getAllByTestId('learned-approved-proposal');
    expect(approvedRows).toHaveLength(2);
    expect(approvedRows[0]).toHaveTextContent('Dake freight guidance approved');
    expect(approvedRows[0]).toHaveTextContent('Approved by ctx-lead');
    expect(within(approvedRows[0]).getByTestId('learned-proposal-status')).toHaveTextContent(
      'Approved'
    );
    expect(within(approvedRows[0]).getByTestId('learned-proposal-canvas-link')).toHaveAttribute(
      'href',
      '/canvas/cv-dake'
    );
    expect(approvedRows[1]).toHaveTextContent('Dake follow-up executed');
    expect(within(approvedRows[1]).getByTestId('learned-proposal-status')).toHaveTextContent(
      'Executed'
    );
    expect(within(approvedGroup).queryByText('Dake freight proposal pending')).not.toBeInTheDocument();

    const other = within(section).getByTestId('learned-other-proposals');
    expect(other.tagName).toBe('DETAILS');
    expect(other).not.toHaveAttribute('open');
    expect(within(other).getByText('Other recorded proposal outcomes (1)')).toBeInTheDocument();
    expect(within(other).getByText('Dake rejected rule')).toBeInTheDocument();
    expect(within(other).getByTestId('learned-proposal-status')).toHaveTextContent('Rejected');
  });

  it('falls back to the context pending proposal when proposal records fail to load', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      pending_proposal: proposal({ id: 'prop-context', title: 'Dake pending from context' }),
      teaching_points: [{
        id: 'tp-unapproved-formula',
        source: 'teacher',
        topic: 'formula_guidance',
        text: 'Reviewed workbook formula guidance [dake]',
        learned_at: '2026-10-01T10:00:00+00:00',
        reviewed_formula: true,
      }],
    }));
    mockApi.listTrainingProposals.mockRejectedValue(new Error('proposal read failed'));
    render(<TrainingPanel canvasId="cv-1" />);

    const section = await screen.findByTestId('what-atom-learned');
    await waitFor(() =>
      expect(within(section).getByTestId('learned-proposals-error')).toHaveTextContent(
        'proposal read failed'
      )
    );
    expect(within(section).getByTestId('learned-pending-proposals')).toHaveTextContent(
      'Dake pending from context'
    );
    // With the proposal read failing, only the context pending record is shown;
    // no empty approved/other groups are invented or claimed.
    expect(within(section).queryByTestId('learned-pending-empty')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-approved-empty')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-approved-proposals')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-proposals-empty')).not.toBeInTheDocument();
    // A reviewed_formula journal entry / learned summary is not promoted into
    // approved evidence by this read-only view.
    expect(within(section).getByTestId('learned-proposals')).not.toHaveTextContent(
      /Reviewed workbook formula guidance/
    );
    const genericFallback = within(section).getByTestId('learned-freight-guidance');
    expect(within(genericFallback).getByText('Assignment evidence')).toBeInTheDocument();
    expect(within(section).getByTestId('learned-freight-unavailable')).toHaveTextContent(
      /journal entries alone do not approve a rule\. check the assignment for its scope and approval\./i
    );
    expect(genericFallback).not.toHaveTextContent(/freight/i);
    expect(within(section).getByTestId('learned-freight-assignments-link')).toHaveTextContent(
      'Review assignment evidence'
    );
    expect(within(section).getByTestId('learned-freight-assignments-link')).toHaveAttribute(
      'href',
      '/assignments?agent=agent-1'
    );
  });

  it('renders the Dake reviewed workbook guidance state with no approve shortcut', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      teaching_points: [{
        id: 'tp-dake-reviewed',
        source: 'teacher',
        topic: 'formula_guidance',
        text: 'Reviewed workbook formula guidance [dake]',
        learned_at: '2026-10-01T10:00:00+00:00',
        edited_at: '2026-10-02T10:00:00+00:00',
        revision: 2,
        context: { task: 'quote', category: 'machinery' },
        reviewed_formula: true,
        reviewed_formula_source_run_id: 'run-dake/1',
        guidance: { task: 'quote', category: 'machinery', maximum: '500' },
      }],
    }));
    render(<TrainingPanel canvasId="cv-1" />);

    const section = await screen.findByTestId('what-atom-learned');
    const point = within(section).getByTestId('learned-journal-point');
    expect(point).toHaveTextContent('Historical Mentor-reviewed workbook guidance');
    expect(point).toHaveTextContent('Task: quote');
    expect(point).toHaveTextContent('Category: machinery');
    expect(within(point).getAllByText('Task: quote')).toHaveLength(1);
    expect(within(point).getAllByText('Category: machinery')).toHaveLength(1);
    expect(point).not.toHaveTextContent('Context: task=quote');
    expect(point).toHaveTextContent('Revision 2');
    expect(point).toHaveTextContent('Eligibility and approval live on the source assignment');
    expect(within(point).getByTestId('learned-journal-formula-run-link')).toHaveAttribute(
      'href',
      '/assignments?run=run-dake%2F1'
    );
    expect(within(section).queryByTestId('learned-freight-guidance')).not.toBeInTheDocument();
    expect(point.textContent).not.toContain('maximum');
    expect(section.className).toContain('text-card-foreground');
    expect(within(section).queryByRole('button', { name: /approve|reject|promote/i })).not.toBeInTheDocument();
    expect(mockApi.approveTrainingProposal).not.toHaveBeenCalled();
  });

  it('ignores a late proposal response after the selected agent changes', async () => {
    let resolveOld: (value: unknown) => void = () => {};
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) =>
      Promise.resolve(
        hint === 'agent-2'
          ? makeContext({
            agent: { id: 'agent-2', name: 'Hire Two', tier: 'student', confidence: 0.4, domain: 'email' },
            pending_proposal: null,
          })
          : makeContext()
      )
    );
    mockApi.listTrainingProposals.mockImplementation((opts: { agentId?: string }) => {
      if (opts?.agentId === 'agent-1') {
        return new Promise((resolve) => {
          resolveOld = resolve;
        });
      }
      return Promise.resolve([proposal({
        id: 'prop-agent-2',
        agent_id: 'agent-2',
        agent_name: 'Hire Two',
        title: 'Agent two approved',
        status: 'approved',
        approved_by: 'ctx-lead',
        approved_at: '2026-10-04T10:00:00+00:00',
      })]);
    });
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(mockApi.listTrainingProposals).toHaveBeenCalledWith({
      agentId: 'agent-1',
      limit: 50,
    }));

    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    await waitFor(() =>
      expect(screen.getByTestId('learned-approved-proposals')).toHaveTextContent(
        'Agent two approved'
      )
    );

    await act(async () => {
      resolveOld([proposal({
        id: 'prop-agent-1-late',
        title: 'Agent one late approved',
        status: 'approved',
      })]);
    });
    expect(screen.queryByText('Agent one late approved')).not.toBeInTheDocument();
    expect(screen.getByTestId('learned-approved-proposals')).toHaveTextContent(
      'Agent two approved'
    );
  });

  it('collapses navigation, secondary metadata, and empty proposal groups into native disclosures', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext({
      pending_proposal: null,
      teaching_points: [{
        id: 'tp-formula-disclosure',
        source: 'teacher',
        topic: 'formula_guidance',
        text: 'Use the reviewed freight formula for machinery quotes.',
        learned_at: '2026-10-01T10:00:00+00:00',
        edited_at: '2026-10-02T10:00:00+00:00',
        revision: 2,
        context: { task: 'quote', category: 'machinery' },
        reviewed_formula: true,
        reviewed_formula_source_run_id: 'run-dake-9',
        canvas: { canvas_id: 'cv-1', name: 'Q4 quotes', canvas_type: 'document', label: 'Document' },
      }],
    }));
    mockApi.listTrainingProposals.mockResolvedValue([]);
    render(<TrainingPanel canvasId="cv-1" />);

    const section = await screen.findByTestId('what-atom-learned');
    await waitFor(() =>
      expect(within(section).getByTestId('learned-proposals-empty')).toBeInTheDocument()
    );

    // Navigation lives in a closed native disclosure; every existing link survives.
    const navDisclosure = within(section).getByTestId('learned-nav-disclosure');
    expect(navDisclosure.tagName).toBe('DETAILS');
    expect(navDisclosure).not.toHaveAttribute('open');
    expect(navDisclosure.querySelector('summary')).toHaveTextContent('Review and audit links');
    const nav = within(navDisclosure).getByTestId('learned-cross-links');
    expect(nav.tagName).toBe('NAV');
    expect(within(nav).getByTestId('learned-link-learning')).toHaveAttribute('href', '/learning');
    expect(within(nav).getByTestId('learned-link-approvals')).toHaveAttribute('href', '/approvals');
    expect(within(nav).getByTestId('learned-link-assignments')).toHaveAttribute(
      'href',
      '/assignments?agent=agent-1'
    );
    expect(within(nav).getByTestId('learned-link-audit')).toHaveAttribute('href', '/audit-trail');
    expect(within(nav).getByTestId('learned-link-journal')).toHaveAttribute('href', '#teaching-points');
    expect(within(nav).getByTestId('learned-link-playbooks')).toHaveAttribute('href', '#playbook-section');

    // Empty pending/approved/other groups collapse into one concise line.
    expect(within(section).queryByTestId('learned-pending-proposals')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-approved-proposals')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-other-proposals')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-pending-empty')).not.toBeInTheDocument();
    expect(within(section).queryByTestId('learned-approved-empty')).not.toBeInTheDocument();
    expect(within(section).queryByText(/Pending review \(0\)/)).not.toBeInTheDocument();
    expect(within(section).queryByText(/Approved \/ executed scope \(0\)/)).not.toBeInTheDocument();
    const empty = within(section).getByTestId('learned-proposals-empty');
    expect(empty).toHaveTextContent(
      'No pending reviews or approved training proposals recorded for this agent.'
    );
    expect(empty.className).toContain('text-sm');

    // Journal secondary metadata is a closed disclosure, while the historical
    // label, formula scope, source evidence link, and restriction stay visible outside it.
    const point = within(section).getByTestId('learned-journal-point');
    const metadata = within(point).getByTestId('learned-journal-point-more');
    expect(metadata.tagName).toBe('DETAILS');
    expect(metadata).not.toHaveAttribute('open');
    expect(within(point).getByTestId('learned-journal-formula-label')).toHaveTextContent(
      'Historical Mentor-reviewed workbook guidance'
    );
    const guidance = within(point).getByText('Use the reviewed freight formula for machinery quotes.');
    expect(guidance.className).toContain('text-base');
    expect(guidance.closest('details')).toBeNull();
    expect(within(point).getByText('Task: quote').closest('details')).toBeNull();
    expect(within(point).getByText('Category: machinery').closest('details')).toBeNull();
    const sourceLink = within(point).getByTestId('learned-journal-formula-run-link');
    expect(sourceLink).toHaveAttribute('href', '/assignments?run=run-dake-9');
    expect(sourceLink.closest('details')).toBeNull();
    const formulaNote = within(point).getByTestId('learned-journal-formula-note');
    expect(formulaNote.closest('details')).toBeNull();
    expect(formulaNote).toHaveTextContent(
      /Approval is not inferred from this entry\. Eligibility and approval live on the source assignment\./
    );
    expect(formulaNote.className).toContain('text-sm');
    expect(within(section).queryByTestId('learned-freight-guidance')).not.toBeInTheDocument();

    // Readable type scale everywhere: 16px primary, 14px supporting, no 12px body text.
    expect(section.className).toContain('text-base');
    expect(section.querySelectorAll('.text-xs')).toHaveLength(0);
    expect(section.querySelectorAll('details[open]')).toHaveLength(0);
  });
});
