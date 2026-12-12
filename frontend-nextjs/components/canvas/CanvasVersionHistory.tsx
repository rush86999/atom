"use client";

/**
 * Version history + restore, shared by every canvas host (CanvasPanel on
 * /canvas/{id}, CanvasHost on /chat) and every canvas type — the audit trail
 * stores each version's full content regardless of type, and the backend
 * POST /restore appends the restored version as a new audit row (append-only:
 * the pre-restore state stays in history).
 *
 * After a restore, the content fans out through lib/canvasSync so EVERY
 * mounted canvas host converges — this one, and the same canvas open in
 * other tabs (the WS broadcast alone can be silently missed).
 */
import React, { useEffect, useRef, useState } from "react";
import { syncCanvasFromStore } from "@/lib/canvasSync";
import { extractTextBody, isTextBodyComponent } from "./canvasType";

interface HistoryEntry {
    audit_id?: string;
    user_id?: string | null;
    action_type: string;
    canvas_type?: string;
    created_at?: string | null;
    /** Additive server summary (journey's readable line). */
    summary?: string | null;
    /** Additive server answer to "does restore accept this row?". */
    restorable?: boolean;
    /** Present on all payloads; used only as an older-API summary fallback. */
    details?: any;
}

type HistoryView = "activity" | "versions";

const EVENT_ONLY_HISTORY_ACTIONS = new Set(["submit", "mini_app_run"]);

const VERSIONS_LIMIT = 50;

const ASSESSMENT_PAGE_SIZE = 8;
const ASSESSMENT_BASIS_LIMIT = 4;
const ASSESSMENT_TEXT_LIMIT = 200;
const SHA256_HEX_PATTERN = /^[0-9a-f]{64}$/i;

interface ChangedCell {
    row: number;
    column: string;
    before: unknown;
    after: unknown;
}

interface CapabilityEditDetails {
    revision: unknown;
    edits: ChangedCell[];
}

interface AssessmentItem {
    subjectId: string;
    decision: string;
    basis: string[];
}

