'use client';

import React, { useEffect, useRef, useState } from 'react';
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Send, StopCircle, Paperclip, Mic, X, Loader2, ImageIcon, Maximize2, Minimize2 } from "lucide-react";
import { AGENT_CHAT } from "@/src/lib/testIds";

/**
 * The composer is a container so a narrow chat pane on desktop gets the same
 * two-row layout as a phone. Wide panes keep a single row.
 */
const COMPOSER_LAYOUT_STYLES = `
  .chat-composer {
    container-type: inline-size;
    container-name: chat-composer;
  }
  .chat-composer-row {
    display: grid;
    grid-template-columns: auto auto auto auto minmax(0, 1fr) auto;
    align-items: end;
    gap: 0.5rem;
  }
  .chat-composer-input {
    grid-column: 5;
    grid-row: 1;
    width: 100%;
    min-width: 0;
    font-size: 16px;
  }
  .chat-composer-image { grid-column: 1; grid-row: 1; }
  .chat-composer-file { grid-column: 2; grid-row: 1; }
  .chat-composer-voice { grid-column: 3; grid-row: 1; }
  .chat-composer-expand { grid-column: 4; grid-row: 1; }
  .chat-composer-send { grid-column: 6; grid-row: 1; }
  .chat-composer-action {
    min-height: 44px;
    min-width: 44px;
  }
  @container chat-composer (max-width: 800px) {
    .chat-composer-row {
      grid-template-columns: repeat(3, 44px) minmax(0, 1fr) 44px;
      align-items: center;
      gap: 0.25rem;
    }
    .chat-composer-input {
      grid-column: 1 / -1;
      grid-row: 1;
    }
    .chat-composer-image { grid-column: 1; grid-row: 2; }
    .chat-composer-file { grid-column: 2; grid-row: 2; }
    .chat-composer-voice { grid-column: 3; grid-row: 2; }
    .chat-composer-expand { grid-column: 4; grid-row: 2; }
    .chat-composer-send { grid-column: 5; grid-row: 2; }
  }
  /* Expanded keeps the same textarea full width on its own row above the toolbar. */
  .chat-composer-row-expanded {
    grid-template-columns: repeat(4, 44px) minmax(0, 1fr) 44px;
    align-items: center;
    gap: 0.25rem;
  }
  .chat-composer-row-expanded .chat-composer-input {
    grid-column: 1 / -1;
    grid-row: 1;
  }
  .chat-composer-row-expanded .chat-composer-image { grid-column: 1; grid-row: 2; }
  .chat-composer-row-expanded .chat-composer-file { grid-column: 2; grid-row: 2; }
  .chat-composer-row-expanded .chat-composer-voice { grid-column: 3; grid-row: 2; }
  .chat-composer-row-expanded .chat-composer-expand { grid-column: 4; grid-row: 2; }
  .chat-composer-row-expanded .chat-composer-send { grid-column: 6; grid-row: 2; }
  .chat-composer-input-expanded {
    height: min(40vh, 400px);
    height: min(40dvh, 400px);
    max-height: min(40dvh, 400px);
    overflow-y: auto;
  }
  /* Five 44px controls plus four 4px gaps need 236px, and the expanded grid
     needs 240px. When the composer itself is narrower, wrap the toolbar so
     controls never squeeze into tracks narrower than their touch targets. */
  @container chat-composer (max-width: 240px) {
    .chat-composer-row,
    .chat-composer-row-expanded {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.25rem;
    }
    .chat-composer-input,
    .chat-composer-row-expanded .chat-composer-input {
      flex: 0 0 100%;
      width: 100%;
      max-width: 100%;
      min-width: 0;
    }
    .chat-composer-action,
    .chat-composer-row-expanded .chat-composer-action {
      flex: 0 0 auto;
    }
    .chat-composer-send,
    .chat-composer-row-expanded .chat-composer-send {
      margin-left: auto;
    }
  }
`;

const TOUCH_TARGET_CLASSES = "h-11 w-11 min-h-[44px] min-w-[44px]";

const resizeTextarea = (el: HTMLTextAreaElement, expanded: boolean) => {
    if (expanded) {
        // Expanded height comes from CSS so the field can scroll inside its bounds.
        el.style.height = '';
        return;
    }
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
};

interface ChatInputProps {
    input: string;
    setInput: (value: string) => void;
    isProcessing: boolean;
    isUploading: boolean;
    activeAttachments: any[];
    setActiveAttachments: React.Dispatch<React.SetStateAction<any[]>>;
    handleSend: (overrideText?: string, images?: string[]) => Promise<void>;
    pendingImages: string[];
    setPendingImages: React.Dispatch<React.SetStateAction<string[]>>;
    handleStop: () => void;
    setIsVoiceModeOpen: (isOpen: boolean) => void;
    uploadFile: (file: File) => Promise<any>;
    toast: any;
    messagesCount: number;
}

