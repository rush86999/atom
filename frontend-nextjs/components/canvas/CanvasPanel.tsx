"use client";

import React, { useEffect, useState, useRef, useMemo, useCallback } from "react";
import Image from "next/image";
import { X, Code, Camera, Globe, Play, Layers, Save, History, Check, Loader2, FileText, Table2, Presentation, Download } from "lucide-react";
import { marked } from "marked";
import { renderMarkdownSafe } from "@/lib/sanitize";
import Editor from "@monaco-editor/react";
import { useCanvasStateRegistration } from "@/hooks/useCanvasStateRegistration";
import { useCanvasAutosave } from "@/hooks/useCanvasAutosave";
import { saveCanvasAudit, saveCanvasAuditReceipt, CanvasAuditSaveError } from "@/lib/canvasAuditSave";
import { onCanvasRefresh } from "@/lib/canvasSync";
import { CANVAS } from "@/src/lib/testIds";
import { LineChartCanvas } from "@/components/canvas/LineChart";
import { BarChartCanvas } from "@/components/canvas/BarChart";
import { PieChartCanvas } from "@/components/canvas/PieChart";
import { InteractiveForm } from "@/components/canvas/InteractiveForm";
import { OfficeFileCanvas } from "@/components/canvas/OfficeFileCanvas";
import { isFileBackedOfficeCanvas } from "@/components/canvas/officeFileStatus";
import { PdfFileCanvas } from "@/components/canvas/PdfFileCanvas";
import { EmailRecipientField } from "@/components/canvas/EmailRecipientField";
import { CanvasTypeBadge } from "@/components/canvas/CanvasTypeBadge";
import { persistCanvasTypeSwitch, switchCanvasType, normalizeCanvasComponent, isTextBodyComponent, extractTextBody, isTextBodyEnvelope, type SwitchableCanvasType } from "@/components/canvas/canvasType";
import SignatureEditor from "@/components/canvas/SignatureEditor";
import RichTextEditor from "@/components/canvas/RichTextEditor";
import { EmailAttachmentStrip, type EmailAttachmentRecord } from "@/components/canvas/EmailAttachmentStrip";
import { configureLocalMonaco } from "@/lib/monaco-local";

// Module scope, before React mounts the editor: the loader initializes in the
// Editor's own effect, so configuring later would race the CDN default.
configureLocalMonaco();

function nonEmptyString(value: unknown): string | undefined {
    return typeof value === "string" && value.trim().length > 0 ? value : undefined;
}

// Only the untouched standalone mini-app blueprint gets the empty prompt.
// Any nonempty blocks array, extra field, or other payload keeps the raw
// fallback so existing canvases render exactly as before.
function isEmptyMiniAppBlueprint(component: string, data: unknown): boolean {
    if (component !== "mini_app") return false;
    if (data === null || typeof data !== "object" || Array.isArray(data)) return false;
    const record = data as Record<string, unknown>;
    const keys = Object.keys(record);
    return keys.length === 1 && keys[0] === "blocks" && Array.isArray(record.blocks) && record.blocks.length === 0;
}

// An immutable training-session snapshot is a document-shaped payload, not
// a draft: its original lesson is read-only and must never be dumped into
// the text editor as stale JSON. A real editable text body still wins.
function isTrainingSessionSnapshot(component: string, data: any): boolean {
    if (component !== "document" || data === null || typeof data !== "object" || Array.isArray(data)) {
        return false;
    }
    if (data.type !== "training_session" || isTextBodyEnvelope(data)) return false;
    const sessionId = data.session_id;
    return (typeof sessionId === "string" && sessionId.trim().length > 0)
        || (typeof sessionId === "number" && Number.isFinite(sessionId));
}

interface TrainingSessionView {
    studentName?: string;
    domain?: string;
    mentor?: string;
    objective?: string;
    tasks: string[];
    materials?: string;
    sessionId: string;
}

// Read only the durable lesson fields. Live/stale evaluation fields
// (completed, performance_score, student.tier, confidence) deliberately
// never pass through this view.
function materialsText(value: unknown): string | undefined {
    if (Array.isArray(value)) {
        const entries = value
            .filter((entry): entry is string => typeof entry === "string" && entry.trim().length > 0)
            .map((entry) => entry.trim());
        return entries.length > 0 ? entries.join("\n") : undefined;
    }
    return nonEmptyString(value);
}

function trainingSessionView(data: any): TrainingSessionView {
    const source = data.lesson !== null && typeof data.lesson === "object" && !Array.isArray(data.lesson)
        ? data.lesson
        : data;
    const student = source.student !== null && typeof source.student === "object" && !Array.isArray(source.student)
        ? source.student
        : null;
    return {
        studentName: nonEmptyString(student?.name),
        domain: nonEmptyString(source.domain),
        mentor: nonEmptyString(source.mentor),
        objective: nonEmptyString(source.objective),
        tasks: Array.isArray(source.tasks)
            ? source.tasks.filter((task: unknown): task is string => nonEmptyString(task) !== undefined)
            : [],
        materials: materialsText(source.materials),
        sessionId: String(data.session_id ?? source.session_id ?? ""),
    };
}

function trainingSessionText(view: TrainingSessionView): string {
    const lines: string[] = [];
    if (view.studentName) lines.push(`Student: ${view.studentName}`);
    if (view.domain) lines.push(`Domain: ${view.domain}`);
    if (view.mentor) lines.push(`Mentor: ${view.mentor}`);
    if (view.objective) lines.push(`Objective: ${view.objective}`);
    if (view.tasks.length > 0) {
        lines.push(`Tasks:\n${view.tasks.map((task, index) => `${index + 1}. ${task}`).join("\n")}`);
    }
    if (view.materials) lines.push(`Materials: ${view.materials}`);
    lines.push(`Session ID: ${view.sessionId}`);
    lines.push("Use the Training tab for current evidence, edits to this lesson, and supervisor feedback.");
    return lines.join("\n");
}

interface CanvasState {
    id?: string;
    visible: boolean;
    component: "markdown" | "code" | "chart" | "form" | "status_panel" | "eval" | "snapshot" | "browser_view" | "email" | "sheet" | "document" | "pdf" | "office_excel" | "office_word" | "office_pptx" | "custom";
    title?: string;
    data: any;
    version?: number;
}

interface CanvasHostProps {
    lastMessage: any;
    /**
     * Lossless frame delivery, when the parent has a live socket to share.
     *
     * The `lastMessage` prop is ONE state slot. A burst of canvas frames inside
     * a single render commit produces N updates and ONE commit, so an effect
     * keyed on it applies only the newest frame — and if the newest frame is
     * the one that matters, it is the one that gets dropped. Passing the
     * parent's `onMessage` here instead applies EVERY frame, in arrival order.
     *
     * Optional on purpose: callers with no live socket (and every existing
     * test) keep the prop path unchanged.
     */
    onSocketMessage?: (handler: (msg: any) => void) => (() => void) | void;

    /** Hosts (the /canvas/{id} co-editor page) register a callback that
     *  flushes pending autosave edits; they MUST await it before dispatching
     *  a chat message — the co-editor plans against the durable store, so
     *  an unsaved edit ("i added my signature, adjust" sent within the 3s
     *  autosave window) was invisible to the agent, which then planned from
     *  the pre-edit snapshot and clobbered the user's work (observed live
     *  2026-09-02). */
    registerFlushBeforeSend?: (flush: () => Promise<void>) => void;

    /** True only when the opened canvas is a marker-only goal starter shown
     *  as an empty text draft. No "Saved" status or Office export exists
     *  until a guarded receipt confirms the first draft. */
    emptyTextStarter?: boolean;

    /** Reports the first confirmed starter draft back to the host so it can
     *  drop the marker and resume normal canvas behavior without waiting for
     *  a WebSocket echo. */
    onEmptyStarterSaved?: (saved: {
        canvasId: string;
        content: string;
        revision?: string;
    }) => void;

    /** Set by the panel so the host can report a confirmed agent attachment. */
    attachmentRef?: React.MutableRefObject<((canvasId: string, actorId: string, agentId: string) => void) | null>;
    beforeAttachRef?: React.MutableRefObject<(() => (() => void)) | null>;
}

