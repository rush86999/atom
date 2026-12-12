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

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === "object" && !Array.isArray(value);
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

interface CanvasVersionHistoryProps {
    canvasId: string;
    /** Called after a successful restore so the host can converge immediately. */
    onRestored?: () => void;
}

export function CanvasVersionHistory({ canvasId, onRestored }: CanvasVersionHistoryProps) {
    const [view, setView] = useState<HistoryView>("activity");
    const [history, setHistory] = useState<any[]>([]);
    const [loaded, setLoaded] = useState(false);

    // A response may only land on the view that requested it. Switching views
    // (or starting a restore refresh) supersedes earlier in-flight requests.
    const loadSeqRef = useRef(0);
    const viewRef = useRef<HistoryView>(view);
    viewRef.current = view;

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

    const handleRestore = async (auditId: string) => {
        if (!confirm("Restore this version? The current version stays in history.")) return;
        const restoreView = viewRef.current;
        try {
            const { apiClient } = await import("@/lib/api-client");
            await apiClient.post(`/api/canvas/${canvasId}/restore`, { audit_id: auditId });
            // Fan the restored content out to every mounted canvas host (this
            // one and other tabs), then refresh the currently selected view so
            // the new restore row is visible.
            await syncCanvasFromStore(canvasId);
            if (viewRef.current === restoreView) {
                const seq = ++loadSeqRef.current;
                try {
                    const resp = await apiClient.get(historyUrl(canvasId, restoreView));
                    const data = (resp as any).data || resp;
                    if (seq === loadSeqRef.current && viewRef.current === restoreView) {
                        setHistory(data.history || []);
                        setLoaded(true);
                    }
                } catch (e) {
                    console.error("Failed to refresh history:", e);
                }
            }
            onRestored?.();
        } catch (e) {
            console.error("Restore failed:", e);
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
            <div className="divide-y">
                {history.length === 0 ? (
                    <p className="text-sm text-muted-foreground p-4">{loaded ? "No history available." : "Loading…"}</p>
                ) : (
                    history.map((h: HistoryEntry, i: number) => {
                        const isCapabilityEdit = h.action_type === "capability_edit";
                        const editDetails = isCapabilityEdit ? capabilityEditDetails(h) : null;
                        const summary = editDetails ? null : historySummary(h);
                        const canRestore = historyRestorable(h);
                        const revision = editDetails ? readableRevision(editDetails.revision) : null;
                        const userId = availableId(h.user_id);
                        const auditId = availableId(h.audit_id);
                        return (
                            <div key={h.audit_id || i} className="p-3 text-xs">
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
                                <div className="flex justify-between items-center gap-2">
                                    <span className="text-muted-foreground">{h.canvas_type}</span>
                                    {canRestore && (
                                        <button
                                            onClick={() => handleRestore(h.audit_id as string)}
                                            title="Restore this version — appends it as the newest version (current stays in history)"
                                            data-testid={`canvas-restore-${h.audit_id}`}
                                            className="text-[10px] px-2 py-0.5 rounded border border-zinc-200 dark:border-white/10 text-indigo-600 dark:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-500/10 transition-colors"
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
