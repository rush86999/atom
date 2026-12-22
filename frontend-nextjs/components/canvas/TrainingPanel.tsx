"use client";

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Pencil, RefreshCw, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiClient } from "@/lib/api-client";
import { getCurrentUserId } from "@/lib/identity";
import {
  approveTrainingProposal,
  CanvasTrainingContext,
  completeTrainingSession,
  deleteTeachingPoint,
  getAgentGraduationProgress,
  getCanvasTrainingContext,
  getTeachingHistory,
  fetchSelfDirectedProgress,
  getGraduationReadiness,
  GraduationProgress,
  GraduationReadiness,
  promoteAgent,
  isQualificationReviewPending,
  qualificationStateLabel,
  requestQualificationReview,
  appendTrainingTask,
  SelfDirectedAgentProgress,
  rejectTrainingProposal,
  teachAgent,
  TeachingHistoryEvent,
  TeachingPoint,
  updateTeachingPoint,
  updateTrainingGuidance,
} from "@/lib/maturity-api";
import { PlaybookSection } from "./PlaybookSection";
import { WhatAtomLearned } from "./WhatAtomLearned";
import { SelfDirectedPathwayCard } from "@/components/Agents/SelfDirectedPathwayCard";
import {
  EMPTY_PAYMENT_POLICY_DRAFT,
  PaymentPolicyEditor,
  paymentPolicyDraftFromPolicy,
  paymentPolicyDraftsDifferInPolicy,
  paymentPolicyEntriesFromSpec,
  paymentPolicyFromDraft,
  paymentPolicySummariesFromSpec,
  rawPaymentPoliciesFromSpec,
  summarizePaymentPolicy,
} from "./PaymentPolicyEditor";
import type { PaymentPolicy, PaymentPolicyDraft } from "./PaymentPolicyEditor";

// Session statuses the supervisor can still work (and complete). Mirrors
// _ACTIVE_SESSION_STATUSES on the backend.
const ACTIVE_STATUSES = ["scheduled", "active", "in_progress", "pending"];

const NEXT_TIER: Record<string, string> = {
  student: "intern",
  intern: "supervised",
  supervised: "autonomous",
};

const TIER_BADGE_CLASS: Record<string, string> = {
  student: "bg-amber-100 text-amber-800",
  intern: "bg-blue-100 text-blue-800",
  supervised: "bg-indigo-100 text-indigo-800",
  autonomous: "bg-green-100 text-green-800",
};

const TEACHING_PREVIEW_COUNT = 5;

// Only the structured format keys the lesson form can write. The journal editor
// exposes just the supported keys actually present on a point's format_spec,
// so a document lesson never shows email fields and a context-only point has
// no format editor. Anything else is left untouched (the backend merges the
// partial patch) and is never exposed as raw JSON here.
const POINT_FORMAT_KEYS = [
  "font_name",
  "font_size",
  "heading_order",
  "table_columns",
  "greeting",
  "signature",
  "subject_prefix",
] as const;

type PointFormatKey = (typeof POINT_FORMAT_KEYS)[number];
type PointFormatDraft = Record<PointFormatKey, string>;

const EMPTY_POINT_FORMAT_DRAFT: PointFormatDraft = {
  font_name: "",
  font_size: "",
  heading_order: "",
  table_columns: "",
  greeting: "",
  signature: "",
  subject_prefix: "",
};

const POINT_FORMAT_LABELS: Record<PointFormatKey, string> = {
  font_name: "Font name",
  font_size: "Font size (8–32)",
  heading_order: "Heading order (comma separated)",
  table_columns: "Table columns (comma separated)",
  greeting: "Email greeting",
  signature: "Email signature",
  subject_prefix: "Email subject prefix",
};

const POINT_FORMAT_ARIA_LABELS: Record<PointFormatKey, string> = {
  font_name: "Font name",
  font_size: "Font size",
  heading_order: "Heading order",
  table_columns: "Table columns",
  greeting: "Email greeting",
  signature: "Email signature",
  subject_prefix: "Email subject prefix",
};

const POINT_FORMAT_PLACEHOLDERS: Record<PointFormatKey, string> = {
  font_name: "e.g. Georgia",
  font_size: "8–32",
  heading_order: "e.g. Summary, Details",
  table_columns: "e.g. Item, Amount",
  greeting: "e.g. Dear customer",
  signature: "e.g. The team",
  subject_prefix: "e.g. [Invoice]",
};

const FONT_SIZE_ERROR = "Font size must be a whole number between 8 and 32.";

function pointFormatDraftValue(value: unknown): string {
  if (Array.isArray(value)) return value.map((item) => String(item)).join(", ");
  if (value === null || value === undefined) return "";
  return String(value);
}

function pointFormatDraftFromSpec(spec: unknown): PointFormatDraft {
  const record =
    spec && typeof spec === "object" && !Array.isArray(spec)
      ? (spec as Record<string, unknown>)
      : {};
  const draft = { ...EMPTY_POINT_FORMAT_DRAFT };
  for (const key of POINT_FORMAT_KEYS) {
    draft[key] = pointFormatDraftValue(record[key]);
  }
  return draft;
}

function pointFormatList(value: string): string[] {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function pointFormatKeys(point: TeachingPoint): PointFormatKey[] {
  const spec =
    point.format_spec && typeof point.format_spec === "object"
    && !Array.isArray(point.format_spec)
      ? point.format_spec
      : {};
  return POINT_FORMAT_KEYS.filter((key) =>
    Object.prototype.hasOwnProperty.call(spec, key)
  );
}

function pointSupportsPaymentPolicies(point: TeachingPoint): boolean {
  const appliesTo = point.applies_to;
  if (Array.isArray(appliesTo) && appliesTo.length > 0) {
    return appliesTo.includes("document");
  }
  // Legacy/untagged points that already carry a policy remain correctable.
  return paymentPolicyEntriesFromSpec(point.format_spec).length > 0;
}

function pointFormatValueUnchanged(
  key: PointFormatKey,
  current: string,
  original: unknown
): boolean {
  const displayed = pointFormatDraftValue(original);
  // Compare the text as shown first: an untouched list is never split, so a
  // value that legitimately contains a comma cannot be rewritten by accident.
  if (current === displayed || current.trim() === displayed.trim()) return true;
  if (key === "heading_order" || key === "table_columns") {
    const originalList = Array.isArray(original)
      ? original.map((item) => String(item))
      : pointFormatList(displayed);
    return JSON.stringify(pointFormatList(current)) === JSON.stringify(originalList);
  }
  return false;
}

/** Build a partial format_spec containing ONLY values the human changed. */
function pointFormatPatch(
  draft: PointFormatDraft,
  originalSpec: unknown
): { spec?: Record<string, unknown>; error?: string } {
  const record =
    originalSpec && typeof originalSpec === "object" && !Array.isArray(originalSpec)
      ? (originalSpec as Record<string, unknown>)
      : {};
  const spec: Record<string, unknown> = {};
  for (const key of POINT_FORMAT_KEYS) {
    // The editor only exposes keys this point already has. Never add a new
    // format key (or a field belonging to another output type) through it.
    if (!Object.prototype.hasOwnProperty.call(record, key)) continue;
    if (pointFormatValueUnchanged(key, draft[key], record[key])) continue;
    const value = draft[key].trim();
    if (!value) {
      return { error: key === "font_size" ? FONT_SIZE_ERROR : "Format values cannot be blank." };
    }
    if (key === "font_size") {
      if (!/^\d+$/.test(value)) return { error: FONT_SIZE_ERROR };
      const size = Number(value);
      if (size < 8 || size > 32) return { error: FONT_SIZE_ERROR };
      spec.font_size = size;
    } else if (key === "heading_order" || key === "table_columns") {
      const list = pointFormatList(value);
      if (!list.length) return { error: "Format values cannot be blank." };
      spec[key] = list;
    } else {
      spec[key] = value;
    }
  }
  return { spec: Object.keys(spec).length ? spec : undefined };
}

function formatPointDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function formatHistoryTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function pointExpectedRevision(point: TeachingPoint | undefined): number | undefined {
  const revision = point?.revision;
  return typeof revision === "number" && Number.isInteger(revision) && revision >= 1
    ? revision
    : undefined;
}

function isStaleTeachingPointError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const candidate = error as { stale?: unknown; status?: unknown; message?: unknown };
  if (candidate.stale === true || candidate.status === 409) return true;
  return typeof candidate.message === "string"
    && /\bstale\b|409|changed since/i.test(candidate.message);
}

