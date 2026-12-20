/**
 * P3.3 — Scheduled workflow UI.
 *
 * Frontend-only surface over the EXISTING backend scheduler endpoints in
 * core/workflow_endpoints.py:
 *   POST   /workflows/{workflow_id}/schedule   body: schedule_config
 *   GET    /scheduler/jobs
 *   DELETE /workflows/{workflow_id}/schedule/{job_id}
 *
 * schedule_config shape (per backend docstring):
 *   { trigger_type: 'cron'|'interval'|'date',
 *     trigger_config: { ... },
 *     input_data?: {...} }
 *
 * Interval trigger_config: { minutes: N } (also accepts seconds/hours/days).
 * Cron trigger_config: { cron_expr: "* * * * *" } OR APScheduler-style fields.
 */
import React, { useEffect, useRef, useState } from "react";
import Head from "next/head";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/use-toast";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";
// core/workflow_endpoints.py is mounted at /api/v1/workflows; the schedule
// endpoints live under that prefix (`/api/v1/workflows/scheduler/jobs`,
// `/api/v1/workflows/workflows/{id}/schedule`). Calling `${API_BASE}/scheduler/jobs`
// skipped both prefixes and 404'd, so the page always showed an empty queue
// and every "Schedule" submission failed.
const WORKFLOW_API = `${API_BASE}/api/v1/workflows`;

type TriggerType = "interval" | "cron";
type JobsStatus = "loading" | "ready" | "error";

interface ScheduledJob {
  id: string;
  workflow_id?: string | null;
  name?: string | null;
  next_run_time?: string | null;
  trigger?: string | null;
}

const isOptionalString = (value: unknown) =>
  value === undefined ||
  value === null ||
  (typeof value === "string" && !Array.isArray(value));

const isScheduledJob = (job: unknown): job is ScheduledJob => {
  if (!job || typeof job !== "object" || Array.isArray(job)) return false;
  const candidate = job as Record<string, unknown>;
  return (
    typeof candidate.id === "string" &&
    candidate.id.trim().length > 0 &&
    isOptionalString(candidate.workflow_id) &&
    isOptionalString(candidate.name) &&
    isOptionalString(candidate.trigger) &&
    isOptionalString(candidate.next_run_time)
  );
};

const parseJobs = (data: unknown): ScheduledJob[] | null => {
  const list = Array.isArray(data)
    ? data
    : data && typeof data === "object" && Array.isArray((data as { jobs?: unknown }).jobs)
      ? (data as { jobs: unknown[] }).jobs
      : null;
  if (!list) return null;
  return list.every(isScheduledJob) ? list : null;
};

const formatNextRun = (value: string): string => {
  const next = new Date(value);
  if (Number.isNaN(next.getTime())) return "Next: unavailable";
  return `Next: ${next.toLocaleString(undefined, { timeZoneName: "short" })} (local)`;
};

