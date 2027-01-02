import React, { useCallback, useEffect, useState } from "react";
import { authFetch } from "@/lib/auth-headers";
import { useRouter } from "next/router";
import { getAuthToken } from "@/lib/identity";
import { roleLevel, useUserRole } from "@/lib/user-role";

/**
 * Admin — User Management (gap #3).
 * Team member accounts are provisioned HERE: an admin creates accounts
 * with a role, and shared account management works in any organization.
 *
 * 2026-09-08 role-journey pass: this page used to call /api/admin/users —
 * the phantom AdminUser table behind an exact-super_admin gate nobody could
 * pass. It now drives the REAL user table via /api/enterprise/users
 * (workspace_admin+) and /api/enterprise/roles for the role dropdown.
 */

type EnterpriseUser = {
  user_id: string;
  email: string;
  first_name?: string;
  last_name?: string;
  role: string;
  status: string;
  workspace_id?: string | null;
  created_at?: string;
  last_login?: string | null;
};

type RoleOption = { name: string; level: number };

const API = process.env.NEXT_PUBLIC_API_URL || "";

// Mirrors user:manage in the backend RBAC map. This is deliberately not a
// roleLevel threshold: regular admin (level 6) outranks workspace_admin
// (level 5) but is read-only for user management.
const USER_MANAGE_ROLES = new Set(["workspace_admin", "owner", "super_admin"]);

function roleCanManageUsers(role: string | null | undefined): boolean {
  const normalized = role?.trim().toLowerCase();
  return !!normalized && USER_MANAGE_ROLES.has(normalized);
}

