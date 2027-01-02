import React, { useState, useCallback, useRef } from 'react';
import ReactFlow, {
    addEdge,
    Background,
    Controls,
    Connection,
    Edge,
    Node,
    useNodesState,
    useEdgesState,
    ReactFlowProvider,
} from 'reactflow';
import { topicRoutingWarnings } from './topicRoutingWarnings';
import 'reactflow/dist/style.css';
import { nodeTypes } from './CustomNodes';
import AddStepEdge from './AddStepEdge';
import { useUndoRedo } from '@/hooks/useUndoRedo';
import PiecesSidebar, { Piece, PieceAction, PieceTrigger } from './PiecesSidebar';
import { LogsSidebar } from './LogsSidebar';
import SmartSuggestions, { StepSuggestion } from './SmartSuggestions';
import { Button } from "@/components/ui/button";
import { Plus, Save, Zap, Clock, Sparkles, PanelLeftClose, PanelLeft, Loader2, Undo, Redo, Activity, List, Play } from "lucide-react";
import { useToast } from "@/components/ui/use-toast";
import NodeConfigSidebar from './NodeConfigSidebar';
import { VoiceInput } from '@/components/Voice/VoiceInput';
import OptimizationPanel, { OptimizationSuggestion as IOptimizationSuggestion } from './OptimizationPanel';

const initialNodes: Node[] = [];

const initialEdges: Edge[] = [];

// Numeric node-id generator. `nodes.length + 1` collides with existing ids
// after mid-list deletions (e.g. nodes [1,3] + add -> "3" duplicates node "3"),
// which corrupts React keys / ReactFlow identity and causes state loss.
const nextNodeId = (list: Node[]): string => {
    let max = 0;
    list.forEach((n) => {
        const num = Number(n.id);
        if (Number.isFinite(num) && num > max) max = num;
    });
    return String(max + 1);
};


const edgeTypes = {
    addStepEdge: AddStepEdge,
};

interface WorkflowBuilderProps {
    onSave?: (
        data: { nodes: Node[]; edges: Edge[] },
        options?: { reason?: string; saveAsDraft?: boolean }
    ) => void | Promise<void>;
    initialData?: { nodes: Node[]; edges: Edge[] };
    workflowId?: string;
    saving?: boolean;
    onRun?: () => void;
    /**
     * Authoring (adding/moving/configuring steps and saving) is limited to
     * supervisors by the parent component. When false, keep the canvas and
     * Run/Performance/Logs view actions, but omit editing and Save controls.
     */
    canAuthor?: boolean;
    /** Opt-in named disabled draft path for brand-new workflow creation only. */
    allowDraftSave?: boolean;
    draftName?: string;
    onDraftNameChange?: (name: string) => void;
}

