'use client';

import React, { useState, useCallback, useEffect, useId, useRef } from 'react';
import {
    Sparkles, Zap, MessageSquare, Play, Copy, Edit2,
    CheckCircle, Clock, User, Bot, ArrowRight, RefreshCw,
    Shield, AlertTriangle, GraduationCap, Award, Loader2, Volume2, VolumeX
} from 'lucide-react';
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import GeneratedEventPanel, { type EventRequestBinding } from "./GeneratedEventPanel";
import { Badge } from "@/components/ui/badge"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn } from "../../utils/cn"
import { ReasoningChain, ReasoningStep } from '../Agents/ReasoningChain'
import { VoiceInput } from '@/components/Voice/VoiceInput'
import { useToast } from "@/components/ui/use-toast"
import { useTextToSpeech } from '@/hooks/useTextToSpeech'
import { useProviderStatus } from '@/hooks/useProviderStatus'
import { ProviderRequiredBanner } from '@/components/shared/ProviderRequiredBanner'

// Constants and Interfaces
type AgentMaturityLevel = 'student' | 'intern' | 'supervised' | 'autonomous';

interface Agent {
    id: string;
    name: string;
    specialty: string;
    description: string;
    icon: React.ReactNode;
    color: string;
    capabilities: string[];
    suggestedPrompts: string[];
    maturityLevel: AgentMaturityLevel;
    confidenceScore: number;
    canDeployDirectly: boolean;
}

interface WorkflowStep {
    id: string;
    action: string;
    type: string;
    params: Record<string, any>;
}

interface WorkflowTrigger {
    type: string;
    service: string;
}

interface Workflow {
    id: string;
    name: string;
    description: string;
    steps: WorkflowStep[];
    trigger: WorkflowTrigger;
    confidence: number;
    requiresApproval: boolean;
    definitionDigest?: string;
    executionMode?: string;
}

interface ManualRunReceipt {
    workflow: Workflow;
    executionId: string;
    status: string;
}

const MATURITY_CONFIG: Record<AgentMaturityLevel, { label: string; icon: any; color: string }> = {
    student: { label: 'Student', icon: GraduationCap, color: 'text-blue-600 bg-blue-50 border-blue-200' },
    intern: { label: 'Intern', icon: RefreshCw, color: 'text-orange-600 bg-orange-50 border-orange-200' },
    supervised: { label: 'Supervised', icon: Shield, color: 'text-purple-600 bg-purple-50 border-purple-200' },
    autonomous: { label: 'Autonomous', icon: Award, color: 'text-emerald-600 bg-emerald-50 border-emerald-200' },
};

const CATEGORY_CONFIG: Record<string, { icon: any; color: string; capabilities: string[]; prompts: string[] }> = {
    'sales': {
        icon: User,
        color: 'bg-emerald-100 text-emerald-600',
        capabilities: ['Lead Scoring', 'Email Outreach', 'CRM Sync'],
        prompts: ['Qualify new leads', 'Sync contacts to CRM']
    },
    'marketing': {
        icon: Sparkles,
        color: 'bg-orange-100 text-orange-600',
        capabilities: ['Campaign Management', 'Ad Optimization', 'Content Generation'],
        prompts: ['Analyze ad performance', 'Draft newsletter content']
    },
    'support': {
        icon: MessageSquare,
        color: 'bg-blue-100 text-blue-600',
        capabilities: ['Ticket Triage', 'Auto-Response', 'Sentiment Analysis'],
        prompts: ['Summarize ticket volume', 'Draft reply to customer']
    },
    'engineering': {
        icon: Bot,
        color: 'bg-purple-100 text-purple-600',
        capabilities: ['Code Review', 'CI/CD Pipelines', 'Bug Triage'],
        prompts: ['Review pull request', 'Check build status']
    },
    'hr': {
        icon: User,
        color: 'bg-pink-100 text-pink-600',
        capabilities: ['Onboarding', 'Candidate Screening', 'Leave Management'],
        prompts: ['Screen resume', 'Schedule interview']
    },
    'finance': {
        icon: Award,
        color: 'bg-green-100 text-green-600',
        capabilities: ['Invoice Processing', 'Expense Audit', 'Budget Tracking'],
        prompts: ['Process monthly invoices', 'Analyze expense report']
    },
    'data': {
        icon: RefreshCw,
        color: 'bg-cyan-100 text-cyan-600',
        capabilities: ['ETL Pipelines', 'Report Generation', 'Data Cleaning'],
        prompts: ['Sync API to database', 'Generate weekly report']
    },
    'productivity': {
        icon: CheckCircle,
        color: 'bg-indigo-100 text-indigo-600',
        capabilities: ['Meeting Summary', 'Task Organization', 'Document Search'],
        prompts: ['Summarize meeting notes', 'Organize tasks by priority']
    },
    'default': {
        icon: Bot,
        color: 'bg-gray-100 text-gray-600',
        capabilities: ['Task Automation', 'Workflow Generation'],
        prompts: ['Automate manual task', 'Create a workflow']
    }
};

