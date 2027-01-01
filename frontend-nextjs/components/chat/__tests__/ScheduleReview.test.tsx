import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ScheduleReview, scheduleRequest } from "../ScheduleReview";
import apiClient from "@/lib/api-client";

jest.mock("@/lib/api-client", () => {
  const client = { get: jest.fn(), post: jest.fn() };
  return { __esModule: true, default: client, apiClient: client };
});

const mockGet = apiClient.get as unknown as jest.Mock;
const mockPost = apiClient.post as unknown as jest.Mock;

const REQUEST = "Schedule Weekly Report every Monday at 9 AM Toronto time.";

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

describe("ScheduleReview", () => {
  test("renders nothing and makes no API calls for non-matching chat text", () => {
    const { container } = render(
      <ScheduleReview request="Schedule a meeting every Monday at 9 AM Toronto time." />,
    );
    expect(container.firstChild).toBeNull();
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("offers review first and performs no network work before the click", async () => {
    render(<ScheduleReview request={REQUEST} />);

    expect(screen.getByText("Weekly Report")).toBeTruthy();
    expect(screen.getByText(/Every Monday at 9:00 AM \(America\/Toronto\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /review schedule/i })).toBeTruthy();

    // Let effects/microtasks settle: the offer itself must stay offline.
    await Promise.resolve();
    expect(mockGet).not.toHaveBeenCalled();
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("loads workflows only after Review, requires explicit selection, and shows the action description", async () => {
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
    expect(screen.getByText(/Select a workflow to see its action description/i)).toBeTruthy();

    fireEvent.click(confirm);
    expect(mockPost).not.toHaveBeenCalled();

    fireEvent.change(select, { target: { value: weeklyReport.id } });

    expect(select.value).toBe(weeklyReport.id);
    expect(screen.getByText(weeklyReport.description)).toBeTruthy();
    expect(screen.getByText(/Action description/i)).toBeTruthy();
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("Weekly Report");
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain(
      "Every Monday at 9:00 AM (America/Toronto)",
    );
    expect((screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement).disabled)
      .toBe(false);
    expect(mockPost).not.toHaveBeenCalled();
  });

  test("lets the user edit weekday, time, and IANA timezone and rejects invalid zones", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));

    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    const weekday = screen.getByLabelText("Weekday") as HTMLSelectElement;
    const time = screen.getByLabelText("Time") as HTMLInputElement;
    const timezone = screen.getByLabelText("IANA timezone") as HTMLInputElement;
    const confirm = () =>
      screen.getByRole("button", { name: /confirm schedule/i }) as HTMLButtonElement;

    fireEvent.change(weekday, { target: { value: "4" } });
    fireEvent.change(time, { target: { value: "16:45" } });

    fireEvent.change(timezone, { target: { value: "Mars/Olympus" } });
    expect(confirm().disabled).toBe(true);
    expect(screen.getByText(/Enter a valid IANA timezone/i)).toBeTruthy();
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("Every Friday");
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain("4:45 PM");

    fireEvent.change(timezone, { target: { value: "Europe/London" } });
    expect(confirm().disabled).toBe(false);
    expect(screen.getByTestId("schedule-action-summary").textContent).toContain(
      "Every Friday at 4:45 PM (Europe/London)",
    );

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
      },
      expect.objectContaining({ retry: false }),
    );

    expect(await screen.findByText("Active")).toBeTruthy();
  });

  test("confirms once, posts the encoded id/cron body, and shows status only after verification", async () => {
    const verify = deferred<{ data: unknown }>();
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport, invoiceChaser]))
      .mockReturnValueOnce(verify.promise);
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });

    const confirm = screen.getByRole("button", {
      name: /confirm schedule/i,
    }) as HTMLButtonElement;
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
      },
      expect.objectContaining({ retry: false }),
    );

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(2));
    expect(mockGet).toHaveBeenNthCalledWith(
      2,
      JOB_BASE,
      expect.objectContaining({ retry: false }),
    );

    expect(await screen.findByText("job/42 1")).toBeTruthy();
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
    mockGet.mockResolvedValueOnce(wrap([weeklyReport]));
    mockPost.mockRejectedValueOnce(new Error("Network Error"));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText(/outcome is unknown/i)).toBeTruthy();
    expect(screen.getByText(/No automatic retry was made/i)).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockGet).toHaveBeenCalledTimes(1); // only the workflow list; no job id to verify
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /pause|resume/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /check status/i })).toBeNull();

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  test("treats a success response without a job_id as unconfirmed and does not retry", async () => {
    mockGet.mockResolvedValueOnce(wrap([weeklyReport]));
    mockPost.mockResolvedValueOnce(wrap({ success: true }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    expect(await screen.findByText(/no job ID was returned/i)).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /confirm schedule/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /check status/i })).toBeNull();
  });

  test("after a verification failure, shows no status and rechecks only on explicit request", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockRejectedValueOnce(new Error("verify unavailable"))
      .mockResolvedValueOnce(wrap(activeJob));
    mockPost.mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    const check = await screen.findByRole("button", { name: /check status/i });
    expect(screen.getByText(/could not be verified/i)).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule/i })).toBeNull();
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(mockPost).toHaveBeenCalledTimes(1);

    // No automatic re-verification loop.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockGet).toHaveBeenCalledTimes(2);

    fireEvent.click(check);
    expect(await screen.findByText("Active")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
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

    await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(3));
    expect(mockGet).toHaveBeenNthCalledWith(
      3,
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
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).toHaveBeenCalledTimes(3);
  });

  test("after an accepted pause write, a failed verification is not retried and shows no state", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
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
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));

    expect(
      await screen.findByText(/pause request was sent, but the job's status could not be verified/i),
    ).toBeTruthy();
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(3);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(3);

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(4);
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: /resume schedule/i })).toBeTruthy();
  });

  test("a failed pause request is not retried and only a read-only status check remains", async () => {
    mockGet
      .mockResolvedValueOnce(wrap([weeklyReport]))
      .mockResolvedValueOnce(wrap(activeJob))
      .mockResolvedValueOnce(wrap(pausedJob));
    mockPost
      .mockResolvedValueOnce(wrap({ success: true, job_id: activeJob.job_id }))
      .mockRejectedValueOnce(new Error("timeout"));

    render(<ScheduleReview request={REQUEST} />);
    fireEvent.click(screen.getByRole("button", { name: /review schedule/i }));
    const select = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: weeklyReport.id } });
    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));
    expect(await screen.findByText("Active")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /pause schedule/i }));

    expect(await screen.findByText(/pause request failed or its outcome is unknown/i)).toBeTruthy();
    expect(mockPost).toHaveBeenCalledTimes(2);
    expect(mockGet).toHaveBeenCalledTimes(2); // pause failure does not trigger verification
    expect(screen.queryByText("Active")).toBeNull();
    expect(screen.queryByText("Paused")).toBeNull();
    expect(screen.queryByRole("button", { name: /pause schedule|resume schedule/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /check status/i }));
    expect(await screen.findByText("Paused")).toBeTruthy();
    expect(mockGet).toHaveBeenCalledTimes(3);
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
});
