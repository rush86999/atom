"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useSession } from "next-auth/react";
import { beginCanvasAttachment, readCanvasAttachmentIntent, finishCanvasAttachment,
  recoverCanvasAttachment, verifyCanvasAttachment, CanvasAttachmentError,
  type CanvasAttachmentIntent } from "@/lib/canvas-attachment-intent";
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Loader2, Plus, UserPlus } from "lucide-react";
import {
  attachCanvasAgent,
  listAttachableAgents,
  type AgentRegistryEntry,
  type CanvasAgent,
} from "@/lib/canvas-api";
import {
  createGuidedAgent,
  newCreationOperationId,
} from "@/lib/agent-onboarding-api";

/**
 * Attach a hire to a canvas — step 2 of the canvas journey
 * (create → attach → load data). Lists the user's existing agents; "create
 * new" runs the guided creator inline and attaches the result. A
 * pending-approval (HITL) creation can't be attached yet — the user is told
 * to approve it from the Agents page first.
 */
export function AgentAttachModal({
  canvasId,
  open,
  onOpenChange,
  onAttached,
  beforeAttach,
}: {
  canvasId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onAttached?: (agent: CanvasAgent) => void;
  beforeAttach?: () => (() => void) | undefined;
}) {
  const { data: session } = useSession() as any;
  const actorId = typeof session?.user?.id === "string" ? session.user.id : "";
  const identityKey = JSON.stringify([actorId,canvasId]);
  const identity = useRef(identityKey); identity.current = identityKey;
  const visible = useRef(open); visible.current = open;
  const alive = useRef(true);
  const active = useRef<symbol | null>(null);
  const recoveryDiscovered = useRef("");
  const changeOpen = useRef(onOpenChange); changeOpen.current=onOpenChange;
  const createFlight = useRef<symbol | null>(null);
  const [pending, setPending] = useState<CanvasAttachmentIntent | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [loadedView, setLoadedView] = useState("");
  useEffect(() => { alive.current=true; return () => { alive.current=false; }; }, []);
  const [agents, setAgents] = useState<AgentRegistryEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attachingId, setAttachingId] = useState<string | null>(null);

  // Inline "create a new agent" form
  const [creating, setCreating] = useState(false);
  const [goal, setGoal] = useState("");
  const createOperationId = useRef<string | null>(null);
  const [creatingAgent, setCreatingAgent] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const loadAgents = useCallback(async () => {
    setLoading(true); setAgents([]); setLoadedView("");
    const view = identity.current;
    try {
      const result = await listAttachableAgents();
      if (!alive.current || identity.current !== view) return;
      setAgents(result); setLoadedView(view);
    } catch (e: any) {
      if (alive.current && identity.current===view) setError("Couldn't load your current agents. Refresh your access before continuing.");
    } finally {
      if (alive.current && identity.current===view) setLoading(false);
    }
  }, [identityKey]);

  useEffect(() => {
    active.current=null; createFlight.current=null; setCreatingAgent(false); setAttachingId(null); setPending(null); setBlocked(false); setError(null);
    if (!actorId) return;
    let needsRecovery=false;
    try {
      const original=readCanvasAttachmentIntent(actorId,canvasId);
      setPending(original); needsRecovery=Boolean(original);
      if (original) setError("A previous attachment needs confirmation. Check it before adding another hire.");
    } catch {
      needsRecovery=true; setBlocked(true);
      setError("The previous attachment cannot be inspected. Nothing new will be submitted.");
    }
    // The server may already show the hire after a lost response. Discovery
    // cannot depend on an empty-agent CTA, which disappears after reload.
    if (needsRecovery && !open && recoveryDiscovered.current!==identityKey) {
      recoveryDiscovered.current=identityKey;
      changeOpen.current(true);
    }
    if (open) {
      recoveryDiscovered.current=identityKey;
      setCreating(false); setGoal(""); setCreateError(null);
      void loadAgents();
    }
  }, [open, actorId, canvasId, identityKey, loadAgents]);

  const settle = (intent: CanvasAttachmentIntent, result: unknown) => {
    const confirmed=verifyCanvasAttachment(result,intent);
    finishCanvasAttachment(intent); setPending(null);
    const attached=confirmed.agents.find(item => item.agent_id===intent.agentId)!;
    onAttached?.(attached); onOpenChange(false);
  };
  const attach = async (agentId: string) => {
    if (!actorId || active.current || pending || blocked) return;
    let intent: CanvasAttachmentIntent;
    try { intent=beginCanvasAttachment(actorId,canvasId,agentId); }
    catch {
      try { const original=readCanvasAttachmentIntent(actorId,canvasId); setPending(original); setBlocked(!original); }
      catch { setBlocked(true); }
      setError("Could not start another attachment. Check any previous attachment first."); return;
    }
    const flight=Symbol(); const view=identity.current; active.current=flight;
    setPending(intent); setAttachingId(agentId); setError(null);
    let release: (() => void) | undefined;
    try {
      try { release = beforeAttach?.(); }
      catch {
        try { finishCanvasAttachment(intent); setPending(null); } catch { /* Never erase a different intent. */ }
        setError("A save is in progress. Try again once it finishes.");
        return;
      }
      const result=await attachCanvasAgent(canvasId,agentId,intent.role,intent,session?.accessToken);
      if (!alive.current || !visible.current || identity.current!==view || active.current!==flight) return;
      settle(intent,result);
    } catch (error) {
      if (!alive.current || !visible.current || identity.current!==view || active.current!==flight) return;
      if (error instanceof CanvasAttachmentError && error.effect==='none') {
        try { finishCanvasAttachment(intent); setPending(null); } catch { /* Never erase a different intent. */ }
      }
      setError(error instanceof CanvasAttachmentError ? error.message : "The original attachment is unverified. Check it before continuing.");
    } finally {
      release?.();
      if (active.current===flight) { active.current=null; if (alive.current && identity.current===view) setAttachingId(null); }
    }
  };
  const recover = async () => {
    if (!pending || active.current || !actorId || pending.actorId!==actorId || pending.canvasId!==canvasId) return;
    const intent=pending; const flight=Symbol(); const view=identity.current; active.current=flight;
    setAttachingId(intent.agentId); setError(null);
    try {
      const result=await recoverCanvasAttachment(intent,session?.accessToken);
      if (!alive.current || !visible.current || identity.current!==view || active.current!==flight) return;
      settle(intent,result);
    } catch (error) {
      if (alive.current && visible.current && identity.current===view && active.current===flight)
        setError(error instanceof CanvasAttachmentError ? error.message : "The original attachment is still unverified. Nothing was submitted again.");
    } finally {
      if (active.current===flight) { active.current=null; if (alive.current && identity.current===view) setAttachingId(null); }
    }
  };
  const disabled = !actorId || blocked || pending!==null || attachingId!==null;
  const displayedAgents = loadedView===identityKey ? agents : [];

  useEffect(() => {
    createOperationId.current = null;
  }, [goal, open]);

  const handleCreate = async () => {
    if (disabled || active.current || createFlight.current || creatingAgent) return;
    if (goal.trim().length < 5) {
      setCreateError("Describe the job in a few more words so we can design the right agent.");
      return;
    }
    const flight=Symbol(); const view=identity.current; createFlight.current=flight;
    setCreatingAgent(true);
    setCreateError(null);
    const operationId = createOperationId.current ?? newCreationOperationId();
    createOperationId.current = operationId;
    try {
      const res = await createGuidedAgent(
        goal.trim(), undefined, { operationId });
      if (!alive.current || !visible.current || identity.current!==view || createFlight.current!==flight) return;
      if ("agent_id" in res && res.agent_id) {
        await attach(res.agent_id);
      } else {
        // HITL: an agent (or governance rule) proposed this hire instead of
        // creating it — nothing to attach until a supervisor approves.
        setCreateError("This agent needs approval before it can be attached — approve it from the Agents page, then attach it here.");
      }
    } catch (e: any) {
      if (!alive.current || !visible.current || identity.current!==view || createFlight.current!==flight) return;
      const status = e?.response?.status;
      if (e?.code === "UNVERIFIED_CREATE") {
        setCreateError("The agent could not be verified. Refresh before retrying; the same intent will reconcile.");
      } else if (status === undefined || status >= 500) {
        setCreateError("The creation outcome is uncertain. Retry to reconcile the same intent; do not create a second agent.");
      } else {
        setCreateError(e?.response?.data?.error?.message || e?.message || "Failed to create the agent. Please try again.");
      }
    } finally {
      if (createFlight.current===flight) { createFlight.current=null; if (alive.current && identity.current===view) setCreatingAgent(false); }
    }
  };

  return (
    <>
    {!open && (pending || blocked) && <div role="status" className="fixed bottom-6 right-6 z-40 rounded border bg-background p-3 shadow-md">
      <p className="text-sm">An attachment still needs confirmation.</p>
      <Button variant="outline" size="sm" onClick={() => onOpenChange(true)}>Review pending attachment</Button>
    </div>}
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="agent-attach-modal">
        <DialogHeader>
          <DialogTitle>Add an agent to this canvas</DialogTitle>
          <DialogDescription>
            A canvas works through its agent — attach a hire to collaborate in chat, load data, and train it here.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <p role="alert" className="text-xs text-red-600 bg-red-50 dark:bg-red-900/20 rounded px-2 py-1">
            {error}
          </p>
        )}

        {pending && <div role="status" className="rounded border p-2 text-sm">
          <p>The previous attachment must be checked before another is submitted.</p>
          <Button variant="outline" size="sm" onClick={() => void recover()} disabled={attachingId!==null || !actorId}>
            Check original attachment
          </Button>
        </div>}

        {creating ? (
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="attach-agent-goal">What should this agent do?</label>
            <Textarea
              id="attach-agent-goal"
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="e.g. Track overdue invoices and draft polite follow-ups"
              rows={3}
              autoFocus
            />
            {createError && (
              <p role="alert" className="text-xs text-amber-700 bg-amber-50 dark:bg-amber-900/20 rounded px-2 py-1">
                {createError}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setCreating(false)} disabled={creatingAgent || disabled}>
                Back to list
              </Button>
              <Button size="sm" onClick={() => void handleCreate()} disabled={creatingAgent || disabled}>
                {creatingAgent ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : <Plus className="h-4 w-4 mr-1" />}
                Create &amp; attach
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            {loading ? (
              <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin mr-2" /> Loading your agents…
              </div>
            ) : displayedAgents.length === 0 ? (
              <p className="text-sm text-muted-foreground py-4 text-center">
                You have no agents yet — create your first one below.
              </p>
            ) : (
              <ul className="max-h-64 overflow-y-auto space-y-1" data-testid="attach-agent-list">
                {displayedAgents.map(a => (
                  <li key={a.id}>
                    <button
                      className="w-full flex items-center justify-between gap-2 text-left px-2.5 py-2 rounded-md border hover:bg-accent transition-colors disabled:opacity-50"
                      onClick={() => void attach(a.id)}
                      disabled={disabled}
                      data-testid={`attach-agent-option-${a.id}`}
                    >
                      <span className="min-w-0">
                        <span className="block text-sm font-medium truncate">{a.name}</span>
                        <span className="block text-xs text-muted-foreground truncate">
                          {a.category || "general"} · {a.status || "student"}
                        </span>
                      </span>
                      <span className="shrink-0 text-xs font-medium text-primary">
                        {attachingId === a.id ? <Loader2 className="h-4 w-4 animate-spin" /> : "Attach"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <div className="pt-1 border-t">
              <Button variant="outline" size="sm" className="w-full mt-1" onClick={() => setCreating(true)} disabled={disabled}>
                <UserPlus className="h-4 w-4 mr-1" />
                Create a new agent
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
    </>
  );
}
