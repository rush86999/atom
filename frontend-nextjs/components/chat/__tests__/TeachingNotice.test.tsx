/**
 * TeachingNotice — the inline "train the agent from chat" card.
 *
 * Locks the contract the two chat surfaces depend on:
 * - `/teach` confirmations render as a saved lesson
 * - a DETECTED cue renders as a one-click confirmation and writes nothing
 *   until the human clicks Save (lessons are permanent prompt instructions)
 * - no attached agent -> the picker, and picking one only selects THAT agent
 *   for review; an explicit Save is still required to write
 * - inline save goes through the existing teachAgent channel
 */

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('@/lib/maturity-api', () => ({
  __esModule: true,
  teachAgent: jest.fn(),
  deleteTeachingPoint: jest.fn(),
}));

// Actual-fetch payload tests below load the real maturity-api module; keep its
// network boundary under our control without touching the component mock.
const mockApiFetch = jest.fn();
jest.mock('@/lib/api-client', () => ({
  __esModule: true,
  apiClient: { fetch: (...args: unknown[]) => mockApiFetch(...args) },
}));

// Role drives UI visibility only (the backend gates removal at TEAM_LEAD+);
// mutable so a test can flip the viewer between supervisor and member.
let mockIsSupervisor = false;
jest.mock('@/lib/user-role', () => ({
  __esModule: true,
  useUserRole: () => ({
    role: mockIsSupervisor ? 'team_lead' : 'member',
    userId: 'u1',
    level: mockIsSupervisor ? 4 : 3,
    isSupervisor: mockIsSupervisor,
    isAdmin: false,
    loading: false,
  }),
}));

import { teachAgent, deleteTeachingPoint } from '@/lib/maturity-api';
import { TeachingNotice, TeachingNoticeData } from '../TeachingNotice';

const mockTeach = teachAgent as jest.Mock;
const mockDelete = deleteTeachingPoint as jest.Mock;
const actualTeachAgent = (
  jest.requireActual('@/lib/maturity-api') as typeof import('@/lib/maturity-api')
).teachAgent;

const okGlobal = { status: 'ok', scope: 'global', goal_id: null };
const okGoal = (goalId: string) => ({ status: 'ok', scope: 'goal', goal_id: goalId });

const notice = (overrides: Partial<TeachingNoticeData> = {}): TeachingNoticeData => ({
  status: 'suggested',
  lesson: 'Always CC the lead on quotes',
  message: 'Save this as a permanent lesson for Learner?',
  agent: { id: 'a1', name: 'Learner', status: 'student' },
  ...overrides,
});

beforeEach(() => {
  mockTeach.mockReset();
  mockTeach.mockResolvedValue(okGlobal);
  mockDelete.mockReset();
  mockDelete.mockResolvedValue(undefined);
  mockApiFetch.mockReset();
  mockIsSupervisor = false;
});

describe('TeachingNotice', () => {
  it('renders a save confirmation for a lesson taught with /teach', () => {
    render(<TeachingNotice notice={notice({
      status: 'saved',
      message: '✓ Learned — Learner will apply this to all of their work.',
    })} />);

    const card = screen.getByTestId('teaching-saved');
    expect(card).toHaveTextContent('Learner');
    expect(card).toHaveTextContent('Always CC the lead on quotes');
  });

  it('renders a detected cue as a confirmation, not a saved lesson', () => {
    render(<TeachingNotice notice={notice()} />);

    expect(screen.getByTestId('teaching-suggestion')).toHaveTextContent('Always CC the lead on quotes');
    // Nothing is written until the human confirms.
    expect(mockTeach).not.toHaveBeenCalled();
  });

  it('saves the lesson through teachAgent on confirm and flips to saved', async () => {
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-1' })} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Always CC the lead on quotes', undefined, 'cv-1',
    ));
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
  });

  it('dismissing writes nothing', () => {
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-dismiss'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
  });

  it('offers the agent picker when no agent is attached; picking one only opens the review', () => {
    render(<TeachingNotice notice={notice({
      status: 'needs_agent',
      agent: undefined,
      message: 'Pick one below.',
      agents: [
        { id: 'a1', name: 'Sales Assistant', status: 'student' },
        { id: 'a2', name: 'Finance Intern', status: 'intern' },
      ],
    })} />);

    expect(screen.getByTestId('teaching-needs-agent')).toHaveTextContent('Pick one below.');
    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-suggestion')).toHaveTextContent('Always CC the lead on quotes');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Finance Intern');
    expect(screen.getByTestId('teaching-edit')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-save')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-dismiss')).toBeInTheDocument();
    expect(screen.queryByTestId('teaching-needs-agent')).not.toBeInTheDocument();
  });

  it('surfaces an unconfirmed save honestly instead of claiming success or no change', async () => {
    mockTeach.mockRejectedValue(new Error('boom'));
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/could not be confirmed/i);
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(error).not.toHaveTextContent(/nothing was changed/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
  });

  it('reports an already-known lesson as a duplicate', () => {
    render(<TeachingNotice notice={notice({ status: 'duplicate', message: "That's already one of Learner's lessons." })} />);
    expect(screen.getByTestId('teaching-duplicate')).toHaveTextContent(
      "That's already one of Learner's lessons.",
    );
  });
});

/**
 * Inline Undo. Deletion is a training-state mutation (the lesson stops
 * shaping work from the next turn on), so the backend gates it at TEAM_LEAD+.
 * The card must offer Undo only to a supervisor AND only when it holds the
 * teaching-point handle — a member would just collect a 403.
 */
