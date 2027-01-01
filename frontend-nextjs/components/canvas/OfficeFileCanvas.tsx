"use client";

/**
 * OfficeFileCanvas — editable canvas for real .xlsx / .docx / .pptx files.
 *
 * Co-editing model (#39): user edits commit to the file on disk via
 * POST /api/v1/office/sync-update, and the backend responds with (and
 * broadcasts) a fresh STRUCTURED content snapshot that this component
 * re-renders from — so user edits and agent edits converge on the same
 * file state.
 *
 * Incoming WS snapshots (agent edits, or echoes of the user's own commits)
 * are applied immediately UNLESS the user is mid-edit in a field, in which
 * case they're queued and an "agent updated this file" notice is shown.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Download, Globe, Loader2, Plus } from "lucide-react";
import { sanitizeHtml } from "@/lib/sanitize";
import { apiClient } from "@/lib/api";

export interface OfficeSheet {
    name: string;
    rows: any[][];
}

export interface OfficeSlide {
    slide_number: number;
    title: string;
    content: string;
    tables?: { name?: string; rows: string[][] }[];
    notes?: string;
}

export interface OfficeFileContent {
    format?: "xlsx" | "docx" | "pptx" | string;
    file_path?: string;
    office_file?: string; // key used by persisted Canvas rows
    html?: string;
    // xlsx
    active_sheet?: string;
    sheet_names?: string[];
    sheets?: OfficeSheet[];
    formulas?: Record<string, Record<string, string>>;
    formula_gaps?: { sheet: string; cell: string; formula: string; reason?: string }[];
    recalc_status?: "complete" | "partial" | "failed" | "unavailable" | "not_applicable";
    source_identity?: { file_name?: string; sha256?: string; size?: number };
    // docx
    text?: string;
    paragraphs?: { index: number; text: string; style: string }[];
    tables?: { index: number; rows: string[][] }[];
    // pptx
    slides?: OfficeSlide[];
}

interface OfficeFileCanvasProps {
    canvasId?: string;
    data: OfficeFileContent;
    /** Show the backend HTML render instead of the editable UI. */
    showPreview?: boolean;
    onDirtyChange?: (dirty: boolean) => void;
}

const colLetter = (idx: number): string => {
    let s = "";
    let n = idx;
    while (n >= 0) {
        s = String.fromCharCode(65 + (n % 26)) + s;
        n = Math.floor(n / 26) - 1;
    }
    return s;
};

// Compare the document a snapshot actually represents, not transport extras
// like the rendered preview HTML. A docx user save preserves paragraphs/tables
// while changing text + file identity; agent edits can change any of them.
const sameSourceIdentity = (a: OfficeFileContent, b: OfficeFileContent): boolean => {
    const identityOf = (snap: OfficeFileContent) => {
        const raw = snap.source_identity as Record<string, unknown> | undefined;
        if (!raw || typeof raw !== "object") return null;
        const fileName = typeof raw.file_name === "string" ? raw.file_name : undefined;
        const sha256 = typeof raw.sha256 === "string" ? raw.sha256
            : typeof raw.file_sha256 === "string" ? raw.file_sha256 : undefined;
        const size = typeof raw.size === "number" ? raw.size
            : typeof raw.file_size === "number" ? raw.file_size : undefined;
        if (fileName === undefined && sha256 === undefined && size === undefined) return null;
        return { fileName, sha256, size };
    };
    const ia = identityOf(a);
    const ib = identityOf(b);
    if (!ia || !ib) return true;
    if (ia.fileName !== undefined && ib.fileName !== undefined && ia.fileName !== ib.fileName) return false;
    if (ia.sha256 !== undefined && ib.sha256 !== undefined && ia.sha256 !== ib.sha256) return false;
    if (ia.size !== undefined && ib.size !== undefined && ia.size !== ib.size) return false;
    return true;
};

const sameParagraphs = (
    a: NonNullable<OfficeFileContent["paragraphs"]>,
    b: NonNullable<OfficeFileContent["paragraphs"]>,
): boolean => {
    const normalize = (paragraphs: NonNullable<OfficeFileContent["paragraphs"]>) =>
        paragraphs
            .map((p, i) => ({ index: p.index ?? i, text: p.text ?? "", style: p.style }))
            .sort((p, q) => p.index - q.index);
    const pa = normalize(a);
    const pb = normalize(b);
    return pa.length === pb.length && pa.every((p, i) => {
        const q = pb[i];
        return p.index === q.index
            && p.text === q.text
            && (p.style === undefined || q.style === undefined || p.style === q.style);
    });
};

const sameTables = (
    a: NonNullable<OfficeFileContent["tables"]>,
    b: NonNullable<OfficeFileContent["tables"]>,
): boolean => {
    const normalize = (tables: NonNullable<OfficeFileContent["tables"]>) =>
        tables
            .map((table, i) => ({
                index: table.index ?? i,
                rows: (table.rows || []).map((row) =>
                    (row || []).map((cell) => (cell == null ? "" : String(cell)))
                ),
            }))
            .sort((p, q) => p.index - q.index);
    return JSON.stringify(normalize(a)) === JSON.stringify(normalize(b));
};

const isSameOfficeDocument = (a: OfficeFileContent | null, b: OfficeFileContent | null): boolean => {
    if (!a || !b) return false;
    if (a.format && b.format && a.format !== b.format) return false;
    const pathA = a.file_path || a.office_file || "";
    const pathB = b.file_path || b.office_file || "";
    if (pathA && pathB && pathA !== pathB) return false;
    if ((a.text ?? "") !== (b.text ?? "")) return false;
    if (a.paragraphs !== undefined && b.paragraphs !== undefined
        && !sameParagraphs(a.paragraphs, b.paragraphs)) return false;
    if (a.tables !== undefined && b.tables !== undefined
        && !sameTables(a.tables, b.tables)) return false;
    return sameSourceIdentity(a, b);
};

