/**
 * ChatMarkdown — the canvas side-panel's research-reply renderer.
 *
 * Agent research replies are GFM markdown (spec comparison tables,
 * headings, lists). This pins: proper <table> rendering (the raw
 * pipe-text problem this component exists to fix), heading/list
 * conversion, and sanitization (scripts stripped — lib/sanitize
 * contract).
 */
import React from "react";
import { render, screen } from "@testing-library/react";
import ChatMarkdown from "@/components/canvas/ChatMarkdown";

const COMPARISON_REPLY = [
    "Web research done — draft untouched.",
    "",
    "| Spec | Hydmech DM-10 | Linmac WG-350DSAV |",
    "|---|---|---|",
    "| Round @ 90° | 254 mm | **270 mm** |",
    "| Operation | Manual | Semi-auto |",
].join("\n");

describe("ChatMarkdown", () => {
    it("renders a GFM comparison table as a real table, not pipe text", () => {
        const { container } = render(<ChatMarkdown content={COMPARISON_REPLY} />);
        const table = container.querySelector("table");
        expect(table).not.toBeNull();
        // header cells for both machines
        expect(screen.getByText("Hydmech DM-10")).toBeInTheDocument();
        expect(screen.getByText("Linmac WG-350DSAV")).toBeInTheDocument();
        // bold spec value converted, not literal asterisks
        const strong = container.querySelector("strong");
        expect(strong?.textContent).toBe("270 mm");
        expect(container.textContent).not.toContain("|---");
    });

    it("renders headings and keeps the sanitized-markdown contract", () => {
        const { container } = render(<ChatMarkdown
            content={"## Findings\n\n- 10\" round capacity\n\n<script>alert(1)</script>"}
        />);
        expect(container.querySelector("h2")?.textContent).toBe("Findings");
        expect(container.querySelector("li")?.textContent).toContain("10\" round capacity");
        expect(container.querySelector("script")).toBeNull();
    });

    it("exposes a testid hook for UI tests", () => {
        render(<ChatMarkdown content="plain" />);
        expect(screen.getByTestId("chat-markdown")).toBeInTheDocument();
    });

    it("wraps long links within a width-constrained markdown container", () => {
        const url = "https://example.com/" + "a".repeat(180);
        const { container } = render(<ChatMarkdown content={`[${url}](${url})`} />);
        const root = screen.getByTestId("chat-markdown");
        expect(root.className).toContain("min-w-0");
        expect(root.className).toContain("max-w-full");
        expect(root.className).toContain("[&_a]:break-words");
        expect(root.className).toContain("[&_a]:[overflow-wrap:anywhere]");
        expect(container.querySelector("a")?.textContent).toBe(url);
    });

    it("wraps fenced code while preserving indentation and raw content", () => {
        const code = [
            "    const indented = 1;",
            "const raw = '<div>  untouched  </div>' + '" + "x".repeat(160) + "';",
        ].join("\n");
        const { container } = render(<ChatMarkdown content={"```ts\n" + code + "\n```"} />);
        const pre = container.querySelector("pre");
        expect(pre).not.toBeNull();
        expect(pre?.textContent).toContain(code);
        const root = screen.getByTestId("chat-markdown");
        expect(root.className).toContain("[&_pre]:max-w-full");
        expect(root.className).toContain("[&_pre]:whitespace-pre-wrap");
        expect(root.className).toContain("[&_pre]:break-words");
        expect(root.className).toContain("[&_pre]:[overflow-wrap:anywhere]");
        expect(root.className).toContain("[&_pre_code]:whitespace-pre-wrap");
    });

    it("keeps wide tables locally scrollable without removing desktop max width", () => {
        const { container } = render(<ChatMarkdown content={COMPARISON_REPLY} />);
        const root = screen.getByTestId("chat-markdown");
        expect(root.className).toContain("max-w-full");
        expect(root.className).toContain("[&_table]:block");
        expect(root.className).toContain("[&_table]:overflow-x-auto");
        expect(root.className).toContain("[&_table]:max-w-full");
        expect(container.querySelector("table")).not.toBeNull();
    });

    it("keeps compact typography by default for canvas and reasoning surfaces", () => {
        render(<ChatMarkdown content="default" />);
        const root = screen.getByTestId("chat-markdown");
        expect(root.className).toContain("prose prose-sm");
        expect(root.className).toContain("[&_table]:text-xs");
        expect(root.className).not.toContain("prose-base");
        expect(root.className).not.toContain("[&_p]:text-base");
        expect(root.className).not.toContain("[&_code]:text-[1em]");
        expect(root.className).not.toContain("[&_code]:before:content-none");
    });

    it("opts into readable conversation typography without losing wrapping or dark mode", () => {
        render(<ChatMarkdown content={"Use `npm test`\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```ts\nconst x = 1;\n```\n\n# Title\n\n## Section\n\n### Detail"} readable />);
        const root = screen.getByTestId("chat-markdown");
        expect(root.className).toContain("prose prose-base");
        expect(root.className).toContain("dark:prose-invert");
        // 1rem body with a comfortable line height
        expect(root.className).toContain("[&_p]:text-base");
        expect(root.className).toContain("[&_p]:leading-relaxed");
        expect(root.className).toContain("[&_li]:text-base");
        // inline code is 1em and no longer decorated by prose backticks
        expect(root.className).toContain("[&_code]:text-[1em]");
        expect(root.className).toContain("[&_code]:before:content-none");
        expect(root.className).toContain("[&_code]:after:content-none");
        // tables and fenced code stay at least 0.875rem
        expect(root.className).toContain("[&_table]:text-sm");
        expect(root.className).toContain("[&_pre]:text-sm");
        expect(root.className).toContain("[&_pre_code]:text-sm");
        // headings keep a descending hierarchy
        expect(root.className).toContain("[&_h1]:text-2xl");
        expect(root.className).toContain("[&_h2]:text-xl");
        expect(root.className).toContain("[&_h3]:text-lg");
        // mobile wrapping and scrollable tables are preserved
        expect(root.className).toContain("[&_p]:break-words");
        expect(root.className).toContain("[&_p]:[overflow-wrap:anywhere]");
        expect(root.className).toContain("[&_pre]:whitespace-pre-wrap");
        expect(root.className).toContain("[&_pre_code]:whitespace-pre-wrap");
        expect(root.className).toContain("[&_table]:block");
        expect(root.className).toContain("[&_table]:overflow-x-auto");
        expect(root.className).toContain("[&_table]:max-w-full");
        // readable mode does not reintroduce compact sizing
        expect(root.className).not.toContain("prose-sm");
        expect(root.className).not.toContain("[&_table]:text-xs");
        expect(root.className).not.toContain("[&_h2]:text-sm");
    });
});
