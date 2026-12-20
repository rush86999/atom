import React, { useState, useEffect, useRef, useCallback } from 'react';
import Image from 'next/image';
import {
    X,
    Info,
    Zap,
    ChevronDown,
    ChevronRight,
    Database,
    Variable,
    Code,
    Loader2,
    AlertCircle,
    Link2,
    PlusCircle,
    Settings
} from 'lucide-react';
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useToast } from "@/components/ui/use-toast";
import { Node } from 'reactflow';
import VariablePicker from './VariablePicker';
import ManageConnectionsModal from './ManageConnectionsModal';
import EventSourcePicker from './EventSourcePicker';
import { findNativePieceAction, findNativePieceTrigger } from './PiecesSidebar';
import { apiClient } from '@/lib/api-client';

interface NodeConfigSidebarProps {
    selectedNode: any;
    allNodes: any[];
    onClose: () => void;
    onUpdateNode: (nodeId: string, data: any) => void;
}

const isRecord = (value: any): value is Record<string, any> =>
    value !== null && typeof value === 'object' && !Array.isArray(value);

const NODE_DATA_META_KEYS = new Set([
    'id',
    'label',
    'description',
    'service',
    'serviceId',
    'action',
    'config',
    'parameters',
    '_workflowId',
    '_analytics',
]);

// Builder nodes keep action parameters flat on `data`, while this sidebar
// edits them inside `data.config`. Also accept a nested `parameters` bag so a
// node loaded from either persisted shape shows its current values.
const getEditableConfig = (node: any): Record<string, any> => {
    const data = node?.data;
    if (!isRecord(data)) return {};

    const flatFields: Record<string, any> = {};
    Object.keys(data).forEach((key) => {
        if (!NODE_DATA_META_KEYS.has(key) && data[key] !== undefined) {
            flatFields[key] = data[key];
        }
    });

    const explicitParameters = isRecord(data.parameters) ? data.parameters : {};
    const nestedConfig = isRecord(data.config) ? data.config : {};
    const nestedParameters = isRecord(nestedConfig.parameters)
        ? nestedConfig.parameters
        : {};

    const editable = {
        ...flatFields,
        ...explicitParameters,
        ...nestedParameters,
        // The sidebar's own config is the most recent edit and wins over any
        // stale flat copies left on the node data.
        ...Object.fromEntries(
            Object.entries(nestedConfig).filter(([key]) => key !== 'parameters')
        ),
    };
    const qualification = nestedConfig.require_qualified_model ?? flatFields.require_qualified_model;
    if (typeof qualification === 'boolean') {
        editable.require_qualified_model = qualification;
    } else {
        delete editable.require_qualified_model;
    }
    return editable;
};

// Catalog inputs may declare a suggested starting value. Apply those only when
// the node has no value yet, so an explicit empty/edited value is never replaced.
const applyActionPropDefaults = (
    config: Record<string, any>,
    props?: Record<string, any>
): Record<string, any> => {
    if (!props) return config;
    let withDefaults: Record<string, any> | null = null;
    Object.entries(props).forEach(([key, prop]) => {
        if (config[key] === undefined && prop?.defaultValue !== undefined) {
            if (!withDefaults) withDefaults = { ...config };
            withDefaults[key] = prop.defaultValue;
        }
    });
    return withDefaults || config;
};

const parseList = (raw: string) => raw.split(',').map((item) => item.trim());

const WORKSPACE_TABLES_API = '/api/workspace-tables';
const WORKSPACE_TABLE_TRIGGER_KEY = 'workspace_table_trigger';
const WORKSPACE_TABLE_TRIGGER_EVENT_TYPES = [
    'row_created',
    'row_updated',
    'row_deleted',
] as const;
type WorkspaceTableTriggerEventType =
    typeof WORKSPACE_TABLE_TRIGGER_EVENT_TYPES[number];
const WORKSPACE_TABLE_TRIGGER_EVENT_LABELS: Record<WorkspaceTableTriggerEventType, string> = {
    row_created: 'Row created',
    row_updated: 'Row updated',
    row_deleted: 'Row deleted',
};
const WORKSPACE_TABLE_TRIGGER_ACTION_ALIASES = new Set([
    'row_changed',
    'row-changed',
    'rowchanged',
    'when_row_changes',
    'when-row-changes',
    'when_a_row_changes',
    'workspace_table.row_changed',
    'workspace-table.row_changed',
]);

const isWorkspaceTableTriggerEventType = (
    value: unknown
): value is WorkspaceTableTriggerEventType =>
    typeof value === 'string' &&
    (WORKSPACE_TABLE_TRIGGER_EVENT_TYPES as readonly string[]).includes(value);

type WorkspaceTableColumnType =
    | 'text'
    | 'number'
    | 'date'
    | 'boolean'
    | 'select'
    | 'url'
    | 'email';

interface WorkspaceTableColumn {
    id: string;
    name: string;
    type: WorkspaceTableColumnType;
    required?: boolean;
    options?: string[];
    position?: number;
}

interface WorkspaceTableSummary {
    id: string;
    name: string;
    description?: string;
    columns: WorkspaceTableColumn[];
}

const normalizeWorkspaceColumnType = (raw: unknown): WorkspaceTableColumnType => {
    const type = String(raw ?? '').toLowerCase();
    if (['text', 'number', 'date', 'boolean', 'select', 'url', 'email'].includes(type)) {
        return type as WorkspaceTableColumnType;
    }
    if (type === 'str' || type === 'string' || type === 'long_text' || type === 'textarea') return 'text';
    if (type === 'int' || type === 'integer' || type === 'float' || type === 'decimal') return 'number';
    if (type === 'bool' || type === 'checkbox') return 'boolean';
    return 'text';
};

const normalizeWorkspaceColumnOptions = (raw: unknown): string[] | undefined => {
    if (!Array.isArray(raw)) return undefined;
    return raw
        .map((option: any) => {
            if (option && typeof option === 'object') {
                return String(option.value ?? option.label ?? '');
            }
            return String(option ?? '');
        })
        .filter((option) => option !== '');
};

const mapWorkspaceTableColumn = (raw: any): WorkspaceTableColumn => ({
    id: String(raw?.id ?? raw?.name ?? ''),
    name: String(raw?.name ?? raw?.id ?? ''),
    type: normalizeWorkspaceColumnType(raw?.type ?? raw?.column_type),
    required: Boolean(raw?.required),
    options: normalizeWorkspaceColumnOptions(raw?.options),
    position: typeof raw?.position === 'number' ? raw.position : undefined,
});

const unwrapWorkspaceTablesResponse = (response: any): any => {
    if (response && typeof response === 'object' && !Array.isArray(response)) {
        if ('data' in response) return response.data;
    }
    return response;
};

const normalizeWorkspaceTablesPayload = (payload: any): WorkspaceTableSummary[] | null => {
    if (!Array.isArray(payload)) return null;

    return payload
        .filter((item: any) => item && typeof item === 'object' && item.id !== undefined)
        .map((item: any) => {
            const rawColumns = Array.isArray(item.columns) ? item.columns : [];
            return {
                id: String(item.id),
                name: String(item.name ?? item.title ?? item.id),
                description:
                    item.description !== undefined && item.description !== null
                        ? String(item.description)
                        : undefined,
                columns: rawColumns.map(mapWorkspaceTableColumn),
            };
        });
};

const isWorkspaceTableService = (
    serviceId?: unknown,
    serviceName?: unknown
): boolean => {
    const serviceKeys = [serviceId, serviceName]
        .map((value) => String(value || '').trim().toLowerCase())
        .filter(Boolean);
    return serviceKeys.some((serviceKey) =>
        serviceKey === 'workspace_table' ||
        serviceKey === 'workspace-table' ||
        serviceKey === 'workspacetable' ||
        serviceKey === 'atom tables' ||
        serviceKey === 'atom_tables' ||
        serviceKey === 'atomtables'
    );
};

const isWorkspaceTableCreateRowAction = (
    serviceId?: unknown,
    serviceName?: unknown,
    actionId?: unknown
): boolean => {
    const matchesService = isWorkspaceTableService(serviceId, serviceName);
    const actionKey = String(actionId || '').trim().toLowerCase();
    const matchesAction =
        actionKey === 'create_row' ||
        actionKey === 'create-row' ||
        actionKey === 'createrow' ||
        actionKey === 'workspace_table.create_row' ||
        actionKey === 'workspace-table.create_row';
    return matchesService && matchesAction;
};

const isWorkspaceTableTriggerAction = (actionId?: unknown): boolean => {
    const actionKey = String(actionId || '').trim().toLowerCase();
    if (!actionKey) return false;
    return (
        WORKSPACE_TABLE_TRIGGER_ACTION_ALIASES.has(actionKey) ||
        actionKey === 'workspace_table.row_changed' ||
        actionKey === 'workspace-table.row_changed'
    );
};

const isWorkspaceTableTriggerNodeData = (data: any): boolean => {
    if (!isRecord(data)) return false;
    const serviceMatches = isWorkspaceTableService(data.serviceId, data.service);
    if (
        serviceMatches &&
        (findNativePieceTrigger(data.serviceId, data.action) ||
            findNativePieceTrigger(data.service, data.action))
    ) {
        return true;
    }
    const actionMatches = isWorkspaceTableTriggerAction(data.action);
    const nestedConfig = isRecord(data.config) ? data.config : {};
    const hasTriggerConfig =
        isRecord(nestedConfig[WORKSPACE_TABLE_TRIGGER_KEY]) ||
        isRecord(data[WORKSPACE_TABLE_TRIGGER_KEY]) ||
        (isRecord(data.parameters) &&
            isRecord(data.parameters[WORKSPACE_TABLE_TRIGGER_KEY]));
    if ((serviceMatches && actionMatches) || (serviceMatches && hasTriggerConfig)) {
        return true;
    }
    return Boolean(
        hasTriggerConfig &&
        !data.serviceId &&
        !data.service &&
        !data.action
    );
};