describe('TeachingNotice undo (supervisor-only)', () => {
  const saved = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    status: 'saved',
    message: '✓ Learned.',
    teaching_point_id: 'tp-1',
    ...overrides,
  });

  it('hides Undo from a non-supervisor', () => {
    mockIsSupervisor = false;
    render(<TeachingNotice notice={saved()} />);
    expect(screen.queryByTestId('teaching-undo')).not.toBeInTheDocument();
  });

  it('hides Undo when the card has no teaching-point handle', () => {
    mockIsSupervisor = true;
    render(<TeachingNotice notice={saved({ teaching_point_id: null })} />);
    expect(screen.queryByTestId('teaching-undo')).not.toBeInTheDocument();
  });

  it('removes the lesson and reports it for a supervisor', async () => {
    mockIsSupervisor = true;
    render(<TeachingNotice notice={saved()} />);

    fireEvent.click(screen.getByTestId('teaching-undo'));

    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith('a1', 'tp-1'));
    expect(await screen.findByTestId('teaching-undone')).toHaveTextContent("won't use it");
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
  });

  it('surfaces a failed undo instead of pretending it worked', async () => {
    mockIsSupervisor = true;
    mockDelete.mockRejectedValue(new Error('Only supervisors can delete a teaching point'));
    render(<TeachingNotice notice={saved()} />);

    fireEvent.click(screen.getByTestId('teaching-undo'));

    await waitFor(() => expect(screen.getByTestId('teaching-undo-error')).toHaveTextContent(
      'Only supervisors can delete a teaching point',
    ));
    expect(screen.getByTestId('teaching-saved')).toBeInTheDocument();
    expect(screen.queryByTestId('teaching-undone')).not.toBeInTheDocument();
  });

  it('carries the teaching-point handle returned by an inline save', async () => {
    // The confirm-first card must gain Undo after the click that creates the
    // lesson — that requires /teach to return teaching_point_id.
    mockIsSupervisor = true;
    mockTeach.mockResolvedValue({ ...okGlobal, teaching_point_id: 'tp-new' });
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-saved');

    fireEvent.click(screen.getByTestId('teaching-undo'));
    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith('a1', 'tp-new'));
  });
});

/**
 * Goal-scoped lessons (2026-09-11). "Some teaching points are goal specific
 * and other can be generalized" — when a lesson lands on ONE goal, the card
 * must say so and offer the one-click widen; the backend allows widening
 * (goal → global) but blocks narrowing, so this direction always works.
 */
describe('TeachingNotice goal scope', () => {
  const scoped = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    status: 'saved',
    message: '✓ Learned — scoped to this goal.',
    teaching_point_id: 'tp-1',
    scope: 'goal',
    goal_id: 'g1',
    goal_title: 'Acme quote',
    ...overrides,
  });

  it('names the goal it is scoped to', () => {
    render(<TeachingNotice notice={scoped()} />);
    const scope = screen.getByTestId('teaching-scope');
    expect(scope).toHaveTextContent('Acme quote');
    expect(scope).toHaveTextContent('this goal');
  });

  it('marks an INFERRED scope as inferred', () => {
    render(<TeachingNotice notice={scoped({ goal_inferred: true })} />);
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
  });

  it('says nothing about scope for a global lesson', () => {
    render(<TeachingNotice notice={notice({
      status: 'saved', message: '✓ Learned.', scope: 'global',
    })} />);
    expect(screen.queryByTestId('teaching-scope')).not.toBeInTheDocument();
  });

  it('widens a goal lesson to all work through teachAgent', async () => {
    mockIsSupervisor = true;
    render(<TeachingNotice notice={scoped()} />);

    fireEvent.click(screen.getByTestId('teaching-widen'));

    // Global re-teach: no scope/goal arguments.
    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Always CC the lead on quotes'));
    await waitFor(() => expect(
      screen.queryByTestId('teaching-scope'),
    ).not.toBeInTheDocument());
  });

  it('surfaces a failed widen instead of pretending', async () => {
    mockIsSupervisor = true;
    mockTeach.mockRejectedValue(new Error('nope'));
    render(<TeachingNotice notice={scoped()} />);

    fireEvent.click(screen.getByTestId('teaching-widen'));

    await waitFor(() => expect(
      screen.getByTestId('teaching-undo-error'),
    ).toHaveTextContent('nope'));
    expect(screen.getByTestId('teaching-scope')).toBeInTheDocument();
  });
});

/**
 * Goal-scoped suggestions now save genuinely limited to that one goal, but
 * only after an explicit confirmation naming both goal and recipient. Every
 * malformed/inferred/contradictory/blank goal reference fails closed — never
 * global — and the backend must echo the exact scope + goal_id.
 */
