import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useRouter } from 'next/router';
import Link from 'next/link';
import WorkflowBuilder from '@/components/Automations/WorkflowBuilder';
import { useToast } from '@/components/ui/use-toast';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import { Loader2 } from 'lucide-react';
import { Node, Edge } from 'reactflow';
import { extractApiErrorMessage } from '@/lib/api-error';

const STOCK_INVOICE_TEMPLATE = 'htn_invoice_followup';

const invoiceRequestFingerprint = async (material: string) => {
    const bytes = new TextEncoder().encode(material);
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    const fingerprint = Array.from(new Uint8Array(digest), byte =>
        byte.toString(16).padStart(2, '0')
    ).join('');
    return fingerprint;
};

async function invoiceRequestStorageKey(invoiceNumber: string, token: string | null) {
    const response = await fetch('/api/auth/me', {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        credentials: 'include',
        cache: 'no-store',
    });
    const identity = response.ok ? await response.json().catch((): null => null) : null;
    const scope = [identity?.tenant_id, identity?.workspace_id, identity?.id];
    if (scope.some(value => typeof value !== 'string' || !value.trim())) {
        throw new Error('Invoice launch scope could not be confirmed. Sign in and retry.');
    }
    const prefix = 'atom.invoice-launch.pending.';
    const scopedKey = prefix + 'v2.' + await invoiceRequestFingerprint(
        JSON.stringify([...scope, invoiceNumber])
    );
    // Older entries lack a caller identity. Reusing or replacing one could
    // associate a pending request with the wrong account or create a duplicate.
    if (sessionStorage.getItem(scopedKey) === null &&
        sessionStorage.getItem(prefix + await invoiceRequestFingerprint(invoiceNumber)) !== null) {
        throw new Error('An earlier invoice launch could not be matched to this account. Check its status before retrying.');
    }
    return scopedKey;
}

type InvoiceOwnerOption = { id: string; label: string };

const invoiceRetryUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const invoiceLaunchRequest = (stored: string | null, owner: string | null, startNew: boolean) => {
    if (!stored) return { key: crypto.randomUUID(), owner };
    // Previous releases stored only the request UUID and used the current user.
    const prior = invoiceRetryUuid.test(stored)
        ? { key: stored, owner: null }
        : JSON.parse(stored);
    if (typeof prior?.key !== 'string' || !invoiceRetryUuid.test(prior.key)) {
        throw new Error('The saved invoice retry key is invalid. Check the invoice status before retrying.');
    }
    if (startNew) {
        if (prior.settled !== true) {
            throw new Error('Confirm the current invoice launch before starting another one.');
        }
        return { key: crypto.randomUUID(), owner };
    }
    if (prior.owner !== owner) {
        throw new Error('Retry the same invoice with its original account owner.');
    }
    return { key: prior.key, owner, ...(prior.settled === true ? { settled: true } : {}) };
};

const mapStepTypeToNode = (stepType: string): string => {
    switch (stepType) {
        case 'agent_execution': return 'agent';
        case 'llm_process': return 'ai_node';
        case 'condition': return 'condition';
        case 'trigger': return 'trigger';
        default: return 'action';
    }
};

const PRESERVED_STEP_DATA_FIELDS = [
    'service',
    'action',
    'condition',
    'retry_config',
    'estimated_duration',
    'is_optional',
] as const;

const preservedStepData = (data: Node['data']): Record<string, unknown> => {
    const preserved: Record<string, unknown> = {};
    if (!data || typeof data !== 'object') return preserved;
    for (const field of PRESERVED_STEP_DATA_FIELDS) {
        if (Object.prototype.hasOwnProperty.call(data, field)) {
            preserved[field] = data[field];
        }
    }
    return preserved;
};

type RunResponse = {
    execution_id?: unknown;
    status?: unknown;
    workflow_status?: unknown;
};

const WORKFLOW_HISTORY_ACTIONS = ['created', 'imported', 'updated'] as const;
type WorkflowHistoryAction = (typeof WORKFLOW_HISTORY_ACTIONS)[number];

const WORKFLOW_HISTORY_ACTION_LABELS: Record<WorkflowHistoryAction, string> = {
    created: 'Created',
    imported: 'Imported',
    updated: 'Updated',
};

type WorkflowHistoryItem = {
    auditId: string;
    operationId: string;
    action: WorkflowHistoryAction;
    recordedAt: string;
    targetId: string;
};

type WorkflowHistoryState =
    | { status: 'idle' }
    | { status: 'loading'; templateId: string }
    | { status: 'ready'; templateId: string; items: WorkflowHistoryItem[] }
    | { status: 'unavailable'; templateId: string };

const isWorkflowHistoryAction = (value: unknown): value is WorkflowHistoryAction =>
    typeof value === 'string'
    && (WORKFLOW_HISTORY_ACTIONS as readonly string[]).includes(value);