const mapBackendAgentToInterface = (backendAgent: any): Agent => {
    const config = CATEGORY_CONFIG[backendAgent.category] || CATEGORY_CONFIG['default'];
    return {
        id: backendAgent.agent_id,
        name: backendAgent.name,
        specialty: backendAgent.category.charAt(0).toUpperCase() + backendAgent.category.slice(1),
        description: backendAgent.description || `Specialized agent for ${backendAgent.category} tasks.`,
        icon: <config.icon />,
        color: config.color,
        capabilities: config.capabilities,
        suggestedPrompts: config.prompts,
        maturityLevel: backendAgent.maturity_level as AgentMaturityLevel,
        confidenceScore: backendAgent.confidence_score,
        canDeployDirectly: backendAgent.can_deploy_directly,
    };
};

// Helper to map entity types to icons
const NODE_ICONS: Record<string, any> = {
    trigger: Zap,
    agent: Bot,
    skill: Sparkles,
    entity: User,
};

const mapBackendWorkflowToUI = (backendWf: any): Workflow => {
    return {
        id: backendWf.workflow_id,
        name: backendWf.name || "Untitled Workflow",
        description: backendWf.description || "Generated by Atom Meta-Agent",
        confidence: 0.95,
        requiresApproval: backendWf.execution_mode === "recurring_automation",
        definitionDigest: backendWf.definition_digest,
        executionMode: backendWf.execution_mode,
        trigger: { 
            type: backendWf.execution_mode === "recurring_automation" ? 'event' : 'manual', 
            service: 'system' 
        },
        steps: backendWf.nodes.map((node: any) => ({
            id: node.id,
            action: node.name,
            type: node.type,
            params: node.metadata || {}
        }))
    };
};

type JsonObject = Record<string, unknown>;

type GeneratedEventSetup = {
    workflow: Workflow;
    revision: string;
    eventType: string;
    binding?: EventRequestBinding;
};

const isJsonObject = (value: unknown): value is JsonObject =>
    typeof value === 'object' && value !== null && !Array.isArray(value);

const isQualifiedManualRunResult = (data: unknown): boolean => {
    if (!isJsonObject(data)) return false;
    return (data.status === 'deployed' || data.status === 'already_deployed')
        && Array.isArray(data.input_fields)
        && data.input_fields.length === 1
        && data.input_fields[0] === 'message';
};

const readEventSetup = (data: JsonObject, workflow: Workflow): GeneratedEventSetup | null => {
    const setup = data.event_setup;
    if (!isJsonObject(setup) || typeof setup.event_type !== 'string' || !setup.event_type
        || typeof setup.revision !== 'string' || !setup.revision) return null;
    const raw = setup.binding;
    const binding = isJsonObject(raw) && typeof raw.connection_id === 'string'
        && typeof raw.source === 'string' && raw.event_type === setup.event_type
        && typeof raw.text_field === 'string' && typeof raw.enabled === 'boolean'
        ? { connection_id: raw.connection_id, source: raw.source, event_type: setup.event_type,
            enabled: raw.enabled, textField: raw.text_field }
        : undefined;
    return { workflow, revision: setup.revision, eventType: setup.event_type, binding };
};

const getApiErrorMessage = (data: unknown): string | null => {
    if (!isJsonObject(data)) return null;
    const { detail, message } = data;
    if (isJsonObject(detail) && typeof detail.message === 'string' && detail.message.trim()) {
        return detail.message;
    }
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (typeof message === 'string' && message.trim()) return message;
    return null;
};

interface AgentWorkflowGeneratorProps {
    onDeployWorkflow?: (workflow: Workflow, result?: any) => void;
    onWorkflowGenerated?: (workflow: Workflow) => void;
    className?: string;
}

