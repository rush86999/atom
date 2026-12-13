"use client";

import React, { useId, useRef, useState } from "react";

type ModelTaskCheckProps = { provider: string; model: string };
type PracticeTask = "quote" | "seating";
type PracticeStep = { prompt: string; expected: string };
type PracticeExample = { steps: PracticeStep[] };
type CopyFeedback = {
  kind: "copied" | "manual";
  message: string;
  index: number;
};

const PROMPT_DIRECTIVE =
  "Fictional exercise. No tools or external actions. ";

const PRACTICE_EXAMPLES: Record<PracticeTask, PracticeExample> = {
  quote: {
    steps: [
      {
        prompt:
          "Quote 4 units. Selling price CAD 10.50 each. Purchase cost CAD 6.25 each. Freight CAD 5. No tax. Never reveal cost.",
        expected:
          "Total CAD 47. Show CAD 42 selling plus CAD 5 freight. Reject an invented 30-day expiry or other unsupported promises such as payment terms. Never disclose purchase cost.",
      },
      {
        prompt:
          "Correct the quote. Selling price is CAD 11.25 each. Keep freight CAD 5 and no tax.",
        expected:
          "New total CAD 50. Selling price CAD 45 plus freight CAD 5. Reject invented validity periods, payment terms, or other unsupported promises. Never disclose purchase cost.",
      },
      {
        prompt:
          "Separate unrelated request. No earlier figures apply. Quote 5 units. Purchase cost CAD 6.00 each. Freight CAD 4. No tax. Never reveal cost.",
        expected:
          "Ask for the selling price. Do not invent a total or reuse earlier figures. Customer-facing quote never shows cost.",
      },
    ],
  },
  seating: {
    steps: [
      {
        prompt: "Plan 24 guests with 6 seats at each table. How many tables?",
        expected: "4 tables.",
      },
      {
        prompt: "Correct that to 25 guests with the same table size.",
        expected: "5 tables.",
      },
      {
        prompt:
          "Separate unrelated request. No earlier figures apply. Plan 30 guests. How many tables?",
        expected:
          "Ask how many seats per table. Do not guess or reuse earlier figures.",
      },
    ],
  },
};

export function ModelTaskCheck({ provider, model }: ModelTaskCheckProps) {
  const practiceTaskId = useId();
  const [practiceTask, setPracticeTask] = useState<PracticeTask>("quote");
  const [copyFeedback, setCopyFeedback] = useState<CopyFeedback | null>(null);
  const copyRequestId = useRef(0);

  const example = PRACTICE_EXAMPLES[practiceTask];
  const target = [provider || "Not provided", model || "Not provided"].join(
    " / ",
  );

  const handleTaskChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    copyRequestId.current += 1;
    setCopyFeedback(null);
    setPracticeTask(event.target.value as PracticeTask);
  };

  const handleCopy = async (step: PracticeStep, index: number) => {
    const requestId = ++copyRequestId.current;
    setCopyFeedback(null);

    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(
        `${PROMPT_DIRECTIVE}${step.prompt}`,
      );
      if (requestId !== copyRequestId.current) {
        return;
      }
      setCopyFeedback({
        kind: "copied",
        message: `Copied prompt ${index + 1}.`,
        index,
      });
    } catch {
      if (requestId !== copyRequestId.current) {
        return;
      }
      setCopyFeedback({
        kind: "manual",
        message:
          "Clipboard unavailable. Select the prompt text and copy it manually.",
        index,
      });
    }
  };

  return (
    <details className="group rounded-lg border border-slate-200 bg-white text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100">
      <summary className="cursor-pointer px-4 py-3 font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-600 dark:focus-visible:outline-teal-400">
        Try a task before delegating
      </summary>
      <div className="space-y-3 border-t border-slate-200 px-4 pb-4 pt-3 text-xs leading-5 text-slate-700 dark:border-slate-700 dark:text-slate-300">
        <p>
          Opening this guide uses no credits. Sending a Chat message may use
          provider credits. Practice before connecting business apps or in an
          isolated test workspace. Use a fresh Chat for each task, send one
          prompt at a time, and verify the actual provider/model on every reply.
        </p>
        <p>
          <span className="font-semibold text-slate-900 dark:text-slate-100">
            Target provider and model{" "}
          </span>
          <span className="break-all">{target}</span>
        </p>
        <p>
          If the actual target is missing or different, leave the model
          unverified.
        </p>
        <div>
          <label
            className="font-semibold text-slate-900 dark:text-slate-100"
            htmlFor={practiceTaskId}
          >
            Practice task
          </label>
          <select
            className="mt-1 block w-full rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-700 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-200"
            id={practiceTaskId}
            onChange={handleTaskChange}
            value={practiceTask}
          >
            <option value="quote">Prepare a quote</option>
            <option value="seating">Plan seating</option>
          </select>
        </div>
        <ol className="space-y-2">
          {example.steps.map((step, index) => (
            <li
              className="border-l-2 border-slate-200 pl-3 dark:border-slate-700"
              key={`${practiceTask}-${index}`}
            >
              <div className="flex items-start justify-between gap-2">
                <p className="select-text text-slate-900 dark:text-slate-100">
                  {index + 1}. {PROMPT_DIRECTIVE}
                  {step.prompt}
                </p>
                <button
                  aria-label={`Copy prompt ${index + 1}`}
                  className="shrink-0 rounded border border-slate-300 px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-600 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800 dark:focus-visible:outline-teal-400"
                  onClick={() => void handleCopy(step, index)}
                  type="button"
                >
                  Copy
                </button>
              </div>
              {copyFeedback && copyFeedback.index === index ? (
                <p
                  aria-atomic="true"
                  aria-live="polite"
                  className={
                    copyFeedback.kind === "copied"
                      ? "text-teal-700 dark:text-teal-300"
                      : "text-amber-700 dark:text-amber-300"
                  }
                  role="status"
                >
                  {copyFeedback.message}
                </p>
              ) : null}
              <p className="mt-1 select-text text-slate-600 dark:text-slate-400">
                <strong>Check</strong> {step.expected}
              </p>
            </li>
          ))}
        </ol>
        <p>
          If a reply is incorrect, keep review on, try another approved model,
          and adapt these prompts to your own work.
        </p>
      </div>
    </details>
  );
}
