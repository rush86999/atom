'use client';

import React, { useEffect, useRef } from 'react';
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Send, StopCircle, Paperclip, Mic, X, Loader2, ImageIcon } from "lucide-react";
import { AGENT_CHAT } from "@/src/lib/testIds";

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
    useEffect(() => {
        const el = textareaRef.current;
        if (el) {
            el.style.height = 'auto';
            el.style.height = `${el.scrollHeight}px`;
        }
    }, [input]);

    return (
        <div className="p-4 border-t border-border bg-background">
            <div className="max-w-3xl mx-auto flex flex-col gap-2">
                {isUploading && (
                    <div className="flex items-center gap-2 mb-2 p-2 bg-muted rounded-md animate-in fade-in">
                        <Loader2 className="h-4 w-4 animate-spin text-primary" />
                        <span className="text-xs font-medium">Uploading file...</span>
                    </div>
                )}

                {/* Attachment Chips */}
                {Array.isArray(activeAttachments) && activeAttachments.length > 0 && (
                    <div className="flex flex-wrap gap-2 mb-2 animate-in fade-in slide-in-from-bottom-2">
                        {activeAttachments.map((doc, idx) => (
                            <div key={doc.id || idx} className="flex items-center gap-1 bg-secondary text-secondary-foreground px-3 py-1 rounded-full text-xs border border-border">
                                <Paperclip className="h-3 w-3" />
                                <span className="max-w-[150px] truncate">{doc.title || "File"}</span>
                                <button
                                    onClick={() => setActiveAttachments(prev => prev.filter((_, i) => i !== idx))}
                                    className="ml-1 hover:text-destructive"
                                >
                                    <X className="h-3 w-3" />
                                </button>
                            </div>
                        ))}
                    </div>
                )}

                {pendingImages.length > 0 && (
                    <div className="flex gap-2 flex-wrap">
                        {pendingImages.map((img, i) => (
                            <div key={i} className="relative">
                                {/* eslint-disable-next-line @next/next/no-img-element */}
                                <img src={img} alt={`attachment ${i + 1}`} className="h-14 w-14 object-cover rounded border border-zinc-200 dark:border-white/10" />
                                <button
                                    type="button"
                                    aria-label="Remove image"
                                    className="absolute -top-1.5 -right-1.5 h-4 w-4 rounded-full bg-zinc-800 text-white text-[10px] leading-none"
                                    onClick={() => setPendingImages(prev => prev.filter((_, j) => j !== i))}
                                >
                                    ×
                                </button>
                            </div>
                        ))}
                    </div>
                )}

                <div className="flex gap-2 items-end">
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
                    <Button
                        variant="ghost"
                        size="icon"
                        className="shrink-0 h-12 w-12"
                        title="Attach image"
                        onClick={() => document.getElementById('chat-image-upload')?.click()}
                        disabled={isUploading || isProcessing}
                    >
                        <ImageIcon className="h-5 w-5 text-muted-foreground" />
                    </Button>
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
                    <Button
                        variant="ghost"
                        size="icon"
                        className="shrink-0 h-12 w-12"
                        onClick={() => document.getElementById('chat-file-upload')?.click()}
                        disabled={isUploading || isProcessing}
                    >
                        <Paperclip className="h-5 w-5 text-muted-foreground" />
                    </Button>
                    <Button
                        variant="ghost"
                        size="icon"
                        className="shrink-0 h-12 w-12"
                        onClick={() => setIsVoiceModeOpen(true)}
                        title="Voice Mode"
                    >
                        <Mic className="h-5 w-5 text-muted-foreground" />
                    </Button>
                    <Textarea
                        ref={textareaRef}
                        rows={1}
                        value={input}
                        onChange={(e) => setInput(e.target.value)}
                        onKeyDown={(e) => {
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
                        className="flex-1 min-h-[48px] max-h-[160px] resize-none px-4 py-3 text-base"
                        data-testid={AGENT_CHAT.INPUT}
                    />
                    {isProcessing ? (
                        <Button variant="destructive" size="icon" className="h-12 w-12" onClick={handleStop} title="Stop Agent">
                            <StopCircle className="h-5 w-5" />
                        </Button>
                    ) : (
                        <Button onClick={() => { handleSend(undefined, pendingImages); setPendingImages([]); }} size="icon" className="h-12 w-12" disabled={!input.trim() && pendingImages.length === 0} data-testid={AGENT_CHAT.SEND_BUTTON}>
                            <Send className="h-5 w-5" />
                        </Button>
                    )}
                </div>
            </div>
            <div className="text-center mt-2">
                <p className="text-[10px] text-muted-foreground">
                    AI can make mistakes. Please review generated code and plans.
                </p>
            </div>
        </div>
    );
};
