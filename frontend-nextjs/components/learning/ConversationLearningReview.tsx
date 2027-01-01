"use client";

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AlertTriangle, CheckCircle2, History, Link2, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  applyLearningCandidate,
  confirmLearningCandidate,
  createLearningCandidate,
  CommunicationSuggestion,
  ConversationEvidence,
  getConversationEvidence,
  getLearningCandidate,
  getLearningProposalIntent,
  getLearningCandidateHistory,
  exportLearningCandidateHistory,
  LearningCandidateHistory,
  LearningCandidatePayload,
  LearningCommercialTerm,
  LearningCommercialTerms,
  LearningCommercialTermKey,
  LearningEmployee,
  LearningReview,
  listLearningCandidates,
  listLearningEmployees,
  promoteLearningCandidate,
  rejectLearningCandidate,
  resolveLearningDependency,
  reviseLearningCandidate,
  suggestCommunicationFromFeedback,
} from "@/lib/conversation-learning-api";
import {
  EmailCitationEvidence,
  EmailEvidenceCitation,
} from "./EmailFactSuggestions";
import {
  EmailLessonDraftAdoption,
  EmailThreadFactPreview,
} from "./EmailThreadFactPreview";

function errorText(err: any, fallback: string): string {
  const payload = err?.response?.data
    || err?.technical?.response?.data
    || err?.technical?.response;
  const detail = payload?.detail ?? payload;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object") {
    if (detail.error === "teaching_context_required"
        || detail.reason === "teaching_context_required") {
      const missing = detail.applicability?.missing || [];
      return `Missing required context: ${missing.join(", ") || "unknown"}`;
    }
    if (detail.error === "teaching_context_mismatch"
        || detail.reason === "teaching_context_mismatch") {
      const conflicts = detail.applicability?.conflicts || [];
      const text = conflicts.map((item: any) =>
        `${item.key}: ${item.required} vs ${item.actual}`).join("; ");
      return `Teaching does not apply to this context${text ? ` (${text})` : ""}.`;
    }
    return String(detail.message || detail.error || detail.reason
      || JSON.stringify(detail));
  }
  return String(err?.message || fallback);
}

type SavedEmailEvidenceCacheEntry = {
  dates: Record<string, string>;
  loaded: boolean;
};

type SavedEmailEvidenceCache = Record<string, SavedEmailEvidenceCacheEntry>;

function savedEmailSentAt(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value : undefined;
}

function savedEmailCitationKey(messageId: string, revision: string): string {
  return JSON.stringify([messageId, revision]);
}

/**
 * Persisted email bindings come from the typed review payload. Quotes are
 * immutable and always render; dates only resolve from an exact message and
 * revision match in evidence fetched for this same request scope.
 */
function savedEmailSourceCitations(
  payload: LearningCandidatePayload | null,
): EmailEvidenceCitation[] {
  if (!payload) return [];
  const binding = payload.review.email_source_binding;
  const citations = Array.isArray(binding?.citations) ? binding.citations : [];
  const out: EmailEvidenceCitation[] = [];
  for (const item of citations) {
    if (!item || typeof item !== "object" || typeof item.excerpt !== "string"
        || !item.excerpt.trim()) continue;
    const sentAt = savedEmailSentAt(item.sent_at);
    out.push({
      message_id: typeof item.message_id === "string" ? item.message_id : "",
      revision: typeof item.revision === "string"
        ? item.revision : String(item.revision ?? ""),
      excerpt: item.excerpt,
      ...(sentAt ? { sent_at: sentAt } : {}),
    });
  }
  return out;
}

/**
 * A lesson is email-source-bound only when the review payload still carries
 * the source revision and at least one citation from that email source.
 */
function hasEmailSourceBinding(
  review: LearningReview | null | undefined,
): boolean {
  const binding = review?.email_source_binding;
  if (!binding || typeof binding !== "object") return false;
  if (typeof binding.source_revision !== "string"
      || !binding.source_revision.trim()) return false;
  return Array.isArray(binding.citations) && binding.citations.length > 0;
}

function verifiedSavedEmailDates(
  evidence: ConversationEvidence | null | undefined,
  citations: EmailEvidenceCitation[],
): Record<string, string> {
  const wanted = new Set<string>();
  for (const citation of citations) {
    if (savedEmailSentAt(citation.sent_at)) continue;
    if (!citation.message_id || !citation.revision) continue;
    wanted.add(savedEmailCitationKey(citation.message_id, citation.revision));
  }
  const dates: Record<string, string> = {};
  if (!wanted.size) return dates;
  for (const message of evidence?.messages || []) {
    if (!message || typeof message.message_id !== "string") continue;
    const revision = typeof message.revision === "string"
      ? message.revision
      : typeof message.revision === "number"
        ? String(message.revision)
        : "";
    if (!revision) continue;
    const key = savedEmailCitationKey(message.message_id, revision);
    if (!wanted.has(key) || dates[key]) continue;
    const sentAt = savedEmailSentAt(message.sent_at);
    if (sentAt) dates[key] = sentAt;
  }
  return dates;
}

const STATUS_STYLES: Record<string, string> = {
  review_ready: "bg-emerald-100 text-emerald-800",
  confirmed: "bg-sky-100 text-sky-800",
  promoted: "bg-emerald-100 text-emerald-800",
  needs_clarification: "bg-amber-100 text-amber-800",
  rejected: "bg-rose-100 text-rose-800",
  invalidated: "bg-rose-100 text-rose-800",
};

/** Bounded proposal list: never hide a proposal silently behind rows[0]. */
const MAX_CANDIDATE_OPTIONS = 25;
const HISTORY_PAGE_SIZE = 10;

const HISTORY_KIND_LABELS: Record<string, string> = {
  learning_candidate_created: "Proposal created",
  learning_candidate_revised: "Revision saved",
  learning_candidate_dependency_resolved: "Question resolved",
  learning_candidate_confirmed: "Review confirmed",
  learning_candidate_promoted: "Lesson promoted",
  learning_candidate_rejected: "Proposal rejected",
  learning_candidate_invalidated: "Review invalidated",
};

const HISTORY_FIELD_LABELS: Record<string, string> = {
  proposed_lesson: "lesson",
  method_status: "method status",
  applies_to: "applies to",
  context: "context",
  commercial_terms: "business terms",
  format_spec: "format",
  conditions: "conditions",
  decision_options: "decision options",
  method: "method",
  status: "status",
};

function historyKindLabel(kind: string): string {
  return HISTORY_KIND_LABELS[kind] || kind.replace(/_/g, " ");
}

function changedFieldLabel(field: string): string {
  return HISTORY_FIELD_LABELS[field] || field.replace(/_/g, " ");
}

/** Plain wording for the stored invalidation tokens; no new policy claim. */
function invalidationText(reason: string): string {
  const raw = String(reason || "");
  if (raw === "source_changed") return "the source conversation changed";
  if (raw === "source_missing") {
    return "the source conversation is no longer available";
  }
  if (raw.startsWith("reference_stale:")) {
    return `a referenced resource changed (${raw.split(":").slice(1).join(":")})`;
  }
  if (raw.startsWith("reference_missing:")) {
    return `a referenced resource is no longer available (${raw.split(":").slice(1).join(":")})`;
  }
  if (raw.startsWith("reference_")) {
    return `a referenced resource is unusable (${raw})`;
  }
  return raw || "the recorded evidence changed";
}

function isStaleReference(status: string): boolean {
  const value = String(status || "").toLowerCase();
  if (!value) return false;
  return !["resolved", "not_applicable", "active", "current"].includes(value);
}

function statusBadge(status: string) {
  return (
    <Badge className={STATUS_STYLES[status] || "bg-slate-100 text-slate-700"}>
      {status.replace(/_/g, " ")}
    </Badge>
  );
}

function methodSummary(review: LearningReview): string {
  const method = review.method_and_assumptions.method || {};
  const inputs = (method.inputs || [])
    .map((item: any) => `${item.concept} (${item.unit || "unit not stated"})`)
    .join(", ");
  return [
    method.operation || "operation not stated",
    inputs ? `inputs: ${inputs}` : "",
    method.transformation || "",
  ].filter(Boolean).join(" · ");
}

function dependencyAnswer(
  dep: LearningReview["unresolved_questions"][number],
  draft: string,
): Record<string, unknown> {
  if (dep.kind === "unit") return { unit: draft };
  if (dep.kind === "mapping") return { column: draft };
  if (dep.kind === "method" || dep.kind === "method_reference") {
    return { value: draft };
  }
  if (dep.kind === "applicability") return { value: draft };
  return { value: draft };
}

function parseObjectInput(raw: string, label: string): Record<string, unknown> {
  if (!raw.trim()) return {};
  const parsed = JSON.parse(raw);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} must be a JSON object`);
  }
  return parsed as Record<string, unknown>;
}

function commaList(raw: string): string[] {
  return raw.split(",").map((item) => item.trim()).filter(Boolean);
}

/**
 * The server owns the commercial-terms contract. The UI only mirrors the
 * supported keys, in this order, so no extra term can be invented locally.
 */
const COMMERCIAL_TERM_FIELDS: Array<{
  key: LearningCommercialTermKey;
  label: string;
  formLabel?: string;
  hint?: string;
  testId: string;
  monetary: boolean;
  withUnit?: boolean;
  placeholder: string;
}> = [
  {
    key: "currency",
    label: "Currency",
    testId: "currency",
    monetary: false,
    placeholder: "e.g. USD",
  },
  {
    key: "freight",
    label: "Freight",
    testId: "freight",
    monetary: true,
    placeholder: "e.g. 150.00",
  },
  {
    key: "gross_margin",
    label: "Gross margin",
    hint: "Share of the selling price after landed costs. Enter 20% or 0.20.",
    testId: "gross-margin",
    monetary: false,
    placeholder: "e.g. 0.20",
  },
  {
    key: "tax_rate",
    label: "Tax rate",
    formLabel: "Tax rate (decimal 0 to 1)",
    hint: "Enter the canonical decimal fraction, for example 0.0825.",
    testId: "tax-rate",
    monetary: false,
    placeholder: "e.g. 0.0825",
  },
  {
    key: "tax_amount",
    label: "Tax amount",
    testId: "tax-amount",
    monetary: true,
    placeholder: "e.g. 42.10",
  },
  {
    key: "tax_basis",
    label: "Tax basis",
    formLabel: "Tax basis (no-tax decision)",
    hint: "This only records that no tax applies; it is not a taxable-base label.",
    testId: "tax-basis",
    monetary: false,
    placeholder: "",
  },
  {
    key: "service_unit_price",
    label: "Service unit price",
    hint: "Mentor-entered for email-source-bound lessons. Requires a typed qualification and amount, currency and unit together.",
    testId: "service-unit-price",
    monetary: true,
    withUnit: true,
    placeholder: "e.g. 125.00",
  },
];

/**
 * Store decimal fractions. Accept a typed percent for convenience.
 */
function normalizeCommercialRate(
  raw: string,
  key: "tax_rate" | "gross_margin",
): string | null {
  const text = String(raw || "").trim();
  if (!text) return null;
  const isPercent = text.endsWith("%");
  const numericText = isPercent ? text.slice(0, -1).trim() : text;
  if (!numericText) return null;
  const parsed = Number(numericText);
  if (!Number.isFinite(parsed)) return null;
  const fraction = isPercent ? parsed / 100 : parsed;
  if (fraction < 0 || fraction > 1 || (key === "gross_margin" && fraction === 1)) {
    return null;
  }
  return String(fraction);
}

/**
 * tax_basis only carries the no-tax decision. Older generic taxable-base
 * labels are not part of the contract and are not resubmitted.
 */
function normalizeTaxBasis(raw: string): string {
  const value = String(raw || "").trim().toLowerCase();
  if (!value) return "";
  if (["no_tax", "none", "no tax", "not_applicable", "not applicable"]
    .includes(value)) {
    return "none";
  }
  return "";
}

type CommercialTermFormEntry = { value: string; currency: string; unit: string };
type CommercialTermsForm =
  Record<LearningCommercialTermKey, CommercialTermFormEntry>;

function blankCommercialTerms(): CommercialTermsForm {
  return {
    currency: { value: "", currency: "", unit: "" },
    freight: { value: "", currency: "", unit: "" },
    gross_margin: { value: "", currency: "", unit: "" },
    tax_rate: { value: "", currency: "", unit: "" },
    tax_amount: { value: "", currency: "", unit: "" },
    tax_basis: { value: "", currency: "", unit: "" },
    service_unit_price: { value: "", currency: "", unit: "" },
  };
}

function commercialTermsFromReview(
  terms?: LearningCommercialTerms | null,
  options: { includeServiceUnitPrice?: boolean } = {},
): CommercialTermsForm {
  const next = blankCommercialTerms();
  if (!terms || typeof terms !== "object") return next;
  for (const field of COMMERCIAL_TERM_FIELDS) {
    if (field.key === "service_unit_price"
        && options.includeServiceUnitPrice === false) continue;
    const saved = terms[field.key];
    if (!saved || typeof saved !== "object") continue;
    const rawValue = typeof saved.value === "string" ? saved.value : "";
    let value = rawValue;
    if (field.key === "tax_rate" || field.key === "gross_margin") {
      value = normalizeCommercialRate(rawValue, field.key) ?? rawValue;
    } else if (field.key === "tax_basis") {
      value = normalizeTaxBasis(rawValue);
    }
    next[field.key] = {
      value,
      currency: typeof saved.currency === "string" ? saved.currency : "",
      unit: typeof saved.unit === "string" ? saved.unit : "",
    };
  }
  return next;
}

function serviceUnitPriceEntered(form?: CommercialTermsForm | null): boolean {
  const entry = form?.service_unit_price;
  return Boolean(
    entry && (entry.value.trim() || entry.currency.trim() || entry.unit.trim()),
  );
}

type EffectiveDateField = "effective_from" | "effective_to";
type EffectiveDateContextMode = "preserve" | "set" | "clear";

/**
 * Form controls use date-only values; saved timestamps keep their UTC date.
 */
function effectiveDateInputValue(value: unknown): string {
  if (typeof value !== "string") return "";
  const text = value.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text;
  if (!/^\d{4}-\d{2}-\d{2}T/.test(text)) return "";
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime())
    ? "" : parsed.toISOString().slice(0, 10);
}

function effectiveDateInstant(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    const parsed = Date.parse(`${text}T00:00:00.000Z`);
    return Number.isNaN(parsed) ? null : parsed;
  }
  if (!/^\d{4}-\d{2}-\d{2}T/.test(text)) return null;
  const parsed = Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`);
  return Number.isNaN(parsed) ? null : parsed;
}

function setEffectiveDates(
  target: Record<string, unknown>,
  effectiveFrom: string,
  effectiveTo: string,
): void {
  const apply = (key: EffectiveDateField, raw: string) => {
    const value = raw.trim();
    if (!value) {
      delete target[key];
      return;
    }
    // Keep an unchanged server value byte-for-byte, even when it is a timestamp.
    if (typeof target[key] === "string"
        && effectiveDateInputValue(target[key]) === value) return;
    target[key] = value;
  };
  apply("effective_from", effectiveFrom);
  apply("effective_to", effectiveTo);
}

/**
 * Mentor-entered only: the rate needs an email-bound lesson, a typed
 * qualification, and the amount, currency and unit entered together.
 */
function serviceUnitPriceError(
  form: CommercialTermsForm | null | undefined,
  options: {
    emailBound: boolean;
    qualification: string;
    effectiveFrom?: string;
    effectiveTo?: string;
  },
): string | null {
  const entry = form?.service_unit_price;
  const effectiveFrom = (options.effectiveFrom || "").trim();
  const effectiveTo = (options.effectiveTo || "").trim();
  const fromInstant = effectiveDateInstant(effectiveFrom);
  const toInstant = effectiveDateInstant(effectiveTo);
  if (options.emailBound && effectiveFrom && effectiveTo
      && (fromInstant === null || toInstant === null || fromInstant >= toInstant)) {
    return "Effective-to date must be after effective-from date.";
  }
  if (!entry || !serviceUnitPriceEntered(form)) return null;
  if (!options.emailBound) {
    return "Service unit price is only available for email-source-bound lessons.";
  }
  if (!options.qualification.trim()) {
    return "Service unit price needs a typed qualification.";
  }
  if (!entry.value.trim() || !entry.currency.trim() || !entry.unit.trim()) {
    return "Service unit price needs an amount, a currency and a unit.";
  }
  return null;
}