export function OfficeFileCanvas({ canvasId, data, showPreview, onDirtyChange }: OfficeFileCanvasProps) {
    const filePath = data.file_path || data.office_file || "";
    const format = data.format || filePath.split(".").pop() || "";

    const [content, setContent] = useState<OfficeFileContent>(data);
    // Queued snapshot that arrived while the user was mid-edit.
    const [pending, setPending] = useState<OfficeFileContent | null>(null);
    const contentRef = useRef(content);
    contentRef.current = content;
    const pendingRef = useRef<OfficeFileContent | null>(null);
    // Last docx snapshot the backend confirmed for a user save, used to drop
    // both the in-flight WS echo and a delayed copy arriving during the next edit.
    const lastConfirmedDocSnapshotRef = useRef<OfficeFileContent | null>(null);
    const [agentNotice, setAgentNotice] = useState(false);
    const [savingKeys, setSavingKeys] = useState<Set<string>>(new Set());
    const [error, setError] = useState<string | null>(null);
    // Key of the field currently focused / locally edited but uncommitted.
    const focusedRef = useRef<string | null>(null);

    // Docx full-text editor state (commits as one `document` edit on blur/save).
    const [docText, setDocText] = useState<string>(data.text ?? "");
    const [docDirty, setDocDirty] = useState(false);
    const [docSavingText, setDocSavingText] = useState<string | null>(null);
    // Refs make blur/click ordering and in-flight saves observe the latest
    // local text synchronously, without waiting for a React render.
    const docTextRef = useRef(docText);
    const docDirtyRef = useRef(false);
    const docEditSeqRef = useRef(0);
    const docActiveSaveRef = useRef<{ text: string; promise: Promise<void> } | null>(null);
    const docPendingSaveRef = useRef(false);
    const snapshotEpochRef = useRef(0);
    const pendingVersionRef = useRef(0);
    const docPendingManualRef = useRef(false);
    const contentHtmlRef = useRef(content.html);
    contentHtmlRef.current = content.html;

    // Active sheet for xlsx.
    const [activeSheet, setActiveSheet] = useState<string>(data.active_sheet || data.sheets?.[0]?.name || "");

    const dirty = docDirty;

    useEffect(() => {
        onDirtyChange?.(dirty);
    }, [dirty, onDirtyChange]);

    // Hydrate the structured snapshot when it's missing (e.g. the canvas
    // page loaded audit-style content with only html + file_path) by reading
    // the file through the office read endpoints.
    useEffect(() => {
        if (!filePath) return;
        const missing =
            format === "xlsx" ? !content.sheets?.length
            : format === "docx" ? content.text == null
            : format === "pptx" ? !content.slides?.length
            : false;
        if (!missing) return;

        let cancelled = false;
        (async () => {
            try {
                if (format === "xlsx") {
                    // Overview first: it carries every sheet's USED rectangle.
                    // The old hydration hardcoded A1:Z500, silently truncating
                    // wider/taller workbooks and never reading past column Z.
                    const overview = await apiClient.get("/api/v1/office/excel", {
                        params: { file_path: filePath },
                    });
                    const first = overview.data;
                    if (!cancelled && first?.sheet_name) {
                        const names: string[] = first.sheet_names?.length ? first.sheet_names : [first.sheet_name];
                        const dims = new Map<string, string>(
                            (first.sheets || []).map((s: any) => [s.name, s.dimensions || "A1"])
                        );
                        const readSheet = async (name: string) => {
                            const range = dims.get(name) || "A1";
                            const r = await apiClient.get("/api/v1/office/excel", {
                                params: { file_path: filePath, cell_path: `/${name}/${range}` },
                            });
                            return r.data;
                        };
                        const results = await Promise.all(names.map((name) => readSheet(name)));
                        // Trim each requested range to the used rectangle —
                        // otherwise the grid renders hundreds of empty rows.
                        // Only TRAILING empty rows/cols are trimmed — blank
                        // separator rows inside the data must survive.
                        const sheets = results.map((payload: any, i: number) => {
                            const rows = (payload?.cells || []).map((r: any[]) =>
                                (r || []).map((c: any) => (c?.value == null ? "" : c.value))
                            );
                            let lastUsed = -1;
                            let lastCol = -1;
                            rows.forEach((r: any[], i: number) => {
                                r.forEach((v: any, j: number) => { if (v !== "") { lastUsed = Math.max(lastUsed, i); lastCol = Math.max(lastCol, j); } });
                            });
                            const used = rows.slice(0, lastUsed + 1);
                            const colCount = lastCol + 1;
                            return {
                                name: payload?.sheet_name || names[i],
                                rows: used.map((r: any[]) => Array.from({ length: colCount }, (_, i) => r[i] ?? "")),
                            };
                        });
                        const formulas: Record<string, Record<string, string>> = {};
                        const formulaGaps: NonNullable<OfficeFileContent["formula_gaps"]> = [];
                        for (const payload of results) {
                            if (payload?.formulas && Object.keys(payload.formulas).length) {
                                formulas[payload.sheet_name] = payload.formulas;
                            }
                            for (const cell of payload?.formula_gaps || []) {
                                formulaGaps.push({
                                    sheet: payload.sheet_name,
                                    cell,
                                    formula: payload.formulas?.[cell] || "",
                                    reason: "no_cached_value_from_engine",
                                });
                            }
                        }
                        setContent((prev) => ({
                            ...prev,
                            sheets,
                            active_sheet: first.sheet_name,
                            sheet_names: first.sheet_names?.length ? first.sheet_names : names,
                            formulas,
                            formula_gaps: formulaGaps,
                        }));
                    }
                } else if (format === "docx") {
                    const res = await apiClient.get("/api/v1/office/word", {
                        params: { file_path: filePath },
                    });
                    const paras = res.data?.paragraphs || [];
                    if (!cancelled) {
                        // Rebuild the 1:1 line↔paragraph mapping the docx
                        // editor commits, using each paragraph's index.
                        const lines: string[] = [];
                        for (const p of paras) {
                            while (lines.length < p.index) lines.push("");
                            lines[p.index] = p.text;
                        }
                        const hydratedText = lines.join("\n");
                        setContent((prev) => ({
                            ...prev,
                            text: hydratedText,
                            tables: res.data?.tables || [],
                            source_identity: res.data?.source_identity,
                        }));
                        if (!docDirtyRef.current) {
                            docTextRef.current = hydratedText;
                            setDocText(hydratedText);
                        }
                    }
                } else if (format === "pptx") {
                    const res = await apiClient.get("/api/v1/office/pptx", {
                        params: { file_path: filePath },
                    });
                    const rawSlides = res.data?.slides || [];
                    if (!cancelled) {
                        const slides = rawSlides.map((s: any, i: number) => {
                            const shapes = s.shapes || [];
                            const titleShape = shapes.find((sh: any) => /title/i.test(sh.name || "")) || shapes[0];
                            const body = shapes
                                .filter((sh: any) => sh !== titleShape && sh.type === "text")
                                .map((sh: any) => sh.text)
                                .join("\n");
                            return {
                                slide_number: i + 1,
                                title: titleShape?.text || "",
                                content: body,
                                tables: shapes.filter((sh: any) => sh.type === "table").map((sh: any) => ({ name: sh.name, rows: sh.table || [] })),
                                notes: s.notes || "",
                            };
                        });
                        setContent((prev) => ({ ...prev, slides }));
                    }
                }
            } catch {
                // Hydration is best-effort — the html preview may still render.
            }
        })();
        return () => { cancelled = true; };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [format, filePath]);

    // Apply incoming snapshots (new `data` prop from WS / present), unless the
    // user has uncommitted work in a field — then queue + notify instead.
    const applySnapshot = useCallback((snap: OfficeFileContent) => {
        snapshotEpochRef.current += 1;
        contentRef.current = snap;
        setContent(snap);
        const nextText = snap.text ?? "";
        docTextRef.current = nextText;
        setDocText(nextText);
        docDirtyRef.current = false;
        setDocDirty(false);
        if (snap.active_sheet) setActiveSheet(snap.active_sheet);
        else if (!snap.active_sheet && snap.sheets?.[0]) setActiveSheet((prev) => prev || snap.sheets![0].name);
    }, []);

    const clearPending = useCallback(() => {
        pendingRef.current = null;
        docPendingManualRef.current = false;
        setPending(null);
        setAgentNotice(false);
    }, []);

    useEffect(() => {
        const midEdit = focusedRef.current !== null || docDirtyRef.current || docDirty;
        if (midEdit) {
            if (
                format === "docx"
                && lastConfirmedDocSnapshotRef.current
                && isSameOfficeDocument(data, lastConfirmedDocSnapshotRef.current)
            ) {
                // A delayed echo of our own confirmed save is not an agent edit.
                return;
            }
            pendingVersionRef.current += 1;
            docPendingManualRef.current =
                format === "docx" && docActiveSaveRef.current !== null;
            pendingRef.current = data;
            setPending(data);
            setAgentNotice(true);
        } else {
            applySnapshot(data);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [data]);

    const releaseFocus = () => {
        focusedRef.current = null;
        // Apply a queued agent snapshot once the user is out of edit mode and
        // no document save is still in flight.
        if (
            pending
            && !docDirtyRef.current
            && !docActiveSaveRef.current
            && !(format === "docx" && docPendingManualRef.current)
        ) {
            applySnapshot(pending);
            clearPending();
        }
    };

    const commitEdit = useCallback(
        async (key: string, editType: string, editData: Record<string, unknown>) => {
            if (!filePath) {
                setError("No file bound to this canvas");
                return;
            }
            setError(null);
            setSavingKeys((prev) => new Set(prev).add(key));
            try {
                const res = await apiClient.post("/api/v1/office/sync-update", {
                    canvas_id: canvasId,
                    file_path: filePath,
                    user_id: "canvas_user", // server attributes from the auth token
                    edit_type: editType,
                    data: editData,
                });
                // The response carries a fresh structured snapshot — apply it
                // directly so the UI reflects the file (recalced formulas etc.).
                const snap = res.data?.content;
                if (snap?.format) {
                    applySnapshot({ ...snap, file_path: filePath, html: snap.html || content.html });
                    clearPending();
                }
            } catch (e: any) {
                setError(e?.response?.data?.detail || e?.message || "Failed to save edit");
            } finally {
                setSavingKeys((prev) => {
                    const next = new Set(prev);
                    next.delete(key);
                    return next;
                });
            }
        },
        [canvasId, filePath, content.html, applySnapshot, clearPending]
    );

    // Word saves are serialized and newest-text-wins: a blur/click duplicate
    // for the same text joins the in-flight request, while text typed during
    // that request queues one follow-up save after it settles. Responses and
    // failures from an older request never overwrite newer local text.
    const commitDocx = useCallback((): Promise<void> => {
        if (!docDirtyRef.current) return Promise.resolve();
        if (!filePath) {
            setError("No file bound to this canvas");
            return Promise.resolve();
        }
        const active = docActiveSaveRef.current;
        if (active) {
            if (active.text !== docTextRef.current) docPendingSaveRef.current = true;
            return active.promise;
        }

        const handle: { text: string; promise: Promise<void> } = {
            text: docTextRef.current,
            promise: Promise.resolve(),
        };
        docActiveSaveRef.current = handle;

        const run = async () => {
            try {
                while (docDirtyRef.current) {
                    const text = docTextRef.current;
                    handle.text = text;
                    const editSeq = docEditSeqRef.current;
                    const snapshotEpoch = snapshotEpochRef.current;
                    const pendingVersionAtStart = pendingVersionRef.current;
                    docPendingSaveRef.current = false;
                    setError(null);
                    setSavingKeys((prev) => new Set(prev).add("docx:all"));
                    setDocSavingText(text);
                    try {
                        const res = await apiClient.post("/api/v1/office/sync-update", {
                            canvas_id: canvasId,
                            file_path: filePath,
                            user_id: "canvas_user", // server attributes from the auth token
                            edit_type: "document",
                            data: { content: text },
                        });
                        const payload = res.data;
                        const snap = payload?.content;
                        const indicatesFailure = payload?.success === false
                            || payload?.ok === false
                            || payload?.status === "failed"
                            || payload?.status === "error"
                            || Boolean(payload?.error);
                        if (indicatesFailure) {
                            const raw = payload?.detail ?? payload?.message ?? payload?.error;
                            throw new Error(typeof raw === "string" && raw.trim() ? raw : "Save failed");
                        }
                        const stale = editSeq !== docEditSeqRef.current
                            || snapshotEpoch !== snapshotEpochRef.current;
                        let confirmedForIdentity: OfficeFileContent;
                        if (snap?.format) {
                            const previous = contentRef.current;
                            confirmedForIdentity = {
                                ...snap,
                                file_path: filePath,
                                html: snap.html || contentHtmlRef.current,
                                // Older/partial snapshots may omit structure that
                                // a docx user save preserves; compare against the
                                // last known tables only when it is missing.
                                text: snap.text !== undefined ? snap.text : text,
                                tables: snap.tables !== undefined
                                    ? snap.tables : previous.tables,
                            };
                        } else if (payload?.success === true) {
                            const previous = contentRef.current;
                            confirmedForIdentity = {
                                format: previous.format || "docx",
                                file_path: filePath,
                                text,
                                tables: previous.tables,
                                html: contentHtmlRef.current,
                            };
                        } else {
                            // Empty/unconfirmed responses keep the editor dirty
                            // so the user can retry.
                            throw new Error("Save not confirmed");
                        }
                        lastConfirmedDocSnapshotRef.current = confirmedForIdentity;
                        if (!stale) {
                            if (snap?.format) {
                                // Apply the authoritative snapshot.
                                applySnapshot({
                                    ...snap,
                                    file_path: filePath,
                                    html: snap.html || contentHtmlRef.current,
                                });
                            } else {
                                // Explicit success without a snapshot is a
                                // confirmed save.
                                docDirtyRef.current = false;
                                setDocDirty(false);
                            }
                            if (pendingVersionRef.current === pendingVersionAtStart) {
                                // The confirmed save supersedes any agent update
                                // queued before this request started.
                                clearPending();
                            }
                        }
                        const pendingNow = pendingRef.current;
                        if (
                            pendingNow
                            && pendingVersionRef.current !== pendingVersionAtStart
                            && isSameOfficeDocument(pendingNow, confirmedForIdentity)
                        ) {
                            // The pending update is merely this save's own WS
                            // echo (possibly with different preview HTML).
                            clearPending();
                        }
                    } catch (e: any) {
                        setError(e?.response?.data?.detail || e?.message || "Failed to save edit");
                    } finally {
                        setSavingKeys((prev) => {
                            const next = new Set(prev);
                            next.delete("docx:all");
                            return next;
                        });
                        setDocSavingText((prev) => (prev === text ? null : prev));
                    }
                    if (!docPendingSaveRef.current || !docDirtyRef.current) break;
                }
            } finally {
                if (docActiveSaveRef.current === handle) docActiveSaveRef.current = null;
                setDocSavingText(null);
            }
        };

        const promise = run();
        handle.promise = promise;
        return promise;
    }, [canvasId, filePath, applySnapshot, clearPending]);

    const isSaving = (key: string) => savingKeys.has(key);

    // ─── Preview mode: sanitized backend HTML render ───
    if (showPreview && content.html) {
        return (
            <div className="p-6 overflow-auto h-full custom-scrollbar bg-white text-zinc-900">
                <div className="office-preview max-w-3xl mx-auto" dangerouslySetInnerHTML={{ __html: sanitizeHtml(content.html) }} />
            </div>
        );
    }

    return (
        <div className="flex flex-col h-full overflow-hidden bg-white dark:bg-[#020617]">
            {/* Status strip: save-in-flight / errors / agent-update notice.
                Wraps at narrow widths (390px) so file status and actions stay
                readable; every action/status uses a 14px label and 36px+ tap
                target, with explicit light/dark contrast. */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2 border-b border-zinc-200 dark:border-white/10 bg-zinc-50 dark:bg-white/[0.04] shrink-0">
                <span
                    className="min-w-0 flex-1 basis-32 truncate text-xs text-zinc-500 dark:text-zinc-400 font-mono"
                    title={filePath}
                >
                    {filePath}
                </span>
                <div
                    role="status"
                    aria-live="polite"
                    className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5"
                >
                    {savingKeys.size > 0 && (
                        <span className="text-sm text-indigo-600 dark:text-indigo-300 flex items-center gap-1.5 whitespace-nowrap">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…
                        </span>
                    )}
                    {format === "docx" && docDirty && docSavingText !== docText && (
                        <span
                            data-testid="office-docx-unsaved"
                            title="Your edits are only in the editor and have not been saved to the file"
                            className="text-sm text-amber-700 dark:text-amber-300 flex items-center gap-1 font-medium"
                        >
                            Unsaved changes
                        </span>
                    )}
                    {!error && savingKeys.size === 0 && !agentNotice && !(format === "docx" && docDirty) && (
                        <span className="text-sm text-emerald-600 dark:text-emerald-400 flex items-center gap-1 font-medium whitespace-nowrap">
                            <Check className="h-3.5 w-3.5" /> Synced to file
                        </span>
                    )}
                </div>
                {format === "docx" && docDirty && (
                    <button
                        type="button"
                        data-testid="office-docx-save"
                        onClick={() => { void commitDocx(); }}
                        disabled={docSavingText === docText}
                        title={error ? "Retry saving to file" : "Save document to file"}
                        className="text-sm min-h-[36px] px-3 py-1.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white font-medium inline-flex items-center justify-center disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                    >
                        {error ? "Retry" : "Save"}
                    </button>
                )}
                {agentNotice && (
                    <button
                        type="button"
                        onClick={() => {
                            if (pending) applySnapshot(pending);
                            clearPending();
                        }}
                        className="text-sm min-h-[36px] px-3 py-1.5 rounded bg-amber-50 dark:bg-amber-900/20 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-900/50 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
                    >
                        Agent updated this file — load
                    </button>
                )}
                {error && (
                    <span
                        role="alert"
                        aria-live="assertive"
                        className="text-sm text-red-600 dark:text-red-400 min-w-0 max-w-full break-words"
                        title={error}
                    >
                        {error}
                    </span>
                )}
                {((content.formula_gaps?.length || 0) > 0
                    || (content.recalc_status && !["complete", "not_applicable"].includes(content.recalc_status))) && (
                    <span
                        data-testid="office-formula-gaps"
                        className="text-sm min-w-0 break-words text-amber-700 dark:text-amber-300"
                        title={(content.formula_gaps || []).map((g) => `${g.sheet}!${g.cell} ${g.formula || ""}`).join("\n")}
                    >
                        {content.recalc_status && !["complete", "not_applicable"].includes(content.recalc_status)
                            ? `recalculation ${content.recalc_status}: `
                            : ""}
                        {(content.formula_gaps?.length || 0) > 0
                            ? `${content.formula_gaps!.length} formula(s) without a computed value`
                            : "dependent values are not certified"}
                    </span>
                )}
                {filePath && (
                    <button
                        type="button"
                        data-testid="office-download"
                        onClick={async () => {
                            try {
                                const res = await apiClient.get("/api/v1/office/download", {
                                    params: { file_path: filePath, canvas_id: canvasId },
                                    responseType: "blob",
                                });
                                const url = URL.createObjectURL(res.data as Blob);
                                const a = document.createElement("a");
                                a.href = url;
                                a.download = (content.source_identity?.file_name || filePath.split("/").pop() || "artifact");
                                a.click();
                                URL.revokeObjectURL(url);
                            } catch (e: any) {
                                setError(e?.response?.data?.detail || e?.message || "Download failed");
                            }
                        }}
                        className="text-sm min-h-[36px] px-3 py-1.5 rounded border border-zinc-200 dark:border-white/10 text-zinc-700 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-white/10 inline-flex items-center justify-center gap-1.5"
                        title="Download the authoritative file"
                    >
                        <Download className="h-3.5 w-3.5" /> Download
                    </button>
                )}
            </div>

            <div className="flex-1 overflow-auto custom-scrollbar">
                {format === "xlsx" && (
                    <ExcelEditor
                        canvasId={canvasId}
                        content={content}
                        activeSheet={activeSheet}
                        setActiveSheet={setActiveSheet}
                        filePath={filePath}
                        commitEdit={commitEdit}
                        isSaving={isSaving}
                        onFocusKey={(k) => (focusedRef.current = k)}
                        onBlur={releaseFocus}
                    />
                )}
                {format === "docx" && (
                    <DocxEditor
                        text={docText}
                        tables={content.tables || []}
                        setText={(t) => {
                            docTextRef.current = t;
                            docEditSeqRef.current += 1;
                            docDirtyRef.current = true;
                            setDocText(t);
                            setDocDirty(true);
                        }}
                        commit={() => { void commitDocx(); }}
                        onFocusKey={() => (focusedRef.current = "docx:all")}
                        onBlur={releaseFocus}
                    />
                )}
                {format === "pptx" && (
                    <PptxEditor
                        slides={content.slides || []}
                        commitEdit={commitEdit}
                        isSaving={isSaving}
                        onFocusKey={(k) => (focusedRef.current = k)}
                        onBlur={releaseFocus}
                    />
                )}
                {!["xlsx", "docx", "pptx"].includes(format) && (
                    <div className="p-6 text-sm text-zinc-500">Unsupported office format: {format}</div>
                )}
            </div>
        </div>
    );
}

// ────────────────────────────────────────────────────────────────────────
// Excel: editable grid backed by the real workbook
// ────────────────────────────────────────────────────────────────────────

function ExcelEditor({
    canvasId,
    content,
    activeSheet,
    setActiveSheet,
    filePath,
    commitEdit,
    isSaving,
    onFocusKey,
    onBlur,
}: {
    canvasId?: string;
    content: OfficeFileContent;
    activeSheet: string;
    setActiveSheet: (s: string) => void;
    filePath: string;
    commitEdit: (key: string, editType: string, data: Record<string, unknown>) => Promise<void>;
    isSaving: (key: string) => boolean;
    onFocusKey: (k: string) => void;
    onBlur: () => void;
}) {
    const sheet = useMemo(
        () => content.sheets?.find((s) => s.name === activeSheet) || content.sheets?.[0],
        [content.sheets, activeSheet]
    );
    const rows = sheet?.rows || [];
    // Pad ragged rows so the grid is rectangular.
    const colCount = rows.reduce((m, r) => Math.max(m, r?.length || 0), 0);
    const padded = rows.map((r) => Array.from({ length: colCount }, (_, i) => r?.[i] ?? ""));

    // Selected cell drives the formula bar (kept on blur, like Excel).
    const [selection, setSelection] = useState<{ sheet: string; row: number; col: number } | null>(null);
    // Presentation-only row filter. It never changes the file or a formula;
    // totals are computed over the authoritative workbook, not this view.
    const [filterColumn, setFilterColumn] = useState("");
    const [filterValue, setFilterValue] = useState("");
    const headerCols = (padded[0] || []).map((cell, idx) => ({
        idx,
        label: String(cell ?? "").trim() || colLetter(idx),
    }));
    const visibleRows = filterColumn && filterValue
        ? padded
            .map((row, rowIdx) => ({ row, rowIdx }))
            .filter(({ row }) => String(row[headerCols.find((h) => h.label === filterColumn)?.idx ?? 0] ?? "")
                .toLowerCase()
                .includes(filterValue.toLowerCase()))
        : padded.map((row, rowIdx) => ({ row, rowIdx }));
    const filterColIdx = headerCols.find((h) => h.label === filterColumn)?.idx;
    const selected = selection?.sheet === activeSheet
        ? { row: selection.row, col: selection.col }
        : null;

    // The backend snapshot keeps computed values in `rows` and the '=...'
    // source in `formulas[Sheet][coord]` — a cell can only be a formula via
    // that map, never via its (computed) display value.
    const formulaFor = useCallback(
        (rowIdx: number, colIdx: number): string | undefined =>
            content.formulas?.[sheet?.name || ""]?.[`${colLetter(colIdx)}${rowIdx + 1}`],
        [content.formulas, sheet?.name]
    );

    const commitCell = (rowIdx: number, colIdx: number, raw: string) => {
        const original = padded[rowIdx]?.[colIdx];
        const originalStr = original == null ? "" : String(original);
        if (raw === originalStr) return;
        const cellPath = `/${sheet?.name}/${colLetter(colIdx)}${rowIdx + 1}`;
        commitEdit(`cell:${cellPath}`, "cell", {
            cell_path: cellPath,
            value: raw,
            is_formula: raw.startsWith("="),
        });
    };

    const addRow = async () => {
        if (!sheet) return;
        try {
            await apiClient.post(
                `/api/v1/office/excel/insert-rows?file_path=${encodeURIComponent(filePath)}&sheet_name=${encodeURIComponent(sheet.name)}&row=${rows.length + 1}&count=1`
            );
            // insert-rows doesn't return a snapshot — re-present the file so a
            // fresh structured snapshot is broadcast back to this canvas.
            await apiClient.post("/api/v1/office/present", { file_path: filePath, canvas_id: canvasId, user_id: "canvas_user" });
        } catch {
            // Error surfaces via the next commit; keep the UI responsive.
        }
    };

    return (
        <div className="p-1">
            {/* Formula bar: source ('=...') of the selected cell — computed
                values live in the grid, formulas here and on focus. */}
            <div className="flex items-center gap-2 mb-1">
                <span className="min-w-[44px] text-center text-[10px] font-mono text-zinc-400 bg-zinc-50 dark:bg-white/5 border border-zinc-100 dark:border-white/10 rounded px-1 py-0.5">
                    {selected ? `${colLetter(selected.col)}${selected.row + 1}` : "—"}
                </span>
                <span className="text-[11px] italic font-serif text-zinc-400 select-none">fx</span>
                <input
                    readOnly
                    aria-label="Formula bar"
                    value={
                        selected
                            ? (formulaFor(selected.row, selected.col) ??
                              String(padded[selected.row]?.[selected.col] ?? ""))
                            : ""
                    }
                    placeholder="Select a cell"
                    className="flex-1 min-w-0 text-[12px] font-mono bg-transparent border border-zinc-100 dark:border-white/10 rounded px-2 py-0.5 text-zinc-700 dark:text-zinc-200 outline-none focus:border-indigo-500/50"
                />
            </div>

            {/* Filter view — display only; formulas/cells stay authoritative. */}
            <div className="flex items-center gap-2 mb-1 text-[10px] text-zinc-500" data-testid="excel-filter-bar">
                <span className="uppercase tracking-wider text-zinc-400">Filter</span>
                <select
                    aria-label="Filter column"
                    value={filterColumn}
                    onChange={(e) => setFilterColumn(e.target.value)}
                    className="rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5"
                >
                    <option value="">No filter</option>
                    {headerCols.map((h) => <option key={h.idx} value={h.label}>{h.label}</option>)}
                </select>
                <input
                    aria-label="Filter value"
                    value={filterValue}
                    onChange={(e) => setFilterValue(e.target.value)}
                    placeholder="contains…"
                    className="rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5 w-32"
                />
                <span data-testid="excel-filter-count">
                    {filterColumn && filterValue ? `${visibleRows.length} of ${padded.length} rows shown` : `${padded.length} rows`}
                </span>
                <span className="text-zinc-400">(view only; formulas use the full workbook)</span>
            </div>

            {/* Sheet tabs */}
            {(content.sheet_names?.length || 0) > 1 && (
                <div className="flex gap-1 mb-1 border-b border-zinc-100 dark:border-white/5">
                    {content.sheet_names!.map((name) => (
                        <button
                            key={name}
                            onClick={() => setActiveSheet(name)}
                            className={`px-3 py-1 text-[11px] rounded-t transition-colors ${
                                name === activeSheet
                                    ? "bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 border-b-2 border-indigo-500"
                                    : "text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"
                            }`}
                        >
                            {name}
                        </button>
                    ))}
                </div>
            )}

            <table className="w-full border-collapse text-[12px] text-zinc-900 dark:text-zinc-300">
                <thead>
                    <tr>
                        <th className="w-8 border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 text-[10px] text-zinc-400 font-mono">#</th>
                        {Array.from({ length: colCount }, (_, i) => (
                            <th key={i} className="border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 font-bold uppercase tracking-wider text-[10px] text-zinc-400">
                                {colLetter(i)}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {visibleRows.map(({ row, rowIdx }) => (
                        <tr key={rowIdx}>
                            <td className="border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 text-center text-[10px] text-zinc-400 font-mono italic">
                                {rowIdx + 1}
                            </td>
                            {row.map((cell, colIdx) => {
                                const cellPath = `/${sheet?.name}/${colLetter(colIdx)}${rowIdx + 1}`;
                                const formulaStr = formulaFor(rowIdx, colIdx);
                                return (
                                    <td
                                        key={colIdx}
                                        className={`border border-zinc-100 dark:border-white/10 p-1 min-w-[80px] hover:bg-zinc-50 dark:hover:bg-black/5 focus-within:bg-indigo-500/10 focus-within:border-indigo-500/50 transition-colors ${
                                            formulaStr ? "bg-emerald-500/5" : ""
                                        }`}
                                        title={formulaStr ?? undefined}
                                    >
                                        <input
                                            type="text"
                                            data-testid={`excel-cell-${cellPath}`}
                                            defaultValue={cell == null ? "" : String(cell)}
                                            key={`${cellPath}:${String(cell)}`}
                                            onFocus={(e) => {
                                                onFocusKey(cellPath);
                                                setSelection({ sheet: activeSheet, row: rowIdx, col: colIdx });
                                                // Excel behavior: the cell shows
                                                // the '=...' source while editing.
                                                if (formulaStr) e.currentTarget.value = formulaStr;
                                            }}
                                            onBlur={(e) => {
                                                const typed = e.target.value;
                                                // Focus swapped the display to the
                                                // formula — an untouched blur must
                                                // not commit the formula back as an
                                                // edit; only real text changes do.
                                                if (typed !== formulaStr) commitCell(rowIdx, colIdx, typed);
                                                if (formulaStr) e.target.value = String(cell ?? "");
                                                onBlur();
                                            }}
                                            className="w-full bg-transparent border-none p-0 focus:ring-0 outline-none"
                                        />
                                        {isSaving(`cell:${cellPath}`) && (
                                            <Loader2 className="inline h-2.5 w-2.5 animate-spin text-indigo-400 ml-1" />
                                        )}
                                    </td>
                                );
                            })}
                        </tr>
                    ))}
                    {filterColumn && filterValue && visibleRows.length === 0 && (
                        <tr>
                            <td colSpan={colCount + 1} className="p-2 text-center text-[11px] text-zinc-400">
                                No rows match this display filter. The workbook is unchanged.
                            </td>
                        </tr>
                    )}
                    <tr>
                        <td colSpan={colCount + 1} className="p-1 border border-zinc-100 dark:border-white/5 text-center">
                            <button
                                onClick={addRow}
                                className="text-[10px] text-zinc-400 hover:text-indigo-600 uppercase font-bold tracking-widest transition-colors py-1 w-full flex items-center justify-center gap-1"
                            >
                                <Plus className="h-3 w-3" /> Add Row
                            </button>
                        </td>
                    </tr>
                </tbody>
            </table>
        </div>
    );
}

// ────────────────────────────────────────────────────────────────────────
// Word: paragraph-preserving text editor
// ────────────────────────────────────────────────────────────────────────

function DocxEditor({
    text,
    tables,
    setText,
    commit,
    onFocusKey,
    onBlur,
}: {
    text: string;
    tables: { index: number; rows: string[][] }[];
    setText: (t: string) => void;
    commit: () => void;
    onFocusKey: () => void;
    onBlur: () => void;
}) {
    return (
        <div className="h-full flex flex-col overflow-auto">
            <div className="px-4 pt-2 text-[10px] text-zinc-400">
                One line = one paragraph. Styles, tables and images in the document are preserved on save.
            </div>
            <textarea
                data-testid="docx-text"
                value={text}
                onChange={(e) => setText(e.target.value)}
                onFocus={onFocusKey}
                onBlur={() => {
                    commit();
                    onBlur();
                }}
                spellCheck={false}
                className="flex-1 min-h-[320px] m-3 p-4 rounded-lg border border-zinc-100 dark:border-white/10 bg-transparent text-sm text-zinc-900 dark:text-zinc-200 font-mono leading-relaxed resize-none focus:outline-none focus:ring-1 focus:ring-indigo-500/50"
            />
            {!!tables.length && (
                <div className="px-3 pb-3" data-testid="docx-tables">
                    <div className="text-[10px] uppercase tracking-wider text-zinc-400 mb-1">Tables (read-only)</div>
                    {tables.map((table) => (
                        <div key={table.index} className="mb-2 overflow-auto">
                            <table className="border-collapse text-[11px]">
                                <tbody>
                                    {table.rows.map((row, r) => (
                                        <tr key={r}>
                                            {row.map((cell, c) => (
                                                <td key={c} className="border border-zinc-200 dark:border-white/10 px-2 py-1 align-top">
                                                    {cell}
                                                </td>
                                            ))}
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}

// ────────────────────────────────────────────────────────────────────────
// PowerPoint: slide cards with editable title/content
// ────────────────────────────────────────────────────────────────────────

function PptxEditor({
    slides,
    commitEdit,
    isSaving,
    onFocusKey,
    onBlur,
}: {
    slides: OfficeSlide[];
    commitEdit: (key: string, editType: string, data: Record<string, unknown>) => Promise<void>;
    isSaving: (key: string) => boolean;
    onFocusKey: (k: string) => void;
    onBlur: () => void;
}) {
    const commitSlide = (slide: OfficeSlide, field: "title" | "content", raw: string) => {
        if (raw === (slide[field] || "")) return;
        // Send ONLY the changed field. Sending the unchanged title alongside
        // a body edit (or vice versa) let the backend rewrite flattened body
        // shapes or revert a concurrent title edit.
        commitEdit(`slide:${slide.slide_number}`, "slide", field === "title"
            ? { slide_number: slide.slide_number, title: raw }
            : { slide_number: slide.slide_number, content: raw });
    };

    return (
        <div className="p-4 space-y-4">
            {slides.map((slide) => (
                <div
                    key={slide.slide_number}
                    className="rounded-xl border border-zinc-200 dark:border-white/10 bg-zinc-50/50 dark:bg-white/[0.02] p-4 shadow-sm"
                >
                    <div className="flex items-center gap-2 mb-3">
                        <span className="text-[10px] font-mono text-zinc-400 uppercase tracking-wider">Slide {slide.slide_number}</span>
                        {isSaving(`slide:${slide.slide_number}`) && <Loader2 className="h-3 w-3 animate-spin text-indigo-400" />}
                    </div>
                    <input
                        type="text"
                        data-testid={`pptx-title-${slide.slide_number}`}
                        defaultValue={slide.title}
                        key={`t:${slide.slide_number}:${slide.title}`}
                        onFocus={() => onFocusKey(`slide:${slide.slide_number}`)}
                        onBlur={(e) => {
                            commitSlide(slide, "title", e.target.value);
                            onBlur();
                        }}
                        placeholder="Slide title"
                        className="w-full mb-2 bg-transparent border-b border-zinc-200 dark:border-white/10 focus:border-indigo-500/50 text-sm font-semibold text-zinc-900 dark:text-zinc-100 p-1 focus:outline-none"
                    />
                    <textarea
                        data-testid={`pptx-content-${slide.slide_number}`}
                        defaultValue={slide.content}
                        key={`c:${slide.slide_number}:${slide.content}`}
                        onFocus={() => onFocusKey(`slide:${slide.slide_number}`)}
                        onBlur={(e) => {
                            commitSlide(slide, "content", e.target.value);
                            onBlur();
                        }}
                        placeholder="Slide content"
                        rows={4}
                        className="w-full bg-transparent border border-zinc-100 dark:border-white/10 rounded-lg p-2 text-[13px] text-zinc-700 dark:text-zinc-300 focus:outline-none focus:ring-1 focus:ring-indigo-500/50 resize-y"
                    />
                    {!!slide.tables?.length && (
                        <div className="mt-2 space-y-2" data-testid="pptx-tables">
                            {slide.tables.map((table, ti) => (
                                <table key={ti} className="border-collapse text-[11px]">
                                    <tbody>
                                        {table.rows.map((row, r) => (
                                            <tr key={r}>
                                                {row.map((cell, c) => (
                                                    <td key={c} className="border border-zinc-200 dark:border-white/10 px-2 py-1 align-top">
                                                        {cell}
                                                    </td>
                                                ))}
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            ))}
                        </div>
                    )}
                    {!!slide.notes && (
                        <div className="mt-2 text-[11px] text-zinc-500 dark:text-zinc-400" data-testid="pptx-notes">
                            <span className="uppercase tracking-wider text-[9px] text-zinc-400 mr-1">Speaker notes</span>
                            <span className="whitespace-pre-wrap">{slide.notes}</span>
                        </div>
                    )}
                </div>
            ))}
            <button
                onClick={() => commitEdit(`slide:add`, "add_slide", { title: "New Slide", content: "" })}
                className="w-full py-2 text-[10px] text-zinc-400 hover:text-indigo-600 uppercase font-bold tracking-widest transition-colors border border-dashed border-zinc-200 dark:border-white/10 rounded-lg flex items-center justify-center gap-1"
            >
                <Plus className="h-3 w-3" /> Add Slide
            </button>
        </div>
    );
}
