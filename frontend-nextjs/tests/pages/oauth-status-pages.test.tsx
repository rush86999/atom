/**
 * OAuth status page tests (pages/oauth/error.tsx + pages/oauth/success.tsx).
 *
 * The error page is a recovery screen: it explains known failure reasons in
 * plain language, links to a static connection page, never navigates on its
 * own, and never echoes raw query values. The success page still counts down
 * and redirects to the dashboard, so its tests below are unchanged.
 */

import React from "react";
import { render, screen, act } from "@testing-library/react";
import OAuthError from "@/pages/oauth/error";
import OAuthSuccess from "@/pages/oauth/success";

// pages/oauth/{error,success}.tsx omit the React import (fine under Next's
// automatic JSX runtime), but ts-jest compiles classic JSX which expects a
// React identifier in scope. Expose it globally for these page modules.
(global as any).React = React;

const mockPush = jest.fn();
let mockQuery: Record<string, string | string[] | undefined> = {};

jest.mock("next/router", () => ({
  useRouter: () => ({
    push: (...args: any[]) => mockPush(...args),
    query: mockQuery,
  }),
}));

describe("OAuthErrorPage", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    jest.useFakeTimers();
    mockQuery = {};
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  test("renders a calm recovery view with a default connection page action", () => {
    render(<OAuthError />);

    expect(screen.getByRole("heading", { level: 1, name: "Connection incomplete" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText("We couldn't connect your account.")).toBeInTheDocument();
    expect(screen.getByText(/Start a fresh connection from the connection page/i)).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Back to integrations" });
    expect(link.tagName).toBe("A");
    expect(link).toHaveAttribute("href", "/integrations");

    expect(screen.queryByText(/Redirecting to home/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/seconds?\.\.\./i)).not.toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });

  test("explains an expired or unverifiable connection link and how to recover", () => {
    mockQuery = { reason: "connection_expired" };
    render(<OAuthError />);

    expect(screen.getByText("This connection link has expired or could not be verified.")).toBeInTheDocument();
    expect(
      screen.getByText("Avoid old tabs. Start a fresh connection and complete it within 10 minutes.")
    ).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Back to integrations" });
    expect(link).toHaveAttribute("href", "/integrations");
    expect(document.body.textContent).not.toContain("connection_expired");
  });

  test("explains a sign-in that was rejected without exposing the reason code", () => {
    mockQuery = { reason: "provider_rejected", provider: "microsoft" };
    render(<OAuthError />);

    expect(screen.getByText("The sign-in request was cancelled or not approved.")).toBeInTheDocument();
    expect(
      screen.getByText(
        "The sign-in or permission prompt was declined or closed. Return to the connection page and start a fresh connection."
      )
    ).toBeInTheDocument();
    expect(screen.queryByText("We couldn't finish connecting your account.")).not.toBeInTheDocument();
    expect(
      screen.queryByText("This connection link has expired or could not be verified.")
    ).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain("provider_rejected");

    const link = screen.getByRole("link", { name: "Back to Microsoft" });
    expect(link).toHaveAttribute("href", "/integrations/outlook");
  });

  test("explains a connection that could not be finished without technical details", () => {
    mockQuery = { reason: "token_exchange_failed", provider: "zoho" };
    render(<OAuthError />);

    expect(screen.getByText("We couldn't finish connecting your account.")).toBeInTheDocument();
    expect(
      screen.getByText(
        "The connection didn't finish. Start a fresh connection from the connection page and try again."
      )
    ).toBeInTheDocument();
    expect(screen.queryByText("The sign-in request was cancelled or not approved.")).not.toBeInTheDocument();
    expect(
      screen.queryByText("This connection link has expired or could not be verified.")
    ).not.toBeInTheDocument();

    const visibleText = document.body.textContent ?? "";
    expect(visibleText).not.toContain("token_exchange_failed");
    expect(visibleText).not.toMatch(/token|exchange/i);

    const link = screen.getByRole("link", { name: "Back to Zoho" });
    expect(link).toHaveAttribute("href", "/integrations/zoho");
  });

  test.each([
    { provider: "zoho", name: "Zoho", href: "/integrations/zoho" },
    { provider: "microsoft", name: "Microsoft", href: "/integrations/outlook" },
  ])("uses the static $name name and link for provider $provider", ({ provider, name, href }) => {
    mockQuery = { provider, reason: "connection_expired" };
    render(<OAuthError />);

    const link = screen.getByRole("link", { name: `Back to ${name}` });
    expect(link).toHaveAttribute("href", href);
  });

  test.each(["github", "__proto__", "constructor", "raw-provider"])(
    "falls back to the default connection page for unknown provider %s",
    (provider) => {
      mockQuery = { provider, reason: "connection_expired" };
      render(<OAuthError />);

      const link = screen.getByRole("link", { name: "Back to integrations" });
      expect(link).toHaveAttribute("href", "/integrations");
      expect(screen.getAllByRole("link")).toHaveLength(1);
      expect(document.body.textContent).not.toContain(provider);
    }
  );

  test("falls back to plain generic copy and never renders raw query values", () => {
    mockQuery = {
      reason: "raw_reason_value",
      provider: "raw-provider-value",
      error: "raw_error_value",
      error_description: "raw diagnostic detail",
      detail: "raw stack trace detail",
    };
    render(<OAuthError />);

    expect(screen.getByText("We couldn't connect your account.")).toBeInTheDocument();
    expect(screen.getByText(/Start a fresh connection from the connection page/i)).toBeInTheDocument();
    expect(screen.queryByText("We couldn't finish connecting your account.")).not.toBeInTheDocument();
    expect(screen.queryByText(/expired or could not be verified/i)).not.toBeInTheDocument();

    const visibleText = document.body.textContent ?? "";
    for (const rawValue of [
      "raw_reason_value",
      "raw-provider-value",
      "raw_error_value",
      "raw diagnostic detail",
      "raw stack trace detail",
    ]) {
      expect(visibleText).not.toContain(rawValue);
    }

    expect(screen.getByRole("link", { name: "Back to integrations" })).toHaveAttribute(
      "href",
      "/integrations"
    );
  });

  test("treats repeated or non-string query values as the safe generic fallback", () => {
    mockQuery = { reason: ["connection_expired", "provider_rejected"], provider: ["zoho"] };
    render(<OAuthError />);

    expect(screen.getByText("We couldn't connect your account.")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Back to integrations" });
    expect(link).toHaveAttribute("href", "/integrations");

    const visibleText = document.body.textContent ?? "";
    expect(visibleText).not.toContain("connection_expired");
    expect(visibleText).not.toContain("provider_rejected");
    expect(visibleText).not.toContain("Zoho");
  });

  test("never navigates automatically, even after the old countdown would have elapsed", () => {
    mockQuery = { reason: "connection_expired", provider: "zoho" };
    render(<OAuthError />);

    act(() => {
      jest.advanceTimersByTime(60000);
    });

    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.queryByText(/Redirecting to home/i)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Zoho" })).toHaveAttribute(
      "href",
      "/integrations/zoho"
    );
  });

  test("uses accessible landmarks with responsive light and dark theme classes", () => {
    render(<OAuthError />);

    const main = screen.getByRole("main");
    expect(main.className).toMatch(/\bmin-h-screen\b/);
    expect(main.className).toMatch(/\bbg-slate-50\b/);
    expect(main.className).toMatch(/\bdark:bg-slate-950\b/);

    const heading = screen.getByRole("heading", { level: 1, name: "Connection incomplete" });
    expect(heading).toHaveAttribute("id", "oauth-error-title");
    expect(screen.getByRole("alert")).toHaveAttribute("aria-labelledby", "oauth-error-title");

    const link = screen.getByRole("link", { name: "Back to integrations" });
    expect(link.className).toMatch(/\bw-full\b/);
    expect(link.className).toMatch(/\bsm:w-auto\b/);
    expect(link.className).toMatch(/\bdark:bg-blue-400\b/);
    expect(link.className).toMatch(/\bfocus-visible:ring-2\b/);
  });
});

describe("OAuthSuccessPage", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    jest.useFakeTimers();
    mockQuery = {};
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  test("renders the success copy with the provider name", () => {
    mockQuery = { provider: "GitHub" };
    render(<OAuthSuccess />);
    expect(screen.getByText("Authentication Successful!")).toBeInTheDocument();
    expect(screen.getByText("You have successfully connected GitHub to ATOM.")).toBeInTheDocument();
    expect(screen.getByText("Redirecting to home in 3 seconds...")).toBeInTheDocument();
  });

  test("falls back to a generic provider name", () => {
    render(<OAuthSuccess />);
    expect(screen.getByText("You have successfully connected your account to ATOM.")).toBeInTheDocument();
  });

  test("redirects home when the countdown expires", () => {
    render(<OAuthSuccess />);
    act(() => {
      jest.advanceTimersByTime(3000);
    });
    expect(mockPush).toHaveBeenCalledWith("/dashboard");
  });
});