describe('TeachingNotice goal-scoped suggestion save', () => {
  const goalSuggested = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    scope: 'goal',
    goal_id: 'g1',
    goal_title: 'Acme quote',
    ...overrides,
  });

  it('requires explicit confirmation naming the goal and recipient, then saves with goal scope opts', async () => {
    const onTaught = jest.fn();
    mockTeach.mockResolvedValueOnce(okGoal('g1'));
    render(<TeachingNotice notice={goalSuggested({ canvas_id: 'cv-goal' })} onTaught={onTaught} />);

    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('For Learner');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.queryByTestId('teaching-goal-save-blocked')).not.toBeInTheDocument();

    const confirm = screen.getByTestId('teaching-goal-confirm') as HTMLInputElement;
    expect(confirm).not.toBeChecked();
    expect(confirm.closest('label')).toHaveTextContent('Learner');
    expect(confirm.closest('label')).toHaveTextContent('Acme quote');

    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();

    fireEvent.click(confirm);
    expect(confirm).toBeChecked();
    expect(save).toBeEnabled();
    fireEvent.click(save);

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1',
      'Always CC the lead on quotes',
      undefined,
      'cv-goal',
      { scope: 'goal', goalId: 'g1' },
    ));
    const saved = await screen.findByTestId('teaching-saved');
    expect(saved).toHaveTextContent('Learner');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).not.toHaveTextContent('inferred');
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({
      status: 'saved',
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
      goal_inferred: false,
    }));
  });

  it('preserves inferred label, goal scope, draft and confirmation through editing and a retry', async () => {
    const onTaught = jest.fn();
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(okGoal('g1'));
    render(<TeachingNotice
      notice={goalSuggested({ goal_inferred: true, canvas_id: 'cv-inferred' })}
      onTaught={onTaught}
    />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');

    const confirm = screen.getByTestId('teaching-goal-confirm') as HTMLInputElement;
    fireEvent.click(confirm);
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited inferred-goal lesson' },
    });

    // Editing changes only the wording, never the scope or inferred label.
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    expect(confirm).toBeChecked();

    fireEvent.click(screen.getByTestId('teaching-save'));
    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue('Edited inferred-goal lesson');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    expect(screen.getByTestId('teaching-goal-confirm')).toBeChecked();
    expect(mockTeach).toHaveBeenNthCalledWith(
      1,
      'a1',
      'Edited inferred-goal lesson',
      undefined,
      'cv-inferred',
      { scope: 'goal', goalId: 'g1' },
    );

    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2,
      'a1',
      'Edited inferred-goal lesson',
      undefined,
      'cv-inferred',
      { scope: 'goal', goalId: 'g1' },
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Edited inferred-goal lesson');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({
      status: 'saved',
      lesson: 'Edited inferred-goal lesson',
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
      goal_inferred: true,
    }));
  });

  it('treats an inferred goal reference with id and title but no scope as goal-scoped, never global', async () => {
    mockTeach.mockResolvedValueOnce(okGoal('g1'));
    render(<TeachingNotice notice={notice({
      scope: undefined,
      goal_id: 'g1',
      goal_title: 'Acme quote',
      goal_inferred: true,
    })} />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    fireEvent.click(screen.getByTestId('teaching-goal-confirm'));
    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1',
      'Always CC the lead on quotes',
      undefined,
      undefined,
      { scope: 'goal', goalId: 'g1' },
    ));
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
  });

  it.each<[string, Record<string, unknown>]>([
    ['missing echo', { status: 'ok' }],
    ['wrong goal id', { status: 'ok', scope: 'goal', goal_id: 'g2' }],
    ['missing goal id', { status: 'ok', scope: 'goal' }],
    ['contradictory global echo', okGlobal],
  ])('never shows saved on an unexpected goal-save result: %s', async (_label, response) => {
    const onTaught = jest.fn();
    mockTeach.mockResolvedValueOnce(response);
    render(<TeachingNotice notice={goalSuggested()} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-goal-confirm'));
    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/check Training/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-goal-confirm')).toBeChecked();
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(onTaught).not.toHaveBeenCalled();
  });

  it.each<[string, Record<string, unknown>]>([
    ['missing echo', { status: 'ok' }],
    ['missing scope on global echo', { status: 'ok', goal_id: null }],
    ['missing goal id on global echo', { status: 'ok', scope: 'global' }],
    ['goal echo on a global save', { status: 'ok', scope: 'goal', goal_id: 'g1' }],
    ['non-null goal id on global echo', { status: 'ok', scope: 'global', goal_id: 'g1' }],
  ])('never shows saved on an unexpected global-save result: %s', async (_label, response) => {
    mockTeach.mockResolvedValueOnce(response);
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/check Training/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
  });

  it.each<[string, Partial<TeachingNoticeData>]>([
    ['missing goal id', { scope: 'goal', goal_title: 'Acme quote' }],
    ['blank goal id', { scope: 'goal', goal_id: '   ', goal_title: 'Acme quote' }],
    ['missing goal title', { scope: 'goal', goal_id: 'g1' }],
    ['blank goal title', { scope: 'goal', goal_id: 'g1', goal_title: '  ' }],
    ['contradictory global scope with goal id', { scope: 'global', goal_id: 'g1', goal_title: 'Acme quote' }],
    ['goal id without explicit goal scope', { scope: undefined, goal_id: 'g1', goal_title: 'Acme quote' }],
    ['inferred goal without goal id', { scope: 'goal', goal_inferred: true, goal_title: 'Acme quote' }],
    ['inferred goal on global scope', { scope: 'global', goal_inferred: true, goal_title: 'Acme quote' }],
  ])('blocks invalid goal references instead of defaulting to global: %s', (_label, fields) => {
    render(<TeachingNotice notice={notice(fields)} />);

    expect(screen.getByTestId('teaching-scope')).not.toHaveTextContent(/global/i);
    expect(screen.getByTestId('teaching-goal-save-blocked')).toHaveTextContent(/goal/i);
    expect(screen.getByTestId('teaching-goal-save-blocked')).toHaveTextContent(/global/i);
    expect(screen.queryByTestId('teaching-goal-confirm')).not.toBeInTheDocument();
    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();
  });

  it('keeps a malformed goal reference blocked after editing the lesson text', () => {
    render(<TeachingNotice notice={goalSuggested({ goal_id: '  ', goal_inferred: true })} />);

    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited but still malformed goal' },
    });
    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-save'));
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-scope')).not.toHaveTextContent(/global/i);
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
  });

  it('keeps a goal-scoped needs_agent notice blocked from every agent option', () => {
    render(<TeachingNotice notice={notice({
      status: 'needs_agent',
      agent: undefined,
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
      goal_inferred: true,
      message: 'Pick one below.',
      agents: [
        { id: 'a1', name: 'Sales Assistant', status: 'student' },
        { id: 'a2', name: 'Finance Intern', status: 'intern' },
      ],
    })} />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    expect(screen.getByTestId('teaching-goal-save-blocked')).toHaveTextContent(/global/i);
    for (const id of ['a1', 'a2']) {
      const option = screen.getByTestId(`teaching-agent-option-${id}`);
      expect(option).toBeDisabled();
      fireEvent.click(option);
    }
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
  });

  it('still allows a global suggested lesson to be edited and saved globally', async () => {
    render(<TeachingNotice notice={notice({ scope: 'global' })} />);

    expect(screen.queryByTestId('teaching-goal-save-blocked')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-goal-confirm')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Close the books on the fifth business day' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Close the books on the fifth business day', undefined, undefined,
    ));
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
  });

  it('keeps an already saved goal-scoped lesson and its explicit widen action intact', async () => {
    mockIsSupervisor = true;
    render(<TeachingNotice notice={notice({
      status: 'saved',
      message: '✓ Learned — scoped to this goal.',
      teaching_point_id: 'tp-1',
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
    })} />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.queryByTestId('teaching-goal-save-blocked')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teaching-widen'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Always CC the lead on quotes',
    ));
    expect(screen.getByTestId('teaching-undo')).toBeInTheDocument();
  });

  it('does not treat an unconfirmed widen echo as global', async () => {
    mockIsSupervisor = true;
    mockTeach.mockResolvedValueOnce({ status: 'ok' });
    render(<TeachingNotice notice={notice({
      status: 'saved',
      message: '✓ Learned — scoped to this goal.',
      teaching_point_id: 'tp-1',
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
    })} />);

    fireEvent.click(screen.getByTestId('teaching-widen'));

    await waitFor(() => expect(
      screen.getByTestId('teaching-undo-error'),
    ).toHaveTextContent(/check Training/i));
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
  });
});

