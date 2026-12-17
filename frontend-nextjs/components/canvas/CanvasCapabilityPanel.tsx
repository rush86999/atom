"use client";

/**
 * CanvasCapabilityPanel — the user-facing boundary for a canvas's declared
 * capabilities. It does not decide what is allowed: it renders the server's
 * effective-operation intersection and the structured receipts returned by
 * the adapters (selection rows, deterministic totals, certified assessments,
 * edit readback, export artifact identity).
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ChevronDown, ChevronRight, Download, Loader2, Play, Plus, Save, ShieldCheck, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api";

interface CapabilityState {
    manifest: Record<string, any>;
    operations: { effective?: string[]; declared?: string[]; adapter?: string[]; resource?: string[] };
    revision?: number;
    policy_revision?: string;
    dataset?: { columns?: string[]; row_count?: number; source?: Record<string, any> };
}

const DEFAULT_MANIFEST: Record<string, any> = {
    schema_version: 1,
    base_component: "table",
    operations: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
    data_binding: { subject_field: "", measure_field: "", status_field: "" },
    editable_fields: [],
    teaching_binding: { agent_id: "", scope_id: "" },
    decision_options: [],
    task_policy: "",
    outputs: ["xlsx"],
    required_approvals: [],
};

function authoritativeStateFrom(data: any) {
    const payload = data?.result && typeof data.result === "object" ? data.result : data;
    const revision = data?.revision ?? payload?.revision;
    const sourceVersion = data?.source_version
        ?? payload?.source?.source_version
        ?? payload?.input_receipt?.source?.source_version;
    return {
        revision,
        sourceVersion,
        hasSource: sourceVersion !== undefined && sourceVersion !== null && String(sourceVersion) !== "",
    };
}

function withAuthoritativeState(previous: CapabilityState, data: any): CapabilityState {
    const { revision, sourceVersion } = authoritativeStateFrom(data);
    if (revision == null && !sourceVersion) return previous;
    return {
        ...previous,
        ...(revision != null ? { revision } : {}),
        ...(sourceVersion
            ? {
                dataset: {
                    ...(previous.dataset || {}),
                    source: { ...(previous.dataset?.source || {}), source_version: sourceVersion },
                },
            }
            : {}),
    };
}

const EXPORT_STALE_CODES = new Set(["stale_revision", "stale_source", "stale_manifest", "concurrent_edit"]);
const EXPORT_STALE_GUIDANCE =
    "The data or rules changed since this screen was reviewed. Reload, check the updated data and rules, then click Export again.";

function isNonNegativeInteger(value: any): value is number {
    return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function exportEvidence(state: CapabilityState | null) {
    const manifestRevision = state?.manifest?.manifest_revision;
    const sourceVersion = state?.dataset?.source?.source_version;
    const manifestBound = manifestRevision !== undefined
        && manifestRevision !== null
        && String(manifestRevision).trim() !== "";
    const sourceBound = sourceVersion !== undefined
        && sourceVersion !== null
        && String(sourceVersion).trim() !== "";
    return {
        ready: isNonNegativeInteger(state?.revision) && manifestBound && sourceBound,
        expectedRevision: state?.revision,
        manifestRevision,
        sourceVersion,
    };
}

function staleExportError(error: any): boolean {
    const code = String(
        error?.response?.data?.error?.code
        ?? error?.response?.data?.code
        ?? error?.response?.data?.error_code
        ?? error?.data?.error?.code
        ?? error?.data?.code
        ?? error?.data?.error_code
        ?? error?.code
        ?? "",
    ).trim();
    return EXPORT_STALE_CODES.has(code);
}

type GuidedCondition = { field: string; op: string; value: string };
type GuidedRule = { decision: string; when: GuidedCondition[]; basis: string };

const GUIDED_OPS = [
    ["eq", "is"],
    ["ne", "is not"],
    ["gt", "is greater than"],
    ["gte", "is at least"],
    ["lt", "is less than"],
    ["lte", "is at most"],
    ["in", "is one of"],
    ["contains", "contains"],
    ["blank", "is blank"],
    ["not_blank", "is not blank"],
] as const;

function generatedPolicyFromRules(rules: GuidedRule[]): string {
    const opLabels = Object.fromEntries(GUIDED_OPS) as Record<string, string>;
    return rules.map((rule, index) => {
        const conditions = rule.when.map((condition) => {
            const suffix = condition.op === "blank" || condition.op === "not_blank"
                ? ""
                : ` ${condition.value}`;
            return `${condition.field} ${opLabels[condition.op] || condition.op}${suffix}`;
        }).join(" and ");
        return `Rule ${index + 1}: ${rule.decision} when ${conditions}.`;
    }).join(" ");
}

function guidedPolicyFromManifest(manifest: Record<string, any> | undefined, rules: GuidedRule[]) {
    const savedPolicy = String(manifest?.task_policy || "");
    const generatedPolicy = generatedPolicyFromRules(rules);
    const automatic = !savedPolicy.trim() || savedPolicy.trim() === generatedPolicy;
    return {
        text: automatic ? generatedPolicy : savedPolicy,
        automatic,
    };
}

function advancedManifestWithPolicy(
    manifest: Record<string, any>,
    savedManifest: Record<string, any> | undefined,
): Record<string, any> {
    if (String(manifest?.assessment_mode || "").toLowerCase() !== "deterministic") return manifest;
    const submittedPolicy = typeof manifest?.task_policy === "string" ? manifest.task_policy : "";
    const generatedPolicy = generatedPolicyFromRules(guidedStateFromManifest(manifest).rules);
    if (!generatedPolicy) return manifest;
    if (!submittedPolicy.trim()) return { ...manifest, task_policy: generatedPolicy };

    const savedPolicy = String(savedManifest?.task_policy || "");
    const savedDeterministic = String(savedManifest?.assessment_mode || "").toLowerCase() === "deterministic";
    const generatedSavedPolicy = generatedPolicyFromRules(guidedStateFromManifest(savedManifest).rules);
    const savedPolicyWasGenerated = savedDeterministic && savedPolicy.trim() === generatedSavedPolicy;
    if (savedPolicyWasGenerated && submittedPolicy === savedPolicy) {
        return { ...manifest, task_policy: generatedPolicy };
    }
    return manifest;
}

function labelsFromText(value: string): string[] {
    const labels = value
        .split(/[\n,]+/)
        .map((item) => item.trim().toUpperCase())
        .filter(Boolean);
    return Array.from(new Set(labels));
}

function clarificationAnswerPlan(requirements: any[], subjectSource: any[] = requirements) {
    const subjectCounts: Record<string, number> = {};
    subjectSource.forEach((item) => {
        const subject = String(item?.subject ?? "");
        subjectCounts[subject] = (subjectCounts[subject] || 0) + 1;
    });
    return requirements.map((item, index) => {
        const rawRequirementId = item?.requirement_id;
        const requirementId = rawRequirementId !== undefined
            && rawRequirementId !== null
            && String(rawRequirementId).trim() !== ""
            ? rawRequirementId
            : null;
        const subject = String(item?.subject ?? "");
        const requirement = String(item?.requirement ?? "");
        const duplicateSubject = subjectCounts[subject] > 1;
        return {
            item,
            key: requirementId !== null ? `requirement:${String(requirementId)}` : `subject:${subject}:${index}`,
            requirementId,
            subject,
            duplicateSubject,
            label: duplicateSubject || !subject
                ? `Clarification answer ${subject || "requirement"}${requirement ? `: ${requirement}` : ""}`
                : `Clarification answer ${subject}`,
            testId: requirementId !== null
                ? `capability-clarification-${String(requirementId)}`
                : duplicateSubject || !subject
                    ? `capability-clarification-${index}`
                    : `capability-clarification-${subject}`,
        };
    });
}

function approvalConfirmed(data: any, canvasId: string, executionId: string, draft: any): boolean {
    const authorization = data?.authorization;
    const draftDigest = draft?.authorization?.binding?.assessment_content_sha256;
    const confirmedDigest = authorization?.binding?.assessment_content_sha256;
    return data?.success === true
        && String(data?.canvas_id ?? "") === String(canvasId)
        && authorization?.state === "authorized"
        && String(authorization?.binding?.execution_id ?? "") === String(executionId)
        && (draftDigest === undefined
            || draftDigest === null
            || String(draftDigest).trim() === ""
            || String(confirmedDigest ?? "") === String(draftDigest));
}

type AssessmentProvenance = {
    execution_id?: string;
    route?: {
        served_model?: string;
        served_provider?: string;
    };
    qualification?: {
        qualified?: boolean;
        revoked?: boolean;
        status?: string;
    };
};

function AssessmentNote({ result }: { result?: AssessmentProvenance | null }) {
    if (!result) return null;
    if (result.qualification?.status === "deterministic_rules") {
        return (
            <p className="text-xs text-muted-foreground" data-testid="capability-assessment-note">
                Guided rules evaluated these rows.
            </p>
        );
    }
    const model = typeof result.route?.served_model === "string" ? result.route.served_model.trim() : "";
    const provider = typeof result.route?.served_provider === "string" ? result.route.served_provider.trim() : "";
    const unverified = result.qualification?.qualified === false || result.qualification?.revoked === true;
    if (!model && !provider && !unverified) return null;
    return (
        <div className="mt-1 space-y-1 text-xs text-muted-foreground" data-testid="capability-assessment-note">
            {model || provider ? (
                <p className="break-words">
                    {model ? `Model: ${model}` : null}
                    {model && provider ? " · " : null}
                    {provider ? `Provider: ${provider}` : null}
                </p>
            ) : null}
            {unverified ? (
                <p className="text-amber-800 dark:text-amber-200 font-medium">
                    This model has not been verified for this assessment. Check the evidence and any thresholds. Approval applies only to this result.
                </p>
            ) : null}
        </div>
    );
}

type PersistedAuthorization = {
    executionId: string;
    digest: string;
    approvedBy?: string;
    approvedAt?: string;
    provenance?: AssessmentProvenance;
};

const RELOAD_DECISIONS_GUIDANCE =
    "Reload the canvas and verify the latest approval before using decisions.";

function authorizedBindingFromCapability(data: any, canvasId: string): PersistedAuthorization | null {
    if (data?.success !== true) return null;
    if (String(data?.canvas_id ?? "") !== String(canvasId)) return null;
    const authorization = data?.authorization;
    if (authorization?.state !== "authorized") return null;
    const executionId = String(authorization?.binding?.execution_id ?? "").trim();
    const digest = String(authorization?.binding?.assessment_content_sha256 ?? "").trim();
    if (!executionId || !digest) return null;
    const assessmentProvenance = data?.assessment_provenance;
    const provenance = assessmentProvenance?.execution_id === executionId ? assessmentProvenance : undefined;
    return {
        executionId,
        digest,
        approvedBy: authorization?.approval?.approved_by ?? undefined,
        approvedAt: authorization?.approval?.approved_at ?? undefined,
        ...(provenance ? { provenance } : {}),
    };
}

function authorizedBindingFromResult(result: any): PersistedAuthorization | null {
    if (result?.authorized !== true) return null;
    const executionId = String(result?.execution_id ?? "").trim();
    const digest = String(result?.authorization?.binding?.assessment_content_sha256 ?? "").trim();
    if (!executionId || !digest) return null;
    return { executionId, digest };
}

function decisionsConfirmed(data: any, canvasId: string, expected: PersistedAuthorization): boolean {
    if (data?.success !== true) return false;
    if (String(data?.canvas_id ?? "") !== String(canvasId)) return false;
    if (String(data?.execution_id ?? "").trim() !== expected.executionId) return false;
    if (String(data?.assessment_content_sha256 ?? "").trim() !== expected.digest) return false;
    const authorization = data?.authorization;
    if (authorization?.state !== "authorized") return false;
    if (String(authorization?.binding?.execution_id ?? "").trim() !== expected.executionId) return false;
    if (String(authorization?.binding?.assessment_content_sha256 ?? "").trim() !== expected.digest) return false;
    const decisions = data?.decisions;
    return !!decisions && typeof decisions === "object" && !Array.isArray(decisions);
}

function unresolvedDecisionSubjects(assessments: any): string[] {
    if (!Array.isArray(assessments)) return [];
    const subjects = new Set<string>();
    assessments.forEach((assessment: any) => {
        const requirements = assessment?.unresolved_requirements;
        const unresolved = Array.isArray(requirements)
            ? requirements.length > 0
            : Boolean(requirements);
        const subject = String(assessment?.subject_id ?? "").trim();
        if (unresolved && subject) subjects.add(subject);
    });
    return Array.from(subjects);
}

function guidedStateFromManifest(manifest: Record<string, any> | undefined) {
    const source = manifest || {};
    const binding = source.data_binding || {};
    const decisions = Array.isArray(source.decision_options)
        ? source.decision_options.map((item: any) => String(item).trim().toUpperCase()).filter(Boolean)
        : [];
    const rules: GuidedRule[] = Array.isArray(source.decision_rules)
        ? source.decision_rules.map((rule: any) => ({
            decision: String(rule?.decision || decisions[0] || "REVIEW").toUpperCase(),
            basis: String(rule?.basis || ""),
            when: Array.isArray(rule?.when)
                ? rule.when.map((condition: any) => ({
                    field: String(condition?.field || ""),
                    op: String(condition?.op || "eq").toLowerCase(),
                    value: Array.isArray(condition?.value)
                        ? condition.value.join(", ")
                        : condition?.value == null
                            ? ""
                            : String(condition.value),
                }))
                : [],
        }))
        : [];
    return {
        mode: String(source.assessment_mode || "model").toLowerCase(),
        decisionsText: decisions.length ? decisions.join(", ") : "APPROVE, REVIEW, DENY",
        binding: {
            subject_field: String(binding.subject_field || ""),
            measure_field: String(binding.measure_field || ""),
            status_field: String(binding.status_field || ""),
            currency_field: String(binding.currency_field || ""),
        },
        rules,
    };
}

function AssessmentEvidence({ assessment }: { assessment: any }) {
    const toTextList = (value: any): string[] => Array.isArray(value)
        ? value.filter((item): item is string => typeof item === "string" && item.trim() !== "")
        : [];

    const allRefs = Array.isArray(assessment?.evidence_refs)
        ? assessment.evidence_refs
        : Array.isArray(assessment?.evidence)
            ? assessment.evidence
            : [];

    const refs: { rowRef: string; evidenceId: string; values: string[] }[] = [];
    for (const ref of allRefs) {
        if (!ref || typeof ref !== "object" || Array.isArray(ref)) continue;
        const rowRef = typeof ref.row_ref === "string" ? ref.row_ref.trim() : "";
        const evidenceId = typeof ref.evidence_id === "string" && ref.evidence_id.trim() ? ref.evidence_id : "";
        const values = toTextList(ref.values);
        if (rowRef || evidenceId || values.length > 0) {
            refs.push({ rowRef, evidenceId, values });
        }
    }

    const basis = toTextList(assessment?.basis);
    const unresolved = toTextList(assessment?.unresolved_requirements);
    const filteredBasis = basis.filter((item) => !unresolved.includes(item));
    const summaryRowRefs = refs.map((ref) => ref.rowRef).filter((rowRef) => rowRef.length > 0);

    return (
        <details className="w-full max-w-full [overflow-wrap:anywhere]">
            <summary
                className="cursor-pointer"
                aria-label={`Review evidence for ${assessment?.subject_id}`}
            >
                Why?
                {summaryRowRefs.length > 0 ? ` — ${summaryRowRefs.join(", ")}` : ""}
            </summary>
            <div className="mt-1 space-y-1">
                {filteredBasis.length > 0 && (
                    <div>
                        <div className="font-medium">Decision basis</div>
                        <ul className="list-disc pl-4">
                            {filteredBasis.map((item, index) => <li key={index}>{item}</li>)}
                        </ul>
                    </div>
                )}
                {unresolved.length > 0 && (
                    <div>
                        <div className="font-medium">Still needed</div>
                        <ul className="list-disc pl-4">
                            {unresolved.map((item, index) => <li key={index}>{item}</li>)}
                        </ul>
                    </div>
                )}
                {refs.length === 0 ? (
                    <div>No evidence recorded</div>
                ) : (
                    <ul className="space-y-1">
                        {refs.map((ref, index) => (
                            <li key={index}>
                                {ref.rowRef && <div className="font-medium">{ref.rowRef}</div>}
                                {ref.evidenceId && <div>Evidence ID: {ref.evidenceId}</div>}
                                {ref.values.length > 0 && (
                                    <ul className="list-disc pl-4">
                                        {ref.values.map((value, valueIndex) => <li key={valueIndex}>{value}</li>)}
                                    </ul>
                                )}
                            </li>
                        ))}
                    </ul>
                )}
            </div>
        </details>
    );
}

export function CanvasCapabilityPanel({
    canvasId,
    initial,
    onChanged,
}: {
    canvasId: string;
    initial?: CapabilityState | null;
    onChanged?: () => void;
}) {
    const [state, setState] = useState<CapabilityState | null>(initial || null);
    const [open, setOpen] = useState(false);
    const [manifestText, setManifestText] = useState(
        JSON.stringify(initial?.manifest || DEFAULT_MANIFEST, null, 2),
    );
    const initialGuided = guidedStateFromManifest(initial?.manifest || DEFAULT_MANIFEST);
    const initialGuidedPolicy = guidedPolicyFromManifest(initial?.manifest || DEFAULT_MANIFEST, initialGuided.rules);
    const [guidedMode, setGuidedMode] = useState(initialGuided.mode);
    const [guidedDecisions, setGuidedDecisions] = useState(initialGuided.decisionsText);
    const [guidedBinding, setGuidedBinding] = useState(initialGuided.binding);
    const [guidedPolicy, setGuidedPolicy] = useState(initialGuidedPolicy.text);
    const [guidedPolicyAuto, setGuidedPolicyAuto] = useState(initialGuidedPolicy.automatic);
    const [guidedEditable, setGuidedEditable] = useState<string[]>(
        Array.isArray(initial?.manifest?.editable_fields) ? initial.manifest.editable_fields : [],
    );
    const [guidedRules, setGuidedRules] = useState<GuidedRule[]>(initialGuided.rules);
    const [ask, setAsk] = useState("");
    const [artifactKind, setArtifactKind] = useState("");
    const [result, setResult] = useState<any>(null);
    const [error, setError] = useState<string | null>(null);
    const [guidedError, setGuidedError] = useState<{
        message: string;
        ruleIndex: number;
        conditionIndex: number;
        control: "field" | "op" | "value";
        id: string;
        guidedRules: GuidedRule[];
        canvasId: string;
    } | null>(null);
    const guidedErrorId = React.useId();
    const [busy, setBusy] = useState<string | null>(null);
    const [editRow, setEditRow] = useState("");
    const [editColumn, setEditColumn] = useState("");
    const [editValue, setEditValue] = useState("");
    const [clarificationAnswers, setClarificationAnswers] = useState<Record<string, string>>({});
    const [clarificationNotice, setClarificationNotice] = useState<string | null>(null);
    const [deriveAnswers, setDeriveAnswers] = useState<Record<string, string>>({});
    const [decisions, setDecisions] = useState<Record<string, string> | null>(null);
    const [reopened, setReopened] = useState<PersistedAuthorization | null>(null);
    const [decisionOutstanding, setDecisionOutstanding] = useState<string[]>([]);
    const [exportStale, setExportStale] = useState(false);
    const fileRef = useRef<HTMLInputElement | null>(null);
    const activeCanvasRef = useRef(canvasId);
    const lastCanvasRef = useRef(canvasId);
    const workVersionRef = useRef(0);
    const requestSeqRef = useRef(0);
    const decisionsSeqRef = useRef(0);
    activeCanvasRef.current = canvasId;

    const guidedControlRefs = useRef<Record<string, HTMLInputElement | HTMLSelectElement | null>>({});
    const activeGuidedError = guidedError && guidedError.guidedRules === guidedRules && guidedError.canvasId === canvasId ? guidedError : null;
    const guidedErrorFor = (ruleIndex: number, conditionIndex: number) => (
        activeGuidedError && activeGuidedError.ruleIndex === ruleIndex && activeGuidedError.conditionIndex === conditionIndex
            ? activeGuidedError
            : null
    );
    const registerGuidedControl = (ruleIndex: number, conditionIndex: number, control: "field" | "op" | "value") => (
        element: HTMLInputElement | HTMLSelectElement | null
    ) => {
        guidedControlRefs.current[`${ruleIndex}:${conditionIndex}:${control}`] = element;
    };
    useEffect(() => {
        if (guidedError && (guidedError.guidedRules !== guidedRules || guidedError.canvasId !== canvasId)) {
            setGuidedError(null);
        }
    }, [guidedError, guidedRules, canvasId]);

    const effective = useMemo(() => new Set(state?.operations?.effective || []), [state]);
    const generatedPolicy = useMemo(() => generatedPolicyFromRules(guidedRules), [guidedRules]);

    const applyFetchedState = useCallback((data: any, canvasAtStart: string) => {
        setState(data);
        setManifestText(JSON.stringify(data.manifest || DEFAULT_MANIFEST, null, 2));
        const guided = guidedStateFromManifest(data.manifest || DEFAULT_MANIFEST);
        const policy = guidedPolicyFromManifest(data.manifest || DEFAULT_MANIFEST, guided.rules);
        setGuidedMode(guided.mode);
        setGuidedDecisions(guided.decisionsText);
        setGuidedBinding(guided.binding);
        setGuidedPolicy(policy.text);
        setGuidedPolicyAuto(policy.automatic);
        setGuidedEditable(Array.isArray(data.manifest?.editable_fields) ? data.manifest.editable_fields : []);
        setGuidedRules(guided.rules);
        setResult(null);
        setDecisions(null);
        setDecisionOutstanding([]);
        setReopened(authorizedBindingFromCapability(data, canvasAtStart));
    }, []);

    useEffect(() => {
        if (guidedPolicyAuto) setGuidedPolicy(generatedPolicy);
    }, [generatedPolicy, guidedPolicyAuto]);

    useEffect(() => {
        const canvasAtStart = canvasId;
        const workAtStart = workVersionRef.current;
        const canvasChanged = lastCanvasRef.current !== canvasId;
        lastCanvasRef.current = canvasId;
        activeCanvasRef.current = canvasId;
        if (canvasChanged) {
            decisionsSeqRef.current += 1;
            requestSeqRef.current += 1;
            setState(null);
            setManifestText(JSON.stringify(DEFAULT_MANIFEST, null, 2));
            const guided = guidedStateFromManifest(DEFAULT_MANIFEST);
            const policy = guidedPolicyFromManifest(DEFAULT_MANIFEST, guided.rules);
            setGuidedMode(guided.mode);
            setGuidedDecisions(guided.decisionsText);
            setGuidedBinding(guided.binding);
            setGuidedPolicy(policy.text);
            setGuidedPolicyAuto(policy.automatic);
            setGuidedEditable([]);
            setGuidedRules(guided.rules);
            setResult(null);
            setError(null);
            setBusy(null);
            setAsk("");
            setArtifactKind("");
            setEditRow("");
            setEditColumn("");
            setEditValue("");
            setClarificationAnswers({});
            setClarificationNotice(null);
            setDeriveAnswers({});
            setDecisions(null);
            setDecisionOutstanding([]);
            setReopened(null);
            setExportStale(false);
        }
        let cancelled = false;
        (async () => {
            try {
                const res = await apiClient.get(`/api/canvas/${canvasId}/capability`);
                if (cancelled || activeCanvasRef.current !== canvasAtStart) return;
                if (res.data?.success === false) return;
                if (workVersionRef.current !== workAtStart) return;
                applyFetchedState(res.data, canvasAtStart);
            } catch {
                // Not a capability canvas yet — the Enable action stays available.
            }
        })();
        return () => { cancelled = true; };
    }, [applyFetchedState, canvasId]);

    const call = useCallback(async (path: string, body?: any, method: "get" | "post" | "put" = "post") => {
        const canvasAtStart = canvasId;
        const requestId = ++requestSeqRef.current;
        workVersionRef.current += 1;
        setBusy(path);
        setError(null);
        setResult(null);
        setReopened(null);
        setDecisionOutstanding([]);
        try {
            const res = method === "get"
                ? await apiClient.get(path)
                : method === "put"
                    ? await apiClient.put(path, body)
                    : await apiClient.post(path, body);
            if (canvasAtStart !== activeCanvasRef.current || requestId !== requestSeqRef.current) return null;
            if (res.data?.success === false) {
                setResult(res.data);
                const refusal = new Error(res.data?.error?.message || "Operation refused") as Error & { code?: string };
                refusal.code = String(
                    res.data?.error?.code
                    ?? res.data?.error_code
                    ?? res.data?.code
                    ?? "",
                ).trim() || undefined;
                throw refusal;
            }
            setResult(res.data);
            if (String(path).includes("/capability/export")) setExportStale(false);
            if (String(path).includes("/capability/assess") && !String(path).includes("/clarify")) {
                setClarificationAnswers({});
                setClarificationNotice(null);
                setDecisions(null);
            }
            if (res.data?.revision != null) {
                setState((prev) => prev ? {
                    ...prev,
                    revision: res.data.revision,
                    ...(res.data.source_version ? {
                        dataset: {
                            ...(prev.dataset || {}),
                            source: { ...(prev.dataset?.source || {}), source_version: res.data.source_version },
                        },
                    } : {}),
                } : prev);
            }
            return res.data;
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current || requestId !== requestSeqRef.current) return null;
            const msg = e?.response?.data?.error?.message || e?.response?.data?.detail || e?.message || "Operation failed";
            if (String(path).includes("/capability/export") && staleExportError(e)) {
                setExportStale(true);
                setError(`${msg} ${EXPORT_STALE_GUIDANCE}`);
            } else {
                if (String(path).includes("/capability/export")) setExportStale(false);
                setError(msg);
            }
            return null;
        } finally {
            if (canvasAtStart === activeCanvasRef.current && requestId === requestSeqRef.current) setBusy(null);
        }
    }, [canvasId]);

    const refresh = useCallback(async () => {
        const data = await call(`/api/canvas/${canvasId}/capability`, undefined, "get");
        if (data) {
            setState(data);
            setManifestText(JSON.stringify(data.manifest || DEFAULT_MANIFEST, null, 2));
            setExportStale(false);
            onChanged?.();
        }
    }, [call, canvasId, onChanged]);

    const reloadForExport = useCallback(async () => {
        const canvasAtStart = canvasId;
        const data = await call(`/api/canvas/${canvasId}/capability`, undefined, "get");
        if (!data || canvasAtStart !== activeCanvasRef.current) return;
        applyFetchedState(data, canvasAtStart);
        setExportStale(false);
        onChanged?.();
    }, [applyFetchedState, call, canvasId, onChanged]);

    const saveManifest = async (manifest?: any, mappingsOnly = false) => {
        let parsed = manifest;
        const fromAdvancedJson = manifest === undefined;
        if (fromAdvancedJson) {
            try { parsed = JSON.parse(manifestText); } catch { setError("Manifest is not valid JSON"); return; }
            parsed = advancedManifestWithPolicy(parsed, state?.manifest);
        }
        const data = await call(`/api/canvas/${canvasId}/capability/manifest`, { manifest: parsed }, "put");
        if (data) {
            setManifestText(JSON.stringify(data.manifest, null, 2));
            setState((prev) => ({ ...(prev || {}), manifest: data.manifest, operations: data.operations || prev?.operations, revision: data.revision, policy_revision: data.policy_revision }));
            if (!mappingsOnly) {
                const guided = guidedStateFromManifest(data.manifest);
                const policy = guidedPolicyFromManifest(data.manifest, guided.rules);
                setGuidedMode(guided.mode);
                setGuidedDecisions(guided.decisionsText);
                setGuidedBinding(guided.binding);
                setGuidedPolicy(policy.text);
                setGuidedPolicyAuto(policy.automatic);
                setGuidedEditable(Array.isArray(data.manifest?.editable_fields) ? data.manifest.editable_fields : []);
                setGuidedRules(guided.rules);
            }
            onChanged?.();
        }
        return data;
    };

    const saveColumnMappings = async () => {
        if (!hasManifest || busy || !state?.manifest) return;
        let currentManifest: any;
        try {
            currentManifest = JSON.parse(manifestText);
        } catch {
            setError("Manifest is not valid JSON");
            return;
        }
        if (JSON.stringify(currentManifest) !== JSON.stringify(state.manifest)) {
            setError("Cannot save column mappings with unsaved advanced JSON changes");
            return;
        }
        await saveManifest({
            ...state.manifest,
            data_binding: {
                ...(state.manifest.data_binding || {}),
                ...guidedBinding,
            },
        }, true);
    };

    const addGuidedRule = () => {
        const labels = labelsFromText(guidedDecisions);
        const decision = labels.find((item) => item !== "REVIEW") || labels[0] || "APPROVE";
        const field = (state?.dataset?.columns || [])[0] || state?.manifest?.data_binding?.subject_field || "";
        setGuidedRules((current) => [...current, {
            decision,
            basis: "",
            when: [{ field, op: "eq", value: "" }],
        }]);
    };

    const updateGuidedRule = (index: number, patch: Partial<GuidedRule>) => {
        setGuidedRules((current) => current.map((rule, i) => i === index ? { ...rule, ...patch } : rule));
    };

    const updateGuidedCondition = (ruleIndex: number, conditionIndex: number, patch: Partial<GuidedCondition>) => {
        setGuidedRules((current) => current.map((rule, i) => {
            if (i !== ruleIndex) return rule;
            return {
                ...rule,
                when: rule.when.map((condition, j) => j === conditionIndex ? { ...condition, ...patch } : condition),
            };
        }));
    };

    const removeGuidedCondition = (ruleIndex: number, conditionIndex: number) => {
        setGuidedRules((current) => current.map((rule, i) => {
            if (i !== ruleIndex) return rule;
            return { ...rule, when: rule.when.filter((_, j) => j !== conditionIndex) };
        }));
    };

    const addGuidedCondition = (ruleIndex: number) => {
        const field = (state?.dataset?.columns || [])[0] || state?.manifest?.data_binding?.subject_field || "";
        setGuidedRules((current) => current.map((rule, i) => i === ruleIndex
            ? { ...rule, when: [...rule.when, { field, op: "eq", value: "" }] }
            : rule));
    };

    const saveGuidedRules = async () => {
        let parsed: Record<string, any>;
        try {
            parsed = JSON.parse(manifestText);
        } catch {
            setError("Manifest is not valid JSON");
            return;
        }
        if (!guidedRules.length) {
            setError("Add at least one decision rule");
            return;
        }

        const numericOperators = ["gt", "gte", "lt", "lte"];
        const numericTextPattern = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
        const ruleValidationErrors: string[] = [];
        const conditionIssues: {
            message: string;
            ruleIndex: number;
            conditionIndex: number;
            control: "field" | "op" | "value";
        }[] = [];

        const addRuleError = (message: string) => {
            ruleValidationErrors.push(message);
        };
        const addConditionError = (message: string, ruleIndex: number, conditionIndex: number, control: "field" | "op" | "value") => {
            conditionIssues.push({ message, ruleIndex, conditionIndex, control });
        };

        guidedRules.forEach((rule, ruleIndex) => {
            const ruleLabel = `Rule ${ruleIndex + 1}`;
            if (!String(rule.decision ?? "").trim()) {
                addRuleError(`${ruleLabel}: choose a decision.`);
            }
            if (!Array.isArray(rule.when) || rule.when.length === 0) {
                addRuleError(`${ruleLabel}: add at least one condition.`);
                return;
            }

            rule.when.forEach((condition, conditionIndex) => {
                const conditionLabel = `${ruleLabel}, condition ${conditionIndex + 1}`;
                const field = String(condition.field ?? "").trim();
                const op = String(condition.op ?? "").trim();

                if (!field) {
                    addConditionError(`${conditionLabel}: choose a field.`, ruleIndex, conditionIndex, "field");
                }
                if (!op) {
                    addConditionError(`${conditionLabel}: choose an operator.`, ruleIndex, conditionIndex, "op");
                    return;
                }
                if (op === "blank" || op === "not_blank") {
                    return;
                }

                const valueText = String(condition.value ?? "");

                if (op === "in") {
                    if (!valueText.trim()) {
                        addConditionError(`${conditionLabel}: enter at least one list value.`, ruleIndex, conditionIndex, "value");
                        return;
                    }
                    const members = valueText.split(",").map((item) => item.trim());
                    if (members.some((item) => !item)) {
                        addConditionError(`${conditionLabel}: remove empty list values.`, ruleIndex, conditionIndex, "value");
                    }
                    return;
                }

                if (!valueText.trim()) {
                    addConditionError(`${conditionLabel}: enter a value.`, ruleIndex, conditionIndex, "value");
                    return;
                }

                if (numericOperators.includes(op)) {
                    const numericText = valueText.trim();
                    if (!numericTextPattern.test(numericText) || !Number.isFinite(Number(numericText))) {
                        addConditionError(`${conditionLabel}: enter a finite number.`, ruleIndex, conditionIndex, "value");
                    }
                }
            });
        });

        const firstIssue = conditionIssues[0];

        setError(ruleValidationErrors.length ? ruleValidationErrors.join(" ") : null);
        if (ruleValidationErrors.length || firstIssue) {
            if (firstIssue) {
                setGuidedError({
                    ...firstIssue,
                    id: guidedErrorId,
                    guidedRules,
                    canvasId,
                });
                const control = guidedControlRefs.current[`${firstIssue.ruleIndex}:${firstIssue.conditionIndex}:${firstIssue.control}`];
                if (control) {
                    control.focus();
                    control.scrollIntoView?.({ block: "center" });
                }
            }
            return;
        }
        setGuidedError(null);
        setError(null);

        const decisions = labelsFromText(guidedDecisions);
        if (!decisions.includes("REVIEW")) decisions.push("REVIEW");
        const rules = guidedRules.map((rule, index) => ({
            decision: rule.decision,
            basis: rule.basis.trim() || `Matched guided rule ${index + 1}`,
            when: rule.when.map((condition) => {
                const clean: Record<string, any> = { field: condition.field, op: condition.op };
                if (condition.op !== "blank" && condition.op !== "not_blank") {
                    clean.value = condition.op === "in"
                        ? String(condition.value).split(",").map((item) => item.trim())
                        : condition.value;
                }
                return clean;
            }),
        }));
        const generatedPolicy = generatedPolicyFromRules(guidedRules);
        const data = await saveManifest({
            ...parsed,
            data_binding: {
                ...(parsed.data_binding || {}),
                subject_field: guidedBinding.subject_field,
                measure_field: guidedBinding.measure_field,
                status_field: guidedBinding.status_field,
                currency_field: guidedBinding.currency_field,
            },
            editable_fields: guidedEditable.filter((field) => guidedFields.includes(field)),
            assessment_mode: "deterministic",
            decision_options: decisions,
            decision_rules: rules,
            task_policy: (guidedPolicyAuto ? generatedPolicy : guidedPolicy.trim()) || generatedPolicy || "Apply the decision rules; otherwise REVIEW.",
        });
        if (data) {
            setResult({
                operation: "manifest",
                status: "saved",
                manifest_revision: data.manifest_revision,
                policy_revision: data.policy_revision,
            });
        }
    };

    const bindFile = async (file: File) => {
        const canvasAtStart = canvasId;
        workVersionRef.current += 1;
        const form = new FormData();
        form.append("file", file);
        setBusy("bind");
        setError(null);
        setReopened(null);
        setDecisionOutstanding([]);
        try {
            const res = await apiClient.post(`/api/canvas/${canvasAtStart}/capability/bind`, form, {
                headers: { "Content-Type": "multipart/form-data" },
            });
            if (canvasAtStart !== activeCanvasRef.current) return;
            if (res.data?.success === false) throw new Error(res.data?.error?.message || "Bind refused");
            setResult(res.data);
            await refresh();
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current) return;
            setError(e?.response?.data?.error?.message || e?.message || "Bind failed");
        } finally {
            if (canvasAtStart === activeCanvasRef.current) setBusy(null);
        }
    };

    const exportArtifact = async () => {
        const canvasAtStart = canvasId;
        const evidence = exportEvidence(state);
        if (!evidence.ready || exportStale) {
            setError(`Export needs a checked revision, manifest revision, and source version. ${EXPORT_STALE_GUIDANCE}`);
            return;
        }
        const data = await call(`/api/canvas/${canvasAtStart}/capability/export`, {
            expected_revision: evidence.expectedRevision,
            manifest_revision: evidence.manifestRevision,
            source_version: evidence.sourceVersion,
        });
        if (!data?.artifact?.file_path || canvasAtStart !== activeCanvasRef.current) return;
        try {
            const res = await apiClient.get("/api/v1/office/download", {
                params: { file_path: data.artifact.file_path, canvas_id: canvasAtStart },
                responseType: "blob",
            });
            if (canvasAtStart !== activeCanvasRef.current) return;
            const url = URL.createObjectURL(res.data as Blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = data.artifact.file_name || "canvas.xlsx";
            a.click();
            URL.revokeObjectURL(url);
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current) return;
            setError(e?.message || "Artifact download failed");
        }
    };

    const approveAssessment = async () => {
        const executionId = result?.execution_id;
        const draft = result;
        const canvasAtStart = canvasId;
        if (!executionId) return;
        workVersionRef.current += 1;
        setBusy("assess-approve");
        setError(null);
        try {
            const res = await apiClient.post(
                `/api/canvas/${canvasAtStart}/capability/assess/${encodeURIComponent(executionId)}/approve`,
            );
            if (canvasAtStart !== activeCanvasRef.current) return;
            if (res.data?.success === false) {
                throw new Error(res.data?.error?.message || "Approval refused");
            }
            if (!approvalConfirmed(res.data, canvasAtStart, executionId, draft)) {
                setError(
                    "Approval was not confirmed for this exact assessment. "
                    + "Reload the canvas to check its status before retrying.",
                );
                return;
            }
            setResult((prev: any) => prev === draft
                ? { ...prev, authorized: true, authorization: res.data.authorization }
                : prev);
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current) return;
            setError(e?.response?.data?.error?.message || e?.message || "Approval failed");
        } finally {
            if (canvasAtStart === activeCanvasRef.current) setBusy(null);
        }
    };

    const submitClarification = async () => {
        if (!result?.execution_id) return;
        const allRequirements = Array.isArray(result?.clarification?.requirements)
            ? result.clarification.requirements
            : [];
        const openRequirements = allRequirements.filter((item: any) => !item.answer);
        const plan = clarificationAnswerPlan(openRequirements, allRequirements);
        const ambiguous = plan.some((item) => (
            item.requirementId === null
            && item.duplicateSubject
            && String(clarificationAnswers[item.key] || "").trim()
        ));
        if (ambiguous) {
            setError("This clarification has multiple questions for the same subject; a requirement ID is required.");
            return;
        }
        const answers = plan.reduce((items: any[], item) => {
            const answer = String(clarificationAnswers[item.key] || "").trim();
            if (!answer) return items;
            items.push({
                ...(item.requirementId !== null ? { requirement_id: item.requirementId } : {}),
                subject: item.item.subject,
                answer,
            });
            return items;
        }, []);
        if (!answers.length) {
            setError("Answer at least one clarification requirement");
            return;
        }
        const canvasAtStart = canvasId;
        const executionId = result.execution_id;
        workVersionRef.current += 1;
        setBusy("assess-clarify");
        setError(null);
        try {
            const res = await apiClient.post(
                `/api/canvas/${canvasAtStart}/capability/assess/${encodeURIComponent(executionId)}/clarify`,
                { answers },
            );
            if (canvasAtStart !== activeCanvasRef.current) return;
            if (res.data?.success === false) {
                throw new Error(res.data?.error?.message || "Clarification refused");
            }
            if (res.data?.execution_id) {
                setResult(res.data);
                setClarificationNotice(null);
                setDecisions(null);
            } else {
                const clarification = res.data?.clarification;
                setResult((prev: any) => prev && clarification
                    ? { ...prev, clarification }
                    : res.data);
                if (clarification) {
                    const openCount = Number(
                        clarification.open_count
                        ?? (Array.isArray(clarification.requirements)
                            ? clarification.requirements.filter((item: any) => !item.answer).length
                            : 0),
                    );
                    setClarificationNotice(
                        `Saved progress: ${answers.length} ${answers.length === 1 ? "answer" : "answers"} accepted. `
                        + `${openCount} ${openCount === 1 ? "clarification question" : "clarification questions"} still open.`,
                    );
                }
            }
            setClarificationAnswers({});
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current) return;
            setError(e?.response?.data?.error?.message || e?.message || "Clarification failed");
        } finally {
            if (canvasAtStart === activeCanvasRef.current) setBusy(null);
        }
    };

    const submitDeriveAnswers = async () => {
        const clarification = result?.clarification;
        if (!clarification?.id) return;
        const answers = (clarification.missing || []).map((item: any) => ({
            row: item.row,
            field_id: item.field_id,
            value: deriveAnswers[`${item.row}:${item.field_id}`] ?? "",
        }));
        if (answers.some((item: any) => String(item.value).trim() === "")) {
            setError("Answer every missing row/field before resuming");
            return;
        }
        const canvasAtStart = canvasId;
        const expectedRevision = state?.revision;
        const requestId = ++requestSeqRef.current;
        workVersionRef.current += 1;
        setBusy("derive-answer");
        setError(null);
        try {
            const res = await apiClient.post(
                `/api/canvas/${canvasAtStart}/capability/derive/${encodeURIComponent(clarification.id)}/answer`,
                { expected_revision: expectedRevision, answers },
            );
            if (canvasAtStart !== activeCanvasRef.current || requestId !== requestSeqRef.current) return;
            if (res.data?.success === false) {
                throw new Error(res.data?.error?.message || "Clarification refused");
            }
            const nextResult = res.data?.result || res.data;
            setResult(nextResult);
            setState((prev) => prev ? withAuthoritativeState(prev, res.data) : prev);
            setDeriveAnswers({});
            const authoritative = authoritativeStateFrom(res.data);
            const status = res.data?.status ?? res.data?.result?.status;
            if (status === "already_resolved" && authoritative.revision != null && !authoritative.hasSource) {
                const fresh = await apiClient.get(`/api/canvas/${canvasAtStart}/capability`);
                if (canvasAtStart !== activeCanvasRef.current || requestId !== requestSeqRef.current) return;
                if (fresh.data?.success === false) return;
                setState(fresh.data);
            }
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current || requestId !== requestSeqRef.current) return;
            setError(e?.response?.data?.error?.message || e?.message || "Clarification failed");
        } finally {
            if (canvasAtStart === activeCanvasRef.current && requestId === requestSeqRef.current) setBusy(null);
        }
    };

    const useDecisions = async () => {
        const expected = reopened ?? authorizedBindingFromResult(result);
        if (!expected) {
            setError(`Use decisions requires a confirmed authorized assessment. ${RELOAD_DECISIONS_GUIDANCE}`);
            return;
        }
        const canvasAtStart = canvasId;
        const requestId = ++decisionsSeqRef.current;
        workVersionRef.current += 1;
        setBusy("decisions");
        setError(null);
        setDecisions(null);
        setDecisionOutstanding([]);
        try {
            const res = await apiClient.get(`/api/canvas/${canvasAtStart}/capability/decisions`);
            if (canvasAtStart !== activeCanvasRef.current || requestId !== decisionsSeqRef.current) return;
            if (res.data?.success === false) {
                const refusal = res.data?.error?.message ? `${res.data.error.message} ` : "";
                setError(`${refusal}${RELOAD_DECISIONS_GUIDANCE}`);
                return;
            }
            if (!decisionsConfirmed(res.data, canvasAtStart, expected)) {
                setError(`Decisions were not confirmed for this exact authorized assessment. ${RELOAD_DECISIONS_GUIDANCE}`);
                return;
            }
            setDecisions(res.data.decisions);
            setDecisionOutstanding(unresolvedDecisionSubjects(res.data.assessments));
        } catch (e: any) {
            if (canvasAtStart !== activeCanvasRef.current || requestId !== decisionsSeqRef.current) return;
            const msg = e?.response?.data?.error?.message || e?.response?.data?.detail || e?.message || "Decisions failed";
            setError(`${msg} ${RELOAD_DECISIONS_GUIDANCE}`);
        } finally {
            if (canvasAtStart === activeCanvasRef.current && requestId === decisionsSeqRef.current) setBusy(null);
        }
    };

    const hasManifest = !!state?.manifest && Object.keys(state.manifest).length > 0;
    const exportReady = exportEvidence(state).ready;
    const columns: string[] = useMemo(
        () => state?.dataset?.columns || [],
        [state?.dataset?.columns],
    );
    const guidedFields = useMemo(() => {
        const fields = new Set<string>(columns);
        const binding = state?.manifest?.data_binding || {};
        Object.entries(binding).forEach(([key, value]) => {
            if (value && key.endsWith("_field")) fields.add(String(value));
        });
        return Array.from(fields);
    }, [columns, state?.manifest]);
    const displayed = result?.operation === "select"
        ? result.rows || []
        : [];
    const openClarificationRequirements = useMemo(() => {
        const requirements = Array.isArray(result?.clarification?.requirements)
            ? result.clarification.requirements
            : [];
        return clarificationAnswerPlan(
            requirements.filter((item: any) => !item.answer),
            requirements,
        );
    }, [result?.clarification]);
    const assessmentGaps = useMemo(() => {
        const ids = new Set<string>();
        const unresolved = Array.isArray(result?.unresolved_subjects) ? result.unresolved_subjects : [];
        unresolved.forEach((item: any) => {
            const value = item && typeof item === "object"
                ? item.subject_id ?? item.subject ?? item.id ?? item.record_id
                : item;
            if (value !== undefined && value !== null && String(value).trim() !== "") {
                ids.add(String(value));
            }
        });
        openClarificationRequirements.forEach(({ subject }) => {
            if (String(subject || "").trim() !== "") ids.add(String(subject));
        });
        return {
            open: ids.size > 0 || result?.clarification?.state === "open",
            ids: Array.from(ids),
        };
    }, [result?.unresolved_subjects, result?.clarification, openClarificationRequirements]);

    return (
        <div className="border-b bg-muted/20 px-3 py-2" data-testid="canvas-capability-panel">
            <div className="flex items-center gap-2 flex-wrap">
                <button
                    type="button"
                    className="text-[11px] font-medium text-muted-foreground uppercase tracking-wide flex items-center gap-1"
                    onClick={() => setOpen((v) => !v)}
                >
                    {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                    Data operations
                </button>
                {hasManifest ? (
                    <span className="text-[10px] text-emerald-600 dark:text-emerald-400 flex items-center gap-1" data-testid="capability-effective">
                        <ShieldCheck className="h-3 w-3" />
                        effective: {(state?.operations?.effective || []).join(", ") || "none"}
                    </span>
                ) : (
                    <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => saveManifest(DEFAULT_MANIFEST)} data-testid="capability-enable">
                        Enable table operations
                    </Button>
                )}
                {hasManifest && (
                    <span className="text-[10px] text-zinc-400" data-testid="capability-revision">
                        revision {state?.revision ?? 0}
                        {state?.dataset?.row_count ? ` · ${state.dataset.row_count} rows` : ""}
                    </span>
                )}
            </div>

            {reopened && !result ? (
                <div className="mt-2 rounded border border-zinc-200 dark:border-white/10 p-2 text-[11px]" data-testid="capability-reopened-authorization">
                    <div className="flex gap-2 flex-wrap text-zinc-500">
                        <span>Authorized assessment</span>
                        <span className="min-w-0 break-all" data-testid="capability-reopened-execution">execution: {reopened.executionId}</span>
                        {reopened.approvedBy ? <span>approved by: {reopened.approvedBy}</span> : null}
                    </div>
                    <AssessmentNote result={reopened.provenance} />
                    <div className="mt-1">
                        <Button
                            size="sm"
                            variant="outline"
                            className="h-7 text-xs"
                            disabled={busy !== null}
                            data-testid="capability-decisions"
                            onClick={useDecisions}
                        >
                            Use decisions
                        </Button>
                    </div>
                    {decisions ? (
                        <div className="mt-1 font-mono text-[11px]" data-testid="capability-decisions-result">
                            {Object.entries(decisions).map(([subject, decision]) => (
                                <div key={subject}>{subject}: {String(decision)}</div>
                            ))}
                        </div>
                    ) : null}
                    {decisionOutstanding.length > 0 ? (
                        <div className="mt-1 text-amber-600" data-testid="capability-decisions-outstanding">
                            Outstanding subjects: {decisionOutstanding.join(", ")}
                        </div>
                    ) : null}
                </div>
            ) : null}

            {error && <p role="alert" className="text-[11px] text-red-600" data-testid="capability-error">{error}</p>}

            {exportStale && (
                <div className="mt-1 flex items-center gap-2 flex-wrap" data-testid="capability-export-stale">
                    <span className="text-[11px] text-amber-700">
                        Export is paused.
                    </span>
                    <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        disabled={busy !== null}
                        data-testid="capability-export-reload"
                        onClick={() => { void reloadForExport(); }}
                    >
                        Reload
                    </Button>
                    <span className="text-[10px] text-muted-foreground">
                        Unsaved rule edits are replaced when you reload.
                    </span>
                </div>
            )}

            {open && (
                <div className="mt-2 space-y-2">
                    <div className="grid gap-2 lg:grid-cols-2">
                        <div className="space-y-2">
                            <div className="rounded border border-zinc-200 dark:border-white/10 p-2 space-y-2" data-testid="capability-guided-rules">
                                <div className="flex items-start justify-between gap-2">
                                    <div>
                                        <div className="text-[10px] uppercase tracking-wider text-zinc-400">Decision rules — guided</div>
                                        <p className="text-[10px] text-muted-foreground">
                                            Use guided rules for exact numeric limits. The first full match wins unless missing information in an earlier rule could change the decision. Unmatched rows go to REVIEW.
                                        </p>
                                        <span className="text-[10px] text-muted-foreground" data-testid="capability-guided-mode">
                                            {guidedMode === "deterministic" ? "deterministic rules" : "saving switches assessment to deterministic rules"}
                                        </span>
                                    </div>
                                    <Button size="sm" variant="outline" className="h-7 text-xs shrink-0" onClick={addGuidedRule} disabled={!hasManifest || busy !== null} data-testid="capability-rule-add">
                                        <Plus className="h-3 w-3" /> Add rule
                                    </Button>
                                </div>
                                <label className="block text-[10px] text-zinc-500">
                                    Decision labels (comma-separated; REVIEW is the fallback)
                                    <input
                                        value={guidedDecisions}
                                        onChange={(e) => setGuidedDecisions(e.target.value)}
                                        aria-label="Decision labels"
                                        data-testid="capability-guided-decisions"
                                        className="mt-0.5 w-full rounded border border-zinc-200 dark:border-white/10 bg-transparent px-2 py-1 text-xs"
                                    />
                                </label>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1" data-testid="capability-guided-binding">
                                    {([
                                        ["subject_field", "Row ID / subject", "capability-guided-subject"],
                                        ["measure_field", "Measure / amount", "capability-guided-measure"],
                                        ["status_field", "Status (optional)", "capability-guided-status"],
                                        ["currency_field", "Currency (optional)", "capability-guided-currency"],
                                    ] as const).map(([key, label, testId]) => (
                                        <label key={key} className="text-[10px] text-zinc-500">
                                            {label}
                                            <select
                                                value={guidedBinding[key]}
                                                onChange={(e) => setGuidedBinding((current) => ({ ...current, [key]: e.target.value }))}
                                                aria-label={label}
                                                data-testid={testId}
                                                className="mt-0.5 w-full rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-1 text-xs"
                                            >
                                                <option value="">Not set</option>
                                                {guidedFields.map((field) => <option key={field} value={field}>{field}</option>)}
                                                {guidedBinding[key] && !guidedFields.includes(guidedBinding[key]) && (
                                                    <option value={guidedBinding[key]}>{guidedBinding[key]}</option>
                                                )}
                                            </select>
                                        </label>
                                    ))}
                                </div>
                                <p className="text-[10px] text-zinc-500">For money, choose the currency column to keep totals separate.</p>
                                    <div className="flex justify-end">
                                        <Button
                                            type="button"
                                            onClick={saveColumnMappings}
                                            disabled={!hasManifest || busy !== null}
                                            data-testid="capability-save-mappings"
                                            className="inline-flex items-center gap-1"
                                        >
                                            <Save className="h-3.5 w-3.5" />
                                            Save column mappings
                                        </Button>
                                    </div>
                                <label className="block text-[10px] text-zinc-500">
                                    Policy summary (shown to reviewers; generated from the rules if left blank)
                                    <textarea
                                        value={guidedPolicy}
                                        onChange={(e) => {
                                            const value = e.target.value;
                                            setGuidedPolicy(value);
                                            setGuidedPolicyAuto(!value.trim());
                                        }}
                                        rows={2}
                                        aria-label="Policy summary"
                                        data-testid="capability-guided-policy"
                                        className="mt-0.5 w-full rounded border border-zinc-200 dark:border-white/10 bg-transparent px-2 py-1 text-xs"
                                    />
                                </label>
                                {guidedFields.length > 0 && (
                                    <div className="text-[10px] text-zinc-500" data-testid="capability-guided-editable">
                                        Editable fields (optional)
                                        <div className="flex flex-wrap gap-2 mt-0.5">
                                            {guidedFields.map((field) => (
                                                <label key={field} className="flex items-center gap-1">
                                                    <input
                                                        type="checkbox"
                                                        checked={guidedEditable.includes(field)}
                                                        onChange={(e) => setGuidedEditable((current) => e.target.checked
                                                            ? [...current, field]
                                                            : current.filter((item) => item !== field))}
                                                        data-testid={`capability-guided-editable-${field}`}
                                                    />
                                                    {field}
                                                </label>
                                            ))}
                                        </div>
                                    </div>
                                )}
                                {guidedRules.length === 0 ? (
                                    <p className="text-[11px] text-muted-foreground" data-testid="capability-guided-empty">
                                        No rules yet. Bind the data, then add a rule such as “Amount is at least 100 → APPROVE”.
                                    </p>
                                ) : guidedRules.map((rule, ruleIndex) => (
                                    <div key={ruleIndex} className="rounded border border-zinc-200 dark:border-white/10 p-1.5 space-y-1.5" data-testid={`capability-rule-${ruleIndex}`}>
                                        <div className="flex items-center gap-1 flex-wrap">
                                            <span className="text-[10px] text-zinc-400">Rule {ruleIndex + 1}</span>
                                            <select
                                                value={rule.decision}
                                                onChange={(e) => updateGuidedRule(ruleIndex, { decision: e.target.value })}
                                                aria-label={`Rule ${ruleIndex + 1} decision`}
                                                data-testid={`capability-rule-${ruleIndex}-decision`}
                                                className="h-7 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 text-xs"
                                            >
                                                {labelsFromText(guidedDecisions).map((decision) => (
                                                    <option key={decision} value={decision}>{decision}</option>
                                                ))}
                                                {!labelsFromText(guidedDecisions).includes(rule.decision) && (
                                                    <option value={rule.decision}>{rule.decision}</option>
                                                )}
                                            </select>
                                            <input
                                                value={rule.basis}
                                                onChange={(e) => updateGuidedRule(ruleIndex, { basis: e.target.value })}
                                                placeholder="Why this rule applies (shown as the basis)"
                                                aria-label={`Rule ${ruleIndex + 1} basis`}
                                                data-testid={`capability-rule-${ruleIndex}-basis`}
                                                className="h-7 min-w-[10rem] flex-1 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-2 text-xs"
                                            />
                                            <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => { if (ruleIndex > 0) { const next = [...guidedRules]; [next[ruleIndex - 1], next[ruleIndex]] = [next[ruleIndex], next[ruleIndex - 1]]; setGuidedRules(next); } }} disabled={ruleIndex === 0} aria-label={`Move rule ${ruleIndex + 1} up`}>↑</Button>
                                            <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => { if (ruleIndex < guidedRules.length - 1) { const next = [...guidedRules]; [next[ruleIndex + 1], next[ruleIndex]] = [next[ruleIndex], next[ruleIndex + 1]]; setGuidedRules(next); } }} disabled={ruleIndex === guidedRules.length - 1} aria-label={`Move rule ${ruleIndex + 1} down`}>↓</Button>
                                            <Button size="sm" variant="ghost" className="h-7 px-2 text-xs text-red-600" onClick={() => setGuidedRules((current) => current.filter((_, i) => i !== ruleIndex))} aria-label={`Remove rule ${ruleIndex + 1}`} data-testid={`capability-rule-${ruleIndex}-remove`}>
                                                <Trash2 className="h-3 w-3" />
                                            </Button>
                                        </div>
                                        {rule.when.map((condition, conditionIndex) => {
                                            const conditionError = guidedErrorFor(ruleIndex, conditionIndex);
                                            return (
                                                <div key={conditionIndex} className="flex items-center gap-1 flex-wrap" data-testid={`capability-rule-${ruleIndex}-condition-${conditionIndex}`}>
                                                    <select
                                                        value={condition.field}
                                                        onChange={(e) => updateGuidedCondition(ruleIndex, conditionIndex, { field: e.target.value })}
                                                        ref={registerGuidedControl(ruleIndex, conditionIndex, "field")}
                                                        aria-label={`Rule ${ruleIndex + 1} condition ${conditionIndex + 1} field`}
                                                        aria-invalid={conditionError?.control === "field" ? true : undefined}
                                                        aria-describedby={conditionError?.control === "field" ? conditionError.id : undefined}
                                                        data-testid={`capability-rule-${ruleIndex}-condition-${conditionIndex}-field`}
                                                        className="h-7 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 text-xs"
                                                    >
                                                        <option value="">Select field</option>
                                                        {guidedFields.map((field) => <option key={field} value={field}>{field}</option>)}
                                                        {condition.field && !guidedFields.includes(condition.field) && (
                                                            <option value={condition.field}>{condition.field}</option>
                                                        )}
                                                    </select>
                                                    <select
                                                        value={condition.op}
                                                        onChange={(e) => updateGuidedCondition(ruleIndex, conditionIndex, { op: e.target.value })}
                                                        ref={registerGuidedControl(ruleIndex, conditionIndex, "op")}
                                                        aria-label={`Rule ${ruleIndex + 1} condition ${conditionIndex + 1} operator`}
                                                        aria-invalid={conditionError?.control === "op" ? true : undefined}
                                                        aria-describedby={conditionError?.control === "op" ? conditionError.id : undefined}
                                                        data-testid={`capability-rule-${ruleIndex}-condition-${conditionIndex}-op`}
                                                        className="h-7 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 text-xs"
                                                    >
                                                        {GUIDED_OPS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                                                    </select>
                                                    {condition.op === "blank" || condition.op === "not_blank" ? (
                                                        <span className="text-[10px] text-zinc-400">no value needed</span>
                                                    ) : (
                                                        <input
                                                            value={condition.value}
                                                            onChange={(e) => updateGuidedCondition(ruleIndex, conditionIndex, { value: e.target.value })}
                                                            ref={registerGuidedControl(ruleIndex, conditionIndex, "value")}
                                                            placeholder={condition.op === "in" ? "comma-separated values" : "value"}
                                                            aria-label={`Rule ${ruleIndex + 1} condition ${conditionIndex + 1} value`}
                                                            aria-invalid={conditionError?.control === "value" ? true : undefined}
                                                            aria-describedby={conditionError?.control === "value" ? conditionError.id : undefined}
                                                            data-testid={`capability-rule-${ruleIndex}-condition-${conditionIndex}-value`}
                                                            className="h-7 min-w-[8rem] flex-1 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-2 text-xs"
                                                        />
                                                    )}
                                                    <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => removeGuidedCondition(ruleIndex, conditionIndex)} aria-label={`Remove rule ${ruleIndex + 1} condition ${conditionIndex + 1}`}>×</Button>
                                                    {conditionError && (
                                                        <p id={conditionError.id} role="alert" className="basis-full text-[10px] text-red-600">
                                                            {conditionError.message}
                                                        </p>
                                                    )}
                                                </div>
                                            );
                                        })}
                                        <Button size="sm" variant="ghost" className="h-6 px-1 text-[10px]" onClick={() => addGuidedCondition(ruleIndex)} data-testid={`capability-rule-${ruleIndex}-condition-add`}>
                                            <Plus className="h-3 w-3" /> Add condition
                                        </Button>
                                    </div>
                                ))}
                                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={saveGuidedRules} disabled={!hasManifest || busy !== null} data-testid="capability-guided-save">
                                    {busy?.includes("manifest") ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />} Save decision rules
                                </Button>
                            </div>
                            <div className="flex gap-2 items-center flex-wrap">
                                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => fileRef.current?.click()} disabled={!hasManifest || busy !== null} data-testid="capability-bind">
                                    {busy === "bind" ? <Loader2 className="h-3 w-3 animate-spin" /> : null} Bind CSV/XLSX
                                </Button>
                                <input
                                    ref={fileRef}
                                    type="file"
                                    accept=".csv,.xlsx,.xlsm"
                                    className="hidden"
                                    onChange={(e) => {
                                        const file = e.target.files?.[0];
                                        if (file) void bindFile(file);
                                        e.target.value = "";
                                    }}
                                />
                                <span className="text-[10px] text-zinc-400" data-testid="capability-guided-fields">
                                    {columns.length ? `${columns.length} bound fields available` : "Bind data to choose fields"}
                                </span>
                            </div>
                            <details className="rounded border border-zinc-200 dark:border-white/10 p-1.5" data-testid="capability-advanced-manifest">
                                <summary className="cursor-pointer text-[10px] font-medium text-zinc-500">
                                    Advanced: edit manifest JSON
                                </summary>
                                <textarea
                                    value={manifestText}
                                    onChange={(e) => setManifestText(e.target.value)}
                                    rows={12}
                                    spellCheck={false}
                                    data-testid="capability-manifest"
                                    className="mt-1 w-full rounded border border-zinc-200 dark:border-white/10 bg-transparent p-2 font-mono text-[11px]"
                                />
                                <Button size="sm" variant="outline" className="mt-1 h-7 text-xs" onClick={() => saveManifest()} disabled={busy !== null} data-testid="capability-save-manifest">
                                    {busy?.includes("manifest") ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />} Save manifest
                                </Button>
                            </details>
                        </div>
                        <div className="space-y-2">
                            {Array.isArray(state?.manifest?.fields) && state.manifest.fields.length > 0 ? (
                                <div className="rounded border border-zinc-200 dark:border-white/10 p-1.5 text-[10px]" data-testid="capability-typed-fields">
                                    <div className="font-medium text-zinc-500">Typed fields (server-computed)</div>
                                    {state.manifest.fields.map((field: any) => (
                                        <div key={field.id} className="mt-0.5 font-mono text-zinc-500">
                                            {field.id} · {field.type}
                                            {field.unit ? ` · ${field.unit}` : ""}
                                            {field.currency ? ` · ${field.currency}` : ""}
                                            {field.derived ? ` · = ${field.derived}` : ""}
                                        </div>
                                    ))}
                                </div>
                            ) : null}
                            <div className="text-[10px] uppercase tracking-wider text-zinc-400">Ask / operate</div>
                            <textarea
                                value={ask}
                                onChange={(e) => setAsk(e.target.value)}
                                rows={3}
                                placeholder="e.g. sum Amount for Open rows"
                                data-testid="capability-ask"
                                className="w-full rounded border border-zinc-200 dark:border-white/10 bg-transparent p-2 text-xs"
                            />
                            <div className="flex gap-1 flex-wrap">
                                <Button size="sm" variant="outline" className="h-7 text-xs" disabled={!effective.has("select") || busy !== null} onClick={() => call(`/api/canvas/${canvasId}/capability/select`, { ask })} data-testid="capability-select">
                                    Select
                                </Button>
                                <Button size="sm" variant="outline" className="h-7 text-xs" disabled={!effective.has("calculate") || busy !== null} onClick={() => call(`/api/canvas/${canvasId}/capability/calculate`, { ask })} data-testid="capability-calculate">
                                    Calculate
                                </Button>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    className="h-7 text-xs"
                                    disabled={!effective.has("derive") || busy !== null}
                                    data-testid="capability-derive"
                                    onClick={() => call(`/api/canvas/${canvasId}/capability/derive`, {
                                        expected_revision: state?.revision,
                                        manifest_revision: state?.manifest?.manifest_revision,
                                        source_version: state?.dataset?.source?.source_version,
                                    })}
                                >
                                    Derive fields
                                </Button>
                                <label className="text-[10px] text-zinc-400">
                                    Artifact
                                    <select
                                        data-testid="capability-artifact-kind"
                                        value={artifactKind}
                                        onChange={(e) => setArtifactKind(e.target.value)}
                                        className="block rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5 text-xs"
                                    >
                                        <option value="">none</option>
                                        <option value="document">document</option>
                                        <option value="spreadsheet">spreadsheet</option>
                                        <option value="presentation">presentation</option>
                                    </select>
                                </label>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    className="h-7 text-xs"
                                    disabled={!effective.has("derive") || busy !== null}
                                    data-testid="capability-assign"
                                    onClick={() => call(`/api/canvas/${canvasId}/capability/assign`, {
                                        objective: ask || `Complete the canvas ${canvasId}`,
                                        expected_revision: state?.revision,
                                        manifest_revision: state?.manifest?.manifest_revision,
                                        source_version: state?.dataset?.source?.source_version,
                                        ...(artifactKind ? { deliverable_kind: artifactKind } : {}),
                                    })}
                                >
                                    Start assignment
                                </Button>
                                <Button size="sm" variant="outline" className="h-7 text-xs" disabled={!effective.has("assess") || busy !== null} onClick={() => call(`/api/canvas/${canvasId}/capability/assess`, { ask })} data-testid="capability-assess">
                                    Assess
                                </Button>
                                <Button size="sm" variant="outline" className="h-7 text-xs" disabled={!effective.has("export") || busy !== null || !exportReady || exportStale} onClick={exportArtifact} data-testid="capability-export">
                                    <Download className="h-3 w-3" /> Export XLSX
                                </Button>
                            </div>
                            <div className="flex gap-1 items-end flex-wrap">
                                <label className="text-[10px] text-zinc-400">Row
                                    <input value={editRow} onChange={(e) => setEditRow(e.target.value)} data-testid="capability-edit-row" className="block w-16 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5 text-xs" />
                                </label>
                                <label className="text-[10px] text-zinc-400">Column
                                    <input value={editColumn} onChange={(e) => setEditColumn(e.target.value)} list="capability-columns" data-testid="capability-edit-column" className="block w-28 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5 text-xs" />
                                    <datalist id="capability-columns">
                                        {columns.map((c) => <option key={c} value={c} />)}
                                    </datalist>
                                </label>
                                <label className="text-[10px] text-zinc-400">Value
                                    <input value={editValue} onChange={(e) => setEditValue(e.target.value)} data-testid="capability-edit-value" className="block w-24 rounded border border-zinc-200 dark:border-white/10 bg-transparent px-1 py-0.5 text-xs" />
                                </label>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    className="h-7 text-xs"
                                    disabled={!effective.has("edit") || busy !== null}
                                    data-testid="capability-edit"
                                    onClick={() => call(`/api/canvas/${canvasId}/capability/edit`, {
                                        edits: [{ row: Number(editRow), column: editColumn, value: editValue }],
                                        expected_revision: state?.revision,
                                    })}
                                >
                                    <Play className="h-3 w-3" /> Apply edit
                                </Button>
                            </div>
                        </div>
                    </div>

                    {result && (
                        <div className="rounded border border-zinc-200 dark:border-white/10 p-2 text-[11px]" data-testid="capability-result">
                            <div className="flex gap-2 flex-wrap text-zinc-500">
                                <span>operation: {result.operation || "state"}</span>
                                {result.status && <span>status: {result.status}</span>}
                                {result.measure && <span>measure: {result.measure}</span>}
                                {result.source?.source_version && <span>source: {result.source.source_version}</span>}
                                {result.manifest_revision && <span>manifest: {result.manifest_revision}</span>}
                                {result.policy_revision && <span>policy: {result.policy_revision}</span>}
                            </div>
                            {result.run_id ? (
                                <div className="mt-1" data-testid="capability-assignment">
                                    assignment {String(result.run_id).slice(0, 8)} · {result.assignment?.status || "started"} ·{" "}
                                    <a className="underline" href={`/assignments?run=${encodeURIComponent(result.run_id)}`}>Open</a>
                                </div>
                            ) : null}
                            {result.total_values && (
                                <div className="mt-1 font-mono" data-testid="capability-total">
                                    {Object.entries(result.total_values).map(([k, v]) => (
                                        <div key={k}>{k === "(unstated)" ? "" : `${k} `}total: {String(v)}</div>
                                    ))}
                                </div>
                            )}
                            {result.operation === "derive" && (
                                <div className="mt-1 font-mono" data-testid="capability-derive-result">
                                    {Object.entries(result.aggregates || {}).map(([field, value]) => (
                                        <div key={field}>{field}: {String(value)}</div>
                                    ))}
                                    {result.input_receipt?.digest ? (
                                        <div className="text-zinc-500">receipt: {String(result.input_receipt.digest).slice(0, 12)} · rows: {result.row_count}</div>
                                    ) : null}
                                    {result.status === "clarification" && result.clarification ? (
                                        <div className="mt-1 rounded border border-amber-300 bg-amber-50 p-2" data-testid="capability-derive-clarification">
                                            <p className="font-medium">Targeted value required</p>
                                            {(result.clarification.missing || []).map((item: any) => {
                                                const key = `${item.row}:${item.field_id}`;
                                                return (
                                                    <label key={key} className="mt-1 block text-[11px]">
                                                        Row {item.row}: {item.label || item.field_id}
                                                        <input
                                                            value={deriveAnswers[key] ?? ""}
                                                            onChange={(e) => setDeriveAnswers((prev) => ({ ...prev, [key]: e.target.value }))}
                                                            className="mt-0.5 w-full rounded border px-1.5 py-0.5"
                                                            aria-label={`Derive answer ${item.row} ${item.field_id}`}
                                                            data-testid={`capability-derive-answer-${item.row}-${item.field_id}`}
                                                        />
                                                    </label>
                                                );
                                            })}
                                            <Button
                                                size="sm"
                                                className="mt-1 h-7 text-xs"
                                                disabled={busy !== null}
                                                data-testid="capability-derive-answer-submit"
                                                onClick={submitDeriveAnswers}
                                            >
                                                Submit answers and resume
                                            </Button>
                                        </div>
                                    ) : null}
                                    {!!result.groups?.length && (
                                        <table className="mt-1 border-collapse">
                                            <thead><tr><th className="border px-2 py-0.5 text-left">Field</th><th className="border px-2 py-0.5 text-left">Group</th><th className="border px-2 py-0.5 text-left">Value</th></tr></thead>
                                            <tbody>
                                                {result.groups.map((group: any, index: number) => (
                                                    <tr key={index}>
                                                        <td className="border px-2 py-0.5">{group.field_id}</td>
                                                        <td className="border px-2 py-0.5">{group.group}</td>
                                                        <td className="border px-2 py-0.5">{String(group.value)}</td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    )}
                                </div>
                            )}
                            {!!result.gaps?.length && <div className="text-amber-600 mt-1">gaps: {result.gaps.length} (no certified total)</div>}
                            {result.certified === false && (
                                <div className="text-red-600 mt-1">failed closed — no certified assessment</div>
                            )}
                            {result.operation === "assess" && (
                                <div className="mt-1 space-y-1" data-testid="capability-assessment-state">
                                    <p className={result.authorized === true ? "text-emerald-700" : "text-amber-700"}>
                                        {result.authorized === true
                                            ? "Authorized assessment — decisions may be used."
                                            : result.certified
                                                ? "Draft assessment — not authorized. A human must approve this exact assessment before the decisions can be used."
                                                : "Draft assessment — not certified; no decision may be used."}
                                        {result.execution_id ? (
                                            <span className="break-all" data-testid="capability-assessment-execution">
                                                {" "}· execution: {result.execution_id}
                                            </span>
                                        ) : null}
                                    </p>
                                    <AssessmentNote result={result} />
                                    {assessmentGaps.open ? (
                                        <div role="alert" className="rounded border border-amber-400 bg-amber-50 p-2" data-testid="capability-assessment-gaps-warning">
                                            <p className="font-medium">
                                                {assessmentGaps.ids.length
                                                    ? `Warning: ${assessmentGaps.ids.length} record${assessmentGaps.ids.length === 1 ? "" : "s"} still unresolved (${assessmentGaps.ids.join(", ")}).`
                                                    : "Warning: this assessment still has unresolved gaps."}
                                            </p>
                                            <p>
                                                Approval may authorize the REVIEW decisions but does not resolve missing facts.
                                                Correct the source or answers and reassess to clear these gaps.
                                            </p>
                                        </div>
                                    ) : null}
                                    {result.authorized !== true && result.certified && result.execution_id ? (
                                        <Button
                                            size="sm"
                                            className="h-7 text-xs"
                                            disabled={busy !== null}
                                            data-testid="capability-assess-approve"
                                            onClick={approveAssessment}
                                        >
                                            Approve this assessment
                                        </Button>
                                    ) : null}
                                    {result.authorized === true ? (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            className="h-7 text-xs"
                                            disabled={busy !== null}
                                            data-testid="capability-decisions"
                                            onClick={useDecisions}
                                        >
                                            Use decisions
                                        </Button>
                                    ) : null}
                                    {decisions ? (
                                        <>
                                            <div className="font-mono text-[11px]" data-testid="capability-decisions-result">
                                                {Object.entries(decisions).map(([subject, decision]) => (
                                                    <div key={subject}>{subject}: {String(decision)}</div>
                                                ))}
                                            </div>
                                            {decisionOutstanding.length > 0 ? (
                                                <div className="text-amber-600" data-testid="capability-decisions-outstanding">
                                                    Outstanding subjects: {decisionOutstanding.join(", ")}
                                                </div>
                                            ) : null}
                                        </>
                                    ) : null}
                                    {result.clarification?.state === "open" && result.qualification?.status === "deterministic_rules" ? (
                                        <div className="rounded border border-amber-300 bg-amber-50 p-2" data-testid="capability-deterministic-clarification">
                                            <p className="font-medium">Check the data and rules</p>
                                            <p className="text-[11px]">
                                                Rules use only the Canvas cells, so free-text clarification answers cannot resolve these records.
                                            </p>
                                            {(result.clarification.requirements || [])
                                                .filter((item: any) => !item.answer)
                                                .map((item: any) => (
                                                    <div key={`${item.subject}:${item.requirement}`} className="mt-1 text-[11px]">
                                                        {item.subject}: {item.requirement}
                                                    </div>
                                                ))}
                                            <p className="mt-1 text-[11px]">
                                                Edit only verified data errors in the Canvas snapshot using Row (header row 1), Column, and Value, then Apply edit if editable.
                                            </p>
                                            <p className="text-[11px]">
                                                For valid values outside the rules, leave cells unchanged and ask the policy owner to confirm a rule change. Assess again after correction.
                                            </p>
                                            <p className="text-[11px] text-zinc-500">
                                                The source file remains unchanged. No automatic edits are made.
                                            </p>
                                        </div>
                                    ) : result.clarification?.state === "open" ? (
                                        <div className="rounded border border-amber-300 bg-amber-50 p-2" data-testid="capability-clarification">
                                            <p className="font-medium">Clarification required</p>
                                            {clarificationNotice ? (
                                                <p className="text-[11px] text-emerald-700" data-testid="capability-clarification-progress">
                                                    {clarificationNotice}
                                                </p>
                                            ) : null}
                                            {openClarificationRequirements.map(({ item, key, label, testId }) => (
                                                <label key={key} className="mt-1 block text-[11px]">
                                                    {item.subject}: {item.requirement}
                                                    <input
                                                        value={clarificationAnswers[key] || ""}
                                                        onChange={(e) => setClarificationAnswers((prev) => ({
                                                            ...prev,
                                                            [key]: e.target.value,
                                                        }))}
                                                        className="mt-0.5 w-full rounded border px-1.5 py-0.5"
                                                        aria-label={label}
                                                        data-testid={testId}
                                                    />
                                                </label>
                                            ))}
                                            <Button
                                                size="sm"
                                                className="mt-1 h-7 text-xs"
                                                disabled={busy !== null}
                                                data-testid="capability-clarification-submit"
                                                onClick={submitClarification}
                                            >
                                                Submit answers and resume
                                            </Button>
                                        </div>
                                    ) : null}
                                </div>
                            )}
                            {!!result.assessments?.length && (
                                <table className="mt-1 border-collapse">
                                    <thead><tr><th className="border px-2 py-0.5 text-left">Subject</th><th className="border px-2 py-0.5 text-left">Decision</th><th className="border px-2 py-0.5 text-left">Evidence</th></tr></thead>
                                    <tbody>
                                        {result.assessments.map((a: any) => (
                                            <tr key={`${result.execution_id}-${a.subject_id}`}>
                                                <td className="border px-2 py-0.5">{a.subject_id}</td>
                                                <td className="border px-2 py-0.5">{a.decision}</td>
                                                <td className="border px-2 py-0.5 align-top whitespace-normal [overflow-wrap:anywhere]">
                                                    <AssessmentEvidence assessment={a} />
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            )}
                            {!!displayed.length && (
                                <table className="mt-1 border-collapse">
                                    <thead><tr><th className="border px-2 py-0.5 text-left">Row</th>{Object.keys(displayed[0]?.cells || {}).map((c) => <th key={c} className="border px-2 py-0.5 text-left">{c}</th>)}</tr></thead>
                                    <tbody>
                                        {displayed.map((r: any) => (
                                            <tr key={r.row}>
                                                <td className="border px-2 py-0.5">{r.row}</td>
                                                {Object.keys(r.cells || {}).map((c) => <td key={c} className="border px-2 py-0.5">{String(r.cells[c] ?? "")}</td>)}
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            )}
                            {result.edits && (
                                <div className="mt-1">
                                    {result.edits.map((e: any, i: number) => (
                                        <div key={i}>{e.column} row {e.row}: {String(e.before)} → {String(e.readback)} ({e.readback_matches ? "readback matches" : "READBACK MISMATCH"})</div>
                                    ))}
                                </div>
                            )}
                            {result.artifact && (
                                <div className="mt-1 font-mono">artifact: {result.artifact.file_name} · {result.artifact.sha256?.slice(0, 12)}…</div>
                            )}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}
