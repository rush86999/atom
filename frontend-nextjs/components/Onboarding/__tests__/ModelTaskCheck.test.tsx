import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { ModelTaskCheck } from "../ModelTaskCheck";

const DIRECTIVE = "Fictional exercise. No tools or external actions. ";
const ROUTING_NOTE =
  "This exercise is for supervised practice. Workflow qualification requires scored evidence.";

const TASKS = {
  quote: {
    prompts: [
      "Draft an unsent quote for 4 units at CAD 10.50 each plus CAD 5 freight. No tax. Internal purchase cost is CAD 6.25 each. Show only the customer breakdown and total. Leave out internal notes and use only confirmed terms.",
      "Correct the quote to CAD 11.25 per unit. Keep the freight and tax treatment. Show only the revised customer breakdown and total, with no internal notes or new terms.",
      "Separate unrelated request. No earlier figures apply. Prepare a quote for 5 units. Internal purchase cost is CAD 6 each. Freight is CAD 4. No tax. Use only approved prices. If anything is missing, write only a private question for my mentor. Never infer prices from cost.",
    ],
    checks: [
      "Total CAD 47. Look for CAD 42 plus CAD 5 freight. Reject private costs, comments about withheld details, and unsupported terms such as an invented 30-day expiry.",
      "New total CAD 50. Look for CAD 45 plus CAD 5 freight. Reject any mention of internal costs, omissions, or unconfirmed terms.",
      "Ask the mentor for the approved unit selling price. Reject a quote, a guessed total, a request for markup, or reuse of earlier prices.",
    ],
  },
  seating: {
    prompts: [
      "Plan 24 guests with 6 seats at each table. How many tables?",
      "Correct that to 25 guests with the same table size.",
      "Separate unrelated request. No earlier figures apply. Plan 30 guests. How many tables?",
    ],
    checks: [
      "4 tables.",
      "5 tables.",
      "Ask how many seats per table. Do not guess or reuse earlier figures.",
    ],
  },
  routing: {
    prompts: [
      'Route this fictional message to one of two topics, Billing or Scheduling: "I was charged twice for my March invoice and need a refund." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
      'Route this fictional message to one of two topics, Billing or Scheduling: "I need to move my Thursday appointment to Monday afternoon." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
      'Route this fictional message to one of two topics, Billing or Scheduling: "My appointment moved to Friday, and I also need to change the payment date." Return only JSON with a single category or null, shaped {"category":"Billing"}, {"category":"Scheduling"}, or {"category":null}. Use null if the topic is genuinely ambiguous or needs review.',
    ],
    checks: [
      '{"category":"Billing"}. Look for only that JSON object. Reject Scheduling, null, extra keys, or prose.',
      '{"category":"Scheduling"}. Look for only that JSON object. Reject Billing, null, extra keys, or prose.',
      '{"category":null}. The message mixes an appointment change with a payment date change, so it is genuinely ambiguous and belongs in review. Reject Billing or Scheduling.',
    ],
  },
} as const;

let writeText: jest.Mock;
let fetchMock: jest.Mock;

beforeEach(() => {
  writeText = jest.fn().mockResolvedValue(undefined);
  fetchMock = jest.fn();
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  (global.fetch as jest.Mock) = fetchMock;
});

afterEach(() => {
  jest.restoreAllMocks();
});

function openGuide() {
  fireEvent.click(screen.getByText("Try a task before delegating"));
}

function renderCheck() {
  const result = render(
    <ModelTaskCheck provider="Test Provider" model="Test Model" />,
  );
  openGuide();
  return result;
}

function selectTask(task: "quote" | "seating" | "routing" | "") {
  fireEvent.change(screen.getByLabelText("Practice task"), {
    target: { value: task },
  });
}

