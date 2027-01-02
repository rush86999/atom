'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import apiClientDefault, { apiClient as apiClientNamed } from "@/lib/api-client";

/**
 * Inline, self-contained schedule review card for chat.
 *
 * This file deliberately has no dependency on the workflows page or on a
 * persisted draft: the parsed request lives in component state only. No
 * network request happens before "Review schedule", and after an explicit
 * workflow selection the read-only weekly-match lookup runs automatically
 * (debounced for edits, with stale responses ignored). No write is ever
 * automatic: every write is an explicit, non-retried user action whose
 * result is verified with a GET.
 */

export interface ScheduleIntent {
  workflowName: string;
  /** 0 = Monday, 1 = Tuesday, ... 6 = Sunday (APScheduler/backend order). */
  dayOfWeek: number;
  hour: number;
  minute: number;
  timezone: string;
}

export interface ScheduleReviewProps {
  request: string;
  /** Trusted assistant row UUID linking this review to a persisted schedule. */
  messageId?: string;
  /** Explicit wire-name alias for messageId. */
  scheduleReviewMessageId?: string;
}

interface WorkflowOption {
  id: string;
  name: string;
  description: string;
  revision: number | string | null;
}

type JobState = "active" | "paused";

interface JobVerification {
  workflow_id: string;
  job_id: string;
  state: JobState;
  next_run_time: string | null;
}

type JobHistoryAction = "created" | "paused" | "resumed";

interface JobHistoryEvent {
  action: JobHistoryAction;
  actor_id: string;
  at: string;
}

interface JobHistory {
  events: JobHistoryEvent[];
  truncated: boolean;
}

type HistoryView =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; events: JobHistoryEvent[]; truncated: boolean }
  | { status: "error"; message: string };

interface ParsedTime {
  hour: number;
  minute: number;
}

type BusyAction = "review" | "schedule" | "verify" | "pause" | "resume" | null;
type VerificationContext = "schedule" | "check" | "pause" | "resume";
type LookupState = "unchecked" | "checking" | "none" | "error";
type ExistingScheduleLookup = { kind: "none" } | { kind: "existing"; jobId: string };

interface WeeklyListSchedule {
  job_id: string;
  day_of_week: number;
  hour: number;
  minute: number;
  timezone: string;
}

interface LinkedReviewTarget {
  workflowId: string;
  jobId: string;
  dayOfWeek: number;
  hour: number;
  minute: number;
  timezone: string;
}

interface WeeklyScheduleList {
  schedules: WeeklyListSchedule[];
  truncated: boolean;
}

type WeeklyListView =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; schedules: WeeklyListSchedule[]; truncated: boolean }
  | { status: "error"; message: string };

interface ApiClientLike {
  get: (url: string, config?: Record<string, unknown>) => Promise<unknown>;
  post: (url: string, data?: unknown, config?: Record<string, unknown>) => Promise<unknown>;
}

// The real module exports the same client as both a default and a named
// export. Accept either shape so test doubles (and the app) work either way.
const client = (apiClientNamed ?? apiClientDefault) as unknown as ApiClientLike;

const WORKFLOWS_URL = "/api/v1/workflows/workflows";
const NO_RETRY: Record<string, unknown> = { retry: false };
const DEFAULT_TIMEZONE = "UTC";
const MAX_REQUEST_LENGTH = 500;
const LOOKUP_DEBOUNCE_MS = 300;

const WORKDAY_LABELS = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
] as const;

const WEEKDAY_OPTIONS = WORKDAY_LABELS.map((label, value) => ({ value, label }));

/* -------------------------------------------------------------------------- */
/* Request parsing                                                            */
/* -------------------------------------------------------------------------- */

const WEEKDAY_PATTERN =
  "monday|mon|tuesday|tues|tue|wednesday|weds|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun";

const WEEKDAY_ALIASES: Record<string, number> = {
  monday: 0,
  mon: 0,
  tuesday: 1,
  tue: 1,
  wednesday: 2,
  wed: 2,
  thursday: 3,
  thur: 3,
  friday: 4,
  fri: 4,
  saturday: 5,
  sat: 5,
  sunday: 6,
  sun: 6,
};

function weekdayNumber(token: string): number | null {
  // Handles plural/abbreviated forms ("Mondays", "Tues", "Thurs", "Weds").
  const normalized = token.toLowerCase().replace(/s$/, "");
  const value = WEEKDAY_ALIASES[normalized];
  return typeof value === "number" ? value : null;
}

// Every/each + weekday, "weekly on weekday", and plural weekdays ("Mondays",
// "on Mondays"). A singular bare weekday ("Monday at 9") is intentionally not
// a recurring schedule and is rejected.
const RECURRENCE_PATTERNS: RegExp[] = [
  new RegExp(
    `\\b(?:every|each)\\s+(?:(?:single\\s+)?week[,\\s]+on\\s+|week[,\\s]+)?(?:on\\s+)?(${WEEKDAY_PATTERN})s?\\b`,
    "i",
  ),
  new RegExp(`\\bweekly(?:[,\\s]+(?:on|every))?[,\\s]+(${WEEKDAY_PATTERN})s?\\b`, "i"),
  new RegExp(`\\b(?:on\\s+)?(${WEEKDAY_PATTERN})s\\b`, "i"),
];

// 12-hour time, with an optional :MM and a required AM/PM marker.
const TIME_12_RE =
  /(?:^|[^0-9:])(1[0-2]|0?[1-9])(?::([0-5][0-9]))?\s*(a\.?m\.?|p\.?m\.?)(?![a-z])/i;
// 24-hour time with minutes (09:30, 9:30, 21:05).
const TIME_24_RE = /(?:^|[^0-9:])([01]?[0-9]|2[0-3]):([0-5][0-9])(?![0-9])/;
const NOON_RE = /\b(noon|midnight)\b/i;
// Hour with "at" and no minutes ("at 9", "at 9 o'clock"), but not a 12/24h
// time that already failed validation or a trailing malformed AM/PM marker.
const BARE_HOUR_RE =
  /\bat\s+([01]?[0-9]|2[0-3])(?:\s*o'?clock)?(?![\d:])(?!\s*(?:a\.?m\.?|p\.?m\.?))/i;

const IANA_ZONE_RE =
  /\b((?:(?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific|Arctic|Etc|US|Canada|Brazil|Chile|Mexico)\/)[A-Za-z0-9_+\-]+(?:\/[A-Za-z0-9_+\-]+)*)\b/i;

interface FoundTime extends ParsedTime {
  index: number;
  end: number;
}

function findTime(text: string): FoundTime | null {
  const twelve = TIME_12_RE.exec(text);
  if (twelve) {
    let hour = Number(twelve[1]);
    const minute = Number(twelve[2] ?? "0");
    const meridiem = twelve[3].toLowerCase().replace(/\./g, "");
    if (meridiem === "am") {
      if (hour === 12) hour = 0;
    } else if (hour !== 12) {
      hour += 12;
    }
    if (hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59) {
      return { hour, minute, index: twelve.index, end: twelve.index + twelve[0].length };
    }
  }

  const twentyFour = TIME_24_RE.exec(text);
  if (twentyFour) {
    const hour = Number(twentyFour[1]);
    const minute = Number(twentyFour[2]);
    return {
      hour,
      minute,
      index: twentyFour.index,
      end: twentyFour.index + twentyFour[0].length,
    };
  }

  const noon = NOON_RE.exec(text);
  if (noon) {
    return {
      hour: /^noon$/i.test(noon[1]) ? 12 : 0,
      minute: 0,
      index: noon.index,
      end: noon.index + noon[0].length,
    };
  }

  const bare = BARE_HOUR_RE.exec(text);
  if (bare) {
    return {
      hour: Number(bare[1]),
      minute: 0,
      index: bare.index,
      end: bare.index + bare[0].length,
    };
  }

  return null;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function phrasePattern(phrases: string[]): RegExp {
  const alternatives = [...phrases]
    .sort((a, b) => b.length - a.length)
    .map(escapeRegExp)
    .join("|");
  return new RegExp(`\\b(?:${alternatives})\\b`, "i");
}

function canonicalizeIanaTimeZone(value: string): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 64 || /\s/.test(trimmed)) return null;
  // Accept canonical IANA names and UTC/GMT. Reject raw numeric offsets.
  if (!/^(?:UTC|GMT|(?:[A-Za-z][A-Za-z0-9_+\-]*\/)+[A-Za-z0-9_+\-]+)$/.test(trimmed)) {
    return null;
  }
  try {
    const resolved = new Intl.DateTimeFormat("en-US", { timeZone: trimmed }).resolvedOptions().timeZone;
    if (!resolved) return null;
    return /^(?:UTC|GMT)$/i.test(trimmed) ? "UTC" : resolved;
  } catch {
    return null;
  }
}

export function isValidIanaTimeZone(value: string): boolean {
  return canonicalizeIanaTimeZone(value) !== null;
}

function getSupportedTimeZones(): string[] {
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    if (typeof intl.supportedValuesOf === "function") {
      const zones = intl.supportedValuesOf("timeZone");
      if (Array.isArray(zones)) return zones;
    }
  } catch {
    // Older runtimes: curated aliases and fallback suggestions still work.
  }
  return [];
}

const REGION_ZONE_PATTERNS: Array<[RegExp, string]> = [
  [/\b(?:china\s+(?:standard\s+)?time|CST\s+China)\b/i, "Asia/Shanghai"],
  [/\b(?:india(?:n)?\s+(?:standard\s+)?time|IST)\b/i, "Asia/Kolkata"],
  [/\b(?:japan(?:ese)?\s+(?:standard\s+)?time|JST)\b/i, "Asia/Tokyo"],
  [/\b(?:singapore\s+(?:standard\s+)?time|SGT)\b/i, "Asia/Singapore"],
  [/\b(?:gulf\s+standard\s+time|GST)\b/i, "Asia/Dubai"],
  [/\b(?:australian\s+eastern\s+(?:(?:standard|daylight)\s+)?time|AEST|AEDT)\b/i, "Australia/Sydney"],
  [/\b(?:new\s+zealand\s+(?:(?:standard|daylight)\s+)?time|NZST|NZDT)\b/i, "Pacific/Auckland"],
  [/\b(?:central\s+european\s+(?:(?:standard|summer)\s+)?time|CET|CEST)\b/i, "Europe/Paris"],
  [/\b(?:eastern\s+european\s+(?:(?:standard|summer)\s+)?time|EET|EEST)\b/i, "Europe/Athens"],
  [/\b(?:western\s+european\s+(?:(?:standard|summer)\s+)?time|WET|WEST)\b/i, "Europe/Lisbon"],
  [/\b(?:eastern\s+(?:(?:standard|daylight)\s+)?time|ET|EST|EDT)\b/i, "America/New_York"],
  [/\b(?:central\s+(?:(?:standard|daylight)\s+)?time|CT|CST|CDT)\b/i, "America/Chicago"],
  [/\b(?:mountain\s+(?:(?:standard|daylight)\s+)?time|MT|MST|MDT)\b/i, "America/Denver"],
  [/\b(?:pacific\s+(?:(?:standard|daylight)\s+)?time|PT|PST|PDT)\b/i, "America/Los_Angeles"],
  [/\b(?:atlantic\s+(?:(?:standard|daylight)\s+)?time|AST|ADT)\b/i, "America/Halifax"],
  [/\b(?:newfoundland\s+(?:(?:standard|daylight)\s+)?time|NST|NDT)\b/i, "America/St_Johns"],
];

const CITY_ZONE_GROUPS: Array<[string[], string]> = [
  [["toronto", "ottawa", "montreal"], "America/Toronto"],
  [["vancouver"], "America/Vancouver"],
  [["calgary", "edmonton"], "America/Edmonton"],
  [["winnipeg"], "America/Winnipeg"],
  [["halifax"], "America/Halifax"],
  [["st. john's", "st johns", "newfoundland"], "America/St_Johns"],
  [
    [
      "new york",
      "new york city",
      "nyc",
      "boston",
      "philadelphia",
      "washington",
      "washington dc",
      "miami",
      "atlanta",
      "detroit",
    ],
    "America/New_York",
  ],
  [
    [
      "chicago",
      "dallas",
      "houston",
      "austin",
      "san antonio",
      "minneapolis",
      "st. louis",
      "kansas city",
    ],
    "America/Chicago",
  ],
  [["denver", "salt lake city"], "America/Denver"],
  [["phoenix"], "America/Phoenix"],
  [
    ["los angeles", "san francisco", "seattle", "san diego", "las vegas", "portland"],
    "America/Los_Angeles",
  ],
  [["anchorage"], "America/Anchorage"],
  [["honolulu", "hawaii"], "Pacific/Honolulu"],
  [["london", "uk", "united kingdom"], "Europe/London"],
  [["dublin", "ireland"], "Europe/Dublin"],
  [["lisbon", "portugal"], "Europe/Lisbon"],
  [["paris", "france"], "Europe/Paris"],
  [["berlin", "germany", "frankfurt", "munich"], "Europe/Berlin"],
  [["madrid", "barcelona", "spain"], "Europe/Madrid"],
  [["rome", "milan", "italy"], "Europe/Rome"],
  [["amsterdam", "netherlands"], "Europe/Amsterdam"],
  [["brussels", "belgium"], "Europe/Brussels"],
  [["vienna", "austria"], "Europe/Vienna"],
  [["zurich", "geneva", "switzerland"], "Europe/Zurich"],
  [["stockholm", "sweden"], "Europe/Stockholm"],
  [["oslo", "norway"], "Europe/Oslo"],
  [["copenhagen", "denmark"], "Europe/Copenhagen"],
  [["helsinki", "finland"], "Europe/Helsinki"],
  [["warsaw", "poland"], "Europe/Warsaw"],
  [["prague", "czechia", "czech republic"], "Europe/Prague"],
  [["budapest", "hungary"], "Europe/Budapest"],
  [["athens", "greece"], "Europe/Athens"],
  [["istanbul", "turkey"], "Europe/Istanbul"],
  [["moscow", "russia"], "Europe/Moscow"],
  [["kyiv", "kiev", "ukraine"], "Europe/Kyiv"],
  [["tokyo", "japan"], "Asia/Tokyo"],
  [["seoul", "south korea"], "Asia/Seoul"],
  [["beijing", "shanghai", "china"], "Asia/Shanghai"],
  [["hong kong"], "Asia/Hong_Kong"],
  [["singapore"], "Asia/Singapore"],
  [["kolkata", "mumbai", "delhi", "new delhi", "india"], "Asia/Kolkata"],
  [["karachi", "pakistan"], "Asia/Karachi"],
  [["dhaka", "bangladesh"], "Asia/Dhaka"],
  [["dubai", "uae", "united arab emirates"], "Asia/Dubai"],
  [["bangkok", "thailand"], "Asia/Bangkok"],
  [["jakarta", "indonesia"], "Asia/Jakarta"],
  [["manila", "philippines"], "Asia/Manila"],
  [["kuala lumpur", "malaysia"], "Asia/Kuala_Lumpur"],
  [["sydney", "canberra"], "Australia/Sydney"],
  [["melbourne"], "Australia/Melbourne"],
  [["brisbane"], "Australia/Brisbane"],
  [["perth"], "Australia/Perth"],
  [["auckland", "new zealand"], "Pacific/Auckland"],
  [["cairo", "egypt"], "Africa/Cairo"],
  [["johannesburg", "south africa"], "Africa/Johannesburg"],
  [["lagos", "nigeria"], "Africa/Lagos"],
  [["nairobi", "kenya"], "Africa/Nairobi"],
  [["sao paulo", "são paulo", "brazil"], "America/Sao_Paulo"],
  [["mexico city", "mexico"], "America/Mexico_City"],
  [["buenos aires", "argentina"], "America/Argentina/Buenos_Aires"],
  [["bogota", "bogotá", "colombia"], "America/Bogota"],
  [["santiago", "chile"], "America/Santiago"],
  [["lima", "peru"], "America/Lima"],
];

