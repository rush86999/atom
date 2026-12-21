"use client";

import React, { useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/**
 * Structured payment guidance stored on a document lesson's format_spec:
 *
 *   format_spec.payment_policies = {
 *     [method]: {
 *       id: stable nonempty string,
 *       revision: 1,
 *       method,
 *       currency,
 *       allowed_categories: string[],
 *       max_total: string,
 *       fee_from OR fee_above: string,
 *       fee_rate: fraction string (for example 2.9% -> "0.029"),
 *     },
 *   }
 *
 * This is mentor guidance only. Nothing here charges, authorizes, or schedules
 * a payment. Existing format_spec keys and other payment methods are preserved
 * by the callers when a policy is corrected.
 */
export type PaymentPolicy = {
  id: string;
  revision: number;
  method: string;
  currency: string;
  allowed_categories: string[];
  max_total: string;
  fee_from?: string;
  fee_above?: string;
  fee_rate: string;
  [key: string]: unknown;
};

export type PaymentPolicyDraft = {
  method: string;
  currency: string;
  allowedCategories: string;
  maxTotal: string;
  /** Inclusive stores fee_from; exclusive stores fee_above. */
  thresholdMode: "inclusive" | "exclusive";
  feeThreshold: string;
  /** Free-text percentage input, converted exactly to a fraction string. */
  feeRatePercent: string;
  /** Example-only values used for the live illustration; never persisted. */
  exampleSubtotal: string;
  exampleTax: string;
  exampleFreight: string;
};

export type PaymentPolicyDraftErrors = Partial<
  Record<"method" | "currency" | "maxTotal" | "feeThreshold" | "feeRatePercent", string>
>;

export const EMPTY_PAYMENT_POLICY_DRAFT: PaymentPolicyDraft = {
  method: "",
  currency: "",
  allowedCategories: "",
  maxTotal: "",
  thresholdMode: "inclusive",
  feeThreshold: "",
  feeRatePercent: "",
  exampleSubtotal: "",
  exampleTax: "",
  exampleFreight: "",
};

const NON_NEGATIVE_DECIMAL = /^(?:\d+(?:\.\d*)?|\.\d+)$/;
const MONEY_AMOUNT = /^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/;
const CURRENCY_CODE = /^[A-Za-z]{3}$/;
const METHOD_KEY = /^[a-z][a-z0-9_]*$/;
const POLICY_DRAFT_KEYS = [
  "method",
  "currency",
  "allowedCategories",
  "maxTotal",
  "thresholdMode",
  "feeThreshold",
  "feeRatePercent",
] as const;

let paymentPolicyIdCounter = 0;

function createPaymentPolicyId(): string {
  try {
    const cryptoApi = typeof globalThis !== "undefined" ? globalThis.crypto : undefined;
    if (cryptoApi && typeof cryptoApi.randomUUID === "function") {
      return `payment_policy_${cryptoApi.randomUUID()}`;
    }
  } catch {
    // Fall back to a local unique id when crypto is unavailable.
  }
  paymentPolicyIdCounter += 1;
  return `payment_policy_${Date.now().toString(36)}_${paymentPolicyIdCounter}`;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function safeText(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (value === null || value === undefined) return fallback;
  try {
    return JSON.stringify(value) ?? fallback;
  } catch {
    return fallback;
  }
}

function stripLeadingZeros(value: string): string {
  return value.replace(/^0+(?=\d)/, "");
}

function normalizeUnsignedDecimal(raw: string): { whole: string; frac: string } | null {
  const text = raw.trim();
  if (!NON_NEGATIVE_DECIMAL.test(text)) return null;
  const [wholeRaw = "", fracRaw = ""] = text.split(".");
  return {
    whole: stripLeadingZeros(wholeRaw || "0"),
    frac: fracRaw.replace(/0+$/, ""),
  };
}

function compareUnsignedDecimals(a: string, b: string): number | null {
  const left = normalizeUnsignedDecimal(a);
  const right = normalizeUnsignedDecimal(b);
  if (!left || !right) return null;
  if (left.whole.length !== right.whole.length) {
    return left.whole.length < right.whole.length ? -1 : 1;
  }
  if (left.whole !== right.whole) {
    return left.whole < right.whole ? -1 : 1;
  }
  const width = Math.max(left.frac.length, right.frac.length);
  const leftFrac = left.frac.padEnd(width, "0");
  const rightFrac = right.frac.padEnd(width, "0");
  if (leftFrac === rightFrac) return 0;
  return leftFrac < rightFrac ? -1 : 1;
}

function shiftDecimalPoint(raw: string, places: number): string | null {
  const normalized = normalizeUnsignedDecimal(raw);
  if (!normalized) return null;
  const allDigits = `${normalized.whole}${normalized.frac}`;
  const firstSignificant = allDigits.search(/[^0]/);
  if (firstSignificant === -1) return "0";
  const significant = allDigits.slice(firstSignificant).replace(/0+$/, "");
  const pointIndex = normalized.whole.length + places - firstSignificant;
  if (pointIndex <= 0) {
    return `0.${"0".repeat(-pointIndex)}${significant}`;
  }
  if (pointIndex >= significant.length) {
    return `${significant}${"0".repeat(pointIndex - significant.length)}`;
  }
  return `${significant.slice(0, pointIndex)}.${significant.slice(pointIndex)}`;
}

function decimalAtMostHundred(raw: string): boolean {
  const normalized = normalizeUnsignedDecimal(raw);
  if (!normalized) return false;
  const limit = "100";
  if (normalized.whole.length !== limit.length) {
    return normalized.whole.length < limit.length;
  }
  if (normalized.whole !== limit) return normalized.whole < limit;
  return normalized.frac.length === 0;
}

/** Convert a percentage string to its exact decimal fraction string. */
export function percentToFractionString(input: string): string | null {
  const raw = String(input ?? "").trim();
  if (!NON_NEGATIVE_DECIMAL.test(raw) || !decimalAtMostHundred(raw)) return null;
  return shiftDecimalPoint(raw, -2);
}

/** Convert a stored fraction string back to its exact percentage string. */
export function fractionStringToPercent(input: string): string | null {
  const raw = String(input ?? "").trim();
  if (!NON_NEGATIVE_DECIMAL.test(raw)) return null;
  return shiftDecimalPoint(raw, 2);
}

type PaymentPolicyDraftFieldErrors = PaymentPolicyDraftErrors & {
  allowedCategories?: string;
};

function collectPaymentPolicyDraftErrors(
  draft: PaymentPolicyDraft,
  options: { existing?: PaymentPolicy | null } = {}
): PaymentPolicyDraftFieldErrors {
  const errors: PaymentPolicyDraftFieldErrors = {};
  const method = draft.method.trim();
  const existing = options.existing ?? null;
  if (!method) {
    errors.method = "Payment method is required (for example credit_card).";
  } else if (!METHOD_KEY.test(method) && method !== safeText(existing?.method).trim()) {
    errors.method = "Use a lowercase name such as credit_card (letters, digits, and underscores).";
  }

  const currency = draft.currency.trim();
  if (!currency) {
    errors.currency = "Currency is required.";
  } else if (!CURRENCY_CODE.test(currency)) {
    errors.currency = "Enter a 3-letter currency code using letters A-Z (for example USD).";
  }

  if (categoriesFromDraft(draft.allowedCategories).length === 0) {
    errors.allowedCategories =
      "Enter at least one allowed category, separated by commas (for example, parts, service).";
  }

  const maxTotal = draft.maxTotal.trim();
  let maxTotalValid = false;
  if (!maxTotal) {
    errors.maxTotal = "Maximum total is required.";
  } else if (!MONEY_AMOUNT.test(maxTotal)) {
    errors.maxTotal =
      "Enter a non-negative amount with up to two decimal places (for example 1000.00).";
  } else {
    maxTotalValid = true;
  }

  const feeThreshold = draft.feeThreshold.trim();
  let feeThresholdValid = false;
  if (!feeThreshold) {
    errors.feeThreshold = "Fee threshold is required.";
  } else if (!MONEY_AMOUNT.test(feeThreshold)) {
    errors.feeThreshold =
      "Enter a non-negative amount with up to two decimal places (for example 1000.00).";
  } else {
    feeThresholdValid = true;
  }

  if (maxTotalValid && feeThresholdValid) {
    const comparison = compareUnsignedDecimals(feeThreshold, maxTotal);
    if (comparison !== null && comparison > 0) {
      errors.feeThreshold = "Fee threshold cannot be more than the maximum total.";
    }
  }

  if (!draft.feeRatePercent.trim()) {
    errors.feeRatePercent = "Fee rate is required.";
  } else if (percentToFractionString(draft.feeRatePercent) === null) {
    errors.feeRatePercent = "Enter a fee rate from 0 to 100 using numbers only.";
  }
  return errors;
}

export function paymentPolicyDraftErrors(
  draft: PaymentPolicyDraft,
  options: { existing?: PaymentPolicy | null } = {}
): PaymentPolicyDraftErrors {
  return collectPaymentPolicyDraftErrors(draft, options);
}

export function paymentPolicyDraftsDifferInPolicy(
  a: PaymentPolicyDraft,
  b: PaymentPolicyDraft
): boolean {
  return POLICY_DRAFT_KEYS.some((key) => a[key] !== b[key]);
}

function categoriesFromDraft(value: string): string[] {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function existingCategories(policy: Record<string, unknown>): string[] {
  if (Array.isArray(policy.allowed_categories)) {
    return policy.allowed_categories
      .filter((item) => item !== null && item !== undefined)
      .map((item) => safeText(item));
  }
  if (typeof policy.allowed_categories === "string") {
    return categoriesFromDraft(policy.allowed_categories);
  }
  return [];
}

function policyRevision(policy: Record<string, unknown>): number {
  const revision = policy.revision;
  return typeof revision === "number" && Number.isInteger(revision) && revision >= 1
    ? revision
    : 1;
}

function policyFieldsChanged(
  existing: Record<string, unknown>,
  next: {
    method: string;
    currency: string;
    allowedCategories: string[];
    maxTotal: string;
    thresholdKey: "fee_from" | "fee_above";
    threshold: string;
    feeRate: string;
  }
): boolean {
  if (safeText(existing.method) !== next.method) return true;
  if (safeText(existing.currency) !== next.currency) return true;
  if (JSON.stringify(existingCategories(existing)) !== JSON.stringify(next.allowedCategories)) {
    return true;
  }
  if (safeText(existing.max_total) !== next.maxTotal) return true;
  const otherThresholdKey = next.thresholdKey === "fee_from" ? "fee_above" : "fee_from";
  if (Object.prototype.hasOwnProperty.call(existing, otherThresholdKey)) return true;
  if (safeText(existing[next.thresholdKey]) !== next.threshold) return true;
  return safeText(existing.fee_rate) !== next.feeRate;
}

export type PaymentPolicyBuild = {
  policy?: PaymentPolicy;
  error?: string;
  /** False when an existing policy draft is unchanged. */
  materialChange?: boolean;
};

/**
 * Validate a draft and build the stored policy. New policies get revision 1
 * and a stable id; existing policies keep their id/unknown keys and bump their
 * revision only when a policy field materially changes.
 */
export function paymentPolicyFromDraft(
  draft: PaymentPolicyDraft,
  options: { existing?: PaymentPolicy | null; id?: string } = {}
): PaymentPolicyBuild {
  const existing = options.existing ?? null;
  const existingRecord = existing ? asRecord(existing) : null;
  const errors = collectPaymentPolicyDraftErrors(draft, { existing });
  const firstError = Object.values(errors).find(Boolean);
  if (firstError) return { error: firstError, materialChange: false };

  const method = draft.method.trim();
  const currency = draft.currency.trim().toUpperCase();
  const allowedCategories = categoriesFromDraft(draft.allowedCategories);
  const maxTotal = draft.maxTotal.trim();
  const threshold = draft.feeThreshold.trim();
  const feeRate = percentToFractionString(draft.feeRatePercent) as string;
  const thresholdKey: "fee_from" | "fee_above" =
    draft.thresholdMode === "exclusive" ? "fee_above" : "fee_from";

  const materialChange = existingRecord
    ? policyFieldsChanged(existingRecord, {
        method,
        currency,
        allowedCategories,
        maxTotal,
        thresholdKey,
        threshold,
        feeRate,
      })
    : true;

  const existingId = existingRecord ? safeText(existingRecord.id).trim() : "";
  const id = existingId
    || (options.id && options.id.trim())
    || (existingRecord ? `payment_policy_${method}` : createPaymentPolicyId());
  const baseRevision = existingRecord ? policyRevision(existingRecord) : 1;
  const revision = existingRecord
    ? (materialChange ? baseRevision + 1 : baseRevision)
    : 1;

  const base: Record<string, unknown> = existingRecord ? { ...existingRecord } : {};
  delete base.fee_from;
  delete base.fee_above;

  const policy = {
    ...base,
    id,
    revision,
    method,
    currency,
    allowed_categories: allowedCategories,
    max_total: maxTotal,
    ...(thresholdKey === "fee_from" ? { fee_from: threshold } : { fee_above: threshold }),
    fee_rate: feeRate,
  } as PaymentPolicy;

  return { policy, materialChange };
}

function thresholdDraftValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

/** Build editable form state from an existing policy without mutating it. */
export function paymentPolicyDraftFromPolicy(
  policy: Record<string, unknown> | PaymentPolicy,
  fallbackMethod?: string
): PaymentPolicyDraft {
  const record = asRecord(policy) ?? {};
  const feeFrom = thresholdDraftValue(record.fee_from);
  const feeAbove = thresholdDraftValue(record.fee_above);
  const hasFeeFrom = feeFrom.trim() !== "";
  const hasFeeAbove = feeAbove.trim() !== "";
  const thresholdMode: PaymentPolicyDraft["thresholdMode"] =
    hasFeeFrom || !hasFeeAbove ? "inclusive" : "exclusive";
  const feeRate = safeText(record.fee_rate);
  const feeRatePercent = fractionStringToPercent(feeRate);
  const rawCurrency = safeText(record.currency);
  const currency = CURRENCY_CODE.test(rawCurrency.trim())
    ? rawCurrency.trim().toUpperCase()
    : rawCurrency;
  return {
    ...EMPTY_PAYMENT_POLICY_DRAFT,
    method: safeText(record.method) || safeText(fallbackMethod),
    currency,
    allowedCategories: existingCategories(record).join(", "),
    maxTotal: safeText(record.max_total),
    thresholdMode,
    feeThreshold: thresholdMode === "inclusive" ? feeFrom : feeAbove,
    feeRatePercent: feeRatePercent ?? feeRate,
  };
}

/** All raw entries under format_spec.payment_policies (including unknown ones). */
export function rawPaymentPoliciesFromSpec(spec: unknown): Record<string, unknown> {
  const record = asRecord(spec);
  const policies = record ? asRecord(record.payment_policies) : null;
  return policies ? { ...policies } : {};
}

/** Valid object policies under format_spec.payment_policies, keyed by method. */
export function paymentPolicyEntriesFromSpec(
  spec: unknown
): Array<[string, Record<string, unknown>]> {
  const entries: Array<[string, Record<string, unknown>]> = [];
  for (const [key, value] of Object.entries(rawPaymentPoliciesFromSpec(spec))) {
    const policy = asRecord(value);
    if (policy) entries.push([key, policy]);
  }
  return entries;
}

/** Human-readable policy summary used by the journal and review panels. */
export function summarizePaymentPolicy(policy: unknown, fallbackMethod?: string): string {
  const record = asRecord(policy) ?? {};
  const method = safeText(record.method) || safeText(fallbackMethod) || "Unknown method";
  const currency = safeText(record.currency) || "currency not set";
  const maxTotal = safeText(record.max_total) || "not set";
  const categories = Array.isArray(record.allowed_categories)
    ? record.allowed_categories.map((item) => safeText(item)).filter(Boolean)
    : safeText(record.allowed_categories)
      ? categoriesFromDraft(safeText(record.allowed_categories))
      : [];
  const categoriesText = categories.length ? categories.join(", ") : "no categories set";
  const feeRateRaw = safeText(record.fee_rate);
  const feeRatePercent = fractionStringToPercent(feeRateRaw);
  const rateText = feeRateRaw
    ? feeRatePercent !== null
      ? `${feeRatePercent}% fee rate`
      : "fee rate not valid"
    : "fee rate not set";
  const feeFrom = safeText(record.fee_from).trim();
  const feeAbove = safeText(record.fee_above).trim();
  const thresholdText = feeFrom
    ? `fee applies at or above ${feeFrom}`
    : feeAbove
      ? `fee applies only above ${feeAbove}`
      : "fee threshold not set";
  return `${method} · ${currency} · maximum total ${maxTotal} · allowed categories: ${categoriesText} · ${rateText} · ${thresholdText}`;
}

export function paymentPolicySummariesFromSpec(
  spec: unknown
): Array<{ key: string; text: string }> {
  return Object.entries(rawPaymentPoliciesFromSpec(spec)).map(([key, value]) => {
    const policy = asRecord(value);
    return {
      key,
      text: policy
        ? summarizePaymentPolicy(policy, key)
        : `Payment option ${key}: ${safeText(value, "not set")}`,
    };
  });
}

type ScaledDecimal = { value: number; scale: number };

function parseScaledDecimal(raw: string): ScaledDecimal | null {
  const text = raw.trim();
  if (!NON_NEGATIVE_DECIMAL.test(text)) return null;
  const normalized = normalizeUnsignedDecimal(text);
  if (!normalized) return null;
  if (normalized.frac.length > 8) return null;
  const digits = `${normalized.whole}${normalized.frac}`.replace(/^0+/, "");
  if (!digits) return { value: 0, scale: 0 };
  if (digits.length > 14) return null;
  return { value: Number(digits), scale: normalized.frac.length };
}

function roundScaledToCents(part: ScaledDecimal): number {
  if (part.scale <= 2) return part.value * 10 ** (2 - part.scale);
  const divisor = 10 ** (part.scale - 2);
  return Math.floor((part.value + Math.floor(divisor / 2)) / divisor);
}

/** Sum example amounts exactly at their shared scale, then round the total. */
function sumExampleAmountsToCents(rawValues: string[]): number | null {
  const parts: ScaledDecimal[] = [];
  for (const raw of rawValues) {
    if (!raw.trim()) {
      parts.push({ value: 0, scale: 0 });
      continue;
    }
    const part = parseScaledDecimal(raw);
    if (!part) return null;
    parts.push(part);
  }
  const maxScale = Math.max(...parts.map((part) => part.scale));
  let total = 0;
  for (const part of parts) {
    total += part.value * 10 ** (maxScale - part.scale);
  }
  return roundScaledToCents({ value: total, scale: maxScale });
}

function amountToCents(raw: string): number | null {
  const part = parseScaledDecimal(raw);
  return part ? roundScaledToCents(part) : null;
}

function moneyAmountToCents(raw: string): number | null {
  const text = raw.trim();
  if (!MONEY_AMOUNT.test(text)) return null;
  return amountToCents(text);
}

function formatCents(cents: number): string {
  const whole = Math.floor(cents / 100);
  const fraction = Math.max(0, cents % 100);
  return `${whole}.${String(fraction).padStart(2, "0")}`;
}

function feeOnTotalCents(totalCents: number, feeRate: string): number | null {
  const rate = parseScaledDecimal(feeRate);
  if (!rate) return null;
  const denominator = 10 ** rate.scale;
  return Math.floor((totalCents * rate.value + Math.floor(denominator / 2)) / denominator);
}

/**
 * Readable live example: tax and freight are added to items first, the full
 * total is rounded once, and the fee is calculated on that full rounded total.
 * If the full total is over the maximum, stop before any fee calculation.
 */
export function paymentPolicyExample(draft: PaymentPolicyDraft): string {
  const values = [draft.exampleSubtotal, draft.exampleTax, draft.exampleFreight];
  const totalCents = sumExampleAmountsToCents(values);
  if (totalCents === null) {
    return "Enter non-negative numbers for the example items, tax, and freight to preview the fee.";
  }
  const currency = draft.currency.trim().toUpperCase() || "currency";
  const itemsText = formatCents(sumExampleAmountsToCents([values[0]]) ?? 0);
  const taxText = formatCents(sumExampleAmountsToCents([values[1]]) ?? 0);
  const freightText = formatCents(sumExampleAmountsToCents([values[2]]) ?? 0);
  const totalText = formatCents(totalCents);
  let text = `${currency} ${itemsText} items + ${currency} ${taxText} tax + ${currency} ${freightText} freight = ${currency} ${totalText} full rounded total after tax and freight.`;

  const maxRaw = draft.maxTotal.trim();
  if (maxRaw) {
    const maxCents = moneyAmountToCents(maxRaw);
    if (maxCents !== null && totalCents > maxCents) {
      return `${text} Not allowed: the full total exceeds the maximum total of ${currency} ${formatCents(maxCents)}.`;
    }
  }

  const thresholdRaw = draft.feeThreshold.trim();
  const thresholdCents = thresholdRaw ? moneyAmountToCents(thresholdRaw) : null;
  if (!thresholdRaw || thresholdCents === null) {
    return `${text} Enter a valid fee threshold to check whether the fee applies.`;
  }
  const inclusive = draft.thresholdMode !== "exclusive";
  const thresholdText = formatCents(thresholdCents);
  const applies = inclusive ? totalCents >= thresholdCents : totalCents > thresholdCents;
  if (!applies) {
    return (
      text +
      (inclusive
        ? ` No fee: the full total is below ${currency} ${thresholdText}; the fee applies when the full total is at least that amount.`
        : ` No fee: the full total is not above ${currency} ${thresholdText}; the fee applies only when the full total is above that amount.`)
    );
  }

  const feeRate = percentToFractionString(draft.feeRatePercent);
  if (feeRate === null) {
    return `${text} The fee threshold is met; enter a fee rate from 0 to 100 to calculate the fee.`;
  }
  const feeCents = feeOnTotalCents(totalCents, feeRate);
  if (feeCents === null) {
    return `${text} Enter smaller example amounts to calculate the fee.`;
  }
  const percentText = fractionStringToPercent(feeRate) ?? draft.feeRatePercent.trim();
  const finalTotalText = formatCents(totalCents + feeCents);
  const feeText = formatCents(feeCents);
  const thresholdReason = inclusive
    ? `the full total is at least ${currency} ${thresholdText}`
    : `the full total is above ${currency} ${thresholdText}`;
  text += ` Fee applies because ${thresholdReason}. The fee is ${percentText}% of the base total ${currency} ${totalText} = ${currency} ${feeText}. Final total including fee: ${currency} ${finalTotalText} (base ${currency} ${totalText} + fee ${currency} ${feeText}).`;
  return text;
}

export type PaymentPolicyEditorProps = {
  draft: PaymentPolicyDraft;
  onChange: (draft: PaymentPolicyDraft) => void;
  existingPolicy?: PaymentPolicy | null;
  reviewing?: boolean;
  lessonText?: string;
  onConfirm?: () => void;
  onCancelReview?: () => void;
  confirmLabel?: string;
  disabled?: boolean;
  testIdPrefix?: string;
};

export function PaymentPolicyEditor({
  draft,
  onChange,
  existingPolicy = null,
  reviewing = false,
  lessonText = "",
  onConfirm,
  onCancelReview,
  confirmLabel = "Confirm and save",
  disabled = false,
  testIdPrefix = "payment-policy",
}: PaymentPolicyEditorProps) {
  const rawId = useId();
  const idPrefix = rawId.replace(/:/g, "");
  const editMode = Boolean(existingPolicy);
  const errors = collectPaymentPolicyDraftErrors(draft, { existing: existingPolicy });
  const [touched, setTouched] = React.useState<Partial<Record<keyof PaymentPolicyDraft, boolean>>>({});
  const rateFraction = percentToFractionString(draft.feeRatePercent);
  const preview = paymentPolicyFromDraft(draft, {
    existing: existingPolicy,
    id: existingPolicy ? undefined : "preview",
  });
  const exampleText = paymentPolicyExample(draft);
  const exampleErrors = {
    exampleSubtotal: draft.exampleSubtotal.trim() && !NON_NEGATIVE_DECIMAL.test(draft.exampleSubtotal.trim())
      ? "Use a non-negative number."
      : "",
    exampleTax: draft.exampleTax.trim() && !NON_NEGATIVE_DECIMAL.test(draft.exampleTax.trim())
      ? "Use a non-negative number."
      : "",
    exampleFreight: draft.exampleFreight.trim() && !NON_NEGATIVE_DECIMAL.test(draft.exampleFreight.trim())
      ? "Use a non-negative number."
      : "",
  };
  const existingRevision = existingPolicy
    ? paymentPolicyDraftRevision(existingPolicy)
    : null;

  const fieldId = (name: string) => `${idPrefix}-${name}`;
  const errorId = (name: string) => `${idPrefix}-${name}-error`;
  const update = <K extends keyof PaymentPolicyDraft>(key: K, value: PaymentPolicyDraft[K]) => {
    setTouched((previous) => (previous[key] ? previous : { ...previous, [key]: true }));
    onChange({ ...draft, [key]: value });
  };
  const describe = (...ids: Array<string | false | undefined>) =>
    ids.filter(Boolean).join(" ") || undefined;
  const visiblePolicyError = (name: keyof PaymentPolicyDraftFieldErrors) => {
    if (!errors[name]) return null;
    if (name === "allowedCategories") return errors[name] ?? null;
    const value = draft[name];
    const hasValue = typeof value === "string" && value.trim().length > 0;
    return hasValue || touched[name] ? errors[name] ?? null : null;
  };
  const methodError = visiblePolicyError("method");
  const currencyError = visiblePolicyError("currency");
  const categoriesError = visiblePolicyError("allowedCategories");
  const maxTotalError = visiblePolicyError("maxTotal");
  const feeThresholdError = visiblePolicyError("feeThreshold");
  const feeRateError = visiblePolicyError("feeRatePercent");
  const prefix = testIdPrefix;

  return (
    <fieldset
      className="min-w-0 space-y-2 rounded-md border bg-background/70 p-2"
      aria-label={editMode ? "Correct payment option" : "Payment option editor"}
      data-testid={`${prefix}-editor`}
    >
      <legend className="px-0.5 text-[11px] font-medium">
        {editMode ? "Correct payment option" : "Payment option (one method per form)"}
      </legend>
      <p className="text-[10px] text-muted-foreground break-words">
        Opt-in guidance for document lessons only. No payment is charged or processed automatically.
      </p>

      <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        <div className="min-w-0 space-y-0.5">
          <label htmlFor={fieldId("method")} className="block text-[10px] text-muted-foreground">
            Payment method
          </label>
          <Input
            id={fieldId("method")}
            value={draft.method}
            onChange={(event) => update("method", event.target.value)}
            placeholder="credit_card"
            className="h-8 w-full text-xs"
            aria-label="Payment method"
            aria-invalid={Boolean(methodError)}
            aria-describedby={describe(methodError && errorId("method"), editMode && fieldId("method-help"))}
            readOnly={editMode}
            disabled={disabled}
            autoComplete="off"
            maxLength={60}
            data-testid={`${prefix}-method`}
          />
          {methodError && (
            <p id={errorId("method")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {methodError}
            </p>
          )}
          {editMode && (
            <p id={fieldId("method-help")} className="text-[10px] text-muted-foreground break-words">
              This payment method cannot be changed while correcting so other payment options are kept.
            </p>
          )}
        </div>

        <div className="min-w-0 space-y-0.5">
          <label htmlFor={fieldId("currency")} className="block text-[10px] text-muted-foreground">
            Currency
          </label>
          <Input
            id={fieldId("currency")}
            value={draft.currency}
            onChange={(event) => update("currency", event.target.value)}
            placeholder="USD"
            className="h-8 w-full text-xs"
            aria-label="Currency"
            aria-invalid={Boolean(currencyError)}
            aria-describedby={describe(currencyError && errorId("currency"))}
            disabled={disabled}
            autoComplete="off"
            maxLength={20}
            data-testid={`${prefix}-currency`}
          />
          {currencyError && (
            <p id={errorId("currency")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {currencyError}
            </p>
          )}
        </div>

        <div className="min-w-0 space-y-0.5 sm:col-span-2">
          <label htmlFor={fieldId("categories")} className="block text-[10px] text-muted-foreground">
            Allowed categories (comma separated)
          </label>
          <Input
            id={fieldId("categories")}
            value={draft.allowedCategories}
            onChange={(event) => update("allowedCategories", event.target.value)}
            placeholder="parts, service"
            className="h-8 w-full text-xs"
            aria-label="Allowed categories (comma separated)"
            aria-invalid={Boolean(categoriesError)}
            aria-describedby={describe(categoriesError && errorId("categories"), fieldId("categories-help"))}
            disabled={disabled}
            autoComplete="off"
            data-testid={`${prefix}-categories`}
          />
          {categoriesError && (
            <p id={errorId("categories")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {categoriesError}
            </p>
          )}
          <p id={fieldId("categories-help")} className="text-[10px] text-muted-foreground break-words">
            Required. Enter one or more exact category names, separated by commas (for example, parts or service).
          </p>
        </div>

        <div className="min-w-0 space-y-0.5">
          <label htmlFor={fieldId("max-total")} className="block text-[10px] text-muted-foreground">
            Maximum total
          </label>
          <Input
            id={fieldId("max-total")}
            value={draft.maxTotal}
            onChange={(event) => update("maxTotal", event.target.value)}
            placeholder="0.00"
            inputMode="decimal"
            className="h-8 w-full text-xs"
            aria-label="Maximum total"
            aria-invalid={Boolean(maxTotalError)}
            aria-describedby={describe(maxTotalError && errorId("max-total"), fieldId("max-total-help"))}
            disabled={disabled}
            autoComplete="off"
            maxLength={24}
            data-testid={`${prefix}-max-total`}
          />
          {maxTotalError && (
            <p id={errorId("max-total")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {maxTotalError}
            </p>
          )}
          <p id={fieldId("max-total-help")} className="text-[10px] text-muted-foreground break-words">
            Up to two decimal places.
          </p>
        </div>

        <div className="min-w-0 space-y-0.5">
          <label htmlFor={fieldId("fee-threshold")} className="block text-[10px] text-muted-foreground">
            Fee threshold
          </label>
          <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
            <Input
              id={fieldId("fee-threshold")}
              value={draft.feeThreshold}
              onChange={(event) => update("feeThreshold", event.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              className="h-8 w-full text-xs"
              aria-label="Fee threshold"
              aria-invalid={Boolean(feeThresholdError)}
              aria-describedby={describe(feeThresholdError && errorId("fee-threshold"), fieldId("fee-threshold-help"))}
              disabled={disabled}
              autoComplete="off"
              maxLength={24}
              data-testid={`${prefix}-fee-threshold`}
            />
            <select
              value={draft.thresholdMode}
              onChange={(event) =>
                update("thresholdMode", event.target.value === "exclusive" ? "exclusive" : "inclusive")
              }
              className="h-8 w-full min-w-0 rounded-md border bg-background px-2 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
              aria-label="Fee threshold applies"
              disabled={disabled}
              data-testid={`${prefix}-threshold-mode`}
            >
              <option value="inclusive">At or above this amount</option>
              <option value="exclusive">Only above this amount</option>
            </select>
          </div>
          {feeThresholdError && (
            <p id={errorId("fee-threshold")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {feeThresholdError}
            </p>
          )}
          <p id={fieldId("fee-threshold-help")} className="text-[10px] text-muted-foreground break-words">
            Up to two decimal places. Cannot be more than the maximum total.
          </p>
        </div>

        <div className="min-w-0 space-y-0.5 sm:col-span-2">
          <label htmlFor={fieldId("fee-rate")} className="block text-[10px] text-muted-foreground">
            Fee rate (%)
          </label>
          <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
            <Input
              id={fieldId("fee-rate")}
              value={draft.feeRatePercent}
              onChange={(event) => update("feeRatePercent", event.target.value)}
              placeholder="0–100"
              inputMode="decimal"
              className="h-8 w-full text-xs"
              aria-label="Fee rate (%)"
              aria-invalid={Boolean(feeRateError)}
              aria-describedby={describe(
                feeRateError && errorId("fee-rate"),
                fieldId("fee-rate-help"),
                fieldId("fee-rate-fraction")
              )}
              disabled={disabled}
              autoComplete="off"
              maxLength={14}
              data-testid={`${prefix}-fee-rate`}
            />
            <p
              id={fieldId("fee-rate-fraction")}
              className="self-center text-[10px] text-muted-foreground break-words"
              aria-live="polite"
              data-testid={`${prefix}-rate-fraction`}
            >
              {draft.feeRatePercent.trim()
                ? rateFraction !== null
                  ? `Saved exactly as ${rateFraction}.`
                  : "Enter a percentage from 0 to 100."
                : "Enter a percentage from 0 to 100. It is saved as an exact decimal."}
            </p>
          </div>
          {feeRateError && (
            <p id={errorId("fee-rate")} className="text-[10px] text-red-600 dark:text-red-400 break-words">
              {feeRateError}
            </p>
          )}
          <p id={fieldId("fee-rate-help")} className="text-[10px] text-muted-foreground">
            No rate is filled in for you. A percentage such as 2.4% is saved as an exact decimal (0.024).
          </p>
        </div>
      </div>

      <div className="min-w-0 space-y-1 rounded border bg-muted/20 p-1.5">
        <p className="text-[10px] font-medium">Live example (not saved)</p>
        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
          <div className="min-w-0 space-y-0.5">
            <label htmlFor={fieldId("example-subtotal")} className="block text-[10px] text-muted-foreground">
              Example items subtotal
            </label>
            <Input
              id={fieldId("example-subtotal")}
              value={draft.exampleSubtotal}
              onChange={(event) => update("exampleSubtotal", event.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              className="h-7 w-full text-xs"
              aria-label="Example items subtotal"
              aria-invalid={Boolean(exampleErrors.exampleSubtotal)}
              disabled={disabled}
              autoComplete="off"
              maxLength={18}
              data-testid={`${prefix}-example-subtotal`}
            />
          </div>
          <div className="min-w-0 space-y-0.5">
            <label htmlFor={fieldId("example-tax")} className="block text-[10px] text-muted-foreground">
              Example tax
            </label>
            <Input
              id={fieldId("example-tax")}
              value={draft.exampleTax}
              onChange={(event) => update("exampleTax", event.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              className="h-7 w-full text-xs"
              aria-label="Example tax"
              aria-invalid={Boolean(exampleErrors.exampleTax)}
              disabled={disabled}
              autoComplete="off"
              maxLength={18}
              data-testid={`${prefix}-example-tax`}
            />
          </div>
          <div className="min-w-0 space-y-0.5">
            <label htmlFor={fieldId("example-freight")} className="block text-[10px] text-muted-foreground">
              Example freight
            </label>
            <Input
              id={fieldId("example-freight")}
              value={draft.exampleFreight}
              onChange={(event) => update("exampleFreight", event.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              className="h-7 w-full text-xs"
              aria-label="Example freight"
              aria-invalid={Boolean(exampleErrors.exampleFreight)}
              disabled={disabled}
              autoComplete="off"
              maxLength={18}
              data-testid={`${prefix}-example-freight`}
            />
          </div>
        </div>
        {Object.values(exampleErrors).some(Boolean) && (
          <p className="text-[10px] text-red-600 dark:text-red-400 break-words">
            Example amounts are for illustration only; use non-negative numbers.
          </p>
        )}
        <p
          className="text-[11px] text-foreground break-words"
          aria-live="polite"
          aria-atomic="true"
          data-testid={`${prefix}-example`}
        >
          {exampleText}
        </p>
      </div>

      {reviewing && preview.policy && (
        <div
          role="group"
          aria-label="Review payment option before saving"
          className="min-w-0 space-y-1.5 rounded border border-blue-300 dark:border-blue-700 bg-blue-50/70 dark:bg-blue-900/20 p-2"
          data-testid={`${prefix}-review`}
        >
          <p className="text-[11px] font-medium">Review before saving</p>
          {lessonText.trim() && (
            <p className="text-[10px] text-muted-foreground break-words" data-testid={`${prefix}-review-lesson`}>
              <span className="font-medium">Lesson text (unchanged): </span>
              <span className="whitespace-pre-wrap text-foreground">{lessonText}</span>
            </p>
          )}
          <p
            className="text-[11px] font-medium break-words"
            data-testid={`${prefix}-review-summary`}
          >
            {summarizePaymentPolicy(preview.policy)}
          </p>
          {editMode && existingRevision !== null && preview.materialChange && (
            <p className="text-[10px] text-muted-foreground" data-testid={`${prefix}-review-revision`}>
              Policy revision {existingRevision} → {preview.policy.revision}
            </p>
          )}
          <p className="text-[10px] text-muted-foreground break-words">
            Explicit confirmation is required before saving. No automatic or real payment is made.
          </p>
          <div className="flex flex-wrap gap-1.5">
            <Button
              type="button"
              size="sm"
              className="h-7 text-xs"
              onClick={onConfirm}
              disabled={disabled || !onConfirm}
              data-testid={`${prefix}-confirm`}
            >
              {confirmLabel}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              onClick={onCancelReview}
              disabled={disabled || !onCancelReview}
              data-testid={`${prefix}-back`}
            >
              Back to edit
            </Button>
          </div>
        </div>
      )}
    </fieldset>
  );
}

function paymentPolicyDraftRevision(policy: PaymentPolicy): number {
  const revision = asRecord(policy)?.revision;
  return typeof revision === "number" && Number.isInteger(revision) && revision >= 1
    ? revision
    : 1;
}

export default PaymentPolicyEditor;
