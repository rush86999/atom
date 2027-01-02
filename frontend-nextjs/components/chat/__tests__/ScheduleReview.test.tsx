import React, { StrictMode } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import {
  ScheduleReview,
  isScheduleReviewRequest,
  scheduleRequest,
} from "../ScheduleReview";
import apiClient from "@/lib/api-client";

jest.mock("@/lib/api-client", () => {
  const client = { get: jest.fn(), post: jest.fn() };
  return { __esModule: true, default: client, apiClient: client };
});

const mockGet = apiClient.get as unknown as jest.Mock;
const mockPost = apiClient.post as unknown as jest.Mock;

const REQUEST = "Schedule Weekly Report every Monday at 9 AM Toronto time.";
const REVIEW_ONLY_REQUEST =
  "Review this schedule without running anything. Every Monday at 9 am Eastern, prepare an in-app weekly summary for a fictional Cedar Lab supervisor. Keep the plan for review. No email, outside contacts, or activation.";

const weeklyReport = {
  id: "wf/weekly report",
  name: "Weekly Report",
  description: "Compiles weekly sales and emails leadership every Monday morning.",
  revision: 4,
};

const invoiceChaser = {
  id: "wf_2",
  name: "Invoice Chaser",
  description: "Sends polite overdue-invoice reminders to customers.",
  revision: 2,
};

const activeJob = {
  workflow_id: weeklyReport.id,
  job_id: "job/42 1",
  state: "active" as const,
  next_run_time: "2027-01-04T14:00:00.000Z",
};

const pausedJob = {
  workflow_id: weeklyReport.id,
  job_id: "job/42 1",
  state: "paused" as const,
  next_run_time: null,
};

const WORKFLOW_BASE = "/api/v1/workflows/workflows/wf%2Fweekly%20report";
const SCHEDULE_URL = `${WORKFLOW_BASE}/schedule`;
const LOOKUP_URL = `${SCHEDULE_URL}/weekly-match?day_of_week=0&hour=9&minute=0&timezone=America%2FToronto`;
const JOB_BASE = `${SCHEDULE_URL}/job%2F42%201`;