export default function AdminUsersPage() {
  const router = useRouter();
  const { role, userId, loading: roleLoading } = useUserRole({ allowCookieAuth: true });
  const [users, setUsers] = useState<EnterpriseUser[]>([]);
  const [roles, setRoles] = useState<RoleOption[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ email: "", password: "", full_name: "", role: "" });

  const hasFreshIdentity = !roleLoading && !!userId;
  const canManageUsers = hasFreshIdentity && roleCanManageUsers(role);
  const actorLevel = roleLevel(role);
  const isRegularAdmin = role?.trim().toLowerCase() === "admin";
  const grantableRoles = canManageUsers
    ? roles.filter((r) => {
      const level = roleLevel(r.name);
      return level > 0 && level <= actorLevel;
    })
    : [];
  const canToggleUser = (u: EnterpriseUser) => {
    if (!canManageUsers) return false;
    const targetLevel = roleLevel(u.role);
    return targetLevel > 0 && targetLevel <= actorLevel;
  };

  const authHeaders = useCallback(() => ({
    "Content-Type": "application/json",
    Authorization: `Bearer ${getAuthToken() || ""}`,
  }), []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [uRes, rRes] = await Promise.all([
        authFetch(`${API}/api/enterprise/users`, { headers: authHeaders() }),
        authFetch(`${API}/api/enterprise/roles`, { headers: authHeaders() }),
      ]);
      if (uRes.status === 401 || uRes.status === 403) {
        setError("Admin access required (workspace_admin or higher). Sign in with an admin account.");
        return;
      }
      const userData = await uRes.json();
      setUsers(Array.isArray(userData) ? userData : (userData?.users ?? []));
      if (rRes.ok) {
        const roleData = await rRes.json();
        setRoles(Array.isArray(roleData) ? roleData : (roleData?.roles ?? []));
      }
    } catch (e) {
      setError(`Failed to load users: ${String(e)}`);
    } finally {
      setLoading(false);
    }
  }, [authHeaders]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!canManageUsers) setCreating(false);
  }, [canManageUsers]);

  const createUser = async () => {
    if (!canManageUsers) return;
    setNotice(null);
    setError(null);
    if (!form.email || !form.password) {
      setError("Email and initial password are required.");
      return;
    }
    try {
      const res = await authFetch(`${API}/api/enterprise/users`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          email: form.email,
          password: form.password,
          full_name: form.full_name || undefined,
          role: form.role || "member",
        }),
      });
      if (!res.ok) {
        const body = await res.text();
        setError(`Create failed (${res.status}): ${body.slice(0, 200)}`);
        return;
      }
      setNotice(`Created ${form.email}. Share the initial password; they can change it under Settings → Account.`);
      setForm({ email: "", password: "", full_name: "", role: "" });
      setCreating(false);
      load();
    } catch (e) {
      setError(`Create failed: ${String(e)}`);
    }
  };

  const toggleActive = async (u: EnterpriseUser, makeActive: boolean) => {
    if (!canToggleUser(u)) return;
    try {
      const res = await authFetch(`${API}/api/enterprise/users/${u.user_id}`, {
        method: "PATCH",
        headers: authHeaders(),
        body: JSON.stringify({ status: makeActive ? "active" : "suspended" }),
      });
      if (!res.ok) {
        const body = await res.text().catch(() => "");
        setError(`Update failed (${res.status})${body ? `: ${body.slice(0, 160)}` : ""}`);
        return;
      }
      load();
    } catch (e) {
      setError(`Update failed: ${String(e)}`);
    }
  };

  const displayName = (u: EnterpriseUser) =>
    [u.first_name, u.last_name].filter(Boolean).join(" ") || u.email;

  return (
    <div className="min-h-screen bg-background p-4 text-foreground sm:p-6 lg:p-10">
      <div className="mx-auto max-w-5xl">
        <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h1 className="text-2xl font-bold tracking-tight">User Management</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Manage access for team members in your organization by creating accounts and assigning roles.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {canManageUsers && (
              <button
                type="button"
                onClick={() => setCreating((v) => !v)}
                className="inline-flex min-h-11 items-center justify-center rounded-lg bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              >
                {creating ? "Cancel" : "+ Add employee"}
              </button>
            )}
            <button
              type="button"
              onClick={() => router.push("/dashboard")}
              className="inline-flex min-h-11 items-center justify-center rounded-lg border border-border bg-card px-4 text-sm font-medium text-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
            >
              Back
            </button>
          </div>
        </div>

        {error && (
          <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
            {error}
          </div>
        )}
        {notice && (
          <div role="status" className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-200">
            {notice}
          </div>
        )}
        {isRegularAdmin && (
          <div className="mb-4 rounded-lg border border-border bg-muted/40 p-3 text-sm text-muted-foreground">
            Ask a workspace admin to add or change employee accounts.
          </div>
        )}

        {creating && canManageUsers && (
          <div className="mb-6 grid gap-4 rounded-xl border border-border bg-card p-4 sm:grid-cols-2 sm:p-5">
            <div className="grid gap-2">
              <label htmlFor="new-user-email" className="text-sm font-medium text-foreground">
                Email address
              </label>
              <input
                id="new-user-email"
                className="min-h-11 w-full rounded-lg border border-border bg-background px-3 py-2 text-base text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                placeholder="name@example.com"
                type="email"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
              />
            </div>
            <div className="grid gap-2">
              <label htmlFor="new-user-password" className="text-sm font-medium text-foreground">
                Initial password
              </label>
              <input
                id="new-user-password"
                className="min-h-11 w-full rounded-lg border border-border bg-background px-3 py-2 text-base text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                type="password"
                autoComplete="new-password"
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </div>
            <div className="grid gap-2">
              <div className="flex items-baseline justify-between gap-2">
                <label htmlFor="new-user-full-name" className="text-sm font-medium text-foreground">
                  Full name
                </label>
                <span className="text-xs text-muted-foreground">Optional</span>
              </div>
              <input
                id="new-user-full-name"
                className="min-h-11 w-full rounded-lg border border-border bg-background px-3 py-2 text-base text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                value={form.full_name}
                onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              />
            </div>
            <div className="grid gap-2">
              <label htmlFor="new-user-role" className="text-sm font-medium text-foreground">
                Role
              </label>
              <select
                id="new-user-role"
                className="min-h-11 w-full rounded-lg border border-border bg-background px-3 py-2 text-base text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                value={form.role}
                onChange={(e) => setForm({ ...form, role: e.target.value })}
              >
                <option value="">Role (member)</option>
                {grantableRoles.map((r) => (
                  <option key={r.name} value={r.name}>{r.name}</option>
                ))}
              </select>
            </div>
            <div className="sm:col-span-2">
              <button
                type="button"
                onClick={createUser}
                className="inline-flex min-h-11 items-center justify-center rounded-lg bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              >
                Create account
              </button>
            </div>
          </div>
        )}

        {loading || users.length === 0 ? (
          <div className="rounded-xl border border-border bg-card px-4 py-8 text-center">
            <p className="break-words text-sm text-muted-foreground">
              {loading ? "Loading…" : "No users found."}
            </p>
          </div>
        ) : (
          <div className="w-full max-w-full overflow-hidden rounded-xl border border-border bg-card">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-sm">
                <thead className="bg-muted text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3 text-left font-medium">Employee</th>
                    <th className="px-4 py-3 text-left font-medium">Role</th>
                    <th className="px-4 py-3 text-left font-medium">Status</th>
                    <th className="px-4 py-3 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {users.map((u) => {
                    const active = u.status === "active";
                    return (
                      <tr key={u.user_id} className="border-t border-border bg-card transition-colors hover:bg-muted/40">
                        <td className="whitespace-nowrap px-4 py-3">
                          <div className="font-medium">{displayName(u)}</div>
                          <div className="text-xs text-muted-foreground">{u.email}</div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3">{u.role}</td>
                        <td className="whitespace-nowrap px-4 py-3">
                          <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                            active
                              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                              : "bg-muted text-muted-foreground"
                          }`}>
                            {active ? "Active" : "Disabled"}
                          </span>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-right">
                          {canToggleUser(u) && (
                            <button
                              type="button"
                              onClick={() => toggleActive(u, !active)}
                              className="inline-flex min-h-11 items-center justify-center rounded-lg border border-border bg-muted px-3 text-sm font-medium text-foreground hover:bg-muted/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                            >
                              {active ? "Disable" : "Enable"}
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
