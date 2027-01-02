"use client";

import ModelDecisionReview from "@/components/assignments/ModelDecisionReview";
import type { ModelReviewRecord, ModelReviewState } from "@/lib/assignment-api";
import React, {
  useCallback, useEffect, useMemo, useRef, useState,
} from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  Pencil,
  Play,
  RefreshCw,
  Send,
  XCircle,
} from "lucide-react";
import { ConnectedReadPicker } from "./ConnectedReadPicker";
import { PublicSearchApprovalPreview } from "./PublicSearchApprovalPreview";
import { MentorQuestionResearch, PublicResearchSources } from "./MentorQuestionResearch";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  InvoiceCommitmentReview,
  invoiceCommitmentReplyId,
  isAppliedInvoiceReplyStep,
} from "@/components/assignments/InvoiceCommitmentReview";
import { AssignmentReplySource } from "@/components/assignments/AssignmentReplySource";
import { useProductProfile } from "@/lib/product-profile";
import {
  approveAssignmentStep,
  approveFormulaGuidance,
  assignQuestionRecipient,
  AssignmentAgent,
  AssignmentDeliverable,
  AssignmentDetail,
  AssignmentDisposition,
  AssignmentSource,
  AssignmentStep,
  AssignmentSummary,
  addAssignmentSource,
  cancelAssignment,
  correctAssignmentMapping,
  createAssignment,
  advanceAssignment,
  downloadAssignmentDeliverable,
  getAssignment,
  listAssignmentAgents,
  listAssignments,
  listAssignmentSources,
  QuestionResearchEvidence,
  reassessAssignment,
  reconcileAssignmentStep,
  recordAssignmentDisposition,
  recordAssignmentResponse,
  resolveAssignmentGap,
  recheckAssignmentRead,
  resumeAssignment,
  selectFormulaCandidate,
  submitQuestionResearch,
  uploadAssignmentSource,
} from "@/lib/assignment-api";

import {
  beginLaunchIntent, currentLaunchScope, finishLaunchIntent, readLaunchIntent,
  runLaunchIntent, LaunchIntent,
} from "@/lib/assignment-launch-intent";

function userFacingError(err: unknown, fallback: string): string {
  const anyErr = err as any;
  const raw = anyErr?.response?.data
    || anyErr?.technical?.response?.data;
  const detail = raw?.detail || raw;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && detail.message) {
    const conflicts = Array.isArray(detail.conflicts) ? detail.conflicts : [];
    const conflictText = conflicts.flatMap((item: any) =>
      (item?.conflicts || []).map((pair: any) =>
        `${pair.key}: ${pair.required} vs ${pair.actual}`)
    );
    const clarifications = Array.isArray(detail.clarifications)
      ? detail.clarifications : [];
    const missingText = clarifications.flatMap((item: any) =>
      (item?.missing || []).map((key: string) => `missing ${key}`)
    );
    const extra = [...conflictText, ...missingText];
    return extra.length
      ? `${detail.message} (${extra.join("; ")})`
      : String(detail.message);
  }
  if (anyErr?.message) return String(anyErr.message);
  return fallback;
}

function launchRecoveryError(
  err: unknown,
  retryAction = "Refresh assignments",
): string {
  const base = userFacingError(
    err,
    "Original task submission could not be inspected.",
  ).trim();
  const sentence = /[.!?]$/.test(base) ? base : `${base}.`;
  return `${sentence} Check your connection, then click ${retryAction} `
    + "to try again. Your draft is kept.";
}

function isConnectedReadPlanningUnavailable(err: unknown): boolean {
  const anyErr = err as any;
  const response = anyErr?.response || anyErr?.technical?.response;
  if (response?.status !== 422) return false;
  const data = response?.data;
  return [data, data?.detail].some(
    (body) =>
      body !== null
      && typeof body === "object"
      && body.error === "connected_read_planning_unavailable",
  );
}

function isArtifactContentRequired(err: unknown): boolean {
  const anyErr = err as any;
  const response = anyErr?.response || anyErr?.technical?.response;
  if (response?.status !== 409) return false;
  const data = response?.data;
  return [data, data?.detail].some(
    (body) =>
      body !== null
      && typeof body === "object"
      && body.error === "artifact_content_required",
  );
}

function artifactContentRequiredMessage(deliverableKind: string): string {
  const output = deliverableKind === "document_reply"
    ? "document"
    : deliverableKindLabel(deliverableKind).toLowerCase();
  return `Add the text for this ${output}, then start again.`;
}

const STANDING_AUTHORITY_EXPLANATION =
  "Optional bounded authority: the named recipients and send count are granted "
  + "now; matching sends need no per-step approval.";
const SEND_PERMISSION_WARNING =
  "Sending stays disabled unless this local build enables the controlled "
  + "transport or a separate live-send authorization is in force. Any send step "
  + "still requires explicit approval.";
const ADVANCED_SUMMARY_CLASS =
  "flex min-h-[44px] cursor-pointer flex-wrap items-center gap-2 px-3 py-2 "
  + "text-sm font-semibold leading-5 focus-visible:outline-none "
  + "focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500";
const ADVANCED_FIELD_CLASS =
  "w-full min-w-0 rounded border border-slate-300 bg-white px-2 py-1.5 "
  + "text-base leading-6 text-slate-900 placeholder:text-slate-500 "
  + "focus:border-indigo-500 focus:outline-none focus:ring-2 "
  + "focus:ring-indigo-500/30 dark:border-slate-600 dark:bg-slate-950 "
  + "dark:text-slate-100 dark:placeholder:text-slate-400 "
  + "dark:focus:border-indigo-400";
const ADVANCED_GROUP_CLASS =
  "rounded-md border border-slate-200 bg-slate-50 text-slate-900 "
  + "dark:border-slate-700 dark:bg-slate-950/40 dark:text-slate-100";
const ADVANCED_BADGE_CLASS =
  "rounded-full border border-indigo-300 bg-indigo-50 px-2 py-0.5 text-xs "
  + "font-semibold leading-4 text-indigo-800 dark:border-indigo-500 "
  + "dark:bg-indigo-950 dark:text-indigo-100";
const CHAT_DRAFT_SOURCE_MISMATCH_MESSAGE =
  "Chat attachments and their chosen sheets must stay selected. Restore the "
  + "attached documents or reopen the draft from chat before starting.";

const TaskOptionsDisclosure = React.forwardRef<
  HTMLDetailsElement,
  {
    enabled: boolean;
    summary: React.ReactNode;
    children: React.ReactNode;
    onToggle?: React.ReactEventHandler<HTMLDetailsElement>;
  }
>(function TaskOptionsDisclosure({
  enabled, summary, children, onToggle,
}, ref) {
  if (!enabled) return <>{children}</>;
  return (
    <details
      ref={ref}
      onToggle={onToggle}
      data-testid="assignment-chat-draft-options"
      className="min-w-0 rounded border border-slate-300 bg-white text-slate-900 dark:border-slate-600 dark:bg-slate-950/50 dark:text-slate-100"
    >
      {summary}
      <div className="space-y-1.5 border-t border-slate-200 p-2 dark:border-slate-700">
        {children}
      </div>
    </details>
  );
});

const FORMULA_FOLLOWTHROUGH_CONFLICT_MESSAGE =
  "Formula guidance was saved, but the assignment changed before it could be applied; retry is safe.";

function isFormulaFollowthroughConflict(err: unknown): boolean {
  const anyErr = err as any;
  const response = anyErr?.response || anyErr?.technical?.response;
  if (response?.status !== 409) return false;
  const detail = response?.data?.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) {
    return false;
  }
  return detail.error === "formula_followthrough_conflict"
    && detail.message === FORMULA_FOLLOWTHROUGH_CONFLICT_MESSAGE
    && typeof detail.lesson_id === "string"
    && detail.lesson_id.trim() !== "";
}

function summaryTimestamp(
  value?: string | null,
): { iso: string; text: string } | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const timestamp = new Date(value);
  if (Number.isNaN(timestamp.getTime())) return null;
  return {
    iso: value,
    text: timestamp.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }),
  };
}

function canLinkCorrection(summary: AssignmentSummary): boolean {
  return (summary.assignment.state === "completed"
    || summary.assignment.state === "waiting")
    && summary.can_link_correction === true;
}

type SourceKeyFields = Pick<
  AssignmentSource,
  "document_id" | "source" | "external_id" | "dataset_name" | "sheet"
>;

function sourceKey(source: SourceKeyFields): string {
  if (source.document_id) return `document:${source.document_id}`;
  const provider = typeof source.source === "string" ? source.source.trim() : "";
  const externalId = typeof source.external_id === "string" ? source.external_id.trim() : "";
  if (provider && externalId) {
    return JSON.stringify([source.dataset_name || "", source.sheet || "", source.source, source.external_id]);
  }
  return `${source.dataset_name || ""}::${source.sheet || ""}`;
}

function sourceBaseLabel(source: AssignmentSource): string {
  const name = source.file_name || source.dataset_name || "";
  return source.sheet ? `${name} / ${source.sheet}` : name;
}

function isUploadedWorkbookCatalogSheet(source: AssignmentSource): boolean {
  return source.source === "upload" && source.kind === "workbook";
}

// source_document_id is match-only metadata for sheets of an uploaded
// workbook. It must not affect sourceKey (each sheet keeps its dataset key)
// or the launch payload (which preserves document_id serialization).
function matchesChatDraftDocument(
  source: AssignmentSource,
  documentId: string,
): boolean {
  if (source.document_id === documentId) return true;
  return isUploadedWorkbookCatalogSheet(source)
    && source.source_document_id === documentId;
}

type ChatDraftSheetGroup = {
  documentId: string;
  sources: AssignmentSource[];
};

type ChatDraftSourceResolution = {
  keys: string[];
  sheetGroups: ChatDraftSheetGroup[];
  error: string | null;
};

type ChatDraftSheetChoice = {
  key: string;
  version: string | null;
};

function sourceVersionToken(source: AssignmentSource): string | null {
  return source.source_version == null
    ? null
    : String(source.source_version);
}

function matchesChatDraftUploadWorkbookSheet(
  source: AssignmentSource,
  documentId: string,
): boolean {
  return isUploadedWorkbookCatalogSheet(source)
    && source.source_document_id === documentId;
}

function resolveChatDraftSources(
  sources: AssignmentSource[],
  documentIds: string[],
): ChatDraftSourceResolution {
  if (documentIds.some(
    (documentId) => typeof documentId !== "string" || !documentId.trim(),
  )) {
    return {
      keys: [],
      sheetGroups: [],
      error: "This chat draft has an invalid document reference. Reopen the draft from chat.",
    };
  }
  const missing: string[] = [];
  const ambiguousSources: string[] = [];
  const keys: string[] = [];
  const sheetGroups: ChatDraftSheetGroup[] = [];
  for (const documentId of Array.from(new Set(documentIds))) {
    const matches = sources.filter(
      (source) => matchesChatDraftDocument(source, documentId),
    );
    if (matches.length === 0) {
      missing.push(documentId);
    } else if (matches.length === 1) {
      keys.push(sourceKey(matches[0]));
    } else if (matches.every(
      (source) => matchesChatDraftUploadWorkbookSheet(source, documentId),
    )) {
      sheetGroups.push({ documentId, sources: matches });
    } else {
      ambiguousSources.push(documentId);
    }
  }
  const issues = [
    missing.length
      ? "Some chat draft documents were not found in the data catalog."
      : "",
    ambiguousSources.length
      ? "Some match more than one catalog source."
      : "",
  ].filter(Boolean);
  return {
    keys,
    sheetGroups,
    error: issues.length
      ? `${issues.join(" ")} Refresh data or reopen the draft from chat.`
      : null,
  };
}

function validChatDraftSheetChoice(
  group: ChatDraftSheetGroup,
  choice?: ChatDraftSheetChoice,
): AssignmentSource | null {
  if (!choice) return null;
  return group.sources.find(
    (source) => sourceKey(source) === choice.key
      && sourceVersionToken(source) === choice.version,
  ) || null;
}

function chatDraftSelectedKeys(
  resolution: ChatDraftSourceResolution,
  choices: Record<string, ChatDraftSheetChoice>,
): string[] {
  const keys = [...resolution.keys];
  for (const group of resolution.sheetGroups) {
    const chosen = validChatDraftSheetChoice(group, choices[group.documentId]);
    if (chosen) keys.push(sourceKey(chosen));
  }
  return Array.from(new Set(keys));
}

function shortFingerprint(value: string): string {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) {
    hash = Math.imul(hash ^ value.charCodeAt(i), 16777619);
  }
  return (hash >>> 0).toString(36).padStart(7, "0");
}

function collisionLabel(source: AssignmentSource): string {
  const raw = typeof source.source === "string" ? source.source.trim() : "";
  const provider = /^https?:\/\//i.test(raw) ? "" : raw.replace(/[_-]+/g, " ");
  const date = source.ingested_at ? new Date(source.ingested_at) : null;
  const time = date && !Number.isNaN(date.getTime()) ? date.toISOString().slice(0, 16).replace("T", " ") : "";
  return [provider, time, `#${shortFingerprint(sourceKey(source))}`].filter(Boolean).join(" · ");
}

function sourceDisplayLabels(sources: AssignmentSource[]): Map<string, string> {
  const groups = new Map<string, AssignmentSource[]>();
  for (const source of sources) {
    const label = sourceBaseLabel(source);
    const group = groups.get(label);
    if (group) group.push(source);
    else groups.set(label, [source]);
  }
  const labels = new Map<string, string>();
  for (const [label, group] of groups) {
    for (const source of group) {
      const display = group.length < 2 ? label : `${label} · ${collisionLabel(source)}`;
      labels.set(sourceKey(source), display);
    }
  }
  return labels;
}

function SelectedSourceName({
  source,
  testId,
  label,
}: {
  source?: AssignmentSource | null;
  testId: string;
  label?: string;
}) {
  const name = source?.file_name || source?.dataset_name;
  if (!name) return null;
  return (
    <p
      className="min-w-0 max-w-full whitespace-normal [overflow-wrap:anywhere] text-sm leading-5 text-muted-foreground"
      data-testid={testId}
    >
      {label || (
        <>
          {name}
          {source?.sheet ? ` / ${source.sheet}` : ""}
        </>
      )}
    </p>
  );
}

function answerSelectionScopeKey(runId: string, questionId: string): string {
  return `${runId}::${questionId}`;
}

function isVerifiedPriceLookupGap(gap: any): boolean {
  return Boolean(gap) && gap.concept === "verified_price_lookup";
}

function requiresAuthorizedTaxTermsHold(gap: any): boolean {
  return Boolean(gap)
    && gap.concept === "quote_tax"
    && gap?.inputs?.requires_authorized_tax_terms === true;
}

const RESEARCHABLE_QUESTION_KINDS = new Set([
  "business_decision",
  "missing_evidence",
  "external_research",
]);

function isResearchableQuestionGap(
  gap: AssignmentDetail["open_gaps"][number],
): boolean {
  return typeof gap.kind === "string"
    && RESEARCHABLE_QUESTION_KINDS.has(gap.kind);
}

function currentResearchTaskVersion(value: unknown): number | null {
  return typeof value === "number"
    && Number.isInteger(value)
    && value > 0
    ? value
    : null;
}

function latestQuestionResearchEvidence(
  gap: AssignmentDetail["open_gaps"][number],
): QuestionResearchEvidence | undefined {
  const evidence = gap.research_evidence;
  if (!Array.isArray(evidence) || evidence.length === 0) return undefined;
  return evidence[evidence.length - 1];
}

function realSourceColumns(source: AssignmentSource | null): string[] {
  return (source?.columns || []).filter(
    (column) => typeof column === "string" && column !== ""
      && !column.startsWith("_")
  );
}

const EXCEL_MAX_ROW = 1048576;

function isFormulaXlsxSheet(source: AssignmentSource): boolean {
  if (
    !source.sheet
    || !(source.file_name || "").toLowerCase().endsWith(".xlsx")
  ) {
    return false;
  }
  if (source.source === "zoho_workdrive") return true;
  return source.source === "upload"
    && source.kind === "workbook"
    && !source.document_id;
}

function exactExcelRow(value: string): number | null {
  const text = value.trim();
  if (!/^\d+$/.test(text)) return null;
  const row = Number(text);
  return Number.isSafeInteger(row) && row >= 1 && row <= EXCEL_MAX_ROW
    ? row
    : null;
}

const STATE_STYLES: Record<string, string> = {
  completed: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200",
  running: "bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200",
  waiting: "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200",
  blocked: "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200",
  partial: "bg-orange-100 text-orange-800 dark:bg-orange-950/60 dark:text-orange-200",
  failed: "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200",
  cancelled: "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
  planned: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
};

const OVERVIEW_STATUS_LABELS: Record<string, string> = {
  planned: "Planned",
  running: "In progress",
  waiting: "Waiting",
  blocked: "Blocked",
  partial: "Partially complete",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

function currentStep(detail: AssignmentDetail): AssignmentStep | undefined {
  const steps = detail.assignment.steps;
  return (
    steps.find((s) => s.status === "awaiting_approval") ||
    steps.find((s) => s.status === "waiting") ||
    steps.find((s) => s.status === "running") ||
    steps.find((s) => s.status === "pending")
  );
}

function isBudgetStoppedAssignment(detail: AssignmentDetail): boolean {
  if (detail.assignment.status !== "running") return false;
  if (detail.assignment.steps.length !== 1) return false;
  const step = detail.assignment.steps[0];
  return step.status === "failed"
    && step.effect === "read_only"
    && step.adapter === "action.registry"
    && step.operation_type === "retrieve"
    && step.failure?.reason === "assignment_budget_exhausted"
    && !textValue(step.operation_id);
}

function matchingRetrieveOperations(
  detail: AssignmentDetail,
  step: AssignmentDetail["assignment"]["steps"][number],
) {
  return (detail.operations || []).filter((operation) => (
    operation.step_id === step.step_id
    && operation.type === 'retrieve'
    && typeof operation.operation_id === 'string'
    && operation.operation_id.length > 0
  ));
}

function testIdPart(value: unknown): string {
  return String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

type QuoteLineDraft = {
  item_id: string;
  quantity: string;
  unit: string;
  unit_price: string;
  price_basis: string;
};

const PRICE_BASIS_OPTIONS = ["list", "contract", "selling", "quoted", "rate"] as const;

function isAllowedPriceBasis(value: string): boolean {
  return (PRICE_BASIS_OPTIONS as readonly string[]).includes(value);
}

function emptyQuoteLine(): QuoteLineDraft {
  return {
    item_id: "",
    quantity: "",
    unit: "",
    unit_price: "",
    price_basis: "",
  };
}

function isDecimalString(value: string): boolean {
  return /^(?:\d+(?:\.\d*)?|\.\d+)$/.test(value.trim());
}

function isPlainNonNegativeAmount(value: string): boolean {
  return /^\d+(?:\.\d{1,2})?$/.test(value.trim());
}

function percentToExactDecimal(value: string): string | null {
  const text = value.trim();
  if (!/^\d+(?:\.\d+)?$/.test(text)) return null;
  const [wholeRaw = "", fraction = ""] = text.split(".");
  const whole = wholeRaw.replace(/^0+(?=\d)/, "");
  if (whole.length > 3) return null;
  const wholeNumber = Number(whole);
  if (wholeNumber > 100) return null;
  const hasNonZeroFraction = /[1-9]/.test(fraction);
  if (wholeNumber === 100 && hasNonZeroFraction) return null;
  if (wholeNumber === 0 && !hasNonZeroFraction) return null;
  const combined = `${whole}${fraction}`;
  const pointIndex = whole.length - 2;
  const decimal = pointIndex > 0
    ? `${combined.slice(0, pointIndex)}.${combined.slice(pointIndex)}`
    : `0.${"0".repeat(-pointIndex)}${combined}`;
  const [integerPart, fractionPart = ""] = decimal.split(".");
  const normalizedInteger = integerPart.replace(/^0+(?=\d)/, "") || "0";
  const normalizedFraction = fractionPart.replace(/0+$/, "");
  return normalizedFraction
    ? `${normalizedInteger}.${normalizedFraction}`
    : normalizedInteger;
}

function isValidTaxRatePercent(value: string): boolean {
  return percentToExactDecimal(value) !== null;
}

function isNonNegativeNumber(value: string): boolean {
  const text = value.trim();
  if (!text) return false;
  const parsed = Number(text);
  return Number.isFinite(parsed) && parsed >= 0;
}

function isPositiveNumber(value: string): boolean {
  const text = value.trim();
  if (!text) return false;
  const parsed = Number(text);
  return Number.isFinite(parsed) && parsed > 0;
}

function isQuoteLineComplete(
  line: QuoteLineDraft,
  requireUnitPrice: boolean,
): boolean {
  return Boolean(line.item_id.trim())
    && isPositiveNumber(line.quantity)
    && Boolean(line.unit.trim())
    && (!requireUnitPrice || isNonNegativeNumber(line.unit_price))
    && isAllowedPriceBasis(line.price_basis.trim());
}

function quoteLinesHaveUniqueItems(lines: QuoteLineDraft[]): boolean {
  const seen = new Set<string>();
  for (const line of lines) {
    const itemId = line.item_id.trim();
    if (!itemId) continue;
    if (seen.has(itemId)) return false;
    seen.add(itemId);
  }
  return true;
}

function isThreeLetterCurrency(value: string): boolean {
  return /^[A-Za-z]{3}$/.test(value.trim());
}

function QuoteLinesEditor({
  lines,
  setLines,
  showUnitPrice,
  allowAdd = true,
  firstItemIdRef,
}: {
  lines: QuoteLineDraft[];
  setLines: React.Dispatch<React.SetStateAction<QuoteLineDraft[]>>;
  showUnitPrice: boolean;
  allowAdd?: boolean;
  firstItemIdRef?: React.Ref<HTMLInputElement>;
}) {
  return (
    <>
      {lines.map((line, index) => (
        <div
          key={index}
          className="space-y-1 rounded border border-indigo-200 bg-white p-1 text-slate-900 dark:border-indigo-800 dark:bg-slate-900 dark:text-slate-100"
          data-testid={`assignment-quote-line-${index}`}
        >
          <div className="flex items-center justify-between gap-1">
            <span className="font-medium">
              Item line {index + 1}
            </span>
            {lines.length > 1 ? (
              <button
                type="button"
                className="text-[10px] text-rose-700 underline dark:text-rose-300"
                onClick={() =>
                  setLines((current) =>
                    current.filter(
                      (_, lineIndex) => lineIndex !== index,
                    ))}
                data-testid={`assignment-quote-remove-item-${index}`}
              >
                Remove item line
              </button>
            ) : null}
          </div>
          <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
            <input
              ref={index === 0 ? firstItemIdRef : undefined}
              value={line.item_id}
              onChange={(e) =>
                setLines((current) =>
                  current.map((entry, lineIndex) =>
                    lineIndex === index
                      ? { ...entry, item_id: e.target.value }
                      : entry))}
              placeholder="Item ID"
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label={`Item ID for line ${index + 1}`}
              data-testid={`assignment-quote-item-id-${index}`}
            />
            <input
              value={line.quantity}
              onChange={(e) =>
                setLines((current) =>
                  current.map((entry, lineIndex) =>
                    lineIndex === index
                      ? { ...entry, quantity: e.target.value }
                      : entry))}
              placeholder="Quantity"
              inputMode="decimal"
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label={`Quantity for line ${index + 1}`}
              data-testid={`assignment-quote-quantity-${index}`}
            />
            <input
              value={line.unit}
              onChange={(e) =>
                setLines((current) =>
                  current.map((entry, lineIndex) =>
                    lineIndex === index
                      ? { ...entry, unit: e.target.value }
                      : entry))}
              placeholder="Unit (for example each)"
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label={`Unit for line ${index + 1}`}
              data-testid={`assignment-quote-unit-${index}`}
            />
            {showUnitPrice ? (
              <input
                value={line.unit_price}
                onChange={(e) =>
                  setLines((current) =>
                    current.map((entry, lineIndex) =>
                      lineIndex === index
                        ? { ...entry, unit_price: e.target.value }
                        : entry))}
                placeholder="Unit price per single unit"
                inputMode="decimal"
                className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label={`Unit price for line ${index + 1}`}
                data-testid={`assignment-quote-unit-price-${index}`}
              />
            ) : null}
            <select
              value={line.price_basis}
              onChange={(e) =>
                setLines((current) =>
                  current.map((entry, lineIndex) =>
                    lineIndex === index
                      ? { ...entry, price_basis: e.target.value }
                      : entry))}
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label={`Price basis for line ${index + 1}`}
              data-testid={`assignment-quote-price-basis-${index}`}
              required
            >
              <option value="">Select price basis</option>
              {PRICE_BASIS_OPTIONS.map((basis) => (
                <option key={basis} value={basis}>
                  {basis}
                </option>
              ))}
            </select>
          </div>
        </div>
      ))}
      {allowAdd ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            setLines((current) => [...current, emptyQuoteLine()])}
          data-testid="assignment-quote-add-item"
        >
          Add item line
        </Button>
      ) : null}
    </>
  );
}

function isClearCurrencyColumn(column: string): boolean {
  return /^currency(?:[\s_]*code)?$/i.test(column.trim());
}

function authorityLabel(authority: string): string {
  if (authority === "user_confirmed") return "user-confirmed";
  if (authority === "source_evidence") return "source-established";
  if (authority === "taught") return "taught";
  return authority || "not established";
}

type ReviewLesson = { id: string; revision: number };
type ReviewSource = {
  kind: string | null;
  originalFileName: string | null;
  datasetName: string | null;
  sheet: string | null;
  sourceReference: string | null;
  sourceVersion: string | null;
  rowCount: number | null;
};
type ReviewDeliverable = {
  id: string;
  artifactRevision: string | null;
  sha256: string | null;
};

function recordValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function textValue(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text || null;
}

const REVIEW_ARITHMETIC_PATTERN = /^Source totals \(([A-Z]{3})\): bill (\d{1,12}\.\d{2}), PO (\d{1,12}\.\d{2}), difference ([+-](?!0+\.00)\d{1,12}\.\d{2}|0+\.00)\. Line ([1-9]\d{0,8}) amount (\d{1,12}\.\d{2})\. Unreconciled\.$/;

function validatedReviewArithmetic(operation: unknown): string | null {
  const rawArithmetic = recordValue(operation)?.review_arithmetic;
  if (typeof rawArithmetic !== "string" || rawArithmetic.length > 144) {
    return null;
  }
  return REVIEW_ARITHMETIC_PATTERN.test(rawArithmetic) ? rawArithmetic : null;
}

function reviewArithmeticDetails(operation: unknown): {
  currency: string;
  bill: string;
  purchaseOrder: string;
  difference: string;
  line: string;
  lineAmount: string;
} | null {
  const arithmetic = validatedReviewArithmetic(operation);
  if (!arithmetic) {
    return null;
  }
  const match = REVIEW_ARITHMETIC_PATTERN.exec(arithmetic);
  if (!match) {
    return null;
  }
  const [, currency, bill, purchaseOrder, difference, line, lineAmount] = match;
  return { currency, bill, purchaseOrder, difference, line, lineAmount };
}

const REVIEW_SOURCE_ID_PATTERN = /^[0-9]{1,128}$/;
const REVIEW_SOURCE_VERSION_PATTERN = /^[A-Za-z0-9.:+\-_\/ ]{0,128}$/;

type SupplierReviewSource = {
  kind: "bill" | "purchase_order" | "purchase_receive";
  resource_id: string;
  version: string;
};

const REVIEW_SOURCE_LABELS: Record<SupplierReviewSource["kind"], string> = {
  bill: "Bill",
  purchase_order: "Purchase order",
  purchase_receive: "Receipt",
};

const BILL_ITEM_UNLINKED_SUMMARY =
  "A bill line is missing an item link. Check the original bill before retrying.";

function validatedReviewSources(operation: unknown): SupplierReviewSource[] | null {
  const rawSources = recordValue(operation)?.review_sources;
  if (!Array.isArray(rawSources) || rawSources.length < 3 || rawSources.length > 35) {
    return null;
  }
  const sources: SupplierReviewSource[] = [];
  const receiveIds = new Set<string>();
  for (let index = 0; index < rawSources.length; index += 1) {
    const record = recordValue(rawSources[index]);
    if (!record || Array.isArray(record)) {
      return null;
    }
    const keys = Object.keys(record);
    if (
      keys.length !== 3 ||
      !keys.includes("kind") ||
      !keys.includes("resource_id") ||
      !keys.includes("version")
    ) {
      return null;
    }
    const kind = record.kind;
    const resourceId = record.resource_id;
    const version = record.version;
    const expectedKind: SupplierReviewSource["kind"] =
      index === 0 ? "bill" : index === 1 ? "purchase_order" : "purchase_receive";
    if (kind !== expectedKind) {
      return null;
    }
    if (typeof resourceId !== "string" || !REVIEW_SOURCE_ID_PATTERN.test(resourceId)) {
      return null;
    }
    if (typeof version !== "string" || !REVIEW_SOURCE_VERSION_PATTERN.test(version)) {
      return null;
    }
    if (expectedKind === "purchase_receive") {
      if (receiveIds.has(resourceId)) {
        return null;
      }
      receiveIds.add(resourceId);
    }
    sources.push({ kind: expectedKind, resource_id: resourceId, version });
  }
  return sources;
}

function readDisposition(value: unknown): AssignmentDisposition | null {
  const record = recordValue(value);
  if (!record) return null;
  const decision = textValue(record.decision);
  const note = typeof record.note === "string" ? record.note.trim() : "";
  if (!decision || !note) return null;
  return {
    decision,
    note,
    reviewer_id: textValue(record.reviewer_id) || "",
    operation_id: textValue(record.operation_id) || "",
    at: textValue(record.at) || "",
  };
}

function operationDisposition(
  operation: Record<string, any>,
  detail: AssignmentDetail,
  step?: AssignmentStep,
): AssignmentDisposition | null {
  const operationId = textValue(operation.operation_id) || "";
  const direct = readDisposition(operation.disposition)
    || readDisposition(operation.review_disposition);
  if (direct && (!direct.operation_id || direct.operation_id === operationId)) {
    return direct;
  }
  const topLevel = readDisposition((detail as { disposition?: unknown }).disposition);
  if (topLevel && operationId && topLevel.operation_id === operationId) {
    return topLevel;
  }
  if (step && operationId && operationId === textValue(step.operation_id)) {
    const stepLevel = readDisposition((step as { disposition?: unknown }).disposition);
    if (stepLevel && (!stepLevel.operation_id || stepLevel.operation_id === operationId)) {
      return stepLevel;
    }
  }
  return null;
}

function failedStepDisposition(
  step: AssignmentStep,
  detail: AssignmentDetail,
): AssignmentDisposition | null {
  const operationId = textValue(step.operation_id);
  if (!operationId) return null;
  const operation = (detail.operations || []).find(
    (item) =>
      item.step_id === step.step_id
      && item.type === "retrieve"
      && item.operation_id === operationId,
  );
  if (operation) {
    const found = operationDisposition(operation, detail, step);
    if (found) return found;
  }
  const topLevel = readDisposition((detail as { disposition?: unknown }).disposition);
  if (topLevel && topLevel.operation_id === operationId) return topLevel;
  const stepLevel = readDisposition((step as { disposition?: unknown }).disposition);
  if (stepLevel && (!stepLevel.operation_id || stepLevel.operation_id === operationId)) {
    return stepLevel;
  }
  return null;
}

function revisionValue(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0
    ? value
    : null;
}

function rowCountValue(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isInteger(value) && value >= 0 ? value : null;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const parsed = Number(value);
    return Number.isSafeInteger(parsed) ? parsed : null;
  }
  return null;
}

const CANONICAL_UTC_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

function canonicalUtcDate(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const match = CANONICAL_UTC_DATE.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const daysInMonth = [
    31, leapYear ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31,
  ];
  if (
    year < 1 ||
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > daysInMonth[month - 1]
  ) {
    return null;
  }
  return value;
}

function utcDateKey(date: Date): string {
  return date.toISOString().slice(0, 10);
}

type DatedPriceRow = {
  validTo: string;
  sheet: string;
  row: number;
};

function datedPriceRows(steps: AssignmentStep[]): DatedPriceRow[] {
  const rows: DatedPriceRow[] = [];
  const seen = new Set<string>();
  for (const step of steps) {
    if ("historical_result" in step && step.historical_result === true) continue;
    if (step.status !== "applied" || !step.price_proof) continue;
    const proof = step.price_proof;
    const proofRows = new Set(Array.isArray(proof.rows) ? proof.rows : []);
    const rowDates = Array.isArray(proof.row_dates) ? proof.row_dates : [];
    for (const rowDate of rowDates) {
      if (!rowDate || !Number.isInteger(rowDate.row) || rowDate.row < 1) {
        continue;
      }
      const validTo = canonicalUtcDate(rowDate.valid_to);
      if (!validTo) continue;
      if (!proofRows.has(rowDate.row)) continue;
      const sheet = textValue(proof.sheet) || "Unknown sheet";
      const key = `${validTo}:${sheet}:${rowDate.row}`;
      if (seen.has(key)) continue;
      seen.add(key);
      rows.push({ validTo, sheet, row: rowDate.row });
    }
  }
  return rows;
}

function SavedPriceWarning({ steps }: { steps: AssignmentStep[] }) {
  const [todayUtc, setTodayUtc] = useState(() => utcDateKey(new Date()));
  const datedRows = useMemo(() => datedPriceRows(steps), [steps]);
  const hasDatedRows = datedRows.length > 0;
  const lapsedRows = useMemo(
    () => datedRows.filter((row) => row.validTo < todayUtc),
    [datedRows, todayUtc],
  );

  useEffect(() => {
    if (!hasDatedRows) return;
    const refreshDate = () => {
      const next = utcDateKey(new Date());
      setTodayUtc((current) => current === next ? current : next);
    };
    let midnightTimer: ReturnType<typeof setTimeout> | undefined;
    const scheduleMidnight = () => {
      if (midnightTimer) clearTimeout(midnightTimer);
      const now = new Date();
      const nextMidnight = Date.UTC(
        now.getUTCFullYear(),
        now.getUTCMonth(),
        now.getUTCDate() + 1,
      );
      midnightTimer = setTimeout(() => {
        refreshDate();
        scheduleMidnight();
      }, Math.max(0, nextMidnight - now.getTime()));
    };
    const handleClockChange = () => {
      refreshDate();
      scheduleMidnight();
    };
    refreshDate();
    scheduleMidnight();
    window.addEventListener("focus", handleClockChange);
    document.addEventListener("visibilitychange", handleClockChange);
    return () => {
      if (midnightTimer) clearTimeout(midnightTimer);
      window.removeEventListener("focus", handleClockChange);
      document.removeEventListener("visibilitychange", handleClockChange);
    };
  }, [hasDatedRows]);

  if (!lapsedRows.length) return null;
  const earliestDate = lapsedRows.reduce(
    (earliest, row) => row.validTo < earliest ? row.validTo : earliest,
    lapsedRows[0].validTo,
  );
  const earliestRows = lapsedRows
    .filter((row) => row.validTo === earliestDate)
    .sort((left, right) =>
      left.sheet.localeCompare(right.sheet) || left.row - right.row);
  const visibleEarliestRows = earliestRows.slice(0, 3);
  const remainingEarliestRows =
    earliestRows.length - visibleEarliestRows.length;

  return (
    <div
      role="status"
      aria-live="polite"
      aria-atomic="true"
      aria-label="Saved price warning"
      className="mb-1 space-y-1 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm leading-6 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
      data-testid="assignment-saved-price-warning"
    >
      <p className="flex items-center gap-1.5 font-semibold">
        <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
        Saved price date needs review
      </p>
      <p>
        Earliest lapsed date:{" "}
        <span className="font-semibold">{earliestDate}</span> UTC
      </p>
      <ul className="space-y-0.5">
        {visibleEarliestRows.map((row) => (
          <li key={`${row.sheet}:${row.row}`} className="break-words">
            Sheet: {row.sheet} · Row {row.row}
          </li>
        ))}
      </ul>
      {remainingEarliestRows > 0 && (
        <p>
          and {remainingEarliestRows} more distinct sheet/row reference
          {remainingEarliestRows === 1 ? "" : "s"} remaining on this date.
        </p>
      )}
      <p>
        Recheck the source and prepare a new quote before using the quote or
        draft.
      </p>
    </div>
  );
}

function reviewLessons(value: unknown): ReviewLesson[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  return value.flatMap((item) => {
    const lesson = recordValue(item);
    if (!lesson) return [];
    const id = textValue(lesson.id);
    const revision = revisionValue(lesson.revision);
    if (id === null || revision === null) return [];
    const key = `${id}:${revision}`;
    if (seen.has(key)) return [];
    seen.add(key);
    return [{ id, revision }];
  });
}

function sourceReferenceFor(fields: Record<string, unknown>): string | null {
  const source = typeof fields.source === "string" ? fields.source : "";
  const externalId = typeof fields.external_id === "string" ? fields.external_id : "";
  const datasetName = typeof fields.dataset_name === "string" ? fields.dataset_name : "";
  const sheet = typeof fields.sheet === "string" ? fields.sheet : "";
  if (!source.trim() || !externalId.trim() || !datasetName.trim() || !sheet.trim()) {
    return null;
  }
  const documentId = typeof fields.document_id === "string" ? fields.document_id : null;
  return `#${shortFingerprint(
    sourceKey({
      document_id: documentId,
      source,
      external_id: externalId,
      dataset_name: datasetName,
      sheet,
    }),
  )}`;
}

function reviewSources(value: unknown): ReviewSource[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const source = recordValue(item);
    if (!source) return [];
    const binding = recordValue(source.binding);
    const fields = binding || source;
    const row: ReviewSource = {
      kind: textValue(source.kind),
      originalFileName: textValue(fields.original_file_name),
      datasetName: textValue(fields.dataset_name),
      sheet: textValue(fields.sheet),
      sourceReference: sourceReferenceFor(fields),
      sourceVersion: textValue(fields.source_version),
      rowCount: rowCountValue(fields.row_count),
    };
    return Object.values(row).some((entry) => entry !== null) ? [row] : [];
  });
}

function reviewDeliverables(value: unknown): ReviewDeliverable[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const deliverable = recordValue(item);
    if (!deliverable) return [];
    if (String(deliverable.kind || "").toLowerCase().includes("email")) return [];
    const id = textValue(deliverable.deliverable_id);
    if (!id) return [];
    return [{
      id,
      artifactRevision: textValue(deliverable.artifact_revision),
      sha256: textValue(deliverable.sha256),
    }];
  });
}

function canDownloadDeliverable(
  detail: AssignmentDetail,
  deliverable: AssignmentDeliverable,
): boolean {
  if (deliverable.status === "outdated") return false;
  if (deliverable.kind === "email_draft") {
    return Boolean(detail.can_download_email_drafts)
      && deliverable.status === "applied";
  }
  return Boolean(deliverable.artifact_path);
}

function deliverableDownloadLabel(kind: string): string {
  return kind === "email_draft" ? "Download draft" : "Download";
}

function deliverableKindLabel(kind: string): string {
  const labels: Record<string, string> = {
    document: "Document",
    spreadsheet: "Spreadsheet",
    presentation: "Presentation",
    email_draft: "Email draft",
  };
  return labels[kind]
    || kind.replace(/[_\s]+/g, " ").trim()
    || "Artifact";
}

function hasNoFailure(value: unknown): boolean {
  if (value === null || value === undefined || value === false || value === "") {
    return true;
  }
  if (Array.isArray(value)) return value.length === 0;
  const failure = recordValue(value);
  return failure !== null && Object.keys(failure).length === 0;
}

function isRetrievalOnlyBlockedAssignment(detail: AssignmentDetail): boolean {
  if (detail.model_planning_enabled !== false) return false;
  const assignment = detail.assignment;
  if (assignment.status !== "blocked") return false;
  const steps = assignment.steps;
  if (!Array.isArray(steps) || steps.length === 0) return false;
  if (!steps.every((step) => (
    step.status === "applied"
    && step.operation_type === "retrieve"
    && hasNoFailure(step.failure)
  ))) return false;
  const openGaps = detail.open_gaps ?? [];
  if (!Array.isArray(openGaps) || openGaps.length !== 0) return false;
  const deliverables = assignment.deliverables ?? [];
  if (!Array.isArray(deliverables) || deliverables.length !== 0) return false;
  if (!hasNoFailure(recordValue(detail)?.failure)) return false;
  if (!hasNoFailure(recordValue(assignment)?.failure)) return false;
  const progress = recordValue(assignment.progress);
  if (!progress) return false;
  const totals = [progress.total_steps, progress.required_steps]
    .filter((value) => value !== undefined);
  return progress.completed_steps === steps.length
    && totals.length > 0
    && totals.every((value) => value === steps.length);
}

const OVERVIEW_ARTIFACT_TITLE_LIMIT = 80;

function overviewArtifactDescriptor(
  deliverable: AssignmentDeliverable,
  normalizedObjective: string,
): string | null {
  const description = String(deliverable.description || "").replace(/\s+/g, " ").trim();
  const normalized = description.toLowerCase();
  const kind = String(deliverable.kind || "").replace(/[_\s]+/g, " ").trim().toLowerCase();
  const repeatsObjective = normalizedObjective && (
    normalized === normalizedObjective
    || (normalizedObjective.length >= 32 && normalized.includes(normalizedObjective))
  );
  if (!description || repeatsObjective || normalized === kind
    || normalized === deliverableKindLabel(deliverable.kind).toLowerCase()) {
    return null;
  }
  return description.length <= OVERVIEW_ARTIFACT_TITLE_LIMIT
    ? description
    : `${description.slice(0, OVERVIEW_ARTIFACT_TITLE_LIMIT - 1).trimEnd()}…`;
}

type OverviewArtifactAction = {
  deliverable: AssignmentDeliverable;
  kindLabel: string;
  downloadLabel: string;
  descriptor: string | null;
  rowFallbackLabel: string | null;
  accessibleDownloadLabel: string;
};

function buildOverviewArtifactActions(
  deliverables: AssignmentDeliverable[],
  objective: string,
): OverviewArtifactAction[] {
  const normalizedObjective = objective.replace(/\s+/g, " ").trim().toLowerCase();
  const kindCounts = new Map<string, number>();
  const descriptorCounts = new Map<string, number>();
  const actionCounts = new Map<string, number>();
  const rows = deliverables.map((deliverable) => {
    const kindLabel = deliverableKindLabel(deliverable.kind);
    const kindKey = kindLabel.toLowerCase();
    const descriptor = overviewArtifactDescriptor(deliverable, normalizedObjective);
    const downloadLabel = deliverableDownloadLabel(deliverable.kind);
    const ordinal = (kindCounts.get(kindKey) || 0) + 1;
    kindCounts.set(kindKey, ordinal);
    actionCounts.set(downloadLabel, (actionCounts.get(downloadLabel) || 0) + 1);
    if (descriptor) {
      const key = `${kindKey}^@${descriptor.toLowerCase()}`;
      descriptorCounts.set(key, (descriptorCounts.get(key) || 0) + 1);
    }
    return { deliverable, kindLabel, kindKey, descriptor, downloadLabel, ordinal };
  });
  const labelCounts = new Map<string, number>();
  const actions: OverviewArtifactAction[] = rows.map((row) => {
    const descriptor = row.descriptor
      && descriptorCounts.get(`${row.kindKey}^@${row.descriptor.toLowerCase()}`) === 1
      ? row.descriptor
      : null;
    const rowFallbackLabel = !descriptor && (kindCounts.get(row.kindKey) || 0) > 1
      ? `${row.kindLabel} ${row.ordinal}`
      : null;
    const reference = descriptor || rowFallbackLabel || row.kindLabel;
    const downloadLabel = row.downloadLabel;
    const accessibleDownloadLabel = (actionCounts.get(downloadLabel) || 0) > 1
      ? `${downloadLabel} ${reference}`
      : downloadLabel;
    const labelKey = accessibleDownloadLabel.toLowerCase();
    labelCounts.set(labelKey, (labelCounts.get(labelKey) || 0) + 1);
    return {
      deliverable: row.deliverable,
      kindLabel: row.kindLabel,
      downloadLabel,
      descriptor,
      rowFallbackLabel,
      accessibleDownloadLabel,
    };
  });
  const usedLabels = new Set(labelCounts.keys());
  const labelOrdinals = new Map<string, number>();
  for (const action of actions) {
    const key = action.accessibleDownloadLabel.toLowerCase();
    if ((labelCounts.get(key) || 0) < 2) continue;
    let ordinal = (labelOrdinals.get(key) || 0) + 1;
    let label = `${action.accessibleDownloadLabel} ${ordinal}`;
    while (usedLabels.has(label.toLowerCase())) {
      label = `${action.accessibleDownloadLabel} ${++ordinal}`;
    }
    labelOrdinals.set(key, ordinal);
    usedLabels.add(label.toLowerCase());
    action.accessibleDownloadLabel = label;
  }
  return actions;
}

function EvidenceField({
  label,
  value,
  large = false,
}: {
  label: string;
  value: string | number;
  large?: boolean;
}) {
  const textSize = large ? "text-sm" : "text-xs";
  return (
    <>
      <dt className={`min-w-0 ${textSize} text-muted-foreground`}>{label}</dt>
      <dd className={`min-w-0 max-w-full select-all break-all font-mono ${textSize} text-foreground [overflow-wrap:anywhere]`}>
        {value}
      </dd>
    </>
  );
}

function isNonblankFormulaProof(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isCompleteReviewedFreight(
  value: unknown,
): value is NonNullable<AssignmentStep["reviewed_freight"]> {
  const freight = recordValue(value);
  if (!freight) return false;
  return [
    freight.amount,
    freight.currency,
    freight.lesson_id,
    freight.lesson_revision,
    freight.source_step_id,
    freight.resource_id,
    freight.workbook_revision,
  ].every((entry) => typeof entry === "string" && entry.trim() !== "");
}

function hasCurrentAppliedReviewedFreight(detail: AssignmentDetail): boolean {
  return detail.assignment.steps.some((step) => (
    step.status === "applied"
    && step.historical_result !== true
    && isCompleteReviewedFreight(step.reviewed_freight)
  ));
}

function isDisplayedResultStep(step: AssignmentStep): boolean {
  return step.status === "applied"
    && Boolean(
      step.result_value
      || step.formula_proof
      || step.reviewed_quantity
      || step.manual_freight
      || step.public_search_evidence
    );
}

function verifiedAggregateResult(detail: AssignmentDetail): string | null {
  if (detail.assignment.status !== "completed") return null;
  const steps = detail.assignment.steps.filter((step) =>
    step.status === "applied"
    && step.historical_result !== true
    && Boolean(step.aggregate_proof));
  if (steps.length !== 1) return null;
  const raw = steps[0].result_value;
  const value = typeof raw === "number" && Number.isSafeInteger(raw) ? String(raw)
    : typeof raw === "string" && /^-?\d+(?:\.\d+)?$/.test(raw.trim()) ? raw.trim()
    : null;
  if (!value) return null;
  const unit = textValue(steps[0].result_unit);
  if (value.length > 64 || (unit && unit.length > 32)) return null;
  return unit ? `${value} ${unit}` : value;
}

function hasCurrentDisplayedFreightLessonReceipt(
  detail: AssignmentDetail,
): boolean {
  return detail.assignment.steps.some((step) => (
    isDisplayedResultStep(step)
    && step.historical_result !== true
    && isCompleteReviewedFreight(step.reviewed_freight)
  ));
}

function validQuoteReviewLines(step: AssignmentStep): string[] | null {
  if (
    step.status !== "applied"
    || step.adapter !== "quote.calculate"
    || step.historical_result === true
  ) {
    return null;
  }
  const lines = step.quote_review_lines;
  if (!Array.isArray(lines) || lines.length === 0) return null;
  if (!lines.every((line) => typeof line === "string" && line.trim() !== "")) {
    return null;
  }
  return lines;
}

type QuoteReviewTableRow = {
  label: string;
  amount: string;
};

type QuoteReviewEntry =
  | { kind: "table"; rows: QuoteReviewTableRow[] }
  | { kind: "prose"; text: string };

function splitQuoteReviewPipeRow(line: string): string[] | null {
  const trimmed = line.trim();
  if (!trimmed.startsWith("|") || !trimmed.endsWith("|")) return null;
  return trimmed.slice(1, -1).split("|").map((cell) => cell.trim());
}

function parseQuoteReviewTable(block: string[]): QuoteReviewTableRow[] | null {
  if (block.length < 3) return null;
  const header = splitQuoteReviewPipeRow(block[0]);
  if (
    !header
    || header.length !== 2
    || header[0].toLowerCase() !== "summary"
    || header[1].toLowerCase() !== "amount"
  ) {
    return null;
  }
  const separator = splitQuoteReviewPipeRow(block[1]);
  if (
    !separator
    || separator.length !== 2
    || !separator.every((cell) => /^:?-{1,}:?$/.test(cell))
  ) {
    return null;
  }
  const rows: QuoteReviewTableRow[] = [];
  for (const line of block.slice(2)) {
    const cells = splitQuoteReviewPipeRow(line);
    if (!cells || cells.length !== 2 || !cells[0] || !cells[1]) return null;
    rows.push({ label: cells[0], amount: cells[1] });
  }
  return rows.length > 0 ? rows : null;
}

function parseQuoteReviewEntries(lines: string[]): {
  entries: QuoteReviewEntry[];
  hasPipeLine: boolean;
} {
  const entries: QuoteReviewEntry[] = [];
  let hasPipeLine = false;
  let index = 0;
  while (index < lines.length) {
    if (!lines[index].includes("|")) {
      entries.push({ kind: "prose", text: lines[index] });
      index += 1;
      continue;
    }
    hasPipeLine = true;
    const start = index;
    while (index < lines.length && lines[index].includes("|")) index += 1;
    const rows = parseQuoteReviewTable(lines.slice(start, index));
    if (rows) entries.push({ kind: "table", rows });
  }
  return { entries, hasPipeLine };
}

function isQuoteReviewTotalLabel(label: string): boolean {
  return /(?:^|\s)total$/i.test(label.trim());
}

function isRawQuoteTotalMeasure(value: unknown): boolean {
  return typeof value === "string" && value.toLowerCase().includes("quote_total");
}

function QuoteMathReview({ step }: { step: AssignmentStep }) {
  const lines = validQuoteReviewLines(step);
  if (!lines) return null;
  const { entries, hasPipeLine } = parseQuoteReviewEntries(lines);
  if (entries.length === 0) return null;
  return (
    <details
      className="mt-2 max-w-[40rem] rounded-md border border-border bg-card p-2 text-base leading-6 text-foreground"
      data-testid={`assignment-result-quote-review-${step.step_id}`}
    >
      <summary className="list-item min-h-[44px] cursor-pointer rounded-sm py-2.5 font-semibold text-base leading-6 text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2 focus-visible:ring-offset-card dark:focus-visible:ring-indigo-300">
        Check quote math
      </summary>
      {hasPipeLine ? (
        <div className="mt-1 min-w-0 max-w-[40rem] space-y-1 text-base leading-6 text-foreground">
          {entries.map((entry, index) => {
            if (entry.kind === "prose") {
              return (
                <p
                  key={`prose-${index}`}
                  className="break-words [overflow-wrap:anywhere]"
                >
                  {entry.text}
                </p>
              );
            }
            return (
              <dl
                key={`table-${index}`}
                className="min-w-0 max-w-[40rem] space-y-1 text-base leading-6 text-foreground"
                data-testid={`assignment-result-quote-review-table-${step.step_id}`}
              >
                {entry.rows.map((row, rowIndex) => {
                  const isTotal = isQuoteReviewTotalLabel(row.label);
                  return (
                    <div
                      key={`${row.label}-${rowIndex}`}
                      className={`grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(100%,7em),1fr))] gap-x-2 ${
                        isTotal ? "border-t border-border pt-1.5 font-semibold" : ""
                      }`}
                    >
                      <dt className={`min-w-0 text-muted-foreground${isTotal ? " font-semibold" : ""}`}>
                        {row.label}
                      </dt>
                      <dd className={`min-w-0 text-right tabular-nums${isTotal ? " font-semibold" : ""}`}>
                        {row.amount}
                      </dd>
                    </div>
                  );
                })}
              </dl>
            );
          })}
        </div>
      ) : (
        <ul className="mt-1 min-w-0 max-w-[40rem] list-disc space-y-1 pl-5 text-base leading-6 text-foreground">
          {lines.map((line, index) => (
            <li key={index} className="break-words [overflow-wrap:anywhere]">
              {line}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function SourceFormulaEvidence({
  steps,
  sourceStepId,
  workbookRevision,
  freightCell,
  large = false,
  containerClassName,
}: {
  steps: AssignmentStep[];
  sourceStepId?: unknown;
  workbookRevision?: unknown;
  freightCell?: unknown;
  large?: boolean;
  containerClassName?: string;
}) {
  if (
    !isNonblankFormulaProof(sourceStepId) ||
    !isNonblankFormulaProof(workbookRevision)
  ) return null;
  if (freightCell !== undefined && !isNonblankFormulaProof(freightCell)) {
    return null;
  }
  const matches = steps.filter((step) => step.step_id === sourceStepId);
  if (matches.length !== 1) return null;
  const step = matches[0];
  if (
    step.status !== "applied" ||
    step.historical_result ||
    (step.adapter !== "workbook.read" && step.adapter !== "dataset.read")
  ) return null;
  const proof = step.formula_proof;
  if (
    !proof ||
    proof.workbook_revision !== workbookRevision ||
    !isNonblankFormulaProof(proof.cell) ||
    !isNonblankFormulaProof(proof.formula) ||
    !isNonblankFormulaProof(proof.computation) ||
    !isNonblankFormulaProof(proof.workbook_revision)
  ) return null;
  if (freightCell !== undefined && proof.cell !== freightCell) return null;
  const fields = (
    <>
      <EvidenceField large={large} label="Source cell" value={proof.cell} />
      <EvidenceField large={large} label="Workbook formula" value={proof.formula} />
      <EvidenceField large={large} label="Calculated value" value={proof.computation} />
    </>
  );
  if (!containerClassName) return fields;
  return (
    <dl
      className={containerClassName}
      data-testid="assignment-overlap-source-proof"
    >
      {fields}
    </dl>
  );
}

function FreightGuidanceAudit({
  stepId,
  freight,
  steps = [],
}: {
  stepId: string;
  freight?: AssignmentStep["reviewed_freight"];
  steps?: AssignmentStep[];
}) {
  if (!isCompleteReviewedFreight(freight)) return null;
  const optionalText = (value: unknown): string | null => {
    if (typeof value === "string") return value.trim() ? value : null;
    if (typeof value === "number" && Number.isFinite(value)) return String(value);
    return null;
  };
  const decision = optionalText(freight.decision);
  const actor = optionalText(freight.actor);
  const questionId = optionalText(freight.question_id);
  const priceCell = optionalText(freight.price_cell);
  const freightCell = optionalText(freight.freight_cell);
  const originalAmount = optionalText(freight.original_amount);
  const amountAdded = optionalText(freight.amount_added);
  return (
    <details
      className="ml-0 mt-1 block min-w-0 max-w-full text-sm leading-6 text-muted-foreground"
      data-testid={`assignment-freight-guidance-${stepId}`}
      aria-label="Applied freight guidance"
    >
      <summary className="min-h-[32px] cursor-pointer break-words py-0.5 font-medium [overflow-wrap:anywhere]">
        Applied freight guidance ·{" "}
        <span className="font-mono text-foreground">{freight.amount} {freight.currency}</span>
        {freight.freight_status === "estimate" && (
          <>{" "}· Estimated freight</>
        )}
        {amountAdded !== null && (
          <>{" "}· Extra charged{" "}
            <span className="font-mono text-foreground">{amountAdded} {freight.currency}</span>
          </>
        )}
      </summary>
      <dl className="mt-1 grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-[auto,minmax(0,1fr)]">
        {decision ? <EvidenceField label="Decision" value={decision} /> : null}
        {actor ? <EvidenceField label="Actor" value={actor} /> : null}
        {questionId ? (
          <EvidenceField label="Question" value={questionId} />
        ) : null}
        {priceCell ? (
          <EvidenceField label="Price cell" value={priceCell} />
        ) : null}
        {freightCell ? (
          <EvidenceField label="Freight cell" value={freightCell} />
        ) : null}
        {originalAmount ? (
          <EvidenceField label="Original amount" value={originalAmount} />
        ) : null}
        {amountAdded !== null ? (
          <EvidenceField label="Extra charged" value={amountAdded} />
        ) : null}
        <EvidenceField label="Lesson"
          value={`${freight.lesson_id} · revision ${freight.lesson_revision}`} />
        <EvidenceField label="Workbook revision" value={freight.workbook_revision} />
        <SourceFormulaEvidence
          steps={steps}
          sourceStepId={freight.source_step_id}
          workbookRevision={freight.workbook_revision}
        />
      </dl>
    </details>
  );
}

function ManualFreightAudit({
  stepId,
  freight,
  steps = [],
}: {
  stepId: string;
  freight?: AssignmentStep["manual_freight"];
  steps?: AssignmentStep[];
}) {
  if (!freight || freight.manual !== true) return null;
  const required = [
    freight.amount,
    freight.currency,
    freight.source_step_id,
    freight.resource_id,
    freight.workbook_revision,
    freight.actor,
    freight.question_id,
    freight.price_cell,
    freight.freight_cell,
    freight.original_amount,
    freight.amount_added,
  ];
  if (required.some((value) => typeof value !== "string" || !value.trim())) {
    return null;
  }
  if (freight.decision !== "included" && freight.decision !== "separate") {
    return null;
  }
  return (
    <div
      className="block min-w-0 max-w-full text-sm text-muted-foreground"
      data-testid={`assignment-manual-freight-history-${stepId}`}
    >
      <details
        className="ml-1 mt-0.5 block min-w-0 max-w-full text-sm text-muted-foreground"
        data-testid={`assignment-manual-freight-${stepId}`}
        aria-label="Manual freight decision history"
      >
        <summary className="min-h-[24px] cursor-pointer break-words py-0.5 text-sm font-medium [overflow-wrap:anywhere]">
          Manual freight decision history ·{" "}
          <span className="font-mono">
            {freight.amount} {freight.currency}
          </span>
          {" "}· Added{" "}
          <span className="font-mono">
            {freight.amount_added} {freight.currency}
          </span>
        </summary>
        <dl className="mt-0.5 grid min-w-0 max-w-full grid-cols-1 gap-x-2 gap-y-0.5 text-sm sm:grid-cols-[auto,minmax(0,1fr)]">
          <EvidenceField large label="Decision" value={freight.decision} />
          <EvidenceField large label="Entered amount" value={freight.original_amount} />
          <EvidenceField large label="Amount added" value={freight.amount_added} />
          <EvidenceField large label="Currency" value={freight.currency} />
          <EvidenceField large label="Actor" value={freight.actor} />
          <EvidenceField large label="Question" value={freight.question_id} />
          <EvidenceField large label="Price cell" value={freight.price_cell} />
          <EvidenceField large label="Freight cell" value={freight.freight_cell} />
          <EvidenceField large label="Source step" value={freight.source_step_id} />
          <EvidenceField large label="Resource" value={freight.resource_id} />
          <EvidenceField
            large
            label="Workbook revision"
            value={freight.workbook_revision}
          />
          <SourceFormulaEvidence
            large
            steps={steps}
            sourceStepId={freight.source_step_id}
            workbookRevision={freight.workbook_revision}
          />
        </dl>
      </details>
    </div>
  );
}

function QuantityGuidanceAudit({
  stepId,
  quantity,
  steps = [],
}: {
  stepId: string;
  quantity?: AssignmentStep["reviewed_quantity"];
  steps?: AssignmentStep[];
}) {
  if (!quantity) return null;
  const auditText = (value: unknown): string | null =>
    typeof value === "number" && Number.isFinite(value)
      ? String(value)
      : textValue(value);
  const amount = auditText(quantity.quantity)
    || auditText(quantity.output_quantity)
    || auditText(quantity.amount);
  const unit = auditText(quantity.unit) || auditText(quantity.output_unit);
  const lessonId = auditText(quantity.lesson_id);
  const lessonRevision = quantity.lesson_revision === undefined
    || quantity.lesson_revision === null
    ? null
    : String(quantity.lesson_revision).trim() || null;
  const workbookRevision = auditText(quantity.workbook_revision);
  const sourceStepId = auditText(quantity.source_step_id);
  const resourceId = auditText(quantity.resource_id);
  const outputRole = auditText(quantity.output_role);
  if (!amount && !unit && !lessonId && !workbookRevision) return null;
  const amountText = [amount, unit].filter(Boolean).join(" ");
  return (
    <details
      className="ml-0 mt-1 block min-w-0 max-w-full text-sm leading-6 text-muted-foreground"
      data-testid={`assignment-quantity-guidance-${stepId}`}
      aria-label="Reviewed inventory quantity audit for mentor review"
    >
      <summary
        className="min-h-[32px] cursor-pointer break-words py-0.5 font-medium [overflow-wrap:anywhere]"
        data-testid={`assignment-reviewed-quantity-${stepId}`}
      >
        Reviewed quantity guidance · Inventory replenishment (mentor review) ·{" "}
        <span className="font-mono text-foreground">{amountText || "recorded"}</span>
      </summary>
      <dl className="mt-1 grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-[auto,minmax(0,1fr)]">
        {amount ? (
          <EvidenceField label="Quantity" value={amount} />
        ) : null}
        {unit ? (
          <EvidenceField label="Output unit" value={unit} />
        ) : null}
        {lessonId ? (
          <EvidenceField label="Lesson"
            value={lessonRevision
              ? `${lessonId} · revision ${lessonRevision}`
              : lessonId} />
        ) : null}
        {workbookRevision ? (
          <EvidenceField label="Workbook revision" value={workbookRevision} />
        ) : null}
        {sourceStepId ? (
          <EvidenceField label="Source step" value={sourceStepId} />
        ) : null}
        {resourceId ? (
          <EvidenceField label="Resource" value={resourceId} />
        ) : null}
        {outputRole ? (
          <EvidenceField label="Output role" value={outputRole} />
        ) : null}
        <SourceFormulaEvidence
          steps={steps}
          sourceStepId={sourceStepId}
          workbookRevision={workbookRevision}
        />
      </dl>
      <p className="mt-0.5">
        Calculation only; no external effect.
      </p>
    </details>
  );
}

const REVIEW_DECISION_LABELS = new Map([
  ["accept", "Accepted"],
  ["reject", "Rejected"],
  ["accept_failure", "Failure accepted"],
  ["charge_outside_po", "Separate charge outside purchase order"],
]);

function RecordedReview({
  disposition,
  operationId,
}: {
  disposition: AssignmentDisposition;
  operationId: string;
}) {
  return (
    <div
      className="mt-2 break-words rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm leading-6 text-slate-800 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
      data-testid={`assignment-read-disposition-${operationId}`}
    >
      <p className="font-semibold">
        Review recorded · Decision: {REVIEW_DECISION_LABELS.get(disposition.decision) ?? disposition.decision}
      </p>
      <p className="mt-1 whitespace-pre-wrap">{disposition.note}</p>
      {disposition.reviewer_id || disposition.at ? (
        <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">
          {disposition.reviewer_id && (
            <>Reviewer: <span>{disposition.reviewer_id}</span></>
          )}
          {disposition.reviewer_id && disposition.at && " · "}
          {disposition.at && (
            <>Time: <time dateTime={disposition.at}>{disposition.at}</time></>
          )}
        </p>
      ) : null}
    </div>
  );
}


const MODEL_REVIEW_STATE_LABELS: Record<ModelReviewState, string> = {
  reported: "Provider reported",
  unconfirmed: "Model identity unconfirmed",
  rejected: "No response accepted",
};

const MODEL_REVIEW_STAGE_LABELS: Record<string, string> = {
  employee_proposal: "Employee proposal",
  employee_adaptation: "Employee adaptation",
};

function isModelReviewState(value: unknown): value is ModelReviewState {
  return value === "reported" || value === "unconfirmed" || value === "rejected";
}

function isModelReviewText(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function modelReviewRecords(value: unknown): ModelReviewRecord[] {
  if (!Array.isArray(value)) return [];
  return value.filter((row): row is ModelReviewRecord => {
    if (!row || typeof row !== "object" || Array.isArray(row)) return false;
    const record = row as Record<string, unknown>;
    return (
      isModelReviewState(record.state) &&
      isModelReviewText(record.stage) &&
      isModelReviewText(record.profile) &&
      isModelReviewText(record.version) &&
      isModelReviewText(record.provider) &&
      isModelReviewText(record.model) &&
      isModelReviewText(record.attempt_id) &&
      isModelReviewText(record.generation_id)
    );
  });
}

function ReviewEvidence({ detail }: { detail: AssignmentDetail }) {
  const assignment = detail.assignment;
  const runId = textValue(detail.run_id);
  const teachingRevision = textValue(assignment.teaching_revision);
  const teachingFingerprint = textValue(assignment.teaching_fingerprint);
  const lessons = reviewLessons(assignment.effective_lesson_ids);
  const hasFreightLessonReceipt =
    hasCurrentDisplayedFreightLessonReceipt(detail);
  const sources = reviewSources(assignment.sources);
  const deliverables = reviewDeliverables(assignment.deliverables);
  const modelDecisions = modelReviewRecords(detail.model_review);

  return (
    <details
      className="rounded-lg border bg-white p-3 text-sm leading-6 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
      data-testid="assignment-review-evidence"
    >
      <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold">Review evidence</summary>
      <div className="mt-2 space-y-4">
        <dl className="grid grid-cols-1 gap-x-2 gap-y-1 sm:grid-cols-[auto,minmax(0,1fr)]">
          <EvidenceField label="Run ID" value={runId || "Not recorded"} />
          <EvidenceField
            label="Teaching revision"
            value={teachingRevision || "Not recorded"}
          />
          <EvidenceField
            label="Teaching fingerprint"
            value={teachingFingerprint || "Not recorded"}
          />
        </dl>

        {modelDecisions.length > 0 ? (
          <div>
            <p className="font-medium">Recorded model decisions</p>
            <ul className="mt-1 space-y-1">
              {modelDecisions.map((record, index) => {
                const stage = textValue(record.stage) ?? "";
                const profile = textValue(record.profile);
                const version = textValue(record.version);
                const attemptId = textValue(record.attempt_id);
                const generationId = textValue(record.generation_id);
                const provider = record.state === "reported"
                  ? textValue(record.provider)
                  : "";
                const model = record.state === "reported"
                  ? textValue(record.model)
                  : "";
                const stageLabel = Object.prototype.hasOwnProperty.call(
                  MODEL_REVIEW_STAGE_LABELS,
                  stage,
                )
                  ? MODEL_REVIEW_STAGE_LABELS[stage]
                  : stage || "Stage not recorded";
                return (
                  <li
                    key={`${stage}-${attemptId}-${generationId}-${index}`}
                    className="break-words [overflow-wrap:anywhere]"
                  >
                    <span className="font-medium">{stageLabel}</span>
                    <span>
                      {` · Profile ${profile || "Not recorded"}`}
                      {` · Version ${version || "Not recorded"}`}
                    </span>
                    {attemptId ? <span>{` · Attempt ${attemptId}`}</span> : null}
                    {generationId ? (
                      <span>{` · Generation ${generationId}`}</span>
                    ) : null}
                    <span>{` · ${MODEL_REVIEW_STATE_LABELS[record.state]}`}</span>
                    {record.state === "reported" ? (
                      <span>
                        {` · Provider ${provider || "Not recorded"}`}
                        {` · Model ${model || "Not recorded"}`}
                      </span>
                    ) : null}
                    {record.state === "reported" && attemptId && generationId && runId ? (
                      <ModelDecisionReview
                        key={`${runId}:${attemptId}:${generationId}`}
                        runId={runId}
                        attemptId={attemptId}
                        generationId={generationId}
                      />
                    ) : null}
                  </li>
                );
              })}
            </ul>
            <p>Model responses do not establish task success.</p>
          </div>
        ) : null}

        <div>
          <p className="font-medium">Run-level effective lessons</p>
          {lessons.length ? (
            <ul className="space-y-0.5">
              {lessons.map((lesson) => (
                <li
                  key={`${lesson.id}:${lesson.revision}`}
                  className="select-all break-all font-mono"
                >
                  {lesson.id} · revision {lesson.revision}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">
              No run-level effective lessons recorded.
            </p>
          )}
          {hasFreightLessonReceipt ? (
            <p className="text-muted-foreground">
              See Applied freight guidance for quote-specific lesson evidence.
            </p>
          ) : null}
        </div>

        <div>
          <p className="font-medium">Sources</p>
          {sources.length ? (
            <ul className="space-y-1">
              {sources.map((source, index) => (
                <li
                  key={`${source.kind || "source"}:${index}`}
                  className="rounded-md bg-slate-50 p-2 text-slate-900 dark:bg-slate-950/60 dark:text-slate-100"
                >
                  <dl className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-[auto,minmax(0,1fr)]">
                    {source.kind ? (
                      <EvidenceField label="Kind" value={source.kind} />
                    ) : null}
                    {source.originalFileName ? (
                      <EvidenceField
                        label="Original file"
                        value={source.originalFileName}
                      />
                    ) : null}
                    {source.datasetName ? (
                      <EvidenceField
                        label="Dataset"
                        value={source.datasetName}
                      />
                    ) : null}
                    {source.sheet ? (
                      <EvidenceField label="Sheet" value={source.sheet} />
                    ) : null}
                    {source.sourceReference ? (
                      <EvidenceField
                        label="Source reference"
                        value={source.sourceReference}
                      />
                    ) : null}
                    {source.sourceVersion ? (
                      <EvidenceField
                        label="Source version"
                        value={source.sourceVersion}
                      />
                    ) : null}
                    {source.rowCount !== null ? (
                      <EvidenceField
                        label="Rows"
                        value={source.rowCount}
                      />
                    ) : null}
                  </dl>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">No sources recorded.</p>
          )}
        </div>

        <div>
          <p className="font-medium">Artifacts</p>
          {deliverables.length ? (
            <ul className="space-y-1">
              {deliverables.map((deliverable) => (
                <li
                  key={deliverable.id}
                  className="space-y-1 rounded-md bg-slate-50 p-2 text-slate-900 dark:bg-slate-950/60 dark:text-slate-100"
                >
                  <dl className="grid grid-cols-1 gap-y-1">
                    <EvidenceField label="ID" value={deliverable.id} />
                    <EvidenceField
                      label="Artifact revision"
                      value={deliverable.artifactRevision || "Not recorded"}
                    />
                    <EvidenceField
                      label="Recorded SHA-256"
                      value={deliverable.sha256 || "Not recorded"}
                    />
                  </dl>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">
              No non-email artifacts recorded.
            </p>
          )}
        </div>
      </div>
    </details>
  );
}

function formulaGuidanceNotice(result: Record<string, any> | null | undefined) {
  const followThrough = result?.follow_through;
  let notice = "Formula guidance saved.";
  if (followThrough?.status === "refused") {
    notice = "Formula guidance saved. Atom could not apply it to this quote. Freight still needs review. Check the lesson scope and approved currency.";
  } else if (followThrough?.status === "resolved") {
    notice = "Formula guidance saved and applied to freight. Check the assignment status and any remaining questions.";
  }
  if (result?.continuation_error || followThrough?.continuation_error) {
    notice += " Atom could not continue. Check the assignment before continuing. No automatic retry is scheduled by this form.";
  }
  return notice;
}

function formulaFollowthroughConflictNotice(): string {
  return "Formula guidance saved. The assignment changed before it could be "
    + "applied to this quote; the quote still needs review. Check the "
    + "refreshed next question. No automatic retry was sent.";
}

function localA1Cell(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cell = value.trim();
  const match = /^([A-Z]{1,3})([1-9]\d*)$/.exec(cell);
  if (!match) return null;
  let column = 0;
  for (const character of match[1]) {
    column = column * 26 + character.charCodeAt(0) - 64;
  }
  const row = Number(match[2]);
  if (
    column < 1
    || column > 16384
    || !Number.isSafeInteger(row)
    || row > EXCEL_MAX_ROW
  ) {
    return null;
  }
  return cell;
}

function eligibleLocalA1Cells(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const cells: string[] = [];
  for (const entry of value) {
    const cell = localA1Cell(entry);
    if (!cell || seen.has(cell)) continue;
    seen.add(cell);
    cells.push(cell);
  }
  return cells;
}

function quoteFreightEligiblePriceCells(
  gap: unknown,
  formulaProof: unknown,
): string[] {
  const candidate = recordValue(gap);
  if (candidate) {
    if (candidate.concept === "quote_freight") {
      const inputs = recordValue(candidate.inputs);
      const proof = recordValue(inputs?.proof) || recordValue(candidate.proof);
      if (
        proof &&
        Object.prototype.hasOwnProperty.call(proof, "eligible_price_cells")
      ) {
        return eligibleLocalA1Cells(proof.eligible_price_cells);
      }
    } else if (textValue(candidate.concept)) {
      return [];
    }
  }
  const proof = recordValue(formulaProof);
  if (proof) {
    if (Object.prototype.hasOwnProperty.call(proof, "eligible_price_cells")) {
      return eligibleLocalA1Cells(proof.eligible_price_cells);
    }
    const nested = recordValue(proof.proof);
    if (nested) return eligibleLocalA1Cells(nested.eligible_price_cells);
  }
  return [];
}

function FormulaGuidanceControl({
  step, taskVersion, canReview, completed, onSubmit, focusable = false,
  eligiblePriceCells = [],
}: {
  step: AssignmentStep;
  taskVersion: number;
  canReview?: boolean;
  completed?: boolean;
  focusable?: boolean;
  eligiblePriceCells?: string[];
  onSubmit: (
    payload: Parameters<typeof approveFormulaGuidance>[1]
  ) => Promise<unknown>;
}) {
  const formula = step.formula_proof;
  const inputs = (formula?.dependencies || []).filter(
    (dependency) => dependency.role === "input" && Boolean(dependency.cell)
  );
  const prefillCell = inputs.length === 1 ? inputs[0].cell : "";
  const [draft, setDraft] = useState(() => ({
    task: "",
    category: "",
    measurement_cell: prefillCell,
    unit: "",
    maximum: "",
    output_currency: "",
    output_unit: "",
    output_role: "freight_amount",
  }));
  const [labelFreightEstimate, setLabelFreightEstimate] = useState(false);
  const [priceCell, setPriceCell] = useState("");
  const [priceTreatment, setPriceTreatment] = useState<
    "" | "included" | "separate"
  >("");
  const [submitting, setSubmitting] = useState(false);
  const [editingOpen, setEditingOpen] = useState(true);
  const evidenceKey = JSON.stringify([
    formula?.cell,
    formula?.formula,
    formula?.computation,
    formula?.workbook_revision,
    formula?.cached_value,
    formula?.dependencies || [],
    formula?.selected_for_question_id || "",
    eligiblePriceCells,
  ]);
  const scopeKey = JSON.stringify([
    draft.task,
    draft.category,
    draft.measurement_cell,
    draft.unit,
    draft.maximum,
    draft.output_role,
    draft.output_currency,
    draft.output_unit,
  ]);
  useEffect(() => {
    setDraft((current) => ({ ...current, measurement_cell: prefillCell }));
  }, [prefillCell]);
  useEffect(() => {
    setPriceCell("");
    setPriceTreatment("");
  }, [evidenceKey, scopeKey]);
  if (!formula || step.historical_result || canReview !== true) return null;
  const update = (key: keyof typeof draft, value: string) =>
    setDraft((current) => ({ ...current, [key]: value }));
  const replenishmentQuantity =
    draft.output_role === "replenishment_quantity";
  const selectedPriceCell = eligiblePriceCells.includes(priceCell)
    ? priceCell
    : "";
  const selectedPriceTreatment =
    priceTreatment === "included" || priceTreatment === "separate"
      ? priceTreatment
      : null;
  const normalizedTask = draft.task.trim().toLowerCase();
  const priceChoiceApplies =
    normalizedTask === "quote"
    && draft.output_role === "freight_amount"
    && eligiblePriceCells.length > 0;
  const priceChoiceStarted = priceCell !== "" || priceTreatment !== "";
  const priceChoiceComplete = priceChoiceApplies
    && Boolean(selectedPriceCell && selectedPriceTreatment);
  const priceChoicePartial = priceChoiceApplies
    && priceChoiceStarted
    && !priceChoiceComplete;
  const priceChoiceValid = !priceChoicePartial
    && (!priceChoiceApplies || !priceChoiceStarted || priceChoiceComplete);
  const priceTreatmentPayload =
    priceChoiceComplete && selectedPriceCell && selectedPriceTreatment
      ? {
          price_cell: selectedPriceCell,
          price_treatment: selectedPriceTreatment,
        }
      : null;
  const complete =
    Boolean(draft.task.trim())
    && Boolean(draft.category.trim())
    && Boolean(draft.measurement_cell.trim())
    && Boolean(draft.unit.trim())
    && Boolean(draft.maximum.trim())
    && (replenishmentQuantity
      ? Boolean(draft.output_unit.trim())
      : Boolean(draft.output_currency.trim()));
  const trimmedMaximum = draft.maximum.trim();
  const maximumIsValid =
    /^\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(trimmedMaximum)
    && Number.isFinite(Number(trimmedMaximum))
    && Number(trimmedMaximum) > 0;
  const scopePreview =
    complete && maximumIsValid
      ? replenishmentQuantity
        ? `${draft.category.trim()} ${draft.task.trim()} · Under ${trimmedMaximum} ${draft.unit.trim()} · Replenishment quantity in ${draft.output_unit.trim()}`
        : `${draft.category.trim()} ${draft.task.trim()} · Under ${trimmedMaximum} ${draft.unit.trim()} · Freight ${labelFreightEstimate ? "estimate" : "amount"} in ${draft.output_currency.trim()}`
      : null;
  const fields: Array<[keyof typeof draft, string, string]> = [
    ["task", "Task label", "task"],
    ["category", "Item category", "category"],
    ["measurement_cell", "Measurement cell", "cell"],
    ["unit", "Measurement unit", "unit"],
    ["maximum", "Exclusive maximum", "maximum"],
  ];
  if (replenishmentQuantity) {
    fields.push(["output_unit", "Output unit", "output-unit"]);
  } else {
    fields.push(["output_currency", "Output currency", "currency"]);
  }
  const id = step.step_id;
  const submit = async () => {
    if (!complete || !priceChoiceValid || submitting) return;
    setSubmitting(true);
    try {
      const base = {
        source_step_id: id,
        task: draft.task,
        category: draft.category,
        measurement_cell: draft.measurement_cell,
        unit: draft.unit,
        maximum: draft.maximum,
        expected_task_version: taskVersion,
      };
      const payload: Parameters<typeof approveFormulaGuidance>[1] =
        replenishmentQuantity
          ? {
              ...base,
              output_role: "replenishment_quantity",
              output_unit: draft.output_unit,
            }
          : {
              ...base,
              output_role: "freight_amount",
              output_currency: draft.output_currency,
              ...(labelFreightEstimate ? { freight_status: "estimate" as const } : {}),
              ...(priceTreatmentPayload || {}),
            };
      await onSubmit(payload);
    } finally {
      setSubmitting(false);
    }
  };
  const fieldClass =
    "w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-400 dark:focus:border-indigo-400";
  const labelClass =
    "mb-1 block text-sm font-semibold leading-5 text-indigo-950 dark:text-indigo-100";
  const estimateHelpId = `formula-guidance-${id}-estimate-help`;
  const priceTreatmentHelpId = `formula-guidance-${id}-price-treatment-help`;
  const priceChoiceVisible = priceChoiceApplies;
  return (
    <details
      id={focusable ? `assignment-formula-guidance-${id}` : undefined}
      tabIndex={focusable ? -1 : undefined}
      className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/80 p-4 text-base leading-6 text-indigo-950 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-50"
      data-testid={`assignment-formula-guidance-${id}`}
      aria-label="Formula guidance"
    >
      <summary className="flex min-h-[44px] cursor-pointer flex-wrap items-center gap-2 py-1 text-base font-semibold">
        <span>{completed ? "Teach formula guidance" : "Mentor formula approval"}</span>
        <span className="rounded-full border border-indigo-300 bg-white/80 px-2 py-0.5 text-xs font-semibold text-indigo-800 dark:border-indigo-600 dark:bg-slate-900 dark:text-indigo-100">
          Next mentor action
        </span>
      </summary>
      <div className="mt-3 space-y-4">
        <div
          className="rounded-md border border-indigo-200 bg-white/85 p-3 dark:border-indigo-800 dark:bg-slate-900/70"
          data-testid="assignment-formula-evidence"
        >
          <p className="font-semibold text-indigo-950 dark:text-indigo-50">
            Approval saves this rule for matching tasks. No reply is sent.
          </p>
          <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-2 text-base leading-6 sm:grid-cols-2">
            <div className="min-w-0">
              <dt className="font-semibold text-indigo-950 dark:text-indigo-100">
                Cell
              </dt>
              <dd className="break-words font-mono text-indigo-900 dark:text-indigo-50">
                {formula.cell}
              </dd>
            </div>
            <div className="min-w-0">
              <dt className="font-semibold text-indigo-950 dark:text-indigo-100">
                Computation
              </dt>
              <dd className="whitespace-pre-wrap break-words text-indigo-900 dark:text-indigo-50">
                {formula.computation}
              </dd>
            </div>
            <div className="min-w-0 sm:col-span-2">
              <dt className="font-semibold text-indigo-950 dark:text-indigo-100">
                Formula
              </dt>
              <dd className="whitespace-pre-wrap break-words font-mono text-indigo-900 dark:text-indigo-50">
                {formula.formula}
              </dd>
            </div>
            {(formula.dependencies || [])
              .filter(
                (dependency) =>
                  dependency.role === "input" || dependency.role === "reference"
              )
              .slice(0, 2)
              .map((dependency, index) => (
                <div
                  className="min-w-0"
                  key={`${dependency.cell}-${index}`}
                >
                  <dt className="font-semibold text-indigo-950 dark:text-indigo-100">
                    <span className="capitalize">{dependency.role}</span>{" "}
                    <span className="font-mono">{dependency.cell}</span>
                  </dt>
                  <dd className="whitespace-pre-wrap break-words text-indigo-900 dark:text-indigo-50">
                    {dependency.value}
                  </dd>
                </div>
              ))}
          </dl>
        </div>
        <details
          open={editingOpen}
          onToggle={(event) => setEditingOpen(event.currentTarget.open)}
          className="rounded-md border border-indigo-200 bg-white/70 dark:border-indigo-800 dark:bg-slate-900/50"
          data-testid={`assignment-formula-guidance-edit-${id}`}
        >
          <summary className="flex min-h-[44px] cursor-pointer items-center px-3 py-1 text-base font-semibold">
            Edit scope details
          </summary>
          <div className="space-y-4 border-t border-indigo-200 p-3 dark:border-indigo-800">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {fields.map(([key, label, testId]) => {
                const inputId = `formula-guidance-${id}-${key}`;
                return (
                  <div key={key} className="min-w-0">
                    <label htmlFor={inputId} className={labelClass}>
                      {label}
                    </label>
                    <input
                      id={inputId}
                      value={draft[key]}
                      onChange={(event) => update(key, event.target.value)}
                      inputMode={key === "maximum" ? "decimal" : undefined}
                      maxLength={key === "output_currency" ? 3 : undefined}
                      className={`${fieldClass}${
                        key === "measurement_cell" ? " font-mono" : ""
                      }`}
                      aria-label={label}
                      data-testid={`assignment-formula-guidance-${testId}-${id}`}
                    />
                  </div>
                );
              })}
            </div>
            <div className="min-w-0">
              <label
                htmlFor={`formula-guidance-${id}-output_role`}
                className={labelClass}
              >
                Output role
              </label>
              <select
                id={`formula-guidance-${id}-output_role`}
                value={draft.output_role}
                onChange={(event) => update("output_role", event.target.value)}
                className={fieldClass}
                aria-label="Output role"
                data-testid={`assignment-formula-guidance-role-${id}`}
              >
                <option value="freight_amount">Freight amount</option>
                <option value="replenishment_quantity">
                  Replenishment quantity
                </option>
              </select>
            </div>
            {!replenishmentQuantity && (
              <div className="rounded-md border border-indigo-200 bg-white/70 p-3 dark:border-indigo-800 dark:bg-slate-900/50">
                <label className="flex min-h-[44px] cursor-pointer items-start gap-2 text-base leading-6">
                  <input
                    type="checkbox"
                    className="mt-1 h-4 w-4 shrink-0 accent-indigo-600"
                    checked={labelFreightEstimate}
                    onChange={(event) =>
                      setLabelFreightEstimate(event.target.checked)
                    }
                    aria-describedby={estimateHelpId}
                  />
                  <span>Label freight as an estimate in quotes and replies</span>
                </label>
                <p
                  id={estimateHelpId}
                  className="ml-6 text-sm leading-6 text-indigo-900 dark:text-indigo-100"
                  data-testid="assignment-formula-estimate-help"
                >
                  Checked shows freight as an estimate. Unchecked reports the
                  calculated measurement amount.
                </p>
              </div>
            )}
            {priceChoiceVisible && (
              <fieldset
                className="min-w-0 rounded-md border border-indigo-200 bg-white/70 p-3 dark:border-indigo-800 dark:bg-slate-900/50"
                data-testid={`assignment-formula-price-choice-${id}`}
              >
                <legend className="px-1 text-sm font-semibold leading-5 text-indigo-950 dark:text-indigo-100">
                  Freight for future matching prices (optional)
                </legend>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="min-w-0">
                    <label
                      htmlFor={`formula-guidance-${id}-price-cell`}
                      className={labelClass}
                    >
                      Price cell
                    </label>
                    <select
                      id={`formula-guidance-${id}-price-cell`}
                      value={selectedPriceCell}
                      onChange={(event) => {
                        const value = event.target.value;
                        setPriceCell(
                          eligiblePriceCells.includes(value) ? value : "",
                        );
                        if (!value) setPriceTreatment("");
                      }}
                      className={fieldClass}
                      aria-describedby={priceTreatmentHelpId}
                      data-testid={`assignment-formula-guidance-price-cell-${id}`}
                    >
                      <option value="">Ask each time (default)</option>
                      {eligiblePriceCells.map((cell) => (
                        <option key={cell} value={cell}>
                          {cell}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="min-w-0">
                    <label
                      htmlFor={`formula-guidance-${id}-price-treatment`}
                      className={labelClass}
                    >
                      Price treatment
                    </label>
                    <select
                      id={`formula-guidance-${id}-price-treatment`}
                      value={priceTreatment}
                      onChange={(event) => {
                        const value = event.target.value;
                        setPriceTreatment(
                          value === "included" || value === "separate"
                            ? value
                            : "",
                        );
                        if (!value) setPriceCell("");
                      }}
                      className={fieldClass}
                      aria-describedby={
                        priceChoicePartial
                          ? `${priceTreatmentHelpId} ${priceTreatmentHelpId}-error`
                          : priceTreatmentHelpId
                      }
                      data-testid={`assignment-formula-guidance-price-treatment-${id}`}
                    >
                      <option value="">Ask each time (default)</option>
                      <option value="included">Included</option>
                      <option value="separate">Separate</option>
                    </select>
                  </div>
                </div>
                <p
                  id={priceTreatmentHelpId}
                  className="mt-2 text-sm leading-6 text-indigo-900 dark:text-indigo-100"
                  data-testid="assignment-formula-price-treatment-help"
                >
                  Included does not add freight; Separate adds it. This sets
                  whether to add freight for future matching prices and is
                  independent of the estimate label. Leave both as Ask each
                  time (default) to omit both fields.
                </p>
                {priceChoicePartial && (
                  <p
                    id={`${priceTreatmentHelpId}-error`}
                    role="alert"
                    className="mt-1 text-sm font-medium leading-6 text-rose-700 dark:text-rose-300"
                    data-testid="assignment-formula-price-treatment-error"
                  >
                    Choose both an eligible price cell and Included or Separate,
                    or leave both as Ask each time (default).
                  </p>
                )}
              </fieldset>
            )}
          </div>
        </details>
        {scopePreview && (
          <p
            className="whitespace-pre-wrap break-words rounded-md border border-indigo-200 bg-white/85 px-3 py-2 text-sm leading-6 text-indigo-950 dark:border-indigo-800 dark:bg-slate-900/70 dark:text-indigo-50"
            data-testid={`assignment-formula-guidance-scope-preview-${id}`}
          >
            {scopePreview}
          </p>
        )}
        <div className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-start">
          <Button
            size="sm"
            type="button"
            className="min-h-[44px] text-base"
            disabled={submitting || !complete || !priceChoiceValid}
            onClick={submit}
            data-testid={`assignment-formula-guidance-approve-${id}`}
          >
            Approve formula guidance
          </Button>
          <details className="min-w-0 flex-1 text-sm leading-6 text-indigo-950 dark:text-indigo-50">
            <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold">
              When this rule applies
            </summary>
            <p className="mt-1 text-indigo-900 dark:text-indigo-50">
              Reuse applies only when the task, category, unit, workbook
              revision, formula pattern and fixed values match. The measurement
              must be above zero and below the exclusive maximum.
            </p>
          </details>
        </div>
      </div>
    </details>
  );
}

type QuoteFreightFormulaCandidate = {
  header: string;
  sheet: string;
  cell: string;
  relationship: string | null;
};

type QuoteFreightFormulaCandidateReview = {
  sourceStepId: string;
  sourceVersion: string;
  candidates: QuoteFreightFormulaCandidate[];
};

function quoteFreightFormulaCandidateReview(
  gap: any,
): QuoteFreightFormulaCandidateReview | null {
  if (!gap || gap.concept !== "quote_freight") return null;
  const inputs = recordValue(gap.inputs);
  if (!inputs) return null;
  const sourceStepId = textValue(inputs.source_step_id);
  const sourceVersion = textValue(inputs.source_version);
  if (!sourceStepId || !sourceVersion) return null;
  if (!Array.isArray(inputs.formula_candidates)) return null;
  const candidates = inputs.formula_candidates
    .flatMap((item: unknown) => {
      const candidate = recordValue(item);
      if (!candidate) return [];
      const header = textValue(candidate.header);
      const sheet = textValue(candidate.sheet);
      const cell = textValue(candidate.cell);
      if (!header || !sheet || !cell) return [];
      const rawRelationship = textValue(candidate.relationship);
      const relationship = rawRelationship
        && rawRelationship.length <= 160
        && !/[\r\n\t]/.test(rawRelationship)
        && !rawRelationship.startsWith("=")
        ? rawRelationship
        : null;
      return [{ header, sheet, cell, relationship }];
    })
    .slice(0, 8);
  if (!candidates.length) return null;
  return { sourceStepId, sourceVersion, candidates };
}

function QuoteFreightFormulaCandidates({
  questionId,
  candidates,
  disabled,
  onReview,
}: {
  questionId: string;
  candidates: QuoteFreightFormulaCandidate[];
  disabled: boolean;
  onReview: (cell: string) => Promise<void>;
}) {
  const [pendingIndex, setPendingIndex] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const pending = pendingIndex !== null;
  const review = async (index: number, cell: string) => {
    if (pending || disabled) return;
    setPendingIndex(index);
    setFailed(false);
    try {
      await onReview(cell);
    } catch {
      setFailed(true);
    } finally {
      setPendingIndex(null);
    }
  };
  return (
    <section
      aria-label="Workbook formula candidates"
      aria-busy={pending}
      className="min-w-0 space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm leading-6 text-slate-900 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-100"
      data-testid={`assignment-formula-candidates-${testIdPart(questionId)}`}
    >
      <h5 className="font-semibold leading-6 text-slate-900 dark:text-slate-100">
        Formula candidates
      </h5>
      <ul className="min-w-0 space-y-2">
        {candidates.map((candidate, index) => (
          <li
            key={`${candidate.sheet}:${candidate.cell}:${index}`}
            className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-start sm:justify-between"
          >
            <div className="min-w-0 space-y-0.5">
              <p className="break-words font-medium [overflow-wrap:anywhere]">
                {candidate.header}
              </p>
              <p className="break-all font-mono text-xs leading-5 text-slate-700 dark:text-slate-200 [overflow-wrap:anywhere]">
                <span>{candidate.sheet}</span>
                <span aria-hidden="true">!</span>
                <span>{candidate.cell}</span>
              </p>
              {candidate.relationship ? (
                <p className="break-words text-xs leading-5 text-slate-600 dark:text-slate-300 [overflow-wrap:anywhere]">
                  <span className="font-medium">Relation:</span>{" "}
                  <span>{candidate.relationship}</span>
                </p>
              ) : null}
            </div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="min-h-[44px] w-full shrink-0 whitespace-normal border-slate-300 bg-white text-sm text-slate-900 hover:bg-slate-100 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100 dark:hover:bg-slate-800 sm:w-auto"
              disabled={disabled || pending}
              aria-busy={pendingIndex === index}
              onClick={() => void review(index, candidate.cell)}
            >
              {pendingIndex === index ? (
                <RefreshCw
                  className="h-4 w-4 animate-spin"
                  aria-hidden="true"
                />
              ) : null}
              Review formula
            </Button>
          </li>
        ))}
      </ul>
      {pending ? (
        <p
          role="status"
          aria-live="polite"
          className="text-xs leading-5 text-slate-600 dark:text-slate-300"
        >
          Reviewing formula…
        </p>
      ) : null}
      {failed ? (
        <p
          role="alert"
          className="break-words text-xs leading-5 text-rose-700 dark:text-rose-300"
        >
          Could not review that formula. Try again.
        </p>
      ) : null}
    </section>
  );
}

function FormulaAnswerInputsDisclosure({
  secondary,
  questionId,
  children,
}: {
  secondary: boolean;
  questionId: string;
  children: React.ReactNode;
}) {
  if (!secondary) return <>{children}</>;
  return (
    <details
      className="rounded-md border border-border bg-muted/30 p-3 text-sm leading-6 text-muted-foreground"
      data-testid={`assignment-formula-secondary-${testIdPart(questionId)}`}
    >
      <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold text-foreground">
        Other ways to answer (secondary)
      </summary>
      <div className="mt-2 space-y-3">{children}</div>
    </details>
  );
}

type QuoteComponentOverlapDetails = {
  itemId: string;
  priceCell: string;
  freightCell: string;
  currency: string;
  amount: string;
  priceStatus: "dependent" | "same_cell" | "unresolved";
  manual: boolean;
  sourceStepId: string | null;
  workbookRevision: string | null;
};

function plainOverlapAmount(value: unknown): string | null {
  const text = textValue(value);
  return text && isPlainNonNegativeAmount(text) ? text : null;
}

function quoteComponentOverlapDetails(
  value: unknown,
): QuoteComponentOverlapDetails | null {
  const raw = recordValue(value);
  if (!raw) return null;
  const itemId = textValue(raw.item_id);
  const priceCell = textValue(raw.price_cell);
  const freightCell = textValue(raw.freight_cell);
  const currency = textValue(raw.currency);
  const amount = plainOverlapAmount(raw.amount);
  const priceStatus = textValue(raw.price_status);
  const sourceStepId = textValue(raw.source_step_id);
  const workbookRevision = textValue(raw.workbook_revision);
  if (
    !itemId ||
    !priceCell ||
    !freightCell ||
    !currency ||
    !isThreeLetterCurrency(currency) ||
    !amount
  ) {
    return null;
  }
  if (
    priceStatus !== "dependent" &&
    priceStatus !== "same_cell" &&
    priceStatus !== "unresolved"
  ) {
    return null;
  }
  return {
    itemId,
    priceCell,
    freightCell,
    currency,
    amount,
    priceStatus,
    manual: raw.manual === true,
    sourceStepId,
    workbookRevision,
  };
}

function overlapPriceStatusReason(
  priceStatus: QuoteComponentOverlapDetails["priceStatus"],
): string {
  if (priceStatus === "dependent") {
    return "The price formula already uses this freight estimate. Adding it again could count freight twice.";
  }
  if (priceStatus === "same_cell") {
    return "The price and freight point to the same cell. Check the source before choosing.";
  }
  return "Atom could not verify whether the price includes freight. Check the source before choosing.";
}

type QuoteItemCorrection = {
  missing: string[];
  duplicate: string[];
};

function quoteItemCorrectionIdList(value: unknown): string[] {
  const record = recordValue(value);
  const entries: unknown[] = typeof value === "string"
    ? [value]
    : Array.isArray(value)
      ? value
      : record
        ? (Array.isArray(record.items) ? record.items : Object.keys(record))
        : [];
  const seen = new Set<string>();
  const ids: string[] = [];
  for (const entry of entries) {
    const item = recordValue(entry);
    const raw = item
      ? (item.item_id ?? item.id ?? item.value ?? item.original)
      : entry;
    if (typeof raw !== "string" || !raw.trim() || seen.has(raw)) continue;
    seen.add(raw);
    ids.push(raw);
  }
  return ids;
}

function quoteItemCorrectionForGap(gap: any): QuoteItemCorrection | null {
  if (
    !gap
    || gap.kind !== "business_decision"
    || gap.concept !== "quote_item"
  ) {
    return null;
  }
  const inputs = recordValue(gap.inputs);
  if (!inputs) return null;
  if (!("missing_items" in inputs) && !("duplicate_items" in inputs)) {
    return null;
  }
  const missing = quoteItemCorrectionIdList(inputs.missing_items);
  const duplicate = quoteItemCorrectionIdList(inputs.duplicate_items);
  if (!missing.length && !duplicate.length) return null;
  return { missing, duplicate };
}

function QuoteItemCorrectionFields({
  question,
  missingItems,
  duplicateItems,
  disabled,
  onSubmit,
}: {
  question: string;
  missingItems: string[];
  duplicateItems: string[];
  disabled: boolean;
  onSubmit: (itemIds: Record<string, string>) => Promise<unknown>;
}) {
  const originals = Array.from(
    new Set([...missingItems, ...duplicateItems]),
  );
  const [values, setValues] = useState<Record<string, string>>(() => {
    const initial: Record<string, string> = {};
    for (const original of originals) initial[original] = original;
    return initial;
  });
  const [pending, setPending] = useState(false);
  const pendingRef = useRef(false);
  const rawValue = (original: string) => values[original] ?? original;
  const hasUnsavedEdits = originals.some(
    (original) => rawValue(original) !== original,
  );
  const canCheckUnchanged = originals.length > 0 && !hasUnsavedEdits;
  const edited = originals.flatMap((original) => {
    const value = rawValue(original);
    return value !== original && value.trim() !== ""
      ? [[original, value] as const]
      : [];
  });
  const submit = async (itemIds: Record<string, string>) => {
    if (disabled || pendingRef.current || !Object.keys(itemIds).length) return;
    pendingRef.current = true;
    setPending(true);
    try {
      await onSubmit(itemIds);
    } finally {
      pendingRef.current = false;
      setPending(false);
    }
  };
  const submitEdits = () => {
    const itemIds: Record<string, string> = {};
    for (const original of originals) {
      itemIds[original] = rawValue(original);
    }
    return submit(itemIds);
  };
  const submitUnchanged = () => {
    if (!canCheckUnchanged) return;
    const itemIds: Record<string, string> = {};
    for (const original of originals) itemIds[original] = original;
    return submit(itemIds);
  };
  const renderField = (
    original: string,
    kind: "missing" | "duplicate",
    index: number,
  ) => (
    <label
      key={`${kind}:${original}`}
      className="grid min-w-0 grid-cols-1 gap-1 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:items-center"
    >
      <span className="break-all font-mono text-sm font-medium leading-6">
        {original}
      </span>
      <input
        value={rawValue(original)}
        onChange={(event) =>
          setValues((current) => ({
            ...current,
            [original]: event.target.value,
          }))
        }
        placeholder="Corrected item ID"
        disabled={disabled || pending}
        className="w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
        data-testid={`assignment-quote-item-${kind}-${index}`}
      />
    </label>
  );
  return (
    <div
      className="space-y-2 rounded-md border border-border bg-muted/30 p-3"
      data-testid="assignment-quote-item-correction"
    >
      <p className="text-sm leading-6 text-muted-foreground">
        Correct the affected item IDs to match the source exactly. All
        affected IDs are submitted: edited IDs use your corrections, and
        unchanged IDs are verified as corrected in the source.
      </p>
      {missingItems.length ? (
        <div className="space-y-1.5">
          <p className="text-sm font-semibold leading-6">Missing item IDs</p>
          {missingItems.map((original, index) =>
            renderField(original, "missing", index),
          )}
        </div>
      ) : null}
      {duplicateItems.length ? (
        <div className="space-y-1.5">
          <p className="text-sm font-semibold leading-6">Duplicate item IDs</p>
          {duplicateItems.map((original, index) =>
            renderField(original, "duplicate", index),
          )}
        </div>
      ) : null}
      <p className="text-sm leading-6 text-muted-foreground">
        Fixed the rate card? Recheck the same item IDs.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          type="button"
          className="min-h-[44px] min-w-[44px] text-base"
          aria-label={`Resolve gap: ${question} — verify and apply corrections`}
          aria-busy={pending}
          disabled={disabled || pending || !edited.length}
          onClick={() => void submitEdits()}
          data-testid="assignment-quote-item-submit"
        >
          {pending ? (
            <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Send className="h-3 w-3" />
          )}
          {pending ? "Verifying…" : "Verify and apply corrections"}
        </Button>
        <Button
          size="sm"
          type="button"
          variant="outline"
          className="min-h-[44px] min-w-[44px] text-base"
          aria-busy={pending}
          disabled={disabled || pending || !canCheckUnchanged}
          onClick={() => void submitUnchanged()}
          data-testid="assignment-quote-item-check-unchanged"
        >
          {pending ? (
            <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Send className="h-3 w-3" />
          )}
          {pending ? "Checking…" : "Check corrected rate card"}
        </Button>
      </div>
    </div>
  );
}

export function AssignmentPanel({
  className = "",
  agentId = null,
  linkedRunId = null,
  linkedQuestionId = null,
  chatDraft,
}: {
  className?: string;
  agentId?: string | null;
  linkedRunId?: string | null;
  linkedQuestionId?: string | null;
  chatDraft?: { objective: string; documentIds: string[] };
}) {
  const { isCapabilityEnabled } = useProductProfile();
  const initialChatDraft = useRef(chatDraft ?? null).current;
  const chatDraftHasDocuments =
    initialChatDraft !== null && initialChatDraft.documentIds.length > 0;
  const connectorsEnabled = isCapabilityEnabled("connectors");
  const [summaries, setSummaries] = useState<AssignmentSummary[]>([]);
  const [selected, setSelected] = useState(linkedRunId);
  const [detail, setDetail] = useState<AssignmentDetail | null>(null);
  const [gapDrafts, setGapDrafts] = useState<Record<string, string>>({});
  const [recipientDrafts, setRecipientDrafts] = useState<Record<string, string>>({});
  const [correction, setCorrection] = useState<{
    concept: string;
    column: string;
    unit: string;
  } | null>(null);
  const [responseDraft, setResponseDraft] = useState("");
  const [resolutionValue, setResolutionValue] = useState("");
  const [sources, setSources] = useState<AssignmentSource[]>([]);
  const sourcesRef = useRef<AssignmentSource[]>([]);
  const [agents, setAgents] = useState<AssignmentAgent[]>([]);
  const [sourcesLoading, setSourcesLoading] = useState(true);
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceSearchLoading, setSourceSearchLoading] = useState(false);
  const [sourceSearchNotice, setSourceSearchNotice] = useState<string | null>(
    null,
  );
  const [sourceSearchError, setSourceSearchError] = useState<string | null>(
    null,
  );
  const sourceRequest = useRef(0);
  const sourceRefreshGeneration = useRef(0);
  const chatDraftSourceGuardRef = useRef<string | null>(null);
  const [selectedSourceKey, setSelectedSourceKey] = useState("");
  const [selectedSourceKeys, setSelectedSourceKeys] = useState<string[]>([]);
  const [automaticSourceKey, setAutomaticSourceKey] = useState("");
  const [defaultAnswerSourceKey, setDefaultAnswerSourceKey] = useState("");
  const [answerSourceKeys, setAnswerSourceKeys] = useState<
    Record<string, string>
  >({});
  const selectedSourceKeysInitialized = useRef(false);
  const [chatDraftSheetChoices, setChatDraftSheetChoices] = useState<
    Record<string, ChatDraftSheetChoice>
  >({});
  const chatDraftAgentInitialized = useRef(false);
  const [chatDraftDocumentsResolved, setChatDraftDocumentsResolved] = useState(
    !chatDraftHasDocuments,
  );
  const [chatDraftCatalogReady, setChatDraftCatalogReady] = useState(
    !chatDraftHasDocuments,
  );
  const [chatDraftDocumentError, setChatDraftDocumentError] = useState<
    string | null
  >(null);
  const guidedSourceChanged = useRef(false);
  const newAssignmentSourceRef = useRef<HTMLSelectElement>(null);
  const formulaSetupRef = useRef<HTMLDetailsElement>(null);
  const taskOptionsRef = useRef<HTMLDetailsElement>(null);
  const catalogQuoteItemColumnRef = useRef<HTMLSelectElement>(null);
  const sourceChecklistRef = useRef<HTMLDivElement>(null);
  const reviewedServiceItemIdRef = useRef<HTMLInputElement>(null);
  const pendingQuoteSetupFocusRef = useRef<
    "price-list" | "service-rate" | null
  >(null);
  const pendingQuoteSetupChecklistRef = useRef<HTMLElement | null>(null);
  const focusNewAssignmentSourceRef = useRef(false);
  const [selectedAgentId, setSelectedAgentId] = useState("");
  const [measure, setMeasure] = useState("");
  const [customMeasure, setCustomMeasure] = useState("");
  const [businessContext, setBusinessContext] = useState("");
  const [emailAudience, setEmailAudience] = useState("");
  const [connectedRead, setConnectedRead] = useState("");
  const [teachingTerms, setTeachingTerms] = useState("");
  const [qualification, setQualification] = useState("");
  const [taskScope, setTaskScope] = useState("");
  const [missingFact, setMissingFact] = useState("");
  const [standingRecipients, setStandingRecipients] = useState("");
  const [standingMax, setStandingMax] = useState("");
  const [reconcileEvidence, setReconcileEvidence] = useState("");
  const [reconcileProviderRef, setReconcileProviderRef] = useState("");
  const [startDraft, setStartDraft] = useState(() => ({
    objective: initialChatDraft?.objective ?? "",
    deliverableKind: "document",
    content: "",
    recipient: "",
    expression: "",
    lineItems: "",
    correlation: "",
    discover: false,
    scopeQuery: "",
    employeeDecides: initialChatDraft !== null,
    requestPublicTerms: false,
    publicSearchPublisherDomain: "",
  }));
  const [correctsRunId, setCorrectsRunId] = useState("");
  const [quoteMode, setQuoteMode] = useState<"guided" | "json" | "sum" | "count" | "measurement">("guided");
  const [measurementUnitColumn, setMeasurementUnitColumn] = useState("");
  const [measurementUnit, setMeasurementUnit] = useState("");
  const [quoteLines, setQuoteLines] = useState<QuoteLineDraft[]>([
    emptyQuoteLine(),
  ]);
  const [quoteCurrency, setQuoteCurrency] = useState("");
  const [catalogQuoteEnabled, setCatalogQuoteEnabled] = useState(false);
  const [requesterQuoteLines, setRequesterQuoteLines] = useState<
    QuoteLineDraft[]
  >([emptyQuoteLine()]);
  const [reviewedServiceRateEnabled, setReviewedServiceRateEnabled] =
    useState(false);
  const [reviewedServiceCustomer, setReviewedServiceCustomer] = useState("");
  const [requesterQuoteItemColumn, setRequesterQuoteItemColumn] = useState("");
  const [requesterQuoteCurrency, setRequesterQuoteCurrency] = useState("");
  const [requesterQuoteCurrencyConfirmed, setRequesterQuoteCurrencyConfirmed] =
    useState(false);
  const [requesterQuoteFreight, setRequesterQuoteFreight] = useState("");
  const [
    requesterQuoteFreightCurrencyAuthorized,
    setRequesterQuoteFreightCurrencyAuthorized,
  ] = useState(false);
  const [requesterQuoteBeforeTax, setRequesterQuoteBeforeTax] =
    useState(false);
  const [requesterQuoteTaxMode, setRequesterQuoteTaxMode] = useState<
    "" | "rate" | "amount"
  >("");
  const [requesterQuoteTaxRate, setRequesterQuoteTaxRate] = useState("");
  const [requesterQuoteTaxAmount, setRequesterQuoteTaxAmount] = useState("");
  const [quoteFreight, setQuoteFreight] = useState("");
  const [quoteTax, setQuoteTax] = useState("");
  const [quoteUseSourcePrices, setQuoteUseSourcePrices] = useState(false);
  const [quotePriceMapping, setQuotePriceMapping] = useState({
    item_column: "",
    price_column: "",
    currency_column: "",
  });
  const [quotePriceCurrencyMode, setQuotePriceCurrencyMode] = useState<
    "column" | "confirmed"
  >("column");
  const [quotePriceCurrencyConfirmed, setQuotePriceCurrencyConfirmed] =
    useState(false);
  const [rowFilterColumn, setRowFilterColumn] = useState("");
  const [rowLabelColumn, setRowLabelColumn] = useState("");
  const [rowFilterValue, setRowFilterValue] = useState("");
  const [formulaColumn, setFormulaColumn] = useState("");
  const [formulaRow, setFormulaRow] = useState("");
  const [formulaCategory, setFormulaCategory] = useState("");
  const [formulaUnit, setFormulaUnit] = useState("");
  const [formulaInventoryQuantity, setFormulaInventoryQuantity] =
    useState(false);
  const [formulaOutputUnit, setFormulaOutputUnit] = useState("");
  const [pendingLaunch, setPendingLaunch] = useState<LaunchIntent | null>(null);
  const [quoteSetupFocusRequest, setQuoteSetupFocusRequest] = useState(0);
  const [launchReady, setLaunchReady] = useState(false);
  const launchRequest = useRef(0);
  const launchFailed = useRef(false);
  const launchError = useRef<string | null>(null);
  const refreshLaunch = useCallback(async () => {
    const request = ++launchRequest.current;
    launchFailed.current = false;
    setLaunchReady(false);
    try {
      const scope = await currentLaunchScope();
      if (request !== launchRequest.current) return;
      const retained = readLaunchIntent(scope);
      setPendingLaunch(retained);
      setLaunchReady(true);
      const recoveryError = launchError.current;
      if (recoveryError !== null) {
        setError((current) => current === recoveryError ? null : current);
        launchError.current = null;
      }
    } catch (err) {
      if (request !== launchRequest.current) return;
      launchFailed.current = true;
      const message = launchRecoveryError(
        err,
        initialChatDraft ? "Retry task access" : "Refresh assignments",
      );
      launchError.current = message;
      setError(message);
    }
  }, []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | { uploadedFile: string } | null>(null);
  const correctionNoteRef = useRef<HTMLTextAreaElement>(null);
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
  const [chargeOutsidePoReviews, setChargeOutsidePoReviews] = useState<Record<string, boolean>>({});

  const refreshList = useCallback(async () => {
    try {
      const rows = await listAssignments();
      setSummaries(rows);
      setCorrectsRunId((current) => {
        if (!current) return current;
        return rows.some(
          (item) => item.run_id === current && canLinkCorrection(item)
        ) ? current : "";
      });
      // Selecting the first row must not change this callback's identity:
      // the initialization effect also restores the pending submission, and
      // rerunning it can unmount a recovery button during a user's click.
      setSelected((current) => current || rows[0]?.run_id || null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load assignments");
    }
  }, []);

  const detailRequest = useRef(0);
  const selectedRunRef = useRef(selected);
  selectedRunRef.current = selected;
  const refreshDetail = useCallback(async (runId: string) => {
    const request = ++detailRequest.current;
    setDetail((current) => current?.run_id === runId ? current : null);
    try {
      const result = await getAssignment(runId);
      if (request === detailRequest.current) setDetail(result);
    } catch (err) {
      if (request === detailRequest.current) {
        setError(err instanceof Error ? err.message : "Could not load assignment");
      }
    }
  }, []);

  const refreshSources = useCallback(async () => {
    const request = ++sourceRequest.current;
    sourceRefreshGeneration.current += 1;
    setSourcesLoading(true);
    setSourceSearchLoading(false);
    setSourceSearchNotice(null);
    setSourceSearchError(null);
    if (initialChatDraft && chatDraftHasDocuments) {
      setChatDraftDocumentsResolved(false);
      setChatDraftCatalogReady(false);
      setChatDraftSheetChoices({});
      setSelectedSourceKeys([]);
    }
    const draftDocumentIds = initialChatDraft && chatDraftHasDocuments
      ? Array.from(new Set(initialChatDraft.documentIds))
      : [];
    try {
      if (draftDocumentIds.some(
        (documentId) => typeof documentId !== "string" || !documentId.trim(),
      )) {
        setSources([]);
        sourcesRef.current = [];
        if (initialChatDraft) {
          setChatDraftDocumentError(
            "This chat draft has an invalid document reference. Reopen the draft from chat.",
          );
        }
        return;
      }
      const rows = draftDocumentIds.length > 0
        ? await listAssignmentSources("", draftDocumentIds)
        : await listAssignmentSources();
      if (request !== sourceRequest.current) return;
      setSources(rows);
      sourcesRef.current = rows;
      if (initialChatDraft) {
        if (chatDraftHasDocuments) {
          const resolved = resolveChatDraftSources(
            rows,
            initialChatDraft.documentIds,
          );
          setChatDraftCatalogReady(true);
          if (resolved.error) {
            setChatDraftDocumentsResolved(false);
            setChatDraftDocumentError(resolved.error);
            setSelectedSourceKeys([]);
          } else {
            setChatDraftDocumentError(null);
            setChatDraftDocumentsResolved(true);
            setSelectedSourceKeys(resolved.keys);
          }
        }
        return;
      }
      const firstKey = rows[0] ? sourceKey(rows[0]) : "";
      setDefaultAnswerSourceKey((current) => current || firstKey);
      setSelectedSourceKey((current) => current || firstKey);
      if (firstKey && !selectedSourceKeysInitialized.current) {
        selectedSourceKeysInitialized.current = true;
        setSelectedSourceKeys([firstKey]);
        setAutomaticSourceKey(firstKey);
      }
    } catch (err) {
      if (request === sourceRequest.current) {
        setSourceSearchError(userFacingError(err, "Could not load the data catalog"));
        if (initialChatDraft && chatDraftHasDocuments) {
          setChatDraftDocumentsResolved(false);
          setChatDraftCatalogReady(false);
          setChatDraftSheetChoices({});
          setSelectedSourceKeys([]);
          setChatDraftDocumentError(
            "Could not load the data catalog. Refresh data before starting.",
          );
        }
      }
    } finally {
      if (request === sourceRequest.current) setSourcesLoading(false);
    }
  }, []);

  const searchSources = useCallback(async () => {
    const query = sourceQuery.trim();
    if (!query) return;
    const request = ++sourceRequest.current;
    setSourcesLoading(false);
    setSourceSearchLoading(true);
    setSourceSearchNotice(null);
    setSourceSearchError(null);
    try {
      const rows = await listAssignmentSources(query);
      if (request !== sourceRequest.current) return;
      // Search results are additive: keep every existing row and its order,
      // and only append sources whose sourceKey is not already present.
      setSources((current) => {
        const known = new Set(current.map(sourceKey));
        const additions = rows.filter((row) => {
          const key = sourceKey(row);
          if (known.has(key)) return false;
          known.add(key);
          return true;
        });
        const next = additions.length ? [...current, ...additions] : current;
        sourcesRef.current = next;
        return next;
      });
      setSourceSearchNotice(
        rows.length
          ? `Found ${rows.length} matching source${
              rows.length === 1 ? "" : "s"
            }. Choose a result in the source lists below; existing selections `
            + "are unchanged."
          : `No files or sheets matched "${query}". Existing source options `
            + "are unchanged."
      );
    } catch (err) {
      if (request !== sourceRequest.current) return;
      setSourceSearchError(
        userFacingError(err, "Could not search data sources.")
        + " Existing source options are unchanged.",
      );
    } finally {
      if (request === sourceRequest.current) setSourceSearchLoading(false);
    }
  }, [sourceQuery]);

  const refreshAgents = useCallback(async () => {
    try {
      const rows = await listAssignmentAgents();
      setAgents(rows);
      if (initialChatDraft) {
        if (!chatDraftAgentInitialized.current) {
          chatDraftAgentInitialized.current = true;
          const supplied = agentId?.trim() ?? "";
          if (supplied && rows.some((agent) => agent.id === supplied)) {
            setSelectedAgentId(supplied);
          }
        }
        return;
      }
      setSelectedAgentId((current) => current || rows[0]?.id || "");
    } catch {
      // The assignment still works without an employee binding.
    }
  }, []);

  useEffect(() => {
    refreshList();
    refreshSources();
    refreshAgents();
    refreshLaunch();
    // The NextAuth bridge writes auth_token in an effect. On a first visit
    // immediately after login this page can mount before that write, fetch
    // unauthenticated, and keep showing "No durable assignments yet" until a
    // manual reload. Re-run the three reads once the token appears.
    const tokenReady = () =>
      typeof window !== "undefined" &&
      !!(localStorage.getItem("auth_token") || localStorage.getItem("token"));
    if (tokenReady()) return;
    let tries = 0;
    const timer = window.setInterval(() => {
      if (tokenReady()) {
        window.clearInterval(timer);
        setError(null);
        refreshList();
        refreshSources();
        refreshAgents();
        refreshLaunch();
      } else if (++tries > 40) {
        window.clearInterval(timer);
      }
    }, 250);
    return () => window.clearInterval(timer);
  }, [refreshList, refreshSources, refreshAgents, refreshLaunch]);

  useEffect(() => {
    if (linkedRunId) setSelected(linkedRunId);
  }, [linkedRunId]);

  useEffect(() => {
    setRowFilterColumn("");
    setRowLabelColumn("");
    setRowFilterValue("");
    setFormulaColumn("");
    setFormulaRow("");
    setFormulaCategory("");
    setFormulaUnit("");
    setFormulaInventoryQuantity(false);
    setFormulaOutputUnit("");
    setMeasurementUnitColumn("");
    setMeasurementUnit("");
    setQuotePriceMapping({
      item_column: "",
      price_column: "",
      currency_column: "",
    });
    setQuotePriceCurrencyMode("column");
    setQuotePriceCurrencyConfirmed(false);
  }, [selectedSourceKey]);

  useEffect(() => {
    if (!focusNewAssignmentSourceRef.current) return;
    const select = newAssignmentSourceRef.current;
    if (!select || select.disabled) return;
    select.focus();
    focusNewAssignmentSourceRef.current = false;
  }, [
    startDraft.employeeDecides,
    startDraft.discover,
    sources.length,
    sourcesLoading,
  ]);

  useEffect(() => {
    setQuotePriceCurrencyConfirmed(false);
  }, [
    startDraft.deliverableKind,
    selectedSourceKey,
    sources.find((source) => sourceKey(source) === selectedSourceKey)
      ?.source_version,
    quotePriceMapping.item_column,
    quotePriceMapping.price_column,
    quotePriceMapping.currency_column,
    quoteCurrency,
    quoteMode,
    quoteUseSourcePrices,
    quotePriceCurrencyMode,
  ]);

  useEffect(() => {
    if (selected) refreshDetail(selected);
  }, [selected, refreshDetail]);

  const act = async (fn: () => Promise<unknown>, runId: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
      await refreshDetail(runId);
      await refreshList();
    } catch (err) {
      setError(userFacingError(err, "Action failed"));
    } finally {
      setBusy(false);
    }
  };

  const reviewQuoteFreightFormula = async (
    runId: string,
    questionId: string,
    sourceStepId: string,
    cell: string,
    expectedTaskVersion: number,
  ) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await selectFormulaCandidate(runId, {
        question_id: questionId,
        source_step_id: sourceStepId,
        cell,
        expected_task_version: expectedTaskVersion,
      });
      await refreshDetail(runId);
      await refreshList();
      setNotice("Formula selected. Review the proof and approve mentor guidance.");
    } finally {
      setBusy(false);
    }
  };

  const researchQuestion = async (
    runId: string,
    questionId: string,
    expectedTaskVersion: number,
    query: string,
    publisherDomain?: string,
  ): Promise<void> => {
    const publicQuery = query.trim();
    if (!publicQuery) return;
    const trimmedPublisherDomain = publisherDomain?.trim();
    if (trimmedPublisherDomain) {
      await submitQuestionResearch(
        runId,
        questionId,
        publicQuery,
        expectedTaskVersion,
        trimmedPublisherDomain,
      );
    } else {
      await submitQuestionResearch(
        runId,
        questionId,
        publicQuery,
        expectedTaskVersion,
      );
    }
    if (selectedRunRef.current === runId) {
      await refreshDetail(runId);
    }
  };

  const chatDraftResolution = useMemo<ChatDraftSourceResolution>(
    () => (initialChatDraft && chatDraftHasDocuments
      ? resolveChatDraftSources(sources, initialChatDraft.documentIds)
      : { keys: [], sheetGroups: [], error: null }),
    [initialChatDraft, chatDraftHasDocuments, sources],
  );
  const chatDraftSheetChoiceMissing = chatDraftResolution.sheetGroups.some(
    (group) => !validChatDraftSheetChoice(
      group,
      chatDraftSheetChoices[group.documentId],
    ),
  );
  const chatDraftExpectedSourceKeys = chatDraftHasDocuments
    ? chatDraftSelectedKeys(chatDraftResolution, chatDraftSheetChoices)
    : [];
  const chatDraftSourceMismatch = chatDraftHasDocuments
    && (
      !startDraft.employeeDecides
      || startDraft.discover
      || selectedSourceKeys.length !== chatDraftExpectedSourceKeys.length
      || chatDraftExpectedSourceKeys.some(
        (key, index) => selectedSourceKeys[index] !== key,
      )
    );
  chatDraftSourceGuardRef.current = chatDraftSourceMismatch
    ? CHAT_DRAFT_SOURCE_MISMATCH_MESSAGE
    : null;
  useEffect(() => {
    if (!initialChatDraft || !chatDraftHasDocuments) return;
    if (!chatDraftDocumentsResolved || chatDraftResolution.error) return;
    const next = chatDraftSelectedKeys(
      chatDraftResolution,
      chatDraftSheetChoices,
    );
    setSelectedSourceKeys((current) => (
      current.length === next.length
      && current.every((key, index) => key === next[index])
        ? current
        : next
    ));
  }, [
    chatDraftDocumentsResolved,
    chatDraftHasDocuments,
    chatDraftResolution,
    chatDraftSheetChoices,
    initialChatDraft,
  ]);
  const selectedSource =
    sources.find((source) => sourceKey(source) === selectedSourceKey) || null;
  const chatDraftAgentSelected = initialChatDraft !== null
    && selectedAgentId.trim() !== ""
    && agents.some((agent) => agent.id === selectedAgentId);
  const chatDraftAgentMissing = initialChatDraft !== null
    && !chatDraftAgentSelected;
  const payloadAgentId = initialChatDraft
    ? chatDraftAgentSelected
      ? selectedAgentId
      : undefined
    : selectedAgentId || agentId || undefined;
  const employeeSourceKeys = connectedRead
    ? selectedSourceKeys.filter((key) => key !== automaticSourceKey)
    : selectedSourceKeys;
  const availableSourceKeys = new Set(sources.map(sourceKey));
  const hasStaleSelectedSources = employeeSourceKeys.some(
    (key) => !availableSourceKeys.has(key),
  );
  const sourceLabels = useMemo(
    () => sourceDisplayLabels(sources),
    [sources],
  );
  const selectedSourceLabel = selectedSource
    ? sourceLabels.get(sourceKey(selectedSource)) || sourceBaseLabel(selectedSource)
    : "";
  const correctionSummaries = summaries.filter(canLinkCorrection);
  const selectedCorrectsRunId = correctionSummaries.some(
    (item) => item.run_id === correctsRunId
  ) ? correctsRunId : "";
  const selectedCorrection = correctionSummaries.find(
    (item) => item.run_id === selectedCorrectsRunId
  ) || null;
  const quoteSourceColumns = realSourceColumns(selectedSource);
  const quoteNumericColumns = (selectedSource?.numeric_columns || []).filter(
    (column) =>
      typeof column === "string" && column !== "" && !column.startsWith("_")
      && (!quoteSourceColumns.length || quoteSourceColumns.includes(column))
  );
  const quotePriceCandidates = [
    ...new Set(
      [...quoteNumericColumns, ...quoteSourceColumns].filter(
        (column) =>
          typeof column === "string" && column !== "" && !column.startsWith("_")
      )
    ),
  ];
  const quotePriceColumnNames = selectedSource?.quote_price_columns;
  const quotePriceColumns = quotePriceCandidates.filter(
    (column) =>
      !Array.isArray(quotePriceColumnNames)
      || quotePriceColumnNames.includes(column)
  );
  const quotePriceColumnsExcluded =
    quotePriceColumns.length < quotePriceCandidates.length;
  const quoteHasClearCurrencyColumn = quoteSourceColumns.some(
    isClearCurrencyColumn
  );
  const quoteConfirmedCurrencyAvailable = !quoteHasClearCurrencyColumn;
  const quotePriceModeConfirmed =
    quotePriceCurrencyMode === "confirmed"
    && quoteConfirmedCurrencyAvailable;
  const quotePriceConfirmationReady = quotePriceModeConfirmed
    && isThreeLetterCurrency(quoteCurrency)
    && Boolean(quotePriceMapping.item_column)
    && Boolean(quotePriceMapping.price_column)
    && quotePriceMapping.item_column !== quotePriceMapping.price_column
    && quoteSourceColumns.includes(quotePriceMapping.item_column)
    && quotePriceColumns.includes(quotePriceMapping.price_column);
  const quotePriceMappingValues = [
    quotePriceMapping.item_column,
    quotePriceMapping.price_column,
    quotePriceMapping.currency_column,
  ];
  const quotePriceMappingReady = !quoteUseSourcePrices || (
    Boolean(quotePriceMapping.item_column)
    && Boolean(quotePriceMapping.price_column)
    && quotePriceMapping.item_column !== quotePriceMapping.price_column
    && quoteSourceColumns.includes(quotePriceMapping.item_column)
    && quotePriceColumns.includes(quotePriceMapping.price_column)
    && (quotePriceModeConfirmed
      ? quotePriceCurrencyConfirmed
      : Boolean(quotePriceMapping.currency_column)
        && new Set(quotePriceMappingValues).size === 3
        && quoteSourceColumns.includes(quotePriceMapping.currency_column))
  );
  const quotePriceMappingInvalid = quoteUseSourcePrices
    && Boolean(quotePriceMapping.item_column)
    && Boolean(quotePriceMapping.price_column)
    && (quotePriceModeConfirmed || Boolean(quotePriceMapping.currency_column))
    && !quotePriceMappingReady;
  const isDocumentReply =
    startDraft.deliverableKind === "document_reply"
    && !startDraft.employeeDecides;
  const documentReplySum =
    measure !== "" && measure !== "__count__" && measure !== "__custom__"
    && !startDraft.discover
    && Boolean(selectedSource?.numeric_columns?.includes(measure));
  const documentReplyLineItemsReady = (() => {
    if (!startDraft.lineItems.trim()) return false;
    try {
      const parsed = JSON.parse(startDraft.lineItems);
      return Boolean(parsed && typeof parsed === "object"
        && Array.isArray(parsed.line_items));
    } catch {
      return false;
    }
  })();
  const quoteGuidedReady =
    quoteLines.length > 0
    && quoteLines.every((line) =>
      isQuoteLineComplete(line, !quoteUseSourcePrices))
    && isThreeLetterCurrency(quoteCurrency)
    && (quoteFreight.trim() === "" || isNonNegativeNumber(quoteFreight))
    && (quoteTax.trim() === "" || isNonNegativeNumber(quoteTax))
    && quotePriceMappingReady;
  const measurementUnitColumnValid = Boolean(measurementUnitColumn)
    && realSourceColumns(selectedSource).includes(measurementUnitColumn)
    && measurementUnitColumn !== measure
    && measurementUnit.toLowerCase() !== "rows";
  const measurementUnitValid = measurementUnit.length <= 24
    && /^[A-Za-zµ°][A-Za-z0-9µ°²³/]*$/.test(measurementUnit);
  const documentReplyCalculationReady = quoteMode === "guided"
    ? quoteGuidedReady
    : quoteMode === "json"
      ? documentReplyLineItemsReady
      : quoteMode === "count"
        ? Boolean(selectedSource) && !startDraft.discover
        : quoteMode === "measurement"
          ? documentReplySum && measurementUnitColumnValid && measurementUnitValid
          : documentReplySum;
  const documentReplySubject =
    quoteMode === "count"
      ? "Requested row count"
      : quoteMode === "sum" || quoteMode === "measurement"
        ? "Requested total" : "Your quote";
  const rowScopeColumnOptions = realSourceColumns(selectedSource);
  const ordinaryAggregatePath = !isDocumentReply
    && !startDraft.lineItems.trim()
    && !startDraft.employeeDecides
    && !startDraft.discover
    && Boolean(selectedSource)
    && (measure === "__count__"
      || (measure !== "" && measure !== "__custom__"
        && Boolean(selectedSource?.numeric_columns?.includes(measure))));
  const rowLabelIdentityColumn = ordinaryAggregatePath
    && rowLabelColumn !== ""
    && rowScopeColumnOptions.includes(rowLabelColumn)
      ? rowLabelColumn
      : undefined;
  const rowScopeApplies = Boolean(selectedSource)
    && !startDraft.employeeDecides
    && !startDraft.discover
    && ((isDocumentReply && (quoteMode === "sum" || quoteMode === "count" || quoteMode === "measurement"))
      || ordinaryAggregatePath);
  const rowScopeIncomplete = rowScopeApplies
    && (rowFilterColumn !== "" || rowFilterValue !== "")
    && (!rowFilterColumn || !rowFilterValue.trim());
  const formulaCandidates = startDraft.discover || isDocumentReply
    ? []
    : startDraft.employeeDecides
      ? selectedSourceKeys
          .map((key) => sources.find((source) => sourceKey(source) === key))
          .filter((source): source is AssignmentSource => Boolean(source))
      : (selectedSource ? [selectedSource] : []);
  const formulaSource = formulaCandidates.length === 1
    && isFormulaXlsxSheet(formulaCandidates[0])
      ? formulaCandidates[0]
      : null;
  const formulaSourceKey = formulaSource ? sourceKey(formulaSource) : "";
  const formulaColumnOptions = realSourceColumns(formulaSource);
  const formulaRowNumber = exactExcelRow(formulaRow);
  const formulaScopeCategory = formulaCategory.trim();
  const formulaScopeUnit = formulaUnit.trim();
  const formulaScopeOutputUnit = formulaOutputUnit.trim();
  const inventoryQuantityChoiceAvailable = Boolean(formulaSource)
    && !startDraft.discover
    && !isDocumentReply;
  const inventoryQuantityChosen = inventoryQuantityChoiceAvailable
    && formulaInventoryQuantity;
  const manualInventoryQuantityChosen = inventoryQuantityChosen
    && !startDraft.employeeDecides;
  const employeeInventoryQuantityChosen = inventoryQuantityChosen
    && startDraft.employeeDecides;
  const formulaFieldsTouched = Boolean(formulaColumn)
    || formulaRow.trim() !== ""
    || formulaScopeCategory !== ""
    || formulaScopeUnit !== ""
    || formulaInventoryQuantity
    || formulaScopeOutputUnit !== "";
  const catalogQuoteActive = startDraft.employeeDecides
    && !startDraft.discover
    && !employeeInventoryQuantityChosen
    && catalogQuoteEnabled;
  const catalogQuoteSelectedSources = employeeSourceKeys
    .map((key) => sources.find((source) => sourceKey(source) === key))
    .filter((source): source is AssignmentSource => Boolean(source));
  const catalogQuoteHasOneSource = catalogQuoteSelectedSources.length === 1
    && !hasStaleSelectedSources;
  const catalogQuoteChatDraftEligible = !chatDraftHasDocuments || (
    chatDraftDocumentsResolved
    && chatDraftDocumentError === null
    && chatDraftResolution.error === null
    && !chatDraftSheetChoiceMissing
    && !chatDraftSourceMismatch
    && catalogQuoteHasOneSource
  );
  const catalogQuoteCanToggle = !chatDraftHasDocuments
    || catalogQuoteEnabled
    || catalogQuoteChatDraftEligible;
  const catalogQuotePriceSource = catalogQuoteHasOneSource
    ? catalogQuoteSelectedSources[0]
    : null;
  const catalogQuotePriceSourceKey = catalogQuotePriceSource
    ? sourceKey(catalogQuotePriceSource)
    : "";
  const catalogQuoteSourceColumns = realSourceColumns(
    catalogQuotePriceSource,
  );
  const catalogQuoteItemColumnReady = catalogQuoteSourceColumns.includes(
    requesterQuoteItemColumn,
  );
  const catalogQuoteHasClearCurrencyColumn = catalogQuoteSourceColumns.some(
    isClearCurrencyColumn,
  );
  const catalogQuoteCurrencyConfirmationRequired =
    Boolean(catalogQuotePriceSource)
    && catalogQuoteSourceColumns.length > 0
    && !catalogQuoteHasClearCurrencyColumn;
  const catalogQuoteSelectedSourceKeys = employeeSourceKeys.join("|");
  const catalogQuoteFreightValue = requesterQuoteFreight.trim();
  const catalogQuoteFreightReady = !catalogQuoteFreightValue
    || isPlainNonNegativeAmount(catalogQuoteFreightValue);
  const catalogQuoteTaxRateValue = requesterQuoteTaxRate.trim();
  const catalogQuoteTaxAmountValue = requesterQuoteTaxAmount.trim();
  const catalogQuoteTaxHasStaleValue = requesterQuoteTaxMode === ""
    && (catalogQuoteTaxRateValue !== "" || catalogQuoteTaxAmountValue !== "");
  const catalogQuoteTaxReady = !catalogQuoteTaxHasStaleValue
    && (requesterQuoteTaxMode === ""
      || (requesterQuoteTaxMode === "rate"
        && isValidTaxRatePercent(catalogQuoteTaxRateValue))
      || (requesterQuoteTaxMode === "amount"
        && isPlainNonNegativeAmount(catalogQuoteTaxAmountValue)));
  const catalogQuoteTaxError = !catalogQuoteTaxReady
    ? requesterQuoteTaxMode === "rate"
      ? "Enter a mentor-approved tax rate greater than 0 and at most 100 "
        + "as a plain percentage (for example 13 or 8.875), without % or "
        + "exponent, or choose no guided tax terms."
      : requesterQuoteTaxMode === "amount"
        ? "Enter the confirmed total tax amount as a nonnegative amount with "
          + "up to two decimal places (for example 130.00), or choose no "
          + "guided tax terms."
        : "Choose a guided tax treatment or clear the tax value."
    : null;
  const catalogQuoteTaxProvided = requesterQuoteTaxMode !== ""
    || catalogQuoteTaxRateValue !== ""
    || catalogQuoteTaxAmountValue !== "";
  const catalogQuoteGuidedTermsProvided =
    Boolean(catalogQuoteFreightValue)
    || requesterQuoteBeforeTax
    || requesterQuoteFreightCurrencyAuthorized
    || catalogQuoteTaxProvided;
  const catalogQuoteTermsMixed =
    catalogQuoteGuidedTermsProvided && Boolean(teachingTerms.trim());
  const catalogQuoteLinesComplete = requesterQuoteLines.length > 0
    && requesterQuoteLines.every((line) =>
      isDecimalString(line.quantity) && isQuoteLineComplete(line, false));
  const catalogQuoteLinesUnique =
    quoteLinesHaveUniqueItems(requesterQuoteLines);
  const catalogQuoteCurrencyReady =
    isThreeLetterCurrency(requesterQuoteCurrency);
  const catalogQuoteLinesReady = catalogQuoteLinesComplete
    && catalogQuoteLinesUnique
    && catalogQuoteCurrencyReady;
  const catalogQuoteReady = catalogQuoteHasOneSource
    && catalogQuoteItemColumnReady
    && catalogQuoteLinesReady
    && catalogQuoteFreightReady
    && catalogQuoteTaxReady
    && !catalogQuoteTermsMixed
    && (!catalogQuoteCurrencyConfirmationRequired
      || requesterQuoteCurrencyConfirmed);
  const formulaSourceSelected = Boolean(formulaSource)
    && (startDraft.employeeDecides
      ? employeeSourceKeys.includes(formulaSourceKey)
      : selectedSourceKey === formulaSourceKey);
  const catalogQuoteFormulaScopeAvailable = Boolean(formulaSource)
    && catalogQuoteActive
    && catalogQuoteHasOneSource
    && catalogQuotePriceSourceKey !== ""
    && formulaSourceKey === catalogQuotePriceSourceKey;
  const catalogQuoteFormulaReuseEligible = catalogQuoteFormulaScopeAvailable
    && catalogQuoteItemColumnReady
    && requesterQuoteLines.length === 1;
  const catalogQuoteFormulaScopeOnlyEligible =
    catalogQuoteFormulaScopeAvailable
    && formulaColumn === ""
    && formulaRow.trim() === "";
  const catalogQuoteFormulaRowOptional =
    catalogQuoteFormulaReuseEligible
    && formulaColumnOptions.includes(formulaColumn);
  const formulaRowDerivedFromItem = catalogQuoteFormulaRowOptional
    && formulaRow.trim() === "";
  const formulaReady = formulaSourceSelected
    && Boolean(formulaScopeCategory)
    && Boolean(formulaScopeUnit)
    && (
      catalogQuoteFormulaScopeOnlyEligible
      || (formulaColumnOptions.includes(formulaColumn)
        && (formulaRowNumber !== null || formulaRowDerivedFromItem))
    );
  const reviewedQuantityReady = formulaReady
    && manualInventoryQuantityChosen
    && Boolean(formulaScopeOutputUnit);
  const employeeInventoryQuantityReady = formulaReady
    && employeeInventoryQuantityChosen;
  const inventoryReplenishmentReady =
    reviewedQuantityReady || employeeInventoryQuantityReady;
  const formulaIncomplete = Boolean(formulaSource)
    && formulaFieldsTouched
    && (!formulaReady
      || (manualInventoryQuantityChosen && !formulaScopeOutputUnit));
  const quoteFormulaIncomplete = formulaIncomplete && !inventoryQuantityChosen;
  const catalogQuoteFormulaScopeHint = catalogQuoteFormulaScopeAvailable
    && !formulaFieldsTouched;
  const publicResearchEligible = startDraft.employeeDecides
    && !startDraft.discover
    && !connectedRead
    && !selectedCorrectsRunId
    && employeeSourceKeys.length === 0
    && !hasStaleSelectedSources;
  const publicResearchActive = publicResearchEligible
    && startDraft.requestPublicTerms;
  const reviewedServiceRateEligible = startDraft.employeeDecides
    && !startDraft.discover
    && !connectedRead
    && employeeSourceKeys.length === 0
    && !hasStaleSelectedSources
    && !selectedCorrectsRunId
    && !publicResearchActive;
  const reviewedServiceRateActive =
    reviewedServiceRateEligible && reviewedServiceRateEnabled;
  const chatDraftQuoteSetupEmployeeReady = startDraft.employeeDecides
    && !startDraft.discover
    && !employeeInventoryQuantityChosen;
  const showChatDraftCatalogQuoteAction = initialChatDraft !== null
    && chatDraftQuoteSetupEmployeeReady
    && catalogQuoteChatDraftEligible;
  const showChatDraftReviewedServiceRateAction = initialChatDraft !== null
    && chatDraftQuoteSetupEmployeeReady
    && !chatDraftHasDocuments
    && reviewedServiceRateEligible;
  const applyCatalogQuoteChoice = (checked: boolean): boolean => {
    if (checked && !catalogQuoteChatDraftEligible) return false;
    setCatalogQuoteEnabled(checked);
    setTeachingTerms("");
    if (checked) setReviewedServiceRateEnabled(false);
    if (!checked) {
      setStartDraft((d) =>
        d.deliverableKind === "document_reply"
          ? { ...d, deliverableKind: "document" }
          : d);
    }
    return true;
  };
  const applyReviewedServiceRateChoice = (checked: boolean): boolean => {
    if (checked && !reviewedServiceRateEligible) return false;
    setReviewedServiceRateEnabled(checked);
    setReviewedServiceCustomer("");
    setTeachingTerms("");
    if (checked) {
      setCatalogQuoteEnabled(false);
      setRequesterQuoteLines((current) => current.slice(0, 1));
      setStartDraft((d) => ({
        ...d,
        deliverableKind: "document_reply",
      }));
    } else {
      setStartDraft((d) =>
        d.deliverableKind === "document_reply"
          ? { ...d, deliverableKind: "document" }
          : d);
    }
    return true;
  };
  const openTaskOptions = () => {
    if (taskOptionsRef.current) taskOptionsRef.current.open = true;
  };
  const cancelPendingQuoteSetupChecklistFocus = () => {
    if (!pendingQuoteSetupChecklistRef.current) return;
    pendingQuoteSetupFocusRef.current = null;
    pendingQuoteSetupChecklistRef.current = null;
  };
  const requestQuoteSetupFocus = (kind: "price-list" | "service-rate") => {
    pendingQuoteSetupFocusRef.current = kind;
    pendingQuoteSetupChecklistRef.current = null;
    setQuoteSetupFocusRequest((current) => current + 1);
  };
  const openCatalogQuoteSetup = () => {
    if (!showChatDraftCatalogQuoteAction) return;
    if (!catalogQuoteActive && !applyCatalogQuoteChoice(true)) return;
    openTaskOptions();
    requestQuoteSetupFocus("price-list");
  };
  const openReviewedServiceRateSetup = () => {
    if (!showChatDraftReviewedServiceRateAction) return;
    if (!reviewedServiceRateActive && !applyReviewedServiceRateChoice(true)) {
      return;
    }
    openTaskOptions();
    requestQuoteSetupFocus("service-rate");
  };
  const requestedOutput = !employeeInventoryQuantityChosen
    && (
      startDraft.deliverableKind === "document"
      || startDraft.deliverableKind === "presentation"
      || ((catalogQuoteActive || reviewedServiceRateActive)
        && startDraft.deliverableKind === "document_reply")
    )
      ? startDraft.deliverableKind
      : undefined;
  const emailAudienceEligible =
    isDocumentReply
    || requestedOutput === "document_reply"
    || (
      !startDraft.employeeDecides
      && startDraft.deliverableKind === "email_draft"
    );
  useEffect(() => {
    if (!emailAudienceEligible) setEmailAudience("");
  }, [emailAudienceEligible]);
  useEffect(() => {
    setRequesterQuoteItemColumn("");
  }, [
    catalogQuotePriceSourceKey,
    catalogQuoteSelectedSourceKeys,
    catalogQuoteSourceColumns.join("|"),
  ]);

  useEffect(() => {
    setRequesterQuoteCurrencyConfirmed(false);
    setRequesterQuoteFreight("");
    setRequesterQuoteBeforeTax(false);
    setRequesterQuoteTaxMode("");
    setRequesterQuoteTaxRate("");
    setRequesterQuoteTaxAmount("");
  }, [
    catalogQuoteEnabled,
    reviewedServiceRateEnabled,
    catalogQuotePriceSourceKey,
    catalogQuoteSelectedSourceKeys,
    requesterQuoteCurrency,
    startDraft.employeeDecides,
    startDraft.discover,
    employeeInventoryQuantityChosen,
  ]);

  useEffect(() => {
    setRequesterQuoteTaxAmount("");
  }, [requesterQuoteFreight, requesterQuoteLines]);

  useEffect(() => {
    setRequesterQuoteFreightCurrencyAuthorized(false);
  }, [
    catalogQuoteEnabled,
    catalogQuotePriceSourceKey,
    catalogQuoteSelectedSourceKeys,
    requesterQuoteCurrency,
    startDraft.employeeDecides,
    startDraft.discover,
    startDraft.deliverableKind,
    quoteMode,
    employeeInventoryQuantityChosen,
    requesterQuoteLines,
  ]);

  useEffect(() => {
    setFormulaColumn("");
    setFormulaRow("");
    setFormulaCategory("");
    setFormulaUnit("");
    setFormulaInventoryQuantity(false);
    setFormulaOutputUnit("");
  }, [formulaSourceKey]);

  const [planningFailure, setPlanningFailure] = useState<{
    draft: typeof startDraft;
    message: string;
  } | null>(null);
  const planningFailureAlertRef = useRef<HTMLDivElement>(null);
  const lastFocusedFailureRef = useRef<typeof planningFailure>(null);
  const [artifactContentError, setArtifactContentError] = useState<{
    detail: string;
  } | null>(null);
  const artifactAdvancedRef = useRef<HTMLDetailsElement>(null);
  const artifactContentRef = useRef<HTMLTextAreaElement>(null);
  const lastFocusedArtifactContentErrorRef = useRef<typeof artifactContentError>(
    null,
  );
  const outboundRecipient = startDraft.recipient.trim();
  const calculationsConfigured = Boolean(
    startDraft.expression.trim() || startDraft.lineItems.trim(),
  );
  const conditionsConfigured = Boolean(
    startDraft.correlation.trim() || missingFact.trim(),
  );
  const standingRecipientsList = standingRecipients
    .split(/[,\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  const standingMaxValue = Number(standingMax);
  const standingAuthorityActive = Number.isInteger(standingMaxValue)
    && standingMaxValue > 0
    && standingRecipientsList.length > 0;
  const standingFieldsStarted = Boolean(
    standingRecipients.trim() || standingMax.trim(),
  );
  const sendPermissionsConfigured = Boolean(
    outboundRecipient || standingFieldsStarted,
  );
  const sendPermissionsApply = !startDraft.employeeDecides
    && !isDocumentReply
    && !reviewedQuantityReady;
  const advancedConfigured = Boolean(
    startDraft.content.trim()
    || calculationsConfigured
    || conditionsConfigured
    || sendPermissionsConfigured,
  );
  const showLineItemsField = !isDocumentReply || quoteMode === "json";
  const showGuidedDocumentSourceNote =
    startDraft.deliverableKind === "document"
    && !startDraft.employeeDecides
    && !startDraft.discover
    && Boolean(selectedSource)
    && (startDraft.content.trim() !== "" || artifactContentError !== null);

  useEffect(() => {
    if (!planningFailure || pendingLaunch || busy) {
      return;
    }
    const alert = planningFailureAlertRef.current;
    if (!alert || lastFocusedFailureRef.current === planningFailure) {
      return;
    }
    lastFocusedFailureRef.current = planningFailure;
    alert.focus();
    alert.scrollIntoView?.({ block: "nearest" });
  }, [planningFailure, pendingLaunch, busy]);

  useEffect(() => {
    if (!artifactContentError || busy) return;
    if (lastFocusedArtifactContentErrorRef.current === artifactContentError) {
      return;
    }
    const input = artifactContentRef.current;
    if (!input) return;
    lastFocusedArtifactContentErrorRef.current = artifactContentError;
    if (taskOptionsRef.current) taskOptionsRef.current.open = true;
    if (artifactAdvancedRef.current) artifactAdvancedRef.current.open = true;
    input.focus();
    input.scrollIntoView?.({ block: "center" });
  }, [artifactContentError, busy]);

  useEffect(() => {
    const kind = pendingQuoteSetupFocusRef.current;
    if (!kind) return;
    const waitingChecklist = pendingQuoteSetupChecklistRef.current;
    if (waitingChecklist) {
      const checklist = sourceChecklistRef.current;
      const activeElement = document.activeElement;
      const checklistHasFocus = checklist !== null
        && checklist === waitingChecklist
        && (activeElement === checklist
          || checklist.contains(activeElement));
      if (!taskOptionsRef.current?.open || !checklistHasFocus) {
        pendingQuoteSetupFocusRef.current = null;
        pendingQuoteSetupChecklistRef.current = null;
        return;
      }
    }
    let target: HTMLElement | null = null;
    let waitForSourceOptions = false;
    if (kind === "service-rate") {
      target = reviewedServiceItemIdRef.current;
    } else if (catalogQuoteHasOneSource) {
      target = catalogQuoteItemColumnRef.current;
    } else if (startDraft.employeeDecides && !startDraft.discover) {
      const checklist = sourceChecklistRef.current;
      if (!checklist) return;
      const firstSourceOption = checklist.querySelector<HTMLInputElement>(
        'input[type="checkbox"]:not(:disabled)',
      );
      target = firstSourceOption || checklist;
      waitForSourceOptions = !firstSourceOption && sourcesLoading;
    } else {
      const select = newAssignmentSourceRef.current;
      target = select && !select.disabled ? select : null;
    }
    if (!target) return;
    if (waitForSourceOptions) {
      pendingQuoteSetupChecklistRef.current = target;
    } else {
      pendingQuoteSetupFocusRef.current = null;
      pendingQuoteSetupChecklistRef.current = null;
    }
    target.focus();
    target.scrollIntoView?.({ block: "nearest" });
  }, [
    quoteSetupFocusRequest,
    catalogQuoteActive,
    reviewedServiceRateActive,
    catalogQuoteHasOneSource,
    startDraft.employeeDecides,
    startDraft.discover,
    sourcesLoading,
    sources.length,
  ]);

  const guidedQuoteTermsActive = catalogQuoteActive || reviewedServiceRateActive;
  const guidedQuoteTermsMixed = guidedQuoteTermsActive && catalogQuoteTermsMixed;
  const reviewedServiceRateLine = requesterQuoteLines.length === 1
    ? requesterQuoteLines[0]
    : null;
  const reviewedServiceRateReady = reviewedServiceRateActive
    && reviewedServiceRateLine !== null
    && isDecimalString(reviewedServiceRateLine.quantity)
    && isQuoteLineComplete(reviewedServiceRateLine, false)
    && reviewedServiceRateLine.price_basis.trim() === "rate"
    && isThreeLetterCurrency(requesterQuoteCurrency)
    && Boolean(catalogQuoteFreightValue)
    && catalogQuoteFreightReady
    && (requesterQuoteBeforeTax || requesterQuoteTaxMode !== "")
    && catalogQuoteTaxReady
    && !guidedQuoteTermsMixed;

  useEffect(() => {
    if (reviewedServiceRateEligible || !reviewedServiceRateEnabled) return;
    setReviewedServiceRateEnabled(false);
    setReviewedServiceCustomer("");
    setTeachingTerms("");
    setStartDraft((draft) =>
      draft.deliverableKind === "document_reply"
        ? { ...draft, deliverableKind: "document" }
        : draft);
  }, [reviewedServiceRateEligible, reviewedServiceRateEnabled]);

  useEffect(() => {
    if (publicResearchActive) return;
    setStartDraft((draft) => {
      const resetBrief = draft.deliverableKind === "research_brief";
      if (!draft.requestPublicTerms && !draft.publicSearchPublisherDomain && !resetBrief) return draft;
      return {
        ...draft,
        requestPublicTerms: false,
        publicSearchPublisherDomain: "",
        deliverableKind: resetBrief ? "document" : draft.deliverableKind,
      };
    });
  }, [
    publicResearchActive, startDraft.deliverableKind,
    startDraft.requestPublicTerms, startDraft.publicSearchPublisherDomain,
  ]);

  const start = async () => {
    const sourceRefreshGenerationAtStart = sourceRefreshGeneration.current;
    setBusy(true);
    setError(null);
    setPlanningFailure(null);
    setArtifactContentError(null);
    try {
      if (!launchReady || pendingLaunch) {
        throw new Error("Check the original submission before starting another task.");
      }
      if (initialChatDraft && chatDraftAgentMissing) {
        setError("Choose an employee before starting this chat draft.");
        setBusy(false);
        return;
      }
      if (initialChatDraft && !chatDraftDocumentsResolved) {
        setError(
          chatDraftDocumentError
            ?? "Checking chat draft documents for this task. Wait for the data catalog before starting.",
        );
        setBusy(false);
        return;
      }
      if (initialChatDraft && chatDraftHasDocuments && chatDraftResolution.error) {
        setError(chatDraftResolution.error);
        setBusy(false);
        return;
      }
      if (initialChatDraft && chatDraftHasDocuments && chatDraftSheetChoiceMissing) {
        setError("Choose a sheet for each uploaded workbook before starting.");
        setBusy(false);
        return;
      }
      if (chatDraftSourceMismatch) {
        setError(CHAT_DRAFT_SOURCE_MISMATCH_MESSAGE);
        setBusy(false);
        return;
      }
      if (rowScopeIncomplete) {
        setError("Enter an exact row scope value, or choose all rows.");
        setBusy(false);
        return;
      }
      if (formulaIncomplete) {
        setError(
          manualInventoryQuantityChosen
            ? "Complete the reviewed inventory quantity formula details, "
              + "including the reviewed output unit, or clear them before "
              + "starting."
            : employeeInventoryQuantityChosen
              ? "Complete all inventory quantity formula details, or clear "
                + "them before starting."
              : "Complete all quote formula details, or clear them before starting."
        );
        setBusy(false);
        return;
      }
      if (reviewedServiceRateActive && !reviewedServiceRateReady) {
        setError(
          "Use exactly one service line, complete its service ID, positive "
          + "quantity and unit, choose rate as the price basis, and enter a "
          + "three-letter currency. Its service ID is used automatically as "
          + "Required qualification."
        );
        setBusy(false);
        return;
      }
      if (catalogQuoteActive && !catalogQuoteReady) {
        setError(
          !catalogQuoteHasOneSource
            ? "Select exactly one source for a catalog quote."
            : !catalogQuoteItemColumnReady
              ? "Choose an Item ID column from the selected source for a "
                + "catalog quote."
              : !catalogQuoteLinesUnique
                ? "Use a unique item ID for each requester quote line."
              : !catalogQuoteLinesComplete || !catalogQuoteCurrencyReady
                ? "Complete item ID, quantity, unit, and price basis for every "
                  + "requester quote line, and enter a three-letter currency."
                : !catalogQuoteFreightReady
                  ? "Enter freight as a nonnegative amount with up to two "
                    + "decimal places, or leave it blank."
                  : !catalogQuoteTaxReady
                    ? catalogQuoteTaxError || "Complete or clear the guided tax selection."
                    : catalogQuoteTermsMixed
                      ? "Clear either the guided freight, freight currency "
                        + "authorization, Quote before tax, or guided tax "
                        + "fields, or the Advanced teaching terms JSON before "
                        + "starting."
                      : "Confirm that the entered quote currency also applies to "
                        + "the selected price-list prices."
        );
        setBusy(false);
        return;
      }
      const chosenSources = startDraft.employeeDecides
        ? employeeSourceKeys
            .map((key) => sources.find(
              (source) => sourceKey(source) === key))
            .filter((source): source is AssignmentSource => Boolean(source))
        : (selectedSource ? [selectedSource] : []);
      const sourceRefs = startDraft.discover || !chosenSources.length
        ? []
        : chosenSources.map((source) => ({
            kind: source.kind,
            document_id: source.document_id || undefined,
            dataset_name: source.dataset_name,
            source: source.source,
            external_id: source.external_id,
            source_version: source.source_version,
            sheet: source.sheet,
            ...(formulaReady
              && formulaColumnOptions.includes(formulaColumn)
              && formulaSourceKey !== ""
              && sourceKey(source) === formulaSourceKey
              ? {
                  formula_column: formulaColumn,
                  ...(formulaRowNumber !== null
                    ? { formula_row: formulaRowNumber }
                    : {}),
                }
              : {}),
          }));
      let parsedTeachingTerms: Record<string, unknown> | undefined;
      if (
        !reviewedServiceRateActive
        && startDraft.employeeDecides
        && teachingTerms.trim()
      ) {
        try {
          const parsed = JSON.parse(teachingTerms);
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            throw new Error("teaching terms must be a JSON object");
          }
          parsedTeachingTerms = parsed;
        } catch (err) {
          setError(
            err instanceof Error ? err.message : "Invalid teaching terms");
          setBusy(false);
          return;
        }
      }
      if (guidedQuoteTermsActive && catalogQuoteGuidedTermsProvided) {
        let catalogQuoteTaxTerms: Record<string, string> = {};
        if (requesterQuoteTaxMode === "rate") {
          const taxRate = percentToExactDecimal(requesterQuoteTaxRate);
          if (taxRate) {
            catalogQuoteTaxTerms = { tax_basis: "rate", tax_rate: taxRate };
          }
        } else if (requesterQuoteTaxMode === "amount") {
          catalogQuoteTaxTerms = {
            tax_basis: "amount",
            tax_amount: requesterQuoteTaxAmount.trim(),
          };
        }
        parsedTeachingTerms = {
          currency: requesterQuoteCurrency.trim().toUpperCase(),
          ...(catalogQuoteFreightValue
            ? { freight: catalogQuoteFreightValue }
            : {}),
          ...(requesterQuoteBeforeTax
            ? { tax_basis: "none" }
            : catalogQuoteTaxTerms),
        };
      }
      const taskContext = {
        ...(businessContext.trim()
          ? { business_category: businessContext.trim() }
          : {}),
        ...(emailAudienceEligible && emailAudience.trim()
          ? { audience: emailAudience.trim() }
          : {}),
        ...(qualification.trim()
          ? { qualification: qualification.trim() }
          : {}),
        ...(taskScope.trim() ? { task_scope: taskScope.trim() } : {}),
        ...(formulaReady
          ? {
              formula_scope: {
                task: inventoryReplenishmentReady
                  ? "inventory_replenishment"
                  : "quote",
                category: formulaScopeCategory,
                unit: formulaScopeUnit,
              },
            }
          : {}),
      };
      if (startDraft.employeeDecides) {
        const authorizedActions = ["retrieve", "calculate"];
        if (connectedRead) authorizedActions.push(connectedRead);
        const publisherDomain = startDraft.publicSearchPublisherDomain.trim().toLowerCase();
        const servicePayload = reviewedServiceRateActive ? {
          objective: startDraft.objective,
          agent_id: payloadAgentId,
          task_context: {
            ...(businessContext.trim()
              ? { business_category: businessContext.trim() }
              : {}),
            ...(emailAudienceEligible && emailAudience.trim()
              ? { audience: emailAudience.trim() }
              : {}),
            ...(taskScope.trim() ? { task_scope: taskScope.trim() } : {}),
            qualification: reviewedServiceRateLine!.item_id.trim(),
            ...(reviewedServiceCustomer.trim()
              ? { customer: reviewedServiceCustomer.trim() }
              : {}),
          },
          quote_lines: [{
            item_id: reviewedServiceRateLine!.item_id.trim(),
            quantity: reviewedServiceRateLine!.quantity.trim(),
            unit: reviewedServiceRateLine!.unit.trim(),
            pack_size: "1",
            price_basis: "rate",
            currency: requesterQuoteCurrency.trim().toUpperCase(),
          }],
          teaching_terms: parsedTeachingTerms,
          use_reviewed_service_price: true,
          requested_output: "document_reply",
          budget: { max_steps: 20 },
          use_model: false,
        } : null;
        const payload = servicePayload || {
          objective: startDraft.objective,
          agent_id: payloadAgentId,
          sources: sourceRefs,
          source_scope: startDraft.discover
            ? { query: startDraft.scopeQuery }
            : undefined,
          ...(publicResearchActive
            ? {
                request_public_terms: true,
                ...(publisherDomain ? { public_search_publisher_domain: publisherDomain } : {}),
              }
            : {}),
          task_context: taskContext,
          authorized_actions: authorizedActions,
          teaching_terms: parsedTeachingTerms,
          ...(selectedCorrectsRunId
            ? { corrects_run_id: selectedCorrectsRunId }
            : {}),
          ...(catalogQuoteActive
            ? {
                quote_item_column: requesterQuoteItemColumn,
                quote_lines: requesterQuoteLines.map((line) => ({
                  item_id: line.item_id.trim(),
                  quantity: line.quantity.trim(),
                  unit: line.unit.trim(),
                  price_basis: line.price_basis.trim(),
                  pack_size: "1",
                  currency: requesterQuoteCurrency.trim().toUpperCase(),
                })),
                ...(catalogQuoteCurrencyConfirmationRequired
                  && requesterQuoteCurrencyConfirmed
                  ? {
                      confirmed_price_currency:
                        requesterQuoteCurrency.trim().toUpperCase(),
                    }
                  : {}),
              }
            : {}),
          ...(publicResearchActive && startDraft.deliverableKind === "research_brief"
            ? { requested_output: "research_brief" }
            : requestedOutput
              ? { requested_output: requestedOutput }
              : {}),
          budget: {max_steps: 20},
          use_model: true,
        };
        const scope = await currentLaunchScope();
        if (
          chatDraftHasDocuments
          && (
            sourceRefreshGeneration.current !== sourceRefreshGenerationAtStart
            || chatDraftSourceGuardRef.current !== null
          )
        ) {
          throw new Error(CHAT_DRAFT_SOURCE_MISMATCH_MESSAGE);
        }
        const intent = beginLaunchIntent(scope, payload, "employee_objective");
        setPendingLaunch(intent);
        let result: any;
        try {
          result = await runLaunchIntent(intent, "submit");
        } catch (err) {
          if (isConnectedReadPlanningUnavailable(err)) {
            const discarded = await runLaunchIntent(intent, "discard");
            if (discarded.cancelled === true) {
              finishLaunchIntent(intent);
              setPendingLaunch(null);
              setPlanningFailure({
                draft: startDraft,
                message: userFacingError(err, "No records were read."),
              });
              return;
            }
          }
          throw err;
        }
        finishLaunchIntent(intent);
        setPendingLaunch(null);
        if (result.cancelled === true) {
          setNotice("The original submission was discarded. No task was started.");
          return;
        }
        setStartDraft({
          objective: "",
          deliverableKind: "document",
          content: "",
          recipient: "",
          expression: "",
          lineItems: "",
          correlation: "",
          discover: false,
          scopeQuery: "",
          employeeDecides: false,
          requestPublicTerms: false,
          publicSearchPublisherDomain: "",
        });
        setConnectedRead("");
        setEmailAudience("");
        const firstKey = !initialChatDraft && sources[0]
          ? sourceKey(sources[0])
          : "";
        guidedSourceChanged.current = false;
        setAutomaticSourceKey(firstKey);
        setSelectedSourceKeys(firstKey ? [firstKey] : []);
        setCorrectsRunId("");
        setRowFilterColumn("");
        setRowLabelColumn("");
        setRowFilterValue("");
        setFormulaColumn("");
        setFormulaRow("");
        setFormulaCategory("");
        setFormulaUnit("");
        setFormulaInventoryQuantity(false);
        setFormulaOutputUnit("");
        setQuotePriceCurrencyMode("column");
        setQuotePriceCurrencyConfirmed(false);
        setCatalogQuoteEnabled(false);
        setReviewedServiceRateEnabled(false);
        setRequesterQuoteLines([emptyQuoteLine()]);
        setRequesterQuoteItemColumn("");
        setRequesterQuoteCurrency("");
        setRequesterQuoteCurrencyConfirmed(false);
        setRequesterQuoteFreight("");
        setRequesterQuoteFreightCurrencyAuthorized(false);
        setRequesterQuoteBeforeTax(false);
        setRequesterQuoteTaxMode("");
        setRequesterQuoteTaxRate("");
        setRequesterQuoteTaxAmount("");
        if (guidedQuoteTermsActive) setTeachingTerms("");
        if (reviewedServiceRateActive) setReviewedServiceCustomer("");
        setSelected(result.run_id);
        await refreshList();
        await refreshDetail(result.run_id);
        return;
      }
      const payload: Parameters<typeof createAssignment>[0] = {
        objective: startDraft.objective,
        agent_id: payloadAgentId,
        sources: sourceRefs,
        discover: startDraft.discover,
        source_scope: startDraft.discover
          ? { query: startDraft.scopeQuery }
          : undefined,
        deliverables: isDocumentReply
          ? [
              { kind: "document", description: startDraft.objective },
              {
                kind: "email_draft",
                description: "Reply for review",
                subject: documentReplySubject,
                reply_from_total: true,
              },
            ]
          : [{
              kind: startDraft.deliverableKind || "document",
              description: startDraft.objective,
              content: startDraft.content.trim() || undefined,
            }],
        task_context: taskContext,
        ...(reviewedQuantityReady
          ? { authorized_actions: ["retrieve", "calculate"] }
          : {}),
        ...(selectedCorrectsRunId
          ? { corrects_run_id: selectedCorrectsRunId }
          : {}),
      };
      const measureValue = measure === "__custom__"
        ? customMeasure.trim()
        : measure;
      const aggregateFilters = rowScopeApplies && rowFilterColumn
        ? [{ column: rowFilterColumn, operator: "eq", value: rowFilterValue }]
        : undefined;
      if (isDocumentReply) {
        if (quoteMode === "guided") {
          if (!quoteGuidedReady) {
            setError(
              quoteUseSourcePrices && !quotePriceMappingReady
                ? quotePriceModeConfirmed
                  ? "Choose an item column and price column, then "
                    + "confirm the entered quote currency before starting."
                  : "Choose three different source columns for item, price "
                    + "and currency before starting."
                : "Complete every quote item line and enter a three-letter "
                  + "currency. Leave freight and tax blank to confirm during "
                  + "review, or enter 0 when none."
            );
            setBusy(false);
            return;
          }
          const currency = quoteCurrency.trim().toUpperCase();
          payload.calculation = {
            line_items: quoteLines.map((line) => ({
              item_id: line.item_id.trim(),
              quantity: line.quantity.trim(),
              unit: line.unit.trim(),
              pack_size: "1",
              ...(quoteUseSourcePrices
                ? {}
                : { unit_price: line.unit_price.trim() }),
              price_basis: line.price_basis.trim(),
              currency,
            })),
            ...(quoteUseSourcePrices
              ? {
                  price_lookup: quotePriceModeConfirmed
                    ? {
                        item_column: quotePriceMapping.item_column,
                        price_column: quotePriceMapping.price_column,
                        confirmed_price_currency: currency,
                      }
                    : {
                        item_column: quotePriceMapping.item_column,
                        price_column: quotePriceMapping.price_column,
                        currency_column: quotePriceMapping.currency_column,
                      },
                }
              : {}),
            currency,
            ...(quoteFreight.trim() === ""
              ? {}
              : { freight: quoteFreight.trim() }),
            ...(quoteTax.trim() === ""
              ? {}
              : { tax: { basis: "amount", amount: quoteTax.trim() } }),
          };
        } else if (quoteMode === "json") {
          if (!startDraft.lineItems.trim()) {
            setError(
              "Enter the advanced quote calculation JSON or switch mode."
            );
            setBusy(false);
            return;
          }
          try {
            const parsed = JSON.parse(startDraft.lineItems);
            if (!parsed || typeof parsed !== "object" || !Array.isArray(
              parsed.line_items
            )) {
              throw new Error("quote calculation needs a line_items array");
            }
            payload.calculation = parsed;
          } catch (err) {
            setError(
              err instanceof Error
                ? `Quote calculation JSON is invalid: ${err.message}`
                : "Quote calculation JSON is invalid"
            );
            setBusy(false);
            return;
          }
        } else if (quoteMode === "count") {
          payload.calculation = {
            aggregate: {
              operation: "count",
              ...(aggregateFilters ? { filters: aggregateFilters } : {}),
            },
          };
        } else {
          if (!documentReplySum) {
            setError(
              "Choose a numeric source column to sum, or switch to item lines."
            );
            setBusy(false);
            return;
          }
          payload.calculation = {
            aggregate: {
              operation: "sum",
              value_column: measure,
              ...(quoteMode === "measurement" ? {
                unit_column: measurementUnitColumn,
                measurement_unit: measurementUnit,
              } : {}),
              ...(aggregateFilters ? { filters: aggregateFilters } : {}),
            },
          };
        }
      } else if (reviewedQuantityReady) {
        payload.calculation = {
          reviewed_quantity: {
            source_step_id: "source-1",
            output_role: "replenishment_quantity",
            output_unit: formulaScopeOutputUnit,
          },
        };
      } else if (startDraft.lineItems.trim()) {
        try {
          const parsed = JSON.parse(startDraft.lineItems);
          if (!parsed || typeof parsed !== "object" || !Array.isArray(
            parsed.line_items
          )) {
            throw new Error("quote calculation needs a line_items array");
          }
          payload.calculation = parsed;
        } catch (err) {
          setError(
            err instanceof Error
              ? `Quote calculation JSON is invalid: ${err.message}`
              : "Quote calculation JSON is invalid"
          );
          setBusy(false);
          return;
        }
      } else if (measureValue) {
        payload.calculation = {
          aggregate: measureValue === "__count__"
            ? {
                operation: "count",
                ...(rowLabelIdentityColumn
                  ? { identity_column: rowLabelIdentityColumn }
                  : {}),
                ...(aggregateFilters ? { filters: aggregateFilters } : {}),
              }
            : {
                operation: "sum",
                value_column: measureValue,
                ...(rowLabelIdentityColumn
                  ? { identity_column: rowLabelIdentityColumn }
                  : {}),
                ...(aggregateFilters ? { filters: aggregateFilters } : {}),
              },
        };
      } else if (startDraft.expression.trim()) {
        payload.calculation = {
          expression: startDraft.expression.trim(),
          bindings: {},
        };
      }
      if (!isDocumentReply && !reviewedQuantityReady) {
        if (startDraft.correlation.trim()) {
          payload.wait = {
            correlation_id: startDraft.correlation.trim(),
            party: "external responder",
            detail: "authorized external reply",
            fact: missingFact.trim() || undefined,
          };
        }
        if (startDraft.recipient.trim()) {
          payload.outbound = {
            to: [startDraft.recipient.trim()],
            subject: startDraft.objective,
          };
        }
        if (process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT) {
          payload.transport = process.env.NEXT_PUBLIC_ASSIGNMENT_TRANSPORT;
        }
        const grantMax = Number(standingMax);
        const grantRecipients = standingRecipients
          .split(/[,\s]+/)
          .map((item) => item.trim())
          .filter(Boolean);
        if (Number.isInteger(grantMax) && grantMax > 0 && grantRecipients.length) {
          payload.standing_authority = {
            actions: ["outbound"],
            max_effects: grantMax,
            recipients: grantRecipients,
          };
        }
      }
      if (!launchReady) throw new Error("Confirm current task access before submitting.");
      const scope = await currentLaunchScope();
      if (
        chatDraftHasDocuments
        && (
          sourceRefreshGeneration.current !== sourceRefreshGenerationAtStart
          || chatDraftSourceGuardRef.current !== null
        )
      ) {
        throw new Error(CHAT_DRAFT_SOURCE_MISMATCH_MESSAGE);
      }
      const intent = beginLaunchIntent(scope, payload);
      setPendingLaunch(intent);
      let result: any;
      try {
        result = await runLaunchIntent(intent, "submit");
      } catch (err) {
        if (isArtifactContentRequired(err)) {
          finishLaunchIntent(intent);
          setPendingLaunch(null);
          const rejectedMessage = userFacingError(
            err,
            "Artifact content is required before starting.",
          ).trim();
          if (artifactAdvancedRef.current) artifactAdvancedRef.current.open = true;
          setArtifactContentError({ detail: rejectedMessage });
          return;
        }
        throw err;
      }
      finishLaunchIntent(intent);
      setPendingLaunch(null);
      if (result.cancelled === true) {
        setNotice("The original submission was discarded. No task was started.");
        return;
      }
      setStartDraft({
        objective: "",
        deliverableKind: "document",
        content: "",
        recipient: "",
        expression: "",
        lineItems: "",
        correlation: "",
        discover: false,
        scopeQuery: "",
        employeeDecides: false,
        requestPublicTerms: false,
        publicSearchPublisherDomain: "",
      });
      setEmailAudience("");
      setCorrectsRunId("");
      const firstKey = !initialChatDraft && sources[0]
        ? sourceKey(sources[0])
        : "";
      guidedSourceChanged.current = false;
      setAutomaticSourceKey(firstKey);
      setSelectedSourceKeys(firstKey ? [firstKey] : []);
      setQuoteMode("guided");
      setQuoteLines([emptyQuoteLine()]);
      setQuoteCurrency("");
      setCatalogQuoteEnabled(false);
      setReviewedServiceRateEnabled(false);
      setRequesterQuoteLines([emptyQuoteLine()]);
      setRequesterQuoteItemColumn("");
      setRequesterQuoteCurrency("");
      setRequesterQuoteCurrencyConfirmed(false);
      setRequesterQuoteFreightCurrencyAuthorized(false);
      setQuoteFreight("");
      setQuoteTax("");
      setQuotePriceMapping({
        item_column: "",
        price_column: "",
        currency_column: "",
      });
      setQuotePriceCurrencyMode("column");
      setQuotePriceCurrencyConfirmed(false);
      setRowFilterColumn("");
      setRowLabelColumn("");
      setRowFilterValue("");
      setFormulaColumn("");
      setFormulaRow("");
      setFormulaCategory("");
      setFormulaUnit("");
      setFormulaInventoryQuantity(false);
      setFormulaOutputUnit("");
      setMeasure("");
      setCustomMeasure("");
      setQualification("");
      setTaskScope("");
      setMissingFact("");
      setStandingRecipients("");
      setStandingMax("");
      setSelected(result.run_id);
      await refreshList();
      await refreshDetail(result.run_id);
    } catch (err) {
      setError(userFacingError(err, "Could not start assignment"));
    } finally {
      setBusy(false);
    }
  };

  const recoverLaunch = async (action: "inspect" | "submit" | "discard") => {
    if (!pendingLaunch) return;
    setBusy(true); setError(null); setNotice(null);
    try {
      const scope = await currentLaunchScope();
      const current = readLaunchIntent(scope);
      if (!current || JSON.stringify(current) !== JSON.stringify(pendingLaunch)) {
        setPendingLaunch(current);
        throw new Error("Task access changed. Inspect the current account's original submission.");
      }
      const result = await runLaunchIntent(current, action);
      finishLaunchIntent(current); setPendingLaunch(null);
      setCorrectsRunId("");
      if (result.cancelled === true) {
        setNotice("The original submission was discarded. No task was started.");
      } else {
        setSelected(result.run_id);
        setEmailAudience("");
        setNotice("The original task was found. No replacement was started.");
        await refreshList(); await refreshDetail(result.run_id);
      }
    } catch (err) { setError(userFacingError(err, "The original submission is still unconfirmed.")); }
    finally { setBusy(false); }
  };

  const downloadArtifact = async (deliverableId: string) => {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await downloadAssignmentDeliverable(
        detail.run_id,
        deliverableId
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(userFacingError(err, "Could not download the artifact"));
    } finally {
      setBusy(false);
    }
  };

  const step = detail ? currentStep(detail) : undefined;
  const budgetStopped = detail ? isBudgetStoppedAssignment(detail) : false;
  const stoppedHasMatchingFailedReceipt = budgetStopped && detail
    ? detail.assignment.steps.some((step) => (
        step.adapter === 'action.registry'
        && step.effect === 'read_only'
        && step.operation_type === 'retrieve'
        && matchingRetrieveOperations(detail, step).some((operation) => operation.status === 'failed')
      ))
    : false;
  const openGaps = detail?.open_gaps ?? [];
  const primaryOpenObligation =
    detail?.employee_job?.open_obligations?.[0] ?? null;
  const answerScopeKey = detail && primaryOpenObligation
    ? answerSelectionScopeKey(
        detail.run_id,
        String(primaryOpenObligation.question_id ?? ""),
      )
    : "";
  const storedAnswerSourceKey = answerScopeKey
    ? answerSourceKeys[answerScopeKey] || ""
    : "";
  const answerSourceKey = storedAnswerSourceKey || defaultAnswerSourceKey;
  const answerSource = sources.find(
    (source) => sourceKey(source) === answerSourceKey
  ) || null;
  const primaryOpenGap = primaryOpenObligation
    ? openGaps.find(
        (gap) =>
          String(gap.question_id) === String(primaryOpenObligation.question_id)
      )
    : undefined;
  const pricePinnedGap = isVerifiedPriceLookupGap(primaryOpenGap);
  const businessDecisionGap = primaryOpenGap?.kind === "business_decision";
  const waitingParty = (step?.waiting?.party as string) || "";
  const uncertain = detail?.assignment.steps.find(
    (s) => s.status === "uncertain"
  );
  const employeeJobOutcome = detail?.employee_job?.business_outcome;
  const waitingForYourAnswer = Boolean(
    detail?.employee_job?.open_obligations?.length
  ) && employeeJobOutcome?.basis === "criteria_not_met";
  const uncertainOperation = uncertain
    ? (detail?.operations || []).find(
        (operation) =>
          uncertain.operation_id &&
          String(operation.operation_id) === String(uncertain.operation_id)
      )
    : undefined;
  const outlookVerificationAvailable = Boolean(
    uncertainOperation?.outlook_verification_available
  );
  const invoiceCommitmentSteps = detail
    ? detail.assignment.steps.filter(isAppliedInvoiceReplyStep)
    : [];
  const recentLinkedCorrections = detail
    ? summaries.filter(
        (item) =>
          item.run_id !== detail.run_id
          && typeof item.corrects_run_id === "string"
          && item.corrects_run_id === detail.run_id
      )
    : [];
  const failedSingleStep = detail
    && detail.assignment.status === "failed"
    && detail.assignment.steps.length === 1
    ? detail.assignment.steps[0]
    : null;
  const failedSingleIsRetrieve = Boolean(
    failedSingleStep
    && failedSingleStep.status === "failed"
    && failedSingleStep.effect === "read_only"
    && failedSingleStep.adapter === "action.registry"
    && failedSingleStep.operation_type === "retrieve"
    && failedSingleStep.operation_id
  );
  const failedSingleBillReview = Boolean(
    failedSingleIsRetrieve
    && failedSingleStep
    && (detail?.operations || []).some((operation) =>
      operation.step_id === failedSingleStep.step_id
      && operation.operation_id === failedSingleStep.operation_id
      && operation.type === "retrieve"
      && operation.status === "failed"
      && operation.review_code === "bill_item_unlinked")
  );
  const eligibleFormulaProofSteps = detail
    ? detail.assignment.steps.filter((s) =>
        s.status === "applied"
        && !s.historical_result
        && Boolean(s.formula_proof)
      )
    : [];
  const formulaReviewAvailable = Boolean(
    detail?.can_review_formula === true
    && eligibleFormulaProofSteps.length
  );
  const completedWithCurrentFreightGuidance = Boolean(
    detail?.assignment.status === "completed"
    && detail
    && hasCurrentAppliedReviewedFreight(detail)
  );
  const quoteFreightFormulaReviewStep =
    detail
    && detail.can_review_formula === true
    && detail.task_version
    && !budgetStopped
    && !uncertain
    && openGaps.length === 1
    && openGaps[0].concept === "quote_freight"
    && eligibleFormulaProofSteps.length === 1
      ? eligibleFormulaProofSteps[0]
      : null;
  const quoteFreightFormulaReviewGap =
    quoteFreightFormulaReviewStep ? openGaps[0] ?? null : null;
  const quoteFreightFormulaReviewLinked = Boolean(
    quoteFreightFormulaReviewGap
    && quoteFreightFormulaReviewStep
    && quoteFreightFormulaReviewStep.formula_proof?.selected_for_question_id
      === String(quoteFreightFormulaReviewGap.question_id),
  );
  const quoteFreightFormulaReviewPrimaryInOpenQuestion = Boolean(
    quoteFreightFormulaReviewLinked
    && primaryOpenGap
    && quoteFreightFormulaReviewStep?.formula_proof?.selected_for_question_id
      === String(primaryOpenGap.question_id)
    && detail?.employee_job?.open_obligations?.length,
  );
  useEffect(() => {
    if (!linkedRunId || !linkedQuestionId || detail?.run_id !== linkedRunId) return;
    if (
      quoteFreightFormulaReviewLinked
      && quoteFreightFormulaReviewStep
      && quoteFreightFormulaReviewGap
      && String(quoteFreightFormulaReviewGap.question_id)
        === String(linkedQuestionId)
    ) {
      const guidance = document.getElementById(
        `assignment-formula-guidance-${quoteFreightFormulaReviewStep.step_id}`,
      );
      if (guidance) {
        guidance.focus();
        return;
      }
    }
    document.getElementById(`assignment-question-${linkedQuestionId}`)?.focus();
  }, [
    detail,
    linkedRunId,
    linkedQuestionId,
    quoteFreightFormulaReviewGap,
    quoteFreightFormulaReviewLinked,
    quoteFreightFormulaReviewStep,
  ]);
  const formulaCandidateTaskVersion =
    detail
    && detail.can_review_formula === true
    && typeof detail.task_version === "number"
    && Number.isInteger(detail.task_version)
    && detail.task_version > 0
      ? detail.task_version
      : null;
  const renderFormulaGuidance = (
    s: NonNullable<typeof detail>["assignment"]["steps"][number],
    focusable = false,
    quoteFreightGap?: unknown,
  ) => {
    if (!detail || !s.formula_proof || !detail.task_version) return null;
    const eligiblePriceCells = quoteFreightEligiblePriceCells(
      quoteFreightGap,
      s.formula_proof,
    );
    return (
      <FormulaGuidanceControl
        key={`${detail.run_id}:${s.step_id}:formula-guidance`}
        step={s}
        taskVersion={detail.task_version}
        canReview={detail.can_review_formula}
        completed={detail.assignment.status === "completed"}
        focusable={focusable}
        eligiblePriceCells={eligiblePriceCells}
        onSubmit={(payload) =>
          act(
            async () => {
              try {
                const result = await approveFormulaGuidance(detail.run_id, payload);
                setNotice(formulaGuidanceNotice(result));
              } catch (err) {
                // The saved lesson is confirmed, so resolve normally and let
                // act refresh durable detail and list without resubmitting.
                if (!isFormulaFollowthroughConflict(err)) throw err;
                setNotice(formulaFollowthroughConflictNotice());
              }
            },
            detail.run_id
          )
        }
      />
    );
  };
  const renderQuestionResearch = (
    gap: AssignmentDetail["open_gaps"][number],
  ) => {
    if (!detail || detail.can_research_questions !== true) return null;
    if (!isResearchableQuestionGap(gap)) return null;
    const questionId = String(gap.question_id ?? "");
    const expectedTaskVersion = currentResearchTaskVersion(detail.task_version);
    if (!questionId || expectedTaskVersion === null) return null;
    return (
      <MentorQuestionResearch
        key={`${detail.run_id}:${questionId}`}
        evidence={latestQuestionResearchEvidence(gap)}
        earlierEvidence={gap.research_evidence?.slice(0, -1)}
        onSearch={(query, publisherDomain) =>
          researchQuestion(
            detail.run_id,
            questionId,
            expectedTaskVersion,
            query,
            publisherDomain,
          )
        }
      />
    );
  };
  const overviewStatusLabel = detail
    ? budgetStopped
      ? "Stopped"
      : OVERVIEW_STATUS_LABELS[detail.assignment.status]
        || detail.assignment.status
    : "";
  const overviewStatusKey = detail
    ? budgetStopped ? "cancelled" : detail.assignment.status
    : "planned";
  const overviewReadyDeliverables = detail
    && detail.assignment.status === "completed"
    ? detail.assignment.deliverables.filter((deliverable) =>
        canDownloadDeliverable(detail, deliverable))
    : [];
  const overviewReadyDeliverableIds = new Set(
    overviewReadyDeliverables.map((deliverable) => deliverable.deliverable_id),
  );
  const overviewArtifactActions = detail
    ? buildOverviewArtifactActions(
        overviewReadyDeliverables,
        detail.assignment.objective,
      )
    : [];
  const verifiedResult = detail ? verifiedAggregateResult(detail) : null;
  const retrievalOnlyBlocked = detail
    ? isRetrievalOnlyBlockedAssignment(detail)
    : false;
  const modelSetupRequired = detail?.employee_job?.routing_notice?.state
    === "configuration_required"
    && detail?.assignment?.status === "blocked"
    && !budgetStopped
    && !uncertain
    && !failedSingleIsRetrieve
    && !primaryOpenObligation
    && !openGaps.length
    && step?.status !== "awaiting_approval"
    && step?.status !== "waiting"
    && !(formulaReviewAvailable && !completedWithCurrentFreightGuidance);
  const retrievalOnlyGuidance = retrievalOnlyBlocked && !modelSetupRequired
    && !(formulaReviewAvailable && !completedWithCurrentFreightGuidance);
  const overviewNextAction = (() => {
    if (!detail) return "";
    if (budgetStopped) {
      return "Start a new assignment to check the records again.";
    }
    if (uncertain) {
      return outlookVerificationAvailable
        ? "Verify the uncertain send in Outlook before retrying."
        : "Reconcile the uncertain outcome with evidence before retrying.";
    }
    if (failedSingleIsRetrieve) {
      return failedSingleBillReview
        ? "Review the supplier bill and record a reviewer decision."
        : "Review the failed read and record your decision.";
    }
    if (primaryOpenObligation) {
      if (requiresAuthorizedTaxTermsHold(primaryOpenGap)) {
        return "Start a new catalog quote with mentor-approved tax terms.";
      }
      if (pricePinnedGap) {
        return "Choose a source for a new quote, then check its items and terms.";
      }
      if (
        quoteFreightFormulaReviewLinked
        && primaryOpenGap
        && quoteFreightFormulaReviewStep?.formula_proof
          ?.selected_for_question_id === String(primaryOpenGap.question_id)
      ) {
        return "Review and approve the freight estimate.";
      }
      if (businessDecisionGap) {
        return "Open the question and choose the business decision.";
      }
      if (
        primaryOpenGap?.inputs?.answer_contract
        === "guided_quote_component_overlap_choice_v1"
      ) {
        return "Confirm whether the amount is included or separate.";
      }
      if (quoteFreightFormulaReviewStep) {
        return "Review and approve the freight estimate.";
      }
      return "Answer the open question to continue.";
    }
    if (openGaps.length) {
      const firstGap = openGaps[0];
      if (requiresAuthorizedTaxTermsHold(firstGap)) {
        return "Start a new catalog quote with mentor-approved tax terms.";
      }
      if (isVerifiedPriceLookupGap(firstGap)) {
        return "Choose a source for a new quote, then check its items and terms.";
      }
      if (
        firstGap?.inputs?.answer_contract
        === "guided_quote_component_overlap_choice_v1"
      ) {
        return "Confirm whether the amount is included or separate.";
      }
      if (quoteFreightFormulaReviewStep) {
        return "Review and approve the freight estimate.";
      }
      return "Answer the open question to continue.";
    }
    if (step?.status === "awaiting_approval") {
      return "Review and approve the prepared payload.";
    }
    if (step?.status === "waiting") {
      return "Provide the requested response to continue.";
    }
    if (formulaReviewAvailable && !completedWithCurrentFreightGuidance) {
      return "Review the formula and approve mentor guidance.";
    }
    if (modelSetupRequired) {
      return "Open AI Settings to add or enable a model, then resume this job.";
    }
    if (detail.assignment.status === "failed") {
      return "Review the failure and recovery options.";
    }
    if (detail.assignment.status === "completed") {
      return "Review completed work and download any available artifacts.";
    }
    if (detail.assignment.status === "cancelled") {
      return "No further work is needed.";
    }
    if (detail.assignment.status === "planned") {
      return "Start the assignment when ready.";
    }
    if (detail.assignment.status === "running") {
      return "Let the current step finish, or use the run controls below.";
    }
    if (retrievalOnlyGuidance) {
      return "This assignment only read data. No calculation or output was produced. "
        + "Start a new assignment that specifies a calculation or output.";
    }
    return "Continue with the current step.";
  })();
  const resumeButton = detail && !retrievalOnlyGuidance && (
    <Button
      size="sm"
      variant="outline"
      disabled={busy || ["completed", "cancelled", "failed"].includes(
        detail.assignment.status
      )}
      onClick={() => act(() => (
        modelSetupRequired && detail.model_planning_enabled === true
          ? advanceAssignment(detail.run_id, { use_model: true, max_adaptations: 1 })
          : resumeAssignment(detail.run_id)
      ), detail.run_id)}
    >
      <Play className="h-3 w-3" /> Resume
    </Button>
  );

  const openFormulaSetup = () => {
    const setup = formulaSetupRef.current;
    if (!setup) return;
    openTaskOptions();
    setup.open = true;
    setup.focus();
    setup.scrollIntoView?.({ block: "nearest" });
  };
  const ComposerContainer = linkedRunId ? "details" : "div";
  const deliverableKindSelect = (
    <select
      value={
        employeeInventoryQuantityChosen ? "" : startDraft.deliverableKind
      }
      disabled={employeeInventoryQuantityChosen || reviewedServiceRateActive}
      onChange={(e) => {
        const deliverableKind = e.target.value;
        if (
          chatDraftHasDocuments
          && deliverableKind === "document_reply"
          && !catalogQuoteActive
        ) {
          return;
        }
        const guidedDocumentReply =
          deliverableKind === "document_reply"
          && !catalogQuoteActive
          && !chatDraftHasDocuments;
        setStartDraft((d) => ({
          ...d,
          deliverableKind,
          employeeDecides: guidedDocumentReply
            ? false
            : d.employeeDecides,
          discover: guidedDocumentReply
            ? false
            : d.discover,
        }));
        if (guidedDocumentReply) {
          setConnectedRead("");
          setQuoteMode("guided");
          setFormulaInventoryQuantity(false);
          setFormulaOutputUnit("");
          setCatalogQuoteEnabled(false);
        }
        if (guidedDocumentReply
            && (measure === "__count__" || measure === "__custom__")) {
          setMeasure("");
          setCustomMeasure("");
        }
      }}
      className="min-h-11 w-full min-w-0 flex-[1_1_15rem] rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
      aria-label="Deliverable kind"
      data-testid="assignment-deliverable-kind"
    >
      {startDraft.employeeDecides || employeeInventoryQuantityChosen ? (
        <option value="">Answer only (no document)</option>
      ) : null}
      <option value="document">Document</option>
      <option value="presentation">Presentation</option>
      {!startDraft.employeeDecides ? (
        <option value="email_draft">Email draft</option>
      ) : null}
      {!startDraft.employeeDecides
        || catalogQuoteActive
        || reviewedServiceRateActive ? (
        <option value="document_reply">Document + total reply</option>
      ) : chatDraftHasDocuments ? (
        <option value="document_reply" disabled>
          Document + total reply
        </option>
      ) : null}
    </select>
  );
  const taskRulesActive = Boolean(
    (!reviewedServiceRateActive && qualification.trim())
    || taskScope.trim()
    || (!guidedQuoteTermsActive && teachingTerms.trim()),
  );
  const chatDraftSelectedSources = selectedSourceKeys
    .map((key) => sources.find((source) => sourceKey(source) === key))
    .filter((source): source is AssignmentSource => Boolean(source));
  const chatDraftSelectedDocumentLabels = chatDraftSelectedSources.map(
    (source) => sourceLabels.get(sourceKey(source)) || sourceBaseLabel(source),
  );
  const chatDraftActiveConfig = [
    advancedConfigured ? "Advanced" : "",
    sendPermissionsConfigured ? "Send permissions" : "",
    taskRulesActive ? "Task rules" : "",
    guidedQuoteTermsActive ? "Quote terms" : "",
  ].filter(Boolean);
  const objectiveField = (
    <textarea
      id={initialChatDraft ? "assignment-objective-input" : undefined}
      value={startDraft.objective}
      onChange={(e) =>
        setStartDraft((d) => ({ ...d, objective: e.target.value }))
      }
      placeholder="What should the employee do?"
      rows={2}
      className={initialChatDraft
        ? "min-h-11 w-full rounded border px-2 py-2 text-base leading-6 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
        : "w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"}
      aria-label="Assignment objective"
      data-testid="assignment-objective-input"
    />
  );
  const employeeField = (
    <select
      id={initialChatDraft ? "assignment-agent-select" : undefined}
      value={selectedAgentId}
      onChange={(e) => setSelectedAgentId(e.target.value)}
      className={initialChatDraft
        ? "min-h-11 w-full rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
        : "w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"}
      aria-label="Employee"
      data-testid="assignment-agent-select"
    >
      <option value="">No employee selected</option>
      {agents.map((agent) => (
        <option key={agent.id} value={agent.id}>
          {agent.name}{agent.category ? ` · ${agent.category}` : ""}
        </option>
      ))}
    </select>
  );
  const chatDraftQuoteSetupActions = showChatDraftCatalogQuoteAction
    || showChatDraftReviewedServiceRateAction ? (
    <div
      className="flex flex-wrap gap-2"
      role="group"
      aria-label="Quote setup"
      data-testid="assignment-chat-draft-quote-setup-actions"
    >
      {showChatDraftCatalogQuoteAction ? (
        <button
          type="button"
          className="inline-flex min-h-11 items-center rounded border border-slate-300 bg-white px-3 text-sm font-medium text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
          onClick={openCatalogQuoteSetup}
          data-testid="assignment-chat-draft-price-list-quote"
        >
          Set up price-list quote
        </button>
      ) : null}
      {showChatDraftReviewedServiceRateAction ? (
        <button
          type="button"
          className="inline-flex min-h-11 items-center rounded border border-slate-300 bg-white px-3 text-sm font-medium text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
          onClick={openReviewedServiceRateSetup}
          data-testid="assignment-chat-draft-service-rate-quote"
        >
          Set up approved service-rate quote
        </button>
      ) : null}
    </div>
  ) : null;
  const startActions = (
    <div className={initialChatDraft
      ? "flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center"
      : "flex flex-wrap items-center gap-2"}>
      <Button
        size="sm"
        className={initialChatDraft
          ? "min-h-11 w-full px-4 text-base sm:w-auto"
          : undefined}
        disabled={
          busy ||
          (!launchReady || pendingLaunch !== null) ||
          !startDraft.objective.trim() ||
          (!startDraft.discover && !startDraft.employeeDecides
            && !selectedSource) ||
          (startDraft.employeeDecides && !startDraft.discover
            && hasStaleSelectedSources) ||
          (initialChatDraft !== null && chatDraftAgentMissing) ||
          (initialChatDraft !== null && !chatDraftDocumentsResolved) ||
          (initialChatDraft !== null && chatDraftDocumentError !== null) ||
          (initialChatDraft !== null && chatDraftHasDocuments
            && (chatDraftResolution.error !== null
              || chatDraftSheetChoiceMissing
              || chatDraftSourceMismatch)) ||
          (startDraft.discover && !startDraft.scopeQuery.trim()) ||
          (isDocumentReply && !documentReplyCalculationReady) ||
          (catalogQuoteActive && !catalogQuoteReady) ||
          (reviewedServiceRateActive && !reviewedServiceRateReady) ||
          rowScopeIncomplete ||
          formulaIncomplete
        }
        onClick={start}
        data-testid="assignment-start-button"
      >
        <Play className="h-3 w-3" /> Start assignment
      </Button>
      {quoteFormulaIncomplete ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={openFormulaSetup}
          data-testid="assignment-formula-incomplete-action"
        >
          Complete or clear optional formula
        </Button>
      ) : null}
      {catalogQuoteFormulaScopeHint ? (
        <>
          <p
            className="w-full text-[10px] text-muted-foreground"
            data-testid="assignment-formula-scope-hint"
          >
            {"Optional: no formula scope is set. Formula guidance may need "
              + "scope to apply to this quote; you can still start "
              + "without it."}
          </p>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={openFormulaSetup}
            data-testid="assignment-formula-scope-hint-action"
          >
            Add formula scope
          </Button>
        </>
      ) : null}
    </div>
  );
  return (
    <div className={`space-y-3 text-xs text-foreground dark:[color-scheme:dark] ${className}`} data-testid="assignment-panel">
      {pendingLaunch && (
        <div role="status" className="rounded border border-amber-300 bg-amber-50 p-3 space-y-2 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100">
          <p className="font-medium">An original task submission needs confirmation</p>
          <p>{String(pendingLaunch.request.objective)}</p>
          <p>Check it before starting another task. Discarding checks whether it already started.</p>
          <Button disabled={busy} onClick={() => recoverLaunch("inspect")}>Check original submission</Button>
          <Button disabled={busy} onClick={() => recoverLaunch("submit")}>Retry original submission</Button>
          <Button disabled={busy} onClick={() => recoverLaunch("discard")}>Discard pending submission</Button>
        </div>
      )}

      {!initialChatDraft ? (
        <div className="flex items-center justify-between">
          <h3 className="font-semibold text-sm">Assignments</h3>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              refreshList();
              if (selected) refreshDetail(selected);
              if (launchFailed.current) refreshLaunch();
            }}
            aria-label="Refresh assignments"
            title="Refresh assignments. If task access could not be checked, this retries it and keeps your draft."
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      ) : null}

      {error ? (
        <div className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-700 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
          {error}
          {initialChatDraft !== null && launchFailed.current ? (
            <button
              type="button"
              className="mt-2 inline-flex min-h-11 items-center rounded border border-rose-300 bg-white px-3 text-sm font-medium text-rose-800 disabled:opacity-50 dark:border-rose-600 dark:bg-rose-950/40 dark:text-rose-100"
              onClick={refreshLaunch}
              disabled={busy}
              data-testid="assignment-chat-draft-launch-retry"
            >
              Retry task access
            </button>
          ) : null}
        </div>
      ) : null}
      {notice ? (
        <div
          data-testid="assignment-notice"
          role="status"
          className="[overflow-wrap:anywhere] rounded border border-amber-200 bg-amber-50 p-2 text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-100"
        >
          {typeof notice === "string"
            ? notice
            : startDraft.discover || startDraft.employeeDecides
              ? `Uploaded ${notice.uploadedFile}. Check the source settings before starting.`
              : selectedSource
                ? `Uploaded ${notice.uploadedFile}. Currently selected — ${sourceLabels.get(sourceKey(selectedSource)) || sourceBaseLabel(selectedSource)}.`
                : `Uploaded ${notice.uploadedFile}. No source selected. Refresh or search for the file to select it.`}
        </div>
      ) : null}

      <ComposerContainer className={linkedRunId ? "space-y-2" : undefined}>
        {linkedRunId ? (
          <summary className="cursor-pointer font-medium">Start a new assignment</summary>
        ) : null}
      <div className="space-y-1.5 rounded border bg-slate-50 p-2 text-slate-900 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-100" data-testid="assignment-start">
        {initialChatDraft ? (
          <>
            <div
              role="group"
              aria-labelledby="assignment-chat-draft-objective-label"
              className="space-y-1"
              data-testid="assignment-chat-draft-objective"
            >
              <label
                id="assignment-chat-draft-objective-label"
                htmlFor="assignment-objective-input"
                className="block text-sm font-medium"
              >
                Task objective
              </label>
              {objectiveField}
            </div>
            <div className="space-y-1">
              <label
                htmlFor="assignment-agent-select"
                className="block text-sm font-medium"
              >
                Employee
              </label>
              {employeeField}
              {chatDraftQuoteSetupActions}
            </div>
            {chatDraftHasDocuments
              || chatDraftSelectedDocumentLabels.length > 0 ? (
              <div
                className="space-y-1"
                data-testid="assignment-chat-draft-documents"
              >
                <p className="text-sm font-medium">Documents</p>
                {chatDraftDocumentError ? (
                  <div className="space-y-2">
                    <p
                      role="alert"
                      data-testid="assignment-chat-draft-document-error"
                      className="rounded border border-rose-300 bg-rose-50 p-2 text-sm leading-5 text-rose-800 dark:border-rose-700 dark:bg-rose-950/40 dark:text-rose-100"
                    >
                      {chatDraftDocumentError}
                    </p>
                    <button
                      type="button"
                      className="inline-flex min-h-11 items-center rounded border border-slate-300 bg-white px-3 text-sm font-medium text-slate-900 disabled:opacity-50 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      onClick={refreshSources}
                      disabled={sourcesLoading}
                      data-testid="assignment-chat-draft-document-retry"
                    >
                      Retry loading documents
                    </button>
                  </div>
                ) : chatDraftHasDocuments && !chatDraftDocumentsResolved ? (
                  <p
                    role="status"
                    className="text-sm text-muted-foreground"
                    data-testid="assignment-chat-draft-document-loading"
                  >
                    Checking attached documents…
                  </p>
                ) : chatDraftSelectedDocumentLabels.length > 0 ? (
                  <p className="text-sm leading-5 [overflow-wrap:anywhere]">
                    <span data-testid="assignment-chat-draft-document-count">
                      {chatDraftSelectedDocumentLabels.length} selected{" "}
                      {chatDraftSelectedDocumentLabels.length === 1
                        ? "document"
                        : "documents"}
                      :
                    </span>{" "}
                    <span
                      className="font-medium"
                      data-testid="assignment-chat-draft-document-names"
                    >
                      {chatDraftSelectedDocumentLabels.join(", ")}
                    </span>
                  </p>
                ) : chatDraftResolution.sheetGroups.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    No documents selected.
                  </p>
                ) : null}
                {chatDraftHasDocuments && chatDraftCatalogReady
                  ? chatDraftResolution.sheetGroups.map((group) => {
                      const chosen = validChatDraftSheetChoice(
                        group,
                        chatDraftSheetChoices[group.documentId],
                      );
                      const attachmentLabel = group.sources[0]?.file_name
                        || group.sources[0]?.dataset_name
                        || "uploaded workbook";
                      const selectId = `assignment-chat-draft-sheet-${
                        testIdPart(group.documentId)
                      }`;
                      return (
                        <div
                          key={group.documentId}
                          className="space-y-1"
                          data-testid={`assignment-chat-draft-sheet-group-${
                            testIdPart(group.documentId)
                          }`}
                        >
                          <label
                            htmlFor={selectId}
                            className="block text-sm font-medium"
                          >
                            Choose sheet for {attachmentLabel}
                          </label>
                          <select
                            id={selectId}
                            value={chosen ? sourceKey(chosen) : ""}
                            onChange={(event) => {
                              const key = event.target.value;
                              const selected = group.sources.find(
                                (source) => sourceKey(source) === key,
                              );
                              const nextChoices = {
                                ...chatDraftSheetChoices,
                              };
                              if (selected) {
                                nextChoices[group.documentId] = {
                                  key,
                                  version: sourceVersionToken(selected),
                                };
                              } else {
                                delete nextChoices[group.documentId];
                              }
                              setChatDraftSheetChoices(nextChoices);
                              if (chatDraftDocumentsResolved
                                && !chatDraftResolution.error) {
                                setSelectedSourceKeys(
                                  chatDraftSelectedKeys(
                                    chatDraftResolution,
                                    nextChoices,
                                  ),
                                );
                              }
                            }}
                            className="min-h-11 w-full min-w-0 rounded border border-slate-300 bg-white px-2 py-2 text-base text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                            data-testid="assignment-chat-draft-sheet-select"
                          >
                            <option value="">Select a sheet</option>
                            {group.sources.map((source) => {
                              const key = sourceKey(source);
                              return (
                                <option key={key} value={key}>
                                  {sourceLabels.get(key)
                                    || sourceBaseLabel(source)}
                                </option>
                              );
                            })}
                          </select>
                        </div>
                      );
                    })
                  : null}
              </div>
            ) : null}
            {chatDraftAgentMissing ? (
              <p
                className="text-sm leading-5 text-amber-800 dark:text-amber-200"
                data-testid="assignment-chat-draft-agent-notice"
              >
                Choose an employee before starting this chat draft.
              </p>
            ) : null}
            {startActions}
          </>
        ) : null}
        <TaskOptionsDisclosure
          enabled={initialChatDraft !== null}
          ref={taskOptionsRef}
          onToggle={(event) => {
            if (!event.currentTarget.open) {
              cancelPendingQuoteSetupChecklistFocus();
            }
          }}
          summary={(
            <summary
              className="flex min-h-11 cursor-pointer flex-wrap items-center gap-2 rounded px-3 py-2 text-sm font-medium leading-5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500"
              data-testid="assignment-chat-draft-options-summary"
            >
              <span>Task options</span>
              {chatDraftActiveConfig.length ? (
                <span
                  className="rounded-full border border-indigo-300 bg-indigo-50 px-2 py-0.5 text-xs font-medium leading-4 text-indigo-800 dark:border-indigo-500 dark:bg-indigo-950 dark:text-indigo-100"
                  data-testid="assignment-chat-draft-options-active"
                >
                  Active: {chatDraftActiveConfig.join(", ")}
                </span>
              ) : null}
            </summary>
          )}
        >
        <div className="flex flex-wrap items-center justify-between gap-2">
          {!initialChatDraft ? <p className="font-medium">New assignment</p> : null}
          <div className="flex min-w-0 w-full flex-wrap items-center gap-2">
            <form
              className="flex min-w-0 flex-[1_1_16rem] flex-wrap items-center gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                searchSources();
              }}
            >
              <input
                value={sourceQuery}
                onChange={(event) => setSourceQuery(event.target.value)}
                placeholder="Find a file or sheet"
                className="min-h-11 min-w-0 flex-[1_1_10rem] rounded border px-3 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Find data sources"
                data-testid="assignment-source-query"
              />
              <button
                type="submit"
                className="inline-flex min-h-11 shrink-0 items-center rounded px-2 text-sm text-indigo-600 underline disabled:opacity-50 dark:text-indigo-300"
                disabled={!sourceQuery.trim()}
                data-testid="assignment-source-search"
              >
                Find sources
              </button>
            </form>
            <button
              type="button"
              className="inline-flex min-h-11 shrink-0 items-center rounded px-2 text-sm text-indigo-600 underline disabled:opacity-50 dark:text-indigo-300"
              onClick={refreshSources}
              disabled={sourcesLoading}
            >
              {sourcesLoading ? "Refreshing data…" : "Refresh data"}
            </button>
          </div>
        </div>
        {sourceSearchLoading ? (
          <p
            className="text-[10px] text-muted-foreground"
            data-testid="assignment-source-search-status"
          >
            Finding sources…
          </p>
        ) : sourceSearchNotice ? (
          <p
            className="text-[10px] text-muted-foreground"
            data-testid="assignment-source-search-status"
          >
            {sourceSearchNotice}
          </p>
        ) : null}
        {!initialChatDraft && sourceSearchError ? (
          <p
            className="text-[10px] text-rose-700 dark:text-rose-300"
            data-testid="assignment-source-search-error"
          >
            {sourceSearchError}
          </p>
        ) : null}
        {!initialChatDraft ? objectiveField : null}
        {correctionSummaries.length ? (
          <>
            <details className="rounded border bg-white p-1.5 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100">
              <summary className="cursor-pointer text-[10px] font-medium">
                Link a correction
              </summary>
              <div className="mt-1 space-y-1">
                <select
                  value={selectedCorrectsRunId}
                  onChange={(e) => setCorrectsRunId(e.target.value)}
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Corrects assignment"
                  data-testid="assignment-correction-select"
                  disabled={busy || pendingLaunch !== null}
                >
                  <option value="">None</option>
                  {correctionSummaries.map((item) => (
                    <option key={item.run_id} value={item.run_id}>
                      {item.assignment.objective || "Untitled assignment"}
                      {" · "}
                      {item.run_id}
                      {item.assignment.state === "waiting"
                        ? " · waiting for evidence"
                        : ""}
                    </option>
                  ))}
                </select>
                <p className="text-[10px] text-muted-foreground">
                  The original stays unchanged and no settings are copied.
                </p>
              </div>
            </details>
            {selectedCorrectsRunId ? (
              <p
                className="rounded border border-indigo-200 bg-indigo-50 p-1.5 text-[10px] text-indigo-800 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-100"
                data-testid="assignment-correction-reminder"
              >
                This correction will link to run{" "}
                <span className="break-all font-mono">
                  {selectedCorrectsRunId}
                </span>.
                {selectedCorrection?.assignment.state === "waiting"
                  ? " The original stays waiting and can still resume; "
                    + "nothing is copied or cancelled."
                  : " The original stays unchanged and no settings are copied."}
              </p>
            ) : null}
          </>
        ) : null}
        {!initialChatDraft ? employeeField : null}
        <div className="flex items-center gap-1">
          <input
            type="file"
            data-testid="assignment-source-upload"
            aria-label="Upload an authorized source"
            disabled={busy}
            onChange={async (event) => {
              const file = event.target.files?.[0];
              if (!file) return;
              setNotice(null);
              setBusy(true);
              setError(null);
              try {
                await uploadAssignmentSource(file);
                await refreshSources();
                setNotice({ uploadedFile: file.name });
              } catch (err) {
                setError(userFacingError(err, "Source upload failed"));
              } finally {
                setBusy(false);
                event.target.value = "";
              }
            }}
            className="min-w-0 flex-1 text-[10px] text-slate-900 dark:text-slate-100"
          />
        </div>
        <details
          className="min-w-0 rounded border bg-white p-1.5 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
          data-testid="assignment-source-fallback"
        >
          <summary className="cursor-pointer text-sm font-medium">
            Source unavailable?
          </summary>
          <div className="mt-1 space-y-1 [overflow-wrap:anywhere]">
            <ol className="list-decimal space-y-1 pl-4">
              <li>
                See{" "}
                <a
                  className="text-indigo-600 underline dark:text-indigo-300"
                  href="https://github.com/rush86999/atom/tree/main/extensions/selection-evidence#unpacked-install-for-development"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  Selection Evidence extension setup
                </a>{". Open the authorized page in Chrome, select text explicitly, "
                  + "then click Preview selection."}
              </li>
              <li>
                Review the preview, then click Save evidence to save the
                selection as a text file.
              </li>
            </ol>
            <p>Upload the saved text file using the upload above.</p>
          </div>
        </details>
        {startDraft.employeeDecides && !startDraft.discover ? (
          <>
            {chatDraftHasDocuments ? (
              <p
                className="text-sm leading-5 text-slate-600 dark:text-slate-300"
                data-testid="assignment-chat-draft-source-checklist-note"
              >
                Attached chat documents are required and stay selected. Choose
                a sheet above for an uploaded workbook, or reopen the draft
                from chat to change attachments.
              </p>
            ) : null}
            <div
              ref={sourceChecklistRef}
              tabIndex={-1}
              onBlur={(event) => {
                if (
                  pendingQuoteSetupChecklistRef.current !== event.currentTarget
                ) {
                  return;
                }
                const nextFocus = event.relatedTarget as Node | null;
                if (nextFocus && event.currentTarget.contains(nextFocus)) {
                  return;
                }
                cancelPendingQuoteSetupChecklistFocus();
              }}
              role="group"
              className="max-h-28 space-y-1 overflow-auto rounded border bg-white p-1 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
              data-testid="assignment-source-checklist"
              aria-label="Authorized data sources"
            >
            {sources.map((source) => {
              const key = sourceKey(source);
              const label = sourceLabels.get(key) || sourceBaseLabel(source);
              return (
                <label key={key} className="flex items-center gap-1 text-[10px]">
                  <input
                    type="checkbox"
                    data-testid={`assignment-source-checkbox-${testIdPart(
                      source.file_name || source.dataset_name || key)}`}
                    checked={employeeSourceKeys.includes(key)}
                    disabled={chatDraftHasDocuments}
                    onChange={(event) => {
                      if (chatDraftHasDocuments) return;
                      const checked = event.target.checked;
                      if (key === automaticSourceKey) setAutomaticSourceKey("");
                      setSelectedSourceKeys((current) => {
                        const currentAvailable = current.filter(
                          (item) => availableSourceKeys.has(item),
                        );
                        return checked
                          ? Array.from(new Set([...currentAvailable, key]))
                          : currentAvailable.filter((item) => item !== key);
                      });
                    }}
                  />
                  <span>
                    {label}
                    {source.row_count ? ` · ${source.row_count} rows` : ""}
                  </span>
                </label>
              );
            })}
            {hasStaleSelectedSources ? (
              <p className="text-[10px] text-amber-700 dark:text-amber-300">
                Some selected sources are no longer available. Reselect to
                continue.
              </p>
            ) : null}
            </div>
          </>
        ) : (
        <select
          ref={newAssignmentSourceRef}
          value={selectedSource ? selectedSourceKey : ""}
          onChange={(e) => {
            const nextSourceKey = e.target.value;
            if (nextSourceKey !== selectedSourceKey) {
              guidedSourceChanged.current = true;
            }
            setSelectedSourceKey(nextSourceKey);
            setMeasure("");
          }}
          className="w-full min-w-0 max-w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
          aria-label="Authorized data source"
          data-testid="assignment-source-select"
          disabled={startDraft.discover || sourcesLoading || !sources.length}
        >
          {!sources.length ? (
            <option value="">
              {sourcesLoading ? "Loading data…" : "No data available yet"}
            </option>
          ) : !selectedSource ? (
            <option value="">Choose a data source</option>
          ) : null}
          {sources.map((source) => {
            const key = sourceKey(source);
            const label = sourceLabels.get(key) || sourceBaseLabel(source);
            return (
              <option key={key} value={key}>
                {label}
                {source.row_count ? ` · ${source.row_count} rows` : ""}
              </option>
            );
          })}
        </select>
        )}
        {!startDraft.employeeDecides && !startDraft.discover ? (
          <SelectedSourceName
            source={selectedSource}
            testId="assignment-selected-source-name"
            label={selectedSource
              ? sourceLabels.get(sourceKey(selectedSource))
                || sourceBaseLabel(selectedSource)
              : undefined}
          />
        ) : null}
        {formulaSource ? (
          <details
            ref={formulaSetupRef}
            tabIndex={-1}
            className="rounded border bg-white p-1.5 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
            data-testid="assignment-formula-setup"
            aria-label="Quote freight workbook formula"
          >
            <summary className="cursor-pointer text-[10px] font-medium">
              Workbook formula (optional)
            </summary>
            <div className="mt-1 space-y-1">
              <p className="text-[10px] text-muted-foreground">
                {catalogQuoteFormulaRowOptional
                  ? "Choose the formula column, enter the category and "
                    + "measurement unit, and leave Formula row blank to use "
                    + "the item ID's row unless you need an exact row override. "
                  : catalogQuoteFormulaReuseEligible
                    ? "Choose a formula column and enter the category and "
                      + "measurement unit, or leave Formula column and "
                      + "Formula row blank to try matching approved guidance. "
                    : catalogQuoteFormulaScopeAvailable
                      ? "Enter the category and measurement unit to record "
                        + "explicit scope for mentor review. Formulas must be "
                        + "verified per item. Leave Formula column and Formula "
                        + "row blank, or choose a formula column and enter an "
                        + "exact Excel row. "
                      : "Enter the original Excel row and the category and "
                        + "measurement unit that apply to this workbook formula. "}
                {startDraft.employeeDecides
                  ? "For an inventory quantity, the approved mentor lesson "
                    + "supplies the output unit."
                  : "For an inventory quantity, also choose the reviewed "
                    + "output unit below."}
              </p>
              {catalogQuoteFormulaReuseEligible ? (
                <p
                  className="text-[10px] text-muted-foreground"
                  data-testid="assignment-formula-reuse-help"
                >
                  {"Leave Formula column and Formula row blank so matching "
                    + "approved guidance can be tried. Unresolved freight "
                    + "still needs review."}
                </p>
              ) : null}
              <select
                value={formulaColumn}
                onChange={(e) => setFormulaColumn(e.target.value)}
                className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Formula column"
                data-testid="assignment-formula-column-select"
              >
                <option value="">Choose a formula column</option>
                {formulaColumnOptions.map((column) => (
                  <option key={column} value={column}>
                    {column}
                  </option>
                ))}
              </select>
              <input
                type="number"
                value={formulaRow}
                onChange={(e) => setFormulaRow(e.target.value)}
                inputMode="numeric"
                min={1}
                max={EXCEL_MAX_ROW}
                step={1}
                placeholder={catalogQuoteFormulaRowOptional
                  ? "Optional Excel row override (blank uses Item ID)"
                  : "Original Excel row (1-1048576)"}
                className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Formula row"
                data-testid="assignment-formula-row-input"
              />
              {catalogQuoteFormulaRowOptional ? (
                <p
                  className="text-[10px] text-muted-foreground"
                  data-testid="assignment-formula-row-derived-note"
                >
                  Optional override: leave Formula row blank and the item ID
                  determines its exact row, or enter a row to override it.
                </p>
              ) : null}
              <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
                <input
                  value={formulaCategory}
                  onChange={(e) => setFormulaCategory(e.target.value)}
                  placeholder="Category"
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Formula category"
                  data-testid="assignment-formula-category-input"
                />
                <input
                  value={formulaUnit}
                  onChange={(e) => setFormulaUnit(e.target.value)}
                  placeholder="Measurement unit"
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Formula measurement unit"
                  data-testid="assignment-formula-unit-input"
                />
              </div>
              {inventoryQuantityChoiceAvailable ? (
                <div
                  className="space-y-1 rounded border border-emerald-200 bg-emerald-50 p-1 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-100"
                  data-testid="assignment-formula-inventory-quantity-choice"
                >
                  <label className="flex items-start gap-1">
                    <input
                      type="checkbox"
                      checked={formulaInventoryQuantity}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setFormulaInventoryQuantity(checked);
                        if (checked) {
                          setCatalogQuoteEnabled(false);
                          setStartDraft((d) =>
                            d.deliverableKind === "document_reply"
                              ? { ...d, deliverableKind: "document" }
                              : d);
                        }
                        if (!checked) setFormulaOutputUnit("");
                      }}
                      data-testid="assignment-formula-inventory-quantity"
                    />
                    <span>Inventory quantity for replenishment</span>
                  </label>
                  <p className="text-[10px] text-muted-foreground">
                    Retrieve and calculate only; no external effect.
                  </p>
                  {formulaInventoryQuantity ? (
                    startDraft.employeeDecides ? (
                      <p
                        className="text-[10px] text-muted-foreground"
                        data-testid="assignment-formula-output-unit-derived"
                      >
                        The approved mentor lesson supplies the output unit.
                      </p>
                    ) : (
                      <label className="block">
                        <span className="block text-[10px] font-medium">
                          Reviewed output unit
                        </span>
                        <input
                          value={formulaOutputUnit}
                          onChange={(e) => setFormulaOutputUnit(e.target.value)}
                          placeholder="For example: ea"
                          className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                          aria-label="Reviewed output unit"
                          data-testid="assignment-formula-output-unit"
                        />
                      </label>
                    )
                  ) : null}
                </div>
              ) : null}
              {formulaIncomplete ? (
                <p
                  className="text-[10px] text-rose-700 dark:text-rose-300"
                  data-testid="assignment-formula-incomplete"
                >
                  {manualInventoryQuantityChosen
                    ? "Enter the formula column, exact Excel row, category, "
                      + "measurement unit and reviewed output unit, or clear "
                      + "the inventory quantity choice."
                    : employeeInventoryQuantityChosen
                      ? "Enter the formula column, exact Excel row, category "
                        + "and measurement unit, or clear the inventory "
                        + "quantity choice."
                      : catalogQuoteFormulaRowOptional
                        ? "Enter the formula category and measurement unit. "
                          + "Leave Formula row blank to use the item ID's row, "
                          + "or enter an exact Excel row from 1 to 1048576. Or "
                          + "clear all the formula fields."
                        : catalogQuoteFormulaReuseEligible
                          ? "Leave Formula column and Formula row blank and "
                            + "enter the category and measurement unit to try "
                            + "matching approved guidance, or choose a formula "
                            + "column and enter an exact Excel row from 1 to "
                            + "1048576. Or clear all the formula fields."
                          : catalogQuoteFormulaScopeAvailable
                            ? "Enter both the formula category and measurement "
                              + "unit to record explicit scope for mentor "
                              + "review. Formulas must be verified per item. "
                              + "Leave Formula column and Formula row blank, or "
                              + "choose a formula column and enter an exact "
                              + "Excel row from 1 to 1048576. Or clear all the "
                              + "formula fields."
                            : "Choose a formula column, enter an exact Excel row from 1 to "
                              + "1048576, and enter the category and measurement unit. Or "
                              + "clear all four fields."}
                </p>
              ) : null}
            </div>
          </details>
        ) : null}
        {!sourcesLoading && !sources.length ? (
          <p className="text-[10px] text-muted-foreground" data-testid="assignment-empty-source-notice">
            {startDraft.employeeDecides ? "When available, upload a CSV or workbook in " : "Upload a CSV or workbook in "}
            <a className="text-indigo-600 underline dark:text-indigo-300" href="/documents">
              Data
            </a>{startDraft.employeeDecides ? "" : " first"}
            {connectorsEnabled ? (
              <>
                , or connect a source in{" "}
                <a className="text-indigo-600 underline dark:text-indigo-300" href="/integrations">
                  Integrations
                </a>
                .
              </>
            ) : (
              "."
            )}
          </p>
        ) : null}
        {startDraft.employeeDecides ? (
          <ConnectedReadPicker
            value={connectedRead}
            onChange={setConnectedRead}
            disabled={busy || pendingLaunch !== null}
          />
        ) : null}
        {publicResearchEligible ? (
          <div
            className="space-y-1 rounded-md border border-border bg-muted/40 px-3 py-2 dark:bg-muted/20"
            data-testid="assignment-public-research-option"
          >
            <label className="flex items-center gap-2 text-sm font-medium leading-5">
              <input
                type="checkbox"
                checked={startDraft.requestPublicTerms}
                onChange={(e) =>
                  setStartDraft((d) => ({
                    ...d,
                    requestPublicTerms: e.target.checked,
                  }))
                }
                className="h-4 w-4 accent-indigo-600 dark:accent-indigo-400"
                aria-label="Start with public research"
                aria-describedby="assignment-public-research-help"
                data-testid="assignment-public-research-checkbox"
                disabled={busy || pendingLaunch !== null}
              />
              Start with public research
            </label>
            <p
              id="assignment-public-research-help"
              className="text-sm leading-5 text-muted-foreground"
            >
              Atom asks for public search terms before presenting the query
              for approval.
            </p>
            {publicResearchActive ? (
              <label className="block space-y-1 pt-1 text-sm font-medium">
                Publisher domain <span className="font-normal text-muted-foreground">(optional)</span>
                <input
                  type="text"
                  inputMode="url"
                  autoCapitalize="none"
                  spellCheck={false}
                  placeholder="example.org"
                  maxLength={253}
                  value={startDraft.publicSearchPublisherDomain}
                  onChange={(event) => setStartDraft((draft) => ({
                    ...draft, publicSearchPublisherDomain: event.target.value,
                  }))}
                  disabled={busy || pendingLaunch !== null}
                  className="block w-full rounded-md border border-border bg-background px-3 py-1.5 text-sm"
                />
              </label>
            ) : null}
          </div>
        ) : null}
        {startDraft.employeeDecides && !connectedRead && !publicResearchActive
          && !sourcesLoading && !sources.length ? (
          <p className="text-[10px] text-muted-foreground">
            You can save the task now. The employee will ask for an authorized
            source before reading data or preparing a result.
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {chatDraftHasDocuments && !catalogQuoteActive ? (
            <p
              className="w-full text-sm leading-5 text-slate-600 dark:text-slate-300"
              data-testid="assignment-chat-draft-guided-note"
            >
              Document + total reply is locked for chat attachments because it
              switches away from the attached sources. Other task options stay
              available.
            </p>
          ) : null}
          {!publicResearchActive
            ? (!catalogQuoteActive ? deliverableKindSelect : null)
            : null}
          {publicResearchActive && !catalogQuoteActive ? (
            <select
              value={
                employeeInventoryQuantityChosen ? "" : startDraft.deliverableKind
              }
              disabled={employeeInventoryQuantityChosen}
              onChange={(e) => {
                const deliverableKind = e.target.value;
                if (
                  chatDraftHasDocuments
                  && deliverableKind === "document_reply"
                  && !catalogQuoteActive
                ) {
                  return;
                }
                const guidedDocumentReply =
                  deliverableKind === "document_reply"
                  && !catalogQuoteActive
                  && !chatDraftHasDocuments;
                setStartDraft((d) => ({
                  ...d,
                  deliverableKind,
                  employeeDecides: guidedDocumentReply
                    ? false
                    : d.employeeDecides,
                  discover: guidedDocumentReply
                    ? false
                    : d.discover,
                }));
                if (guidedDocumentReply) {
                  setConnectedRead("");
                  setQuoteMode("guided");
                  setFormulaInventoryQuantity(false);
                  setFormulaOutputUnit("");
                  setCatalogQuoteEnabled(false);
                }
                if (guidedDocumentReply
                    && (measure === "__count__" || measure === "__custom__")) {
                  setMeasure("");
                  setCustomMeasure("");
                }
              }}
              className="min-h-11 w-full min-w-0 flex-[1_1_15rem] rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label="Deliverable kind"
              data-testid="assignment-deliverable-kind"
            >
              {startDraft.employeeDecides || employeeInventoryQuantityChosen ? (
                <option value="">Answer only (no document)</option>
              ) : null}
              <option value="document">Document</option>
              <option value="presentation">Presentation</option>
              {!startDraft.employeeDecides ? (
                <option value="email_draft">Email draft</option>
              ) : null}
              {!startDraft.employeeDecides || catalogQuoteActive ? (
                <option value="document_reply">Document + total reply</option>
              ) : chatDraftHasDocuments ? (
                <option value="document_reply" disabled>
                  Document + total reply
                </option>
              ) : null}
              {publicResearchActive ? (
                <option value="research_brief">Research brief (Word)</option>
              ) : null}
            </select>
          ) : null}
          {isDocumentReply ? (
            <>
              <span className="sr-only">Total source</span>
              <select
                value={quoteMode}
                onChange={(e) => {
                  setQuoteMode(
                    e.target.value as "guided" | "json" | "sum" | "count" | "measurement"
                  );
                  setMeasurementUnitColumn("");
                  setMeasurementUnit("");
                }}
                className="min-h-11 w-full min-w-0 flex-[1_1_15rem] rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Total source"
                data-testid="assignment-quote-mode-select"
              >
                <option value="guided">Quote line items</option>
                <option value="sum">Sum source rows</option>
                <option value="count">Count source rows</option>
                <option value="measurement">Sum measurements</option>
                <option value="json">Advanced quote JSON</option>
              </select>
            </>
          ) : (
            <select
              value={measure}
              onChange={(e) => setMeasure(e.target.value)}
              className="min-h-11 w-full min-w-0 flex-[1_1_15rem] rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label="Calculation"
              data-testid="assignment-measure-select"
            >
              <option value="">No calculation / infer</option>
              <option value="__count__">Count rows</option>
              {(selectedSource?.numeric_columns || []).map((column) => (
                <option key={column} value={column}>
                  Sum {column}
                </option>
              ))}
              <option value="__custom__">Other business concept…</option>
            </select>
          )}
        </div>
        {isDocumentReply && (quoteMode === "sum" || quoteMode === "measurement") ? (
          <>
            <select
              value={measure}
              onChange={(e) => {
                const nextMeasure = e.target.value;
                if (nextMeasure === "__count__"
                    || nextMeasure === "__custom__") return;
                setMeasure(nextMeasure);
                setMeasurementUnitColumn("");
                setMeasurementUnit("");
              }}
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label="Calculation"
              data-testid="assignment-measure-select"
            >
              <option value="">Choose a source column to sum</option>
              <option value="__count__" disabled>Count rows</option>
              {(selectedSource?.numeric_columns || []).map((column) => (
                <option key={column} value={column}>
                  Sum {column}
                </option>
              ))}
              <option value="__custom__" disabled>
                Other business concept…
              </option>
            </select>
            {quoteMode === "measurement" ? (
              <>
                <select
                  value={measurementUnitColumn}
                  onChange={(e) => setMeasurementUnitColumn(e.target.value)}
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Unit column"
                  data-testid="assignment-unit-column-select"
                >
                  <option value="">Choose a unit column</option>
                  {realSourceColumns(selectedSource)
                    .filter((column) => column !== measure)
                    .map((column) => (
                      <option key={column} value={column}>
                        {column}
                      </option>
                    ))}
                </select>
                <input
                  value={measurementUnit}
                  onChange={(e) => setMeasurementUnit(e.target.value)}
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  placeholder="Expected unit, e.g. kWh"
                  aria-label="Expected unit"
                  data-testid="assignment-expected-unit-input"
                />
              </>
            ) : null}
          </>
        ) : null}
        {measure === "__custom__" && !isDocumentReply ? (
          <input
            value={customMeasure}
            onChange={(e) => setCustomMeasure(e.target.value)}
            placeholder="Name the measure the business uses (for example Price)"
            className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
            aria-label="Custom measure concept"
            data-testid="assignment-custom-measure-input"
            disabled={isDocumentReply}
          />
        ) : null}
        {rowScopeApplies ? (
          <div
            className="space-y-1 rounded border bg-white p-1.5 text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
            data-testid="assignment-row-scope"
          >
            <div className="flex gap-1">
              <select
                value={rowFilterColumn}
                onChange={(e) => {
                  setRowFilterColumn(e.target.value);
                  setRowFilterValue("");
                }}
                className="min-w-0 flex-1 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Exact row scope column"
                data-testid="assignment-row-scope-column"
              >
                <option value="">All rows</option>
                {rowScopeColumnOptions.map((column) => (
                  <option key={column} value={column}>
                    {column}
                  </option>
                ))}
              </select>
              {rowFilterColumn ? (
                <input
                  value={rowFilterValue}
                  onChange={(e) => setRowFilterValue(e.target.value)}
                  placeholder="Exact value (case-sensitive)"
                  className="min-w-0 flex-1 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Exact row scope value"
                  data-testid="assignment-row-scope-value"
                />
              ) : null}
            </div>
            {ordinaryAggregatePath ? (
              <div className="space-y-1">
                <select
                  value={rowLabelColumn}
                  onChange={(e) => setRowLabelColumn(e.target.value)}
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Row label column"
                  data-testid="assignment-row-label-column"
                >
                  <option value="">Automatic</option>
                  {rowScopeColumnOptions.map((column) => (
                    <option key={column} value={column}>
                      {column}
                    </option>
                  ))}
                </select>
                <p className="text-[10px] text-muted-foreground">
                  Selected label values appear in the report. Choose only
                  shareable labels.
                </p>
              </div>
            ) : null}
            <p
              className="text-[10px] text-muted-foreground"
              data-testid="assignment-row-scope-note"
            >
              {rowFilterColumn
                ? "Only rows matching this exact value are included."
                : "All rows in this source are included."}
            </p>
            {rowScopeIncomplete ? (
              <p className="text-[10px] text-rose-700 dark:text-rose-300">
                Enter an exact value or choose all rows.
              </p>
            ) : null}
          </div>
        ) : null}
        {isDocumentReply ? (
          <div
            className="space-y-1 rounded border border-indigo-200 bg-indigo-50 p-1.5 text-[10px] text-indigo-800 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-100"
            data-testid="assignment-document-reply-note"
          >
            <p>
              The document stays separate and internal; the optional paired
              total reply is prepared for review only. Nothing is sent.
            </p>
            {quoteMode === "guided" ? (
              <div className="space-y-1" data-testid="assignment-guided-quote">
                <p>
                  {quoteUseSourcePrices
                    ? "Complete every item line and the shared three-letter "
                      + "currency. Prices are read from the selected source; "
                      + "freight and tax are required: enter 0 when they do "
                      + "not apply."
                    : "Complete every item line and the shared three-letter "
                      + "currency. Enter the price per single unit; these are "
                      + "manually entered prices, not looked up or inferred. "
                      + "Freight and tax are required: enter 0 when they do "
                      + "not apply."}
                </p>
                <label className="flex items-center gap-1">
                  <input
                    type="checkbox"
                    checked={quoteUseSourcePrices}
                    onChange={(e) =>
                      setQuoteUseSourcePrices(e.target.checked)}
                    aria-label="Use prices from selected source"
                    data-testid="assignment-quote-price-lookup-enabled"
                  />
                  Use prices from selected source
                </label>
                {quoteUseSourcePrices ? (
                  <div
                    className="space-y-1 rounded border border-indigo-200 bg-white p-1 text-slate-900 dark:border-indigo-800 dark:bg-slate-900 dark:text-slate-100"
                    data-testid="assignment-quote-price-lookup"
                  >
                    <p>
                      Choose approved selling prices per single unit. Item
                      matches are exact and case-sensitive. The price column
                      can contain mixed values. Only the matched row must
                      contain a numeric price. Duplicate item rows or
                      currency conflicts stop the quote; nothing is sent.
                    </p>
                    {quotePriceColumnsExcluded && (
                      <p data-testid="assignment-quote-price-lookup-price-column-help">
                        Costs, quantities, and totals cannot serve as approved
                        selling prices.
                      </p>
                    )}
                    <select
                      required
                      value={quotePriceMapping.item_column}
                      onChange={(e) =>
                        setQuotePriceMapping((mapping) => ({
                          ...mapping,
                          item_column: e.target.value,
                        }))}
                      className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      aria-label="Price lookup item column"
                      data-testid="assignment-quote-price-lookup-item-column"
                    >
                      <option value="">Select item column</option>
                      {quoteSourceColumns.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                    <select
                      required
                      value={quotePriceMapping.price_column}
                      onChange={(e) =>
                        setQuotePriceMapping((mapping) => ({
                          ...mapping,
                          price_column: e.target.value,
                        }))}
                      className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      aria-label="Price lookup price column"
                      data-testid="assignment-quote-price-lookup-price-column"
                    >
                      <option value="">Select price column</option>
                      {quotePriceColumns.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                    {quotePriceModeConfirmed ? (
                      <p data-testid="assignment-quote-price-lookup-confirmed-source-note">
                        No currency column will be read. The reviewer confirms
                        the quote currency for every matched price.
                      </p>
                    ) : (
                      <select
                        required
                        value={quotePriceMapping.currency_column}
                        onChange={(e) =>
                          setQuotePriceMapping((mapping) => ({
                            ...mapping,
                            currency_column: e.target.value,
                          }))}
                        className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                        aria-label="Price lookup currency column"
                        data-testid="assignment-quote-price-lookup-currency-column"
                      >
                        <option value="">Select currency column</option>
                        {quoteSourceColumns.map((column) => (
                          <option key={column} value={column}>
                            {column}
                          </option>
                        ))}
                      </select>
                    )}
                    {quoteConfirmedCurrencyAvailable ? (
                      <label className="flex items-center gap-1">
                        <input
                          type="checkbox"
                          checked={quotePriceCurrencyMode === "confirmed"}
                          onChange={(e) => {
                            const confirmed = e.target.checked;
                            setQuotePriceCurrencyMode(
                              confirmed ? "confirmed" : "column"
                            );
                            setQuotePriceCurrencyConfirmed(false);
                            if (confirmed) {
                              setQuotePriceMapping((mapping) => ({
                                ...mapping,
                                currency_column: "",
                              }));
                            }
                          }}
                          aria-label="No currency column (the price currency is in the header)"
                          data-testid="assignment-quote-price-lookup-no-currency-column"
                        />
                        No currency column — the price currency is in the header
                      </label>
                    ) : null}
                    {quotePriceModeConfirmed ? (
                      <label className="flex items-start gap-1">
                        <input
                          type="checkbox"
                          checked={quotePriceCurrencyConfirmed}
                          disabled={!quotePriceConfirmationReady}
                          onChange={(e) =>
                            setQuotePriceCurrencyConfirmed(e.target.checked)}
                          data-testid="assignment-quote-price-lookup-confirmed-currency"
                        />
                        <span>
                          I confirm that{" "}
                          <strong>
                            {quotePriceMapping.price_column || "not selected"}
                          </strong>{" "}
                          uses{" "}
                          <strong>
                            {quoteCurrency.trim().toUpperCase() || "not entered"}
                          </strong>{" "}
                          for every selected item.
                        </span>
                      </label>
                    ) : null}
                    {quotePriceMappingInvalid ? (
                      <p
                        className="text-rose-700 dark:text-rose-300"
                        data-testid="assignment-quote-price-lookup-invalid"
                      >
                        {quotePriceModeConfirmed
                          ? "Choose two different source columns and confirm "
                            + "the quote currency."
                          : "Choose three different source columns."}
                      </p>
                    ) : null}
                  </div>
                ) : null}
                <QuoteLinesEditor
                  lines={quoteLines}
                  setLines={setQuoteLines}
                  showUnitPrice={!quoteUseSourcePrices}
                />
                <div className="grid grid-cols-1 gap-1 sm:grid-cols-3">
                  <input
                    value={quoteCurrency}
                    onChange={(e) => setQuoteCurrency(e.target.value)}
                    placeholder="Currency (3 letters)"
                    maxLength={3}
                    className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                    aria-label="Quote currency"
                    data-testid="assignment-quote-currency"
                  />
                  <input
                    value={quoteFreight}
                    onChange={(e) => setQuoteFreight(e.target.value)}
                    placeholder="Freight amount"
                    inputMode="decimal"
                    className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                    aria-label="Quote freight amount"
                    data-testid="assignment-quote-freight"
                  />
                  <input
                    value={quoteTax}
                    onChange={(e) => setQuoteTax(e.target.value)}
                    placeholder="Tax amount"
                    inputMode="decimal"
                    className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                    aria-label="Quote tax amount"
                    data-testid="assignment-quote-tax"
                  />
                </div>
                <p className="text-xs text-muted-foreground">
                  Leave freight or tax blank to confirm it during review.
                  Enter 0 when a charge does not apply.
                </p>
              </div>
            ) : null}
            {quoteMode === "sum" ? (
              <p data-testid="assignment-document-reply-sum-warning">
                {rowFilterColumn
                  ? "Check the selected rows before using the total. "
                  : "Sum covers the whole source: every selected row is included. "}
                This reply needs one currency across all selected rows.
                For a sheet with a unit column, choose Sum measurements.
              </p>
            ) : null}
            {quoteMode === "measurement" ? (
              <p data-testid="assignment-document-reply-measurement-warning">
                {rowFilterColumn
                  ? "Check the selected rows before using the total. "
                  : "Sum covers the whole source: every selected row is included. "}
                Choose the unit column and enter the exact unit, including
                capitalization. Blank or mixed units and currency columns
                will stop the calculation.
              </p>
            ) : null}
            {quoteMode === "count" ? (
              <p data-testid="assignment-document-reply-count-note">
                This counts source rows, including duplicates. It is a row count,
                not a count of distinct people, and no reply is sent.
              </p>
            ) : null}
            {quoteMode === "json" ? (
              <p data-testid="assignment-document-reply-json-warning">
                Advanced JSON replaces the guided item lines. Only the JSON is
                used; guided currency, freight and tax are not combined with it.
              </p>
            ) : null}
          </div>
        ) : null}
        {startDraft.employeeDecides
          && !startDraft.discover
          && !employeeInventoryQuantityChosen ? (
          <div
            className="space-y-1 rounded border border-indigo-200 bg-indigo-50 p-1.5 text-[10px] text-indigo-800 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-100"
            data-testid="assignment-catalog-quote"
          >
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={catalogQuoteEnabled}
                onChange={(e) => {
                  applyCatalogQuoteChoice(e.target.checked);
                }}
                aria-label="Catalog quote"
                data-testid="assignment-employee-catalog-quote"
                disabled={!catalogQuoteCanToggle}
              />
              Catalog quote
            </label>
            <p>
              Optional: request a catalog quote from one selected source using
              exact requester line entries. No unit price is entered or sent.
            </p>
            {chatDraftHasDocuments && !catalogQuoteHasOneSource ? (
              <p data-testid="assignment-chat-draft-catalog-quote-note">
                Catalog quote uses exactly one attached document, so it is
                locked when this chat draft has multiple or unresolved
                attachments.
              </p>
            ) : null}
            {reviewedServiceRateEligible ? (
              <>
                <label className="flex items-center gap-1">
                  <input
                    type="checkbox"
                    checked={reviewedServiceRateEnabled}
                    onChange={(e) => {
                      applyReviewedServiceRateChoice(e.target.checked);
                    }}
                    aria-label="Use reviewed service rate"
                    data-testid="assignment-reviewed-service-rate"
                  />
                  Use reviewed service rate
                </label>
                <p>
                  Request one source-free reviewed service line. No source is
                  read and no action or outbound message is authorized.
                </p>
              </>
            ) : null}
            {catalogQuoteEnabled || reviewedServiceRateActive ? (
              <div
                className="space-y-1 rounded border border-indigo-200 bg-white p-1 text-slate-900 dark:border-indigo-800 dark:bg-slate-900 dark:text-slate-100"
                data-testid="assignment-catalog-quote-lines"
                aria-label="Exact requester line entries"
              >
                {catalogQuoteActive ? (
                  <div className="flex gap-1">
                    {deliverableKindSelect}
                  </div>
                ) : null}
                <p className="font-medium">
                  {catalogQuoteEnabled
                    ? "Exact requester line entries"
                    : "Reviewed service rate line"}
                </p>
                {catalogQuoteEnabled ? (
                  <>
                <p>
                  Select exactly one source, choose its Item ID column, and
                  complete every line with item ID, quantity, unit, price basis,
                  and a three-letter currency. Item IDs must be unique. Enter
                  quantity, unit, and price basis explicitly for every line; no
                  price is requested or sent.
                </p>
                <label className="block">
                  <span>Item ID column</span>
                  <select
                    ref={catalogQuoteItemColumnRef}
                    required
                    value={requesterQuoteItemColumn}
                    onChange={(e) =>
                      setRequesterQuoteItemColumn(e.target.value)}
                    className="w-full min-w-0 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                    aria-label="Item ID column"
                    aria-invalid={!catalogQuoteItemColumnReady}
                    data-testid="assignment-catalog-quote-item-column"
                  >
                    <option value="">Select Item ID column</option>
                    {catalogQuoteSourceColumns.map((column) => (
                      <option key={column} value={column}>
                        {column}
                      </option>
                    ))}
                  </select>
                </label>
                {!catalogQuoteItemColumnReady ? (
                  <p
                    className="text-rose-700 dark:text-rose-300"
                    data-testid="assignment-catalog-quote-item-column-error"
                  >
                    Choose an Item ID column from the selected source.
                  </p>
                ) : null}
                  </>
                ) : (
                  <div className="space-y-2">
                    <p>Use the service ID and billing unit from the approved lesson.</p>
                    <label className="block">
                      Customer (if the rate is customer-specific)
                      <input
                        value={reviewedServiceCustomer}
                        onChange={(event) => setReviewedServiceCustomer(event.target.value)}
                        className="block min-h-11 w-full rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                        data-testid="assignment-reviewed-service-customer"
                      />
                    </label>
                  </div>
                )}
                <QuoteLinesEditor
                  lines={requesterQuoteLines}
                  setLines={setRequesterQuoteLines}
                  showUnitPrice={false}
                  allowAdd={!reviewedServiceRateActive}
                  firstItemIdRef={reviewedServiceItemIdRef}
                />
                <input
                  value={requesterQuoteCurrency}
                  onChange={(e) => setRequesterQuoteCurrency(e.target.value)}
                  placeholder="Currency (3 letters)"
                  maxLength={3}
                  className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Quote currency"
                  data-testid="assignment-quote-currency"
                />
                {catalogQuoteEnabled
                  && catalogQuoteCurrencyConfirmationRequired ? (
                  <label className="flex items-start gap-1">
                    <input
                      type="checkbox"
                      checked={requesterQuoteCurrencyConfirmed}
                      onChange={(e) =>
                        setRequesterQuoteCurrencyConfirmed(e.target.checked)}
                      aria-label="Confirm entered quote currency applies to selected price-list prices"
                      data-testid="assignment-catalog-quote-confirmed-currency"
                    />
                    <span>
                      I confirm that the entered quote currency{" "}
                      <strong>
                        {requesterQuoteCurrency.trim().toUpperCase()
                          || "not entered"}
                      </strong>{" "}
                      also applies to the prices in the selected price list.
                    </span>
                  </label>
                ) : null}
                {guidedQuoteTermsActive ? (
                  <div className="space-y-1">
                    <p>
                      {reviewedServiceRateActive
                        ? "Confirm freight and tax before starting. Enter 0 if there is no freight."
                        : "Leave freight blank for workbook pricing or mentor review. Enter 0 only if freight is free. Leave tax unset if you need guidance."}
                    </p>
                    <label className="block">
                      <span>Confirmed freight amount (optional)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        value={requesterQuoteFreight}
                        onChange={(e) =>
                          setRequesterQuoteFreight(e.target.value)}
                        placeholder="Freight amount (optional)"
                        className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                        aria-label="Confirmed freight amount"
                        data-testid="assignment-catalog-quote-freight"
                      />
                    </label>
                    {!catalogQuoteFreightReady ? (
                      <p
                        className="text-rose-700 dark:text-rose-300"
                        role="alert"
                        data-testid="assignment-catalog-quote-freight-error"
                      >
                        Enter freight as a nonnegative amount with up to two
                        decimal places (for example 0 or 20.00), or leave it
                        blank.
                      </p>
                    ) : null}
                    <label className="block">
                      <span>Guided tax selection (optional)</span>
                      <select
                        value={requesterQuoteTaxMode}
                        onChange={(e) => {
                          const mode = e.target.value as
                            | ""
                            | "rate"
                            | "amount";
                          setRequesterQuoteTaxMode(mode);
                          if (mode !== "rate") setRequesterQuoteTaxRate("");
                          if (mode !== "amount") setRequesterQuoteTaxAmount("");
                          if (mode !== "") setRequesterQuoteBeforeTax(false);
                        }}
                        className="w-full min-w-0 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                        aria-label="Guided tax selection"
                        aria-describedby={`assignment-catalog-quote-tax-help${
                          catalogQuoteTaxError
                            ? " assignment-catalog-quote-tax-error" : ""
                        }`}
                        aria-invalid={!catalogQuoteTaxReady}
                        data-testid="assignment-catalog-quote-tax-mode"
                      >
                        <option value="">
                          No guided tax terms — confirm during review
                        </option>
                        <option value="rate">
                          Mentor-approved tax rate (%)
                        </option>
                        <option value="amount">
                          Confirmed total tax amount
                        </option>
                      </select>
                    </label>
                    <p
                      id="assignment-catalog-quote-tax-help"
                      className="text-muted-foreground"
                      data-testid="assignment-catalog-quote-tax-help"
                    >
                      No guided tax terms are sent by default, and Atom never
                      infers a tax jurisdiction. A mentor-approved rate applies
                      to items and labour but excludes freight. A confirmed
                      total tax amount can include tax on freight.
                    </p>
                    {requesterQuoteTaxMode === "rate" ? (
                      <label className="block">
                        <span>Mentor-approved tax rate (%)</span>
                        <input
                          type="text"
                          inputMode="decimal"
                          value={requesterQuoteTaxRate}
                          onChange={(e) => {
                            setRequesterQuoteTaxRate(e.target.value);
                            setRequesterQuoteBeforeTax(false);
                          }}
                          placeholder="Tax rate % (for example 13 or 8.875)"
                          className="w-full min-w-0 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                          aria-label="Mentor-approved tax rate (%)"
                          aria-describedby={`assignment-catalog-quote-tax-help${
                            catalogQuoteTaxError
                              ? " assignment-catalog-quote-tax-error" : ""
                          }`}
                          aria-invalid={!catalogQuoteTaxReady}
                          data-testid="assignment-catalog-quote-tax-rate"
                        />
                      </label>
                    ) : null}
                    {requesterQuoteTaxMode === "amount" ? (
                      <label className="block">
                        <span>Confirmed total tax amount</span>
                        <input
                          type="text"
                          inputMode="decimal"
                          value={requesterQuoteTaxAmount}
                          onChange={(e) => {
                            setRequesterQuoteTaxAmount(e.target.value);
                            setRequesterQuoteBeforeTax(false);
                          }}
                          placeholder="Total tax amount (for example 130.00)"
                          className="w-full min-w-0 rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                          aria-label="Confirmed total tax amount"
                          aria-describedby={`assignment-catalog-quote-tax-help${
                            catalogQuoteTaxError
                              ? " assignment-catalog-quote-tax-error" : ""
                          }`}
                          aria-invalid={!catalogQuoteTaxReady}
                          data-testid="assignment-catalog-quote-tax-amount"
                        />
                      </label>
                    ) : null}
                    {catalogQuoteTaxError ? (
                      <p
                        id="assignment-catalog-quote-tax-error"
                        className="text-rose-700 dark:text-rose-300"
                        role="alert"
                        data-testid="assignment-catalog-quote-tax-error"
                      >
                        {catalogQuoteTaxError}
                      </p>
                    ) : null}
                    <label className="flex items-start gap-1">
                      <input
                        type="checkbox"
                        checked={requesterQuoteBeforeTax}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setRequesterQuoteBeforeTax(checked);
                          if (checked) {
                            setRequesterQuoteTaxMode("");
                            setRequesterQuoteTaxRate("");
                            setRequesterQuoteTaxAmount("");
                          }
                        }}
                        aria-label="Quote before tax"
                        data-testid="assignment-catalog-quote-before-tax"
                      />
                      <span>Quote before tax</span>
                    </label>
                    <label className="flex items-start gap-1">
                      <input
                        type="checkbox"
                        checked={requesterQuoteFreightCurrencyAuthorized}
                        onChange={(e) =>
                          setRequesterQuoteFreightCurrencyAuthorized(
                            e.target.checked,
                          )}
                        aria-label="Authorize this quote currency for freight calculations in this quote only"
                        data-testid="assignment-catalog-quote-freight-currency"
                      />
                      <span>
                        Authorize this quote currency for freight calculations
                        in this quote only
                      </span>
                    </label>
                    <p className="text-muted-foreground">
                      Optional. Applies only to workbook freight calculations
                      for this quote. It does not confirm price-list prices or
                      set tax treatment.
                    </p>
                  </div>
                ) : null}
                {catalogQuoteEnabled && !catalogQuoteHasOneSource ? (
                  <p
                    className="text-rose-700 dark:text-rose-300"
                    data-testid="assignment-catalog-quote-source-error"
                  >
                    Select exactly one source for a catalog quote.
                  </p>
                ) : null}
                {catalogQuoteEnabled && !catalogQuoteLinesUnique ? (
                  <p
                    className="text-rose-700 dark:text-rose-300"
                    data-testid="assignment-catalog-quote-duplicate-error"
                  >
                    Use a unique item ID for each requester quote line.
                  </p>
                ) : null}
                {catalogQuoteEnabled
                  && (!catalogQuoteLinesComplete
                    || !catalogQuoteCurrencyReady) ? (
                  <p
                    className="text-rose-700 dark:text-rose-300"
                    data-testid="assignment-catalog-quote-lines-error"
                  >
                    Complete item ID, quantity, unit, and price basis for every
                    line, and enter a three-letter currency.
                  </p>
                ) : null}
                {reviewedServiceRateActive && !reviewedServiceRateReady ? (
                  <p
                    className="text-rose-700 dark:text-rose-300"
                    role="alert"
                    data-testid="assignment-reviewed-service-rate-error"
                  >
                    Use exactly one service line, complete its service ID,
                    positive quantity and unit, choose rate as the price basis,
                    and enter a three-letter currency. Its service ID is used
                    automatically as Required qualification.
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}
        {emailAudienceEligible ? (
          <div className="w-full min-w-0">
            <label
              htmlFor="assignment-email-audience"
              className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300"
            >
              Email audience <span className="font-normal">(optional)</span>
            </label>
            <input
              id="assignment-email-audience"
              value={emailAudience}
              onChange={(e) => setEmailAudience(e.target.value)}
              maxLength={200}
              placeholder="For example, enterprise customers"
              className="w-full min-h-11 rounded border px-3 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label="Email audience"
              aria-describedby="assignment-email-audience-help"
              data-testid="assignment-email-audience-input"
            />
            <p
              id="assignment-email-audience-help"
              className="mt-0.5 text-sm leading-5 text-slate-600 dark:text-slate-300"
            >
              Use the audience from the approved lesson. Recipients stay unchanged.
            </p>
          </div>
        ) : null}
        <input
          value={businessContext}
          onChange={(e) => setBusinessContext(e.target.value)}
          placeholder="Business context (optional)"
          className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
          aria-label="Business context"
          data-testid="assignment-context-input"
        />
        {guidedQuoteTermsActive ? (
          <details className="rounded border px-1.5 py-1">
            <summary>Advanced terms (optional)</summary>
            <p>
              Use custom teaching terms JSON instead of the guided freight,
              freight currency authorization, guided tax, and Quote before tax
              fields. Do not combine both. Leave this blank to omit unconfirmed
              freight, currency, or tax assumptions.
            </p>
            <textarea
              value={teachingTerms}
              onChange={(e) => setTeachingTerms(e.target.value)}
              placeholder='Taught terms JSON (optional, e.g. {"currency":"USD","freight":"20.00","tax_basis":"none"})'
              rows={2}
              className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
              aria-label="Teaching terms"
              data-testid="assignment-teaching-terms-input"
            />
          </details>
        ) : null}
        {!initialChatDraft && guidedQuoteTermsMixed ? (
          <p
            className="text-rose-700 dark:text-rose-300"
            role="alert"
            data-testid="assignment-guided-terms-mix-error"
          >
            Guided freight, freight currency authorization, Quote before tax,
            and guided tax cannot be combined with Advanced teaching terms
            JSON. Clear one of them before starting.
          </p>
        ) : null}
        <details
          className="rounded border border-slate-300 bg-white px-2 py-1 text-slate-900 dark:border-slate-600 dark:bg-slate-950/50 dark:text-slate-100"
          data-testid="assignment-task-rules"
        >
          <summary className="min-h-11 cursor-pointer py-2 text-sm font-medium">
            <span>Task rules (optional)</span>
            {(!reviewedServiceRateActive && qualification.trim()) ||
            taskScope.trim() ||
            (!guidedQuoteTermsActive && teachingTerms.trim()) ? (
              <span
                className="ml-2 inline-block rounded bg-indigo-100 px-1.5 py-0.5 text-xs font-medium text-indigo-700 dark:bg-indigo-950 dark:text-indigo-200"
                data-testid="assignment-task-rules-active"
              >
                Active
              </span>
            ) : null}
          </summary>
          <div className="mt-1.5 space-y-2">
            {!guidedQuoteTermsActive ? (
              <label className="block space-y-1">
                <span className="block text-sm font-medium text-slate-700 dark:text-slate-200">
                  Teaching terms
                  <span className="font-normal text-slate-500 dark:text-slate-400">
                    {" "}
                    (raw JSON, optional)
                  </span>
                </span>
                <textarea
                  value={teachingTerms}
                  onChange={(e) => setTeachingTerms(e.target.value)}
                  placeholder='Taught terms JSON (optional, e.g. {"currency":"USD","freight":"20.00","tax_basis":"none"})'
                  rows={2}
                  className="min-h-11 w-full rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Teaching terms"
                  data-testid="assignment-teaching-terms-input"
                />
              </label>
            ) : null}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {!reviewedServiceRateActive ? (
                <input
                  value={qualification}
                  onChange={(e) => setQualification(e.target.value)}
                  placeholder="Required qualification"
                  className="min-h-11 w-full rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                  aria-label="Required qualification"
                  data-testid="assignment-qualification-input"
                />
              ) : null}
              <input
                value={taskScope}
                onChange={(e) => setTaskScope(e.target.value)}
                placeholder="Task scope (exception match)"
                className="min-h-11 w-full rounded border px-2 py-2 text-base dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Task scope"
                data-testid="assignment-task-scope-input"
              />
            </div>
          </div>
        </details>
        {chatDraftHasDocuments ? (
          <p
            className="text-sm leading-5 text-slate-600 dark:text-slate-300"
            data-testid="assignment-chat-draft-source-lock-note"
          >
            Chat attachments stay selected. Employee-led source choice and
            discovery are locked for this draft; use the sheet choices above
            for uploaded workbooks.
          </p>
        ) : null}
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={startDraft.employeeDecides}
            onChange={(e) => {
              const checked = e.target.checked;
              if (chatDraftHasDocuments && !checked) return;
              if (
                checked
                && guidedSourceChanged.current
                && selectedSourceKey
                && availableSourceKeys.has(selectedSourceKey)
              ) {
                setSelectedSourceKeys([selectedSourceKey]);
                setAutomaticSourceKey("");
                guidedSourceChanged.current = false;
              }
              setConnectedRead("");
              setFormulaInventoryQuantity(false);
              setFormulaOutputUnit("");
              if (!checked) setCatalogQuoteEnabled(false);
              setStartDraft((d) => ({
                ...d,
                employeeDecides: checked,
                discover: checked ? false : d.discover,
                requestPublicTerms: false,
                deliverableKind:
                  d.deliverableKind === "document_reply"
                    ? checked ? "" : "document"
                    : d.deliverableKind === "email_draft" && checked
                      ? ""
                      : d.deliverableKind,
              }));
            }}
            aria-label="Let the employee decide the next work"
            data-testid="assignment-employee-decides-checkbox"
            disabled={
              isDocumentReply || startDraft.deliverableKind === "email_draft"
                || chatDraftHasDocuments
            }
          />
          Let the employee decide the next supported work
        </label>
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={startDraft.discover}
            onChange={(e) => {
              if (chatDraftHasDocuments && e.target.checked) return;
              setStartDraft((d) => ({
                ...d,
                discover: e.target.checked,
                requestPublicTerms: e.target.checked
                  ? false
                  : d.requestPublicTerms,
              }));
            }}
            aria-label="Discover resource from scope"
            data-testid="assignment-discover-checkbox"
            disabled={
              isDocumentReply || catalogQuoteActive || chatDraftHasDocuments
            }
          />
          Let Atom choose from a permitted scope instead of the selected data
        </label>
        {startDraft.discover ? (
          <input
            value={startDraft.scopeQuery}
            onChange={(e) =>
              setStartDraft((d) => ({ ...d, scopeQuery: e.target.value }))
            }
            placeholder="Permitted source scope (for example: price list)"
            className="w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
            aria-label="Permitted source scope"
            data-testid="assignment-scope-input"
          />
        ) : null}
        <details
          ref={artifactAdvancedRef}
          className="rounded-md border border-slate-300 bg-white text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
          data-testid="assignment-advanced"
        >
          <summary className={ADVANCED_SUMMARY_CLASS}>
            Advanced (optional)
            {advancedConfigured ? (
              <span
                className={ADVANCED_BADGE_CLASS}
                data-testid="assignment-advanced-configured"
              >
                Configured
              </span>
            ) : null}
          </summary>
          <div className="space-y-3 border-t border-slate-200 px-3 pb-3 pt-2 dark:border-slate-700">
            <div className="space-y-1.5">
              <label
                htmlFor="assignment-artifact-content"
                className="block text-sm font-semibold leading-5 text-slate-900 dark:text-slate-100"
              >
                Artifact content
              </label>
              <p className="text-sm leading-5 text-slate-600 dark:text-slate-300">
                Add the text for this artifact. Leave blank only when selected
                results supply it.
              </p>
              <textarea
                ref={artifactContentRef}
                id="assignment-artifact-content"
                value={startDraft.content}
                onChange={(e) => {
                  const content = e.target.value;
                  setStartDraft((d) => ({ ...d, content }));
                  if (content.trim()) setArtifactContentError(null);
                }}
                placeholder="Artifact content (optional when results supply it)"
                rows={4}
                className={ADVANCED_FIELD_CLASS}
                aria-label="Artifact content"
                aria-invalid={artifactContentError ? true : undefined}
                aria-describedby={
                  artifactContentError
                    ? "assignment-artifact-content-error"
                    : undefined
                }
                disabled={isDocumentReply}
              />
              {artifactContentError ? (
                <div className="space-y-0.5">
                  <p
                    id="assignment-artifact-content-error"
                    role="alert"
                    className="break-words text-sm font-medium leading-5 text-rose-700 dark:text-rose-300"
                    data-testid="assignment-artifact-content-error"
                  >
                    {artifactContentRequiredMessage(startDraft.deliverableKind)}
                  </p>
                  {artifactContentError.detail
                    && artifactContentError.detail
                      !== artifactContentRequiredMessage(startDraft.deliverableKind) ? (
                    <details
                      className="text-sm leading-5 text-rose-700 dark:text-rose-300"
                      data-testid="assignment-artifact-content-error-details"
                    >
                      <summary className="cursor-pointer">Error details</summary>
                      <p className="break-words [overflow-wrap:anywhere]">
                        {artifactContentError.detail}
                      </p>
                    </details>
                  ) : null}
                </div>
              ) : null}
            </div>
            <details
              className={ADVANCED_GROUP_CLASS}
              data-testid="assignment-advanced-calculations"
            >
              <summary className={ADVANCED_SUMMARY_CLASS}>
                Optional calculations
                {calculationsConfigured ? (
                  <span
                    className={ADVANCED_BADGE_CLASS}
                    data-testid="assignment-advanced-calculations-configured"
                  >
                    Configured
                  </span>
                ) : null}
              </summary>
              <div className="space-y-2 border-t border-slate-200 px-3 py-3 dark:border-slate-700">
                <input
                  value={startDraft.expression}
                  onChange={(e) =>
                    setStartDraft((d) => ({ ...d, expression: e.target.value }))
                  }
                  placeholder="Formula expression (advanced; ignored when a measure is selected)"
                  className={ADVANCED_FIELD_CLASS}
                  aria-label="Calculation expression"
                  disabled={isDocumentReply}
                />
                {showLineItemsField ? (
                  <textarea
                    value={startDraft.lineItems}
                    onChange={(e) =>
                      setStartDraft((d) => ({
                        ...d,
                        lineItems: e.target.value,
                      }))
                    }
                    placeholder={
                      'Quote calculation JSON, e.g. {"line_items":[{"item_id":"A",'
                      + '"quantity":"2","unit":"each","pack_size":"1",'
                      + '"unit_price":"100.00","price_basis":"contract",'
                      + '"currency":"USD"}],"currency":"USD",'
                      + '"freight":"20.00","tax":{"basis":"amount","amount":"0"}}'
                    }
                    rows={4}
                    className={`${ADVANCED_FIELD_CLASS} font-mono text-sm leading-5`}
                    aria-label="Quote calculation JSON"
                    data-testid="assignment-line-items-input"
                  />
                ) : null}
                {!showLineItemsField && startDraft.lineItems.trim() ? (
                  <p
                    className="text-sm leading-5 text-amber-800 dark:text-amber-200"
                    data-testid="assignment-advanced-hidden-line-items"
                  >
                    Saved quote calculation JSON is kept but is not used in this
                    reply mode. Switch the total source to Advanced quote JSON
                    to view or edit it.
                  </p>
                ) : null}
              </div>
            </details>
            <details
              className={ADVANCED_GROUP_CLASS}
              data-testid="assignment-advanced-conditions"
            >
              <summary className={ADVANCED_SUMMARY_CLASS}>
                Task conditions
                {conditionsConfigured ? (
                  <span
                    className={ADVANCED_BADGE_CLASS}
                    data-testid="assignment-advanced-conditions-configured"
                  >
                    Configured
                  </span>
                ) : null}
              </summary>
              <div className="grid grid-cols-1 gap-2 border-t border-slate-200 px-3 py-3 dark:border-slate-700 sm:grid-cols-2">
                <input
                  value={startDraft.correlation}
                  onChange={(e) =>
                    setStartDraft((d) => ({ ...d, correlation: e.target.value }))
                  }
                  placeholder="Correlation id for an external-fact wait (optional)"
                  className={ADVANCED_FIELD_CLASS}
                  aria-label="Correlation id"
                  data-testid="assignment-correlation-input"
                  disabled={isDocumentReply}
                />
                <input
                  value={missingFact}
                  onChange={(e) => setMissingFact(e.target.value)}
                  placeholder="Missing fact (for example delivery_term)"
                  className={ADVANCED_FIELD_CLASS}
                  aria-label="Missing fact"
                  data-testid="assignment-missing-fact-input"
                  disabled={isDocumentReply}
                />
              </div>
            </details>
            <details
              className={ADVANCED_GROUP_CLASS}
              data-testid="assignment-advanced-send-permissions"
            >
              <summary className={ADVANCED_SUMMARY_CLASS}>
                Send permissions
                {sendPermissionsConfigured ? (
                  <span
                    className={ADVANCED_BADGE_CLASS}
                    data-testid="assignment-advanced-send-permissions-configured"
                  >
                    Configured
                  </span>
                ) : null}
              </summary>
              <div className="space-y-2 border-t border-slate-200 px-3 py-3 dark:border-slate-700">
                <input
                  value={startDraft.recipient}
                  onChange={(e) =>
                    setStartDraft((d) => ({ ...d, recipient: e.target.value }))
                  }
                  placeholder="Prepare a send approval for this recipient (optional)"
                  className={ADVANCED_FIELD_CLASS}
                  aria-label="Send recipient"
                  data-testid="assignment-recipient-input"
                  disabled={isDocumentReply}
                />
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <input
                    value={standingRecipients}
                    onChange={(e) => setStandingRecipients(e.target.value)}
                    placeholder="Standing authority recipients"
                    className={ADVANCED_FIELD_CLASS}
                    aria-label="Standing authority recipients"
                    data-testid="assignment-standing-recipients"
                    disabled={isDocumentReply}
                  />
                  <input
                    value={standingMax}
                    onChange={(e) => setStandingMax(e.target.value)}
                    placeholder="Max sends"
                    inputMode="numeric"
                    className={ADVANCED_FIELD_CLASS}
                    aria-label="Standing authority max sends"
                    data-testid="assignment-standing-max"
                    disabled={isDocumentReply}
                  />
                </div>
                {!sendPermissionsConfigured ? (
                  <div className="space-y-1 text-sm leading-5 text-slate-700 dark:text-slate-300">
                    <p>{STANDING_AUTHORITY_EXPLANATION}</p>
                    <p>{SEND_PERMISSION_WARNING}</p>
                  </div>
                ) : null}
              </div>
            </details>
          </div>
        </details>
        </TaskOptionsDisclosure>
        {initialChatDraft && sourceSearchError ? (
          <p
            role="alert"
            className="text-sm leading-5 text-rose-700 dark:text-rose-300"
            data-testid="assignment-source-search-error"
          >
            {sourceSearchError}
          </p>
        ) : null}
        {initialChatDraft && guidedQuoteTermsMixed ? (
          <p
            className="text-sm leading-5 text-rose-700 dark:text-rose-300"
            role="alert"
            data-testid="assignment-guided-terms-mix-error"
          >
            Guided freight, freight currency authorization, Quote before tax,
            and guided tax cannot be combined with Advanced teaching terms
            JSON. Clear one of them before starting.
          </p>
        ) : null}
        {sendPermissionsConfigured ? (
          <section
            aria-label="Configured send permissions"
            className="space-y-1.5 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm leading-5 text-amber-950 dark:border-amber-600 dark:bg-amber-950/50 dark:text-amber-50"
            data-testid="assignment-send-permissions-summary"
          >
            <p className="font-semibold">Send permissions are configured</p>
            {!sendPermissionsApply ? (
              <p data-testid="assignment-send-permissions-not-applied">
                These send settings are not used for this task type and are not
                included when you start.
              </p>
            ) : null}
            {outboundRecipient ? (
              <p>
                {sendPermissionsApply
                  ? "Send approval will be requested for "
                  : "Send recipient: "}
                <span className="break-words font-semibold [overflow-wrap:anywhere]">
                  {outboundRecipient}
                </span>
                .
              </p>
            ) : null}
            {standingAuthorityActive ? (
              <p data-testid="assignment-standing-authority-summary">
                {sendPermissionsApply
                  ? "Standing authority: up to "
                  : "Standing authority configured for up to "}
                <span className="font-semibold">{standingMaxValue}</span>{" "}
                {standingMaxValue === 1 ? "send" : "sends"} to{" "}
                <span className="break-words font-semibold [overflow-wrap:anywhere]">
                  {standingRecipientsList.join(", ")}
                </span>
                .
              </p>
            ) : null}
            {standingFieldsStarted && !standingAuthorityActive ? (
              <p data-testid="assignment-standing-authority-incomplete">
                Standing authority is not active. To grant it, enter named
                recipients and a positive whole-number max sends.
              </p>
            ) : null}
            {standingAuthorityActive ? (
              <p>{STANDING_AUTHORITY_EXPLANATION}</p>
            ) : null}
            <p>{SEND_PERMISSION_WARNING}</p>
          </section>
        ) : null}
        {planningFailure &&
          planningFailure.draft === startDraft &&
          !pendingLaunch &&
          !busy && (
            <div
              role="alert"
              ref={planningFailureAlertRef}
              tabIndex={-1}
              className="mb-3 break-words rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
            >
              <p>{planningFailure.message}</p>
              <p className="mt-1">
                <a
                  href="/settings/ai"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium underline underline-offset-2"
                >
                  Open AI Settings (new tab)
                </a>
              </p>
              <p className="mt-1">
                Your draft stays here. Return after choosing a model.
              </p>
            </div>
          )}
        {showGuidedDocumentSourceNote ? (
          <div
            role="note"
            className="mb-2 min-w-0 max-w-full whitespace-normal break-words rounded-md border border-indigo-200 bg-indigo-50 px-3 py-2 text-sm leading-5 text-indigo-950 [overflow-wrap:anywhere] dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-50"
            data-testid="assignment-document-source-note"
          >
            <p>
              Selected source:{" "}
              <span className="break-words font-semibold [overflow-wrap:anywhere]">
                {selectedSourceLabel}
              </span>
              {". Use facts from this source and name it in the document."}
            </p>
            <p className="mt-1">
              You can upload your own .txt source instead and select it if
              needed.
            </p>
            <button
              type="button"
              className="mt-1 inline-flex min-h-[32px] items-center rounded-sm font-medium text-indigo-800 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 dark:text-indigo-200 dark:focus-visible:outline-indigo-300"
              onClick={() => {
                const select = newAssignmentSourceRef.current;
                if (!select) return;
                if (taskOptionsRef.current) taskOptionsRef.current.open = true;
                select.focus();
                select.scrollIntoView?.({ block: "center" });
              }}
              data-testid="assignment-document-source-change"
            >
              Change source
            </button>
          </div>
        ) : null}
        {!initialChatDraft ? startActions : null}
      </div>
      </ComposerContainer>

      {summaries.length === 0 ? (
        initialChatDraft ? null : (
          <p className="text-muted-foreground">No assignments yet.</p>
        )
      ) : (
        <div className="space-y-1">
          {summaries.map((item) => {
            const objective =
              item.assignment.objective || "Untitled assignment";
            const repeats =
              summaries.filter(
                (other) =>
                  (other.assignment.objective || "Untitled assignment")
                  === objective,
              ).length > 1;
            const runPrefix = item.run_id.slice(0, 8);
            const prefixCollision = summaries.some(
              (other) =>
                other.run_id !== item.run_id
                && other.run_id.slice(0, 8) === runPrefix,
            );
            const runLabel = prefixCollision ? item.run_id : runPrefix;
            const timestamp = summaryTimestamp(item.created_at);

            return (
              <button
                key={item.run_id}
                type="button"
                data-testid={`assignment-summary-${item.run_id}`}
                onClick={() => setSelected(item.run_id)}
                className={`w-full rounded border px-2 py-1.5 text-left ${
                  selected === item.run_id
                    ? "border-indigo-400 bg-indigo-50 text-slate-900 dark:border-indigo-500 dark:bg-indigo-950/60 dark:text-indigo-50"
                    : "text-slate-900 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-100"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-medium">
                    {objective}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      STATE_STYLES[item.assignment.state] || STATE_STYLES.planned
                    }`}
                  >
                    {item.assignment.state}
                  </span>
                </div>
                {repeats ? (
                  <p
                    className="mt-0.5 truncate text-[10px] text-slate-600 dark:text-slate-300"
                    data-testid={`assignment-summary-identity-${item.run_id}`}
                  >
                    {timestamp ? (
                      <>
                        <time dateTime={timestamp.iso}>
                          {timestamp.text}
                        </time>
                        {" · "}
                      </>
                    ) : null}
                    Run {runLabel}
                  </p>
                ) : null}
                {item.assignment.current_action ? (
                  <p className="mt-0.5 truncate text-[10px] text-slate-600 dark:text-slate-300">
                    Current: {item.assignment.current_action}
                  </p>
                ) : null}
                {item.assignment.progress ? (
                  <p
                    className="mt-0.5 text-[10px] text-slate-600 dark:text-slate-300"
                    data-testid="assignment-list-progress"
                  >
                    {item.assignment.progress.completed_steps}/
                    {item.assignment.progress.required_steps} steps
                    {item.assignment.progress.waiting_steps
                      ? ` · ${item.assignment.progress.waiting_steps} waiting`
                      : ""}
                  </p>
                ) : null}
              </button>
            );
          })}
        </div>
      )}

      {detail ? (
        <div className="space-y-4 rounded-xl border border-border bg-card p-3 text-base leading-7 text-card-foreground sm:p-5" data-testid="assignment-detail">
          <section
            aria-labelledby="assignment-overview-heading"
            className="rounded-lg border border-border bg-muted/40 p-3 sm:p-4"
            data-testid="assignment-overview"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3
                id="assignment-overview-heading"
                className="text-base font-semibold leading-6 text-muted-foreground"
              >
                Assignment overview
              </h3>
              <span
                className={`rounded-full px-2.5 py-0.5 text-sm font-semibold leading-5 ${
                  STATE_STYLES[overviewStatusKey] || STATE_STYLES.planned
                }`}
                data-testid="assignment-overview-status"
              >
                {overviewStatusLabel}
              </span>
            </div>
            {verifiedResult ? (
              <p className="mt-2 break-words font-semibold tabular-nums [overflow-wrap:anywhere]" data-testid="assignment-verified-result">
                Verified result: {verifiedResult}
              </p>
            ) : null}
            <p
              className="mt-2 break-words text-base leading-7 text-foreground [overflow-wrap:anywhere]"
              data-testid="assignment-overview-next-action"
            >
              <span className="font-semibold">Next action:</span>{" "}
              {overviewNextAction}
            </p>
            {overviewReadyDeliverables.length ? (
              <div className="mt-3 min-w-0 space-y-2 border-t border-border pt-3">
                <SavedPriceWarning
                  key={detail.run_id}
                  steps={detail.assignment.steps}
                />
                <div
                  className="min-w-0 space-y-2"
                  data-testid="assignment-overview-actions"
                >
                  <p className="text-sm font-semibold leading-6 text-foreground">
                    Ready artifacts
                  </p>
                  <ul className="min-w-0 space-y-2">
                    {overviewArtifactActions.map((action) => (
                      <li
                        key={action.deliverable.deliverable_id}
                        className="flex min-w-0 flex-wrap items-center justify-between gap-2"
                      >
                        <span className="min-w-0 break-words text-sm leading-6 text-foreground">
                          {action.rowFallbackLabel ? (
                            action.rowFallbackLabel
                          ) : (
                            <>
                              <span>{action.kindLabel}</span>
                              {action.descriptor ? (
                                <>
                                  <span aria-hidden="true"> · </span>
                                  <span>{action.descriptor}</span>
                                </>
                              ) : null}
                            </>
                          )}
                        </span>
                        <button
                          type="button"
                          className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-md text-base font-medium text-indigo-700 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 sm:w-auto dark:text-indigo-300 dark:focus-visible:outline-indigo-300"
                          disabled={busy}
                          aria-label={action.accessibleDownloadLabel}
                          onClick={() =>
                            downloadArtifact(action.deliverable.deliverable_id)
                          }
                          data-testid={`assignment-download-${testIdPart(action.deliverable.deliverable_id)}`}
                        >
                          <Download className="h-4 w-4" />{" "}
                          {action.downloadLabel}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : null}
            {verifiedResult ? (
              <div data-testid="assignment-overview-review-evidence">
                <ReviewEvidence key={detail.run_id} detail={detail} />
              </div>
            ) : null}
          </section>
          {quoteFreightFormulaReviewStep && !quoteFreightFormulaReviewLinked
            ? renderFormulaGuidance(
                quoteFreightFormulaReviewStep,
                false,
                quoteFreightFormulaReviewGap,
              )
            : null}
          {budgetStopped ? (
            <p
              role="status"
              aria-live="polite"
              aria-atomic="true"
              className="rounded-lg border border-slate-300 bg-slate-50 p-3 text-base leading-6 text-slate-800 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
              data-testid="assignment-stopped-notice"
            >
              The work limit was reached before this read could start.
              {stoppedHasMatchingFailedReceipt
                ? " Read history shows earlier attempts only."
                : ""} Start a new assignment to check the records again.
            </p>
          ) : null}
          <details
            className="rounded-lg border border-border bg-card p-3 text-base leading-7 text-card-foreground"
            data-testid="assignment-original-task"
          >
            <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold">
              Original task
            </summary>
            <div className="mt-2 space-y-1">
              <p className="text-sm font-medium leading-5 text-muted-foreground">
                Full original objective
              </p>
              <p
                className="break-words text-base leading-7 text-foreground [overflow-wrap:anywhere]"
                data-testid="assignment-detail-objective"
              >
                {detail.assignment.objective}
              </p>
            </div>
          </details>
            {detail.corrects_run_id ? (
              <p className="flex flex-wrap items-center gap-x-1 text-sm leading-6 text-indigo-800 dark:text-indigo-200">
                <a
                  className="order-1 inline-flex min-h-[44px] max-w-full items-center justify-center whitespace-normal break-words text-center text-sm font-medium text-indigo-700 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2 dark:text-indigo-200 dark:focus-visible:outline-indigo-300 dark:focus-visible:ring-indigo-300 dark:focus-visible:ring-offset-slate-900"
                  data-testid="assignment-original-link"
                  href={`/assignments?run=${encodeURIComponent(
                    detail.corrects_run_id
                  )}`}
                >
                  Open original assignment
                </a>
                {" · Run "}
                <span className="order-2 min-w-0 max-w-full break-all font-mono text-xs font-normal text-slate-600 dark:text-slate-400">
                  {detail.corrects_run_id}
                </span>
              </p>
            ) : null}
            {recentLinkedCorrections.length ? (
              <div
                className="rounded-lg border border-indigo-200 bg-indigo-50 p-3 text-sm leading-6 text-indigo-900 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-100"
                data-testid="assignment-linked-corrections"
              >
                <p className="font-semibold">Recent linked corrections</p>
                <p>
                  These are recent direct corrections from the visible
                  assignment list. The original remains unchanged.
                </p>
                <ul className="mt-2 space-y-1">
                  {recentLinkedCorrections.map((item) => (
                    <li
                      key={item.run_id}
                      className="flex flex-wrap items-center gap-1"
                      data-testid={`assignment-linked-correction-${item.run_id}`}
                    >
                      <span
                        className={`rounded px-1 py-0.5 font-semibold ${
                          STATE_STYLES[item.assignment.state]
                            || STATE_STYLES.planned
                        }`}
                      >
                        {item.assignment.state}
                      </span>
                      <span className="order-2 min-w-0 max-w-full break-all font-mono text-xs font-normal text-slate-600 dark:text-slate-400">
                        {item.run_id}
                      </span>
                      <a
                        className="order-1 inline-flex min-h-[44px] max-w-full items-center justify-center whitespace-normal break-words text-center text-sm font-medium text-indigo-700 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 focus-visible:ring-2 focus-visible:ring-indigo-600 focus-visible:ring-offset-2 dark:text-indigo-200 dark:focus-visible:outline-indigo-300 dark:focus-visible:ring-indigo-300 dark:focus-visible:ring-offset-slate-900"
                        data-testid={`assignment-linked-correction-link-${item.run_id}`}
                        href={`/assignments?run=${encodeURIComponent(
                          item.run_id
                        )}`}
                        aria-label={`Open linked correction ${item.run_id}`}
                      >
                        Open linked correction
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {detail.employee_job ? (
              <div
                className="mt-1 space-y-3 rounded-lg border border-border bg-muted/30 p-3 text-base leading-7 text-foreground sm:p-4"
                data-testid="assignment-employee-job"
              >
                <p>
                  Business outcome:{" "}
                  {waitingForYourAnswer ? (
                    <span className="font-semibold">
                      Waiting for your answer
                    </span>
                  ) : (
                    <>
                      <span className="font-semibold">
                        {employeeJobOutcome?.state || "unresolved"}
                      </span>
                      {employeeJobOutcome?.basis
                        ? ` · ${
                            employeeJobOutcome.basis === "criteria_met"
                              ? "criteria met"
                              : employeeJobOutcome.basis === "criteria_unknown"
                                ? "criteria unknown"
                                : employeeJobOutcome.basis
                          }`
                        : ""}
                    </>
                  )}
                </p>
                {waitingForYourAnswer ? (
                  <details
                    className="text-sm leading-6 text-muted-foreground"
                    data-testid="assignment-outcome-raw-status"
                  >
                    <summary className="min-h-[32px] cursor-pointer py-0.5 font-medium">
                      Raw status
                    </summary>
                    <p className="break-words">
                      {employeeJobOutcome?.state || "unresolved"}
                      {employeeJobOutcome?.basis
                        ? ` · ${employeeJobOutcome.basis}`
                        : ""}
                    </p>
                  </details>
                ) : null}
                {detail.employee_job.routing_notice ? (
                  <div
                    className="rounded-lg border border-rose-300 bg-rose-50 p-3 text-base leading-6 text-rose-900 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-100"
                    data-testid="assignment-routing-notice"
                  >
                    <p className="font-semibold">
                      {detail.employee_job.routing_notice.message}
                    </p>
                    {!modelSetupRequired ? (
                      <p className="mt-1">{detail.employee_job.routing_notice.next_action}</p>
                    ) : null}
                    {modelSetupRequired ? (
                      <div className="mt-3 flex flex-wrap items-center gap-2">
                        <a
                          href="/settings/ai"
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center justify-center rounded-md border border-rose-300 bg-white px-2.5 py-1 text-sm font-medium text-rose-900 hover:bg-rose-100 dark:border-rose-700 dark:bg-rose-950 dark:text-rose-100 dark:hover:bg-rose-900"
                        >
                          Open AI Settings (new tab)
                        </a>
                        {resumeButton}
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {(detail.employee_job.business_requirements || [])
                  .filter((item) => item.status !== "satisfied")
                  .map((item) => (
                    <div
                      key={item.requirement_id || item.operation}
                      className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-6 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
                      data-testid="assignment-result-requirement"
                    >
                      <p className="font-semibold">
                        Still required: {item.label || item.operation}
                      </p>
                      <p>
                        {item.next_action
                          || `Complete the ${item.label || item.operation}.`}
                      </p>
                    </div>
                  ))}
                {(() => {
                  const blockers = (detail.employee_job?.steps || [])
                    .flatMap((step) =>
                      step.readiness?.blockers
                      || step.readiness_blocker?.blockers
                      || []
                    );
                  return blockers.length ? (
                    <p
                      className="text-sm font-medium leading-6 text-amber-800 dark:text-amber-200"
                      data-testid="assignment-readiness-reasons"
                    >
                      Waiting for:{" "}
                      {blockers
                        .map((blocker) =>
                          blocker.fact_id || blocker.step_id
                          || blocker.reason || blocker.kind
                        )
                        .filter(Boolean)
                        .join(", ")}
                    </p>
                  ) : null;
                })()}
                {detail.employee_job.open_obligations?.length ? (
                  <div className="space-y-3 rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-base leading-6 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <p className="font-semibold">Open question</p>
                      {pricePinnedGap && primaryOpenGap?.reason ? (
                        <span
                          className="text-sm leading-6"
                          data-testid="assignment-verified-price-lookup-reason"
                        >
                          · {primaryOpenGap.reason}
                        </span>
                      ) : null}
                    </div>
                    {quoteFreightFormulaReviewPrimaryInOpenQuestion
                    && quoteFreightFormulaReviewStep ? (
                      renderFormulaGuidance(
                        quoteFreightFormulaReviewStep,
                        true,
                        primaryOpenGap,
                      )
                    ) : businessDecisionGap ? (
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid="assignment-review-question"
                        disabled={busy}
                        onClick={() => {
                          const questionId = String(
                            primaryOpenObligation?.question_id ?? "");
                          if (!questionId) return;
                          document
                            .getElementById(`assignment-question-${questionId}`)
                            ?.focus();
                        }}
                      >
                        Review question
                      </Button>
                    ) : null}
                    {quoteFreightFormulaReviewPrimaryInOpenQuestion
                    || businessDecisionGap ? null : (
                    <>
                    <select
                      value={answerSource ? answerSourceKey : ""}
                      onChange={(e) => {
                        const key = e.target.value;
                        setAnswerSourceKeys((current) => ({
                          ...current,
                          [answerScopeKey]: key,
                        }));
                      }}
                      className="w-full min-w-0 max-w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      aria-label="Source that answers the open question"
                      data-testid="assignment-answer-source-select"
                    >
                      {!answerSource && sources.length ? (
                        <option value="">Choose a source</option>
                      ) : null}
                      {sources.map((source) => {
                        const key = sourceKey(source);
                        const label = sourceLabels.get(key)
                          || sourceBaseLabel(source);
                        return (
                          <option key={key} value={key}>
                            {label}
                          </option>
                        );
                      })}
                    </select>
                    <SelectedSourceName
                      source={answerSource}
                      testId="assignment-answer-source-name"
                      label={answerSource
                        ? sourceLabels.get(sourceKey(answerSource))
                          || sourceBaseLabel(answerSource)
                        : undefined}
                    />
                    </>
                    )}
                    {businessDecisionGap ? null : pricePinnedGap ? (
                      <>
                        <p
                          className="rounded-md border border-amber-300 bg-white p-3 text-sm leading-6 text-amber-900 dark:border-amber-700 dark:bg-slate-900 dark:text-amber-100"
                          data-testid="assignment-verified-price-lookup-guidance"
                        >
                          This quote uses the original price sheet. To use a
                          different sheet, choose it for a new quote. This resets
                          price mappings, delivery settings and any correction
                          link in the start form. Check all items and terms before
                          starting. The original quote stays waiting.
                        </p>
                        <p
                          className="text-sm leading-6"
                          data-testid="assignment-verified-price-lookup-typed-note"
                        >
                          Typed answers cannot change the price or quantity.
                          Start a new quote with corrected terms or a verified
                          source.
                        </p>
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-auto min-h-[44px] max-w-full whitespace-normal py-2 text-base leading-6"
                          data-testid="assignment-use-source-for-new-quote"
                          disabled={busy || !answerSource}
                          onClick={() => {
                            const source = answerSource;
                            if (!source) return;
                            const nextSourceKey = sourceKey(source);
                            if (nextSourceKey !== selectedSourceKey) {
                              guidedSourceChanged.current = true;
                            }
                            setSelectedSourceKey(nextSourceKey);
                            setCorrectsRunId("");
                            setStartDraft((draft) => ({
                              ...draft,
                              deliverableKind: "document_reply",
                              employeeDecides: false,
                              discover: false,
                              recipient: "",
                              correlation: "",
                            }));
                            setQuoteMode("guided");
                            setQuoteUseSourcePrices(true);
                            setMeasure("");
                            setCustomMeasure("");
                            setStandingRecipients("");
                            setStandingMax("");
                            setQuotePriceMapping({
                              item_column: "",
                              price_column: "",
                              currency_column: "",
                            });
                            setQuotePriceCurrencyMode("column");
                            setQuotePriceCurrencyConfirmed(false);
                            setFormulaColumn("");
                            setFormulaRow("");
                            setFormulaCategory("");
                            setFormulaUnit("");
                            setNotice(
                              "This source is selected for a new quote in the "
                              + "start form. The original assignment stays "
                              + "waiting even after you start another quote. "
                              + "Review the quote items and enter the terms "
                              + "before starting."
                            );
                            focusNewAssignmentSourceRef.current = true;
                            const select = newAssignmentSourceRef.current;
                            if (select && !select.disabled) {
                              select.focus();
                              focusNewAssignmentSourceRef.current = false;
                            }
                          }}
                        >
                          Choose this source for a new quote
                        </Button>
                      </>
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-auto min-h-[44px] max-w-full whitespace-normal py-2 text-base leading-6"
                        data-testid="assignment-use-source"
                        disabled={busy || !answerSource}
                        onClick={() =>
                          act(async () => {
                            const source = answerSource;
                            if (!source) return;
                            await addAssignmentSource(detail.run_id, {
                              kind: source.kind,
                              document_id: source.document_id || undefined,
                              dataset_name: source.dataset_name,
                              source: source.source,
                              external_id: source.external_id,
                              source_version: source.source_version,
                              sheet: source.sheet,
                            }, "the user supplied the source named by the open question");
                            // The authenticated source route owns the
                            // same-task continuation once it accepts a source
                            // that settles this question. A second client
                            // advance would duplicate that consumer call.
                          }, detail.run_id)
                        }
                      >
                        Use selected source
                      </Button>
                    )}
                  </div>
                ) : null}
              </div>
            ) : null}
            <details
              className="rounded-lg border border-border bg-muted/30 p-3 text-sm leading-6 text-foreground"
              data-testid="assignment-operational-details"
            >
              <summary className="flex min-h-[44px] cursor-pointer items-center text-base font-semibold">
                Timing &amp; operational details
              </summary>
              <div className="mt-3 space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-muted-foreground">Recorded status</span>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-xs font-semibold leading-5 ${
                      STATE_STYLES[budgetStopped ? "cancelled" : detail.assignment.status]
                        || STATE_STYLES.planned
                    }`}
                    data-testid="assignment-detail-status"
                  >
                    {budgetStopped ? "Stopped" : detail.assignment.status}
                  </span>
                </div>
                <p className="text-muted-foreground">
                  Plan revision {detail.assignment.plan_revision}
                  {detail.assignment.teaching_revision
                  && detail.assignment.teaching_revision !== "untrained"
                    ? ` · teaching ${detail.assignment.teaching_revision}`
                    : ""}
                </p>
                {detail.assignment.progress ? (
                  <div
                    className="space-y-1.5"
                    data-testid="assignment-progress"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-muted-foreground">
                      <span>
                        {detail.assignment.progress.completed_steps}/
                        {detail.assignment.progress.required_steps} required steps
                      </span>
                      <span>
                        {Number(detail.assignment.budget?.working_seconds || 0).toFixed(0)}s
                        work ·{" "}
                        {Number(detail.assignment.budget?.paused_seconds || 0).toFixed(0)}s
                        paused
                      </span>
                    </div>
                    <div className="h-2 overflow-hidden rounded bg-slate-200 dark:bg-slate-700">
                      <div
                        className="h-full bg-emerald-600 dark:bg-emerald-400"
                        style={{
                          width: `${
                            detail.assignment.progress.required_steps
                              ? Math.min(
                                  100,
                                  (detail.assignment.progress.completed_steps /
                                    detail.assignment.progress.required_steps) *
                                    100,
                                )
                              : 0
                          }%`,
                        }}
                      />
                    </div>
                    {detail.assignment.progress.waiting_steps ||
                    detail.assignment.progress.open_gap_count ? (
                      <p className="text-amber-800 dark:text-amber-200">
                        {detail.assignment.progress.waiting_steps} waiting ·{" "}
                        {detail.assignment.progress.open_gap_count} open question(s)
                      </p>
                    ) : null}
                  </div>
                ) : null}
                {Number(detail.assignment.budget?.max_cost_usd || 0) > 0 ? (
                  <p
                    className="text-muted-foreground"
                    data-testid="assignment-cost-budget"
                  >
                    Cost budget: $
                    {Number(detail.assignment.budget?.cost_usd || 0).toFixed(2)} used
                    {" · "}$
                    {Number(detail.assignment.budget?.max_cost_usd || 0).toFixed(2)}{" "}
                    limit ({String(detail.assignment.budget?.cost_mode || "hard")}
                    {detail.assignment.budget?.cost_mode === "soft"
                      ? ` · authorized by ${String(
                          detail.assignment.budget?.soft_limit_authorized_by || "",
                        )}`
                      : ""}
                    )
                  </p>
                ) : null}
                {detail.assignment.standing_authority ? (
                  <p
                    className="text-emerald-800 dark:text-emerald-200"
                    data-testid="assignment-standing-authority"
                  >
                    Standing authority:{" "}
                    {String(detail.assignment.standing_authority.used_effects || 0)}
                    /{String(detail.assignment.standing_authority.max_effects || 0)}{" "}
                    sends used ·{" "}
                    {(detail.assignment.standing_authority.recipients || []).join(", ")}
                  </p>
                ) : null}
                {detail.assignment.teaching_revision !== "untrained" ? (
                  <p
                    className="text-muted-foreground"
                    data-testid="teaching-snapshot-note"
                  >
                    Teaching is snapshotted at start. Later teaching changes apply to
                    new work; this assignment keeps its accepted revision until an
                    explicit reassessment.
                  </p>
                ) : null}
              </div>
            </details>
            {verifiedResult ? null : <ReviewEvidence key={detail.run_id} detail={detail} />}

          {step ? (
            <div className="rounded-lg border border-border bg-muted/30 p-3 text-base leading-6 text-foreground">
              <p className="font-semibold">
                {step.status === "awaiting_approval"
                  ? "Awaiting approval"
                  : step.status === "waiting"
                    ? "Waiting"
                    : "Current step"}
                : {step.title}
              </p>
              {waitingParty ? (
                <p className="mt-1 text-sm text-amber-800 dark:text-amber-200">
                  Waiting for {waitingParty}
                </p>
              ) : null}
              {step?.standing_authority_receipt?.grant_id ? (
                <p
                  className="mt-1 text-sm text-emerald-800 dark:text-emerald-200"
                  data-testid="assignment-standing-receipt"
                >
                  Covered by bounded standing authority · use{" "}
                  {String(step.standing_authority_receipt.use)}/
                  {String(step.standing_authority_receipt.max_effects)}
                </p>
              ) : null}
            </div>
          ) : null}

          {step?.status === "waiting" && step.waiting.correlation_id ? (
            <div className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-6 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100 sm:p-4">
              <p className="font-semibold">Correlated response</p>
              <p>
                Waiting for{" "}
                {String(step.waiting.detail || step.waiting.fact
                  || "an external fact")}{" "}
                from {waitingParty || "an authorized source"}
                {step.waiting.subject
                  ? ` · subject: ${String(step.waiting.subject)}`
                  : ""}.
                {step.waiting.blocks
                  ? ` This blocks ${String(step.waiting.blocks)}.`
                  : ""}
              </p>
              <p className="text-sm leading-6 text-amber-900 dark:text-amber-100">
                {detail.employee_job.ready_work?.length
                  ? `Work that can continue: ${detail.employee_job.ready_work
                      .map((item) => item.label || item.operation)
                      .join(", ")}.`
                  : "No independent work is ready until the reply arrives."}
              </p>
              {step.verified_reply_source_bound ? (
                <p>Waiting for a reply from the verified mailbox.</p>
              ) : (
                <>
              <p className="text-sm leading-6">
                Paste only the authorized response
                {step.waiting.expected_answer_type
                  ? ` (expected ${String(step.waiting.expected_answer_type)})`
                  : ""}
                ; it is evidence, not teaching.
              </p>
              <div className="mt-1 space-y-1">
                <input
                  value={responseDraft}
                  onChange={(e) => setResponseDraft(e.target.value)}
                  placeholder="Authorized response"
                  className="w-full rounded-md border border-amber-300 bg-white px-3 py-2 text-base leading-6 text-amber-950 dark:border-amber-700 dark:bg-slate-950 dark:text-amber-50"
                  aria-label="Correlated response"
                />
                <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  value={resolutionValue}
                  onChange={(e) => setResolutionValue(e.target.value)}
                  placeholder="Exact value (optional, for agreeing with an established fact)"
                  className="min-w-0 flex-1 rounded-md border border-amber-300 bg-white px-3 py-2 text-base leading-6 text-amber-950 dark:border-amber-700 dark:bg-slate-950 dark:text-amber-50"
                  aria-label="Exact resolution value"
                  data-testid="assignment-resolution-value"
                />
                <Button
                  size="sm"
                  className="min-h-[44px] text-base"
                  disabled={busy || !responseDraft.trim()}
                  onClick={() =>
                    act(async () => {
                      const result = await recordAssignmentResponse(
                        detail.run_id,
                        String(step.waiting.correlation_id),
                        responseDraft,
                        "",
                        resolutionValue.trim() || undefined,
                        String(step.waiting.party || "")
                      );
                      if (result?.status === "conflict"
                          || result?.status === "partial"
                          || result?.status === "unavailable"
                          || result?.status === "incomplete") {
                        setNotice(
                          String(result.message || "The reply conflicts with "
                            + "the source and did not complete the wait.")
                        );
                      } else if (result?.status === "unmatched") {
                        setNotice(
                          String(result.message || "The reply did not match "
                            + "an open correlation.")
                        );
                      }
                    }, detail.run_id)
                  }
                >
                  <Send className="h-3 w-3" /> Deliver
                </Button>
                </div>
              </div>
                </>
              )}
            </div>
          ) : null}

          {step?.adapter === "assignment.wait" && step.status === "waiting"
          && step.waiting.typed_binding === true
          && detail.can_assign_question_recipient && detail.task_version ? (
            <AssignmentReplySource
              key={`${detail.run_id}:${step.step_id}:${String(step.waiting.correlation_id)}`}
              runId={detail.run_id}
              questionId={step.step_id}
              taskVersion={detail.task_version}
              replySourceBound={step.verified_reply_source_bound}
              onBound={() => void refreshDetail(detail.run_id)}
              answerExample={step.waiting.expected_answer_type === "lead_time"
                ? "Answer: 7 business days" : undefined}
              expectedAnswerKind={
                ["price", "amount", "quantity"].includes(String(step.waiting.expected_answer_type))
                  ? "number"
                  : ["confirmation", "eligibility"].includes(String(step.waiting.expected_answer_type))
                    ? "boolean" : "text"
              }
            />
          ) : null}

          {invoiceCommitmentSteps.map((invoiceStep) => {
            const operation = (detail.operations || []).find(
              (item) =>
                invoiceStep.operation_id &&
                String(item.operation_id) === String(invoiceStep.operation_id)
            );
            return (
              <InvoiceCommitmentReview
                key={`${detail.run_id}:${invoiceStep.step_id}`}
                runId={detail.run_id}
                stepId={invoiceStep.step_id}
                expectedReplyId={invoiceCommitmentReplyId(
                  invoiceStep,
                  operation
                )}
              />
            );
          })}

          {detail.assignment.status === "failed" && detail.assignment.steps.length === 1 && detail.assignment.steps.map((s) => {
            if (!(s.status === "failed" && s.effect === "read_only" && s.adapter === "action.registry" && s.operation_type === "retrieve" && s.operation_id)) {
              return null;
            }
            const rawMessage = String(s.failure?.message || "The source records could not be verified.");
            const cleanedMessage = rawMessage.replace(/^registered action [\s\S]*? did not apply:\s*/i, "");
            const message = cleanedMessage.length > 240 ? `${cleanedMessage.slice(0, 240)}…` : cleanedMessage;
            const rechecksRemaining = s.rechecks_remaining;
            const existingReview = failedStepDisposition(s, detail);
            const reviewKey = `${detail.run_id}:${s.operation_id}`;
            const reviewNote = reviewNotes[reviewKey] || "";
            const trimmedReviewNote = reviewNote.trim();
            const reviewNoteValid = trimmedReviewNote.length > 0 && trimmedReviewNote.length <= 300;

            const matchingBillOperations = (Array.isArray(detail.operations) ? detail.operations : []).filter((operation) => {
              const candidate = recordValue(operation);
              return candidate !== null
                && candidate.step_id === s.step_id
                && candidate.operation_id === s.operation_id
                && candidate.type === "retrieve"
                && candidate.status === "failed"
                && candidate.review_code === "bill_item_unlinked";
            });
            const currentBillOperation = matchingBillOperations.length === 1 ? matchingBillOperations[0] : null;
            const isCurrentBill = currentBillOperation !== null;
            const chargeOutsidePoChecked = isCurrentBill && Boolean(chargeOutsidePoReviews[reviewKey]);
            const billArithmetic = currentBillOperation ? reviewArithmeticDetails(currentBillOperation) : null;
            const billSources = currentBillOperation ? validatedReviewSources(currentBillOperation) : null;
            const billReviewState = existingReview ? "reviewed" : "needs review";
            const reviewHeading = billArithmetic
              ? `Bill line ${billArithmetic.line} ${billReviewState}`
              : isCurrentBill
                ? `Supplier bill ${billReviewState}`
                : "Check source records";
            const recordActionLabel = isCurrentBill ? "Record reviewer decision" : "Record review";
            const sourceLabel = (source: { kind: string }) =>
              REVIEW_SOURCE_LABELS[source.kind as keyof typeof REVIEW_SOURCE_LABELS];
            return (
              <div
                key={s.step_id}
                className={
                  isCurrentBill
                    ? "mb-2 min-w-0 space-y-2.5 rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-6 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-50 sm:p-4"
                    : "mb-2 min-w-0 space-y-4 rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-7 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-50 sm:p-4"
                }
                data-testid={isCurrentBill ? "assignment-supplier-review-focus" : undefined}
              >
                <h3 className={`break-words text-lg font-semibold ${isCurrentBill ? "leading-6" : "leading-7"} text-amber-950 dark:text-amber-50`}>{reviewHeading}</h3>
                <p className={`break-words text-base ${isCurrentBill ? "leading-6" : "leading-7"} text-amber-900 dark:text-amber-100`}>
                  {isCurrentBill ? BILL_ITEM_UNLINKED_SUMMARY : message}
                </p>
                {billArithmetic ? (
                  <dl
                    className="min-w-0 space-y-0.5 rounded-md border border-amber-200 bg-white/70 px-2.5 py-1.5 text-base leading-6 dark:border-amber-800 dark:bg-slate-900/40"
                    data-testid="assignment-supplier-review-discrepancy"
                  >
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                      <dt className="font-semibold text-amber-950 dark:text-amber-50">Unresolved line amount</dt>
                      <dd className="break-words text-amber-900 dark:text-amber-100">{billArithmetic.currency} {billArithmetic.lineAmount}</dd>
                    </div>
                    <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                      <dt className="font-semibold text-amber-950 dark:text-amber-50">Difference</dt>
                      <dd className="break-words font-semibold text-amber-900 dark:text-amber-100">{billArithmetic.currency} {billArithmetic.difference}</dd>
                    </div>
                  </dl>
                ) : null}
                {billArithmetic ? (
                  <details className="min-w-0 rounded-md border border-amber-200 bg-white/70 text-base dark:border-amber-800 dark:bg-slate-900/40">
                    <summary className="min-h-[44px] cursor-pointer px-2.5 py-2.5 font-semibold leading-6 text-amber-950 dark:text-amber-50">
                      Arithmetic details
                    </summary>
                    <dl className="min-w-0 space-y-0.5 border-t border-amber-200 px-2.5 py-2 text-base leading-6 dark:border-amber-800">
                      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                        <dt className="font-semibold text-amber-950 dark:text-amber-50">Bill total</dt>
                        <dd className="break-words text-amber-900 dark:text-amber-100">{billArithmetic.currency} {billArithmetic.bill}</dd>
                      </div>
                      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                        <dt className="font-semibold text-amber-950 dark:text-amber-50">Purchase order total</dt>
                        <dd className="break-words text-amber-900 dark:text-amber-100">{billArithmetic.currency} {billArithmetic.purchaseOrder}</dd>
                      </div>
                    </dl>
                  </details>
                ) : null}
                {existingReview ? (
                  <p
                    className={`break-words text-base ${isCurrentBill ? "leading-6" : ""} text-amber-900 dark:text-amber-100`}
                    data-testid={`assignment-review-recorded-${s.step_id}`}
                  >
                    Review recorded for this failed read. The failed read is kept unchanged; see Read history.
                  </p>
                ) : (
                  <section
                    className={
                      isCurrentBill
                        ? "min-w-0 space-y-2 rounded-lg border border-amber-200 bg-white/80 p-2.5 dark:border-amber-800 dark:bg-slate-900/60"
                        : "min-w-0 space-y-3 rounded-lg border border-amber-200 bg-white/80 p-3 dark:border-amber-800 dark:bg-slate-900/60"
                    }
                    data-testid={`assignment-record-review-${s.step_id}`}
                  >
                    <h4 className="break-words text-base font-semibold text-amber-950 dark:text-amber-50">
                      {isCurrentBill ? "Reviewer decision" : "Record review"}
                    </h4>
                    <p className={`break-words text-base ${isCurrentBill ? "leading-6" : "leading-7"} text-amber-900 dark:text-amber-100`}>
                      {isCurrentBill
                        ? "Saves the reviewer note only; does not change Zoho or resolve the line. Failed read unchanged."
                        : "Accept this failed read in the review record. This records only the review; the failed read stays unchanged."}
                    </p>
                    {isCurrentBill ? (
                      <div className="flex min-w-0 items-baseline justify-between gap-2">
                        <label
                          className="block text-base font-semibold text-amber-950 dark:text-amber-50"
                          htmlFor={`review-note-${s.step_id}`}
                        >
                          Review note (required)
                        </label>
                        <p
                          className="shrink-0 break-words text-sm text-amber-900 dark:text-amber-100"
                          data-testid={`assignment-review-note-count-${s.step_id}`}
                        >
                          {reviewNote.length}/300 characters
                        </p>
                      </div>
                    ) : (
                      <label
                        className="block text-base font-semibold text-amber-950 dark:text-amber-50"
                        htmlFor={`review-note-${s.step_id}`}
                      >
                        Review note (required)
                      </label>
                    )}
                    <textarea
                      id={`review-note-${s.step_id}`}
                      key={reviewKey}
                      value={reviewNote}
                      onChange={(event) =>
                        setReviewNotes((current) => ({
                          ...current,
                          [reviewKey]: event.target.value,
                        }))
                      }
                      maxLength={300}
                      required
                      aria-required="true"
                      rows={2}
                      className="w-full min-w-0 rounded-md border border-amber-300 bg-white p-3 text-base leading-6 text-amber-950 placeholder:text-amber-700/70 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-400/40 dark:border-amber-700 dark:bg-slate-950 dark:text-amber-50 dark:placeholder:text-amber-200/60 dark:focus:border-amber-400 dark:focus:ring-amber-400/40"
                      placeholder="Why is this failed read accepted? Up to 300 characters. Do not include sensitive details."
                      data-testid={`assignment-review-note-${s.step_id}`}
                    />
                    {!isCurrentBill ? (
                      <p
                        className="break-words text-sm text-amber-900 dark:text-amber-100"
                        data-testid={`assignment-review-note-count-${s.step_id}`}
                      >
                        {reviewNote.length}/300 characters
                      </p>
                    ) : null}
                    {isCurrentBill ? (
                      <div className="min-w-0 space-y-1 rounded-lg border border-amber-200 bg-amber-50/80 p-2.5 dark:border-amber-800 dark:bg-slate-950/40">
                        <label
                          htmlFor={`review-charge-outside-po-${s.step_id}`}
                          className="flex min-h-[44px] min-w-0 cursor-pointer items-start gap-2 py-1"
                        >
                          <input
                            id={`review-charge-outside-po-${s.step_id}`}
                            type="checkbox"
                            checked={chargeOutsidePoChecked}
                            onChange={(event) => {
                              const checked = event.target.checked;
                              setChargeOutsidePoReviews((current) => {
                                const next = { ...current };
                                if (checked) next[reviewKey] = true;
                                else delete next[reviewKey];
                                return next;
                              });
                            }}
                            aria-describedby={`review-charge-outside-po-help-${s.step_id}`}
                            className="mt-0.5 h-5 w-5 shrink-0 cursor-pointer accent-amber-700 dark:accent-amber-400"
                            data-testid={`assignment-review-charge-outside-po-${s.step_id}`}
                          />
                          <span className="min-w-0 break-words text-base font-medium leading-6 text-amber-950 dark:text-amber-50">
                            Document as a separate charge outside the purchase order (for example, freight)
                          </span>
                        </label>
                        <p
                          id={`review-charge-outside-po-help-${s.step_id}`}
                          className="break-words text-sm leading-5 text-amber-900 dark:text-amber-100"
                          data-testid={`assignment-review-charge-outside-po-help-${s.step_id}`}
                        >
                          The mismatch stays open. This note does not approve or post the charge and creates no future rule.
                        </p>
                      </div>
                    ) : null}
                    <Button
                      size="sm"
                      type="button"
                      className={isCurrentBill ? "min-h-[44px] w-full text-base sm:w-auto" : "min-h-[44px] text-base"}
                      data-testid={`assignment-record-review-submit-${s.step_id}`}
                      disabled={busy || !reviewNoteValid}
                      onClick={() => {
                        const operationId = String(s.operation_id);
                        const note = trimmedReviewNote;
                        if (!note || note.length > 300) return;
                        setBusy(true);
                        setError(null);
                        setNotice(null);
                        void (async () => {
                          try {
                            const result = chargeOutsidePoChecked
                              ? await recordAssignmentDisposition(
                                  detail.run_id,
                                  s.step_id,
                                  operationId,
                                  note,
                                  "charge_outside_po",
                                )
                              : await recordAssignmentDisposition(
                                  detail.run_id,
                                  s.step_id,
                                  operationId,
                                  note,
                                );
                            const projection = result as Partial<AssignmentDetail> | null;
                            if (
                              projection
                              && typeof projection === "object"
                              && projection.assignment
                              && Array.isArray(projection.assignment.steps)
                            ) {
                              setDetail({ ...detail, ...projection } as AssignmentDetail);
                            } else {
                              await refreshDetail(detail.run_id);
                            }
                            await refreshList();
                            setReviewNotes((current) => {
                              const next = { ...current };
                              delete next[reviewKey];
                              return next;
                            });
                            setChargeOutsidePoReviews((current) => {
                              const next = { ...current };
                              delete next[reviewKey];
                              return next;
                            });
                            setNotice(
                              result?.status === "already_recorded"
                                ? "Review was already recorded for this failed read. The original failure is kept."
                                : "Review recorded for this failed read. The original failure is kept."
                            );
                          } catch (err) {
                            setError(userFacingError(err, "Action failed"));
                          } finally {
                            setBusy(false);
                          }
                        })();
                      }}
                    >
                      {recordActionLabel}
                    </Button>
                  </section>
                )}
                {billSources && billSources.length > 0 ? (
                  <div className="min-w-0 space-y-1.5 border-t border-amber-200 pt-3 dark:border-amber-800">
                    <p className="text-base font-semibold text-amber-950 dark:text-amber-50">Source records</p>
                    <ul className="min-w-0 space-y-1">
                      {billSources.map((source, index) => (
                        <li
                          key={`${source.kind}:${source.resource_id}:${index}`}
                          className="break-words text-base text-amber-900 dark:text-amber-100"
                        >
                          <span className="font-semibold text-amber-950 dark:text-amber-50">{sourceLabel(source)}</span>{" "}
                          <span>{source.resource_id}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {isCurrentBill ? (
                  <details className="min-w-0 text-base">
                    <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold text-amber-950 dark:text-amber-50">Details</summary>
                    <p className="mt-1 break-words text-base leading-7 text-amber-900 dark:text-amber-100 [overflow-wrap:anywhere]">
                      {cleanedMessage}
                    </p>
                    {billSources && billSources.length > 0 ? (
                      <ul className="mt-2 min-w-0 space-y-1">
                        {billSources.map((source, index) => (
                          <li
                            key={`${source.kind}:${source.resource_id}:${index}`}
                            aria-label={`${sourceLabel(source)} version`}
                            className="break-words text-sm leading-6 text-amber-900 dark:text-amber-100"
                          >
                            {source.version ? `Version ${source.version}` : "Version unavailable"}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </details>
                ) : null}
                {rechecksRemaining === 0 ? (
                  <section className="min-w-0 space-y-1.5 rounded-lg border border-amber-200 bg-amber-100/60 p-3 dark:border-amber-800 dark:bg-slate-900/60">
                    <h4 className="text-base font-semibold text-amber-950 dark:text-amber-50">Recheck</h4>
                    <p className="break-words text-base leading-7 text-amber-900 dark:text-amber-100" role="status">
                      Recheck limit reached. Correct the records, then start a new review. This assignment is kept for history.
                    </p>
                  </section>
                ) : (
                  <section
                    className="min-w-0 space-y-3 rounded-lg border border-amber-200 bg-amber-100/60 p-3 dark:border-amber-800 dark:bg-slate-900/60"
                    aria-label="Recheck records"
                  >
                    <h4 className="text-base font-semibold text-amber-950 dark:text-amber-50">Recheck</h4>
                    {rechecksRemaining === 1 && (
                      <p className="break-words text-base font-medium text-amber-900 dark:text-amber-100" role="status">
                        One recheck left.
                      </p>
                    )}
                    <p className="break-words text-base leading-7 text-amber-900 dark:text-amber-100">Correct the source records first. This checks the same IDs and keeps the earlier attempt.</p>
                    <div className="min-w-0 space-y-2">
                      <label className="block text-base font-semibold text-amber-950 dark:text-amber-50" htmlFor={`correction-note-${s.step_id}`}>
                        Correction note (optional)
                      </label>
                      <textarea
                        id={`correction-note-${s.step_id}`}
                        key={`${detail.run_id}:${s.operation_id}`}
                        ref={correctionNoteRef}
                        maxLength={300}
                        rows={2}
                        className="w-full min-w-0 rounded-md border border-amber-300 bg-white p-3 text-base leading-6 text-amber-950 placeholder:text-amber-700/70 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-400/40 dark:border-amber-700 dark:bg-slate-950 dark:text-amber-50 dark:placeholder:text-amber-200/60 dark:focus:border-amber-400 dark:focus:ring-amber-400/40"
                        placeholder="What changed? Do not include sensitive details."
                      />
                      <Button
                        size="sm"
                        className="min-h-[44px] text-base"
                        disabled={busy}
                        onClick={() => {
                          const correctionNote = correctionNoteRef.current?.value.trim();
                          act(
                            () =>
                              correctionNote
                                ? recheckAssignmentRead(detail.run_id, s.step_id, String(s.operation_id), correctionNote)
                                : recheckAssignmentRead(detail.run_id, s.step_id, String(s.operation_id)),
                            detail.run_id
                          );
                        }}
                      >
                        Recheck records
                      </Button>
                    </div>
                  </section>
                )}
              </div>
            );
          })}

          {detail.assignment.steps.map((step) => {
            if (step.adapter !== 'action.registry' || step.effect !== 'read_only' || step.operation_type !== 'retrieve') {
              return null;
            }

            const matchingOperations = matchingRetrieveOperations(detail, step);

            const hasFailure = matchingOperations.some((operation) => operation.status === 'failed');
            const hasDisposition = matchingOperations.some((operation) =>
              Boolean(operationDisposition(operation, detail, step))
            );
            const singleUnlinkedAttempt = matchingOperations.length === 1
              && !hasDisposition
              && matchingOperations[0].status === 'failed'
              && matchingOperations[0].review_code === 'bill_item_unlinked'
              && validatedReviewArithmetic(matchingOperations[0]) !== null;
            const singleStoppedFailure = budgetStopped
              && matchingOperations.length === 1
              && matchingOperations[0].status === 'failed';

            if (!hasFailure || (matchingOperations.length < 2 && !hasDisposition && !singleUnlinkedAttempt && !singleStoppedFailure)) {
              return null;
            }

            const reviewCodeReasons = new Map<string, string>([
              ['bill_total_mismatch', 'Bill total did not match the calculation.'],
              ['bill_subtotal_mismatch', 'Bill subtotal did not match its line items.'],
              ['bill_tax_breakdown_mismatch', 'Bill tax amounts did not add up to the stated tax total.'],
              ['order_subtotal_mismatch', 'Purchase order subtotal did not match its line items.'],
              ['order_tax_total_mismatch', 'Purchase order tax total did not match the bill.'],
              ['order_is_inclusive_tax_mismatch', 'Purchase order tax treatment did not match the bill.'],
              ['order_shipping_charge_mismatch', 'Purchase order shipping charge did not match the bill.'],
              ['order_total_mismatch', 'Purchase order total did not match the bill.'],
              ['order_received_quantity_mismatch', 'Check the received quantity on each purchase order line against the order and linked receipts.'],
              ['order_bill_link_mismatch', 'Compare the purchase order linked bill with the original bill ID, number and total.'],
              ['order_receipt_link_mismatch', 'Compare the purchase order receipt list against the selected deliveries, including split receipts.'],
              ['receipt_bill_link_mismatch', "Check the receipt's billing status and linked bill lines, as well as the bill ID, supplier, currency and purchase order against the original bill."],
              ['receipt_bill_total_mismatch', 'Compare the linked bill total on the receipt with the original bill total, not the balance due.'],
              ['bill_order_line_link', 'Check each bill line against its purchase order line.'],
              ['receipt_bill_line_link', 'Check each receipt line against its bill line.'],
              ['receipt_void', 'Supplier receipt or linked bill is void.'],
              ['receipt_quantity_total_mismatch', 'Check the receipt total against its line quantities.'],
              ['receipt_line_identity', 'Receipt line identifiers must be unique. Check the original receiving records for duplicate or malformed line IDs.'],
              ['bill_line_identity', 'Bill line identifiers must be unique. Check the original bill records for duplicate or malformed line IDs.'],
              ['bill_item_unlinked', 'Is this a separate charge such as freight, or does the merchandise need an item link? Check the original bill before retrying.'],
              ['order_line_identity', 'Order line identifiers must be unique. Check the original order records for duplicate or malformed line IDs.'],
            ]);

            return (
              <details key={step.step_id} className="min-w-0 rounded-lg border border-border bg-muted/20 p-3 text-sm leading-6 text-foreground" open={singleUnlinkedAttempt}>
                <summary className="flex min-h-[44px] cursor-pointer items-center font-semibold">
                  Read history ({matchingOperations.length}) — {step.title}
                </summary>
                <ol className="mt-2 list-decimal space-y-2 pl-5">
                  {matchingOperations.map((operation) => {
                    const disposition = operationDisposition(operation, detail, step);
                    return (
                    <li key={operation.operation_id}>
                      {operation.status === 'applied'
                        ? 'Read succeeded'
                        : operation.status === 'failed'
                          ? 'Failed'
                          : 'Pending review'}{' '}
                      <code className="break-all">{operation.operation_id}</code>
                      {operation.status === 'failed' && reviewCodeReasons.has(operation.review_code) && (
                        <div className="mt-0.5">{reviewCodeReasons.get(operation.review_code)}</div>
                      )}
                      {operation.status === 'failed' && operation.review_code === 'bill_item_unlinked' && (() => {
                        const arithmetic = validatedReviewArithmetic(operation);
                        if (!arithmetic) {
                          return null;
                        }
                        const reviewSources = validatedReviewSources(operation);
                        return (
                          <div className="mt-1 break-words text-muted-foreground">
                            Source arithmetic: <span className="text-foreground">{arithmetic}</span>
                            {reviewSources && (
                              <details className="mt-2 rounded-md border border-border bg-card p-2">
                                <summary className="list-item min-h-[44px] cursor-pointer py-2.5 font-medium text-base leading-6 text-foreground">Verify records ({reviewSources.length})</summary>
                                <ul className="mt-1 list-disc space-y-1 pl-5">
                                  {reviewSources.map((source) => (
                                    <li key={`${source.kind}-${source.resource_id}`} className="break-words">
                                      <span className="font-medium">{REVIEW_SOURCE_LABELS[source.kind]}</span>{" "}
                                      <span className="break-all">{source.resource_id}</span>
                                      {" · "}
                                      <span>{source.version ? `Version ${source.version}` : "Version unavailable"}</span>
                                    </li>
                                  ))}
                                </ul>
                              </details>
                            )}
                          </div>
                        );
                      })()}
                      {operation.status === 'failed' && (() => {
                        const rawNote = (operation as unknown as { correction_note?: unknown }).correction_note;
                        if (!rawNote || typeof rawNote !== 'object' || Array.isArray(rawNote)) {
                          return null;
                        }
                        const note = rawNote as { text?: unknown; reviewer_id?: unknown; at?: unknown };
                        const text = typeof note.text === 'string' ? note.text.trim() : '';
                        if (!text) {
                          return null;
                        }
                        const reviewerId = typeof note.reviewer_id === 'string' ? note.reviewer_id.trim() : '';
                        const at = typeof note.at === 'string' ? note.at.trim() : '';
                        return (
                          <div className="mt-1 break-words rounded-md border border-border bg-card p-2 text-slate-700 dark:text-slate-200">
                            <p className="whitespace-pre-wrap">{text}</p>
                            {(reviewerId || at) && (
                              <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                                {reviewerId && <>Reviewer: <span>{reviewerId}</span></>}
                                {reviewerId && at && ' · '}
                                {at && <>Time: <time dateTime={at}>{at}</time></>}
                              </p>
                            )}
                          </div>
                        );
                      })()}
                      {disposition && (
                        <RecordedReview
                          disposition={disposition}
                          operationId={String(operation.operation_id)}
                        />
                      )}
                    </li>
                    );
                  })}
                </ol>
              </details>
            );
          })}

          <section className="space-y-3" aria-labelledby="assignment-completed-work-heading">
            <h4 id="assignment-completed-work-heading" className="text-lg font-semibold leading-7 text-foreground">Completed work</h4>
            <ul className="space-y-1">
              {detail.assignment.steps
                .filter((s) => s.status === "applied")
                .map((s) => (
                  <li key={s.step_id} className="flex flex-wrap items-start gap-2 text-base leading-6">
                    {s.historical_result ? (
                      <CheckCircle2 className="mt-1 h-4 w-4 shrink-0 text-muted-foreground" />
                    ) : (
                      <CheckCircle2 className="mt-1 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
                    )}
                    <span
                      className={s.historical_result ? "text-muted-foreground" : undefined}
                    >
                      {s.title}
                    </span>
                    {s.historical_result ? (
                      <span className="rounded-full border border-border px-2 py-0.5 text-xs leading-5 text-muted-foreground">
                        Previous
                      </span>
                    ) : null}
                    {s.reviewed_service_price ? (
                      <div
                        className="w-full min-w-0 pl-6 text-sm leading-6"
                        data-testid="assignment-reviewed-service-price"
                      >
                        <p className="break-words text-muted-foreground">
                          Mentor-reviewed service rate:{" "}
                          <span className="font-medium text-foreground">
                            {s.reviewed_service_price.currency}{" "}
                            {s.reviewed_service_price.value} /{" "}
                            {s.reviewed_service_price.unit}
                          </span>{" "}
                          · Lesson revision{" "}
                          <span className="font-medium text-foreground">
                            {s.reviewed_service_price.lesson_revision}
                          </span>
                        </p>
                        <details className="mt-1 min-w-0 rounded-md border border-border bg-muted/20 text-sm">
                          <summary className="min-h-[44px] cursor-pointer px-2.5 py-2.5 font-medium text-foreground">
                            Rate evidence details
                          </summary>
                          <dl className="min-w-0 space-y-1 border-t border-border px-2.5 py-2 text-muted-foreground">
                            <div className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:gap-2">
                              <dt className="shrink-0 font-medium text-foreground">
                                Receipt digest
                              </dt>
                              <dd className="min-w-0 break-all font-mono">
                                {s.reviewed_service_price.digest}
                              </dd>
                            </div>
                            <div className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:gap-2">
                              <dt className="shrink-0 font-medium text-foreground">
                                Email source revision
                              </dt>
                              <dd className="min-w-0 break-all">
                                {s.reviewed_service_price.source_revision}
                              </dd>
                            </div>
                          </dl>
                        </details>
                      </div>
                    ) : null}
                  </li>
                ))}
              {detail.assignment.steps.every((s) => s.status !== "applied") ? (
                <li className="text-muted-foreground">Nothing completed yet.</li>
              ) : null}
            </ul>
            {detail.assignment.steps.some(isDisplayedResultStep) ? (
              <ul className="mt-3 space-y-4" data-testid="assignment-results">
                {detail.assignment.steps
                  .filter(isDisplayedResultStep)
                  .map((s) => (
                    <li
                      key={`${s.step_id}-result`}
                      data-testid={`assignment-result-${s.step_id}`}
                      className="min-w-0 break-words rounded-lg border border-border bg-muted/20 p-3 text-base leading-7 text-foreground [overflow-wrap:anywhere]"
                    >
                      {s.result_value ? (
                        <span className="font-semibold">
                          {s.historical_result ? "Previous result" : "Result"}:{" "}
                          {s.result_value} {s.result_unit || ""}
                        </span>
                      ) : null}
                      <QuoteMathReview step={s} />
                      {s.public_search_evidence ? (
                        <PublicResearchSources evidence={s.public_search_evidence} />
                      ) : null}
                      <FreightGuidanceAudit
                        stepId={s.step_id}
                        freight={s.reviewed_freight}
                        steps={s.historical_result ? [] : detail.assignment.steps}
                      />
                      <ManualFreightAudit
                        stepId={s.step_id}
                        freight={s.manual_freight}
                        steps={s.historical_result ? [] : detail.assignment.steps}
                      />
                      <QuantityGuidanceAudit
                        stepId={s.step_id}
                        quantity={s.reviewed_quantity}
                        steps={s.historical_result ? [] : detail.assignment.steps}
                      />
                      {s.result_measure
                      && s.result_measure.trim() !== (s.result_unit || "").trim()
                      && !(
                        validQuoteReviewLines(s)
                        && isRawQuoteTotalMeasure(s.result_measure)
                      ) ? (
                        <span className="text-muted-foreground">
                          {" "}· {s.result_measure}
                        </span>
                      ) : null}
                      {s.result_sources?.length ? (
                        <details className="mt-2 rounded-md border border-border bg-card p-3 text-sm leading-6">
                          <summary className="flex min-h-[36px] cursor-pointer items-center font-semibold text-foreground">
                            Verify sources ({s.result_sources.length})
                          </summary>
                          {s.result_breakdown ? (
                            <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm leading-6">
                              <dt className="text-muted-foreground">Item subtotal</dt>
                              <dd className="text-right tabular-nums">{s.result_breakdown.item_subtotal} {s.result_unit}</dd>
                              <dt className="text-muted-foreground">Freight</dt>
                              <dd className="text-right tabular-nums">{s.result_breakdown.freight} {s.result_unit}</dd>
                              {s.result_breakdown.tax_treatment === "included" ? (
                                <>
                                  <dt className="text-muted-foreground">Tax included</dt>
                                  <dd className="text-right tabular-nums">{s.result_breakdown.tax_amount} {s.result_unit}</dd>
                                  <dd className="col-span-2 text-muted-foreground">Tax is already included and is not added again.</dd>
                                </>
                              ) : (
                                <>
                                  <dt className="text-muted-foreground">Tax added</dt>
                                  <dd className="text-right tabular-nums">{s.result_breakdown.tax_amount} {s.result_unit}</dd>
                                </>
                              )}
                            </dl>
                          ) : null}
                          <ul className="mt-2 space-y-1 pl-5 text-sm leading-6 text-muted-foreground">
                            {s.result_sources.map((source, index) => (
                              <li key={`${source.kind}:${source.resource_id}:${source.version}:${index}`}>
                                {source.kind.replace(/[_\s]+/g, " ").trim()} · {source.resource_id} ·{" "}
                                {source.version || "Version unavailable"}
                              </li>
                            ))}
                          </ul>
                          {s.result_breakdown &&
                          s.result_breakdown.item_subtotal &&
                          s.result_breakdown.freight &&
                          s.result_breakdown.tax_amount &&
                          s.result_breakdown.tax_treatment &&
                          s.result_unit &&
                          s.result_sources?.some((source) => source.kind === "bill") ? (
                            <details className="mt-3 rounded-md border border-border bg-muted/30 p-2 text-sm leading-6">
                              <summary className="flex min-h-[36px] cursor-pointer items-center font-semibold text-foreground">
                                Accountant review note
                              </summary>
                              <textarea
                                aria-label="Accountant review draft"
                                className="mt-2 w-full resize-none rounded-md border bg-background p-3 font-mono text-sm leading-6 text-foreground dark:border-slate-600"
                                readOnly
                                rows={8}
                                value={[
                                  `Item subtotal: ${s.result_breakdown.item_subtotal} ${s.result_unit}`,
                                  `Freight: ${s.result_breakdown.freight} ${s.result_unit}`,
                                  `Tax ${s.result_breakdown.tax_treatment}: ${s.result_breakdown.tax_amount} ${s.result_unit}`,
                                  `Total: ${s.result_value || "Unavailable"} ${s.result_unit}`,
                                  "",
                                  ...(s.result_sources ?? []).map(
                                    (source) =>
                                      `${source.kind.replace(/[_\s]+/g, " ").trim()} · ${(source.resource_id ?? "").replace(/\s+/g, " ").trim()} · ${(source.version ?? "").replace(/\s+/g, " ").trim() || "Version unavailable"}`,
                                  ),
                                  ...((s.result_sources ?? []).some((source) => !(source.version ?? "").replace(/\s+/g, " ").trim())
                                    ? ["", "Recheck sources marked Version unavailable before filing."]
                                    : []),
                                  "",
                                  "Open questions",
                                  "Business purpose?",
                                  "Jurisdiction?",
                                  "Reporting period?",
                                  "Registration?",
                                  "Ledger account?",
                                  "Tax eligibility?",
                                  "",
                                  "Correction reason: ____________________",
                                  "Reviewer: ____________________",
                                  "Date: ____________________",
                                ].join("\n")}
                              />
                            </details>
                          ) : null}
                        </details>
                      ) : null}
                      {s.row_scope ? (
                        <span
                          className="text-muted-foreground"
                          data-testid={`assignment-result-row-scope-${s.step_id}`}
                        >
                          {" "}· Exact match on {s.row_scope.column} ·{" "}
                          {s.row_scope.selected_count} matching{" "}
                          {s.row_scope.selected_count === 1 ? "row" : "rows"}.
                        </span>
                      ) : null}
                      {s.aggregate_proof ? (
                        <details
                          className="mt-2 rounded-md border border-border bg-card p-2 text-sm leading-6 text-muted-foreground"
                          data-testid={`assignment-aggregate-proof-${s.step_id}`}
                        >
                          <summary className="flex min-h-[32px] cursor-pointer items-center font-semibold text-foreground">
                            Calculation sources
                          </summary>{" "}
                          <span>{s.aggregate_proof.operation}</span>
                          {s.aggregate_proof.unit_column ? (
                            <>
                              {" "}· Unit column:{" "}
                              {s.aggregate_proof.unit_column}
                            </>
                          ) : null}
                          {s.aggregate_proof.sources.map((source, index) => (
                            <span
                              key={`${source.sheet}-${source.version}-${index}`}
                              className="block"
                            >
                              {" "}· {source.sheet} ·{" "}
                              {source.selected_count}{" "}
                              {source.selected_count === 1 ? "row" : "rows"} ·{" "}
                              Revision:{" "}
                              <span className="break-all">
                                {source.version}
                              </span>
                            </span>
                          ))}
                        </details>
                      ) : null}
                      {s.discount_dates ? (
                        <details
                          className="mt-2 rounded-md border border-border bg-card p-2 text-sm leading-6 text-muted-foreground"
                          data-testid={`assignment-result-discount-dates-${s.step_id}`}
                        >
                          <summary className="flex min-h-[32px] cursor-pointer items-center font-semibold text-foreground">Discount dates</summary>
                          <div className="mt-1 space-y-1">
                            <p>Pricing date: {s.discount_dates.as_of}</p>
                            <p>Check the line totals to see which discounts applied.</p>
                            {s.discount_dates.windows.length > 0 ? (
                              <ul className="list-disc pl-4">
                                {s.discount_dates.windows.map((window, index) => (
                                  <li key={index}>
                                    Agreement window:{" "}
                                    {window.effective_from && window.effective_to
                                      ? `${window.effective_from} to ${window.effective_to}`
                                      : window.effective_from
                                        ? `From ${window.effective_from}`
                                        : `Through ${window.effective_to}`}
                                  </li>
                                ))}
                              </ul>
                            ) : null}
                          </div>
                        </details>
                      ) : null}
                      {s.price_proof ? (
                        <details
                          className="mt-2 rounded-md border border-border bg-card p-2 text-sm leading-6 text-muted-foreground"
                          data-testid={`assignment-result-price-proof-${s.step_id}`}
                        >
                          <summary className="flex min-h-[32px] cursor-pointer items-center font-semibold text-foreground">
                            Price source
                          </summary>
                          <div className="mt-1 space-y-1.5">
                            <p data-testid={`assignment-result-price-proof-reminder-${s.step_id}`}>
                              Prices use the saved workbook values. Recalculate
                              formulas in the workbook before relying on a new
                              price.
                            </p>
                            {textValue(s.price_proof.evaluated_date)
                            || (s.price_proof.row_dates || []).some((rowDate) =>
                              textValue(rowDate.valid_from)
                              || textValue(rowDate.valid_to)) ? (
                              <div
                                className="space-y-0.5"
                                data-testid={`assignment-result-price-proof-dates-${s.step_id}`}
                              >
                                {textValue(s.price_proof.evaluated_date) ? (
                                  <p data-testid={`assignment-result-price-proof-checked-${s.step_id}`}>
                                    {`Checked on ${textValue(s.price_proof.evaluated_date)} UTC`}
                                  </p>
                                ) : null}
                                {(s.price_proof.row_dates || []).map(
                                  (rowDate, index) => {
                                    const from = textValue(rowDate.valid_from);
                                    const to = textValue(rowDate.valid_to);
                                    if (!from && !to) return null;
                                    return (
                                      <p key={`${rowDate.row}:${index}`}>
                                        {`Row ${rowDate.row}${
                                          from ? ` · From ${from}` : ""
                                        }${to ? ` · Through ${to}` : ""}`}
                                      </p>
                                    );
                                  }
                                )}
                                <p data-testid={`assignment-result-price-proof-dates-note-${s.step_id}`}>
                                  These dates apply to the source prices.
                                  Recheck before using a saved quote.
                                </p>
                              </div>
                            ) : null}
                            <p>Sheet: {s.price_proof.sheet}</p>
                            <p>Price column: {s.price_proof.column}</p>
                            <p>Row numbers: {s.price_proof.rows.join(", ")}</p>
                            <p className="break-all">
                              Version: {s.price_proof.version}
                            </p>
                            {s.price_proof.confirmed_price_currency ? (
                              <p
                                data-testid={`assignment-result-price-proof-confirmed-currency-${s.step_id}`}
                              >
                                Reviewer confirmed currency:{" "}
                                {s.price_proof.confirmed_price_currency}
                              </p>
                            ) : null}
                          </div>
                        </details>
                      ) : null}
                      {s.formula_proof ? (
                        <details
                          className="mt-2 rounded-md border border-border bg-card p-2 text-sm leading-6 text-muted-foreground"
                          data-testid={`assignment-result-formula-proof-${s.step_id}`}
                          aria-label="Formula proof"
                        >
                          <summary className="flex min-h-[32px] cursor-pointer flex-wrap items-center gap-2 font-semibold text-foreground">
                            <span>Formula source</span>
                            <span className="rounded-full border border-border px-2 py-0.5 text-xs font-medium leading-5 text-muted-foreground">
                              Raw cell trace
                            </span>
                          </summary>
                          <div className="mt-2 space-y-1.5">
                            <p
                              className="break-words [overflow-wrap:anywhere]"
                              data-testid={`assignment-result-formula-proof-cell-${s.step_id}`}
                            >
                              Cell:{" "}
                              <span className="font-mono">
                                {s.formula_proof.cell}
                              </span>
                            </p>
                            <p
                              className="break-words [overflow-wrap:anywhere]"
                              data-testid={`assignment-result-formula-proof-formula-${s.step_id}`}
                            >
                              Formula:{" "}
                              <span className="font-mono">
                                {s.formula_proof.formula}
                              </span>
                            </p>
                            <p
                              className="break-words [overflow-wrap:anywhere]"
                              data-testid={`assignment-result-formula-proof-computation-${s.step_id}`}
                            >
                              Computed value:{" "}
                              <span className="font-mono">
                                {s.formula_proof.computation}
                              </span>
                            </p>
                            {typeof s.formula_proof.cached_value === "string" &&
                            s.formula_proof.cached_value.trim() !== "" ? (
                              <>
                                <p
                                  className="break-words [overflow-wrap:anywhere]"
                                  data-testid={`assignment-result-formula-proof-cached-value-${s.step_id}`}
                                >
                                  Stored workbook value:{" "}
                                  <span className="font-mono">
                                    {s.formula_proof.cached_value}
                                  </span>
                                </p>
                                <p
                                  className="text-muted-foreground"
                                  data-testid={`assignment-result-formula-proof-cached-value-note-${s.step_id}`}
                                >
                                  Atom uses the computed value for calculations.
                                </p>
                              </>
                            ) : null}
                            <p
                              className="break-words [overflow-wrap:anywhere]"
                              data-testid={`assignment-result-formula-proof-workbook-revision-${s.step_id}`}
                            >
                              Workbook revision:{" "}
                              <span className="font-mono">
                                {s.formula_proof.workbook_revision}
                              </span>
                            </p>
                            {Array.isArray(s.formula_proof.dependencies)
                            && s.formula_proof.dependencies.length ? (
                              <details
                                className="mt-2 rounded-md border border-border bg-muted/30 p-2"
                                data-testid={`assignment-result-formula-proof-dependencies-${s.step_id}`}
                              >
                                <summary className="flex min-h-[32px] cursor-pointer items-center font-medium text-foreground">
                                  Source inputs ({s.formula_proof.dependencies.length})
                                </summary>
                                <ul className="mt-1.5 space-y-1">
                                  {s.formula_proof.dependencies.map(
                                    (dependency, index) => {
                                      const parts = [
                                        dependency.sheet
                                          && `Sheet: ${dependency.sheet}`,
                                        dependency.cell
                                          && `Cell: ${dependency.cell}`,
                                        dependency.role
                                          && `Role: ${dependency.role}`,
                                        dependency.value
                                          && `Value: ${dependency.value}`,
                                        dependency.formula
                                          && `Formula: ${dependency.formula}`,
                                        dependency.source
                                          && `Source: ${dependency.source}`,
                                      ].filter(Boolean);
                                      if (!parts.length) return null;
                                      return (
                                        <li
                                          key={`${dependency.sheet}:${dependency.cell}:${index}`}
                                          className="break-words [overflow-wrap:anywhere]"
                                        >
                                          {parts.join(" · ")}
                                        </li>
                                      );
                                    },
                                  )}
                                </ul>
                              </details>
                            ) : null}
                          </div>
                        </details>
                      ) : null}
                      {s.step_id !== quoteFreightFormulaReviewStep?.step_id
                        ? renderFormulaGuidance(s)
                        : null}
                    </li>
                  ))}
              </ul>
            ) : null}
          </section>

          {detail.assignment.deliverables.length ? (
            <section className="space-y-3" data-testid="assignment-deliverables" aria-labelledby="assignment-artifacts-heading">
              <h4 id="assignment-artifacts-heading" className="text-lg font-semibold leading-7">Artifacts</h4>
              {overviewReadyDeliverables.length ? null : (
                <SavedPriceWarning
                  key={detail.run_id}
                  steps={detail.assignment.steps}
                />
              )}
              <ul className="space-y-2">
                {detail.assignment.deliverables.map((d) => (
                  <li key={d.deliverable_id} className="flex flex-col gap-2 rounded-lg border border-border bg-card p-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="flex w-full min-w-0 items-start gap-2 sm:w-auto sm:flex-1">
                      <FileText className="mt-1 h-4 w-4 shrink-0 text-muted-foreground" />
                      <span className="min-w-0 break-words text-base leading-6">{d.description || d.kind}</span>
                    </div>
                    <div className="flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto">
                      <Badge variant="outline" className="shrink-0 text-xs leading-5">
                        {d.status}
                      </Badge>
                      {!overviewReadyDeliverableIds.has(d.deliverable_id)
                      && canDownloadDeliverable(detail, d) ? (
                        <button
                          type="button"
                          className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-md text-base font-medium text-indigo-700 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 sm:w-auto dark:text-indigo-300 dark:focus-visible:outline-indigo-300"
                          disabled={busy}
                          onClick={() => downloadArtifact(d.deliverable_id)}
                          data-testid={`assignment-download-${testIdPart(d.deliverable_id)}`}
                        >
                          <Download className="h-4 w-4" /> {deliverableDownloadLabel(d.kind)}
                        </button>
                      ) : null}
                      {d.status === "outdated" ? (
                        <span
                          className="w-full text-sm leading-6 text-amber-800 dark:text-amber-200 sm:w-auto"
                          data-testid={`assignment-outdated-guidance-${testIdPart(d.deliverable_id)}`}
                        >
                          Source changed. Review the updated result before downloading.
                        </span>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {(detail.assignment.mappings || []).length ? (
            <section className="space-y-3" data-testid="assignment-mappings" aria-labelledby="assignment-mappings-heading">
              <h4 id="assignment-mappings-heading" className="text-lg font-semibold leading-7">Mappings</h4>
              {(detail.assignment.mappings || []).map((mapping) => {
                const mappingId = testIdPart(mapping.concept);
                const editing = correction?.concept === mapping.concept;
                return (
                  <div
                    key={`${mapping.concept}:${mapping.sheet}`}
                    className="rounded-lg border border-border bg-card p-3 text-base leading-6"
                    data-testid={`mapping-current-${mappingId}`}
                  >
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 space-y-1">
                        <p className="break-words font-semibold">
                          {mapping.concept} → {mapping.column}
                        </p>
                        <p className="break-words text-sm leading-6 text-muted-foreground">
                          Source: {mapping.source || "unknown"} · Sheet:{" "}
                          {mapping.sheet} · Version:{" "}
                          {String(mapping.source_version || "").slice(0, 12)}
                        </p>
                        <p className="break-words text-sm leading-6 text-muted-foreground">
                          Required unit:{" "}
                          {mapping.required_unit || "not specified"} ·
                          Established: {authorityLabel(mapping.unit_authority)}
                          {mapping.source_unit
                            ? ` (${mapping.source_unit})`
                            : ""}
                        </p>
                        <p className="break-words text-sm leading-6 text-muted-foreground">
                          Mapping revision: {mapping.revision} · Teaching
                          revision:{" "}
                          {mapping.teaching_revision ||
                            mapping.lesson_revision ||
                            "—"}
                        </p>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        className="min-h-[44px] w-full text-base sm:w-auto"
                        data-testid={`mapping-correct-${mappingId}`}
                        disabled={busy || !mapping.correctable}
                        onClick={() => {
                          setCorrection({
                            concept: mapping.concept,
                            column: mapping.column,
                            unit: mapping.source_unit || mapping.unit || "",
                          });
                        }}
                      >
                        <Pencil className="mr-1 h-3 w-3" />
                        Correct mapping
                      </Button>
                    </div>
                    {editing && correction ? (
                      <div
                        className="mt-3 space-y-3 rounded-lg border border-border bg-muted/40 p-3"
                        data-testid="mapping-correction-form"
                      >
                        <p className="font-semibold">
                          Correct {mapping.concept}
                        </p>
                        <p className="text-sm leading-6 text-muted-foreground">
                          Current: {mapping.column} · revision{" "}
                          {mapping.revision}. The replacement is validated
                          against the current authorized source.
                        </p>
                        <label className="block text-sm font-semibold">
                          Replacement column
                        </label>
                        <select
                          data-testid="mapping-correction-column"
                          className="w-full rounded-md border px-3 py-2 text-base leading-6 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                          value={correction.column}
                          onChange={(e) =>
                            setCorrection({
                              ...correction,
                              column: e.target.value,
                            })
                          }
                        >
                          <option value="">Select a column</option>
                          {mapping.available_columns.map((column) => (
                            <option key={column} value={column}>
                              {column}
                              {mapping.numeric_columns.includes(column)
                                ? " (numeric)"
                                : ""}
                            </option>
                          ))}
                        </select>
                        {mapping.required_unit && !mapping.source_unit ? (
                          <div className="space-y-1">
                            <label className="block text-sm font-semibold">Unit</label>
                            <input
                              data-testid="mapping-correction-unit"
                              className="w-full rounded-md border px-3 py-2 text-base leading-6 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                              value={correction.unit}
                              onChange={(e) =>
                                setCorrection({
                                  ...correction,
                                  unit: e.target.value,
                                })
                              }
                              placeholder={`Required: ${mapping.required_unit}`}
                            />
                          </div>
                        ) : (
                          <p data-testid="mapping-correction-unit-established">
                            Unit:{" "}
                            {mapping.source_unit ||
                              mapping.unit ||
                              "not established"}{" "}
                            ({authorityLabel(mapping.unit_authority)})
                          </p>
                        )}
                        <div className="flex flex-col gap-2 sm:flex-row">
                          <Button
                            size="sm"
                            className="min-h-[44px] text-base"
                            data-testid="mapping-correction-submit"
                            disabled={
                              busy ||
                              !correction.column ||
                              correction.column === mapping.column ||
                              (Boolean(mapping.required_unit) &&
                                !mapping.source_unit &&
                                !correction.unit.trim())
                            }
                            onClick={() =>
                              act(async () => {
                                await correctAssignmentMapping(
                                  detail.run_id,
                                  {
                                    concept: mapping.concept,
                                    expected_revision: mapping.revision,
                                    column: correction.column,
                                    unit:
                                      mapping.source_unit ||
                                      correction.unit ||
                                      "",
                                    evidence:
                                      "mapping corrected from Assignments panel",
                                    sheet: mapping.sheet,
                                    source_version:
                                      mapping.source_version || undefined,
                                  }
                                );
                                setCorrection(null);
                              }, detail.run_id)
                            }
                          >
                            Apply correction
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            className="min-h-[44px] text-base"
                            data-testid="mapping-correction-cancel"
                            disabled={busy}
                            onClick={() => setCorrection(null)}
                          >
                            Cancel
                          </Button>
                        </div>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </section>
          ) : null}

          {openGaps.length ? (
            <section className="space-y-3" data-testid="assignment-gaps" aria-labelledby="assignment-gaps-heading">
              <h4 id="assignment-gaps-heading" className="text-lg font-semibold leading-7">Missing information</h4>
              {openGaps.map((gap) => {
                const researchControl = renderQuestionResearch(gap);
                if (requiresAuthorizedTaxTermsHold(gap)) {
                  return (
                    <div
                      key={gap.question_id}
                      id={`assignment-question-${gap.question_id}`}
                      tabIndex={-1}
                      data-testid="assignment-quote-tax-hold-gap"
                    >
                      <div
                        role="status"
                        className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-7 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-50 sm:p-4"
                        data-testid="assignment-quote-tax-hold-note"
                      >
                        <p className="font-semibold">Quote on hold</p>
                        <p className="mt-1">
                          This quote needs approved tax instructions. A typed
                          reply cannot change the calculation.
                        </p>
                        <p className="mt-1">
                          For a before-tax estimate, start a new Catalog quote
                          and select “Quote before tax”. If tax must be
                          included, ask your mentor for approved teaching terms.
                        </p>
                      </div>
                      {researchControl}
                    </div>
                  );
                }
                const mapping = gap?.inputs?.mapping;
                const candidates = Array.isArray(mapping?.candidates)
                  ? mapping.candidates
                  : [];
                const pinnedPriceGap = isVerifiedPriceLookupGap(gap);
                const quoteItemCorrection = quoteItemCorrectionForGap(gap);
                const overlapChoiceGap =
                  gap?.inputs?.answer_contract ===
                  "guided_quote_component_overlap_choice_v1";
                const overlapDetails = overlapChoiceGap
                  ? quoteComponentOverlapDetails(
                      gap?.inputs?.quote_component_overlap,
                    )
                  : null;
                if (overlapDetails) {
                  const headingId =
                    `assignment-overlap-choice-heading-${gap.question_id}`;
                  const manualOverlap = overlapDetails.manual;
                  const amountText =
                    `${overlapDetails.currency} ${overlapDetails.amount}`;
                  return (
                    <div
                      key={gap.question_id}
                      id={`assignment-question-${gap.question_id}`}
                      tabIndex={-1}
                      className="min-w-0 max-w-full"
                    >
                      <section
                        aria-labelledby={headingId}
                        className="min-w-0 max-w-full space-y-3 overflow-hidden rounded-lg border border-amber-300 bg-amber-50 p-3 text-base leading-7 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-50 sm:p-4"
                        data-testid="assignment-overlap-choice-card"
                      >
                        <h3
                          id={headingId}
                          className="break-words text-lg font-semibold leading-7 [overflow-wrap:anywhere]"
                        >
                          {manualOverlap
                            ? "Is the manually entered amount an additional charge?"
                            : "Does the price include freight?"}
                        </h3>
                        <p className="break-words [overflow-wrap:anywhere]">
                          {overlapPriceStatusReason(overlapDetails.priceStatus)}
                        </p>
                        <dl className="grid min-w-0 grid-cols-[auto,minmax(0,1fr)] gap-x-3 gap-y-1">
                          <dt className="font-medium">Item</dt>
                          <dd className="min-w-0 break-all font-mono [overflow-wrap:anywhere]">
                            {overlapDetails.itemId}
                          </dd>
                          <dt className="font-medium">Price cell</dt>
                          <dd className="min-w-0 break-all font-mono [overflow-wrap:anywhere]">
                            {overlapDetails.priceCell}
                          </dd>
                          <dt className="font-medium">Freight cell</dt>
                          <dd className="min-w-0 break-all font-mono [overflow-wrap:anywhere]">
                            {overlapDetails.freightCell}
                          </dd>
                          {manualOverlap ? (
                            <>
                              <dt className="max-w-28 font-medium sm:max-w-none">
                                Manually entered amount
                              </dt>
                              <dd className="min-w-0 break-all font-mono [overflow-wrap:anywhere]">
                                {amountText}
                              </dd>
                            </>
                          ) : (
                            <>
                              <dt className="font-medium">Freight</dt>
                              <dd className="min-w-0 break-all font-mono [overflow-wrap:anywhere]">
                                {amountText}
                              </dd>
                            </>
                          )}
                        </dl>
                        {manualOverlap ? (
                          <SourceFormulaEvidence
                            large
                            containerClassName="grid min-w-0 grid-cols-[auto,minmax(0,1fr)] gap-x-3 gap-y-1"
                            steps={detail.assignment.steps}
                            sourceStepId={overlapDetails.sourceStepId}
                            workbookRevision={overlapDetails.workbookRevision}
                            freightCell={overlapDetails.freightCell}
                          />
                        ) : null}
                        <ul className="list-disc space-y-1 pl-5">
                          <li>Included adds nothing.</li>
                          <li>{`Separate adds ${amountText}.`}</li>
                        </ul>
                        {manualOverlap ? (
                          <>
                            <p className="break-words text-amber-800 dark:text-amber-200 [overflow-wrap:anywhere]">
                              The selected worksheet component may already be
                              included in the price. Confirm whether the manual
                              amount is an additional charge.
                            </p>
                            <p className="break-words text-amber-800 dark:text-amber-200 [overflow-wrap:anywhere]">
                              Separate uses the manually entered amount, not the
                              selected worksheet component.
                            </p>
                          </>
                        ) : null}
                        <p className="break-words text-amber-800 dark:text-amber-200 [overflow-wrap:anywhere]">
                          This applies only to this quote. Leave it unanswered
                          to keep the quote on hold.
                        </p>
                        <div
                          className="flex min-w-0 max-w-full flex-wrap gap-2"
                          role="group"
                          aria-label="Freight treatment choice"
                        >
                          {(["included", "separate"] as const).map((choice) => (
                            <Button
                              key={choice}
                              type="button"
                              size="sm"
                              variant="outline"
                              className="min-h-[44px] min-w-[44px] max-w-full whitespace-normal border-amber-400 bg-white px-4 text-base leading-6 text-amber-950 hover:bg-amber-100 dark:border-amber-600 dark:bg-amber-950/30 dark:text-amber-50 dark:hover:bg-amber-900/50"
                              disabled={busy}
                              data-testid={`assignment-overlap-choice-${choice}`}
                              onClick={() =>
                                act(
                                  () =>
                                    resolveAssignmentGap(
                                      detail.run_id,
                                      gap.question_id,
                                      choice
                                    ),
                                  detail.run_id
                                )
                              }
                            >
                              {choice === "included" ? "Included" : "Separate"}
                            </Button>
                          ))}
                        </div>
                      </section>
                      {researchControl}
                    </div>
                  );
                }
                const discount = gap?.inputs?.quote_discount;
                const scopeDateGap =
                  discount?.mode === "scope" &&
                  Array.isArray(discount?.missing_fields) &&
                  discount.missing_fields.length === 1 &&
                  discount.missing_fields[0] === "effective_date";
                const lineItemIdCandidate =
                  discount?.line_item_id ??
                  discount?.item?.line_item_id ??
                  gap?.inputs?.line_item_id;
                const lineItemId =
                  typeof lineItemIdCandidate === "string"
                    ? lineItemIdCandidate
                    : undefined;
                const windows: string[] = scopeDateGap
                  ? Array.from(
                      new Set<string>(
                        (Array.isArray(discount?.candidate_rules)
                          ? discount.candidate_rules
                          : []
                        )
                          .map((rule: any) => {
                            const from = rule?.effective_from;
                            const through = rule?.effective_to;
                            if (from && through) return `${from} → ${through}`;
                            if (from) return `From ${from}`;
                            if (through) return `Through ${through}`;
                            return "";
                          })
                          .filter(Boolean)
                      )
                    )
                  : [];
                const draft = gapDrafts[gap.question_id] || "";
                const validDate = (() => {
                  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft)) return false;
                  if (draft.slice(0, 4) === "0000") return false;
                  const date = new Date(`${draft}T00:00:00Z`);
                  return (
                    !Number.isNaN(date.getTime()) &&
                    date.toISOString().slice(0, 10) === draft
                  );
                })();
                const formulaCandidateReview =
                  quoteFreightFormulaCandidateReview(gap);
                const linkedFormulaGuidance = Boolean(
                  quoteFreightFormulaReviewStep
                  && quoteFreightFormulaReviewStep.formula_proof
                    ?.selected_for_question_id === String(gap.question_id),
                );
                return (
                <div
                  key={gap.question_id}
                  id={`assignment-question-${gap.question_id}`}
                  tabIndex={-1}
                  className="min-w-0 space-y-3 rounded-lg border border-border bg-card p-3 text-base leading-7 text-card-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 sm:p-4"
                >
                  <p className="break-words font-semibold [overflow-wrap:anywhere]">{gap.question}</p>
                  <p className="break-words text-sm leading-6 text-muted-foreground">
                    {gap.reason || gap.concept || ""}
                    {!pinnedPriceGap && gap.next_retrieval
                      && String(gap.next_retrieval).trim()
                        !== String(gap.reason || gap.concept || "").trim()
                      ? ` · Next: ${gap.next_retrieval}`
                      : ""}
                    {!pinnedPriceGap && gap.resolver
                      ? ` · Resolver: ${gap.resolver}`
                      : ""}
                  </p>
                  {pinnedPriceGap ? (
                    <p
                      className="rounded-md border border-border bg-muted/30 p-2 text-sm leading-6 text-muted-foreground"
                      data-testid="assignment-verified-price-lookup-gap-note"
                    >
                      Typed answers cannot change the price or quantity. Start a
                      new quote with corrected terms or a verified source.
                    </p>
                  ) : null}
                  {(() => {
                    const review = gap?.inputs?.cell_review as
                      | { total?: unknown; items?: unknown; sheet?: unknown; file_name?: unknown; version?: unknown }
                      | undefined
                    if (!review || typeof review.total !== "number" || !Number.isInteger(review.total) || review.total <= 0) return null
                    const total: number = review.total
                    const raw: unknown[] = Array.isArray(review.items) ? review.items : []
                    const items: string[] = raw
                      .filter((item: unknown): item is string => typeof item === "string")
                      .slice(0, Math.min(40, total))
                    if (!items.length) return null
                    const asText = (value: unknown, fallback: string): string =>
                      typeof value === "string" && value.trim() ? value : fallback
                    const sheet: string = asText(review.sheet, "Unknown sheet")
                    const fileName: string = asText(review.file_name, "Unknown file")
                    const version: string = asText(review.version, "Unknown version")
                    return (
                      <details className="rounded-md border border-border bg-muted/30 p-2 text-sm leading-6 text-muted-foreground">
                        <summary className="flex min-h-[36px] cursor-pointer select-none items-center font-semibold text-foreground">Review {total} source cells</summary>
                        <p className="mt-2 break-words [overflow-wrap:anywhere]">
                          <span>{sheet}</span> · <span>{fileName}</span> · <span className="break-words [overflow-wrap:anywhere]">{version}</span>
                        </p>
                        <ol className="mt-2 max-h-40 list-decimal space-y-1 overflow-y-auto pl-5">
                          {items.map((item: string, index: number) => (
                            <li key={index} className="break-words [overflow-wrap:anywhere]">{item}</li>
                          ))}
                        </ol>
                        {items.length < total ? (
                          <p className="mt-1">Showing {items.length} of {total} cells</p>
                        ) : null}
                      </details>
                    )
                  })()}
                  {gap.recipient_binding ? (
                    <p className="text-sm">Routed to a workspace member</p>
                  ) : null}
                  {!pinnedPriceGap && !gap.recipient_binding
                  && detail.can_assign_question_recipient && detail.task_version ? (
                    <div className="flex flex-wrap items-end gap-2">
                      <label className="min-w-0 flex-1 space-y-1 text-sm font-medium sm:flex-none">
                        <span className="block">Workspace member email</span>
                        <input
                          type="email"
                          className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                          value={recipientDrafts[gap.question_id] || ""}
                          onChange={(event) =>
                            setRecipientDrafts((current) => ({
                              ...current,
                              [gap.question_id]: event.target.value,
                            }))
                          }
                        />
                      </label>
                      <Button
                        size="sm"
                        variant="outline"
                        type="button"
                        className="min-h-[44px] text-base"
                        disabled={busy || !recipientDrafts[gap.question_id]?.trim()}
                        onClick={() => {
                          const expectedVersion = detail.task_version;
                          if (!expectedVersion) return;
                          void act(async () => {
                            await assignQuestionRecipient(
                              detail.run_id, gap.question_id,
                              recipientDrafts[gap.question_id].trim(), expectedVersion,
                            );
                            setNotice("Question routed to the member’s inbox.");
                          }, detail.run_id);
                        }}
                      >
                        Ask in app
                      </Button>
                    </div>
                  ) : null}
                  {!pinnedPriceGap
                  && detail.can_assign_question_recipient && detail.task_version
                  && ["missing_evidence", "external_research"].includes(gap.kind) ? (
                    <AssignmentReplySource
                      key={`${detail.run_id}:${gap.question_id}`}
                      runId={detail.run_id}
                      questionId={gap.question_id}
                      taskVersion={detail.task_version}
                      replySourceBound={gap.verified_reply_source_bound}
                    />
                  ) : null}
                  {linkedFormulaGuidance
                  && !quoteFreightFormulaReviewPrimaryInOpenQuestion
                  && quoteFreightFormulaReviewStep
                    ? renderFormulaGuidance(
                        quoteFreightFormulaReviewStep,
                        true,
                        gap,
                      )
                    : null}
                  {researchControl}
                  <FormulaAnswerInputsDisclosure
                    secondary={linkedFormulaGuidance}
                    questionId={String(gap.question_id)}
                  >
                  {formulaCandidateReview && formulaCandidateTaskVersion ? (
                    <QuoteFreightFormulaCandidates
                      key={`${detail.run_id}:${gap.question_id}:${formulaCandidateReview.sourceStepId}:${formulaCandidateReview.sourceVersion}`}
                      questionId={String(gap.question_id)}
                      candidates={formulaCandidateReview.candidates}
                      disabled={busy}
                      onReview={(cell) =>
                        reviewQuoteFreightFormula(
                          detail.run_id,
                          String(gap.question_id),
                          formulaCandidateReview.sourceStepId,
                          cell,
                          formulaCandidateTaskVersion,
                        )
                      }
                    />
                  ) : null}
                  {pinnedPriceGap ? null : overlapChoiceGap ? (
                    <div
                      className="space-y-2 rounded-md border border-amber-300 bg-amber-50/70 p-3 dark:border-amber-700 dark:bg-amber-950/40"
                      role="group"
                      aria-label="Freight treatment choice"
                    >
                      <p className="text-sm leading-6 text-amber-900 dark:text-amber-100">
                        Is freight already included in the item price, or
                        charged separately?
                      </p>
                      <div className="flex flex-wrap gap-2">
                        {(["included", "separate"] as const).map((choice) => (
                          <Button
                            key={choice}
                            type="button"
                            size="sm"
                            variant="outline"
                            className="min-h-[44px] text-base"
                            disabled={busy}
                            data-testid={`assignment-overlap-choice-${choice}`}
                            onClick={() =>
                              act(
                                () =>
                                  resolveAssignmentGap(
                                    detail.run_id,
                                    gap.question_id,
                                    choice
                                  ),
                                detail.run_id
                              )
                            }
                          >
                            {choice === "included" ? "Included" : "Separate"}
                          </Button>
                        ))}
                      </div>
                    </div>
                  ) : mapping && candidates.length ? (
                    <div className="space-y-2" data-testid="mapping-candidates">
                      <p className="break-words text-sm leading-6 text-muted-foreground">
                        Concept: {String(mapping.concept || "")} · Sheet:{" "}
                        {String(mapping.sheet || "")} · Version:{" "}
                        {String(mapping.source_version || "")}
                        {mapping.mapping_source?.unit
                          ? ` · Taught unit: ${mapping.mapping_source.unit}`
                          : ""}
                        {mapping.source_unit
                          ? ` · Source unit: ${mapping.source_unit}${
                              mapping.source_unit_column
                                ? ` (${mapping.source_unit_column})`
                                : ""
                            }`
                          : " · Source unit: not established"}
                        {mapping.teaching_revision
                          ? ` · Teaching revision: ${mapping.teaching_revision}`
                          : ""}
                      </p>
                      {mapping.required_unit && !mapping.source_unit ? (
                        <div className="space-y-2">
                          <p
                            data-testid="mapping-unit-unresolved"
                            className="text-sm font-medium leading-6 text-amber-800 dark:text-amber-200"
                          >
                            Unit is unresolved. Required:{" "}
                            {mapping.required_unit}. Confirm the unit
                            explicitly; no conversion is applied.
                          </p>
                          <input
                            data-testid="mapping-unit-input"
                            value={gapDrafts[`${gap.question_id}:unit`] || ""}
                            onChange={(e) =>
                              setGapDrafts((d) => ({
                                ...d,
                                [`${gap.question_id}:unit`]: e.target.value,
                              }))
                            }
                            placeholder={`Confirm unit (required: ${mapping.required_unit})`}
                            className="w-full rounded-md border px-3 py-2 text-base leading-6 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                            aria-label="Mapping unit"
                          />
                        </div>
                      ) : null}
                      {candidates.map((candidate: any) => (
                        <button
                          key={candidate.column}
                          type="button"
                          data-testid={`mapping-candidate-${candidate.column}`}
                          className="block w-full rounded-md border px-3 py-2 text-left text-base leading-6 hover:bg-muted"
                          disabled={busy || (Boolean(mapping.required_unit) && !mapping.source_unit && !gapDrafts[`${gap.question_id}:unit`]?.trim())}
                          onClick={() =>
                            act(
                              () =>
                                resolveAssignmentGap(
                                  detail.run_id,
                                  gap.question_id,
                                  JSON.stringify({
                                    request_id: gap.question_id,
                                    assignment_id: detail.assignment?.assignment_id,
                                    column: candidate.column,
                                    unit: mapping.source_unit || gapDrafts[`${gap.question_id}:unit`] || "",
                                    source_version: mapping.source_version || undefined,
                                    teaching_revision: mapping.teaching_revision || undefined,
                                  })
                                ),
                              detail.run_id
                            )
                          }
                        >
                          <span className="font-medium">{candidate.column}</span>
                          <span className="ml-2 text-muted-foreground">
                            {candidate.inferred_type || "value"}
                            {Array.isArray(candidate.sample_values) &&
                            candidate.sample_values.length
                              ? ` · ${candidate.sample_values.join(", ")}`
                              : ""}
                          </span>
                        </button>
                      ))}
                      <Button
                        size="sm"
                        variant="outline"
                        className="min-h-[44px] text-base"
                        disabled={busy}
                        data-testid="mapping-reject"
                        onClick={() =>
                          act(async () => {
                            await resolveAssignmentGap(
                              detail.run_id,
                              gap.question_id,
                              JSON.stringify({
                                rejected: true,
                                request_id: gap.question_id,
                                assignment_id: detail.assignment?.assignment_id,
                              })
                            );
                            setNotice(
                              "Candidates rejected. The same request remains open; no mapping was applied."
                            );
                          }, detail.run_id)
                        }
                      >
                        None of these
                      </Button>
                    </div>
                  ) : quoteItemCorrection ? (
                    <QuoteItemCorrectionFields
                      key={`${detail.run_id}:${gap.question_id}:quote-item`}
                      question={String(gap.question || "")}
                      missingItems={quoteItemCorrection.missing}
                      duplicateItems={quoteItemCorrection.duplicate}
                      disabled={busy}
                      onSubmit={(itemIds) =>
                        act(
                          () =>
                            resolveAssignmentGap(
                              detail.run_id,
                              gap.question_id,
                              "",
                              "",
                              itemIds,
                            ),
                          detail.run_id,
                        )
                      }
                    />
                  ) : scopeDateGap ? (
                    <div className="space-y-3 rounded-md border border-border bg-muted/30 p-3">
                      <p className="text-base">
                        Item:{" "}
                        <span data-testid="scope-line-item" className="font-mono">
                          {lineItemId || "—"}
                        </span>
                      </p>
                      {windows.length > 0 && (
                        <ul
                          className="list-disc space-y-1 pl-5 text-base leading-6"
                          aria-label="Candidate effective windows"
                        >
                          {windows.map((window) => (
                            <li key={window}>{window}</li>
                          ))}
                        </ul>
                      )}
                      <p className="text-sm leading-6 text-muted-foreground">
                        Use the pricing date from the agreement. No date is
                        selected automatically.
                      </p>
                      <label
                        htmlFor={`effective-date-${gap.question_id}`}
                        className="block text-base font-medium"
                      >
                        Effective date (YYYY-MM-DD)
                      </label>
                      <input
                        id={`effective-date-${gap.question_id}`}
                        type="text"
                        pattern="[0-9]{4}-[0-9]{2}-[0-9]{2}"
                        placeholder="YYYY-MM-DD"
                        value={draft}
                        onChange={(e) =>
                          setGapDrafts((d) => ({
                            ...d,
                            [gap.question_id]: e.target.value,
                          }))
                        }
                        aria-describedby={`effective-date-help-${gap.question_id}`}
                        aria-invalid={draft ? !validDate : undefined}
                        className="w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      />
                      <p
                        id={`effective-date-help-${gap.question_id}`}
                        className="text-sm leading-6 text-muted-foreground"
                      >
                        Enter a calendar date in YYYY-MM-DD format.
                      </p>
                      {draft && !validDate && (
                        <p role="alert" className="text-sm font-medium text-rose-700 dark:text-rose-300">
                          Enter a valid calendar date.
                        </p>
                      )}
                      <Button
                        size="sm"
                        className="min-h-[44px] min-w-[44px] text-base"
                        aria-label={`Resolve gap: ${gap.question}`}
                        disabled={busy || !validDate}
                        onClick={() => {
                          if (!validDate) return;
                          act(
                            () =>
                              resolveAssignmentGap(
                                detail.run_id,
                                gap.question_id,
                                draft
                              ),
                            detail.run_id
                          );
                        }}
                      >
                        <Send className="h-3 w-3" />
                      </Button>
                    </div>
                  ) : (
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <input
                        value={gapDrafts[gap.question_id] || ""}
                        onChange={(e) =>
                          setGapDrafts((d) => ({
                            ...d,
                            [gap.question_id]: e.target.value,
                          }))
                        }
                        placeholder="Answer"
                        className="min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 py-2 text-base leading-6 text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                        aria-label="Gap answer"
                      />
                      <Button
                        size="sm"
                        className="min-h-[44px] min-w-[44px] text-base"
                        aria-label={`Resolve gap: ${gap.question}`}
                        disabled={busy || !gapDrafts[gap.question_id]?.trim()}
                        onClick={() =>
                          act(
                            () =>
                              resolveAssignmentGap(
                                detail.run_id,
                                gap.question_id,
                                gapDrafts[gap.question_id]
                              ),
                            detail.run_id
                          )
                        }
                      >
                        <Send className="h-3 w-3" />
                      </Button>
                    </div>
                  )}
                  </FormulaAnswerInputsDisclosure>
                </div>
                );
              })}
            </section>
          ) : null}

          {step?.status === "awaiting_approval" ? (
            <div className="rounded border border-amber-300 bg-amber-50 p-2 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100">
              <p className="font-medium">Approval required</p>
              <p className="text-[10px]">
                Purpose: {String(step.approval_request.purpose || step.title)}
              </p>
              <p className="break-all text-[10px] text-muted-foreground dark:text-amber-200">
                Payload {String(step.approval_request.payload_sha256 || "").slice(0, 16)}
                {step.approval_request.artifact_revision
                  ? ` · artifact ${String(step.approval_request.artifact_revision)}`
                  : ""}
              </p>
              {step.public_search_preview ? (
                <PublicSearchApprovalPreview
                  query={step.public_search_preview.query}
                  publisherDomain={step.public_search_preview.publisher_domain ?? undefined}
                />
              ) : null}
              <Button
                size="sm"
                className="mt-1"
                disabled={busy}
                onClick={() =>
                  act(
                    () =>
                      approveAssignmentStep(detail.run_id, step.step_id),
                    detail.run_id
                  )
                }
              >
                Approve this payload
              </Button>
            </div>
          ) : null}


          {uncertain ? (
            <div className="rounded border border-rose-300 bg-rose-50 p-2 text-rose-900 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-100">
              <p className="flex items-center gap-1 font-medium text-rose-800 dark:text-rose-100">
                <AlertTriangle className="h-3.5 w-3.5" />
                External outcome uncertain
              </p>
              <p className="text-[10px]">
                {String(uncertain.failure?.message || "The provider may have accepted the effect.")}
                {" "}It will not be resent automatically. Reconcile before retrying.
              </p>
              {outlookVerificationAvailable ? (
                <div className="mt-1">
                  <Button
                    size="sm"
                    data-testid="assignment-verify-outlook"
                    disabled={busy}
                    onClick={() =>
                      act(async () => {
                        const result = await reconcileAssignmentStep(
                          detail.run_id,
                          String(uncertain.step_id),
                          "verify_outlook",
                          ""
                        );
                        const applied =
                          result?.verdict === "applied" ||
                          result?.status === "reconciled";
                        setNotice(
                          applied
                            ? "Outlook verified the send; the step was applied."
                            : "Outlook could not verify the send; the evidence is insufficient and the step remains uncertain."
                        );
                      }, detail.run_id)
                    }
                  >
                    <RefreshCw className="h-3 w-3" /> Verify in Outlook
                  </Button>
                </div>
              ) : (
                <>
              <input
                value={reconcileEvidence}
                onChange={(e) => setReconcileEvidence(e.target.value)}
                placeholder="Evidence (provider receipt, audit row, or absence proof)"
                className="mt-1 w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Reconciliation evidence"
                data-testid="assignment-reconcile-evidence"
              />
              <input
                value={reconcileProviderRef}
                onChange={(e) => setReconcileProviderRef(e.target.value)}
                placeholder="Provider reference or remote id (required for applied)"
                className="mt-1 w-full rounded border px-1.5 py-1 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                aria-label="Provider reference"
                data-testid="assignment-reconcile-provider-ref"
              />
              <div className="mt-1 flex flex-wrap gap-1">
                <Button
                  size="sm"
                  disabled={busy || !reconcileEvidence.trim()}
                  onClick={() =>
                    act(async () => {
                      await reconcileAssignmentStep(
                        detail.run_id,
                        String(uncertain.step_id),
                        "applied",
                        reconcileEvidence.trim(),
                        undefined,
                        reconcileProviderRef.trim() || undefined
                      );
                      setReconcileEvidence("");
                      setReconcileProviderRef("");
                    }, detail.run_id)
                  }
                >
                  Mark applied
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy || !reconcileEvidence.trim()}
                  onClick={() =>
                    act(async () => {
                      await reconcileAssignmentStep(
                        detail.run_id,
                        String(uncertain.step_id),
                        "not_applied",
                        reconcileEvidence.trim()
                      );
                      setReconcileEvidence("");
                    }, detail.run_id)
                  }
                >
                  Mark not applied
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || !reconcileEvidence.trim()}
                  onClick={() =>
                    act(async () => {
                      await reconcileAssignmentStep(
                        detail.run_id,
                        String(uncertain.step_id),
                        "insufficient",
                        reconcileEvidence.trim()
                      );
                    }, detail.run_id)
                  }
                >
                  Evidence insufficient
                </Button>
              </div>
                </>
              )}
            </div>
          ) : null}

          {detail.assignment.status !== "completed" && !budgetStopped ? (
            <div className="flex flex-wrap gap-1">
              {!modelSetupRequired ? resumeButton : null}
              <Button
                size="sm"
                variant="outline"
                data-testid="assignment-reassess"
                disabled={busy || ["completed", "cancelled"].includes(
                  detail.assignment.status
                )}
                onClick={() =>
                  act(
                    () => reassessAssignment(
                      detail.run_id,
                      "explicit reassessment from panel"
                    ),
                    detail.run_id
                  )
                }
              >
                <RefreshCw className="h-3 w-3" /> Reassess teaching
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy || detail.assignment.status === "cancelled"}
                onClick={() =>
                  act(
                    () => cancelAssignment(detail.run_id, "cancelled from panel"),
                    detail.run_id
                  )
                }
              >
                <XCircle className="h-3 w-3" /> Cancel
              </Button>
              {["waiting", "blocked", "partial"].includes(detail.assignment.status) ? (
                <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
                  <Clock className="h-3 w-3" /> Durable state persisted
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