function wrap(data: unknown) {
  return { data, status: 200 };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function renderReview(
  workflows: unknown[] = [weeklyReport, invoiceChaser],
): Promise<HTMLSelectElement> {
  mockGet.mockResolvedValueOnce(wrap(workflows));
  render(<ScheduleReview request={REQUEST} />);
  expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();
  expect(mockGet).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
  return (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
}

async function waitForConfirmEnabled(): Promise<HTMLButtonElement> {
  const confirm = screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;
  await waitFor(() => expect(confirm.disabled).toBe(false));
  return confirm;
}

afterEach(() => {
  cleanup();
  jest.resetAllMocks();
});

describe("scheduleRequest", () => {
  test("parses the explicit Weekly Report / Monday 9 AM Toronto request", () => {
    expect(scheduleRequest(REQUEST)).toEqual({
      workflowName: "Weekly Report",
      dayOfWeek: 0,
      hour: 9,
      minute: 0,
      timezone: "America/Toronto",
    });
  });

  test("parses natural scheduling variants, 24-hour times, and IANA zones", () => {
    expect(
      scheduleRequest(
        "Please schedule the Month-End Close workflow every Friday at 4:30 PM in Europe/London.",
      ),
    ).toEqual({
      workflowName: "Month-End Close",
      dayOfWeek: 4,
      hour: 16,
      minute: 30,
      timezone: "Europe/London",
    });

    expect(
      scheduleRequest("Can you schedule Payroll for Sundays at 07:05 America/New_York?"),
    ).toEqual({
      workflowName: "Payroll",
      dayOfWeek: 6,
      hour: 7,
      minute: 5,
      timezone: "America/New_York",
    });

    expect(
      scheduleRequest("Schedule Weekly Report every week on Monday at 9am in Toronto."),
    ).toEqual({
      workflowName: "Weekly Report",
      dayOfWeek: 0,
      hour: 9,
      minute: 0,
      timezone: "America/Toronto",
    });

    expect(
      scheduleRequest("Schedule Weekly Report at 9:00 PM every Wednesday Toronto time."),
    ).toEqual({
      workflowName: "Weekly Report",
      dayOfWeek: 2,
      hour: 21,
      minute: 0,
      timezone: "America/Toronto",
    });

    expect(scheduleRequest("Schedule Weekly Report every Monday at 9 AM")).toEqual({
      workflowName: "Weekly Report",
      dayOfWeek: 0,
      hour: 9,
      minute: 0,
      timezone: "UTC",
    });
  });

  test("rejects unsupported suffixes after the schedule", () => {
    for (const suffix of [
      "except holidays",
      "and send an email",
      "Toronto time, but only preview it",
      "for 5 weeks",
      "from next month",
    ]) {
      expect(scheduleRequest(`Schedule Weekly Report every Monday at 9 AM ${suffix}`)).toBeNull();
    }
  });

  test("rejects broad requests that do not name an existing workflow", () => {
    expect(
      scheduleRequest("Schedule my workflow every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule a workflow every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule something every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule it every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule the existing workflow every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule the current workflow every Monday at 9 AM Toronto time."),
    ).toBeNull();
    expect(scheduleRequest("Schedule Weekly Report every Monday Toronto time.")).toBeNull();
    expect(scheduleRequest("Schedule Weekly Report every day at 9 AM Toronto time.")).toBeNull();
    expect(
      scheduleRequest(
        "Schedule Weekly Report every Monday and Wednesday at 9 AM Toronto time.",
      ),
    ).toBeNull();
    expect(
      scheduleRequest("Schedule Weekly Report every Monday at 9 AM Mars/Olympus."),
    ).toBeNull();
  });

  test("rejects negated, quoted, hypothetical, and non-request text", () => {
    const rejected = [
      "Don't schedule Weekly Report every Monday at 9 AM Toronto time.",
      "Do not schedule Weekly Report every Monday at 9 AM Toronto time.",
      "Never schedule Weekly Report every Monday at 9 AM Toronto time.",
      "I don’t want to schedule Weekly Report every Monday at 9 AM Toronto time.",
      '"Schedule Weekly Report every Monday at 9 AM Toronto time."',
      "My manager said “schedule Weekly Report every Monday at 9 AM Toronto time”.",
      "'Schedule Weekly Report every Monday at 9 AM Toronto time.'",
      "If I wanted to schedule Weekly Report every Monday at 9 AM Toronto time, would that work?",
      "What if we schedule Weekly Report every Monday at 9 AM Toronto time?",
      "Hypothetically, schedule Weekly Report every Monday at 9 AM Toronto time.",
      "Maybe schedule Weekly Report every Monday at 9 AM Toronto time.",
      "Show me the schedule for Weekly Report every Monday at 9 AM Toronto time.",
      "How do I schedule Weekly Report every Monday at 9 AM Toronto time?",
      "Reschedule Weekly Report every Monday at 9 AM Toronto time.",
      "Schedule Weekly Report every Monday at 9 AM Toronto time? No, cancel that.",
    ];
    for (const request of rejected) {
      expect(scheduleRequest(request)).toBeNull();
    }
  });

  test("rejects meetings and other non-workflow tasks", () => {
    const rejected = [
      "Schedule a meeting every Monday at 9 AM Toronto time.",
      "Schedule my team meeting every Monday at 9 AM Toronto time.",
      "Schedule a dentist appointment every Monday at 9 AM Toronto time.",
      "Schedule an email to finance every Monday at 9 AM Toronto time.",
      "Schedule a reminder every Monday at 9 AM Toronto time.",
      "Schedule a backup every Monday at 9 AM Toronto time.",
      "Schedule a weekly report every Monday at 9 AM Toronto time.",
      "Schedule my lunch every Monday at 9 AM Toronto time.",
      "Schedule a workflow meeting every Monday at 9 AM Toronto time.",
      "Schedule a workflow for a meeting every Monday at 9 AM Toronto time.",
    ];
    for (const request of rejected) {
      expect(scheduleRequest(request)).toBeNull();
    }
  });
});

describe("review-only schedule requests", () => {
  test("recognizes the explicit opening review-only instruction even without a named workflow", () => {
    expect(scheduleRequest(REVIEW_ONLY_REQUEST)).toBeNull();
    expect(isScheduleReviewRequest(REVIEW_ONLY_REQUEST)).toBe(true);

    const accepted = [
      "Review this schedule without running anything.",
      "Please review this schedule only.",
      "Review this schedule. Do not run anything.",
      "Please review this schedule without executing or activating anything.",
      "Review this schedule without making any changes.",
      "Review this schedule and don't run or change anything.",
      "Review the weekly schedule without running it, please.",
      "Review this schedule for review only; no changes.",
      "Review this schedule without actually running it.",
      "Review this schedule with no changes.",
    ];
    for (const request of accepted) {
      expect(isScheduleReviewRequest(request)).toBe(true);
    }
  });

  test("keeps the named scheduling grammar as the control", () => {
    expect(scheduleRequest(REQUEST)).toEqual({
      workflowName: "Weekly Report",
      dayOfWeek: 0,
      hour: 9,
      minute: 0,
      timezone: "America/Toronto",
    });
    expect(isScheduleReviewRequest(REQUEST)).toBe(true);
  });

  test("rejects plain, broad, negated, quoted, hypothetical, cancelled, and mixed text", () => {
    const rejected = [
      "Review this schedule.",
      "Review this schedule without emailing anyone.",
      "Review this schedule without sending anything.",
      "Can you review this schedule without running anything?",
      "Hi, review this schedule without running anything.",
      "Do not review this schedule without running anything.",
      "Don't review this schedule without running anything.",
      "Never review this schedule without running anything.",
      "Please don't review this schedule without running anything.",
      '"Review this schedule without running anything."',
      "My manager said “review this schedule without running anything”.",
      "'Review this schedule without running anything.'",
      "If I wanted to review this schedule without running anything, would that work?",
      "Hypothetically, review this schedule without running anything.",
      "Maybe review this schedule without running anything.",
      "Review this schedule without running anything? No, cancel that.",
      "Review this schedule without running anything, never mind.",
      "Review this schedule without running anything and send an email.",
      "Review this schedule without running anything, then schedule Weekly Report every Monday at 9 AM Toronto time.",
      "Review this schedule without running anything. Also run Weekly Report every Monday at 9 AM Toronto time.",
      "Review this schedule without running anything. Actually, run it.",
      "Review this schedule without running anything. Please send the summary to the team.",
      "Review this schedule without running anything. Don't forget to run it.",
      "Review this schedule without running anything. Remember to activate it.",
      "Show me the schedule without running anything.",
    ];
    for (const request of rejected) {
      expect(isScheduleReviewRequest(request)).toBe(false);
    }
  });
});

describe("ScheduleReview", () => {
  test("renders nothing and makes no API calls for non-matching chat text", () => {
    const { container } = render(
      <ScheduleReview request="Schedule a meeting every Monday at 9 AM Toronto time." />,
    );
    expect(container.firstChild).toBeNull();
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("renders a compact incomplete-review card with no workflow requests or writes", async () => {
    const { container } = render(
      <ScheduleReview
        request={REVIEW_ONLY_REQUEST}
        messageId="00000000-0000-4000-8000-000000000001"
      />,
    );
    const card = screen.getByTestId("schedule-review-incomplete");
    expect(container.firstChild).toBe(card);
    const heading = within(card).getByRole("heading", { name: "Details needed" });
    expect(heading.className).toContain("text-lg");
    expect(heading.className).toContain("dark:text-neutral-50");
    expect(within(card).queryByText("Review only")).toBeNull();
    expect(within(card).getByText("Nothing was run, scheduled, or changed.")).toBeTruthy();
    const instruction = within(card).getByText("Name the workflow, day, and time to review.");
    expect(instruction.className).toContain("text-sm");
    expect(instruction.className).toContain("text-neutral-700");
    expect(instruction.className).toContain("dark:text-neutral-200");
    expect(within(card).queryByText(/Fields needed for review/i)).toBeNull();
    for (const field of ["Workflow", "Weekday", "Time"]) {
      expect(within(card).queryByText(field)).toBeNull();
    }
    expect(within(card).queryByText("Time zone")).toBeNull();
    expect(within(card).queryByText(/Use the existing workflow, weekday, and time review/i)).toBeNull();
    expect(card.textContent).not.toMatch(/Cedar Lab|supervisor|weekly summary|outside contacts/i);
    expect(within(card).queryByRole("button")).toBeNull();
    expect(within(card).queryByRole("combobox")).toBeNull();
    expect(within(card).queryByRole("textbox")).toBeNull();
    expect(card.textContent).not.toMatch(/job id/i);
    expect(card.textContent).not.toMatch(/Every Monday at 9:00 AM/);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("still renders nothing for a plain review phrase without an explicit non-execution instruction", () => {
    const { container } = render(<ScheduleReview request="Review this schedule." />);
    expect(container.firstChild).toBeNull();
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("offers review first, labels the parsed request as original, and performs no network work before the click", async () => {
    render(<ScheduleReview request={REQUEST} />);

    const offer = screen.getByTestId("schedule-review-offer");
    expect(
      within(offer).getByText("Review to check the current schedule. Nothing changes here."),
    ).toBeTruthy();
    expect(
      within(offer).queryByText("Review an existing schedule or set up a new one."),
    ).toBeNull();
    expect(
      within(offer).queryByText("Nothing changes until you review and confirm."),
    ).toBeNull();

    const originalRequest = within(offer).getByRole("group", { name: "Original request" });
    expect(within(originalRequest).getByText("Original request")).toBeTruthy();
    expect(within(originalRequest).getByText("Weekly Report")).toBeTruthy();
    expect(
      within(originalRequest).getByText(/Every Monday at 9:00 AM \(America\/Toronto\)/),
    ).toBeTruthy();
    // The offer states the parsed request only; it must not look like a
    // verified or saved schedule status.
    expect(within(originalRequest).queryByText(/Verified|Active|Paused/)).toBeNull();
    expect(within(offer).queryByText(/Verified|Active|Paused/)).toBeNull();
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();
    // The preview must not imply that no schedule exists yet.
    expect(screen.queryByText(/No existing schedule/i)).toBeNull();

    // Let effects/microtasks settle: the offer itself must stay offline.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("uses readable mobile typography and 44px controls in offer and review", async () => {
    mockGet.mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]));
    render(<ScheduleReview request={REQUEST} />);

    const offerHeading = screen.getByRole("heading", { name: "Schedule a workflow" });
    expect(offerHeading.className).toContain("text-lg");
    expect(offerHeading.className).toContain("dark:text-neutral-50");
    const offerHelper = screen.getByText(
      "Review to check the current schedule. Nothing changes here.",
    );
    expect(offerHelper.className).toContain("text-sm");
    expect(offerHelper.className).toContain("dark:text-neutral-300");
    const originalRequestLabel = screen.getByText("Original request");
    expect(originalRequestLabel.className).toContain("text-sm");
    expect(originalRequestLabel.className).toContain("dark:text-neutral-300");
    expect(screen.getByText("Weekly Report").className).toContain("text-base");
    const reviewButton = screen.getByRole("button", { name: /review schedule/i });
    expect(reviewButton.className).toContain("min-h-11");
    expect(reviewButton.className).toContain("text-sm");
    expect(screen.getByText("Review first").className).toContain("text-sm");
    expect(screen.getByText("Review first").className).not.toContain("text-[11px]");

    fireEvent.click(reviewButton);
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    expect(screen.getByRole("heading", { name: "Review schedule" }).className).toContain(
      "text-lg",
    );
    expect(screen.queryByText("Original request")).toBeNull();

    for (const label of ["Workflow", "Weekday", "Time", "Time zone"]) {
      const node = screen.getByText(label);
      expect(node.className).toContain("text-sm");
      expect(node.className).not.toContain("text-xs");
    }
    for (const control of [
      select,
      screen.getByLabelText("Weekday"),
      screen.getByLabelText("Time"),
      screen.getByLabelText("Time zone"),
    ]) {
      expect(control.className).toContain("text-base");
      expect(control.className).toContain("min-h-11");
      expect(control.className).toContain("dark:bg-neutral-950");
    }
    for (const name of [/confirm schedule/i, /cancel/i]) {
      const control = screen.getByRole("button", { name });
      expect(control.className).toContain("min-h-11");
      expect(control.className).toContain("text-sm");
    }
    const note = screen.getByText(/Select an existing workflow manually/i);
    expect(note.className).toContain("text-sm");
    expect(note.className).toContain("dark:text-neutral-300");
  });

  test("loads workflows only after Review, requires explicit selection, and auto-checks after selection", async () => {
    const select = await renderReview();

    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(mockGet).toHaveBeenNthCalledWith(
      1,
      "/api/v1/workflows/workflows",
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();

    // The matching workflow is present in the list but is NOT auto-selected.
    expect(select.value).toBe("");
    expect(within(select).getByRole("option", { name: "Weekly Report" })).toBeTruthy();
    expect(within(select).getByRole("option", { name: "Invoice Chaser" })).toBeTruthy();

    const confirm = screen.getByRole("button", {
      name: /confirm schedule/i,
    }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    // Before selection there is one concise instruction and no empty panels.
    expect(screen.getAllByText(/select .*workflow/i)).toHaveLength(1);
    expect(screen.getByText(/Select an existing workflow manually/i)).toBeTruthy();
    expect(screen.queryByText(/Select a workflow to see its action description/i)).toBeNull();
    expect(screen.queryByText("Action description")).toBeNull();
    expect(screen.queryByText("Choose a workflow to check its schedule.")).toBeNull();
    expect(screen.queryByText("Existing schedule")).toBeNull();
    expect(screen.queryByText(/Select a workflow to check for an existing schedule/i)).toBeNull();
    expect(screen.queryByText(/No existing schedule/i)).toBeNull();
    expect(screen.queryByRole("button", { name: /check for existing schedule|retry check/i })).toBeNull();

    fireEvent.click(confirm);
    expect(mockPost).not.toHaveBeenCalled();

    // No lookup happens before an explicit workflow selection.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(1);

    const pendingLookup = new Promise(() => {});
    mockGet.mockReturnValueOnce(pendingLookup);
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    expect(select.value).toBe(weeklyReport.id);
    expect(screen.getByText(/Select an existing workflow manually/i)).toBeTruthy();
    expect(screen.getByText(weeklyReport.description)).toBeTruthy();
    expect(screen.getByText(/Action description/i)).toBeTruthy();
    expect(screen.getByText("Existing schedule")).toBeTruthy();
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("Weekly Report");
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain(
      "Every Monday at 9:00 AM (America/Toronto)",
    );
    // Revision and workflow id live inside collapsed audit details.
    const auditDetails = screen.getByTestId("schedule-revision").closest("details");
    expect(auditDetails).not.toBeNull();
    expect(auditDetails?.open).toBe(false);
    expect(auditDetails?.className).toContain("group");
    const reviewAuditSummary = within(auditDetails as HTMLElement).getByText("Audit details");
    expect(reviewAuditSummary.tagName).toBe("SUMMARY");
    expect(reviewAuditSummary.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    expect(screen.getByTestId("schedule-revision").textContent).toBe("4");

    // Selection starts the read-only lookup automatically, but Confirm stays
    // disabled until that lookup reports no existing schedule.
    expect(confirm.disabled).toBe(true);
    expect(await screen.findByText(/Checking for an existing schedule/i)).toBeTruthy();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(confirm.disabled).toBe(true);
    expect(screen.queryByText(/No existing schedule/i)).toBeNull();
    expect(screen.queryByRole("button", { name: /retry check/i })).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("lets the user edit weekday, time, and IANA timezone and rejects invalid zones", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    // Wait for the automatic check for the initially selected workflow.
    await waitForConfirmEnabled();

    const weekday = screen.getByLabelText("Weekday") as HTMLSelectElement;
    const time = screen.getByLabelText("Time") as HTMLInputElement;
    const timezone = screen.getByLabelText("Time zone") as HTMLInputElement;
    const confirm = () =>
      screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;

    // A valid timezone has no redundant helper text or description.
    expect(screen.queryByText(/The time is interpreted in this time zone/i)).toBeNull();
    expect(timezone.getAttribute("aria-describedby")).toBeNull();

    fireEvent.change(weekday, { target: { value: "4" } });
    fireEvent.change(time, { target: { value: "16:45" } });

    fireEvent.change(timezone, { target: { value: "Mars/Olympus" } });
    expect(confirm().disabled).toBe(true);
    const timezoneError = screen.getByText(/Enter a valid time zone/i);
    expect(timezoneError).toBeTruthy();
    expect(timezone.getAttribute("aria-describedby")).toBe(timezoneError.id);
    expect(screen.getByText(/Enter a valid time and time zone to check/i)).toBeTruthy();
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("Every Friday");
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("4:45 PM");

    fireEvent.change(timezone, { target: { value: "Europe/London" } });
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain(
      "Every Friday at 4:45 PM (Europe/London)",
    );
    expect(screen.queryByText(/Enter a valid time zone/i)).toBeNull();
    expect(screen.queryByText(/The time is interpreted in this time zone/i)).toBeNull();
    expect(timezone.getAttribute("aria-describedby")).toBeNull();
    expect(confirm().disabled).toBe(true);

    // The edited, valid schedule triggers a debounced refresh of the lookup.
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      `${SCHEDULE_URL}/weekly-match?day_of_week=4&hour=16&minute=45&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    await waitFor(() => expect(confirm().disabled).toBe(false));

    fireEvent.click(confirm());

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
    expect(mockPost).toHaveBeenNthCalledWith(
      1,
      SCHEDULE_URL,
      {
        trigger_type: "cron",
        trigger_config: {
          day_of_week: 4,
          hour: 16,
          minute: 45,
          timezone: "Europe/London",
        },
        expected_revision: "4",
      },
      expect.objectContaining({ retry: false }),
    );

    expect(await screen.findByText("Active")).toBeTruthy();
  });

  test("confirms once, posts the encoded id/cron body, and shows status only after verification", async () => {
    const verify = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockReturnValueOnce(verify.promise);
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    const confirm = await waitForConfirmEnabled();
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(screen.queryByText(/No existing schedule found/i)).toBeTruthy();
    // A successful lookup needs no manual retry and nothing has been written.
    expect(screen.queryByRole("button", { name: /retry check|check for existing schedule/i })).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(confirm);
    fireEvent.click(confirm);

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
    expect(mockPost).toHaveBeenNthCalledWith(
      1,
      SCHEDULE_URL,
      {
        trigger_type: "cron",
        trigger_config: {
          day_of_week: 0,
          hour: 9,
          minute: 0,
          timezone: "America/Toronto",
        },
        expected_revision: "4",
      },
      expect.objectContaining({ retry: false }),
    );

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );

    const jobIdNode = await screen.findByTestId("schedule-job-id");
    expect(jobIdNode.textContent).toBe("job/42 1");
    const auditDetails = jobIdNode.closest("details");
    expect(auditDetails).not.toBeNull();
    expect(auditDetails?.open).toBe(false);
    expect(within(auditDetails as HTMLElement).getByText("Audit details")).toBeTruthy();
    // The POST succeeded, but the verification GET is still pending: no state
    // may be guessed in the meantime.
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule/i })).toBeNull();
    expect(screen.getByText(/Verifying status/i)).toBeTruthy();

    verify.resolve(wrap(activeJob));

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.getByText(/Next run:/)).toBeTruthy();
    expect(document.querySelector("time")?.getAttribute("dateTime")).toBe(
      activeJob.next_run_time,
    );
    expect(screen.getByRole("button", { name: /pause schedule/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /check status/i })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("does not retry a schedule write with an uncertain outcome and never invents a status", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }));
    mockPost.mockRejectedValueOnce(new Error("Network Error"));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText(/outcome is unknown/i)).toBeTruthy();
    expect(screen.getByText(/No automatic retry was made/i)).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockGet).toHaveBeenCalledTimes(2); // workflow list + existing-schedule lookup
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /pause|resume/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /check status/i })).toBeNull();

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("treats a success response without a job_id as unconfirmed and does not retry", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }));
    mockPost.mockResolvedValueOnce(wrap({ success: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(
      await screen.findByText(/did not confirm that the schedule was created/i),
    ).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /check status/i })).toBeNull();
  });

  test("after a verification failure, shows no status and rechecks only on explicit request", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockRejectedValueOnce(new Error("verify unavailable"))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    const check = await screen.findByRole("button", { name: /check status/i });
    expect(screen.getByText(/could not be confirmed/i)).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule/i })).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).toHaveBeenCalledTimes(1);

    // No automatic re-verification loop.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(3);

    fireEvent.click(check);
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("pauses and resumes only after each write is verified, without showing a guessed state", async () => {
    const pause = deferred<{ data: unknown }>();
    const pauseVerify = deferred<{ data: unknown }>();

    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockReturnValueOnce(pauseVerify.promise)
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockReturnValueOnce(pause.promise)
      .mockResolvedValueOnce(wrap({ success: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();

    const pauseButton = screen.getByRole("button", { name: /pause schedule/i });
    fireEvent.click(pauseButton);
    fireEvent.click(pauseButton);

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
    expect(mockPost).toHaveBeenNthCalledWith(
      2,
      `${JOB_BASE}/pause`,
      undefined,
      expect.objectContaining({ retry: false }),
    );
    // While the pause write is pending, the previously verified state is gone.
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /resume schedule/i })).toBeNull();
    expect(screen.getByText(/Sending pause request/i)).toBeTruthy();

    pause.resolve(wrap({ success: true }));

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );
    // The pause POST returned, but its verification GET is still pending.
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.getByText(/Verifying status/i)).toBeTruthy();

    pauseVerify.resolve(wrap(pausedJob));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.getByRole("button", { name: /resume schedule/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /check status/i })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /resume schedule/i }));
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(3));
    expect(mockPost).toHaveBeenNthCalledWith(
      3,
      `${JOB_BASE}/resume`,
      undefined,
      expect.objectContaining({ retry: false }),
    );

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(5);
    expect(mockPost).toHaveBeenCalledTimes(3);
  });

  test("after an accepted pause write, a failed verification is not retried and shows no state", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockRejectedValueOnce(new Error("verify unavailable"))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap({ success: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));

    expect(
      await screen.findByText(/pause request was sent, but its status could not be confirmed/i),
    ).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(4);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(4);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(5);
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: /resume schedule/i })).toBeTruthy();
  });

  test("a failed pause request is not retried and only a read-only status check remains", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockRejectedValueOnce(new Error("timeout"));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));

    expect(await screen.findByText(/pause request failed or its outcome is unknown/i)).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(3); // pause failure does not trigger verification
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).toHaveBeenCalledTimes(2);
  });

  test("handles workflow-list errors with a manual read retry and handles an empty list", async () => {
    mockGet
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(wrap([weeklyReport]));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText(/Could not load workflows: offline/i)).toBeTruthy();
    expect(screen.queryByLabelText("Workflow")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByLabelText("Workflow")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockPost).not.toHaveBeenCalled();

    cleanup();
    jest.resetAllMocks();
    mockGet.mockResolvedValueOnce(wrap([]));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    expect(await screen.findByText(/No workflows found/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(screen.queryByLabelText("Workflow")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("opens an existing paused schedule after reopen and never posts a duplicate", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap(pausedJob));

    render(<ScheduleReview request={REQUEST} />);
    expect(mockGet).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    // Selection alone runs the read-only lookup and opens the existing job.
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.getByRole("button", { name: /resume schedule/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /check status/i })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );

    const jobIdNode = screen.getByTestId("schedule-job-id");
    expect(jobIdNode.textContent).toBe(pausedJob.job_id);
    const auditDetails = jobIdNode.closest("details");
    expect(auditDetails).not.toBeNull();
    expect(auditDetails?.open).toBe(false);
  });

  test("never posts a duplicate when the lookup finds an existing active schedule", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(3);
  });

  test("changes workflow after an existing match while preserving timing edits and never writing", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap({ job_id: null }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;

    fireEvent.change(screen.getByLabelText("Weekday"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Time"), { target: { value: "11:45" } });
    fireEvent.change(screen.getByLabelText("Time zone"), {
      target: { value: "Europe/London" },
    });
    expect(mockGet).toHaveBeenCalledTimes(1);

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);

    fireEvent.click(screen.getByRole("button", { name: /change workflow/i }));

    expect(screen.getByTestId("schedule-review-form")).toBeTruthy();
    const nextSelect = screen.getByLabelText("Workflow") as HTMLSelectElement;
    expect(nextSelect.value).toBe("");
    expect((screen.getByLabelText("Weekday") as HTMLSelectElement).value).toBe("2");
    expect((screen.getByLabelText("Time") as HTMLInputElement).value).toBe("11:45");
    expect((screen.getByLabelText("Time zone") as HTMLInputElement).value).toBe(
      "Europe/London",
    );
    expect(screen.queryByTestId("schedule-review-status")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(screen.queryByText("Active")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
    expect(mockGet).toHaveBeenCalledTimes(3);

    // Returning to review must not automatically re-check or recreate anything.
    await new Promise((resolve) => setTimeout(resolve, 350));
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.change(nextSelect, { target: { value: invoiceChaser.id } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      `/api/v1/workflows/workflows/${invoiceChaser.id}/schedule/weekly-match?day_of_week=2&hour=11&minute=45&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    await waitForConfirmEnabled();
    expect(mockPost).not.toHaveBeenCalled();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
  });

  test("ignores a stale status reply after changing workflow from an existing match", async () => {
    const staleStatus = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockReturnValueOnce(staleStatus.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(screen.getByText(/Verifying status with the scheduler/i)).toBeTruthy();

    const change = screen.getByRole("button", {
      name: /change workflow/i,
    }) as HTMLButtonElement;
    expect(change.disabled).toBe(false);
    fireEvent.click(change);

    expect(screen.getByTestId("schedule-review-form")).toBeTruthy();
    expect(screen.queryByTestId("schedule-review-status")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();

    staleStatus.resolve(wrap(activeJob));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.getByTestId("schedule-review-form")).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("ignores a stale history reply after changing workflow and clearing the job", async () => {
    const oldHistory = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap(pausedJob))
      .mockReturnValueOnce(oldHistory.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Paused")).toBeTruthy();

    const audit = screen.getByTestId("schedule-audit-details") as HTMLDetailsElement;
    fireEvent.click(within(audit).getByText("Audit details"));
    await waitFor(() => expect(audit.open).toBe(true));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(screen.getByText("Loading job history…")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /change workflow/i }));
    expect(screen.getByTestId("schedule-review-form")).toBeTruthy();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(screen.queryByText("Loading job history…")).toBeNull();

    oldHistory.resolve(
      wrap({
        events: [
          { action: "created", actor_id: "stale-actor", at: "2027-01-04T14:00:00.000Z" },
        ],
        truncated: false,
      }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByText("stale-actor")).toBeNull();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("does not allow changing workflow while a pause mutation is pending", async () => {
    const pause = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost.mockReturnValueOnce(pause.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Active")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));

    const change = screen.getByRole("button", {
      name: /change workflow/i,
    }) as HTMLButtonElement;
    expect(change.disabled).toBe(true);
    fireEvent.click(change);
    expect(screen.queryByTestId("schedule-review-form")).toBeNull();
    expect(screen.getByTestId("schedule-review-status")).toBeTruthy();

    pause.resolve(wrap({ success: true }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect((screen.getByRole("button", { name: /change workflow/i }) as HTMLButtonElement).disabled).toBe(
      false,
    );
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("resets the existing-schedule check whenever workflow, weekday, time, or timezone changes", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ job_id: null }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    const confirm = () =>
      screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    expect(confirm().disabled).toBe(false);
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );

    // Editing invalidates the previous result immediately; the replacement
    // lookup runs only after the debounce interval.
    fireEvent.change(screen.getByLabelText("Weekday"), { target: { value: "2" } });
    expect(confirm().disabled).toBe(true);
    expect(screen.queryByText(/No existing schedule found/i)).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      `${SCHEDULE_URL}/weekly-match?day_of_week=2&hour=9&minute=0&timezone=America%2FToronto`,
      expect.objectContaining({ retry: false }),
    );
    await waitFor(() => expect(confirm().disabled).toBe(false));

    fireEvent.change(screen.getByLabelText("Time"), { target: { value: "10:30" } });
    expect(confirm().disabled).toBe(true);
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      `${SCHEDULE_URL}/weekly-match?day_of_week=2&hour=10&minute=30&timezone=America%2FToronto`,
      expect.objectContaining({ retry: false }),
    );
    await waitFor(() => expect(confirm().disabled).toBe(false));

    fireEvent.change(screen.getByLabelText("Time zone"), {
      target: { value: "Europe/London" },
    });
    expect(confirm().disabled).toBe(true);
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      `${SCHEDULE_URL}/weekly-match?day_of_week=2&hour=10&minute=30&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    await waitFor(() => expect(confirm().disabled).toBe(false));

    // Changing the workflow starts a fresh automatic lookup and keeps Confirm
    // disabled until that lookup reports no existing schedule.
    mockGet.mockReturnValueOnce(new Promise(() => {}));
    fireEvent.change(select, { target: { value: invoiceChaser.id } });
    expect(confirm().disabled).toBe(true);
    expect(screen.queryByText(/No existing schedule found/i)).toBeNull();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(6));
    expect(mockGet).toHaveBeenNthCalledWith(
      6,
      `/api/v1/workflows/workflows/${invoiceChaser.id}/schedule/weekly-match?day_of_week=2&hour=10&minute=30&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    expect(confirm().disabled).toBe(true);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("rechecks after a valid edit that leaves the canonical lookup key unchanged", async () => {
    const select = await renderReview();
    mockGet.mockResolvedValue(wrap({ job_id: null }));

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockPost).not.toHaveBeenCalled();

    const timezone = screen.getByLabelText("Time zone") as HTMLInputElement;
    const confirm = screen.getByRole("button", {
      name: /confirm schedule/i,
    }) as HTMLButtonElement;

    // Trailing whitespace normalizes to the same lookup key, but the edit must
    // still invalidate the old result and schedule a debounced recheck.
    fireEvent.change(timezone, { target: { value: "America/Toronto " } });
    expect(timezone.value).toBe("America/Toronto ");
    expect(confirm.disabled).toBe(true);
    expect(screen.queryByText(/No existing schedule found/i)).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(2);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );

    await waitFor(() => expect(confirm.disabled).toBe(false));
    expect(screen.getByText(/No existing schedule found/i)).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("ignores stale lookup responses after the request changes", async () => {
    const staleLookup = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockReturnValueOnce(staleLookup.promise);

    const { rerender } = render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));

    rerender(
      <ScheduleReview request="Schedule Invoice Chaser every Tuesday at 10 AM Toronto time." />,
    );
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();

    staleLookup.resolve(wrap({ job_id: activeJob.job_id }));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(mockPost).not.toHaveBeenCalled();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();
  });

  test("fails closed when the existing-schedule lookup errors or returns a malformed payload", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockRejectedValueOnce(new Error("lookup offline"))
      .mockResolvedValueOnce(wrap({ job_id: 42 }))
      .mockResolvedValueOnce(wrap({}));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    const confirm = () =>
      screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;
    const retry = () =>
      screen.getByRole("button", { name: /retry check/i }) as HTMLButtonElement;

    // The automatic lookup fails closed; only a manual retry remains.
    expect(
      await screen.findByText(/Could not check for an existing schedule \(lookup offline\)/i),
    ).toBeTruthy();
    expect(confirm().disabled).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockPost).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /check for existing schedule/i })).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();

    // No automatic retry loop after a failure.
    await new Promise((resolve) => setTimeout(resolve, 350));
    expect(mockGet).toHaveBeenCalledTimes(2);

    fireEvent.click(retry());
    expect(await screen.findByText(/reply could not be read/i)).toBeTruthy();
    expect(confirm().disabled).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(retry());
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    await waitFor(() => expect(retry().disabled).toBe(false));
    expect(await screen.findByText(/reply could not be read/i)).toBeTruthy();
    expect(confirm().disabled).toBe(true);
    expect(mockPost).not.toHaveBeenCalled();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
  });

  test("blocks scheduling when the workflow revision is missing", async () => {
    const noRevision = {
      id: "wf_no_rev",
      name: "No Revision",
      description: "Needs a fresh review.",
    };
    mockGet
      .mockResolvedValueOnce(wrap([noRevision]))
      .mockResolvedValueOnce(wrap({ job_id: null }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: noRevision.id } });

    expect(screen.getByText(/version could not be checked/i)).toBeTruthy();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/No existing schedule found/i)).toBeTruthy();

    const confirm = screen.getByRole("button", {
      name: /confirm schedule/i,
    }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(confirm);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("debounces edits and ignores stale in-flight lookup results", async () => {
    const staleLookup = deferred<{ data: unknown }>();
    const freshLookup = deferred<{ data: unknown }>();

    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockReturnValueOnce(staleLookup.promise)
      .mockReturnValueOnce(freshLookup.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    const confirm = () =>
      screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    // Selection starts the lookup immediately.
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );

    // Edit the weekday: the in-flight Monday lookup becomes stale and the
    // replacement request waits for the debounce interval.
    fireEvent.change(screen.getByLabelText("Weekday"), { target: { value: "2" } });
    expect(confirm().disabled).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/No existing schedule found/i)).toBeNull();

    // The stale response arrives before the replacement lookup is sent. It
    // must not enable Confirm or surface any result.
    staleLookup.resolve(wrap({ job_id: null }));
    await Promise.resolve();
    await Promise.resolve();
    expect(confirm().disabled).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/No existing schedule found/i)).toBeNull();

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      `${SCHEDULE_URL}/weekly-match?day_of_week=2&hour=9&minute=0&timezone=America%2FToronto`,
      expect.objectContaining({ retry: false }),
    );
    expect(confirm().disabled).toBe(true);

    freshLookup.resolve(wrap({ job_id: null }));
    await waitForConfirmEnabled();
    expect(screen.getByText(/No existing schedule found/i)).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("ignores a stale existing-schedule hit and never opens or posts it", async () => {
    const staleLookup = deferred<{ data: unknown }>();
    const freshLookup = deferred<{ data: unknown }>();

    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockReturnValueOnce(staleLookup.promise)
      .mockReturnValueOnce(freshLookup.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));

    fireEvent.change(screen.getByLabelText("Weekday"), { target: { value: "2" } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));

    // The superseded Monday lookup reports an existing job; it belongs to the
    // old inputs, so it must not open status, verify it, or post anything.
    staleLookup.resolve(wrap({ job_id: activeJob.job_id }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(screen.getByRole("button", { name: /confirm schedule/i })).toBeTruthy();

    freshLookup.resolve(wrap({ job_id: null }));
    await waitForConfirmEnabled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("is StrictMode safe: one lookup after selection and one POST after confirmation", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(
      <StrictMode>
        <ScheduleReview request={REQUEST} />
      </StrictMode>,
    );
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    const confirm = await waitForConfirmEnabled();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(confirm);
    fireEvent.click(confirm);
    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);
  });

  test("returns to workflow review after HTTP 409 and rechecks with the refreshed revision", async () => {
    const conflict = Object.assign(new Error("conflict"), {
      response: { status: 409, data: { detail: "Revision conflict" } },
    });
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap([{ ...weeklyReport, revision: 5 }]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText(/changed while you were reviewing it/i)).toBeTruthy();
    expect(mockPost).toHaveBeenNthCalledWith(
      1,
      SCHEDULE_URL,
      expect.objectContaining({ expected_revision: "4" }),
      expect.objectContaining({ retry: false }),
    );

    const refreshedSelect = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    expect(refreshedSelect.value).toBe("");
    expect(
      (screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).toHaveBeenCalledTimes(1);

    fireEvent.change(refreshedSelect, { target: { value: weeklyReport.id } });
    expect(screen.getByTestId("schedule-revision").textContent).toBe("5");
    expect(
      (screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement).disabled,
    ).toBe(true);

    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockPost).toHaveBeenNthCalledWith(
      2,
      SCHEDULE_URL,
      expect.objectContaining({ expected_revision: "5" }),
      expect.objectContaining({ retry: false }),
    );
  });
});

describe("ScheduleReview audit history", () => {
  const HISTORY_URL = `${JOB_BASE}/history`;

  async function openExistingPausedJob(): Promise<HTMLDetailsElement> {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap(pausedJob));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Paused")).toBeTruthy();

    const details = screen.getByTestId("schedule-job-id").closest("details") as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    return details;
  }

  async function setAuditDetailsOpen(
    details: HTMLDetailsElement,
    open: boolean,
  ): Promise<void> {
    if (details.open !== open) {
      fireEvent.click(within(details).getByText("Audit details"));
    }
    await waitFor(() => expect(details.open).toBe(open));
  }

  test("marks the Audit details summary as expandable with a theme-aware chevron", async () => {
    const details = await openExistingPausedJob();
    expect(details.className).toContain("group");
    const summary = within(details).getByText("Audit details");
    expect(summary.tagName).toBe("SUMMARY");
    expect(summary.className).toContain("min-h-11");
    expect(summary.className).toContain("text-sm");
    expect(summary.className).toContain("list-none");
    expect(summary.className).toContain("dark:text-neutral-200");
    const chevron = summary.querySelector('svg[aria-hidden="true"]');
    expect(chevron).not.toBeNull();
    expect(chevron?.getAttribute("aria-hidden")).toBe("true");
    expect(chevron?.getAttribute("class")).toContain("text-neutral-600");
    expect(chevron?.getAttribute("class")).toContain("dark:text-neutral-300");
    expect(chevron?.getAttribute("class")).toContain("group-open:rotate-180");
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("keeps IDs collapsed and loads history only after an explicit open", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockResolvedValueOnce(
      wrap({
        events: [
          { action: "resumed", actor_id: "ops-user", at: "2027-01-05T15:30:00.000Z" },
          { action: "paused", actor_id: "ops-user", at: "2027-01-05T15:00:00.000Z" },
          { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
        ],
        truncated: false,
      }),
    );

    // Collapsed: IDs stay inside the closed expander and no history GET runs.
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(pausedJob.job_id);
    expect(within(details).getByText(weeklyReport.id)).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(HISTORY_URL);
    expect(screen.queryByText("Loading job history…")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();

    await setAuditDetailsOpen(details, true);

    const list = await screen.findByRole("list", { name: "Job history events" });
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();

    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items.map((item) => item.getAttribute("data-action"))).toEqual([
      "resumed",
      "paused",
      "created",
    ]);
    expect(within(items[0]).getByText("Resumed")).toBeTruthy();
    expect(within(items[0]).getByText("ops-user")).toBeTruthy();
    expect(within(items[1]).getByText("Paused")).toBeTruthy();
    expect(within(items[2]).getByText("Created")).toBeTruthy();
    expect(within(items[2]).getByText("creator-1")).toBeTruthy();

    const times = Array.from(list.querySelectorAll("time"));
    expect(times.map((time) => time.getAttribute("dateTime"))).toEqual([
      "2027-01-05T15:30:00.000Z",
      "2027-01-05T15:00:00.000Z",
      "2027-01-04T14:00:00.000Z",
    ]);
    expect(times[0].getAttribute("title")).toBe("2027-01-05T15:30:00.000Z");
    expect(times[0].textContent).toContain("Jan 5, 2027");
    expect(times[0].textContent).toMatch(/EST|GMT-5/);
    expect(screen.queryByTestId("schedule-history-truncated")).toBeNull();
  });

  test("shows an honest empty history without inventing events", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockResolvedValueOnce(wrap({ events: [], truncated: false }));

    await setAuditDetailsOpen(details, true);

    expect(await screen.findByText("No history events recorded.")).toBeTruthy();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(screen.queryByTestId("schedule-history-truncated")).toBeNull();
    expect(within(screen.getByTestId("schedule-history")).queryByRole("list")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("shows the truncated indicator alongside the returned events", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockResolvedValueOnce(
      wrap({
        events: [
          {
            action: "created",
            actor_id: "system",
            at: "2027-01-04T14:00:00+00:00",
          },
        ],
        truncated: true,
      }),
    );

    await setAuditDetailsOpen(details, true);

    const note = await screen.findByTestId("schedule-history-truncated");
    expect(note.textContent).toMatch(/truncated/i);
    expect(note.getAttribute("role")).toBe("note");
    const items = screen.getAllByTestId("schedule-history-event");
    expect(items).toHaveLength(1);
    expect(within(items[0]).getByText("Created")).toBeTruthy();
    expect(within(items[0]).getByText("system")).toBeTruthy();
    expect(items[0].querySelector("time")?.getAttribute("dateTime")).toBe(
      "2027-01-04T14:00:00+00:00",
    );
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("shows an honest failure when history cannot be loaded or read, without events", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockRejectedValueOnce(new Error("history offline"));

    await setAuditDetailsOpen(details, true);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/Could not load job history \(history offline\)/i);
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(within(screen.getByTestId("schedule-history")).queryByRole("list")).toBeNull();

    // Closing clears the failure; reopening retries the read (never a write).
    await setAuditDetailsOpen(details, false);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());

    mockGet.mockResolvedValueOnce(
      wrap({
        events: [
          { action: "deleted", actor_id: "mallory", at: "2027-01-04T14:00:00.000Z" },
        ],
        truncated: false,
      }),
    );
    await setAuditDetailsOpen(details, true);

    expect(
      await screen.findByText(/Could not load job history: the reply could not be read/i),
    ).toBeTruthy();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(within(screen.getByTestId("schedule-history")).queryByText(/mallory|deleted/i)).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("discards stale history responses after closing and reopening the audit details", async () => {
    const details = await openExistingPausedJob();
    const firstHistory = deferred<{ data: unknown }>();
    const secondHistory = deferred<{ data: unknown }>();
    mockGet.mockReturnValueOnce(firstHistory.promise).mockReturnValueOnce(secondHistory.promise);

    await setAuditDetailsOpen(details, true);
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );

    await setAuditDetailsOpen(details, false);
    await waitFor(() => expect(screen.queryByText("Loading job history…")).toBeNull());
    await setAuditDetailsOpen(details, true);
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );

    // The first request was superseded by close/reopen; its late reply must
    // not replace the newer pending read or surface events.
    firstHistory.resolve(
      wrap({
        events: [
          { action: "created", actor_id: "stale-actor", at: "2027-01-01T10:00:00.000Z" },
        ],
        truncated: false,
      }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText("stale-actor")).toBeNull();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(screen.getByText("Loading job history…")).toBeTruthy();

    secondHistory.resolve(
      wrap({
        events: [
          { action: "resumed", actor_id: "fresh-actor", at: "2027-01-05T15:30:00.000Z" },
        ],
        truncated: false,
      }),
    );
    expect(await screen.findByText("fresh-actor")).toBeTruthy();
    expect(screen.queryByText("stale-actor")).toBeNull();
    const items = screen.getAllByTestId("schedule-history-event");
    expect(items).toHaveLength(1);
    expect(within(items[0]).getByText("Resumed")).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("refreshes history after a resume change while open, and never writes from history", async () => {
    const details = await openExistingPausedJob();
    mockGet
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      )
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "resumed", actor_id: "operator-9", at: "2027-01-05T15:30:00.000Z" },
            { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      );
    mockPost.mockResolvedValueOnce(wrap({ success: true }));

    await setAuditDetailsOpen(details, true);
    expect(await screen.findByText("creator-1")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);

    fireEvent.click(screen.getByRole("button", { name: /resume schedule/i }));

    expect(await screen.findByText("operator-9")).toBeTruthy();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(6));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      6,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost).toHaveBeenCalledWith(
      `${JOB_BASE}/resume`,
      undefined,
      expect.objectContaining({ retry: false }),
    );
    expect(screen.getByTestId("schedule-state").textContent).toBe("Active");
    expect(details.open).toBe(true);
    const items = screen.getAllByTestId("schedule-history-event");
    expect(items.map((item) => item.getAttribute("data-action"))).toEqual(["resumed", "created"]);
  });

  test("refreshes history after Check status when open without any write", async () => {
    const details = await openExistingPausedJob();
    mockGet
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      )
      .mockResolvedValueOnce(wrap(pausedJob))
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "paused", actor_id: "operator-2", at: "2027-01-05T15:00:00.000Z" },
            { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      );

    await setAuditDetailsOpen(details, true);
    expect(await screen.findByText("creator-1")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));

    expect(await screen.findByText("operator-2")).toBeTruthy();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(6));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      6,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();
    const items = screen.getAllByTestId("schedule-history-event");
    expect(items.map((item) => item.getAttribute("data-action"))).toEqual(["paused", "created"]);
  });

  test("does not fetch history while collapsed, even after a schedule change", async () => {
    const details = await openExistingPausedJob();
    mockGet
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "created", actor_id: "should-not-load", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      );
    mockPost.mockResolvedValueOnce(wrap({ success: true }));

    fireEvent.click(screen.getByRole("button", { name: /resume schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(4); // workflows, lookup, status, resume verification
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(HISTORY_URL);
    expect(details.open).toBe(false);
    expect(screen.queryByText("should-not-load")).toBeNull();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
  });

  test("is StrictMode safe: opening the audit details fetches history once", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap(pausedJob))
      .mockResolvedValueOnce(
        wrap({
          events: [
            { action: "created", actor_id: "creator-1", at: "2027-01-04T14:00:00.000Z" },
          ],
          truncated: false,
        }),
      );

    render(
      <StrictMode>
        <ScheduleReview request={REQUEST} />
      </StrictMode>,
    );
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Paused")).toBeTruthy();

    const details = screen.getByTestId("schedule-job-id").closest("details") as HTMLDetailsElement;
    await setAuditDetailsOpen(details, true);

    expect(await screen.findByText("creator-1")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      HISTORY_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("warns when a successful schedule POST reports history_unavailable, keeps it across Check status, and never retries", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(
      wrap({ success: true, job_id: activeJob.job_id, history_unavailable: true }),
    );

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    const warning = await screen.findByTestId("schedule-history-warning");
    expect(warning.textContent).toMatch(/history may be incomplete/i);
    expect(warning.textContent).not.toMatch(/failed|failure|not created|unknown/i);
    expect(warning.getAttribute("role")).toBe("status");
    const details = screen
      .getByTestId("schedule-job-id")
      .closest("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.contains(warning)).toBe(false);
    expect(mockPost).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(screen.getByTestId("schedule-history-warning")).toBeTruthy();
    expect(screen.getByTestId("schedule-history-warning").textContent).toMatch(
      /history may be incomplete/i,
    );
    expect(screen.getByText("Active")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("warns when a successful pause POST reports history_unavailable and keeps it across status refresh", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(pausedJob))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap({ success: true, history_unavailable: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    const warning = await screen.findByTestId("schedule-history-warning");
    expect(warning.textContent).toMatch(/history may be incomplete/i);
    expect(warning.textContent).not.toMatch(/failed|failure|not accepted|unknown/i);
    const details = screen
      .getByTestId("schedule-job-id")
      .closest("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.contains(warning)).toBe(false);
    expect(mockPost).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(screen.getByTestId("schedule-history-warning")).toBeTruthy();
    expect(screen.getByText("Paused")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(2);
  });

  test("warns when a successful resume POST reports history_unavailable and keeps it across status refresh", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockResolvedValueOnce(wrap(activeJob)).mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, history_unavailable: true }));

    fireEvent.click(screen.getByRole("button", { name: /resume schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();
    const warning = await screen.findByTestId("schedule-history-warning");
    expect(warning.textContent).toMatch(/history may be incomplete/i);
    expect(warning.textContent).not.toMatch(/failed|failure|not accepted|unknown/i);
    expect(details.open).toBe(false);
    expect(details.contains(warning)).toBe(false);
    expect(mockPost).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(screen.getByTestId("schedule-history-warning")).toBeTruthy();
    expect(screen.getByText("Active")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("shows a recovered history warning for an existing paused job from status GET without a write", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap({ ...pausedJob, history_unavailable: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    expect(await screen.findByText("Paused")).toBeTruthy();
    const warning = await screen.findByTestId("schedule-history-warning");
    expect(warning.textContent).toMatch(/history may be incomplete/i);
    expect(warning.textContent).not.toMatch(/succeeded|schedule change/i);
    expect(warning.getAttribute("role")).toBe("status");
    // The warning stays readable on small screens and in dark mode.
    expect(warning.className).toContain("text-sm");
    expect(warning.className).not.toContain("text-xs");
    expect(warning.className).toMatch(/dark:/);
    const details = screen
      .getByTestId("schedule-job-id")
      .closest("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.contains(warning)).toBe(false);
    expect(mockPost).not.toHaveBeenCalled();
    expect(mockGet).toHaveBeenCalledTimes(3);

    // It persists across a status refresh even when that reply omits the flag.
    mockGet.mockResolvedValueOnce(wrap(pausedJob));
    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /check status/i }).textContent).toBe(
        "Check status",
      ),
    );
    expect(screen.getByText("Paused")).toBeTruthy();
    expect(screen.getByTestId("schedule-history-warning")).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("ignores a stale status response that reports history_unavailable after the request changes", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: pausedJob.job_id }))
      .mockResolvedValueOnce(wrap(pausedJob));

    const { rerender } = render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();

    const staleStatus = deferred<{ data: unknown }>();
    mockGet.mockReturnValueOnce(staleStatus.promise);
    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));

    rerender(
      <ScheduleReview request="Schedule Invoice Chaser every Tuesday at 10 AM Toronto time." />,
    );
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();

    staleStatus.resolve(wrap({ ...pausedJob, history_unavailable: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("clears the history warning when the request changes and never leaks it to another job", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(
      wrap({ success: true, job_id: activeJob.job_id, history_unavailable: true }),
    );

    const { rerender } = render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(await screen.findByTestId("schedule-history-warning")).toBeTruthy();

    const nextJob = {
      workflow_id: invoiceChaser.id,
      job_id: "job_2",
      state: "active" as const,
      next_run_time: "2027-01-05T15:00:00.000Z",
    };
    mockGet
      .mockResolvedValueOnce(wrap([invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(nextJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: nextJob.job_id }));

    rerender(
      <ScheduleReview request="Schedule Invoice Chaser every Tuesday at 10 AM Toronto time." />,
    );
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const nextSelect = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(nextSelect, { target: { value: invoiceChaser.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(nextJob.job_id);
    expect(mockPost).toHaveBeenCalledTimes(2);
  });

  test("shows seconds in history timestamps to distinguish rapid changes", async () => {
    const details = await openExistingPausedJob();
    mockGet.mockResolvedValueOnce(
      wrap({
        events: [
          { action: "resumed", actor_id: "ops-user", at: "2027-01-05T15:30:02.000Z" },
          { action: "paused", actor_id: "ops-user", at: "2027-01-05T15:30:01.000Z" },
        ],
        truncated: false,
      }),
    );

    await setAuditDetailsOpen(details, true);

    const items = await screen.findAllByTestId("schedule-history-event");
    const times = items.map((item) => item.querySelector("time")?.textContent ?? "");
    expect(times[0]).toMatch(/:30:02/);
    expect(times[1]).toMatch(/:30:01/);
    expect(times[0]).not.toBe(times[1]);
  });

  test("shows history before secondary technical IDs and bounds long history lists", async () => {
    const details = await openExistingPausedJob();
    const events = Array.from({ length: 20 }, (_, index) => ({
      action: index % 2 === 0 ? "paused" : "resumed",
      actor_id: `operator-${index}`,
      at: new Date(Date.UTC(2027, 0, 5, 15, 30, 0) - index * 60000).toISOString(),
    }));
    mockGet.mockResolvedValueOnce(wrap({ events, truncated: false }));

    await setAuditDetailsOpen(details, true);

    const list = await screen.findByRole("list", { name: "Job history events" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(20);
    expect(list.className).toContain("max-h-64");
    expect(list.className).toContain("overflow-y-auto");

    const history = screen.getByTestId("schedule-history");
    const technicalIds = screen.getByTestId("schedule-technical-ids");
    const jobIdNode = screen.getByTestId("schedule-job-id");
    expect(
      history.compareDocumentPosition(technicalIds) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(technicalIds.contains(jobIdNode)).toBe(true);
    expect(within(technicalIds).getByText(pausedJob.job_id)).toBeTruthy();
    expect(within(technicalIds).getByText(weeklyReport.id)).toBeTruthy();
    expect(technicalIds.className).toContain("text-sm");
    expect(technicalIds.className).toContain("text-neutral-600");
    expect(technicalIds.className).toContain("dark:text-neutral-300");
    expect(jobIdNode.className).not.toContain("text-neutral-950");

    const eventItems = screen.getAllByTestId("schedule-history-event");
    expect(eventItems[0].className).toContain("text-sm");
    expect(eventItems[0].className).not.toContain("text-xs");
  });
});

describe("ScheduleReview existing schedules list", () => {
  const LIST_URL = `${SCHEDULE_URL}/weekly-list`;
  const fridayLondon = {
    job_id: "job/list 1",
    day_of_week: 4,
    hour: 16,
    minute: 30,
    timezone: "Europe/London",
  };
  const mondayToronto = {
    job_id: "job/list 2",
    day_of_week: 0,
    hour: 9,
    minute: 0,
    timezone: "America/Toronto",
  };

  async function openList(): Promise<HTMLDetailsElement> {
    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    fireEvent.click(within(details).getByText("Find existing schedules"));
    await waitFor(() => expect(details.open).toBe(true));
    return details;
  }

  test("offers a closed on-demand disclosure and never auto-selects a listed schedule", async () => {
    const listRequest = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockReturnValueOnce(listRequest.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    expect(screen.queryByText("Find existing schedules")).toBeNull();

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    expect(mockGet).toHaveBeenCalledTimes(2);

    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(within(details).getByText("Find existing schedules")).toBeTruthy();
    // Opening is the only trigger for the list GET.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockPost).not.toHaveBeenCalled();

    await openList();
    expect(await screen.findByText("Loading existing schedules…")).toBeTruthy();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      LIST_URL,
      expect.objectContaining({ retry: false }),
    );

    listRequest.resolve(wrap({ schedules: [fridayLondon, mondayToronto], truncated: true }));
    const list = await screen.findByRole("list", { name: "Existing weekly schedules" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[0]).getByText(/Every Friday at 4:30 PM \(Europe\/London\)/)).toBeTruthy();
    expect(within(items[0]).getByText("job/list 1")).toBeTruthy();
    expect(within(items[1]).getByText(/Every Monday at 9:00 AM \(America\/Toronto\)/)).toBeTruthy();
    expect(screen.getByTestId("schedule-weekly-list-truncated").textContent).toMatch(/truncated/i);

    // Loading a list never chooses an item or changes the current fields.
    expect((screen.getByLabelText("Weekday") as HTMLSelectElement).value).toBe("0");
    expect((screen.getByLabelText("Time") as HTMLInputElement).value).toBe("09:00");
    expect((screen.getByLabelText("Time zone") as HTMLInputElement).value).toBe(
      "America/Toronto",
    );
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("choosing a schedule restores its fields and runs the exact weekly-match check", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ schedules: [fridayLondon], truncated: false }))
      .mockResolvedValueOnce(wrap({ job_id: null }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    const details = await openList();
    const option = await screen.findByRole("button", {
      name: /Every Friday at 4:30 PM \(Europe\/London\)/,
    });
    fireEvent.click(option);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      `${SCHEDULE_URL}/weekly-match?day_of_week=4&hour=16&minute=30&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    expect(details.open).toBe(true);
    expect((screen.getByLabelText("Weekday") as HTMLSelectElement).value).toBe("4");
    expect((screen.getByLabelText("Time") as HTMLInputElement).value).toBe("16:30");
    expect((screen.getByLabelText("Time zone") as HTMLInputElement).value).toBe("Europe/London");
    await waitForConfirmEnabled();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(
      `${SCHEDULE_URL}/job%2Flist%201`,
    );
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("choosing a schedule that matches the current fields still rechecks the exact match", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ schedules: [mondayToronto], truncated: false }))
      .mockResolvedValueOnce(wrap({ job_id: null }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    expect(mockGet).toHaveBeenCalledTimes(2);

    await openList();
    const option = await screen.findByRole("button", {
      name: /Every Monday at 9:00 AM \(America\/Toronto\)/,
    });
    fireEvent.click(option);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      LOOKUP_URL,
      expect.objectContaining({ retry: false }),
    );
    await waitForConfirmEnabled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("choosing a listed schedule only verifies the weekly-match result and never writes", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap({ schedules: [fridayLondon], truncated: false }))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    await openList();
    fireEvent.click(
      await screen.findByRole("button", {
        name: /Every Friday at 4:30 PM \(Europe\/London\)/,
      }),
    );

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(5);
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      `${SCHEDULE_URL}/weekly-match?day_of_week=4&hour=16&minute=30&timezone=Europe%2FLondon`,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(
      `${SCHEDULE_URL}/job%2Flist%201`,
    );
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("clears the list and ignores stale responses after the workflow changes", async () => {
    const staleList = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockReturnValueOnce(staleList.promise)
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(
        wrap({
          schedules: [
            {
              job_id: "invoice-job",
              day_of_week: 1,
              hour: 10,
              minute: 0,
              timezone: "Europe/London",
            },
          ],
          truncated: false,
        }),
      );

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    const details = await openList();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));

    fireEvent.change(select, { target: { value: invoiceChaser.id } });
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      `/api/v1/workflows/workflows/${invoiceChaser.id}/schedule/weekly-match?day_of_week=0&hour=9&minute=0&timezone=America%2FToronto`,
      expect.objectContaining({ retry: false }),
    );

    const resetDetails = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    expect(resetDetails.open).toBe(false);
    expect(screen.queryByRole("list", { name: "Existing weekly schedules" })).toBeNull();

    staleList.resolve(wrap({ schedules: [fridayLondon], truncated: false }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText(/Every Friday at 4:30 PM/)).toBeNull();
    expect(screen.queryByText(/job\/list 1/)).toBeNull();
    expect(screen.queryByRole("list", { name: "Existing weekly schedules" })).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(4);

    await openList();
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      `/api/v1/workflows/workflows/${invoiceChaser.id}/schedule/weekly-list`,
      expect.objectContaining({ retry: false }),
    );
    expect(await screen.findByText(/Every Tuesday at 10:00 AM \(Europe\/London\)/)).toBeTruthy();
    expect(screen.queryByText(/Every Friday at 4:30 PM/)).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("fails closed on list errors and retries only on explicit demand", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockRejectedValueOnce(new Error("list offline"))
      .mockResolvedValueOnce(wrap({ schedules: [fridayLondon], truncated: false }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    await openList();
    expect(
      await screen.findByText(/Could not load existing schedules \(list offline\)/i),
    ).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Existing weekly schedules" })).toBeNull();
    expect(screen.queryByText(/Every Friday at 4:30 PM/)).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();

    await new Promise((resolve) => setTimeout(resolve, 350));
    expect(mockGet).toHaveBeenCalledTimes(3);

    fireEvent.click(screen.getByRole("button", { name: /retry list/i }));
    expect(await screen.findByText(/Every Friday at 4:30 PM \(Europe\/London\)/)).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      LIST_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("fails closed on malformed list payloads including bad numeric fields and timezones", async () => {
    const malformed = [
      { schedules: "not-an-array", truncated: false },
      { schedules: [], truncated: "false" },
      {
        schedules: [
          { job_id: "j1", day_of_week: "0", hour: 9, minute: 0, timezone: "America/Toronto" },
        ],
        truncated: false,
      },
      {
        schedules: [
          { job_id: "j1", day_of_week: 7, hour: 9, minute: 0, timezone: "America/Toronto" },
        ],
        truncated: false,
      },
      {
        schedules: [
          { job_id: "j1", day_of_week: 0, hour: 24, minute: 0, timezone: "America/Toronto" },
        ],
        truncated: false,
      },
      {
        schedules: [
          { job_id: "", day_of_week: 0, hour: 9, minute: 0, timezone: "America/Toronto" },
        ],
        truncated: false,
      },
      {
        schedules: [
          { job_id: "j1", day_of_week: 0, hour: 9, minute: 0, timezone: "Mars/Olympus" },
        ],
        truncated: false,
      },
    ];
    const chain = mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }));
    for (const payload of malformed) {
      chain.mockResolvedValueOnce(wrap(payload));
    }
    chain.mockResolvedValueOnce(wrap({ schedules: [fridayLondon], truncated: false }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    await openList();

    for (let index = 0; index < malformed.length; index += 1) {
      expect(
        await screen.findByText(
          /Could not load existing schedules: the reply could not be read/i,
        ),
      ).toBeTruthy();
      expect(screen.queryByRole("list", { name: "Existing weekly schedules" })).toBeNull();
      expect(screen.queryByText(/Every Friday at 4:30 PM/)).toBeNull();
      expect(screen.queryByText(/job\/list/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: /retry list/i }));
      await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4 + index));
    }

    expect(await screen.findByText(/Every Friday at 4:30 PM \(Europe\/London\)/)).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3 + malformed.length);
    expect(
      mockGet.mock.calls
        .slice(2)
        .every(
          ([url, config]) =>
            url === LIST_URL && (config as Record<string, unknown>)?.retry === false,
        ),
    ).toBe(true);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("shows a compact, mobile-safe, dark-theme disclosure and truncated note", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(
        wrap({
          schedules: [
            {
              ...mondayToronto,
              job_id: "job/very-long-id-that-needs-to-wrap-on-small-screens-without-overflow",
            },
          ],
          truncated: true,
        }),
      );

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();

    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    expect(details.className).toContain("group");
    const summary = within(details).getByText("Find existing schedules");
    expect(summary.tagName).toBe("SUMMARY");
    expect(summary.className).toContain("min-h-11");
    expect(summary.className).toContain("text-sm");
    expect(summary.className).toContain("list-none");
    expect(summary.className).toContain("dark:text-neutral-200");
    const chevron = summary.querySelector('svg[aria-hidden="true"]');
    expect(chevron).not.toBeNull();
    expect(chevron?.getAttribute("aria-hidden")).toBe("true");
    expect(chevron?.getAttribute("class")).toContain("text-neutral-600");
    expect(chevron?.getAttribute("class")).toContain("dark:text-neutral-300");
    expect(chevron?.getAttribute("class")).toContain("group-open:rotate-180");

    await openList();
    const listNote = await screen.findByText(
      "Read-only. Choosing a schedule only checks it.",
    );
    expect(listNote.className).toContain("text-sm");
    expect(listNote.className).toContain("dark:text-neutral-300");
    expect(
      screen.queryByText(/Choosing a schedule checks that exact weekly schedule and job/i),
    ).toBeNull();
    expect(screen.queryByText(/Nothing is created or changed/i)).toBeNull();
    const list = await screen.findByRole("list", { name: "Existing weekly schedules" });
    expect(list.className).toContain("max-h-64");
    expect(list.className).toContain("overflow-y-auto");
    expect(list.className).toContain("overscroll-contain");

    const item = within(list).getByRole("button", {
      name: /Every Monday at 9:00 AM \(America\/Toronto\)/,
    });
    expect(item.className).toContain("min-h-11");
    expect(item.className).toContain("w-full");
    expect(item.className).toContain("flex-col");
    expect(item.className).toContain("sm:flex-row");
    expect(item.className).toContain("text-left");
    expect(item.className).toMatch(/dark:/);
    // Readable time comes first and raw job IDs stay hidden in a closed details.
    expect(item.textContent).toContain("Every Monday at 9:00 AM (America/Toronto)");
    expect(item.textContent).not.toContain("job/very-long-id");
    expect(item.querySelector("details")).toBeNull();
    const listItem = item.closest("li") as HTMLLIElement;
    const listItemDetails = listItem.querySelector("details") as HTMLDetailsElement;
    expect(listItemDetails).not.toBeNull();
    expect(listItemDetails.open).toBe(false);
    expect(listItemDetails.className).toContain("group");
    const jobDetailsSummary = within(listItemDetails).getByText("Job details");
    expect(jobDetailsSummary.tagName).toBe("SUMMARY");
    expect(jobDetailsSummary.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    expect(listItemDetails.querySelector(".break-all")?.textContent).toContain(
      "job/very-long-id",
    );

    const note = screen.getByTestId("schedule-weekly-list-truncated");
    expect(note.getAttribute("role")).toBe("note");
    expect(note.className).toContain("text-sm");
    expect(note.className).toContain("dark:text-neutral-300");
    expect(note.textContent).toMatch(/truncated/i);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("switches from an auto-matched job to another schedule in scheduled phase and verifies the picked exact job without writing", async () => {
    const wednesdayJob = {
      job_id: "job/wed 7",
      day_of_week: 2,
      hour: 11,
      minute: 45,
      timezone: "America/Toronto",
    };
    const wednesdayVerified = {
      workflow_id: weeklyReport.id,
      job_id: wednesdayJob.job_id,
      state: "active" as const,
      next_run_time: "2027-01-06T16:45:00.000Z",
    };
    const wednesdayVerify = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap({ schedules: [wednesdayJob, mondayToronto], truncated: false }))
      .mockReturnValueOnce(wednesdayVerify.promise);

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockPost).not.toHaveBeenCalled();

    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    fireEvent.click(within(details).getByText("Find existing schedules"));
    await waitFor(() => expect(details.open).toBe(true));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(mockGet).toHaveBeenNthCalledWith(
      4,
      LIST_URL,
      expect.objectContaining({ retry: false }),
    );

    const option = await screen.findByRole("button", {
      name: /Every Wednesday at 11:45 AM \(America\/Toronto\)/,
    });
    expect(option.textContent).toContain("Every Wednesday at 11:45 AM (America/Toronto)");
    expect(option.textContent).not.toContain(wednesdayJob.job_id);
    fireEvent.click(option);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(mockGet).toHaveBeenNthCalledWith(
      5,
      `${SCHEDULE_URL}/job%2Fwed%207`,
      expect.objectContaining({ retry: false }),
    );
    expect(details.open).toBe(true);
    expect(screen.getByTestId("schedule-review-status").textContent).toContain(
      "Every Wednesday at 11:45 AM (America/Toronto)",
    );
    // While the picked job is being verified, no prior state or controls show.
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();
    expect(
      (screen.getByRole("button", { name: /checking…/i }) as HTMLButtonElement).disabled,
    ).toBe(true);
    for (const item of screen.getAllByTestId("schedule-weekly-list-item")) {
      expect((item as HTMLButtonElement).disabled).toBe(true);
    }
    expect(screen.getByText(/Verifying status with the scheduler/i)).toBeTruthy();
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(wednesdayJob.job_id);
    expect(mockPost).not.toHaveBeenCalled();

    wednesdayVerify.resolve(wrap(wednesdayVerified));
    await waitFor(() =>
      expect(screen.getByTestId("schedule-state").textContent).toBe("Active"),
    );
    expect(
      (screen.getByRole("button", { name: /pause schedule/i }) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(
      (screen.getByRole("button", { name: /check status/i }) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(wednesdayJob.job_id);
    expect(mockGet).toHaveBeenCalledTimes(5);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("clears prior job warnings and ignores late history replies after switching jobs", async () => {
    const wednesdayJob = {
      job_id: "job/wed 8",
      day_of_week: 2,
      hour: 11,
      minute: 45,
      timezone: "America/Toronto",
    };
    const wednesdayVerified = {
      workflow_id: weeklyReport.id,
      job_id: wednesdayJob.job_id,
      state: "active" as const,
      next_run_time: "2027-01-06T16:45:00.000Z",
    };
    const oldHistory = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap({ ...activeJob, history_unavailable: true }))
      .mockReturnValueOnce(oldHistory.promise)
      .mockResolvedValueOnce(wrap({ schedules: [wednesdayJob], truncated: false }))
      .mockResolvedValueOnce(wrap(wednesdayVerified));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(await screen.findByTestId("schedule-history-warning")).toBeTruthy();

    const audit = screen.getByTestId("schedule-audit-details") as HTMLDetailsElement;
    fireEvent.click(within(audit).getByText("Audit details"));
    await waitFor(() => expect(audit.open).toBe(true));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(4));
    expect(screen.getByText("Loading job history…")).toBeTruthy();

    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    fireEvent.click(within(details).getByText("Find existing schedules"));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    const option = await screen.findByRole("button", {
      name: /Every Wednesday at 11:45 AM \(America\/Toronto\)/,
    });
    fireEvent.click(option);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(6));
    expect(mockGet).toHaveBeenNthCalledWith(
      6,
      `${SCHEDULE_URL}/job%2Fwed%208`,
      expect.objectContaining({ retry: false }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("schedule-state").textContent).toBe("Active"),
    );
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();
    expect(screen.queryByText("Loading job history…")).toBeNull();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect((screen.getByTestId("schedule-audit-details") as HTMLDetailsElement).open).toBe(false);
    expect(screen.getByText("Active")).toBeTruthy();
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(wednesdayJob.job_id);
    expect(mockPost).not.toHaveBeenCalled();

    // The superseded job's late history reply must not surface on the new job.
    oldHistory.resolve(
      wrap({
        events: [
          { action: "created", actor_id: "stale-old-job", at: "2027-01-01T10:00:00.000Z" },
        ],
        truncated: false,
      }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText("stale-old-job")).toBeNull();
    expect(screen.queryAllByTestId("schedule-history-event")).toHaveLength(0);
    expect(screen.queryByTestId("schedule-history-warning")).toBeNull();
    expect(screen.getByText("Active")).toBeTruthy();
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(wednesdayJob.job_id);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("does not enable job controls when verification of the picked schedule returns a different job", async () => {
    const wednesdayJob = {
      job_id: "job/wed 9",
      day_of_week: 2,
      hour: 11,
      minute: 45,
      timezone: "America/Toronto",
    };
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap({ schedules: [wednesdayJob], truncated: false }))
      .mockResolvedValueOnce(wrap(activeJob));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    expect(await screen.findByText("Active")).toBeTruthy();

    const details = screen.getByTestId("schedule-weekly-list") as HTMLDetailsElement;
    fireEvent.click(within(details).getByText("Find existing schedules"));
    const option = await screen.findByRole("button", {
      name: /Every Wednesday at 11:45 AM \(America\/Toronto\)/,
    });
    fireEvent.click(option);

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(
      await screen.findByText(/The status could not be confirmed/i),
    ).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(wednesdayJob.job_id);
    expect(mockPost).not.toHaveBeenCalled();
  });
});

describe("ScheduleReview linked message", () => {
  const MESSAGE_ID = "assistant/row uuid 1";
  const ENCODED_MESSAGE_ID = encodeURIComponent(MESSAGE_ID);
  const LINK_URL = `/api/v1/workflows/schedule-reviews/${ENCODED_MESSAGE_ID}`;
  const linkedJob = {
    workflow_id: invoiceChaser.id,
    job_id: "job/linked 1",
    state: "paused" as const,
    next_run_time: null,
  };
  const linkedPayload = {
    workflow_id: invoiceChaser.id,
    job_id: linkedJob.job_id,
    day_of_week: 4,
    hour: 16,
    minute: 30,
    timezone: "Europe/London",
  };
  const LINKED_JOB_URL = `/api/v1/workflows/workflows/${invoiceChaser.id}/schedule/job%2Flinked%201`;
  const notFound = () =>
    Object.assign(new Error("not found"), { response: { status: 404 } });

  test("opens a valid linked review, restores workflow and time, and verifies the exact job without writing", async () => {
    mockGet
      .mockResolvedValueOnce(wrap(linkedPayload))
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockResolvedValueOnce(wrap(linkedJob));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    expect(mockGet).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockGet).toHaveBeenNthCalledWith(
      1,
      LINK_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      "/api/v1/workflows/workflows",
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
      LINKED_JOB_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(LOOKUP_URL);
    expect(screen.getByTestId("schedule-review-status").textContent).toContain(
      "Invoice Chaser",
    );
    expect(screen.getByTestId("schedule-review-status").textContent).toContain(
      "Every Friday at 4:30 PM (Europe/London)",
    );
    expect(screen.getByTestId("schedule-job-id").textContent).toBe(linkedJob.job_id);
    expect(screen.getByRole("button", { name: /resume schedule/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /check status/i })).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("keeps the Monday 9 AM request labeled as original while the linked schedule shows Wednesday 11:45", async () => {
    const wednesdayJob = {
      workflow_id: weeklyReport.id,
      job_id: "job/wed linked",
      state: "active" as const,
      next_run_time: "2027-01-06T16:45:00.000Z",
    };
    const wednesdayPayload = {
      workflow_id: weeklyReport.id,
      job_id: wednesdayJob.job_id,
      day_of_week: 2,
      hour: 11,
      minute: 45,
      timezone: "America/Toronto",
    };
    mockGet
      .mockResolvedValueOnce(wrap(wednesdayPayload))
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap(wednesdayJob));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    const offer = screen.getByTestId("schedule-review-offer");
    const originalRequest = within(offer).getByRole("group", { name: "Original request" });
    expect(within(originalRequest).getByText("Original request")).toBeTruthy();
    expect(within(originalRequest).getByText("Weekly Report")).toBeTruthy();
    expect(
      within(originalRequest).getByText(/Every Monday at 9:00 AM \(America\/Toronto\)/),
    ).toBeTruthy();
    expect(within(offer).queryByText(/Wednesday at 11:45 AM/)).toBeNull();
    expect(within(offer).queryByText(/Verified|Active|Paused/)).toBeNull();
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(screen.queryByText("Original request")).toBeNull();
    expect(screen.getByTestId("schedule-review-status").textContent).toContain(
      "Weekly Report — Every Wednesday at 11:45 AM (America/Toronto)",
    );
    expect(screen.getByTestId("schedule-state").textContent).toBe("Active");
    expect(screen.getByText("Verified with the scheduler")).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("treats 404 as unlinked manual review and sends the message id only on confirm", async () => {
    mockGet
      .mockRejectedValueOnce(notFound())
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockResolvedValueOnce(wrap({ success: true }));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    expect(mockGet).toHaveBeenNthCalledWith(
      1,
      LINK_URL,
      expect.objectContaining({ retry: false }),
    );
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      "/api/v1/workflows/workflows",
      expect.objectContaining({ retry: false }),
    );
    expect(select.value).toBe("");

    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    expect(mockPost).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost.mock.calls[0][1]).toMatchObject({
      schedule_review_message_id: MESSAGE_ID,
    });

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockPost).toHaveBeenNthCalledWith(
      2,
      `${JOB_BASE}/pause`,
      undefined,
      expect.objectContaining({ retry: false }),
    );
  });

  test("omits schedule_review_message_id from a confirm POST without a message id", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockPost.mock.calls[0][1]).not.toHaveProperty("schedule_review_message_id");
    expect(mockGet.mock.calls.map(([url]) => url)).not.toContain(LINK_URL);
  });

  test("fails closed on a malformed linked lookup and retries only on demand", async () => {
    mockGet
      .mockResolvedValueOnce(wrap({ ...linkedPayload, day_of_week: "Friday" }))
      .mockResolvedValueOnce(wrap(linkedPayload))
      .mockResolvedValueOnce(wrap([invoiceChaser]))
      .mockResolvedValueOnce(wrap(linkedJob));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText(/reply could not be read/i)).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Workflow")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("fails closed on an unavailable linked lookup and offers retry", async () => {
    mockGet.mockRejectedValueOnce(new Error("lookup offline"));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText(/Could not open the linked schedule review \(lookup offline\)/i))
      .toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Workflow")).toBeNull();
    expect(screen.getByRole("button", { name: /retry/i })).toBeTruthy();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("fails closed when the linked workflow is missing and offers retry", async () => {
    mockGet
      .mockResolvedValueOnce(wrap(linkedPayload))
      .mockResolvedValueOnce(wrap([weeklyReport]));

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    expect(await screen.findByText(/linked workflow was not found/i)).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(screen.queryByLabelText("Workflow")).toBeNull();
    expect(screen.getByRole("button", { name: /retry/i })).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("ignores stale linked results when the message id changes for an identical prompt", async () => {
    const OTHER_ID = "assistant/row uuid 2";
    const staleLookup = deferred<{ data: unknown }>();
    const freshLookup = deferred<{ data: unknown }>();
    mockGet
      .mockReturnValueOnce(staleLookup.promise)
      .mockReturnValueOnce(freshLookup.promise)
      .mockResolvedValueOnce(wrap([invoiceChaser]))
      .mockResolvedValueOnce(wrap(linkedJob));

    const { rerender } = render(
      <ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(1));

    rerender(<ScheduleReview request={REQUEST} messageId={OTHER_ID} />);
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();

    staleLookup.resolve(wrap(linkedPayload));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByTestId("schedule-job-id")).toBeNull();
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      `/api/v1/workflows/schedule-reviews/${encodeURIComponent(OTHER_ID)}`,
      expect.objectContaining({ retry: false }),
    );
    freshLookup.resolve(wrap(linkedPayload));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("shows a concise warning when a successful schedule POST reports review_link_unavailable", async () => {
    mockGet
      .mockRejectedValueOnce(notFound())
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap({ job_id: null }))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(
      wrap({
        success: true,
        job_id: activeJob.job_id,
        review_link_unavailable: true,
      }),
    );

    render(<ScheduleReview request={REQUEST} messageId={MESSAGE_ID} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    await waitForConfirmEnabled();
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText("Active")).toBeTruthy();
    const warning = await screen.findByTestId("schedule-review-link-warning");
    expect(warning.textContent).toMatch(/could not be linked/i);
    expect(warning.textContent).not.toMatch(/failed|not created/i);
    expect(warning.getAttribute("role")).toBe("status");
    expect(mockPost).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(5));
    expect(screen.getByTestId("schedule-review-link-warning")).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
  });
});
