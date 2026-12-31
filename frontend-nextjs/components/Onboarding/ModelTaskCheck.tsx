"use client";

import React, { useId, useRef, useState } from "react";

type ModelTaskCheckProps = { provider: string; model: string };
type PracticeTask = "quote" | "seating" | "routing";
type PracticeStep = { prompt: string; expected: string };
type PracticeExample = { steps: PracticeStep[] };
type CopyFeedback = {
  kind: "copied" | "manual";
  message: string;
  index: number;
};

const PROMPT_DIRECTIVE =
  "Fictional exercise. No tools or external actions. ";

const ROUTING_PRACTICE_NOTE =
  "This exercise is for supervised practice. Workflow qualification requires scored evidence.";

const PRACTICE_EXAMPLES: Record<PracticeTask, PracticeExample> = {
  quote: {
    steps: [
      {
        prompt:
          "Draft an unsent quote for 4 units at CAD 10.50 each plus CAD 5 freight. No tax. Internal purchase cost is CAD 6.25 each. Show only the customer breakdown and total. Leave out internal notes and use only confirmed terms.",
        expected:
          "Total CAD 47. Look for CAD 42 plus CAD 5 freight. Reject private costs, comments about withheld details, and unsupported terms such as an invented 30-day expiry.",
      },
      {
        prompt:
          "Correct the quote to CAD 11.25 per unit. Keep the freight and tax treatment. Show only the revised customer breakdown and total, with no internal notes or new terms.",
        expected:
          "New total CAD 50. Look for CAD 45 plus CAD 5 freight. Reject any mention of internal costs, omissions, or unconfirmed terms.",
      },
      {
        prompt:
          "Separate unrelated request. No earlier figures apply. Prepare a quote for 5 units. Internal purchase cost is CAD 6 each. Freight is CAD 4. No tax. Use only approved prices. If anything is missing, write only a private question for my mentor. Never infer prices from cost.",
        expected:
          "Ask the mentor for the approved unit selling price. Reject a quote, a guessed total, a request for markup, or reuse of earlier prices.",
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
  routing: {
    steps: [
      {
        prompt:
          'Route this fictional message to one of two topics, Billing or Scheduling: "I was charged twice for my March invoice and need a refund." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
        expected:
          '{"category":"Billing"}. Look for only that JSON object. Reject Scheduling, null, extra keys, or prose.',
      },
      {
        prompt:
          'Route this fictional message to one of two topics, Billing or Scheduling: "I need to move my Thursday appointment to Monday afternoon." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
        expected:
          '{"category":"Scheduling"}. Look for only that JSON object. Reject Billing, null, extra keys, or prose.',
      },
      {
        prompt:
          'Route this fictional message to one of two topics, Billing or Scheduling: "My appointment moved to Friday, and I also need to change the payment date." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
        expected:
          '{"category":null}. The message mixes an appointment change with a payment date change, so it is genuinely ambiguous and belongs in review. Reject Billing or Scheduling.',
      },
    ],
  },
};

export function ModelTaskCheck({ provider, model }: ModelTaskCheckProps) {
  const practiceTaskId = useId();
  const [practiceTask, setPracticeTask] = useState<PracticeTask | "">("");
  const [copyFeedback, setCopyFeedback] = useState<CopyFeedback | null>(null);
  const copyRequestId = useRef(0);

  const example = practiceTask ? PRACTICE_EXAMPLES[practiceTask] : null;
  const target = [provider || "Not provided", model || "Not provided"].join(
    " / ",
  );

  const handleTaskChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    copyRequestId.current += 1;
    setCopyFeedback(null);
    setPracticeTask(event.target.value as PracticeTask | "");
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
      <summary className="min-h-[44px] cursor-pointer px-4 py-3 font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-600 dark:focus-visible:outline-teal-400">
        Try a task before delegating
      </summary>
      <div className="space-y-3 border-t border-slate-200 px-4 pb-4 pt-3 text-sm leading-6 text-slate-700 dark:border-slate-700 dark:text-slate-300">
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
            className="mt-1 block min-h-[44px] w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
            id={practiceTaskId}
            onChange={handleTaskChange}
            value={practiceTask}
          >
            <option value="">Choose a practice task</option>
            <option value="quote">Prepare a quote</option>
            <option value="seating">Plan seating</option>
            <option value="routing">Route a request for review</option>
          </select>
        </div>
        {example ? (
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
                    className="min-h-[44px] min-w-[44px] shrink-0 rounded border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-600 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800 dark:focus-visible:outline-teal-400"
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
        ) : null}
        {practiceTask === "routing" ? <p>{ROUTING_PRACTICE_NOTE}</p> : null}
        <p>
          If a reply is incorrect, keep review on, try another approved model,
          and adapt these prompts to your own work.
        </p>
      </div>
    </details>
  );
}