// Stable serialization used to compare a point captured when an edit/withdraw
// opened with the point in the latest refresh. Positional ids such as log:0
// carry no revision, so their content/identity snapshot is what detects a
// different lesson occupying the same slot.
function canonicalPointValue(value: unknown): string {
  if (value === undefined) return "undefined";
  if (value === null || typeof value !== "object") return JSON.stringify(value) ?? "undefined";
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalPointValue(item)).join(",")}]`;
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record)
    .filter((key) => record[key] !== undefined)
    .sort();
  return `{${keys
    .map((key) => `${JSON.stringify(key)}:${canonicalPointValue(record[key])}`)
    .join(",")}}`;
}

function teachingPointFingerprint(point: TeachingPoint): string {
  return canonicalPointValue(point);
}

function snapshotTeachingPoint(point: TeachingPoint): TeachingPoint {
  try {
    return JSON.parse(JSON.stringify(point)) as TeachingPoint;
  } catch {
    return { ...point };
  }
}

type PointOrigin = {
  id: string;
  revision: number | undefined;
  fingerprint: string;
  point: TeachingPoint;
};

type PointOriginState =
  | { status: "ok"; current: TeachingPoint }
  | { status: "changed"; current: TeachingPoint }
  | { status: "missing" };

type PointConflictState =
  | { status: "changed"; current: TeachingPoint }
  | { status: "missing" };

function createPointOrigin(point: TeachingPoint): PointOrigin {
  return {
    id: point.id,
    revision: pointExpectedRevision(point),
    fingerprint: teachingPointFingerprint(point),
    point: snapshotTeachingPoint(point),
  };
}

function inspectPointOrigin(
  origin: PointOrigin,
  points: TeachingPoint[] | undefined
): PointOriginState {
  const current = (points ?? []).find((point) => point.id === origin.id);
  if (!current) return { status: "missing" };
  if (
    teachingPointFingerprint(current) !== origin.fingerprint
    || pointExpectedRevision(current) !== origin.revision
  ) {
    return { status: "changed", current };
  }
  return { status: "ok", current };
}

function pointEditDraftCopyText(
  draft: { text: string; topic: string },
  formatDraft: PointFormatDraft,
  originalPoint: TeachingPoint,
  reason: string
): string {
  const parts: string[] = [];
  if (draft.text) parts.push(draft.text);
  if (originalPoint.source !== "observation") {
    const originalTopic = originalPoint.topic === "general" ? "" : originalPoint.topic;
    if (draft.topic.trim() && draft.topic.trim() !== originalTopic.trim()) {
      parts.push(`Topic: ${draft.topic.trim()}`);
    }
    const originalSpec =
      originalPoint.format_spec
      && typeof originalPoint.format_spec === "object"
      && !Array.isArray(originalPoint.format_spec)
        ? (originalPoint.format_spec as Record<string, unknown>)
        : {};
    for (const key of pointFormatKeys(originalPoint)) {
      if (pointFormatValueUnchanged(key, formatDraft[key], originalSpec[key])) continue;
      const value = formatDraft[key].trim();
      if (value) parts.push(`${POINT_FORMAT_LABELS[key]}: ${value}`);
    }
  }
  if (reason.trim()) parts.push(`Reason: ${reason.trim()}`);
  return parts.join("\n");
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy copy path when the Clipboard API rejects.
  }
  if (typeof document === "undefined") return false;
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const copied = typeof document.execCommand === "function"
      && document.execCommand("copy");
    document.body.removeChild(textarea);
    return copied;
  } catch {
    return false;
  }
}

/**
 * Training panel for the canvas page — the supervisor (or any teacher)
 * trains the agent ON the canvas they are co-editing:
 *
 * - agent maturity card + career progress (episodes to next tier)
 * - teach a lesson (the learning channel, +confidence), optionally ALSO as
 *   a playbook draft (Playbook Journey P2 — structured steps awaiting
 *   approval in the Playbooks section below)
 * - playbooks: correction/taught drafts queue for one-click approval (P1)
 * - active training session: lesson editor, live evidence, suggested tasks
 *   (delivered over the training chat so the supervised pass is recorded as
 *   an episode), and the evidence-gated score & complete form
 * - pending training proposal: approve/reject without leaving the canvas
 * - graduation: readiness score + promote (supervisor-only)
 *
 * Self-fetching via GET /api/maturity/training/context; every mutation goes
 * through the existing /api/maturity + graduation endpoints.
 */
export function TrainingPanel({
  canvasId,
  agentIdHint,
  canvasType,
  onContextLoaded,
  onPlaybookDraftsChange,
  onAddAgent,
}: {
  canvasId: string;
  agentIdHint?: string;
  /** The open canvas's type — the teach-as-playbook trigger chip (P2). */
  canvasType?: string;
  onContextLoaded?: (ctx: CanvasTrainingContext) => void;
  /** Draft-playbook count for the Training tab badge (P1). */
  onPlaybookDraftsChange?: (count: number) => void;
  /** Canvas journey step 2: CTA to attach a hire when none resolves. */
  onAddAgent?: () => void;
}) {
  const [ctx, setCtx] = useState<CanvasTrainingContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [progress, setProgress] = useState<GraduationProgress | null>(null);
  const [readiness, setReadiness] = useState<GraduationReadiness | null>(null);
  // Self-directed STUDENT pathway evidence (guides the supervisor's
  // promote decision — the card IS the review surface for that pathway).
  const [selfDirected, setSelfDirected] = useState<SelfDirectedAgentProgress | null>(null);

  // Teach form
  const [lesson, setLesson] = useState("");
  const [topic, setTopic] = useState("");
  const [teachBusy, setTeachBusy] = useState(false);
  // Optional structured scope/format guidance. The lesson text carries the
  // method; these fields make applicability and output formatting explicit
  // instead of relying on prose the renderer cannot verify.
  const [appliesTo, setAppliesTo] = useState<string[]>([]);
  const [formatFont, setFormatFont] = useState("");
  const [formatSize, setFormatSize] = useState("");
  const [formatHeadings, setFormatHeadings] = useState("");
  const [formatColumns, setFormatColumns] = useState("");
  const [formatGreeting, setFormatGreeting] = useState("");
  const [formatSignature, setFormatSignature] = useState("");
  const [formatSubjectPrefix, setFormatSubjectPrefix] = useState("");
  const [teachContext, setTeachContext] = useState("");
  const [taskScope, setTaskScope] = useState("");
  const [recipientCondition, setRecipientCondition] = useState("");
  const [qualification, setQualification] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [effectiveTo, setEffectiveTo] = useState("");
  // P2: ALSO capture the lesson as a structured playbook draft.
  const [asPlaybook, setAsPlaybook] = useState(false);
  // Opt-in payment guidance for document lessons only. These fields are never
  // shown or sent unless the mentor selects Document and opts in.
  const [paymentOptIn, setPaymentOptIn] = useState(false);
  const [paymentDraft, setPaymentDraft] = useState<PaymentPolicyDraft>({
    ...EMPTY_PAYMENT_POLICY_DRAFT,
  });
  const [paymentReviewOpen, setPaymentReviewOpen] = useState(false);
  const paymentPolicyIdRef = useRef<string | null>(null);
  // Bumped when a teach actually drafted a rule — PlaybookSection re-reads so
  // the new draft shows in the queue below (it self-fetches on mount only).
  const [playbookRefreshKey, setPlaybookRefreshKey] = useState(0);

  // Lesson plan editor (objective + one-task-per-line)
  const [lessonDraft, setLessonDraft] = useState<{ objective: string; tasks: string }>({ objective: "", tasks: "" });
  const [lessonBusy, setLessonBusy] = useState(false);

  // Suggested task → training chat
  const [taskText, setTaskText] = useState("");
  const [taskBusy, setTaskBusy] = useState(false);

  // Score & complete form
  const [form, setForm] = useState({ score: "0.8", feedback: "", capabilities: "" });
  const [completeBusy, setCompleteBusy] = useState(false);
  const [completion, setCompletion] = useState<Record<string, unknown> | null>(null);

  // Proposal decisions
  const [rejectReason, setRejectReason] = useState("");
  const [proposalBusy, setProposalBusy] = useState(false);

  // Graduation
  const [promoteBusy, setPromoteBusy] = useState(false);
  const [qualificationBusy, setQualificationBusy] = useState(false);
  const [readinessRefreshKey, setReadinessRefreshKey] = useState(0);
  const [selectedBundles, setSelectedBundles] = useState<string[]>([]);

  // Teaching points journal (collapsible when long)
  const [showAllTeaching, setShowAllTeaching] = useState(false);
  // Supervisor-only audit trail, loaded on demand and scoped to the current agent.
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyEvents, setHistoryEvents] = useState<TeachingHistoryEvent[] | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const historyPanelId = useId();
  const historyRequestRef = useRef(0);
  const historyAgentRef = useRef<string | null>(null);
  // Inline correction of ONE journal entry. A lesson is permanent guidance
  // injected at work time, so a wrong/duplicated/superseded point must be
  // fixable in place rather than re-taught around.
  const [editingPointId, setEditingPointId] = useState<string | null>(null);
  const [pointDraft, setPointDraft] = useState({ text: "", topic: "" });
  const [pointFormatDraft, setPointFormatDraft] = useState<PointFormatDraft>({
    ...EMPTY_POINT_FORMAT_DRAFT,
  });
  const [pointReason, setPointReason] = useState("");
  const [pointBusy, setPointBusy] = useState(false);
  // Inline withdrawal confirmation (replaces window.confirm): explicit reason
  // and a distinct confirm step so a stray click never removes a lesson.
  const [withdrawPointId, setWithdrawPointId] = useState<string | null>(null);
  const [withdrawReason, setWithdrawReason] = useState("");
  // The point (identity + revision + content) captured when the editor or
  // withdrawal opened. Refreshes compare against this snapshot so a save never
  // silently retargets guidance another mentor already changed.
  const [editOrigin, setEditOrigin] = useState<PointOrigin | null>(null);
  const [withdrawOrigin, setWithdrawOrigin] = useState<PointOrigin | null>(null);
  // Set when the server rejects a correction/withdrawal as stale (409). The
  // conflict stays blocked until an explicit reopen after a successful reload,
  // even if a refresh returns the same revision or fails.
  const [editConflictVersion, setEditConflictVersion] = useState<number | null>(null);
  const [withdrawConflictVersion, setWithdrawConflictVersion] = useState<number | null>(null);
  const [editCopyFeedback, setEditCopyFeedback] = useState<"idle" | "copied" | "failed">("idle");
  const [withdrawCopyFeedback, setWithdrawCopyFeedback] = useState<"idle" | "copied" | "failed">("idle");
  // Correction state for ONE existing payment policy at a time. The method key
  // selects the policy in the captured format_spec; all other policies and
  // unknown keys stay in the map and are written back only when one changes.
  const [editPaymentKey, setEditPaymentKey] = useState<string | null>(null);
  const [editPaymentDraft, setEditPaymentDraft] = useState<PaymentPolicyDraft | null>(null);
  const [editPaymentReview, setEditPaymentReview] = useState(false);
  const contextReloadCountRef = useRef(0);
  const [contextReloadCount, setContextReloadCount] = useState(0);
  const loadRequestRef = useRef(0);
  const agentEpochRef = useRef(0);
  const scopeKey = `${canvasId}\u0000${agentIdHint ?? ""}`;
  const scopeKeyRef = useRef(scopeKey);
  scopeKeyRef.current = scopeKey;

  const load = useCallback(async (): Promise<boolean> => {
    const requestScopeKey = scopeKey;
    if (requestScopeKey !== scopeKeyRef.current) return false;
    const requestId = ++loadRequestRef.current;
    const isCurrentLoad = () =>
      requestScopeKey === scopeKeyRef.current && requestId === loadRequestRef.current;
    setError(null);
    try {
      const context = await getCanvasTrainingContext(canvasId, agentIdHint);
      if (!isCurrentLoad()) return false;
      setCtx(context);
      onContextLoaded?.(context);
      if (context.agent) {
        // Best-effort: AGENT_VIEW-gated; non-viewers just lose the bar.
        try {
          const progress = await getAgentGraduationProgress(context.agent.id);
          if (!isCurrentLoad()) return false;
          setProgress(progress);
        } catch {
          if (!isCurrentLoad()) return false;
          setProgress(null);
        }
      } else {
        setProgress(null);
      }
      // Self-directed evidence: only meaningful for STUDENT-tier hires.
      if (context.agent && (context.agent.tier || "").toLowerCase() === "student") {
        try {
          const selfDirectedProgress = await fetchSelfDirectedProgress(context.agent.id);
          if (!isCurrentLoad()) return false;
          setSelfDirected(selfDirectedProgress);
        } catch {
          if (!isCurrentLoad()) return false;
          setSelfDirected(null);
        }
      } else {
        setSelfDirected(null);
      }
      if (!isCurrentLoad()) return false;
      contextReloadCountRef.current += 1;
      setContextReloadCount(contextReloadCountRef.current);
      return true;
    } catch (e) {
      if (!isCurrentLoad()) return false;
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      if (isCurrentLoad()) setLoading(false);
    }
  }, [canvasId, agentIdHint, onContextLoaded, scopeKey]);

  useEffect(() => {
    load();
  }, [load]);

  const agent = ctx?.agent ?? null;
  const agentId = agent?.id ?? null;
  const isSupervisor = ctx?.viewer_is_supervisor ?? false;
  const editOriginState = editOrigin
    ? inspectPointOrigin(editOrigin, ctx?.teaching_points)
    : null;
  const editReloaded =
    editConflictVersion !== null && contextReloadCount > editConflictVersion;
  const editConflict: PointConflictState | null =
    editOrigin && editOriginState
      ? editOriginState.status !== "ok"
        ? editOriginState
        : editConflictVersion !== null
          ? { status: "changed", current: editOriginState.current }
          : null
      : null;
  const editCanReopen =
    editConflict !== null
    && editOriginState !== null
    && editOriginState.status !== "missing"
    && (editConflictVersion === null || editReloaded);
  const withdrawOriginState = withdrawOrigin
    ? inspectPointOrigin(withdrawOrigin, ctx?.teaching_points)
    : null;
  const withdrawReloaded =
    withdrawConflictVersion !== null && contextReloadCount > withdrawConflictVersion;
  const withdrawConflict: PointConflictState | null =
    withdrawOrigin && withdrawOriginState
      ? withdrawOriginState.status !== "ok"
        ? withdrawOriginState
        : withdrawConflictVersion !== null
          ? { status: "changed", current: withdrawOriginState.current }
          : null
      : null;
  const withdrawCanReopen =
    withdrawConflict !== null
    && withdrawOriginState !== null
    && withdrawOriginState.status !== "missing"
    && (withdrawConflictVersion === null || withdrawReloaded);

  const loadTeachingHistory = useCallback(async (targetAgentId: string) => {
    if (historyAgentRef.current !== null && historyAgentRef.current !== targetAgentId) return;
    const requestId = ++historyRequestRef.current;
    historyAgentRef.current = targetAgentId;
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const events = await getTeachingHistory(targetAgentId);
      if (requestId !== historyRequestRef.current || historyAgentRef.current !== targetAgentId) return;
      setHistoryEvents(events);
    } catch (e) {
      if (requestId !== historyRequestRef.current || historyAgentRef.current !== targetAgentId) return;
      setHistoryError(e instanceof Error ? e.message : String(e));
    } finally {
      if (requestId === historyRequestRef.current && historyAgentRef.current === targetAgentId) {
        setHistoryLoading(false);
      }
    }
  }, []);

  useEffect(() => () => {
    historyRequestRef.current += 1;
  }, []);

  // Any in-flight correction/withdrawal belongs to the agent/scope it started
  // under. Switching scope or agent makes its late responses inert.
  useEffect(() => {
    agentEpochRef.current += 1;
  }, [canvasId, agentIdHint, agentId]);

  // A different agent or canvas gets fresh, collapsed history/editor state;
  // any in-flight history read for the previous agent is ignored on arrival.
  useEffect(() => {
    historyRequestRef.current += 1;
    historyAgentRef.current = agentId;
    setHistoryEvents(null);
    setHistoryError(null);
    setHistoryLoading(false);
    setHistoryOpen(false);
    setEditingPointId(null);
    setEditOrigin(null);
    setEditConflictVersion(null);
    setEditCopyFeedback("idle");
    setPointDraft({ text: "", topic: "" });
    setPointFormatDraft({ ...EMPTY_POINT_FORMAT_DRAFT });
    setPointReason("");
    setWithdrawPointId(null);
    setWithdrawOrigin(null);
    setWithdrawConflictVersion(null);
    setWithdrawCopyFeedback("idle");
    setWithdrawReason("");
    setPointBusy(false);
    setEditPaymentKey(null);
    setEditPaymentDraft(null);
    setEditPaymentReview(false);
    setPaymentOptIn(false);
    setPaymentDraft({ ...EMPTY_PAYMENT_POLICY_DRAFT });
    setPaymentReviewOpen(false);
    paymentPolicyIdRef.current = null;
  }, [agentId, canvasId]);

  const toggleTeachingHistory = () => {
    if (!agentId) return;
    if (historyOpen) {
      setHistoryOpen(false);
      return;
    }
    setHistoryOpen(true);
    if (historyEvents === null && !historyLoading) {
      void loadTeachingHistory(agentId);
    }
  };

  const refreshTeachingHistoryIfLoaded = async (targetAgentId: string) => {
    if (historyEvents === null && !historyOpen) return;
    await loadTeachingHistory(targetAgentId);
  };
  const session = ctx?.linked_session ?? null;
  const sessionActive =
    !!session && ACTIVE_STATUSES.includes((session.status || "").toLowerCase());
  const tier = (agent?.tier || "student").toLowerCase();
  const nextTier = NEXT_TIER[tier];

  // Lesson plan draft follows the loaded SESSION (panel refreshes of the
  // same session must not clobber unsaved edits — the plan object is
  // re-created on every fetch, so keying on it reset the draft each load).
  useEffect(() => {
    const plan = (session?.lesson_plan ?? {}) as Record<string, unknown>;
    const tasks = Array.isArray(plan.tasks) ? (plan.tasks as string[]) : [];
    setLessonDraft({
      objective: typeof plan.objective === "string" ? plan.objective : "",
      tasks: tasks.join("\n"),
    });
    setCompletion(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.id]);

  // Readiness (supervisors only — the promote decision needs it).
  useEffect(() => {
    if (!isSupervisor || !agentId || !nextTier) {
      setReadiness(null);
      return;
    }
    let cancelled = false;
    getGraduationReadiness(agentId, nextTier.toUpperCase())
      .then((r) => !cancelled && setReadiness(r))
      .catch(() => !cancelled && setReadiness(null));
    return () => {
      cancelled = true;
    };
  }, [isSupervisor, agentId, nextTier, readinessRefreshKey]);

  const handlePaymentOptInChange = (checked: boolean) => {
    setPaymentOptIn(checked);
    setPaymentReviewOpen(false);
    if (!checked) {
      setPaymentDraft({ ...EMPTY_PAYMENT_POLICY_DRAFT });
      paymentPolicyIdRef.current = null;
    }
  };

  const handleTeachPaymentDraftChange = (next: PaymentPolicyDraft) => {
    if (paymentPolicyDraftsDifferInPolicy(paymentDraft, next)) {
      setPaymentReviewOpen(false);
    }
    setPaymentDraft(next);
  };

  const handleTeach = async () => {
    if (!agent || !lesson.trim()) return;
    const isRecord = (value: unknown): value is Record<string, unknown> =>
      typeof value === "object" && value !== null && !Array.isArray(value);
    const sameOrderedList = (left: unknown, right: unknown): boolean => {
      if (!Array.isArray(left) || !Array.isArray(right)) return false;
      return (
        left.length === right.length &&
        left.every((item, index) => Object.is(item, right[index]))
      );
    };
    const sameOptionalFee = (left: unknown, right: unknown): boolean =>
      left === right ||
      ((left === null || left === undefined) &&
        (right === null || right === undefined));
    const matchesPaymentPolicy = (
      echoed: unknown,
      expected: PaymentPolicy,
    ): boolean => {
      if (!isRecord(echoed) || !isRecord(expected)) return false;
      return (
        echoed.id === expected.id &&
        echoed.revision === expected.revision &&
        echoed.method === expected.method &&
        echoed.currency === expected.currency &&
        sameOrderedList(echoed.allowed_categories, expected.allowed_categories) &&
        echoed.max_total === expected.max_total &&
        echoed.fee_rate === expected.fee_rate &&
        sameOptionalFee(echoed.fee_from, expected.fee_from) &&
        sameOptionalFee(echoed.fee_above, expected.fee_above)
      );
    };
    const paymentEnabled =
      appliesTo.length === 1 && appliesTo[0] === "document" && paymentOptIn;
    let paymentPolicy: PaymentPolicy | null = null;
    if (paymentEnabled) {
      const built = paymentPolicyFromDraft(paymentDraft, {
        id: paymentPolicyIdRef.current ?? undefined,
      });
      if (built.error || !built.policy) {
        setPaymentReviewOpen(false);
        setError(built.error ?? "Complete the payment option before teaching.");
        return;
      }
      paymentPolicy = built.policy;
      paymentPolicyIdRef.current = built.policy.id;
      if (!paymentReviewOpen) {
        // Never save a payment policy on the first click: show the review
        // summary and wait for the explicit confirmation button.
        setError(null);
        setNotice(null);
        setPaymentReviewOpen(true);
        return;
      }
    } else if (paymentReviewOpen) {
      setPaymentReviewOpen(false);
    }
    setTeachBusy(true);
    setError(null);
    setNotice(null);
    try {
      // canvasId rides along so the lesson stores WHAT it was taught on —
      // retrieval later shows the agent the canvas context, not just the rule.
      const formatSpec: Record<string, unknown> = {};
      if (formatFont.trim()) formatSpec.font_name = formatFont.trim();
      if (formatSize.trim()) formatSpec.font_size = Number(formatSize.trim());
      if (formatHeadings.trim()) {
        formatSpec.heading_order = formatHeadings
          .split(",").map((item) => item.trim()).filter(Boolean);
      }
      if (formatColumns.trim()) {
        formatSpec.table_columns = formatColumns
          .split(",").map((item) => item.trim()).filter(Boolean);
      }
      if (formatGreeting.trim()) formatSpec.greeting = formatGreeting.trim();
      if (formatSignature.trim()) formatSpec.signature = formatSignature.trim();
      if (formatSubjectPrefix.trim()) {
        formatSpec.subject_prefix = formatSubjectPrefix.trim();
      }
      if (paymentPolicy) {
        // One method per form; the lesson text itself stays untouched.
        formatSpec.payment_policies = { [paymentPolicy.method]: paymentPolicy };
      }
      const conditions: Record<string, string> = {};
      if (taskScope.trim()) conditions.task_scope = taskScope.trim();
      if (recipientCondition.trim()) {
        conditions.recipient = recipientCondition.trim();
      }
      const context: Record<string, string> = {};
      if (teachContext.trim()) context.business_category = teachContext.trim();
      if (qualification.trim()) context.qualification = qualification.trim();
      // A task-scoped lesson is more specific than a general lesson. Keeping
      // the scope in context (as well as the condition) lets the resolver
      // override the general rule instead of treating the two as a tie.
      if (taskScope.trim()) context.task_scope = taskScope.trim();
      if (effectiveFrom.trim()) context.effective_from = effectiveFrom.trim();
      if (effectiveTo.trim()) context.effective_to = effectiveTo.trim();
      const result = await teachAgent(agent.id, lesson.trim(), topic.trim() || undefined, canvasId, {
        asPlaybook,
        playbookCanvasType: asPlaybook ? canvasType : undefined,
        appliesTo: appliesTo.length ? appliesTo : undefined,
        formatSpec: Object.keys(formatSpec).length ? formatSpec : undefined,
        conditions: Object.keys(conditions).length ? conditions : undefined,
        context: Object.keys(context).length ? context : undefined,
      });
      const status = String((result as Record<string, unknown>).status ?? "ok");
      const draftedPlaybook = Boolean((result as Record<string, unknown>).playbook_id);
      if (paymentPolicy) {
        const formatSpecEcho =
          isRecord(result) && result.status === "ok"
            ? result.format_spec
            : null;
        const policiesEcho = isRecord(formatSpecEcho)
          ? formatSpecEcho.payment_policies
          : null;
        const echoedPolicy = isRecord(policiesEcho)
          ? policiesEcho[paymentPolicy.method]
          : null;
        if (
          !isRecord(result) ||
          result.status !== "ok" ||
          !matchesPaymentPolicy(echoedPolicy, paymentPolicy)
        ) {
          setNotice(null);
          setError(
            "Could not confirm saved terms; check the journal before retry.",
          );
          setPaymentReviewOpen(false);
          return;
        }
      }
      setNotice(
        paymentPolicy
          ? draftedPlaybook
            ? `Lesson recorded — playbook draft created below for approval. Payment option saved for future quotes.`
            : `Lesson recorded — payment option saved for future quotes.`
          : status === "ok"
            ? draftedPlaybook
              ? `Lesson recorded — playbook draft created below for approval.`
              : `Lesson recorded — ${agent.name}'s confidence grew.`
            : status === "skipped"
              ? `${agent.name} is not a STUDENT — lessons apply to students (training confers maturity, learning alone never does).`
              : "Lesson recorded."
      );
      setLesson("");
      setTopic("");
      setAppliesTo([]);
      setFormatFont("");
      setFormatSize("");
      setFormatHeadings("");
      setFormatColumns("");
      setFormatGreeting("");
      setFormatSignature("");
      setFormatSubjectPrefix("");
      setTeachContext("");
      setTaskScope("");
      setRecipientCondition("");
      setQualification("");
      setEffectiveFrom("");
      setEffectiveTo("");
      setAsPlaybook(false);
      setPaymentOptIn(false);
      setPaymentDraft({ ...EMPTY_PAYMENT_POLICY_DRAFT });
      setPaymentReviewOpen(false);
      paymentPolicyIdRef.current = null;
      // The journal below should show the point just taught — refresh.
      if (status === "ok") await load();
      // …and the Playbooks queue must show the rule /teach just drafted.
      if (draftedPlaybook) setPlaybookRefreshKey((k) => k + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setTeachBusy(false);
    }
  };

  // ── Teaching-point journal: in-place correction / removal ──────────────
  // A lesson is permanent guidance injected at work time (get_agent_lessons),
  // so a wrong, duplicated, or superseded point must be fixable here — the
  // alternative is teaching around a bad rule forever.
  const startPointEdit = (point: TeachingPoint) => {
    setEditingPointId(point.id);
    setEditOrigin(createPointOrigin(point));
    setEditConflictVersion(null);
    setEditCopyFeedback("idle");
    setWithdrawPointId(null);
    setWithdrawOrigin(null);
    setWithdrawConflictVersion(null);
    setWithdrawCopyFeedback("idle");
    setWithdrawReason("");
    setPointDraft({
      text: point.text,
      // "general" is the absence of a topic, not a topic to retype.
      topic: point.topic === "general" ? "" : point.topic,
    });
    // Always rebuild from THIS point so switching editors cannot leak the
    // previous draft's format values.
    setPointFormatDraft(pointFormatDraftFromSpec(point.format_spec));
    const paymentPolicies = paymentPolicyEntriesFromSpec(point.format_spec);
    const firstPayment = paymentPolicies[0];
    setEditPaymentKey(firstPayment ? firstPayment[0] : null);
    setEditPaymentDraft(
      firstPayment ? paymentPolicyDraftFromPolicy(firstPayment[1], firstPayment[0]) : null
    );
    setEditPaymentReview(false);
    setPointReason("");
    setError(null);
    setNotice(null);
  };

  const cancelPointEdit = () => {
    setEditingPointId(null);
    setEditOrigin(null);
    setEditConflictVersion(null);
    setEditCopyFeedback("idle");
    setPointDraft({ text: "", topic: "" });
    setPointFormatDraft({ ...EMPTY_POINT_FORMAT_DRAFT });
    setEditPaymentKey(null);
    setEditPaymentDraft(null);
    setEditPaymentReview(false);
    setPointReason("");
  };

  const startWithdrawPoint = (point: TeachingPoint) => {
    setWithdrawPointId(point.id);
    setWithdrawOrigin(createPointOrigin(point));
    setWithdrawConflictVersion(null);
    setWithdrawCopyFeedback("idle");
    setWithdrawReason("");
    setError(null);
    setNotice(null);
  };

  const cancelWithdrawPoint = () => {
    setWithdrawPointId(null);
    setWithdrawOrigin(null);
    setWithdrawConflictVersion(null);
    setWithdrawCopyFeedback("idle");
    setWithdrawReason("");
  };

  const selectEditPaymentPolicy = (key: string) => {
    if (!editOrigin) return;
    const rawPolicy = rawPaymentPoliciesFromSpec(editOrigin.point.format_spec)[key];
    if (!rawPolicy || typeof rawPolicy !== "object" || Array.isArray(rawPolicy)) return;
    setEditPaymentKey(key);
    setEditPaymentDraft(
      paymentPolicyDraftFromPolicy(rawPolicy as Record<string, unknown>, key)
    );
    setEditPaymentReview(false);
  };

  const handleEditPaymentDraftChange = (next: PaymentPolicyDraft) => {
    if (editPaymentDraft && paymentPolicyDraftsDifferInPolicy(editPaymentDraft, next)) {
      setEditPaymentReview(false);
    }
    setEditPaymentDraft(next);
  };

  const buildEditPaymentPatch = ():
    | { materialChange: false; error?: string; map?: undefined }
    | { materialChange: true; error?: undefined; map: Record<string, PaymentPolicy> } => {
    if (!editOrigin || !editPaymentKey || !editPaymentDraft) {
      return { materialChange: false };
    }
    const rawPolicies = rawPaymentPoliciesFromSpec(editOrigin.point.format_spec);
    const rawOriginal = rawPolicies[editPaymentKey];
    if (!rawOriginal || typeof rawOriginal !== "object" || Array.isArray(rawOriginal)) {
      return { materialChange: false };
    }
    const originalPolicy = rawOriginal as PaymentPolicy;
    const initialDraft = paymentPolicyDraftFromPolicy(originalPolicy, editPaymentKey);
    if (!paymentPolicyDraftsDifferInPolicy(initialDraft, editPaymentDraft)) {
      // Untouched form (or only live-example amounts changed): no material
      // policy edit, so do not validate or rewrite valid legacy data.
      return { materialChange: false };
    }
    const fallbackId = typeof originalPolicy.id === "string" && originalPolicy.id.trim()
      ? originalPolicy.id
      : `payment_policy_${editPaymentKey}`;
    const built = paymentPolicyFromDraft(editPaymentDraft, {
      existing: originalPolicy,
      id: fallbackId,
    });
    if (built.error || !built.policy) {
      return {
        materialChange: false,
        error: built.error ?? "Complete the payment option before saving.",
      };
    }
    if (!built.materialChange) return { materialChange: false };
    return {
      materialChange: true,
      // Start from the raw map so unknown entries and every other method
      // survive a single-policy correction.
      map: {
        ...(rawPolicies as Record<string, PaymentPolicy>),
        [editPaymentKey]: built.policy,
      },
    };
  };

  const handleSavePointEdit = async (policyConfirmed = false) => {
    if (!agent || !editingPointId || !editOrigin || editOrigin.id !== editingPointId) return;
    if (editConflict || pointBusy) return;
    const text = pointDraft.text.trim();
    if (!text) return;
    const point = editOrigin.point;
    const isReviewedFormula = point.reviewed_formula === true;
    // An observation's "topic" is its classification (human_correction IS
    // standing guidance) — text is the only editable field there.
    const topic = point.source !== "observation" ? pointDraft.topic.trim() : "";
    const format: { spec?: Record<string, unknown>; error?: string } =
      point.source !== "observation"
        ? pointFormatPatch(pointFormatDraft, point.format_spec)
        : {};
    if (format.error) {
      setError(format.error);
      return;
    }
    const paymentPatch: ReturnType<typeof buildEditPaymentPatch> =
      point.source !== "observation"
        ? buildEditPaymentPatch()
        : { materialChange: false };
    if (paymentPatch.error) {
      setError(paymentPatch.error);
      return;
    }
    if (paymentPatch.materialChange && !policyConfirmed) {
      // Policy corrections also show a readable summary and wait for the
      // explicit confirmation button before touching the endpoint.
      setEditPaymentReview(true);
      setError(null);
      setNotice(null);
      return;
    }
    const formatSpecPatch: Record<string, unknown> = {
      ...(format.spec ?? {}),
      ...(paymentPatch.materialChange ? { payment_policies: paymentPatch.map } : {}),
    };
    const reason = pointReason.trim();
    // Always submit the revision captured when the editor opened, never the
    // one from a later refresh (which may belong to another mentor's update).
    const revision = editOrigin.revision;
    const requestEpoch = agentEpochRef.current;
    setPointBusy(true);
    setError(null);
    setNotice(null);
    try {
      await updateTeachingPoint(agent.id, editOrigin.id, {
        text,
        ...(topic ? { topic } : {}),
        // Only changed keys: the backend merges this partial spec, so unknown
        // and untouched settings keep their existing values.
        ...(Object.keys(formatSpecPatch).length ? { format_spec: formatSpecPatch } : {}),
        ...(reason ? { reason } : {}),
        ...(revision !== undefined ? { expected_revision: revision } : {}),
      });
      if (agentEpochRef.current !== requestEpoch) return;
      setNotice(
        isReviewedFormula
          ? "Formula correction saved. A mentor must approve the formula again before reuse."
          : "Teaching point corrected."
      );
      cancelPointEdit();
      await load();
      if (agentEpochRef.current !== requestEpoch) return;
      await refreshTeachingHistoryIfLoaded(agent.id);
    } catch (e) {
      if (agentEpochRef.current !== requestEpoch) return;
      const message = e instanceof Error ? e.message : String(e);
      if (isStaleTeachingPointError(e)) {
        setEditConflictVersion(contextReloadCountRef.current);
        setError(message);
        const reloaded = await load();
        if (agentEpochRef.current !== requestEpoch) return;
        setError(message);
        if (reloaded) {
          await refreshTeachingHistoryIfLoaded(agent.id);
          if (agentEpochRef.current !== requestEpoch) return;
        }
      } else {
        setError(message);
      }
    } finally {
      if (agentEpochRef.current === requestEpoch) setPointBusy(false);
    }
  };

  const handleWithdrawPoint = async () => {
    if (!agent || !withdrawOrigin || withdrawPointId !== withdrawOrigin.id) return;
    if (withdrawConflict || pointBusy) return;
    const targetPointId = withdrawOrigin.id;
    const reason = withdrawReason.trim();
    // Preserve the revision captured when withdrawal opened, not the refreshed
    // point's revision.
    const revision = withdrawOrigin.revision;
    const options: { reason?: string; expected_revision?: number } = {};
    if (reason) options.reason = reason;
    if (revision !== undefined) options.expected_revision = revision;
    const requestEpoch = agentEpochRef.current;
    setPointBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (Object.keys(options).length > 0) {
        await deleteTeachingPoint(agent.id, targetPointId, options);
      } else {
        await deleteTeachingPoint(agent.id, targetPointId);
      }
      if (agentEpochRef.current !== requestEpoch) return;
      setNotice("Teaching point removed.");
      if (editingPointId === targetPointId) cancelPointEdit();
      cancelWithdrawPoint();
      await load();
      if (agentEpochRef.current !== requestEpoch) return;
      await refreshTeachingHistoryIfLoaded(agent.id);
    } catch (e) {
      if (agentEpochRef.current !== requestEpoch) return;
      const message = e instanceof Error ? e.message : String(e);
      if (isStaleTeachingPointError(e)) {
        setWithdrawConflictVersion(contextReloadCountRef.current);
        setError(message);
        const reloaded = await load();
        if (agentEpochRef.current !== requestEpoch) return;
        setError(message);
        if (reloaded) {
          await refreshTeachingHistoryIfLoaded(agent.id);
          if (agentEpochRef.current !== requestEpoch) return;
        }
      } else {
        setError(message);
      }
    } finally {
      if (agentEpochRef.current === requestEpoch) setPointBusy(false);
    }
  };

  const handleSaveLesson = async () => {
    if (!session || lessonBusy || taskBusy) return;
    setLessonBusy(true);
    setError(null);
    setNotice(null);
    try {
      const plan = { ...(session.lesson_plan ?? {}) } as Record<string, unknown>;
      plan.objective = lessonDraft.objective;
      plan.tasks = lessonDraft.tasks.split("\n").map((t) => t.trim()).filter(Boolean);
      await updateTrainingGuidance(session.id, plan);
      setNotice("Lesson plan saved.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLessonBusy(false);
    }
  };

  // Mirrors the /approvals suggested-task flow: the task goes to the agent
  // over the training chat (session id keys the recorded episode) and lands
  // in the lesson plan for the training record.
  const handleSuggestTask = async () => {
    if (!session || !agent || !taskText.trim() || taskBusy || lessonBusy) return;
    const task = taskText.trim();
    const taskLine = `Supervisor task: ${task}`;
    const supervisorNote = `Supervisor suggested task: ${task}`;
    setTaskBusy(true);
    setError(null);
    setNotice(null);
    try {
      const resp = await apiClient.post("/api/chat/message", {
        message: taskLine,
        user_id: getCurrentUserId(),
        session_id: `training-chat-${session.id}`,
        agent_id: agent.id,
      }, {
        // Agent-loop calls exceed the global 10s axios timeout; mirror the
        // main chat's override (useChatInterface) so the task isn't reported
        // failed while the agent is still working it.
        timeout: 120000,
        // @ts-ignore
        retry: false,
      });
      if ((resp as any)?.status === 403 || (resp as any)?.status === 401) throw new Error("Not allowed");
      const status = (resp as any)?.status;
      if (typeof status === "number" && (status < 200 || status >= 300)) {
        throw new Error(`Task send failed (${status})`);
      }
      if ((resp as any)?.data?.success === false) {
        throw new Error("Task send was not accepted");
      }
      // The task is already delivered: keep it in the local draft even if
      // persisting it to the lesson plan fails below.
      setLessonDraft((draft) => ({
        ...draft,
        tasks: draft.tasks ? `${draft.tasks}\n${taskLine}` : taskLine,
      }));
      setTaskText("");
      try {
        await appendTrainingTask(session.id, taskLine, supervisorNote);
      } catch {
        setError(
          `Task sent to ${agent.name} — but it was not saved to the lesson plan. Use Save lesson to save it. Do not resend the task.`
        );
        return;
      }
      setNotice(`Task sent to ${agent.name} — it will work it in the training chat.`);
      await load();
    } catch (e) {
      setError(`Task send failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setTaskBusy(false);
    }
  };

  const handleComplete = async () => {
    if (!session) return;
    setCompleteBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await completeTrainingSession(session.id, {
        performance_score: Number(form.score) || 0,
        supervisor_feedback: form.feedback.trim() || "Supervised pass completed on canvas.",
        capabilities_developed: form.capabilities.split(",").map((c) => c.trim()).filter(Boolean),
      });
      setCompletion(result as Record<string, unknown>);
      const promoted = Boolean((result as Record<string, unknown>).promoted_to_intern);
      setNotice(promoted ? "Training session completed — 🎓 promoted to INTERN!" : "Training session completed.");
      await load();
    } catch (e) {
      // The backend's 422 carries the live evidence counts — surface them.
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCompleteBusy(false);
    }
  };

  const handleApproveProposal = async () => {
    if (!ctx?.pending_proposal) return;
    setProposalBusy(true);
    setError(null);
    setNotice(null);
    try {
      const { session_id } = await approveTrainingProposal(ctx.pending_proposal.id);
      setNotice(`Training approved — session ${session_id.slice(0, 8)}… started.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setProposalBusy(false);
      setRejectReason("");
    }
  };

  const handleRejectProposal = async () => {
    if (!ctx?.pending_proposal) return;
    setProposalBusy(true);
    setError(null);
    setNotice(null);
    try {
      await rejectTrainingProposal(ctx.pending_proposal.id, rejectReason.trim() || "Rejected from canvas");
      setNotice("Training proposal rejected.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setProposalBusy(false);
      setRejectReason("");
    }
  };

  const handleSelfDirectedPromote = async () => {
    if (!agent || !promotionReady || !selfDirected?.ready_for_review || promoteBusy) return;
    if (!window.confirm(
      `Promote ${agent.name} to INTERN? The episode evidence above is what you are validating.`
    )) return;
    setPromoteBusy(true);
    setError(null);
    setNotice(null);
    try {
      await promoteAgent(agent.id, "INTERN");
      setNotice(`🎓 ${agent.name} promoted to INTERN after your review.`);
      setSelfDirected(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPromoteBusy(false);
    }
  };

  const handleRequestQualificationReview = async () => {
    if (!agent || !nextTier) return;
    const bundles = readiness?.assessment_evidence || [];
    const refs = bundles
      .filter((bundle) => selectedBundles.includes(bundle.bundle_id))
      .flatMap((bundle) => bundle.evidence_refs);
    if (!refs.length) {
      setError("Select at least one reviewable task/output item first.");
      return;
    }
    setQualificationBusy(true);
    setError(null);
    setNotice(null);
    try {
      await requestQualificationReview(agent.id, nextTier.toUpperCase(), refs);
      setNotice("Qualification review requested — a supervisor can approve it in Approvals.");
      setSelectedBundles([]);
      setReadinessRefreshKey((key) => key + 1);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setQualificationBusy(false);
    }
  };

  const handlePromote = async () => {
    if (!agent || !nextTier || !promotionReady || promoteBusy) return;
    if (!window.confirm(`Promote ${agent.name} to ${nextTier.toUpperCase()}? This unlocks the next action band.`)) return;
    setPromoteBusy(true);
    setError(null);
    setNotice(null);
    try {
      await promoteAgent(agent.id, nextTier);
      setNotice(`🎓 ${agent.name} graduated to ${nextTier.toUpperCase()}.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPromoteBusy(false);
    }
  };

  const evidence = session?.evidence ?? null;
  const assessment = readiness?.assessment
    ?? selfDirected?.assessment
    ?? {
      state: "unknown",
      required: true,
      allowed: false,
      message: "Qualification status unavailable; promotion is blocked until it can be read.",
    };
  const qualificationAllowed = assessment.allowed === true;
  const promotionReady = readiness?.ready === true
    && !readiness.gaps?.length
    && qualificationAllowed;
  const reviewPending = isQualificationReviewPending(assessment);
  const evidenceBundles = readiness?.assessment_evidence || [];
  const selectedEvidenceRefs = evidenceBundles
    .filter((bundle) => selectedBundles.includes(bundle.bundle_id))
    .flatMap((bundle) => bundle.evidence_refs);
  const assessmentNextAction = assessment?.next_action?.next_action
    || assessment?.message
    || null;

  const editConflictText = editConflict
    ? editConflict.status === "changed"
      ? "This teaching point changed after you opened it. Saving against the original revision is blocked so you do not overwrite the other mentor's update. Copy your draft, then reopen the latest version."
      : "This teaching point is missing after refresh. Saving is blocked so you do not write against a removed lesson. Copy your draft before closing this editor."
    : null;
  const withdrawConflictText = withdrawConflict
    ? withdrawConflict.status === "changed"
      ? "This teaching point changed after you opened the withdrawal. Confirming against the original revision is blocked so you do not remove the other mentor's update. Copy your draft before reopening the latest version."
      : "This teaching point is missing after refresh. Withdrawal is blocked. Copy your draft before closing this panel."
    : null;

  const handleCopyEditDraft = async () => {
    if (!editOrigin) return;
    const copied = await copyTextToClipboard(
      pointEditDraftCopyText(pointDraft, pointFormatDraft, editOrigin.point, pointReason)
    );
    setEditCopyFeedback(copied ? "copied" : "failed");
  };

  const handleCopyWithdrawDraft = async () => {
    const copied = await copyTextToClipboard(withdrawReason);
    setWithdrawCopyFeedback(copied ? "copied" : "failed");
  };

  const reopenPointEdit = () => {
    if (!editOriginState || !editCanReopen) return;
    startPointEdit(editOriginState.current);
  };

  const reopenWithdrawPoint = () => {
    if (!withdrawOriginState || !withdrawCanReopen) return;
    startWithdrawPoint(withdrawOriginState.current);
  };

  const renderPointPaymentEditor = (point: TeachingPoint) => {
    if (point.source === "observation" || !pointSupportsPaymentPolicies(point)) return null;
    const rawPolicies = rawPaymentPoliciesFromSpec(point.format_spec);
    const entries = paymentPolicyEntriesFromSpec(point.format_spec);
    if (entries.length === 0) return null;
    const activeRaw = editPaymentKey ? rawPolicies[editPaymentKey] : null;
    const activePolicy =
      activeRaw && typeof activeRaw === "object" && !Array.isArray(activeRaw)
        ? (activeRaw as PaymentPolicy)
        : null;
    return (
      <div
        className="min-w-0 space-y-1.5 rounded border bg-muted/20 p-1.5"
        data-testid="teaching-point-payment-editor"
      >
        <div className="flex flex-wrap items-center justify-between gap-1">
          <p className="text-[10px] font-medium">Payment options</p>
          <p className="text-[10px] text-muted-foreground">
            Other methods and settings stay unchanged.
          </p>
        </div>
        <ul className="space-y-1">
          {entries.map(([key, policy]) => (
            <li
              key={key}
              className="min-w-0 rounded border bg-background px-1.5 py-1 text-[10px]"
            >
              <p className="break-words" data-testid={`teaching-point-payment-summary-${key}`}>
                {summarizePaymentPolicy(policy, key)}
              </p>
              {entries.length > 1 && key !== editPaymentKey && (
                <button
                  type="button"
                  onClick={() => selectEditPaymentPolicy(key)}
                  disabled={pointBusy || Boolean(editConflict)}
                  className="mt-0.5 rounded-sm text-[10px] font-medium underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 disabled:opacity-50"
                  aria-label={`Edit payment option ${key}`}
                  data-testid={`teaching-point-payment-edit-${key}`}
                >
                  Edit {key}
                </button>
              )}
              {key === editPaymentKey && (
                <span className="ml-1 text-[10px] text-muted-foreground">editing below</span>
              )}
            </li>
          ))}
        </ul>
        {activePolicy && editPaymentDraft && (
          <PaymentPolicyEditor
            draft={editPaymentDraft}
            onChange={handleEditPaymentDraftChange}
            existingPolicy={activePolicy}
            reviewing={editPaymentReview}
            lessonText={pointDraft.text.trim()}
            onConfirm={() => void handleSavePointEdit(true)}
            onCancelReview={() => setEditPaymentReview(false)}
            confirmLabel="Confirm correction"
            disabled={pointBusy || Boolean(editConflict)}
            testIdPrefix="point-payment-policy"
          />
        )}
      </div>
    );
  };

  const renderPointEditor = (point: TeachingPoint) => (
    <div className="space-y-1.5 pt-1" data-testid="teaching-point-editor">
      {editConflict && (
        <div
          className="min-w-0 space-y-1.5 rounded border border-amber-300 dark:border-amber-700 bg-amber-50/70 dark:bg-amber-900/20 p-1.5"
          data-testid="teaching-point-edit-conflict"
        >
          <p
            role="alert"
            className="text-[11px] font-medium text-amber-800 dark:text-amber-300 break-words"
            data-testid="teaching-point-conflict-message"
          >
            {editConflictText}
          </p>
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              variant="outline"
              className="h-6 text-[11px]"
              onClick={() => void handleCopyEditDraft()}
              data-testid="teaching-point-copy-draft"
            >
              Copy draft
            </Button>
            {editCanReopen && (
              <Button
                size="sm"
                variant="outline"
                className="h-6 text-[11px]"
                onClick={reopenPointEdit}
                data-testid="teaching-point-reopen"
              >
                Reopen latest
              </Button>
            )}
          </div>
          {editCopyFeedback === "copied" && (
            <p
              className="text-[10px] text-green-700 dark:text-green-400 break-words"
              aria-live="polite"
              data-testid="teaching-point-copy-status"
            >
              Draft copied to clipboard.
            </p>
          )}
          {editCopyFeedback === "failed" && (
            <p
              className="text-[10px] text-red-700 dark:text-red-400 break-words"
              aria-live="polite"
              data-testid="teaching-point-copy-status"
            >
              Could not copy draft. Copy it manually before reopening.
            </p>
          )}
        </div>
      )}
      <textarea
        value={pointDraft.text}
        onChange={(e) => setPointDraft((d) => ({ ...d, text: e.target.value }))}
        rows={3}
        className="w-full border rounded-md px-2 py-1 text-[11px] bg-background"
        aria-label="Teaching point text"
        data-testid="teaching-point-text-input"
      />
      {point.source !== "observation" && (
        <Input
          value={pointDraft.topic}
          onChange={(e) => setPointDraft((d) => ({ ...d, topic: e.target.value }))}
          placeholder="Topic (optional)"
          className="h-7 text-xs"
          aria-label="Teaching point topic"
          data-testid="teaching-point-topic-input"
        />
      )}
      {point.source !== "observation" && pointFormatKeys(point).length > 0 && (
        <div
          className="space-y-1 rounded border bg-muted/20 p-1.5"
          data-testid="teaching-point-format-editor"
        >
          <p className="text-[10px] font-medium">Applied format</p>
          <div className="grid grid-cols-2 gap-1">
            {pointFormatKeys(point).map((key) => (
              <label
                key={key}
                htmlFor={`teaching-point-${key}`}
                className="text-[10px] text-muted-foreground"
              >
                {POINT_FORMAT_LABELS[key]}
                <Input
                  id={`teaching-point-${key}`}
                  value={pointFormatDraft[key]}
                  onChange={(e) =>
                    setPointFormatDraft((draft) => {
                      const next: PointFormatDraft = { ...draft };
                      next[key] = e.target.value;
                      return next;
                    })
                  }
                  placeholder={POINT_FORMAT_PLACEHOLDERS[key]}
                  inputMode={key === "font_size" ? "numeric" : undefined}
                  className="mt-0.5 h-7 text-xs"
                  aria-label={POINT_FORMAT_ARIA_LABELS[key]}
                  aria-invalid={
                    key === "font_size"
                    && !!pointFormatDraft.font_size.trim()
                    && (!/^\d+$/.test(pointFormatDraft.font_size.trim())
                      || Number(pointFormatDraft.font_size.trim()) < 8
                      || Number(pointFormatDraft.font_size.trim()) > 32)
                  }
                  data-testid={`teaching-point-${key}`}
                />
              </label>
            ))}
          </div>
          <p className="text-[10px] text-muted-foreground">
            Editing the text alone does not change the applied format. Format
            changes apply to future work.
          </p>
        </div>
      )}
      {renderPointPaymentEditor(point)}
      <Input
        value={pointReason}
        onChange={(e) => setPointReason(e.target.value)}
        placeholder="Reason for correction (optional)"
        maxLength={500}
        className="h-7 text-xs"
        aria-label="Correction reason (optional)"
        data-testid="teaching-point-reason-input"
      />
      <div className="flex gap-1.5">
        <Button
          size="sm"
          className="h-6 text-[11px]"
          onClick={() => void handleSavePointEdit(false)}
          disabled={
            pointBusy
            || Boolean(editConflict)
            || editPaymentReview
            || !pointDraft.text.trim()
          }
          data-testid="teaching-point-save"
        >
          {pointBusy ? "Saving…" : "Save"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-6 text-[11px]"
          onClick={cancelPointEdit}
          disabled={pointBusy}
          data-testid="teaching-point-cancel"
        >
          Cancel
        </Button>
      </div>
      <p className="text-[10px] text-muted-foreground">
        Corrections explain what should change for future work.
      </p>
    </div>
  );

  const renderWithdrawPanel = () => (
    <div
      className="mt-1 min-w-0 space-y-1.5 rounded border border-red-300 dark:border-red-700 bg-red-50/70 dark:bg-red-900/20 p-1.5"
      data-testid="teaching-point-withdraw-panel"
    >
      <p className="text-[11px] font-medium text-red-800 dark:text-red-300 break-words">
        Withdraw this teaching point?
      </p>
      <p className="text-[10px] text-muted-foreground break-words">
        {agent?.name ?? "This agent"} stops using it from the next turn on. The withdrawal stays in teaching history for supervisors.
      </p>
      {withdrawConflict && (
        <div
          className="min-w-0 space-y-1.5 rounded border border-amber-300 dark:border-amber-700 bg-amber-50/70 dark:bg-amber-900/20 p-1.5"
          data-testid="teaching-point-withdraw-conflict"
        >
          <p
            role="alert"
            className="text-[11px] font-medium text-amber-800 dark:text-amber-300 break-words"
            data-testid="teaching-point-conflict-message"
          >
            {withdrawConflictText}
          </p>
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              variant="outline"
              className="h-6 text-[11px]"
              onClick={() => void handleCopyWithdrawDraft()}
              data-testid="teaching-point-withdraw-copy-draft"
            >
              Copy draft
            </Button>
            {withdrawCanReopen && (
              <Button
                size="sm"
                variant="outline"
                className="h-6 text-[11px]"
                onClick={reopenWithdrawPoint}
                data-testid="teaching-point-withdraw-reopen"
              >
                Reopen latest
              </Button>
            )}
          </div>
          {withdrawCopyFeedback === "copied" && (
            <p
              className="text-[10px] text-green-700 dark:text-green-400 break-words"
              aria-live="polite"
              data-testid="teaching-point-withdraw-copy-status"
            >
              Draft copied to clipboard.
            </p>
          )}
          {withdrawCopyFeedback === "failed" && (
            <p
              className="text-[10px] text-red-700 dark:text-red-400 break-words"
              aria-live="polite"
              data-testid="teaching-point-withdraw-copy-status"
            >
              Could not copy draft. Copy the reason manually before reopening.
            </p>
          )}
        </div>
      )}
      <Input
        value={withdrawReason}
        onChange={(e) => setWithdrawReason(e.target.value)}
        placeholder="Reason for withdrawal (optional)"
        maxLength={500}
        className="h-7 text-xs bg-background"
        aria-label="Withdrawal reason (optional)"
        data-testid="teaching-point-withdraw-reason-input"
      />
      <div className="flex flex-wrap gap-1.5">
        <Button
          size="sm"
          className="h-6 text-[11px] bg-red-600 hover:bg-red-500 text-white"
          onClick={() => void handleWithdrawPoint()}
          disabled={pointBusy || Boolean(withdrawConflict)}
          data-testid="teaching-point-withdraw-confirm"
        >
          {pointBusy ? "Withdrawing…" : "Confirm withdrawal"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-6 text-[11px]"
          onClick={cancelWithdrawPoint}
          disabled={pointBusy}
          data-testid="teaching-point-withdraw-cancel"
        >
          Cancel
        </Button>
      </div>
    </div>
  );

  return (
    <div className="flex-1 overflow-y-auto p-3 space-y-4 text-sm" data-testid="training-panel">
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">Agent Training</span>
        <Button variant="ghost" size="sm" onClick={load} title="Refresh training state" data-testid="training-refresh">
          <RefreshCw className="h-3.5 w-3.5" />
        </Button>
      </div>
      <p className="text-[10px] text-muted-foreground -mt-3">
        Train, teach, and graduate the agent from this canvas
      </p>

      {error && (
        <p role="alert" className="text-xs text-red-600 bg-red-50 dark:bg-red-900/20 rounded px-2 py-1">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="text-xs text-green-700 dark:text-green-400 bg-green-50 dark:bg-green-900/20 rounded px-2 py-1">
          {notice}
        </p>
      )}

      {loading && <p className="text-xs text-muted-foreground">Loading training context…</p>}

      {!loading && !agent && (
        <div className="text-xs text-muted-foreground text-center py-6" data-testid="training-no-agent">
          <p className="mb-1">🧑‍🏫 No agent linked to this canvas</p>
          <p className="mb-2">Attach an agent to train it here — a canvas works through its hire.</p>
          {onAddAgent && (
            <Button size="sm" variant="outline" onClick={onAddAgent} data-testid="training-add-agent-cta">
              Add agent
            </Button>
          )}
        </div>
      )}

      {agent && (
        <>
          {/* Agent card */}
          <div className="border rounded-lg p-2.5 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium truncate" data-testid="training-agent-name">{agent.name}</span>
              <span
                className={`text-[10px] uppercase px-1.5 py-0.5 rounded ${TIER_BADGE_CLASS[tier] ?? "bg-muted text-muted-foreground"}`}
                data-testid="training-tier-badge"
              >
                {tier}
              </span>
            </div>
            <div className="text-[11px] text-muted-foreground flex gap-2">
              {typeof agent.confidence === "number" && <span>confidence {(agent.confidence * 100).toFixed(0)}%</span>}
              {agent.domain && <span>· {agent.domain}</span>}
            </div>
            {progress && (progress.next_tier || progress.episode_count !== undefined) && (
              <p className="text-[11px] text-muted-foreground" data-testid="training-progress">
                {progress.next_tier
                  ? `${progress.episode_count ?? 0}${progress.next_threshold_episodes ? `/${progress.next_threshold_episodes}` : ""} successful episodes · next: ${progress.next_tier}`
                  : `${progress.episode_count ?? 0} successful episodes · top tier`}
              </p>
            )}
          </div>

          {/* What Atom learned — read-only view over the training journal,
              authoritative proposal records, and links to existing review and
              audit surfaces. No decisions or policy changes live here. */}
          <WhatAtomLearned
            key={agent.id}
            agent={{ id: agent.id, name: agent.name }}
            teachingPoints={ctx?.teaching_points ?? []}
            pendingProposal={ctx?.pending_proposal ?? null}
            refreshKey={contextReloadCount}
          />

          {/* Pending training proposal (supervisor, no active session) */}
          {isSupervisor && ctx?.pending_proposal && !sessionActive && (
            <div className="border border-amber-300 dark:border-amber-700 rounded-lg p-2.5 space-y-2" data-testid="pending-proposal-card">
              <p className="text-xs font-medium">Training proposal</p>
              <p className="text-xs">{ctx.pending_proposal.title ?? ctx.pending_proposal.id}</p>
              {!!ctx.pending_proposal.capability_gaps?.length && (
                <p className="text-[11px] text-muted-foreground">Gaps: {ctx.pending_proposal.capability_gaps.join(", ")}</p>
              )}
              {!!ctx.pending_proposal.estimated_duration_hours && (
                <p className="text-[11px] text-muted-foreground">~{ctx.pending_proposal.estimated_duration_hours}h</p>
              )}
              <div className="flex gap-1.5">
                <Button size="sm" className="h-7 text-xs" onClick={handleApproveProposal} disabled={proposalBusy} data-testid="approve-proposal">
                  {proposalBusy ? "…" : "Approve training"}
                </Button>
                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={handleRejectProposal} disabled={proposalBusy || !rejectReason.trim()} data-testid="reject-proposal">
                  Reject
                </Button>
              </div>
              <Input
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                placeholder="Rejection reason (required to reject)"
                className="h-7 text-xs"
                aria-label="Rejection reason"
              />
            </div>
          )}

          {/* Training session */}
          {session && (
            <div className="border rounded-lg p-2.5 space-y-2.5" data-testid="training-session-section">
              <div className="flex items-center justify-between">
                <p className="text-xs font-medium">Training session</p>
                <span className={`text-[10px] px-1.5 py-0.5 rounded ${sessionActive ? "bg-blue-100 text-blue-800" : "bg-muted text-muted-foreground"}`}>
                  {session.status ?? "unknown"}
                </span>
              </div>

              {evidence && (
                <p
                  className="text-[11px]"
                  data-testid="session-evidence-counter"
                >
                  Recorded work runs:{" "}
                  <strong>{evidence.episodes}</strong>
                  {sessionActive && (
                    <span className={evidence.episodes >= evidence.required_episodes ? "text-green-700 dark:text-green-400" : "text-amber-700 dark:text-amber-400"}>
                      {" "}/ {evidence.required_episodes} required to complete
                    </span>
                  )}
                  {" "}· successful: <strong>{evidence.successes}</strong>
                </p>
              )}

              {/* Lesson plan: supervisor edits while active; everyone reads */}
              {(isSupervisor && sessionActive) ? (
                <div className="space-y-1.5">
                  <Input
                    value={lessonDraft.objective}
                    onChange={(e) => setLessonDraft((d) => ({ ...d, objective: e.target.value }))}
                    placeholder="Lesson objective"
                    className="h-7 text-xs"
                    aria-label="Lesson objective"
                    data-testid="lesson-objective-input"
                  />
                  <textarea
                    value={lessonDraft.tasks}
                    onChange={(e) => setLessonDraft((d) => ({ ...d, tasks: e.target.value }))}
                    placeholder="Tasks (one per line)"
                    rows={3}
                    className="w-full border rounded-md px-2 py-1 text-xs bg-background"
                    aria-label="Lesson tasks"
                    data-testid="lesson-tasks-input"
                  />
                  <Button size="sm" variant="outline" className="h-7 text-xs" onClick={handleSaveLesson} disabled={lessonBusy || taskBusy} data-testid="lesson-save">
                    {lessonBusy ? "Saving…" : "Save lesson"}
                  </Button>
                </div>
              ) : (
                !!lessonDraft.objective && (
                  <div className="text-[11px] text-muted-foreground">
                    <p>Objective: {lessonDraft.objective}</p>
                    {!!lessonDraft.tasks && <p className="whitespace-pre-line">{"Tasks:\n" + lessonDraft.tasks}</p>}
                  </div>
                )
              )}

              {/* Completed-session summary */}
              {!sessionActive && (
                <p className="text-[11px] text-muted-foreground" data-testid="session-completed-summary">
                  {session.promoted_to_intern ? "🎓 This pass promoted the agent to INTERN." : "Session completed."}
                  {typeof session.performance_score === "number" && ` Score: ${(session.performance_score * 100).toFixed(0)}%.`}
                </p>
              )}
              {session.status === "completed" && isSupervisor && session.supervisor_feedback?.trim() && (
                <details className="mt-1 text-[11px] text-muted-foreground" data-testid="supervisor-feedback">
                  <summary className="cursor-pointer">Supervisor feedback</summary>
                  <p className="mt-1 whitespace-pre-wrap break-words" data-testid="supervisor-feedback-text">
                    {session.supervisor_feedback}
                  </p>
                </details>
              )}

              {/* Suggest a task → training chat (records the supervised pass) */}
              {isSupervisor && sessionActive && (
                <div className="space-y-1.5">
                  <div className="flex gap-1.5">
                    <Input
                      value={taskText}
                      onChange={(e) => setTaskText(e.target.value)}
                      placeholder="Suggest a task for the trainee…"
                      className="h-7 text-xs"
                      aria-label="Suggested task"
                      data-testid="suggest-task-input"
                      onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), handleSuggestTask())}
                    />
                    <Button size="sm" className="h-7 text-xs" onClick={handleSuggestTask} disabled={taskBusy || lessonBusy || !taskText.trim()} data-testid="suggest-task-send">
                      {taskBusy ? "…" : "Send"}
                    </Button>
                  </div>
                  <p className="text-[10px] text-muted-foreground">Sent to the training chat — the supervised pass is recorded as a work run.</p>
                </div>
              )}

              {/* Score & complete (evidence-gated) */}
              {isSupervisor && sessionActive && (
                <div className="border-t pt-2 space-y-1.5" data-testid="canvas-complete-training-form">
                  <p className="text-xs font-medium">Score & complete</p>
                  <div className="flex gap-1.5">
                    <Input
                      value={form.score}
                      onChange={(e) => setForm((f) => ({ ...f, score: e.target.value }))}
                      placeholder="Score 0–1"
                      className="h-7 text-xs w-24"
                      aria-label="Performance score"
                      data-testid="complete-performance-input"
                    />
                    <Input
                      value={form.capabilities}
                      onChange={(e) => setForm((f) => ({ ...f, capabilities: e.target.value }))}
                      placeholder="Capabilities developed (comma-sep)"
                      className="h-7 text-xs flex-1"
                      aria-label="Capabilities developed"
                      data-testid="complete-capabilities-input"
                    />
                  </div>
                  <textarea
                    value={form.feedback}
                    onChange={(e) => setForm((f) => ({ ...f, feedback: e.target.value }))}
                    placeholder="Supervisor feedback"
                    rows={2}
                    className="w-full border rounded-md px-2 py-1 text-xs bg-background"
                    aria-label="Supervisor feedback"
                    data-testid="complete-feedback-input"
                  />
                  <Button
                    size="sm"
                    className="h-7 text-xs bg-green-600 hover:bg-green-500"
                    onClick={handleComplete}
                    disabled={completeBusy || !evidence || evidence.episodes < evidence.required_episodes}
                    title={
                      evidence && evidence.episodes < evidence.required_episodes
                        ? `The hire needs ${evidence.required_episodes} recorded work runs in this session first`
                        : undefined
                    }
                    data-testid="complete-session-button"
                  >
                    {completeBusy ? "Completing…" : "Complete training session"}
                  </Button>
                </div>
              )}
            </div>
          )}

          {/* Teach a lesson — the learning channel, any signed-in human */}
          <div className="border rounded-lg p-2.5 space-y-1.5" data-testid="teach-section">
            <p className="text-xs font-medium">Teach a lesson</p>
            <textarea
              value={lesson}
              onChange={(e) => {
                setLesson(e.target.value);
                setPaymentReviewOpen(false);
              }}
              placeholder="A lesson, correction, or worked example…"
              rows={3}
              className="w-full border rounded-md px-2.5 py-1.5 text-sm bg-background"
              aria-label="Lesson"
              data-testid="teach-lesson-input"
            />
            <div className="flex gap-1.5">
              <Input
                value={topic}
                onChange={(e) => {
                  setTopic(e.target.value);
                  setPaymentReviewOpen(false);
                }}
                placeholder="Topic (optional)"
                className="h-8 text-sm"
                aria-label="Topic"
                data-testid="teach-topic-input"
              />
              <Button
                size="sm"
                className="h-8 text-sm"
                onClick={handleTeach}
                disabled={teachBusy || lesson.trim().length < 5 || paymentReviewOpen}
                data-testid="teach-submit"
              >
                {teachBusy ? "Teaching…" : "Teach"}
              </Button>
            </div>
            <details className="rounded border bg-muted/20 p-1.5" data-testid="teach-structured-fields">
              <summary className="cursor-pointer text-[10px] font-medium">
                Applies to and output format (optional)
              </summary>
              <div className="mt-1 space-y-1.5">
                <div className="flex flex-wrap gap-2 text-[10px]">
                  {[
                    ["document", "Document"],
                    ["presentation", "Presentation"],
                    ["email", "Email"],
                    ["spreadsheet", "Spreadsheet"],
                  ].map(([value, label]) => (
                    <label key={value} className="flex items-center gap-1">
                      <input
                        type="checkbox"
                        checked={appliesTo.includes(value)}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setAppliesTo((current) =>
                            checked
                              ? [...current, value]
                              : current.filter((item) => item !== value)
                          );
                          if (value === "document" && !checked) {
                            // Disabling document output also disables and clears
                            // the opt-in payment policy editor state.
                            handlePaymentOptInChange(false);
                          }
                        }}
                        data-testid={`teach-applies-${value}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-1">
                  <Input
                    value={formatFont}
                    onChange={(e) => setFormatFont(e.target.value)}
                    placeholder="Font (for example Arial)"
                    className="h-8 text-xs"
                    aria-label="Taught font"
                    data-testid="teach-format-font"
                  />
                  <Input
                    value={formatSize}
                    onChange={(e) => setFormatSize(e.target.value)}
                    placeholder="Size (for example 11)"
                    className="h-8 text-xs"
                    aria-label="Taught font size"
                    data-testid="teach-format-size"
                  />
                </div>
                <Input
                  value={formatHeadings}
                  onChange={(e) => setFormatHeadings(e.target.value)}
                  placeholder="Heading order, comma separated"
                  className="h-8 text-xs"
                  aria-label="Taught heading order"
                  data-testid="teach-format-headings"
                />
                <Input
                  value={formatColumns}
                  onChange={(e) => setFormatColumns(e.target.value)}
                  placeholder="Table columns, comma separated"
                  className="h-8 text-xs"
                  aria-label="Taught table columns"
                  data-testid="teach-format-columns"
                />
                <Input
                  value={teachContext}
                  onChange={(e) => setTeachContext(e.target.value)}
                  placeholder="Business context (for example sales)"
                  className="h-8 text-xs"
                  aria-label="Taught business context"
                  data-testid="teach-context"
                />
                <div className="grid grid-cols-2 gap-1">
                  <Input
                    value={qualification}
                    onChange={(e) => setQualification(e.target.value)}
                    placeholder="Required qualification"
                    className="h-8 text-xs"
                    aria-label="Required qualification"
                    data-testid="teach-qualification"
                  />
                  <Input
                    value={taskScope}
                    onChange={(e) => setTaskScope(e.target.value)}
                    placeholder="Exception task scope"
                    className="h-8 text-xs"
                    aria-label="Exception task scope"
                    data-testid="teach-task-scope"
                  />
                </div>
                <div className="grid grid-cols-2 gap-1">
                  <Input
                    value={effectiveFrom}
                    onChange={(e) => setEffectiveFrom(e.target.value)}
                    placeholder="Effective from (ISO date)"
                    className="h-8 text-xs"
                    aria-label="Effective from"
                    data-testid="teach-effective-from"
                  />
                  <Input
                    value={effectiveTo}
                    onChange={(e) => setEffectiveTo(e.target.value)}
                    placeholder="Effective to (ISO date)"
                    className="h-8 text-xs"
                    aria-label="Effective to"
                    data-testid="teach-effective-to"
                  />
                </div>
                <Input
                  value={recipientCondition}
                  onChange={(e) => setRecipientCondition(e.target.value)}
                  placeholder="Recipient exception (email address or @domain)"
                  className="h-8 text-xs"
                  aria-label="Recipient condition"
                  data-testid="teach-recipient-condition"
                />
                <div className="grid grid-cols-2 gap-1">
                  <Input
                    value={formatGreeting}
                    onChange={(e) => setFormatGreeting(e.target.value)}
                    placeholder="Email greeting"
                    className="h-8 text-xs"
                    aria-label="Email greeting"
                    data-testid="teach-format-greeting"
                  />
                  <Input
                    value={formatSignature}
                    onChange={(e) => setFormatSignature(e.target.value)}
                    placeholder="Email signature"
                    className="h-8 text-xs"
                    aria-label="Email signature"
                    data-testid="teach-format-signature"
                  />
                </div>
                <Input
                  value={formatSubjectPrefix}
                  onChange={(e) => setFormatSubjectPrefix(e.target.value)}
                  placeholder="Email subject prefix"
                  className="h-8 text-xs"
                  aria-label="Email subject prefix"
                  data-testid="teach-format-subject-prefix"
                />
              </div>
            </details>
            {appliesTo.includes("document") && (
              <div
                className="min-w-0 space-y-1.5 rounded-md border bg-muted/20 p-1.5"
                data-testid="teach-payment-option"
              >
                <label className="flex items-start gap-1.5 text-[10px] text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={paymentOptIn}
                    disabled={teachBusy}
                    onChange={(e) => handlePaymentOptInChange(e.target.checked)}
                    className="mt-0.5 h-3 w-3 shrink-0"
                    aria-label="Add payment option to this document lesson"
                    aria-expanded={paymentOptIn}
                    data-testid="teach-payment-opt-in"
                  />
                  <span>
                    Add a payment option (opt-in for document lessons; never charges automatically)
                  </span>
                </label>
                {paymentOptIn && (
                  <PaymentPolicyEditor
                    draft={paymentDraft}
                    onChange={handleTeachPaymentDraftChange}
                    reviewing={paymentReviewOpen}
                    lessonText={lesson.trim()}
                    onConfirm={() => void handleTeach()}
                    onCancelReview={() => setPaymentReviewOpen(false)}
                    confirmLabel="Confirm and teach"
                    disabled={teachBusy}
                    testIdPrefix="payment-policy"
                  />
                )}
              </div>
            )}
            <label
              className="flex items-center gap-1.5 text-[10px] text-muted-foreground"
              data-testid="teach-as-playbook-toggle"
            >
              <input
                type="checkbox"
                checked={asPlaybook}
                onChange={(e) => setAsPlaybook(e.target.checked)}
                className="h-3 w-3"
                aria-label="Save as playbook draft"
              />
              Save as playbook — the steps become a draft rule for review below
              {asPlaybook && canvasType && (
                <span className="px-1 rounded bg-muted" data-testid="teach-as-playbook-canvas-type">{canvasType}</span>
              )}
            </label>
            <p className="text-[10px] text-muted-foreground">Learning grows confidence, but only training + graduation confer maturity.</p>
          </div>

          {/* Teaching points — the journal of everything the hire was given:
              mentor lessons (the Teach form above) and absorbed observations. */}
          {agent && ((ctx?.teaching_points?.length ?? 0) > 0 || isSupervisor || editingPointId !== null || withdrawPointId !== null) && (
            <div id="teaching-points" className="border rounded-lg p-2.5 space-y-2 min-w-0" data-testid="teaching-points-section">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <p className="text-xs font-medium">Teaching points</p>
                <div className="flex items-center gap-1.5">
                  <span className="text-[10px] text-muted-foreground" data-testid="teaching-points-count">
                    {ctx?.teaching_points?.length ?? 0} recorded
                  </span>
                  {isSupervisor && (
                    <button
                      type="button"
                      onClick={toggleTeachingHistory}
                      aria-expanded={historyOpen}
                      aria-controls={historyPanelId}
                      title={historyOpen ? "Hide teaching history" : "Show teaching history"}
                      className="shrink-0 rounded border px-1.5 py-0.5 text-xs font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                      data-testid="teaching-history-toggle"
                    >
                      History
                    </button>
                  )}
                </div>
              </div>
              {isSupervisor && historyOpen && (
                <div
                  id={historyPanelId}
                  role="region"
                  aria-label="Teaching history"
                  className="min-w-0 space-y-2 rounded border bg-muted/20 p-2.5"
                  data-testid="teaching-history-panel"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs font-medium">History</p>
                    {historyEvents !== null && !historyLoading && (
                      <button
                        type="button"
                        onClick={() => agentId && void loadTeachingHistory(agentId)}
                        className="rounded-sm text-xs underline text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                        data-testid="teaching-history-refresh"
                      >
                        Refresh
                      </button>
                    )}
                  </div>
                  {historyLoading && (
                    <p role="status" className="text-xs text-muted-foreground" data-testid="teaching-history-loading">
                      Loading history…
                    </p>
                  )}
                  {historyError && (
                    <div role="alert" className="space-y-1 break-words text-xs text-red-600 dark:text-red-400">
                      <p data-testid="teaching-history-error">{historyError}</p>
                      {agentId && (
                        <button
                          type="button"
                          onClick={() => void loadTeachingHistory(agentId)}
                          className="rounded-sm underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                          data-testid="teaching-history-retry"
                        >
                          Try again
                        </button>
                      )}
                    </div>
                  )}
                  {!historyLoading && !historyError && historyEvents !== null && historyEvents.length === 0 && (
                    <p className="text-xs text-muted-foreground" data-testid="teaching-history-empty">
                      No corrections or withdrawals recorded yet.
                    </p>
                  )}
                  {historyEvents !== null && historyEvents.length > 0 && (
                    <ol className="space-y-2">
                      {historyEvents.map((event) => {
                        const corrected = event.action === "corrected";
                        return (
                          <li
                            key={event.id}
                            className="min-w-0 space-y-1 rounded border bg-background p-2 text-xs leading-relaxed"
                            data-testid="teaching-history-event"
                          >
                            <div className="flex flex-wrap items-center gap-1">
                              <span
                                className={`shrink-0 rounded px-1 font-medium ${
                                  corrected
                                    ? "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
                                    : "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300"
                                }`}
                                data-testid="teaching-history-action"
                              >
                                {corrected ? "Corrected" : "Withdrawn"}
                              </span>
                              <span className="text-muted-foreground" data-testid="teaching-history-revision">
                                {event.to_revision === null
                                  ? `Revision ${event.from_revision} → withdrawn`
                                  : `Revision ${event.from_revision} → ${event.to_revision}`}
                              </span>
                              <time
                                dateTime={event.at}
                                className="ml-auto shrink-0 text-muted-foreground"
                                data-testid="teaching-history-at"
                                title={event.at}
                              >
                                {formatHistoryTimestamp(event.at)}
                              </time>
                            </div>
                            <p className="break-all text-muted-foreground" data-testid="teaching-history-actor">
                              By {event.actor_id}
                            </p>
                            <p className="break-words text-muted-foreground" data-testid="teaching-history-reason">
                              {event.reason?.trim() ? `Why: ${event.reason}` : "Why: no reason provided"}
                            </p>
                            {!!event.changed_fields?.length && (
                              <p className="break-words text-muted-foreground" data-testid="teaching-history-changed-fields">
                                Changed: {event.changed_fields.join(", ")}
                              </p>
                            )}
                            <div className="min-w-0 space-y-1">
                              <p className="whitespace-pre-wrap break-words">
                                <span className="text-muted-foreground">Before: </span>
                                {event.before_text}
                              </p>
                              {event.after_text !== null && (
                                <p className="whitespace-pre-wrap break-words">
                                  <span className="text-muted-foreground">After: </span>
                                  {event.after_text}
                                </p>
                              )}
                            </div>
                            {event.source_run_id && (
                              <p className="min-w-0">
                                <a
                                  href={`/assignments?run=${encodeURIComponent(event.source_run_id)}`}
                                  className="rounded-sm font-medium text-blue-700 underline underline-offset-2 hover:text-blue-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-blue-400 dark:hover:text-blue-300"
                                  data-testid="teaching-history-source-run"
                                >
                                  Open source assignment
                                </a>
                              </p>
                            )}
                            <details className="min-w-0 text-muted-foreground">
                              <summary className="cursor-pointer select-none rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500">
                                Lesson details
                              </summary>
                              <p className="mt-1 break-all" data-testid="teaching-history-point-id">
                                Lesson ID: {event.point_id}
                              </p>
                            </details>
                          </li>
                        );
                      })}
                    </ol>
                  )}
                </div>
              )}
              {(showAllTeaching
                ? ctx?.teaching_points ?? []
                : (ctx?.teaching_points ?? []).slice(0, TEACHING_PREVIEW_COUNT)
              ).map((tp) => {
                const formatRecord =
                  tp.format_spec && typeof tp.format_spec === "object" && !Array.isArray(tp.format_spec)
                    ? (tp.format_spec as Record<string, unknown>)
                    : null;
                const formatEntries = formatRecord
                  ? Object.entries(formatRecord).filter(([key]) => key !== "payment_policies")
                  : [];
                const paymentSummaries = paymentPolicySummariesFromSpec(formatRecord);
                return (
                <div key={tp.id} className="border rounded px-2 py-1.5 space-y-0.5 min-w-0" data-testid="teaching-point">
                  <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                    <span
                      className={`px-1 rounded ${
                        tp.source === "observation"
                          ? "bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-300"
                          : "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
                      }`}
                    >
                      {tp.source === "observation" ? "observed" : "taught"}
                    </span>
                    {tp.topic && tp.topic !== "general" && <span className="truncate">· {tp.topic}</span>}
                    {tp.edited_at && (
                      <span
                        className="shrink-0"
                        title={`Corrected ${formatPointDate(tp.edited_at)}`}
                        data-testid="teaching-point-edited"
                      >
                        · edited
                      </span>
                    )}
                    {tp.learned_at && <span className="ml-auto shrink-0">{formatPointDate(tp.learned_at)}</span>}
                    {editingPointId !== tp.id && withdrawPointId !== tp.id && (
                      <button
                        type="button"
                        onClick={() => startPointEdit(tp)}
                        aria-label="Edit teaching point"
                        title="Correct this teaching point"
                        className="shrink-0 p-0.5 rounded hover:bg-muted"
                        data-testid="teaching-point-edit"
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                    )}
                    {isSupervisor && editingPointId !== tp.id && withdrawPointId !== tp.id && (
                      <button
                        type="button"
                        onClick={() => startWithdrawPoint(tp)}
                        disabled={pointBusy}
                        aria-label="Withdraw teaching point"
                        title="Withdraw this teaching point"
                        className="shrink-0 p-0.5 rounded hover:bg-muted text-red-600 dark:text-red-400"
                        data-testid="teaching-point-delete"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  {isSupervisor && withdrawPointId === tp.id && renderWithdrawPanel()}
                  {editingPointId === tp.id && (editOrigin?.point ?? tp).reviewed_formula && (
                    <p
                      className="text-[10px] text-amber-700 dark:text-amber-400 break-words"
                      data-testid="teaching-point-formula-warning"
                    >
                      Saving this correction stops automatic reuse until a mentor approves the formula again.
                    </p>
                  )}
                  {tp.reviewed_formula && tp.edited_at && (
                    <p
                      className="text-[10px] text-amber-700 dark:text-amber-400 break-words"
                      data-testid="teaching-point-formula-review"
                    >
                      This formula revision needs approval.
                    </p>
                  )}
                  {(tp.edited_at || (tp.id && !tp.id.startsWith("log:"))) && (
                    <details
                      className="w-full min-w-0 text-[10px] text-muted-foreground"
                      data-testid="teaching-point-details"
                    >
                      <summary className="cursor-pointer select-none">
                        {typeof tp.revision === "number" && Number.isInteger(tp.revision) && tp.revision > 0
                          ? `Revision ${tp.revision}`
                          : "Lesson details"}
                      </summary>
                      <div className="mt-1 min-w-0 space-y-0.5 break-words">
                        {tp.id && !tp.id.startsWith("log:") && (
                          <p className="break-all" data-testid="teaching-point-id">
                            Lesson ID: {tp.id}
                          </p>
                        )}
                        {tp.edited_at && (
                          <p data-testid="teaching-point-corrected">
                            Corrected {formatPointDate(tp.edited_at)}
                          </p>
                        )}
                      </div>
                    </details>
                  )}
                  {tp.applies_to?.length || tp.context || tp.format_spec ? (
                    <div className="text-[10px] text-muted-foreground space-y-0.5" data-testid="teaching-point-scope">
                      {!!tp.applies_to?.length && (
                        <p>Applies to: {tp.applies_to.join(", ")}</p>
                      )}
                      {!!tp.context && Object.keys(tp.context).length > 0 && (
                        <p>
                          When: {Object.entries(tp.context)
                            .filter(([key]) => key !== "exceptions")
                            .map(([key, value]) => `${key}=${String(value)}`)
                            .join(", ")}
                        </p>
                      )}
                      {formatEntries.length > 0 && (
                        <p>
                          Format: {formatEntries
                            .map(([key, value]) => `${key}=${String(value)}`)
                            .join("; ")}
                        </p>
                      )}
                      {paymentSummaries.map(({ key, text }) => (
                        <p
                          key={key}
                          className="break-words"
                          data-testid="teaching-point-payment-policy"
                        >
                          Payment option: {text}
                        </p>
                      ))}
                    </div>
                  ) : null}
                  {editingPointId === tp.id ? (
                    renderPointEditor(editOrigin?.point ?? tp)
                  ) : (
                    <p className="text-[11px] whitespace-pre-line break-words">
                      {tp.text.length > 280 ? `${tp.text.slice(0, 280)}…` : tp.text}
                    </p>
                  )}
                  {tp.canvas && (
                    <p className="text-[10px] text-muted-foreground" data-testid="teaching-point-canvas">
                      · canvas &quot;{tp.canvas.name}&quot;
                      {tp.canvas.label ? ` (${tp.canvas.label})` : ""}
                    </p>
                  )}
                </div>
                );
              })}
              {editingPointId && editOrigin && editConflict?.status === "missing"
                && !(ctx?.teaching_points ?? []).some((point) => point.id === editOrigin.id) && (
                <div
                  className="min-w-0 space-y-1 rounded border border-amber-300 dark:border-amber-700 px-2 py-1.5"
                  data-testid="teaching-point-missing-editor"
                >
                  {renderPointEditor(editOrigin.point)}
                </div>
              )}
              {isSupervisor && withdrawPointId && withdrawOrigin && withdrawConflict?.status === "missing"
                && !(ctx?.teaching_points ?? []).some((point) => point.id === withdrawOrigin.id) && (
                <div
                  className="min-w-0 space-y-1 rounded border border-amber-300 dark:border-amber-700 px-2 py-1.5"
                  data-testid="teaching-point-missing-withdraw"
                >
                  {renderWithdrawPanel()}
                </div>
              )}
              {(ctx?.teaching_points?.length ?? 0) > TEACHING_PREVIEW_COUNT && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 text-[11px]"
                  onClick={() => setShowAllTeaching((v) => !v)}
                  data-testid="teaching-points-toggle"
                >
                  {showAllTeaching ? "Show less" : `Show all ${ctx?.teaching_points?.length}`}
                </Button>
              )}
            </div>
          )}

          {/* Playbooks — the review queue (Playbook Journey P1): correction
              and taught drafts wait here for one-click approval. */}
          <PlaybookSection
            isSupervisor={isSupervisor}
            onDraftsCountChange={onPlaybookDraftsChange}
            refreshKey={playbookRefreshKey}
          />

          {/* Graduation (supervisor) */}
          {isSupervisor && (
            <div className="border rounded-lg p-2.5 space-y-2" data-testid="graduation-section">
              <p className="text-xs font-medium">Graduation</p>
              {assessment && (
                <div className="border rounded p-2 space-y-1" data-testid="qualification-section">
                  <p className="text-[11px] font-medium">Capability qualification</p>
                  <p className="text-[11px]" data-testid="qualification-state">
                    State: <strong title={assessment.state}>{qualificationStateLabel(assessment.state)}</strong>
                    {assessment.required === false ? " · not required by owner policy" : ""}
                    {assessment.candidate_capability_qualified ? " · qualified" : ""}
                  </p>
                  {assessment.receipt_id && (
                    <p className="text-[10px] text-muted-foreground">
                      Receipt: {assessment.receipt_id}
                    </p>
                  )}
                  {assessment.exception?.reason && (
                    <p className="text-[10px] text-amber-700 dark:text-amber-400">
                      Owner exception: {assessment.exception.reason}
                    </p>
                  )}
                  {assessmentNextAction && (
                    <p className="text-[10px] text-muted-foreground">{assessmentNextAction}</p>
                  )}
                  {reviewPending && (
                    <p className="text-[10px] text-muted-foreground">
                      Review pending in Approvals.
                    </p>
                  )}
                  {assessment.required && !qualificationAllowed
                    && !reviewPending && (
                    <div className="space-y-1" data-testid="qualification-evidence-picker">
                      <p className="text-[10px] font-medium">
                        Select reviewable task/output work
                      </p>
                      {evidenceBundles.length === 0 ? (
                        <p className="text-[10px] text-muted-foreground">
                          No reviewable held-out work (task + actual output) is available yet.
                        </p>
                      ) : (
                        evidenceBundles.map((bundle) => (
                          <label
                            key={bundle.bundle_id}
                            className="flex items-start gap-2 text-[10px] border rounded p-1.5"
                          >
                            <input
                              type="checkbox"
                              checked={selectedBundles.includes(bundle.bundle_id)}
                              onChange={(event) => {
                                setSelectedBundles((current) => event.target.checked
                                  ? [...current, bundle.bundle_id]
                                  : current.filter((id) => id !== bundle.bundle_id));
                              }}
                            />
                            <span>
                              <span className="block font-medium">Task: {bundle.task_preview}</span>
                              <span className="block text-muted-foreground">Output: {bundle.output_preview}</span>
                            </span>
                          </label>
                        ))
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={handleRequestQualificationReview}
                        disabled={qualificationBusy || selectedEvidenceRefs.length === 0}
                        data-testid="request-qualification-review"
                      >
                        {qualificationBusy ? "Requesting…" : "Request qualification review"}
                      </Button>
                    </div>
                  )}
                </div>
              )}
              {tier === "student" && selfDirected ? (
                <>
                  {/* Self-directed pathway: the card IS the review surface —
                  evidence vs floors, guidance checklist, the recent work,
                  and the promote action once the evidence floor is met.
                  It replaces the generic readiness block for STUDENT-tier
                  hires, so there is exactly one promote button. */}
                  <SelfDirectedPathwayCard
                    progress={selfDirected}
                    nextTierLabel={nextTier || "INTERN"}
                    onPromote={promotionReady ? handleSelfDirectedPromote : undefined}
                    promoteBusy={promoteBusy}
                  />
                  {selfDirected.ready_for_review && !!readiness?.gaps?.length && (
                    <p className="text-[11px] text-muted-foreground">
                      Gaps: {readiness.gaps.slice(0, 3).join("; ")}
                    </p>
                  )}
                </>
              ) : !nextTier ? (
                <p className="text-[11px] text-muted-foreground">Top maturity tier reached.</p>
              ) : (
                <>
                  {readiness ? (
                    <div className="text-[11px] space-y-1">
                      <p data-testid="readiness-score">
                        Experience readiness for {nextTier.toUpperCase()}:{" "}
                        <strong>{typeof readiness.score === "number" ? `${Math.round(readiness.score)}/100` : "—"}</strong>
                        {readiness.ready && <span className="text-green-700 dark:text-green-400"> · ready</span>}
                      </p>
                      {!!readiness.gaps?.length && (
                        <p className="text-muted-foreground">Gaps: {readiness.gaps.slice(0, 3).join("; ")}</p>
                      )}
                      {readiness.recommendation && (
                        <p className="text-muted-foreground">{readiness.recommendation}</p>
                      )}
                    </div>
                  ) : (
                    <p className="text-[11px] text-muted-foreground">Readiness unavailable.</p>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 text-xs"
                    onClick={handlePromote}
                    disabled={promoteBusy || !promotionReady}
                    data-testid="promote-agent-button"
                  >
                    {promoteBusy ? "Promoting…" : `Promote to ${nextTier.toUpperCase()}`}
                  </Button>
                </>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default TrainingPanel;
