'use client';

import React, { useState, useMemo } from 'react';
import {
    History, GitBranch, RefreshCw, GitCompare, ChevronRight, AlertCircle,
    GitCommit, CheckCircle, Clock, User, Eye, RotateCcw
} from 'lucide-react';
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import apiClientDefault, { apiClient as apiClientFromClientModule } from "@/lib/api-client";
import { apiClient as apiClientFromApiModule } from "@/lib/api";

// Use the shared authenticated API helper. The fallback chain keeps the
// component usable whether callers/tests mock api-client or api directly.
const apiClientCandidates: any[] = [
    apiClientFromClientModule,
    apiClientDefault,
    apiClientFromApiModule,
];
const apiClient: {
    get: (url: string, config?: any) => Promise<any>;
    post: (url: string, data?: any, config?: any) => Promise<any>;
} = apiClientCandidates.find(
    (candidate) => candidate && typeof candidate.get === 'function' && typeof candidate.post === 'function'
) || apiClientFromApiModule;

// Version definition (kept compatible with existing callers)
export interface FlowVersion {
    id: string;
    version: string;
    createdAt: string;
    createdBy: string;
    message: string;
    status: 'draft' | 'published' | 'archived';
    changes: {
        nodesAdded: number;
        nodesModified: number;
        nodesRemoved: number;
    };
    nodeCount: number;
    edgeCount: number;
    isCurrent?: boolean;
    versionType?: string;
    changeType?: string;
    tags?: string[];
    parentVersion?: string | null;
    branchName?: string;
    checksum?: string | null;
    hasStats?: boolean;
    hasChangeSummary?: boolean;
}

interface WorkflowOption {
    id: string;
    name: string;
    description?: string;
}

interface ActiveReadback {
    workflow: Record<string, any> | null;
    name: string;
    revision: string;
    activeVersion: string;
}

interface VersionSnapshot {
    name: string;
    description: string;
    version: string;
    nodeCount: number;
    edgeCount: number;
    nodeLabels: string[];
    checksum: string;
    definition: Record<string, any>;
    metadata: Record<string, any>;
}

interface FlowVersionDiff {
    workflowId: string;
    fromVersion: string;
    toVersion: string;
    impactLevel: string;
    addedStepsCount: number;
    removedStepsCount: number;
    modifiedStepsCount: number;
    structuralChanges: string[];
    dependencyChanges: any[];
    parametricChanges: any;
    metadataChanges: any;
}

interface RestoreIssue {
    kind: 'conflict' | 'error' | 'partial' | 'legacy' | 'verification' | 'uncertain';
    title: string;
    message: string;
    httpStatus?: number;
    currentRevision?: string;
    providedRevision?: string;
    activeRestored?: boolean | null;
    historyRecorded?: boolean | null;
    historyFinalized?: boolean | null;
    possibleEffect?: boolean | null;
    code?: string;
}

interface RollbackAnalysis {
    confirmed: boolean;
    kind: 'success' | 'legacy' | 'partial' | 'error';
    message: string;
    activeRestored?: boolean | null;
    historyRecorded?: boolean | null;
    historyFinalized?: boolean | null;
    possibleEffect?: boolean | null;
    revision?: string;
    alreadyRestored?: boolean;
    rollbackVersion?: string;
    targetVersion?: string;
}

// ---------------------------------------------------------------------------
// Response / error helpers
// ---------------------------------------------------------------------------

function normalizeRevision(value: unknown): string {
    let text = String(value ?? '').trim();
    if (text.startsWith('W/')) text = text.slice(2).trim();
    if (text.length >= 2 && text[0] === '"' && text[text.length - 1] === '"') {
        text = text.slice(1, -1);
    }
    return text.trim();
}

function getHeaderValue(headers: any, name: string): string {
    if (!headers) return '';
    if (typeof headers.get === 'function') {
        try {
            const value = headers.get(name) ?? headers.get(name.toLowerCase());
            if (value) return String(value);
        } catch {
            // fall through to plain-object lookup
        }
    }
    const key = Object.keys(headers).find(k => k.toLowerCase() === name.toLowerCase());
    return key ? String(headers[key] ?? '') : '';
}

function getAxiosPayload(response: any): { body: any; meta: any } {
    if (response && typeof response === 'object' && !Array.isArray(response)) {
        const keys = Object.keys(response);
        const wrapperKeys = new Set(['data', 'status', 'statusText', 'headers', 'config', 'request']);
        const allWrapper = keys.length > 0 && keys.every(k => wrapperKeys.has(k));
        const hasMeta = 'status' in response || 'statusText' in response || 'headers' in response || 'config' in response || 'request' in response;
        if ('data' in response && (allWrapper || hasMeta)) {
            return { body: response.data, meta: response };
        }
    }
    return { body: response, meta: null };
}

function unwrapDataEnvelope(payload: any): any {
    let current = payload;
    for (let i = 0; i < 3; i++) {
        if (current && typeof current === 'object' && !Array.isArray(current)) {
            const keys = Object.keys(current);
            const isEnvelope = 'data' in current && current.data !== undefined && (
                'success' in current || 'message' in current || 'error_code' in current ||
                keys.every(k => ['data', 'success', 'message', 'error_code', 'status', 'meta'].includes(k))
            );
            if (isEnvelope) {
                current = current.data;
                continue;
            }
        }
        break;
    }
    return current;
}

function getErrorMessage(error: any): string {
    const info = parseApiError(error);
    return info.message || 'Request failed.';
}

function parseApiError(error: any): {
    httpStatus?: number;
    message: string;
    code?: string;
    error?: string;
    detailStatus?: string;
    reason?: string;
    currentRevision?: string;
    providedRevision?: string;
    activeRestored?: boolean | null;
    historyRecorded?: boolean | null;
    historyFinalized?: boolean | null;
    possibleEffect?: boolean | null;
    rollbackVersion?: string;
    targetVersion?: string;
    operationId?: string;
    isConflict: boolean;
    raw?: any;
} {
    const response = error?.response;
    const httpStatus: number | undefined = response?.status;
    let body: any = response?.data ?? error?.data ?? null;
    if (typeof body === 'string') {
        try { body = JSON.parse(body); } catch { /* keep string */ }
    }
    let detail: any = body;
    if (body && typeof body === 'object') {
        if ('detail' in body) detail = body.detail;
        else if (body.error && typeof body.error === 'object') detail = body.error;
        else if (body.data && typeof body.data === 'object' && Object.keys(body).every(k => ['data', 'success', 'message'].includes(k))) detail = body.data;
    }
    if (typeof detail === 'string') {
        const trimmed = detail.trim();
        if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
            try { detail = JSON.parse(trimmed); } catch { /* keep string */ }
        }
    }
    if (detail && typeof detail === 'object' && typeof detail.detail === 'string') {
        detail = detail.detail;
    }
    const detailObject = detail && typeof detail === 'object' && !Array.isArray(detail) ? detail : null;
    const message = typeof detail === 'string'
        ? detail
        : String(
            detailObject?.message ??
            detailObject?.error ??
            detailObject?.reason ??
            error?.message ??
            'Request failed.'
        );
    const codeValue = detailObject?.code ?? detailObject?.error;
    const reasonValue = detailObject?.reason;
    const detailStatusValue = detailObject?.status;
    const http = httpStatus ?? (error?.status as number | undefined);
    const currentRevision = detailObject?.current_revision ?? detailObject?.currentRevision;
    const codeText = String(codeValue ?? '');
    const errorText = String(detailObject?.error ?? '');
    const reasonText = String(reasonValue ?? '');
    const detailStatusText = String(detailStatusValue ?? '');
    const isRevisionConflict = codeText.includes('stale_revision') ||
        codeText.includes('revision_conflict') ||
        errorText.includes('workflow_revision_conflict') ||
        errorText.includes('conflicting_revision_preconditions') ||
        errorText.includes('stale_revision') ||
        reasonText.includes('stale_revision') ||
        detailStatusText === 'stale' ||
        currentRevision !== undefined ||
        ((http === 409 || http === 400) && !errorText && !codeText && /conflict|precondition|revision/i.test(message));
    const isConflict = (http === 409 || http === 400) && isRevisionConflict;
    return {
        httpStatus: http,
        message,
        code: codeValue !== undefined ? String(codeValue) : undefined,
        error: detailObject?.error !== undefined ? String(detailObject.error) : undefined,
        detailStatus: detailStatusValue !== undefined ? String(detailStatusValue) : undefined,
        reason: reasonValue !== undefined ? String(reasonValue) : undefined,
        currentRevision: currentRevision !== undefined && currentRevision !== null ? String(currentRevision) : undefined,
        providedRevision: detailObject?.provided_revision !== undefined && detailObject?.provided_revision !== null
            ? String(detailObject.provided_revision)
            : undefined,
        activeRestored: detailObject && 'active_restored' in detailObject ? detailObject.active_restored : undefined,
        historyRecorded: detailObject && 'history_recorded' in detailObject ? detailObject.history_recorded : undefined,
        historyFinalized: detailObject && 'history_finalized' in detailObject ? detailObject.history_finalized : undefined,
        possibleEffect: detailObject && 'possible_effect' in detailObject ? detailObject.possible_effect : undefined,
        rollbackVersion: detailObject?.rollback_version !== undefined ? String(detailObject.rollback_version) : undefined,
        targetVersion: detailObject?.target_version !== undefined ? String(detailObject.target_version) : undefined,
        operationId: detailObject?.operation_id !== undefined ? String(detailObject.operation_id) : undefined,
        isConflict,
        raw: detail,
    };
}

function extractRevision(meta: any, ...candidates: any[]): string {
    const headerEtag = normalizeRevision(getHeaderValue(meta?.headers, 'etag'));
    if (headerEtag) return headerEtag;
    for (const candidate of candidates) {
        if (!candidate || typeof candidate !== 'object') continue;
        for (const key of ['etag', 'revision', '_revision', 'active_revision', 'activeRevision', 'current_revision', 'currentRevision']) {
            const value = normalizeRevision(candidate[key]);
            if (value) return value;
        }
    }
    return '';
}

