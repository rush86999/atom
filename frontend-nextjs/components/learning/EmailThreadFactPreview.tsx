"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  EmailFactSuggestion,
  EmailFactSuggestions,
} from "./EmailFactSuggestions";
import {
  getConversationEvidence,
  previewEmailFactSuggestions,
} from "@/lib/conversation-learning-api";

export interface EmailThreadFactPreviewProps {
  threadId: string;
  selectedAgentId?: string;
  agentId?: string;
  viewerId?: string;
}

const FALLBACK_ERROR = "Could not suggest facts from this email thread.";

export function EmailThreadFactPreview(props: EmailThreadFactPreviewProps) {
  const selectedAgentId = props.selectedAgentId ?? props.agentId ?? "";
  const viewerId = props.viewerId ?? "";
  const identity = JSON.stringify([props.threadId, selectedAgentId, viewerId]);
  return (
    <ScopedEmailThreadFactPreview
      key={identity}
      threadId={props.threadId}
      selectedAgentId={selectedAgentId}
      viewerId={viewerId}
    />
  );
}

function ScopedEmailThreadFactPreview({
  threadId,
  selectedAgentId,
  viewerId = "",
}: EmailThreadFactPreviewProps) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | undefined>(undefined);
  const [suggestions, setSuggestions] = useState<EmailFactSuggestion[] | null>(null);
  const inFlightRef = useRef(false);
  const requestRef = useRef(0);
  const mountedRef = useRef(true);
  const scope = JSON.stringify([threadId, selectedAgentId, viewerId]);
  const scopeRef = useRef(scope);
  scopeRef.current = scope;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestRef.current += 1;
      inFlightRef.current = false;
    };
  }, []);

  const agentId = selectedAgentId ?? "";
  const ready = Boolean(threadId.trim() && agentId.trim());
  const isCurrent = (requestId: number, startScope: string) =>
    mountedRef.current
    && requestRef.current === requestId
    && scopeRef.current === startScope;

  const onSuggest = async () => {
    if (!ready || inFlightRef.current) return;
    inFlightRef.current = true;
    const requestId = requestRef.current + 1;
    requestRef.current = requestId;
    const startScope = scope;
    setPending(true);
    setError(undefined);
    setSuggestions(null);
    try {
      const evidence = await getConversationEvidence(threadId, "email");
      if (!isCurrent(requestId, startScope)) return;
      const sourceRevision =
        typeof evidence?.source_revision === "string"
          ? evidence.source_revision.trim()
          : "";
      if (!sourceRevision) {
        setError("The email source revision is unavailable. No suggestions were requested.");
        return;
      }
      const result = await previewEmailFactSuggestions({
        agent_id: agentId,
        thread_id: threadId,
        source_revision: sourceRevision,
      });
      if (!isCurrent(requestId, startScope)) return;
      if (result?.source_revision !== sourceRevision) {
        setError("The email thread changed while suggestions were being prepared. Nothing was shown.");
        return;
      }
      setSuggestions(
        result.available && Array.isArray(result.suggestions)
          ? result.suggestions
          : []
      );
    } catch {
      if (!isCurrent(requestId, startScope)) return;
      setError(FALLBACK_ERROR);
    } finally {
      if (mountedRef.current && requestRef.current === requestId) {
        inFlightRef.current = false;
        setPending(false);
      }
    }
  };

  return (
    <EmailFactSuggestions
      ready={ready}
      pending={pending}
      error={error}
      suggestions={suggestions}
      onSuggest={() => void onSuggest()}
    />
  );
}

export default EmailThreadFactPreview;
