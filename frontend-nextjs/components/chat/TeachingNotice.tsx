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
import React, { useId, useRef, useState } from 'react';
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

function _globalScopeLabel(agentLabel?: string | null): string {
  return agentLabel
    ? `Global · applies to all of ${agentLabel}'s work`
    : 'Global · applies to all work';
}

function _goalScopeLabel(notice: TeachingNoticeData): string {
  return notice.goal_title ? `this goal: ${notice.goal_title}` : 'this goal only';
}

function _isGoalScoped(notice: TeachingNoticeData): boolean {
  return notice.scope === 'goal' || Boolean(notice.goal_inferred);
}

const GOAL_SCOPE_BLOCKED_MESSAGE =
  'This lesson is scoped to this goal — saving it here would make it global, so saving is blocked.';
const MAX_LESSON_CHARS = 2000;
const SAVE_UNCONFIRMED_MESSAGE =
  "The save could not be confirmed — check Training before trying again. Your draft is still here.";
const SAVE_REJECTED_MESSAGE =
  "I couldn't save that lesson — nothing was changed. Try again or cancel.";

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
  const [saveError, setSaveError] = useState<string | null>(null);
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

  const widenToAllWork = async () => {
    const agentId = current.agent?.id;
    if (!agentId) return;
    setWidening(true);
    setUndoError(null);
    try {
      const res = await teachAgent(agentId, current.lesson);
      if (res && (res.status === 'ok' || res.status === 'duplicate')) {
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
    if (!agentId || !lessonToSave || busyId !== null || submittingRef.current) return;
    if (_isGoalScoped(current)) return;
    if (lessonToSave.length > MAX_LESSON_CHARS) return;

    submittingRef.current = true;
    setBusyId(agentId);
    setUndoError(null);
    setSaveError(null);
    try {
      let result: Awaited<ReturnType<typeof teachAgent>>;
      try {
        result = await teachAgent(
          agentId,
          lessonToSave,
          undefined,
          current.canvas_id || undefined,
        );
      } catch {
        // A transport failure is ambiguous: the lesson may already be saved.
        // Keep editing state, draft, recipient and canvas; never retry on its own.
        setSaveError(SAVE_UNCONFIRMED_MESSAGE);
        return;
      }
      if (result?.status !== 'ok') {
        // Explicitly rejected or skipped: the lesson was not saved. Keep the
        // card, draft, recipient and canvas intact so the user can retry or cancel.
        setSaveError(SAVE_REJECTED_MESSAGE);
        return;
      }
      const pickedAgent =
        current.agent?.id === agentId
          ? current.agent
          : (current.agents || []).find((agent) => agent.id === agentId)
            || current.agent
            || null;
      const savedAgent: TeachingAgentBrief = { ...(pickedAgent || {}), id: agentId };
      const savedLearner = _agentLabel(savedAgent);
      const scopePhrase = current.scope === 'goal'
        ? `${_goalScopeLabel(current)}${current.goal_inferred ? ' (inferred)' : ''}`
        : `all of ${savedLearner}'s work`;
      const saved: TeachingNoticeData = {
        ...current,
        status: 'saved',
        lesson: lessonToSave,
        agent: savedAgent,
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
            {current.scope === 'goal' ? (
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
    const hasAgent = Boolean(current.agent?.id);
    const learner = _agentLabel(current.agent);
    const busy = busyId !== null;
    const goalScoped = _isGoalScoped(current);
    const currentLessonLength = _lessonLength(current.lesson);
    const draftLength = _lessonLength(draft);
    const canSaveCurrent = hasAgent
      && currentLessonLength > 0
      && currentLessonLength <= MAX_LESSON_CHARS
      && !busy
      && !goalScoped;
    const canSaveDraft = hasAgent
      && draftLength > 0
      && draftLength <= MAX_LESSON_CHARS
      && !busy
      && !goalScoped;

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
        className={`mt-2 max-w-full rounded-lg border border-sky-300 bg-sky-50 px-3 py-2.5 text-sm text-sky-950 dark:border-sky-700 dark:bg-sky-950 dark:text-sky-50 ${className || ''}`}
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
        {goalScoped && (
          <div
            className="mt-1.5 whitespace-pre-wrap break-words text-sm text-sky-900 dark:text-sky-100 [overflow-wrap:anywhere]"
            role="status"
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
            <span data-testid="teaching-save-error">{saveError}</span>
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
                {busy ? 'Saving…' : saveError ? 'Try again' : 'Save lesson'}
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
                {busy ? 'Saving…' : saveError ? 'Try again' : 'Save lesson'}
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
            <span data-testid="teaching-save-error">{saveError}</span>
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
                onClick={() => save(agent.id, current.lesson)}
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
