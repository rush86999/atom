import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRouter } from "next/router";
import { OnboardingWizardHost } from "../OnboardingWizardHost";

jest.mock("next/router", () => ({
  useRouter: jest.fn(),
}));

jest.mock("../OnboardingWizard", () => {
  const React = require("react");
  return {
    OnboardingWizard: ({ isOpen, onClose, onUpdate }: any) =>
      isOpen
        ? React.createElement(
            "div",
            { "data-testid": "onboarding-wizard" },
            React.createElement("button", { onClick: onClose }, "Dismiss wizard"),
            React.createElement(
              "button",
              { onClick: () => onUpdate({ onboarding_completed: true }) },
              "Finish wizard"
            )
          )
        : null,
  };
});

const mockFetch = jest.fn();
const mockUseRouter = useRouter as jest.Mock;

const DISMISS_KEY = "atom.onboarding.dismissed";

function mockResponse(body: any, ok = true) {
  return { ok, json: jest.fn().mockResolvedValue(body) } as any;
}

function setRouter(router: {
  isReady?: boolean;
  pathname?: string;
  query?: Record<string, any>;
}) {
  mockUseRouter.mockReturnValue({
    isReady: true,
    pathname: "/dashboard",
    query: {},
    ...router,
  });
}

function setupDefaultFetch(statusData: any = { onboarding_completed: false }) {
  mockFetch.mockImplementation((url: string) => {
    if (url.endsWith("/api/onboarding/status")) {
      return Promise.resolve(mockResponse(statusData));
    }
    if (url.endsWith("/api/users/me")) {
      return Promise.resolve(mockResponse({ data: { name: "Ada" } }));
    }
    return Promise.reject(new Error(`Unexpected fetch: ${url}`));
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  mockFetch.mockReset();
  sessionStorage.clear();
  localStorage.clear();
  localStorage.setItem("token", "test-token");
  globalThis.fetch = mockFetch as unknown as typeof fetch;
  setRouter({});
});

it("waits for router readiness before fetching, then defers on a linked assignment", async () => {
  setupDefaultFetch();
  setRouter({ isReady: false, pathname: "/assignments", query: { run: "run-1" } });

  const { rerender } = render(<OnboardingWizardHost />);
  await act(async () => {
    await Promise.resolve();
  });

  expect(mockFetch).not.toHaveBeenCalled();
  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();

  setRouter({ isReady: true, pathname: "/assignments", query: { run: "run-1" } });
  rerender(<OnboardingWizardHost />);
  await act(async () => {
    await Promise.resolve();
  });

  expect(mockFetch).not.toHaveBeenCalled();
  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
  expect(sessionStorage.getItem(DISMISS_KEY)).toBeNull();

  setRouter({ isReady: true, pathname: "/dashboard", query: {} });
  rerender(<OnboardingWizardHost />);

  expect(await screen.findByTestId("onboarding-wizard")).toBeTruthy();
  expect(mockFetch).toHaveBeenCalledWith(
    expect.stringContaining("/api/onboarding/status"),
    expect.anything()
  );
});

it.each([
  ["/assignments without a run", { pathname: "/assignments", query: {} }],
  ["/assignments with an empty run", { pathname: "/assignments", query: { run: "" } }],
  ["another page with a run", { pathname: "/dashboard", query: { run: "run-1" } }],
])("offers onboarding normally on %s", async (_label, router) => {
  setupDefaultFetch();
  setRouter(router);

  render(<OnboardingWizardHost />);

  expect(await screen.findByTestId("onboarding-wizard")).toBeTruthy();
});

it("dismisses for the session when the wizard is closed", async () => {
  setupDefaultFetch();
  render(<OnboardingWizardHost />);

  await screen.findByTestId("onboarding-wizard");
  fireEvent.click(screen.getByText("Dismiss wizard"));

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
  expect(sessionStorage.getItem(DISMISS_KEY)).toBe("1");
});

it("hides when onboarding completes", async () => {
  setupDefaultFetch();
  render(<OnboardingWizardHost />);

  await screen.findByTestId("onboarding-wizard");
  fireEvent.click(screen.getByText("Finish wizard"));

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
  expect(sessionStorage.getItem(DISMISS_KEY)).toBeNull();
});

it("stays hidden when onboarding is already completed", async () => {
  setupDefaultFetch({ data: { onboarding_completed: true } });
  render(<OnboardingWizardHost />);

  await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
});

it("stays silent when the status request fails", async () => {
  mockFetch.mockImplementation((url: string) => {
    if (url.endsWith("/api/onboarding/status")) {
      return Promise.resolve(mockResponse({}, false));
    }
    return Promise.resolve(mockResponse({ data: { name: "Ada" } }));
  });
  render(<OnboardingWizardHost />);

  await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
});

it("hides an open wizard immediately when navigating into a linked assignment", async () => {
  setupDefaultFetch();
  setRouter({ pathname: "/dashboard", query: {} });

  const { rerender } = render(<OnboardingWizardHost />);
  expect(await screen.findByTestId("onboarding-wizard")).toBeTruthy();

  setRouter({ pathname: "/assignments", query: { run: "run-7" } });
  rerender(<OnboardingWizardHost />);

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
  expect(sessionStorage.getItem(DISMISS_KEY)).toBeNull();
});

it("hides immediately and ignores a delayed response when navigating into a linked assignment", async () => {
  let resolveStatus!: (value: any) => void;
  const statusResponse = new Promise<any>((resolve) => {
    resolveStatus = resolve;
  });

  mockFetch.mockImplementation((url: string) => {
    if (url.endsWith("/api/onboarding/status")) return statusResponse;
    if (url.endsWith("/api/users/me")) {
      return Promise.resolve(mockResponse({ data: { name: "Ada" } }));
    }
    return Promise.reject(new Error(`Unexpected fetch: ${url}`));
  });
  setRouter({ pathname: "/dashboard", query: {} });

  const { rerender } = render(<OnboardingWizardHost />);
  await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));

  setRouter({ pathname: "/assignments", query: { run: "run-42" } });
  rerender(<OnboardingWizardHost />);

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();

  await act(async () => {
    resolveStatus(mockResponse({ onboarding_completed: false }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(sessionStorage.getItem(DISMISS_KEY)).toBeNull();
});

it("offers onboarding normally on a later ordinary route after a linked assignment", async () => {
  setupDefaultFetch();
  setRouter({ pathname: "/assignments", query: { run: "run-9" } });

  const { rerender } = render(<OnboardingWizardHost />);
  await act(async () => {
    await Promise.resolve();
  });

  expect(mockFetch).not.toHaveBeenCalled();
  expect(screen.queryByTestId("onboarding-wizard")).toBeNull();

  setRouter({ pathname: "/dashboard", query: { run: "run-9" } });
  rerender(<OnboardingWizardHost />);

  expect(await screen.findByTestId("onboarding-wizard")).toBeTruthy();
  expect(mockFetch).toHaveBeenCalledWith(
    expect.stringContaining("/api/onboarding/status"),
    expect.anything()
  );
});
