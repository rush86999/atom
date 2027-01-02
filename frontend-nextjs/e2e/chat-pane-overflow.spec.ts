import { execFileSync } from "node:child_process";
import * as path from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { build } from "esbuild";

const root = path.resolve(__dirname, "..");
const LONG_HTML =
  ("<p>" + "Inspection, repair, calibration and preventive maintenance. ".repeat(12)).slice(0, 516) + "</p>";
const LONG_URL = "https://example.org/" + "industrialmachineryservices".repeat(12);
const TABLE_COLUMNS = 30;
const VIEWPORTS = [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
] as const;

const fixtureSource = `
import React from "react";
import { createRoot } from "react-dom/client";
import { MessageList } from "./components/chat/MessageList";
import { ToastProvider } from "./components/ui/use-toast";

const url = ${JSON.stringify(LONG_URL)};
const html = ${JSON.stringify(LONG_HTML)};
const columns = Array.from({ length: ${TABLE_COLUMNS} }, (_, i) => "Column " + (i + 1));
const table = [
  "| " + columns.join(" | ") + " |",
  "| " + columns.map(() => "---").join(" | ") + " |",
  "| " + columns.map((_, i) => "Value " + (i + 1) + " maintenance service").join(" | ") + " |",
].join("\\n");
const tick = String.fromCharCode(96);
const fence = tick.repeat(3);
const text = [
  "**Original**",
  "",
  "Our technicians help maintain industrial machinery.",
  "",
  "Run " + tick + "npm run check" + tick + " before approving the edit.",
  "",
  "**Proposed**",
  "",
  fence + "html",
  html,
  fence,
  "",
  "[Source](" + url + ")",
  "",
  url,
  "",
  table,
].join("\\n");
const messages = [
  { id: "u", type: "user", content: "Read " + url + " and suggest an edit.", timestamp: new Date() },
  { id: "a", type: "assistant", content: text, timestamp: new Date() },
];
const streamId = "stream";
const streamingContent = new Map([[streamId, text]]);
createRoot(document.getElementById("root")!).render(
  <ToastProvider>
    <div style={{ display: "flex", flexDirection: "column", width: "min(100%, 460px)", height: "100vh" }}>
      <MessageList
        {...({
          messages,
          currentStreamId: streamId,
          streamingContent,
          isProcessing: false,
          statusMessage: "",
          messagesEndRef: React.createRef(),
          handleActionClick: () => {},
          handleFeedback: async () => {},
        } as any)}
      />
    </div>
  </ToastProvider>
);
`;

const composerFixtureSource = `
import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import { ChatInput } from "./components/chat/ChatInput";

function ComposerFixture() {
  const [input, setInput] = useState("");
  const [pendingImages, setPendingImages] = useState([]);
  const [activeAttachments, setActiveAttachments] = useState([]);
  return (
    <div style={{ display: "flex", flexDirection: "column", width: "100%", height: "100vh", overflow: "hidden" }}>
      <div style={{ display: "flex", flex: 1, minHeight: 0, overflow: "hidden" }}>
        <div
          data-testid="chat-history-pane"
          style={{ width: "15%", minWidth: 180, maxWidth: 280, flexShrink: 0, overflow: "hidden", borderRight: "1px solid #e5e7eb" }}
        >
          <div style={{ padding: 12, fontSize: 12 }}>Chat history</div>
        </div>
        <div
          data-testid="chat-pane"
          style={{ display: "flex", flex: 1, minWidth: 0, minHeight: 0, flexDirection: "column", justifyContent: "flex-end", paddingLeft: 16, paddingRight: 16 }}
        >
          <ChatInput
            input={input}
            setInput={setInput}
            isProcessing={false}
            isUploading={false}
            activeAttachments={activeAttachments}
            setActiveAttachments={setActiveAttachments}
            handleSend={async () => {}}
            pendingImages={pendingImages}
            setPendingImages={setPendingImages}
            handleStop={() => {}}
            setIsVoiceModeOpen={() => {}}
            uploadFile={async () => null}
            toast={() => {}}
            messagesCount={1}
          />
        </div>
        <div
          data-testid="agent-workspace-pane"
          style={{ width: "45%", minWidth: 300, flexShrink: 0, borderLeft: "1px solid #e5e7eb" }}
        >
          <div style={{ padding: 12, fontSize: 12 }}>Workspace</div>
        </div>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<ComposerFixture />);
`;