const readWorkspaceTableTriggerConfig = (
    source: any
): { table_id: string; event_type: string } => {
    if (!isRecord(source)) return { table_id: '', event_type: '' };
    const nested = isRecord(source[WORKSPACE_TABLE_TRIGGER_KEY])
        ? source[WORKSPACE_TABLE_TRIGGER_KEY]
        : null;
    const raw = nested || source;
    return {
        table_id: typeof raw?.table_id === 'string' ? raw.table_id : '',
        event_type: typeof raw?.event_type === 'string' ? raw.event_type : '',
    };
};

interface WorkspaceTableTriggerBindingSummary {
    id: string;
    table_id: string;
    workflow_id: string;
    trigger_node_id: string;
    event_type: string;
    enabled: boolean;
    revision: number;
}

type TriggerActivationStatus =
    | 'idle'
    | 'checking'
    | 'incomplete'
    | 'unsaved'
    | 'ready'
    | 'error';

interface TriggerActivationError {
    message: string;
    code?: string;
}

interface TriggerActivationState {
    key: string;
    status: TriggerActivationStatus;
    loading: boolean;
    binding: WorkspaceTableTriggerBindingSummary | null;
    error: TriggerActivationError | null;
    action: 'create' | 'enable' | 'disable' | null;
}

const EMPTY_TRIGGER_ACTIVATION_STATE: TriggerActivationState = {
    key: '',
    status: 'idle',
    loading: false,
    binding: null,
    error: null,
    action: null,
};

const makeWorkspaceTableTriggerSelectionKey = (
    nodeId: string | null,
    workflowId: string,
    tableId: string,
    eventType: string
): string =>
    JSON.stringify([
        nodeId || '',
        workflowId || '',
        tableId || '',
        eventType || '',
    ]);

const fetchWorkspaceTablesList = async (): Promise<WorkspaceTableSummary[]> => {
    const response = await apiClient.get(WORKSPACE_TABLES_API);
    const payload = unwrapWorkspaceTablesResponse(response);
    const normalized = normalizeWorkspaceTablesPayload(payload);
    if (normalized === null) {
        throw new Error('The server returned a malformed workspace tables response.');
    }
    return normalized;
};

const formatWorkspaceTablesError = (error: any): string => {
    const status = error?.status ?? error?.response?.status;
    if (status === 401) return 'Authentication required. Please sign in again.';
    if (status === 403) return 'You do not have permission to view workspace tables.';
    if (typeof status === 'number' && status >= 500) {
        return 'The server could not load workspace tables. Please try again.';
    }
    if (error instanceof Error && error.message && !/^Failed to load workspace tables/.test(error.message)) {
        return error.message;
    }
    return 'Check your connection and try again.';
};

const normalizeWorkspaceTableTriggerBinding = (
    raw: any
): WorkspaceTableTriggerBindingSummary | null => {
    if (!isRecord(raw) || raw.id === undefined || raw.id === null || String(raw.id) === '') {
        return null;
    }
    const revision = Number(raw.revision);
    if (!Number.isInteger(revision)) return null;
    return {
        id: String(raw.id),
        table_id: raw.table_id === undefined || raw.table_id === null ? '' : String(raw.table_id),
        workflow_id: raw.workflow_id === undefined || raw.workflow_id === null ? '' : String(raw.workflow_id),
        trigger_node_id:
            raw.trigger_node_id === undefined || raw.trigger_node_id === null
                ? ''
                : String(raw.trigger_node_id),
        event_type: raw.event_type === undefined || raw.event_type === null ? '' : String(raw.event_type),
        enabled: raw.enabled === true,
        revision,
    };
};

const triggerBindingMatchesSelection = (
    binding: WorkspaceTableTriggerBindingSummary,
    selection: {
        workflowId: string;
        nodeId: string;
        tableId: string;
        eventType: string;
    }
): boolean =>
    binding.table_id === selection.tableId &&
    binding.workflow_id === selection.workflowId &&
    binding.trigger_node_id === selection.nodeId &&
    binding.event_type === selection.eventType;

const fetchSavedWorkflowDefinition = async (workflowId: string): Promise<any> => {
    const response = await apiClient.get(
        `/api/v1/workflows/workflows/${encodeURIComponent(workflowId)}`
    );
    const payload = unwrapWorkspaceTablesResponse(response);
    return isRecord(payload) ? payload : null;
};

const savedWorkflowContainsTrigger = (
    workflow: any,
    selection: {
        workflowId: string;
        nodeId: string;
        tableId: string;
        eventType: string;
    }
): boolean => {
    if (!isRecord(workflow)) return false;
    if (
        workflow.id !== undefined &&
        workflow.id !== null &&
        String(workflow.id) !== selection.workflowId
    ) {
        return false;
    }
    if (!Array.isArray(workflow.nodes)) return false;
    const matchingNodes = workflow.nodes.filter(
        (node: any) => isRecord(node) && String(node.id) === selection.nodeId
    );
    if (matchingNodes.length !== 1) return false;
    const node = matchingNodes[0];
    if (node.type !== 'trigger') return false;
    if (!isRecord(node.config)) return false;
    if ('event_subscription' in node.config) return false;
    const rawTrigger = node.config[WORKSPACE_TABLE_TRIGGER_KEY];
    if (!isRecord(rawTrigger)) return false;
    const keys = Object.keys(rawTrigger);
    if (
        keys.length !== 2 ||
        !keys.includes('table_id') ||
        !keys.includes('event_type')
    ) {
        return false;
    }
    return (
        rawTrigger.table_id === selection.tableId &&
        rawTrigger.event_type === selection.eventType &&
        isWorkspaceTableTriggerEventType(selection.eventType)
    );
};

const fetchWorkspaceTableBindings = async (
    tableId: string
): Promise<WorkspaceTableTriggerBindingSummary[]> => {
    const response = await apiClient.get(
        `${WORKSPACE_TABLES_API}/${encodeURIComponent(tableId)}/bindings`
    );
    const payload = unwrapWorkspaceTablesResponse(response);
    if (!Array.isArray(payload)) {
        throw new Error('The server returned a malformed trigger bindings response.');
    }
    return payload.map((item: any) => {
        const normalized = normalizeWorkspaceTableTriggerBinding(item);
        if (!normalized) {
            throw new Error('The server returned a malformed trigger binding.');
        }
        return normalized;
    });
};

const createWorkspaceTableTriggerBinding = async (
    tableId: string,
    payload: {
        workflow_id: string;
        trigger_node_id: string;
        event_type: WorkspaceTableTriggerEventType;
    }
): Promise<any> => {
    const response = await apiClient.post(
        `${WORKSPACE_TABLES_API}/${encodeURIComponent(tableId)}/bindings`,
        payload
    );
    return unwrapWorkspaceTablesResponse(response);
};

const transitionWorkspaceTableTriggerBinding = async (
    tableId: string,
    bindingId: string,
    transition: 'enable' | 'disable',
    expectedRevision: number
): Promise<any> => {
    const response = await apiClient.post(
        `${WORKSPACE_TABLES_API}/${encodeURIComponent(tableId)}/bindings/${encodeURIComponent(bindingId)}/${transition}`,
        { expected_revision: expectedRevision }
    );
    return unwrapWorkspaceTablesResponse(response);
};

const formatTriggerActivationError = (
    error: any,
    fallback: string
): TriggerActivationError => {
    const candidates = [error?.response?.data, error?.data, error];
    for (const candidate of candidates) {
        if (!isRecord(candidate)) continue;
        const detail = candidate.detail;
        if (typeof detail === 'string' && detail.trim()) {
            return { message: detail.trim(), code: undefined };
        }
        if (isRecord(detail)) {
            const message =
                typeof detail.message === 'string' && detail.message.trim()
                    ? detail.message.trim()
                    : '';
            const code =
                typeof detail.error === 'string' && detail.error.trim()
                    ? detail.error.trim()
                    : undefined;
            if (message || code) {
                return { message: message || code!, code: message ? code : undefined };
            }
        }
        const message =
            typeof candidate.message === 'string' && candidate.message.trim()
                ? candidate.message.trim()
                : '';
        const code =
            typeof candidate.error === 'string' && candidate.error.trim()
                ? candidate.error.trim()
                : undefined;
        if (message || code) {
            return { message: message || code!, code: message ? code : undefined };
        }
    }
    if (error instanceof Error && error.message) {
        return { message: error.message, code: undefined };
    }
    return { message: fallback, code: undefined };
};

const ArrayTextarea = ({ value, onChange, placeholder, displayName }: {
    value: unknown; onChange: (value: string[]) => void; placeholder?: string; displayName: string;
}) => {
    const formatted = Array.isArray(value) ? value.join(', ') : String(value ?? '');
    const [draft, setDraft] = useState<string | null>(null);
    useEffect(() => {
        setDraft(current => {
            if (current !== null && parseList(current).join(', ') !== formatted) return null;
            return current;
        });
    }, [formatted]);
    return (
        <Textarea
            value={draft ?? formatted}
            onChange={(event) => {
                const next = event.target.value;
                setDraft(next);
                onChange(parseList(next));
            }}
            onBlur={() => setDraft(null)}
            placeholder={placeholder || 'Item 1, Item 2...'}
            aria-label={`${displayName} (List)`}
            className="text-sm min-h-[60px]"
        />
    );
};
const ArrayFieldInput = ({ value, onChange, displayName, required, placeholder, description }: {
    value: unknown; onChange: (value: string[]) => void; displayName: string;
    required?: boolean; placeholder?: string; description?: React.ReactNode;
}) => (
    <div className="space-y-1.5">
        <Label className="text-xs font-semibold flex items-center gap-1">
            {displayName} (List)
            {required && <span className="text-red-500">*</span>}
        </Label>
        <ArrayTextarea value={value} onChange={onChange} placeholder={placeholder} displayName={displayName} />
        <p className="text-[10px] text-gray-500 dark:text-gray-400">Comma-separated values</p>
        {description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{description}</p>}
    </div>
);