interface AssessmentReviewDetailsData {
    executionId: string;
    revision: string;
    digest: string;
    items: AssessmentItem[];
    totalItems: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Assessment identifiers must be real, nonblank strings — never coerced. */
function strictNonblankString(value: unknown): string | null {
    if (typeof value !== "string") return null;
    return value.trim() === "" ? null : value;
}

/** Only a full, lowercase/uppercase hexadecimal SHA-256 is a valid digest. */
function sha256Hex(value: unknown): string | null {
    return typeof value === "string" && SHA256_HEX_PATTERN.test(value) ? value : null;
}

/** Keep 0, false, null and "" visually distinct. */
function displayCellValue(value: unknown): string {
    if (value === null) return "null";
    if (value === undefined) return "undefined";
    if (typeof value === "string") return value === "" ? '""' : value;
    return String(value);
}

function isJsonScalar(value: unknown): boolean {
    return value === null
        || typeof value === "string"
        || typeof value === "boolean"
        || (typeof value === "number" && Number.isFinite(value));
}

/** Keep very long saved text from dominating the row while saying it was cut. */
function boundedAssessmentText(value: string): { text: string; truncated: boolean } {
    if (value.length <= ASSESSMENT_TEXT_LIMIT) return { text: value, truncated: false };
    return { text: `${value.slice(0, ASSESSMENT_TEXT_LIMIT)}…`, truncated: true };
}

/** Read only the durable edit records; never expose raw content. */
function capabilityEditDetails(entry: HistoryEntry): CapabilityEditDetails | null {
    if (!isRecord(entry.details) || !Array.isArray(entry.details.edits)) return null;
    const edits: ChangedCell[] = [];
    for (const raw of entry.details.edits) {
        if (!isRecord(raw) || raw.changed !== true) continue;
        if (typeof raw.row !== "number" || !Number.isInteger(raw.row) || raw.row <= 0) continue;
        if (typeof raw.column !== "string" || raw.column.trim() === "") continue;
        if (!("before" in raw) || !("after" in raw)) continue;
        if (!isJsonScalar(raw.before) || !isJsonScalar(raw.after)) continue;
        edits.push({
            row: raw.row,
            column: raw.column,
            before: raw.before,
            after: raw.after,
        });
    }
    // No valid edits means this is not a usable cell-level record; let the
    // caller show the legacy summary rather than claiming zero changes.
    if (edits.length === 0) return null;
    return { revision: entry.details.revision, edits };
}

/**
 * Read a saved assessment without exposing the rest of the content payload.
 * Approval rows must also agree with the top-level execution and digest, so a
 * stale or mismatched review is never presented as approved.
 */
function assessmentReviewDetails(entry: HistoryEntry): AssessmentReviewDetailsData | null {
    if (entry.action_type !== "capability_edit"
        && entry.action_type !== "capability_assessment_approved") return null;
    if (!isRecord(entry.details)) return null;
    const content = entry.details.content;
    if (!isRecord(content)) return null;
    const review = content.assessment_review;
    if (!isRecord(review)) return null;

    const executionId = strictNonblankString(review.execution_id);
    const revision = readableRevision(review.canvas_revision);
    const digest = sha256Hex(review.assessment_content_sha256);
    if (executionId === null || revision === null || digest === null) return null;

    if (entry.action_type === "capability_assessment_approved") {
        if (strictNonblankString(entry.details.execution_id) !== executionId) return null;
        if (sha256Hex(entry.details.assessment_content_sha256) !== digest) return null;
    }

    if (!Array.isArray(review.assessments)) return null;
    const items: AssessmentItem[] = [];
    for (const raw of review.assessments) {
        if (!isRecord(raw)) continue;
        const subjectId = strictNonblankString(raw.subject_id);
        const decision = strictNonblankString(raw.decision);
        if (subjectId === null || decision === null) continue;
        const basis = Array.isArray(raw.basis)
            ? raw.basis.filter((value): value is string => (
                typeof value === "string" && value.trim() !== ""
            ))
            : [];
        items.push({ subjectId, decision, basis });
    }
    if (items.length === 0) return null;
    return {
        executionId,
        revision,
        digest,
        items,
        totalItems: items.length,
    };
}

function readableRevision(value: unknown): string | null {
    if (value == null) return null;
    if (typeof value === "string") return value === "" ? null : value;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return null;
}

function availableId(value: unknown): string | null {
    if (value == null) return null;
    if (typeof value === "string") return value.trim() === "" ? null : value;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return null;
}

const CHECK_HISTORY = "Check version history before trying again.";

interface RestoreAssessment {
    accepted: boolean;
    message?: string;
}

/** A 200 is not success unless it carries a verified restore receipt for THIS
 *  canvas and source audit. Anything ambiguous gets a visible retry warning. */
function assessRestore(data: unknown, canvasId: string, auditId: string): RestoreAssessment {
    const receipt = isRecord(data) ? data : null;
    const verification = receipt && isRecord(receipt.verification)
        ? receipt.verification
        : null;

    if (receipt && (receipt.success === false || receipt.status === "refused")) {
        const error = typeof receipt.error === "string" && receipt.error.trim() !== ""
            ? receipt.error.trim()
            : "Restore was refused.";
        return { accepted: false, message: `${error} ${CHECK_HISTORY}` };
    }
    if (verification?.replay === "do_not_repeat") {
        return {
            accepted: false,
            message: `The restore may already have been applied. ${CHECK_HISTORY}`,
        };
    }
    if (!receipt
        || !verification
        || receipt.success !== true
        || receipt.canvas_id !== canvasId
        || receipt.restored_from !== auditId
        || verification.status !== "verified") {
        return {
            accepted: false,
            message: `Restore could not be confirmed. ${CHECK_HISTORY}`,
        };
    }

    const newAuditId = availableId(receipt.audit_id);
    if (receipt.status === "verified") {
        if (newAuditId === null || verification.no_change === true) {
            return {
                accepted: false,
                message: `Restore receipt was conflicting or incomplete. ${CHECK_HISTORY}`,
            };
        }
        return { accepted: true };
    }
    if (receipt.status === "no_change") {
        if (newAuditId !== null || verification.no_change !== true) {
            return {
                accepted: false,
                message: `Restore receipt was conflicting or incomplete. ${CHECK_HISTORY}`,
            };
        }
        return { accepted: true };
    }
    return {
        accepted: false,
        message: `Restore could not be confirmed. ${CHECK_HISTORY}`,
    };
}

/** Bounded server query: Activity keeps the recent-event window; Versions
 *  asks for restorable content snapshots independently of that window. */
function historyUrl(canvasId: string, view: HistoryView): string {
    return view === "versions"
        ? `/api/canvas/${canvasId}/history?versions_only=true&limit=${VERSIONS_LIMIT}`
        : `/api/canvas/${canvasId}/history`;
}

/** Readable line for a row; derive a run transition when older APIs omit it. */
function historySummary(entry: HistoryEntry): string | null {
    if (entry.summary) return entry.summary;
    if (entry.action_type === "mini_app_run") {
        const details = entry.details && typeof entry.details === "object" ? entry.details : {};
        const prior = details.prior_version;
        const next = details.new_version;
        if (prior != null && next != null) return `Mini-app run (v${prior} → v${next})`;
        return "Mini-app run";
    }
    return null;
}

/** Prefer the explicit flag; fall back to the original non-delete rule. */
function historyRestorable(entry: HistoryEntry): boolean {
    if (!entry.audit_id) return false;
    if (typeof entry.restorable === "boolean") return entry.restorable;
    // Older API payloads carry no flag. Keep normal content restore behavior,
    // but never offer restore for a known event-only row or a row whose
    // details prove it has no body (the server refuses both).
    if (entry.action_type === "delete"
        || EVENT_ONLY_HISTORY_ACTIONS.has(entry.action_type)) {
        return false;
    }
    if (entry.details && typeof entry.details === "object") {
        const body = entry.details.content ?? entry.details.data;
        if (body == null) return false;
    }
    return true;
}

/**
 * Pick the saved body from a restorable text-body audit row. Only the
 * top-level audit payload is authoritative; `content` wins when the key is
 * present (even when it is an empty string), otherwise older rows use `data`.
 */
function savedTextBody(entry: HistoryEntry): string | null {
    if (typeof entry.action_type !== "string" || entry.action_type.trim() === "") return null;
    if (entry.action_type === "capability_edit") return null;
    if (typeof entry.canvas_type !== "string"
        || entry.canvas_type.trim() === ""
        || !isTextBodyComponent(entry.canvas_type)) return null;
    if (!isRecord(entry.details)) return null;
    const hasContent = Object.prototype.hasOwnProperty.call(entry.details, "content");
    const source = hasContent ? entry.details.content : entry.details.data;
    return extractTextBody(source);
}

interface SavedTextPreviewProps {
    previewKey: string;
    text: string;
    userId: string | null;
    auditId: string | null;
    expanded: boolean;
    onToggle: (key: string) => void;
}

/**
 * Lazily mounted plain-text preview. The body is kept out of the DOM until
 * the user expands it, and React escapes it — no HTML or Markdown is rendered.
 */
function SavedTextPreview({
    previewKey,
    text,
    userId,
    auditId,
    expanded,
    onToggle,
}: SavedTextPreviewProps) {
    const contentId = `canvas-saved-text-${previewKey.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
    return (
        <div className="mb-1">
            <button
                type="button"
                aria-expanded={expanded}
                aria-controls={contentId}
                data-testid={`canvas-preview-${previewKey}`}
                onClick={() => onToggle(previewKey)}
                className="text-[10px] px-2 py-0.5 rounded border border-zinc-200 dark:border-white/10 text-muted-foreground hover:bg-zinc-50 dark:hover:bg-white/5 transition-colors"
            >
                Preview saved text
            </button>
            {expanded && (
                <div
                    id={contentId}
                    role="region"
                    aria-label="Saved text preview"
                    className="mt-1 rounded border border-zinc-200 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-2"
                >
                    {text === "" ? (
                        <p className="text-muted-foreground">No saved text.</p>
                    ) : (
                        <div className="whitespace-pre-wrap break-words max-h-48 overflow-auto">{text}</div>
                    )}
                    {(userId != null || auditId != null) && (
                        <div className="mt-1 text-muted-foreground">
                            {userId != null && <div className="break-all">Edited by: {userId}</div>}
                            {auditId != null && <div className="break-all">Audit ID: {auditId}</div>}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

interface AssessmentReviewDetailsProps {
    approved: boolean;
    review: AssessmentReviewDetailsData;
    userId: string | null;
    auditId: string | null;
}

/**
 * Native collapsed historical assessment view. It deliberately does not
 * compare the saved revision with the edit revision and does not claim the
 * assessment is current or that the edit caused it.
 */
function AssessmentReviewDetails({
    approved,
    review,
    userId,
    auditId,
}: AssessmentReviewDetailsProps) {
    const [expanded, setExpanded] = useState(false);
    const [page, setPage] = useState(0);
    const label = approved ? "Approved assessment" : "Saved assessment";
    const pageCount = Math.max(1, Math.ceil(review.totalItems / ASSESSMENT_PAGE_SIZE));
    const currentPage = Math.min(page, pageCount - 1);
    const pageStart = currentPage * ASSESSMENT_PAGE_SIZE;
    const pageItems = review.items.slice(pageStart, pageStart + ASSESSMENT_PAGE_SIZE);
    const pageEnd = pageStart + pageItems.length;
    const hasPrevious = currentPage > 0;
    const hasNext = currentPage < pageCount - 1;
    return (
        <details
            className="mb-1"
            open={expanded}
            onToggle={(event) => setExpanded(event.currentTarget.open)}
        >
            <summary
                className="cursor-pointer text-muted-foreground"
                aria-label={`${label} (historical only)`}
                onClick={(event) => {
                    event.preventDefault();
                    setExpanded((current) => !current);
                }}
            >
                <span>{label}</span>
                <span className="ml-1">(historical only)</span>
            </summary>
            {expanded && (
                <div className="mt-1 rounded border border-zinc-200 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-2 space-y-2 break-words">
                    <p className="text-muted-foreground">
                        {approved
                            ? "Historical record only. Check the current assessment before acting."
                            : "Historical record only. An edit can carry an older assessment."}
                    </p>
                    <div className="space-y-0.5 text-muted-foreground">
                        <div className="break-all">Execution ID: {review.executionId}</div>
                        <div className="break-words">Assessment source revision: {review.revision}</div>
                        <div className="break-all">Digest: {review.digest}</div>
                        {approved && userId != null && (
                            <div className="break-all">Approver: {userId}</div>
                        )}
                        {approved && auditId != null && (
                            <div className="break-all">Audit ID: {auditId}</div>
                        )}
                    </div>
                    <ul className="space-y-1">
                        {pageItems.map((item, index) => {
                            const subject = boundedAssessmentText(item.subjectId);
                            const decision = boundedAssessmentText(item.decision);
                            const basis = item.basis.slice(0, ASSESSMENT_BASIS_LIMIT);
                            const basisTexts = basis.map((value) => boundedAssessmentText(value));
                            const hiddenBasis = item.basis.length - basis.length;
                            const shortened = subject.truncated
                                || decision.truncated
                                || basisTexts.some((value) => value.truncated);
                            return (
                                <li key={`${item.subjectId}:${pageStart + index}`} className="break-words">
                                    <div className="flex flex-wrap gap-x-2">
                                        <span>Subject: {subject.text}</span>
                                        <span>Decision: {decision.text}</span>
                                    </div>
                                    {basisTexts.length > 0 && (
                                        <div className="text-muted-foreground">
                                            Basis: {basisTexts.map((value) => value.text).join(" · ")}
                                            {hiddenBasis > 0 ? ` · and ${hiddenBasis} more` : ""}
                                        </div>
                                    )}
                                    {shortened && (
                                        <div className="text-muted-foreground">Long text shortened.</div>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <button
                            type="button"
                            onClick={() => setPage((current) => Math.max(0, current - 1))}
                            disabled={!hasPrevious}
                            className={`text-[10px] px-2 py-0.5 rounded border border-zinc-200 dark:border-white/10 text-muted-foreground transition-colors ${
                                hasPrevious
                                    ? "hover:bg-zinc-50 dark:hover:bg-white/5"
                                    : "opacity-50 cursor-not-allowed"
                            }`}
                        >
                            Previous
                        </button>
                        <span aria-live="polite" className="text-muted-foreground">
                            Showing {pageStart + 1}–{pageEnd} of {review.totalItems} assessments.
                        </span>
                        <button
                            type="button"
                            onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
                            disabled={!hasNext}
                            className={`text-[10px] px-2 py-0.5 rounded border border-zinc-200 dark:border-white/10 text-muted-foreground transition-colors ${
                                hasNext
                                    ? "hover:bg-zinc-50 dark:hover:bg-white/5"
                                    : "opacity-50 cursor-not-allowed"
                            }`}
                        >
                            Next
                        </button>
                    </div>
                </div>
            )}
        </details>
    );
}

interface CanvasVersionHistoryProps {
    canvasId: string;
    /** Called after a successful restore so the host can converge immediately. */
    onRestored?: () => void;
}

export function CanvasVersionHistory({ canvasId, onRestored }: CanvasVersionHistoryProps) {
    const [view, setView] = useState<HistoryView>("activity");
    const [history, setHistory] = useState<any[]>([]);
    const [loaded, setLoaded] = useState(false);
    // A single expanded preview, keyed by the stable audit id, is reset when
    // the canvas or view changes so a body never leaks across records.
    const [expandedPreview, setExpandedPreview] = useState<string | null>(null);

    useEffect(() => {
        setExpandedPreview(null);
    }, [canvasId, view]);

    const togglePreview = (key: string) => {
        setExpandedPreview((current) => (current === key ? null : key));
    };
    const [restorePending, setRestorePending] = useState(false);
    const [restoreError, setRestoreError] = useState<string | null>(null);

    // A response may only land on the view that requested it. Switching views
    // (or starting a restore refresh) supersedes earlier in-flight requests.
    const loadSeqRef = useRef(0);
    const viewRef = useRef<HistoryView>(view);
    viewRef.current = view;
    const canvasIdRef = useRef(canvasId);
    canvasIdRef.current = canvasId;
    const canvasTokenRef = useRef(0);
    const restorePendingRef = useRef(false);

    useEffect(() => {
        let cancelled = false;
        const seq = ++loadSeqRef.current;
        setHistory([]);
        setLoaded(false);
        (async () => {
            try {
                const { apiClient } = await import("@/lib/api-client");
                const resp = await apiClient.get(historyUrl(canvasId, view));
                const data = (resp as any).data || resp;
                if (!cancelled && seq === loadSeqRef.current) {
                    setHistory(data.history || []);
                }
            } catch (e) {
                if (!cancelled && seq === loadSeqRef.current) {
                    console.error("Failed to load history:", e);
                }
            } finally {
                if (!cancelled && seq === loadSeqRef.current) setLoaded(true);
            }
        })();
        return () => { cancelled = true; };
    }, [canvasId, view]);

    // A pending restore belongs to the canvas it started on. Changing canvas
    // invalidates that completion so it cannot touch the new canvas.
    useEffect(() => {
        canvasTokenRef.current += 1;
        restorePendingRef.current = false;
        setRestorePending(false);
        setRestoreError(null);
    }, [canvasId]);

    const refreshHistory = async (targetCanvasId: string, targetView: HistoryView) => {
        const seq = ++loadSeqRef.current;
        try {
            const { apiClient } = await import("@/lib/api-client");
            const resp = await apiClient.get(historyUrl(targetCanvasId, targetView));
            const data = (resp as any).data || resp;
            if (seq === loadSeqRef.current
                && canvasIdRef.current === targetCanvasId
                && viewRef.current === targetView) {
                setHistory(data.history || []);
                setLoaded(true);
            }
        } catch (e) {
            if (canvasIdRef.current === targetCanvasId) {
                console.error("Failed to refresh history:", e);
            }
        }
    };

    const handleRestore = async (auditId: string) => {
        if (restorePendingRef.current) return;
        if (!confirm("Restore this version? The current version stays in history.")) return;
        const restoreCanvasId = canvasIdRef.current;
        const restoreToken = canvasTokenRef.current;
        const restoreView = viewRef.current;
        const stillCurrent = () => canvasIdRef.current === restoreCanvasId
            && canvasTokenRef.current === restoreToken;
        restorePendingRef.current = true;
        setRestorePending(true);
        setRestoreError(null);
        try {
            const { apiClient } = await import("@/lib/api-client");
            const resp = await apiClient.post(
                `/api/canvas/${restoreCanvasId}/restore`,
                { audit_id: auditId },
                { retry: false },
            );
            if (!stillCurrent()) return;
            const data = (resp as any)?.data || resp;
            const outcome = assessRestore(data, restoreCanvasId, auditId);
            if (!outcome.accepted) {
                setRestoreError(outcome.message || CHECK_HISTORY);
                return;
            }
            // Only a verified receipt may fan out. A previous failure must not
            // cause a blind retry: the backend may already have committed it.
            await syncCanvasFromStore(restoreCanvasId);
            if (!stillCurrent()) return;
            onRestored?.();
        } catch (e) {
            if (!stillCurrent()) return;
            console.error("Restore failed:", e);
            const responseData = (e as any)?.response?.data;
            const refusal = isRecord(responseData)
                && typeof responseData.error === "string"
                && responseData.error.trim() !== ""
                ? responseData.error.trim()
                : null;
            setRestoreError(
                refusal
                    ? `${refusal} ${CHECK_HISTORY}`
                    : `Restore request failed. ${CHECK_HISTORY}`,
            );
        } finally {
            // Refetch even after a refusal/uncertain response: the user needs
            // the authoritative history before deciding whether to retry.
            if (stillCurrent()) {
                await refreshHistory(restoreCanvasId, restoreView);
                if (stillCurrent()) {
                    restorePendingRef.current = false;
                    setRestorePending(false);
                }
            }
        }
    };

    return (
        <div>
            <div className="flex gap-1 p-2 border-b" aria-label="Canvas history view">
                <button
                    type="button"
                    onClick={() => setView("activity")}
                    aria-pressed={view === "activity"}
                    className={`text-[10px] px-2 py-0.5 rounded border transition-colors ${
                        view === "activity"
                            ? "border-indigo-300 bg-indigo-50 text-indigo-700 dark:border-indigo-500/40 dark:bg-indigo-500/10 dark:text-indigo-300"
                            : "border-zinc-200 dark:border-white/10 text-muted-foreground hover:bg-zinc-50 dark:hover:bg-white/5"
                    }`}
                >
                    Activity
                </button>
                <button
                    type="button"
                    onClick={() => setView("versions")}
                    aria-pressed={view === "versions"}
                    className={`text-[10px] px-2 py-0.5 rounded border transition-colors ${
                        view === "versions"
                            ? "border-indigo-300 bg-indigo-50 text-indigo-700 dark:border-indigo-500/40 dark:bg-indigo-500/10 dark:text-indigo-300"
                            : "border-zinc-200 dark:border-white/10 text-muted-foreground hover:bg-zinc-50 dark:hover:bg-white/5"
                    }`}
                >
                    Versions
                </button>
            </div>
            {restoreError && (
                <p
                    role="alert"
                    className="p-2 text-xs text-red-700 dark:text-red-300 border-b border-red-200 dark:border-red-500/30 bg-red-50 dark:bg-red-500/10"
                >
                    {restoreError}
                </p>
            )}
            <div className="divide-y">
                {history.length === 0 ? (
                    <p className="text-sm text-muted-foreground p-4">{loaded ? "No history available." : "Loading…"}</p>
                ) : (
                    history.map((h: HistoryEntry, i: number) => {
                        if (!isRecord(h)) return null;
                        const isCapabilityEdit = h.action_type === "capability_edit";
                        const editDetails = isCapabilityEdit ? capabilityEditDetails(h) : null;
                        const assessment = assessmentReviewDetails(h);
                        const summary = editDetails ? null : historySummary(h);
                        const canRestore = historyRestorable(h);
                        const revision = editDetails ? readableRevision(editDetails.revision) : null;
                        const userId = availableId(h.user_id);
                        const auditId = availableId(h.audit_id);
                        const savedText = canRestore ? savedTextBody(h) : null;
                        return (
                            <div key={auditId ?? `entry-${i}`} className="p-3 text-xs">
                                <div className="flex justify-between mb-1">
                                    <span className={isCapabilityEdit ? "font-medium" : "font-medium uppercase"}>
                                        {isCapabilityEdit ? "Table edit" : h.action_type}
                                    </span>
                                    <span className="text-muted-foreground">
                                        {h.created_at ? new Date(h.created_at).toLocaleString() : ""}
                                    </span>
                                </div>
                                {summary && (
                                    <div className="text-muted-foreground mb-1">{summary}</div>
                                )}
                                {savedText !== null && auditId != null && (
                                    <SavedTextPreview
                                        previewKey={auditId}
                                        text={savedText}
                                        userId={userId}
                                        auditId={auditId}
                                        expanded={expandedPreview === auditId}
                                        onToggle={togglePreview}
                                    />
                                )}
                                {editDetails && (
                                    <details className="mb-1">
                                        <summary className="cursor-pointer text-muted-foreground">
                                            {`${editDetails.edits.length} cell${editDetails.edits.length === 1 ? "" : "s"} changed${revision != null ? ` · Revision ${revision}` : ""}`}
                                        </summary>
                                        <ul className="mt-1 space-y-1">
                                            {editDetails.edits.map((cell, editIndex) => (
                                                <li key={`${String(cell.row)}:${cell.column}:${editIndex}`} className="break-words">
                                                    <div className="flex flex-wrap gap-x-2">
                                                        <span>Row {displayCellValue(cell.row)}</span>
                                                        <span>Column {displayCellValue(cell.column)}</span>
                                                    </div>
                                                    <div className="break-all">{displayCellValue(cell.before)} → {displayCellValue(cell.after)}</div>
                                                </li>
                                            ))}
                                        </ul>
                                        {(userId != null || auditId != null) && (
                                            <div className="mt-1 text-muted-foreground">
                                                {userId != null && <div className="break-all">Edited by: {userId}</div>}
                                                {auditId != null && <div className="break-all">Audit ID: {auditId}</div>}
                                            </div>
                                        )}
                                    </details>
                                )}
                                {assessment && (
                                    <AssessmentReviewDetails
                                        approved={h.action_type === "capability_assessment_approved"}
                                        review={assessment}
                                        userId={userId}
                                        auditId={auditId}
                                    />
                                )}
                                <div className="flex justify-between items-center gap-2">
                                    <span className="text-muted-foreground">{h.canvas_type}</span>
                                    {canRestore && (
                                        <button
                                            onClick={() => handleRestore(h.audit_id as string)}
                                            disabled={restorePending}
                                            aria-busy={restorePending || undefined}
                                            title={restorePending
                                                ? "Restore is already in progress"
                                                : "Restore this version — appends it as the newest version (current stays in history)"}
                                            data-testid={`canvas-restore-${h.audit_id}`}
                                            className={`text-[10px] px-2 py-0.5 rounded border border-zinc-200 dark:border-white/10 text-indigo-600 dark:text-indigo-400 transition-colors ${
                                                restorePending
                                                    ? "opacity-50 cursor-not-allowed"
                                                    : "hover:bg-indigo-50 dark:hover:bg-indigo-500/10"
                                            }`}
                                        >
                                            Restore
                                        </button>
                                    )}
                                </div>
                            </div>
                        );
                    })
                )}
            </div>
        </div>
    );
}