function serviceUnitPriceDisplay(
  term: LearningCommercialTerm,
  context?: Record<string, unknown> | null,
): string {
  const amount = typeof term.value === "string" ? term.value.trim() : "";
  const currency = typeof term.currency === "string" ? term.currency.trim() : "";
  const unit = typeof term.unit === "string" ? term.unit.trim() : "";
  const money = [amount, currency].filter(Boolean).join(" ");
  const effectiveFrom = effectiveDateInputValue(context?.effective_from);
  const effectiveTo = effectiveDateInputValue(context?.effective_to);
  const effectiveWindow = effectiveFrom && effectiveTo
    ? `effective ${effectiveFrom} to ${effectiveTo} (UTC)`
    : effectiveFrom
      ? `effective from ${effectiveFrom} (UTC)`
      : effectiveTo
        ? `effective to ${effectiveTo} (UTC)`
        : "";
  const rate = [money, unit ? `per ${unit}` : ""].filter(Boolean).join(" ");
  return [rate, effectiveWindow].filter(Boolean).join(" · ");
}

/**
 * Serialize the allowed terms. Empty values are not saved, so an
 * explicitly cleared section becomes {} while an untouched form stays absent
 * from the request entirely.
 */
function commercialTermsPayload(
  form?: CommercialTermsForm | null,
  options: { allowServiceUnitPrice?: boolean } = {},
): LearningCommercialTerms {
  const out: LearningCommercialTerms = {};
  if (!form) return out;
  for (const field of COMMERCIAL_TERM_FIELDS) {
    const entry = form[field.key];
    if (!entry) continue;
    if (field.key === "service_unit_price") {
      const value = entry.value.trim();
      const currency = entry.currency.trim();
      const unit = entry.unit.trim();
      if (!value && !currency && !unit) continue;
      if (!options.allowServiceUnitPrice) {
        throw new Error(
          "Service unit price is only available for email-source-bound lessons.",
        );
      }
      if (!value || !currency || !unit) {
        throw new Error(
          "Service unit price needs an amount, a currency and a unit.",
        );
      }
      out.service_unit_price = { value, currency, unit };
      continue;
    }
    const rawValue = entry.value.trim();
    if (!rawValue) continue;
    let value = rawValue;
    if (field.key === "tax_rate" || field.key === "gross_margin") {
      const normalized = normalizeCommercialRate(rawValue, field.key);
      if (normalized == null) {
        throw new Error(field.key === "gross_margin"
          ? "Gross margin must be at least 0% and below 100%."
          : "Tax rate must be a decimal fraction from 0 to 1 (for example 0.0825).");
      }
      value = normalized;
    } else if (field.key === "tax_basis") {
      const normalized = normalizeTaxBasis(rawValue);
      if (!normalized) {
        throw new Error(
          "Tax basis can only record a no-tax decision.",
        );
      }
      value = normalized;
    }
    const currency = field.monetary ? entry.currency.trim() : "";
    out[field.key] = currency ? { value, currency } : { value };
  }
  return out;
}

function hasTermValues(form?: CommercialTermsForm | null): boolean {
  if (!form) return false;
  return COMMERCIAL_TERM_FIELDS.some((field) => {
    const entry = form[field.key];
    if (!entry) return false;
    if (field.key === "service_unit_price") {
      return Boolean(
        entry.value.trim() || entry.currency.trim() || entry.unit.trim());
    }
    return Boolean(entry.value.trim());
  });
}

/**
 * Commercial terms need a real typed context on the server. Applies-to labels
 * alone are not context, so only customer or qualification satisfy this.
 */
function hasTypedLessonScope(
  customer: string,
  qualification: string,
): boolean {
  return customer.trim().length > 0 || qualification.trim().length > 0;
}

type CommunicationGuidanceDraft = {
  communicationGuidance: boolean;
  greeting: string;
  signOff: string;
  subjectPrefix: string;
  audience: string;
  appliesTo: string;
  formatSpec: string;
  commercialTerms: CommercialTermsForm;
};

const COMMUNICATION_FORMAT_FIELDS = [
  {
    key: "greeting",
    field: "greeting",
    label: "Greeting",
    testId: "greeting",
    placeholder: "e.g. Dear mentor,",
  },
  {
    key: "signature",
    field: "signOff",
    label: "Sign-off",
    testId: "signoff",
    placeholder: "e.g. Best,",
  },
  {
    key: "subject_prefix",
    field: "subjectPrefix",
    label: "Subject prefix",
    testId: "subject-prefix",
    placeholder: "e.g. [Mentor]",
  },
] as const;

const COMMUNICATION_FORMAT_KEYS = COMMUNICATION_FORMAT_FIELDS.map(
  (field) => field.key,
);

/** Earlier saved rules used sign_off; the backend format_spec uses signature. */
const LEGACY_COMMUNICATION_FORMAT_KEYS: Record<string, string> = {
  signature: "sign_off",
};

const ACCEPTED_COMMUNICATION_FORMAT_KEYS: readonly string[] = [
  ...COMMUNICATION_FORMAT_KEYS,
  ...Object.values(LEGACY_COMMUNICATION_FORMAT_KEYS),
];

function communicationFormatValue(format: any, key: string): unknown {
  if (!format || typeof format !== "object") return undefined;
  const value = format[key];
  if (typeof value === "string") return value;
  const legacyKey = LEGACY_COMMUNICATION_FORMAT_KEYS[key];
  return legacyKey ? format[legacyKey] : undefined;
}

type CommunicationFormatField =
  typeof COMMUNICATION_FORMAT_FIELDS[number]["field"];