function extractActivePayload(response: any): ActiveReadback {
    const { body, meta } = getAxiosPayload(response);
    const candidates: any[] = [body];
    let payload = unwrapDataEnvelope(body);
    if (payload !== body) candidates.push(payload);

    // Unwrap active-workflow containers while retaining wrapper metadata
    // (revision/active_version fields) alongside the nested workflow row.
    let wrapperFields: Record<string, any> = {};
    for (let depth = 0; depth < 4; depth++) {
        if (!payload || typeof payload !== 'object' || Array.isArray(payload)) break;
        candidates.push(payload);
        const record = payload as Record<string, any>;
        let nestedKey = ['workflow', 'workflow_data', 'workflowData'].find(key => {
            const value = record[key];
            return value && typeof value === 'object' && !Array.isArray(value);
        });
        if (!nestedKey) {
            const looksLikeWorkflow = Array.isArray(record.nodes) || Array.isArray(record.steps) ||
                Array.isArray(record.connections) || 'name' in record || 'version' in record ||
                'active_version' in record || 'current_version' in record ||
                'activeVersion' in record || 'currentVersion' in record;
            if (!looksLikeWorkflow && record.data && typeof record.data === 'object' && !Array.isArray(record.data)) {
                nestedKey = 'data';
            }
        }
        if (!nestedKey) break;
        const outerFields: Record<string, any> = {};
        for (const [key, value] of Object.entries(payload as Record<string, any>)) {
            if (key !== nestedKey) outerFields[key] = value;
        }
        wrapperFields = { ...wrapperFields, ...outerFields };
        payload = (payload as Record<string, any>)[nestedKey];
    }
    if (payload && typeof payload === 'object' && !Array.isArray(payload)) {
        candidates.push(payload);
    }
    const workflow = payload && typeof payload === 'object' && !Array.isArray(payload)
        ? { ...wrapperFields, ...(payload as Record<string, any>) }
        : (Object.keys(wrapperFields).length > 0 ? { ...wrapperFields } : null);
    const revision = extractRevision(meta, response, ...candidates, workflow, body);
    const activeVersionRaw = workflow?.active_version ?? workflow?.current_version ??
        workflow?.activeVersion ?? workflow?.currentVersion ?? workflow?.version;
    const activeVersion = activeVersionRaw !== undefined && activeVersionRaw !== null && activeVersionRaw !== ''
        ? String(activeVersionRaw)
        : '';
    const name = workflow?.name ?? workflow?.title ?? workflow?.workflow_name ?? '';
    return {
        workflow,
        name: String(name || ''),
        revision,
        activeVersion,
    };
}

function extractWorkflowOptions(response: any): WorkflowOption[] {
    const { body } = getAxiosPayload(response);
    const payload = unwrapDataEnvelope(body);
    const findList = (value: any, depth = 0): any[] | null => {
        if (Array.isArray(value)) return value;
        if (!value || typeof value !== 'object' || depth > 4) return null;
        for (const key of ['workflows', 'items', 'results', 'flows', 'records', 'data']) {
            if (key in value) {
                const found = findList((value as Record<string, any>)[key], depth + 1);
                if (found) return found;
            }
        }
        return null;
    };
    const items = findList(payload) ?? (body !== payload ? findList(body) : null);
    if (!items) throw new Error('Unexpected workflow list response.');
    return items
        .map((raw: any): WorkflowOption => {
            if (typeof raw === 'string') return { id: raw, name: raw };
            const id = String(raw?.id ?? raw?.workflow_id ?? raw?.workflowId ?? raw?.slug ?? '').trim();
            const name = String(raw?.name ?? raw?.title ?? raw?.workflow_name ?? raw?.label ?? id).trim();
            return {
                id,
                name: name || id,
                description: raw?.description ? String(raw.description) : undefined,
            };
        })
        .filter(item => Boolean(item.id));
}

function extractHistoryItems(response: any): any[] {
    const { body } = getAxiosPayload(response);
    const findHistoryList = (value: any, depth = 0): any[] | null => {
        if (Array.isArray(value)) return value;
        if (!value || typeof value !== 'object' || depth > 4) return null;
        for (const key of ['versions', 'items', 'history', 'results', 'records', 'data']) {
            if (key in value) {
                const found = findHistoryList((value as Record<string, any>)[key], depth + 1);
                if (found) return found;
            }
        }
        return null;
    };
    const payload = unwrapDataEnvelope(body);
    const items = findHistoryList(payload) ?? (body !== payload ? findHistoryList(body) : null);
    if (items) return items;
    throw new Error('Unexpected version history response.');
}

function toNullableCount(value: any): number | null {
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string' && value.trim() !== '') {
        const parsed = Number(value);
        if (Number.isFinite(parsed)) return parsed;
    }
    return null;
}

function toCount(value: any): number {
    return toNullableCount(value) ?? 0;
}

function normalizeVersionRecord(raw: any, index: number): FlowVersion | null {
    if (!raw || typeof raw !== 'object') return null;
    const version = String(raw.version ?? raw.version_number ?? raw.id ?? '').trim();
    if (!version) return null;
    const changesRaw = raw.changes && typeof raw.changes === 'object' ? raw.changes : {};
    const addedRaw = raw.added_steps_count ?? raw.addedStepsCount ?? raw.nodes_added ?? raw.nodesAdded ?? changesRaw.nodesAdded ?? changesRaw.added;
    const removedRaw = raw.removed_steps_count ?? raw.removedStepsCount ?? raw.nodes_removed ?? raw.nodesRemoved ?? changesRaw.nodesRemoved ?? changesRaw.removed;
    const modifiedRaw = raw.modified_steps_count ?? raw.modifiedStepsCount ?? raw.nodes_modified ?? raw.nodesModified ?? changesRaw.nodesModified ?? changesRaw.modified;
    const hasChangeSummary = [addedRaw, removedRaw, modifiedRaw].some(value => value !== undefined && value !== null && value !== '');
    const nodeCountRaw = raw.node_count ?? raw.nodeCount ?? raw.nodes_count ?? raw.nodesCount ?? raw.stats?.node_count ?? raw.stats?.nodeCount;
    const edgeCountRaw = raw.edge_count ?? raw.edgeCount ?? raw.edges_count ?? raw.edgesCount ?? raw.stats?.edge_count ?? raw.stats?.edgeCount;
    const nodeCount = toNullableCount(nodeCountRaw);
    const edgeCount = toNullableCount(edgeCountRaw);
    const hasStats = nodeCount !== null || edgeCount !== null;
    const versionType = raw.version_type !== undefined ? String(raw.version_type) : undefined;
    const rawStatus = typeof raw.status === 'string' ? raw.status : '';
    let status: FlowVersion['status'] = 'archived';
    if (rawStatus === 'published' || rawStatus === 'draft' || rawStatus === 'archived') {
        status = rawStatus;
    } else if (versionType === 'draft') {
        status = 'draft';
    }
    return {
        id: version,
        version,
        createdAt: String(raw.created_at ?? raw.createdAt ?? raw.timestamp ?? ''),
        createdBy: String(raw.created_by ?? raw.createdBy ?? raw.user_id ?? raw.userId ?? 'Unknown'),
        message: String(raw.commit_message ?? raw.commitMessage ?? raw.message ?? raw.change_description ?? ''),
        status,
        changes: {
            nodesAdded: toCount(addedRaw),
            nodesModified: toCount(modifiedRaw),
            nodesRemoved: toCount(removedRaw),
        },
        nodeCount: nodeCount ?? 0,
        edgeCount: edgeCount ?? 0,
        isCurrent: false,
        versionType,
        changeType: raw.change_type !== undefined ? String(raw.change_type) : undefined,
        tags: Array.isArray(raw.tags) ? raw.tags.map((tag: any) => String(tag)) : [],
        parentVersion: raw.parent_version !== undefined && raw.parent_version !== null ? String(raw.parent_version) : null,
        branchName: raw.branch_name !== undefined ? String(raw.branch_name) : undefined,
        checksum: raw.checksum !== undefined && raw.checksum !== null ? String(raw.checksum) : null,
        hasStats,
        hasChangeSummary,
    };
}

function extractVersionSnapshot(response: any, requestedVersion: string): VersionSnapshot {
    const { body } = getAxiosPayload(response);
    let payload = unwrapDataEnvelope(body);
    if (payload && typeof payload === 'object' && !Array.isArray(payload) && payload.data && typeof payload.data === 'object' && !Array.isArray(payload.data)) {
        if (!('workflow_data' in payload) && !('workflowData' in payload) && !('workflow' in payload) && !('snapshot' in payload) && !('nodes' in payload) && !('steps' in payload) && !('name' in payload)) {
            payload = unwrapDataEnvelope(payload.data);
        }
    }
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
        throw new Error('Unexpected version data response.');
    }
    let definition: any = payload.workflow_data ?? payload.workflowData ?? payload.workflow ?? payload.snapshot ?? null;
    let metadata: any = payload.metadata && typeof payload.metadata === 'object' ? payload.metadata : {};
    if (!definition || typeof definition !== 'object' || Array.isArray(definition)) {
        if (payload.nodes || payload.steps || payload.connections || payload.edges || payload.name) {
            definition = payload;
            metadata = {};
        } else {
            throw new Error('This version does not contain a workflow definition.');
        }
    }
    if ((!metadata || Object.keys(metadata).length === 0) && definition.metadata && typeof definition.metadata === 'object') {
        metadata = definition.metadata;
    }
    const nodes = Array.isArray(definition.nodes) ? definition.nodes : (Array.isArray(metadata.nodes) ? metadata.nodes : []);
    const steps = Array.isArray(definition.steps) ? definition.steps : [];
    const connections = Array.isArray(definition.connections)
        ? definition.connections
        : (Array.isArray(definition.edges)
            ? definition.edges
            : (Array.isArray(metadata.connections) ? metadata.connections : []));
    const nodeCount = nodes.length > 0 ? nodes.length : steps.length;
    const nodeSource = nodes.length > 0 ? nodes : steps;
    const nodeLabels = nodeSource.map((node: any, idx: number) => String(
        node?.title ?? node?.name ?? node?.label ?? node?.id ?? `Node ${idx + 1}`
    ));
    return {
        name: String(definition.name ?? metadata.name ?? payload.name ?? ''),
        description: String(definition.description ?? metadata.description ?? payload.description ?? ''),
        version: String(definition.version ?? metadata.version ?? payload.version ?? requestedVersion),
        nodeCount,
        edgeCount: connections.length,
        nodeLabels,
        checksum: payload.checksum !== undefined && payload.checksum !== null ? String(payload.checksum) : '',
        definition,
        metadata,
    };
}