export const ChatInput: React.FC<ChatInputProps> = ({
    input,
    setInput,
    isProcessing,
    isUploading,
    activeAttachments,
    setActiveAttachments,
    handleSend,
    handleStop,
    pendingImages = [],
    setPendingImages = () => {},
    setIsVoiceModeOpen,
    uploadFile,
    toast,
    messagesCount,
}) => {
    // Auto-grow the composer to fit multi-line messages.
    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const [isExpanded, setIsExpanded] = useState(false);
    const isExpandedRef = useRef(isExpanded);
    const pendingCaretRef = useRef<{ start: number; end: number } | null>(null);

    useEffect(() => {
        isExpandedRef.current = isExpanded;
        const el = textareaRef.current;
        if (!el) return;
        resizeTextarea(el, isExpanded);
    }, [input, isExpanded]);

    useEffect(() => {
        const el = textareaRef.current;
        if (!el) return;

        // Sidebar toggles change the pane width without changing the draft, so
        // watch the field's width as well as its value to re-wrap and re-measure.
        let lastWidth = el.clientWidth;
        const onWidthChange = (width: number) => {
            if (width === lastWidth) return;
            lastWidth = width;
            resizeTextarea(el, isExpandedRef.current);
        };

        if (typeof ResizeObserver !== 'undefined') {
            const observer = new ResizeObserver((entries) => {
                onWidthChange(entries[0]?.contentRect?.width ?? el.clientWidth);
            });
            observer.observe(el);
            return () => observer.disconnect();
        }

        const handleWindowResize = () => onWidthChange(el.clientWidth);
        window.addEventListener('resize', handleWindowResize);
        return () => window.removeEventListener('resize', handleWindowResize);
    }, []);

    // Returning from the toolbar toggle or Escape restores focus and the caret.
    useEffect(() => {
        const caret = pendingCaretRef.current;
        const el = textareaRef.current;
        if (!caret || !el) return;
        pendingCaretRef.current = null;
        el.focus({ preventScroll: true });
        const end = Math.min(caret.end, el.value.length);
        const start = Math.min(caret.start, end);
        el.setSelectionRange(start, end);
    }, [isExpanded]);

    const setExpanded = (next: boolean) => {
        const el = textareaRef.current;
        if (el) {
            pendingCaretRef.current = {
                start: el.selectionStart ?? el.value.length,
                end: el.selectionEnd ?? el.value.length,
            };
            if (next) el.style.height = '';
        }
        setIsExpanded(next);
    };

    return (
        <div className="chat-composer p-4 border-t border-border bg-background">
            <style>{COMPOSER_LAYOUT_STYLES}</style>
            <div className="flex w-full min-w-0 flex-col gap-2">
                {isUploading && (
                    <div className="flex items-center gap-2 mb-2 p-2 bg-muted rounded-md animate-in fade-in">
                        <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
                        <span className="text-xs font-medium">Uploading file...</span>
                    </div>
                )}

                {/* Attachment Chips */}
                {Array.isArray(activeAttachments) && activeAttachments.length > 0 && (
                    <div className="flex flex-wrap gap-2 mb-2 animate-in fade-in slide-in-from-bottom-2">
                        {activeAttachments.map((doc, idx) => {
                            const title = doc.title || "File";
                            return (
                                <div key={doc.id || idx} className="flex max-w-full items-center gap-1 rounded-full border border-border bg-secondary pl-3 text-xs text-secondary-foreground">
                                    <Paperclip className="h-3 w-3 shrink-0" aria-hidden="true" />
                                    <span className="min-w-0 max-w-[150px] truncate">{title}</span>
                                    <button
                                        type="button"
                                        aria-label={`Remove ${title}`}
                                        title={`Remove ${title}`}
                                        className="ml-0.5 inline-flex h-11 w-11 min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-full transition-colors hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                        onClick={() => setActiveAttachments(prev => prev.filter((_, i) => i !== idx))}
                                    >
                                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                                    </button>
                                </div>
                            );
                        })}
                    </div>
                )}

                {pendingImages.length > 0 && (
                    <div className="flex flex-wrap gap-2">
                        {pendingImages.map((img, i) => (
                            <div key={i} className="relative">
                                {/* eslint-disable-next-line @next/next/no-img-element */}
                                <img src={img} alt={`attachment ${i + 1}`} className="h-14 w-14 object-cover rounded border border-zinc-200 dark:border-white/10" />
                                <button
                                    type="button"
                                    aria-label="Remove image"
                                    title="Remove image"
                                    className="absolute -top-2 -right-2 inline-flex h-11 w-11 min-h-[44px] min-w-[44px] items-center justify-center rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                    onClick={() => setPendingImages(prev => prev.filter((_, j) => j !== i))}
                                >
                                    <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center rounded-full bg-zinc-800 text-xs leading-none text-white shadow-sm dark:bg-zinc-100 dark:text-zinc-900">
                                        ×
                                    </span>
                                </button>
                            </div>
                        ))}
                    </div>
                )}

                <input
                    type="file"
                    accept="image/*"
                    id="chat-image-upload"
                    className="hidden"
                    multiple
                    onChange={(e) => {
                        const files = Array.from(e.target.files || []).slice(0, 2);
                        e.target.value = "";
                        for (const file of files) {
                            if (file.size > 6 * 1024 * 1024) {
                                toast({ title: "Image too large", description: "Max 6MB per image", variant: "destructive" });
                                continue;
                            }
                            const reader = new FileReader();
                            reader.onload = () => {
                                setPendingImages(prev => [...prev, String(reader.result)].slice(0, 2));
                            };
                            reader.readAsDataURL(file);
                        }
                    }}
                />
                <input
                    type="file"
                    id="chat-file-upload"
                    className="hidden"
                    onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) {
                            uploadFile(file).then((doc) => {
                                if (doc) {
                                    setActiveAttachments(prev => [...prev, doc]);
                                    toast({ title: "File Uploaded", description: file.name, variant: "default" });
                                }
                            });
                        }
                    }}
                />

                <div className={`chat-composer-row${isExpanded ? " chat-composer-row-expanded" : ""}`}>
                    <Textarea
                        ref={textareaRef}
                        rows={1}
                        value={input}
                        onChange={(e) => setInput(e.target.value)}
                        onKeyDown={(e) => {
                            if (e.key === "Escape" && isExpanded) {
                                e.preventDefault();
                                setExpanded(false);
                                return;
                            }
                            if (e.key === "Enter" && !e.shiftKey) {
                                e.preventDefault();
                                // While a reply is in flight the composer stays editable for
                                // drafting, but Enter must not send or consume attachments.
                                if (isProcessing) return;
                                if (input.trim() || pendingImages.length) {
                                    handleSend(undefined, pendingImages);
                                    setPendingImages([]);
                                }
                            }
                        }}
                        placeholder="Type a message..."
                        aria-label="Message"
                        className={`chat-composer-input min-h-[48px] resize-none px-4 py-3 text-base ${isExpanded ? "chat-composer-input-expanded" : "max-h-[160px]"}`}
                        data-testid={AGENT_CHAT.INPUT}
                    />
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className={`chat-composer-action chat-composer-image shrink-0 ${TOUCH_TARGET_CLASSES}`}
                        aria-label="Attach image"
                        title="Attach image"
                        onClick={() => document.getElementById('chat-image-upload')?.click()}
                        disabled={isUploading || isProcessing}
                    >
                        <ImageIcon className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className={`chat-composer-action chat-composer-file shrink-0 ${TOUCH_TARGET_CLASSES}`}
                        aria-label="Attach file"
                        title="Attach file"
                        onClick={() => document.getElementById('chat-file-upload')?.click()}
                        disabled={isUploading || isProcessing}
                    >
                        <Paperclip className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className={`chat-composer-action chat-composer-voice shrink-0 ${TOUCH_TARGET_CLASSES}`}
                        aria-label="Voice Mode"
                        title="Voice Mode"
                        onClick={() => setIsVoiceModeOpen(true)}
                    >
                        <Mic className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className={`chat-composer-action chat-composer-expand shrink-0 ${TOUCH_TARGET_CLASSES}`}
                        aria-label={isExpanded ? "Collapse message input" : "Expand message input"}
                        title={isExpanded ? "Collapse message input" : "Expand message input"}
                        aria-expanded={isExpanded}
                        onClick={() => setExpanded(!isExpanded)}
                    >
                        {isExpanded ? (
                            <Minimize2 className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                        ) : (
                            <Maximize2 className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                        )}
                    </Button>
                    {isProcessing ? (
                        <Button
                            type="button"
                            variant="destructive"
                            size="icon"
                            className={`chat-composer-action chat-composer-send shrink-0 ${TOUCH_TARGET_CLASSES}`}
                            onClick={handleStop}
                            aria-label="Stop Agent"
                            title="Stop Agent"
                        >
                            <StopCircle className="h-5 w-5" aria-hidden="true" />
                        </Button>
                    ) : (
                        <Button
                            type="button"
                            onClick={() => { handleSend(undefined, pendingImages); setPendingImages([]); }}
                            size="icon"
                            className={`chat-composer-action chat-composer-send shrink-0 ${TOUCH_TARGET_CLASSES}`}
                            disabled={!input.trim() && pendingImages.length === 0}
                            aria-label="Send message"
                            title="Send message"
                            data-testid={AGENT_CHAT.SEND_BUTTON}
                        >
                            <Send className="h-5 w-5" aria-hidden="true" />
                        </Button>
                    )}
                </div>
            </div>
            <div className="text-center mt-2">
                <p className="text-xs leading-relaxed text-muted-foreground">
                    AI can make mistakes. Review generated code and plans.
                </p>
            </div>
        </div>
    );
};