/**
 * The real maturity-api teachAgent must put scope/goal_id at the TOP LEVEL of
 * the fetch JSON payload and keep legacy global payloads unchanged.
 */
describe('teachAgent fetch payload', () => {
  const jsonResponse = (body: unknown) => ({
    ok: true,
    status: 200,
    json: async () => body,
  }) as Response;

  it('sends goal scope and goal_id at the top level and unwraps echoed data', async () => {
    mockApiFetch.mockResolvedValueOnce(jsonResponse({
      success: true,
      data: { status: 'ok', scope: 'goal', goal_id: 'g1', teaching_point_id: 'tp-1' },
    }));

    const result = await actualTeachAgent(
      'a1',
      'Always CC the lead on quotes',
      undefined,
      'cv-1',
      { scope: 'goal', goalId: ' g1 ' },
    );

    expect(mockApiFetch).toHaveBeenCalledTimes(1);
    const [url, init] = mockApiFetch.mock.calls[0] as [string, { method: string; body: string }];
    expect(url).toBe('/api/agents/a1/teach');
    expect(init.method).toBe('POST');
    const payload = JSON.parse(init.body);
    expect(payload).toMatchObject({
      lesson: 'Always CC the lead on quotes',
      canvas_id: 'cv-1',
      scope: 'goal',
      goal_id: 'g1',
    });
    expect(result).toMatchObject({ status: 'ok', scope: 'goal', goal_id: 'g1' });
  });

  it('accepts the goal_id wire-name opts alias and still sends it top level', async () => {
    mockApiFetch.mockResolvedValueOnce(jsonResponse({
      success: true,
      data: { status: 'ok', scope: 'goal', goal_id: 'g1' },
    }));

    await actualTeachAgent('a1', 'Alias lesson', undefined, undefined, {
      scope: 'goal',
      goal_id: 'g1',
    });

    const [, init] = mockApiFetch.mock.calls[0] as [string, { body: string }];
    const payload = JSON.parse(init.body);
    expect(payload.scope).toBe('goal');
    expect(payload.goal_id).toBe('g1');
  });

  it('leaves a legacy global call payload free of scope and goal_id', async () => {
    mockApiFetch.mockResolvedValueOnce(jsonResponse({
      success: true,
      data: { status: 'ok', scope: 'global', goal_id: null },
    }));

    await actualTeachAgent('a1', 'Global lesson', undefined, 'cv-2');

    const [, init] = mockApiFetch.mock.calls[0] as [string, { body: string }];
    const payload = JSON.parse(init.body);
    expect(payload).toMatchObject({ lesson: 'Global lesson', canvas_id: 'cv-2' });
    expect(payload).not.toHaveProperty('scope');
    expect(payload).not.toHaveProperty('goal_id');
  });

  it.each<[string, Parameters<typeof actualTeachAgent>[4]]>([
    ['goal scope without goal id', { scope: 'goal' }],
    ['goal scope with blank goal id', { scope: 'goal', goalId: '   ' }],
    ['goal id without goal scope', { goalId: 'g1' }],
    ['contradictory global scope with goal id', { scope: 'global', goalId: 'g1' }],
  ])('refuses contradictory/incomplete goal opts before fetch: %s', async (_label, opts) => {
    await expect(actualTeachAgent(
      'a1',
      'Lesson',
      undefined,
      undefined,
      opts,
    )).rejects.toThrow();
    expect(mockApiFetch).not.toHaveBeenCalled();
  });
});