const CITY_ZONE_PATTERNS: Array<[RegExp, string]> = CITY_ZONE_GROUPS.map(
  ([phrases, zone]) => [phrasePattern(phrases), zone],
);

let dynamicCityPatterns: Array<[RegExp, string]> | null = null;

function getDynamicCityPatterns(): Array<[RegExp, string]> {
  if (dynamicCityPatterns) return dynamicCityPatterns;
  const patterns: Array<[RegExp, string]> = [];
  for (const zone of getSupportedTimeZones()) {
    if (typeof zone !== "string" || !zone.includes("/")) continue;
    const city = zone.slice(zone.lastIndexOf("/") + 1).replace(/_/g, " ");
    if (city.length < 4) continue;
    patterns.push([new RegExp(`\\b${escapeRegExp(city)}\\b`, "i"), zone]);
  }
  dynamicCityPatterns = patterns;
  return patterns;
}

function matchTimeZoneAlias(text: string): string | null {
  // A named city is more specific than a region label ("Eastern Time
  // (Toronto)"), so check the curated city names first.
  for (const [pattern, zone] of CITY_ZONE_PATTERNS) {
    if (pattern.test(text)) return zone;
  }
  for (const [pattern, zone] of REGION_ZONE_PATTERNS) {
    if (pattern.test(text)) return zone;
  }
  // Common city names not in the curated list ("Nairobi", "Casablanca", ...).
  for (const [pattern, zone] of getDynamicCityPatterns()) {
    if (pattern.test(text)) return zone;
  }
  return null;
}

function extractTimeZone(
  scheduleSpec: string,
  afterTime: string,
): { timezone: string | null; invalid: boolean } {
  const texts = [afterTime, scheduleSpec].filter((text) => text.trim().length > 0);

  for (const text of texts) {
    const iana = IANA_ZONE_RE.exec(text);
    if (iana) {
      const canonical = canonicalizeIanaTimeZone(iana[1]);
      return canonical
        ? { timezone: canonical, invalid: false }
        : { timezone: null, invalid: true };
    }
  }

  for (const text of texts) {
    // Numeric offsets are not IANA zone names; do not silently turn them into
    // UTC or a nearby city.
    if (/\b(?:UTC|GMT)\s*[+-]\s*\d/i.test(text)) {
      return { timezone: null, invalid: true };
    }
    if (/\b(?:UTC|GMT|Zulu)\b/i.test(text) || /\bcoordinated\s+universal\s+time\b/i.test(text)) {
      return { timezone: "UTC", invalid: false };
    }
    const alias = matchTimeZoneAlias(text);
    if (alias) return { timezone: alias, invalid: false };
  }

  return { timezone: null, invalid: false };
}

function findRecurrence(
  text: string,
): { index: number; length: number; dayOfWeek: number } | null {
  let best: { index: number; length: number; dayOfWeek: number } | null = null;
  for (const pattern of RECURRENCE_PATTERNS) {
    const match = pattern.exec(text);
    if (!match) continue;
    const dayOfWeek = weekdayNumber(match[1]);
    if (dayOfWeek === null) continue;
    if (
      !best ||
      match.index < best.index ||
      (match.index === best.index && match[0].length > best.length)
    ) {
      best = { index: match.index, length: match[0].length, dayOfWeek };
    }
  }
  return best;
}

