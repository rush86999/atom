"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  AssignmentReplySourceInput,
  bindAssignmentReplySource,
  listAssignmentReplySources,
  recoverAssignmentReplySource,
} from "@/lib/assignment-api";

type Mailbox = Awaited<ReturnType<typeof listAssignmentReplySources>>[number];

export function AssignmentReplySource({
  runId,
  questionId,
  taskVersion,
  replySourceBound,
  expectedAnswerKind,
  answerExample,
  onBound,
}: {
  runId: string;
  questionId: string;
  taskVersion: number;
  replySourceBound?: boolean;
  expectedAnswerKind?: "text" | "number" | "boolean";
  answerExample?: string;
  onBound?: () => void;
}) {
  const [mailboxes, setMailboxes] = useState<Mailbox[] | null>(null);
  const [connection, setConnection] = useState("");
  const [sender, setSender] = useState("");
  const [kind, setKind] = useState(expectedAnswerKind || "text");
  const [deadline, setDeadline] = useState("");
  const [pending, setPending] = useState<AssignmentReplySourceInput | null>(null);
  const [result, setResult] = useState<{ correlation_token: string; expires_at: string; answer_kind: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function loadMailboxes() {
    setBusy(true);
    setError("");
    try {
      setMailboxes(await listAssignmentReplySources());
    } catch {
      setError("Could not load enrolled mailboxes. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function save(input: AssignmentReplySourceInput) {
    setPending(input);
    setBusy(true);
    setError("");
    try {
      const saved = await bindAssignmentReplySource(runId, questionId, input);
      setResult({ ...saved, answer_kind: input.answer_kind });
      onBound?.();
    } catch {
      setError("Reply setup could not be confirmed. Retry the same setup or reload the assignment.");
    } finally {
      setBusy(false);
    }
  }

  async function recover() {
    setBusy(true);
    setError("");
    try {
      setResult(await recoverAssignmentReplySource(runId, questionId));
    } catch {
      setError("The saved reply marker is unavailable. Reload the assignment to check its current wait.");
    } finally {
      setBusy(false);
    }
  }

  const field = "block rounded border px-2 py-1";
  return (
    <div className="mt-2 space-y-2 text-xs">
      {result ? (
        <>
          <p>Ask the sender to include this marker in the reply subject.</p>
          <code className="select-all break-all">[atom-reply:{result.correlation_token}]</code>
          {answerExample ? (
            <p>State business or calendar days explicitly. For example, <code>{answerExample}</code>.</p>
          ) : (
            <p>Start the reply with <code>Answer: </code> followed by the {result.answer_kind} answer.</p>
          )}
          <p>Reply deadline {new Date(result.expires_at).toLocaleString()}</p>
        </>
      ) : pending ? (
        <Button size="sm" variant="outline" type="button" disabled={busy} onClick={() => void save(pending)}>
          Retry reply setup
        </Button>
      ) : replySourceBound ? (
        <Button size="sm" variant="outline" type="button" disabled={busy} onClick={() => void recover()}>
          Recover reply marker
        </Button>
      ) : mailboxes === null ? (
        <Button size="sm" variant="outline" type="button" disabled={busy} onClick={() => void loadMailboxes()}>
          Wait for a mailbox reply
        </Button>
      ) : mailboxes.length === 0 ? (
        <p>Enroll a mailbox for incoming messages in Workflow Event Sources first.</p>
      ) : (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
          event.preventDefault();
          const mailbox = mailboxes.find((item) => item.connection_id === connection);
          const expiry = new Date(deadline);
          if (!mailbox || !sender.trim() || !Number.isFinite(expiry.getTime()) || expiry.getTime() <= Date.now()) {
            setError("Choose an enrolled mailbox, enter the sender, and set a future deadline.");
            return;
          }
          void save({
            connection_id: mailbox.connection_id,
            registration_id: mailbox.registration_id,
            expected_sender: sender.trim(),
            expires_at: expiry.toISOString(),
            expected_task_version: taskVersion,
            answer_kind: kind,
          });
        }}>
          <label>Enrolled mailbox
            <select className={field} required value={connection} onChange={(event) => setConnection(event.target.value)}>
              <option value="">Choose a mailbox</option>
              {mailboxes.map((mailbox) => <option key={mailbox.connection_id} value={mailbox.connection_id}>{mailbox.name}</option>)}
            </select>
          </label>
          <label>Expected sender email
            <input className={field} type="email" required value={sender} onChange={(event) => setSender(event.target.value)} />
          </label>
          <label>Answer type
            <select className={field} value={kind} disabled={Boolean(expectedAnswerKind)} onChange={(event) => setKind(event.target.value as typeof kind)}>
              <option value="text">Text</option>
              <option value="number">Number</option>
              <option value="boolean">True or false</option>
            </select>
          </label>
          <label>Reply deadline
            <input className={field} type="datetime-local" required value={deadline} onChange={(event) => setDeadline(event.target.value)} />
          </label>
          <Button size="sm" type="submit" disabled={busy}>Set up reply</Button>
        </form>
      )}
      {error ? <p role="alert">{error}</p> : null}
    </div>
  );
}
