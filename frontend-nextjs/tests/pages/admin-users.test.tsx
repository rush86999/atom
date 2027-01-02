import React from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import AdminUsersPage from "@/pages/admin/users";
import { authFetch } from "@/lib/auth-headers";
import { roleLevel, useUserRole } from "@/lib/user-role";

jest.mock("next/router", () => ({
  useRouter: () => ({ push: jest.fn() }),
}));

jest.mock("@/lib/identity", () => ({
  getAuthToken: () => "test-token",
}));

jest.mock("@/lib/auth-headers", () => ({
  authFetch: jest.fn(),
}));

jest.mock("@/lib/user-role", () => {
  const actual = jest.requireActual("@/lib/user-role");
  return { ...actual, useUserRole: jest.fn() };
});

const mockedAuthFetch = authFetch as jest.Mock;
const mockedUseUserRole = useUserRole as jest.Mock;

const ROLES = [
  { name: "member", level: 3 },
  { name: "workspace_admin", level: 5 },
  { name: "admin", level: 6 },
  { name: "owner", level: 7 },
  { name: "super_admin", level: 8 },
];

type TestUser = {
  user_id: string;
  email: string;
  first_name?: string;
  last_name?: string;
  role: string;
  status: string;
};

function jsonResponse(data: unknown, ok = true, status = 200): Response {
  return {
    ok,
    status,
    json: async () => data,
    text: async () => (typeof data === "string" ? data : JSON.stringify(data)),
  } as unknown as Response;
}

function mockApi(initialUsers: TestUser[]) {
  let users = [...initialUsers];
  mockedAuthFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? "GET").toUpperCase();
    if (String(url).endsWith("/api/enterprise/roles")) {
      return jsonResponse(ROLES);
    }
    if (String(url).endsWith("/api/enterprise/users") && method === "GET") {
      return jsonResponse(users);
    }
    if (String(url).endsWith("/api/enterprise/users") && method === "POST") {
      const body = JSON.parse(String(init?.body ?? "{}"));
      const created: TestUser = {
        user_id: "created-user",
        email: body.email,
        first_name: body.full_name,
        role: body.role,
        status: "active",
      };
      users = [...users, created];
      return jsonResponse(created, true, 201);
    }
    if (String(url).includes("/api/enterprise/users/") && method === "PATCH") {
      return jsonResponse({ ok: true });
    }
    return jsonResponse({ detail: "not found" }, false, 404);
  });
}

function renderAs(
  role: string | null,
  overrides: { userId?: string | null; loading?: boolean } = {},
) {
  mockedUseUserRole.mockReturnValue({
    role,
    userId: "current-user",
    level: roleLevel(role),
    isSupervisor: roleLevel(role) >= 4,
    isAdmin: roleLevel(role) >= 5,
    loading: false,
    ...overrides,
  });
  return render(<AdminUsersPage />);
}

describe("AdminUsersPage user-management affordances", () => {
  afterEach(() => {
    cleanup();
    jest.clearAllMocks();
  });

  it("lets a regular admin view the roster without create or row controls and points them to a workspace admin", async () => {
    mockApi([
      { user_id: "u-active", email: "member@example.com", role: "member", status: "active" },
      { user_id: "u-suspended", email: "suspended@example.com", role: "member", status: "suspended" },
    ]);

    renderAs("admin");

    expect(mockedUseUserRole).toHaveBeenCalledWith({ allowCookieAuth: true });
    const memberRow = await screen.findByRole("row", { name: /member@example\.com/ });
    const suspendedRow = screen.getByRole("row", { name: /suspended@example\.com/ });
    expect(memberRow).toBeTruthy();
    expect(suspendedRow).toBeTruthy();
    expect(screen.queryByRole("button", { name: /add employee/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /create account/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /disable/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /enable/i })).toBeNull();
    expect(within(suspendedRow).queryByRole("button", { name: /disable/i })).toBeNull();
    expect(within(suspendedRow).queryByRole("button", { name: /enable/i })).toBeNull();
    expect(screen.getByText(/ask a workspace admin to add or change employee accounts/i)).toBeTruthy();
  });

  it("keeps creation and eligible row controls for a workspace admin and hides roles above their level", async () => {
    mockApi([
      { user_id: "u-member", email: "member@example.com", role: "member", status: "active" },
      { user_id: "u-owner", email: "owner@example.com", role: "owner", status: "active" },
    ]);

    renderAs("workspace_admin");

    const memberRow = await screen.findByRole("row", { name: /member@example\.com/ });
    const ownerRow = screen.getByRole("row", { name: /owner@example\.com/ });

    expect(screen.getByRole("button", { name: /add employee/i })).toBeTruthy();
    expect(screen.queryByText(/ask a workspace admin to add or change employee accounts/i)).toBeNull();
    expect(memberRow).toBeTruthy();
    expect(ownerRow).toBeTruthy();
    expect(within(memberRow).getByRole("button", { name: /disable/i })).toBeTruthy();
    expect(within(ownerRow).queryByRole("button", { name: /disable/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /add employee/i }));
    fireEvent.change(screen.getByLabelText(/email address/i), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText(/initial password/i), { target: { value: "welcome-pass-123" } });
    fireEvent.change(screen.getByLabelText(/full name/i), { target: { value: "New Hire" } });

    const roleSelect = screen.getByLabelText(/^role$/i) as HTMLSelectElement;
    expect(Array.from(roleSelect.options).map((option) => option.value)).toEqual([
      "",
      "member",
      "workspace_admin",
    ]);
    fireEvent.change(roleSelect, { target: { value: "workspace_admin" } });

    fireEvent.click(screen.getByRole("button", { name: /create account/i }));

    expect(await screen.findByText(/Created new@example\.com/i)).toBeTruthy();
    const postCall = mockedAuthFetch.mock.calls.find(([url, init]) =>
      String(url).endsWith("/api/enterprise/users") && init?.method === "POST"
    );
    expect(postCall).toBeDefined();
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      email: "new@example.com",
      password: "welcome-pass-123",
      full_name: "New Hire",
      role: "workspace_admin",
    });
  });

  it("hides mutation controls for a stale cached privileged role without a fresh current identity while keeping the roster visible", async () => {
    mockApi([
      { user_id: "u-active", email: "member@example.com", role: "member", status: "active" },
      { user_id: "u-suspended", email: "suspended@example.com", role: "member", status: "suspended" },
    ]);

    renderAs("workspace_admin", { userId: null, loading: false });

    const memberRow = await screen.findByRole("row", { name: /member@example\.com/ });
    const suspendedRow = screen.getByRole("row", { name: /suspended@example\.com/ });
    expect(memberRow).toBeTruthy();
    expect(suspendedRow).toBeTruthy();
    expect(screen.queryByRole("button", { name: /add employee/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /create account/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /disable/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /enable/i })).toBeNull();
    expect(within(suspendedRow).queryByRole("button", { name: /disable/i })).toBeNull();
    expect(within(suspendedRow).queryByRole("button", { name: /enable/i })).toBeNull();
  });

  it("hides user-management controls for an unknown role while keeping the roster visible", async () => {
    mockApi([
      { user_id: "u-member", email: "member@example.com", role: "member", status: "active" },
    ]);

    renderAs("custom_role");

    const memberRow = await screen.findByRole("row", { name: /member@example\.com/ });
    expect(memberRow).toBeTruthy();
    expect(screen.queryByRole("button", { name: /add employee/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /disable/i })).toBeNull();
    expect(within(memberRow).queryByRole("button", { name: /enable/i })).toBeNull();
  });
});