function hasKeys(value: any): boolean {
    if (value === null || value === undefined) return false;
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === 'object') return Object.keys(value).length > 0;
    return false;
}

function formatChangeValue(value: any): string {
    if (typeof value === 'string') return value;
    try { return JSON.stringify(value); } catch { return String(value); }
}

function extractVersionDiff(response: any, workflowId: string, fromVersion: string, toVersion: string): FlowVersionDiff {
    const { body } = getAxiosPayload(response);
    let payload = unwrapDataEnvelope(body);
    if (payload && typeof payload === 'object' && !Array.isArray(payload) &&
        payload.diff && typeof payload.diff === 'object' && payload.from_version === undefined && payload.added_steps_count === undefined) {
        payload = payload.diff;
    }
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
        throw new Error('Unexpected version comparison response.');
    }
    const structuralRaw = payload.structural_changes ?? payload.structuralChanges;
    const dependencyRaw = payload.dependency_changes ?? payload.dependencyChanges;
    return {
        workflowId: String(payload.workflow_id ?? payload.workflowId ?? workflowId),
        fromVersion: String(payload.from_version ?? payload.fromVersion ?? fromVersion),
        toVersion: String(payload.to_version ?? payload.toVersion ?? toVersion),
        impactLevel: String(payload.impact_level ?? payload.impactLevel ?? 'unknown'),
        addedStepsCount: toCount(payload.added_steps_count ?? payload.addedStepsCount),
        removedStepsCount: toCount(payload.removed_steps_count ?? payload.removedStepsCount),
        modifiedStepsCount: toCount(payload.modified_steps_count ?? payload.modifiedStepsCount),
        structuralChanges: Array.isArray(structuralRaw) ? structuralRaw.map(formatChangeValue) : [],
        dependencyChanges: Array.isArray(dependencyRaw) ? dependencyRaw : [],
        parametricChanges: payload.parametric_changes ?? payload.parametricChanges ?? {},
        metadataChanges: payload.metadata_changes ?? payload.metadataChanges ?? {},
    };
}

function extractRollbackResponse(response: any): { outer: any; data: any } {
    const { body } = getAxiosPayload(response);
    const outer = body;
    let data = body;
    if (body && typeof body === 'object' && !Array.isArray(body) &&
        body.data !== undefined && body.data !== null && typeof body.data === 'object' && !Array.isArray(body.data)) {
        const inner = body.data;
        const topHasActiveRestored = 'active_restored' in body || 'activeRestored' in body;
        const innerLooksLikeRollback = 'active_restored' in inner || 'activeRestored' in inner ||
            'status' in inner || 'rollback_version' in inner || 'target_version' in inner || 'workflow_id' in inner;
        const onlyEnvelopeKeys = Object.keys(body).every(k => ['data', 'success', 'message', 'error_code', 'meta'].includes(k));
        if (!topHasActiveRestored && (innerLooksLikeRollback || onlyEnvelopeKeys || 'success' in body || 'message' in body)) {
            data = inner;
        }
    }
    return { outer, data };
}

function analyzeRollbackResponse(response: any): RollbackAnalysis {
    const { outer, data } = extractRollbackResponse(response);
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
        return {
            confirmed: false,
            kind: 'error',
            message: 'Server returned an unexpected rollback response; no success is claimed.',
        };
    }
    const activeRestored = data.active_restored ?? data.activeRestored;
    const detailStatus = data.status !== undefined ? String(data.status) : undefined;
    const historyFinalized = data.history_finalized ?? data.historyFinalized;
    const historyRecorded = data.history_recorded ?? data.historyRecorded;
    const possibleEffect = data.possible_effect ?? data.possibleEffect;
    const explicitFailure = outer?.success === false || data.success === false || Boolean(data.error);
    const serverMessage = typeof data.message === 'string'
        ? data.message
        : (typeof outer?.message === 'string' ? outer.message : '');
    const revision = normalizeRevision(
        data.revision ?? data.active_revision ?? data.activeRevision ?? data.active_after_revision ?? data.activeAfterRevision
    );
    const base = {
        activeRestored: activeRestored === undefined ? undefined : (activeRestored === null ? null : Boolean(activeRestored)),
        historyRecorded: historyRecorded === undefined ? undefined : (historyRecorded === null ? null : Boolean(historyRecorded)),
        historyFinalized: historyFinalized === undefined ? undefined : (historyFinalized === null ? null : Boolean(historyFinalized)),
        possibleEffect: possibleEffect === undefined ? undefined : (possibleEffect === null ? null : Boolean(possibleEffect)),
        revision: revision || undefined,
        alreadyRestored: data.already_restored === true || data.alreadyRestored === true,
        rollbackVersion: data.rollback_version !== undefined ? String(data.rollback_version) : undefined,
        targetVersion: data.target_version !== undefined ? String(data.target_version) : undefined,
    };
    if (!explicitFailure &&
        activeRestored === true &&
        detailStatus === 'active_restored' &&
        historyFinalized !== false &&
        historyRecorded !== false) {
        return {
            ...base,
            confirmed: true,
            kind: 'success',
            message: serverMessage || 'Active workflow definition restored.',
        };
    }
    if (activeRestored === true) {
        return {
            ...base,
            confirmed: false,
            kind: 'partial',
            message: serverMessage || `The server reported the active definition was restored, but the rollback history was not finalized (history_recorded=${String(historyRecorded)}, history_finalized=${String(historyFinalized)}). This is a partial effect, not a confirmed success.`,
        };
    }
    if (activeRestored === false) {
        const historyNote = historyRecorded === true
            ? ' A historical rollback revision was recorded, but the active definition was NOT restored.'
            : ' The active workflow definition was NOT restored.';
        return {
            ...base,
            confirmed: false,
            kind: (possibleEffect === true || historyRecorded === true) ? 'partial' : 'error',
            message: serverMessage || `The server did not restore the active workflow definition.${historyNote}`,
        };
    }
    if (detailStatus && detailStatus !== 'active_restored') {
        return {
            ...base,
            confirmed: false,
            kind: possibleEffect === true ? 'partial' : 'legacy',
            message: serverMessage
                ? `${serverMessage} (server status: ${detailStatus})`
                : `Server returned status "${detailStatus}" without confirming that the active workflow definition was restored. No success is claimed.`,
        };
    }
    return {
        ...base,
        confirmed: false,
        kind: 'legacy',
        message: 'The server returned a history-only response without confirming that the active workflow definition was restored. No success is claimed.',
    };
}

function verifyActiveReadback(
    readback: ActiveReadback,
    analysis: RollbackAnalysis,
    target: FlowVersion,
    previousRevision: string,
): { ok: boolean; message: string } {
    if (!readback.workflow) {
        return { ok: false, message: 'The active workflow readback did not include a workflow definition.' };
    }
    const expectedRevision = normalizeRevision(analysis.revision);
    const actualRevision = normalizeRevision(readback.revision);
    if (expectedRevision) {
        if (!actualRevision) {
            return {
                ok: false,
                message: `Active workflow readback did not include the restore response revision ${expectedRevision}.`,
            };
        }
        if (actualRevision !== expectedRevision) {
            return {
                ok: false,
                message: `Active workflow readback revision ${actualRevision} does not match the restore response revision ${expectedRevision}.`,
            };
        }
        return { ok: true, message: 'Active readback matched the restored revision.' };
    }
    if (readback.activeVersion) {
        if (String(readback.activeVersion) === String(target.version)) {
            return { ok: true, message: 'Active readback matched the restored target version.' };
        }
        return {
            ok: false,
            message: `Active workflow readback is at version ${readback.activeVersion}, not target version ${target.version}.`,
        };
    }
    if (!actualRevision) {
        return { ok: false, message: 'Active workflow readback did not include a revision or active version to verify.' };
    }
    if (previousRevision && actualRevision === previousRevision) {
        return { ok: false, message: 'Active workflow revision did not change after restore.' };
    }
    return {
        ok: false,
        message: `Active workflow readback revision ${actualRevision} changed after restore, but it did not include target version ${target.version} evidence to verify.`,
    };
}

// ---------------------------------------------------------------------------
// API operations (all through the shared authenticated apiClient)
// ---------------------------------------------------------------------------

async function fetchWorkflowList(): Promise<WorkflowOption[]> {
    const response = await apiClient.get('/api/v1/workflows/workflows');
    return extractWorkflowOptions(response);
}

async function fetchActiveReadback(flowId: string): Promise<ActiveReadback> {
    const response = await apiClient.get(`/api/v1/workflows/workflows/${encodeURIComponent(flowId)}`);
    const readback = extractActivePayload(response);
    if (!readback.workflow) {
        throw new Error('Active workflow response did not include a workflow definition.');
    }
    return readback;
}

async function fetchHistoryRecords(flowId: string): Promise<any[]> {
    const response = await apiClient.get(`/api/v1/workflows/${encodeURIComponent(flowId)}/versions`);
    return extractHistoryItems(response);
}

async function fetchVersionSnapshot(flowId: string, version: string): Promise<VersionSnapshot> {
    const response = await apiClient.get(
        `/api/v1/workflows/${encodeURIComponent(flowId)}/versions/${encodeURIComponent(version)}/data`
    );
    return extractVersionSnapshot(response, version);
}