const WorkflowBuilder: React.FC<WorkflowBuilderProps> = ({ onSave: onSaveProp, initialData, workflowId, saving, onRun, canAuthor = true, allowDraftSave = false, draftName = '', onDraftNameChange }) => {
    // Use prop data if available, otherwise fallback to default initialNodes
    const [nodes, setNodes, onNodesChange] = useNodesState(initialData?.nodes || initialNodes);
    const [edges, setEdges, onEdgesChange] = useEdgesState(initialData?.edges || initialEdges);
    const { toast } = useToast();
    const [saveReason, setSaveReason] = useState('');
    const [isSaving, setIsSaving] = useState(false);
    const saveInFlightRef = useRef(false);
    const routingWarnings = React.useMemo(
        () => topicRoutingWarnings(nodes, edges),
        [nodes, edges]
    );

    // Undo/Redo Hook
    const { undo, redo, takeSnapshot, canUndo, canRedo, history } = useUndoRedo({ nodes, edges });

    // Performance Mode State
    const [isPerformanceMode, setIsPerformanceMode] = useState(false);
    const [analyticsData, setAnalyticsData] = useState<Record<string, any> | null>(null);

    // Optimization State
    const [isOptimizationOpen, setIsOptimizationOpen] = useState(false);
    const [isOptimizing, setIsOptimizing] = useState(false);
    const suggestionsPanelId = React.useId();
    const [suggestionsOpen, setSuggestionsOpen] = useState(false);
    const [optimizationSuggestions, setOptimizationSuggestions] = useState<IOptimizationSuggestion[]>([]);

    const handleOptimize = async () => {
        setIsOptimizationOpen(true);
        setIsOptimizing(true);

        // 1. Serialize Workflow (Minimal representation for analysis)
        // Map edges to find next_steps
        const nextStepsMap: Record<string, string[]> = {};
        edges.forEach(edge => {
            if (!nextStepsMap[edge.source]) nextStepsMap[edge.source] = [];
            nextStepsMap[edge.source].push(edge.target);
        });

        const workflowPayload = {
            workflow: {
                workflow_id: workflowId || 'preview',
                steps: nodes.map(node => ({
                    step_id: node.id,
                    step_type: node.type, // Map to backend type if needed
                    description: node.data?.label || node.id,
                    parameters: node.data, // Pass full data as parameters for now (contains inputs)
                    next_steps: nextStepsMap[node.id] || []
                }))
            }
        };

        try {
            const res = await fetch('/api/workflows/optimize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(workflowPayload.workflow) // The proxy expects body to be the workflow dict? verify proxy
            });
            // Proxy: body: JSON.stringify(req.body) -> Backend: request.workflow
            // So we should send { workflow: ... } to proxy?
            // Proxy logic: body: JSON.stringify(req.body). So if I send { workflow: ... }, backend gets { workflow: ... }
            // Backend OptimizeRequest expects { workflow: Dict }
            // So yes, fetch('/api/workflows/optimize', body: JSON.stringify({ workflow: ... }))

            if (res.ok) {
                const data = await res.json();
                setOptimizationSuggestions(data.suggestions || []);
            } else {
                toast({ title: "Optimization Failed", description: "Could not analyze workflow.", variant: "error" });
            }
        } catch (e) {
            console.error(e);
            toast({ title: "Optimization Error", description: String(e), variant: "error" });
        } finally {
            setIsOptimizing(false);
        }
    };

    // Sync history to state when undo/redo occurs
    React.useEffect(() => {
        if (history.present) {
            setNodes(history.present.nodes);
            setEdges(history.present.edges);
        }
    }, [history.present, setNodes, setEdges]);

    // Fetch Analytics Effect
    React.useEffect(() => {
        if (isPerformanceMode && workflowId) {
            const fetchAnalytics = async () => {
                try {
                    const res = await fetch(`/api/analytics/workflows/${workflowId}/heatmap`);
                    if (res.ok) {
                        const data = await res.json();
                        setAnalyticsData(data);
                        toast({ title: "Performance Mode", description: "Loaded execution heatmap." });
                    }
                } catch (e) {
                    console.error("Failed to load analytics", e);
                }
            };
            fetchAnalytics();
        } else if (!isPerformanceMode) {
            setAnalyticsData(null);
        }
    }, [isPerformanceMode, workflowId, toast]);

    // Inject Analytics Data into Nodes
    React.useEffect(() => {
        if (!analyticsData) {
            // Clear analytics data if mode is off
            setNodes((nds) => nds.map(n => {
                if (n.data && n.data._analytics) {
                    const { _analytics, ...restData } = n.data;
                    return { ...n, data: restData };
                }
                return n;
            }));
            return;
        }

        setNodes((nds) => nds.map((node) => {
            const stats = analyticsData[node.id] || analyticsData[node.data?.action] || analyticsData[node.data?.label];

            if (stats) {
                return {
                    ...node,
                    data: {
                        ...node.data,
                        _analytics: {
                            duration: stats.avg_duration,
                            status: stats.status === 'red' ? 'error' : 'success'
                        }
                    }
                };
            }
            return node;
        }));
    }, [analyticsData, setNodes]);

    // Inject workflowId into nodes whenever it changes
    React.useEffect(() => {
        if (workflowId && nodes.length > 0) {
            setNodes((nds) =>
                nds.map((node) => {
                    // Avoid infinite loop if ID is already set
                    if (node.data?._workflowId === workflowId) return node;

                    return {
                        ...node,
                        data: {
                            ...node.data,
                            id: node.id, // Inject ID so CustomNode can access data.id
                            _workflowId: workflowId // Inject ID for child nodes to use
                        }
                    };
                })
            );
        }
    }, [workflowId, nodes.length, setNodes]); // Re-run when ID changes or new nodes added

    // Keyboard Shortcuts
    React.useEffect(() => {
        const handleKeyDown = (event: KeyboardEvent) => {
            if (!canAuthor) return;
            if ((event.metaKey || event.ctrlKey) && event.key === 'z') {
                if (event.shiftKey) {
                    redo();
                } else {
                    undo();
                }
                event.preventDefault();
            }
            if ((event.metaKey || event.ctrlKey) && (event.key === 'y')) {
                redo();
                event.preventDefault();
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [undo, redo, canAuthor]);

    // Sidebar state - default to visible
    const [showSidebar, setShowSidebar] = useState(true);
    const [showLogs, setShowLogs] = useState(false); // [NEW] Logs Panel State
    const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
    const [pendingEdgeInsertion, setPendingEdgeInsertion] = useState<string | null>(null);

    const onConnect = useCallback(
        (params: Connection) => {
            // Snapshot before change (using current state)
            const newEdges = addEdge({ ...params, type: 'addStepEdge' }, edges);
            takeSnapshot({ nodes, edges: newEdges });
            setEdges(newEdges);
        },
        [edges, nodes, setEdges, takeSnapshot]
    );

    const handleAddStepClick = useCallback((edgeId: string) => {
        setPendingEdgeInsertion(edgeId);
        setShowSidebar(true);
        toast({
            title: "Add Step",
            description: "Select an integration to insert into the workflow.",
        });
    }, [toast]);

    // Update only the optional condition on the selected connection. All other
    // edge fields/data are preserved, and clearing removes the key entirely so
    // the saved connection omits an empty condition.
    const handleEdgeConditionChange = useCallback((edgeId: string, rawCondition: string) => {
        const nextCondition =
            typeof rawCondition === 'string' ? rawCondition.trim() : '';
        let changed = false;

        const newEdges = edges.map((edge) => {
            if (edge.id !== edgeId) return edge;

            const legacyCondition =
                typeof (edge as Edge & { condition?: unknown }).condition === 'string'
                    ? (edge as Edge & { condition?: string }).condition
                    : undefined;
            const currentCondition =
                typeof edge.data?.condition === 'string'
                    ? edge.data.condition
                    : legacyCondition ?? '';
            if (
                currentCondition === nextCondition &&
                legacyCondition === undefined
            ) return edge;

            changed = true;
            const nextData = { ...(edge.data || {}) } as Record<string, any>;
            if (nextCondition) {
                nextData.condition = nextCondition;
            } else {
                delete nextData.condition;
            }

            const nextEdge: Edge = { ...edge };
            // Conditions are serialized nested in `data`; drop any legacy
            // top-level value so clearing cannot leave a stale duplicate.
            delete (nextEdge as Edge & { condition?: string }).condition;
            if (Object.keys(nextData).length > 0) {
                nextEdge.data = nextData;
            } else {
                delete nextEdge.data;
            }
            return nextEdge;
        });

        if (!changed) return;
        takeSnapshot({ nodes, edges: newEdges });
        setEdges(newEdges);
    }, [edges, nodes, setEdges, takeSnapshot]);

    // Handler for adding pieces from the PiecesSidebar
    const handlePieceSelect = useCallback((piece: Piece, type: 'trigger' | 'action', item: PieceAction | PieceTrigger) => {
        const id = `${Date.now()}`;

        if (pendingEdgeInsertion) {
            // Insertion logic
            const edge = edges.find(e => e.id === pendingEdgeInsertion);
            if (edge) {
                const sourceNode = nodes.find(n => n.id === edge.source);
                const targetNode = nodes.find(n => n.id === edge.target);

                if (sourceNode && targetNode) {
                    // Calculate position between nodes
                    const newX = (sourceNode.position.x + targetNode.position.x) / 2;
                    const newY = (sourceNode.position.y + targetNode.position.y) / 2;

                    const newNode: Node = {
                        id,
                        type: type === 'trigger' ? 'trigger' : 'action',
                        position: { x: newX, y: newY },
                        data: {
                            label: item.name,
                            service: piece.name,
                            serviceId: piece.id,
                            action: item.id,
                            description: item.description,
                        },
                    };


                    // Snapshot before modifying
                    const newNodes = [...nodes, newNode];

                    // Replace old edge with two new ones. Preserve the source
                    // edge data (for example a guard `condition`) on the
                    // upstream edge only, so it runs before the inserted
                    // action and is evaluated once.
                    setEdges((eds) => {
                        const filtered = eds.filter(e => e.id !== pendingEdgeInsertion);
                        const upstreamEdge: Edge = {
                            ...edge,
                            id: `e${edge.source}-${id}`,
                            target: id,
                            type: 'addStepEdge',
                            sourceHandle: edge.sourceHandle
                        };
                        // The original target handle belongs to the original
                        // target, not the newly inserted node.
                        delete upstreamEdge.targetHandle;
                        const newEdgeList = [
                            ...filtered,
                            upstreamEdge,
                            {
                                id: `e${id}-${edge.target}`,
                                source: id,
                                target: edge.target,
                                type: 'addStepEdge',
                                targetHandle: edge.targetHandle
                            }
                        ];
                        // Snapshot with calculated new state
                        takeSnapshot({ nodes: newNodes, edges: newEdgeList });
                        return newEdgeList;
                    });

                    setNodes(newNodes);

                    setPendingEdgeInsertion(null);
                    toast({
                        title: `Inserted ${piece.name}`,
                        description: `Step "${item.name}" added between steps.`,
                    });
                    return;
                }
            }
        }

        // Standard append logic (if no insertion pending)
        // Calculate position: place new nodes vertically below existing ones
        const maxY = nodes.reduce((max, node) => Math.max(max, node.position.y), 0);
        const newY = maxY + 150;

        const newNode: Node = {
            id,
            type: type === 'trigger' ? 'trigger' : 'action',
            position: { x: 300, y: newY },
            data: {
                label: item.name,
                service: piece.name,
                serviceId: piece.id,
                action: item.id,
                description: item.description,
            },
        };

        // Create new edge if needed
        let newEdge: Edge | null = null;
        if (nodes.length > 0) {
            const lastNode = nodes[nodes.length - 1];
            newEdge = {
                id: `e${lastNode.id}-${id}`,
                source: lastNode.id,
                target: id,
                type: 'addStepEdge'
            };
        }

        const newNodes = [...nodes, newNode];
        const newEdges = newEdge ? [...edges, newEdge] : edges;

        setNodes(newNodes);
        if (newEdge) setEdges(newEdges);

        takeSnapshot({ nodes: newNodes, edges: newEdges });

        toast({
            title: `Added ${piece.name}`,
            description: `${type === 'trigger' ? 'Trigger' : 'Action'}: ${item.name}`,
        });
    }, [nodes, edges, pendingEdgeInsertion, setNodes, setEdges, takeSnapshot, toast]);

    // Handle node selection for configuration
    const onNodeClick = useCallback((event: React.MouseEvent, node: Node) => {
        setSelectedNodeId(node.id);
    }, []);

    const handleUpdateNode = useCallback((nodeId: string, newData: any) => {
        setNodes((nds) =>
            nds.map((node) => {
                if (node.id === nodeId) {
                    return { ...node, data: newData };
                }
                return node;
            })
        );
    }, [setNodes]);

    const addNode = useCallback((type: string) => {
        const id = nextNodeId(nodes);
        let data: any = { label: `${type} node` };

        // Set default data based on node type
        switch (type) {
            case 'timer':
                data = { label: 'Delay', duration: '5', unit: 'minutes' };
                break;
            case 'ai_node':
                data = { label: 'AI Processing', model: 'GPT-4', prompt: 'Analyze input...' };
                break;
            case 'desktop':
                data = { label: 'Desktop Action', app: 'Excel', action: 'Open' };
                break;
            case 'condition':
                data = { label: 'Condition', condition: 'If true' };
                break;
            case 'action':
                data = { label: 'Generic Action', action: 'Do something' };
                break;
            case 'loop':
                data = { label: 'Loop', iterateOver: '{{previousStep.items}}', maxIterations: 100 };
                break;
            case 'approval':
                data = { label: 'Wait for Approval', message: 'Please approve to continue', timeout: '24 hours' };
                break;
            case 'code':
                data = {
                    label: 'Code',
                    language: 'TypeScript',
                    code: `// Write your code here\nexport const code = async (inputs) => {\n  return { result: inputs.data };\n};`,
                    npmPackages: []
                };
                break;
        }

        const newNode: Node = {
            id,
            type,
            position: { x: Math.random() * 400 + 50, y: Math.random() * 400 + 50 },
            data,
        };
        setNodes((nds) => {
            const newNodes = nds.concat(newNode);
            takeSnapshot({ nodes: newNodes, edges });
            return newNodes;
        });
    }, [edges, nodes, setNodes, takeSnapshot]);

    // Handler for smart suggestions
    const handleSuggestionClick = useCallback((suggestion: StepSuggestion) => {
        // Convert suggestion to a node
        const typeMap: Record<string, string> = {
            'action': 'action',
            'trigger': 'trigger',
            'condition': 'condition',
            'ai_node': 'ai_node',
            'loop': 'loop',
        };
        const nodeType = typeMap[suggestion.type] || 'action';
        addNode(nodeType);

        toast({
            title: `Added ${suggestion.title}`,
            description: suggestion.reason,
        });
    }, [addNode, toast]);

    const addServiceNode = (service: string) => {
        const id = nextNodeId(nodes);
        const newNode: Node = {
            id,
            type: 'action',
            position: { x: Math.random() * 400, y: Math.random() * 400 },
            data: { label: `${service} Action`, service: service, action: 'Perform Action' },
        };
        setNodes((nds) => {
            const newNodes = nds.concat(newNode);
            takeSnapshot({ nodes: newNodes, edges });
            return newNodes;
        });
    };

    const submitSave = async (saveAsDraft = false) => {
        if (!canAuthor) return;
        if (saveAsDraft && (!allowDraftSave || !draftName.trim())) return;
        // This local guard, plus the parent's in-flight guard, prevents a
        // double-click from issuing two writes for the same save.
        if (saveInFlightRef.current || saving) return;
        saveInFlightRef.current = true;
        setIsSaving(true);
        try {
            console.log('Saved Workflow:', { nodes, edges });
            if (onSaveProp) {
                await onSaveProp(
                    { nodes, edges },
                    saveAsDraft
                        ? { reason: saveReason.trim(), saveAsDraft: true }
                        : { reason: saveReason.trim() }
                );
            } else {
                toast({
                    title: "Workflow Saved (Local)",
                    description: `Saved ${nodes.length} nodes and ${edges.length} connections.`,
                });
            }
        } finally {
            saveInFlightRef.current = false;
            setIsSaving(false);
        }
    };

    const onSave = () => submitSave(false);
    const onSaveAsDraft = () => submitSave(true);

    const handleChatSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!chatInput.trim()) return;

        setIsProcessing(true);
        const message = chatInput;
        setChatInput('');

        try {
            // Call NLU endpoint
            const response = await fetch('/api/agent/nlu', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message })
            });

            if (!response.ok) {
                throw new Error('NLU service unavailable');
            }

            const nluResult = await response.json();
            const { primaryGoal, extractedParameters } = nluResult;
            const service = extractedParameters?.service || 'general';
            const action = extractedParameters?.action || 'process';

            // Map NLU output to workflow operations
            const workflowActions = nluResult.rawSubAgentResponses?.workflow?.actions;

            if (primaryGoal === 'workflow' || service !== 'general') {
                // Service-specific nodes mapping
                const serviceMap: Record<string, string> = {
                    'slack': 'Slack',
                    'gmail': 'Gmail',
                    'email': 'Gmail',
                    'github': 'GitHub',
                    'notion': 'Notion',
                    'asana': 'Asana',
                    'trello': 'Trello',
                    'calendar': 'Google Calendar',
                    'google calendar': 'Google Calendar',
                    'drive': 'Google Drive',
                    'dropbox': 'Dropbox',
                    'hubspot': 'HubSpot',
                    'salesforce': 'Salesforce',
                    'discord': 'Discord',
                    'stripe': 'Stripe',
                    'jira': 'Jira',
                    'zendesk': 'Zendesk',
                    'figma': 'Figma',
                    'twilio': 'Twilio',
                    'excel': 'Excel',
                    'teams': 'Microsoft Teams',
                    'outlook': 'Outlook',
                    'word': 'Word',
                    'powerpoint': 'PowerPoint',
                    'onenote': 'OneNote',
                    'forms': 'Google Forms',
                    'google_forms': 'Google Forms',
                    'microsoft_forms': 'Microsoft Forms',
                    'planner': 'Planner'
                };

                const isNewWorkflow = message.toLowerCase().includes('create') || (workflowActions && workflowActions.length > 1);

                // Force reset if new workflow
                let currentNodes = isNewWorkflow ? [] : [...nodes];
                let currentEdges = isNewWorkflow ? [] : [...edges];

                if (isNewWorkflow) {
                    setNodes([]);
                    setEdges([]);
                    // We'll snapshot after generation
                    toast({ title: "AI Copilot", description: "Starting new workflow..." });
                }

                // Helper to add node with auto-layout
                const addNodeAuto = (label: string, service: string, index: number, total: number) => {
                    const id = nextNodeId(currentNodes);
                    const isTrigger = index === 0 && total > 1; // Assume first node is trigger for multi-step
                    const type = isTrigger ? 'trigger' : 'action';

                    // Smart Layout: Top to Bottom placement
                    const x = 250;
                    const y = index * 200 + 50;

                    const newNode: Node = {
                        id,
                        type,
                        position: { x, y },
                        data: {
                            label: isTrigger ? `${label} Trigger` : `${label} Action`,
                            service: service, // Pass service for styling 
                            action: 'Perform Action'
                        },
                    };

                    currentNodes.push(newNode);

                    // Auto-connect to previous node
                    if (index > 0) {
                        const prevNode = currentNodes[index - 1];
                        if (prevNode) {
                            const newEdge: Edge = {
                                id: `e${prevNode.id}-${id}`,
                                source: prevNode.id,
                                target: id
                            };
                            currentEdges.push(newEdge);
                        }
                    }
                    return newNode;
                };

                // Handle Multi-Node Workflow Response
                if (workflowActions && Array.isArray(workflowActions) && workflowActions.length > 0) {
                    let addedCount = 0;
                    workflowActions.forEach((act: any, index: number) => {
                        const svc = act.service?.toLowerCase();
                        if (svc) {
                            const mappedService = serviceMap[svc] || svc.charAt(0).toUpperCase() + svc.slice(1);
                            addNodeAuto(mappedService, mappedService, index, workflowActions.length);
                            addedCount++;
                        }
                    });

                    if (addedCount > 0) {
                        setNodes(currentNodes);
                        setEdges(currentEdges);
                        takeSnapshot({ nodes: currentNodes, edges: currentEdges });
                        toast({ title: "AI Copilot", description: `Generated ${addedCount} steps workflow.` });
                        return;
                    }
                }

                // Fallback to single node if no actions array
                const serviceName = serviceMap[service] || service.charAt(0).toUpperCase() + service.slice(1);
                addServiceNode(serviceName); // Fallback to random placement for single nodes
                toast({ title: "AI Copilot", description: `Added ${serviceName} node via NLU.` });

            } else if (message.toLowerCase().includes('clear') || message.toLowerCase().includes('reset')) {
                setNodes([]);
                setEdges([]);
                takeSnapshot({ nodes: [], edges: [] });
                toast({ title: "AI Copilot", description: "Cleared workflow." });
            } else if (message.toLowerCase().includes('desktop')) {
                addNode('desktop');
                toast({ title: "AI Copilot", description: "Added Desktop agent." });
            } else if (message.toLowerCase().includes('ai') || message.toLowerCase().includes('analyze')) {
                addNode('ai_node');
                toast({ title: "AI Copilot", description: "Added AI Processing node." });
            } else if (message.toLowerCase().includes('condition') || message.toLowerCase().includes('if')) {
                addNode('condition');
                toast({ title: "AI Copilot", description: "Added Condition node." });
            } else {
                toast({ title: "AI Copilot", description: `Intent: ${primaryGoal} | Service: ${service}. Try specifying a service like Slack, GMail, or GitHub.` });
            }

        } catch (error) {
            // Fallback to keyword matching if NLU fails
            console.warn('NLU failed, using fallback:', error);
            const cmd = message.toLowerCase();

            if (cmd.includes('add') && cmd.includes('slack')) {
                addServiceNode('Slack');
                toast({ title: "AI Copilot", description: "Added Slack node (fallback)." });
            } else if (cmd.includes('add') && cmd.includes('desktop')) {
                addNode('desktop');
                toast({ title: "AI Copilot", description: "Added Desktop agent (fallback)." });
            } else if (cmd.includes('clear') || cmd.includes('reset')) {
                setNodes([]);
                setEdges([]);
                takeSnapshot({ nodes: [], edges: [] });
                toast({ title: "AI Copilot", description: "Cleared workflow." });
            } else {
                toast({ title: "AI Copilot", description: "NLU unavailable. Try 'Add Slack' or 'Clear'." });
            }
        } finally {
            setIsProcessing(false);
        }
    };

    const [chatInput, setChatInput] = useState('');
    const [isProcessing, setIsProcessing] = useState(false);

    return (
        <div className="min-h-[700px] w-full border rounded-lg sm:h-[700px] sm:min-h-0 bg-white dark:bg-gray-900 shadow-sm flex flex-col overflow-hidden">
            {/* AI Copilot Header - Promoted Position */}
            {canAuthor && (
                <div className="bg-gradient-to-r from-purple-50 via-blue-50 to-purple-50 border-b p-4">
                    <div className="flex items-center gap-3 mb-3">
                        <div className="bg-purple-100 p-2 rounded-full">
                            <Sparkles className="w-5 h-5 text-purple-600" />
                        </div>
                        <div>
                            <h3 className="font-bold text-gray-800 dark:text-gray-200">AI Workflow Builder</h3>
                            <p className="text-xs text-gray-500 dark:text-gray-400">Describe what you want to automate</p>
                        </div>
                    </div>
                    <form onSubmit={handleChatSubmit} className="flex gap-2 items-center">
                        <VoiceInput
                            onTranscriptChange={(text) => setChatInput(text)}
                            className="mr-1"
                        />
                        <input
                            className="flex-1 text-base border rounded-lg px-4 py-3 outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-100 disabled:bg-gray-100 dark:bg-gray-800 shadow-sm"
                            placeholder="e.g., 'When I get an email, summarize it with AI and post to Slack'"
                            value={chatInput}
                            onChange={(e) => setChatInput(e.target.value)}
                            disabled={isProcessing}
                        />
                        <Button type="submit" disabled={isProcessing} className="bg-purple-600 hover:bg-purple-700">
                            {isProcessing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4 mr-1" />}
                            {isProcessing ? 'Generating...' : 'Generate'}
                        </Button>
                    </form>
                </div>
            )}

            {/* Toolbar */}
            <div className="p-3 border-b flex flex-wrap justify-between items-center gap-2 bg-gray-50 dark:bg-gray-800 sm:flex-nowrap">
                <div className="flex items-center gap-2">
                    {canAuthor && (
                        <Button
                            size="sm"
                            variant="ghost"
                            aria-label={showSidebar ? 'Hide pieces' : 'Show pieces'}
                            aria-expanded={showSidebar}
                            onClick={() => setShowSidebar(!showSidebar)}
                            className="text-gray-600 dark:text-gray-400"
                        >
                            {showSidebar ? <PanelLeftClose className="w-4 h-4" /> : <PanelLeft className="w-4 h-4" />}
                        </Button>
                    )}
                    <span className="text-sm font-medium text-gray-700 dark:text-gray-300">
                        {nodes.length} steps • {edges.length} connections
                    </span>
                </div>
                <div className="flex gap-1 flex-wrap items-center">
                    {canAuthor && (
                        <div className="flex bg-white dark:bg-gray-900 rounded-md border mr-2 items-center">
                            <Button
                                variant="ghost"
                                size="icon"
                                className="h-8 w-8 text-gray-500 dark:text-gray-400 hover:text-black"
                                onClick={undo}
                                disabled={!canUndo}
                                title="Undo (Ctrl+Z)"
                            >
                                <Undo className="w-4 h-4" />
                            </Button>
                            <div className="w-[1px] h-4 bg-gray-200 dark:bg-gray-800"></div>
                            <Button
                                variant="ghost"
                                size="icon"
                                className="h-8 w-8 text-gray-500 dark:text-gray-400 hover:text-black"
                                onClick={redo}
                                disabled={!canRedo}
                                title="Redo (Ctrl+Shift+Z)"
                            >
                                <Redo className="w-4 h-4" />
                            </Button>
                        </div>
                    )}

                    <Button
                        size="sm"
                        variant={isPerformanceMode ? "secondary" : "outline"}
                        className={isPerformanceMode ? "bg-amber-100 text-amber-900 border-amber-200 hover:bg-amber-200" : ""}
                        onClick={() => {
                            if (!workflowId && !isPerformanceMode) {
                                toast({
                                    title: "Performance Unavailable",
                                    description: "Please save or select a workflow to view execution data.",
                                    variant: "error"
                                });
                                return;
                            }
                            setIsPerformanceMode(!isPerformanceMode);
                        }}
                    >
                        <Activity className="w-3 h-3 mr-1" />
                        {isPerformanceMode ? "Performance ON" : "Performance"}
                    </Button>


                    {canAuthor && (
                        <Button
                            size="sm"
                            variant="outline"
                            className="bg-indigo-50 text-indigo-700 border-indigo-200 hover:bg-indigo-100"
                            onClick={handleOptimize}
                        >
                            <Sparkles className="w-3 h-3 mr-1" />
                            Optimize
                        </Button>
                    )}

                    <Button
                        size="sm"
                        variant={showLogs ? "secondary" : "outline"}
                        className={showLogs ? "bg-blue-100 text-blue-900 border-blue-200" : ""}
                        onClick={() => setShowLogs(!showLogs)}
                    >
                        <List className="w-3 h-3 mr-1" />
                        Logs
                    </Button>

                    {canAuthor && (
                        <>
                            <Button size="sm" variant="outline" onClick={() => addNode('condition')}>
                                <Plus className="w-3 h-3 mr-1" /> Condition
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => addNode('loop')}>
                                <svg className="w-3 h-3 mr-1 text-teal-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                                </svg>
                                Loop
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => addNode('code')}>
                                <svg className="w-3 h-3 mr-1 text-slate-600 dark:text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4" />
                                </svg>
                                Code
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => addNode('ai_node')}>
                                <Zap className="w-3 h-3 mr-1 text-purple-500" /> AI
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => addNode('approval')}>
                                <svg className="w-3 h-3 mr-1 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                                </svg>
                                Approval
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => addNode('timer')}>
                                <Clock className="w-3 h-3 mr-1" /> Delay
                            </Button>
                        </>
                    )}
                    {onRun && (
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={!workflowId}
                            onClick={onRun}
                            className="bg-green-50 text-green-700 border-green-200 hover:bg-green-100"
                            title={workflowId ? "Run this workflow" : "Save the workflow first"}
                        >
                            <Play className="w-3 h-3 mr-1" /> Run
                        </Button>
                    )}
                    {canAuthor && (
                        <>
                            {allowDraftSave && (
                                <>
                                    <label htmlFor="workflow-draft-name" className="sr-only">
                                        Workflow name
                                    </label>
                                    <input
                                        id="workflow-draft-name"
                                        data-testid="workflow-draft-name"
                                        aria-label="Workflow name"
                                        className="h-8 w-40 rounded-md border bg-white dark:bg-gray-900 px-2 text-xs outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-100 disabled:bg-gray-100 dark:disabled:bg-gray-800"
                                        placeholder="Workflow name"
                                        value={draftName}
                                        onChange={(e) => onDraftNameChange?.(e.target.value)}
                                        disabled={isSaving || saving}
                                    />
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        onClick={onSaveAsDraft}
                                        disabled={isSaving || saving || !draftName.trim()}
                                        className="ml-2"
                                        title="Save without scheduling or running."
                                    >
                                        {isSaving || saving ? (
                                            <Loader2 className="w-3 h-3 mr-1 animate-spin" />
                                        ) : (
                                            <Save className="w-3 h-3 mr-1" />
                                        )}
                                        Save as draft
                                    </Button>
                                </>
                            )}
                            <label htmlFor="workflow-save-reason" className="sr-only">
                                Save reason
                            </label>
                            <input
                                id="workflow-save-reason"
                                data-testid="workflow-save-reason"
                                aria-label="Save reason"
                                className="h-8 w-44 rounded-md border bg-white dark:bg-gray-900 px-2 text-xs outline-none focus:border-purple-500 focus:ring-2 focus:ring-purple-100 disabled:bg-gray-100 dark:disabled:bg-gray-800"
                                placeholder="Reason for change"
                                value={saveReason}
                                onChange={(e) => setSaveReason(e.target.value)}
                                disabled={isSaving || saving}
                            />
                            <Button
                                size="sm"
                                onClick={onSave}
                                disabled={isSaving || saving}
                                className="ml-2"
                            >
                                {isSaving || saving ? (
                                    <Loader2 className="w-3 h-3 mr-1 animate-spin" />
                                ) : (
                                    <Save className="w-3 h-3 mr-1" />
                                )}
                                Save
                            </Button>
                        </>
                    )}
                </div>
            </div>

            {routingWarnings.length > 0 && (
                <div
                    role="status"
                    aria-live="polite"
                    aria-labelledby="topic-routing-warnings-heading"
                    className="mx-4 mt-2 max-h-32 overflow-y-auto rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-100"
                >
                    <h3
                        id="topic-routing-warnings-heading"
                        className="mb-1 text-xs font-semibold"
                    >
                        Check topic routing
                    </h3>
                    <ul className="list-disc space-y-0.5 pl-4">
                        {routingWarnings.map((warning, index) => (
                            <li
                                key={`${warning}-${index}`}
                                className="break-words [overflow-wrap:anywhere]"
                            >
                                {warning}
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {/* Main Content Area */}
            <div className="flex min-h-80 min-w-0 flex-1 sm:min-h-0">
                {/* Pieces Sidebar */}
                {canAuthor && showSidebar && (
                    <PiecesSidebar onSelectPiece={handlePieceSelect} className="w-72 flex-shrink-0" />
                )}
                {/* Flow Canvas */}
                <div className="relative min-h-0 min-w-0 flex-1 overflow-hidden">
                    <ReactFlowProvider>
                        <ReactFlow
                            nodes={nodes}
                            // Preserve all existing edge data (for example a
                            // saved connection `condition`) and only attach the
                            // transient renderer callback.
                            edges={edges.map(edge => ({
                                ...edge,
                                data: {
                                    ...(edge.data || {}),
                                    onAddStep: handleAddStepClick,
                                    onConditionChange: handleEdgeConditionChange,
                                }
                            }))}
                            onNodesChange={onNodesChange}
                            onEdgesChange={onEdgesChange}
                            onConnect={canAuthor ? onConnect : undefined}
                            onNodeClick={canAuthor ? onNodeClick : undefined}
                            nodesDraggable={canAuthor}
                            nodesConnectable={canAuthor}
                            elementsSelectable={canAuthor}
                            nodeTypes={nodeTypes}
                            edgeTypes={edgeTypes}
                            fitView
                            onNodeDragStop={() => takeSnapshot({ nodes, edges })}
                            onNodesDelete={(deletedNodes) => {
                                // Prune dangling edges whose source/target was
                                // just deleted. ReactFlow v11 does NOT auto-remove
                                // these, so they'd persist and serialize to bad
                                // data (BUG-038). Snapshot the NEW (post-deletion)
                                // state, not the stale closure.
                                const deletedIds = new Set(deletedNodes.map(n => n.id));
                                const survivingEdges = edges.filter(
                                    e => !deletedIds.has(e.source) && !deletedIds.has(e.target)
                                );
                                if (survivingEdges.length !== edges.length) {
                                    setEdges(survivingEdges);
                                }
                                // nodes is already post-deletion at this point
                                // (onNodesDelete fires after state update).
                                takeSnapshot({ nodes, edges: survivingEdges });
                            }}
                            onEdgesDelete={() => takeSnapshot({ nodes, edges })}
                        >
                            <Background />
                            <Controls />
                        </ReactFlow>
                    </ReactFlowProvider>
                    {showLogs && workflowId && (
                        <LogsSidebar workflowId={workflowId} onClose={() => setShowLogs(false)} />
                    )}
                </div>


                {/* Node Configuration Sidebar */}
                {canAuthor && selectedNodeId && (
                    <div className="absolute top-0 right-0 h-full max-w-full z-20 pointer-events-auto">
                        <NodeConfigSidebar
                            selectedNode={nodes.find(n => n.id === selectedNodeId)}
                            allNodes={nodes}
                            onClose={() => setSelectedNodeId(null)}
                            onUpdateNode={handleUpdateNode}
                        />
                    </div>
                )}

                {/* Empty State Hint */}
                {nodes.length === 0 && (
                    <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
                        <div className="text-center p-8 bg-white/80 dark:bg-gray-900/80 rounded-lg shadow-sm">
                            <Sparkles className="w-12 h-12 text-purple-300 mx-auto mb-3" />
                            <h4 className="font-semibold text-gray-700 dark:text-gray-300 mb-1">Start Building Your Workflow</h4>
                            <p className="text-sm text-gray-500 dark:text-gray-400 max-w-xs">
                                Describe your automation above, or browse pieces on the left
                            </p>
                        </div>
                    </div>
                )}

                {/* Smart Suggestions Panel */}
                {canAuthor && nodes.length > 0 && (
                    <div className="pointer-events-none absolute bottom-4 right-4 z-10 flex w-72 max-w-[calc(100%_-_2rem)] flex-col-reverse items-end gap-2">
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="pointer-events-auto sm:hidden"
                            aria-expanded={suggestionsOpen}
                            aria-controls={suggestionsPanelId}
                            onClick={() => setSuggestionsOpen((open) => !open)}
                        >
                            Suggestions
                        </Button>
                        <div id={suggestionsPanelId}
                            className={`${suggestionsOpen ? 'block' : 'hidden'} pointer-events-auto max-h-[50dvh] w-full overflow-y-auto sm:block sm:max-h-none sm:overflow-visible`}>
                            <SmartSuggestions
                                nodes={nodes}
                                edges={edges}
                                onSuggestionClick={handleSuggestionClick}
                            />
                        </div>
                    </div>
                )}
            </div>

            {/* Optimization Panel */}
            {canAuthor && (
                <OptimizationPanel
                    open={isOptimizationOpen}
                    onOpenChange={setIsOptimizationOpen}
                    isLoading={isOptimizing}
                    suggestions={optimizationSuggestions}
                    onApply={(suggestion) => {
                        toast({ title: "Feature Pending", description: "Auto-fix is coming soon!", variant: "default" });
                    }}
                />
            )}
        </div>
    );
};

export default WorkflowBuilder;