let css = "";
let js = "";
let composerCss = "";
let composerJs = "";

async function assertNotClippedHorizontally(locator: Locator) {
  const clipped = await locator.evaluate((el) => {
    const rect = el.getBoundingClientRect();
    const issues: string[] = [];
    for (let node = el.parentElement; node; node = node.parentElement) {
      const overflowX = getComputedStyle(node).overflowX;
      if (!/(auto|scroll|hidden|clip)/.test(overflowX)) continue;
      const parentRect = node.getBoundingClientRect();
      if (rect.left < parentRect.left - 1 || rect.right > parentRect.right + 1) {
        issues.push(
          `${node.tagName}: [${rect.left.toFixed(1)}, ${rect.right.toFixed(1)}] outside [${parentRect.left.toFixed(1)}, ${parentRect.right.toFixed(1)}]`,
        );
      }
    }
    return issues;
  });
  expect(clipped).toEqual([]);
}

async function assertComposerFits(locator: Locator, mode: "collapsed" | "expanded") {
  const metrics = await locator.evaluate((element) => {
    const composer = element as HTMLElement;
    const row = composer.querySelector(".chat-composer-row") as HTMLElement;
    const textarea = composer.querySelector("textarea") as HTMLTextAreaElement;
    const rect = (node: Element) => {
      const r = node.getBoundingClientRect();
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height };
    };
    return {
      expanded: row.classList.contains("chat-composer-row-expanded"),
      composer: rect(composer),
      composerClientWidth: composer.clientWidth,
      composerScrollWidth: composer.scrollWidth,
      row: rect(row),
      rowClientWidth: row.clientWidth,
      rowScrollWidth: row.scrollWidth,
      textarea: { ...rect(textarea), label: "Message" },
      buttons: Array.from(row.querySelectorAll("button")).map((button) => ({
        ...rect(button),
        label: button.getAttribute("aria-label") ?? button.textContent ?? "button",
      })),
    };
  });

  expect(metrics.expanded).toBe(mode === "expanded");
  expect(metrics.buttons).toHaveLength(5);
  expect(metrics.composerScrollWidth).toBeLessThanOrEqual(metrics.composerClientWidth + 1);
  expect(metrics.rowScrollWidth).toBeLessThanOrEqual(metrics.rowClientWidth + 1);

  for (const item of [metrics.row, metrics.textarea, ...metrics.buttons]) {
    expect(item.left).toBeGreaterThanOrEqual(metrics.composer.left - 1);
    expect(item.right).toBeLessThanOrEqual(metrics.composer.right + 1);
  }
  for (const item of [metrics.textarea, ...metrics.buttons]) {
    expect(item.left).toBeGreaterThanOrEqual(metrics.row.left - 1);
    expect(item.right).toBeLessThanOrEqual(metrics.row.right + 1);
  }
  for (const button of metrics.buttons) {
    expect(button.label).toBeTruthy();
    expect(button.width).toBeGreaterThanOrEqual(44 - 0.5);
    expect(button.height).toBeGreaterThanOrEqual(44 - 0.5);
  }

  const controls = [metrics.textarea, ...metrics.buttons];
  for (let i = 0; i < controls.length; i++) {
    for (let j = i + 1; j < controls.length; j++) {
      const a = controls[i];
      const b = controls[j];
      const overlaps =
        a.left < b.right - 1 &&
        a.right > b.left + 1 &&
        a.top < b.bottom - 1 &&
        a.bottom > b.top + 1;
      if (overlaps) {
        throw new Error(`${a.label} overlaps ${b.label}`);
      }
    }
  }
}