const REQUEST_PREFIX_RE =
  /^(?:(?:hi|hello|hey)(?:\s+atom)?[,!]?\s+)?(?:(?:please|kindly)\s+){0,2}(?:(?:(?:can|could|would|will)\s+(?:you|we|i)\s+(?:(?:please|kindly)\s+)?)|(?:(?:i|we)\s+(?:want|need)(?:\s+you)?\s+to\s+)|(?:(?:i|we)(?:'d|\s+would)\s+like(?:\s+you)?\s+to\s+))?schedule\b/i;

const NEGATED_SCHEDULE_RE =
  /\b(?:don'?t|do\s+not|does\s+not|doesn'?t|did\s+not|didn'?t|never|not|no|won'?t|will\s+not|wouldn'?t|shouldn'?t|should\s+not|cannot|can'?t|avoid|stop|cancel|without|skip)\b[^.!?]{0,45}?\bschedul(?:e|ing)\b/i;

const HYPOTHETICAL_SCHEDULE_RE =
  /\b(?:what\s+if|if|suppose|supposing|assuming|imagine|imagining|hypothetically|hypothetical|pretend|pretending|in\s+theory|theoretically|for\s+example|for\s+instance|e\.g\.|maybe|perhaps|possibly)\b[^.!?]{0,100}?\bschedule\b/i;

// A request that talks itself out of scheduling at the end ("...? No, cancel
// that.") is not a positive scheduling request.
const TRAILING_CANCEL_RE =
  /(?:[.!?]\s*|\s*[,;–—-]\s*|\s+)(?:actually\s+)?(?:no|nope|never\s*mind|nevermind|forget\s+that|forget\s+it|cancel\s+that|don'?t(?:\s+do\s+it)?|do\s+not(?:\s+do\s+it)?)\b[.!?]*\s*$/i;

const GENERIC_TARGET_RE =
  /^(?:it|this|that|these|those|something|anything|nothing|everything|stuff|things?|tasks?|jobs?|workflows?|automations?|schedules?|the|a|an|my|our|some|one|another|cron|cronexpr(?:ession)?|existing|new|current|same)$/i;

// Targets that are clearly a single non-workflow object/task, not a named
// workflow. A leading "workflow" marker in the original request exempts an
// otherwise ambiguous name (for example "the Email Digest workflow").
const OTHER_TARGET_RE =
  /^(?:(?:a|an|the|my|our|this|that|some|one|another|new)\s+)?(?:(?:team|weekly|monthly|daily|client|staff|sales|status|stand-?up|check-?in|sync|demo|1:1|one-on-one)\s+)?(?:meetings?|appointments?|calls?|events?|reminders?|emails?|mail|messages?|text|post|tweet|alarms?|timers?|tasks?|jobs?|cron\s+job|backups?|downloads?|uploads?|payments?|bills?|dentist|doctor|lunch|dinner|breakfast|flights?|trips?|vacations?|interviews?|part(?:y|ies)|webinars?|demos?|sessions?|sync|stand-?up|check-?in|1:1|one-on-one|catch-?up)\b/i;

const ARTICLE_TASK_RE =
  /^(?:a|an|some)\s+(?:(?:[\w-]+)\s+){0,2}(?:reports?|summar(?:y|ies)|digests?|newsletters?|exports?|downloads?|uploads?|backups?|emails?|messages?|reminders?|meetings?|appointments?|calls?|events?|tasks?|jobs?|notifications?|alerts?)\b/i;

function hasUnsafeQuotes(text: string): boolean {
  // Any double quote, opening single quote, or backtick makes the request
  // quoted/markup instead of a direct instruction.
  if (/["“”‘`]/.test(text)) return true;
  // A right curly apostrophe is allowed only inside a contraction/possessive
  // word (Don’t, St. John’s); otherwise it is a closing quote.
  let remainder = text.replace(/([A-Za-z])’([A-Za-z])/g, "$1$2");
  if (remainder.includes("’")) return true;
  // Same rule for straight single quotes. Double-quoted names and whole
  // quoted requests are rejected; apostrophes inside words survive.
  remainder = remainder.replace(/([A-Za-z])'([A-Za-z])/g, "$1$2");
  return remainder.includes("'");
}

function cleanWorkflowName(raw: string): { name: string; explicitWorkflow: boolean } {
  const explicitWorkflow = /\b(?:workflow|automation)\b/i.test(raw);
  let value = raw.replace(/\s+/g, " ").trim();
  value = value.replace(/^[,;:\-–—]+/, "").replace(/[,;:!?\-–—]+$/, "").trim();

  for (let pass = 0; pass < 4; pass += 1) {
    const previous = value;

    // Purpose/timing lead-ins that belong to the schedule clause, not the name.
    value = value
      .replace(
        /\s+(?:to\s+(?:run|execute|fire|start|send|be\s+sent|be\s+run|be\s+executed|be\s+started)|for|on|at)\s*$/i,
        "",
      )
      .trim();
    value = value.replace(/^(?:(?:please|kindly)\s+)+/i, "").trim();

    // "the workflow", "my workflow named", "a workflow called", etc.
    value = value
      .replace(
        /^(?:(?:the|my|our|a|an|this|that)\s+)?(?:existing\s+)?workflow(?:\s+(?:named|called)\s+|\s*[:,=\-]\s*|\s+)/i,
        "",
      )
      .trim();
    value = value.replace(/^(?:the|my|our|a|an)\s+/i, "").trim();

    // A trailing "workflow"/"automation" label.
    value = value.replace(/\s+(?:workflow|automation)(?:\s+(?:named|called))?\s*$/i, "").trim();

    if (value === previous) break;
  }

  value = value
    .replace(/^[,;:\-–—]+/, "")
    .replace(/[,;:.!?\-–—]+$/, "")
    .trim();

  return { name: value, explicitWorkflow };
}

/**
 * Parse an explicit user request to put an EXISTING, named workflow on a
 * weekly schedule. Returns null for anything that is not a direct, positive,
 * unquoted, non-hypothetical request with a named workflow, one recurring
 * weekday, a time, and (optionally) a recognizable IANA timezone.
 *
 * Examples:
 *   scheduleRequest("Schedule Weekly Report every Monday at 9 AM Toronto time")
 *   // => { workflowName: "Weekly Report", dayOfWeek: 0, hour: 9, minute: 0,
 *   //      timezone: "America/Toronto" }
 */
export function scheduleRequest(request: string, requireExplicitTimezone = false): ScheduleIntent | null {
  if (typeof request !== "string") return null;

  const raw = request.trim();
  if (!raw || raw.length > MAX_REQUEST_LENGTH) return null;
  if (hasUnsafeQuotes(raw)) return null;

  // Normalize curly apostrophes in contractions after quote checks, and collapse
  // whitespace/newlines so the anchored patterns stay predictable.
  const text = raw.replace(/’/g, "'").replace(/\s+/g, " ");

  if (NEGATED_SCHEDULE_RE.test(text)) return null;
  if (HYPOTHETICAL_SCHEDULE_RE.test(text)) return null;
  if (TRAILING_CANCEL_RE.test(text)) return null;

  const prefix = REQUEST_PREFIX_RE.exec(text);
  if (!prefix) return null;

  const tail = text.slice(prefix[0].length).trimStart();
  if (!tail) return null;

  const recurrence = findRecurrence(tail);
  if (!recurrence) return null;

  const scheduleSpec = tail.slice(recurrence.index);
  const weekdayTokens =
    scheduleSpec.match(new RegExp(`\\b(?:${WEEKDAY_PATTERN})s?\\b`, "gi")) ?? [];
  const distinctDays = new Set<number>();
  for (const token of weekdayTokens) {
    const day = weekdayNumber(token);
    if (day !== null) distinctDays.add(day);
  }
  // Only one recurring weekday is supported; reject ranges/lists like
  // "Monday and Wednesday" or "Monday-Friday" instead of silently choosing one.
  if (distinctDays.size !== 1 || !distinctDays.has(recurrence.dayOfWeek)) return null;

  // Normal order is "every Monday at 9 AM"; also tolerate "at 9 AM every
  // Monday" by falling back to a time before the recurrence phrase.
  let time = findTime(scheduleSpec);
  let targetEnd = recurrence.index;
  let coreEnd: number;
  if (time) {
    const recurrenceEnd = recurrence.index + recurrence.length;
    const timeStart = recurrence.index + time.index;
    const gap = tail.slice(recurrenceEnd, timeStart);
    // Only a connector ("at", with optional comma/whitespace) may sit between
    // the recurring day and its time.
    if (timeStart < recurrenceEnd || !/^\s*(?:,\s*)?(?:at\s*)?$/i.test(gap)) return null;
    coreEnd = recurrence.index + time.end;
  } else {
    time = findTime(tail);
    if (!time) return null;
    targetEnd = Math.min(recurrence.index, time.index);
    // The time may precede the recurrence ("at 9 AM every Monday" / "at 9 AM on
    // Mondays"), but nothing else may be spliced into that connector.
    const gap = tail.slice(time.end, recurrence.index);
    if (time.end > recurrence.index || !/^\s*(?:,\s*)?(?:on\s+)?$/i.test(gap)) return null;
    coreEnd = recurrence.index + recurrence.length;
  }

  // Anything after the day/time core must be fully consumed by an optional
  // supported timezone, an optional polite suffix, and final punctuation.
  let remainder = tail.slice(coreEnd).replace(/^\s*,?\s*/, "");
  const inMatch = /^in\s+/i.exec(remainder);
  const zoneText = inMatch ? remainder.slice(inMatch[0].length) : remainder;

  const parseTimeZone = (
    input: string,
  ): { timezone: string | null; length: number; invalid: boolean } => {
    if (/^(?:UTC|GMT)\s*[+-]\s*\d/i.test(input)) {
      return { timezone: null, length: 0, invalid: true };
    }
    const consumeTimeWord = (baseLength: number): number => {
      const extra = /^\s*(?:time(?:\s*zone)?|timezone|zone)\b/i.exec(input.slice(baseLength));
      return extra ? baseLength + extra[0].length : baseLength;
    };

    const iana = IANA_ZONE_RE.exec(input);
    if (iana && iana.index === 0) {
      const canonical = canonicalizeIanaTimeZone(iana[1]);
      if (!canonical) return { timezone: null, length: 0, invalid: true };
      return { timezone: canonical, length: consumeTimeWord(iana[0].length), invalid: false };
    }

    const utc = /^(?:UTC|GMT|Zulu)\b/i.exec(input);
    if (utc) {
      return { timezone: "UTC", length: consumeTimeWord(utc[0].length), invalid: false };
    }
    const universal = /^coordinated\s+universal\s+time\b/i.exec(input);
    if (universal) {
      return { timezone: "UTC", length: universal[0].length, invalid: false };
    }

    let best: { timezone: string; length: number } | null = null;
    for (const [pattern, zone] of [
      ...REGION_ZONE_PATTERNS,
      ...CITY_ZONE_PATTERNS,
      ...getDynamicCityPatterns(),
    ]) {
      const match = pattern.exec(input);
      if (!match || match.index !== 0) continue;
      const length = consumeTimeWord(match[0].length);
      if (!best || length > best.length) best = { timezone: zone, length };
    }
    return best
      ? { timezone: best.timezone, length: best.length, invalid: false }
      : { timezone: null, length: 0, invalid: false };
  };

  const parsedZone = parseTimeZone(zoneText);
  if (parsedZone.invalid) return null;
  if (requireExplicitTimezone && !parsedZone.timezone) return null;

  let rest: string;
  let timezone = parsedZone.timezone;
  if (timezone) {
    rest = zoneText.slice(parsedZone.length);
  } else {
    timezone = null;
    rest = remainder;
  }

  const polite = /^\s*(?:,\s*)?(?:please|kindly|thanks|thank\s+you)\b/i.exec(rest);
  if (polite) rest = rest.slice(polite[0].length);
  if (!/^\s*[.!?]*\s*$/.test(rest)) return null;

  const rawTarget = tail.slice(0, targetEnd);
  const { name, explicitWorkflow } = cleanWorkflowName(rawTarget);
  if (!name || name.length > 120 || !/[A-Za-z0-9]/.test(name)) return null;
  if (GENERIC_TARGET_RE.test(name)) return null;
  if (/^(?:for|to|about|regarding|with)\b/i.test(name)) return null;

  // Meetings/appointments are never workflow schedules, even when the user says
  // "workflow". Other obvious single-task objects are rejected unless the
  // caller explicitly labelled the target as a workflow.
  if (/\b(?:meetings?|appointments?|calendar\s+events?)\b/i.test(name)) return null;
  if (!explicitWorkflow && ARTICLE_TASK_RE.test(rawTarget.trim())) return null;
  if (!explicitWorkflow && OTHER_TARGET_RE.test(name)) return null;

  return {
    workflowName: name,
    dayOfWeek: recurrence.dayOfWeek,
    hour: time.hour,
    minute: time.minute,
    timezone: timezone ?? DEFAULT_TIMEZONE,
  };
}

// An explicit imperative opening to review a schedule. Unlike scheduleRequest,
// this does not parse values; it only anchors the narrow review-only grammar.
const REVIEW_ONLY_OPENING_RE =
  /^(?:(?:please|kindly)\s+)?review\s+(?:this|the|my|our)\s+(?:(?:weekly|monthly|current|existing|proposed|new)\s+){0,2}schedule\b/i;

// Only non-execution qualifiers about running, execution, activation, or
// changes belong here; this is not a general natural-language action parser.
const REVIEW_ONLY_NONEXECUTION_RE = new RegExp(
  [
    String.raw`\bwithout\s+(?:(?:actually|ever)\s+)?(?:running|executing|activating|changing|making\s+(?:any\s+)?changes?)\b`,
    String.raw`\bwithout\s+(?:any\s+)?(?:changes?|runs?|execution|activation)\b`,
    String.raw`\b(?:do\s+not|don'?t|never|must\s+not|mustn'?t|should\s+not|shouldn'?t|will\s+not|won'?t|can\s+not|cannot|can'?t)\s+(?:actually\s+)?(?:run|execute|activate|change)\b`,
    String.raw`\breview[-\s]+only\b`,
    String.raw`\bfor\s+review\s+only\b`,
    String.raw`\bonly\s+(?:for\s+)?review\b`,
    String.raw`\b(?:review|schedule)\s+only\b`,
    String.raw`\bno\s+(?:runs?|execution|activation|changes?)\b`,
    String.raw`\bnot\s+to\s+(?:run|execute|activate|change)\b`,
  ].join("|"),
  "i",
);

// One small guard: a mixed instruction that asks for a direct action alongside
// the review opening, or urges one in a follow-up sentence, is not review-only.
const REVIEW_ONLY_ACTION_GUARD_RE = new RegExp(
  [
    String.raw`(?:^|[.!?;]\s*|\b(?:and|then|also|plus|but)\b,?\s+)(?:(?:please|kindly),?\s+)?(?:actually,?\s+)?(?:run|execute|activate|enable|start|trigger|stop|cancel|pause|resume|send|email|contact|call|post|deploy|publish|schedule|reschedule|create|delete|modify|update|write|apply|change|launch)\b`,
    String.raw`\b(?:(?:do\s+not|don'?t)\s+(?:forget|hesitate)|remember|make\s+sure|be\s+sure)\s+to\s+(?:run|execute|activate|change|send|email|schedule|reschedule|create|delete|update|write|apply|launch)\b`,
  ].join("|"),
  "i",
);

function reviewOpeningWindow(text: string, openingLength: number): string {
  // The qualifier may be in the opening sentence or in the next short
  // sentence ("Review this schedule. Do not run anything."), nothing later.
  let sentenceBreaks = 0;
  for (let index = openingLength; index < text.length; index += 1) {
    if (text[index] === "." || text[index] === "!" || text[index] === "?") {
      sentenceBreaks += 1;
      if (sentenceBreaks >= 2) return text.slice(0, index + 1);
    }
  }
  return text;
}

function isReviewOnlyScheduleRequest(request: string): boolean {
  if (typeof request !== "string") return false;

  const raw = request.trim();
  if (!raw || raw.length > MAX_REQUEST_LENGTH) return false;
  if (hasUnsafeQuotes(raw)) return false;

  const text = raw.replace(/’/g, "'").replace(/\s+/g, " ");
  if (TRAILING_CANCEL_RE.test(text)) return false;

  const opening = REVIEW_ONLY_OPENING_RE.exec(text);
  if (!opening) return false;

  const openingWindow = reviewOpeningWindow(text, opening[0].length);
  if (!REVIEW_ONLY_NONEXECUTION_RE.test(openingWindow)) return false;
  if (REVIEW_ONLY_ACTION_GUARD_RE.test(text)) return false;

  return true;
}

const REVIEW_ONLY_ABBREV_PERIOD_RE = /\b(St|Mr|Mrs|Ms|Dr|Jr|Sr|Prof|Mt|Ft|Ave|Blvd|Rd|No|vs|etc)\.(?=\s+[A-Z0-9])/gi;
const REVIEW_ONLY_SAFE_TAIL_RE = /^(?:show\b[^.!?]*\bpreview\b|(?:do not|don't|never)\b[^.!?]*\b(?:run|execute|create|activate|modify|contact|send|save|apply|submit)\b)/i;
const REVIEW_ONLY_TAIL_DETAIL_RE = /\d|:|\b(?:am|pm|monday|tuesday|wednesday|thursday|friday|saturday|sunday|actually|instead|correction|correct|also|additionally|change|update|move|reschedule|time|timezone|utc|est|edt)\b/i;

function reviewOnlySchedulePreview(request: string): Array<[string, string]> | null {
  if (!isReviewOnlyScheduleRequest(request)) return null;
  const marked = request.trim().replace(REVIEW_ONLY_ABBREV_PERIOD_RE, "$1\u0000");
  const statements = (marked.match(/[^.!?]+[.!?]?/g) ?? [])
    .map((statement) => statement.trim().replace(/\u0000/g, "."))
    .filter(Boolean);
  const candidates = statements.filter((statement) => /^Every\b/.test(statement));
  if (candidates.length !== 1) return null;
  const candidateIndex = statements.indexOf(candidates[0]);
  if (statements.slice(candidateIndex + 1).some((statement) =>
    !REVIEW_ONLY_SAFE_TAIL_RE.test(statement) || REVIEW_ONLY_TAIL_DETAIL_RE.test(statement),
  )) return null;
  const match = /^Every\s+([^,]+?),\s*schedule\s+(.+)$/.exec(candidates[0].replace(/[.!?]$/, ""));
  if (!match) return null;
  const parsed = scheduleRequest(`Schedule ${match[2].trim()} every ${match[1].trim()}`, true);
  if (!parsed) return null;
  return [
    ["Workflow", parsed.workflowName],
    ["Day", WORKDAY_LABELS[parsed.dayOfWeek] ?? String(parsed.dayOfWeek)],
    ["Time", formatTime12(parsed.hour, parsed.minute)],
    ["Timezone", parsed.timezone],
  ];
}

/**
 * The one shared predicate for a schedule-review request: either the existing
 * named-schedule grammar parses it, or it is a conservative explicit
 * review-only instruction. The chat hook uses this both to stamp the outgoing
 * request and to validate the durable server marker; component rendering uses
 * the same predicate for review-only text with no parseable named schedule.
 */
export function isScheduleReviewRequest(request: string): boolean {
  return scheduleRequest(request) !== null || isReviewOnlyScheduleRequest(request);
}

/* -------------------------------------------------------------------------- */
/* API and display helpers                                                    */
/* -------------------------------------------------------------------------- */

function unwrapPayload(response: unknown): unknown {
  if (response && typeof response === "object" && !Array.isArray(response) && "data" in response) {
    const candidate = response as Record<string, unknown>;
    // A domain payload could theoretically carry a "data" property of its own.
    // Only treat it as an axios-like envelope when there are no domain fields
    // at the top level.
    const hasDomainField = [
      "success",
      "job_id",
      "workflow_id",
      "state",
      "next_run_time",
      "history_unavailable",
    ].some((key) => key in candidate);
    if (!hasDomainField) return candidate.data;
  }
  return response;
}

function workflowSchedulePath(workflowId: string): string {
  return `${WORKFLOWS_URL}/${encodeURIComponent(workflowId)}/schedule`;
}

function jobSchedulePath(workflowId: string, jobId: string): string {
  return `${workflowSchedulePath(workflowId)}/${encodeURIComponent(jobId)}`;
}

function jobActionPath(workflowId: string, jobId: string, action: "pause" | "resume"): string {
  return `${jobSchedulePath(workflowId, jobId)}/${action}`;
}

function jobHistoryPath(workflowId: string, jobId: string): string {
  return `${jobSchedulePath(workflowId, jobId)}/history`;
}

function weeklyMatchPath(
  workflowId: string,
  schedule: { dayOfWeek: number; hour: number; minute: number; timezone: string },
): string {
  const params = new URLSearchParams({
    day_of_week: String(schedule.dayOfWeek),
    hour: String(schedule.hour),
    minute: String(schedule.minute),
    timezone: schedule.timezone,
  });
  return `${workflowSchedulePath(workflowId)}/weekly-match?${params.toString()}`;
}

function reviewLinkPath(messageId: string): string {
  return `/api/v1/workflows/schedule-reviews/${encodeURIComponent(messageId)}`;
}

function parseReviewLink(payload: unknown): LinkedReviewTarget | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const candidate = payload as Record<string, unknown>;
  if (typeof candidate.workflow_id !== "string" || candidate.workflow_id.trim().length === 0) {
    return null;
  }
  if (typeof candidate.job_id !== "string" || candidate.job_id.trim().length === 0) {
    return null;
  }
  if (
    typeof candidate.day_of_week !== "number" ||
    !Number.isInteger(candidate.day_of_week) ||
    candidate.day_of_week < 0 ||
    candidate.day_of_week > 6
  ) {
    return null;
  }
  if (
    typeof candidate.hour !== "number" ||
    !Number.isInteger(candidate.hour) ||
    candidate.hour < 0 ||
    candidate.hour > 23
  ) {
    return null;
  }
  if (
    typeof candidate.minute !== "number" ||
    !Number.isInteger(candidate.minute) ||
    candidate.minute < 0 ||
    candidate.minute > 59
  ) {
    return null;
  }
  const timezone =
    typeof candidate.timezone === "string"
      ? canonicalizeIanaTimeZone(candidate.timezone)
      : null;
  if (!timezone) return null;
  return {
    workflowId: candidate.workflow_id,
    jobId: candidate.job_id,
    dayOfWeek: candidate.day_of_week,
    hour: candidate.hour,
    minute: candidate.minute,
    timezone,
  };
}

function weeklyListPath(workflowId: string): string {
  return `${workflowSchedulePath(workflowId)}/weekly-list`;
}

function parseWeeklyScheduleList(payload: unknown): WeeklyScheduleList | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const candidate = payload as Record<string, unknown>;
  if (!Array.isArray(candidate.schedules)) return null;
  if (typeof candidate.truncated !== "boolean") return null;

  const schedules: WeeklyListSchedule[] = [];
  for (const item of candidate.schedules) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    const entry = item as Record<string, unknown>;
    if (typeof entry.job_id !== "string" || entry.job_id.trim().length === 0) return null;
    if (
      typeof entry.day_of_week !== "number" ||
      !Number.isInteger(entry.day_of_week) ||
      entry.day_of_week < 0 ||
      entry.day_of_week > 6
    ) {
      return null;
    }
    if (
      typeof entry.hour !== "number" ||
      !Number.isInteger(entry.hour) ||
      entry.hour < 0 ||
      entry.hour > 23
    ) {
      return null;
    }
    if (
      typeof entry.minute !== "number" ||
      !Number.isInteger(entry.minute) ||
      entry.minute < 0 ||
      entry.minute > 59
    ) {
      return null;
    }
    if (typeof entry.timezone !== "string") return null;
    const timezone = canonicalizeIanaTimeZone(entry.timezone);
    if (!timezone) return null;

    schedules.push({
      job_id: entry.job_id,
      day_of_week: entry.day_of_week,
      hour: entry.hour,
      minute: entry.minute,
      timezone,
    });
  }

  return { schedules, truncated: candidate.truncated };
}

function parseScheduleLookup(payload: unknown): ExistingScheduleLookup | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  if (!Object.prototype.hasOwnProperty.call(payload, "job_id")) return null;
  const raw = (payload as Record<string, unknown>).job_id;
  if (raw === null) return { kind: "none" };
  if (typeof raw === "string" && raw.trim().length > 0) {
    // Keep the scheduler's job id verbatim so verification addresses the same job.
    return { kind: "existing", jobId: raw };
  }
  return null;
}

function readWorkflowRevision(workflow: WorkflowOption | null): string | null {
  if (!workflow || workflow.revision === null || workflow.revision === undefined) return null;
  const value = String(workflow.revision);
  return value.trim().length > 0 ? value : null;
}

function getHttpStatus(error: unknown): number | null {
  if (!error || typeof error !== "object") return null;
  const candidate = error as Record<string, unknown>;
  const response = candidate.response as Record<string, unknown> | undefined;
  if (typeof response?.status === "number") return response.status;
  if (typeof candidate.status === "number") return candidate.status;
  return null;
}

function describeApiError(error: unknown): string {
  let detail: unknown;
  if (error && typeof error === "object") {
    const candidate = error as Record<string, unknown>;
    const response = candidate.response as Record<string, unknown> | undefined;
    const body = response?.data ?? candidate.data ?? candidate;
    if (body && typeof body === "object") {
      const record = body as Record<string, unknown>;
      detail = record.detail ?? record.message ?? record.error;
    } else if (typeof body === "string") {
      detail = body;
    }
    if (!detail && typeof candidate.message === "string") detail = candidate.message;
  } else if (typeof error === "string") {
    detail = error;
  }

  let message = "";
  if (typeof detail === "string") {
    message = detail;
  } else if (Array.isArray(detail)) {
    message = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && typeof (item as { msg?: unknown }).msg === "string") {
          return (item as { msg: string }).msg;
        }
        return "";
      })
      .filter(Boolean)
      .join("; ");
  } else if (detail && typeof detail === "object") {
    const nested = detail as Record<string, unknown>;
    if (typeof nested.message === "string") message = nested.message;
    else if (typeof nested.error === "string") message = nested.error;
  }

  // Axios's generic "Request failed with status code 500" adds little beyond
  // the HTTP status; keep it only when nothing more useful exists.
  if (message && !/^Request failed with status code \d+$/i.test(message)) {
    return message.replace(/\s+/g, " ").trim().slice(0, 200);
  }
  if (error && typeof error === "object") {
    const response = (error as Record<string, unknown>).response as Record<string, unknown> | undefined;
    if (typeof response?.status === "number") {
      return `The service returned an error (${response.status}).`;
    }
  }
  return message.replace(/\s+/g, " ").trim().slice(0, 200);
}

function parseWorkflowList(payload: unknown): WorkflowOption[] | null {
  if (!Array.isArray(payload)) return null;
  const workflows: WorkflowOption[] = [];
  for (const item of payload) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.id !== "string" || candidate.id.trim().length === 0) return null;
    if (typeof candidate.name !== "string" || candidate.name.trim().length === 0) return null;
    if (
      candidate.description !== undefined &&
      candidate.description !== null &&
      typeof candidate.description !== "string"
    ) {
      return null;
    }
    const revision = candidate.revision;
    if (
      revision !== undefined &&
      revision !== null &&
      typeof revision !== "number" &&
      typeof revision !== "string"
    ) {
      return null;
    }
    workflows.push({
      id: candidate.id,
      name: candidate.name,
      description: typeof candidate.description === "string" ? candidate.description : "",
      revision: (revision as number | string | null | undefined) ?? null,
    });
  }
  return workflows;
}

function readCreatedJobId(payload: unknown): string | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const candidate = payload as Record<string, unknown>;
  if (candidate.success !== true) return null;
  return typeof candidate.job_id === "string" && candidate.job_id.trim().length > 0
    ? candidate.job_id.trim()
    : null;
}

