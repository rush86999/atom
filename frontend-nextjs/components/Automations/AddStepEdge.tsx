import React, { useEffect, useRef, useState } from 'react';
import { getBezierPath, EdgeProps, BaseEdge, EdgeLabelRenderer } from 'reactflow';
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { GitBranch, Plus } from "lucide-react";

export default function AddStepEdge({
    id,
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    style = {},
    markerEnd,
    data,
}: EdgeProps) {
    const [edgePath, labelX, labelY] = getBezierPath({
        sourceX,
        sourceY,
        sourcePosition,
        targetX,
        targetY,
        targetPosition,
    });

    const [isConditionOpen, setIsConditionOpen] = useState(false);
    const [conditionDraft, setConditionDraft] = useState('');
    const conditionTriggerRef = useRef<HTMLButtonElement>(null);
    const wasConditionOpenRef = useRef(false);

    // `condition` is an optional opaque expression string. Everything else on
    // edge.data belongs to the builder and must be left untouched.
    const currentCondition =
        typeof data?.condition === 'string' ? data.condition.trim() : '';
    const conditionInputId = `edge-condition-input-${String(id).replace(
        /[^a-zA-Z0-9_-]/g,
        '-'
    )}`;
    const conditionHelpId = `${conditionInputId}-help`;

    // The popover is rendered through a portal, but focus should still return
    // to the control that opened it once the editor closes.
    useEffect(() => {
        if (wasConditionOpenRef.current && !isConditionOpen) {
            conditionTriggerRef.current?.focus();
        }
        wasConditionOpenRef.current = isConditionOpen;
    }, [isConditionOpen]);

    const onAddStep = (event: React.MouseEvent) => {
        event.stopPropagation();
        if (data?.onAddStep) {
            data.onAddStep(id);
        }
    };

    const handleConditionOpenChange = (open: boolean) => {
        if (open) {
            setConditionDraft(currentCondition);
        }
        setIsConditionOpen(open);
    };

    const cancelConditionEdit = (event: React.MouseEvent) => {
        event.stopPropagation();
        // Cancelling is local only: no callback, no edge mutation.
        setConditionDraft(currentCondition);
        setIsConditionOpen(false);
    };

    const applyCondition = (event: React.FormEvent) => {
        event.preventDefault();
        event.stopPropagation();
        const nextCondition = conditionDraft.trim();
        if (data?.onConditionChange) {
            data.onConditionChange(id, nextCondition);
        }
        setConditionDraft(nextCondition);
        setIsConditionOpen(false);
    };

    const clearCondition = (event: React.MouseEvent) => {
        event.stopPropagation();
        if (data?.onConditionChange) {
            data.onConditionChange(id, '');
        }
        setConditionDraft('');
        setIsConditionOpen(false);
    };

    return (
        <>
            <BaseEdge path={edgePath} markerEnd={markerEnd} style={style} />
            <EdgeLabelRenderer>
                <div
                    style={{
                        position: 'absolute',
                        transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
                        // Stay above node wrappers, including the selected-node
                        // layer, but remain scoped to the transformed viewport so
                        // panels and sidebar overlays keep their existing stack.
                        zIndex: 1001,
                        fontSize: 12,
                        // The wrapper is only a positioning layer. Keep it out of
                        // hit-testing so its empty area does not block the node
                        // underneath; the interactive children opt back in below.
                        pointerEvents: 'none',
                    }}
                    className="nodrag nopan flex flex-col items-center gap-1"
                    onClick={(event) => event.stopPropagation()}
                >
                    <Button
                        variant="outline"
                        size="icon"
                        className="w-6 h-6 rounded-full bg-white dark:bg-gray-900 border-2 border-primary hover:bg-primary hover:text-white transition-all shadow-sm flex items-center justify-center p-0"
                        style={{ pointerEvents: 'auto' }}
                        onClick={onAddStep}
                        title="Add step here"
                    >
                        <Plus className="w-3 h-3" />
                    </Button>

                    <Popover
                        open={isConditionOpen}
                        onOpenChange={handleConditionOpenChange}
                    >
                        <PopoverTrigger asChild>
                            <Button
                                ref={conditionTriggerRef}
                                type="button"
                                variant="outline"
                                size="sm"
                                className="h-6 max-w-[220px] gap-1 rounded-full bg-white px-2 text-[11px] shadow-sm dark:bg-gray-900"
                                style={{ pointerEvents: 'auto' }}
                                title={
                                    currentCondition
                                        ? `Condition: ${currentCondition}`
                                        : 'Add connection condition'
                                }
                                aria-label={
                                    currentCondition
                                        ? `Edit condition: ${currentCondition}`
                                        : 'Add connection condition'
                                }
                            >
                                <GitBranch className="w-3 h-3 shrink-0" aria-hidden="true" />
                                <span className="truncate">
                                    {currentCondition || 'Add condition'}
                                </span>
                            </Button>
                        </PopoverTrigger>
                        <PopoverContent
                            className="pointer-events-auto w-64 p-2 text-left"
                            style={{ pointerEvents: 'auto' }}
                        >
                            <form onSubmit={applyCondition}>
                                <label
                                    htmlFor={conditionInputId}
                                    className="mb-1 block text-[11px] font-medium text-gray-700 dark:text-gray-300"
                                >
                                    Connection condition
                                </label>
                                <input
                                    id={conditionInputId}
                                    className="h-7 w-full rounded border bg-white px-2 text-xs outline-none focus:border-primary focus:ring-1 focus:ring-primary dark:bg-gray-800"
                                    value={conditionDraft}
                                    onChange={(event) => setConditionDraft(event.target.value)}
                                    placeholder="${input.event.payload.subject} == 'invoice'"
                                    aria-describedby={conditionHelpId}
                                    autoFocus
                                />
                                <p
                                    id={conditionHelpId}
                                    className="mt-1 text-[10px] leading-snug text-gray-500 dark:text-gray-400"
                                >
                                    Optional expression evaluated before this step runs.
                                </p>
                                <div className="mt-2 flex items-center justify-end gap-1">
                                    {currentCondition && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="ghost"
                                            className="h-6 px-2 text-[11px]"
                                            onClick={clearCondition}
                                            aria-label="Clear connection condition"
                                        >
                                            Clear
                                        </Button>
                                    )}
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        className="h-6 px-2 text-[11px]"
                                        onClick={cancelConditionEdit}
                                        aria-label="Cancel connection condition"
                                    >
                                        Cancel
                                    </Button>
                                    <Button
                                        type="submit"
                                        size="sm"
                                        className="h-6 px-2 text-[11px]"
                                        aria-label="Apply connection condition"
                                    >
                                        Apply
                                    </Button>
                                </div>
                            </form>
                        </PopoverContent>
                    </Popover>
                </div>
            </EdgeLabelRenderer>
        </>
    );
}