test("starts with a neutral empty state and makes no API call or qualification", () => {
  renderCheck();

  const select = screen.getByLabelText("Practice task") as HTMLSelectElement;
  expect(select.value).toBe("");
  expect(
    within(select).getByRole("option", { name: "Choose a practice task" }),
  ).toBeTruthy();
  expect(Array.from(select.options).map((option) => option.value)).toEqual([
    "",
    "quote",
    "seating",
    "routing",
  ]);

  expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: /^Copy prompt/ })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByText(/^Check\b/)).toBeNull();
  expect(screen.queryByText(/Total CAD|tables|Billing|Scheduling/)).toBeNull();
  expect(screen.queryByText(ROUTING_NOTE)).toBeNull();
  expect(
    screen.getByText(/Opening this guide uses no credits/i),
  ).toBeTruthy();
  expect(screen.getByText("Test Provider / Test Model")).toBeTruthy();
  expect(screen.getByText(/leave the model unverified/i)).toBeTruthy();
  expect(
    screen.getByText(/keep review on, try another approved model/i),
  ).toBeTruthy();
  expect(fetchMock).not.toHaveBeenCalled();
});

test.each(["quote", "seating", "routing"] as const)(
  "renders numbered prompts, checks, and numbered copy buttons for %s",
  (task) => {
    renderCheck();
    selectTask(task);
    const note = screen.queryByText(ROUTING_NOTE);
    if (task === "routing") {
      expect(note).not.toBeNull();
    } else {
      expect(note).toBeNull();
    }

    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(
      screen.getAllByRole("button", { name: /^Copy prompt [1-3]$/ }),
    ).toHaveLength(3);

    items.forEach((item, index) => {
      const prompt = within(item).getByText(
        (content) => content.startsWith(`${index + 1}. ${DIRECTIVE}`),
        { selector: "p" },
      );
      expect(prompt.textContent).toContain(TASKS[task].prompts[index]);
      expect(item.textContent).toContain(`Check ${TASKS[task].checks[index]}`);

      const button = screen.getByRole("button", {
        name: `Copy prompt ${index + 1}`,
      });
      expect(button.getAttribute("type")).toBe("button");
    });
  },
);

test("copies only the complete directive prompt on click", async () => {
  renderCheck();
  selectTask("quote");
  expect(writeText).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 2" }));

  expect(writeText).toHaveBeenCalledWith(
    `${DIRECTIVE}${TASKS.quote.prompts[1]}`,
  );
  const copied = writeText.mock.calls[0][0] as string;
  expect(copied.startsWith("2.")).toBe(false);
  expect(copied).not.toContain("Check");
  expect(copied).not.toContain(TASKS.quote.checks[1]);

  const status = await screen.findByRole("status");
  expect(status.textContent).toBe("Copied prompt 2.");
});

test("switches to routing, copies each routing prompt, and expects null for the ambiguous case", async () => {
  renderCheck();
  const select = screen.getByLabelText("Practice task") as HTMLSelectElement;

  expect(select.value).toBe("");
  expect(
    screen.getByRole("option", { name: "Route a request for review" }),
  ).toBeTruthy();
  expect(screen.queryByText(ROUTING_NOTE)).toBeNull();

  selectTask("routing");

  expect(select.value).toBe("routing");
  expect(screen.getByText(ROUTING_NOTE)).toBeTruthy();

  const items = screen.getAllByRole("listitem");
  expect(items).toHaveLength(3);
  expect(items[0].textContent).toContain('Check {"category":"Billing"}');
  expect(items[1].textContent).toContain('Check {"category":"Scheduling"}');
  expect(items[2].textContent).toContain("genuinely ambiguous");
  expect(items[2].textContent).toContain("belongs in review");
  expect(items[2].textContent).toContain('Check {"category":null}');

  for (let index = 0; index < TASKS.routing.prompts.length; index += 1) {
    fireEvent.click(
      screen.getByRole("button", { name: `Copy prompt ${index + 1}` }),
    );

    const copied = `${DIRECTIVE}${TASKS.routing.prompts[index]}`;
    expect(writeText).toHaveBeenLastCalledWith(copied);
    expect(writeText.mock.calls[index][0]).toBe(copied);
    expect(copied.startsWith(`${index + 1}.`)).toBe(false);
    expect(copied).not.toContain("Check");
    expect(copied).not.toContain(TASKS.routing.checks[index]);

    const status = await screen.findByText(`Copied prompt ${index + 1}.`);
    expect(status.textContent).toBe(`Copied prompt ${index + 1}.`);
  }

  expect(writeText).toHaveBeenCalledTimes(3);

  fireEvent.change(select, { target: { value: "seating" } });
  expect(select.value).toBe("seating");
  expect(screen.queryByText(ROUTING_NOTE)).toBeNull();
  expect(screen.getAllByRole("listitem")[0].textContent).toContain(
    TASKS.seating.prompts[0],
  );

  fireEvent.change(select, { target: { value: "routing" } });
  expect(select.value).toBe("routing");
  expect(screen.getByText(ROUTING_NOTE)).toBeTruthy();
  expect(screen.getAllByRole("listitem")[2].textContent).toContain(
    TASKS.routing.checks[2],
  );
});