function readHistoryUnavailable(payload: unknown): boolean {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return false;
  return (payload as Record<string, unknown>).history_unavailable === true;
}

function readReviewLinkUnavailable(payload: unknown): boolean {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return false;
  return (payload as Record<string, unknown>).review_link_unavailable === true;
}

function parseJobVerification(
  payload: unknown,
  expectedWorkflowId: string,
  expectedJobId: string,
): JobVerification | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const candidate = payload as Record<string, unknown>;
  if (candidate.workflow_id !== expectedWorkflowId) return null;
  if (candidate.job_id !== expectedJobId) return null;
  if (candidate.state !== "active" && candidate.state !== "paused") return null;
  if (!Object.prototype.hasOwnProperty.call(candidate, "next_run_time")) return null;

  const nextRunTime = candidate.next_run_time;
  if (nextRunTime === null) {
    // A paused job legitimately has no next run. An active job without a next
    // run is not a complete verification response.
    if (candidate.state === "active") return null;
  } else if (
    typeof nextRunTime !== "string" ||
    nextRunTime.trim().length === 0 ||
    Number.isNaN(Date.parse(nextRunTime))
  ) {
    return null;
  }

  return {
    workflow_id: candidate.workflow_id,
    job_id: candidate.job_id,
    state: candidate.state,
    next_run_time: nextRunTime as string | null,
  };
}

const HISTORY_ACTIONS: readonly JobHistoryAction[] = ["created", "paused", "resumed"];
// The history API returns ISO UTC timestamps ("Z" or "+00:00"), optionally
// with fractional seconds. Anything else is treated as an unreadable reply.
const ISO_UTC_TIMESTAMP_RE =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|\+00:00)$/;

const HISTORY_ACTION_LABELS: Record<JobHistoryAction, string> = {
  created: "Created",
  paused: "Paused",
  resumed: "Resumed",
};

function parseJobHistory(payload: unknown): JobHistory | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const candidate = payload as Record<string, unknown>;
  if (!Array.isArray(candidate.events)) return null;
  if (typeof candidate.truncated !== "boolean") return null;
  const truncated = candidate.truncated;

  const events: JobHistoryEvent[] = [];
  for (const item of candidate.events) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    const entry = item as Record<string, unknown>;
    if (
      typeof entry.action !== "string" ||
      !HISTORY_ACTIONS.includes(entry.action as JobHistoryAction)
    ) {
      return null;
    }
    if (typeof entry.actor_id !== "string" || entry.actor_id.trim().length === 0) return null;
    if (
      typeof entry.at !== "string" ||
      !ISO_UTC_TIMESTAMP_RE.test(entry.at) ||
      Number.isNaN(Date.parse(entry.at))
    ) {
      return null;
    }
    events.push({
      action: entry.action as JobHistoryAction,
      actor_id: entry.actor_id,
      at: entry.at,
    });
  }

  return { events, truncated };
}

function formatHistoryTimestamp(value: string, timeZone: string | null): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const options: Intl.DateTimeFormatOptions = {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
    timeZoneName: "short",
  };
  try {
    return new Intl.DateTimeFormat("en-US", {
      ...options,
      timeZone: timeZone ?? "UTC",
    }).format(date);
  } catch {
    try {
      return new Intl.DateTimeFormat("en-US", { ...options, timeZone: "UTC" }).format(date);
    } catch {
      return value;
    }
  }
}

function toTimeInput(hour: number, minute: number): string {
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

function parseTimeInput(value: string): ParsedTime | null {
  const match = /^([01]\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?$/.exec(value.trim());
  if (!match) return null;
  return { hour: Number(match[1]), minute: Number(match[2]) };
}

function formatTime12(hour: number, minute: number): string {
  const normalizedHour = ((hour % 24) + 24) % 24;
  const suffix = normalizedHour >= 12 ? "PM" : "AM";
  const hour12 = normalizedHour % 12 === 0 ? 12 : normalizedHour % 12;
  return `${hour12}:${String(minute).padStart(2, "0")} ${suffix}`;
}

function formatWeeklySchedule(
  schedule: Pick<WeeklyListSchedule, "day_of_week" | "hour" | "minute" | "timezone">,
): string {
  const weekdayLabel = WORKDAY_LABELS[schedule.day_of_week] ?? WORKDAY_LABELS[0];
  return `Every ${weekdayLabel} at ${formatTime12(schedule.hour, schedule.minute)} (${schedule.timezone})`;
}

function formatNextRun(value: string, timeZone: string | null): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const options: Intl.DateTimeFormatOptions = {
    weekday: "short",
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  };
  try {
    return new Intl.DateTimeFormat("en-US", {
      ...options,
      ...(timeZone ? { timeZone } : {}),
    }).format(date);
  } catch {
    try {
      return new Intl.DateTimeFormat("en-US", options).format(date);
    } catch {
      return value;
    }
  }
}

const WORKFLOW_MATCHING_NOTE =
  "Select an existing workflow manually; matching by name is never automatic.";

const HISTORY_UNAVAILABLE_MESSAGE =
  "The schedule change succeeded, but its history may be incomplete because an audit entry could not be recorded.";
const REVIEW_LINK_UNAVAILABLE_MESSAGE =
  "The schedule was created, but it could not be linked to this chat message.";
// A status GET can surface a gap left by an earlier operation. It must not
// imply that the current review or any change made here succeeded.
const RECOVERED_HISTORY_UNAVAILABLE_MESSAGE =
  "The audit history may be incomplete for this schedule because an earlier audit entry could not be recorded.";

const TIMEZONE_SUGGESTIONS = Array.from(
  new Set([
    "UTC",
    "America/Toronto",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Vancouver",
    "America/Halifax",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Madrid",
    "Asia/Kolkata",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Pacific/Auckland",
    ...getSupportedTimeZones().slice(0, 24),
  ]),
);

/* -------------------------------------------------------------------------- */
/* Styles (light + dark, compact/mobile-first)                                */
/* -------------------------------------------------------------------------- */

const CARD_CLASS =
  "my-2 w-full min-w-0 max-w-xl overflow-hidden rounded-xl border border-neutral-200 bg-white text-neutral-950 shadow-sm dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-50";
const BODY_CLASS = "space-y-3 p-3 sm:p-4";
const HEADING_CLASS = "text-lg font-semibold leading-6 text-neutral-950 dark:text-neutral-50";
const MUTED_CLASS = "text-sm leading-5 text-neutral-600 dark:text-neutral-300";
const PANEL_CLASS =
  "min-w-0 rounded-lg border border-neutral-200 bg-neutral-50 p-2.5 dark:border-neutral-700 dark:bg-neutral-950/60";
const LABEL_CLASS = "mb-1 block text-sm font-medium text-neutral-800 dark:text-neutral-200";
const INPUT_CLASS =
  "block min-h-11 w-full min-w-0 rounded-md border border-neutral-300 bg-white px-2.5 py-2 text-base leading-6 text-neutral-950 shadow-sm outline-none transition-colors placeholder:text-neutral-500 focus-visible:border-blue-600 focus-visible:ring-2 focus-visible:ring-blue-600/30 disabled:cursor-not-allowed disabled:opacity-60 dark:border-neutral-600 dark:bg-neutral-950 dark:text-neutral-50 dark:placeholder:text-neutral-400 dark:focus-visible:border-blue-400 dark:focus-visible:ring-blue-400/30 [color-scheme:light] dark:[color-scheme:dark]";
const ERROR_BOX_CLASS =
  "rounded-md border border-red-200 bg-red-50 px-2.5 py-2 text-sm leading-5 text-red-800 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200";
const INFO_BOX_CLASS =
  "rounded-md border border-neutral-200 bg-neutral-50 px-2.5 py-2 text-sm leading-5 text-neutral-700 dark:border-neutral-700 dark:bg-neutral-950/60 dark:text-neutral-300";
const WARNING_BOX_CLASS =
  "min-w-0 rounded-md border border-amber-300 bg-amber-50 px-3 py-2.5 text-sm leading-5 text-amber-950 [overflow-wrap:anywhere] dark:border-amber-700 dark:bg-amber-950/60 dark:text-amber-100";
const PRIMARY_BUTTON_CLASS =
  "inline-flex min-h-11 items-center justify-center rounded-md bg-blue-600 px-3 py-2 text-sm font-medium text-white shadow-sm outline-none transition-colors hover:bg-blue-700 focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-blue-500 dark:text-neutral-950 dark:hover:bg-blue-400 dark:focus-visible:ring-blue-400 dark:focus-visible:ring-offset-neutral-900";
const SECONDARY_BUTTON_CLASS =
  "inline-flex min-h-11 items-center justify-center rounded-md border border-neutral-300 bg-white px-3 py-2 text-sm font-medium text-neutral-900 shadow-sm outline-none transition-colors hover:bg-neutral-100 focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 dark:border-neutral-600 dark:bg-neutral-800 dark:text-neutral-100 dark:hover:bg-neutral-700 dark:focus-visible:ring-blue-400 dark:focus-visible:ring-offset-neutral-900";
const ACTIVE_BADGE_CLASS =
  "inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-sm font-semibold text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200";
const PAUSED_BADGE_CLASS =
  "inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-sm font-semibold text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200";
const DISCLOSURE_SUMMARY_CLASS =
  "inline-flex min-h-11 w-full cursor-pointer list-none items-center justify-between gap-2 rounded-sm text-sm font-medium leading-5 text-neutral-700 outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 [&::-webkit-details-marker]:hidden dark:text-neutral-200 dark:focus-visible:ring-blue-400 dark:focus-visible:ring-offset-neutral-900";
const DISCLOSURE_CHEVRON_CLASS =
  "h-4 w-4 shrink-0 text-neutral-600 transition-transform duration-150 group-open:rotate-180 motion-reduce:transition-none dark:text-neutral-300";

function DisclosureChevron(): React.ReactElement {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      className={DISCLOSURE_CHEVRON_CLASS}
      data-testid="disclosure-chevron"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 7.5 10 12.5 15 7.5" />
    </svg>
  );
}

/* -------------------------------------------------------------------------- */
/* Component                                                                  */
/* -------------------------------------------------------------------------- */

