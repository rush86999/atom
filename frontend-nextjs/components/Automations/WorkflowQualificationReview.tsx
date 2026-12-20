import React, { useEffect, useRef, useState } from "react";

type Props = {
  reasonCode?: string; workflowLabel?: string; stepLabel?: string;
  canDecide: boolean; pending: boolean;
  onDecision: (decision: "recheck" | "stop") => void;
};

const REASON_COPY = new Map<string, string>([
  ["evidence_missing", "Required qualification evidence has not been supplied yet. Add the evidence, then recheck qualification."],
  ["evidence_expired", "The qualification evidence has expired. Refresh the evidence, then recheck qualification."],
  ["model_revoked", "This model's qualification was withdrawn. Choose another qualified model before rechecking."],
  ["model_build_mismatch", "The model build does not match the qualified version. Switch to the qualified build, then recheck qualification."],
  ["route_mismatch", "This route does not match the qualified model path. Correct the routing, then recheck qualification."],
]);

const FALLBACK_COPY = "Atom could not confirm that this workflow's model is qualified. Ask a team lead to review it before rechecking.";
const BUTTON = "min-h-10 rounded-lg px-4 py-2 text-sm font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50";

export function WorkflowQualificationReview({ reasonCode, workflowLabel, stepLabel, canDecide, pending, onDecision }: Props) {
  const [confirmingStop, setConfirmingStop] = useState(false);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const stopRef = useRef<HTMLButtonElement>(null);
  const restoreStopFocus = useRef(false);
  const copy = (reasonCode && REASON_COPY.get(reasonCode)) || FALLBACK_COPY;

  useEffect(() => {
    if (!canDecide) return;
    if (confirmingStop) cancelRef.current?.focus();
    else if (restoreStopFocus.current) {
      restoreStopFocus.current = false;
      stopRef.current?.focus();
    }
  }, [canDecide, confirmingStop]);

  return (
    <section aria-label="Workflow model review" aria-busy={pending} className="rounded-xl border border-slate-200 bg-white p-4 text-slate-900 shadow-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100 sm:p-5">
      <h2 className="text-base font-semibold leading-6">Workflow model review</h2>
      {(workflowLabel || stepLabel) && (
        <dl className="mt-3 grid gap-1 text-sm text-slate-600 dark:text-slate-300">
          {workflowLabel && <div className="flex min-w-0 flex-wrap gap-x-1.5"><dt className="font-medium text-slate-700 dark:text-slate-200">Workflow:</dt><dd className="min-w-0 break-words">{workflowLabel}</dd></div>}
          {stepLabel && <div className="flex min-w-0 flex-wrap gap-x-1.5"><dt className="font-medium text-slate-700 dark:text-slate-200">Step:</dt><dd className="min-w-0 break-words">{stepLabel}</dd></div>}
        </dl>
      )}
      <p className="mt-3 break-words text-sm leading-6 text-slate-700 dark:text-slate-200">{copy}</p>
      <p className="mt-2 text-sm font-medium leading-6 text-slate-900 dark:text-slate-100">The workflow stays paused until Atom verifies model qualification.</p>
      {canDecide ? (
        <div className="mt-4">
          {confirmingStop ? (
            <div role="group" aria-label="Confirm stopping the run" className="flex flex-wrap items-center gap-2 rounded-lg border border-red-200 bg-red-50 p-3 dark:border-red-800 dark:bg-red-950">
              <p className="min-w-0 flex-1 basis-48 text-sm font-medium text-red-900 dark:text-red-100">Stop this run? This cannot be undone.</p>
              <div className="flex flex-wrap gap-2">
                <button ref={cancelRef} type="button" onClick={() => { restoreStopFocus.current = true; setConfirmingStop(false); }} disabled={pending} className={`${BUTTON} border border-slate-300 bg-white text-slate-800 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700`}>Cancel</button>
                <button type="button" onClick={() => { if (pending) return; setConfirmingStop(false); onDecision("stop"); }} disabled={pending} className={`${BUTTON} bg-red-700 text-white hover:bg-red-800`}>Confirm stop</button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => { if (!pending) onDecision("recheck"); }} disabled={pending} className={`${BUTTON} flex-1 basis-40 bg-blue-700 text-white hover:bg-blue-800 sm:flex-none`}>Recheck qualification</button>
              <button ref={stopRef} type="button" onClick={() => { if (!pending) setConfirmingStop(true); }} disabled={pending} className={`${BUTTON} flex-1 basis-40 border border-red-300 bg-white text-red-700 hover:bg-red-50 dark:border-red-700 dark:bg-slate-900 dark:text-red-200 dark:hover:bg-red-950 sm:flex-none`}>Stop run</button>
            </div>
          )}
        </div>
      ) : (
        <p className="mt-4 text-sm leading-6 text-slate-600 dark:text-slate-300">Contact a team lead to review the model qualification for this workflow.</p>
      )}
    </section>
  );
}