/**
 * Inline correction and recipient/scope clarity. A detected business fact can
 * be corrected before it becomes a permanent lesson, but only the explicit
 * Save lesson action writes; cancel, dismiss, blank input, and typing do not.
 */
describe('TeachingNotice editable lessons and scope clarity', () => {
  it('shows who will learn and the global scope before saving, at readable size', () => {
    render(<TeachingNotice notice={notice()} />);

    const card = screen.getByTestId('teaching-suggestion');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('For Learner');
    const scope = screen.getByTestId('teaching-scope');
    expect(scope).toHaveTextContent(/global/i);
    expect(scope).toHaveTextContent("all of Learner's work");
    expect(card).toHaveClass('text-sm');
    expect(screen.getByTestId('teaching-save')).toHaveClass('text-sm');
    expect(card).not.toHaveTextContent(/permission|approved|allowed/i);
  });

  it('saves trimmed corrected text and passes it to the saved card and callback', async () => {
    const onTaught = jest.fn();
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-1' })} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    const textarea = screen.getByLabelText('Lesson');
    expect(textarea).toHaveValue('Always CC the lead on quotes');
    fireEvent.change(textarea, {
      target: { value: '  Close the books on the fifth business day  ' },
    });

    // Typing alone writes nothing.
    expect(mockTeach).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Close the books on the fifth business day', undefined, 'cv-1',
    ));
    const saved = await screen.findByTestId('teaching-saved');
    expect(saved).toHaveTextContent('Close the books on the fifth business day');
    expect(saved).not.toHaveTextContent('Always CC the lead on quotes');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Learner');
    expect(screen.getByTestId('teaching-saved-scope')).toHaveTextContent(/global/i);
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({
      status: 'saved',
      lesson: 'Close the books on the fifth business day',
      agent: expect.objectContaining({ id: 'a1', name: 'Learner' }),
    }));
  });

  it('cancel restores the original lesson and writes nothing', () => {
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'A different fact' },
    });
    fireEvent.click(screen.getByTestId('teaching-edit-cancel'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Lesson')).not.toBeInTheDocument();
    const card = screen.getByTestId('teaching-suggestion');
    expect(card).toHaveTextContent('Always CC the lead on quotes');
    expect(card).not.toHaveTextContent('A different fact');
  });

  it('disables save for a blank correction and never sends whitespace', () => {
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    const textarea = screen.getByLabelText('Lesson');
    fireEvent.change(textarea, { target: { value: '   \n\t ' } });

    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();

    fireEvent.change(textarea, { target: { value: '  A real fact  ' } });
    expect(screen.getByTestId('teaching-save')).toBeEnabled();
    expect(mockTeach).not.toHaveBeenCalled();
  });

  it('dismissing while editing writes nothing', () => {
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Do not save me' },
    });
    fireEvent.click(screen.getByTestId('teaching-dismiss'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
  });

  it('disables save, cancel, dismiss and the textarea while saving a correction', async () => {
    let resolveSave: (value: typeof okGlobal) => void = () => {};
    mockTeach.mockImplementation(() => new Promise<typeof okGlobal>((resolve) => {
      resolveSave = resolve;
    }));
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    const textarea = screen.getByLabelText('Lesson');
    fireEvent.change(textarea, { target: { value: 'Saved after the wait' } });
    fireEvent.click(screen.getByTestId('teaching-save'));

    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    expect(save).toHaveTextContent('Saving…');
    expect(textarea).toBeDisabled();
    expect(screen.getByTestId('teaching-edit-cancel')).toBeDisabled();
    expect(screen.getByTestId('teaching-dismiss')).toBeDisabled();
    expect(mockTeach).toHaveBeenCalledTimes(1);

    resolveSave(okGlobal);
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Saved after the wait');
  });

  it('disables the suggested-card actions while the first save is in flight', async () => {
    let resolveSave: (value: typeof okGlobal) => void = () => {};
    mockTeach.mockImplementation(() => new Promise<typeof okGlobal>((resolve) => {
      resolveSave = resolve;
    }));
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    expect(screen.getByTestId('teaching-edit')).toBeDisabled();
    expect(screen.getByTestId('teaching-dismiss')).toBeDisabled();
    expect(mockTeach).toHaveBeenCalledTimes(1);

    resolveSave(okGlobal);
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
  });
});

/**
 * Lessons are never silently truncated. The client refuses to send more than
 * 2000 trimmed characters and tells the user how many there are and how many
 * to remove; shortening to exactly 2000 remains saveable.
 */