function stableValue(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(stableValue).join(",")}]`;
  }
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) =>
      `${JSON.stringify(key)}:${stableValue(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

type FeedbackExcerptOption = {
  messageId: string;
  index: number;
  text: string;
};

/** Only authored user passages are selectable; never a generic message body. */
function feedbackExcerptOptions(
  evidence: ConversationEvidence | null,
): FeedbackExcerptOption[] {
  const out: FeedbackExcerptOption[] = [];
  for (const message of evidence?.messages || []) {
    if (!message || message.role !== "user") continue;
    const segments = Array.isArray(message.authored_segments)
      ? message.authored_segments : [];
    segments.forEach((segment, index) => {
      const text = typeof segment === "string"
        ? segment
        : segment && typeof segment.text === "string" ? segment.text : "";
      if (text.trim()) out.push({ messageId: message.message_id, index, text });
    });
  }
  return out;
}

function communicationFormatSpec(
  draft: Pick<CommunicationGuidanceDraft, CommunicationFormatField>,
): Record<string, string> {
  const spec: Record<string, string> = {};
  for (const field of COMMUNICATION_FORMAT_FIELDS) {
    const value = draft[field.field].trim();
    if (value) spec[field.key] = value;
  }
  return spec;
}

function communicationGuidanceSummary(review: LearningReview): {
  audience: string;
  format: Record<string, string>;
} | null {
  const applies = (review.where_it_applies?.applies_to || [])
    .map((item) => String(item).toLowerCase());
  const context = review.where_it_applies?.context || {};
  const format = review.artifact_and_protocol?.format_spec || {};
  const keys = Object.keys(format);
  const supported = applies.length === 1 && applies[0] === "email"
    && typeof context.audience === "string"
    && context.audience.trim().length > 0
    && keys.length > 0
    && keys.every((key) => ACCEPTED_COMMUNICATION_FORMAT_KEYS.includes(key))
    && keys.every((key) => typeof format[key] === "string"
      && String(format[key]).trim().length > 0);
  return supported
    ? { audience: context.audience as string,
        format: format as Record<string, string> }
    : null;
}

/**
 * Keep loaded email guidance editable as ordinary fields only when the saved
 * rule uses the supported communication keys and is already guidance-only.
 */
function isCommunicationGuidanceReview(review: LearningReview): boolean {
  return Boolean(communicationGuidanceSummary(review))
    && review.method_and_assumptions?.method_status === "not_applicable"
    && !hasTermValues(commercialTermsFromReview(review.commercial_terms));
}

/**
 * Communication guidance is one exclusive format mode: the structured fields
 * replace advanced format JSON instead of mirroring it. Every saved
 * communication rule needs a real format field, an audience and email scope.
 */
function communicationGuidanceError(
  draft: CommunicationGuidanceDraft,
): string | null {
  if (!draft.communicationGuidance) return null;
  if (!draft.audience.trim()) {
    return "Audience is required for email communication guidance.";
  }
  const labels = commaList(draft.appliesTo)
    .map((item) => item.toLowerCase());
  if (labels.length !== 1 || labels[0] !== "email") {
    return "Email communication guidance applies only to email. Remove other applies-to labels.";
  }
  if (hasTermValues(draft.commercialTerms)) {
    return "Email communication guidance is guidance-only. Clear business terms or turn off communication guidance.";
  }
  if (!Object.keys(communicationFormatSpec(draft)).length) {
    return "Enter at least one email format field: greeting, sign-off or subject prefix.";
  }
  return null;
}

function CommunicationGuidanceFields({
  prefix,
  draft,
  onChange,
}: {
  prefix: string;
  draft: CommunicationGuidanceDraft;
  onChange: (
    field: CommunicationFormatField | "audience",
    value: string,
  ) => void;
}) {
  return (
    <div
      className="space-y-2 rounded border border-slate-200 p-2"
      data-testid={`${prefix}-communication-fields`}
    >
      <p className="text-slate-500">
        Enter at least one format field. These fields replace advanced format
        JSON while communication guidance is on.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="block">
          Audience (required)
          <input
            className="mt-1 w-full rounded border p-1"
            data-testid={`${prefix}-communication-audience`}
            aria-label="Audience (required)"
            required
            value={draft.audience}
            onChange={(event) => onChange("audience", event.target.value)}
            placeholder="e.g. new mentors"
          />
        </label>
        {COMMUNICATION_FORMAT_FIELDS.map((field) => (
          <label key={field.key} className="block">
            {field.label}
            <input
              className="mt-1 w-full rounded border p-1"
              data-testid={`${prefix}-communication-${field.testId}`}
              value={draft[field.field]}
              onChange={(event) => onChange(field.field, event.target.value)}
              placeholder={field.placeholder}
            />
          </label>
        ))}
      </div>
      <p className="text-slate-500">
        Formatting guidance only. Recipients are not changed.
      </p>
    </div>
  );
}

function CommercialTermsFields({
  prefix,
  terms,
  showServiceUnitPrice = false,
  effectiveFrom,
  effectiveTo,
  onChange,
  onEffectiveDatesChange,
}: {
  prefix: string;
  terms: CommercialTermsForm;
  showServiceUnitPrice?: boolean;
  effectiveFrom: string;
  effectiveTo: string;
  onChange: (
    key: LearningCommercialTermKey,
    entry: CommercialTermFormEntry,
  ) => void;
  onEffectiveDatesChange: (next: {
    effectiveFrom: string;
    effectiveTo: string;
  }) => void;
}) {
  const fields = COMMERCIAL_TERM_FIELDS.filter((field) =>
    field.key !== "service_unit_price" || showServiceUnitPrice);
  return (
    <div className="grid grid-cols-2 gap-2">
      {fields.map((field) => {
        const label = field.formLabel || field.label;
        const entry = terms[field.key];
        return (
          <div key={field.key} className="block">
            <span>{label}</span>
            <div className="mt-1 flex gap-1">
              {field.key === "tax_basis" ? (
                <select
                  className="min-w-0 flex-1 rounded border p-1"
                  data-testid={`${prefix}-${field.testId}`}
                  aria-label={label}
                  value={entry.value}
                  onChange={(event) => onChange(field.key, {
                    ...entry,
                    value: event.target.value,
                  })}
                >
                  <option value="">Not stated</option>
                  <option value="none">No tax applies</option>
                </select>
              ) : (
                <input
                  className="min-w-0 flex-1 rounded border p-1"
                  data-testid={`${prefix}-${field.testId}`}
                  aria-label={label}
                  inputMode={field.key === "tax_rate" || field.key === "gross_margin"
                    ? "decimal"
                    : undefined}
                  value={entry.value}
                  onChange={(event) => onChange(field.key, {
                    ...entry,
                    value: event.target.value,
                  })}
                  placeholder={field.placeholder}
                />
              )}
              {field.monetary ? (
                <input
                  className="w-20 rounded border p-1"
                  data-testid={`${prefix}-${field.testId}-currency`}
                  aria-label={`${field.label} currency`}
                  value={entry.currency}
                  onChange={(event) => onChange(field.key, {
                    ...entry,
                    currency: event.target.value,
                  })}
                  placeholder="currency"
                />
              ) : null}
              {field.withUnit ? (
                <input
                  className="w-20 rounded border p-1"
                  data-testid={`${prefix}-${field.testId}-unit`}
                  aria-label={`${field.label} unit`}
                  value={entry.unit}
                  onChange={(event) => onChange(field.key, {
                    ...entry,
                    unit: event.target.value,
                  })}
                  placeholder="unit"
                />
              ) : null}
            </div>
            {field.hint ? (
              <span className="mt-1 block text-slate-500">{field.hint}</span>
            ) : null}
          </div>
        );
      })}
      {showServiceUnitPrice ? (
        <fieldset
          className="col-span-2 space-y-1 rounded border border-slate-200 p-2"
          data-testid={`${prefix}-service-unit-price-effective`}
        >
          <legend className="px-1 font-medium">
            Service unit price effective window (optional, UTC)
          </legend>
          <div className="flex flex-wrap items-end gap-2">
            <label className="min-w-0 flex-1">
              Effective from
              <input
                type="date"
                className="mt-1 w-full rounded border p-1"
                data-testid={`${prefix}-service-unit-price-effective-from`}
                aria-describedby={`${prefix}-service-unit-price-effective-hint`}
                max={effectiveTo || undefined}
                value={effectiveFrom}
                onChange={(event) => onEffectiveDatesChange({
                  effectiveFrom: event.target.value,
                  effectiveTo,
                })}
              />
            </label>
            <label className="min-w-0 flex-1">
              Effective to
              <input
                type="date"
                className="mt-1 w-full rounded border p-1"
                data-testid={`${prefix}-service-unit-price-effective-to`}
                aria-describedby={`${prefix}-service-unit-price-effective-hint`}
                min={effectiveFrom || undefined}
                value={effectiveTo}
                onChange={(event) => onEffectiveDatesChange({
                  effectiveFrom,
                  effectiveTo: event.target.value,
                })}
              />
            </label>
            {effectiveFrom || effectiveTo ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid={`${prefix}-service-unit-price-effective-clear`}
                onClick={() => onEffectiveDatesChange({
                  effectiveFrom: "",
                  effectiveTo: "",
                })}
              >
                Clear dates
              </Button>
            ) : null}
          </div>
          <p
            className="text-slate-500"
            id={`${prefix}-service-unit-price-effective-hint`}
          >
            Dates take effect at midnight UTC. Leave an open end blank.
          </p>
        </fieldset>
      ) : null}
    </div>
  );
}

type LearningEditDraft = CommunicationGuidanceDraft & {
  lesson: string;
  guidanceOnly: boolean;
  operation: string;
  concept1: string;
  column1: string;
  unit1: string;
  concept2: string;
  column2: string;
  unit2: string;
  conditions: string;
  decisionOptions: string;
  customer: string;
  qualification: string;
  effectiveFrom: string;
  effectiveTo: string;
};

function isGuidanceOnlyDraft(draft: {
  guidanceOnly: boolean;
  communicationGuidance: boolean;
}): boolean {
  return draft.guidanceOnly || draft.communicationGuidance;
}

function editDraftFromReview(review: LearningReview): LearningEditDraft {
  const method = review.method_and_assumptions.method || {};
  const inputs = Array.isArray(method.inputs) ? method.inputs : [];
  const formatSpec = review.artifact_and_protocol?.format_spec || {};
  const conditions = review.artifact_and_protocol?.conditions || {};
  const decisionOptions = review.artifact_and_protocol?.decision_options || [];
  const context = review.where_it_applies.context || {};
  const second = inputs[1] || {};
  const first = inputs[0] || {};
  const communicationGuidance = isCommunicationGuidanceReview(review);
  const formatValue = (key: string) => {
    if (!communicationGuidance) return "";
    const value = communicationFormatValue(formatSpec, key);
    return typeof value === "string" ? value : "";
  };
  return {
    lesson: review.proposed_lesson,
    communicationGuidance,
    greeting: formatValue("greeting"),
    signOff: formatValue("signature"),
    subjectPrefix: formatValue("subject_prefix"),
    audience:
      typeof context.audience === "string" ? context.audience : "",
    appliesTo: (review.where_it_applies.applies_to || []).join(", "),
    guidanceOnly: !String(method.operation || "") && !inputs.length,
    operation: String(method.operation || "sum"),
    concept1: String(first.concept || ""),
    column1: String(first.column || ""),
    unit1: String(first.unit || ""),
    concept2: String(second.concept || ""),
    column2: String(second.column || ""),
    unit2: String(second.unit || ""),
    formatSpec: Object.keys(formatSpec).length
      ? JSON.stringify(formatSpec, null, 2) : "",
    conditions: Object.keys(conditions).length
      ? JSON.stringify(conditions, null, 2) : "",
    decisionOptions: decisionOptions.join(", "),
    customer: typeof context.customer === "string" ? context.customer : "",
    qualification:
      typeof context.qualification === "string" ? context.qualification : "",
    effectiveFrom: effectiveDateInputValue(context.effective_from),
    effectiveTo: effectiveDateInputValue(context.effective_to),
    commercialTerms: commercialTermsFromReview(review.commercial_terms, {
      includeServiceUnitPrice: hasEmailSourceBinding(review),
    }),
  };
}

function contextWithDraft(
  context: Record<string, unknown>,
  draft: LearningEditDraft,
  effectiveDates: EffectiveDateContextMode = "preserve",
): Record<string, unknown> {
  const next = { ...(context || {}) };
  const customer = draft.customer.trim();
  const qualification = draft.qualification.trim();
  const audience = draft.audience.trim();
  if (customer) next.customer = customer;
  else if (typeof next.customer === "string") delete next.customer;
  if (qualification) next.qualification = qualification;
  else if (typeof next.qualification === "string") {
    delete next.qualification;
  }
  if (audience) next.audience = audience;
  else if (typeof next.audience === "string") delete next.audience;
  if (effectiveDates === "set") {
    setEffectiveDates(next, draft.effectiveFrom, draft.effectiveTo);
  } else if (effectiveDates === "clear") {
    delete next.effective_from;
    delete next.effective_to;
  }
  return next;
}

/**
 * Build the correction request from the visible edit form.
 *
 * Only fields the reviewer actually changed are sent. Everything else is
 * omitted so the server keeps the candidate's existing method assumptions,
 * references, dependencies, formatting and context byte-for-byte.
 */
function revisionPayload(
  review: LearningReview,
  initial: LearningEditDraft,
  current: LearningEditDraft,
): Record<string, unknown> | null {
  const payload: Record<string, unknown> = {};
  if (current.lesson !== initial.lesson) {
    payload.proposed_lesson = current.lesson;
  }
  if (commaList(current.appliesTo).join("|")
      !== commaList(initial.appliesTo).join("|")) {
    payload.applies_to = commaList(current.appliesTo);
  }

  const baseContext = review.where_it_applies.context || {};
  const allowServiceUnitPrice = hasEmailSourceBinding(review);
  const initialHasServicePrice = serviceUnitPriceEntered(initial.commercialTerms);
  const currentHasServicePrice = serviceUnitPriceEntered(current.commercialTerms);
  const manageEffectiveDates = allowServiceUnitPrice
    && (initialHasServicePrice || currentHasServicePrice);
  const initialEffectiveDates: EffectiveDateContextMode =
    manageEffectiveDates && initialHasServicePrice ? "set" : "preserve";
  const currentEffectiveDates: EffectiveDateContextMode =
    !manageEffectiveDates
      ? "preserve"
      : currentHasServicePrice ? "set" : "clear";
  const initialContext = contextWithDraft(
    baseContext,
    initial,
    initialEffectiveDates,
  );
  const currentContext = contextWithDraft(
    baseContext,
    current,
    currentEffectiveDates,
  );
  if (JSON.stringify(currentContext) !== JSON.stringify(initialContext)) {
    payload.context = currentContext;
  }

  // commercial_terms is one optional top-level field. Omit it completely while
  // the terms are untouched; once they change, send the complete set the
  // reviewer can see, and send {} when every saved term was explicitly cleared.
  // service_unit_price is serialized only for an email-source-bound review.
  const initialTerms = commercialTermsPayload(
    initial.commercialTerms, { allowServiceUnitPrice });
  const currentTerms = commercialTermsPayload(
    current.commercialTerms, { allowServiceUnitPrice });
  if (JSON.stringify(currentTerms) !== JSON.stringify(initialTerms)) {
    payload.commercial_terms = currentTerms;
  }

  // Structured communication fields are the only format source in that mode;
  // legacy JSON is read only while that mode is off.
  const initialFormat = initial.communicationGuidance
    ? communicationFormatSpec(initial)
    : parseObjectInput(initial.formatSpec, "Format spec");
  const currentFormat = current.communicationGuidance
    ? communicationFormatSpec(current)
    : parseObjectInput(current.formatSpec, "Format spec");
  if (stableValue(currentFormat) !== stableValue(initialFormat)) {
    payload.format_spec = currentFormat;
  }

  const initialConditions = parseObjectInput(initial.conditions, "Conditions");
  const currentConditions = parseObjectInput(current.conditions, "Conditions");
  if (JSON.stringify(currentConditions) !== JSON.stringify(initialConditions)) {
    payload.conditions = currentConditions;
  }

  const initialDecisions = commaList(initial.decisionOptions);
  const currentDecisions = commaList(current.decisionOptions);
  if (JSON.stringify(currentDecisions) !== JSON.stringify(initialDecisions)) {
    payload.decision_options = currentDecisions;
  }

  const initialGuidanceOnly = isGuidanceOnlyDraft(initial);
  const currentGuidanceOnly = isGuidanceOnlyDraft(current);
  const methodChanged = (
    currentGuidanceOnly !== initialGuidanceOnly
    || current.operation !== initial.operation
    || current.concept1 !== initial.concept1
    || current.column1 !== initial.column1
    || current.unit1 !== initial.unit1
    || current.concept2 !== initial.concept2
    || current.column2 !== initial.column2
    || current.unit2 !== initial.unit2
  );
  if (methodChanged) {
    if (currentGuidanceOnly) {
      payload.method = {};
      payload.method_status = "not_applicable";
    } else {
      if (!current.concept1.trim()) {
        throw new Error(
          "A calculation method needs at least one input concept, or tick "
          + "Guidance only.",
        );
      }
      const inputs: Array<Record<string, unknown>> = [];
      if (current.concept1) {
        inputs.push({
          concept: current.concept1,
          column: current.column1,
          unit: current.unit1,
          unit_required: true,
        });
      }
      if (current.concept2) {
        inputs.push({
          concept: current.concept2,
          column: current.column2,
          unit: current.unit2,
          unit_required: true,
        });
      }
      const baseMethod = review.method_and_assumptions.method || {};
      const operation = current.operation || "sum";
      payload.method = {
        ...baseMethod,
        intended_outcome: String(baseMethod.intended_outcome || current.lesson),
        operation,
        inputs,
        output_unit: String(
          baseMethod.output_unit || current.unit2 || current.unit1),
        transformation: String(
          baseMethod.transformation
          || (operation === "sum"
            ? "sum of the declared input"
            : "declared by the reviewer")),
      };
      payload.method_status =
        review.method_and_assumptions.method_status === "not_applicable"
          ? "explicit"
          : review.method_and_assumptions.method_status;
    }
  }

  return Object.keys(payload).length ? payload : null;
}

type ConversationLearningReviewProps = {
  threadId: string; sourceKind?: string; candidateId?: string | null;
  reviewer?: string; viewerId?: string; className?: string;
};

export function ConversationLearningReview(props: ConversationLearningReviewProps) {
  // A different conversation/candidate/viewer gets fresh local state. The
  // server remains the authority; late requests from the old view are ignored.
  const key = JSON.stringify([props.threadId, props.sourceKind || "email",
    props.candidateId || null, props.reviewer || "owner", props.viewerId || ""]);
  return <ScopedConversationLearningReview key={key} {...props} />;
}

function ScopedConversationLearningReview({
  threadId,
  sourceKind = "email",
  candidateId = null,
  reviewer = "owner",
  viewerId = "",
  className = "",
}: ConversationLearningReviewProps) {
  const [payload, setPayload] = useState<LearningCandidatePayload | null>(null);
  const [candidates, setCandidates] = useState<LearningCandidatePayload[]>([]);
  const [employees, setEmployees] = useState<LearningEmployee[]>([]);
  const [busy, setBusy] = useState(false);
  const mutationLock = useRef(false);
  const writeScope = JSON.stringify([threadId, sourceKind, candidateId, reviewer, viewerId]);
  const writeScopeRef = useRef(writeScope);
  writeScopeRef.current = writeScope;
  type UnknownChange = { scope: string; candidateId: string | null; revision: number; operationId?: string; agentId?: string };
  type ProposalIntent = { scope: string; operationId: string; agentId: string };
  const proposalIntentRef = useRef<ProposalIntent | null>(null);
  const proposalStorageKey = "atom.learning.proposal.pending.v1";
  const [unknownChange, setUnknownChange] = useState<UnknownChange | null>(null);
  const unknownChangeRef = useRef<UnknownChange | null>(null);
  const [checkingChange, setCheckingChange] = useState(false);
  const changeBlocked = busy || unknownChange?.scope === writeScope;
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [resources, setResources] = useState<Record<string, string>>({});
  const [applyValues, setApplyValues] = useState<Record<string, string>>({});
  const [applyContext, setApplyContext] = useState({
    customer: "",
    qualification: "",
  });
  const [applyResult, setApplyResult] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [editInitial, setEditInitial] = useState<LearningEditDraft | null>(null);
  const [editDraft, setEditDraft] = useState<LearningEditDraft | null>(null);
  const [editReason, setEditReason] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<LearningCandidateHistory | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyExportLoading, setHistoryExportLoading] = useState(false);
  const [historyExportError, setHistoryExportError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [feedbackEvidence, setFeedbackEvidence] = useState<ConversationEvidence | null>(null);
  const [feedbackEvidenceLoading, setFeedbackEvidenceLoading] = useState(false);
  const [feedbackEvidenceError, setFeedbackEvidenceError] = useState<string | null>(null);
  const [selectedFeedbackExcerpt, setSelectedFeedbackExcerpt] = useState<{
    messageId: string;
    index: number;
    excerpt: string;
  } | null>(null);
  const [suggestion, setSuggestion] = useState<{
    prefill: {
      lesson: string;
      greeting: string;
      signOff: string;
      subjectPrefix: string;
    };
    sourceProvenance: unknown;
    messageId: string;
    excerpt: string;
    agentId: string;
    audience: string;
    scope: string;
  } | null>(null);
  const [suggestionLoading, setSuggestionLoading] = useState(false);
  const [suggestionError, setSuggestionError] = useState<string | null>(null);
  const [suggestionNotice, setSuggestionNotice] = useState<string | null>(null);
  const [adoptedSuggestion, setAdoptedSuggestion] = useState<{
    messageId: string;
    excerpt: string;
    agentId: string;
    audience: string;
    scope: string;
    fills: Record<string, string>;
  } | null>(null);
  const [adoptedEmailLesson, setAdoptedEmailLesson] = useState<{
    threadId: string;
    sourceKind: string;
    viewerId: string;
    employeeId: string;
    communicationGuidance: boolean;
    sourceRevision: string;
    citations: Array<{
      message_id: string;
      revision: string;
      excerpt: string;
    }>;
    lesson: string;
  } | null>(null);
  const [savedEmailEvidenceCache, setSavedEmailEvidenceCache] =
    useState<SavedEmailEvidenceCache>({});
  const savedEmailEvidenceCacheRef = useRef<SavedEmailEvidenceCache>({});
  savedEmailEvidenceCacheRef.current = savedEmailEvidenceCache;
  const savedEmailEvidenceInFlightRef = useRef<Set<string>>(new Set());
  const feedbackRequestRef = useRef(0);
  const evidenceRequestRef = useRef(0);
  const savedEmailEvidenceRef = useRef(0);

  // History pages are fetched asynchronously and can land after the reviewer
  // has already moved on. Each request remembers the exact scope it was made
  // for and a monotonically increasing generation; a response is applied only
  // while it is still the current one for that same thread/source/candidate/
  // revision. Any invalidation (selection, adopted revision, thread change,
  // unmount) bumps the generation so a late page can never repopulate a
  // drawer it no longer describes.
  const historyRequestRef = useRef(0);
  const historyScopeRef = useRef("");
  const historyMountedRef = useRef(true);
  const historyScope = [
    threadId,
    sourceKind,
    payload?.review.candidate_id ?? "",
    String(payload?.review.revision ?? ""),
  ].join("\u0000");
  // Written during render on purpose: the scope must be current before any
  // already-queued promise callback can run after this commit.
  historyScopeRef.current = historyScope;

  const [draft, setDraft] = useState({
    agentId: "",
    lesson: "",
    communicationGuidance: false,
    greeting: "",
    signOff: "",
    subjectPrefix: "",
    audience: "",
    appliesTo: "pricing",
    outcome: "",
    operation: "sum",
    concept1: "amount",
    column1: "",
    unit1: "USD",
    concept2: "",
    column2: "",
    unit2: "",
    customer: "",
    qualification: "",
    effectiveFrom: "",
    effectiveTo: "",
    methodStatus: "explicit",
    guidanceOnly: false,
    formatSpec: "",
    conditions: "",
    decisionOptions: "",
    commercialTerms: blankCommercialTerms(),
  });

  /** Drop the cached page and invalidate any in-flight request for it. */
  const resetHistory = useCallback(() => {
    historyRequestRef.current += 1;
    setHistory(null);
    setHistoryError(null);
    setHistoryLoading(false);
    setHistoryExportLoading(false);
    setHistoryExportError(null);
  }, []);

  const load = useCallback(async () => {
    const requestedScope = writeScopeRef.current;
    setError(null);
    try {
      if (candidateId) {
        const single = await getLearningCandidate(
          threadId, candidateId, sourceKind);
        if (writeScopeRef.current !== requestedScope || !historyMountedRef.current) return;
        setCandidates([]);
        setPayload(single);
        return;
      }
      const rows = await listLearningCandidates(threadId, sourceKind);
      if (writeScopeRef.current !== requestedScope || !historyMountedRef.current) return;
      // Every proposal for the conversation stays selectable; nothing is
      // hidden behind the first row.
      setCandidates(rows);
      setPayload(rows[0] || null);
    } catch (err: any) {
      if (writeScopeRef.current !== requestedScope || !historyMountedRef.current) return;
      setError(errorText(err, "Could not load the learning review"));
    }
  }, [threadId, sourceKind, candidateId]);

  const selectCandidate = (nextId: string) => {
    if (mutationLock.current) return;
    const next = candidates.find(
      (row) => row.review.candidate_id === nextId);
    if (!next) return;
    setPayload(next);
    setEditing(false);
    setEditInitial(null);
    setEditDraft(null);
    setEditReason("");
    setApplyResult(null);
    resetHistory();
    setHistoryOpen(false);
    setNotice(null);
    setError(null);
  };

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    listLearningEmployees()
      .then((rows) => {
        if (cancelled) return;
        setEmployees(rows);
        setDraft((current) => current.agentId || !rows.length
          ? current
          : { ...current, agentId: rows[0].id });
      })
      .catch(() => {
        if (!cancelled) setEmployees([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    // Unmount invalidates any in-flight history page.
    historyMountedRef.current = true;
    return () => {
      historyMountedRef.current = false;
      historyRequestRef.current += 1;
      evidenceRequestRef.current += 1;
      feedbackRequestRef.current += 1;
      savedEmailEvidenceRef.current += 1;
    };
  }, []);

  const review = payload?.review;
  const savedEmailCitations = useMemo(
    () => savedEmailSourceCitations(payload),
    [payload],
  );
  const savedEmailEvidenceScope = payload?.review
    ? JSON.stringify([
        writeScope,
        payload.review.candidate_id,
        payload.review.revision,
        payload.review.email_source_binding?.source_revision ?? "",
      ])
    : "";
  // Remount the saved-source disclosure when the candidate, revision or
  // authorized binding scope changes. This resets an open <details> so a new
  // binding never inherits the previous open state and never auto-fetches; a
  // later explicit open uses only that binding's own date cache/request.
  const savedEmailDisclosureKey = payload?.review
    ? JSON.stringify([
        payload.review.candidate_id,
        payload.review.revision,
        savedEmailEvidenceScope,
      ])
    : "";
  const savedEmailEvidenceScopeRef = useRef(savedEmailEvidenceScope);
  savedEmailEvidenceScopeRef.current = savedEmailEvidenceScope;
  const missingSavedEmailCitations = useMemo(
    () => savedEmailCitations.filter((citation) =>
      !savedEmailSentAt(citation.sent_at)
      && Boolean(citation.message_id)
      && Boolean(citation.revision)),
    [savedEmailCitations],
  );
  const missingSavedEmailCitationsRef = useRef(missingSavedEmailCitations);
  missingSavedEmailCitationsRef.current = missingSavedEmailCitations;
  const savedEmailEvidenceEntry = savedEmailEvidenceScope
    ? savedEmailEvidenceCache[savedEmailEvidenceScope]
    : undefined;
  const resolvedSavedEmailCitations = useMemo(
    () => savedEmailCitations.map((citation) => {
      const savedSentAt = savedEmailSentAt(citation.sent_at);
      if (savedSentAt) return { ...citation, sent_at: savedSentAt };
      const key = citation.message_id && citation.revision
        ? savedEmailCitationKey(citation.message_id, citation.revision)
        : "";
      const verifiedSentAt = key
        ? savedEmailEvidenceEntry?.dates[key]
        : undefined;
      return verifiedSentAt
        ? { ...citation, sent_at: verifiedSentAt }
        : citation;
    }),
    [savedEmailCitations, savedEmailEvidenceEntry],
  );
  const loadMissingSavedEmailDates = useCallback((open: boolean) => {
    if (!open) return;
    const scope = savedEmailEvidenceScopeRef.current;
    const missing = missingSavedEmailCitationsRef.current;
    if (!scope || !missing.length) return;
    if (savedEmailEvidenceCacheRef.current[scope]?.loaded) return;
    if (savedEmailEvidenceInFlightRef.current.has(scope)) return;
    const requestId = savedEmailEvidenceRef.current + 1;
    savedEmailEvidenceRef.current = requestId;
    savedEmailEvidenceInFlightRef.current.add(scope);
    const requestScope = scope;
    const requestWriteScope = writeScopeRef.current;
    void (async () => {
      try {
        const evidence = await getConversationEvidence(threadId, sourceKind);
        if (!historyMountedRef.current
            || savedEmailEvidenceRef.current !== requestId
            || savedEmailEvidenceScopeRef.current !== requestScope
            || writeScopeRef.current !== requestWriteScope) return;
        const dates = verifiedSavedEmailDates(evidence, missing);
        const entry = { dates, loaded: true };
        savedEmailEvidenceCacheRef.current = {
          ...savedEmailEvidenceCacheRef.current,
          [requestScope]: entry,
        };
        setSavedEmailEvidenceCache((current) => ({
          ...current,
          [requestScope]: entry,
        }));
      } catch {
        // The persisted quotes still render when a date cannot be verified.
      } finally {
        savedEmailEvidenceInFlightRef.current.delete(requestScope);
      }
    })();
  }, [threadId, sourceKind]);
  const selectedAgentId = draft.agentId || employees[0]?.id || "";
  const feedbackScope = JSON.stringify([
    threadId,
    sourceKind,
    selectedAgentId,
    draft.audience.trim(),
    selectedFeedbackExcerpt?.messageId ?? "",
    selectedFeedbackExcerpt?.index ?? -1,
    selectedFeedbackExcerpt?.excerpt ?? "",
    feedbackEvidence?.source_revision ?? "",
  ]);
  const feedbackScopeRef = useRef(feedbackScope);
  feedbackScopeRef.current = feedbackScope;
  const feedbackExcerpts = feedbackExcerptOptions(feedbackEvidence);
  const feedbackSourceRevision =
    typeof feedbackEvidence?.source_revision === "string"
      ? feedbackEvidence.source_revision : "";
  const feedbackCanRequest = Boolean(
    selectedFeedbackExcerpt
    && selectedFeedbackExcerpt.excerpt.trim()
    && selectedFeedbackExcerpt.excerpt.length <= 500
    && feedbackSourceRevision
    && selectedAgentId
    && draft.audience.trim()
  );
  const suggestionFills = suggestion ? {
    ...(suggestion.prefill.lesson.trim() && !draft.lesson.trim()
      ? { lesson: suggestion.prefill.lesson } : {}),
    ...(suggestion.prefill.greeting.trim() && !draft.greeting.trim()
      ? { greeting: suggestion.prefill.greeting } : {}),
    ...(suggestion.prefill.signOff.trim() && !draft.signOff.trim()
      ? { signOff: suggestion.prefill.signOff } : {}),
    ...(suggestion.prefill.subjectPrefix.trim() && !draft.subjectPrefix.trim()
      ? { subjectPrefix: suggestion.prefill.subjectPrefix } : {}),
  } : {};
  const suggestionHasBlankFills = Object.keys(suggestionFills).length > 0;
  useEffect(() => {
    if (!adoptedSuggestion) return;
    const retained = Object.entries(adoptedSuggestion.fills).every(
      ([field, value]) => draft[field as keyof typeof draft] === value);
    if (!retained) {
      setAdoptedSuggestion(null);
      setSuggestionNotice(null);
    }
  }, [draft, adoptedSuggestion]);
  const unresolved = review?.unresolved_questions || [];
  const reviewEmailBound = hasEmailSourceBinding(review);
  const savedCommercialTerms: LearningCommercialTerms =
    review?.commercial_terms
    && typeof review.commercial_terms === "object"
      ? review.commercial_terms : {};
  const savedTermFields = COMMERCIAL_TERM_FIELDS.filter((field) => {
    if (field.key === "service_unit_price" && !reviewEmailBound) return false;
    const term = savedCommercialTerms[field.key];
    return Boolean(term && typeof term.value === "string" && term.value.trim());
  });
  const draftTermsEntered = hasTermValues(draft.commercialTerms);
  const draftTermsScopeMissing = draftTermsEntered
    && !hasTypedLessonScope(draft.customer, draft.qualification);
  const editTermsEntered = editDraft
    ? hasTermValues(editDraft.commercialTerms) : false;
  const editTermsScopeMissing = editDraft && editTermsEntered
    ? !hasTypedLessonScope(editDraft.customer, editDraft.qualification)
    : false;
  const communicationError = communicationGuidanceError(draft);
  const editCommunicationError = editDraft
    ? communicationGuidanceError(editDraft) : null;
  const communicationGuidanceReview = review
    ? isCommunicationGuidanceReview(review) : false;
  const emailBindingIdentity = JSON.stringify([
    threadId,
    sourceKind,
    viewerId,
    selectedAgentId,
    draft.communicationGuidance,
  ]);
  const adoptedEmailBindingIdentity = adoptedEmailLesson
    ? JSON.stringify([
        adoptedEmailLesson.threadId,
        adoptedEmailLesson.sourceKind,
        adoptedEmailLesson.viewerId,
        adoptedEmailLesson.employeeId,
        adoptedEmailLesson.communicationGuidance,
      ])
    : "";
  const emailBindingDetached = Boolean(
    adoptedEmailLesson && adoptedEmailBindingIdentity !== emailBindingIdentity,
  );
  const emailBindingScopeMissing = Boolean(
    adoptedEmailLesson
    && !emailBindingDetached
    && !hasTypedLessonScope(draft.customer, draft.qualification),
  );
  const draftEmailBound = sourceKind === "email"
    && Boolean(adoptedEmailLesson) && !emailBindingDetached;
  const draftServicePriceError = serviceUnitPriceError(draft.commercialTerms, {
    emailBound: draftEmailBound,
    qualification: draft.qualification,
    effectiveFrom: draft.effectiveFrom,
    effectiveTo: draft.effectiveTo,
  });
  const editedRateContext = editDraft
    ? contextWithDraft(review?.where_it_applies.context ?? {}, editDraft, "set")
    : {};
  const editServicePriceError = editDraft
    ? serviceUnitPriceError(editDraft.commercialTerms, {
        emailBound: reviewEmailBound,
        qualification: editDraft.qualification,
        effectiveFrom: typeof editedRateContext.effective_from === "string"
          ? editedRateContext.effective_from : "",
        effectiveTo: typeof editedRateContext.effective_to === "string"
          ? editedRateContext.effective_to : "",
      })
    : null;

  const resourceOptions = useMemo(() => {
    const out: Array<{ id: string; label: string }> = [];
    const seen = new Set<string>();
    for (const ref of review?.referenced_data_and_versions || []) {
      for (const item of ref.candidates || []) {
        if (!item.resource_id || seen.has(item.resource_id)) continue;
        seen.add(item.resource_id);
        out.push({
          id: item.resource_id,
          label: `${item.original_file_name || item.dataset_name || item.resource_id}`
            + (item.sheet ? ` / ${item.sheet}` : "")
            + (item.source_version ? ` (${item.source_version.slice(0, 8)})` : ""),
        });
      }
    }
    return out;
  }, [review]);

  const candidateOptions = useMemo(() => {
    const selectedId = payload?.review.candidate_id || "";
    const rows = candidates.slice(0, MAX_CANDIDATE_OPTIONS);
    if (selectedId
        && !rows.some((row) => row.review.candidate_id === selectedId)) {
      const selected = candidates.find(
        (row) => row.review.candidate_id === selectedId);
      if (selected) rows.push(selected);
    }
    return rows;
  }, [candidates, payload?.review.candidate_id]);

  const staleReferences = useMemo(
    () => (review?.referenced_data_and_versions || []).filter(
      (ref) => isStaleReference(ref.status)),
    [review],
  );

  const adoptCandidate = useCallback((next: LearningCandidatePayload) => {
    setPayload(next);
    setCandidates((rows) => {
      const index = rows.findIndex(
        (row) => row.review.candidate_id === next.review.candidate_id);
      if (index === -1) return [next, ...rows];
      const copy = [...rows];
      copy[index] = next;
      return copy;
    });
    // The stored ledger changed; drop the cached page so an open drawer
    // reloads once instead of showing a stale revision list.
    resetHistory();
  }, [resetHistory]);

  const loadHistory = useCallback(async (offset: number) => {
    const candidateKey = payload?.review.candidate_id;
    const revision = payload?.review.revision;
    if (!candidateKey || revision == null) return;
    const requestScope = [
      threadId,
      sourceKind,
      candidateKey,
      String(revision),
    ].join("\u0000");
    const requestId = historyRequestRef.current + 1;
    historyRequestRef.current = requestId;
    // A response may only touch state while this exact request is still the
    // newest one for the still-selected thread/source/candidate/revision and
    // the component is still mounted. Late A pages, late A errors, late
    // pagination after a switch, and pages for a superseded revision are all
    // dropped here instead of leaking into the visible drawer.
    const isCurrent = () => historyMountedRef.current
      && historyRequestRef.current === requestId
      && historyScopeRef.current === requestScope;
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const page = await getLearningCandidateHistory(
        threadId,
        candidateKey,
        { limit: HISTORY_PAGE_SIZE, offset },
        sourceKind,
      );
      if (!isCurrent()) return;
      setHistory((current) => {
        if (!offset || !current) return page;
        const seen = new Set(current.events.map((event) => event.event_id));
        const appended = page.events.filter(
          (event) => !seen.has(event.event_id));
        const merged = [...current.events, ...appended];
        return {
          ...page,
          events: merged,
          coverage: {
            ...page.coverage,
            // Coverage describes the rows actually shown, not just this page.
            offset: current.coverage.offset,
            returned: merged.length,
          },
        };
      });
    } catch (err: any) {
      if (!isCurrent()) return;
      setHistoryError(errorText(err, "Could not load the revision history"));
    } finally {
      if (isCurrent()) setHistoryLoading(false);
    }
  }, [payload?.review.candidate_id, payload?.review.revision, threadId, sourceKind]);

  async function exportHistory() {
    const candidateKey = payload?.review.candidate_id;
    if (!candidateKey || historyExportLoading) return;
    const scope = historyScopeRef.current;
    const isCurrent = () => historyMountedRef.current && historyScopeRef.current === scope;
    setHistoryExportLoading(true);
    setHistoryExportError(null);
    try {
      const saved = await exportLearningCandidateHistory(threadId, candidateKey, sourceKind);
      if (!isCurrent()) return;
      if (saved.candidate_id !== candidateKey || saved.thread_id !== threadId
          || saved.source_kind !== sourceKind || !saved.read_only) {
        throw new Error("The download does not match this learning history.");
      }
      const blob = new Blob([JSON.stringify(saved, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      try {
        link.href = url;
        link.download = "learning-revision-history.json";
        link.click();
      } finally {
        URL.revokeObjectURL(url);
      }
    } catch (err: unknown) {
      if (isCurrent()) setHistoryExportError(errorText(err, "Could not download the revision history"));
    } finally {
      if (isCurrent()) setHistoryExportLoading(false);
    }
  }

  useEffect(() => {
    // Explicit opening only: the review itself issues no history request.
    if (historyOpen && payload?.review && !history
        && !historyLoading && !historyError) {
      void loadHistory(0);
    }
  }, [historyOpen, payload, history, historyLoading, historyError, loadHistory]);

  const resetFeedback = () => {
    evidenceRequestRef.current += 1;
    feedbackRequestRef.current += 1;
    setFeedbackEvidence(null);
    setFeedbackEvidenceLoading(false);
    setFeedbackEvidenceError(null);
    setSelectedFeedbackExcerpt(null);
    setSuggestion(null);
    setSuggestionLoading(false);
    setSuggestionError(null);
    setSuggestionNotice(null);
    setAdoptedSuggestion(null);
  };

  const invalidateSuggestion = () => {
    feedbackRequestRef.current += 1;
    setSuggestion(null);
    setSuggestionLoading(false);
    setSuggestionError(null);
    setSuggestionNotice(null);
    setAdoptedSuggestion(null);
  };

  const loadFeedbackEvidence = async () => {
    if (sourceKind !== "native_chat" || feedbackEvidenceLoading) return;
    invalidateSuggestion();
    const requestScope = writeScopeRef.current;
    const requestId = evidenceRequestRef.current + 1;
    evidenceRequestRef.current = requestId;
    setFeedbackEvidence(null);
    setFeedbackEvidenceError(null);
    setSelectedFeedbackExcerpt(null);
    setFeedbackEvidenceLoading(true);
    try {
      const evidence = await getConversationEvidence(threadId, sourceKind);
      if (!historyMountedRef.current
          || evidenceRequestRef.current !== requestId
          || writeScopeRef.current !== requestScope) return;
      setFeedbackEvidence(evidence);
    } catch (err: any) {
      if (!historyMountedRef.current
          || evidenceRequestRef.current !== requestId
          || writeScopeRef.current !== requestScope) return;
      setFeedbackEvidenceError(
        errorText(err, "Could not load feedback. You can keep drafting manually."),
      );
    } finally {
      if (historyMountedRef.current
          && evidenceRequestRef.current === requestId
          && writeScopeRef.current === requestScope) {
        setFeedbackEvidenceLoading(false);
      }
    }
  };

  const requestFeedbackSuggestion = async () => {
    if (sourceKind !== "native_chat" || suggestionLoading) return;
    if (!feedbackEvidence) {
      await loadFeedbackEvidence();
      return;
    }
    const selected = selectedFeedbackExcerpt;
    const agentId = selectedAgentId;
    const audience = draft.audience.trim();
    const sourceRevision = feedbackSourceRevision;
    if (!selected || !feedbackCanRequest || !agentId || !audience
        || !sourceRevision) return;
    const requestScope = feedbackScopeRef.current;
    const requestWriteScope = writeScopeRef.current;
    const requestId = feedbackRequestRef.current + 1;
    feedbackRequestRef.current = requestId;
    setSuggestion(null);
    setSuggestionError(null);
    setSuggestionNotice(null);
    // Another preview does not discard an adopted citation while its text
    // remains in the draft, even if this request later fails or is empty.
    setSuggestionLoading(true);
    try {
      const response: CommunicationSuggestion | undefined =
        await suggestCommunicationFromFeedback({
          thread_id: threadId,
          source_kind: "native_chat",
          agent_id: agentId,
          message_id: selected.messageId,
          excerpt: selected.excerpt,
          source_revision: sourceRevision,
          audience,
        });
      if (!historyMountedRef.current
          || feedbackRequestRef.current !== requestId
          || feedbackScopeRef.current !== requestScope) return;
      const prefill = response?.available === false ? null : response?.prefill;
      const format = prefill?.format_spec;
      const lesson = typeof prefill?.proposed_lesson === "string"
        ? prefill.proposed_lesson : "";
      const greeting = typeof format?.greeting === "string"
        ? format.greeting : "";
      const signatureValue = communicationFormatValue(format, "signature");
      const signOff = typeof signatureValue === "string"
        ? signatureValue : "";
      const subjectPrefix = typeof format?.subject_prefix === "string"
        ? format.subject_prefix : "";
      if (!lesson.trim() && !greeting.trim()
          && !signOff.trim() && !subjectPrefix.trim()) {
        setSuggestion(null);
        setSuggestionNotice(
          "No suggestion is available from this feedback. You can keep drafting manually.",
        );
        return;
      }
      setSuggestion({
        prefill: { lesson, greeting, signOff, subjectPrefix },
        sourceProvenance: response?.source_provenance,
        messageId: selected.messageId,
        excerpt: selected.excerpt,
        agentId,
        audience,
        scope: requestWriteScope,
      });
    } catch (err: any) {
      if (!historyMountedRef.current
          || feedbackRequestRef.current !== requestId
          || feedbackScopeRef.current !== requestScope) return;
      setSuggestion(null);
      setSuggestionError(
        errorText(err, "Could not get a suggestion. You can keep drafting manually."),
      );
    } finally {
      if (historyMountedRef.current
          && feedbackRequestRef.current === requestId
          && feedbackScopeRef.current === requestScope) {
        setSuggestionLoading(false);
      }
    }
  };

  const applySuggestion = () => {
    if (!suggestion) return;
    const fills: Partial<typeof draft> = {};
    if (suggestion.prefill.lesson.trim() && !draft.lesson.trim()) {
      fills.lesson = suggestion.prefill.lesson;
    }
    if (suggestion.prefill.greeting.trim() && !draft.greeting.trim()) {
      fills.greeting = suggestion.prefill.greeting;
    }
    if (suggestion.prefill.signOff.trim() && !draft.signOff.trim()) {
      fills.signOff = suggestion.prefill.signOff;
    }
    if (suggestion.prefill.subjectPrefix.trim() && !draft.subjectPrefix.trim()) {
      fills.subjectPrefix = suggestion.prefill.subjectPrefix;
    }
    if (!Object.keys(fills).length) return;
    const adoptedFills: Record<string, string> = {};
    for (const [field, value] of Object.entries(fills)) {
      if (typeof value === "string") adoptedFills[field] = value;
    }
    setDraft({ ...draft, ...fills });
    setAdoptedSuggestion({
      messageId: suggestion.messageId,
      excerpt: suggestion.excerpt,
      agentId: suggestion.agentId,
      audience: suggestion.audience,
      scope: suggestion.scope,
      fills: adoptedFills,
    });
    setSuggestionNotice(
      "Suggestion applied to blank fields. Nothing is saved until you draft "
      + "the candidate.",
    );
  };

  const clearProposalIntent = (scope: string) => {
    if (proposalIntentRef.current?.scope === scope) proposalIntentRef.current = null;
    if (!viewerId) return;
    try {
      const stored = JSON.parse(sessionStorage.getItem(proposalStorageKey) || "null");
      if (stored?.scope === scope) sessionStorage.removeItem(proposalStorageKey);
    } catch { /* No browser state grants permission or certifies success. */ }
  };
  useEffect(() => {
    if (!viewerId) return;
    try {
      const stored = JSON.parse(sessionStorage.getItem(proposalStorageKey) || "null");
      if (!stored) return;
      if (stored.scope !== writeScope || !/^[A-Za-z0-9_-]{1,128}$/.test(stored.operationId || "")
          || typeof stored.agentId !== "string" || !stored.agentId) {
        sessionStorage.removeItem(proposalStorageKey);
        return;
      }
      const intent = { scope: writeScope, operationId: stored.operationId, agentId: stored.agentId };
      proposalIntentRef.current = intent;
      const pending: UnknownChange = { ...intent, candidateId: null, revision: 1 };
      unknownChangeRef.current = pending;
      setUnknownChange(pending);
      setError("Confirmation is unavailable. Check the original change before another decision.");
    } catch { /* Malformed locators cannot authorize or trigger a write. */ }
  }, [writeScope, viewerId]);

  const currentWrite = (scope: string) => historyMountedRef.current && writeScopeRef.current === scope;
  const startMutation = () => {
    if (mutationLock.current || unknownChangeRef.current?.scope === writeScopeRef.current) return false;
    mutationLock.current = true;
    setNotice(null);
    setBusy(true);
    return true;
  };
  const mutationFailure = (err: any, fallback: string, scope: string, id: string | null, sent: boolean) => {
    if (!currentWrite(scope)) return;
    const response = err?.response || err?.technical?.response;
    const data = response?.data || response;
    const detail = data?.detail ?? data;
    if (sent && (detail?.verification?.effect === "unknown" || (!response) || response?.status >= 500)) {
      // Keep only the original read locator; never resend the write here.
      const returnedId = typeof detail?.candidate_id === "string" ? detail.candidate_id : null;
      const pending = { ...(id === null && proposalIntentRef.current?.scope === scope ? proposalIntentRef.current : {}), scope, candidateId: id || returnedId,
        revision: Number.isInteger(detail?.revision) ? detail.revision : (review?.revision || 1) };
      unknownChangeRef.current = pending;
      setUnknownChange(pending);
      setError("Confirmation is unavailable. Check the original change before another decision.");
      return;
    }
    if (id === null) clearProposalIntent(scope);
    if (detail?.error === "AUTHORITY_CHANGED") {
      setError("Your access changed. Reload the conversation before another decision.");
      return;
    }
    setError(errorText(err, fallback));
  };
  const checkOriginalChange = async () => {
    const pending = unknownChangeRef.current;
    if (!pending || !currentWrite(pending.scope) || checkingChange) return;
    setCheckingChange(true);
    try {
      if (!pending.candidateId && !pending.operationId) {
        const rows = await listLearningCandidates(threadId, sourceKind);
        if (!currentWrite(pending.scope) || unknownChangeRef.current !== pending) return;
        setCandidates(rows);
        setPayload(rows[0] || null);
        setError("The proposal identity is unavailable. Inspect the conversation's saved candidates; do not repeat the original proposal.");
        // A list is not proof of this unknown creation. Keep the write block.
        return;
      }
      const fresh = pending.operationId && pending.agentId
        ? await getLearningProposalIntent(threadId, pending.operationId, pending.agentId, sourceKind)
        : await getLearningCandidate(threadId, pending.candidateId!, sourceKind);
      if (!currentWrite(pending.scope) || unknownChangeRef.current !== pending) return;
      if ((pending.candidateId && fresh?.review?.candidate_id !== pending.candidateId) ||
          !fresh?.review?.candidate_id ||
          (pending.operationId && (fresh?.candidate?.agent_id !== pending.agentId ||
            (viewerId && fresh?.candidate?.created_by !== viewerId))) ||
          !Number.isInteger(fresh.review.revision) || fresh.review.revision < pending.revision ||
          fresh?.candidate?.thread_id !== threadId || fresh?.candidate?.source_kind !== sourceKind) {
        throw new Error("The original candidate could not be verified");
      }
      adoptCandidate(fresh);
      clearProposalIntent(pending.scope);
      unknownChangeRef.current = null;
      setUnknownChange(null);
      setError(null);
      setNotice("Current candidate loaded. Review its saved state before another change.");
    } catch {
      if (currentWrite(pending.scope)) setError("Confirmation is still unavailable. The original change has not been resent.");
    } finally {
      if (historyMountedRef.current) setCheckingChange(false);
    }
  };

  const adoptEmailLessonDraft = (adoption: EmailLessonDraftAdoption) => {
    if (sourceKind !== "email" || draft.communicationGuidance
        || draft.lesson.trim()) return;
    const statement = adoption.statement.trim() ? adoption.statement : "";
    const sourceRevision = adoption.sourceRevision.trim();
    if (!statement.trim() || !sourceRevision) return;
    const citations = adoption.citations.map((citation) => ({
      message_id: citation.message_id,
      revision: citation.revision,
      excerpt: citation.excerpt,
    }));
    setDraft({
      ...draft,
      lesson: statement,
      guidanceOnly: true,
    });
    setAdoptedEmailLesson({
      threadId,
      sourceKind,
      viewerId,
      employeeId: selectedAgentId,
      communicationGuidance: draft.communicationGuidance,
      sourceRevision,
      citations,
      lesson: statement,
    });
    setError(null);
  };

  const discardAdoptedEmailLesson = () => {
    const adopted = adoptedEmailLesson;
    if (!adopted) return;
    const unchanged = draft.lesson === adopted.lesson;
    setAdoptedEmailLesson(null);
    setDraft({
      ...draft,
      ...(unchanged ? { lesson: "" } : {}),
      effectiveFrom: "",
      effectiveTo: "",
      commercialTerms: {
        ...draft.commercialTerms,
        service_unit_price: { value: "", currency: "", unit: "" },
      },
    });
    setNotice(unchanged
      ? "Adopted email draft discarded. Its unchanged lesson text was removed."
      : "Adopted email draft discarded. Your edited lesson text was kept as a manual draft.");
    setError(null);
  };

  const create = async () => {
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = null;
    let sent = false;
    setError(null);
    try {
      const inputs = [
        {
          concept: draft.concept1,
          column: draft.column1,
          unit: draft.unit1,
          unit_required: true,
        },
        ...(draft.concept2
          ? [{
              concept: draft.concept2,
              column: draft.column2,
              unit: draft.unit2,
              unit_required: true,
            }]
          : []),
      ];
      const communicationProblem = communicationGuidanceError(draft);
      if (communicationProblem) throw new Error(communicationProblem);
      const formatSpec = draft.communicationGuidance
        ? communicationFormatSpec(draft)
        : parseObjectInput(draft.formatSpec, "Format spec");
      const conditions = parseObjectInput(draft.conditions, "Conditions");
      const decisionOptions = commaList(draft.decisionOptions);
      if (draftServicePriceError) throw new Error(draftServicePriceError);
      const emailBound = sourceKind === "email"
        && Boolean(adoptedEmailLesson) && !emailBindingDetached;
      const commercialTerms = commercialTermsPayload(draft.commercialTerms, {
        allowServiceUnitPrice: emailBound,
      });
      const typedCustomer = draft.customer.trim();
      const typedQualification = draft.qualification.trim();
      const typedAudience = draft.audience.trim();
      const guidanceOnly = isGuidanceOnlyDraft(draft);
      if (Object.keys(commercialTerms).length
          && !hasTypedLessonScope(typedCustomer, typedQualification)) {
        throw new Error(
          "Business terms need a customer or qualification as typed scope.",
        );
      }
      if (adoptedEmailLesson && emailBindingDetached) {
        throw new Error(
          "This email lesson draft no longer matches the conversation, viewer, "
          + "employee or email guidance setting. Discard it to keep the text "
          + "as a manual lesson.",
        );
      }
      if (adoptedEmailLesson && !hasTypedLessonScope(
        typedCustomer, typedQualification)) {
        throw new Error(
          "Email lesson drafts need an existing customer or qualification "
          + "as typed scope.",
        );
      }
      const emailBinding = adoptedEmailLesson ? adoptedEmailLesson : null;
      const draftContext: Record<string, unknown> = draft.communicationGuidance
        ? { audience: typedAudience }
        : {
            ...(typedCustomer ? { customer: typedCustomer } : {}),
            ...(typedQualification
              ? { qualification: typedQualification } : {}),
          };
      if (!draft.communicationGuidance && emailBound
          && serviceUnitPriceEntered(draft.commercialTerms)) {
        setEffectiveDates(
          draftContext,
          draft.effectiveFrom,
          draft.effectiveTo,
        );
      }
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      const operationId = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
      const intent = { scope: requestScope, operationId, agentId: selectedAgentId };
      // Persist only the opaque scoped locator, before the possible effect.
      if (viewerId) sessionStorage.setItem(proposalStorageKey, JSON.stringify(intent));
      proposalIntentRef.current = intent;
      const authority = adoptedSuggestion
        && adoptedSuggestion.scope === requestScope
        && adoptedSuggestion.agentId === selectedAgentId
        && adoptedSuggestion.audience === draft.audience.trim()
        && Object.entries(adoptedSuggestion.fills).every(
          ([field, value]) => draft[field as keyof typeof draft] === value)
        ? adoptedSuggestion : null;
      sent = true;
      const created = await createLearningCandidate({
        operation_id: operationId,
        thread_id: threadId,
        source_kind: sourceKind,
        agent_id: selectedAgentId,
        proposed_lesson: draft.lesson,
        applies_to: commaList(draft.appliesTo),
        context: draftContext,
        ...(Object.keys(formatSpec).length
          ? { format_spec: formatSpec } : {}),
        ...(Object.keys(conditions).length
          ? { conditions } : {}),
        ...(decisionOptions.length
          ? { decision_options: decisionOptions } : {}),
        ...(authority
          ? {
              authority_message_id: authority.messageId,
              authority_excerpt: authority.excerpt,
            } : {}),
        ...(emailBinding
          ? {
              email_source_binding: {
                source_revision: emailBinding.sourceRevision,
                citations: emailBinding.citations.map((citation) => ({
                  message_id: citation.message_id,
                  revision: citation.revision,
                  excerpt: citation.excerpt,
                })),
              },
            }
          : {}),
        ...(Object.keys(commercialTerms).length
          ? { commercial_terms: commercialTerms } : {}),
        ...(guidanceOnly
          ? { method: {}, method_status: "not_applicable" }
          : {
              method: {
                intended_outcome: draft.outcome || draft.lesson,
                operation: draft.operation,
                inputs,
                output_unit: draft.unit2 || draft.unit1,
                transformation: draft.operation === "sum"
                  ? "sum of the declared input"
                  : "declared by the reviewer",
              },
              method_status: draft.methodStatus,
            }),
      });
      if (!currentWrite(requestScope)) return;
      clearProposalIntent(requestScope);
      resetFeedback();
      setAdoptedEmailLesson(null);
      setPayload(created);
      setCandidates((rows) => [created, ...rows]);
      setNotice("Candidate drafted. Resolve the remaining questions before confirmation.");
    } catch (err: any) {
      mutationFailure(err, "Could not draft the candidate", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const resolve = async (dep: LearningReview["unresolved_questions"][number]) => {
    if (!review) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    try {
      const resourceId = resources[dep.dependency_id] || "";
      const answer = answers[dep.dependency_id] || "";
      sent = true;
      const resolved = await resolveLearningDependency(
        threadId,
        review.candidate_id,
        {
          dependency_id: dep.dependency_id,
          resource_id: resourceId,
          ...dependencyAnswer(dep, answer),
          confirmed_by: reviewer,
          expected_revision: review.revision,
          expected_status: review.status,
        },
        sourceKind,
      );
      if (!currentWrite(requestScope)) return;
      setPayload(resolved);
      setCandidates((rows) => rows.map((row) =>
        row.review.candidate_id === resolved.review.candidate_id
          ? resolved : row));
      resetHistory();
      setNotice("Answer recorded. The candidate needs review again.");
    } catch (err: any) {
      mutationFailure(err, "Could not resolve the question", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const confirm = async () => {
    if (!review) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    try {
      sent = true;
      const confirmed = await confirmLearningCandidate(
        threadId, review.candidate_id, reviewer, review.revision, sourceKind,
        review.status);
      if (!currentWrite(requestScope)) return;
      adoptCandidate(confirmed);
      setNotice("Review confirmed. Promotion will bind this exact revision and digest.");
    } catch (err: any) {
      mutationFailure(err, "Could not confirm the review", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const promote = async () => {
    if (!review) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    try {
      sent = true;
      const promoted = await promoteLearningCandidate(
        threadId, review.candidate_id, reviewer,
        review.revision, review.digest, sourceKind, review.status);
      if (!currentWrite(requestScope)) return;
      setNotice(`Lesson promoted (${promoted.lesson_id}).`);
      await load();
      resetHistory();
    } catch (err: any) {
      mutationFailure(err, "Could not promote the lesson", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const apply = async () => {
    if (!review) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    setApplyResult(null);
    try {
      const method = review.method_and_assumptions.method || {};
      const row: Record<string, string> = {};
      for (const input of method.inputs || []) {
        const column = String(input.column || input.concept || "");
        if (column) row[column] = applyValues[input.concept] || "";
      }
      sent = true;
      const applied = await applyLearningCandidate(
        threadId, review.candidate_id, [row], {},
        {
          ...(applyContext.customer
            ? { customer: applyContext.customer } : {}),
          ...(applyContext.qualification
            ? { qualification: applyContext.qualification } : {}),
        },
        sourceKind);
      if (!currentWrite(requestScope)) return;
      setApplyResult(
        `${applied.result.value} ${applied.result.unit || ""}`.trim());
    } catch (err: any) {
      mutationFailure(err, "Could not apply the approved method", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const reject = async () => {
    if (!review) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    try {
      sent = true;
      const rejected = await rejectLearningCandidate(
        threadId, review.candidate_id, reviewer, "Rejected in review",
        sourceKind, review.revision, review.status);
      if (!currentWrite(requestScope)) return;
      adoptCandidate(rejected);
      setNotice("Proposal rejected. No lesson was written.");
    } catch (err: any) {
      mutationFailure(err, "Could not reject the proposal", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  const beginEdit = () => {
    if (!review) return;
    const initial = editDraftFromReview(review);
    setEditInitial(initial);
    setEditDraft({ ...initial });
    setEditReason("");
    setEditing(true);
    setError(null);
    setNotice(null);
  };

  const cancelEdit = () => {
    setEditing(false);
    setEditInitial(null);
    setEditDraft(null);
    setEditReason("");
    setError(null);
    setNotice("Edit cancelled. Nothing was saved.");
  };

  const saveRevision = async () => {
    if (!review || !editInitial || !editDraft) return;
    const requestScope = writeScopeRef.current;
    if (!startMutation()) return;
    const originalCandidateId: string | null = review?.candidate_id || null;
    let sent = false;
    setError(null);
    setNotice(null);
    try {
      // A correction still goes through the existing revision boundary below:
      // no last format field may be cleared, and scope changes require a new
      // revision/confirmation rather than a direct write.
      const communicationProblem = communicationGuidanceError(editDraft);
      if (communicationProblem) throw new Error(communicationProblem);
      if (editServicePriceError) throw new Error(editServicePriceError);
      const body = revisionPayload(review, editInitial, editDraft);
      const bodyTerms = body?.commercial_terms;
      if (bodyTerms && typeof bodyTerms === "object"
          && Object.keys(bodyTerms).length
          && !hasTypedLessonScope(editDraft.customer, editDraft.qualification)) {
        throw new Error(
          "Business terms need a customer or qualification as typed scope.",
        );
      }
      const reason = editReason.trim();
      if (!body) {
        setNotice(reason
          ? "The reason is optional and did not change the lesson. Change "
            + "the lesson or leave the reason blank; nothing was saved."
          : "No changes to save.");
        return;
      }
      const wasApproved = review.status === "confirmed"
        || review.status === "promoted";
      sent = true;
      const revised = await reviseLearningCandidate(
        threadId,
        review.candidate_id,
        {
          ...body,
          // Optional: an empty reason is omitted, never defaulted.
          ...(reason ? { reason } : {}),
          expected_revision: review.revision,
          expected_status: review.status,
        },
        sourceKind,
      );
      if (!currentWrite(requestScope)) return;
      adoptCandidate(revised);
      setEditing(false);
      setEditInitial(null);
      setEditDraft(null);
      setEditReason("");
      setNotice(
        `Revision ${revised.review.revision} saved (${revised.review.status.replace(/_/g, " ")}).`
        + (reason ? " The reason was recorded with this revision." : "")
        + (wasApproved
          ? " The previous confirmation was cleared; confirm this revision again before promotion."
          : ""),
      );
    } catch (err: any) {
      mutationFailure(err, "Could not save the revision", requestScope, originalCandidateId, sent);
    } finally {
      mutationLock.current = false;
      if (historyMountedRef.current) setBusy(false);
    }
  };

  useEffect(() => {
    setEditing(false);
    setEditInitial(null);
    setEditDraft(null);
    setEditReason("");
    resetHistory();
    setHistoryOpen(false);
  }, [threadId, sourceKind, candidateId, resetHistory]);

  return (
    <section className={`space-y-3 text-xs ${className}`} data-testid="conversation-learning-review">
      {unknownChange?.scope === writeScope ? (
        <div className="rounded border border-amber-200 p-2" role="status">
          <p>The previous change is unconfirmed. It will not be resubmitted automatically.</p>
          <Button size="sm" variant="outline" disabled={busy || checkingChange} onClick={checkOriginalChange}>
            {checkingChange ? "Checking…" : "Check original change"}
          </Button>
        </div>
      ) : null}
      {error ? (
        <p className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-700" data-testid="learning-error">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="rounded border border-emerald-200 bg-emerald-50 p-2 text-emerald-700" data-testid="learning-notice">
          {notice}
        </p>
      ) : null}

      {candidates.length > 1 ? (
        <div
          className="flex flex-wrap items-center gap-2 rounded border bg-white p-2"
          data-testid="learning-candidates"
        >
          <label className="flex items-center gap-2">
            Proposal
            <select
              className="rounded border p-1"
              data-testid="learning-candidate-select"
              value={payload?.review.candidate_id || ""}
              onChange={(event) => selectCandidate(event.target.value)}
            >
              {candidateOptions.map((row) => (
                <option
                  key={row.review.candidate_id}
                  value={row.review.candidate_id}
                >
                  {`${row.review.status.replace(/_/g, " ")} · revision `
                    + `${row.review.revision} · `
                    + `${row.review.proposed_lesson.slice(0, 60)}`}
                </option>
              ))}
            </select>
          </label>
          <span className="text-slate-500">
            {candidates.length > MAX_CANDIDATE_OPTIONS
              ? `Showing ${candidateOptions.length} of ${candidates.length} proposals; the selected one is always included.`
              : `${candidates.length} proposals for this conversation.`}
          </span>
        </div>
      ) : null}

      {!review ? (
        <div className="space-y-2 rounded border bg-slate-50 p-3" data-testid="learning-draft-form">
          <p className="font-semibold">Draft a lesson from this conversation</p>
          <label className="block">
            Employee
            <select
              className="mt-1 w-full rounded border p-1"
              data-testid="learning-employee-select"
              value={selectedAgentId}
              onChange={(event) => {
                invalidateSuggestion();
                setDraft({ ...draft, agentId: event.target.value });
              }}
            >
              <option value="">Select an employee</option>
              {employees.map((employee) => (
                <option key={employee.id} value={employee.id}>
                  {employee.name}
                  {employee.status ? ` · ${employee.status}` : ""}
                </option>
              ))}
            </select>
            {!employees.length ? (
              <span className="mt-1 block text-slate-500">
                No authorized employees in this workspace.
              </span>
            ) : null}
          </label>
          {sourceKind === "email" && !candidateId ? (
            <EmailThreadFactPreview
              key={JSON.stringify([threadId, selectedAgentId, viewerId])}
              threadId={threadId}
              selectedAgentId={selectedAgentId}
              viewerId={viewerId}
              existingLessonText={draft.lesson}
              lessonDraftBlockedReason={draft.communicationGuidance
                ? "Turn off email communication guidance before using an email fact as a lesson draft."
                : undefined}
              onUseAsLessonDraft={adoptEmailLessonDraft}
            />
          ) : null}
          <label className="block">
            Proposed lesson
            <textarea
              className="mt-1 w-full rounded border p-1"
              data-testid="learning-lesson-input"
              value={draft.lesson}
              onChange={(event) => setDraft({ ...draft, lesson: event.target.value })}
              rows={2}
            />
          </label>
          {adoptedEmailLesson ? (
            <div
              className={emailBindingDetached
                ? "space-y-2 rounded border border-amber-300 bg-amber-50 p-2 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
                : "space-y-2 rounded border border-sky-200 bg-sky-50 p-2 text-slate-700 dark:border-sky-800 dark:bg-sky-950 dark:text-slate-200"}
              data-testid="learning-email-draft-binding"
            >
              <p className="font-semibold" data-testid="learning-email-draft-binding-title">
                {emailBindingDetached
                  ? "Email lesson draft can no longer be sent"
                  : "Email lesson draft adopted"}
              </p>
              <p data-testid="learning-email-draft-binding-source">
                {adoptedEmailLesson.citations.length} source citation(s) kept from the email preview.
              </p>
              <p>
                Use Draft candidate, then Confirm, then Promote in review.
                Creating the candidate does not confirm or promote it.
              </p>
              {emailBindingDetached ? (
                <p role="alert" data-testid="learning-email-draft-binding-detached" className="font-medium">
                  This draft no longer matches the conversation, viewer, employee
                  or email guidance setting. Discard it to keep the lesson text
                  as a manual draft.
                </p>
              ) : emailBindingScopeMissing ? (
                <p role="status" data-testid="learning-email-draft-scope-hint">
                  Enter an existing customer or qualification as typed scope above
                  before drafting. The suggestion's scope label is not guessed or
                  applied automatically.
                </p>
              ) : null}
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid="learning-email-draft-discard"
                disabled={changeBlocked}
                onClick={discardAdoptedEmailLesson}
              >
                Discard adopted draft
              </Button>
            </div>
          ) : null}
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              data-testid="learning-communication-mode"
              checked={draft.communicationGuidance}
              onChange={(event) => {
                resetFeedback();
                setDraft({
                  ...draft,
                  communicationGuidance: event.target.checked,
                  ...(event.target.checked ? { appliesTo: "email" } : {}),
                });
              }}
            />
            Email communication guidance
          </label>
          {draft.communicationGuidance ? (
            <>
              <p className="text-slate-500">
                Teaches email wording and format only. Recipients stay unchanged.
              </p>
              <CommunicationGuidanceFields
                prefix="learning"
                draft={draft}
                onChange={(field, value) => {
                  if (field === "audience") invalidateSuggestion();
                  setDraft({
                    ...draft,
                    [field]: value,
                  });
                }}
              />
              {communicationError ? (
                <p
                  className="text-amber-700"
                  data-testid="learning-communication-hint"
                  role="status"
                >
                  {communicationError}
                </p>
              ) : null}
              {sourceKind === "native_chat" ? (
                <div
                  className="space-y-2 rounded border border-sky-200 bg-sky-50 p-2"
                  data-testid="learning-feedback-suggestion"
                >
                  <p className="font-semibold">Suggest from feedback (optional)</p>
                  <p className="text-slate-500">
                    Choose one authored passage (up to 500 characters). Only the
                    selected passage is sent; nothing is saved until you draft
                    the candidate.
                  </p>
                  {feedbackEvidence ? (
                    feedbackExcerpts.length ? (
                      <ul className="space-y-2" data-testid="learning-feedback-excerpts">
                        {feedbackExcerpts.map((option) => {
                          const tooLong = option.text.length > 500;
                          const selected =
                            selectedFeedbackExcerpt?.messageId === option.messageId
                            && selectedFeedbackExcerpt.index === option.index;
                          return (
                            <li key={`${option.messageId}-${option.index}`}>
                              <label className="flex items-start gap-2">
                                <input
                                  type="radio"
                                  name="learning-feedback-excerpt"
                                  data-testid={`learning-feedback-excerpt-${option.messageId}-${option.index}`}
                                  checked={selected}
                                  disabled={tooLong}
                                  onChange={() => {
                                    invalidateSuggestion();
                                    setSelectedFeedbackExcerpt({
                                      messageId: option.messageId,
                                      index: option.index,
                                      excerpt: option.text,
                                    });
                                  }}
                                />
                                <span>{option.text}</span>
                              </label>
                              <span className="ml-5 block text-slate-500">
                                {option.text.length}/500 characters
                                {tooLong
                                  ? " — too long to send; choose a shorter authored passage."
                                  : ""}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                    ) : (
                      <p data-testid="learning-feedback-empty">
                        No authored user passages were found. You can keep drafting manually.
                      </p>
                    )
                  ) : null}
                  {feedbackEvidence
                    && !feedbackSourceRevision
                    && feedbackExcerpts.length ? (
                    <p
                      className="text-amber-700"
                      data-testid="learning-feedback-revision-missing"
                    >
                      The feedback source revision is unavailable. You can keep drafting manually.
                    </p>
                  ) : null}
                  {feedbackEvidenceError ? (
                    <p
                      className="text-amber-700"
                      data-testid="learning-feedback-error"
                      role="status"
                    >
                      {feedbackEvidenceError}
                    </p>
                  ) : null}
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid="learning-suggest-from-feedback"
                      disabled={feedbackEvidenceLoading || suggestionLoading
                        || (Boolean(feedbackEvidence) && !feedbackCanRequest)}
                      onClick={() => void requestFeedbackSuggestion()}
                    >
                      {feedbackEvidenceLoading
                        ? "Loading feedback…"
                        : suggestionLoading ? "Suggesting…" : "Suggest from feedback"}
                    </Button>
                    {feedbackEvidence && feedbackExcerpts.length
                      && !selectedFeedbackExcerpt ? (
                      <span className="text-slate-500">
                        Select one authored passage first.
                      </span>
                    ) : null}
                  </div>
                  {suggestionError ? (
                    <p
                      className="text-amber-700"
                      data-testid="learning-suggestion-error"
                      role="status"
                    >
                      {suggestionError}
                    </p>
                  ) : null}
                  {suggestionNotice ? (
                    <p
                      className="text-slate-600"
                      data-testid="learning-suggestion-notice"
                      role="status"
                    >
                      {suggestionNotice}
                    </p>
                  ) : null}
                  {suggestion ? (
                    <div
                      className="space-y-1 rounded border border-sky-200 bg-white p-2"
                      data-testid="learning-suggestion-preview"
                    >
                      <p className="font-semibold">Read-only suggestion</p>
                      {suggestion.prefill.lesson ? (
                        <p>
                          Proposed lesson:{" "}
                          <span data-testid="learning-suggestion-lesson">
                            {suggestion.prefill.lesson}
                          </span>
                        </p>
                      ) : null}
                      {suggestion.prefill.greeting ? (
                        <p data-testid="learning-suggestion-greeting">
                          Greeting: {suggestion.prefill.greeting}
                        </p>
                      ) : null}
                      {suggestion.prefill.signOff ? (
                        <p data-testid="learning-suggestion-signature">
                          Signature: {suggestion.prefill.signOff}
                        </p>
                      ) : null}
                      {suggestion.prefill.subjectPrefix ? (
                        <p data-testid="learning-suggestion-subject-prefix">
                          Subject prefix: {suggestion.prefill.subjectPrefix}
                        </p>
                      ) : null}
                      {suggestion.sourceProvenance ? (
                        <p
                          className="text-slate-500"
                          data-testid="learning-suggestion-provenance"
                        >
                          Source provenance: selected feedback message{" "}
                          {suggestion.messageId}.
                        </p>
                      ) : null}
                      <div className="flex flex-wrap gap-2 pt-1">
                        <Button
                          type="button"
                          size="sm"
                          data-testid="learning-suggestion-use"
                          disabled={changeBlocked || !suggestionHasBlankFills}
                          onClick={applySuggestion}
                        >
                          Use suggestion
                        </Button>
                      </div>
                      <p className="text-slate-500">Fills blank fields only.</p>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </>
          ) : null}
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              data-testid="learning-guidance-only"
              checked={isGuidanceOnlyDraft(draft)}
              disabled={draft.communicationGuidance}
              onChange={(event) => setDraft({
                ...draft,
                guidanceOnly: event.target.checked,
                methodStatus: event.target.checked
                  ? "not_applicable" : "explicit",
              })}
            />
            Guidance only (style, protocol, preference or approach — no
            calculation method)
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label>
              Applies to
              <input
                className="mt-1 w-full rounded border p-1"
                data-testid="learning-applies-input"
                value={draft.appliesTo}
                onChange={(event) => setDraft({ ...draft, appliesTo: event.target.value })}
              />
            </label>
            {!draft.communicationGuidance ? (
              <label>
                Operation
                <select
                  className="mt-1 w-full rounded border p-1"
                  data-testid="learning-operation-select"
                  value={draft.operation}
                  onChange={(event) => setDraft({ ...draft, operation: event.target.value })}
                >
                  <option value="sum">sum</option>
                  <option value="count">count</option>
                  <option value="multiply_sum">multiply_sum</option>
                  <option value="percentage">percentage</option>
                  <option value="ratio">ratio</option>
                </select>
              </label>
            ) : null}
          </div>
          {!draft.communicationGuidance ? (
            <div className="grid grid-cols-3 gap-2">
              <input className="rounded border p-1" data-testid="learning-concept-1" value={draft.concept1} onChange={(e) => setDraft({ ...draft, concept1: e.target.value })} placeholder="input concept" />
              <input className="rounded border p-1" data-testid="learning-column-1" value={draft.column1} onChange={(e) => setDraft({ ...draft, column1: e.target.value })} placeholder="column" />
              <input className="rounded border p-1" data-testid="learning-unit-1" value={draft.unit1} onChange={(e) => setDraft({ ...draft, unit1: e.target.value })} placeholder="unit" />
            </div>
          ) : null}
          <div className="grid grid-cols-2 gap-2">
            {!draft.communicationGuidance ? (
              <input className="rounded border p-1" data-testid="learning-format-input" value={draft.formatSpec} onChange={(e) => setDraft({ ...draft, formatSpec: e.target.value })} placeholder='format spec JSON, e.g. {"greeting":"Dear colleague,"}' />
            ) : null}
            <input className="rounded border p-1" data-testid="learning-conditions-input" value={draft.conditions} onChange={(e) => setDraft({ ...draft, conditions: e.target.value })} placeholder='conditions JSON, e.g. {"recipient":"@example.com"}' />
          </div>
          <input className="w-full rounded border p-1" data-testid="learning-decisions-input" value={draft.decisionOptions} onChange={(e) => setDraft({ ...draft, decisionOptions: e.target.value })} placeholder="review decision labels, comma separated (optional)" />
          {!draft.communicationGuidance ? (
            <>
              <div className="grid grid-cols-2 gap-2">
                <label>
                  Customer (typed scope)
                  <input className="mt-1 w-full rounded border p-1" data-testid="learning-customer-input" value={draft.customer} onChange={(e) => setDraft({ ...draft, customer: e.target.value })} placeholder="e.g. Acme" />
                </label>
                <label>
                  Qualification (typed scope)
                  <input className="mt-1 w-full rounded border p-1" data-testid="learning-qualification-input" value={draft.qualification} onChange={(e) => setDraft({ ...draft, qualification: e.target.value })} placeholder="e.g. enterprise" />
                </label>
              </div>
              <div
                className="space-y-2 rounded border bg-white p-2"
                data-testid="learning-terms-form"
              >
                <p className="font-semibold">Business terms (optional)</p>
                <p className="text-slate-500">
                  Business terms need a typed scope: enter a customer or
                  qualification above. Applies-to labels alone are not context.
                </p>
                <CommercialTermsFields
                  prefix="learning-terms"
                  terms={draft.commercialTerms}
                  showServiceUnitPrice={draftEmailBound}
                  effectiveFrom={draft.effectiveFrom}
                  effectiveTo={draft.effectiveTo}
                  onEffectiveDatesChange={(range) => setDraft({
                    ...draft,
                    ...range,
                  })}
                  onChange={(key, entry) => setDraft({
                    ...draft,
                    commercialTerms: {
                      ...draft.commercialTerms,
                      [key]: entry,
                    },
                  })}
                />
                {draftServicePriceError ? (
                  <p
                    className="text-amber-700"
                    data-testid="learning-terms-service-price-hint"
                    role="status"
                  >
                    {draftServicePriceError}
                  </p>
                ) : null}
                {draftTermsScopeMissing ? (
                  <p
                    className="text-amber-700"
                    data-testid="learning-terms-scope-hint"
                  >
                    Add a customer or qualification above before saving these
                    terms. The server validates the final typed scope.
                  </p>
                ) : null}
              </div>
              <div className="grid grid-cols-3 gap-2">
                <input className="rounded border p-1" data-testid="learning-concept-2" value={draft.concept2} onChange={(e) => setDraft({ ...draft, concept2: e.target.value })} placeholder="second input concept (optional)" />
                <input className="rounded border p-1" data-testid="learning-column-2" value={draft.column2} onChange={(e) => setDraft({ ...draft, column2: e.target.value })} placeholder="second column" />
                <input className="rounded border p-1" data-testid="learning-unit-2" value={draft.unit2} onChange={(e) => setDraft({ ...draft, unit2: e.target.value })} placeholder="second unit" />
              </div>
            </>
          ) : null}
          <Button
            data-testid="learning-draft-button"
            disabled={changeBlocked || !selectedAgentId || !draft.lesson
              || draftTermsScopeMissing || Boolean(communicationError)
              || Boolean(draftServicePriceError)
              || emailBindingDetached || emailBindingScopeMissing}
            onClick={create}
          >
            Draft candidate
          </Button>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold" data-testid="learning-proposed-lesson">
              {review.proposed_lesson}
            </h3>
            {statusBadge(review.status)}
            <span className="text-slate-500">revision {review.revision}</span>
          </div>

          {review.confirmed_by ? (
            <p className="text-slate-600" data-testid="learning-recorded-reviewer">
              Recorded reviewer: {review.confirmed_by}
              {review.confirmed_revision != null
                ? ` (approved revision ${review.confirmed_revision})` : ""}
            </p>
          ) : null}
          {review.rejected_by || review.rejected_reason ? (
            <p
              className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-700"
              data-testid="learning-rejected-reason"
            >
              Rejected{review.rejected_by ? ` by ${review.rejected_by}` : ""}
              {review.rejected_reason ? `: ${review.rejected_reason}` : ""}
            </p>
          ) : null}
          {review.invalidated_reason ? (
            <p
              className="rounded border border-amber-200 bg-amber-50 p-2 text-amber-800"
              data-testid="learning-invalidated-reason"
            >
              Review invalidated because {invalidationText(review.invalidated_reason)}.
              This proposal is terminal; review the current source before a
              fresh proposal.
            </p>
          ) : null}
          {staleReferences.length ? (
            <p
              className="rounded border border-amber-200 bg-amber-50 p-2 text-amber-800"
              data-testid="learning-evidence-stale"
            >
              Outdated or unresolved evidence:{" "}
              {staleReferences.map((ref, index) => (
                <span key={`${ref.reference}-${index}`}>
                  {index ? "; " : ""}
                  {ref.reference} ({ref.status})
                </span>
              ))}
            </p>
          ) : null}
          {communicationGuidanceReview ? (
            <div
              className="rounded border border-sky-200 bg-sky-50 p-2 text-slate-700"
              data-testid="learning-communication-guidance"
            >
              <p className="font-semibold">Email communication guidance</p>
              <dl className="mt-1 grid gap-x-3 gap-y-1 sm:grid-cols-2">
                <div className="flex flex-wrap gap-1">
                  <dt className="font-semibold">Audience:</dt>{" "}
                  <dd>
                    {String(review.where_it_applies.context?.audience || "")}
                  </dd>
                </div>
                {COMMUNICATION_FORMAT_FIELDS.map((field) => {
                  const value = communicationFormatValue(
                    review.artifact_and_protocol?.format_spec, field.key);
                  if (typeof value !== "string" || !value) return null;
                  return (
                    <div key={field.key} className="flex flex-wrap gap-1">
                      <dt className="font-semibold">{field.label}:</dt>{" "}
                      <dd>{value}</dd>
                    </div>
                  );
                })}
              </dl>
              <p className="mt-1 text-slate-500">
                Guidance only. Recipients are not changed.
              </p>
            </div>
          ) : null}
          {resolvedSavedEmailCitations.length ? (
            <div
              className="min-w-0 rounded border border-sky-200 bg-sky-50 p-2 text-slate-700 dark:border-sky-800 dark:bg-sky-950 dark:text-slate-200"
              data-testid="learning-email-source-binding"
            >
              <EmailCitationEvidence
                key={savedEmailDisclosureKey}
                citations={resolvedSavedEmailCitations}
                testId="learning-email-source-binding-evidence"
                className="min-w-0"
                onToggle={loadMissingSavedEmailDates}
              />
            </div>
          ) : null}

          {editing && editDraft && editInitial ? (
            <div
              className="space-y-2 rounded border border-sky-200 bg-sky-50 p-3"
              data-testid="learning-edit-form"
            >
              <p className="font-semibold">Correct this lesson</p>
              <p className="text-slate-600">
                Saving keeps this candidate and its source, writes a new
                revision, and clears any earlier confirmation. References,
                dependencies and fields you do not change stay as they are.
              </p>
              <label className="block">
                Proposed lesson
                <textarea
                  className="mt-1 w-full rounded border p-1"
                  data-testid="learning-edit-lesson"
                  value={editDraft.lesson}
                  onChange={(event) => setEditDraft({
                    ...editDraft, lesson: event.target.value,
                  })}
                  rows={2}
                />
              </label>
              <label className="block">
                Reason (optional)
                <input
                  className="mt-1 w-full rounded border p-1"
                  data-testid="learning-edit-reason"
                  value={editReason}
                  onChange={(event) => setEditReason(event.target.value)}
                  placeholder="Why is this correction needed?"
                />
                <span className="mt-1 block text-slate-500">
                  Optional. Left blank, no reason is recorded — nothing is
                  assumed or filled in.
                </span>
              </label>
              {editDraft.communicationGuidance ? (
                <>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      data-testid="learning-edit-communication-mode"
                      checked
                      disabled
                      readOnly
                    />
                    Email communication guidance
                  </label>
                  <p className="text-slate-600">
                    Teaches email wording and format only. Recipients stay
                    unchanged. Scope and audience changes still use the normal
                    correction and reconfirmation flow.
                  </p>
                  <CommunicationGuidanceFields
                    prefix="learning-edit"
                    draft={editDraft}
                    onChange={(field, value) => setEditDraft({
                      ...editDraft,
                      [field]: value,
                    })}
                  />
                  {editCommunicationError ? (
                    <p
                      className="text-amber-700"
                      data-testid="learning-edit-communication-hint"
                      role="status"
                    >
                      {editCommunicationError}
                    </p>
                  ) : null}
                </>
              ) : null}
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  data-testid="learning-edit-guidance-only"
                  checked={isGuidanceOnlyDraft(editDraft)}
                  disabled={editDraft.communicationGuidance}
                  onChange={(event) => setEditDraft({
                    ...editDraft, guidanceOnly: event.target.checked,
                  })}
                />
                Guidance only (style, protocol, preference or approach — no
                calculation method)
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label>
                  Applies to
                  <input
                    className="mt-1 w-full rounded border p-1"
                    data-testid="learning-edit-applies-input"
                    value={editDraft.appliesTo}
                    onChange={(event) => setEditDraft({
                      ...editDraft, appliesTo: event.target.value,
                    })}
                  />
                </label>
                {!editDraft.communicationGuidance ? (
                  <label>
                    Operation
                    <select
                      className="mt-1 w-full rounded border p-1"
                      data-testid="learning-edit-operation-select"
                      value={editDraft.operation}
                      disabled={editDraft.guidanceOnly}
                      onChange={(event) => setEditDraft({
                        ...editDraft, operation: event.target.value,
                      })}
                    >
                      <option value="sum">sum</option>
                      <option value="count">count</option>
                      <option value="multiply_sum">multiply_sum</option>
                      <option value="percentage">percentage</option>
                      <option value="ratio">ratio</option>
                    </select>
                  </label>
                ) : null}
              </div>
              {!isGuidanceOnlyDraft(editDraft) ? (
                <>
                  <div className="grid grid-cols-3 gap-2">
                    <input className="rounded border p-1" data-testid="learning-edit-concept-1" value={editDraft.concept1} onChange={(e) => setEditDraft({ ...editDraft, concept1: e.target.value })} placeholder="input concept" />
                    <input className="rounded border p-1" data-testid="learning-edit-column-1" value={editDraft.column1} onChange={(e) => setEditDraft({ ...editDraft, column1: e.target.value })} placeholder="column" />
                    <input className="rounded border p-1" data-testid="learning-edit-unit-1" value={editDraft.unit1} onChange={(e) => setEditDraft({ ...editDraft, unit1: e.target.value })} placeholder="unit" />
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <input className="rounded border p-1" data-testid="learning-edit-concept-2" value={editDraft.concept2} onChange={(e) => setEditDraft({ ...editDraft, concept2: e.target.value })} placeholder="second input concept (optional)" />
                    <input className="rounded border p-1" data-testid="learning-edit-column-2" value={editDraft.column2} onChange={(e) => setEditDraft({ ...editDraft, column2: e.target.value })} placeholder="second column" />
                    <input className="rounded border p-1" data-testid="learning-edit-unit-2" value={editDraft.unit2} onChange={(e) => setEditDraft({ ...editDraft, unit2: e.target.value })} placeholder="second unit" />
                  </div>
                </>
              ) : null}
              <div className="grid grid-cols-2 gap-2">
                {!editDraft.communicationGuidance ? (
                  <textarea
                    className="rounded border p-1"
                    data-testid="learning-edit-format-input"
                    value={editDraft.formatSpec}
                    onChange={(event) => setEditDraft({
                      ...editDraft, formatSpec: event.target.value,
                    })}
                    rows={2}
                    placeholder='format spec JSON, e.g. {"greeting":"Dear colleague,"}'
                  />
                ) : null}
                <textarea
                  className="rounded border p-1"
                  data-testid="learning-edit-conditions-input"
                  value={editDraft.conditions}
                  onChange={(event) => setEditDraft({
                    ...editDraft, conditions: event.target.value,
                  })}
                  rows={2}
                  placeholder='conditions JSON, e.g. {"recipient":"@example.com"}'
                />
              </div>
              <input
                className="w-full rounded border p-1"
                data-testid="learning-edit-decisions-input"
                value={editDraft.decisionOptions}
                onChange={(event) => setEditDraft({
                  ...editDraft, decisionOptions: event.target.value,
                })}
                placeholder="review decision labels, comma separated (optional)"
              />
              {!editDraft.communicationGuidance ? (
                <>
                  <div className="grid grid-cols-2 gap-2">
                    <label>
                      Customer (typed scope)
                      <input className="mt-1 w-full rounded border p-1" data-testid="learning-edit-customer-input" value={editDraft.customer} onChange={(event) => setEditDraft({ ...editDraft, customer: event.target.value })} placeholder="e.g. Acme" />
                    </label>
                    <label>
                      Qualification (typed scope)
                      <input className="mt-1 w-full rounded border p-1" data-testid="learning-edit-qualification-input" value={editDraft.qualification} onChange={(event) => setEditDraft({ ...editDraft, qualification: event.target.value })} placeholder="e.g. enterprise" />
                    </label>
                  </div>
                  <div
                    className="space-y-2 rounded border bg-white p-2"
                    data-testid="learning-edit-terms-form"
                  >
                    <p className="font-semibold">Business terms (optional)</p>
                    <p className="text-slate-500">
                      Business terms need a customer or qualification as typed
                      scope. Leave a field blank to remove that term from the saved
                      revision.
                    </p>
                    <CommercialTermsFields
                      prefix="learning-edit-terms"
                      terms={editDraft.commercialTerms}
                      showServiceUnitPrice={reviewEmailBound}
                      effectiveFrom={editDraft.effectiveFrom}
                      effectiveTo={editDraft.effectiveTo}
                      onEffectiveDatesChange={(range) => setEditDraft({
                        ...editDraft,
                        ...range,
                      })}
                      onChange={(key, entry) => setEditDraft({
                        ...editDraft,
                        commercialTerms: {
                          ...editDraft.commercialTerms,
                          [key]: entry,
                        },
                      })}
                    />
                    {editServicePriceError ? (
                      <p
                        className="text-amber-700"
                        data-testid="learning-edit-terms-service-price-hint"
                        role="status"
                      >
                        {editServicePriceError}
                      </p>
                    ) : null}
                    <Button
                      type="button"
                      variant="outline"
                      data-testid="learning-edit-terms-clear"
                      disabled={changeBlocked || !hasTermValues(editDraft.commercialTerms)}
                      onClick={() => setEditDraft({
                        ...editDraft,
                        commercialTerms: blankCommercialTerms(),
                        effectiveFrom: "",
                        effectiveTo: "",
                      })}
                    >
                      Clear terms
                    </Button>
                    {editTermsScopeMissing ? (
                      <p
                        className="text-amber-700"
                        data-testid="learning-edit-terms-scope-hint"
                      >
                        Add a customer or qualification above before saving these
                        terms. The server validates the final typed scope.
                      </p>
                    ) : null}
                  </div>
                </>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <Button
                  data-testid="learning-revise-save"
                  disabled={changeBlocked || !editDraft.lesson.trim()
                    || editTermsScopeMissing
                    || Boolean(editCommunicationError)
                    || Boolean(editServicePriceError)}
                  onClick={saveRevision}
                >
                  Save revision
                </Button>
                <Button
                  data-testid="learning-revise-cancel"
                  variant="outline"
                  disabled={changeBlocked}
                  onClick={cancelEdit}
                >
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <>
          <div className="grid gap-2 md:grid-cols-2">
            <div className="rounded border p-2" data-testid="learning-applies-to">
              <p className="font-semibold">Where it applies</p>
              <p>{(review.where_it_applies.applies_to || []).join(", ") || "not stated"}</p>
              {Object.keys(review.where_it_applies.context || {}).length ? (
                <pre className="mt-1 whitespace-pre-wrap text-[11px]">
                  {JSON.stringify(review.where_it_applies.context, null, 2)}
                </pre>
              ) : null}
            </div>
            <div className="rounded border p-2" data-testid="learning-method">
              <p className="font-semibold">Method and assumptions</p>
              <p>{methodSummary(review)}</p>
              <p className="text-slate-500">status: {review.method_and_assumptions.method_status}</p>
              {review.artifact_and_protocol?.format_spec
                && Object.keys(review.artifact_and_protocol.format_spec).length ? (
                <pre className="mt-1 whitespace-pre-wrap text-[11px]">
                  {JSON.stringify(review.artifact_and_protocol.format_spec, null, 2)}
                </pre>
              ) : null}
              {review.artifact_and_protocol?.decision_options?.length ? (
                <p className="mt-1">
                  decisions: {review.artifact_and_protocol.decision_options.join(", ")}
                </p>
              ) : null}
              {(review.method_and_assumptions.method.assumptions || []).length ? (
                <ul className="mt-1 list-disc pl-4">
                  {review.method_and_assumptions.method.assumptions.map((item: string, index: number) => (
                    <li key={index}>{item}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          </div>

          <div
            className="rounded border p-2"
            data-testid="learning-commercial-terms"
          >
            <p className="font-semibold">Business terms</p>
            {savedTermFields.length ? (
              <dl className="mt-1 grid gap-x-3 gap-y-1 sm:grid-cols-2">
                {savedTermFields.map((field) => {
                  const term = savedCommercialTerms[field.key]!;
                  const sourceVerdict = review.evidence_screen?.[field.key];
                  const sourceLabel = sourceVerdict === "matches_source"
                    ? "Matches source statement"
                    : sourceVerdict === "conflicts_with_source"
                      ? "Conflicts with source statement"
                      : "Source match unresolved";
                  const displayValue = field.key === "tax_rate" || field.key === "gross_margin"
                    ? normalizeCommercialRate(term.value, field.key) ?? term.value
                    : field.key === "tax_basis"
                      ? (normalizeTaxBasis(term.value) === "none"
                        ? "No tax applies"
                        : term.value)
                      : term.value;
                  const isServiceUnitPrice = field.key === "service_unit_price";
                  return (
                    <div
                      key={field.key}
                      className="flex flex-wrap gap-1"
                      data-testid={`learning-term-${field.testId}`}
                    >
                      <dt className="font-semibold">{field.label}:</dt>{" "}
                      <dd>
                        {isServiceUnitPrice ? (
                          serviceUnitPriceDisplay(
                            term,
                            review.where_it_applies.context,
                          )
                        ) : (
                          <>
                            {displayValue}
                            {field.monetary && term.currency
                              ? ` ${term.currency}` : ""}
                          </>
                        )}
                        {sourceVerdict && (
                          <span className="block text-sm">{sourceLabel}</span>
                        )}
                      </dd>
                    </div>
                  );
                })}
              </dl>
            ) : (
              <p className="text-slate-500">No business terms stated.</p>
            )}
          </div>

          <div className="rounded border p-2" data-testid="learning-references">
            <p className="font-semibold">Referenced data and versions</p>
            {review.referenced_data_and_versions.length ? (
              <ul className="mt-1 space-y-1">
                {review.referenced_data_and_versions.map((ref, index) => (
                  <li key={index} className="flex flex-wrap items-center gap-2">
                    <Link2 className="h-3 w-3" />
                    <span>{ref.reference}</span>
                    <Badge>{ref.status}</Badge>
                    {ref.file_name ? <span>{ref.file_name}</span> : null}
                    {ref.sheet ? <span>/ {ref.sheet}</span> : null}
                    {ref.source_version ? (
                      <span className="text-slate-500">v{ref.source_version.slice(0, 8)}</span>
                    ) : null}
                    {ref.candidates.length ? (
                      <span className="text-slate-500">
                        candidates: {ref.candidates.map((item) =>
                          `${item.original_file_name || item.dataset_name || item.resource_id}`
                          + (item.sheet ? ` / ${item.sheet}` : "")
                        ).join(", ")}
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-slate-500">No resource references.</p>
            )}
          </div>

          <div className="rounded border p-2" data-testid="learning-history">
            <button
              type="button"
              className="flex w-full items-center justify-between gap-2 text-left font-semibold"
              data-testid="learning-history-toggle"
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen((open) => !open)}
            >
              <span>Previous revisions and recorded decisions (optional)</span>
              <History className="h-3 w-3" />
            </button>
            {historyOpen ? (
              <div className="mt-2 space-y-2" data-testid="learning-history-panel">
                {historyError ? (
                  <p className="text-rose-700" data-testid="learning-history-error">
                    {historyError}{" "}
                    <Button
                      variant="outline"
                      data-testid="learning-history-retry"
                      disabled={historyLoading}
                      onClick={() => {
                        setHistoryError(null);
                        void loadHistory(0);
                      }}
                    >
                      Retry
                    </Button>
                  </p>
                ) : null}
                {historyLoading && !history ? (
                  <p className="text-slate-500">Loading recorded revisions…</p>
                ) : null}
                {history ? (
                  <>
                    <p className="text-slate-500" data-testid="learning-history-coverage">
                      Showing {history.coverage.returned} of{" "}
                      {history.coverage.total_events} recorded entries.
                      {history.coverage.scan_truncated
                        ? " History may be incomplete: the stored-ledger scan limit was reached."
                        : ""}
                      {history.coverage.out_of_scope_events_excluded
                        ? ` ${history.coverage.out_of_scope_events_excluded} entries outside this workspace were excluded.`
                        : ""}
                    </p>
                    <ol className="space-y-2">
                      {history.events.map((event) => (
                        <li
                          key={event.event_id}
                          className="rounded border bg-slate-50 p-2"
                          data-testid="learning-history-event"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-semibold">
                              {historyKindLabel(event.kind)}
                            </span>
                            {statusBadge(event.status)}
                            <span className="text-slate-500">
                              revision {event.revision}
                            </span>
                            {event.recorded_at ? (
                              <span className="text-slate-500">
                                {event.recorded_at}
                              </span>
                            ) : null}
                          </div>
                          <p>
                            {event.actor
                              ? `${event.actor_role === "reviewer" ? "Reviewer" : "Author"}: ${event.actor}`
                              : "Actor not recorded"}
                          </p>
                          <p>
                            {event.reason_recorded && event.reason
                              ? `Reason: ${event.reason}`
                              : "Reason: not recorded"}
                          </p>
                          {event.changed_fields.length ? (
                            <p className="text-slate-500">
                              Changed:{" "}
                              {event.changed_fields.map(changedFieldLabel).join(", ")}
                            </p>
                          ) : null}
                          {event.before && event.after ? (
                            <div className="mt-1" data-testid="learning-history-diff">
                              <p>Before: {event.before.proposed_lesson || "(empty)"}</p>
                              <p>After: {event.after.proposed_lesson || "(empty)"}</p>
                            </div>
                          ) : null}
                        </li>
                      ))}
                    </ol>
                    <p className="text-slate-500">
                      {history.signatures.present
                        ? "Entries carry the ledger's recorded signature."
                        : "These are the stored ledger rows; they are not signed."}
                    </p>
                    <Button
                      variant="outline"
                      data-testid="learning-history-export"
                      disabled={historyExportLoading}
                      onClick={() => void exportHistory()}
                    >
                      {historyExportLoading ? "Preparing download…" : "Download revision history"}
                    </Button>
                    {historyExportError ? <p role="alert">{historyExportError}</p> : null}
                    {history.coverage.has_more ? (
                      <Button
                        variant="outline"
                        data-testid="learning-history-more"
                        disabled={historyLoading}
                        onClick={() => void loadHistory(
                          history.coverage.offset + history.coverage.returned)}
                      >
                        {historyLoading ? "Loading…" : "Load older entries"}
                      </Button>
                    ) : null}
                  </>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="rounded border p-2" data-testid="learning-exceptions">
            <p className="font-semibold">Exceptions</p>
            {review.exceptions.length ? (
              <ul className="mt-1 list-disc pl-4">
                {review.exceptions.map((item, index) => (
                  <li key={index}>{JSON.stringify(item)}</li>
                ))}
              </ul>
            ) : (
              <p className="text-slate-500">None stated.</p>
            )}
          </div>

          <div className="rounded border p-2" data-testid="learning-unresolved">
            <p className="font-semibold">Unresolved questions</p>
            {unresolved.length ? (
              <ul className="mt-1 space-y-2">
                {unresolved.map((dep) => (
                  <li key={dep.dependency_id} className="space-y-1">
                    <p>{dep.question}</p>
                    <div className="flex flex-wrap items-center gap-1">
                      {resourceOptions.length ? (
                        <select
                          className="rounded border p-1"
                          data-testid={`learning-resource-${dep.dependency_id}`}
                          value={resources[dep.dependency_id] || ""}
                          onChange={(event) => setResources({
                            ...resources,
                            [dep.dependency_id]: event.target.value,
                          })}
                        >
                          <option value="">Select resource</option>
                          {resourceOptions.map((item) => (
                            <option key={item.id} value={item.id}>{item.label}</option>
                          ))}
                        </select>
                      ) : null}
                      <input
                        className="rounded border p-1"
                        data-testid={`learning-answer-${dep.dependency_id}`}
                        value={answers[dep.dependency_id] || ""}
                        onChange={(event) => setAnswers({
                          ...answers,
                          [dep.dependency_id]: event.target.value,
                        })}
                        placeholder="answer / column / unit"
                      />
                      <Button
                        data-testid={`learning-resolve-${dep.dependency_id}`}
                        disabled={changeBlocked}
                        onClick={() => resolve(dep)}
                      >
                        Resolve
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-emerald-700">No unresolved questions.</p>
            )}
          </div>

          <div className="rounded border p-2" data-testid="learning-supporting-messages">
            <p className="font-semibold">Supporting messages</p>
            <ul className="mt-1 space-y-1">
              {review.supporting_messages.map((message) => (
                <li key={message.message_id}>
                  {message.message_id}
                  {message.is_authority ? (
                    <Badge className="ml-2 bg-sky-100 text-sky-800">authority</Badge>
                  ) : null}
                </li>
              ))}
            </ul>
            {review.authority.excerpt ? (
              <p className="mt-1 text-slate-500">Authority excerpt: {review.authority.excerpt}</p>
            ) : null}
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              data-testid="learning-confirm"
              disabled={changeBlocked || !review.review_ready || review.status === "confirmed" || review.status === "promoted"}
              onClick={confirm}
            >
              <CheckCircle2 className="mr-1 h-3 w-3" /> Confirm review
            </Button>
            <Button
              data-testid="learning-promote"
              disabled={changeBlocked || review.status !== "confirmed"}
              onClick={promote}
            >
              Promote lesson
            </Button>
            <Button
              data-testid="learning-reject"
              variant="outline"
              disabled={changeBlocked || review.status === "promoted"}
              onClick={reject}
            >
              <XCircle className="mr-1 h-3 w-3" /> Reject
            </Button>
            <Button
              data-testid="learning-revise"
              variant="outline"
              disabled={changeBlocked || review.status === "rejected"
                || review.status === "invalidated"}
              onClick={beginEdit}
            >
              Edit lesson
            </Button>
            <Button
              data-testid="learning-new-draft"
              variant="outline"
              disabled={changeBlocked}
              onClick={() => {
                resetFeedback();
                setPayload(null);
                setNotice("Draft another lesson from this conversation.");
              }}
            >
              Draft another lesson
            </Button>
          </div>
          {review.status === "promoted" ? (
            <div className="rounded border p-2" data-testid="learning-apply">
              <p className="font-semibold">Apply to unfamiliar work</p>
              <p className="text-slate-500">
                The approved method runs on a new row; no source is written.
              </p>
              <div className="mt-1 flex flex-wrap items-center gap-1">
                <input
                  className="w-28 rounded border p-1"
                  data-testid="learning-apply-customer"
                  value={applyContext.customer}
                  onChange={(event) => setApplyContext({
                    ...applyContext, customer: event.target.value,
                  })}
                  placeholder="customer"
                />
                <input
                  className="w-28 rounded border p-1"
                  data-testid="learning-apply-qualification"
                  value={applyContext.qualification}
                  onChange={(event) => setApplyContext({
                    ...applyContext, qualification: event.target.value,
                  })}
                  placeholder="qualification"
                />
                {(review.method_and_assumptions.method.inputs || []).map(
                  (input: any) => (
                    <label key={input.concept} className="text-[11px]">
                      {input.concept}
                      <input
                        className="ml-1 w-20 rounded border p-1"
                        data-testid={`learning-apply-${input.concept}`}
                        value={applyValues[input.concept] || ""}
                        onChange={(event) => setApplyValues({
                          ...applyValues,
                          [input.concept]: event.target.value,
                        })}
                      />
                    </label>
                  ))}
                <Button
                  data-testid="learning-apply-button"
                  disabled={changeBlocked}
                  onClick={apply}
                >
                  Run method
                </Button>
              </div>
              {applyResult ? (
                <p className="mt-1 font-semibold" data-testid="learning-apply-result">
                  {applyResult}
                </p>
              ) : null}
            </div>
          ) : null}
          {!review.review_ready ? (
            <p className="flex items-center gap-1 text-amber-700" data-testid="learning-blocked">
              <AlertTriangle className="h-3 w-3" />
              {Object.values(review.evidence_screen ?? {}).includes("conflicts_with_source")
                ? "Resolve the source conflict before confirming this lesson."
                : "Resolve the required questions before promotion."}
            </p>
          ) : null}
            </>
          )}
        </>
      )}
    </section>
  );
}