export function CanvasPanel({
    lastMessage,
    onSocketMessage,
    registerFlushBeforeSend,
    emptyTextStarter = false,
    onEmptyStarterSaved,
    attachmentRef,
    beforeAttachRef,
}: CanvasHostProps) {
    const [state, setState] = useState<CanvasState | null>(null);
    const [isSaving, setIsSaving] = useState(false);
    // A marker-only starter becomes an ordinary canvas only after its first
    // guarded save is confirmed. Reset when a different starter is opened.
    const [starterConfirmed, setStarterConfirmed] = useState(false);
    const starterPending = emptyTextStarter && !starterConfirmed;
    const typeSwitchInFlightRef = useRef(false);
    const typeSelectionRef = useRef(false);
    const activePayloadEpochRef = useRef(0);
    const auditBindingRef = useRef<{canvasId: string; auditId?: string; guarded: boolean} | null>(null);
    const currentStateRef = useRef(state);
    currentStateRef.current = state;
    const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
    const [exportingOffice, setExportingOffice] = useState(false);
    const [officeExportError, setOfficeExportError] = useState<string | null>(null);
    const localContentRef = useRef<string>("");
    const pendingAttachmentVerificationRef = useRef<Promise<void> | null>(null);
    const attachmentGateRef = useRef<Promise<void> | null>(null);
    useEffect(() => {
        if (!attachmentRef) return;
        const onConfirmedAttachment = (canvasId: string, actorId: string, agentId: string) => {
            const binding = auditBindingRef.current;
            if (!binding?.guarded || !binding.canvasId || binding.canvasId !== canvasId) return;
            const verification = (async () => {
                try {
                    const {apiClient} = await import("@/lib/api");
                    const response = await apiClient.get("/api/canvas/" + encodeURIComponent(canvasId) + "/history?limit=2");
                    const payload: any = (response as any)?.data ?? response;
                    const rows: any[] | null = Array.isArray(payload?.history) ? payload.history : null;
                    const nonempty = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
                    if (!rows || rows.length !== 2 || !nonempty(canvasId) || !nonempty(actorId) || !nonempty(agentId)) return;
                    if (!nonempty(binding.canvasId) || !nonempty(binding.auditId)) return;
                    const latest = rows[0];
                    const predecessor = rows[1];
                    if (!latest || typeof latest !== "object" || !predecessor || typeof predecessor !== "object") return;
                    const details = latest.details;
                    if (!details || typeof details !== "object") return;
                    if ("content" in details || "content" in latest) return;
                    if (latest.canvas_id !== binding.canvasId || latest.canvas_id !== canvasId) return;
                    if (!nonempty(latest.audit_id) || latest.audit_id === binding.auditId) return;
                    if (!nonempty(latest.user_id) || latest.user_id !== actorId) return;
                    if (latest.action_type !== "agent_attached") return;
                    if (!nonempty(details.agent_id) || details.agent_id !== agentId) return;
                    if (!nonempty(details.source) || details.source !== "canvas_agent_attach") return;
                    if (latest.restorable !== false) return;
                    if (!nonempty(predecessor.canvas_id) || predecessor.canvas_id !== binding.canvasId) return;
                    if (!nonempty(predecessor.audit_id) || predecessor.audit_id !== binding.auditId) return;
                    if (auditBindingRef.current !== binding) return;
                    auditBindingRef.current = {...binding, auditId: latest.audit_id};
                } catch {
                    // Fail closed: leave the guarded binding untouched.
                }
            })();
            pendingAttachmentVerificationRef.current = verification;
            void verification.finally(() => {
                if (pendingAttachmentVerificationRef.current === verification) pendingAttachmentVerificationRef.current = null;
            });
        };
        attachmentRef.current = onConfirmedAttachment;
        return () => {
            if (attachmentRef.current === onConfirmedAttachment) attachmentRef.current = null;
        };
    }, [attachmentRef]);
    // The detail page rebuilds its synthetic lastMessage object on every
    // render — without this key, each re-render (e.g. sending a co-editor
    // chat message) re-ran the effect below and reverted unsaved edits.
    const lastPayloadKeyRef = useRef<string>("");
    // Reply auto-fill runs once per distinct canvas payload (guarded so
    // re-renders and user edits never re-trigger the lookup).
    const replyResolveRef = useRef<string>("");
    // Signature (`component|content`) of the most recent successful save.
    // PUT /api/canvas/{id} broadcasts the saved content back to this same
    // user over WS; comparing incoming payloads against this lets the
    // effect skip that echo instead of resetting the editor to the saved
    // snapshot (which would drop any keystrokes typed after the autosave
    // fired). Keyed on component too — a type switch can preserve the text,
    // and that broadcast must still apply.
    const lastSavedSigRef = useRef<string | null>(null);
    const [emailMetadata, setEmailMetadata] = useState({ to: "", cc: "", subject: "", thread_id: "" });
    // Email attachments (backend attachment records). Mutations arrive as
    // canvas:update frames with action="email_attachments".
    const [emailAttachments, setEmailAttachments] = useState<EmailAttachmentRecord[]>([]);
    // Email composer body is panel-managed (not read straight from the
    // payload) so signature insertion and edits are one source of truth.
    const [emailBody, setEmailBody] = useState("");
    // Default signature: stored override, else the integration's default.
    const [emailSignature, setEmailSignature] = useState<string | null>(null);
    const [signatureSource, setSignatureSource] = useState<string | null>(null);
    const [signatureOpen, setSignatureOpen] = useState(false);
    const signatureFetchedRef = useRef(false);
    const [sheetData, setSheetData] = useState<any[][]>([]);
    const [showPreview, setShowPreview] = useState(false);

    useEffect(() => {
        // A new starter canvas starts unconfirmed; normal canvases never
        // carry pending starter UI.
        setStarterConfirmed(false);
    }, [emptyTextStarter, state?.id]);

    // A trailing sign-off (agent-typed or integration default) means the
    // body already carries a signature — never double-append.
    const hasSignoff = (body: string, sig: string | null): boolean => {
        if (!body) return false;
        if (sig && body.includes(sig)) return true;
        // Styled signatures (a bordered <div> with padded <p> blocks) wrap a
        // short sign-off in a lot of HTML — "Regards,<br><strong>Rish…"
        // sat ~550 raw-HTML chars from the end, outside this raw window, so
        // the integration default got appended AGAIN below it (two stacked
        // signatures, observed live 2026-09-06). Tag-strip first and match
        // on the trailing TEXT, where styled and plain sign-offs look alike.
        const text = body.replace(/<[^>]+>/g, "\n").replace(/&nbsp;/gi, " ");
        const tail = text.slice(-600);
        return /(?:best regards|warm regards|kind regards|regards|sincerely|thank you|thanks|cheers|respectfully)\s*,?\s*(?:\n|$)/im.test(tail);
    };

    // A draft's own trailing plain sign-off ("Best regards,\nRish …") —
    // swapped out when the styled signature is inserted, so the email ends
    // with ONE signature instead of two stacked ones.
    const stripTrailingSignoff = (body: string): string => {
        const trimmed = body.replace(/\s+$/, "");
        const lines = trimmed.split("\n");
        const closingRe = /(?:best regards|warm regards|kind regards|regards|sincerely|thank you|thanks|cheers|respectfully)\s*,?\s*$/i;
        // Forwarded-history headers bound the sender's own block — never
        // cut into quoted history below a "From:/Sent:" line or a rule.
        const markerRe = /^\s*-{3,}\s*$|^\s*={3,}\s*$|^\s*(from|sent|to|subject)\s*:\s*\S|^_{5,}\s*original\s+message/i;
        let end = lines.length;
        for (let i = 0; i < lines.length; i++) {
            if (markerRe.test(lines[i])) { end = i; break; }
        }
        for (let i = end - 1; i >= 0; i--) {
            if (closingRe.test(lines[i])) return lines.slice(0, i).join("\n");
        }
        return trimmed;
    };

    const applySignature = (sig: string, replace = false) => {
        setEmailBody((prev) => {
            if (sig && prev.includes(sig)) return prev; // already inserted
            // Auto-apply (mount) stays conservative: only when the draft has
            // no sign-off at all. The explicit "Insert into email" click
            // (replace=true) SWAPS the draft's own trailing plain sign-off
            // for the styled signature — a plain "Best regards, …" ending
            // used to win the hasSignoff guard and made Insert a silent
            // no-op (observed 2026-09-01).
            if (!replace && hasSignoff(prev, sig)) return prev;
            const base = sig ? stripTrailingSignoff(prev) : prev;
            const next = `${base.replace(/\s+$/, "")}\n\n${sig}`;
            localContentRef.current = next;
            return next;
        });
    };

    // Fetch the default signature once per composer mount; when it lands,
    // append it to a body that doesn't already carry a sign-off. The STYLED
    // variant (signature_html — the real markup mined from sent mail: fonts,
    // layout tables, links) is preferred; the composer body is an HTML
    // string, so inserting the plain-text shadow loses the style.
    useEffect(() => {
        if (state?.component !== "email" || signatureFetchedRef.current) return;
        signatureFetchedRef.current = true;
        (async () => {
            try {
                const { apiClient } = await import("@/lib/api");
                const res = await apiClient.get("/api/canvas/email/signature");
                const data = (res as any).data || res || {};
                const styled = typeof data.signature_html === "string" && data.signature_html.trim()
                    ? data.signature_html
                    : (typeof data.signature === "string" ? data.signature : null);
                if (styled && styled.trim()) {
                    setEmailSignature(styled);
                    setSignatureSource(data.source || null);
                    applySignature(styled);
                }
            } catch {
                // No signature configured — nothing to append.
            }
        })();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [state?.component]);


    // Native audit-trail content per type + the WS echo signature the
    // payload effect compares against. Null → this type's content shape is
    // backend-owned (charts, office files, forms) and stays on the legacy
    // artifacts store — the panel must not overwrite a dict it only renders.
    const auditTrailContent = (): { content: any; echo: string } | null => {
        if (!state) return null;
        if (state.component === "email") {
            // Preserve imported-message provenance/binding fields. Email
            // autosave previously rebuilt only to/cc/subject/body, dropping
            // thread references, source identity and attachment records on
            // the first save after an EML import.
            const existing = typeof state.data === "object" && state.data
                ? state.data
                : {};
            return {
                content: {
                    ...existing,
                    to: emailMetadata.to,
                    cc: emailMetadata.cc,
                    subject: emailMetadata.subject,
                    body: localContentRef.current,
                },
                echo: localContentRef.current || "",
            };
        }
        if (state.component === "sheet") {
            return { content: sheetData, echo: JSON.stringify(sheetData) };
        }
        // Text-body canvases (document/markdown/code): the panel's one known
        // contract. A map envelope keeps its other fields and only replaces
        // the edited `content`, exactly as it arrived. This is deliberately
        // scoped — chart/form/office payload maps are backend-owned and stay
        // on the legacy path.
        if (isTextBodyComponent(state.component) && extractTextBody(state.data) !== null) {
            const edited = localContentRef.current;
            if (typeof state.data === "string") {
                return { content: edited, echo: edited };
            }
            if (isTextBodyEnvelope(state.data)) {
                return {
                    content: { ...(state.data as Record<string, any>), content: edited },
                    echo: edited,
                };
            }
        }
        // Legacy string-body canvases (and any non-text type whose payload
        // was itself a plain string) keep their existing audit behavior.
        if (typeof state.data === "string") {
            return { content: localContentRef.current, echo: localContentRef.current };
        }
        return null;
    };

    // Returns true on success / false on failure — the autosave hook keys
    // its retry + status logic off this result.
    const handleSave = async (): Promise<boolean> => {
        if (typeSwitchInFlightRef.current) return false;
        if (!state) return false;
        setIsSaving(true);
        const saveEpoch = activePayloadEpochRef.current;
        // Set only for a guarded starter save whose receipt still belongs to
        // this exact canvas binding (no newer payload or canvas in between).
        let starterSave: { canvasId: string; content: string; revision?: string } | null = null;

        while (pendingAttachmentVerificationRef.current) {
            const pendingAttachmentVerification = pendingAttachmentVerificationRef.current;
            await pendingAttachmentVerification;
            if (currentStateRef.current !== state || activePayloadEpochRef.current !== saveEpoch) {
                setIsSaving(false);
                return false;
            }
        }

        // Canvas-audit persistence for every canvas whose content THIS panel
        // owns end-to-end (email dict, sheet rows, string bodies) — not just
        // email. The audit trail is what /canvas/{id} reads, what the WS
        // broadcast updates, and what the chat co-editor plans against; the
        // legacy artifacts store is invisible to all three, so non-email
        // edits saved there got silently reverted by the next co-edit.
        // A failed audit save (e.g. state.id names a legacy artifact → 404)
        // falls through to the legacy path rather than dropping the edit —
        // except email: the artifacts path loses To/Cc/Subject on refresh.
        if (state.id) {
            const audit = auditTrailContent();
            if (audit !== null) {
                let ok: boolean;
                try {
                    const binding = auditBindingRef.current;
                    if (binding?.canvasId === state.id && binding.guarded) {
                        if (!binding.auditId) throw new CanvasAuditSaveError();
                        const receipt = await saveCanvasAuditReceipt(state.id, state.component, state.title, audit.content, {
                            expectedPriorAuditId: binding.auditId,
                            ...(state.component === "sheet" ? { recoverUnconfirmed: true } : {}),
                        });
                        if (!receipt) throw new CanvasAuditSaveError({status:404});
                        const bindingStillCurrent = auditBindingRef.current === binding;
                        if (bindingStillCurrent) auditBindingRef.current = {...binding, auditId:receipt.auditId};
                        // Only the starter this panel opened may claim the
                        // receipt. A newer payload/canvas changes the epoch
                        // or binding, and its content must win.
                        if (emptyTextStarter && bindingStillCurrent
                            && activePayloadEpochRef.current === saveEpoch) {
                            starterSave = {
                                canvasId: state.id,
                                content: audit.echo,
                                revision: receipt.auditId,
                            };
                        }
                        ok = true;
                    } else {
                        // Legacy unversioned frames keep their existing contract;
                        // a known guarded frame never downgrades to this branch.
                        ok = await saveCanvasAudit(state.id, state.component, state.title, audit.content);
                    }
                } finally {
                    setIsSaving(false);
                }
                if (ok) {
                    setHasUnsavedChanges(false);
                    lastSavedSigRef.current = `${state.component}|${audit.echo}`;
                    setIsSaving(false);
                    if (starterSave) {
                        // The first confirmed starter draft is an ordinary
                        // canvas from here on, even if no WS echo arrives.
                        setStarterConfirmed(true);
                        onEmptyStarterSaved?.(starterSave);
                    }
                    return true;
                }
                // Email owns its native dict; a document/markdown/code map
                // envelope owns its `content`. Falling through to the legacy
                // artifacts store would persist the edit somewhere
                // /canvas/{id} never reads, so fail and keep the draft.
                if (state.component === "email"
                    || (isTextBodyComponent(state.component) && isTextBodyEnvelope(state.data))) {
                    console.error("Error saving canvas to the audit trail");
                    setIsSaving(false);
                    return false;
                }
            }
        }

        const payload: any = {
            id: state.id,
            name: state.title || "Untitled Artifact",
            type: state.component,
            content: localContentRef.current,
            session_id: (lastMessage as any)?.sessionId
        };

        if (state.component === "sheet") {
            payload.content = JSON.stringify(sheetData);
        }

        try {
            const endpoint = state.id ? "/api/artifacts/update" : "/api/artifacts";
            const body = JSON.stringify(payload);
            // keepalive lets a beforeunload flush survive navigation; the
            // browser caps keepalive bodies at 64KB, so opt in only below.
            const response = await fetch(endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body,
                keepalive: body.length < 60000
            });

            if (response.ok) {
                const updated = await response.json();
                setState(prev => prev ? { ...prev, id: updated.id, version: updated.version } : null);
                setHasUnsavedChanges(false);
                lastSavedSigRef.current = `${state.component}|${payload.content}`;
                return true;
            }
            return false;
        } catch (error) {
            console.error("Error saving artifact:", error);
            return false;
        } finally {
            setIsSaving(false);
        }
    };

    const handleOfficeExport = async () => {
        if (!state?.id || exportingOffice) return;
        setOfficeExportError(null);
        setExportingOffice(true);
        try {
            if (autosaveBlocked) {
                throw new Error(
                    "The canvas save is not confirmed. Review the document before downloading.");
            }
            // Download only the exact saved editor value. flushAutosave returns
            // true only after the existing verified save acknowledgement; a
            // failed/uncertain save leaves the editor dirty and must not
            // silently export the older server body.
            if (hasUnsavedChanges || isSaving || autosaveStatus === "pending"
                || autosaveStatus === "saving") {
                const confirmed = await flushAutosave({ force: true });
                if (!confirmed) {
                    throw new Error(
                        "The canvas save is not confirmed. Review the document before downloading.");
                }
            }
            const bodyText = extractTextBody(state.data) ?? localContentRef.current ?? "";
            const presentation = state.component === "markdown"
                && /^\s*Slide\s+\d+\s*:/mi.test(bodyText);
            const format = state.component === "document" ? "docx"
                : presentation ? "pptx" : "docx";
            const binding = auditBindingRef.current;
            const expected = binding?.canvasId === state.id && binding?.auditId
                ? binding.auditId : undefined;
            const { apiClient } = await import("@/lib/api");
            const response = await apiClient.get(
                `/api/canvas/${encodeURIComponent(state.id)}/export/office`,
                {
                    params: { format, ...(expected ? { expected_audit_id: expected } : {}) },
                    responseType: "blob",
                },
            );
            const blob = response.data instanceof Blob
                ? response.data : new Blob([response.data]);
            // Axios normalizes response header names to lowercase. A header
            // value is not necessarily a string (and a field named get is
            // not necessarily callable), so narrow before parsing it.
            const dispositionHeader = response.headers?.["content-disposition"];
            const disposition = typeof dispositionHeader === "string"
                ? dispositionHeader : "";
            const match = /filename="?([^";]+)"?/i.exec(disposition);
            const filename = (match?.[1] || `canvas-${state.id}.${format}`)
                .replace(/[\\/:*?"<>|\r\n]+/g, "_")
                .slice(0, 160);
            const url = window.URL.createObjectURL(blob);
            const link = window.document.createElement("a");
            link.href = url;
            link.download = filename;
            link.rel = "noopener";
            window.document.body.appendChild(link);
            link.click();
            link.remove();
            window.URL.revokeObjectURL(url);
        } catch (error: any) {
            let detail = error?.response?.data;
            if (detail instanceof Blob) {
                try { detail = JSON.parse(await detail.text()); } catch { /* keep blob */ }
            }
            setOfficeExportError(
                detail?.detail?.message || detail?.detail?.error
                || detail?.message || error?.message
                || "The saved canvas could not be downloaded. Refresh and retry.");
        } finally {
            setExportingOffice(false);
        }
    };

    // ─── Auto-save ───
    // Every edit calls scheduleAutosave(); when the user pauses for 3s the
    // same handleSave the manual button uses runs. Idle-debounced (not
    // interval) because each save appends a version/audit row server-side.
    // resetAutosave is referenced by the payload effect above through this
    // closure — the callbacks are stable across renders.
    const {
        status: autosaveStatus,
        blocked: autosaveBlocked,
        schedule: scheduleAutosave,
        flush: flushAutosave,
        reset: resetAutosave,
        block: blockAutosave,
        revision: autosaveRevision,
        isPending: isAutosavePending,
        isBusy: isAutosaveBusy,
    } = useCanvasAutosave({ save: handleSave });

    useEffect(() => {
        if (!beforeAttachRef) return;
        const beforeAttach = () => {
            if (attachmentGateRef.current) throw new Error("Attachment gate already active");
            if (pendingAttachmentVerificationRef.current) throw new Error("Attachment verification pending");
            if (typeSwitchInFlightRef.current) throw new Error("Canvas type switch in flight");
            if (isAutosaveBusy()) throw new Error("Canvas autosave in flight or blocked");
            let resolveGate!: () => void;
            const gate = new Promise<void>((resolve) => {
                resolveGate = resolve;
            });
            attachmentGateRef.current = gate;
            pendingAttachmentVerificationRef.current = gate;
            let released = false;
            return () => {
                if (released) return;
                released = true;
                if (attachmentGateRef.current === gate) attachmentGateRef.current = null;
                if (pendingAttachmentVerificationRef.current === gate) pendingAttachmentVerificationRef.current = null;
                resolveGate();
            };
        };
        beforeAttachRef.current = beforeAttach;
        return () => {
            if (beforeAttachRef.current === beforeAttach) beforeAttachRef.current = null;
        };
    }, [beforeAttachRef, isAutosaveBusy]);

    const isPendingDraftForCanvas = (incomingCanvasId?: string | null) => {
        if (!pendingAttachmentVerificationRef.current || !isAutosavePending()) return false;
        const current = currentStateRef.current ?? state;
        const currentCanvasId =
            (current as any)?.canvasId ??
            (current as any)?.canvas_id ??
            (current as any)?.id ??
            auditBindingRef.current?.canvasId ??
            null;
        return !incomingCanvasId || !currentCanvasId || incomingCanvasId === currentCanvasId;
    };

    // Handed to the chat host: it awaits this BEFORE dispatching a co-editor
    // message so unsaved composer edits reach the durable store first — the
    // agent plans against the store, and a message sent inside the autosave
    // debounce window otherwise read (and then clobbered around) a snapshot
    // without the user's latest edit (observed live 2026-09-02: a signature
    // pasted seconds before "i added my signature, adjust" never reached the
    // agent). flush() self-gates: a no-op when nothing is pending.
    const flushBeforeSendRef = useRef<() => Promise<void>>(async () => {
        if (typeSwitchInFlightRef.current || !await flushAutosave()) {
            throw new Error("The canvas save is not confirmed. Review the document before continuing.");
        }
    });
    useEffect(() => {
        registerFlushBeforeSend?.(() => flushBeforeSendRef.current());
    }, [registerFlushBeforeSend]);

    // Apply one canvas:update / canvas:present frame — from the WebSocket OR
    // from a local store-sync (lib/canvasSync). One guarded path for both.
    const applyCanvasMessage = useCallback((msg: any) => {
        if (!msg) return;

        // Check for canvas event type
        if (msg.type === "canvas:update" || msg.type === "canvas:present") {
            // Backend broadcasts carry `canvas_id` (tools/canvas_tool.py); the
            // chat flow may carry `id` — accept either so state registration
            // and form submission always know the canvas id.
            const frame = msg.data || msg;
            const { action, data, title, id, canvas_id, version, metadata } = frame;
            // canvas_type names ("sheets"/"docs"/"coding"/"generic") map onto
            // the component names this host renders (normalizeCanvasComponent).
            const component = normalizeCanvasComponent(frame.component);

            if (action === "close") {
                if (isPendingDraftForCanvas(canvas_id || id)) return;
                // Closing supersedes local edits — drop any pending autosave
                // so its timer can't write afterwards.
                resetAutosave();
                activePayloadEpochRef.current += 1;
                setState(null);
                setEmailAttachments([]);
            } else if (action === "email_attachments") {
                // Attachment-list broadcast (stage/remove/ingest/sent): data
                // is the attachment list payload, NOT canvas content.
                setEmailAttachments(Array.isArray(data?.attachments) ? data.attachments : []);
            } else {
                if (isPendingDraftForCanvas(canvas_id || id)) return;
                // Text-body canvases use the same extraction as the renderer
                // below. The empty string is a valid body, so it must not fall
                // through the old truthy check into JSON.stringify.
                const textBody = isTextBodyComponent(component) ? extractTextBody(data) : null;
                // A marker-only goal starter is not a draft. Only the exact
                // raw marker shape may open blank — a broad text-component
                // check also blanked unrelated maps arriving on the socket
                // before the parent refresh, silently discarding their content.
                const directive = data !== null && typeof data === "object" && !Array.isArray(data)
                    && Object.keys(data).length === 1
                    && Object.prototype.hasOwnProperty.call(data, "goal_run_directive")
                    ? (data as Record<string, unknown>).goal_run_directive
                    : null;
                const isBlankStarter = emptyTextStarter
                    && (component === "document" || component === "markdown")
                    && typeof directive === "string" && directive.trim().length > 0;
                const content = textBody !== null
                    ? textBody
                    : isBlankStarter
                        ? ""
                        : typeof data === 'string'
                        ? data
                        // Email canvases carry the composer body under data.body;
                        // stringifying the {to, subject, body} object made Send
                        // dispatch JSON instead of the drafted text.
                        : (component === 'email' && typeof data?.body === 'string'
                            ? data.body
                            : ((data?.content as string) || JSON.stringify(data ?? {}, null, 2)));
                // Keep the starter's stored payload in the same empty-envelope
                // shape the renderer and next save expect.
                const adoptedData = isBlankStarter ? { content: "" } : data;

                const payloadKey = `${canvas_id || id || ""}|${component || ""}|${version ?? ""}|${content}`;
                if (payloadKey === lastPayloadKeyRef.current) return;
                lastPayloadKeyRef.current = payloadKey;

                // Autosave echo-guard: PUT /api/canvas/{id} (the email save
                // path) broadcasts the just-saved content back over WS.
                // Applying that echo verbatim would reset the editor to the
                // saved snapshot and drop any keystrokes typed after the
                // autosave fired — skip it; local state stays authoritative.
                if (lastSavedSigRef.current !== null && `${component || ""}|${content}` === lastSavedSigRef.current) {
                    return;
                }

                // A genuinely new payload supersedes local edits — but any
                // UNSAVED local edit is flushed to the audit trail FIRST
                // (fire-and-forget; the save snapshots the content ref
                // synchronously), so the user's work lands in the store —
                // recoverable via version history, and visible to the
                // co-editor — even though the incoming frame then wins the
                // editor. Dropping the pending save outright is what let an
                // agent broadcast erase a just-pasted signature
                // (observed live 2026-09-02). flush() self-gates on the
                // dirty ref, so this is a no-op when nothing is pending and
                // reads ref state directly (never a stale closure).
                void flushAutosave();

                // A genuinely new payload supersedes local edits — drop any
                // pending autosave so its timer can't fire afterwards and
                // re-write the superseded content.
                resetAutosave();

                const adoptedCanvasId = id || canvas_id;
                const rawRevision = frame.revision_audit_id;
                const revision = typeof rawRevision === "string" && rawRevision.length > 0 ? rawRevision : undefined;
                const priorBinding = auditBindingRef.current;
                auditBindingRef.current = {canvasId:adoptedCanvasId, auditId:revision,
                    guarded:revision !== undefined || (priorBinding !== null && priorBinding.canvasId === adoptedCanvasId && priorBinding.guarded)};
                activePayloadEpochRef.current += 1;
                localContentRef.current = content;

                setState({
                    id: id || canvas_id,
                    visible: true,
                    component: (component === 'eval' ? 'code' : normalizeCanvasComponent(component)) as CanvasState["component"],
                    title,
                    data: adoptedData,
                    version
                });

                if (component === "email") {
                    setEmailAttachments(
                        (prev) => (Array.isArray(data?.attachments) ? data.attachments : prev),
                    );
                    setEmailBody(content);
                    // Signature may already be loaded (later payloads on the
                    // same mount) — apply immediately to the fresh body.
                    if (emailSignature) applySignature(emailSignature);
                }

                if (component === "email") {
                    // To/Cc/Subject ride in `metadata` on the present flow
                    // and in `data` on update broadcasts / detail-page reads.
                    const to = (typeof data?.to === "string" ? data.to : "") || metadata?.to || "";
                    const cc = (typeof data?.cc === "string" ? data.cc : "") || metadata?.cc || "";
                    const subject = (typeof data?.subject === "string" ? data.subject : "") || metadata?.subject || "";
                    setEmailMetadata({ to, cc, subject, thread_id: "" });

                    // Reply auto-fill: a Re:/Fw: subject with no recipient
                    // yet resolves the original thread from the mailbox and
                    // prefills To (+Cc). Best-effort, once per payload, and
                    // never overwrites something the user already typed.
                    if (!to.trim() && /^(re|fw|fwd)\s*:/i.test(subject) && replyResolveRef.current !== payloadKey) {
                        replyResolveRef.current = payloadKey;
                        (async () => {
                            try {
                                const { apiClient } = await import("@/lib/api");
                                // The body's greeting is the secondary
                                // signal when the subject was invented.
                                const res = await apiClient.get(
                                    `/api/canvas/email/resolve-reply?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(content.slice(0, 500))}`
                                );
                                const resolved = (res as any).data || res || {};
                                if (resolved?.to) {
                                    setEmailMetadata((prev) => ({
                                        ...prev,
                                        to: prev.to.trim() ? prev.to : String(resolved.to),
                                        cc: prev.cc.trim() ? prev.cc : String(resolved.cc || ""),
                                        // The resolved conversationId makes
                                        // Send a true threaded reply.
                                        thread_id: prev.thread_id || String(resolved.thread_id || ""),
                                    }));
                                }
                            } catch {
                                // No mailbox / no thread match — the field
                                // stays free-text with autocomplete.
                            }
                        })();
                    }
                }

                if (component === "sheet") {
                    setSheetData(Array.isArray(data) ? data : (data.rows || [["", "", ""], ["", "", ""]]));
                }

                setHasUnsavedChanges(false);
            }
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [emailSignature, resetAutosave, flushAutosave, emptyTextStarter]);

    // Live frames, losslessly. The listener sees EVERY message in arrival
    // order, where the `lastMessage` state slot collapses a burst into one
    // render and an effect keyed on the prop can only ever apply the newest.
    useEffect(() => {
        if (!onSocketMessage) return;
        return onSocketMessage((msg: any) => {
            if (msg) applyCanvasMessage(msg);
        });
    }, [onSocketMessage, applyCanvasMessage]);

    // The parent's CURRENT state, applied whenever it changes.
    //
    // NOT an alternative to the listener above — the two carry different
    // things and both are needed. The prop is the parent's authoritative view
    // of the canvas right now: on /canvas/[id] it is the synthetic present
    // frame the page builds from the canvas it fetched on mount, and it
    // changes on reload and on every explicit refresh. The listener carries
    // live broadcasts only.
    //
    // Gating this on `!onSocketMessage` is what made the canvas area blank on
    // load and after a reload: /canvas/[id] passes BOTH, so the prop path was
    // skipped entirely and the panel stayed null until the agent happened to
    // broadcast something. Guarding on the listener traded a burst-loss bug
    // for a blank-canvas bug. Re-applying an already-known payload is a no-op
    // regardless, because both paths funnel through `applyCanvasMessage`,
    // whose `payloadKey` / `lastSavedSigRef` guards make identical payloads
    // idempotent.
    useEffect(() => {
        if (lastMessage) applyCanvasMessage(lastMessage);
    }, [lastMessage, applyCanvasMessage]);

    // Local store-sync convergence (lib/canvasSync): a chat turn flagged as a
    // canvas edit/action re-broadcasts the audit-trail content here, covering
    // the missed-WS-broadcast case (dead socket / throttled tab). Redundant
    // with the detail page's own loadCanvas refetch by design — the guards
    // dedupe identical payloads.
    useEffect(() => onCanvasRefresh((detail) => applyCanvasMessage(detail.message)), [applyCanvasMessage]);

    // To/Cc accept comma-separated lists (the autocomplete inserts them);
    // the send endpoint takes arrays.
    const splitRecipients = (raw: string): string[] =>
        raw.split(",").map((s) => s.trim()).filter(Boolean);

    const handleSendEmail = async () => {
        // Explicit confirm before dispatch — the send endpoint treats the
        // human click as policy authorization for allow/approve decisions,
        // so it should be a deliberate act, not a single accidental click.
        const to = splitRecipients(emailMetadata.to);
        const cc = splitRecipients(emailMetadata.cc);
        if (to.length === 0) {
            alert("Add at least one recipient in the To field before sending.");
            return;
        }
        if (!window.confirm(`Send email to ${to.join(", ")}${cc.length ? `\nCc: ${cc.join(", ")}` : ""}?`)) return;
        try {
            const { apiClient } = await import("@/lib/api");
            const res = await apiClient.post("/api/canvas/email/send", {
                to,
                cc,
                subject: emailMetadata.subject || "",
                body: localContentRef.current || "",
                canvas_id: state?.id || undefined,
                attachment_ids: emailAttachments.map((a) => a.attachment_id),
                // Set by resolve-reply when the draft matched an existing
                // thread — the send then lands in that conversation.
                thread_id: emailMetadata.thread_id || undefined,
            });
            const data = res?.data || {};
            if (data.success) {
                alert(data.status === "sent" ? "Email sent." : `Email status: ${data.status}`);
            } else {
                const reason = data.error || data.message || "unknown error";
                // Consent gap: the token predates a permission (Mail.Send) —
                // only a reconnect can grant it. Offer the one-click fix
                // instead of a dead end.
                if (data.needs_reconnect || /missing the Mail\.Send permission/i.test(reason)) {
                    if (window.confirm(`${reason}\n\nReconnect Outlook now?`)) {
                        const { getAuthToken } = await import("@/lib/auth-headers");
                        window.location.href = `/api/v1/auth/oauth/microsoft/authorize?token=${encodeURIComponent(getAuthToken() ?? "")}`;
                    }
                } else {
                    alert(`Send blocked: ${reason}`);
                }
            }
        } catch (e: any) {
            alert(`Send failed: ${e?.response?.data?.message || e?.message || "unknown error"}`);
        }
    };

    // Manual retype — the escape hatch when the agent-chat classifier picked
    // the wrong canvas type. Converts the content into the target's shape,
    // swaps the rendered component, and persists a pinned audit row so the
    // choice survives reloads and read-time coercion. Note: lastPayloadKeyRef
    // is deliberately NOT updated — the switch isn't a payload delivery, and
    // the guard must keep absorbing stale re-deliveries of the old payload
    // until the PUT's WS broadcast lands with the new type.
    const handleTypeSwitch = async (target: SwitchableCanvasType) => {
        // A type change must not clear an uncertain-save block or race a
        // pending edit. The hook checks the current ref, not stale UI state.
        if (autosaveBlocked || typeSelectionRef.current || !state) return;
        typeSelectionRef.current = true;
        const originalEpoch = activePayloadEpochRef.current;
        try {
            while (pendingAttachmentVerificationRef.current) {
                const pendingAttachmentVerification = pendingAttachmentVerificationRef.current;
                await pendingAttachmentVerification;
                if (currentStateRef.current !== state || activePayloadEpochRef.current !== originalEpoch) return;
            }
            if (!await flushAutosave()) return;
            if (currentStateRef.current !== state || activePayloadEpochRef.current !== originalEpoch) return;
            const originalRevision = autosaveRevision();
            typeSwitchInFlightRef.current = true;
            setIsSaving(true);
            const conversion = switchCanvasType(target, {
                component: state.component,
                data: state.data,
                text: localContentRef.current,
                email: emailMetadata,
                sheet: sheetData,
                title: state.title,
            });

            if (state.id) {
                const binding = auditBindingRef.current;
                if (binding?.canvasId === state.id && binding.guarded && !binding.auditId) throw new CanvasAuditSaveError();
                const receipt = await persistCanvasTypeSwitch(state.id, conversion, state.title,
                    binding?.canvasId === state.id && binding.guarded ? {expectedPriorAuditId:binding.auditId} : undefined);
                if (binding?.guarded && receipt && auditBindingRef.current === binding) auditBindingRef.current = {...binding,auditId:receipt.auditId};
                if (currentStateRef.current !== state || activePayloadEpochRef.current !== originalEpoch) return;
                // A late receipt cannot replace edits typed while the request ran.
                if (autosaveRevision() !== originalRevision) {
                    blockAutosave();
                    return;
                }
            }

            setState({ ...state, component: conversion.component, data: conversion.data });
            localContentRef.current = conversion.text;
            setEmailBody(conversion.component === "email" ? conversion.text : "");
            setEmailMetadata({ to: conversion.email.to, cc: conversion.email.cc, subject: conversion.email.subject, thread_id: "" });
            setSheetData(conversion.sheet);
            setSignatureOpen(false);
            setShowPreview(false);
            setHasUnsavedChanges(!state.id);
            // The switch persists itself (or intentionally stays unsaved until
            // an id exists) — a pending autosave would only re-write what
            // persistCanvasTypeSwitch just stored.
            resetAutosave();

        } catch {
            if (currentStateRef.current === state && activePayloadEpochRef.current === originalEpoch) {
                setHasUnsavedChanges(true);
                blockAutosave();
            }
        } finally {
            typeSwitchInFlightRef.current = false;
            typeSelectionRef.current = false;
            setIsSaving(false);
        }
    };

    // ─── AI Accessibility: register canvas state for agent read-back ───
    // Every canvas type exposes its current state via window.atom.canvas.getState()
    // so agents can "see" what's on screen. Uses the reusable registration hook.
    const canvasId = state?.id || `canvas_${state?.component || 'generic'}`;
    const canvasState = useMemo(() => {
        if (!state?.visible) return null;

        switch (state.component) {
            case "sheet":
                return {
                    type: "sheets" as const,
                    cells: sheetData,
                    sheetName: state.title || "Sheet1",
                    activeCell: null as string | null,
                };
            case "email":
                return {
                    type: "email" as const,
                    to: emailMetadata.to,
                    cc: emailMetadata.cc,
                    subject: emailMetadata.subject,
                    body: localContentRef.current,
                    draft: hasUnsavedChanges,
                };
            case "document":
                if (isTrainingSessionSnapshot(state.component, state.data)) {
                    return {
                        type: "docs" as const,
                        title: state.title || "Original training plan",
                        format: "docx" as const,
                        sections: [{
                            heading: "Original training plan",
                            body: trainingSessionText(trainingSessionView(state.data)),
                        }],
                    };
                }
                return {
                    type: "docs" as const,
                    title: state.title || "Document",
                    format: "docx" as const,
                    sections: [{ heading: "Content", body: localContentRef.current }],
                };
            case "code":
                return {
                    type: "coding" as const,
                    language: (state.data as any)?.language || "plaintext",
                    code: localContentRef.current,
                    filename: state.title || "untitled",
                };
            case "markdown":
                return {
                    type: "generic" as const,
                    component: "markdown" as const,
                    title: state.title || "Markdown",
                    text: localContentRef.current,
                    html: renderMarkdownSafe(localContentRef.current),
                };
            case "status_panel":
                return {
                    type: "generic" as const,
                    component: "status_panel" as const,
                    title: state.title || "Status",
                    text: localContentRef.current,
                };
            // Office co-editing canvases (#39): agents read back what the user
            // sees — grid cells / document text / slide outline — so they can
            // reason about the file before editing it.
            case "office_excel": {
                const d = state.data as any;
                const sheet = d?.sheets?.find((s: any) => s.name === d?.active_sheet) || d?.sheets?.[0];
                return {
                    type: "sheets" as const,
                    cells: sheet?.rows || [],
                    sheetName: sheet?.name || "Sheet1",
                    activeCell: null as string | null,
                    filePath: d?.file_path,
                };
            }
            case "office_word":
                return {
                    type: "docs" as const,
                    title: state.title || "Document",
                    format: "docx" as const,
                    sections: [{ heading: "Content", body: (state.data as any)?.text || "" }],
                    filePath: (state.data as any)?.file_path,
                };
            case "office_pptx":
                return {
                    type: "generic" as const,
                    component: "office_pptx" as const,
                    title: state.title || "Presentation",
                    slides: (state.data as any)?.slides || [],
                    filePath: (state.data as any)?.file_path,
                };
            // PDF canvas (real file, like office_*): agents read back the
            // document's shape (filename, page count, lifecycle) — the bytes
            // themselves stream from /api/canvas/pdf/{id}/file when needed.
            case "pdf": {
                const d = (state.data as any)?.file ? state.data : (state.data as any)?.content || {};
                return {
                    type: "generic" as const,
                    component: "pdf" as const,
                    title: state.title || (d as any)?.file?.filename || "PDF",
                    filename: (d as any)?.file?.filename,
                    pageCount: (d as any)?.file?.page_count,
                    lifecycle: (d as any)?.lifecycle?.state || "drafting",
                    versionHash: (d as any)?.file?.hash,
                };
            }
            default:
                return {
                    type: "generic" as const,
                    component: state.component,
                    title: state.title || "Canvas",
                    data: state.data,
                };
        }
    }, [state, sheetData, emailMetadata, hasUnsavedChanges]);

    useCanvasStateRegistration(canvasId, canvasState as any);

    if (!state || !state.visible) return null;
    // This immutable snapshot has no editable body to preview or export.
    const trainingSnapshot = isTrainingSessionSnapshot(state.component, state.data);
    const fileBackedOffice = isFileBackedOfficeCanvas(state);

    return (
        <div data-testid={CANVAS.CONTAINER} className="flex flex-col h-full bg-white dark:bg-[#020617] relative animate-in fade-in duration-500 overflow-hidden">
            {/* Header needs z-30: backdrop-blur-sm creates a stacking
                context, so without it the popover menus opened from this bar
                (✎ Sig, type switcher) paint UNDER the content area below,
                which is position:relative and later in DOM order. */}
            <div className="p-3 border-b flex items-center justify-between bg-zinc-50 dark:bg-slate-900/50 backdrop-blur-sm shrink-0 relative z-30">
                <div className="flex items-center gap-2">
                    <CanvasIcon component={state.component} />
                    <div className="flex flex-col">
                        <h3 className="font-semibold text-sm truncate max-w-[200px] text-zinc-900 dark:text-zinc-100">
                            {state.title || "Agent Artifact"}
                        </h3>
                        <div className="flex items-center gap-2">
                            {state.version && !fileBackedOffice && (
                                <span className="text-[10px] text-zinc-500 font-mono">v{state.version}</span>
                            )}
                            <CanvasTypeBadge
                                component={state.component}
                                onSwitch={handleTypeSwitch}
                                disabled={autosaveBlocked || isSaving || autosaveStatus === "saving"}
                            />
                        </div>
                    </div>
                </div>
                <div className="flex items-center gap-2">
                    {state.component === "email" && (
                        <div className="relative">
                            <button
                                onClick={() => setSignatureOpen(!signatureOpen)}
                                title="Default email signature"
                                data-testid="canvas-signature-button"
                                className="h-8 px-3 rounded border border-zinc-200 dark:border-white/10 hover:bg-zinc-100 dark:hover:bg-white/5 text-zinc-600 dark:text-zinc-300 text-[11px] font-medium transition-colors flex items-center gap-1.5"
                            >
                                ✎ Sig
                            </button>
                            {signatureOpen && (
                                <div className="absolute right-0 top-full mt-1 z-30 w-80 bg-white dark:bg-[#1e293b] border border-zinc-200 dark:border-white/10 rounded-lg shadow-lg p-3 space-y-2">
                                    <p className="text-[10px] text-zinc-500" data-testid="canvas-signature-source">
                                        Default signature — {signatureSource === "stored" ? "custom (overrides the integration default)" : "from your Outlook sent mail"}
                                    </p>
                                    {/* Rich WYSIWYG editor: styled signatures
                                        (bold/italic/links/colors/rules) are a
                                        supported feature — saved as sanitized
                                        HTML and rendered by the mail sink. */}
                                    <SignatureEditor
                                        value={emailSignature ?? ""}
                                        onChange={(html) => { setEmailSignature(html); setSignatureSource("stored"); }}
                                    />
                                    <div className="flex gap-2 justify-end">
                                        <button
                                            onClick={async () => {
                                                try {
                                                    const { apiClient } = await import("@/lib/api");
                                                    await apiClient.put("/api/canvas/email/signature", { signature: emailSignature ?? "" });
                                                    setSignatureOpen(false);
                                                } catch { /* keep the popover open on failure */ }
                                            }}
                                            data-testid="canvas-signature-save"
                                            className="px-2 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[11px]"
                                        >
                                            Save as default
                                        </button>
                                        <button
                                            onClick={() => { if (emailSignature?.trim()) applySignature(emailSignature, true); setSignatureOpen(false); }}
                                            className="px-2 py-1 rounded border border-zinc-200 dark:border-white/10 text-zinc-600 dark:text-zinc-300 text-[11px]"
                                        >
                                            Insert into email
                                        </button>
                                    </div>
                                </div>
                            )}
                        </div>
                    )}
                    {state.component === "email" && (
                        <button
                            onClick={handleSendEmail}
                            className="h-8 px-3 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-medium transition-colors flex items-center gap-1.5"
                        >
                            <Play className="h-3 w-3" /> Send
                        </button>
                    )}
                    {(hasUnsavedChanges || state.component === 'sheet') && (
                        <button
                            onClick={() => { void flushAutosave({ force: true }); }}
                            disabled={isSaving || autosaveStatus === "saving" || autosaveBlocked}
                            className="flex items-center gap-1.5 px-2 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-medium transition-colors disabled:opacity-50"
                        >
                            {isSaving || autosaveStatus === "saving" ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />}
                            Save Changes
                        </button>
                    )}
                    <button
                        onClick={() => { activePayloadEpochRef.current += 1; setState(null); }}
                        aria-label="Close canvas"
                        data-testid={CANVAS.CLOSE_BUTTON}
                        className="h-8 w-8 flex items-center justify-center rounded-full hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors"
                    >
                        <X className="h-4 w-4 text-zinc-500" />
                    </button>
                </div>
            </div>

            <div
                className="flex-1 overflow-hidden relative"
                // Leaving the editor (e.g. to type in the co-editor chat)
                // must not race the 3s autosave window: the backend plans
                // canvas edits against the durable store, so keystrokes
                // still pending autosave would be invisible to it.
                onBlur={() => { if (hasUnsavedChanges) void flushAutosave(); }}
            >
                <CanvasContent
                    component={state.component}
                    data={hasUnsavedChanges && isTextBodyComponent(state.component)
                        ? (isTextBodyEnvelope(state.data)
                            ? { ...state.data, content: localContentRef.current }
                            : localContentRef.current)
                        : state.data}
                    canvasId={state.id}
                    canvasTitle={state.title}
                    emailMetadata={emailMetadata}
                    setEmailMetadata={(m) => { setEmailMetadata(m); setHasUnsavedChanges(true); scheduleAutosave(); }}
                    emailBody={emailBody}
                    onEmailBodyChange={(v) => { setEmailBody(v); localContentRef.current = v; setHasUnsavedChanges(true); scheduleAutosave(); }}
                    emailAttachments={emailAttachments}
                    sheetData={sheetData}
                    setSheetData={(d) => { setSheetData(d); setHasUnsavedChanges(true); scheduleAutosave(); }}
                    showPreview={showPreview}
                    setShowPreview={setShowPreview}
                    onContentChange={(val) => {
                        localContentRef.current = val;
                        setHasUnsavedChanges(true);
                        scheduleAutosave();
                    }}
                />
            </div>

            <div className="p-2 border-t flex justify-between items-center px-4 bg-zinc-50 dark:bg-slate-900/30">
                {officeExportError && (
                    <div data-testid="canvas-office-export-error" className="text-[10px] text-red-600 dark:text-red-400 px-2">
                        {officeExportError}
                    </div>
                )}
                <div className="flex gap-4">
                    <button className="text-[10px] text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300 flex items-center gap-1 transition-colors">
                        <History className="h-3 w-3" /> History
                    </button>
                    {(state.component === "markdown" || state.component === "document" || state.component.startsWith("office_")) && !trainingSnapshot && (
                        <button
                            onClick={() => setShowPreview(!showPreview)}
                            className={`text-[10px] flex items-center gap-1 transition-colors ${showPreview ? "text-indigo-600 dark:text-indigo-400" : "text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"}`}
                        >
                            <Globe className="h-3 w-3" /> {showPreview ? "Edit Mode" : "Preview Mode"}
                        </button>
                    )}
                    {(state.component === "document" || state.component === "markdown") && !trainingSnapshot && (
                        <button
                            onClick={() => void handleOfficeExport()}
                            disabled={starterPending || exportingOffice || isSaving || autosaveBlocked
                                || autosaveStatus === "saving"}
                            data-testid="canvas-office-export"
                            className="text-[10px] flex items-center gap-1 transition-colors disabled:opacity-50 text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300"
                            title="Download the exact saved canvas as an Office file"
                        >
                            {exportingOffice ? <Loader2 className="h-3 w-3 animate-spin" />
                                : <Download className="h-3 w-3" />}
                            {state.component === "document" ? "Download DOCX"
                                : /^\s*Slide\s+\d+\s*:/mi.test(extractTextBody(state.data) ?? "")
                                    ? "Download PPTX" : "Download DOCX"}
                        </button>
                    )}
                </div>
                {state.id && (
                    autosaveStatus === "saving" ? (
                        <span data-testid="canvas-autosave-status" className="text-[10px] text-zinc-500 flex items-center gap-1 font-medium">
                            <Loader2 className="h-3 w-3 animate-spin" /> Saving…
                        </span>
                     ) : autosaveBlocked ? (
                        <span data-testid="canvas-autosave-status" className="text-[10px] text-amber-600 dark:text-amber-400">
                            Save not confirmed. Check version history before retrying.
                        </span>
                    ) : autosaveStatus === "error" ? (
                        <span
                            data-testid="canvas-autosave-status"
                            className="text-[10px] text-amber-600 dark:text-amber-400 font-medium"
                            title="Auto-save failed. Your edits are kept here — click Save Changes to retry."
                        >
                            ⚠ Auto-save failed
                        </span>
                    ) : autosaveStatus === "pending" ? (
                        <span data-testid="canvas-autosave-status" className="text-[10px] text-zinc-500 flex items-center gap-1 font-medium">
                            Unsaved changes — auto-saving…
                        </span>
                    ) : starterPending || fileBackedOffice ? null : (
                        <span className="text-[10px] text-emerald-600 dark:text-emerald-400 flex items-center gap-1 font-medium">
                            <Check className="h-3 w-3" /> Saved
                        </span>
                    )
                )}
            </div>
        </div>
    );
}

function CanvasIcon({ component }: { component: string }) {
    switch (component) {
        case "code": return <Code className="h-4 w-4 text-blue-500" />;
        case "email": return <Globe className="h-4 w-4 text-emerald-500" />;
        case "sheet": return <Layers className="h-4 w-4 text-amber-500" />;
        case "document": return <FileText className="h-4 w-4 text-indigo-500" />;
        case "snapshot": return <Camera className="h-4 w-4 text-purple-500" />;
        case "browser_view": return <Globe className="h-4 w-4 text-green-500" />;
        case "office_excel": return <Table2 className="h-4 w-4 text-amber-500" />;
        case "office_word": return <FileText className="h-4 w-4 text-blue-500" />;
        case "office_pptx": return <Presentation className="h-4 w-4 text-orange-500" />;
        case "pdf": return <FileText className="h-4 w-4 text-red-500" />;
        default: return <Layers className="h-4 w-4 text-indigo-500" />;
    }
}

function EmptyMiniAppPrompt() {
    const headingId = React.useId();
    return (
        <section
            data-testid="canvas-mini-app-empty"
            aria-labelledby={headingId}
            className="flex h-full max-h-[150px] w-full items-center justify-center overflow-hidden bg-gradient-to-br from-indigo-50 via-white to-sky-50 p-3 dark:from-indigo-950/40 dark:via-slate-950 dark:to-sky-950/40"
        >
            <div className="flex w-full max-w-md items-center gap-3 rounded-xl border border-indigo-100/80 bg-white/90 px-3 py-2.5 shadow-sm dark:border-white/10 dark:bg-slate-900/80">
                <div
                    aria-hidden="true"
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-indigo-100 text-indigo-600 dark:bg-indigo-500/20 dark:text-indigo-300"
                >
                    <Layers className="h-5 w-5" />
                </div>
                <div className="min-w-0">
                    <h3 id={headingId} className="text-sm font-semibold leading-5 text-zinc-900 dark:text-zinc-100">
                        Nothing here yet
                    </h3>
                    <p className="mt-0.5 text-sm leading-5 text-zinc-600 dark:text-zinc-300">
                        Describe a change in Chat, or see Mini-App Harness below.
                    </p>
                </div>
            </div>
        </section>
    );
}

function TrainingSessionDocument({ data }: { data: any }) {
    const view = trainingSessionView(data);
    return (
        <article
            data-testid="canvas-training-session"
            aria-labelledby="training-session-heading"
            className="h-full overflow-auto custom-scrollbar bg-white dark:bg-[#020617]"
        >
            <div className="max-w-3xl mx-auto p-6 space-y-5 text-sm text-zinc-800 dark:text-zinc-200">
                <header className="space-y-1">
                    <h2 id="training-session-heading" className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">
                        Original training plan
                    </h2>
                    <p className="text-[11px] text-zinc-500">
                        Read-only snapshot. Use the Training tab for current evidence, edits to this lesson, and supervisor feedback.
                    </p>
                </header>
                <dl className="grid gap-x-4 gap-y-2 sm:grid-cols-[9rem,1fr]">
                    {view.studentName && (
                        <>
                            <dt className="text-zinc-500">Student</dt>
                            <dd>{view.studentName}</dd>
                        </>
                    )}
                    {view.domain && (
                        <>
                            <dt className="text-zinc-500">Domain</dt>
                            <dd>{view.domain}</dd>
                        </>
                    )}
                    {view.mentor && (
                        <>
                            <dt className="text-zinc-500">Mentor</dt>
                            <dd>{view.mentor}</dd>
                        </>
                    )}
                    {view.objective && (
                        <>
                            <dt className="text-zinc-500">Objective</dt>
                            <dd className="whitespace-pre-wrap">{view.objective}</dd>
                        </>
                    )}
                    <dt className="text-zinc-500">Session ID</dt>
                    <dd className="font-mono text-xs break-all">{view.sessionId}</dd>
                </dl>
                {view.tasks.length > 0 && (
                    <section aria-labelledby="training-session-tasks">
                        <h3 id="training-session-tasks" className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
                            Tasks
                        </h3>
                        <ol aria-label="Tasks" className="mt-2 ml-5 list-decimal space-y-1">
                            {view.tasks.map((task, index) => (
                                <li key={index}>{task}</li>
                            ))}
                        </ol>
                    </section>
                )}
                {view.materials && (
                    <section aria-labelledby="training-session-materials">
                        <h3 id="training-session-materials" className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
                            Materials
                        </h3>
                        <p className="mt-2 whitespace-pre-wrap">{view.materials}</p>
                    </section>
                )}
            </div>
        </article>
    );
}

function resolveChartData(data: any): any[] {
    // Accept: raw array (present flow / DB content), {data: [...]} (WS
    // present message), {content: [...]} (PUT update flow).
    if (Array.isArray(data)) return data;
    if (Array.isArray(data?.content)) return data.content;
    return data?.data || [];
}

function resolveChartTitle(data: any, canvasTitle?: string): string | undefined {
    if (typeof data?.title === "string") return data.title;
    if (typeof data?.content?.title === "string") return data.content.title;
    return canvasTitle || undefined;
}

function CanvasContent({
    component,
    data,
    canvasId,
    canvasTitle,
    emailMetadata,
    setEmailMetadata,
    emailBody,
    onEmailBodyChange,
    emailAttachments,
    sheetData,
    setSheetData,
    showPreview,
    setShowPreview,
    onContentChange
}: {
    component: string;
    data: any;
    canvasId?: string;
    canvasTitle?: string;
    emailMetadata: any;
    setEmailMetadata: (m: any) => void;
    emailBody: string;
    onEmailBodyChange: (v: string) => void;
    emailAttachments: EmailAttachmentRecord[];
    sheetData: any[][];
    setSheetData: (d: any[][]) => void;
    showPreview: boolean;
    setShowPreview: (s: boolean) => void;
    onContentChange: (val: string) => void
}) {
    if (data == null && component !== "sheet" && component !== "form") return <div className="text-zinc-500 p-4">No data to display</div>;

    if (isTrainingSessionSnapshot(component, data)) {
        return <TrainingSessionDocument data={data} />;
    }

    // The renderer must use the same body extraction as the incoming
    // frame/ref path: empty string is a valid body, not a signal to dump the
    // envelope as JSON into the editor.
    const textBody = isTextBodyComponent(component) ? extractTextBody(data) : null;
    const content = textBody !== null
        ? textBody
        : (typeof data === 'string' ? data : (data.content || JSON.stringify(data, null, 2)));

    switch (component) {
        // Real-file co-editing canvases (.xlsx/.docx/.pptx): edits commit to
        // the file on disk via /api/v1/office/sync-update; agent edits arrive
        // as WS canvas:update snapshots that OfficeFileCanvas re-renders from.
        case "office_excel":
        case "office_word":
        case "office_pptx": {
            const filePath = data.file_path || data.office_file || "";
            return (
                <OfficeFileCanvas
                    key={`${canvasId ?? "no-canvas"}:${filePath}`}
                    canvasId={canvasId}
                    data={data}
                    showPreview={showPreview}
                />
            );
        }

        // PDF canvas (real file, same family): local page-map edits commit
        // through /api/canvas/pdf/{id}/pages as audited versions; the viewer
        // re-renders from the new version's streamed bytes.
        case "pdf":
            return <PdfFileCanvas canvasId={canvasId} data={data} />;

        case "line_chart":
            return <LineChartCanvas data={resolveChartData(data)} title={resolveChartTitle(data, canvasTitle)} />;
        case "bar_chart":
            return <BarChartCanvas data={resolveChartData(data)} title={resolveChartTitle(data, canvasTitle)} />;
        case "pie_chart":
            return <PieChartCanvas data={resolveChartData(data)} title={resolveChartTitle(data, canvasTitle)} />;

        case "form": {
            // content may arrive unwrapped (WS present), as {content: {...}}
            // (PUT /api/canvas/{id} stores the body under details.content),
            // or as {schema: ...} — accept all three shapes.
            const payload = data?.content && typeof data.content === "object" && !Array.isArray(data.content)
                ? data.content
                : data;
            const schema = payload?.schema || payload?.form_schema || {};
            const fields = Array.isArray(payload?.fields)
                ? payload.fields
                : Array.isArray(schema?.fields)
                    ? schema.fields
                    : [];
            const formTitle = payload?.title || payload?.form_title || canvasTitle;
            return (
                <div className="h-full overflow-auto custom-scrollbar">
                    <div className="p-4">
                        <InteractiveForm
                            fields={fields}
                            canvasId={canvasId}
                            title={formTitle}
                            onSubmit={async (formData) => {
                                try {
                                    const { apiClient } = await import("@/lib/api");
                                    await apiClient.post("/api/canvas/submit", {
                                        canvas_id: canvasId,
                                        form_data: formData,
                                    });
                                } catch (e) {
                                    console.error("Form submission failed:", e);
                                    throw e;
                                }
                            }}
                        />
                    </div>
                </div>
            );
        }

        case "email":
            return (
                <div className="flex flex-col h-full bg-white dark:bg-[#0F172A]">
                    {(data as any)?.source_message_id && (
                        <div className="px-4 py-2 border-b border-sky-100 dark:border-sky-900/40 bg-sky-50/70 dark:bg-sky-900/10 text-[11px] text-sky-800 dark:text-sky-300" data-testid="email-import-banner">
                            Imported message from <strong>{(data as any)?.imported_from || "unknown sender"}</strong>
                            {" "}to {(data as any)?.imported_to?.join?.(", ") || "unknown recipient"}
                            {((data as any)?.imported_cc?.length || 0) > 0 ? `, cc ${(data as any).imported_cc.join(", ")}` : ""}
                            {" "}— thread reference preserved. This is an editable reply draft; nothing is sent without the Send action.
                        </div>
                    )}
                    <div className="p-4 border-b border-zinc-100 dark:border-white/5 space-y-3 bg-zinc-50/50 dark:bg-black/20">
                        <EmailRecipientField
                            label="To:"
                            value={emailMetadata.to}
                            onChange={(to) => setEmailMetadata({ ...emailMetadata, to })}
                            placeholder="recipient@example.com"
                            testId="canvas-email-to"
                        />
                        <EmailRecipientField
                            label="Cc:"
                            value={emailMetadata.cc}
                            onChange={(cc) => setEmailMetadata({ ...emailMetadata, cc })}
                            placeholder="cc@example.com"
                            testId="canvas-email-cc"
                        />
                        <div className="flex items-center gap-2">
                            <span className="text-[10px] text-zinc-400 w-12 font-bold uppercase tracking-wider">Sub:</span>
                            <input
                                type="text"
                                value={emailMetadata.subject}
                                onChange={(e) => setEmailMetadata({ ...emailMetadata, subject: e.target.value })}
                                className="flex-1 bg-transparent border-none text-zinc-900 dark:text-zinc-200 text-sm font-semibold focus:ring-0 placeholder:text-zinc-300"
                                placeholder="Email Subject"
                            />
                        </div>
                    </div>
                    <EmailAttachmentStrip canvasId={canvasId} attachments={emailAttachments} />
                    {/* WYSIWYG body editor — Outlook-style styling (fonts,
                        sizes, colors, links, lists, alignment) that renders
                        in the outgoing email via the HTML send sink. */}
                    <div className="flex-1 overflow-y-auto">
                        <RichTextEditor
                            value={emailBody}
                            onChange={(html) => onEmailBodyChange(html || "")}
                            testIdPrefix="canvas-email-body"
                            minHeight="320px"
                        />
                    </div>
                </div>
            );

        case "sheet":
            return (
                <div className="h-full overflow-auto bg-white dark:bg-[#020617] p-1 custom-scrollbar">
                    <table className="w-full border-collapse text-[12px] text-zinc-900 dark:text-zinc-300">
                        <thead>
                            <tr>
                                <th className="w-8 border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 text-[10px] text-zinc-400 font-mono">#</th>
                                {sheetData[0]?.map((_, i) => (
                                    <th key={i} className="border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 font-bold uppercase tracking-wider">
                                        {String.fromCharCode(65 + i)}
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody>
                            {sheetData.map((row, rowIndex) => (
                                <tr key={rowIndex}>
                                    <td className="border border-zinc-100 dark:border-white/10 bg-zinc-50 dark:bg-white/5 p-1 text-center text-[10px] text-zinc-400 font-mono italic">
                                        {rowIndex + 1}
                                    </td>
                                    {row.map((cell, cellIndex) => (
                                        <td
                                            key={cellIndex}
                                            className="border border-zinc-100 dark:border-white/10 p-1 min-w-[80px] hover:bg-zinc-50 dark:hover:bg-black/5 dark:hover:bg-black/5 dark:bg-white/5 focus-within:bg-indigo-500/10 focus-within:border-indigo-500/50 transition-colors"
                                        >
                                            <input
                                                type="text"
                                                value={cell}
                                                onChange={(e) => {
                                                    const newData = [...sheetData];
                                                    const updatedRow = [...newData[rowIndex]];
                                                    updatedRow[cellIndex] = e.target.value;
                                                    newData[rowIndex] = updatedRow;
                                                    setSheetData(newData);
                                                }}
                                                className="w-full bg-transparent border-none p-0 focus:ring-0 outline-none"
                                            />
                                        </td>
                                    ))}
                                </tr>
                            ))}
                            {/* Add Row Button */}
                            <tr>
                                <td
                                    colSpan={sheetData[0]?.length + 1}
                                    className="p-1 border border-zinc-100 dark:border-white/5 text-center"
                                >
                                    <button
                                        onClick={() => setSheetData([...sheetData, Array(sheetData[0]?.length || 3).fill("")])}
                                        className="text-[10px] text-zinc-400 hover:text-indigo-600 uppercase font-bold tracking-widest transition-colors py-1 w-full"
                                    >
                                        + Add New Row
                                    </button>
                                </td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            );

        case "markdown":
        case "document":
        case "code":
            if (showPreview && (component === "markdown" || component === "document")) {
                const htmlContent = renderMarkdownSafe(content);
                return (
                    <div className="p-8 prose dark:prose-invert max-w-none text-sm leading-relaxed overflow-auto h-full custom-scrollbar bg-zinc-50/10 dark:bg-white/[0.02]">
                        <div className="rte-surface" dangerouslySetInnerHTML={{ __html: htmlContent }} />
                    </div>
                );
            }
            return (
                <Editor
                    height="100%"
                    defaultLanguage={component === "code" ? "javascript" : "markdown"}
                    theme="vs-dark"
                    value={content}
                    onChange={(val) => onContentChange(val || "")}
                    options={{
                        minimap: { enabled: false },
                        scrollBeyondLastLine: false,
                        fontSize: 13,
                        lineNumbers: "on",
                        roundedSelection: false,
                        readOnly: false,
                        cursorStyle: "line",
                        automaticLayout: true
                    }}
                />
            );

        case "snapshot":
            return (
                <div className="space-y-4 p-4 overflow-auto h-full custom-scrollbar">
                    <div className="flex flex-wrap gap-2 mb-4">
                        {data.timestamp && (
                            <span className="px-2 py-1 rounded-md bg-zinc-100 dark:bg-zinc-800 text-[10px] text-zinc-500 border border-zinc-200 dark:border-zinc-700">
                                Captured: {new Date(data.timestamp).toLocaleTimeString()}
                            </span>
                        )}
                        {data.source && (
                            <span className="px-2 py-1 rounded-md bg-blue-50 dark:bg-blue-900/20 text-[10px] text-blue-600 dark:text-blue-400 border border-blue-200 dark:border-blue-900/50">
                                Source: {data.source}
                            </span>
                        )}
                    </div>
                    <div className="border border-zinc-200 dark:border-zinc-800 rounded-lg overflow-hidden bg-white/40 dark:bg-gray-900/40">
                        <div className="p-2 border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900/50 flex justify-between items-center">
                            <span className="text-[10px] font-medium text-zinc-500 uppercase tracking-wider">State Tree</span>
                        </div>
                        <pre className="p-4 text-[11px] overflow-auto max-h-[400px] bg-zinc-50/50 dark:bg-transparent font-mono text-zinc-600 dark:text-zinc-400">
                            {JSON.stringify(data.state || data, null, 2)}
                        </pre>
                    </div>
                </div>
            );

        case "browser_view":
            return (
                <div className="space-y-4 p-4 overflow-auto h-full custom-scrollbar">
                    <div className="flex items-center gap-2 p-2 bg-zinc-100 dark:bg-zinc-800/50 rounded-lg border border-zinc-200 dark:border-zinc-700 text-xs">
                        <Globe className="h-3 w-3 text-zinc-500" />
                        <span className="truncate flex-1 text-zinc-500 italic">{data.url || "about:blank"}</span>
                    </div>
                    {data.screenshot ? (
                        <div className="border border-zinc-200 dark:border-zinc-700 rounded-lg overflow-hidden shadow-sm relative group bg-zinc-900">
                            <Image
                                src={data.screenshot.startsWith('data:') ? data.screenshot : `data:image/png;base64,${data.screenshot}`}
                                alt="Browser Snapshot"
                                width={1920}
                                height={1080}
                                sizes="100vw"
                                unoptimized
                                className="w-full h-auto cursor-zoom-in"
                            />
                        </div>
                    ) : (
                        <div className="h-[300px] border border-dashed border-zinc-300 dark:border-zinc-700 rounded-lg flex flex-col items-center justify-center text-zinc-400">
                            <Globe className="h-8 w-8 mb-2 opacity-20" />
                            <p className="text-xs">Connecting to remote browser...</p>
                        </div>
                    )}
                </div>
            );

        default:
            if (isEmptyMiniAppBlueprint(component, data)) {
                return <EmptyMiniAppPrompt />;
            }
            return (
                <div className="p-6 border rounded-xl border-dashed border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900/20 flex flex-col items-center justify-center text-center m-4">
                    <Layers className="h-10 w-10 text-zinc-300 mb-4" />
                    <p className="text-sm font-medium mb-1 dark:text-zinc-200">Custom Component: {component}</p>
                    <p className="text-xs text-zinc-500 mb-4">Rendering raw data payload</p>
                    <pre className="text-[10px] text-left overflow-auto bg-zinc-100 dark:bg-zinc-800 p-4 rounded-lg w-full max-h-[300px] text-zinc-600 dark:text-zinc-300">
                        {JSON.stringify(data, null, 2)}
                    </pre>
                </div>
            );
    }
}

