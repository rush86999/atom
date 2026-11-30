'use client';

import React, { useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Brain, Terminal, Eye, ThumbsUp, ThumbsDown, MessageSquarePlus } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { useToast } from '@/components/ui/use-toast';
import {
    Popover,
    PopoverContent,
    PopoverTrigger,
} from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import { useSession } from 'next-auth/react';
import { useUserRole } from '@/lib/user-role';
import { useFeedbackIntent } from '@/hooks/useFeedbackIntent';
import { recoverAgentFeedback } from '@/lib/agent-feedback-api';
import { submitVerifiedStepFeedback } from '@/lib/agent-trace-api';
import ChatMarkdown from "@/components/canvas/ChatMarkdown";

export interface ReasoningStep {
    type?: 'thought' | 'action' | 'observation' | 'error' | string;
    content?: string;
    thought?: string; // For AgentWorkflowGenerator/ChatMessage parity
    action?: string | { tool: string; params?: any }; // For AgentWorkflowGenerator/ChatMessage parity
    observation?: string; // For AgentWorkflowGenerator/ChatMessage parity
    final_answer?: string; // For ChatMessage parity
    metadata?: any;
    timestamp?: Date | string;
    feedback?: 'thumbs_up' | 'thumbs_down';
    comment?: string;
    [key: string]: any; // Catch-all for other variations
}

interface ReasoningChainProps {
    steps: ReasoningStep[];
    isThinking?: boolean;
    isReasoning?: boolean; // For compatibility with some usages
    agentId?: string;
    runId?: string;
    executionId?: string;
    feedbackDisabled?: boolean;
    onFeedback?: (stepIndex: number, type: "thumbs_up" | "thumbs_down", comment?: string) => Promise<void>;
}



/** The displayed substance and the submitted subject use one priority order. */
export function reasoningStepSubject(step: ReasoningStep): unknown {
    return [step.content, step.thought, step.action, step.observation, step.final_answer]
        .find(value => value !== undefined && value !== null && value !== '') ?? '';
}