describe('TeachingNotice lesson length limit', () => {
  const maxLesson = `${'A'.repeat(1999)}Z`;

  it('blocks saving an original lesson over 2000 characters with count and correction help', () => {
    render(<TeachingNotice notice={notice({ lesson: 'A'.repeat(2001) })} />);

    expect(screen.getByTestId('teaching-character-count')).toHaveTextContent('2001 / 2000 characters');
    expect(screen.getByTestId('teaching-length-error')).toHaveTextContent('remove 1 character to save');
    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();
  });

  it('blocks an over-limit correction without truncating it and saves once shortened to exactly 2000', async () => {
    const onTaught = jest.fn();
    const tooLong = 'B'.repeat(2001);
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-limit' })} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), { target: { value: tooLong } });

    expect(screen.getByTestId('teaching-edit-input')).toHaveValue(tooLong);
    expect(screen.getByTestId('teaching-character-count')).toHaveTextContent('2001 / 2000 characters');
    expect(screen.getByTestId('teaching-length-error')).toHaveTextContent('remove 1 character to save');
    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Lesson'), { target: { value: maxLesson } });

    expect(screen.getByTestId('teaching-character-count')).toHaveTextContent('2000 / 2000 characters');
    expect(screen.queryByTestId('teaching-length-error')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-save')).toBeEnabled();
    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', maxLesson, undefined, 'cv-limit',
    ));
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({ lesson: maxLesson }));
  });

  it('counts the trimmed lesson that is actually sent, so surrounding whitespace does not block it', async () => {
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: `  ${maxLesson}  ` },
    });

    expect(screen.getByTestId('teaching-character-count')).toHaveTextContent('2000 / 2000 characters');
    expect(screen.getByTestId('teaching-save')).toBeEnabled();
    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a1', maxLesson, undefined, undefined,
    ));
  });

  it('blocks over-limit saves from every agent picker option', () => {
    render(<TeachingNotice notice={notice({
      status: 'needs_agent',
      agent: undefined,
      lesson: 'C'.repeat(2005),
      message: 'Pick one below.',
      agents: [
        { id: 'a1', name: 'Sales Assistant', status: 'student' },
        { id: 'a2', name: 'Finance Intern', status: 'intern' },
      ],
    })} />);

    expect(screen.getByTestId('teaching-character-count')).toHaveTextContent('2005 / 2000 characters');
    expect(screen.getByTestId('teaching-length-error')).toHaveTextContent('remove 5 characters to save');
    for (const id of ['a1', 'a2']) {
      const option = screen.getByTestId(`teaching-agent-option-${id}`);
      expect(option).toBeDisabled();
      fireEvent.click(option);
    }
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
  });
});

/**
 * A rejected or skipped save must not collapse the card into a dead error
 * notice: the edited draft, recipient and canvas stay put, the error is clear
 * and retryable, and only an explicit retry or cancel moves the card on.
 */
describe('TeachingNotice rejected and skipped saves are retryable', () => {
  it('preserves an edited draft, recipient and canvas after a rejected save and retries on request', async () => {
    const onTaught = jest.fn();
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-retry' })} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Corrected lesson that must survive a failure' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/could not be confirmed/i);
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(error).not.toHaveTextContent(/nothing was changed/i);
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue(
      'Corrected lesson that must survive a failure',
    );
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Learner');
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Try again');
    expect(onTaught).not.toHaveBeenCalled();
    expect(mockTeach).toHaveBeenCalledTimes(1);
    expect(mockTeach).toHaveBeenNthCalledWith(
      1, 'a1', 'Corrected lesson that must survive a failure', undefined, 'cv-retry',
    );

    // Nothing retries on its own; the second call is the explicit retry.
    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2, 'a1', 'Corrected lesson that must survive a failure', undefined, 'cv-retry',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent(
      'Corrected lesson that must survive a failure',
    );
    expect(onTaught).toHaveBeenCalledTimes(1);
  });

  it('clears the error while retrying and keeps the draft locked during the retry', async () => {
    let resolveRetry: (value: typeof okGlobal) => void = () => {};
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockImplementationOnce(() => new Promise<typeof okGlobal>((resolve) => {
        resolveRetry = resolve;
      }));
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-pending' })} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Retry this correction' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-notice');

    fireEvent.click(screen.getByTestId('teaching-save'));

    expect(screen.queryByTestId('teaching-notice')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-edit-input')).toBeDisabled();
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue('Retry this correction');
    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Saving…');
    expect(screen.getByTestId('teaching-edit-cancel')).toBeDisabled();
    expect(screen.getByTestId('teaching-dismiss')).toBeDisabled();

    resolveRetry(okGlobal);
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Retry this correction');
  });

  it('cancels a failed correction, clears the error and restores the original lesson without saving', async () => {
    mockTeach.mockRejectedValue(new Error('network down'));
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Draft to abandon' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-notice');

    fireEvent.click(screen.getByTestId('teaching-edit-cancel'));

    expect(screen.queryByTestId('teaching-notice')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Lesson')).not.toBeInTheDocument();
    const card = screen.getByTestId('teaching-suggestion');
    expect(card).toHaveTextContent('Always CC the lead on quotes');
    expect(card).not.toHaveTextContent('Draft to abandon');
    expect(mockTeach).toHaveBeenCalledTimes(1);
  });

  it('treats a skipped save as definitely not saved and retries with the same edited draft and canvas', async () => {
    const onTaught = jest.fn();
    mockTeach
      .mockResolvedValueOnce({ status: 'skipped' })
      .mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-skipped' })} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited lesson whose save was skipped' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent("couldn't save");
    expect(error).toHaveTextContent(/nothing was changed/i);
    expect(error).not.toHaveTextContent(/could not be confirmed/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue(
      'Edited lesson whose save was skipped',
    );
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Learner');
    expect(onTaught).not.toHaveBeenCalled();
    expect(mockTeach).toHaveBeenNthCalledWith(
      1, 'a1', 'Edited lesson whose save was skipped', undefined, 'cv-skipped',
    );

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2, 'a1', 'Edited lesson whose save was skipped', undefined, 'cv-skipped',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent(
      'Edited lesson whose save was skipped',
    );
    expect(onTaught).toHaveBeenCalledTimes(1);
  });

  it('reports an explicit rejection as not saved rather than unconfirmed', async () => {
    mockTeach.mockResolvedValueOnce({ status: 'rejected' });
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent("couldn't save");
    expect(error).toHaveTextContent(/nothing was changed/i);
    expect(error).not.toHaveTextContent(/could not be confirmed/i);
    expect(screen.queryByTestId('teaching-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
  });

  it('does not report a parent callback exception as a save failure after the lesson saved', async () => {
    const onTaught = jest.fn(() => {
      throw new Error('parent refresh failed');
    });
    mockTeach.mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={notice()} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
    expect(onTaught).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('teaching-notice')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-save-error')).not.toBeInTheDocument();
    expect(mockTeach).toHaveBeenCalledTimes(1);
  });

  it('preserves the suggestion, recipient and canvas after an unconfirmed one-click save', async () => {
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={notice({ canvas_id: 'cv-click' })} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/could not be confirmed/i);
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(error).not.toHaveTextContent(/nothing was changed/i);
    expect(screen.getByTestId('teaching-suggestion')).toHaveTextContent('Always CC the lead on quotes');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Learner');
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Try again');
    expect(mockTeach).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2, 'a1', 'Always CC the lead on quotes', undefined, 'cv-click',
    );
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
  });

  it('keeps the selected recipient and canvas available to retry after an unconfirmed picker save', async () => {
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={notice({
      status: 'needs_agent',
      agent: undefined,
      canvas_id: 'cv-picker',
      message: 'Pick one below.',
      agents: [
        { id: 'a1', name: 'Sales Assistant', status: 'student' },
        { id: 'a2', name: 'Finance Intern', status: 'intern' },
      ],
    })} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/could not be confirmed/i);
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(error).not.toHaveTextContent(/nothing was changed/i);
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Finance Intern');
    expect(screen.getByTestId('teaching-agent-option-a2')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('teaching-agent-option-a2')).toBeEnabled();
    expect(mockTeach).toHaveBeenCalledTimes(1);
    expect(mockTeach).toHaveBeenNthCalledWith(
      1, 'a2', 'Always CC the lead on quotes', undefined, 'cv-picker',
    );

    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2, 'a2', 'Always CC the lead on quotes', undefined, 'cv-picker',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Finance Intern');
  });
});

