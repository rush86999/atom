import React from "react";
import { renderMarkdownSafe } from "@/lib/sanitize";

/**
 * Markdown renderer for canvas side-panel chat messages.
 *
 * Agent research replies carry GFM tables (spec comparisons) and
 * headings/lists; rendering them as plain text made research answers
 * unreadable pipe-soup. This renders through the shared sanitized
 * markdown pipeline (lib/sanitize — DOMPurify over marked) with table
 * styling tuned for a narrow column: bordered cells, striped rows,
 * compact type, and horizontal scroll when a comparison table is wider
 * than the bubble.
 */
export default function ChatMarkdown({
    content,
    readable = false,
}: {
    content: string;
    /** Opt-in conversation typography: 1rem body, larger tables/code, and
     * inline code without prose's decorative backticks. Compact stays the
     * default for canvas and reasoning surfaces. */
    readable?: boolean;
}) {
    return (
        <div
            className={`prose ${readable ? "prose-base" : "prose-sm"} dark:prose-invert w-full min-w-0 max-w-full break-words
                [&_p]:break-words [&_p]:[overflow-wrap:anywhere]
                [&_li]:break-words [&_li]:[overflow-wrap:anywhere]
                [&_blockquote]:text-muted-foreground
                [&_a]:break-words [&_a]:[overflow-wrap:anywhere]
                [&_pre]:max-w-full [&_pre]:whitespace-pre-wrap [&_pre]:break-words [&_pre]:[overflow-wrap:anywhere]
                [&_code]:break-words [&_code]:[overflow-wrap:anywhere]
                [&_pre_code]:whitespace-pre-wrap [&_pre_code]:break-words [&_pre_code]:[overflow-wrap:anywhere]
                [&_table]:border-collapse
                [&_table]:block [&_table]:overflow-x-auto [&_table]:max-w-full
                [&_th]:border [&_th]:border-border [&_th]:bg-muted
                [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_th]:whitespace-nowrap
                [&_td]:border [&_td]:border-border [&_td]:px-2 [&_td]:py-1 [&_td]:align-top
                [&_tr:nth-child(even)]:bg-muted/40
                [&_strong]:font-semibold [&_a]:underline
                ${readable ? `
                    [&_p]:my-2 [&_p]:text-base [&_p]:leading-relaxed
                    [&_ul]:my-2 [&_ol]:my-2 [&_li]:my-0.5 [&_li]:text-base [&_li]:leading-relaxed
                    [&_h1]:text-2xl [&_h2]:text-xl [&_h3]:text-lg [&_h1]:my-3 [&_h2]:my-3 [&_h3]:my-2
                    [&_blockquote]:my-2 [&_blockquote]:text-base [&_blockquote]:leading-relaxed
                    [&_pre]:my-3 [&_pre]:text-sm [&_pre]:leading-relaxed
                    [&_pre_code]:text-sm
                    [&_code]:text-[1em] [&_code]:font-medium
                    [&_code]:before:content-none [&_code]:after:content-none
                    [&_:not(pre)>code]:rounded [&_:not(pre)>code]:bg-background/70 [&_:not(pre)>code]:px-1 [&_:not(pre)>code]:py-0.5
                    [&_table]:my-3 [&_table]:text-sm` : `
                    [&_p]:my-1 [&_ul]:my-1 [&_ol]:my-1 [&_li]:my-0
                    [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_h1]:my-2 [&_h2]:my-2 [&_h3]:my-1
                    [&_blockquote]:my-1
                    [&_pre]:my-2
                    [&_table]:my-2 [&_table]:text-xs`}
            `}
            data-testid="chat-markdown"
            dangerouslySetInnerHTML={{ __html: renderMarkdownSafe(content) }}
        />
    );
}
