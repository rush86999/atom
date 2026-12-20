import React from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import SchedulePage from "@/pages/workflows/schedule";
import { useToast } from "@/components/ui/use-toast";

jest.mock("@/components/ui/use-toast", () => ({
  useToast: jest.fn(() => ({ toast: jest.fn() })),
}));

const mockToast = jest.fn();

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

const JOBS = {
  jobs: [
    {
      id: "job-1",
      workflow_id: "wf_welcome_email",
      name: "Daily report",
      trigger: "cron",
      next_run_time: "2026-08-09T09:00:00Z",
    },
    {
      id: "job-2",
      workflow_id: "wf_inventory",
      trigger: "interval",
      next_run_time: null,
    },
  ],
};

const okResponse = (body: any) => ({ ok: true, status: 200, json: async () => body });
const errResponse = (status: number, body: any) => ({ ok: false, status, json: async () => body });

describe("SchedulePage", () => {
  const mockFetch = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(Storage.prototype, "getItem").mockReturnValue("test-token");
    (useToast as jest.Mock).mockReturnValue({ toast: mockToast });
    global.fetch = mockFetch;
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) return Promise.resolve(okResponse(JOBS));
      if (url.includes("/schedule")) return Promise.resolve(okResponse({ message: "Scheduled", job_id: "job-new" }));
      return Promise.resolve(okResponse({}));
    });
  });

  it("loads scheduled jobs with the auth header and renders them", async () => {
    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByText("Daily report")).toBeInTheDocument();
    });

    expect(mockFetch).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/workflows/scheduler/jobs`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer test-token" }),
      })
    );
    expect(screen.getByText(/wf_welcome_email/)).toBeInTheDocument();
    expect(screen.getByText(/Trigger: cron/)).toBeInTheDocument();
    // Second job falls back to id for the name and omits next run
    expect(screen.getByText(/job-2/)).toBeInTheDocument();
    expect(screen.queryByText(/Next:/)).not.toBeNull();
  });

  it("shows the empty state when no jobs are scheduled", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(okResponse({ jobs: [] }))
    );

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByText("No scheduled jobs yet. Schedule one above.")).toBeInTheDocument();
    });
  });

  it("handles both a bare list and a {jobs} envelope from the endpoint", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(okResponse([JOBS.jobs[0]]))
    );

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByText("Daily report")).toBeInTheDocument();
    });
  });

  it("refreshes the job list from the refresh button", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    const callsAfterMount = mockFetch.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    await waitFor(() => {
      expect(mockFetch.mock.calls.length).toBeGreaterThan(callsAfterMount);
    });
  });

  it("requires a workflow ID before scheduling", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    // Browser constraint validation blocks submission of the empty required field
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockFetch).not.toHaveBeenCalledWith(
      expect.stringMatching(/\/schedule(\/|$)/),
      expect.anything()
    );

    // The page-level guard also rejects a direct submit event
    fireEvent.submit(document.querySelector("form")!);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Workflow ID required", variant: "error" })
      );
    });
    expect(mockFetch).not.toHaveBeenCalledWith(
      expect.stringMatching(/\/schedule(\/|$)/),
      expect.anything()
    );
  });

  it("schedules an interval workflow and reloads the job list", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/workflow id/i), {
      target: { value: "wf_welcome_email" },
    });
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        `${API_BASE}/api/v1/workflows/workflows/wf_welcome_email/schedule`,
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            trigger_type: "interval",
            trigger_config: { minutes: 30 },
          }),
        })
      );
    });
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Workflow scheduled", variant: "success" })
    );
  });

  it("saves the exact classifier message as schedule input", async () => {
    render(<SchedulePage />);
    await screen.findByText("Daily report");
    fireEvent.change(screen.getByLabelText(/workflow id/i), { target: { value: "wf_classifier" } });
    fireEvent.change(screen.getByLabelText("Message to classify"), {
      target: { value: "Fictional billing request\nFollow-up context" },
    });
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));

    await waitFor(() => expect(mockFetch).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/workflows/workflows/wf_classifier/schedule`,
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          trigger_type: "interval",
          trigger_config: { minutes: 30 },
          input_data: { message: "Fictional billing request\nFollow-up context" },
        }),
      })
    ));
  });

  it("shows a typed scheduling error as user-facing text", async () => {
    const description = "Enter a non-empty message for this scheduled classifier.";
    mockFetch.mockImplementation((url: string) => Promise.resolve(
      url.includes("/scheduler/jobs")
        ? okResponse(JOBS)
        : errResponse(422, { detail: { error: "message_required", message: description } })
    ));
    render(<SchedulePage />);
    await screen.findByText("Daily report");
    fireEvent.change(screen.getByLabelText(/workflow id/i), { target: { value: "wf_classifier" } });
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));
    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Scheduling failed", description, variant: "error" })
    ));
  });

  it("clamps the interval minutes to at least 1", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/workflow id/i), {
      target: { value: "wf_x" },
    });
    fireEvent.change(screen.getByLabelText(/interval \(minutes\)/i), {
      target: { value: "0" },
    });

    // A real browser blocks the click-submit for a number input below min=1,
    // so the clamp is exercised via a direct submit event
    fireEvent.submit(document.querySelector("form")!);

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringMatching(/\/schedule(\/|$)/),
        expect.objectContaining({
          body: JSON.stringify({
            trigger_type: "interval",
            trigger_config: { minutes: 1 },
          }),
        })
      );
    });
  });

  it("schedules a cron workflow when the cron trigger is selected", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    // Open the trigger Select and choose the cron option (radix also renders a
    // hidden native select, so target the visible trigger button / option)
    const triggerText = screen
      .getAllByText("Every N minutes (interval)")
      .find((el) => el.closest("button"));
    fireEvent.click(triggerText!.closest("button")!);
    fireEvent.click(await screen.findByRole("option", { name: "Cron expression" }));

    expect(screen.getByLabelText(/cron expression/i)).toBeInTheDocument();
    expect(screen.getByText(/APScheduler 5-field cron/)).toBeInTheDocument();
    expect(screen.getByText(/Monday=0 through Sunday=6/)).toBeInTheDocument();
    expect(screen.getByText(/both must match/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/workflow id/i), {
      target: { value: "wf_cron_job" },
    });
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        `${API_BASE}/api/v1/workflows/workflows/wf_cron_job/schedule`,
        expect.objectContaining({
          body: JSON.stringify({
            trigger_type: "cron",
            trigger_config: { cron_expr: "*/5 * * * *" },
          }),
        })
      );
    });
  });

  it("explains the server/local time split in the cron help before submission", async () => {
    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    const triggerText = screen
      .getAllByText("Every N minutes (interval)")
      .find((el) => el.closest("button"));
    fireEvent.click(triggerText!.closest("button")!);
    fireEvent.click(await screen.findByRole("option", { name: "Cron expression" }));

    expect(screen.getByText(/server's local time/i)).toBeInTheDocument();
    expect(screen.getByText(/browser's local timezone/i)).toBeInTheDocument();
  });

  it("renders a nonzero-offset next run in the browser's local timezone and labels it local", async () => {
    const nextRunTime = "2026-08-09T11:30:00+05:30";
    const expected = new Date(nextRunTime).toLocaleString(undefined, {
      timeZoneName: "short",
    });
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(
        okResponse({
          jobs: [{ id: "job-offset", trigger: "cron", next_run_time: nextRunTime }],
        })
      )
    );

    render(<SchedulePage />);

    const nextLine = await screen.findByText(/Next:/);
    expect(nextLine.textContent).toContain(`Next: ${expected} (local)`);
    expect(nextLine.textContent).not.toContain("+05:30");
  });

  it("shows unavailable rather than Invalid Date for an invalid next run time", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(
        okResponse({
          jobs: [{ id: "job-bad-date", trigger: "cron", next_run_time: "not-a-date" }],
        })
      )
    );

    render(<SchedulePage />);

    const nextLine = await screen.findByText(/Next:/);
    expect(nextLine.textContent).toContain("Next: unavailable");
    expect(nextLine.textContent).not.toContain("Invalid Date");
  });

  it("shows the backend error detail when scheduling fails", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.endsWith("/schedule")) {
        return Promise.resolve(errResponse(400, { detail: "Unknown workflow" }));
      }
      return Promise.resolve(okResponse(JOBS));
    });

    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/workflow id/i), {
      target: { value: "wf_missing" },
    });
    fireEvent.click(screen.getByRole("button", { name: /schedule workflow/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Scheduling failed", description: "Unknown workflow", variant: "error" })
      );
    });
  });

  it("removes a scheduled job", async () => {
    mockFetch.mockImplementation((url: string, opts?: any) => {
      if (url.includes("/scheduler/jobs")) return Promise.resolve(okResponse(JOBS));
      if (url.includes("/schedule/") && opts?.method === "DELETE") {
        return Promise.resolve(okResponse({}));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole("button", { name: /remove/i })[0]);

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        `${API_BASE}/api/v1/workflows/workflows/wf_welcome_email/schedule/job-1`,
        expect.objectContaining({ method: "DELETE" })
      );
    });
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Removed", description: "Scheduled job deleted.", variant: "success" })
    );
  });

  it("cannot remove a job that is missing its workflow id", async () => {
    mockFetch.mockImplementation((url: string) =>
      Promise.resolve(
        okResponse({
          jobs: [{ id: "job-orphan", trigger: "interval", next_run_time: null }],
        })
      )
    );

    render(<SchedulePage />);
    await waitFor(() => {
      expect(screen.getByText("job-orphan")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /remove/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Cannot remove", description: "Workflow ID missing on this job.", variant: "error" })
      );
    });
    // No DELETE request was attempted
    expect(mockFetch).not.toHaveBeenCalledWith(
      expect.stringContaining("/schedule/"),
      expect.objectContaining({ method: "DELETE" })
    );
  });

  it("shows a failure toast when removing a job fails", async () => {
    mockFetch.mockImplementation((url: string, opts?: any) => {
      if (url.includes("/scheduler/jobs")) return Promise.resolve(okResponse(JOBS));
      if (opts?.method === "DELETE") return Promise.resolve(errResponse(500, {}));
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole("button", { name: /remove/i })[0]);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Failed", variant: "error" })
      );
    });
  });

  it("shows an accessible error after the initial load fails and recovers on refresh", async () => {
    let failing = true;
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(failing ? errResponse(500, {}) : okResponse(JOBS));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/may still run/i);
    expect(alert).toHaveTextContent(/refresh before scheduling again/i);
    expect(screen.queryByText("Daily report")).not.toBeInTheDocument();

    failing = false;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    await waitFor(() => {
      expect(screen.getByText("Daily report")).toBeInTheDocument();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("hides stale jobs and remove actions when a refresh fails", async () => {
    let failing = false;
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(failing ? errResponse(503, {}) : okResponse(JOBS));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);
    await waitFor(() => expect(screen.getByText("Daily report")).toBeInTheDocument());
    expect(screen.getAllByRole("button", { name: /remove/i }).length).toBeGreaterThan(0);

    failing = true;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("Daily report")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /remove/i })).not.toBeInTheDocument();
  });

  it("treats a malformed jobs payload as unavailable", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(okResponse({ jobs: "not-a-list" }));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("No scheduled jobs yet. Schedule one above.")).not.toBeInTheDocument();
  });

  it("rejects the whole jobs list when any entry is invalid", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(
          okResponse({
            jobs: [JOBS.jobs[0], { id: "job-invalid", name: 123 }],
          })
        );
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("Daily report")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /remove/i })).not.toBeInTheDocument();
  });

  it("rejects a single job with an empty id", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(okResponse({ jobs: [{ id: "   ", name: "Blank id" }] }));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("Blank id")).not.toBeInTheDocument();
  });

  it("rejects a job whose name is not a string", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(okResponse({ jobs: [{ id: "job-bad-name", name: 42 }] }));
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("job-bad-name")).not.toBeInTheDocument();
  });

  it("accepts jobs whose optional fields are null or undefined", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        return Promise.resolve(
          okResponse({
            jobs: [
              {
                id: "job-null-fields",
                workflow_id: null,
                name: null,
                trigger: null,
                next_run_time: null,
              },
              { id: "job-undefined-fields" },
            ],
          })
        );
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    await waitFor(() => {
      expect(screen.getByText("job-null-fields")).toBeInTheDocument();
    });
    expect(screen.getByText("job-undefined-fields")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("ignores a late jobs response that arrives after a newer one", async () => {
    const deferredResponse = () => {
      let resolve!: (value: any) => void;
      const promise = new Promise<any>((res) => {
        resolve = res;
      });
      return { promise, resolve };
    };
    const first = deferredResponse();
    const second = deferredResponse();
    let listCalls = 0;

    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/scheduler/jobs")) {
        listCalls += 1;
        return listCalls === 1 ? first.promise : second.promise;
      }
      return Promise.resolve(okResponse({}));
    });

    render(<SchedulePage />);

    // Start a newer request before the initial one resolves.
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    second.resolve(okResponse({ jobs: [{ id: "job-new", name: "Newest job" }] }));
    await waitFor(() => expect(screen.getByText("Newest job")).toBeInTheDocument());

    await act(async () => {
      first.resolve(okResponse(JOBS));
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.queryByText("Daily report")).not.toBeInTheDocument();
    expect(screen.getByText("Newest job")).toBeInTheDocument();
  });
});
