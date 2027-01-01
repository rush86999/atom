/**
 * TeachingNotice — the inline "train the agent from chat" card.
 *
 * Locks the contract the two chat surfaces depend on:
 * - `/teach` confirmations render as a saved lesson
 * - a DETECTED cue renders as a one-click confirmation and writes nothing
 *   until the human clicks Save (lessons are permanent prompt instructions)
 * - no attached agent -> the picker, and picking one saves to THAT agent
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

const notice = (overrides: Partial<TeachingNoticeData> = {}): TeachingNoticeData => ({
  status: 'suggested',
  lesson: 'Always CC the lead on quotes',
  message: 'Save this as a permanent lesson for Learner?',
  agent: { id: 'a1', name: 'Learner', status: 'student' },
  ...overrides,
});

beforeEach(() => {
  mockTeach.mockReset();
  mockTeach.mockResolvedValue({ status: 'ok' });
  mockDelete.mockReset();
  mockDelete.mockResolvedValue(undefined);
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

  it('offers the agent picker when no agent is attached and saves to the pick', async () => {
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

    await waitFor(() => expect(mockTeach).toHaveBeenCalledWith(
      'a2', 'Always CC the lead on quotes', undefined, undefined,
    ));
    expect(await screen.findByTestId('teaching-saved')).toBeInTheDocument();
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
    mockTeach.mockResolvedValue({ status: 'ok', teaching_point_id: 'tp-new' });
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
 * A suggested / needs_agent notice is not saved yet, and the inline save has
 * no goal scope to send — so saving a goal-scoped one would silently widen it
 * to global. Block that save (explicit or inferred scope) with an explanation
 * and no network call; global notices keep their normal editable save.
 */
describe('TeachingNotice goal-scoped save guard', () => {
  const goalSuggested = (overrides: Partial<TeachingNoticeData> = {}) => notice({
    scope: 'goal',
    goal_id: 'g1',
    goal_title: 'Acme quote',
    ...overrides,
  });

  it('blocks saving a goal-scoped suggestion and explains why without calling teachAgent', () => {
    render(<TeachingNotice notice={goalSuggested()} />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('Acme quote');
    expect(screen.getByTestId('teaching-goal-save-blocked')).toHaveTextContent(/goal/i);
    expect(screen.getByTestId('teaching-goal-save-blocked')).toHaveTextContent(/global/i);
    const save = screen.getByTestId('teaching-save');
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(mockTeach).not.toHaveBeenCalled();
    expect(screen.getByTestId('teaching-suggestion')).toBeInTheDocument();
  });

  it('blocks inferred goal-scoped suggestions even after editing the lesson text', () => {
    render(<TeachingNotice notice={goalSuggested({ goal_inferred: true })} />);

    expect(screen.getByTestId('teaching-scope')).toHaveTextContent('inferred');
    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-edit'));
    fireEvent.change(screen.getByLabelText('Lesson'), {
      target: { value: 'Edited goal-scoped lesson' },
    });
    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    fireEvent.click(screen.getByTestId('teaching-save'));
    expect(mockTeach).not.toHaveBeenCalled();
  });

  it('blocks saving a goal-scoped needs_agent notice from every agent option', () => {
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
  });

  it('still allows a global suggested lesson to be edited and saved globally', async () => {
    render(<TeachingNotice notice={notice({ scope: 'global' })} />);

    expect(screen.queryByTestId('teaching-goal-save-blocked')).not.toBeInTheDocument();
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
    let resolveSave: (value: { status: string }) => void = () => {};
    mockTeach.mockImplementation(() => new Promise<{ status: string }>((resolve) => {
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

    resolveSave({ status: 'ok' });
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Saved after the wait');
  });

  it('disables the suggested-card actions while the first save is in flight', async () => {
    let resolveSave: (value: { status: string }) => void = () => {};
    mockTeach.mockImplementation(() => new Promise<{ status: string }>((resolve) => {
      resolveSave = resolve;
    }));
    render(<TeachingNotice notice={notice()} />);

    fireEvent.click(screen.getByTestId('teaching-save'));

    expect(screen.getByTestId('teaching-save')).toBeDisabled();
    expect(screen.getByTestId('teaching-edit')).toBeDisabled();
    expect(screen.getByTestId('teaching-dismiss')).toBeDisabled();
    expect(mockTeach).toHaveBeenCalledTimes(1);

    resolveSave({ status: 'ok' });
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
      .mockResolvedValueOnce({ status: 'ok' });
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
    let resolveRetry: (value: { status: string }) => void = () => {};
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockImplementationOnce(() => new Promise<{ status: string }>((resolve) => {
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

    resolveRetry({ status: 'ok' });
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
      .mockResolvedValueOnce({ status: 'ok' });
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
    mockTeach.mockResolvedValueOnce({ status: 'ok' });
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
      .mockResolvedValueOnce({ status: 'ok' });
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

  it('keeps the agent picker and canvas available to retry after a rejected picker save', async () => {
    mockTeach
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce({ status: 'ok' });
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

    const error = await screen.findByTestId('teaching-notice');
    expect(error).toHaveTextContent(/could not be confirmed/i);
    expect(error).toHaveTextContent(/check Training before trying again/i);
    expect(error).not.toHaveTextContent(/nothing was changed/i);
    expect(screen.getByTestId('teaching-needs-agent')).toBeInTheDocument();
    expect(screen.getByTestId('teaching-agent-option-a2')).toBeEnabled();
    expect(mockTeach).toHaveBeenNthCalledWith(
      1, 'a2', 'Always CC the lead on quotes', undefined, 'cv-picker',
    );

    fireEvent.click(screen.getByTestId('teaching-agent-option-a2'));
    await waitFor(() => expect(mockTeach).toHaveBeenCalledTimes(2));
    expect(mockTeach).toHaveBeenNthCalledWith(
      2, 'a2', 'Always CC the lead on quotes', undefined, 'cv-picker',
    );
    expect(await screen.findByTestId('teaching-saved')).toHaveTextContent('Finance Intern');
  });
});