/**
 * Signed synthetic /teach without an attached employee must open the same
 * review gate as a suggested lesson: picking an employee selects a recipient
 * only, and nothing is written until an explicit Save.
 */
describe('TeachingNotice needs_agent selection review', () => {
  const pickerNotice = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    status: 'needs_agent',
    agent: undefined,
    canvas_id: 'cv-picker',
    message: 'Pick one below.',
    agents: [
      { id: 'a1', name: 'Sales Assistant', status: 'student' },
      { id: 'a2', name: 'Finance Intern', status: 'intern' },
    ],
    ...overrides,
  });

  it('selection writes nothing and shows the suggested review UI with scope, edit, save and dismiss', () => {
    render(<TeachingNotice notice={pickerNotice()} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));

    expect(mockTeach).not.toHaveBeenCalled();
    const suggestion = screen.getByTestId('teaching-suggestion');
    expect(suggestion).toHaveTextContent('Save as a permanent lesson?');
    expect(suggestion).toHaveTextContent('Always CC the lead on quotes');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Finance Intern');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent(/global/i);
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent("all of Finance Intern's work");
    expect(screen.getByTestId('teaching-edit')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-save')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-dismiss')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-agent-option-a2')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('teaching-agent-option-a1')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('group', { name: /choose recipient/i })).toBeInTheDocument();
  });

  it('dismissing the selected review writes nothing', () => {
    render(<TeachingNotice notice={pickerNotice()} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    fireEvent.click(screen.getByTestId('teaching-dismiss'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.queryByTestId('teaching-suggestion')).not.toBeInTheDocument();
    expect(screen.queryByTestId('teaching-needs-agent')).not.toBeInTheDocument();
  });

  it('allows switching recipient before saving without writing', async () => {
    const onTaught = jest.fn();
    render(<TeachingNotice notice={pickerNotice()} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    fireEvent.click(screen.getByTestId('teaching-agent-option-a1'));

    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Sales Assistant');
    expect(screen.getByTestId('teaching-agent-option-a1')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('teaching-agent-option-a2')).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(1));
    expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Always CC the lead on quotes', undefined, 'cv-picker',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Sales Assistant');
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({
      status: 'saved',
      agent: expect.objectContaining({ id: 'a1', name: 'Sales Assistant' }),
    }));
  });

  it('saves an edited selection to the picked recipient without switching', async () => {
    render(<TeachingNotice notice={pickerNotice()} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited finance rule' },
    });
    expect(mockTeach).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(1));
    expect(mockTeach).toHaveBeenCalledWith(
      'a2', 'Edited finance rule', undefined, 'cv-picker',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Finance Intern');
  });

  it('preserves an edited draft through a recipient switch and saves it to the new recipient', async () => {
    const onTaught = jest.fn();
    render(<TeachingNotice notice={pickerNotice()} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: '  Finance closes the books on day five  ' },
    });

    fireEvent.click(screen.getByTestId('teaching-agent-option-a1'));
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Sales Assistant');
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue(
      '  Finance closes the books on day five  ',
    );

    fireEvent.click(screen.getByTestId('teaching-save'));

    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(1));
    expect(mockTeach).toHaveBeenCalledWith(
      'a1', 'Finance closes the books on day five', undefined, 'cv-picker',
    );
    const saved = await screen.findByTestId('teaching-saved');
    expect(saved).toHaveTextContent('Finance closes the books on day five');
    expect(saved).toHaveTextContent('Sales Assistant');
    expect(onTaught).toHaveBeenCalledWith(expect.objectContaining({
      status: 'saved',
      lesson: 'Finance closes the books on day five',
      agent: expect.objectContaining({ id: 'a1', name: 'Sales Assistant' }),
    }));
  });

  it('does not offer a recipient switcher for goal-scoped suggestions', () => {
    render(<TeachingNotice notice={notice({
      scope: 'goal',
      goal_id: 'g1',
      goal_title: 'Acme quote',
      agents: [
        { id: 'a1', name: 'Sales Assistant', status: 'student' },
        { id: 'a2', name: 'Finance Intern', status: 'intern' },
      ],
    })} />);

    expect(screen.queryByTestId('teaching-agent-options')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Learner');
    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
  });
});

