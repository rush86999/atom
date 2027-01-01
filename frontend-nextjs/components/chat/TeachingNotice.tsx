"use client";

/**
 * Inline "train the agent from chat" card.
 *
 * The chat path had no teaching channel: /teach was reachable only from the
 * canvas Training tab's form. Now a user can teach the agent while working —
 * `/teach <rule>` in either the canvas co-editor chat or regular chat, or a
 * clear directive ("always …", "from now on …") that the backend DETECTS.
 *
 * Detected cues are never saved on their own (lessons are permanent prompt
 * instructions — see docs/canvas/agent-learning.md, poisoning rule). This card
 * is the human gate: it names the recipient and scope, and asks for one click.
 * The human can also edit the wording before saving; nothing is written while
 * typing. An explicit /teach command arrives already saved and renders as a
 * confirmation.
 *
 * Shared by both chat surfaces (`GlobalChat/ChatMessage` and the canvas
 * side-chat in `pages/canvas/[id].tsx`) so they can never drift.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { deleteTeachingPoint, teachAgent } from '@/lib/maturity-api';
import { useUserRole } from '@/lib/user-role';

export interface TeachingAgentBrief {
  id: string;
  name?: string | null;
  status?: string | null;
  category?: string | null;
  confidence?: number | null;
}

export interface TeachingNoticeData {
  status: 'saved' | 'duplicate' | 'suggested' | 'needs_agent' | 'empty' | 'error';
  lesson: string;
  message: string;
  /** The agent the lesson was / would be saved to. */
  agent?: TeachingAgentBrief | null;
  /** Choices when the chat has no attached agent (status `needs_agent`). */
  agents?: TeachingAgentBrief[];
  /** `student` (confidence circuit) | `standing_guidance` (any tier). */
  mode?: string | null;
  teaching_point_id?: string | null;
  canvas_id?: string | null;
  /** Lesson scope: 'global' applies to all of the agent's work, 'goal' only
   * while working `goal_id`. Absent reads as global. */
  scope?: 'global' | 'goal';
  goal_id?: string | null;
  goal_title?: string | null;
  /** True when the goal scope came from INFERENCE (not from an explicit
   * context) — the card says so, and offers the one-click widen. */
  goal_inferred?: boolean;
}

interface TeachingNoticeProps {
  notice: TeachingNoticeData;
  /** Called after an inline save so the parent can refresh its state. */
  onTaught?: (notice: TeachingNoticeData) => void;
  className?: string;
}

const SKY_CONTROL =
  'h-auto min-h-[40px] whitespace-normal px-3 py-1.5 text-sm disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-700 focus-visible:ring-offset-2 focus-visible:ring-offset-sky-50 dark:focus-visible:ring-sky-200 dark:focus-visible:ring-offset-sky-950';
const SKY_OUTLINE =
  `border-sky-300 bg-white text-sky-950 hover:bg-sky-100 dark:border-sky-600 dark:bg-sky-950/40 dark:text-sky-50 dark:hover:bg-sky-900 ${SKY_CONTROL}`;
const SKY_GHOST =
  `text-sky-900 hover:bg-sky-100 dark:text-sky-50 dark:hover:bg-sky-900/60 ${SKY_CONTROL}`;
const AMBER_CONTROL =
  'h-auto min-h-[40px] max-w-full whitespace-normal break-words px-3 py-1.5 text-left text-sm disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-700 focus-visible:ring-offset-2 focus-visible:ring-offset-amber-50 dark:focus-visible:ring-amber-200 dark:focus-visible:ring-offset-amber-950';
const EMERALD_CONTROL =
  'h-auto min-h-[40px] shrink-0 whitespace-normal px-3 py-1.5 text-sm disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-700 focus-visible:ring-offset-2 focus-visible:ring-offset-emerald-50 dark:focus-visible:ring-emerald-200 dark:focus-visible:ring-offset-emerald-950';
const EMERALD_GHOST =
  `text-emerald-900 hover:bg-emerald-100 dark:text-emerald-50 dark:hover:bg-emerald-900/60 ${EMERALD_CONTROL}`;