async function scrollPaneTo(locator: Locator) {
  await locator.evaluate((el) => {
    const pane = el.closest('[data-radix-scroll-area-viewport]') as HTMLElement | null;
    if (!pane) throw new Error("Missing Radix scroll viewport");
    const rect = el.getBoundingClientRect();
    const paneRect = pane.getBoundingClientRect();
    pane.scrollTop += rect.top - paneRect.top - (paneRect.height - rect.height) / 2;
  });
}

const EXPECTED_MARKDOWN_FONT_SIZES = {
  paragraph: "16px",
  inlineCode: "16px",
  tableCell: "14px",
  fencedCode: "14px",
};

async function readMarkdownFontSizes(markdown: Locator) {
  return markdown.evaluate((root) => {
    const inlineCode = root.querySelector("p code");
    const paragraph = inlineCode?.closest("p") ?? null;
    const tableCell = root.querySelector("table td");
    const fencedCode = root.querySelector("pre code");
    if (!inlineCode || !paragraph || !tableCell || !fencedCode) {
      throw new Error(
        `Missing markdown elements: ${[
          !paragraph && "paragraph",
          !inlineCode && "inline code",
          !tableCell && "table cell",
          !fencedCode && "fenced code",
        ]
          .filter(Boolean)
          .join(", ")}`,
      );
    }
    return {
      paragraph: getComputedStyle(paragraph).fontSize,
      inlineCode: getComputedStyle(inlineCode).fontSize,
      tableCell: getComputedStyle(tableCell).fontSize,
      fencedCode: getComputedStyle(fencedCode).fontSize,
    };
  });
}

async function loadFixture(page: Page, theme: "dark" | "light", viewport: { width: number; height: number }) {
  await page.setViewportSize(viewport);
  await page.setContent(
    `<!doctype html><html class="${theme}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><div id="root"></div></body></html>`,
  );
  await page.addStyleTag({ content: css });
  await page.addScriptTag({ content: js });
}

async function loadComposerFixture(page: Page, viewport: { width: number; height: number }) {
  await page.setViewportSize(viewport);
  await page.setContent(
    `<!doctype html><html class="light"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><div id="root"></div></body></html>`,
  );
  await page.addStyleTag({ content: composerCss });
  await page.addScriptTag({ content: composerJs });
}

