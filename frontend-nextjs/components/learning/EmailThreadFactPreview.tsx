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

export interface EmailLessonDraftAdoption {
  statement: string;
  sourceRevision: string;
  citations: Array<{
    message_id: string;
    revision: string;
    excerpt: string;
  }>;
}

export interface EmailThreadFactPreviewProps {
  threadId: string;
  selectedAgentId?: string;
  agentId?: string;
  viewerId?: string;
  existingLessonText?: string;
  lessonDraftBlockedReason?: string;
  onUseAsLessonDraft?: (adoption: EmailLessonDraftAdoption) => void;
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
      existingLessonText={props.existingLessonText}
      lessonDraftBlockedReason={props.lessonDraftBlockedReason}
      onUseAsLessonDraft={props.onUseAsLessonDraft}
    />
  );
}

function ScopedEmailThreadFactPreview({
  threadId,
  selectedAgentId,
  viewerId = "",
  existingLessonText,
  lessonDraftBlockedReason,
  onUseAsLessonDraft,
}: EmailThreadFactPreviewProps) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | undefined>(undefined);
  const [suggestions, setSuggestions] = useState<EmailFactSuggestion[] | null>(null);
  const [previewSourceRevision, setPreviewSourceRevision] = useState<string | null>(null);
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
    setPreviewSourceRevision(null);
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
      setPreviewSourceRevision(sourceRevision);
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

  const useAsLessonDraft = (suggestion: EmailFactSuggestion) => {
    if (!previewSourceRevision || !onUseAsLessonDraft) return;
    if (existingLessonText?.trim() || lessonDraftBlockedReason?.trim()) return;
    if (suggestion.classification !== "standing_rule"
        || suggestion.conflict_note?.trim()
        || !suggestion.statement.trim()) return;
    const citations = (Array.isArray(suggestion.citations) ? suggestion.citations : [])
      .map((citation) => ({
        message_id: citation.message_id,
        revision: citation.revision,
        excerpt: citation.excerpt,
      }));
    onUseAsLessonDraft({
      statement: suggestion.statement,
      sourceRevision: previewSourceRevision,
      citations,
    });
  };

  return (
    <EmailFactSuggestions
      ready={ready}
      pending={pending}
      error={error}
      suggestions={suggestions}
      onSuggest={() => void onSuggest()}
      existingLessonText={existingLessonText}
      lessonDraftBlockedReason={lessonDraftBlockedReason}
      onUseAsLessonDraft={onUseAsLessonDraft ? useAsLessonDraft : undefined}
    />
  );
}

export default EmailThreadFactPreview;