const SKY_BADGE =
  'inline-block max-w-full whitespace-normal break-words rounded bg-sky-100 px-1.5 py-0.5 text-sm font-medium text-sky-900 dark:bg-sky-900/70 dark:text-sky-50';
const EMERALD_BADGE =
  'inline-block max-w-full whitespace-normal break-words rounded bg-emerald-100 px-1.5 py-0.5 text-sm font-medium text-emerald-900 dark:bg-emerald-900/70 dark:text-emerald-50';

function _tierLabel(agent?: TeachingAgentBrief | null): string {
  const status = (agent?.status || '').toString();
  return status ? status.toUpperCase() : '';
}

function _agentLabel(agent?: TeachingAgentBrief | null): string {
  return agent?.name?.trim() || agent?.id?.trim() || 'this agent';
}

function _trimmed(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function _globalScopeLabel(agentLabel?: string | null): string {
  return agentLabel
    ? `Global · applies to all of ${agentLabel}'s work`
    : 'Global · applies to all work';
}

function _goalScopeLabel(notice: TeachingNoticeData): string {
  const title = _trimmed(notice.goal_title);
  return title ? `this goal: ${title}` : 'this goal only';
}

type GoalReference =
  | { kind: 'global' }
  | { kind: 'goal'; goalId: string; goalTitle: string; inferred: boolean }
  | { kind: 'invalid'; goalTitle: string; inferred: boolean };

/** Fail closed: only a completely clean legacy/global notice reads as global;
 * any goal signal that is inferred-but-missing, contradictory, unnamed, or has
 * a blank id is invalid (blocked), never silently widened to global. */
function _classifyGoalReference(notice: TeachingNoticeData): GoalReference {
  const scope = notice.scope as string | null | undefined;
  const idFieldPresent = notice.goal_id !== undefined && notice.goal_id !== null;
  const titleFieldPresent = notice.goal_title !== undefined && notice.goal_title !== null;
  const goalId = _trimmed(notice.goal_id);
  const goalTitle = _trimmed(notice.goal_title);
  const inferred = notice.goal_inferred === true;
  const hasGoalSignal = scope === 'goal' || idFieldPresent || titleFieldPresent || inferred;
  if (!hasGoalSignal) {
    return scope === undefined || scope === null || scope === 'global'
      ? { kind: 'global' }
      : { kind: 'invalid', goalTitle, inferred };
  }
  const scopeAllowsGoal = scope === 'goal'
    || ((scope === undefined || scope === null) && inferred);
  if (scopeAllowsGoal && goalId && goalTitle) {
    return { kind: 'goal', goalId, goalTitle, inferred };
  }
  return { kind: 'invalid', goalTitle, inferred };
}

function _isGoalScoped(notice: TeachingNoticeData): boolean {
  return _classifyGoalReference(notice).kind !== 'global';
}

type TeachResult = Awaited<ReturnType<typeof teachAgent>>;

function _echoesExactScope(
  result: TeachResult | null | undefined,
  expected: { scope: 'global' } | { scope: 'goal'; goalId: string },
): boolean {
  if (!result || typeof result !== 'object') return false;
  if (result.scope !== expected.scope) return false;
  if (expected.scope === 'goal') {
    return typeof result.goal_id === 'string' && result.goal_id === expected.goalId;
  }
  return result.goal_id === null;
}

const GOAL_SCOPE_BLOCKED_MESSAGE =
  'This lesson is scoped to this goal — saving it here would make it global, so saving is blocked.';
const GOAL_REFERENCE_BLOCKED_MESSAGE =
  'This goal reference is incomplete — saving is blocked so the lesson cannot become global.';
const MAX_LESSON_CHARS = 2000;
const SAVE_UNCONFIRMED_MESSAGE =
  "The save could not be confirmed — check Training before trying again. Your draft is still here.";
const SAVE_REJECTED_MESSAGE =
  "I couldn't save that lesson — nothing was changed. Try again or cancel.";

type SaveErrorState = {
  kind: 'rejected' | 'unconfirmed';
  message: string;
  agentId: string;
  agentLabel: string;
};

function _agentForTarget(notice: TeachingNoticeData, agentId: string): TeachingAgentBrief {
  if (_trimmed(notice.agent?.id) === agentId && notice.agent) return notice.agent;
  const chosen = (notice.agents || []).find((agent) => _trimmed(agent.id) === agentId);
  return chosen ? { ...chosen, id: agentId } : { id: agentId };
}

function _unconfirmedMessageFor(agentLabel: string): string {
  return `The save for ${agentLabel} could not be confirmed — check Training before trying again. Your draft is still here.`;
}

function _lessonLength(lesson: string): number {
  return lesson.trim().length;
}

function _LessonLengthNote({
  length,
  always = false,
  id,
}: {
  length: number;
  always?: boolean;
  id?: string;
}) {
  const excess = length - MAX_LESSON_CHARS;
  if (!always && excess <= 0) return null;
  return (
    <p
      id={id}
      className={`mt-1 text-sm ${
        excess > 0
          ? 'text-red-700 dark:text-red-300'
          : 'text-sky-900 dark:text-sky-100'
      }`}
      role={excess > 0 ? 'alert' : undefined}
      aria-live="polite"
      data-testid="teaching-character-count"
    >
      {length} / {MAX_LESSON_CHARS} characters
      {excess > 0 ? (
        <span data-testid="teaching-length-error">
          {' '}— remove {excess} {excess === 1 ? 'character' : 'characters'} to save.
        </span>
      ) : null}
    </p>
  );
}

export function TeachingNotice({ notice, onTaught, className }: TeachingNoticeProps) {
  const [current, setCurrent] = useState<TeachingNoticeData>(notice);
  const [saveError, setSaveError] = useState<SaveErrorState | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const submittingRef = useRef(false);
  const lessonInputId = useId();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(notice.lesson);
  // Undo is a training-state mutation: the backend gates removal at
  // TEAM_LEAD+ (`_require_supervisor`), so only supervisors are offered the
  // control — everyone else would just collect a 403.
  const { isSupervisor } = useUserRole();
  const [undoing, setUndoing] = useState(false);
  const [undone, setUndone] = useState(false);
  const [undoError, setUndoError] = useState<string | null>(null);
  // A lesson scoped to a goal can always be WIDENED to all of the agent's
  // work (the backend allows that direction; it only blocks narrowing).
  const [widening, setWidening] = useState(false);
  // Goal-scoped saves need an explicit human confirmation of goal + recipient.
  const [goalConfirmed, setGoalConfirmed] = useState(false);
  const reviewRef = useRef<HTMLDivElement>(null);
  const focusReviewRef = useRef(false);

  useEffect(() => {
    if (current.status === 'suggested' && focusReviewRef.current) {
      focusReviewRef.current = false;
      reviewRef.current?.focus();
    }
  }, [current.status]);

  // Picking an employee from `needs_agent` only opens the review card; it must
  // never save on its own. Goal-scoped or malformed notices stay blocked so a
  // picker choice can never widen or ambiguously save a goal lesson.
  const selectAgent = (agent: TeachingAgentBrief) => {
    const agentId = _trimmed(agent?.id);
    if (!agentId || busyId !== null || submittingRef.current) return;
    if (current.status !== 'needs_agent') return;
    if (_classifyGoalReference(current).kind !== 'global') return;
    if (_lessonLength(current.lesson) > MAX_LESSON_CHARS) return;
    setDraft(current.lesson);
    setEditing(false);
    setSaveError(null);
    setGoalConfirmed(false);
    focusReviewRef.current = true;
    setCurrent({
      ...current,
      status: 'suggested',
      agent: { ...agent, id: agentId },
      message: `Save this as a permanent lesson for ${_agentLabel(agent)}?`,
    });
  };

  const changeRecipient = (agent: TeachingAgentBrief) => {
    const agentId = _trimmed(agent?.id);
    if (!agentId || busyId !== null || submittingRef.current) return;
    if (current.status !== 'suggested') return;
    if (_classifyGoalReference(current).kind !== 'global') return;
    if (_trimmed(current.agent?.id) === agentId) return;
    setCurrent({
      ...current,
      agent: { ...agent, id: agentId },
    });
    setGoalConfirmed(false);
    // A definite rejection belongs to the recipient we just left: clear it so
    // the new recipient starts as a normal Save lesson, never a "Try again".
    // An unconfirmed save stays warned and tied to the employee it targeted.
    setSaveError((previous) => (
      previous?.kind === 'unconfirmed' ? previous : null
    ));
  };

  const widenToAllWork = async () => {
    const agentId = _trimmed(current.agent?.id);
    if (!agentId) return;
    setWidening(true);
    setUndoError(null);
    try {
      const res = await teachAgent(agentId, current.lesson);
      if (res && (res.status === 'ok' || res.status === 'duplicate')) {
        if (!_echoesExactScope(res, { scope: 'global' })) {
          setUndoError(SAVE_UNCONFIRMED_MESSAGE);
          return;
        }
        setCurrent({
          ...current,
          scope: 'global',
          goal_id: null,
          goal_title: null,
          goal_inferred: false,
          message: '✓ Learned — applies to all of this agent\u2019s work now.',
        });
      } else {
        setUndoError('Could not widen that lesson.');
      }
    } catch (e) {
      setUndoError(e instanceof Error ? e.message : 'Could not widen that lesson.');
    } finally {
      setWidening(false);
    }
  };

  const undoTarget = current.teaching_point_id && current.agent?.id
    ? { agentId: current.agent.id, pointId: current.teaching_point_id }
    : null;

  const undo = async () => {
    if (!undoTarget) return;
    setUndoing(true);
    setUndoError(null);
    try {
      await deleteTeachingPoint(undoTarget.agentId, undoTarget.pointId);
      setUndone(true);
      onTaught?.({ ...current, status: 'empty', message: 'Lesson removed.' });
    } catch (e) {
      setUndoError(e instanceof Error ? e.message : "I couldn't undo that lesson.");
    } finally {
      setUndoing(false);
    }
  };

  const save = async (agentId: string, rawLesson: string = current.lesson) => {
    const lessonToSave = rawLesson.trim();
    const targetAgentId = _trimmed(agentId);
    if (!targetAgentId || !lessonToSave || busyId !== null || submittingRef.current) return;
    if (lessonToSave.length > MAX_LESSON_CHARS) return;
    const goalRef = _classifyGoalReference(current);
    if (goalRef.kind === 'invalid') return;
    if (goalRef.kind === 'goal') {
      // Goal saves only from a suggestion whose named recipient is explicit
      // and whose scope the human confirmed.
      if (current.status !== 'suggested') return;
      if (_trimmed(current.agent?.id) !== targetAgentId) return;
      if (!goalConfirmed) return;
    }

    const attemptedAgentLabel = _agentLabel(_agentForTarget(current, targetAgentId));

    submittingRef.current = true;
    setBusyId(targetAgentId);
    setUndoError(null);
    setSaveError(null);
    try {
      let result: TeachResult;
      try {
        result = goalRef.kind === 'goal'
          ? await teachAgent(
              targetAgentId,
              lessonToSave,
              undefined,
              current.canvas_id || undefined,
              { scope: 'goal', goalId: goalRef.goalId },
            )
          : await teachAgent(
              targetAgentId,
              lessonToSave,
              undefined,
              current.canvas_id || undefined,
            );
      } catch {
        // A transport failure is ambiguous: the lesson may already be saved.
        // Keep editing state, draft, recipient, scope and canvas; never retry
        // on its own.
        setSaveError({
          kind: 'unconfirmed',
          message: SAVE_UNCONFIRMED_MESSAGE,
          agentId: targetAgentId,
          agentLabel: attemptedAgentLabel,
        });
        return;
      }
      if (result?.status !== 'ok') {
        // Explicitly rejected or skipped: the lesson was not saved. Keep the
        // card, draft, recipient and canvas intact so the user can retry or cancel.
        setSaveError({
          kind: 'rejected',
          message: SAVE_REJECTED_MESSAGE,
          agentId: targetAgentId,
          agentLabel: attemptedAgentLabel,
        });
        return;
      }
      const expected = goalRef.kind === 'goal'
        ? { scope: 'goal' as const, goalId: goalRef.goalId }
        : { scope: 'global' as const };
      if (!_echoesExactScope(result, expected)) {
        // Success is claimed but the backend did not echo the exact scope and
        // goal id we asked for: never claim saved, point at Training.
        setSaveError({
          kind: 'unconfirmed',
          message: SAVE_UNCONFIRMED_MESSAGE,
          agentId: targetAgentId,
          agentLabel: attemptedAgentLabel,
        });
        return;
      }
      const pickedAgent =
        current.agent?.id === targetAgentId
          ? current.agent
          : (current.agents || []).find((agent) => agent.id === targetAgentId)
            || current.agent
            || null;
      const savedAgent: TeachingAgentBrief = { ...(pickedAgent || {}), id: targetAgentId };
      const savedLearner = _agentLabel(savedAgent);
      const scopePhrase = goalRef.kind === 'goal'
        ? `${_goalScopeLabel(current)}${goalRef.inferred ? ' (inferred)' : ''}`
        : `all of ${savedLearner}'s work`;
      const saved: TeachingNoticeData = {
        ...current,
        status: 'saved',
        lesson: lessonToSave,
        agent: savedAgent,
        scope: goalRef.kind === 'goal' ? 'goal' : 'global',
        goal_id: goalRef.kind === 'goal' ? goalRef.goalId : null,
        goal_title: goalRef.kind === 'goal' ? goalRef.goalTitle : null,
        goal_inferred: goalRef.kind === 'goal' ? goalRef.inferred : false,
        mode: (result?.mode as string) || current.mode || null,
        teaching_point_id:
          (result?.teaching_point_id as string) || current.teaching_point_id || null,
        message: `✓ Learned — saved as a permanent lesson for ${savedLearner}. Applies to ${scopePhrase} from now on.`,
      };
      setEditing(false);
      setDraft(lessonToSave);
      setCurrent(saved);
      setSaveError(null);
      try {
        onTaught?.(saved);
      } catch {
        // The lesson was saved. A parent callback failure must not be reported
        // as a transport failure or invite a duplicate retry.
      }
    } finally {
      submittingRef.current = false;
      setBusyId(null);
    }
  };

  if (undone) {
    return (
      <div
        className={`mt-2 max-w-full whitespace-pre-wrap break-words rounded-lg border border-muted bg-muted/40 px-3 py-2.5 text-sm text-muted-foreground [overflow-wrap:anywhere] ${className || ''}`}
        role="status"
        data-testid="teaching-undone"
      >
        Lesson removed — {current.agent?.name || 'the agent'} won&apos;t use it from now on.
      </div>
    );
  }

  if (current.status === 'saved') {
    const savedLearner = _agentLabel(current.agent);
    const savedGoalScoped = _isGoalScoped(current);
    return (
      <div
        className={`mt-2 max-w-full break-words rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2.5 text-sm text-emerald-950 dark:border-emerald-700 dark:bg-emerald-950 dark:text-emerald-50 ${className || ''}`}
        role="status"
        data-testid="teaching-saved"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
              <span className="font-semibold">Learned</span>
              <span
                className="min-w-0 break-words text-sm font-medium"
                data-testid="teaching-recipient"
              >
                {savedLearner}
              </span>
              {_tierLabel(current.agent) ? (
                <span className={EMERALD_BADGE}>
                  {_tierLabel(current.agent)}
                </span>
              ) : null}
            </div>
            <div className="mt-1 whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">
              {current.lesson}
            </div>
            {savedGoalScoped ? (
              <div className="mt-1.5 flex flex-wrap items-center gap-2" data-testid="teaching-scope">
                <span className={EMERALD_BADGE}>
                  {_goalScopeLabel(current)}
                </span>
                {current.goal_inferred && (
                  <span className="text-sm text-emerald-900 dark:text-emerald-100">(inferred)</span>
                )}
                {isSupervisor && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className={EMERALD_GHOST}
                    disabled={widening || undoing}
                    onClick={widenToAllWork}
                    title="Apply this lesson to all of the agent's work, not just this goal"
                    data-testid="teaching-widen"
                  >
                    {widening ? 'Applying…' : 'Apply to all work'}
                  </Button>
                )}
              </div>
            ) : (
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <span className={EMERALD_BADGE} data-testid="teaching-saved-scope">
                  {_globalScopeLabel(savedLearner)}
                </span>
              </div>
            )}
          </div>
          {isSupervisor && undoTarget && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className={EMERALD_GHOST}
              disabled={undoing}
              onClick={undo}
              title="Remove this lesson — the agent stops using it from the next turn on"
              data-testid="teaching-undo"
            >
              {undoing ? 'Undoing…' : 'Undo'}
            </Button>
          )}
        </div>
        {undoError && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-red-700 dark:text-red-300 [overflow-wrap:anywhere]"
            data-testid="teaching-undo-error"
          >
            {undoError}
          </div>
        )}
      </div>
    );
  }

  if (current.status === 'duplicate') {
    return (
      <div
        className={`mt-2 max-w-full break-words rounded-lg border border-muted bg-muted/40 px-3 py-2.5 text-sm text-muted-foreground ${className || ''}`}
        role="status"
        data-testid="teaching-duplicate"
      >
        <div className="whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">
          {current.message}
        </div>
        <div className="mt-0.5 whitespace-pre-wrap break-words text-sm italic [overflow-wrap:anywhere]">
          {current.lesson}
        </div>
      </div>
    );
  }

  if (current.status === 'suggested') {
    const hasAgent = Boolean(_trimmed(current.agent?.id));
    const learner = _agentLabel(current.agent);
    const busy = busyId !== null;
    const goalRef = _classifyGoalReference(current);
    const goalScoped = goalRef.kind !== 'global';
    const invalidGoal = goalRef.kind === 'invalid';
    const validGoal = goalRef.kind === 'goal';
    const goalReady = goalRef.kind === 'global' || (validGoal && goalConfirmed);
    const currentLessonLength = _lessonLength(current.lesson);
    const draftLength = _lessonLength(draft);
    const canSaveCurrent = hasAgent
      && currentLessonLength > 0
      && currentLessonLength <= MAX_LESSON_CHARS
      && !busy
      && !invalidGoal
      && goalReady;
    const canSaveDraft = hasAgent
      && draftLength > 0
      && draftLength <= MAX_LESSON_CHARS
      && !busy
      && !invalidGoal
      && goalReady;
    const canSwitchRecipient = goalRef.kind === 'global'
      && (current.agents || []).length > 0;
    const saveErrorMatchesRecipient = Boolean(
      saveError && saveError.agentId === _trimmed(current.agent?.id),
    );
    const saveErrorText = saveError
      ? (saveError.kind === 'unconfirmed'
          ? _unconfirmedMessageFor(saveError.agentLabel)
          : saveError.message)
      : null;
    const saveButtonLabel = busy
      ? 'Saving…'
      : saveErrorMatchesRecipient
        ? 'Try again'
        : 'Save lesson';

    const startEdit = () => {
      setDraft(current.lesson);
      setEditing(true);
      setSaveError(null);
    };

    const cancelEdit = () => {
      setDraft(current.lesson);
      setEditing(false);
      setSaveError(null);
    };

    const dismiss = () => {
      setDraft(current.lesson);
      setEditing(false);
      setSaveError(null);
      setCurrent({
        ...current,
        status: 'error',
        message: "No problem — I won't remember that.",
      });
    };

    return (
      <div
        ref={reviewRef}
        tabIndex={-1}
        className={`mt-2 max-w-full rounded-lg border border-sky-300 bg-sky-50 px-3 py-2.5 text-sm text-sky-950 focus:outline-none dark:border-sky-700 dark:bg-sky-950 dark:text-sky-50 ${className || ''}`}
        data-testid="teaching-suggestion"
      >
        <div className="break-words text-sm font-semibold">Save as a permanent lesson?</div>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <span
            className="min-w-0 break-words text-sm font-medium"
            data-testid="teaching-recipient"
          >
            {hasAgent ? (
              <>For <span className="font-semibold">{learner}</span></>
            ) : (
              <>No agent selected</>
            )}
          </span>
          <span aria-hidden="true" className="text-sky-800 dark:text-sky-100">·</span>
          {goalScoped ? (
            <span className={SKY_BADGE} data-testid="teaching-scope">
              {_goalScopeLabel(current)}
              {current.goal_inferred ? ' (inferred)' : ''}
            </span>
          ) : (
            <span className={SKY_BADGE} data-testid="teaching-scope">
              {_globalScopeLabel(hasAgent ? learner : null)}
            </span>
          )}
        </div>
        {canSwitchRecipient && (
          <div
            className="mt-2 flex flex-wrap items-center gap-2"
            role="group"
            aria-label="Choose recipient"
            data-testid="teaching-agent-options"
          >
            <span className="text-sm font-medium text-sky-950 dark:text-sky-50">
              Choose recipient
            </span>
            {(current.agents || []).map((agent) => {
              const selected = _trimmed(agent.id) === _trimmed(current.agent?.id);
              return (
                <Button
                  key={agent.id}
                  type="button"
                  size="sm"
                  variant={selected ? 'default' : 'outline'}
                  className={selected ? SKY_CONTROL : SKY_OUTLINE}
                  disabled={busy}
                  aria-pressed={selected}
                  onClick={() => changeRecipient(agent)}
                  data-testid={`teaching-agent-option-${agent.id}`}
                >
                  {agent.name || agent.id}
                  {_tierLabel(agent) ? (
                    <span className="ml-1 text-sm">{_tierLabel(agent)}</span>
                  ) : null}
                </Button>
              );
            })}
          </div>
        )}
        {invalidGoal && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-sky-900 dark:text-sky-100 [overflow-wrap:anywhere]"
            role="status"
            data-testid="teaching-goal-save-blocked"
          >
            {GOAL_REFERENCE_BLOCKED_MESSAGE}
          </div>
        )}
        {goalRef.kind === 'goal' && hasAgent && (
          <label className="mt-1.5 flex items-center gap-2 text-sm text-sky-950 dark:text-sky-50">
            <input
              type="checkbox"
              checked={goalConfirmed}
              disabled={busy}
              onChange={(event) => {
                setGoalConfirmed(event.target.checked);
                setSaveError(null);
              }}
              data-testid="teaching-goal-confirm"
            />
            <span>
              Only for {learner} on “{goalRef.goalTitle}”
            </span>
          </label>
        )}
        {saveErrorText && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-red-700 dark:text-red-300 [overflow-wrap:anywhere]"
            role="alert"
            data-testid="teaching-notice"
          >
            <span data-testid="teaching-save-error">{saveErrorText}</span>
          </div>
        )}
        {editing ? (
          <div className="mt-2">
            <label
              htmlFor={lessonInputId}
              className="block text-sm font-medium text-sky-950 dark:text-sky-50"
            >
              Lesson
            </label>
            <textarea
              id={lessonInputId}
              data-testid="teaching-edit-input"
              value={draft}
              onChange={(event) => {
                setDraft(event.target.value);
                setSaveError(null);
              }}
              rows={3}
              disabled={busy}
              autoFocus
              aria-invalid={draftLength > MAX_LESSON_CHARS}
              aria-describedby={`${lessonInputId}-hint ${lessonInputId}-count`}
              className="mt-1 block w-full min-w-0 rounded-md border border-sky-400 bg-white px-3 py-2 text-base leading-5 text-sky-950 shadow-sm placeholder:text-sky-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-700 focus-visible:ring-offset-2 focus-visible:ring-offset-sky-50 disabled:cursor-not-allowed disabled:opacity-60 dark:border-sky-500 dark:bg-sky-950/70 dark:text-sky-50 dark:placeholder:text-sky-200 dark:focus-visible:ring-sky-200 dark:focus-visible:ring-offset-sky-950"
            />
            <p
              id={`${lessonInputId}-hint`}
              className="mt-1 text-sm text-sky-900 dark:text-sky-100"
            >
              Changes are saved only when you press Save lesson.
            </p>
            <_LessonLengthNote
              length={draftLength}
              always
              id={`${lessonInputId}-count`}
            />
          </div>
        ) : (
          <>
            <div className="mt-1.5 whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">
              {current.lesson}
            </div>
            <_LessonLengthNote length={currentLessonLength} />
          </>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {editing ? (
            <>
              <Button
                type="button"
                size="sm"
                className={SKY_CONTROL}
                disabled={!canSaveDraft}
                onClick={() => save(current.agent?.id || '', draft)}
                data-testid="teaching-save"
              >
                {saveButtonLabel}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className={SKY_GHOST}
                disabled={busy}
                onClick={cancelEdit}
                data-testid="teaching-edit-cancel"
              >
                Cancel
              </Button>
            </>
          ) : (
            <>
              <Button
                type="button"
                size="sm"
                className={SKY_CONTROL}
                disabled={!canSaveCurrent}
                onClick={() => save(current.agent?.id || '', current.lesson)}
                data-testid="teaching-save"
              >
                {saveButtonLabel}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className={SKY_OUTLINE}
                disabled={busy}
                onClick={startEdit}
                data-testid="teaching-edit"
              >
                Edit
              </Button>
            </>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className={SKY_GHOST}
            disabled={busy}
            onClick={dismiss}
            data-testid="teaching-dismiss"
          >
            Dismiss
          </Button>
        </div>
      </div>
    );
  }

  if (current.status === 'needs_agent') {
    const goalScoped = _isGoalScoped(current);
    const lessonLength = _lessonLength(current.lesson);
    const lessonTooLong = lessonLength > MAX_LESSON_CHARS;
    return (
      <div
        className={`mt-2 max-w-full break-words rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-50 ${className || ''}`}
        role="status"
        data-testid="teaching-needs-agent"
      >
        <div className="whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">
          {current.message}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <span
            className="inline-block max-w-full whitespace-normal break-words rounded bg-amber-100 px-1.5 py-0.5 text-sm font-medium text-amber-900 dark:bg-amber-900/70 dark:text-amber-50"
            data-testid="teaching-scope"
          >
            {goalScoped
              ? `${_goalScopeLabel(current)}${current.goal_inferred ? ' (inferred)' : ''}`
              : _globalScopeLabel()}
          </span>
        </div>
        {goalScoped && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-amber-900 dark:text-amber-100 [overflow-wrap:anywhere]"
            data-testid="teaching-goal-save-blocked"
          >
            {GOAL_SCOPE_BLOCKED_MESSAGE}
          </div>
        )}
        {saveError && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-red-700 dark:text-red-300 [overflow-wrap:anywhere]"
            role="alert"
            data-testid="teaching-notice"
          >
            <span data-testid="teaching-save-error">{saveError.message}</span>
          </div>
        )}
        {current.lesson ? (
          <div className="mt-1 whitespace-pre-wrap break-words text-sm italic [overflow-wrap:anywhere]">
            &quot;{current.lesson}&quot;
          </div>
        ) : null}
        <_LessonLengthNote length={lessonLength} />
        {(current.agents || []).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2" data-testid="teaching-agent-options">
            {(current.agents || []).map((agent) => (
              <Button
                key={agent.id}
                type="button"
                size="sm"
                variant="outline"
                className={`border-amber-300 bg-white text-amber-950 hover:bg-amber-100 dark:border-amber-600 dark:bg-amber-950/40 dark:text-amber-50 dark:hover:bg-amber-900/60 ${AMBER_CONTROL}`}
                disabled={busyId !== null || goalScoped || lessonTooLong}
                onClick={() => selectAgent(agent)}
                data-testid={`teaching-agent-option-${agent.id}`}
              >
                {busyId === agent.id ? 'Saving…' : agent.name || agent.id}
                {_tierLabel(agent) ? (
                  <span className="ml-1 text-sm text-amber-800 dark:text-amber-100">
                    {_tierLabel(agent)}
                  </span>
                ) : null}
              </Button>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className={`mt-2 max-w-full whitespace-pre-wrap break-words rounded-lg border px-3 py-2.5 text-sm [overflow-wrap:anywhere] ${className || ''}`}
      role="status"
      data-testid="teaching-notice"
    >
      {current.message}
    </div>
  );
}

export default TeachingNotice;