const SchedulePage: React.FC = () => {
  const { toast } = useToast();
  const [workflowId, setWorkflowId] = useState("");
  const [message, setMessage] = useState("");
  const [triggerType, setTriggerType] = useState<TriggerType>("interval");
  const [intervalMinutes, setIntervalMinutes] = useState("30");
  const [cronExpr, setCronExpr] = useState("*/5 * * * *");
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const [jobsStatus, setJobsStatus] = useState<JobsStatus>("loading");
  const [submitting, setSubmitting] = useState(false);
  const latestListRequest = useRef(0);

  const token = typeof window !== "undefined"
    ? (localStorage.getItem("auth_token") || localStorage.getItem("token"))
    : null;
  const authHeaders = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };

  const loadJobs = async () => {
    const requestId = latestListRequest.current + 1;
    latestListRequest.current = requestId;
    setJobsStatus("loading");
    try {
      const res = await fetch(`${WORKFLOW_API}/scheduler/jobs`, { headers: authHeaders });
      if (requestId !== latestListRequest.current) return;
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (requestId !== latestListRequest.current) return;
      // Endpoint returns a list or {jobs: [...]}; handle both.
      const list = parseJobs(data);
      if (!list) throw new Error("Malformed jobs payload");
      setJobs(list);
      setJobsStatus("ready");
    } catch {
      if (requestId !== latestListRequest.current) return;
      setJobs([]);
      setJobsStatus("error");
    }
  };

  useEffect(() => {
    loadJobs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!workflowId.trim()) {
      toast({ title: "Workflow ID required", variant: "error" });
      return;
    }

    const parsedMinutes = parseInt(intervalMinutes, 10);
    const trigger_config =
      triggerType === "interval"
        ? { minutes: Number.isFinite(parsedMinutes) ? Math.max(1, parsedMinutes) : 30 }
        : { cron_expr: cronExpr.trim() };

    setSubmitting(true);
    try {
      const res = await fetch(
        `${WORKFLOW_API}/workflows/${encodeURIComponent(workflowId)}/schedule`,
        {
          method: "POST",
          headers: authHeaders,
          body: JSON.stringify({
            trigger_type: triggerType,
            trigger_config,
            ...(message.trim() ? { input_data: { message } } : {}),
          }),
        }
      );
      if (!res.ok) {
        const payload = await res.json().catch(() => ({}));
        const detail = payload?.detail;
        const description = typeof detail === "string" ? detail : detail?.message;
        throw new Error(
          typeof description === "string" && description.trim()
            ? description
            : `HTTP ${res.status}`
        );
      }
      const data = await res.json();
      toast({
        title: "Workflow scheduled",
        description: data?.message || `Job ${data?.job_id ?? "created"}`,
        variant: "success",
      });
      await loadJobs();
    } catch (err: any) {
      toast({
        title: "Scheduling failed",
        description: err?.message || "Please try again.",
        variant: "error",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleRemove = async (jobId: string, wfid?: string | null) => {
    if (!wfid) {
      toast({ title: "Cannot remove", description: "Workflow ID missing on this job.", variant: "error" });
      return;
    }
    try {
      const res = await fetch(
        `${WORKFLOW_API}/workflows/${encodeURIComponent(wfid)}/schedule/${encodeURIComponent(jobId)}`,
        { method: "DELETE", headers: authHeaders }
      );
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      toast({ title: "Removed", description: "Scheduled job deleted.", variant: "success" });
      await loadJobs();
    } catch (err: any) {
      toast({ title: "Failed", description: err?.message || "Could not delete.", variant: "error" });
    }
  };

  return (
    <>
      <Head><title>Schedule Workflow | Atom</title></Head>
      <div className="container mx-auto max-w-3xl py-8 space-y-8">
        <div>
          <h1 className="text-2xl font-bold">Schedule a workflow</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Run a workflow on a recurring schedule. The scheduler runs server-side, so jobs fire even when this tab is closed.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 rounded-lg border p-4">
          <div className="space-y-2">
            <Label htmlFor="workflow-id">Workflow ID</Label>
            <Input
              id="workflow-id"
              placeholder="e.g. wf_welcome_email"
              value={workflowId}
              onChange={(e) => setWorkflowId(e.target.value)}
              required
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="trigger-type">Trigger</Label>
            <Select value={triggerType} onValueChange={(v) => setTriggerType(v as TriggerType)}>
              <SelectTrigger id="trigger-type">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="interval">Every N minutes (interval)</SelectItem>
                <SelectItem value="cron">Cron expression</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {triggerType === "interval" ? (
            <div className="space-y-2">
              <Label htmlFor="interval-min">Interval (minutes)</Label>
              <Input
                id="interval-min"
                type="number"
                min={1}
                value={intervalMinutes}
                onChange={(e) => setIntervalMinutes(e.target.value)}
              />
            </div>
          ) : (
            <div className="space-y-2">
              <Label htmlFor="cron-expr">Cron expression</Label>
              <Input
                id="cron-expr"
                placeholder="*/5 * * * *"
                value={cronExpr}
                onChange={(e) => setCronExpr(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                APScheduler 5-field cron: minute hour day-of-month month
                day-of-week. Weekdays are Monday=0 through Sunday=6; prefer
                named weekdays such as mon-fri. If both day-of-month and
                day-of-week are set, both must match. Cron times use the
                server&apos;s local time. Next shows your browser&apos;s local
                timezone.
              </p>
            </div>
          )}

          <div className="space-y-2">
            <Label htmlFor="classifier-message">Message to classify</Label>
            <Textarea
              id="classifier-message"
              rows={3}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              aria-describedby="classifier-message-help"
            />
            <p id="classifier-message-help" className="text-xs text-muted-foreground">
              Required for text classifiers. This message is saved with the schedule.
            </p>
          </div>

          <div className="flex justify-end">
            <Button type="submit" disabled={submitting}>
              {submitting ? "Scheduling…" : "Schedule workflow"}
            </Button>
          </div>
        </form>

        <div>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-lg font-semibold">My scheduled workflows</h2>
            <Button variant="ghost" size="sm" onClick={loadJobs}>Refresh</Button>
          </div>
          {jobsStatus === "loading" ? (
            <p className="text-sm text-muted-foreground">Loading scheduled jobs…</p>
          ) : jobsStatus === "error" ? (
            <p role="alert" className="text-sm text-destructive">
              Schedules could not be loaded, but scheduled jobs may still run. Refresh before scheduling again.
            </p>
          ) : jobs.length === 0 ? (
            <p className="text-sm text-muted-foreground">No scheduled jobs yet. Schedule one above.</p>
          ) : (
            <ul className="divide-y rounded-lg border">
              {jobs.map((job) => (
                <li key={job.id} className="flex items-center justify-between p-3 text-sm">
                  <div className="min-w-0">
                    <p className="font-medium truncate">
                      {job.name || job.id}
                      {job.workflow_id && <span className="text-muted-foreground"> — {job.workflow_id}</span>}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {job.trigger ? `Trigger: ${job.trigger}` : null}
                      {job.next_run_time ? ` • ${formatNextRun(job.next_run_time)}` : ""}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => handleRemove(job.id, job.workflow_id)}
                  >
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </>
  );
};

export default SchedulePage;