test.describe("chat pane markdown overflow", () => {
  test.beforeAll(async () => {
    css = execFileSync(
      process.execPath,
      [
        require.resolve("tailwindcss/lib/cli.js"),
        "-i",
        "styles/globals.css",
        "--content",
        "./components/{GlobalChat/ChatMessage,chat/MessageList,canvas/ChatMarkdown,ui/*}.tsx",
      ],
      { cwd: root, encoding: "utf8", maxBuffer: 10 * 1024 * 1024 },
    );

    const result = await build({
      stdin: {
        contents: fixtureSource,
        loader: "tsx",
        resolveDir: root,
      },
      bundle: true,
      write: false,
      platform: "browser",
      format: "iife",
      define: {
        "process.env": "{}",
        "process.env.NODE_ENV": '"production"',
        "process.env.NEXT_PUBLIC_API_URL": '""',
      },
      logLevel: "error",
    });
    js = result.outputFiles?.[0]?.text ?? "";
    if (!js) throw new Error("esbuild produced no JavaScript output");
  });

  for (const theme of ["dark", "light"] as const) {
    for (const viewportSize of VIEWPORTS) {
      test(`${theme} at ${viewportSize.width}px keeps overflow contained and scrollable`, async ({ page }) => {
        await loadFixture(page, theme, viewportSize);

        const pane = page.locator('[data-radix-scroll-area-viewport]');
        const markdowns = page.getByTestId("chat-markdown");
        await expect(markdowns).toHaveCount(2);
        const savedMarkdown = page.locator('[data-testid="assistant-message"] [data-testid="chat-markdown"]');
        const streamingMarkdown = markdowns.nth(1);
        const pre = savedMarkdown.locator("pre");
        const link = savedMarkdown.getByRole("link", { name: "Source", exact: true });
        const table = savedMarkdown.locator("table");

        await expect(pane).toBeVisible();
        await expect(savedMarkdown).toBeVisible();
        await expect(streamingMarkdown).toBeVisible();
        await expect(pre).toBeVisible();
        await expect(table).toBeVisible();

        const fontSizes = {
          saved: await readMarkdownFontSizes(savedMarkdown),
          streaming: await readMarkdownFontSizes(streamingMarkdown),
        };
        expect(fontSizes).toEqual({
          saved: EXPECTED_MARKDOWN_FONT_SIZES,
          streaming: EXPECTED_MARKDOWN_FONT_SIZES,
        });

        const paneMetrics = await pane.evaluate((el) => {
          const rect = el.getBoundingClientRect();
          return {
            clientWidth: el.clientWidth,
            scrollWidth: el.scrollWidth,
            width: rect.width,
            height: rect.height,
          };
        });
        expect(paneMetrics.width).toBeGreaterThan(0);
        expect(paneMetrics.height).toBeGreaterThan(0);
        expect(paneMetrics.clientWidth).toBeGreaterThan(0);
        expect(paneMetrics.clientWidth).toBeLessThanOrEqual(Math.min(viewportSize.width, 460));
        expect(paneMetrics.scrollWidth).toBeLessThanOrEqual(paneMetrics.clientWidth + 1);

        const preMetrics = await pre.evaluate((el) => {
          const rect = el.getBoundingClientRect();
          return {
            text: el.textContent ?? "",
            width: rect.width,
            height: rect.height,
            clientWidth: el.clientWidth,
            scrollWidth: el.scrollWidth,
          };
        });
        expect(preMetrics.text).toContain(LONG_HTML);
        expect(preMetrics.width).toBeGreaterThan(0);
        expect(preMetrics.height).toBeGreaterThan(0);
        expect(preMetrics.clientWidth).toBeGreaterThan(0);
        expect(preMetrics.scrollWidth).toBeLessThanOrEqual(preMetrics.clientWidth + 1);
        await assertNotClippedHorizontally(pre);

        await expect(link).toHaveAttribute("href", LONG_URL);
        await scrollPaneTo(link);
        await expect(link).toBeVisible();
        const linkMetrics = await link.evaluate((el) => {
          const rect = el.getBoundingClientRect();
          const paneRect = el.closest('[data-radix-scroll-area-viewport]')!.getBoundingClientRect();
          return {
            width: rect.width,
            height: rect.height,
            left: rect.left,
            right: rect.right,
            top: rect.top,
            bottom: rect.bottom,
            paneLeft: paneRect.left,
            paneRight: paneRect.right,
            paneTop: paneRect.top,
            paneBottom: paneRect.bottom,
          };
        });
        expect(linkMetrics.width).toBeGreaterThan(0);
        expect(linkMetrics.height).toBeGreaterThan(0);
        expect(linkMetrics.left).toBeGreaterThanOrEqual(linkMetrics.paneLeft - 1);
        expect(linkMetrics.right).toBeLessThanOrEqual(linkMetrics.paneRight + 1);
        expect(linkMetrics.top).toBeGreaterThanOrEqual(linkMetrics.paneTop - 1);
        expect(linkMetrics.bottom).toBeLessThanOrEqual(linkMetrics.paneBottom + 1);
        await assertNotClippedHorizontally(link);

        await scrollPaneTo(table);
        await expect(table).toBeVisible();
        const tableMetrics = await table.evaluate((el) => {
          const rect = el.getBoundingClientRect();
          return {
            clientWidth: el.clientWidth,
            scrollWidth: el.scrollWidth,
            width: rect.width,
            height: rect.height,
            overflowX: getComputedStyle(el).overflowX,
          };
        });
        expect(tableMetrics.width).toBeGreaterThan(0);
        expect(tableMetrics.height).toBeGreaterThan(0);
        expect(tableMetrics.clientWidth).toBeGreaterThan(0);
        expect(tableMetrics.scrollWidth).toBeGreaterThan(tableMetrics.clientWidth);
        expect(["auto", "scroll"]).toContain(tableMetrics.overflowX);
        await assertNotClippedHorizontally(table);

        const paneScrollLeft = await pane.evaluate((el) => el.scrollLeft);
        const tableScroll = await table.evaluate((el) => {
          el.scrollLeft = 0;
          const start = el.scrollLeft;
          const max = el.scrollWidth - el.clientWidth;
          el.scrollLeft = Math.min(160, max);
          return { start, left: el.scrollLeft, max };
        });
        expect(tableScroll.max).toBeGreaterThan(0);
        expect(tableScroll.start).toBe(0);
        expect(tableScroll.left).toBeGreaterThan(0);
        expect(tableScroll.left).toBeLessThanOrEqual(tableScroll.max);
        expect(await pane.evaluate((el) => el.scrollLeft)).toBe(paneScrollLeft);
      });
    }
  }
});