async function fetchVersionDiff(flowId: string, fromVersion: string, toVersion: string): Promise<FlowVersionDiff> {
    const response = await apiClient.get(
        `/api/v1/workflows/${encodeURIComponent(flowId)}/versions/compare?from_version=${encodeURIComponent(fromVersion)}&to_version=${encodeURIComponent(toVersion)}`
    );
    return extractVersionDiff(response, flowId, fromVersion, toVersion);
}

function mapHistoryRecords(records: any[]): FlowVersion[] {
    return records
        .map((record, index) => normalizeVersionRecord(record, index))
        .filter((version): version is FlowVersion => version !== null);
}

function formatDate(dateStr: string): string {
    if (!dateStr) return 'Unknown date';
    const date = new Date(dateStr);
    if (Number.isNaN(date.getTime())) return dateStr;
    return date.toLocaleDateString('en-US', {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
    });
}

function getChangeSummary(changes: FlowVersion['changes']): string {
    const parts: string[] = [];
    if (changes.nodesAdded > 0) parts.push(`+${changes.nodesAdded}`);
    if (changes.nodesModified > 0) parts.push(`~${changes.nodesModified}`);
    if (changes.nodesRemoved > 0) parts.push(`-${changes.nodesRemoved}`);
    return parts.join(' ');
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

interface FlowVersioningProps {
    flowId?: string;
    flowName?: string;
    onRestoreVersion?: (version: FlowVersion) => void;
    onViewVersion?: (version: FlowVersion) => void;
    onCompareVersions?: (v1: FlowVersion, v2: FlowVersion) => void;
    onWorkflowChange?: (workflowId: string) => void;
    className?: string;
}

const FlowVersioning: React.FC<FlowVersioningProps> = ({
    flowId,
    flowName,
    onRestoreVersion,
    onViewVersion,
    onCompareVersions,
    onWorkflowChange,
    className
}) => {
    const [workflows, setWorkflows] = useState<WorkflowOption[]>([]);
    const [workflowsLoading, setWorkflowsLoading] = useState(!flowId);
    const [workflowsError, setWorkflowsError] = useState<string | null>(null);

    const [selectedWorkflowId, setSelectedWorkflowId] = useState<string>(flowId || '');
    const [activeWorkflow, setActiveWorkflow] = useState<ActiveReadback | null>(null);
    const [versions, setVersions] = useState<FlowVersion[]>([]);
    const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
    const [activeLoading, setActiveLoading] = useState(false);
    const [historyLoading, setHistoryLoading] = useState(false);
    const [activeError, setActiveError] = useState<string | null>(null);
    const [historyError, setHistoryError] = useState<string | null>(null);

    const [compareMode, setCompareMode] = useState(false);
    const [compareWith, setCompareWith] = useState<FlowVersion | null>(null);
    const [compareLoading, setCompareLoading] = useState(false);
    const [compareError, setCompareError] = useState<string | null>(null);
    const [compareResult, setCompareResult] = useState<{ from: FlowVersion; to: FlowVersion; diff: FlowVersionDiff } | null>(null);

    const [restoreTargetId, setRestoreTargetId] = useState<string | null>(null);
    const [restoreReason, setRestoreReason] = useState('');
    const [restoring, setRestoring] = useState(false);
    const [restoreError, setRestoreError] = useState<RestoreIssue | null>(null);
    const [restoreSuccess, setRestoreSuccess] = useState<string | null>(null);

    const [snapshotByVersion, setSnapshotByVersion] = useState<Record<string, VersionSnapshot>>({});
    const [snapshotErrorByVersion, setSnapshotErrorByVersion] = useState<Record<string, string>>({});
    const [snapshotLoadingVersion, setSnapshotLoadingVersion] = useState<string | null>(null);

    const mountedRef = React.useRef(true);
    const requestSeqRef = React.useRef(0);

    React.useEffect(() => {
        mountedRef.current = true;
        return () => { mountedRef.current = false; };
    }, []);

    const effectiveFlowId = selectedWorkflowId || '';
    const activeRevision = normalizeRevision(activeWorkflow?.revision);
    const activeVersion = activeWorkflow?.activeVersion || '';

    const displayedVersions = useMemo<FlowVersion[]>(() => versions.map(version => ({
        ...version,
        isCurrent: Boolean(activeVersion && version.version === activeVersion),
    })), [versions, activeVersion]);

    const selectedVersion = useMemo(
        () => displayedVersions.find(version => version.id === selectedVersionId) || null,
        [displayedVersions, selectedVersionId]
    );

    const displayName = flowName ||
        activeWorkflow?.name ||
        workflows.find(workflow => workflow.id === effectiveFlowId)?.name ||
        effectiveFlowId ||
        'Select a workflow';

    const loadWorkflows = React.useCallback(async () => {
        setWorkflowsLoading(true);
        setWorkflowsError(null);
        try {
            const items = await fetchWorkflowList();
            if (!mountedRef.current) return;
            setWorkflows(items);
        } catch (error) {
            if (!mountedRef.current) return;
            setWorkflowsError(getErrorMessage(error));
        } finally {
            if (mountedRef.current) setWorkflowsLoading(false);
        }
    }, []);

    const loadWorkflowData = React.useCallback(async (targetFlowId: string) => {
        if (!targetFlowId) return;
        const seq = ++requestSeqRef.current;
        setActiveLoading(true);
        setHistoryLoading(true);
        setActiveError(null);
        setHistoryError(null);
        const [activeResult, historyResult] = await Promise.allSettled([
            fetchActiveReadback(targetFlowId),
            fetchHistoryRecords(targetFlowId),
        ]);
        if (!mountedRef.current || seq !== requestSeqRef.current) return;
        if (activeResult.status === 'fulfilled') {
            setActiveWorkflow(activeResult.value);
            setActiveError(null);
        } else {
            setActiveWorkflow(null);
            setActiveError(getErrorMessage(activeResult.reason));
        }
        if (historyResult.status === 'fulfilled') {
            const mapped = mapHistoryRecords(historyResult.value);
            setVersions(mapped);
            setHistoryError(null);
            setSelectedVersionId(previous => (previous && mapped.some(version => version.id === previous) ? previous : null));
        } else {
            setHistoryError(getErrorMessage(historyResult.reason));
        }
        setActiveLoading(false);
        setHistoryLoading(false);
    }, []);

    React.useEffect(() => {
        setSelectedWorkflowId(flowId || '');
    }, [flowId]);

    React.useEffect(() => {
        if (!flowId) {
            loadWorkflows();
        }
    }, [flowId, loadWorkflows]);

    React.useEffect(() => {
        requestSeqRef.current += 1;
        const seq = requestSeqRef.current;
        // Reset per-flow UI state before loading a different workflow.
        setSelectedVersionId(null);
        setVersions([]);
        setActiveWorkflow(null);
        setActiveError(null);
        setHistoryError(null);
        setRestoreTargetId(null);
        setRestoreReason('');
        setRestoring(false);
        setRestoreError(null);
        setRestoreSuccess(null);
        setCompareMode(false);
        setCompareWith(null);
        setCompareLoading(false);
        setCompareError(null);
        setCompareResult(null);
        setSnapshotByVersion({});
        setSnapshotErrorByVersion({});
        setSnapshotLoadingVersion(null);

        if (!effectiveFlowId) {
            setActiveLoading(false);
            setHistoryLoading(false);
            return;
        }
        // loadWorkflowData increments the sequence itself; keep the reset guarded
        // against its own call by invoking after the reset.
        void (async () => {
            if (seq !== requestSeqRef.current) return;
            await loadWorkflowData(effectiveFlowId);
        })();
    }, [effectiveFlowId, loadWorkflowData]);

    const reloadHistoryOnly = React.useCallback(async (targetFlowId: string): Promise<FlowVersion[]> => {
        const records = await fetchHistoryRecords(targetFlowId);
        const mapped = mapHistoryRecords(records);
        if (mountedRef.current) {
            setVersions(mapped);
            setHistoryError(null);
            setSelectedVersionId(previous => (previous && mapped.some(version => version.id === previous) ? previous : null));
        }
        return mapped;
    }, []);

    const reconcileAfterUncertain = React.useCallback(async (targetFlowId: string): Promise<{ active: ActiveReadback | null; history: FlowVersion[] | null }> => {
        const [activeResult, historyResult] = await Promise.allSettled([
            fetchActiveReadback(targetFlowId),
            fetchHistoryRecords(targetFlowId),
        ]);
        if (!mountedRef.current) return { active: null, history: null };
        let active: ActiveReadback | null = null;
        let history: FlowVersion[] | null = null;
        if (activeResult.status === 'fulfilled') {
            active = activeResult.value;
            setActiveWorkflow(active);
            setActiveError(null);
        } else {
            setActiveError(getErrorMessage(activeResult.reason));
        }
        if (historyResult.status === 'fulfilled') {
            history = mapHistoryRecords(historyResult.value);
            setVersions(history);
            setHistoryError(null);
            setSelectedVersionId(previous => (previous && history!.some(version => version.id === previous) ? previous : null));
        } else {
            setHistoryError(getErrorMessage(historyResult.reason));
        }
        return { active, history };
    }, []);

    const handleWorkflowSelect = (event: React.ChangeEvent<HTMLSelectElement>) => {
        const id = event.target.value;
        setSelectedWorkflowId(id);
        if (id) onWorkflowChange?.(id);
    };

    const handleVersionClick = (version: FlowVersion) => {
        if (compareMode) {
            if (compareWith && compareWith.id !== version.id) {
                const first = compareWith;
                setCompareMode(false);
                setCompareWith(null);
                onCompareVersions?.(first, version);
                void runCompare(first, version);
            }
            return;
        }
        if (selectedVersionId !== version.id) {
            setRestoreTargetId(null);
            setRestoreError(null);
            setRestoreSuccess(null);
        }
        setSelectedVersionId(version.id);
    };

    const runCompare = async (from: FlowVersion, to: FlowVersion) => {
        if (!effectiveFlowId) return;
        setCompareLoading(true);
        setCompareError(null);
        setCompareResult(null);
        try {
            const diff = await fetchVersionDiff(effectiveFlowId, from.version, to.version);
            if (!mountedRef.current) return;
            setCompareResult({ from, to, diff });
        } catch (error) {
            if (!mountedRef.current) return;
            setCompareError(getErrorMessage(error));
        } finally {
            if (mountedRef.current) setCompareLoading(false);
        }
    };

    const handleCompareClick = (version: FlowVersion) => {
        if (!compareMode) {
            setCompareMode(true);
            setCompareWith(version);
            setCompareError(null);
            setCompareResult(null);
        }
    };

    const cancelCompare = () => {
        setCompareMode(false);
        setCompareWith(null);
        setCompareError(null);
    };

    const handleViewVersion = async (version: FlowVersion) => {
        if (!effectiveFlowId) return;
        onViewVersion?.(version);
        setSnapshotLoadingVersion(version.id);
        setSnapshotErrorByVersion(previous => {
            const next = { ...previous };
            delete next[version.id];
            return next;
        });
        try {
            const snapshot = await fetchVersionSnapshot(effectiveFlowId, version.version);
            if (!mountedRef.current) return;
            setSnapshotByVersion(previous => ({ ...previous, [version.id]: snapshot }));
        } catch (error) {
            if (!mountedRef.current) return;
            setSnapshotErrorByVersion(previous => ({ ...previous, [version.id]: getErrorMessage(error) }));
        } finally {
            if (mountedRef.current) setSnapshotLoadingVersion(current => (current === version.id ? null : current));
        }
    };

    const beginRestore = (version: FlowVersion) => {
        setRestoreTargetId(version.id);
        setRestoreError(null);
        setRestoreSuccess(null);
    };

    const cancelRestore = () => {
        setRestoreTargetId(null);
        setRestoreError(null);
        setRestoring(false);
    };

    const handleConfirmRestore = async () => {
        const target = selectedVersion;
        if (!effectiveFlowId || !target) return;
        const reason = restoreReason.trim();
        if (!reason) {
            setRestoreError({
                kind: 'error',
                title: 'Reason required',
                message: 'Enter a reason before restoring a version.',
            });
            return;
        }
        const expectedRevision = normalizeRevision(activeRevision);
        if (!expectedRevision) {
            setRestoreError({
                kind: 'error',
                title: 'Current revision required',
                message: 'The current active workflow revision is unavailable. Reload the active workflow before restoring.',
            });
            return;
        }
        const targetFlowId = effectiveFlowId;
        setRestoring(true);
        setRestoreError(null);
        setRestoreSuccess(null);

        try {
            let response: any;
            try {
                response = await apiClient.post(
                    `/api/v1/workflows/${encodeURIComponent(targetFlowId)}/rollback`,
                    {
                        target_version: target.version,
                        rollback_reason: reason,
                        expected_revision: expectedRevision,
                    },
                    {
                        headers: { 'If-Match': expectedRevision },
                        retry: false,
                    }
                );
            } catch (postError) {
                const info = parseApiError(postError);
                const effectPossible = !info.httpStatus || info.httpStatus >= 500 ||
                    info.possibleEffect === true || info.activeRestored === true || info.activeRestored === null ||
                    info.historyRecorded === true || info.isConflict;
                const reconciliation = effectPossible ? await reconcileAfterUncertain(targetFlowId) : null;
                if (!mountedRef.current) return;
                const detailCurrent = normalizeRevision(info.currentRevision);
                let latestRevision = normalizeRevision(reconciliation?.active?.revision) || normalizeRevision(activeRevision);
                if (info.isConflict) {
                    const readbackRevision = normalizeRevision(reconciliation?.active?.revision);
                    const resolvedCurrent = detailCurrent && (!readbackRevision || readbackRevision === expectedRevision)
                        ? detailCurrent
                        : (readbackRevision || detailCurrent);
                    if (resolvedCurrent) {
                        latestRevision = resolvedCurrent;
                        if (!reconciliation?.active || readbackRevision === expectedRevision) {
                            setActiveWorkflow(previous => (previous ? { ...previous, revision: resolvedCurrent } : previous));
                        }
                    }
                    setRestoreError({
                        kind: 'conflict',
                        title: 'Revision conflict — workflow changed while restoring',
                        message: `${info.message || 'The workflow changed on the server; no active definition was overwritten.'} Reloaded the active workflow and version history. Your reason was kept; review the current revision and confirm again.`,
                        httpStatus: info.httpStatus,
                        currentRevision: resolvedCurrent || latestRevision || undefined,
                        providedRevision: normalizeRevision(info.providedRevision) || expectedRevision,
                        activeRestored: info.activeRestored,
                        historyRecorded: info.historyRecorded,
                        historyFinalized: info.historyFinalized,
                        possibleEffect: info.possibleEffect,
                        code: info.code || info.error,
                    });
                } else {
                    const partial = !info.httpStatus || info.httpStatus >= 500 ||
                        info.possibleEffect === true || info.activeRestored === true;
                    let title = partial ? 'Restore did not complete cleanly' : 'Restore failed';
                    if (!info.httpStatus) title = 'Restore outcome unknown';
                    if (info.code === 'canonical_workflow' || info.error === 'canonical_workflow') title = 'Workflow cannot be rolled back';
                    if (info.error === 'event_workflow_rollback_unsupported' || info.detailStatus === 'event_bound') title = 'Event-bound workflow cannot be rolled back';
                    let message = info.message || 'The restore request failed.';
                    if (!info.httpStatus) {
                        message = `${info.message || 'The restore request failed without a response.'} The active workflow may or may not have changed; the active definition and history were reloaded for verification, but this is not a confirmed success.`;
                    }
                    setRestoreError({
                        kind: partial ? 'partial' : 'error',
                        title,
                        message,
                        httpStatus: info.httpStatus,
                        currentRevision: latestRevision || undefined,
                        activeRestored: info.activeRestored,
                        historyRecorded: info.historyRecorded,
                        historyFinalized: info.historyFinalized,
                        possibleEffect: info.possibleEffect,
                        code: info.code || info.error,
                    });
                }
                return;
            }

            if (!mountedRef.current) return;
            const analysis = analyzeRollbackResponse(response);
            if (!analysis.confirmed) {
                const reconciliation = await reconcileAfterUncertain(targetFlowId);
                if (!mountedRef.current) return;
                const kind = analysis.kind === 'partial' ? 'partial' : analysis.kind === 'legacy' ? 'legacy' : 'error';
                const title = analysis.kind === 'partial'
                    ? 'Restore incomplete — success not confirmed'
                    : analysis.kind === 'legacy'
                        ? 'Restore not confirmed'
                        : 'Restore failed';
                setRestoreError({
                    kind,
                    title,
                    message: analysis.message,
                    activeRestored: analysis.activeRestored,
                    historyRecorded: analysis.historyRecorded,
                    historyFinalized: analysis.historyFinalized,
                    possibleEffect: analysis.possibleEffect,
                    currentRevision: normalizeRevision(reconciliation?.active?.revision) || normalizeRevision(activeRevision) || undefined,
                });
                return;
            }

            // The response confirmed an active restore; verify it with a fresh
            // active readback before claiming anything to the user.
            let readback: ActiveReadback;
            try {
                readback = await fetchActiveReadback(targetFlowId);
            } catch (readbackError) {
                try { await reloadHistoryOnly(targetFlowId); } catch (historyError) { if (mountedRef.current) setHistoryError(getErrorMessage(historyError)); }
                if (!mountedRef.current) return;
                setRestoreError({
                    kind: 'verification',
                    title: 'Restore verification failed',
                    message: `The server reported the active definition was restored, but the active workflow readback failed: ${getErrorMessage(readbackError)}. This is not a confirmed success.`,
                    activeRestored: true,
                    possibleEffect: true,
                    currentRevision: normalizeRevision(activeRevision) || undefined,
                });
                return;
            }
            if (!mountedRef.current) return;
            setActiveWorkflow(readback);
            setActiveError(null);

            const verification = verifyActiveReadback(readback, analysis, target, expectedRevision);
            if (!verification.ok) {
                try { await reloadHistoryOnly(targetFlowId); } catch (historyError) { if (mountedRef.current) setHistoryError(getErrorMessage(historyError)); }
                if (!mountedRef.current) return;
                setRestoreError({
                    kind: 'verification',
                    title: 'Restore verification failed',
                    message: `${verification.message} The server reported the active definition was restored, but the active readback did not verify. This is not a confirmed success.`,
                    activeRestored: true,
                    possibleEffect: true,
                    currentRevision: normalizeRevision(readback.revision) || undefined,
                });
                return;
            }

            try {
                await reloadHistoryOnly(targetFlowId);
            } catch (historyError) {
                if (!mountedRef.current) return;
                setRestoreError({
                    kind: 'partial',
                    title: 'Restore applied, but history reload failed',
                    message: `The active workflow definition was restored and verified, but the version history could not be reloaded: ${getErrorMessage(historyError)}. Refresh the version history before relying on it.`,
                    activeRestored: true,
                    possibleEffect: true,
                    currentRevision: normalizeRevision(readback.revision) || undefined,
                });
                return;
            }
            if (!mountedRef.current) return;
            setRestoreTargetId(null);
            setRestoreReason('');
            setRestoreError(null);
            const successMessage = analysis.alreadyRestored
                ? `Active workflow already matched version ${target.version}. Active definition verified and version history reloaded.`
                : `Restored active workflow to version ${target.version}. Active definition verified and version history reloaded.`;
            setRestoreSuccess(successMessage);
            onRestoreVersion?.(target);
        } finally {
            if (mountedRef.current) setRestoring(false);
        }
    };

    const selectedSnapshot = selectedVersion ? snapshotByVersion[selectedVersion.id] : undefined;
    const selectedSnapshotError = selectedVersion ? snapshotErrorByVersion[selectedVersion.id] : undefined;
    const selectedSnapshotLoading = Boolean(selectedVersion && snapshotLoadingVersion === selectedVersion.id);
    const selectedNodeCount = selectedSnapshot
        ? selectedSnapshot.nodeCount
        : (selectedVersion?.hasStats ? selectedVersion.nodeCount : '—');
    const selectedEdgeCount = selectedSnapshot
        ? selectedSnapshot.edgeCount
        : (selectedVersion?.hasStats ? selectedVersion.edgeCount : '—');
    const showWorkflowSelect = !flowId || workflows.length > 0 || workflowsLoading || Boolean(workflowsError);
    const initialLoading = Boolean(effectiveFlowId) && (activeLoading || historyLoading) && displayedVersions.length === 0;

    return (
        <div className={cn("flex h-full bg-gray-50 dark:bg-gray-800", className)}>
            {/* Version List */}
            <div className="w-80 border-r bg-white dark:bg-gray-900 flex flex-col">
                <div className="p-4 border-b">
                    <div className="flex items-center justify-between gap-2 mb-2">
                        <div className="flex items-center gap-2">
                            <GitBranch className="w-5 h-5 text-violet-600" />
                            <h3 className="font-bold">Version History</h3>
                        </div>
                        {effectiveFlowId && (
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-8 px-2"
                                onClick={() => { void loadWorkflowData(effectiveFlowId); }}
                                disabled={activeLoading || historyLoading}
                                aria-label="Refresh version history"
                                title="Refresh version history"
                            >
                                <RefreshCw className={cn("w-4 h-4", (activeLoading || historyLoading) && "animate-spin")} />
                            </Button>
                        )}
                    </div>
                    <p className="text-sm text-gray-500 dark:text-gray-400">{displayName}</p>
                    <p className="text-xs text-gray-400 mt-1">{displayedVersions.length} versions</p>
                    {activeRevision && (
                        <p className="text-[11px] text-gray-400 mt-1 truncate">
                            Revision: <span className="font-mono">{activeRevision}</span>
                        </p>
                    )}

                    {showWorkflowSelect && (
                        <div className="mt-3">
                            <label htmlFor="workflow-select" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                                Workflow
                            </label>
                            <select
                                id="workflow-select"
                                aria-label="Workflow"
                                value={effectiveFlowId}
                                onChange={handleWorkflowSelect}
                                disabled={workflowsLoading}
                                className="w-full rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-2 py-1.5 text-sm"
                            >
                                <option value="">{workflowsLoading ? 'Loading workflows...' : 'Select a workflow...'}</option>
                                {workflows.map(workflow => (
                                    <option key={workflow.id} value={workflow.id}>{workflow.name}</option>
                                ))}
                            </select>
                            {workflowsError && (
                                <div role="alert" className="mt-2 flex items-start gap-1.5 text-xs text-red-600">
                                    <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                                    <div className="min-w-0 flex-1">
                                        <p className="break-words">{workflowsError}</p>
                                        <Button size="sm" variant="outline" className="mt-1 h-7 px-2 text-xs" onClick={() => { void loadWorkflows(); }}>
                                            Retry
                                        </Button>
                                    </div>
                                </div>
                            )}
                            {!workflowsLoading && !workflowsError && workflows.length === 0 && (
                                <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">No workflows found.</p>
                            )}
                        </div>
                    )}
                </div>

                {compareMode && (
                    <div className="p-3 bg-blue-50 border-b border-blue-100">
                        <p className="text-sm text-blue-700">
                            <GitCompare className="w-4 h-4 inline mr-1" />
                            Select another version to compare with v{compareWith?.version}
                        </p>
                        <Button
                            size="sm"
                            variant="ghost"
                            className="mt-1 text-xs"
                            onClick={cancelCompare}
                        >
                            Cancel
                        </Button>
                    </div>
                )}

                {activeError && (
                    <div role="alert" className="m-3 p-3 rounded-lg bg-red-50 border border-red-200 text-xs text-red-700">
                        <div className="flex items-start gap-1.5">
                            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                            <div className="min-w-0 flex-1">
                                <p className="font-semibold">Active workflow unavailable</p>
                                <p className="mt-0.5 break-words">{activeError}</p>
                                {effectiveFlowId && (
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        className="mt-2 h-7 px-2 text-xs"
                                        onClick={() => { void loadWorkflowData(effectiveFlowId); }}
                                    >
                                        Retry
                                    </Button>
                                )}
                            </div>
                        </div>
                    </div>
                )}

                <ScrollArea className="flex-1">
                    <div className="p-2">
                        {!effectiveFlowId ? (
                            <div className="p-4 text-sm text-gray-500 dark:text-gray-400">
                                Select a workflow from the list to load its version history.
                            </div>
                        ) : historyError ? (
                            <div className="p-4 text-sm text-gray-500 dark:text-gray-400">
                                Version list unavailable.
                            </div>
                        ) : initialLoading ? (
                            <div className="p-4 text-sm text-gray-500 dark:text-gray-400 flex items-center gap-2">
                                <RefreshCw className="w-4 h-4 animate-spin" />
                                Loading version history...
                            </div>
                        ) : displayedVersions.length === 0 ? (
                            <div className="p-4 text-center text-sm text-gray-500 dark:text-gray-400">
                                <History className="w-8 h-8 mx-auto mb-2 opacity-30" />
                                <p className="font-medium">No version history yet</p>
                                <p className="mt-1 text-xs">This workflow has no recorded versions.</p>
                            </div>
                        ) : (
                            displayedVersions.map((version, idx) => (
                                <button
                                    type="button"
                                    key={version.id}
                                    onClick={() => handleVersionClick(version)}
                                    className={cn(
                                        "w-full text-left p-3 rounded-lg mb-1 transition-colors relative",
                                        selectedVersion?.id === version.id
                                            ? "bg-violet-100 text-violet-900"
                                            : "hover:bg-gray-100 dark:hover:bg-gray-800",
                                        compareWith?.id === version.id && "ring-2 ring-blue-400"
                                    )}
                                >
                                    {/* Timeline connector */}
                                    {idx < displayedVersions.length - 1 && (
                                        <div className="absolute left-[22px] top-[40px] bottom-[-8px] w-0.5 bg-gray-200 dark:bg-gray-800" />
                                    )}

                                    <div className="flex items-start gap-3">
                                        <div className={cn(
                                            "w-8 h-8 rounded-full flex items-center justify-center relative z-10",
                                            version.isCurrent
                                                ? "bg-violet-600 text-white"
                                                : "bg-gray-200 dark:bg-gray-800 text-gray-600 dark:text-gray-400"
                                        )}>
                                            <GitCommit className="w-4 h-4" />
                                        </div>
                                        <div className="flex-1 min-w-0">
                                            <div className="flex items-center gap-2 flex-wrap">
                                                <span className="font-mono font-semibold text-sm">
                                                    v{version.version}
                                                </span>
                                                {version.isCurrent && (
                                                    <Badge className="bg-green-100 text-green-700 text-[9px]">
                                                        Current
                                                    </Badge>
                                                )}
                                                {version.status === 'draft' && (
                                                    <Badge variant="outline" className="text-[9px]">
                                                        Draft
                                                    </Badge>
                                                )}
                                            </div>
                                            <p className="text-sm text-gray-600 dark:text-gray-400 truncate">
                                                {version.message || 'No commit message'}
                                            </p>
                                            <div className="flex items-center gap-2 mt-1 text-xs text-gray-400">
                                                <span>{formatDate(version.createdAt)}</span>
                                                <span>•</span>
                                                <span>{version.createdBy}</span>
                                            </div>
                                            {version.hasChangeSummary && getChangeSummary(version.changes) && (
                                                <div className="mt-1">
                                                    <span className={cn(
                                                        "text-xs font-mono",
                                                        version.changes.nodesAdded > 0 && "text-green-600",
                                                        version.changes.nodesRemoved > 0 && !version.changes.nodesAdded && "text-red-600"
                                                    )}>
                                                        {getChangeSummary(version.changes)} nodes
                                                    </span>
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                </button>
                            ))
                        )}
                    </div>
                </ScrollArea>
            </div>

            {/* Version Details */}
            <div className="flex-1 flex flex-col min-w-0">
                {!effectiveFlowId ? (
                    <div className="flex-1 flex items-center justify-center p-6 text-gray-500 dark:text-gray-400">
                        {workflowsLoading ? (
                            <div className="text-center">
                                <RefreshCw className="w-10 h-10 mx-auto mb-3 opacity-40 animate-spin" />
                                <h3 className="font-semibold text-lg mb-1">Loading workflows...</h3>
                                <p className="text-sm">Fetching available workflows.</p>
                            </div>
                        ) : workflowsError ? (
                            <div className="text-center max-w-md">
                                <AlertCircle className="w-12 h-12 mx-auto mb-3 text-red-400" />
                                <h3 className="font-semibold text-lg mb-1">Unable to load workflows</h3>
                                <p role="alert" className="text-sm text-red-600 break-words">{workflowsError}</p>
                                <Button variant="outline" className="mt-3" onClick={() => { void loadWorkflows(); }}>
                                    Retry
                                </Button>
                            </div>
                        ) : workflows.length === 0 ? (
                            <div className="text-center">
                                <History className="w-16 h-16 mx-auto mb-4 opacity-30" />
                                <h3 className="font-semibold text-lg mb-1">No Workflows Available</h3>
                                <p className="text-sm">No workflows were found to show version history for.</p>
                                <Button variant="outline" className="mt-3" onClick={() => { void loadWorkflows(); }}>
                                    Refresh
                                </Button>
                            </div>
                        ) : (
                            <div className="text-center">
                                <GitBranch className="w-16 h-16 mx-auto mb-4 opacity-30" />
                                <h3 className="font-semibold text-lg mb-1">Select a Workflow</h3>
                                <p className="text-sm">Choose a workflow from the list to view its version history.</p>
                            </div>
                        )}
                    </div>
                ) : initialLoading ? (
                    <div className="flex-1 flex items-center justify-center p-6 text-gray-500 dark:text-gray-400">
                        <div className="text-center">
                            <RefreshCw className="w-12 h-12 mx-auto mb-3 opacity-40 animate-spin" />
                            <h3 className="font-semibold text-lg mb-1">Loading workflow...</h3>
                            <p className="text-sm">Fetching the active definition and version history.</p>
                        </div>
                    </div>
                ) : historyError ? (
                    <div className="flex-1 flex items-center justify-center p-6 text-gray-500 dark:text-gray-400">
                        <div className="text-center max-w-md">
                            <AlertCircle className="w-12 h-12 mx-auto mb-3 text-red-400" />
                            <h3 className="font-semibold text-lg mb-1">Unable to load version history</h3>
                            <p role="alert" className="text-sm text-red-600 break-words">{historyError}</p>
                            <Button variant="outline" className="mt-3" onClick={() => { void loadWorkflowData(effectiveFlowId); }}>
                                Retry
                            </Button>
                        </div>
                    </div>
                ) : displayedVersions.length === 0 ? (
                    <div className="flex-1 flex items-center justify-center p-6 text-gray-500 dark:text-gray-400">
                        <div className="text-center">
                            <History className="w-16 h-16 mx-auto mb-4 opacity-30" />
                            <h3 className="font-semibold text-lg mb-1">No Version History</h3>
                            <p className="text-sm">No versions have been recorded for this workflow yet.</p>
                        </div>
                    </div>
                ) : selectedVersion ? (
                    <>
                        <div className="p-6 border-b bg-white dark:bg-gray-900">
                            <div className="flex justify-between items-start gap-4">
                                <div className="min-w-0">
                                    <div className="flex items-center gap-3 mb-2 flex-wrap">
                                        <h2 className="text-2xl font-bold font-mono">
                                            v{selectedVersion.version}
                                        </h2>
                                        {selectedVersion.isCurrent && (
                                            <Badge className="bg-green-100 text-green-700">
                                                <CheckCircle className="w-3 h-3 mr-1" />
                                                Current Version
                                            </Badge>
                                        )}
                                        {selectedVersion.status === 'draft' && (
                                            <Badge variant="outline">Draft</Badge>
                                        )}
                                    </div>
                                    <p className="text-gray-600 dark:text-gray-400">
                                        {selectedVersion.message || 'No commit message provided'}
                                    </p>
                                    <div className="flex items-center gap-4 mt-3 text-sm text-gray-500 dark:text-gray-400 flex-wrap">
                                        <span className="flex items-center gap-1">
                                            <Clock className="w-4 h-4" />
                                            {formatDate(selectedVersion.createdAt)}
                                        </span>
                                        <span className="flex items-center gap-1">
                                            <User className="w-4 h-4" />
                                            {selectedVersion.createdBy}
                                        </span>
                                        {selectedVersion.versionType && (
                                            <span className="text-xs">Type: {selectedVersion.versionType}</span>
                                        )}
                                    </div>
                                    {selectedVersion.tags && selectedVersion.tags.length > 0 && (
                                        <div className="flex items-center gap-1 mt-2 flex-wrap">
                                            {selectedVersion.tags.map(tag => (
                                                <Badge key={tag} variant="outline" className="text-[10px]">{tag}</Badge>
                                            ))}
                                        </div>
                                    )}
                                </div>
                                <div className="flex gap-2 flex-wrap justify-end">
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        onClick={() => handleCompareClick(selectedVersion)}
                                    >
                                        <GitCompare className="w-4 h-4 mr-1" />
                                        Compare
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        onClick={() => { void handleViewVersion(selectedVersion); }}
                                        disabled={selectedSnapshotLoading}
                                    >
                                        <Eye className="w-4 h-4 mr-1" />
                                        View
                                    </Button>
                                    {!selectedVersion.isCurrent && restoreTargetId !== selectedVersion.id && (
                                        <Button
                                            size="sm"
                                            onClick={() => beginRestore(selectedVersion)}
                                        >
                                            <RotateCcw className="w-4 h-4 mr-1" />
                                            Restore
                                        </Button>
                                    )}
                                </div>
                            </div>

                            {restoreTargetId === selectedVersion.id && (
                                <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-4">
                                    <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
                                        <RotateCcw className="w-4 h-4" />
                                        Restore to v{selectedVersion.version}
                                    </div>
                                    <p className="mt-1 text-xs text-amber-800">
                                        An explicit restore requires a reason and the current active workflow revision. The server rejects the request if the workflow changes before it is applied.
                                    </p>
                                    <label htmlFor="restore-reason" className="mt-3 block text-sm font-medium text-amber-900">
                                        Reason for restore
                                    </label>
                                    <textarea
                                        id="restore-reason"
                                        value={restoreReason}
                                        onChange={(event) => setRestoreReason(event.target.value)}
                                        placeholder="Explain why this version should be restored"
                                        rows={2}
                                        disabled={restoring}
                                        className="mt-1 w-full rounded-md border border-amber-300 bg-white px-3 py-2 text-sm text-gray-900"
                                    />
                                    <div className="mt-2 text-xs text-amber-900">
                                        Current revision:{' '}
                                        {activeRevision ? (
                                            <code className="font-mono rounded bg-amber-100 px-1 py-0.5">{activeRevision}</code>
                                        ) : (
                                            <span className="text-red-700">Unavailable — reload the active workflow before restoring.</span>
                                        )}
                                    </div>
                                    {!activeRevision && (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            className="mt-2"
                                            onClick={() => { void loadWorkflowData(effectiveFlowId); }}
                                            disabled={activeLoading || restoring}
                                        >
                                            Reload active workflow
                                        </Button>
                                    )}
                                    <div className="mt-3 flex gap-2">
                                        <Button
                                            size="sm"
                                            onClick={() => { void handleConfirmRestore(); }}
                                            disabled={restoring || !restoreReason.trim() || !activeRevision || selectedVersion.isCurrent}
                                        >
                                            {restoring
                                                ? <RefreshCw className="w-4 h-4 mr-1 animate-spin" />
                                                : <RotateCcw className="w-4 h-4 mr-1" />}
                                            {restoring ? 'Restoring...' : 'Confirm Restore'}
                                        </Button>
                                        <Button
                                            size="sm"
                                            variant="ghost"
                                            onClick={cancelRestore}
                                            disabled={restoring}
                                        >
                                            Cancel
                                        </Button>
                                    </div>
                                </div>
                            )}

                            {restoreSuccess && (
                                <div role="status" className="mt-4 rounded-lg border border-green-200 bg-green-50 p-4 text-sm text-green-800">
                                    <div className="flex items-start gap-2">
                                        <CheckCircle className="w-5 h-5 shrink-0 mt-0.5" />
                                        <p className="font-medium">{restoreSuccess}</p>
                                    </div>
                                </div>
                            )}

                            {restoreError && (
                                <div
                                    role="alert"
                                    className={cn(
                                        "mt-4 rounded-lg border p-4 text-sm",
                                        restoreError.kind === 'conflict'
                                            ? "border-amber-300 bg-amber-50 text-amber-900"
                                            : "border-red-300 bg-red-50 text-red-800"
                                    )}
                                >
                                    <div className="flex items-start gap-2">
                                        <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
                                        <div className="min-w-0">
                                            <p className="font-semibold">{restoreError.title}</p>
                                            <p className="mt-1 whitespace-pre-wrap break-words">{restoreError.message}</p>
                                            {(restoreError.providedRevision || restoreError.currentRevision) && (
                                                <div className="mt-2 text-xs space-y-1">
                                                    {restoreError.providedRevision && (
                                                        <div>
                                                            Your revision: <code className="font-mono">{restoreError.providedRevision}</code>
                                                        </div>
                                                    )}
                                                    {restoreError.currentRevision && (
                                                        <div>
                                                            Current revision: <code className="font-mono">{restoreError.currentRevision}</code>
                                                        </div>
                                                    )}
                                                </div>
                                            )}
                                            {(restoreError.activeRestored !== undefined ||
                                                restoreError.historyRecorded !== undefined ||
                                                restoreError.historyFinalized !== undefined ||
                                                restoreError.possibleEffect !== undefined) && (
                                                <div className="mt-2 text-xs flex flex-wrap gap-x-4 gap-y-1">
                                                    {restoreError.activeRestored !== undefined && (
                                                        <span>active_restored: {String(restoreError.activeRestored)}</span>
                                                    )}
                                                    {restoreError.historyRecorded !== undefined && (
                                                        <span>history_recorded: {String(restoreError.historyRecorded)}</span>
                                                    )}
                                                    {restoreError.historyFinalized !== undefined && (
                                                        <span>history_finalized: {String(restoreError.historyFinalized)}</span>
                                                    )}
                                                    {restoreError.possibleEffect !== undefined && (
                                                        <span>possible_effect: {String(restoreError.possibleEffect)}</span>
                                                    )}
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                </div>
                            )}
                        </div>

                        <div className="p-6 flex-1 overflow-auto">
                            {compareLoading && (
                                <Card className="mb-6">
                                    <CardContent className="pt-6 text-sm text-gray-500 flex items-center gap-2">
                                        <RefreshCw className="w-4 h-4 animate-spin" />
                                        Loading comparison...
                                    </CardContent>
                                </Card>
                            )}

                            {compareError && (
                                <Card className="mb-6 border-red-200">
                                    <CardContent className="pt-6">
                                        <div role="alert" className="flex items-start gap-2 text-sm text-red-700">
                                            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                                            <span className="break-words">Comparison failed: {compareError}</span>
                                        </div>
                                    </CardContent>
                                </Card>
                            )}

                            {compareResult && (
                                <Card className="mb-6">
                                    <CardHeader className="pb-2">
                                        <CardTitle className="text-base">
                                            Comparison: v{compareResult.from.version} → v{compareResult.to.version}
                                        </CardTitle>
                                    </CardHeader>
                                    <CardContent className="space-y-4 text-sm">
                                        <div className="flex items-center gap-2">
                                            <span className="text-gray-500 dark:text-gray-400">Impact level:</span>
                                            <Badge variant="outline">{compareResult.diff.impactLevel}</Badge>
                                        </div>
                                        <div className="grid grid-cols-3 gap-4">
                                            <div className="p-3 bg-green-50 rounded-lg text-center">
                                                <div className="text-xl font-bold text-green-600">{compareResult.diff.addedStepsCount}</div>
                                                <div className="text-xs text-green-700">Steps Added</div>
                                            </div>
                                            <div className="p-3 bg-blue-50 rounded-lg text-center">
                                                <div className="text-xl font-bold text-blue-600">{compareResult.diff.modifiedStepsCount}</div>
                                                <div className="text-xs text-blue-700">Steps Modified</div>
                                            </div>
                                            <div className="p-3 bg-red-50 rounded-lg text-center">
                                                <div className="text-xl font-bold text-red-600">{compareResult.diff.removedStepsCount}</div>
                                                <div className="text-xs text-red-700">Steps Removed</div>
                                            </div>
                                        </div>
                                        <div>
                                            <div className="font-medium mb-1">Structural Changes</div>
                                            {compareResult.diff.structuralChanges.length > 0 ? (
                                                <ul className="list-disc pl-5 space-y-1">
                                                    {compareResult.diff.structuralChanges.map((change, index) => (
                                                        <li key={index} className="break-words">{change}</li>
                                                    ))}
                                                </ul>
                                            ) : (
                                                <p className="text-gray-500 dark:text-gray-400">No structural changes reported.</p>
                                            )}
                                        </div>
                                        <div>
                                            <div className="font-medium mb-1">Dependency Changes</div>
                                            {compareResult.diff.dependencyChanges.length > 0 ? (
                                                <ul className="list-disc pl-5 space-y-1">
                                                    {compareResult.diff.dependencyChanges.map((change, index) => (
                                                        <li key={index} className="break-words">
                                                            <code className="text-xs whitespace-pre-wrap">{formatChangeValue(change)}</code>
                                                        </li>
                                                    ))}
                                                </ul>
                                            ) : (
                                                <p className="text-gray-500 dark:text-gray-400">No dependency changes reported.</p>
                                            )}
                                        </div>
                                        {hasKeys(compareResult.diff.parametricChanges) && (
                                            <div>
                                                <div className="font-medium mb-1">Parametric Changes</div>
                                                <pre className="rounded bg-gray-50 dark:bg-gray-800 p-2 text-xs overflow-auto">
                                                    {JSON.stringify(compareResult.diff.parametricChanges, null, 2)}
                                                </pre>
                                            </div>
                                        )}
                                        {hasKeys(compareResult.diff.metadataChanges) && (
                                            <div>
                                                <div className="font-medium mb-1">Metadata Changes</div>
                                                <pre className="rounded bg-gray-50 dark:bg-gray-800 p-2 text-xs overflow-auto">
                                                    {JSON.stringify(compareResult.diff.metadataChanges, null, 2)}
                                                </pre>
                                            </div>
                                        )}
                                        {!hasKeys(compareResult.diff.parametricChanges) && !hasKeys(compareResult.diff.metadataChanges) && (
                                            <p className="text-gray-500 dark:text-gray-400">No parametric or metadata changes reported.</p>
                                        )}
                                    </CardContent>
                                </Card>
                            )}

                            {/* Changes Summary */}
                            <Card className="mb-6">
                                <CardHeader className="pb-2">
                                    <CardTitle className="text-base">Changes in this Version</CardTitle>
                                </CardHeader>
                                <CardContent>
                                    {selectedVersion.hasChangeSummary ? (
                                        <div className="grid grid-cols-3 gap-4">
                                            <div className="p-4 bg-green-50 rounded-lg text-center">
                                                <div className="text-2xl font-bold text-green-600">
                                                    +{selectedVersion.changes.nodesAdded}
                                                </div>
                                                <div className="text-sm text-green-700">Nodes Added</div>
                                            </div>
                                            <div className="p-4 bg-blue-50 rounded-lg text-center">
                                                <div className="text-2xl font-bold text-blue-600">
                                                    ~{selectedVersion.changes.nodesModified}
                                                </div>
                                                <div className="text-sm text-blue-700">Nodes Modified</div>
                                            </div>
                                            <div className="p-4 bg-red-50 rounded-lg text-center">
                                                <div className="text-2xl font-bold text-red-600">
                                                    -{selectedVersion.changes.nodesRemoved}
                                                </div>
                                                <div className="text-sm text-red-700">Nodes Removed</div>
                                            </div>
                                        </div>
                                    ) : (
                                        <p className="text-sm text-gray-500 dark:text-gray-400">
                                            Change counts are not provided by the version history API for this version. Use Compare to inspect differences against another version.
                                        </p>
                                    )}
                                </CardContent>
                            </Card>

                            {/* Flow Stats */}
                            <Card className="mb-6">
                                <CardHeader className="pb-2">
                                    <CardTitle className="text-base">Flow Statistics</CardTitle>
                                </CardHeader>
                                <CardContent>
                                    <div className="grid grid-cols-2 gap-4">
                                        <div className="flex items-center gap-3 p-3 bg-gray-50 dark:bg-gray-800 rounded-lg">
                                            <div className="w-10 h-10 bg-violet-100 rounded-lg flex items-center justify-center">
                                                <GitCommit className="w-5 h-5 text-violet-600" />
                                            </div>
                                            <div>
                                                <div className="text-xl font-bold">{selectedNodeCount}</div>
                                                <div className="text-sm text-gray-500 dark:text-gray-400">Total Nodes</div>
                                            </div>
                                        </div>
                                        <div className="flex items-center gap-3 p-3 bg-gray-50 dark:bg-gray-800 rounded-lg">
                                            <div className="w-10 h-10 bg-indigo-100 rounded-lg flex items-center justify-center">
                                                <ChevronRight className="w-5 h-5 text-indigo-600" />
                                            </div>
                                            <div>
                                                <div className="text-xl font-bold">{selectedEdgeCount}</div>
                                                <div className="text-sm text-gray-500 dark:text-gray-400">Connections</div>
                                            </div>
                                        </div>
                                    </div>
                                </CardContent>
                            </Card>

                            {/* Actual Historical Definition */}
                            <Card>
                                <CardHeader className="pb-2">
                                    <CardTitle className="text-base">Historical Version Details</CardTitle>
                                </CardHeader>
                                <CardContent>
                                    {selectedSnapshotLoading ? (
                                        <div className="flex items-center gap-2 text-sm text-gray-500 dark:text-gray-400">
                                            <RefreshCw className="w-4 h-4 animate-spin" />
                                            Loading historical version details...
                                        </div>
                                    ) : selectedSnapshotError ? (
                                        <div role="alert" className="flex items-start gap-2 text-sm text-red-700">
                                            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                                            <div className="min-w-0">
                                                <p className="break-words">{selectedSnapshotError}</p>
                                                <Button
                                                    size="sm"
                                                    variant="outline"
                                                    className="mt-2"
                                                    onClick={() => { void handleViewVersion(selectedVersion); }}
                                                >
                                                    Retry view
                                                </Button>
                                            </div>
                                        </div>
                                    ) : selectedSnapshot ? (
                                        <div className="space-y-3 text-sm">
                                            <div className="grid grid-cols-2 gap-3">
                                                <div>
                                                    <div className="text-gray-500 dark:text-gray-400">Workflow Name</div>
                                                    <div className="font-medium">{selectedSnapshot.name || 'Unnamed workflow'}</div>
                                                </div>
                                                <div>
                                                    <div className="text-gray-500 dark:text-gray-400">Snapshot Version</div>
                                                    <div className="font-mono">{selectedSnapshot.version}</div>
                                                </div>
                                            </div>
                                            {selectedSnapshot.description && (
                                                <div>
                                                    <div className="text-gray-500 dark:text-gray-400">Description</div>
                                                    <div>{selectedSnapshot.description}</div>
                                                </div>
                                            )}
                                            <div className="grid grid-cols-2 gap-3">
                                                <div>
                                                    <div className="text-gray-500 dark:text-gray-400">Nodes</div>
                                                    <div className="font-medium">{selectedSnapshot.nodeCount}</div>
                                                </div>
                                                <div>
                                                    <div className="text-gray-500 dark:text-gray-400">Connections</div>
                                                    <div className="font-medium">{selectedSnapshot.edgeCount}</div>
                                                </div>
                                            </div>
                                            {selectedSnapshot.checksum && (
                                                <div>
                                                    <span className="text-gray-500 dark:text-gray-400">Checksum: </span>
                                                    <code className="font-mono text-xs break-all">{selectedSnapshot.checksum}</code>
                                                </div>
                                            )}
                                            <div>
                                                <div className="font-medium mb-1">Nodes ({selectedSnapshot.nodeCount})</div>
                                                {selectedSnapshot.nodeLabels.length > 0 ? (
                                                    <ul className="list-disc pl-5 space-y-1">
                                                        {selectedSnapshot.nodeLabels.map((label, index) => (
                                                            <li key={`${label}-${index}`} className="break-words">{label}</li>
                                                        ))}
                                                    </ul>
                                                ) : (
                                                    <p className="text-gray-500 dark:text-gray-400">This historical snapshot contains no nodes.</p>
                                                )}
                                            </div>
                                            <details className="text-xs">
                                                <summary className="cursor-pointer text-gray-500 dark:text-gray-400">View raw definition</summary>
                                                <pre className="mt-2 max-h-64 overflow-auto rounded bg-gray-50 dark:bg-gray-800 p-2">
                                                    {JSON.stringify(selectedSnapshot.definition, null, 2)}
                                                </pre>
                                            </details>
                                        </div>
                                    ) : (
                                        <p className="text-sm text-gray-500 dark:text-gray-400">
                                            Select “View” to load the actual historical definition for this version.
                                        </p>
                                    )}
                                </CardContent>
                            </Card>
                        </div>
                    </>
                ) : (
                    <div className="flex-1 flex items-center justify-center text-gray-500 dark:text-gray-400">
                        <div className="text-center">
                            <History className="w-16 h-16 mx-auto mb-4 opacity-30" />
                            <h3 className="font-semibold text-lg mb-1">Select a Version</h3>
                            <p className="text-sm">Choose a version from the timeline to view details</p>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

export default FlowVersioning;