const NodeConfigSidebar: React.FC<NodeConfigSidebarProps> = ({
    selectedNode,
    allNodes,
    onClose,
    onUpdateNode
}) => {
    const [loading, setLoading] = useState(false);
    const [metadata, setMetadata] = useState<any>(null);
    const [metadataServiceId, setMetadataServiceId] = useState<string | null>(null);
    const [config, setConfig] = useState<any>(() => getEditableConfig(selectedNode));
    const [activeTab, setActiveTab] = useState<'config' | 'test'>('config');
    const [dynamicOptions, setDynamicOptions] = useState<Record<string, { options: any[], loading: boolean }>>({});
    const [workspaceTables, setWorkspaceTables] = useState<WorkspaceTableSummary[]>([]);
    const [workspaceTablesLoading, setWorkspaceTablesLoading] = useState(false);
    const [workspaceTablesError, setWorkspaceTablesError] = useState<string | null>(null);
    const [triggerActivationState, setTriggerActivationState] = useState<TriggerActivationState>(
        EMPTY_TRIGGER_ACTIVATION_STATE
    );
    const [triggerActivationReloadKey, setTriggerActivationReloadKey] = useState(0);
    const [connections, setConnections] = useState<any[]>([]);
    const [selectedConnection, setSelectedConnection] = useState<string | null>(null);
    const [isRefreshing, setIsRefreshing] = useState(false);
    const [isAuthLoading, setIsAuthLoading] = useState(false);
    const [isManageModalOpen, setIsManageModalOpen] = useState(false);
    const handleConnectionChangeRef = useRef<(connectionId: string) => void>(() => {});
    const fetchAllDynamicFieldsRef = useRef<(connectionId: string) => void>(() => {});
    const configuredConnectionIdRef = useRef<string | undefined>(config.connectionId);
    const metadataRequestRef = useRef(0);
    const workspaceTablesRequestRef = useRef(0);
    const triggerActivationRequestRef = useRef(0);
    const configNodeIdRef = useRef<string | null>(selectedNode?.id ?? null);
    const getActiveConfig = () =>
        configNodeIdRef.current === selectedNode?.id ? config : getEditableConfig(selectedNode);
    const { toast } = useToast();

    const loadWorkspaceTables = useCallback(async () => {
        const requestId = ++workspaceTablesRequestRef.current;
        setWorkspaceTablesLoading(true);
        setWorkspaceTablesError(null);
        setWorkspaceTables([]);
        try {
            const tables = await fetchWorkspaceTablesList();
            if (requestId !== workspaceTablesRequestRef.current) return;
            setWorkspaceTables(tables);
        } catch (error) {
            if (requestId !== workspaceTablesRequestRef.current) return;
            setWorkspaceTablesError(formatWorkspaceTablesError(error));
            setWorkspaceTables([]);
        } finally {
            if (requestId === workspaceTablesRequestRef.current) {
                setWorkspaceTablesLoading(false);
            }
        }
    }, []);

    const selectedNodeId = selectedNode?.id ?? null;
    const isSelectedNodeWorkspaceTableAction = isWorkspaceTableCreateRowAction(
        selectedNode?.data?.serviceId,
        selectedNode?.data?.service,
        selectedNode?.data?.action
    );
    const isSelectedNodeWorkspaceTableTrigger = isWorkspaceTableTriggerNodeData(
        selectedNode?.data
    );
    const isSelectedNodeWorkspaceTable =
        isSelectedNodeWorkspaceTableAction || isSelectedNodeWorkspaceTableTrigger;
    const renderActiveConfig =
        configNodeIdRef.current === selectedNodeId
            ? config
            : getEditableConfig(selectedNode);
    const activeTriggerConfig = readWorkspaceTableTriggerConfig(renderActiveConfig);
    const triggerTableId = activeTriggerConfig.table_id;
    const triggerEventType = activeTriggerConfig.event_type;
    const triggerWorkflowId = (() => {
        const direct = selectedNode?.data?._workflowId;
        if (typeof direct === 'string' && direct) return direct;
        const fromNodes = Array.isArray(allNodes)
            ? allNodes.find(
                  (node: any) =>
                      typeof node?.data?._workflowId === 'string' &&
                      node.data._workflowId
              )?.data?._workflowId
            : undefined;
        return typeof fromNodes === 'string' ? fromNodes : '';
    })();
    const triggerSelectionKey =
        isSelectedNodeWorkspaceTableTrigger && selectedNodeId
            ? makeWorkspaceTableTriggerSelectionKey(
                  selectedNodeId,
                  triggerWorkflowId,
                  triggerTableId,
                  triggerEventType
              )
            : '';

    useEffect(() => {
        configuredConnectionIdRef.current = config.connectionId;
    }, [config.connectionId]);

    useEffect(() => {
        // The table listing belongs to the selected node and action/trigger, not
        // to every edit-driven node object refresh. Keeping this keyed to the
        // stable node ID avoids refetching and clearing typed fields while the
        // user edits the same step.
        workspaceTablesRequestRef.current += 1;
        if (selectedNodeId && isSelectedNodeWorkspaceTable) {
            void loadWorkspaceTables();
        } else {
            setWorkspaceTables([]);
            setWorkspaceTablesLoading(false);
            setWorkspaceTablesError(null);
        }
        return () => {
            // Invalidate any in-flight listing when switching nodes, closing,
            // or unmounting so a stale response cannot update this list.
            workspaceTablesRequestRef.current += 1;
        };
    }, [selectedNodeId, isSelectedNodeWorkspaceTable, loadWorkspaceTables]);

    useEffect(() => {
        // Invalidate any metadata request from the previously selected node so
        // a late response cannot repopulate fields for the new selection.
        const requestId = ++metadataRequestRef.current;
        setMetadata(null);
        setMetadataServiceId(null);
        setLoading(false);
        setDynamicOptions({});
        setConnections([]);

        const serviceId = selectedNode?.data?.serviceId;
        const actionId = selectedNode?.data?.action;
        const nativeAction =
            findNativePieceAction(serviceId, actionId) ||
            findNativePieceAction(selectedNode?.data?.service, actionId);
        const nativeTrigger = isWorkspaceTableTriggerNodeData(selectedNode?.data)
            ? findNativePieceTrigger(serviceId, actionId) ||
              findNativePieceTrigger(selectedNode?.data?.service, actionId)
            : undefined;
        const storedConfig = getEditableConfig(selectedNode);
        const nextConfig = applyActionPropDefaults(storedConfig, nativeAction?.props);
        setConfig(nextConfig);
        configNodeIdRef.current = selectedNode?.id ?? null;
        setSelectedConnection(nextConfig.connectionId || null);

        // Native actions/triggers with data-declared inputs do not need the
        // bridge at all. Everything else keeps the existing metadata lookup.
        if (serviceId && serviceId !== 'workflow_event' && !nativeAction?.props && !nativeTrigger) {
            void fetchMetadata(serviceId, requestId);
        }
    }, [selectedNode]);

    useEffect(() => {
        if (!isSelectedNodeWorkspaceTableTrigger || !selectedNodeId) {
            triggerActivationRequestRef.current += 1;
            setTriggerActivationState(EMPTY_TRIGGER_ACTIVATION_STATE);
            return;
        }

        const requestId = ++triggerActivationRequestRef.current;
        const key = triggerSelectionKey;
        const setForThisSelection = (
            next: Omit<TriggerActivationState, 'key'>
        ) => {
            if (requestId !== triggerActivationRequestRef.current) return;
            setTriggerActivationState({ key, ...next });
        };

        if (
            !triggerTableId ||
            !isWorkspaceTableTriggerEventType(triggerEventType)
        ) {
            setForThisSelection({
                status: 'incomplete',
                loading: false,
                binding: null,
                error: null,
                action: null,
            });
            return;
        }

        if (!triggerWorkflowId) {
            setForThisSelection({
                status: 'unsaved',
                loading: false,
                binding: null,
                error: null,
                action: null,
            });
            return;
        }

        const selection = {
            workflowId: triggerWorkflowId,
            nodeId: selectedNodeId,
            tableId: triggerTableId,
            eventType: triggerEventType,
        };
        setForThisSelection({
            status: 'checking',
            loading: true,
            binding: null,
            error: null,
            action: null,
        });

        (async () => {
            try {
                const savedWorkflow = await fetchSavedWorkflowDefinition(
                    selection.workflowId
                );
                if (requestId !== triggerActivationRequestRef.current) return;
                if (!savedWorkflowContainsTrigger(savedWorkflow, selection)) {
                    setForThisSelection({
                        status: 'unsaved',
                        loading: false,
                        binding: null,
                        error: null,
                        action: null,
                    });
                    return;
                }
                const bindings = await fetchWorkspaceTableBindings(
                    selection.tableId
                );
                if (requestId !== triggerActivationRequestRef.current) return;
                const matchingBinding =
                    bindings.find((binding) =>
                        triggerBindingMatchesSelection(binding, selection)
                    ) || null;
                if (matchingBinding) {
                    setForThisSelection({
                        status: 'ready',
                        loading: false,
                        binding: matchingBinding,
                        error: null,
                        action: null,
                    });
                    return;
                }
                // A saved, authoritative trigger with no binding yet gets one
                // disabled binding. Enabling it always requires an explicit
                // user transition.
                const rawCreated = await createWorkspaceTableTriggerBinding(
                    selection.tableId,
                    {
                        workflow_id: selection.workflowId,
                        trigger_node_id: selection.nodeId,
                        event_type: selection.eventType,
                    }
                );
                if (requestId !== triggerActivationRequestRef.current) return;
                const normalizedCreated =
                    normalizeWorkspaceTableTriggerBinding(rawCreated);
                if (!normalizedCreated) {
                    throw new Error(
                        'The server returned a malformed trigger binding response.'
                    );
                }
                const authoritativeCreated = {
                    ...normalizedCreated,
                    table_id: normalizedCreated.table_id || selection.tableId,
                    workflow_id:
                        normalizedCreated.workflow_id || selection.workflowId,
                    trigger_node_id:
                        normalizedCreated.trigger_node_id || selection.nodeId,
                    event_type:
                        normalizedCreated.event_type || selection.eventType,
                };
                if (
                    !triggerBindingMatchesSelection(
                        authoritativeCreated,
                        selection
                    )
                ) {
                    throw new Error(
                        'The server returned a trigger binding that does not match this trigger.'
                    );
                }
                setForThisSelection({
                    status: 'ready',
                    loading: false,
                    binding: authoritativeCreated,
                    error: null,
                    action: null,
                });
            } catch (error) {
                setForThisSelection({
                    status: 'error',
                    loading: false,
                    binding: null,
                    error: formatTriggerActivationError(
                        error,
                        'Could not load trigger activation state.'
                    ),
                    action: null,
                });
            }
        })();

        return () => {
            if (triggerActivationRequestRef.current === requestId) {
                triggerActivationRequestRef.current += 1;
            }
        };
    }, [
        isSelectedNodeWorkspaceTableTrigger,
        selectedNodeId,
        triggerSelectionKey,
        triggerTableId,
        triggerEventType,
        triggerWorkflowId,
        triggerActivationReloadKey,
    ]);

    // Fetch user connections for this piece
    const fetchConnections = useCallback(async () => {
        if (!metadata?.auth) return;
        setIsRefreshing(true);
        try {
            const response = await fetch(`/api/v1/connections?integration_id=${encodeURIComponent(metadata.serviceId)}`);
            if (response.ok) {
                const data = await response.json();

                // Guard against malformed/non-array payloads: the connections
                // dropdown renders `connections.map(...)` and would crash the
                // whole sidebar if a non-array response were stored.
                if (!Array.isArray(data)) {
                    setConnections([]);
                    setSelectedConnection(null);
                    return;
                }

                setConnections(data);

                // If we have a stored connectionId in config, select it
                const configuredConnectionId = configuredConnectionIdRef.current;
                if (configuredConnectionId && data.some((conn: any) => conn.id === configuredConnectionId)) {
                    setSelectedConnection(configuredConnectionId);
                } else if (data.length > 0) {
                    // Auto-select first connection if none selected
                    handleConnectionChangeRef.current(data[0].id);
                } else {
                    setSelectedConnection(null); // No connections available
                }
            } else {
                console.error("Failed to fetch connections:", response.statusText);
                setConnections([]);
                setSelectedConnection(null);
            }
        } catch (error) {
            console.error("Failed to fetch connections:", error);
            setConnections([]);
            setSelectedConnection(null);
        } finally {
            setIsRefreshing(false);
        }
    }, [metadata]);

    useEffect(() => {
        if (metadata?.auth) {
            void fetchConnections();
        }
    }, [fetchConnections, metadata?.auth]); // Re-fetch connections when metadata (and thus serviceId) is available

    const handleMessage = (event: MessageEvent) => {
        if (event.data.type === 'AUTH_SUCCESS') {
            console.log("Auth successful!");
            fetchConnections(); // Re-fetch connections after successful auth
            setIsAuthLoading(false); // Stop loading state
            window.removeEventListener('message', handleMessage);
        } else if (event.data.type === 'AUTH_ERROR' || event.data.type === 'AUTH_CANCEL') {
            console.log("Auth failed or cancelled.");
            setIsAuthLoading(false); // Stop loading state
            window.removeEventListener('message', handleMessage);
        }
    };

    const handleStartAuth = async () => {
        if (!metadata) return;
        setIsAuthLoading(true);
        try {
            const response = await fetch(`/api/v1/integrations/universal/authorize?service_id=${encodeURIComponent(metadata.serviceId)}`);
            if (response.ok) {
                const data = await response.json();

                if (data.url) {
                    const width = 600;
                    const height = 700;
                    const left = window.screenX + (window.outerWidth - width) / 2;
                    const top = window.screenY + (window.outerHeight - height) / 2;

                    window.open(
                        data.url,
                        'Connect Integration',
                        `width=${width},height=${height},left=${left},top=${top}`
                    );
                    window.addEventListener('message', handleMessage); // Listen for success message from popup
                } else {
                    throw new Error("No authorization URL received.");
                }
            } else {
                throw new Error(`API error: ${response.status} ${response.statusText}`);
            }
        } catch (error) {
            console.error("Failed to start auth:", error);
            setIsAuthLoading(false);
            toast({
                title: "Authentication Failed",
                description: "Could not initiate the authentication flow. Please try again.",
                variant: "error"
            });
        }
    };

    const fetchMetadata = async (pieceId: string, requestId: number) => {
        setLoading(true);
        try {
            // Updated to use the new External Integrations API
            const response = await fetch(`/api/v1/external-integrations/${encodeURIComponent(pieceId)}`);
            if (response.ok) {
                const data = await response.json();
                if (requestId !== metadataRequestRef.current) return;
                setMetadata(data);
                setMetadataServiceId(pieceId);
            }
        } catch (error) {
            if (requestId === metadataRequestRef.current) {
                console.error("Error fetching piece metadata:", error);
            }
        } finally {
            if (requestId === metadataRequestRef.current) {
                setLoading(false);
            }
        }
    };

    // ... (keep fetchMetadata as is, from previous step)

    // RESTORED HANDLERS:
    const handleInputChange = (key: string, value: any) => {
        const newConfig = { ...getActiveConfig(), [key]: value };
        setConfig(newConfig);
        onUpdateNode(selectedNode.id, { ...selectedNode.data, config: newConfig });

        // Check for dependent dynamic fields
        triggerDependentFields(key, value);
    };

    const handleConnectionChange = useCallback((connectionId: string) => {
        setSelectedConnection(connectionId);
        const newConfig = { ...getActiveConfig(), connectionId };
        setConfig(newConfig);
        onUpdateNode(selectedNode.id, { ...selectedNode.data, config: newConfig });

        // Trigger all dynamic fields for this piece
        fetchAllDynamicFieldsRef.current(connectionId);
    }, [config, onUpdateNode, selectedNode]);

    const triggerDependentFields = (changedKey: string, newValue: any) => {
        // Implementation for Activepieces "refreshers"
        // If this field is a refresher for other fields, trigger them
        if (metadata && metadataServiceId === selectedNode.data.serviceId) {
            const currentAction = metadata.actions?.find((a: any) => a.name === selectedNode.data.action) ||
                metadata.triggers?.find((t: any) => t.name === selectedNode.data.action);

            if (currentAction?.props) {
                Object.entries(currentAction.props).forEach(([key, prop]: [string, any]) => {
                    if (prop.refreshers?.includes(changedKey)) {
                        fetchDynamicOptions(key, prop);
                    }
                });
            }
        }
    };

    const fetchAllDynamicFields = (connectionId: string) => {
        if (metadata && metadataServiceId === selectedNode.data.serviceId) {
            const currentAction = metadata.actions?.find((a: any) => a.name === selectedNode.data.action) ||
                metadata.triggers?.find((t: any) => t.name === selectedNode.data.action);

            if (currentAction?.props) {
                Object.entries(currentAction.props).forEach(([key, prop]: [string, any]) => {
                    // DYNAMIC fields (no static options) must also be refreshed
                    // after a connection change — otherwise they would show
                    // "Select an option" forever with no way to load options.
                    if ((prop.type === 'DROPDOWN' || prop.type === 'DYNAMIC') && !prop.options?.options) {
                        fetchDynamicOptions(key, prop, connectionId);
                    }
                });
            }
        }
    };

    const fetchDynamicOptions = async (key: string, prop: any, connectionId?: string) => {
        setDynamicOptions(prev => ({ ...prev, [key]: { options: [], loading: true } }));
        try {
            const response = await fetch('/api/v1/integrations/dynamic-options', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    pieceId: selectedNode.data.serviceId,
                    actionName: selectedNode.data.action,
                    propertyName: key,
                    connectionId: connectionId || selectedConnection,
                    config: config
                })
            });
            if (response.ok) {
                const data = await response.json();
                setDynamicOptions(prev => ({
                    ...prev,
                    [key]: { options: data.options || [], loading: false }
                }));
            }
        } catch (error) {
            console.error(`Error fetching dynamic options for ${key}:`, error);
            setDynamicOptions(prev => ({ ...prev, [key]: { options: [], loading: false } }));
        }
    };

    useEffect(() => {
        handleConnectionChangeRef.current = handleConnectionChange;
        fetchAllDynamicFieldsRef.current = fetchAllDynamicFields;
    });

    const renderField = (key: string, prop: any) => {
        const value = getActiveConfig()[key] ?? prop.defaultValue ?? '';
        const displayName = prop.displayName || key;

        switch (prop.type) {
            case 'SHORT_TEXT':
            case 'TEXT': // Alias
                return (
                    <div className="space-y-1.5">
                        <div className="flex justify-between items-center">
                            <Label className="text-xs font-semibold flex items-center gap-1">
                                {displayName}
                                {prop.required && <span className="text-red-500">*</span>}
                            </Label>
                            <VariablePicker
                                onSelect={(v: string) => handleInputChange(key, (value + v))}
                                trigger={<Button variant="ghost" size="icon" className="h-6 w-6 text-purple-600"><Variable className="h-3 w-3" /></Button>}
                                availableNodes={allNodes.filter(n => n.id !== selectedNode.id)}
                            />
                        </div>
                        <Input
                            value={value}
                            onChange={(e) => handleInputChange(key, e.target.value)}
                            placeholder={prop.placeholder || prop.description}
                            className="text-sm h-8"
                        />
                        {prop.description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{prop.description}</p>}
                    </div>
                );
            case 'LONG_TEXT':
                return (
                    <div className="space-y-1.5">
                        <div className="flex justify-between items-center">
                            <Label className="text-xs font-semibold flex items-center gap-1">
                                {displayName}
                                {prop.required && <span className="text-red-500">*</span>}
                            </Label>
                            <VariablePicker
                                onSelect={(v: string) => handleInputChange(key, (value + v))}
                                trigger={<Button variant="ghost" size="icon" className="h-6 w-6 text-purple-600"><Variable className="h-3 w-3" /></Button>}
                                availableNodes={allNodes.filter(n => n.id !== selectedNode.id)}
                            />
                        </div>
                        <Textarea
                            value={value}
                            onChange={(e) => handleInputChange(key, e.target.value)}
                            placeholder={prop.description}
                            className="text-sm min-h-[80px]"
                        />
                        {prop.description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{prop.description}</p>}
                    </div>
                );
            case 'NUMBER':
                return (
                    <div className="space-y-1.5">
                        <Label className="text-xs font-semibold flex items-center gap-1">
                            {displayName}
                            {prop.required && <span className="text-red-500">*</span>}
                        </Label>
                        <Input
                            type="number"
                            value={value}
                            onChange={(e) => handleInputChange(key, parseFloat(e.target.value))}
                            placeholder={prop.description}
                            className="text-sm h-8"
                        />
                        {prop.description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{prop.description}</p>}
                    </div>
                );
            case 'DROPDOWN':
            case 'STATIC_DROPDOWN': // ActivePieces type
            case 'DYNAMIC': // Dynamic dropdowns
                const dynamic = dynamicOptions[key];
                const options = prop.options?.options || dynamic?.options || [];
                const fieldLoading = dynamic?.loading || false;

                return (
                    <div className="space-y-1.5">
                        <Label className="text-xs font-semibold flex items-center gap-1">
                            {displayName}
                            {prop.required && <span className="text-red-500">*</span>}
                            {fieldLoading && <Loader2 className="h-3 w-3 animate-spin text-purple-600 ml-1" />}
                        </Label>
                        <Select value={value?.toString()} onValueChange={(v: string) => handleInputChange(key, v)}>
                            <SelectTrigger className="h-8 text-sm">
                                <SelectValue placeholder={prop.placeholder || (fieldLoading ? "Loading..." : "Select an option")} />
                            </SelectTrigger>
                            <SelectContent>
                                {options.map((opt: any, idx: number) => {
                                    const val = opt.value?.toString() ?? "";
                                    return (
                                        <SelectItem key={`${val}-${idx}`} value={val}>
                                            {opt.label}
                                        </SelectItem>
                                    );
                                })}
                            </SelectContent>
                        </Select>
                        {prop.description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{prop.description}</p>}
                    </div>
                );
            case 'MARKDOWN':
                return (
                    <div className="p-3 bg-blue-50/30 rounded border border-blue-100 text-[11px] text-blue-900 leading-relaxed prose prose-sm max-w-none">
                        {prop.description?.split('\n').map((line: string, i: number) => (
                            <React.Fragment key={i}>
                                {line}
                                <br />
                            </React.Fragment>
                        ))}
                    </div>
                );
            case 'CHECKBOX':
                return (
                    <div className="flex items-center justify-between py-2">
                        <div className="space-y-0.5">
                            <Label className="text-xs font-semibold">{displayName}</Label>
                            {prop.description && <p className="text-[10px] text-gray-500 dark:text-gray-400">{prop.description}</p>}
                        </div>
                        <Switch
                            checked={!!value}
                            onCheckedChange={(v: boolean) => handleInputChange(key, v)}
                        />
                    </div>
                );
            case 'ARRAY': return (
                <ArrayFieldInput key={`${selectedNode?.id ?? ''}:${key}`}
                    value={value}
                    onChange={(nextValue) => handleInputChange(key, nextValue)}
                    displayName={displayName}
                    required={prop.required}
                    placeholder={prop.placeholder}
                    description={typeof prop.description === 'string' ? prop.description : undefined}
                />
            );
            case 'OBJECT':
            case 'JSON_OBJECT':
                return (
                    <div className="space-y-1.5">
                        <Label className="text-xs font-semibold flex items-center gap-1">
                            {displayName} (JSON)
                            {prop.required && <span className="text-red-500">*</span>}
                        </Label>
                        <Textarea
                            value={typeof value === 'object' ? JSON.stringify(value, null, 2) : value}
                            onChange={(e) => {
                                try {
                                    handleInputChange(key, JSON.parse(e.target.value));
                                } catch (err) {
                                    // Handle invalid JSON gracefully or just store string until valid
                                    // For now, updating metadata only on valid JSON might be safer or storing string
                                }
                            }}
                            placeholder='{ "key": "value" }'
                            className="text-sm min-h-[100px] font-mono"
                        />
                    </div>
                );
            default:
                // Fallback for unknown types - treat as short text
                return (
                    <div className="space-y-1.5">
                        <div className="flex justify-between items-center">
                            <Label className="text-xs font-semibold flex items-center gap-1">
                                {displayName} <span className="text-gray-400 font-normal">({prop.type})</span>
                                {prop.required && <span className="text-red-500">*</span>}
                            </Label>
                        </div>
                        <Input
                            value={value}
                            onChange={(e) => handleInputChange(key, e.target.value)}
                            placeholder={prop.description}
                            className="text-sm h-8"
                        />
                    </div>
                );
        }
    };

    const handleWorkspaceTableChange = (tableId: string) => {
        if (!selectedNode) return;
        const currentConfig = getActiveConfig();
        if (currentConfig.table_id === tableId) return;
        // A row shape belongs to the table it was entered for. Switching
        // tables always starts from a clean data object for the new table.
        const nextConfig = {
            ...currentConfig,
            table_id: tableId,
            data: {},
        };
        setConfig(nextConfig);
        onUpdateNode(selectedNode.id, { ...selectedNode.data, config: nextConfig });
    };

    const handleWorkspaceColumnChange = (columnName: string, value: any) => {
        if (!selectedNode) return;
        const currentConfig = getActiveConfig();
        const currentData = isRecord(currentConfig.data) ? currentConfig.data : {};
        const nextConfig = {
            ...currentConfig,
            data: {
                ...currentData,
                [columnName]: value,
            },
        };
        setConfig(nextConfig);
        onUpdateNode(selectedNode.id, { ...selectedNode.data, config: nextConfig });
    };

    const renderWorkspaceTableColumn = (column: WorkspaceTableColumn, rowData: Record<string, any>) => {
        const columnKey = column.id || column.name;
        const value = rowData[column.name];
        const textValue = value === undefined || value === null ? '' : String(value);
        const label = (
            <Label className="text-xs font-semibold flex items-center gap-1">
                {column.name}
                <span className="text-[10px] font-normal text-gray-400">({column.type})</span>
                {column.required && <span className="text-red-500">*</span>}
            </Label>
        );

        switch (column.type) {
            case 'boolean':
                return (
                    <div key={columnKey} className="flex items-center justify-between gap-3 py-1">
                        <div className="space-y-0.5">{label}</div>
                        <Switch
                            aria-label={column.name}
                            checked={value === true}
                            onCheckedChange={(checked: boolean) => handleWorkspaceColumnChange(column.name, checked)}
                        />
                    </div>
                );
            case 'number':
                return (
                    <div key={columnKey} className="space-y-1.5">
                        {label}
                        <Input
                            type="number"
                            aria-label={column.name}
                            value={textValue}
                            onChange={(e) => {
                                const raw = e.target.value;
                                if (raw.trim() === '') {
                                    handleWorkspaceColumnChange(column.name, null);
                                    return;
                                }
                                const parsed = Number(raw);
                                handleWorkspaceColumnChange(column.name, Number.isNaN(parsed) ? raw : parsed);
                            }}
                            placeholder={column.required ? 'Required' : 'Enter a number'}
                            className="text-sm h-8"
                        />
                    </div>
                );
            case 'select': {
                const options = column.options || [];
                if (options.length > 0) {
                    return (
                        <div key={columnKey} className="space-y-1.5">
                            {label}
                            <Select
                                value={value === undefined || value === null ? '' : String(value)}
                                onValueChange={(nextValue: string) => handleWorkspaceColumnChange(column.name, nextValue)}
                            >
                                <SelectTrigger className="h-8 text-sm" aria-label={column.name}>
                                    <SelectValue placeholder="Select a value" />
                                </SelectTrigger>
                                <SelectContent>
                                    {options.map((option, index) => (
                                        <SelectItem key={`${option}-${index}`} value={option}>
                                            {option}
                                        </SelectItem>
                                    ))}
                                </SelectContent>
                            </Select>
                        </div>
                    );
                }
                return (
                    <div key={columnKey} className="space-y-1.5">
                        {label}
                        <Input
                            aria-label={column.name}
                            value={textValue}
                            onChange={(e) => handleWorkspaceColumnChange(column.name, e.target.value)}
                            placeholder={column.required ? 'Required' : `Enter ${column.name}`}
                            className="text-sm h-8"
                        />
                    </div>
                );
            }
            case 'date':
            case 'email':
            case 'url':
            case 'text':
            default:
                return (
                    <div key={columnKey} className="space-y-1.5">
                        {label}
                        <Input
                            type={column.type === 'email' ? 'email' : column.type === 'url' ? 'url' : column.type === 'date' ? 'date' : 'text'}
                            aria-label={column.name}
                            value={textValue}
                            onChange={(e) => handleWorkspaceColumnChange(column.name, e.target.value)}
                            placeholder={column.required ? 'Required' : `Enter ${column.name}`}
                            className="text-sm h-8"
                        />
                    </div>
                );
        }
    };

    const invalidateTriggerActivationForSelection = (
        tableId: string,
        eventType: string
    ) => {
        triggerActivationRequestRef.current += 1;
        const key =
            isSelectedNodeWorkspaceTableTrigger && selectedNodeId
                ? makeWorkspaceTableTriggerSelectionKey(
                      selectedNodeId,
                      triggerWorkflowId,
                      tableId,
                      eventType
                  )
                : '';
        const complete =
            Boolean(tableId) && isWorkspaceTableTriggerEventType(eventType);
        setTriggerActivationState({
            key,
            status: complete
                ? triggerWorkflowId
                    ? 'checking'
                    : 'unsaved'
                : 'incomplete',
            loading: complete && Boolean(triggerWorkflowId),
            binding: null,
            error: null,
            action: null,
        });
    };

    const handleWorkspaceTableTriggerChange = (tableId: string) => {
        if (!selectedNode) return;
        const currentConfig = getActiveConfig();
        const currentTrigger = readWorkspaceTableTriggerConfig(currentConfig);
        if (currentTrigger.table_id === tableId) return;
        const nextEventType = isWorkspaceTableTriggerEventType(
            currentTrigger.event_type
        )
            ? currentTrigger.event_type
            : 'row_created';
        invalidateTriggerActivationForSelection(tableId, nextEventType);
        const nextConfig = {
            ...currentConfig,
            [WORKSPACE_TABLE_TRIGGER_KEY]: {
                table_id: tableId,
                event_type: nextEventType,
            },
        };
        delete nextConfig.table_id;
        delete nextConfig.event_type;
        delete nextConfig.event_subscription;
        setConfig(nextConfig);
        onUpdateNode(selectedNode.id, {
            ...selectedNode.data,
            config: nextConfig,
        });
    };

    const handleWorkspaceTableTriggerEventChange = (eventType: string) => {
        if (!selectedNode || !isWorkspaceTableTriggerEventType(eventType)) return;
        const currentConfig = getActiveConfig();
        const currentTrigger = readWorkspaceTableTriggerConfig(currentConfig);
        if (currentTrigger.event_type === eventType) return;
        invalidateTriggerActivationForSelection(
            currentTrigger.table_id,
            eventType
        );
        const nextConfig = {
            ...currentConfig,
            [WORKSPACE_TABLE_TRIGGER_KEY]: {
                table_id: currentTrigger.table_id,
                event_type: eventType,
            },
        };
        delete nextConfig.table_id;
        delete nextConfig.event_type;
        delete nextConfig.event_subscription;
        setConfig(nextConfig);
        onUpdateNode(selectedNode.id, {
            ...selectedNode.data,
            config: nextConfig,
        });
    };

    const handleCreateWorkspaceTableTriggerBinding = async () => {
        const current =
            triggerActivationState.key === triggerSelectionKey
                ? triggerActivationState
                : null;
        if (
            !selectedNode ||
            !selectedNodeId ||
            !isSelectedNodeWorkspaceTableTrigger ||
            !current ||
            current.status !== 'ready' ||
            current.binding ||
            current.action ||
            !triggerWorkflowId ||
            !triggerTableId ||
            !isWorkspaceTableTriggerEventType(triggerEventType)
        ) {
            return;
        }
        const key = triggerSelectionKey;
        const requestId = triggerActivationRequestRef.current;
        const selection = {
            workflowId: triggerWorkflowId,
            nodeId: selectedNodeId,
            tableId: triggerTableId,
            eventType: triggerEventType,
        };
        setTriggerActivationState((prev) =>
            prev.key === key ? { ...prev, action: 'create', error: null } : prev
        );
        try {
            const raw = await createWorkspaceTableTriggerBinding(
                selection.tableId,
                {
                    workflow_id: selection.workflowId,
                    trigger_node_id: selection.nodeId,
                    event_type: selection.eventType,
                }
            );
            if (requestId !== triggerActivationRequestRef.current) return;
            const normalized = normalizeWorkspaceTableTriggerBinding(raw);
            if (!normalized) {
                throw new Error(
                    'The server returned a malformed trigger binding response.'
                );
            }
            const authoritative = {
                ...normalized,
                table_id: normalized.table_id || selection.tableId,
                workflow_id: normalized.workflow_id || selection.workflowId,
                trigger_node_id:
                    normalized.trigger_node_id || selection.nodeId,
                event_type: normalized.event_type || selection.eventType,
            };
            if (!triggerBindingMatchesSelection(authoritative, selection)) {
                throw new Error(
                    'The server returned a trigger binding that does not match this trigger.'
                );
            }
            setTriggerActivationState((prev) =>
                prev.key === key
                    ? {
                          ...prev,
                          status: 'ready',
                          binding: authoritative,
                          action: null,
                          error: null,
                      }
                    : prev
            );
        } catch (error) {
            if (requestId !== triggerActivationRequestRef.current) return;
            setTriggerActivationState((prev) =>
                prev.key === key
                    ? {
                          ...prev,
                          action: null,
                          error: formatTriggerActivationError(
                              error,
                              'Could not create the trigger binding.'
                          ),
                      }
                    : prev
            );
        }
    };

    const handleToggleWorkspaceTableTriggerBinding = async () => {
        const current =
            triggerActivationState.key === triggerSelectionKey
                ? triggerActivationState
                : null;
        if (
            !selectedNode ||
            !selectedNodeId ||
            !isSelectedNodeWorkspaceTableTrigger ||
            !current ||
            current.status !== 'ready' ||
            !current.binding ||
            current.action ||
            !triggerWorkflowId ||
            !triggerTableId ||
            !isWorkspaceTableTriggerEventType(triggerEventType)
        ) {
            return;
        }
        const binding = current.binding;
        const selection = {
            workflowId: triggerWorkflowId,
            nodeId: selectedNodeId,
            tableId: triggerTableId,
            eventType: triggerEventType,
        };
        if (!triggerBindingMatchesSelection(binding, selection)) return;
        const transition = binding.enabled ? 'disable' : 'enable';
        const expectedRevision = binding.revision;
        const key = triggerSelectionKey;
        const requestId = triggerActivationRequestRef.current;
        setTriggerActivationState((prev) =>
            prev.key === key
                ? { ...prev, action: transition, error: null }
                : prev
        );
        try {
            const raw = await transitionWorkspaceTableTriggerBinding(
                selection.tableId,
                binding.id,
                transition,
                expectedRevision
            );
            if (requestId !== triggerActivationRequestRef.current) return;
            const normalized = normalizeWorkspaceTableTriggerBinding(raw);
            if (!normalized) {
                throw new Error(
                    'The server returned a malformed trigger binding response.'
                );
            }
            const authoritative = {
                ...normalized,
                table_id: normalized.table_id || binding.table_id,
                workflow_id: normalized.workflow_id || binding.workflow_id,
                trigger_node_id:
                    normalized.trigger_node_id || binding.trigger_node_id,
                event_type: normalized.event_type || binding.event_type,
            };
            if (
                authoritative.id !== binding.id ||
                !triggerBindingMatchesSelection(authoritative, selection)
            ) {
                throw new Error(
                    'The server returned a trigger binding that does not match this trigger.'
                );
            }
            setTriggerActivationState((prev) =>
                prev.key === key
                    ? {
                          ...prev,
                          binding: authoritative,
                          action: null,
                          error: null,
                      }
                    : prev
            );
        } catch (error) {
            if (requestId !== triggerActivationRequestRef.current) return;
            // Keep the previous binding state truthful until a transition
            // actually succeeds.
            setTriggerActivationState((prev) =>
                prev.key === key
                    ? {
                          ...prev,
                          action: null,
                          error: formatTriggerActivationError(
                              error,
                              'Could not update the trigger binding.'
                          ),
                      }
                    : prev
            );
        }
    };

    const renderWorkspaceTableSelector = (
        selectedTableId: string,
        onTableChange: (tableId: string) => void
    ) => {
        const selectedTable = selectedTableId
            ? workspaceTables.find((table) => table.id === selectedTableId)
            : undefined;
        return (
            <>
                {workspaceTablesLoading ? (
                    <div role="status" className="flex items-center gap-2 rounded-md border border-gray-200 dark:border-gray-700 px-3 py-2 text-xs text-gray-500 dark:text-gray-400">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        Loading workspace tables...
                    </div>
                ) : workspaceTablesError ? (
                    <div role="alert" className="space-y-2 rounded-md border border-red-200 bg-red-50 dark:bg-red-900/10 dark:border-red-900/40 p-3 text-xs text-red-700 dark:text-red-300">
                        <div className="flex items-start gap-2">
                            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                            <div>
                                <p className="font-medium">Failed to load workspace tables.</p>
                                <p className="text-[11px] opacity-80">{workspaceTablesError}</p>
                            </div>
                        </div>
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 text-xs"
                            onClick={() => void loadWorkspaceTables()}
                        >
                            Retry
                        </Button>
                    </div>
                ) : workspaceTables.length === 0 ? (
                    <div role="status" className="rounded-md border border-dashed border-gray-200 dark:border-gray-700 p-3 text-xs text-gray-500 dark:text-gray-400">
                        <p className="font-medium text-gray-600 dark:text-gray-300">No tables available.</p>
                        <p>Create a table in Atom Tables before adding this step.</p>
                    </div>
                ) : (
                    <>
                        <Select value={selectedTableId || ''} onValueChange={onTableChange}>
                            <SelectTrigger className="h-8 text-sm" aria-label="Workspace table">
                                <SelectValue placeholder="Select a table" />
                            </SelectTrigger>
                            <SelectContent>
                                {workspaceTables.map((table) => (
                                    <SelectItem key={table.id} value={table.id}>
                                        {table.name}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                        {selectedTableId && !selectedTable && (
                            <p role="status" className="text-[10px] text-amber-700 dark:text-amber-300">
                                The selected table is no longer available. Choose another table.
                            </p>
                        )}
                    </>
                )}
            </>
        );
    };

    const renderWorkspaceTableCreateRow = () => {
        const activeConfig = getActiveConfig();
        const selectedTableId = typeof activeConfig.table_id === 'string' ? activeConfig.table_id : '';
        const rowData = isRecord(activeConfig.data) ? activeConfig.data : {};
        const selectedTable = selectedTableId
            ? workspaceTables.find((table) => table.id === selectedTableId)
            : undefined;

        return (
            <div className="space-y-5" data-testid="workspace-table-create-row">
                <div className="space-y-1.5">
                    <Label className="text-xs font-semibold flex items-center gap-1">
                        Table <span className="text-red-500">*</span>
                    </Label>
                    {renderWorkspaceTableSelector(selectedTableId, handleWorkspaceTableChange)}
                    <p className="text-[10px] text-gray-500 dark:text-gray-400">
                        The row is added to the table selected by its stable ID.
                    </p>
                </div>

                {!workspaceTablesLoading && !workspaceTablesError && selectedTable && (
                    <div className="space-y-4">
                        <div className="flex items-center gap-2 text-[10px] font-bold text-gray-400 uppercase tracking-widest px-1">
                            <span>{selectedTable.name} columns</span>
                            <div className="h-[1px] flex-1 bg-gray-100 dark:bg-gray-800"></div>
                        </div>
                        {selectedTable.columns.length === 0 ? (
                            <p role="status" className="text-xs text-gray-500 dark:text-gray-400">
                                This table has no columns yet. Add columns in Atom Tables to set row values.
                            </p>
                        ) : (
                            selectedTable.columns.map((column) => (
                                <React.Fragment key={column.id || column.name}>
                                    {renderWorkspaceTableColumn(column, rowData)}
                                </React.Fragment>
                            ))
                        )}
                    </div>
                )}
            </div>
        );
    };

    const renderTriggerActivationError = (
        error: TriggerActivationError
    ) => (
        <div role="alert" className="space-y-2 rounded-md border border-red-200 bg-red-50 dark:bg-red-900/10 dark:border-red-900/40 p-3 text-xs text-red-700 dark:text-red-300">
            <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                <div>
                    <p className="font-medium">{error.message}</p>
                    {error.code && !error.message.includes(error.code) && (
                        <p className="text-[11px] opacity-80 font-mono">{error.code}</p>
                    )}
                </div>
            </div>
        </div>
    );

    const renderWorkspaceTableTrigger = () => {
        const activeConfig = getActiveConfig();
        const triggerConfig = readWorkspaceTableTriggerConfig(activeConfig);
        const selectedTableId = triggerConfig.table_id;
        const selectedEventType = isWorkspaceTableTriggerEventType(
            triggerConfig.event_type
        )
            ? triggerConfig.event_type
            : 'row_created';
        const complete =
            Boolean(selectedTableId) &&
            isWorkspaceTableTriggerEventType(triggerConfig.event_type);
        const activation: TriggerActivationState =
            triggerActivationState.key === triggerSelectionKey
                ? triggerActivationState
                : {
                      key: triggerSelectionKey,
                      status: complete
                          ? triggerWorkflowId
                              ? 'checking'
                              : 'unsaved'
                          : 'incomplete',
                      loading: complete && Boolean(triggerWorkflowId),
                      binding: null,
                      error: null,
                      action: null,
                  };

        return (
            <div className="space-y-5" data-testid="workspace-table-trigger">
                <div className="space-y-1.5">
                    <Label className="text-xs font-semibold flex items-center gap-1">
                        Table <span className="text-red-500">*</span>
                    </Label>
                    {renderWorkspaceTableSelector(
                        selectedTableId,
                        handleWorkspaceTableTriggerChange
                    )}
                    <p className="text-[10px] text-gray-500 dark:text-gray-400">
                        The trigger watches the table selected by its stable ID.
                    </p>
                </div>

                <div className="space-y-1.5">
                    <Label className="text-xs font-semibold flex items-center gap-1">
                        Event type <span className="text-red-500">*</span>
                    </Label>
                    <Select
                        value={selectedEventType}
                        onValueChange={handleWorkspaceTableTriggerEventChange}
                    >
                        <SelectTrigger className="h-8 text-sm" aria-label="Event type">
                            <SelectValue placeholder="Select an event type" />
                        </SelectTrigger>
                        <SelectContent>
                            {WORKSPACE_TABLE_TRIGGER_EVENT_TYPES.map((eventType) => (
                                <SelectItem key={eventType} value={eventType}>
                                    <span className="flex items-center justify-between gap-3">
                                        <span>{WORKSPACE_TABLE_TRIGGER_EVENT_LABELS[eventType]}</span>
                                        <span className="text-[10px] font-mono text-gray-400">{eventType}</span>
                                    </span>
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <p className="text-[10px] text-gray-500 dark:text-gray-400">
                        Choose which row change this trigger watches.
                    </p>
                </div>

                <div
                    className="space-y-3 rounded-md border border-gray-200 dark:border-gray-700 p-3"
                    data-testid="workspace-table-trigger-activation"
                >
                    <div className="flex items-center justify-between gap-3">
                        <Label className="text-xs font-semibold">Trigger activation</Label>
                        {activation.status === 'ready' && activation.binding && (
                            <Badge
                                variant="outline"
                                data-testid="workspace-table-trigger-binding-state"
                            >
                                {activation.binding.enabled ? 'Enabled' : 'Disabled'}
                            </Badge>
                        )}
                    </div>

                    {activation.status === 'incomplete' && (
                        <p role="status" className="text-[11px] text-gray-500 dark:text-gray-400">
                            Select a table and event type, then save the workflow first before enabling this trigger.
                        </p>
                    )}

                    {activation.status === 'unsaved' && (
                        <p role="status" className="text-[11px] text-gray-500 dark:text-gray-400">
                            Save the workflow first. Trigger activation is available only for a saved trigger read back from the saved workflow.
                        </p>
                    )}

                    {activation.status === 'checking' && (
                        <div role="status" className="flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Checking the saved trigger...
                        </div>
                    )}

                    {activation.status === 'error' && activation.error && (
                        <>
                            {renderTriggerActivationError(activation.error)}
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                className="h-7 text-xs"
                                onClick={() => setTriggerActivationReloadKey((key) => key + 1)}
                            >
                                Retry
                            </Button>
                        </>
                    )}

                    {activation.status === 'ready' && activation.binding && (
                        <div className="space-y-2">
                            <p className="text-[11px] text-gray-500 dark:text-gray-400">
                                Binding revision {activation.binding.revision}
                            </p>
                            <p className="text-[11px] text-gray-500 dark:text-gray-400">
                                Activation only updates the saved trigger binding. It does not run the workflow in this browser.
                            </p>
                            <Button
                                type="button"
                                size="sm"
                                className="h-7 text-xs"
                                onClick={() => void handleToggleWorkspaceTableTriggerBinding()}
                                disabled={Boolean(activation.action)}
                            >
                                {activation.action === 'enable' || activation.action === 'disable' ? (
                                    <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />
                                ) : null}
                                {activation.binding.enabled ? 'Disable' : 'Enable'}
                            </Button>
                        </div>
                    )}

                    {activation.status === 'ready' && !activation.binding && (
                        <div className="space-y-2">
                            <p className="text-[11px] text-gray-500 dark:text-gray-400">
                                No trigger binding exists for this saved trigger. Create a binding, then enable it explicitly.
                            </p>
                            <Button
                                type="button"
                                size="sm"
                                className="h-7 text-xs"
                                onClick={() => void handleCreateWorkspaceTableTriggerBinding()}
                                disabled={Boolean(activation.action)}
                            >
                                {activation.action === 'create' ? (
                                    <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />
                                ) : null}
                                Create binding
                            </Button>
                        </div>
                    )}

                    {activation.status === 'ready' && activation.error && (
                        renderTriggerActivationError(activation.error)
                    )}
                </div>
            </div>
        );
    };

    if (!selectedNode) return null;

    const selectedServiceId = selectedNode.data?.serviceId;
    const selectedActionId = selectedNode.data?.action;
    const nativeAction =
        findNativePieceAction(selectedServiceId, selectedActionId) ||
        findNativePieceAction(selectedNode.data?.service, selectedActionId);
    const isWorkspaceTableTrigger = isWorkspaceTableTriggerNodeData(
        selectedNode.data
    );
    const nativeTrigger = isWorkspaceTableTrigger
        ? findNativePieceTrigger(selectedServiceId, selectedActionId) ||
          findNativePieceTrigger(selectedNode.data?.service, selectedActionId)
        : undefined;
    const isWorkspaceTableCreateRow = isWorkspaceTableCreateRowAction(
        selectedServiceId,
        selectedNode.data?.service,
        selectedActionId
    );
    // Only native entries that declare their own inputs drive the sidebar.
    // Static catalog entries are display metadata only; they must keep using
    // bridge metadata (with the legacy fallback copy) instead.
    const nativeActionWithProps = nativeAction?.props ? nativeAction : undefined;

    // Never fall back to metadata loaded for a different node. This keeps a
    // newly selected action from briefly showing the previous action's fields.
    const metadataForSelection =
        metadata && metadataServiceId === selectedServiceId ? metadata : null;
    const bridgeAction =
        metadataForSelection?.actions?.find((a: any) => a.name === selectedActionId) ||
        metadataForSelection?.triggers?.find((t: any) => t.name === selectedActionId);

    // Native catalog inputs are data-declared and render without waiting for the
    // bridge. Bridge-provided actions keep their existing metadata behavior.
    const actionProps = nativeActionWithProps?.props || bridgeAction?.props;
    const actionDisplayName =
        nativeTrigger?.name ||
        nativeActionWithProps?.name ||
        bridgeAction?.displayName ||
        selectedNode.data.label;
    const actionDescription =
        nativeTrigger?.description ||
        nativeActionWithProps?.description ||
        bridgeAction?.description ||
        selectedNode.data.description ||
        "Configure the parameters for this step.";

    return (
        <div className="w-96 min-w-0 max-w-full border-l bg-white dark:bg-gray-900 flex flex-col h-full shadow-2xl relative z-50 animate-in slide-in-from-right duration-300">
            {/* Header */}
            <div className="p-4 border-b flex items-center justify-between bg-gray-50 dark:bg-gray-800/50">
                <div className="flex items-center gap-2">
                    <div className="p-1.5 bg-white dark:bg-gray-900 rounded border shadow-sm">
                        {metadataForSelection?.icon ? (
                            <Image src={metadataForSelection.icon} alt={metadataForSelection.name} width={20} height={20} className="w-5 h-5 object-contain" />
                        ) : isWorkspaceTableCreateRow || isWorkspaceTableTrigger ? (
                            <Database className="w-5 h-5 text-teal-600" />
                        ) : (
                            <Zap className="w-5 h-5 text-purple-600" />
                        )}
                    </div>
                    <div>
                        <h3 className="font-bold text-sm text-gray-900 dark:text-gray-100">{metadataForSelection?.name || selectedNode.data.service}</h3>
                        <p className="text-[10px] text-gray-500 dark:text-gray-400 font-medium uppercase tracking-wider">{selectedNode.type}</p>
                    </div>
                </div>
                <Button type="button" variant="ghost" size="icon" onClick={onClose} aria-label="Close step settings" className="h-8 w-8 rounded-full">
                    <X className="h-4 w-4" />
                </Button>
            </div>

            {/* Sidebar Content */}
            <ScrollArea className="flex-1">
                <div className="p-5 space-y-6">
                    {selectedNode.type === 'trigger' && !isWorkspaceTableTrigger && (selectedNode.data.serviceId === 'workflow_event' || config.event_subscription) && (
                        <EventSourcePicker key={selectedNode.id} binding={config.event_subscription}
                            onChange={(binding) => handleInputChange('event_subscription', binding)} />
                    )}
                    {selectedNode.type === 'action' &&
                        selectedNode.data.serviceId === 'ai' &&
                        selectedNode.data.action === 'classify_text' && (
                            <div className="rounded-xl border border-gray-200 p-4 dark:border-gray-700">
                                <label className="flex items-start gap-3">
                                    <input
                                        type="checkbox"
                                        checked={getActiveConfig().require_qualified_model === true}
                                        onChange={(event) =>
                                            handleInputChange('require_qualified_model', event.target.checked)
                                        }
                                        aria-describedby="qualified-model-description"
                                        className="mt-0.5 h-4 w-4 shrink-0 accent-purple-600"
                                    />
                                    <span className="text-sm font-medium">Require a qualified model</span>
                                </label>
                                <p id="qualified-model-description" className="mt-1 pl-7 text-xs text-gray-600 dark:text-gray-300">
                                    If matching model evidence is unavailable, the workflow pauses for review.
                                </p>
                            </div>
                        )}
                    {/* Connection Selection */}
                    {metadataForSelection?.auth && (
                        <div className="space-y-3 p-4 bg-gray-50 dark:bg-gray-800/50 rounded-xl border border-gray-100 dark:border-gray-800">
                            <div className="flex items-center justify-between">
                                <Label className="text-[10px] font-bold text-gray-400 uppercase tracking-widest">Connection</Label>
                                <Badge variant="outline" className="text-[9px] h-4 bg-white dark:bg-gray-900 font-mono text-purple-600 border-purple-100">
                                    Required
                                </Badge>
                            </div>
                            <div className="flex gap-2">
                                <Select value={selectedConnection || ""} onValueChange={handleConnectionChange} disabled={isRefreshing}>
                                    <SelectTrigger className="h-9 text-sm bg-white dark:bg-gray-900 border-gray-200 dark:border-gray-700">
                                        <SelectValue placeholder={isRefreshing ? "Refreshing..." : "Select a connection"} />
                                    </SelectTrigger>
                                    <SelectContent>
                                        {connections.length === 0 && !isRefreshing ? (
                                            <div className="p-2 text-xs text-gray-500 dark:text-gray-400">No connections found. Add one below.</div>
                                        ) : (
                                            connections.map(conn => {
                                                const statusColor =
                                                    conn.status === 'active' ? 'bg-green-500' :
                                                        conn.status === 'error' ? 'bg-red-500' :
                                                            conn.status === 'expired' ? 'bg-amber-500' :
                                                                'bg-gray-400';

                                                return (
                                                    <SelectItem key={conn.id} value={conn.id}>
                                                        <div className="flex items-center gap-2">
                                                            <div className={`w-2 h-2 rounded-full ${statusColor}`} />
                                                            <span>{conn.name}</span>
                                                            {conn.status !== 'active' && (
                                                                <span className="text-[9px] uppercase font-bold opacity-40 ml-1">({conn.status})</span>
                                                            )}
                                                        </div>
                                                    </SelectItem>
                                                );
                                            })
                                        )}
                                    </SelectContent>
                                </Select>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-9 w-9 border-gray-200 dark:border-gray-700 shrink-0"
                                    onClick={handleStartAuth}
                                    title="Add New Connection"
                                    disabled={isAuthLoading}
                                >
                                    {isAuthLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <PlusCircle className="w-4 h-4 text-gray-500 dark:text-gray-400" />}
                                </Button>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-9 w-9 border-gray-200 dark:border-gray-700 shrink-0"
                                    onClick={() => setIsManageModalOpen(true)}
                                    title="Manage Connections"
                                >
                                    <Settings className="w-4 h-4 text-gray-500 dark:text-gray-400" />
                                </Button>
                            </div>
                            <p className="text-[10px] text-gray-500 dark:text-gray-400 flex items-center gap-1">
                                <Link2 className="h-3 w-3" />
                                Manage your {metadataForSelection.name} authentication
                            </p>
                        </div>
                    )}

                    {/* Action Selection Info */}
                    <div className="p-3 bg-purple-50/50 rounded-lg border border-purple-100 flex gap-3">
                        <div className="bg-purple-100 p-2 rounded-full h-fit">
                            <Zap className="h-4 w-4 text-purple-600" />
                        </div>
                        <div className="space-y-1">
                            <h4 className="text-xs font-bold text-purple-900">{actionDisplayName}</h4>
                            <p className="text-[10px] text-purple-700 leading-relaxed">
                                {actionDescription}
                            </p>
                        </div>
                    </div>

                    {/* Form Fields */}
                    <div className="space-y-5">
                        <div className="flex items-center gap-2 text-[10px] font-bold text-gray-400 uppercase tracking-widest px-1">
                            <span>Configuration</span>
                            <div className="h-[1px] flex-1 bg-gray-100 dark:bg-gray-800"></div>
                        </div>

                        {selectedNode.data.serviceId === 'workflow_event' ? (
                            <p className="text-xs text-gray-500">Event content is available to later steps as input.event.payload. Save the workflow to apply this trigger.</p>
                        ) : isWorkspaceTableCreateRow ? (
                            renderWorkspaceTableCreateRow()
                        ) : isWorkspaceTableTrigger ? (
                            renderWorkspaceTableTrigger()
                        ) : actionProps ? (
                            Object.entries(actionProps).map(([key, prop]) => (
                                <div key={key}>
                                    {renderField(key, prop)}
                                </div>
                            ))
                        ) : loading ? (
                            <div className="flex flex-col items-center justify-center py-12 text-gray-400 gap-3">
                                <Loader2 className="h-6 w-6 animate-spin" />
                                <span className="text-xs font-medium">Loading parameters...</span>
                            </div>
                        ) : (
                            <div className="flex flex-col items-center justify-center py-8 text-center bg-gray-50 dark:bg-gray-800 rounded-lg border border-dashed border-gray-200 dark:border-gray-700">
                                <AlertCircle className="h-5 w-5 text-gray-400 mb-2" />
                                <p className="text-xs text-gray-500 dark:text-gray-400 font-medium px-4">
                                    No configurable parameters found for this {selectedNode.type}.
                                </p>
                            </div>
                        )}
                    </div>
                </div>
            </ScrollArea>

            {/* Footer */}
            <div className="p-4 border-t bg-gray-50 dark:bg-gray-800/80 mt-auto">
                <p className="text-xs text-gray-500 dark:text-gray-400 mb-3">
                    Edits stay in this draft. Select Save in the workflow toolbar to keep them.
                </p>
                <Button type="button" className="w-full h-9 text-xs bg-purple-600 hover:bg-purple-700" onClick={onClose}>
                    Done
                </Button>
            </div>

            {/* Manage Connections Modal */}
            {metadataForSelection && (
                <ManageConnectionsModal
                    isOpen={isManageModalOpen}
                    onClose={() => setIsManageModalOpen(false)}
                    integrationId={metadataForSelection.serviceId || selectedServiceId}
                    integrationName={metadataForSelection.name}
                    onConnectionsUpdated={fetchConnections}
                />
            )}
        </div>
    );
};

export default NodeConfigSidebar;