const ReasoningStepItem = ({ step, idx, localFeedback, onFeedback, disabled }: { disabled?: boolean, step: ReasoningStep, idx: number, localFeedback?: { type: string, comment?: string }, onFeedback: (type: 'thumbs_up' | 'thumbs_down', comment?: string) => void }) => {
    const [showComment, setShowComment] = useState(false);
    const [comment, setComment] = useState(localFeedback?.comment || "");

    const handleSubmit = () => {
        // Submit a correction (thumbs_down) with the comment. Previously
        // onFeedback was called twice (line 44 + 50), sending duplicate
        // feedback POSTs (BUG-036).
        // Comments = corrections: upstream hardcodes thumbs_down on submit.
        onFeedback('thumbs_down', comment);
        setShowComment(false);
    };

    const displayType = step.type || (step.thought ? 'thought' : step.action ? 'action' : step.observation ? 'observation' : 'thought');
    const subject = reasoningStepSubject(step);
    const displayContent = typeof subject === 'string' ? subject : JSON.stringify(subject) ?? '';
    const displayTimestamp = step.timestamp ? new Date(step.timestamp) : new Date();
    const subjectLabel = step.metadata?.source_kind === 'reasoning_summary'
        ? 'reasoning summary' : `reasoning step ${idx + 1}`;

    return (
        <div className="group text-sm animate-in fade-in slide-in-from-top-1 duration-200">
            <div className="flex items-center justify-between mb-1">
                <div className="flex items-center gap-2">
                    {displayType === 'thought' && <Brain className="h-3 w-3 text-blue-500" />}
                    {displayType === 'action' && <Terminal className="h-3 w-3 text-orange-500" />}
                    {displayType === 'observation' && <Eye className="h-3 w-3 text-green-500" />}
                    <Badge variant="outline" className="text-[10px] uppercase">{displayType}</Badge>
                    <span className="text-[10px] text-muted-foreground">
                        {displayTimestamp.toLocaleTimeString()}
                    </span>
                </div>

                {/* Feedback Controls */}
                <div className={`flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity ${localFeedback || showComment ? 'opacity-100' : ''}`}>
                    <Button
                        variant="ghost"
                        disabled={disabled}
                        size="icon"
                        className={`h-5 w-5 ${localFeedback?.type === 'thumbs_up' ? 'text-green-600' : 'text-muted-foreground'}`}
                        aria-label={`Approve ${subjectLabel}`}
                        onClick={() => onFeedback('thumbs_up')}
                    >
                        <ThumbsUp className="h-3 w-3" />
                    </Button>
                    <Button
                        variant="ghost"
                        disabled={disabled}
                        size="icon"
                        className={`h-5 w-5 ${localFeedback?.type === 'thumbs_down' ? 'text-red-500' : 'text-muted-foreground'}`}
                        aria-label={`Disapprove ${subjectLabel}`}
                        onClick={() => onFeedback('thumbs_down')}
                    >
                        <ThumbsDown className="h-3 w-3" />
                    </Button>
                    <Button
                        variant="ghost"
                        disabled={disabled}
                        size="icon"
                        className={`h-5 w-5 ${showComment ? 'text-blue-500' : 'text-muted-foreground'}`}
                        aria-label={`Comment on ${subjectLabel}`}
                        onClick={() => setShowComment(!showComment)}
                    >
                        <MessageSquarePlus className="h-3 w-3" />
                    </Button>
                </div>
            </div>

            {displayType === 'action' ? (
                // Tool invocations are JSON — monospace pre-formatted is the
                // readable form; markdown would mangle the structure.
                <div className="pl-6 text-muted-foreground font-mono text-xs bg-muted/20 p-2 rounded overflow-x-auto whitespace-pre-wrap">
                    {displayContent}
                </div>
            ) : (
                // Thoughts and tool observations are prose — often markdown
                // (research evidence carries spec tables and headings).
                // Rendered through the same sanitized pipeline as replies;
                // raw pipe-table text was unreadable (user report 2026-09-08).
                <div className="pl-6 text-muted-foreground text-xs bg-muted/20 p-2 rounded">
                    <ChatMarkdown content={displayContent} />
                </div>
            )}

            {step.metadata?.source_kind === 'reasoning_summary' && (
                <p className="pl-6 text-xs text-muted-foreground">This is a reasoning summary; feedback applies to the overall run.</p>
            )}
            {/* Inline Comment Box */}
            {showComment && (
                <div className="ml-6 mt-2 bg-background border rounded-md p-2 shadow-sm space-y-2 animate-in fade-in slide-in-from-top-1">
                    <Textarea
                        placeholder="What was wrong or how can I improve?"
                        className="w-full text-xs p-2 border rounded focus:ring-1 focus:ring-primary outline-none min-h-[60px]"
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                    />
                    <div className="flex justify-end gap-2">
                        <Button size="sm" variant="ghost" className="h-6 text-[10px]" onClick={() => setShowComment(false)}>
                            Cancel
                        </Button>
                        <Button
                            size="sm"
                            className="h-6 text-[10px]"
                            disabled={disabled || !comment.trim()}
                            onClick={handleSubmit}
                        >
                            Submit Correction
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
};

function ReasoningChainView({
    steps,
    isThinking,
    isReasoning,
    agentId,
    runId,
    feedbackDisabled,
    onFeedback: externalOnFeedback
}: ReasoningChainProps) {
    const activeIsThinking = isThinking || isReasoning;
    const [isOpen, setIsOpen] = useState(false);
    const { toast } = useToast();
    const [localFeedback, setLocalFeedback] = useState<Record<number, { type: string, comment?: string }>>({});

    const feedbackLock = useRef(false);
    const [feedbackBusy, setFeedbackBusy] = useState(false);

    if (!steps || steps.length === 0) return null;

    const handleFeedback = async (idx: number, type: 'thumbs_up' | 'thumbs_down', stepContent: any, comment?: string) => {
        if (feedbackLock.current || feedbackDisabled || !externalOnFeedback) return;
        feedbackLock.current = true;
        setFeedbackBusy(true);
        try {
            await externalOnFeedback(idx, type, comment);
            setLocalFeedback(prev => ({ ...prev, [idx]: { type, comment } }));
        } catch {
            toast({ title: "Feedback not confirmed", description: "No confirmed feedback result is available.", variant: "error" });
        } finally {
            feedbackLock.current = false;
            setFeedbackBusy(false);
        }
    };

    return (
        <div className="w-full my-2">
            <button
                onClick={() => setIsOpen(!isOpen)}
                className="flex items-center gap-2 text-xs text-muted-foreground hover:text-foreground transition-colors w-full p-2 rounded-md hover:bg-muted/50"
            >
                {isOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                <Brain className="h-3 w-3" />
                <span>Reasoning Process ({steps.length} steps)</span>
                {activeIsThinking && <span className="animate-pulse ml-2 text-primary">Thinking...</span>}
            </button>

            {isOpen && (
                <div className="pl-4 border-l-2 border-muted ml-3 mt-1 space-y-2">
                    {steps.map((step, idx) => (
                        <ReasoningStepItem
                            key={idx}
                            step={step}
                            idx={idx}
                            disabled={feedbackDisabled || feedbackBusy}
                            localFeedback={localFeedback[idx]}
                            onFeedback={(type, comment) => handleFeedback(idx, type, step, comment)}
                        />
                    ))}
                </div>
            )}
        </div>
    );
}

/** The display never invents an agent or execution identity for training. */
export function ReasoningChain(props: ReasoningChainProps) {
    if (props.onFeedback) return <ReasoningChainView {...props} />;
    if (!props.agentId || !props.runId) return <>
        <ReasoningChainView {...props} feedbackDisabled />
        {!!props.steps?.length && <p className="text-xs text-muted-foreground">Feedback requires the original agent and run.</p>}
    </>;
    return <VerifiedReasoningChain key={JSON.stringify([props.agentId, props.runId])} {...props} />;
}

function VerifiedReasoningChain(props: ReasoningChainProps) {
    const { data: session } = useSession();
    const { userId } = useUserRole({ allowCookieAuth: true });
    const viewerId = userId || session?.user?.id || null;
    const intent = useFeedbackIntent(viewerId, props.agentId!, 'agent', `reasoning:${props.runId}`);
    const handleFeedback = async (idx: number, type: 'thumbs_up' | 'thumbs_down', comment?: string) => {
        const step = props.steps[idx];
        const subject = reasoningStepSubject(step);
        const result = await intent.submit(operationId => submitVerifiedStepFeedback({
            agentId: props.agentId!, runId: props.runId!, stepIndex: idx,
            stepContent: { ...step, thought: subject }, feedbackType: type, comment,
            executionId: props.executionId,
            stepNumber: props.executionId && step.metadata?.source_kind !== 'reasoning_summary'
                ? step.step ?? step.step_number : undefined,
        }, operationId, viewerId ?? undefined));
        if (!result) throw new Error('Feedback not confirmed');
    };
    return <>
        <ReasoningChainView {...props} feedbackDisabled={intent.blocked} onFeedback={handleFeedback} />
        {intent.notice && <p role="status" className="text-xs">{intent.notice}</p>}
        {intent.pending && <Button disabled={intent.busy} onClick={() => intent.recover(operationId =>
            recoverAgentFeedback(props.agentId!, operationId))}>Check original reasoning feedback</Button>}
    </>;
}