/**
 * Switching recipients after a failed save must not carry the old recipient's
 * retry state to the new employee — except an unconfirmed save, which remains
 * an honest warning about the employee whose save is actually uncertain.
 */
describe('TeachingNotice recipient changes after save failures', () => {
  const switchable = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    canvas_id: 'cv-switch',
    agent: { id: 'a1', name: 'Sales Assistant', status: 'student' },
    agents: [
      { id: 'a1', name: 'Sales Assistant', status: 'student' },
      { id: 'a2', name: 'Finance Intern', status: 'intern' },
    ],
    ...overrides,
  });

  it('clears a rejected-save error and Try again label when changing employee, preserving the draft without autosaving', async () => {
    mockTeach.mockResolvedValueOnce({ status: 'rejected' });
    render(<TeachingNotice notice={switchable()} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited lesson after rejection' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/nothing was changed/i);
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Try again');

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));

    expect(mockTeach).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('teaching-notice')).not.toBeInTheDocument();
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Save lesson');
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue('Edited lesson after rejection');
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Finance Intern');
    expect(screen.getByTestId('teaching-agent-option-a2')).toHaveAttribute('aria-pressed', 'true');

    mockTeach.mockResolvedValueOnce(okGlobal);
    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2,
      'a2',
      'Edited lesson after rejection',
      undefined,
      'cv-switch',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Finance Intern');
  });

  it('keeps an uncertain-save warning tied to the original employee when changing employee, without attempting the new recipient', async () => {
    const onTaught = jest.fn();
    mockTeach.mockRejectedValueOnce(new Error('network down'));
    render(<TeachingNotice notice={switchable()} onTaught={onTaught} />);

    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited lesson after uncertain save' },
    });
    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-notice');

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));

    expect(mockTeach).toHaveBeenCalledTimes(1);
    expect(onTaught).not.toHaveBeenCalled();
    const warning = screen.getByTestId('teaching-notice');
    expect(warning).toHaveTextContent(/could not be confirmed/i);
    expect(warning).toHaveTextContent(/check Training before trying again/i);
    expect(warning).toHaveTextContent(/Sales Assistant/);
    expect(warning).not.toHaveTextContent(/Finance Intern/);
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Finance Intern');
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Save lesson');
    expect(screen.getByTestId('teaching-edit-input')).toHaveValue('Edited lesson after uncertain save');

    // Switching back restores the original recipient's retry without writing.
    fireEvent.click(screen.getByTestId('teaching-agent-option-a1'));
    expect(mockTeach).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('teaching-notice')).toHaveTextContent(/Sales Assistant/);
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Try again');

    mockTeach.mockResolvedValueOnce(okGlobal);
    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2,
      'a1',
      'Edited lesson after uncertain save',
      undefined,
      'cv-switch',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Sales Assistant');
  });

  it('saves to the newly chosen employee only on an explicit Save after an uncertain save', async () => {
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(okGlobal);
    render(<TeachingNotice notice={switchable()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-notice');

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    expect(mockTeach).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('teaching-save'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2,
      'a2',
      'Always CC the lead on quotes',
      undefined,
      'cv-switch',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Finance Intern');
  });

  it('keeps recipient switches blocked while a same-recipient retry is in flight', async () => {
    let resolveRetry: (value: typeof okGlobal) => void = () => {};
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockImplementationOnce(() => new Promise<typeof okGlobal>((resolve) => {
        resolveRetry = resolve;
      }));
    render(<TeachingNotice notice={switchable()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));
    await screen.findByTestId('teaching-notice');
    fireEvent.click(screen.getByTestId('teaching-save'));

    expect(screen.getByTestId('teaching-agent-option-a2')).toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    expect(screen.getByTestId('teaching-recipient')).toHaveTextContent('Sales Assistant');
    expect(screen.getByTestId('teaching-save')).toHaveTextContent('Saving…');
    expect(mockTeach).toHaveBeenCalledTimes(2);

    resolveRetry(okGlobal);
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Sales Assistant');
  });
});