const AgentWorkflowGenerator: React.FC<AgentWorkflowGeneratorProps> = ({ onDeployWorkflow, onWorkflowGenerated, className }) => {
    // State definitions
    const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);
    const providerStatus = useProviderStatus();
    const [prompt, setPrompt] = useState('');
    const [chatHistory, setChatHistory] = useState<{ role: string; content: string }[]>([]);
    const [generatedWorkflow, setGeneratedWorkflow] = useState<Workflow | null>(null);
    const [isGenerating, setIsGenerating] = useState(false);
    const [isDeploying, setIsDeploying] = useState(false);
    const [manualRunTarget, setManualRunTarget] = useState<Workflow | null>(null);
    const [eventSetup, setEventSetup] = useState<GeneratedEventSetup | null>(null);
    const [runDraft, setRunDraft] = useState('');
    const [runReceipt, setRunReceipt] = useState<ManualRunReceipt | null>(null);
    const [isRunning, setIsRunning] = useState(false);
    const currentWorkflowRef = useRef<Workflow | null>(generatedWorkflow);
    const runInFlightRef = useRef(false);
    const runRequestRef = useRef(0);
    const runInputId = useId();

    const resetManualRun = useCallback(() => {
        runRequestRef.current += 1;
        runInFlightRef.current = false;
        setIsRunning(false);
        setRunDraft('');
        setRunReceipt(null);
    }, []);

    useEffect(() => {
        currentWorkflowRef.current = generatedWorkflow;
        setManualRunTarget(null);
        setEventSetup(null);
        resetManualRun();
    }, [generatedWorkflow, resetManualRun]);

    const canRunManually = generatedWorkflow !== null && manualRunTarget === generatedWorkflow;
    const visibleRunReceipt = canRunManually && runReceipt?.workflow === generatedWorkflow
        ? runReceipt
        : null;

    // Governance State
    const [loadingGovernance, setLoadingGovernance] = useState(false);
    const [agentGovernanceData, setAgentGovernanceData] = useState<Record<string, any>>({});
    const [agents, setAgents] = useState<Agent[]>([]);
    const [isLoadingAgents, setIsLoadingAgents] = useState(true);

    const [reasoningSteps, setReasoningSteps] = useState<ReasoningStep[]>([]);
    const [showReasoning, setShowReasoning] = useState(false);
    const { toast } = useToast();

    // TTS Integration
    const { speak, stop, isSpeaking } = useTextToSpeech();
    // Agent voice is strictly opt-in: default muted, and the choice persists
    // only after the user explicitly toggles it. Defaulting this to true made
    // the laptop start reading agent responses out of nowhere.
    const [isAutoRead, setIsAutoRead] = useState<boolean>(() => {
        if (typeof window === "undefined") return false;
        return window.localStorage.getItem("atom_agent_autoread") === "1";
    });

    const toggleAutoRead = () => {
        setIsAutoRead((prev) => {
            const next = !prev;
            try {
                window.localStorage.setItem("atom_agent_autoread", next ? "1" : "0");
            } catch {
                // storage unavailable (private mode) — toggle still applies for this session
            }
            return next;
        });
    };

    // Fetch agent governance data from API on mount
    useEffect(() => {
        const fetchGovernanceData = async () => {
            setLoadingGovernance(true);
            try {
                const response = await fetch('/api/agent-governance/agents');
                if (response.ok) {
                    const data = await response.json();
                    // Map by agent_id for quick lookup
                    const governanceMap: Record<string, any> = {};
                    const mappedAgents: Agent[] = [];

                    data.forEach((agent: any) => {
                        governanceMap[agent.agent_id] = agent;
                        mappedAgents.push(mapBackendAgentToInterface(agent));
                    });

                    setAgentGovernanceData(governanceMap);
                    setAgents(mappedAgents);
                }
            } catch (error) {
                console.error('Failed to fetch agent governance data:', error);

                // Fallback to empty if fetch fails
                setAgents([]);
            }
            setLoadingGovernance(false);
            setIsLoadingAgents(false);
        };

        fetchGovernanceData();
    }, []);

    // Get real-time governance info for an agent
    const getAgentGovernance = useCallback((agentId: string) => {
        const apiData = agentGovernanceData[agentId];
        if (apiData) {
            return {
                maturityLevel: apiData.maturity_level as AgentMaturityLevel,
                confidenceScore: apiData.confidence_score,
                canDeployDirectly: apiData.can_deploy_directly,
            };
        }
        // Fallback to local agent state
        const agent = agents.find(a => a.id === agentId);
        return agent ? {
            maturityLevel: agent.maturityLevel,
            confidenceScore: agent.confidenceScore,
            canDeployDirectly: agent.canDeployDirectly,
        } : null;
    }, [agentGovernanceData, agents]);

    const handleGenerateWorkflow = async () => {
        if (!prompt.trim() || !selectedAgent) return;

        setIsGenerating(true);
        setShowReasoning(true);
        setReasoningSteps([]);
        setChatHistory(prev => [...prev, { role: 'user', content: prompt }]);

        try {
            // 1. Call real AI Backend
            const response = await fetch('/api/v1/workflows/generate-from-agent', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    prompt: prompt,
                    tenant_id: 'default',
                    agent_id: selectedAgent.id
                })
            });

            if (!response.ok) throw new Error("Failed to generate workflow");

            const data = await response.json();
            
            // 2. Map to UI state
            const workflow = mapBackendWorkflowToUI(data);
            setGeneratedWorkflow(workflow);

            // 3. Update Chat
            const responseText = `I've analyzed your request: "${data.route_reasoning}". I've designed a ${data.execution_mode.replace('_', ' ')} blueprint with ${workflow.steps.length} nodes including specialized agents and entities.`;
            
            setChatHistory(prev => [...prev, {
                role: 'agent',
                content: responseText
            }]);

            if (isAutoRead) speak(responseText);
            onWorkflowGenerated?.(workflow);

            // 4. Fill in real reasoning steps (since we don't have streaming yet, we mock the *visual* progress)
            const mockSteps: ReasoningStep[] = [
                { type: 'thought', content: `Routing: ${data.route_reasoning}`, timestamp: new Date() },
                { type: 'action', content: 'Queen Agent: Architectural Design', metadata: { mode: data.execution_mode }, timestamp: new Date() },
                { type: 'observation', content: `Blueprint generated: ${data.name}`, timestamp: new Date() },
                { type: 'thought', content: 'Realizing blueprint into Workflow Engine...', timestamp: new Date() },
                { type: 'observation', content: `Workflow ID: ${data.workflow_id}`, timestamp: new Date() }
            ];
            setReasoningSteps(mockSteps);

        } catch (error: any) {
            console.error("Workflow Generation Error:", error);
            toast({
                title: "Generation Failed",
                description: error.message || "An unexpected error occurred.",
                variant: "destructive"
            });
        } finally {
            setIsGenerating(false);
            setPrompt('');
        }
    };

    const handleReasoningFeedback = async (stepIndex: number, type: 'thumbs_up' | 'thumbs_down') => {
        try {
            // Optimistic update
            toast({
                title: type === 'thumbs_up' ? "Helpful" : "Flagged",
                description: "Thanks for your feedback! I'm learning.",
            });

            // Send to backend
            await fetch('/api/reasoning/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    agent_id: selectedAgent?.id,
                    run_id: 'simulated-run-' + Date.now(),
                    step_index: stepIndex,
                    step_content: reasoningSteps[stepIndex],
                    feedback_type: type
                })
            });
        } catch (e) {
            console.error("Feedback failed", e);
        }
    };

    const appendAgentMessage = (message: string) => {
        setChatHistory(prev => [...prev, { role: 'agent', content: message }]);
        if (isAutoRead) speak(message);
    };

    const handleDeploy = async () => {
        if (!generatedWorkflow || !selectedAgent || isDeploying) return;

        const workflowName = generatedWorkflow.name;
        if (!generatedWorkflow.definitionDigest) {
            appendAgentMessage(
                `I couldn't deploy "${workflowName}" because the canonical ` +
                `definition digest is missing. Nothing was activated.`);
            return;
        }

        setIsDeploying(true);
        if (currentWorkflowRef.current === generatedWorkflow) {
            setManualRunTarget(null);
            setEventSetup(null);
            resetManualRun();
        }
        try {
            // The server owns authority, scope, digest and approval binding.
            // This call saves the design; it never runs or schedules it.
            const response = await fetch(
                `/api/v1/workflows/workflows/${generatedWorkflow.id}/deploy`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        definition_digest: generatedWorkflow.definitionDigest,
                        agent_id: selectedAgent.id,
                    }),
                }
            );

            let data: any = {};
            try {
                data = await response.json();
            } catch {
                data = {};
            }

            if (!response.ok) {
                const detail = data?.detail || {};
                const reason = detail.message || detail.error || data?.message
                    || `the server refused with HTTP ${response.status}`;
                const message = `I couldn't deploy "${workflowName}": ${reason}. Nothing was activated, run or scheduled.`;
                appendAgentMessage(message);
                toast({
                    title: 'Deployment not confirmed',
                    description: reason,
                    variant: 'destructive',
                });
                return;
            }

            if (data.status === 'deployed' || data.status === 'already_deployed') {
                if (currentWorkflowRef.current === generatedWorkflow) {
                    const matches = data.workflow_id === generatedWorkflow.id
                        && data.definition_digest === generatedWorkflow.definitionDigest;
                    setManualRunTarget(matches && isQualifiedManualRunResult(data) ? generatedWorkflow : null);
                    setEventSetup(matches ? readEventSetup(data, generatedWorkflow) : null);
                }
                const message = data.status === 'already_deployed'
                    ? `"${workflowName}" is already saved in My Workflows and can be run manually. No new run or schedule was started.`
                    : `Saved "${workflowName}" to My Workflows. It is manually runnable now; it is not active, and no run or schedule was started.`;
                appendAgentMessage(message);
                onDeployWorkflow?.(generatedWorkflow, data);
                return;
            }

            if (data.status === 'pending_approval') {
                appendAgentMessage(
                    `"${workflowName}" was submitted for approval` +
                    (data.approval_id ? ` (approval ${data.approval_id})` : '') +
                    `. No workflow was activated, run or scheduled.`);
                return;
            }

            if (data.status === 'committed_unverified') {
                appendAgentMessage(
                    `The saved state of "${workflowName}" could not be verified. ` +
                    `Do not treat this as deployed or as a rollback; reconcile before retrying.`);
                return;
            }

            appendAgentMessage(
                `The server returned an unrecognised deployment state for "${workflowName}". ` +
                `Nothing is claimed as deployed, active, run or scheduled.`);
        } catch (error: any) {
            console.error('Deployment request failed:', error);
            appendAgentMessage(
                `I couldn't confirm the deployment of "${workflowName}". ` +
                `Nothing is claimed as deployed, pending, active, run or scheduled.`);
            toast({
                title: 'Deployment not confirmed',
                description: error?.message || 'The server could not be reached.',
                variant: 'destructive',
            });
        } finally {
            setIsDeploying(false);
        }
    };

    const handleEventBinding = async (binding: EventRequestBinding) => {
        if (!eventSetup || currentWorkflowRef.current !== eventSetup.workflow) {
            throw new Error('Open the current workflow before changing its event source.');
        }
        const workflow = eventSetup.workflow;
        const response = await fetch(
            `/api/v1/workflows/workflows/${encodeURIComponent(workflow.id)}/generated-event-binding`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    expected_revision: eventSetup.revision,
                    definition_digest: workflow.definitionDigest,
                    connection_id: binding.connection_id,
                    source: binding.source,
                    event_type: binding.event_type,
                    enabled: binding.enabled,
                    text_field: binding.textField,
                }),
            },
        );
        const data: unknown = await response.json().catch((): null => null);
        if (!response.ok) throw new Error(getApiErrorMessage(data) || 'Event setup could not be confirmed.');
        if (!isJsonObject(data) || data.workflow_id !== workflow.id || data.enabled !== binding.enabled
            || typeof data.revision !== 'string' || !data.revision) {
            throw new Error('Event setup could not be confirmed. Reload the workflow before retrying.');
        }
        const revision = data.revision;
        setEventSetup(current => current === eventSetup ? { ...current, revision, binding } : current);
    };

    const handleRunWorkflow = async () => {
        if (runInFlightRef.current) return;

        const workflow = generatedWorkflow;
        const message = runDraft;
        if (!workflow || manualRunTarget !== workflow || !message.trim()) return;

        runInFlightRef.current = true;
        setIsRunning(true);
        setRunReceipt(null);
        const requestId = ++runRequestRef.current;

        const isCurrentRequest = () =>
            runRequestRef.current === requestId && currentWorkflowRef.current === workflow;

        try {
            const response = await fetch(
                `/api/v1/workflows/workflows/${encodeURIComponent(workflow.id)}/execute`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ message }),
                }
            );
            const data: unknown = await response.json().catch((): null => null);
            if (!isCurrentRequest()) return;

            if (!response.ok) {
                toast({
                    title: 'Run not confirmed',
                    description: getApiErrorMessage(data) ?? `The server returned HTTP ${response.status}.`,
                    variant: 'destructive',
                });
                return;
            }

            const executionId = isJsonObject(data) && typeof data.execution_id === 'string'
                ? data.execution_id.trim()
                : '';
            const status = isJsonObject(data) && typeof data.status === 'string'
                ? data.status.trim()
                : '';
            if (!executionId || !status) {
                toast({
                    title: 'Run not confirmed',
                    description: !executionId
                        ? 'The server returned no durable execution ID, so the run cannot be confirmed.'
                        : 'The server returned no execution status, so the run cannot be confirmed.',
                    variant: 'destructive',
                });
                return;
            }

            setRunDraft('');
            setRunReceipt({ workflow, executionId, status });
        } catch {
            if (!isCurrentRequest()) return;
            toast({
                title: 'Run not confirmed',
                description: 'The server could not be reached, so the run cannot be confirmed.',
                variant: 'destructive',
            });
        } finally {
            if (runRequestRef.current === requestId) {
                runInFlightRef.current = false;
                setIsRunning(false);
            }
        }
    };

    const handleSuggestedPrompt = (suggestedPrompt: string) => {
        setPrompt(suggestedPrompt);
    };

    return (
        <div className={cn("flex h-full bg-gray-50", className)}>
            {/* Agent Selection Sidebar */}
            <div className="w-72 border-r bg-white flex flex-col">
                <div className="p-4 border-b bg-gradient-to-r from-violet-600 to-indigo-600 text-white">
                    <div className="flex items-center gap-2 mb-2">
                        <Bot className="w-5 h-5" />
                        <h3 className="font-bold">Specialty Agents</h3>
                    </div>
                    <p className="text-xs text-violet-100">
                        AI agents with domain expertise to generate workflows
                    </p>
                </div>

                <ScrollArea className="flex-1 p-2">
                    {isLoadingAgents ? (
                        <div className="flex flex-col items-center justify-center py-8 text-gray-400">
                            <Loader2 className="w-8 h-8 animate-spin mb-2" />
                            <span className="text-xs">Loading agents...</span>
                        </div>
                    ) : agents.length === 0 ? (
                        <div className="p-4 text-center text-gray-500 text-sm">
                            No agents found.
                        </div>
                    ) : (
                        agents.map(agent => {
                            const maturity = MATURITY_CONFIG[agent.maturityLevel];
                            const MaturityIcon = maturity.icon;
                            return (
                                <button
                                    key={agent.id}
                                    onClick={() => {
                                        setSelectedAgent(agent);
                                        setChatHistory([]);
                                        setGeneratedWorkflow(null);
                                    }}
                                    className={cn(
                                        "w-full text-left p-3 rounded-lg mb-2 transition-all",
                                        selectedAgent?.id === agent.id
                                            ? "bg-violet-100 ring-2 ring-violet-400"
                                            : "hover:bg-gray-100"
                                    )}
                                >
                                    <div className="flex items-center gap-3">
                                        <div className={cn("w-10 h-10 rounded-lg flex items-center justify-center text-xl", agent.color)}>
                                            {agent.icon}
                                        </div>
                                        <div className="flex-1 min-w-0">
                                            <div className="font-semibold text-sm">{agent.name}</div>
                                            <div className="text-xs text-gray-500 truncate">{agent.specialty}</div>
                                        </div>
                                    </div>
                                    {/* Maturity Badge */}
                                    <div className={cn("mt-2 flex items-center gap-1 text-xs px-2 py-0.5 rounded-full w-fit", maturity.color)}>
                                        <MaturityIcon className="w-3 h-3" />
                                        {maturity.label}
                                    </div>
                                </button>
                            );
                        }))}
                </ScrollArea>
            </div>

            {/* Chat/Generation Area */}
            <div className="flex-1 flex flex-col">
                {selectedAgent ? (
                    <>
                        {/* Agent Header */}
                        <div className="p-4 border-b bg-white">
                            <div className="flex items-center gap-3">
                                <div className={cn("w-12 h-12 rounded-lg flex items-center justify-center text-2xl", selectedAgent.color)}>
                                    {selectedAgent.icon}
                                </div>
                                <div className="flex-1">
                                    <div className="flex items-center gap-2">
                                        <h2 className="font-bold text-lg">{selectedAgent.name}</h2>
                                        {(() => {
                                            const maturity = MATURITY_CONFIG[selectedAgent.maturityLevel];
                                            const MaturityIcon = maturity.icon;
                                            return (
                                                <div className={cn("flex items-center gap-1 text-xs px-2 py-0.5 rounded-full border", maturity.color)}>
                                                    <MaturityIcon className="w-3 h-3" />
                                                    {maturity.label}
                                                </div>
                                            );
                                        })()}
                                    </div>
                                    <p className="text-sm text-gray-500">{selectedAgent.description}</p>
                                </div>
                                {/* Confidence Score */}
                                <div className="text-right">
                                    <div className="text-xs text-gray-400">Confidence</div>
                                    <div className="font-bold text-lg">{Math.round(selectedAgent.confidenceScore * 100)}%</div>
                                </div>
                            </div>
                            <div className="flex items-center justify-between mt-3">
                                <div className="flex gap-1 flex-wrap">
                                    {selectedAgent.capabilities.slice(0, 5).map(cap => (
                                        <Badge key={cap} variant="secondary" className="text-xs">
                                            {cap}
                                        </Badge>
                                    ))}
                                </div>
                                <div className="flex items-center gap-2">
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        className={cn("h-7 px-2 text-xs", isAutoRead ? "text-violet-600 bg-violet-50" : "text-gray-400")}
                                        onClick={() => {
                                            if (isSpeaking) stop();
                                            toggleAutoRead();
                                        }}
                                        title={isAutoRead ? "Mute Agent Voice" : "Enable Agent Voice"}
                                    >
                                        {isAutoRead ? <Volume2 className="w-3.5 h-3.5 mr-1" /> : <VolumeX className="w-3.5 h-3.5 mr-1" />}
                                        {isAutoRead ? "Voice On" : "Voice Off"}
                                    </Button>

                                    {!selectedAgent.canDeployDirectly && (
                                        <div className="flex items-center gap-1 text-xs text-orange-600 bg-orange-50 px-2 py-1 rounded">
                                            <AlertTriangle className="w-3 h-3" />
                                            Requires approval
                                        </div>
                                    )}
                                </div>
                            </div>
                        </div>

                        {/* Chat History */}
                        <ScrollArea className="flex-1 p-4">
                            {chatHistory.length === 0 ? (
                                <div className="text-center py-8">
                                    <Sparkles className="w-12 h-12 mx-auto mb-4 text-violet-300" />
                                    <h3 className="font-semibold text-gray-700 mb-2">
                                        Tell me what you want to automate
                                    </h3>
                                    <p className="text-sm text-gray-500 mb-6">
                                        I&apos;ll create a workflow tailored to your needs
                                    </p>

                                    {/* Suggested Prompts */}
                                    <div className="grid grid-cols-2 gap-2 max-w-xl mx-auto">
                                        {selectedAgent.suggestedPrompts.map((sp, idx) => (
                                            <button
                                                key={idx}
                                                onClick={() => handleSuggestedPrompt(sp)}
                                                className="text-left p-3 rounded-lg border hover:border-violet-300 hover:bg-violet-50 transition-colors text-sm"
                                            >
                                                <Zap className="w-4 h-4 text-violet-500 mb-1" />
                                                {sp}
                                            </button>
                                        ))}
                                    </div>
                                </div>
                            ) : (
                                <div className="space-y-4 max-w-2xl mx-auto">
                                    {chatHistory.map((msg, idx) => (
                                        <div
                                            key={idx}
                                            className={cn(
                                                "flex gap-3",
                                                msg.role === 'user' ? "justify-end" : ""
                                            )}
                                        >
                                            {msg.role === 'agent' && (
                                                <div className={cn("w-8 h-8 rounded-lg flex items-center justify-center text-sm", selectedAgent.color)}>
                                                    {selectedAgent.icon}
                                                </div>
                                            )}
                                            <div className={cn(
                                                "max-w-md p-3 rounded-lg",
                                                msg.role === 'user'
                                                    ? "bg-violet-600 text-white"
                                                    : "bg-white border shadow-sm"
                                            )}>
                                                {msg.content}
                                            </div>
                                            {msg.role === 'user' && (
                                                <div className="w-8 h-8 rounded-full bg-gray-200 flex items-center justify-center">
                                                    <User className="w-4 h-4 text-gray-600" />
                                                </div>
                                            )}
                                        </div>
                                    ))}

                                    {/* Reasoning Display */}
                                    {showReasoning && reasoningSteps.length > 0 && (
                                        <div className="max-w-2xl mx-auto my-4">
                                            <div className="mb-2 text-xs font-semibold text-gray-500 uppercase tracking-wider flex items-center gap-2">
                                                <Bot className="w-3 h-3" /> Agent Reasoning Process
                                            </div>
                                            <ReasoningChain
                                                steps={reasoningSteps}
                                                isThinking={isGenerating}
                                            />
                                        </div>
                                    )}

                                    {/* Generated Workflow Preview */}
                                    {generatedWorkflow && (
                                        <Card className="mt-4 border-2 border-violet-200">
                                            <CardHeader className="pb-2">
                                                <div className="flex justify-between items-start">
                                                    <div>
                                                        <CardTitle className="text-base">{generatedWorkflow.name}</CardTitle>
                                                        <p className="text-xs text-gray-500 mt-1">{generatedWorkflow.description}</p>
                                                    </div>
                                                    <Badge className="bg-green-100 text-green-700">
                                                        {Math.round(generatedWorkflow.confidence * 100)}% match
                                                    </Badge>
                                                </div>
                                            </CardHeader>
                                            <CardContent>
                                                <div className="space-y-2 mb-4">
                                                    {generatedWorkflow.steps.map((step: any, sIdx: number) => {
                                                        const Icon = NODE_ICONS[step.type] || Bot;
                                                        return (
                                                            <div key={sIdx} className="flex items-center gap-3 p-2 rounded-lg bg-gray-50 border border-gray-100">
                                                                <div className={cn(
                                                                    "w-8 h-8 rounded flex items-center justify-center",
                                                                    step.type === 'trigger' ? "bg-amber-100 text-amber-600" :
                                                                    step.type === 'entity' ? "bg-blue-100 text-blue-600" :
                                                                    "bg-violet-100 text-violet-600"
                                                                )}>
                                                                    <Icon className="w-4 h-4" />
                                                                </div>
                                                                <div className="flex-1">
                                                                    <div className="text-xs font-bold">{step.action}</div>
                                                                    <div className="text-[10px] text-gray-500 truncate">
                                                                        {step.type.toUpperCase()} • {JSON.stringify(step.params)}
                                                                    </div>
                                                                </div>
                                                                {sIdx < generatedWorkflow.steps.length - 1 && (
                                                                    <ArrowRight className="w-3 h-3 text-gray-300" />
                                                                )}
                                                            </div>
                                                        );
                                                    })}
                                                </div>

                                                <div className="flex gap-2">
                                                    <Button onClick={handleDeploy} disabled={isDeploying} className="flex-1">
                                                        {isDeploying ? (
                                                            <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                                                        ) : (
                                                            <Play className="w-4 h-4 mr-2" />
                                                        )}
                                                        Deploy Workflow
                                                    </Button>
                                                    <Button variant="outline">
                                                        <Edit2 className="w-4 h-4 mr-2" />
                                                        Edit
                                                    </Button>
                                                </div>
                                                <p className="text-xs text-gray-500 mt-2 flex items-center gap-1">
                                                    <AlertTriangle className="w-3 h-3" />
                                                    Deploy saves the design to My Workflows. Running and scheduling are separate
                                                    actions; approval may be required.
                                                </p>

                                                {eventSetup?.workflow === generatedWorkflow && eventSetup && (
                                                    <GeneratedEventPanel
                                                        expectedEventType={eventSetup.eventType}
                                                        currentBinding={eventSetup.binding}
                                                        onRequest={handleEventBinding}
                                                    />
                                                )}
                                                {canRunManually && (
                                                    <div className="mt-4 space-y-2 border-t pt-4">
                                                        <Label htmlFor={runInputId}>Message to classify</Label>
                                                        <Textarea
                                                            id={runInputId}
                                                            value={runDraft}
                                                            onChange={(e) => setRunDraft(e.target.value)}
                                                            rows={3}
                                                            disabled={isRunning}
                                                        />
                                                        <Button
                                                            onClick={handleRunWorkflow}
                                                            disabled={isRunning || !runDraft.trim()}
                                                            className="w-full"
                                                        >
                                                            {isRunning ? (
                                                                <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                                                            ) : (
                                                                <Play className="w-4 h-4 mr-2" />
                                                            )}
                                                            Run workflow
                                                        </Button>
                                                        {visibleRunReceipt && (
                                                            <div
                                                                role="status"
                                                                className="rounded-md border bg-muted p-3 text-xs text-foreground"
                                                            >
                                                                <div className="font-semibold">Run receipt</div>
                                                                <div className="mt-1 break-all">
                                                                    Execution ID: <code>{visibleRunReceipt.executionId}</code>
                                                                </div>
                                                                <div>Status: {visibleRunReceipt.status}</div>
                                                                {visibleRunReceipt.status.toLowerCase() === 'running' && (
                                                                    <p className="mt-1 text-muted-foreground">
                                                                        Run started. If it needs model evidence, it will appear in Approvals.
                                                                    </p>
                                                                )}
                                                            </div>
                                                        )}
                                                    </div>
                                                )}
                                            </CardContent>
                                        </Card>
                                    )}
                                </div>
                            )}
                        </ScrollArea>

                        {/* Input Area */}
                        <div className="p-4 border-t bg-white space-y-3">
                            {/* Pre-flight: tell the user they need an AI provider
                                BEFORE they burn a failed generation. */}
                            {providerStatus.configured === false && <ProviderRequiredBanner />}
                            <div className="flex gap-2 max-w-2xl mx-auto">
                                <Input
                                    value={prompt}
                                    onChange={(e) => setPrompt(e.target.value)}
                                    placeholder="Describe the automation you want to create..."
                                    className="flex-1"
                                    onKeyDown={(e) => e.key === 'Enter' && handleGenerateWorkflow()}
                                    disabled={isGenerating}
                                />
                                <Button
                                    onClick={handleGenerateWorkflow}
                                    disabled={!prompt.trim() || isGenerating}
                                >
                                    {isGenerating ? (
                                        <RefreshCw className="w-4 h-4 animate-spin" />
                                    ) : (
                                        <Sparkles className="w-4 h-4" />
                                    )}
                                </Button>
                                <VoiceInput
                                    onTranscriptChange={(text) => setPrompt(text)}
                                />
                            </div>
                        </div>
                    </>
                ) : (
                    <div className="flex-1 flex items-center justify-center text-gray-500">
                        <div className="text-center">
                            <Bot className="w-16 h-16 mx-auto mb-4 opacity-30" />
                            <h3 className="font-semibold text-lg mb-1">Select an Agent</h3>
                            <p className="text-sm">Choose a specialty agent to generate workflows</p>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

export default AgentWorkflowGenerator;