test.describe("chat composer with both panels open at 820px", () => {
  test.beforeAll(async () => {
    composerCss = execFileSync(
      process.execPath,
      [
        require.resolve("tailwindcss/lib/cli.js"),
        "-i",
        "styles/globals.css",
        "--content",
        "./components/{GlobalChat/ChatMessage,chat/MessageList,chat/ChatInput,canvas/ChatMarkdown,ui/*}.tsx",
      ],
      { cwd: root, encoding: "utf8", maxBuffer: 10 * 1024 * 1024 },
    );

    const result = await build({
      stdin: {
        contents: composerFixtureSource,
        loader: "tsx",
        resolveDir: root,
      },
      bundle: true,
      write: false,
      platform: "browser",
      format: "iife",
      alias: {
        "@": root,
      },
      define: {
        "process.env": "{}",
        "process.env.NODE_ENV": '"production"',
        "process.env.NEXT_PUBLIC_API_URL": '""',
      },
      logLevel: "error",
    });
    composerJs = result.outputFiles?.[0]?.text ?? "";
    if (!composerJs) throw new Error("esbuild produced no JavaScript output for the composer fixture");
  });

  test("wraps 44px controls in collapsed and expanded modes, keeps the draft and focus, and exposes accessible Send", async ({ page }) => {
    await loadComposerFixture(page, { width: 820, height: 900 });

    const composer = page.locator(".chat-composer");
    const textarea = page.getByRole("textbox", { name: "Message" });
    const send = page.getByRole("button", { name: "Send message" });

    await expect(page.getByTestId("chat-history-pane")).toBeVisible();
    await expect(page.getByTestId("agent-workspace-pane")).toBeVisible();
    await expect(composer).toBeVisible();
    await expect(textarea).toBeVisible();

    // Both side panels leave the composer narrower than the 236px required by
    // five 44px controls plus four 4px gaps on one line.
    const rowWidth = await page
      .locator(".chat-composer-row")
      .evaluate((el) => el.getBoundingClientRect().width);
    expect(rowWidth).toBeGreaterThan(0);
    expect(rowWidth).toBeLessThan(236);

    const draft = "Keep this draft through expand and collapse";
    await textarea.fill(draft);
    await expect(textarea).toBeFocused();
    await expect(send).toBeVisible();
    await expect(send).toBeEnabled();
    await assertComposerFits(composer, "collapsed");

    await page.getByRole("button", { name: "Expand message input" }).click();
    await expect(page.getByRole("button", { name: "Collapse message input" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    await expect(textarea).toHaveValue(draft);
    await expect(textarea).toBeFocused();
    await expect(send).toBeVisible();
    await expect(send).toBeEnabled();
    await assertComposerFits(composer, "expanded");

    await page.getByRole("button", { name: "Collapse message input" }).click();
    await expect(page.getByRole("button", { name: "Expand message input" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    await expect(textarea).toHaveValue(draft);
    await expect(textarea).toBeFocused();
    await expect(send).toBeVisible();
    await expect(send).toBeEnabled();
    await assertComposerFits(composer, "collapsed");
  });
});