const parseWorkflowHistory = (
    payload: unknown,
    templateId: string
): WorkflowHistoryItem[] | null => {
    if (!payload || typeof payload !== 'object') return null;
    const items = (payload as { items?: unknown }).items;
    if (!Array.isArray(items)) return null;

    const parsed: WorkflowHistoryItem[] = [];
    for (const value of items) {
        if (!value || typeof value !== 'object') return null;
        const row = value as Record<string, unknown>;
        const targetId = asNonEmptyString(row.target_id);
        if (!targetId) return null;
        // The API is already server scoped, but never render a receipt that
        // names another template than the one currently open.
        if (targetId !== templateId) continue;

        const auditId = asNonEmptyString(row.audit_id);
        const operationId = asNonEmptyString(row.operation_id);
        const recordedAt = asNonEmptyString(row.recorded_at);
        const action = row.action;
        if (!auditId || !operationId || !recordedAt
            || !isWorkflowHistoryAction(action)) {
            return null;
        }
        if (!Number.isFinite(Date.parse(recordedAt))) return null;
        parsed.push({
            auditId,
            operationId,
            action,
            recordedAt,
            targetId,
        });
    }
    return parsed;
};

const formatWorkflowHistoryTime = (recordedAt: string) =>
    new Date(recordedAt).toLocaleString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
    });

const asNonEmptyString = (value: unknown): string | null =>
    typeof value === 'string' && value.trim().length > 0 ? value : null;

const buildRunToast = (data: unknown): { title: string; description: string } => {
    const payload: RunResponse =
        data && typeof data === 'object' ? data as RunResponse : {};
    const executionId = asNonEmptyString(payload.execution_id);
    const status = (
        asNonEmptyString(payload.workflow_status)
        ?? asNonEmptyString(payload.status)
        ?? ''
    ).toLowerCase();
    const execution = executionId ? `Execution ${executionId}` : 'Execution';

    switch (status) {
        case 'completed':
            return {
                title: 'Workflow Completed',
                description: executionId
                    ? `${execution} — status: completed`
                    : 'Workflow completed.',
            };
        case 'failed':
            return {
                title: 'Workflow Failed',
                description: executionId
                    ? `${execution} — status: failed`
                    : 'Workflow failed.',
            };
        case 'attached':
            return {
                title: 'Invoice assignment ready',
                description: 'Open the assignment to continue the invoice follow-up.',
            };
        case 'paused':
        case 'waiting_approval':
            return {
                title: 'Waiting for Approval',
                description: executionId
                    ? `${execution} is waiting for approval; no later step ran.`
                    : 'Workflow is waiting for approval; no later step ran.',
            };
        case 'cancelled':
        case 'canceled':
            return {
                title: 'Workflow Cancelled',
                description: executionId
                    ? `${execution} — status: ${status}`
                    : 'Workflow cancelled.',
            };
        case 'pending':
            return {
                title: 'Workflow Pending',
                description: executionId
                    ? `${execution} — status: ${status}; no step has started.`
                    : 'Workflow pending; no step has started.',
            };
        case 'running':
            return {
                title: 'Workflow Started',
                description: executionId
                    ? `${execution} is running. Approval gates will pause for your OK.`
                    : 'Execution started.',
            };
        default:
            return executionId
                ? {
                    title: 'Execution recorded',
                    description: `${execution} was recorded; status is not yet known.`,
                }
                : {
                    title: 'Response received',
                    description: 'The run response was received; no execution id was returned.',
                };
    }
};

