"use client";

import React, { useId, useState } from "react";

type ModelTaskCheckProps = { provider: string; model: string };
type PracticeTask = "quote" | "seating";
type PracticeStep = { prompt: string; expected: string };
type PracticeExample = { steps: PracticeStep[] };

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
  const example = PRACTICE_EXAMPLES[practiceTask];
  const target = [provider || "Not provided", model || "Not provided"].join(
    " / ",
  );

  return (
    <details className="group rounded-lg border border-slate-200 bg-white text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100">
      <summary className="cursor-pointer px-4 py-3 font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-600 dark:focus-visible:outline-teal-400">
        Try a task before delegating
      </summary>
      <div className="space-y-3 border-t border-slate-200 px-4 pb-4 pt-3 text-xs leading-5 text-slate-700 dark:border-slate-700 dark:text-slate-300">
        <p>
          Opening this guide uses no credits. Chat may incur charges. After
          setup, open a fresh Chat, send one prompt at a time with external
          actions off, and verify the actual provider/model on every reply.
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
            onChange={(event) =>
              setPracticeTask(event.target.value as PracticeTask)
            }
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
              <p className="select-text text-slate-900 dark:text-slate-100">
                {index + 1}. {step.prompt}
              </p>
              <p className="select-text text-slate-600 dark:text-slate-400">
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