export function ScheduleReview({
  request,
  messageId,
  scheduleReviewMessageId,
}: ScheduleReviewProps): React.ReactElement | null {
  const intent = useMemo(() => scheduleRequest(request), [request]);
  const reviewRequested = useMemo(
    () => isScheduleReviewRequest(request),
    [request],
  );
  const intentKey = intent
    ? `${intent.workflowName}\u0000${intent.dayOfWeek}\u0000${intent.hour}\u0000${intent.minute}\u0000${intent.timezone}`
    : "";
  const rawMessageId = messageId ?? scheduleReviewMessageId;
  const linkedMessageId =
    typeof rawMessageId === "string" && rawMessageId.trim().length > 0 ? rawMessageId : undefined;
  const resetKey = `${intentKey}\u0000${linkedMessageId ?? ""}`;
  const baseId = useId();

  const [phase, setPhase] = useState<"offer" | "review" | "scheduled">("offer");
  const [busyAction, setBusyAction] = useState<BusyAction>(null);
  const [linkStatus, setLinkStatus] = useState<"idle" | "loading" | "error">("idle");
  const [linkError, setLinkError] = useState("");

  const [workflows, setWorkflows] = useState<WorkflowOption[]>([]);
  const [listStatus, setListStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [listError, setListError] = useState("");

  const [selectedId, setSelectedId] = useState("");
  const [dayOfWeek, setDayOfWeek] = useState(intent?.dayOfWeek ?? 0);
  const [timeValue, setTimeValue] = useState(
    intent ? toTimeInput(intent.hour, intent.minute) : "09:00",
  );
  const [timezone, setTimezone] = useState(intent?.timezone ?? DEFAULT_TIMEZONE);

  const [jobId, setJobId] = useState<string | null>(null);
  const [verification, setVerification] = useState<JobVerification | null>(null);
  const [jobMessage, setJobMessage] = useState("");
  const [jobMessageIsError, setJobMessageIsError] = useState(false);

  const [lookupState, setLookupState] = useState<LookupState>("unchecked");
  const [lookupError, setLookupError] = useState("");
  const [lookupRetry, setLookupRetry] = useState(0);
  const [lookupEdit, setLookupEdit] = useState(0);
  const [reviewNotice, setReviewNotice] = useState("");

  // The read-only existing-schedules list starts collapsed and only fetches
  // after an explicit open for the currently selected workflow.
  const [weeklyListOpen, setWeeklyListOpen] = useState(false);
  const [weeklyList, setWeeklyList] = useState<WeeklyListView>({ status: "idle" });
  const [weeklyListRefresh, setWeeklyListRefresh] = useState(0);

  // The scheduled-job Audit details expander is the only history reader: it
  // starts collapsed, fetches only after an explicit open, and keeps its last
  // response out of view while closed.
  const [auditOpen, setAuditOpen] = useState(false);
  const [history, setHistory] = useState<HistoryView>({ status: "idle" });
  const [historyRefresh, setHistoryRefresh] = useState(0);
  // Keyed to the job whose mutation reported history_unavailable so the
  // warning survives status refreshes but never appears for another job.
  const [historyUnavailableJobKey, setHistoryUnavailableJobKey] = useState<string | null>(null);
  // Keyed separately for gaps recovered from a verified status GET so the
  // wording stays read-only while the warning persists for the same job.
  const [recoveredHistoryUnavailableJobKey, setRecoveredHistoryUnavailableJobKey] =
    useState<string | null>(null);
  // Keyed to the created job so a review_link_unavailable warning never leaks
  // to another job or appears for a failed write.
  const [reviewLinkUnavailableJobKey, setReviewLinkUnavailableJobKey] =
    useState<string | null>(null);

  // Synchronous locks prevent a rapid double click from issuing a duplicate GET
  // or (more importantly) a duplicate POST before React re-renders.
  const busyRef = useRef(false);
  const requestGenerationRef = useRef(0);
  const jobGenerationRef = useRef(0);
  const checkGenerationRef = useRef(0);
  const historyGenerationRef = useRef(0);
  const weeklyListGenerationRef = useRef(0);
  // Workflow selection and manual retry check immediately; edits are debounced.
  const lookupDelayRef = useRef(0);

  // A new parsed request (or a fresh mount) starts from the offer step. No
  // network work is started here and nothing is persisted outside the instance.
  useEffect(() => {
    requestGenerationRef.current += 1;
    jobGenerationRef.current += 1;
    checkGenerationRef.current += 1;
    historyGenerationRef.current += 1;
    weeklyListGenerationRef.current += 1;
    busyRef.current = false;
    setPhase("offer");
    setBusyAction(null);
    setLinkStatus("idle");
    setLinkError("");
    setWorkflows([]);
    setListStatus("idle");
    setListError("");
    setSelectedId("");
    setDayOfWeek(intent?.dayOfWeek ?? 0);
    setTimeValue(intent ? toTimeInput(intent.hour, intent.minute) : "09:00");
    setTimezone(intent?.timezone ?? DEFAULT_TIMEZONE);
    setJobId(null);
    setVerification(null);
    setJobMessage("");
    setJobMessageIsError(false);
    setLookupState("unchecked");
    setLookupError("");
    setReviewNotice("");
    setWeeklyListOpen(false);
    setWeeklyList({ status: "idle" });
    setWeeklyListRefresh(0);
    setAuditOpen(false);
    setHistory({ status: "idle" });
    setHistoryUnavailableJobKey(null);
    setRecoveredHistoryUnavailableJobKey(null);
    setReviewLinkUnavailableJobKey(null);
    lookupDelayRef.current = 0;
    // resetKey captures every parsed field and the linked message id; `intent`
    // itself is a new object. A different message id resets even for the same
    // prompt text so stale linked results can never apply.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  useEffect(() => {
    return () => {
      // Invalidate every in-flight callback after unmount.
      requestGenerationRef.current += 1;
      jobGenerationRef.current += 1;
      checkGenerationRef.current += 1;
      historyGenerationRef.current += 1;
      weeklyListGenerationRef.current += 1;
      busyRef.current = false;
    };
  }, []);

  const selectedWorkflow = useMemo(
    () => workflows.find((workflow) => workflow.id === selectedId) ?? null,
    [workflows, selectedId],
  );

  const selectedRevision = useMemo(
    () => readWorkflowRevision(selectedWorkflow),
    [selectedWorkflow],
  );
  const parsedTime = useMemo(() => parseTimeInput(timeValue), [timeValue]);
  const canonicalTimezone = useMemo(() => canonicalizeIanaTimeZone(timezone), [timezone]);
  const timezoneIsInvalid = timezone.trim().length > 0 && canonicalTimezone === null;

  // A lookup target exists only in review, after workflows have loaded, once
  // the user has explicitly selected a workflow, and only for valid inputs.
  const lookupTarget = useMemo(() => {
    if (phase !== "review" || listStatus !== "ready") return null;
    if (!selectedWorkflow || parsedTime === null || canonicalTimezone === null) return null;
    return {
      key: `${selectedWorkflow.id}\u0000${dayOfWeek}\u0000${parsedTime.hour}\u0000${parsedTime.minute}\u0000${canonicalTimezone}`,
      workflowId: selectedWorkflow.id,
      dayOfWeek,
      hour: parsedTime.hour,
      minute: parsedTime.minute,
      timezone: canonicalTimezone,
    };
  }, [phase, listStatus, selectedWorkflow, parsedTime, canonicalTimezone, dayOfWeek]);
  const lookupKey = lookupTarget?.key ?? "";

  // Automatically run the existing read-only weekly-match lookup. The cleanup
  // clears the pending debounce timer and invalidates any in-flight response,
  // so edits, cancellation, request changes, and StrictMode remounts cannot
  // apply stale results or fire duplicate requests. Failures stay failed until
  // the user chooses to retry; this effect never writes.
  useEffect(() => {
    if (!lookupTarget) return;

    const delay = lookupDelayRef.current;
    const generation = requestGenerationRef.current;
    const checkGeneration = (checkGenerationRef.current += 1);
    let active = true;

    setLookupState("checking");
    setLookupError("");
    setReviewNotice("");

    const timer = setTimeout(() => {
      void (async () => {
        try {
          const response = await client.get(
            weeklyMatchPath(lookupTarget.workflowId, {
              dayOfWeek: lookupTarget.dayOfWeek,
              hour: lookupTarget.hour,
              minute: lookupTarget.minute,
              timezone: lookupTarget.timezone,
            }),
            NO_RETRY,
          );
          if (
            !active ||
            generation !== requestGenerationRef.current ||
            checkGeneration !== checkGenerationRef.current
          ) {
            return;
          }

          const found = parseScheduleLookup(unwrapPayload(response));
          if (!found) {
            setLookupState("error");
            setLookupError("Could not check for an existing schedule: the reply could not be read.");
            return;
          }

          if (found.kind === "none") {
            setLookupState("none");
            return;
          }

          // An existing schedule opens its verified status and is never POSTed again.
          jobGenerationRef.current += 1;
          const jobGeneration = jobGenerationRef.current;
          historyGenerationRef.current += 1;
          setLookupState("unchecked");
          setPhase("scheduled");
          setJobId(found.jobId);
          setVerification(null);
          setJobMessage("");
          setJobMessageIsError(false);
          setAuditOpen(false);
          setHistory({ status: "idle" });
          setHistoryUnavailableJobKey(null);
          setRecoveredHistoryUnavailableJobKey(null);
          setReviewLinkUnavailableJobKey(null);
          busyRef.current = true;
          setBusyAction("verify");
          try {
            await fetchVerification(
              lookupTarget.workflowId,
              found.jobId,
              generation,
              "check",
              jobGeneration,
            );
          } finally {
            if (
              generation === requestGenerationRef.current &&
              jobGeneration === jobGenerationRef.current
            ) {
              busyRef.current = false;
              setBusyAction(null);
            }
          }
        } catch (error) {
          if (
            !active ||
            generation !== requestGenerationRef.current ||
            checkGeneration !== checkGenerationRef.current
          ) {
            return;
          }
          const detail = describeApiError(error);
          setLookupState("error");
          setLookupError(
            `Could not check for an existing schedule${detail ? ` (${detail})` : ""}.`,
          );
        }
      })();
    }, delay);

    return () => {
      active = false;
      clearTimeout(timer);
      checkGenerationRef.current += 1;
    };
    // lookupKey captures every value that affects the lookup; lookupRetry only
    // changes when the user explicitly retries a failed read-only check, and
    // lookupEdit changes on every valid edit so a canonical-key-preserving edit
    // still rechecks. This effect never writes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lookupKey, lookupRetry, lookupEdit]);

  const weeklyListWorkflowId = selectedWorkflow?.id ?? null;
  const weeklyListVisiblePhase = phase === "review" || phase === "scheduled";

  // Read-only list of schedules for the selected workflow. The effect starts a
  // GET only while the disclosure is explicitly open; collapsing, changing the
  // workflow, resetting the request, or unmounting invalidates any in-flight
  // reply so stale schedules can never replace the current workflow's list.
  useEffect(() => {
    if (!weeklyListOpen || !weeklyListVisiblePhase || !weeklyListWorkflowId) return;

    const workflowId = weeklyListWorkflowId;
    const generation = requestGenerationRef.current;
    const listGeneration = (weeklyListGenerationRef.current += 1);
    let active = true;

    setWeeklyList({ status: "loading" });

    void (async () => {
      try {
        const response = await client.get(weeklyListPath(workflowId), NO_RETRY);
        if (
          !active ||
          generation !== requestGenerationRef.current ||
          listGeneration !== weeklyListGenerationRef.current
        ) {
          return;
        }

        const parsed = parseWeeklyScheduleList(unwrapPayload(response));
        if (!parsed) {
          setWeeklyList({
            status: "error",
            message: "Could not load existing schedules: the reply could not be read.",
          });
          return;
        }

        setWeeklyList({
          status: "ready",
          schedules: parsed.schedules,
          truncated: parsed.truncated,
        });
      } catch (error) {
        if (
          !active ||
          generation !== requestGenerationRef.current ||
          listGeneration !== weeklyListGenerationRef.current
        ) {
          return;
        }
        const detail = describeApiError(error);
        setWeeklyList({
          status: "error",
          message: `Could not load existing schedules${detail ? ` (${detail})` : ""}.`,
        });
      }
    })();

    return () => {
      active = false;
      weeklyListGenerationRef.current += 1;
    };
  }, [weeklyListOpen, weeklyListWorkflowId, weeklyListRefresh, weeklyListVisiblePhase]);

  const historyWorkflowId = selectedWorkflow?.id ?? null;
  const historyJobKey =
    phase === "scheduled" && jobId && historyWorkflowId
      ? `${historyWorkflowId}\u0000${jobId}`
      : "";
  const historyUnavailable =
    historyUnavailableJobKey !== null && historyUnavailableJobKey === historyJobKey;
  const recoveredHistoryUnavailable =
    recoveredHistoryUnavailableJobKey !== null &&
    recoveredHistoryUnavailableJobKey === historyJobKey;
  const reviewLinkUnavailable =
    reviewLinkUnavailableJobKey !== null && reviewLinkUnavailableJobKey === historyJobKey;

  // Read-only job history for the scheduled job. The effect starts a GET only
  // while the Audit details expander is explicitly open; collapsing, changing
  // the job, or unmounting invalidates any in-flight reply so stale events are
  // discarded. Mutations never happen here: only pause/resume actions write,
  // and they refresh this read afterwards when the expander is open.
  useEffect(() => {
    if (!auditOpen || !historyJobKey || !jobId || !historyWorkflowId) return;

    const generation = requestGenerationRef.current;
    const jobGeneration = jobGenerationRef.current;
    const historyGeneration = (historyGenerationRef.current += 1);
    let active = true;

    setHistory({ status: "loading" });

    void (async () => {
      try {
        const response = await client.get(jobHistoryPath(historyWorkflowId, jobId), NO_RETRY);
        if (
          !active ||
          generation !== requestGenerationRef.current ||
          jobGeneration !== jobGenerationRef.current ||
          historyGeneration !== historyGenerationRef.current
        ) {
          return;
        }

        const parsed = parseJobHistory(unwrapPayload(response));
        if (!parsed) {
          setHistory({
            status: "error",
            message: "Could not load job history: the reply could not be read.",
          });
          return;
        }

        setHistory({ status: "ready", events: parsed.events, truncated: parsed.truncated });
      } catch (error) {
        if (
          !active ||
          generation !== requestGenerationRef.current ||
          jobGeneration !== jobGenerationRef.current ||
          historyGeneration !== historyGenerationRef.current
        ) {
          return;
        }
        const detail = describeApiError(error);
        setHistory({
          status: "error",
          message: `Could not load job history${detail ? ` (${detail})` : ""}.`,
        });
      }
    })();

    return () => {
      active = false;
      historyGenerationRef.current += 1;
    };
    // historyJobKey captures the job identity; historyRefresh changes only when
    // a schedule change or status check finishes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auditOpen, historyJobKey, historyRefresh]);

  // A warning belongs only to the job whose mutation reported it or whose
  // verified status recovered it. Clear it if the displayed job changes so it
  // can never resurface for a later job.
  useEffect(() => {
    if (
      historyUnavailableJobKey !== null &&
      historyUnavailableJobKey !== historyJobKey
    ) {
      setHistoryUnavailableJobKey(null);
    }
    if (
      recoveredHistoryUnavailableJobKey !== null &&
      recoveredHistoryUnavailableJobKey !== historyJobKey
    ) {
      setRecoveredHistoryUnavailableJobKey(null);
    }
    if (
      reviewLinkUnavailableJobKey !== null &&
      reviewLinkUnavailableJobKey !== historyJobKey
    ) {
      setReviewLinkUnavailableJobKey(null);
    }
  }, [
    historyJobKey,
    historyUnavailableJobKey,
    recoveredHistoryUnavailableJobKey,
    reviewLinkUnavailableJobKey,
  ]);

  if (!intent) {
    if (!reviewRequested) return null;
    const preview = reviewOnlySchedulePreview(request);
    if (preview) {
      const previewHeadingId = `${baseId}-preview-heading`;
      return (
        <section
          className={CARD_CLASS}
          aria-labelledby={previewHeadingId}
          data-testid="schedule-review-preview"
        >
          <div className={BODY_CLASS}>
            <h3 id={previewHeadingId} className={HEADING_CLASS}>
              Review-only preview
            </h3>
            <p className={MUTED_CLASS}>Nothing was run, scheduled, or changed.</p>
            <div className={PANEL_CLASS}>
              {preview.map(([label, value]) => (
                <p
                  key={label}
                  className="text-sm leading-5 text-neutral-700 dark:text-neutral-200"
                >
                  {label}: {value}
                </p>
              ))}
            </div>
          </div>
        </section>
      );
    }
    const incompleteHeadingId = `${baseId}-incomplete-heading`;
    return (
      <section
        className={CARD_CLASS}
        aria-labelledby={incompleteHeadingId}
        data-testid="schedule-review-incomplete"
      >
        <div className={BODY_CLASS}>
          <h3 id={incompleteHeadingId} className={HEADING_CLASS}>
            Details needed
          </h3>
          <p className={MUTED_CLASS}>Nothing was run, scheduled, or changed.</p>
          <div className={PANEL_CLASS}>
            <p className="text-sm leading-5 text-neutral-700 dark:text-neutral-200">
              Name the workflow, day, and time to review.
            </p>
          </div>
        </div>
      </section>
    );
  }

  const headingId = `${baseId}-heading`;
  const originalRequestLabelId = `${baseId}-original-request`;
  const workflowFieldId = `${baseId}-workflow`;
  const weekdayFieldId = `${baseId}-weekday`;
  const timeFieldId = `${baseId}-time`;
  const timezoneFieldId = `${baseId}-timezone`;
  const timezoneHelpId = `${baseId}-timezone-help`;
  const timezoneListId = `${baseId}-timezone-list`;
  const descriptionId = `${baseId}-description`;

  const weekdayLabel = WORKDAY_LABELS[dayOfWeek] ?? WORKDAY_LABELS[0];
  const displayTime = parsedTime
    ? formatTime12(parsedTime.hour, parsedTime.minute)
    : "an invalid time";
  const displayTimezone = canonicalTimezone ?? (timezone.trim() || "an invalid time zone");
  const summaryText = `Every ${weekdayLabel} at ${displayTime} (${displayTimezone})`;

  const canConfirm =
    busyAction === null &&
    listStatus === "ready" &&
    selectedWorkflow !== null &&
    selectedRevision !== null &&
    parsedTime !== null &&
    canonicalTimezone !== null &&
    lookupState === "none";

  const isChecking = busyAction === "verify";

  const lookupHasValidInputs =
    selectedWorkflow !== null && parsedTime !== null && canonicalTimezone !== null;
  const lookupIsError = lookupHasValidInputs && lookupState === "error";
  const lookupMessage = !selectedWorkflow
    ? "Choose a workflow to check its schedule."
    : !lookupHasValidInputs
      ? "Enter a valid time and time zone to check."
      : lookupState === "none"
        ? "No existing schedule found."
        : lookupIsError
          ? lookupError
          : "Checking for an existing schedule…";

  async function fetchVerification(
    workflowId: string,
    currentJobId: string,
    generation: number,
    context: VerificationContext,
    jobGeneration: number,
  ): Promise<void> {
    try {
      const response = await client.get(jobSchedulePath(workflowId, currentJobId), NO_RETRY);
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }

      const payload = unwrapPayload(response);
      const checked = parseJobVerification(payload, workflowId, currentJobId);
      if (!checked) {
        setVerification(null);
        setJobMessageIsError(true);
        if (context === "schedule") {
          setJobMessage(
            "The schedule was created, but its status could not be confirmed. No status is shown, and the schedule was not retried. Use Check status to check again.",
          );
        } else if (context === "pause" || context === "resume") {
          setJobMessage(
            `The ${context} request was sent, but its status could not be confirmed. No status is shown, and the request was not retried. Use Check status to check again.`,
          );
        } else {
          setJobMessage(
            "The status could not be confirmed. No status is shown. Use Check status to check again.",
          );
        }
        return;
      }

      if (readHistoryUnavailable(payload)) {
        // Only a verified status that matches this workflow and job reaches
        // here; a mismatched or unreadable reply never records the warning.
        setRecoveredHistoryUnavailableJobKey(`${workflowId}\u0000${currentJobId}`);
      }
      setVerification(checked);
      setJobMessageIsError(false);
      if (context === "pause" && checked.state !== "paused") {
        setJobMessage(
          "The status below is what the service reported after the pause request. The request was not retried.",
        );
      } else if (context === "resume" && checked.state !== "active") {
        setJobMessage(
          "The status below is what the service reported after the resume request. The request was not retried.",
        );
      } else {
        setJobMessage("");
      }
    } catch (error) {
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }
      setVerification(null);
      setJobMessageIsError(true);
      const detail = describeApiError(error);
      const suffix = detail ? ` (${detail})` : "";
      if (context === "schedule") {
        setJobMessage(
          `The schedule was created, but its status could not be confirmed${suffix}. No status is shown, and the schedule was not retried. Use Check status to check again.`,
        );
      } else if (context === "pause" || context === "resume") {
        setJobMessage(
          `The ${context} request was sent, but its status could not be confirmed${suffix}. No status is shown, and the request was not retried. Use Check status to check again.`,
        );
      } else {
        setJobMessage(
          `The status could not be confirmed${suffix}. No status is shown. Use Check status to try again.`,
        );
      }
    }
  }

  async function fetchWorkflows(
    generation: number,
    clearSelection = false,
    fallbackWorkflows?: WorkflowOption[],
  ): Promise<WorkflowOption[] | null> {
    try {
      const response = await client.get(WORKFLOWS_URL, NO_RETRY);
      if (generation !== requestGenerationRef.current) return null;

      const parsed = parseWorkflowList(unwrapPayload(response));
      if (!parsed) throw new Error("The reply could not be read.");

      setWorkflows(parsed);
      setSelectedId((previous) =>
        !clearSelection && parsed.some((workflow) => workflow.id === previous) ? previous : "",
      );
      setListStatus("ready");
      return parsed;
    } catch (error) {
      if (generation !== requestGenerationRef.current) return null;
      if (fallbackWorkflows && fallbackWorkflows.length > 0) {
        // Keep the review form usable after a 409 even if the refresh read fails.
        setWorkflows(fallbackWorkflows);
        setSelectedId("");
        setListStatus("ready");
        return fallbackWorkflows;
      }
      setWorkflows([]);
      setSelectedId("");
      setListStatus("error");
      setListError(describeApiError(error) || "Could not load workflows.");
      return null;
    }
  }

  function resetLookupForEdit(delay: number): void {
    lookupDelayRef.current = delay;
    checkGenerationRef.current += 1;
    setLookupEdit((previous) => previous + 1);
    setLookupState("unchecked");
    setLookupError("");
    setReviewNotice("");
  }

  function resetWeeklyList(): void {
    weeklyListGenerationRef.current += 1;
    setWeeklyListOpen(false);
    setWeeklyList({ status: "idle" });
  }

  function resetJobState(): void {
    jobGenerationRef.current += 1;
    historyGenerationRef.current += 1;
    setJobId(null);
    setVerification(null);
    setJobMessage("");
    setJobMessageIsError(false);
    setAuditOpen(false);
    setHistory({ status: "idle" });
    setHistoryUnavailableJobKey(null);
    setRecoveredHistoryUnavailableJobKey(null);
    setReviewLinkUnavailableJobKey(null);
  }

  function handleToggleWeeklyList(open: boolean): void {
    weeklyListGenerationRef.current += 1;
    setWeeklyListOpen(open);
    setWeeklyList({ status: "idle" });
  }

  function handleRetryWeeklyList(): void {
    if (weeklyList.status !== "error") return;
    setWeeklyList({ status: "loading" });
    setWeeklyListRefresh((previous) => previous + 1);
  }

  function handleUseWeeklySchedule(schedule: WeeklyListSchedule): void {
    if (busyRef.current) return;

    if (phase === "scheduled") {
      const workflow = selectedWorkflow;
      if (!workflow) return;
      setDayOfWeek(schedule.day_of_week);
      setTimeValue(toTimeInput(schedule.hour, schedule.minute));
      setTimezone(schedule.timezone);

      // Switching jobs discards every piece of the previous job's state and
      // invalidates its pending verification, actions, and history replies.
      jobGenerationRef.current += 1;
      const jobGeneration = jobGenerationRef.current;
      historyGenerationRef.current += 1;
      const generation = requestGenerationRef.current;
      setJobId(schedule.job_id);
      setVerification(null);
      setJobMessage("");
      setJobMessageIsError(false);
      setAuditOpen(false);
      setHistory({ status: "idle" });
      setHistoryUnavailableJobKey(null);
      setRecoveredHistoryUnavailableJobKey(null);
      setReviewLinkUnavailableJobKey(null);
      busyRef.current = true;
      setBusyAction("verify");

      void (async () => {
        try {
          // Verify the picked job itself before enabling any job controls.
          // Choosing a listed schedule is always read-only.
          await fetchVerification(workflow.id, schedule.job_id, generation, "check", jobGeneration);
        } finally {
          if (
            generation === requestGenerationRef.current &&
            jobGeneration === jobGenerationRef.current
          ) {
            busyRef.current = false;
            setBusyAction(null);
          }
        }
      })();
      return;
    }

    if (phase !== "review") return;
    setDayOfWeek(schedule.day_of_week);
    setTimeValue(toTimeInput(schedule.hour, schedule.minute));
    setTimezone(schedule.timezone);
    // Restoring the fields only runs the existing exact weekly-match check;
    // it never creates, pauses, resumes, or otherwise changes a job.
    resetLookupForEdit(0);
  }

  async function handleLoadWorkflows(): Promise<void> {
    if (busyRef.current) return;
    busyRef.current = true;
    const generation = requestGenerationRef.current;
    checkGenerationRef.current += 1;
    historyGenerationRef.current += 1;
    lookupDelayRef.current = 0;

    setBusyAction("review");
    setPhase("review");
    setListStatus("loading");
    setListError("");
    setLinkStatus("idle");
    setLinkError("");
    setLookupState("unchecked");
    setLookupError("");
    setReviewNotice("");
    resetWeeklyList();
    resetJobState();

    try {
      let linked: LinkedReviewTarget | null = null;
      if (linkedMessageId) {
        setLinkStatus("loading");
        try {
          const response = await client.get(reviewLinkPath(linkedMessageId), NO_RETRY);
          if (generation !== requestGenerationRef.current) return;
          linked = parseReviewLink(unwrapPayload(response));
          if (!linked) {
            setListStatus("idle");
            setLinkStatus("error");
            setLinkError(
              "Could not open the linked schedule review: the reply could not be read.",
            );
            return;
          }
        } catch (error) {
          if (generation !== requestGenerationRef.current) return;
          if (getHttpStatus(error) === 404) {
            // 404 means this message is not linked yet: fall back to normal
            // manual workflow review.
            linked = null;
          } else {
            const detail = describeApiError(error);
            setListStatus("idle");
            setLinkStatus("error");
            setLinkError(
              `Could not open the linked schedule review${detail ? ` (${detail})` : ""}.`,
            );
            return;
          }
        }
        if (generation !== requestGenerationRef.current) return;
        setLinkStatus("idle");
      }

      const loaded = await fetchWorkflows(generation);
      if (!loaded || generation !== requestGenerationRef.current) return;
      if (!linked) return;

      const workflow = loaded.find((item) => item.id === linked.workflowId);
      if (!workflow) {
        setListStatus("idle");
        setLinkStatus("error");
        setLinkError(
          "Could not open the linked schedule review: the linked workflow was not found.",
        );
        return;
      }

      setSelectedId(workflow.id);
      setDayOfWeek(linked.dayOfWeek);
      setTimeValue(toTimeInput(linked.hour, linked.minute));
      setTimezone(linked.timezone);
      setLinkStatus("idle");
      setLinkError("");

      jobGenerationRef.current += 1;
      const jobGeneration = jobGenerationRef.current;
      historyGenerationRef.current += 1;
      setLookupState("unchecked");
      setPhase("scheduled");
      setJobId(linked.jobId);
      setVerification(null);
      setJobMessage("");
      setJobMessageIsError(false);
      setAuditOpen(false);
      setHistory({ status: "idle" });
      setHistoryUnavailableJobKey(null);
      setRecoveredHistoryUnavailableJobKey(null);
      setReviewLinkUnavailableJobKey(null);
      busyRef.current = true;
      setBusyAction("verify");
      try {
        await fetchVerification(
          workflow.id,
          linked.jobId,
          generation,
          "check",
          jobGeneration,
        );
      } finally {
        if (
          generation === requestGenerationRef.current &&
          jobGeneration === jobGenerationRef.current
        ) {
          busyRef.current = false;
          setBusyAction(null);
        }
      }
    } finally {
      if (generation === requestGenerationRef.current) {
        busyRef.current = false;
        setBusyAction(null);
      }
    }
  }

  function handleCancel(): void {
    if (busyRef.current || phase !== "review") return;
    checkGenerationRef.current += 1;
    lookupDelayRef.current = 0;
    setPhase("offer");
    setBusyAction(null);
    setWorkflows([]);
    setListStatus("idle");
    setListError("");
    setSelectedId("");
    setDayOfWeek(intent?.dayOfWeek ?? 0);
    setTimeValue(intent ? toTimeInput(intent.hour, intent.minute) : "09:00");
    setTimezone(intent?.timezone ?? DEFAULT_TIMEZONE);
    setLookupState("unchecked");
    setLookupError("");
    setReviewNotice("");
    resetWeeklyList();
    resetJobState();
  }

  function handleRetryLookup(): void {
    if (lookupState !== "error" || !lookupTarget) return;
    lookupDelayRef.current = 0;
    setLookupRetry((previous) => previous + 1);
  }

  function handleChangeWorkflow(): void {
    if (phase !== "scheduled" || !jobId) return;
    // Never leave a job while a write is in flight. A read-only status check
    // may be superseded safely; its generations are invalidated below.
    if (
      busyAction === "schedule" ||
      busyAction === "pause" ||
      busyAction === "resume" ||
      busyAction === "review"
    ) {
      return;
    }
    busyRef.current = false;
    checkGenerationRef.current += 1;
    lookupDelayRef.current = 0;
    resetWeeklyList();
    resetJobState();
    setPhase("review");
    setSelectedId("");
    setBusyAction(null);
    setLookupState("unchecked");
    setLookupError("");
    setReviewNotice("");
    setLinkStatus("idle");
    setLinkError("");
  }

  async function handleConfirm(): Promise<void> {
    if (busyRef.current || phase !== "review") return;
    const workflow = selectedWorkflow;
    const time = parsedTime;
    const zone = canonicalTimezone;
    const revision = selectedRevision;
    if (!workflow || !time || !zone || !revision) return;
    if (lookupState !== "none") return;

    busyRef.current = true;
    const generation = requestGenerationRef.current;
    jobGenerationRef.current += 1;
    const jobGeneration = jobGenerationRef.current;
    historyGenerationRef.current += 1;

    // Leave the editable review immediately: once a write is in flight, the
    // inputs must not change and the user must not be able to submit again.
    setBusyAction("schedule");
    setPhase("scheduled");
    setJobId(null);
    setVerification(null);
    setJobMessage("");
    setJobMessageIsError(false);
    setReviewNotice("");
    resetWeeklyList();
    setAuditOpen(false);
    setHistory({ status: "idle" });
    setHistoryUnavailableJobKey(null);
    setRecoveredHistoryUnavailableJobKey(null);
    setReviewLinkUnavailableJobKey(null);

    try {
      const response = await client.post(
        workflowSchedulePath(workflow.id),
        {
          trigger_type: "cron",
          trigger_config: {
            day_of_week: dayOfWeek,
            hour: time.hour,
            minute: time.minute,
            timezone: zone,
          },
          expected_revision: revision,
          ...(linkedMessageId ? { schedule_review_message_id: linkedMessageId } : {}),
        },
        NO_RETRY,
      );
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }

      const payload = unwrapPayload(response);
      const createdJobId = readCreatedJobId(payload);
      const createdHistoryUnavailable = readHistoryUnavailable(payload);
      const createdReviewLinkUnavailable = readReviewLinkUnavailable(payload);
      if (!createdJobId) {
        const explicitFailure =
          payload && typeof payload === "object" && !Array.isArray(payload) &&
          (payload as Record<string, unknown>).success === false;
        setJobId(null);
        setVerification(null);
        setJobMessageIsError(true);
        if (explicitFailure) {
          const detail = describeApiError(payload);
          setJobMessage(
            `The schedule was not created${detail ? ` (${detail})` : ""}. No status is shown, and the request was not retried.`,
          );
        } else {
          setJobMessage(
            "The service did not confirm that the schedule was created. No status is shown, and the request was not retried. Check your scheduled workflows before trying again.",
          );
        }
        return;
      }

      setJobId(createdJobId);
      if (createdHistoryUnavailable) {
        setHistoryUnavailableJobKey(`${workflow.id}\u0000${createdJobId}`);
      }
      if (createdReviewLinkUnavailable) {
        setReviewLinkUnavailableJobKey(`${workflow.id}\u0000${createdJobId}`);
      }
      setBusyAction("verify");
      await fetchVerification(workflow.id, createdJobId, generation, "schedule", jobGeneration);
    } catch (error) {
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }
      setJobId(null);
      setVerification(null);
      if (getHttpStatus(error) === 409) {
        checkGenerationRef.current += 1;
        lookupDelayRef.current = 0;
        setPhase("review");
        setBusyAction("review");
        setListStatus("loading");
        setListError("");
        setWorkflows([]);
        setSelectedId("");
        setLookupState("unchecked");
        setLookupError("");
        setJobMessage("");
        setJobMessageIsError(false);
        setReviewNotice(
          "This workflow changed while you were reviewing it. Select it again to review the latest version before scheduling.",
        );
        await fetchWorkflows(generation, true, workflows);
        return;
      }
      setJobMessageIsError(true);
      const detail = describeApiError(error);
      setJobMessage(
        `Scheduling failed or its outcome is unknown${detail ? ` (${detail})` : ""}. No automatic retry was made. Check your scheduled workflows before trying again.`,
      );
    } finally {
      if (
        generation === requestGenerationRef.current &&
        jobGeneration === jobGenerationRef.current
      ) {
        busyRef.current = false;
        setBusyAction(null);
      }
    }
  }

  async function handleToggle(action: "pause" | "resume"): Promise<void> {
    if (busyRef.current || !selectedWorkflow || !jobId || !verification) return;

    busyRef.current = true;
    const generation = requestGenerationRef.current;
    const jobGeneration = jobGenerationRef.current;
    const workflowId = selectedWorkflow.id;
    const currentJobId = jobId;

    // Hide the last verified state while the write and its re-verification are
    // in flight; the UI never guesses what the scheduler will report.
    setBusyAction(action);
    setVerification(null);
    setJobMessage("");
    setJobMessageIsError(false);

    try {
      const response = await client.post(
        jobActionPath(workflowId, currentJobId, action),
        undefined,
        NO_RETRY,
      );
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }

      const payload = unwrapPayload(response);
      if (
        payload &&
        typeof payload === "object" &&
        !Array.isArray(payload) &&
        (payload as Record<string, unknown>).success === false
      ) {
        const detail = describeApiError(payload);
        setVerification(null);
        setJobMessageIsError(true);
        setJobMessage(
          `The ${action} request was not accepted${detail ? ` (${detail})` : ""}. No status is shown, and the request was not retried. Use Check status to check again.`,
        );
        return;
      }

      if (readHistoryUnavailable(payload)) {
        setHistoryUnavailableJobKey(`${workflowId}\u0000${currentJobId}`);
      }

      setBusyAction("verify");
      await fetchVerification(workflowId, currentJobId, generation, action, jobGeneration);
    } catch (error) {
      if (
        generation !== requestGenerationRef.current ||
        jobGeneration !== jobGenerationRef.current
      ) {
        return;
      }
      setVerification(null);
      setJobMessageIsError(true);
      const detail = describeApiError(error);
      setJobMessage(
        `The ${action} request failed or its outcome is unknown${detail ? ` (${detail})` : ""}. No status is shown, and the request was not retried. Use Check status to check again.`,
      );
    } finally {
      if (
        generation === requestGenerationRef.current &&
        jobGeneration === jobGenerationRef.current
      ) {
        busyRef.current = false;
        setBusyAction(null);
        // A pause/resume attempt may have added history even when its
        // verification failed. Refresh the read-only history if it is open.
        setHistoryRefresh((previous) => previous + 1);
      }
    }
  }

  async function handleCheckStatus(): Promise<void> {
    if (busyRef.current || !selectedWorkflow || !jobId) return;

    busyRef.current = true;
    const generation = requestGenerationRef.current;
    const jobGeneration = jobGenerationRef.current;
    const currentJobId = jobId;
    const workflowId = selectedWorkflow.id;

    setBusyAction("verify");
    setJobMessage("");
    setJobMessageIsError(false);

    try {
      await fetchVerification(workflowId, currentJobId, generation, "check", jobGeneration);
    } finally {
      if (
        generation === requestGenerationRef.current &&
        jobGeneration === jobGenerationRef.current
      ) {
        busyRef.current = false;
        setBusyAction(null);
        // Re-read history alongside a check so an open expander never shows
        // events that predate the status just reported.
        setHistoryRefresh((previous) => previous + 1);
      }
    }
  }

  const heading =
    phase === "offer"
      ? "Schedule a workflow"
      : phase === "review"
        ? "Review schedule"
        : jobId || busyAction === "schedule"
          ? "Schedule status"
          : "Schedule not confirmed";
  const topBadge =
    phase !== "scheduled"
      ? "Review first"
      : verification
        ? "Verified"
        : busyAction === "schedule" ||
            busyAction === "verify" ||
            busyAction === "pause" ||
            busyAction === "resume"
          ? "In progress"
          : "Not confirmed";

  const weeklyListDisclosure =
    selectedWorkflow && weeklyListVisiblePhase ? (
      <div className={PANEL_CLASS}>
        <details
          className="group min-w-0"
          open={weeklyListOpen}
          onToggle={(event) => handleToggleWeeklyList(event.currentTarget.open)}
          data-testid="schedule-weekly-list"
        >
          <summary className={DISCLOSURE_SUMMARY_CLASS}>
            Find existing schedules
            <DisclosureChevron />
          </summary>
          {weeklyListOpen && (
            <div className="mt-1 min-w-0 space-y-2">
              <p className={MUTED_CLASS}>
                Read-only. Choosing a schedule only checks it.
              </p>
              {weeklyList.status === "loading" && (
                <p role="status" className={MUTED_CLASS}>
                  Loading existing schedules…
                </p>
              )}
              {weeklyList.status === "error" && (
                <div className="space-y-2">
                  <p
                    role="alert"
                    className="text-sm leading-5 text-red-700 dark:text-red-300 [overflow-wrap:anywhere]"
                  >
                    {weeklyList.message}
                  </p>
                  {weeklyListWorkflowId && (
                    <button
                      type="button"
                      className={SECONDARY_BUTTON_CLASS}
                      onClick={handleRetryWeeklyList}
                      disabled={busyAction !== null}
                    >
                      Retry list
                    </button>
                  )}
                </div>
              )}
              {weeklyList.status === "ready" && (
                <>
                  {weeklyList.schedules.length === 0 ? (
                    <p className={MUTED_CLASS}>
                      No existing schedules found for this workflow.
                    </p>
                  ) : (
                    <ul
                      className="max-h-64 space-y-1.5 overflow-y-auto overscroll-contain pr-1"
                      aria-label="Existing weekly schedules"
                    >
                      {weeklyList.schedules.map((schedule, index) => (
                        <li key={`${schedule.job_id}-${index}`} className="min-w-0">
                          <button
                            type="button"
                            className={`${SECONDARY_BUTTON_CLASS} w-full min-w-0 flex-col items-start gap-1 text-left sm:flex-row sm:items-center sm:justify-between sm:gap-2`}
                            onClick={() => handleUseWeeklySchedule(schedule)}
                            disabled={busyAction !== null}
                            data-testid="schedule-weekly-list-item"
                          >
                            <span className="min-w-0 text-base font-medium leading-6 [overflow-wrap:anywhere]">
                              {formatWeeklySchedule(schedule)}
                            </span>
                            <span className="shrink-0 text-sm font-medium text-blue-700 dark:text-blue-300">
                              Use schedule
                            </span>
                          </button>
                          <details className="group mt-0.5">
                            <summary className={DISCLOSURE_SUMMARY_CLASS}>
                              Job details
                              <DisclosureChevron />
                            </summary>
                            <p className="pb-1 text-sm leading-5 text-neutral-600 dark:text-neutral-300">
                              Job ID:{" "}
                              <span className="break-all font-mono">{schedule.job_id}</span>
                            </p>
                          </details>
                        </li>
                      ))}
                    </ul>
                  )}
                  {weeklyList.truncated && (
                    <p
                      role="note"
                      className={MUTED_CLASS}
                      data-testid="schedule-weekly-list-truncated"
                    >
                      This list is truncated: only the first existing schedules are shown.
                    </p>
                  )}
                </>
              )}
            </div>
          )}
        </details>
      </div>
    ) : null;

  return (
    <section
      className={CARD_CLASS}
      aria-labelledby={headingId}
      aria-busy={
        busyAction !== null ||
        lookupState === "checking" ||
        (weeklyListOpen && weeklyList.status === "loading")
      }
      data-testid="schedule-review"
    >
      <div className={BODY_CLASS}>
        <div className="flex min-w-0 items-start justify-between gap-2">
          <h3 id={headingId} className={HEADING_CLASS}>
            {heading}
          </h3>
          <span className="shrink-0 rounded-full border border-neutral-200 px-2 py-0.5 text-sm font-medium leading-5 text-neutral-600 dark:border-neutral-700 dark:text-neutral-300">
            {topBadge}
          </span>
        </div>

        {phase === "offer" && (
          <div className="space-y-3" data-testid="schedule-review-offer">
            <p className={MUTED_CLASS}>
              Review to check the current schedule. Nothing changes here.
            </p>
            <div
              className={PANEL_CLASS}
              role="group"
              aria-labelledby={originalRequestLabelId}
            >
              <p
                id={originalRequestLabelId}
                className="text-sm font-semibold uppercase tracking-wide text-neutral-600 dark:text-neutral-300"
              >
                Original request
              </p>
              <p className="mt-1 text-base font-medium leading-6 text-neutral-950 dark:text-neutral-50 [overflow-wrap:anywhere]">
                {intent.workflowName}
              </p>
              <p className={`mt-0.5 ${MUTED_CLASS}`}>
                {summaryText}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className={PRIMARY_BUTTON_CLASS}
                onClick={() => void handleLoadWorkflows()}
              >
                Review schedule
              </button>
            </div>
          </div>
        )}

        {phase === "review" && (
          <div className="space-y-3" data-testid="schedule-review-form">
            {reviewNotice && (
              <div role="alert" className={ERROR_BOX_CLASS}>
                {reviewNotice}
              </div>
            )}

            {linkStatus === "error" && (
              <div className="space-y-2" data-testid="schedule-review-link-error">
                <div role="alert" className={ERROR_BOX_CLASS}>
                  {linkError}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={() => void handleLoadWorkflows()}
                    disabled={busyAction !== null}
                  >
                    Retry
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={handleCancel}
                    disabled={busyAction !== null}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {listStatus === "loading" && (
              <p role="status" className={MUTED_CLASS}>
                Loading workflows…
              </p>
            )}

            {listStatus === "error" && (
              <div className="space-y-2">
                <div role="alert" className={ERROR_BOX_CLASS}>
                  Could not load workflows{listError ? `: ${listError}` : "."}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={() => void handleLoadWorkflows()}
                    disabled={busyAction !== null}
                  >
                    Try again
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={handleCancel}
                    disabled={busyAction !== null}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {listStatus === "ready" && workflows.length === 0 && (
              <div className="space-y-2">
                <div role="alert" className={INFO_BOX_CLASS}>
                  No workflows found. Create a workflow before scheduling one.
                </div>
                <button
                  type="button"
                  className={SECONDARY_BUTTON_CLASS}
                  onClick={handleCancel}
                >
                  Cancel
                </button>
              </div>
            )}

            {listStatus === "ready" && workflows.length > 0 && (
              <>
                <p className={MUTED_CLASS}>{WORKFLOW_MATCHING_NOTE}</p>

                <div>
                  <label htmlFor={workflowFieldId} className={LABEL_CLASS}>
                    Workflow
                  </label>
                  <select
                    id={workflowFieldId}
                    className={INPUT_CLASS}
                    value={selectedWorkflow ? selectedId : ""}
                    onChange={(event) => {
                      setSelectedId(event.target.value);
                      resetWeeklyList();
                      resetLookupForEdit(0);
                    }}
                    disabled={busyAction !== null}
                    aria-describedby={selectedWorkflow ? descriptionId : undefined}
                  >
                    <option value="">Choose a workflow…</option>
                    {workflows.map((workflow) => (
                      <option key={workflow.id} value={workflow.id}>
                        {workflow.name}
                      </option>
                    ))}
                  </select>
                </div>

                {selectedWorkflow && (
                  <div id={descriptionId} className={PANEL_CLASS} aria-live="polite">
                    <p className="text-sm font-semibold uppercase tracking-wide text-neutral-600 dark:text-neutral-300">
                      Action description
                    </p>
                    <p className="mt-1 whitespace-pre-wrap text-sm leading-5 text-neutral-950 dark:text-neutral-50 [overflow-wrap:anywhere]">
                      {selectedWorkflow.description || "No description provided."}
                    </p>
                    <p
                      className={`mt-1.5 ${MUTED_CLASS}`}
                      data-testid="schedule-action-summary"
                    >
                      Runs “{selectedWorkflow.name}” {summaryText}.
                    </p>
                    <details className="group mt-1">
                      <summary className={DISCLOSURE_SUMMARY_CLASS}>
                        Audit details
                        <DisclosureChevron />
                      </summary>
                      <div className="space-y-1 text-sm leading-5 text-neutral-600 dark:text-neutral-300">
                        <p>
                          Revision:{" "}
                          <code
                            className="break-all font-mono"
                            data-testid="schedule-revision"
                          >
                            {selectedWorkflow.revision === null
                              ? "Unavailable"
                              : String(selectedWorkflow.revision)}
                          </code>
                        </p>
                        <p>
                          Workflow ID:{" "}
                          <code className="break-all font-mono">{selectedWorkflow.id}</code>
                        </p>
                      </div>
                    </details>
                    {selectedRevision === null && (
                      <p
                        role="alert"
                        className="mt-1 text-sm leading-5 text-red-700 dark:text-red-300"
                      >
                        This workflow's version could not be checked. Review the workflow again before scheduling.
                      </p>
                    )}
                  </div>
                )}

                <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="min-w-0">
                    <label htmlFor={weekdayFieldId} className={LABEL_CLASS}>
                      Weekday
                    </label>
                    <select
                      id={weekdayFieldId}
                      className={INPUT_CLASS}
                      value={String(dayOfWeek)}
                      onChange={(event) => {
                        const next = Number(event.target.value);
                        if (Number.isInteger(next) && next >= 0 && next <= 6) {
                          setDayOfWeek(next);
                          resetLookupForEdit(LOOKUP_DEBOUNCE_MS);
                        }
                      }}
                      disabled={busyAction !== null}
                    >
                      {WEEKDAY_OPTIONS.map((option) => (
                        <option key={option.value} value={String(option.value)}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="min-w-0">
                    <label htmlFor={timeFieldId} className={LABEL_CLASS}>
                      Time
                    </label>
                    <input
                      id={timeFieldId}
                      type="time"
                      className={INPUT_CLASS}
                      value={timeValue}
                      onChange={(event) => {
                        setTimeValue(event.target.value);
                        resetLookupForEdit(LOOKUP_DEBOUNCE_MS);
                      }}
                      disabled={busyAction !== null}
                      aria-invalid={parsedTime === null}
                    />
                  </div>
                </div>

                <div className="min-w-0">
                  <label htmlFor={timezoneFieldId} className={LABEL_CLASS}>
                    Time zone
                  </label>
                  <input
                    id={timezoneFieldId}
                    type="text"
                    className={INPUT_CLASS}
                    value={timezone}
                    onChange={(event) => {
                      setTimezone(event.target.value);
                      resetLookupForEdit(LOOKUP_DEBOUNCE_MS);
                    }}
                    list={timezoneListId}
                    placeholder="America/Toronto"
                    autoComplete="off"
                    autoCapitalize="off"
                    autoCorrect="off"
                    spellCheck={false}
                    disabled={busyAction !== null}
                    aria-invalid={timezoneIsInvalid}
                    aria-describedby={timezoneIsInvalid ? timezoneHelpId : undefined}
                  />
                  <datalist id={timezoneListId}>
                    {TIMEZONE_SUGGESTIONS.map((zone) => (
                      <option key={zone} value={zone} />
                    ))}
                  </datalist>
                  {timezoneIsInvalid && (
                    <p
                      id={timezoneHelpId}
                      className="mt-1 text-sm leading-5 text-red-700 dark:text-red-300"
                      role="alert"
                    >
                      Enter a valid time zone, such as America/Toronto.
                    </p>
                  )}
                </div>

                {selectedWorkflow && (
                  <div className={PANEL_CLASS}>
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold uppercase tracking-wide text-neutral-600 dark:text-neutral-300">
                          Existing schedule
                        </p>
                        <p
                          className={
                            lookupIsError
                              ? "text-sm leading-5 text-red-700 dark:text-red-300"
                              : `mt-0.5 ${MUTED_CLASS}`
                          }
                          role={lookupIsError ? "alert" : "status"}
                          aria-live="polite"
                        >
                          {lookupMessage}
                        </p>
                      </div>
                      {lookupIsError && lookupTarget && (
                        <button
                          type="button"
                          className={`${SECONDARY_BUTTON_CLASS} shrink-0`}
                          onClick={handleRetryLookup}
                          disabled={busyAction !== null}
                        >
                          Retry check
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {weeklyListDisclosure}

                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
                  <button
                    type="button"
                    className={`${PRIMARY_BUTTON_CLASS} sm:w-auto`}
                    onClick={() => void handleConfirm()}
                    disabled={!canConfirm}
                  >
                    {busyAction === "schedule" ? "Scheduling…" : "Confirm schedule"}
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={handleCancel}
                    disabled={busyAction !== null}
                  >
                    Cancel
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {phase === "scheduled" && (
          <div className="space-y-3" data-testid="schedule-review-status">
            {busyAction === "schedule" && (
              <p role="status" className={MUTED_CLASS}>
                Scheduling “{selectedWorkflow?.name ?? intent.workflowName}”…
              </p>
            )}

            {jobId && (
              <>
                <div className={PANEL_CLASS}>
                  <p className="text-base leading-6 text-neutral-950 dark:text-neutral-50 [overflow-wrap:anywhere]">
                    {selectedWorkflow ? selectedWorkflow.name : intent.workflowName} — {summaryText}
                  </p>
                  <details
                    className="group mt-1"
                    open={auditOpen}
                    onToggle={(event) => {
                      const isOpen = event.currentTarget.open;
                      setAuditOpen(isOpen);
                      historyGenerationRef.current += 1;
                      // Opening always starts from a clean loading state so
                      // events from an earlier open never linger as current.
                      setHistory({ status: isOpen ? "loading" : "idle" });
                    }}
                    data-testid="schedule-audit-details"
                  >
                    <summary className={DISCLOSURE_SUMMARY_CLASS}>
                      Audit details
                      <DisclosureChevron />
                    </summary>
                    <div className="mt-1 min-w-0" data-testid="schedule-history">
                      <p className="text-sm font-semibold uppercase tracking-wide text-neutral-600 dark:text-neutral-300">
                        Job history
                      </p>
                      {history.status === "loading" && (
                        <p role="status" className={`mt-1 ${MUTED_CLASS}`}>
                          Loading job history…
                        </p>
                      )}
                      {history.status === "error" && (
                        <p
                          role="alert"
                          className="mt-1 text-sm leading-5 text-red-700 dark:text-red-300 [overflow-wrap:anywhere]"
                        >
                          {history.message}
                        </p>
                      )}
                      {history.status === "ready" && (
                        <>
                          {history.events.length === 0 ? (
                            <p className={`mt-1 ${MUTED_CLASS}`}>No history events recorded.</p>
                          ) : (
                            <ol
                              className="mt-1 max-h-64 space-y-1.5 overflow-y-auto overscroll-contain pr-1"
                              aria-label="Job history events"
                            >
                              {history.events.map((event, index) => (
                                <li
                                  key={`${event.at}-${event.action}-${index}`}
                                  className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm leading-5 text-neutral-700 dark:text-neutral-300"
                                  data-testid="schedule-history-event"
                                  data-action={event.action}
                                >
                                  <span className="font-semibold text-neutral-950 dark:text-neutral-50">
                                    {HISTORY_ACTION_LABELS[event.action]}
                                  </span>
                                  <span className="min-w-0 [overflow-wrap:anywhere]">
                                    by{" "}
                                    <span className="break-all font-mono text-neutral-800 dark:text-neutral-200">
                                      {event.actor_id}
                                    </span>
                                  </span>
                                  <time
                                    dateTime={event.at}
                                    title={event.at}
                                    className="tabular-nums text-neutral-600 dark:text-neutral-300"
                                  >
                                    {formatHistoryTimestamp(event.at, canonicalTimezone)}
                                  </time>
                                </li>
                              ))}
                            </ol>
                          )}
                          {history.truncated && (
                            <p
                              role="note"
                              className={`mt-1.5 ${MUTED_CLASS}`}
                              data-testid="schedule-history-truncated"
                            >
                              History is truncated: only the most recent events are shown.
                            </p>
                          )}
                        </>
                      )}
                    </div>
                    <div
                      className="mt-2 space-y-1 border-t border-neutral-200 pt-2 text-sm leading-5 text-neutral-600 dark:border-neutral-700 dark:text-neutral-300"
                      data-testid="schedule-technical-ids"
                    >
                      <p>
                        Job ID:{" "}
                        <code className="break-all font-mono" data-testid="schedule-job-id">
                          {jobId}
                        </code>
                      </p>
                      {selectedWorkflow && (
                        <p>
                          Workflow ID:{" "}
                          <code className="break-all font-mono">{selectedWorkflow.id}</code>
                        </p>
                      )}
                    </div>
                  </details>
                  {(historyUnavailable || recoveredHistoryUnavailable) && (
                    <p
                      role="status"
                      aria-live="polite"
                      className={`mt-1.5 ${WARNING_BOX_CLASS}`}
                      data-testid="schedule-history-warning"
                    >
                      {historyUnavailable
                        ? HISTORY_UNAVAILABLE_MESSAGE
                        : RECOVERED_HISTORY_UNAVAILABLE_MESSAGE}
                    </p>
                  )}
                  {reviewLinkUnavailable && (
                    <p
                      role="status"
                      aria-live="polite"
                      className={`mt-1.5 ${WARNING_BOX_CLASS}`}
                      data-testid="schedule-review-link-warning"
                    >
                      {REVIEW_LINK_UNAVAILABLE_MESSAGE}
                    </p>
                  )}
                </div>

                {weeklyListDisclosure}

                {verification && (
                  <div
                    className={PANEL_CLASS}
                    role="status"
                    aria-live="polite"
                    data-testid="schedule-verification"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={
                          verification.state === "active"
                            ? ACTIVE_BADGE_CLASS
                            : PAUSED_BADGE_CLASS
                        }
                        data-testid="schedule-state"
                      >
                        {verification.state === "active" ? "Active" : "Paused"}
                      </span>
                      <span className={MUTED_CLASS}>Verified with the scheduler</span>
                    </div>
                    <p className="mt-1.5 text-sm leading-5 text-neutral-950 dark:text-neutral-50">
                      Next run:{" "}
                      {verification.next_run_time ? (
                        <time dateTime={verification.next_run_time} title={verification.next_run_time}>
                          {formatNextRun(verification.next_run_time, canonicalTimezone)}
                        </time>
                      ) : (
                        "—"
                      )}
                    </p>
                  </div>
                )}

                {!verification && (busyAction === "verify" || busyAction === "pause" || busyAction === "resume") && (
                  <p role="status" className={MUTED_CLASS}>
                    {busyAction === "verify"
                      ? "Verifying status with the scheduler…"
                      : busyAction === "pause"
                        ? "Sending pause request…"
                        : "Sending resume request…"}
                  </p>
                )}

                {!verification && busyAction === null && jobMessageIsError && (
                  <div role="alert" className={ERROR_BOX_CLASS}>
                    {jobMessage}
                  </div>
                )}

                {verification && jobMessage && (
                  <p
                    role={jobMessageIsError ? "alert" : "status"}
                    className={jobMessageIsError ? ERROR_BOX_CLASS : INFO_BOX_CLASS}
                  >
                    {jobMessage}
                  </p>
                )}

                <div className="flex flex-wrap gap-2">
                  {verification && (
                    <button
                      type="button"
                      className={PRIMARY_BUTTON_CLASS}
                      onClick={() =>
                        void handleToggle(verification.state === "active" ? "pause" : "resume")
                      }
                      disabled={busyAction !== null}
                    >
                      {busyAction === "pause"
                        ? "Pausing…"
                        : busyAction === "resume"
                          ? "Resuming…"
                          : verification.state === "active"
                            ? "Pause schedule"
                            : "Resume schedule"}
                    </button>
                  )}
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={handleChangeWorkflow}
                    disabled={
                      busyAction === "schedule" ||
                      busyAction === "pause" ||
                      busyAction === "resume" ||
                      busyAction === "review"
                    }
                  >
                    Change workflow
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_CLASS}
                    onClick={() => void handleCheckStatus()}
                    disabled={busyAction !== null}
                  >
                    {isChecking ? "Checking…" : "Check status"}
                  </button>
                </div>

                {!verification && (
                  <p className={MUTED_CLASS}>
                    Status appears only after it is confirmed. Check status only reads the current
                    status and never resubmits anything.
                  </p>
                )}
              </>
            )}

            {!jobId && busyAction !== "schedule" && (
              <div role="alert" className={ERROR_BOX_CLASS}>
                {jobMessage || "Scheduling could not be confirmed. No automatic retry was made."}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export default ScheduleReview;