export default function WorkflowEditorPage() {
    const router = useRouter();
    const { id } = router.query;
    const viewedTemplateId = typeof id === 'string' ? id : null;
    const isStockInvoice = id === STOCK_INVOICE_TEMPLATE;
    const receiptExecutionId = isStockInvoice && typeof router.query.execution === 'string'
        ? asNonEmptyString(router.query.execution) : null;
    const [savedReceipt, setSavedReceipt] = useState<{
        executionId: string; status: string; assignmentId: string | null;
        ownerNotice: 'delivered' | 'unverified' | null;
    } | null>(null);
    const [failedReceiptId, setFailedReceiptId] = useState<string | null>(null);

    useEffect(() => {
        if (!receiptExecutionId) return;
        const controller = new AbortController();
        setSavedReceipt(null);
        setFailedReceiptId(null);
        const token = localStorage.getItem('auth_token');
        fetch(`/api/workflow-templates/executions/${encodeURIComponent(receiptExecutionId)}/status`, {
            cache: 'no-store',
            signal: controller.signal,
            headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        }).then(async response => {
            if (!response.ok) throw new Error('Receipt unavailable');
            const receipt = await response.json();
            const status = asNonEmptyString(receipt?.status);
            if (receipt?.success !== true || receipt.execution_id !== receiptExecutionId
                || receipt.workflow_id !== STOCK_INVOICE_TEMPLATE || !status
                || !Object.prototype.hasOwnProperty.call(receipt, 'run_id')) {
                throw new Error('Receipt unavailable');
            }
            const assignmentId = status === 'ATTACHED' ? asNonEmptyString(receipt.run_id) : null;
            const notice = assignmentId ? receipt.owner_notice : null;
            let ownerNotice: 'delivered' | 'unverified' | null = null;
            if (notice != null) {
                ownerNotice = notice.status === 'delivered' && notice.channel === 'in_app'
                    && asNonEmptyString(notice.notification_id)?.trim()
                    ? 'delivered' : 'unverified';
            }
            if (!controller.signal.aborted) {
                setSavedReceipt({ executionId: receiptExecutionId, status, assignmentId, ownerNotice });
            }
        }).catch(() => {
            if (!controller.signal.aborted) setFailedReceiptId(receiptExecutionId);
        });
        return () => controller.abort();
    }, [receiptExecutionId]);
    const { toast } = useToast();
    const [isLoading, setIsLoading] = useState(true);
    const [initialData, setInitialData] = useState<{ nodes: Node[], edges: Edge[] } | undefined>(undefined);
    const [templateName, setTemplateName] = useState('');

    // Stored workflow receipts: read lazily from the editor chrome so the
    // canvas loads and runs exactly as before.
    const [historyOpen, setHistoryOpen] = useState(false);
    const [historyState, setHistoryState] = useState<WorkflowHistoryState>({ status: 'idle' });
    const historyRequestRef = useRef(0);
    const historyOpenRef = useRef(false);
    const historyTemplateRef = useRef<string | null>(null);

    // First-run checklist: required inputs + integration readiness for the
    // imported workflow. Advisory only — never blocks editing.
    const [requiredInputs, setRequiredInputs] = useState<string[]>([]);
    const [missingDeps, setMissingDeps] = useState<string[]>([]);
    const [connectUrls, setConnectUrls] = useState<string[]>([]);
    const [checklistDismissed, setChecklistDismissed] = useState(false);

    // Run flow: parameter entry dialog generated from the template's inputs.
    const [templateInputs, setTemplateInputs] = useState<any[]>([]);
    const [invoiceOwners, setInvoiceOwners] = useState<InvoiceOwnerOption[] | null>(null);
    const [invoiceOwnerError, setInvoiceOwnerError] = useState(false);
    const [invoiceOwner, setInvoiceOwner] = useState('');

    const [runOpen, setRunOpen] = useState(false);
    const [paramValues, setParamValues] = useState<Record<string, string>>({});
    const [isRunning, setIsRunning] = useState(false);
    const [lastRun, setLastRun] = useState<{ id: string; status: string | null; assignmentId?: string | null } | null>(null);
    const [resultsOpen, setResultsOpen] = useState(false);
    const [runResults, setRunResults] = useState<{
        steps: { step_id?: string; step_type?: string; status?: string; notes?: string | null }[];
        outputs: Record<string, any> | null;
        error?: string | null;
    } | null>(null);
    const [resultsError, setResultsError] = useState(false);
    const resultsRequestRef = useRef(0);
    const activeResultsExecutionRef = useRef<string | null>(null);
    const resultsOpenRef = useRef(false);
    const resultsSnapshotRef = useRef<{ executionId: string; terminal: boolean } | null>(null);
    const resultsFetchRef = useRef<{
        requestId: number;
        executionId: string;
        terminal: boolean;
    } | null>(null);

    const fetchWorkflowHistory = useCallback(async (templateId: string) => {
        const requestId = historyRequestRef.current + 1;
        historyRequestRef.current = requestId;
        historyTemplateRef.current = templateId;
        setHistoryState({ status: 'loading', templateId });

        try {
            const token = localStorage.getItem('auth_token');
            const response = await fetch(
                `/api/workflow-templates/${encodeURIComponent(templateId)}/receipts?limit=20`,
                {
                    cache: 'no-store',
                    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}) },
                }
            );
            if (!response.ok) throw new Error('Failed to load workflow history');
            const payload = await response.json();
            if (requestId !== historyRequestRef.current
                || historyTemplateRef.current !== templateId) return;

            const items = parseWorkflowHistory(payload, templateId);
            if (items === null) {
                setHistoryState({ status: 'unavailable', templateId });
                return;
            }
            setHistoryState({ status: 'ready', templateId, items });
        } catch {
            if (requestId !== historyRequestRef.current
                || historyTemplateRef.current !== templateId) return;
            setHistoryState({ status: 'unavailable', templateId });
        }
    }, []);

    const toggleWorkflowHistory = () => {
        if (!viewedTemplateId) return;
        if (historyOpen) {
            historyOpenRef.current = false;
            setHistoryOpen(false);
            return;
        }

        historyOpenRef.current = true;
        historyTemplateRef.current = viewedTemplateId;
        setHistoryOpen(true);
        const hasCurrentHistory = historyState.status !== 'idle'
            && historyState.templateId === viewedTemplateId;
        if (!hasCurrentHistory) {
            void fetchWorkflowHistory(viewedTemplateId);
        }
    };

    const retryWorkflowHistory = () => {
        if (viewedTemplateId) void fetchWorkflowHistory(viewedTemplateId);
    };

    const fetchWorkflow = useCallback(async (workflowId: string) => {
        setIsLoading(true);
        try {
            const token = localStorage.getItem('auth_token');
            const res = await fetch(`/api/workflow-templates/${workflowId}`, {
                headers: {
                    ...(token ? { 'Authorization': `Bearer ${token}` } : {})
                }
            });
            if (!res.ok) throw new Error('Failed to load workflow');

            const template = await res.json();
            setTemplateName(template.name);
            setTemplateInputs(template.inputs || []);
            setRequiredInputs(
                (template.inputs || [])
                    .filter((i: any) => i.required)
                    .map((i: any) => i.label || i.name)
            );

            // Integration readiness (fail-soft; personal starters declare deps).
            fetch(`/api/workflow-templates/${workflowId}/readiness`, {
                headers: { ...(token ? { 'Authorization': `Bearer ${token}` } : {}) }
            })
                .then(r => (r.ok ? r.json() : null))
                .then(d => {
                    if (d && typeof d.ready === 'boolean' && !d.ready) {
                        setMissingDeps(d.missing || []);
                        setConnectUrls(d.connect_urls || []);
                    }
                })
                .catch(() => {});

            // Convert Backend Template -> React Flow Nodes/Edges
            const newNodes: Node[] = [];
            const newEdges: Edge[] = [];

            if (template.steps && template.steps.length > 0) {
                template.steps.forEach((step: any, idx: number) => {
                    // Simple layout strategy: Staggered diagonal
                    newNodes.push({
                        id: step.step_id,
                        type: mapStepTypeToNode(step.step_type),
                        position: { x: 250, y: 100 + (idx * 150) },
                        data: {
                            label: step.name,
                            description: step.description,
                            ...step
                        }
                    });

                    // Edges
                    if (step.depends_on) {
                        step.depends_on.forEach((depId: string) => {
                            newEdges.push({
                                id: `e-${depId}-${step.step_id}`,
                                source: depId,
                                target: step.step_id,
                                type: 'addStepEdge'
                            });
                        });
                    }
                });
            } else {
                // Default start node if empty
                newNodes.push({
                    id: 'start',
                    type: 'trigger',
                    position: { x: 250, y: 50 },
                    data: { label: 'Start Trigger' }
                });
            }

            setInitialData({ nodes: newNodes, edges: newEdges });

        } catch (error) {
            console.error(error);
            toast({ title: 'Error', description: 'Failed to load workflow template', variant: 'error' });
        } finally {
            setIsLoading(false);
        }
    }, [toast]);

    useEffect(() => {
        if (!id) return;
        fetchWorkflow(id as string);
    }, [fetchWorkflow, id]);

    useEffect(() => {
        // A different template must never reuse another template's receipts.
        historyRequestRef.current += 1;
        historyTemplateRef.current = null;
        historyOpenRef.current = false;
        setHistoryOpen(false);
        setHistoryState({ status: 'idle' });
    }, [id]);

    const handleSave = async (data: { nodes: Node[], edges: Edge[] }) => {
        try {
            // Convert React Flow -> Backend JSON
            const steps = data.nodes.map(node => ({
                step_id: node.id,
                name: node.data.label,
                description: node.data.description,
                // Keep the loaded canonical type; only new nodes need the
                // lossy UI node-type mapping.
                step_type: asNonEmptyString(node.data.step_type)
                    ?? mapNodeToStepType(node.type),
                parameters: node.data.parameters || [],
                ...preservedStepData(node.data),
                depends_on: data.edges
                    .filter(e => e.target === node.id)
                    .map(e => e.source)
            }));

            const payload = {
                name: templateName,
                description: "Updated via Visual Editor",
                steps: steps
            };

            const token = localStorage.getItem('auth_token');
            const res = await fetch(`/api/workflow-templates/${id}`, {
                method: 'PUT',
                headers: { 
                    'Content-Type': 'application/json',
                    ...(token ? { 'Authorization': `Bearer ${token}` } : {})
                },
                body: JSON.stringify(payload)
            });

            if (!res.ok) throw new Error('Failed to save to backend');

            toast({ title: 'Saved', description: 'Workflow template updated successfully.' });

            if (historyOpenRef.current && viewedTemplateId) {
                // Keep an open history panel truthful: the save adds an
                // updated receipt next to the original import receipt.
                void fetchWorkflowHistory(viewedTemplateId);
            } else {
                // Cached receipts became historical; the next open reads fresh.
                historyRequestRef.current += 1;
                historyTemplateRef.current = null;
                setHistoryState({ status: 'idle' });
            }

        } catch (error) {
            console.error(error);
            toast({ title: 'Error', description: 'Failed to save workflow', variant: 'error' });
        }
    };

    const mapNodeToStepType = (nodeType: string | undefined): string => {
        switch (nodeType) {
            case 'agent': return 'agent_execution';
            case 'ai_node': return 'llm_process';
            case 'condition': return 'condition';
            case 'trigger': return 'trigger';
            default: return 'action';
        }
    };

    const TERMINAL_STATUSES = new Set([
        'completed', 'success', 'succeeded', 'failed', 'error', 'cancelled', 'canceled', 'partial', 'attached'
    ]);

    const isTerminalStatus = (status: string | null | undefined) =>
        status != null && TERMINAL_STATUSES.has(String(status).toLowerCase());

    const pollExecutionStatus = (executionId: string, attempt = 0) => {
        if (attempt > 20) return;
        const token = localStorage.getItem('auth_token');
        fetch(`/api/workflow-templates/executions/${encodeURIComponent(executionId)}/status`, {
            headers: { ...(token ? { 'Authorization': `Bearer ${token}` } : {}) }
        })
            .then(r => (r.ok ? r.json() : null))
            .then(d => {
                if (!d || !d.status) return;
                // A newer run superseded this poll; never let its status replace it.
                if (activeResultsExecutionRef.current !== executionId) return;
                const terminal = isTerminalStatus(d.status);
                setLastRun(prev =>
                    prev && prev.id === executionId
                        ? { ...prev, status: d.status, assignmentId: asNonEmptyString(d.run_id) }
                        : prev
                );
                if (!terminal) {
                    setTimeout(() => pollExecutionStatus(executionId, attempt + 1), 3000);
                    return;
                }
                if (!resultsOpenRef.current) return;

                const snapshot = resultsSnapshotRef.current;
                const fetchState = resultsFetchRef.current;
                const terminalFetchInFlight =
                    fetchState != null
                    && fetchState.executionId === executionId
                    && fetchState.terminal
                    && fetchState.requestId === resultsRequestRef.current;
                const hasTerminalResults =
                    snapshot != null
                    && snapshot.executionId === executionId
                    && snapshot.terminal;
                // One refresh when the run settles; not a periodic results poll.
                if (!terminalFetchInFlight && !hasTerminalResults) {
                    fetchRunResults(executionId, true);
                }
            })
            .catch(() => {});
    };

    const fetchRunResults = (executionId: string, terminal = false) => {
        const requestId = resultsRequestRef.current + 1;
        resultsRequestRef.current = requestId;
        resultsFetchRef.current = { requestId, executionId, terminal };
        setResultsError(false);

        const token = localStorage.getItem('auth_token');
        fetch(`/api/workflow-templates/executions/${encodeURIComponent(executionId)}/results`, {
            headers: { ...(token ? { 'Authorization': `Bearer ${token}` } : {}) }
        })
            .then(r => {
                if (!r.ok) throw new Error('Failed to load run results');
                return r.json();
            })
            .then(d => {
                if (requestId !== resultsRequestRef.current
                    || activeResultsExecutionRef.current !== executionId) return;
                if (!d) {
                    setResultsError(true);
                    return;
                }
                resultsSnapshotRef.current = { executionId, terminal };
                setRunResults({ steps: d.steps || [], outputs: d.outputs || null });
                if (d.error) {
                    setLastRun(prev => (prev && prev.id === executionId ? { ...prev, status: 'failed' } : prev));
                }
            })
            .catch(() => {
                if (requestId !== resultsRequestRef.current
                    || activeResultsExecutionRef.current !== executionId) return;
                setResultsError(true);
            });
    };

    const toggleResultsPanel = () => {
        if (!lastRun) return;
        const next = !resultsOpen;
        setResultsOpen(next);
        resultsOpenRef.current = next;
        if (!next) return;

        const terminal = isTerminalStatus(lastRun.status);
        const snapshot = resultsSnapshotRef.current;
        const hasOnlyRunningResults =
            terminal
            && !resultsError
            && snapshot != null
            && snapshot.executionId === lastRun.id
            && !snapshot.terminal;
        if ((runResults === null && !resultsError) || hasOnlyRunningResults) {
            fetchRunResults(lastRun.id, terminal);
        }
    };

    useEffect(() => {
        if (!isStockInvoice || !runOpen) return;
        const controller = new AbortController();
        const token = localStorage.getItem('auth_token');
        fetch(`/api/workflow-templates/${STOCK_INVOICE_TEMPLATE}/account-owner-options`, {
            headers: token ? { Authorization: `Bearer ${token}` } : {},
            signal: controller.signal,
        }).then(async response => {
            if (!response.ok) throw new Error('Owner options unavailable');
            const options = await response.json();
            if (!Array.isArray(options) || !options.every(option =>
                typeof option?.id === 'string' && option.id
                && typeof option.label === 'string' && option.label)) {
                throw new Error('Owner options unavailable');
            }
            if (!controller.signal.aborted) setInvoiceOwners(options);
        }).catch(() => {
            if (!controller.signal.aborted) setInvoiceOwnerError(true);
        });
        return () => controller.abort();
    }, [isStockInvoice, runOpen]);

    const openRunDialog = () => {
        setInvoiceOwner('');
        setInvoiceOwners(null);
        setInvoiceOwnerError(false);
        setParamValues(
            Object.fromEntries(
                templateInputs.map(i => [i.name, i.default_value != null ? String(i.default_value) : ''])
            )
        );
        setRunOpen(true);
    };

    const handleRunSubmit = async (startNew = false) => {
        const missing = templateInputs.filter(
            i => i.required && !(paramValues[i.name] ?? '').toString().trim()
                && (i.default_value == null || i.default_value === '')
        );
        if (missing.length > 0) {
            toast({
                title: 'Missing required inputs',
                description: `Please provide: ${missing.map(i => i.label || i.name).join(', ')}`,
                variant: 'error'
            });
            return;
        }

        if (isStockInvoice && (!invoiceOwners || (invoiceOwner
                && !invoiceOwners.some(option => option.id === invoiceOwner)))) return;

        setIsRunning(true);
        try {
            let pendingInvoiceKey: string | undefined;
            let pendingInvoiceValue: string | undefined;
            let requestKey: string | undefined;
            const token = localStorage.getItem('auth_token');
            if (isStockInvoice) {
                pendingInvoiceKey = await invoiceRequestStorageKey(paramValues.invoice_number ?? '', token);
                if (localStorage.getItem('auth_token') !== token) {
                    throw new Error('The signed-in account changed. Retry the invoice launch.');
                }
                const pending = invoiceLaunchRequest(
                    sessionStorage.getItem(pendingInvoiceKey), invoiceOwner || null, startNew);
                requestKey = pending.key;
                pendingInvoiceValue = JSON.stringify(pending);
                sessionStorage.setItem(pendingInvoiceKey, pendingInvoiceValue);
                if (sessionStorage.getItem(pendingInvoiceKey) !== pendingInvoiceValue) {
                    throw new Error('Could not save the invoice retry key. Check browser storage and retry.');
                }
            }

            const res = await fetch(`/api/workflow-templates/${id}/execute`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    ...(requestKey ? { 'Idempotency-Key': requestKey } : {}),
                    ...(token ? { 'Authorization': `Bearer ${token}` } : {})
                },
                body: JSON.stringify(isStockInvoice ? {
                    ...paramValues,
                    account_owner_user_id: invoiceOwner || null,
                } : paramValues)
            });
            const data = await res.json().catch((): null => null);

            if (!res.ok) {
                throw new Error(extractApiErrorMessage(data, 'Execution failed', res.status));
            }

            if (pendingInvoiceKey) {
                const status = asNonEmptyString(data?.workflow_status)?.trim().toLowerCase();
                if (data?.success !== true || !asNonEmptyString(data.execution_id)
                    || !status || (status === 'attached' && !asNonEmptyString(data.run_id))) {
                    throw new Error('Invoice launch could not be confirmed. Retry the same invoice.');
                }
                const receiptStatus = asNonEmptyString(data.status)?.trim().toLowerCase();
                const settled = status === 'attached' || (
                    status === receiptStatus && ['completed', 'failed', 'cancelled'].includes(status)
                );
                if (settled && sessionStorage.getItem(pendingInvoiceKey) === pendingInvoiceValue) {
                    sessionStorage.setItem(pendingInvoiceKey, JSON.stringify({
                        key: requestKey, owner: invoiceOwner || null, settled: true,
                    }));
                }
            }

            toast(buildRunToast(data));
            if (data?.execution_id) {
                // Invalidate any in-flight results request tied to a prior run.
                activeResultsExecutionRef.current = data.execution_id;
                resultsRequestRef.current += 1;
                resultsSnapshotRef.current = null;
                resultsFetchRef.current = null;
                setRunResults(null);
                setResultsError(false);
                setLastRun({
                    id: data.execution_id,
                    status: isStockInvoice ? asNonEmptyString(data.workflow_status) : null,
                    assignmentId: asNonEmptyString(data.run_id),
                });
                pollExecutionStatus(data.execution_id);
                if (resultsOpenRef.current) {
                    fetchRunResults(data.execution_id);
                }
            }
            setRunOpen(false);
        } catch (error) {
            console.error(error);
            toast({
                title: 'Error',
                description: error instanceof Error ? error.message : 'Failed to execute workflow',
                variant: 'error'
            });
        } finally {
            setIsRunning(false);
        }
    };

    if (isLoading) return (
        <div className="flex h-screen items-center justify-center">
            <Loader2 className="w-8 h-8 animate-spin text-purple-600" />
        </div>
    );

    const showChecklist =
        !checklistDismissed &&
        (requiredInputs.length > 0 || missingDeps.length > 0);

    const currentHistory = viewedTemplateId
        && historyState.status !== 'idle'
        && historyState.templateId === viewedTemplateId
        ? historyState
        : null;
    const historyStatus = currentHistory?.status ?? 'idle';
    const historyItems = currentHistory?.status === 'ready' ? currentHistory.items : [];

    return (
        <div className="h-[calc(100vh-64px)] w-full bg-gray-50 dark:bg-gray-800">
            {showChecklist && (
                <div
                  data-testid="first-run-checklist"
                  className="flex flex-col gap-2 border-b border-amber-300 bg-amber-50 px-4 py-3 text-sm dark:border-amber-900/50 dark:bg-amber-950/30 sm:flex-row sm:items-center sm:justify-between"
                >
                    <div className="text-amber-900 dark:text-amber-200">
                        <span className="font-medium">Before first run:</span>{' '}
                        {requiredInputs.length > 0 && (
                            <span>
                                set {requiredInputs.length} required input
                                {requiredInputs.length > 1 ? 's' : ''}
                                {' '}({requiredInputs.join(', ')})
                            </span>
                        )}
                        {requiredInputs.length > 0 && missingDeps.length > 0 && ' · '}
                        {missingDeps.length > 0 && (
                            <span>connect {missingDeps.join(', ')}</span>
                        )}
                    </div>
                    <div className="flex items-center gap-2">
                        {connectUrls.map(url => (
                            <a
                              key={url}
                              href={url}
                              className="rounded-md bg-amber-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-900 dark:bg-amber-700 dark:hover:bg-amber-600"
                            >
                                Connect {decodeURIComponent(url.split('connect=')[1] || '')}
                            </a>
                        ))}
                        <button
                          onClick={() => setChecklistDismissed(true)}
                          className="text-xs font-medium text-amber-700 underline hover:text-amber-900 dark:text-amber-300"
                        >
                            Dismiss
                        </button>
                    </div>
                </div>
            )}
            <section
              aria-label="Workflow history"
              className="border-b border-gray-200 bg-white px-4 py-2 text-sm dark:border-gray-700 dark:bg-gray-900"
            >
                <button
                  type="button"
                  onClick={toggleWorkflowHistory}
                  aria-expanded={historyOpen}
                  className="flex w-full items-center justify-between gap-3 text-left"
                >
                    <span className="font-medium">Workflow history</span>
                    <span className="text-xs text-muted-foreground">
                        {historyOpen ? 'Hide' : 'Show'}
                    </span>
                </button>

                {historyOpen && (
                    <div data-testid="workflow-history-panel" className="mt-2 space-y-2">
                        <p className="text-xs text-muted-foreground">
                            Each receipt describes the workflow at the time of that change.
                        </p>

                        {(historyStatus === 'idle' || historyStatus === 'loading') && (
                            <p role="status" className="text-xs text-muted-foreground">
                                Loading workflow history…
                            </p>
                        )}

                        {historyStatus === 'unavailable' && (
                            <div role="alert" data-testid="workflow-history-error" className="text-xs">
                                <p className="text-muted-foreground">Workflow history is unavailable.</p>
                                <button
                                  type="button"
                                  onClick={retryWorkflowHistory}
                                  className="mt-1 font-medium underline hover:no-underline"
                                >
                                    Retry
                                </button>
                            </div>
                        )}

                        {historyStatus === 'ready' && historyItems.length === 0 && (
                            <p className="text-muted-foreground">No workflow history recorded yet.</p>
                        )}

                        {historyStatus === 'ready' && historyItems.length > 0 && (
                            <ul className="max-h-40 space-y-1 overflow-y-auto">
                                {historyItems.map(item => (
                                    <li
                                      key={item.auditId}
                                      data-testid="workflow-history-item"
                                      className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5"
                                    >
                                        <span className="font-medium">
                                            {WORKFLOW_HISTORY_ACTION_LABELS[item.action]}
                                        </span>
                                        <time
                                          dateTime={item.recordedAt}
                                          className="text-xs text-muted-foreground"
                                        >
                                            {formatWorkflowHistoryTime(item.recordedAt)}
                                        </time>
                                        <span className="font-mono text-xs" title={item.operationId}>
                                            Receipt <span>{item.auditId}</span>
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                )}
            </section>

            <WorkflowBuilder
                initialData={initialData}
                onSave={handleSave}
                workflowId={id as string}
                onRun={openRunDialog}
            />

            <Dialog open={runOpen} onOpenChange={setRunOpen}>
                <DialogContent className="max-w-lg">
                    <DialogHeader>
                        <DialogTitle>Run &quot;{templateName}&quot;</DialogTitle>
                        <DialogDescription>
                            Provide values for this run. Approval gates still pause
                            for your OK before anything sends.
                        </DialogDescription>
                    </DialogHeader>

                    <div className="space-y-4 py-2">
                        {templateInputs.length === 0 && (
                            <p className="text-sm text-muted-foreground">
                                This workflow has no inputs — run as-is.
                            </p>
                        )}
                        {isStockInvoice && (
                            <div className="space-y-1.5">
                                <label className="text-sm font-medium" htmlFor="invoice-account-owner">
                                    Account owner
                                </label>
                                <select
                                    id="invoice-account-owner"
                                    className="w-full h-9 rounded-md border bg-transparent px-3 text-sm"
                                    value={invoiceOwner}
                                    disabled={!invoiceOwners || isRunning}
                                    onChange={event => setInvoiceOwner(event.target.value)}
                                >
                                    <option value="">Use my account</option>
                                    {invoiceOwners?.map(option => (
                                        <option key={option.id} value={option.id}>{option.label}</option>
                                    ))}
                                </select>
                                {invoiceOwnerError && (
                                    <p role="alert">Could not load account owners. Reopen the dialog to retry.</p>
                                )}
                                {!invoiceOwners && !invoiceOwnerError && (
                                    <p role="status">Loading account owners…</p>
                                )}
                            </div>
                        )}
                        {templateInputs.map(input => (
                            <div key={input.name} className="space-y-1.5">
                                <label className="text-sm font-medium" htmlFor={`param-${input.name}`}>
                                    {input.label || input.name}
                                    {input.required && <span className="text-red-500 ml-1">*</span>}
                                </label>
                                {input.description && (
                                    <p className="text-xs text-muted-foreground">{input.description}</p>
                                )}
                                {input.options && input.options.length > 0 ? (
                                    <select
                                        id={`param-${input.name}`}
                                        className="w-full h-9 rounded-md border bg-transparent px-3 text-sm"
                                        value={paramValues[input.name] ?? ''}
                                        onChange={(e) => setParamValues(v => ({ ...v, [input.name]: e.target.value }))}
                                    >
                                        <option value="">Select…</option>
                                        {input.options.map((opt: string) => (
                                            <option key={opt} value={opt}>{opt}</option>
                                        ))}
                                    </select>
                                ) : (
                                    <Input
                                        id={`param-${input.name}`}
                                        type={input.type === 'number' ? 'number' : 'text'}
                                        value={paramValues[input.name] ?? ''}
                                        onChange={(e) => setParamValues(v => ({ ...v, [input.name]: e.target.value }))}
                                    />
                                )}
                            </div>
                        ))}
                    </div>

                    <DialogFooter>
                        <Button variant="outline" onClick={() => setRunOpen(false)}>Cancel</Button>
                        {isStockInvoice && (
                            <Button variant="outline" onClick={() => void handleRunSubmit(true)}
                                disabled={isRunning || !invoiceOwners}>
                                Start a new invoice launch
                            </Button>
                        )}
                        <Button onClick={() => void handleRunSubmit()} disabled={isRunning || (isStockInvoice && !invoiceOwners)}>
                            {isRunning ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : null}
                            {isRunning ? 'Starting…' : 'Run workflow'}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            {receiptExecutionId && (
                <section aria-label="Saved invoice receipt" className="mx-4 my-2 rounded border p-3 text-sm">
                    <h2 className="font-medium">Saved invoice receipt</h2>
                    {savedReceipt?.executionId === receiptExecutionId ? (
                        <>
                            <p>Execution {savedReceipt.executionId}</p>
                            <p>Status {savedReceipt.status}</p>
                            {savedReceipt.ownerNotice === 'delivered' && (
                                <p>Account owner notified in Atom.</p>
                            )}
                            {savedReceipt.ownerNotice === 'unverified' && (
                                <p>Account owner notification could not be verified.</p>
                            )}
                            {savedReceipt.assignmentId && (
                                <Link
                                    className="underline"
                                    href={`/assignments?run=${encodeURIComponent(savedReceipt.assignmentId)}`}
                                >
                                    Open saved assignment history
                                </Link>
                            )}
                        </>
                    ) : failedReceiptId === receiptExecutionId ? (
                        <p role="alert">Could not verify this invoice receipt.</p>
                    ) : (
                        <p role="status">Loading invoice receipt…</p>
                    )}
                </section>
            )}

            {lastRun && (
                <div
                  data-testid="execution-status-chip"
                  className="fixed bottom-4 right-4 z-50 rounded-lg border bg-white px-3 py-2 text-xs shadow-md dark:bg-gray-900 dark:border-gray-700"
                >
                    <button
                      onClick={toggleResultsPanel}
                      className="flex items-center gap-2"
                      title="Toggle step results"
                    >
                        <span className="text-muted-foreground">Last run </span>
                        <span className="font-mono">{lastRun.id.slice(0, 12)}…</span>{' '}
                        <span
                          className={
                            lastRun.status == null
                                ? 'font-medium text-blue-600 dark:text-blue-400'
                                : ['completed', 'success', 'succeeded'].includes(lastRun.status.toLowerCase())
                                  ? 'font-medium text-green-600 dark:text-green-400'
                                  : ['failed', 'error', 'cancelled', 'canceled'].includes(lastRun.status.toLowerCase())
                                    ? 'font-medium text-red-600 dark:text-red-400'
                                    : 'font-medium text-amber-600 dark:text-amber-400'
                          }
                        >
                            {lastRun.status ?? 'starting…'}
                        </span>
                    </button>

                    {isStockInvoice && (
                        <Link
                            className="mt-2 block underline"
                            href={`/workflows/editor/${STOCK_INVOICE_TEMPLATE}?execution=${encodeURIComponent(lastRun.id)}`}
                        >
                            Reopen invoice receipt
                        </Link>
                    )}

                    {lastRun.assignmentId && (
                        <Link
                            className="mt-2 block text-sm font-medium underline"
                            href={`/goal-runs/${encodeURIComponent(lastRun.assignmentId)}`}
                        >
                            Open invoice assignment
                        </Link>
                    )}

                    {resultsOpen && (
                        <div
                          data-testid="execution-results-panel"
                          className="mt-2 max-h-72 w-72 overflow-y-auto border-t pt-2 dark:border-gray-700"
                        >
                            {runResults === null && !resultsError && (
                                <p className="text-muted-foreground">Loading results…</p>
                            )}
                            {resultsError && (
                                <div role="alert" data-testid="execution-results-error">
                                    <p className="text-muted-foreground">Could not load run results.</p>
                                    <button
                                      type="button"
                                      onClick={() => lastRun && fetchRunResults(lastRun.id, isTerminalStatus(lastRun.status))}
                                      className="mt-1 text-xs font-medium underline hover:no-underline"
                                    >
                                        Retry
                                    </button>
                                </div>
                            )}
                            {runResults && runResults.steps.length === 0 && (
                                <p className="text-muted-foreground">No step history recorded.</p>
                            )}
                            {runResults?.steps.map((step, idx) => (
                                <div key={`${step.step_id}-${idx}`} className="mb-1.5 flex items-start justify-between gap-2">
                                    <div className="min-w-0">
                                        <div className="truncate font-mono">{step.step_id || `step-${idx}`}</div>
                                        {step.notes && (
                                            <div className="truncate text-[11px] text-muted-foreground">{step.notes}</div>
                                        )}
                                    </div>
                                    <span
                                      className={
                                        step.status === 'completed' || step.status === 'success'
                                            ? 'font-medium text-green-600 dark:text-green-400'
                                            : step.status === 'failed' || step.status === 'error'
                                              ? 'font-medium text-red-600 dark:text-red-400'
                                              : 'font-medium text-amber-600 dark:text-amber-400'
                                      }
                                    >
                                        {step.status ?? 'unknown'}
                                    </span>
                                </div>
                            ))}
                            {runResults && !runResults.steps.some(s => s.status === 'failed') && runResults.error && (
                                <p className="mt-1 text-[11px] text-red-600 dark:text-red-400">
                                    Error: {runResults.error}
                                </p>
                            )}
                            {runResults?.outputs && (
                                <pre className="mt-2 max-h-32 overflow-auto rounded bg-muted p-2 text-[10px] leading-tight">
                                    {JSON.stringify(runResults.outputs, null, 2).slice(0, 2000)}
                                </pre>
                            )}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}