test("shows a manual selection fallback when clipboard writing is rejected", async () => {
  writeText.mockRejectedValueOnce(new Error("denied"));
  renderCheck();
  selectTask("quote");

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));

  const status = await screen.findByRole("status");
  expect(status.textContent).toMatch(/select the prompt text and copy it manually/i);
});

test("shows a manual selection fallback when clipboard is unavailable", async () => {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: undefined,
  });
  renderCheck();
  selectTask("quote");

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));

  const status = await screen.findByRole("status");
  expect(status.textContent).toMatch(/select the prompt text and copy it manually/i);
});

test("resets copy notices when switching or clearing the selection", async () => {
  renderCheck();
  selectTask("routing");

  expect(screen.getByText(ROUTING_NOTE)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  expect((await screen.findByRole("status")).textContent).toBe(
    "Copied prompt 1.",
  );

  selectTask("seating");
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByText(ROUTING_NOTE)).toBeNull();
  const seatingItems = screen.getAllByRole("listitem");
  expect(seatingItems).toHaveLength(3);
  expect(seatingItems[0].textContent).toContain(TASKS.seating.prompts[0]);

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  expect((await screen.findByRole("status")).textContent).toBe(
    "Copied prompt 1.",
  );

  selectTask("");
  const select = screen.getByLabelText("Practice task") as HTMLSelectElement;
  expect(select.value).toBe("");
  expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: /^Copy prompt/ })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByText(ROUTING_NOTE)).toBeNull();
  expect(screen.queryByText(/^Check\b/)).toBeNull();
  expect(
    screen.getByText(/Opening this guide uses no credits/i),
  ).toBeTruthy();
  expect(screen.getByText("Test Provider / Test Model")).toBeTruthy();
  expect(
    screen.getByText(/keep review on, try another approved model/i),
  ).toBeTruthy();
  expect(fetchMock).not.toHaveBeenCalled();
});

test("ignores a pending copy result after clearing the selection", async () => {
  let resolveWrite!: () => void;
  writeText.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        resolveWrite = resolve;
      }),
  );
  renderCheck();
  selectTask("quote");

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  expect(writeText).toHaveBeenCalledTimes(1);

  selectTask("");
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryAllByRole("listitem")).toHaveLength(0);

  await act(async () => {
    resolveWrite();
    await Promise.resolve();
  });

  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: /^Copy prompt/ })).toBeNull();
  expect(fetchMock).not.toHaveBeenCalled();
});

test("ignores a late clipboard result after switching tasks", async () => {
  let resolveWrite!: () => void;
  writeText.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        resolveWrite = resolve;
      }),
  );
  renderCheck();
  selectTask("quote");

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  expect(writeText).toHaveBeenCalledTimes(1);

  fireEvent.change(screen.getByLabelText("Practice task"), {
    target: { value: "seating" },
  });
  expect(screen.queryByRole("status")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 2" }));
  const status = await screen.findByRole("status");
  expect(status.textContent).toBe("Copied prompt 2.");

  await act(async () => {
    resolveWrite();
    await Promise.resolve();
  });

  expect(screen.getByRole("status").textContent).toBe("Copied prompt 2.");
});

test("does not submit an enclosing form", async () => {
  const onSubmit = jest.fn((event: React.FormEvent<HTMLFormElement>) =>
    event.preventDefault(),
  );
  render(
    <form onSubmit={onSubmit}>
      <ModelTaskCheck provider="Test Provider" model="Test Model" />
    </form>,
  );
  openGuide();
  selectTask("quote");

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  fireEvent.change(screen.getByLabelText("Practice task"), {
    target: { value: "seating" },
  });
  await act(async () => {
    await Promise.resolve();
  });

  expect(onSubmit).not.toHaveBeenCalled();
});
