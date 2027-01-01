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

let css = "";
let js = "";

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
