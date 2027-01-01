'use client';

import React from 'react';
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Check, X, Edit2, ChevronDown } from "lucide-react";

interface ChatHeaderProps {
    sessionTitle: string;
    sessionId: string | null;
    isEditingTitle: boolean;
    tempTitle: string;
    setTempTitle: (title: string) => void;
    setIsEditingTitle: (isEditing: boolean) => void;
    handleTitleSave: () => Promise<void>;
    onRenameClick: () => void;
}

const TOUCH_TARGET_CLASSES = "h-11 w-11 min-h-[44px] min-w-[44px] shrink-0";

export const ChatHeader: React.FC<ChatHeaderProps> = ({
    sessionTitle,
    sessionId,
    isEditingTitle,
    tempTitle,
    setTempTitle,
    setIsEditingTitle,
    handleTitleSave,
    onRenameClick,
}) => {
    return (
        <div className="min-w-0 border-b border-border bg-background/95 px-4 py-2 backdrop-blur supports-[backdrop-filter]:bg-background/60">
            {isEditingTitle ? (
                <div className="flex min-w-0 items-center gap-1">
                    <Input
                        value={tempTitle}
                        onChange={(e) => setTempTitle(e.target.value)}
                        aria-label="Session title"
                        className="h-11 min-w-0 flex-1 text-base"
                        autoFocus
                        onKeyDown={(e) => {
                            if (e.key === "Enter") handleTitleSave();
                            if (e.key === "Escape") setIsEditingTitle(false);
                        }}
                    />
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        aria-label="Save title"
                        title="Save title"
                        className={`${TOUCH_TARGET_CLASSES} text-emerald-600 hover:bg-emerald-500/10 hover:text-emerald-700 dark:text-emerald-400 dark:hover:bg-emerald-400/10 dark:hover:text-emerald-300`}
                        onClick={handleTitleSave}
                    >
                        <Check className="h-4 w-4" aria-hidden="true" />
                    </Button>
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        aria-label="Cancel rename"
                        title="Cancel rename"
                        className={`${TOUCH_TARGET_CLASSES} text-destructive hover:bg-destructive/10 hover:text-destructive`}
                        onClick={() => setIsEditingTitle(false)}
                    >
                        <X className="h-4 w-4" aria-hidden="true" />
                    </Button>
                </div>
            ) : (
                <div className="min-w-0">
                    <div className="flex min-w-0 items-center gap-1">
                        <div className="min-w-0 flex-1">
                            <h2 className="truncate text-base font-semibold leading-6" title={sessionTitle}>
                                {sessionTitle}
                            </h2>
                        </div>
                        <Button
                            type="button"
                            size="icon"
                            variant="ghost"
                            aria-label="Rename session"
                            title="Rename session"
                            className={`${TOUCH_TARGET_CLASSES} text-primary hover:bg-muted`}
                            onClick={onRenameClick}
                        >
                            <Edit2 className="h-4 w-4" aria-hidden="true" />
                        </Button>
                    </div>
                    <details className="group -mt-2 min-w-0 text-xs text-muted-foreground">
                        <summary className="flex h-11 w-fit cursor-pointer list-none items-center gap-1 rounded-md text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden [&::marker]:hidden">
                            <ChevronDown className="h-3.5 w-3.5 shrink-0 transition-transform group-open:rotate-180" aria-hidden="true" />
                            Session details
                        </summary>
                        <p className="mt-1 max-w-full break-all pb-1 font-mono text-xs leading-relaxed text-muted-foreground">
                            ID: {sessionId || "New Session"}
                        </p>
                    </details>
                </div>
            )}
        </div>
    );
};
