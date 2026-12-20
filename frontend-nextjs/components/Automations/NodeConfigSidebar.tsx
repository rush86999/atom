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
import { findNativePieceAction } from './PiecesSidebar';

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
    const [connections, setConnections] = useState<any[]>([]);
    const [selectedConnection, setSelectedConnection] = useState<string | null>(null);
    const [isRefreshing, setIsRefreshing] = useState(false);
    const [isAuthLoading, setIsAuthLoading] = useState(false);
    const [isManageModalOpen, setIsManageModalOpen] = useState(false);
    const handleConnectionChangeRef = useRef<(connectionId: string) => void>(() => {});
    const fetchAllDynamicFieldsRef = useRef<(connectionId: string) => void>(() => {});
    const configuredConnectionIdRef = useRef<string | undefined>(config.connectionId);
    const metadataRequestRef = useRef(0);
    const configNodeIdRef = useRef<string | null>(selectedNode?.id ?? null);
    const getActiveConfig = () =>
        configNodeIdRef.current === selectedNode?.id ? config : getEditableConfig(selectedNode);
    const { toast } = useToast();

    useEffect(() => {
        configuredConnectionIdRef.current = config.connectionId;
    }, [config.connectionId]);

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
        const nativeAction = findNativePieceAction(serviceId, selectedNode?.data?.action);
        const storedConfig = getEditableConfig(selectedNode);
        const nextConfig = applyActionPropDefaults(storedConfig, nativeAction?.props);
        setConfig(nextConfig);
        configNodeIdRef.current = selectedNode?.id ?? null;
        setSelectedConnection(nextConfig.connectionId || null);

        // Native actions with data-declared inputs do not need the bridge at
        // all. Everything else keeps the existing metadata lookup.
        if (serviceId && serviceId !== 'workflow_event' && !nativeAction?.props) {
            void fetchMetadata(serviceId, requestId);
        }
    }, [selectedNode]);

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

    if (!selectedNode) return null;

    const selectedServiceId = selectedNode.data?.serviceId;
    const selectedActionId = selectedNode.data?.action;
    const nativeAction = findNativePieceAction(selectedServiceId, selectedActionId);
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
        nativeActionWithProps?.name || bridgeAction?.displayName || selectedNode.data.label;
    const actionDescription =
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
                    {selectedNode.type === 'trigger' && (selectedNode.data.serviceId === 'workflow_event' || config.event_subscription) && (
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
