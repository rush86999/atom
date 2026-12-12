/**
 * CanvasVersionHistory — the shared version-history + restore panel used by
 * BOTH canvas hosts (CanvasPanel on /canvas/{id}, CanvasHost on /chat), for
 * every canvas type. Covers the restore contract: POST /restore with the
 * audit id, history refetch, onRestored convergence hook, and the
 * delete-marker guard.
 */
import React from "react";
import { render, screen, fireEvent, waitFor, act, within } from "@testing-library/react";
import { CanvasVersionHistory } from "../CanvasVersionHistory";

const mockGet = jest.fn();
const mockPost = jest.fn();
const mockSync = jest.fn();
jest.mock("@/lib/api-client", () => ({
    apiClient: {
        get: (...args: unknown[]) => mockGet(...args),
        post: (...args: unknown[]) => mockPost(...args),
    },
}));
jest.mock("@/lib/canvasSync", () => ({
    syncCanvasFromStore: (...args: unknown[]) => mockSync(...args),
}));

const HISTORY = [
    { audit_id: "a-2", action_type: "update", canvas_type: "sheet", created_at: "2026-08-01T10:00:00Z" },
    { audit_id: "a-1", action_type: "create", canvas_type: "sheet", created_at: "2026-08-01T09:00:00Z" },
];

const VERIFIED_RESTORE = {
    success: true,
    canvas_id: "c-1",
    restored_from: "a-2",
    status: "verified",
    audit_id: "a-3",
    operation_id: "restore-1",
    verification: {
        status: "verified",
        effect: "committed",
        no_change: false,
    },
};

const DIGEST_OLD = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
const DIGEST_NEW = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";
const DIGEST_MATCH = "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824";
const DIGEST_OTHER = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
const DIGEST_MIXED = "5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8";
const DIGEST_LONG = "3f79bb7b435b05321651daefd374cdc681dc06faa65e374e38337b88ca046dea";
const DIGEST_KEEP = "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752";

describe("CanvasVersionHistory", () => {
    beforeEach(() => {
        jest.clearAllMocks();
        jest.spyOn(window, "confirm").mockReturnValue(true);
        mockGet.mockResolvedValue({ data: { success: true, history: HISTORY, count: HISTORY.length } });
        mockPost.mockResolvedValue({ data: VERIFIED_RESTORE });
        mockSync.mockResolvedValue(undefined);
    });

    it("renders entries with restore buttons", async () => {
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        expect(screen.getByText("update")).toBeInTheDocument();
        expect(screen.getByText("create")).toBeInTheDocument();
    });

    it("restore posts the audit id, refetches history, and fires onRestored", async () => {
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));

        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        await waitFor(() =>
            expect(mockPost).toHaveBeenCalledWith(
                "/api/canvas/c-1/restore",
                { audit_id: "a-2" },
                { retry: false },
            ),
        );
        await waitFor(() => expect(onRestored).toHaveBeenCalled());
        expect(mockSync).toHaveBeenCalledWith("c-1");
        // history refetched after the restore (initial load + refresh)
        expect(mockGet.mock.calls.filter(([u]) => String(u).endsWith("/history")).length).toBeGreaterThanOrEqual(2);
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("declined confirm never posts", async () => {
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        jest.spyOn(window, "confirm").mockReturnValue(false);
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("rejects an uncertain 200 without syncing or firing onRestored", async () => {
        mockPost.mockResolvedValue({
            data: {
                success: true,
                canvas_id: "c-1",
                restored_from: "a-2",
                status: "committed_unverified",
                audit_id: "a-3",
                verification: {
                    status: "unavailable",
                    effect: "committed",
                    replay: "do_not_repeat",
                },
            },
        });
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        expect(await screen.findByRole("alert")).toHaveTextContent(
            /check version history before trying again/i,
        );
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        await waitFor(() =>
            expect(mockGet.mock.calls.filter(([u]) => String(u).endsWith("/history")).length)
                .toBeGreaterThanOrEqual(2),
        );
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("accepts a verified no_change receipt with no new audit id", async () => {
        mockPost.mockResolvedValue({
            data: {
                success: true,
                canvas_id: "c-1",
                restored_from: "a-2",
                status: "no_change",
                audit_id: null,
                verification: {
                    status: "verified",
                    effect: "none",
                    no_change: true,
                },
            },
        });
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        await waitFor(() => expect(onRestored).toHaveBeenCalled());
        expect(mockSync).toHaveBeenCalledWith("c-1");
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("rejects a verified receipt for a different canvas", async () => {
        mockPost.mockResolvedValue({ data: { ...VERIFIED_RESTORE, canvas_id: "c-2" } });
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        expect(await screen.findByRole("alert")).toHaveTextContent(/could not be confirmed/i);
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("rejects a verified receipt restored from a different audit", async () => {
        mockPost.mockResolvedValue({ data: { ...VERIFIED_RESTORE, restored_from: "a-1" } });
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        expect(await screen.findByRole("alert")).toHaveTextContent(/could not be confirmed/i);
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("shows the server's refusal reason", async () => {
        mockPost.mockResolvedValue({
            data: {
                success: false,
                status: "refused",
                canvas_id: "c-1",
                restored_from: "a-2",
                audit_id: null,
                error: "Restore source was deleted",
                verification: { status: "not_attempted", effect: "none" },
            },
        });
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        expect(await screen.findByRole("alert")).toHaveTextContent("Restore source was deleted");
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
    });

    it("shows transport-error guidance and refetches history", async () => {
        mockPost.mockRejectedValue(new Error("network down"));
        const errSpy = jest.spyOn(console, "error").mockImplementation(() => {});
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        expect(await screen.findByRole("alert")).toHaveTextContent(
            /check version history before trying again/i,
        );
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        await waitFor(() =>
            expect(mockGet.mock.calls.filter(([u]) => String(u).endsWith("/history")).length)
                .toBeGreaterThanOrEqual(2),
        );
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
        errSpy.mockRestore();
    });

    it("prevents a second restore POST while the first is pending", async () => {
        let resolvePost!: (value: any) => void;
        mockPost.mockImplementation(() => new Promise((resolve) => { resolvePost = resolve; }));
        const onRestored = jest.fn();
        render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));

        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
        expect(screen.getByTestId("canvas-restore-a-2")).toBeDisabled();

        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        expect(mockPost).toHaveBeenCalledTimes(1);

        await act(async () => { resolvePost({ data: VERIFIED_RESTORE }); });
        await waitFor(() => expect(onRestored).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(screen.getByTestId("canvas-restore-a-2")).not.toBeDisabled());
        expect(mockPost).toHaveBeenCalledTimes(1);
    });

    it("ignores a restore completion after the canvas changes", async () => {
        let resolvePost!: (value: any) => void;
        mockPost.mockImplementation(() => new Promise((resolve) => { resolvePost = resolve; }));
        const onRestored = jest.fn();
        const { rerender } = render(<CanvasVersionHistory canvasId="c-1" onRestored={onRestored} />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));

        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));

        rerender(<CanvasVersionHistory canvasId="c-2" onRestored={onRestored} />);
        await waitFor(() => expect(mockGet).toHaveBeenCalledWith("/api/canvas/c-2/history"));

        await act(async () => { resolvePost({ data: VERIFIED_RESTORE }); });
        expect(onRestored).not.toHaveBeenCalled();
        expect(mockSync).not.toHaveBeenCalled();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("delete markers offer no restore button", async () => {
        mockGet.mockResolvedValue({
            data: { success: true, history: [{ audit_id: "a-d", action_type: "delete", canvas_type: "sheet" }] },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getByText("delete")).toBeInTheDocument());
        expect(screen.queryByTestId("canvas-restore-a-d")).not.toBeInTheDocument();
    });

    it("renders a metadata-only run transition without a restore control", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                count: 2,
                content_version_count: 1,
                history: [
                    {
                        audit_id: "a-run",
                        action_type: "mini_app_run",
                        canvas_type: "mini_app",
                        summary: "Mini-app run (v2 → v3)",
                        restorable: false,
                    },
                    {
                        audit_id: "a-2",
                        action_type: "update",
                        canvas_type: "mini_app",
                        summary: "Canvas content updated",
                        restorable: true,
                    },
                ],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getByText("Mini-app run (v2 → v3)")).toBeInTheDocument());
        expect(screen.queryByTestId("canvas-restore-a-run")).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-a-2")).toBeInTheDocument();
    });

    it("Versions asks for a bounded restorable list independently of the recent-event window", async () => {
        const runEvents = Array.from({ length: 50 }, (_, i) => ({
            audit_id: `run-${i}`,
            action_type: "mini_app_run",
            canvas_type: "mini_app",
            summary: `Mini-app run ${i}`,
            restorable: false,
        }));
        const versions = [
            {
                audit_id: "v-2",
                action_type: "update",
                canvas_type: "mini_app",
                summary: "Canvas content updated",
                restorable: true,
            },
            {
                audit_id: "v-1",
                action_type: "create",
                canvas_type: "mini_app",
                summary: "Canvas created/presented",
                restorable: true,
            },
        ];
        mockGet.mockImplementation((url: string) => Promise.resolve({
            data: String(url).includes("versions_only")
                ? { success: true, history: versions, count: 2, content_version_count: 2 }
                : { success: true, history: runEvents, count: 50, content_version_count: 0 },
        }));

        render(<CanvasVersionHistory canvasId="c-1" />);
        // Activity still shows the recent run events, none of which restore.
        await waitFor(() => expect(screen.getByText("Mini-app run 0")).toBeInTheDocument());
        expect(screen.queryByRole("button", { name: "Restore" })).not.toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "Versions" }));

        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        expect(mockGet).toHaveBeenCalledWith(
            "/api/canvas/c-1/history?versions_only=true&limit=50",
        );
        expect(screen.getByTestId("canvas-restore-v-2")).toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-v-1")).toBeInTheDocument();
    });

    it("ignores an older in-flight view response after the selected view changes", async () => {
        let resolveActivity!: (value: any) => void;
        let resolveVersions!: (value: any) => void;
        const activityPromise = new Promise<any>((resolve) => { resolveActivity = resolve; });
        const versionsPromise = new Promise<any>((resolve) => { resolveVersions = resolve; });
        mockGet.mockImplementation((url: string) => (
            String(url).includes("versions_only") ? versionsPromise : activityPromise
        ));

        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(mockGet).toHaveBeenCalledWith("/api/canvas/c-1/history"));

        fireEvent.click(screen.getByRole("button", { name: "Versions" }));
        await waitFor(() => expect(mockGet).toHaveBeenCalledWith(
            "/api/canvas/c-1/history?versions_only=true&limit=50",
        ));

        await act(async () => {
            resolveVersions({
                data: {
                    success: true,
                    history: [{
                        audit_id: "v-late",
                        action_type: "update",
                        canvas_type: "mini_app",
                        summary: "Canvas content updated",
                        restorable: true,
                    }],
                },
            });
        });
        await waitFor(() => expect(screen.getByTestId("canvas-restore-v-late")).toBeInTheDocument());

        // The superseded Activity response resolves after the switch; it must
        // not replace the Versions content under the selected view.
        await act(async () => {
            resolveActivity({
                data: {
                    success: true,
                    history: [{
                        audit_id: "run-stale",
                        action_type: "mini_app_run",
                        canvas_type: "mini_app",
                        summary: "Stale run event",
                        restorable: false,
                    }],
                },
            });
        });
        await waitFor(() => expect(screen.queryByText("Stale run event")).not.toBeInTheDocument());
        expect(screen.getByTestId("canvas-restore-v-late")).toBeInTheDocument();
    });

    it("renders capability_edit as a collapsed Table edit and expands changed cells", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-1",
                    user_id: "u-7",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    summary: "Canvas capability_edit",
                    restorable: true,
                    details: {
                        revision: 2,
                        user_id: "spoof-detail-user",
                        audit_id: "spoof-detail-audit",
                        edits: [{
                            row: 2,
                            column: "Amount",
                            before: "75",
                            after: "110",
                            changed: true,
                            already_satisfied: false,
                            user_id: "spoof-cell-user",
                            audit_id: "spoof-cell-audit",
                        }],
                        content: { Amount: "110", secret: "raw content" },
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        await waitFor(() => expect(screen.getByText("Table edit")).toBeInTheDocument());
        expect(screen.queryByText("CAPABILITY_EDIT")).not.toBeInTheDocument();
        expect(screen.queryByText("Canvas capability_edit")).not.toBeInTheDocument();

        const summary = screen.getByText("1 cell changed · Revision 2");
        const details = summary.closest("details");
        expect(details).not.toHaveAttribute("open");

        fireEvent.click(summary);
        expect(details).toContainElement(screen.getByText("Row 2"));
        expect(details).toContainElement(screen.getByText("Column Amount"));
        expect(screen.getByText("75 → 110")).toBeInTheDocument();
        expect(screen.getByText("Edited by: u-7")).toBeInTheDocument();
        expect(screen.getByText("Audit ID: edit-1")).toBeInTheDocument();
        expect(screen.queryByText(/spoof/)).not.toBeInTheDocument();
        expect(screen.queryByText(/raw content/)).not.toBeInTheDocument();
        expect(screen.queryByText(/secret/)).not.toBeInTheDocument();
    });

    it("ignores user and audit IDs nested in capability edit details and cells", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-top",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    restorable: true,
                    details: {
                        revision: 1,
                        user_id: "spoof-detail-user",
                        audit_id: "spoof-detail-audit",
                        edits: [{
                            row: 1,
                            column: "A",
                            before: "1",
                            after: "2",
                            changed: true,
                            user_id: "spoof-cell-user",
                            audit_id: "spoof-cell-audit",
                        }],
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const summary = await screen.findByText("1 cell changed · Revision 1");
        fireEvent.click(summary);

        expect(screen.getByText("Audit ID: edit-top")).toBeInTheDocument();
        expect(screen.queryByText(/Edited by/)).not.toBeInTheDocument();
        expect(screen.queryByText(/spoof/)).not.toBeInTheDocument();
    });

    it("summarizes and lists multiple changes while keeping falsy values distinct", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-many",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    restorable: true,
                    details: {
                        revision: 3,
                        edits: [
                            { row: 1, column: "Name", before: "", after: "Ada", changed: true },
                            { row: 2, column: "Amount", before: 0, after: false, changed: true },
                            { row: 3, column: "Note", before: null, after: "", changed: true },
                        ],
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const summary = await screen.findByText("3 cells changed · Revision 3");
        fireEvent.click(summary);

        expect(screen.getByText("Row 1")).toBeInTheDocument();
        expect(screen.getByText("Column Name")).toBeInTheDocument();
        expect(screen.getByText('"" → Ada')).toBeInTheDocument();
        expect(screen.getByText("Row 2")).toBeInTheDocument();
        expect(screen.getByText("Column Amount")).toBeInTheDocument();
        expect(screen.getByText("0 → false")).toBeInTheDocument();
        expect(screen.getByText("Row 3")).toBeInTheDocument();
        expect(screen.getByText("Column Note")).toBeInTheDocument();
        expect(screen.getByText('null → ""')).toBeInTheDocument();
    });

    it("skips unchanged and malformed edit records", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-mixed",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    restorable: true,
                    details: {
                        revision: 4,
                        edits: [
                            { row: 2, column: "Amount", before: "75", after: "110", changed: true },
                            { row: 3, column: "Status", before: "same", after: "same", changed: false },
                            { row: 0, column: "Zero", before: "a", after: "b", changed: true },
                            { row: -1, column: "Negative", before: "a", after: "b", changed: true },
                            { row: 2.5, column: "Fractional", before: "a", after: "b", changed: true },
                            { row: "4", column: "StringRow", before: "a", after: "b", changed: true },
                            { row: 4, column: "", before: "a", after: "b", changed: true },
                            { row: 5, before: "a", after: "b", changed: true },
                            null,
                            { row: 6, column: "Object", before: { secret: "raw" }, after: "y", changed: true },
                            { row: 7, column: "NoBefore", after: "y", changed: true },
                        ],
                        content: { secret: "raw content" },
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const summary = await screen.findByText("1 cell changed · Revision 4");
        fireEvent.click(summary);

        expect(screen.getByText("Row 2")).toBeInTheDocument();
        expect(screen.getByText("Column Amount")).toBeInTheDocument();
        expect(screen.getByText("75 → 110")).toBeInTheDocument();
        expect(screen.queryByText("Column Status")).not.toBeInTheDocument();
        expect(screen.queryByText("Column Zero")).not.toBeInTheDocument();
        expect(screen.queryByText("Column Negative")).not.toBeInTheDocument();
        expect(screen.queryByText("Column Fractional")).not.toBeInTheDocument();
        expect(screen.queryByText("Column StringRow")).not.toBeInTheDocument();
        expect(screen.queryByText("Row 4")).not.toBeInTheDocument();
        expect(screen.queryByText("Row 5")).not.toBeInTheDocument();
        expect(screen.queryByText("Column Object")).not.toBeInTheDocument();
        expect(screen.queryByText("Column NoBefore")).not.toBeInTheDocument();
        expect(screen.queryByText(/raw/)).not.toBeInTheDocument();
    });

    it("falls back to the legacy summary when edit details are unavailable", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "legacy-edit",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    summary: "Canvas capability_edit",
                    restorable: true,
                    details: { content: { A: 1 } },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        await waitFor(() => expect(screen.getByText("Table edit")).toBeInTheDocument());
        expect(screen.getByText("Canvas capability_edit")).toBeInTheDocument();
        expect(screen.queryByText(/cell changed/)).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-legacy-edit")).toBeInTheDocument();
    });

    it("falls back to the legacy summary when no edit record is valid", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-invalid",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    summary: "Canvas capability_edit",
                    restorable: true,
                    details: {
                        revision: 6,
                        user_id: "spoof-detail-user",
                        audit_id: "spoof-detail-audit",
                        edits: [
                            { row: 0, column: "A", before: "1", after: "2", changed: true },
                            { row: 1, column: "", before: "1", after: "2", changed: true },
                            { row: 2, column: "B", before: "1", after: "2", changed: false },
                        ],
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        await waitFor(() => expect(screen.getByText("Table edit")).toBeInTheDocument());
        expect(screen.getByText("Canvas capability_edit")).toBeInTheDocument();
        expect(screen.queryByText(/cell changed/)).not.toBeInTheDocument();
        expect(screen.queryByText(/0 cells/)).not.toBeInTheDocument();
        expect(screen.queryByText(/spoof/)).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-edit-invalid")).toBeInTheDocument();
    });

    it("expanding capability edit details does not post", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "edit-safe",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    restorable: true,
                    details: {
                        revision: 5,
                        edits: [{ row: 1, column: "A", before: "1", after: "2", changed: true }],
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const summary = await screen.findByText("1 cell changed · Revision 5");
        expect(summary.closest("details")).not.toHaveAttribute("open");
        fireEvent.click(summary);
        expect(screen.getByText("Row 1")).toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("shows a saved edit assessment and a matching approved assessment as historical only", async () => {
        const editReview = {
            execution_id: "exec-old",
            canvas_revision: 2,
            assessment_content_sha256: DIGEST_OLD,
            assessments: [{
                subject_id: "row-1",
                decision: "keep",
                basis: ["within budget", "policy 7"],
            }],
        };
        const approvedReview = {
            execution_id: "exec-new",
            canvas_revision: 9,
            assessment_content_sha256: DIGEST_NEW,
            assessments: [{
                subject_id: "row-2",
                decision: "approve",
                basis: ["review complete"],
            }],
        };
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [
                    {
                        audit_id: "approved-1",
                        user_id: "approver-1",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-new",
                            assessment_content_sha256: DIGEST_NEW,
                            content: { assessment_review: approvedReview },
                        },
                    },
                    {
                        audit_id: "edit-1",
                        user_id: "editor-1",
                        action_type: "capability_edit",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            revision: 20,
                            edits: [{
                                row: 1,
                                column: "Amount",
                                before: "1",
                                after: "2",
                                changed: true,
                            }],
                            content: { assessment_review: editReview },
                        },
                    },
                ],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const saved = await screen.findByText("Saved assessment");
        const approved = screen.getByText("Approved assessment");
        const savedDetails = saved.closest("details");
        const approvedDetails = approved.closest("details");
        expect(savedDetails).not.toHaveAttribute("open");
        expect(approvedDetails).not.toHaveAttribute("open");

        fireEvent.click(saved);

        expect(savedDetails).toHaveAttribute("open");
        expect(screen.getByText("Historical record only. An edit can carry an older assessment.")).toBeInTheDocument();
        expect(screen.getByText("Execution ID: exec-old")).toBeInTheDocument();
        expect(screen.getByText("Assessment source revision: 2")).toBeInTheDocument();
        expect(screen.getByText(`Digest: ${DIGEST_OLD}`)).toBeInTheDocument();
        expect(screen.getByText("Subject: row-1")).toBeInTheDocument();
        expect(screen.getByText("Decision: keep")).toBeInTheDocument();
        expect(screen.getByText(/Basis: within budget · policy 7/)).toBeInTheDocument();
        expect(screen.getByText("1 cell changed · Revision 20")).toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-edit-1")).toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();

        fireEvent.click(approved);

        expect(approvedDetails).toHaveAttribute("open");
        expect(screen.getByText("Historical record only. Check the current assessment before acting.")).toBeInTheDocument();
        expect(screen.getByText("Execution ID: exec-new")).toBeInTheDocument();
        expect(screen.getByText("Assessment source revision: 9")).toBeInTheDocument();
        expect(screen.getByText(`Digest: ${DIGEST_NEW}`)).toBeInTheDocument();
        expect(screen.getByText("Approver: approver-1")).toBeInTheDocument();
        expect(screen.getByText("Audit ID: approved-1")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-2")).toBeInTheDocument();
        expect(screen.getByText("Decision: approve")).toBeInTheDocument();
        expect(screen.getByText("Basis: review complete")).toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-approved-1")).toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("rejects mismatched or malformed approvals and reviews without raw JSON", async () => {
        const validReview = {
            execution_id: "exec-match",
            canvas_revision: 3,
            assessment_content_sha256: DIGEST_MATCH,
            assessments: [{
                subject_id: "row-1",
                decision: "pass",
                basis: ["ok"],
            }],
        };
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [
                    {
                        audit_id: "mismatch-exec",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-other",
                            assessment_content_sha256: DIGEST_MATCH,
                            content: { assessment_review: validReview },
                        },
                    },
                    {
                        audit_id: "mismatch-digest",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-match",
                            assessment_content_sha256: DIGEST_OTHER,
                            content: { assessment_review: validReview },
                        },
                    },
                    {
                        audit_id: "boolean-exec-approval",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: true,
                            assessment_content_sha256: DIGEST_MATCH,
                            content: {
                                assessment_review: {
                                    ...validReview,
                                    execution_id: true,
                                },
                            },
                        },
                    },
                    {
                        audit_id: "numeric-exec-approval",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: 42,
                            assessment_content_sha256: DIGEST_MATCH,
                            content: {
                                assessment_review: {
                                    ...validReview,
                                    execution_id: 42,
                                },
                            },
                        },
                    },
                    {
                        audit_id: "boolean-digest-approval",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-match",
                            assessment_content_sha256: true,
                            content: {
                                assessment_review: {
                                    ...validReview,
                                    assessment_content_sha256: true,
                                },
                            },
                        },
                    },
                    {
                        audit_id: "numeric-digest-approval",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-numeric",
                            assessment_content_sha256: 123456,
                            content: {
                                assessment_review: {
                                    ...validReview,
                                    execution_id: "exec-numeric",
                                    assessment_content_sha256: 123456,
                                },
                            },
                        },
                    },
                    {
                        audit_id: "short-digest-approval",
                        action_type: "capability_assessment_approved",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            execution_id: "exec-short",
                            assessment_content_sha256: "abc123",
                            content: {
                                assessment_review: {
                                    ...validReview,
                                    execution_id: "exec-short",
                                    assessment_content_sha256: "abc123",
                                },
                            },
                        },
                    },
                    {
                        audit_id: "bad-review",
                        action_type: "capability_edit",
                        canvas_type: "sheet",
                        summary: "Canvas capability_edit",
                        restorable: true,
                        details: {
                            revision: 1,
                            content: { assessment_review: "not an object" },
                        },
                    },
                    {
                        audit_id: "mixed-review",
                        action_type: "capability_edit",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            revision: 2,
                            edits: [{
                                row: 2,
                                column: "B",
                                before: "3",
                                after: "4",
                                changed: true,
                            }],
                            content: {
                                assessment_review: {
                                    execution_id: "exec-mixed",
                                    canvas_revision: 2,
                                    assessment_content_sha256: DIGEST_MIXED,
                                    assessments: [
                                        null,
                                        { subject_id: "", decision: "ignored", basis: [] },
                                        { subject_id: "row-good", decision: "keep", basis: ["reason"] },
                                    ],
                                },
                            },
                        },
                    },
                ],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        await waitFor(() => expect(screen.getByText("Saved assessment")).toBeInTheDocument());
        expect(screen.queryByText("Approved assessment")).not.toBeInTheDocument();
        expect(screen.getByText("Canvas capability_edit")).toBeInTheDocument();

        fireEvent.click(screen.getByText("Saved assessment"));

        expect(screen.getByText("Execution ID: exec-mixed")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-good")).toBeInTheDocument();
        expect(screen.getByText("Decision: keep")).toBeInTheDocument();
        expect(screen.queryByText(/ignored/)).not.toBeInTheDocument();
        expect(screen.queryByText(/assessment_review/)).not.toBeInTheDocument();
        expect(screen.queryByText(/not an object/)).not.toBeInTheDocument();
        expect(screen.queryByText("Subject: row-1")).not.toBeInTheDocument();
        expect(screen.getByText("1 cell changed · Revision 2")).toBeInTheDocument();
    });

    it("pages assessments in groups of eight and can return after row nine", async () => {
        const longSubject = `subject-${"x".repeat(260)}`;
        const assessments = Array.from({ length: 10 }, (_, index) => ({
            subject_id: index === 0 ? longSubject : `row-${index + 1}`,
            decision: "keep",
            basis: ["one", "two", "three", "four", "five", "six"],
        }));
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "long-edit",
                    action_type: "capability_edit",
                    canvas_type: "sheet",
                    restorable: true,
                    details: {
                        revision: 1,
                        edits: [{
                            row: 1,
                            column: "A",
                            before: "1",
                            after: "2",
                            changed: true,
                        }],
                        content: {
                            assessment_review: {
                                execution_id: "exec-long",
                                canvas_revision: 1,
                                assessment_content_sha256: DIGEST_LONG,
                                assessments,
                            },
                        },
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const summary = await screen.findByText("Saved assessment");
        const details = summary.closest("details");
        expect(details).not.toBeNull();
        expect(details).not.toHaveAttribute("open");
        fireEvent.click(summary);

        const previous = screen.getByRole("button", { name: "Previous" });
        const next = screen.getByRole("button", { name: "Next" });
        expect(previous).toHaveAttribute("type", "button");
        expect(next).toHaveAttribute("type", "button");
        expect(previous).toBeDisabled();
        expect(next).not.toBeDisabled();
        expect(within(details as HTMLElement).getAllByRole("listitem")).toHaveLength(8);
        expect(screen.getByText("Showing 1–8 of 10 assessments.")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-2")).toBeInTheDocument();
        expect(screen.queryByText("Subject: row-9")).not.toBeInTheDocument();
        expect(screen.getAllByText(/and 2 more/)).toHaveLength(8);
        expect(screen.getAllByText("Long text shortened.")).toHaveLength(1);
        expect(screen.queryByText(longSubject)).not.toBeInTheDocument();
        expect(screen.getByText(/Subject: subject-x+/)).toBeInTheDocument();

        fireEvent.click(next);

        expect(within(details as HTMLElement).getAllByRole("listitem")).toHaveLength(2);
        expect(screen.getByText("Showing 9–10 of 10 assessments.")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-9")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-10")).toBeInTheDocument();
        expect(screen.queryByText("Subject: row-2")).not.toBeInTheDocument();
        expect(screen.queryByText(/Subject: subject-x+/)).not.toBeInTheDocument();
        expect(previous).not.toBeDisabled();
        expect(next).toBeDisabled();

        fireEvent.click(previous);

        expect(within(details as HTMLElement).getAllByRole("listitem")).toHaveLength(8);
        expect(screen.getByText("Showing 1–8 of 10 assessments.")).toBeInTheDocument();
        expect(screen.getByText("Subject: row-2")).toBeInTheDocument();
        expect(screen.queryByText("Subject: row-9")).not.toBeInTheDocument();
        expect(previous).toBeDisabled();
        expect(next).not.toBeDisabled();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("keeps edit details, restore, and text previews working beside assessments", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [
                    {
                        audit_id: "edit-keep",
                        user_id: "editor-9",
                        action_type: "capability_edit",
                        canvas_type: "sheet",
                        restorable: true,
                        details: {
                            revision: 4,
                            edits: [{
                                row: 3,
                                column: "C",
                                before: "a",
                                after: "b",
                                changed: true,
                            }],
                            content: {
                                assessment_review: {
                                    execution_id: "exec-keep",
                                    canvas_revision: 1,
                                    assessment_content_sha256: DIGEST_KEEP,
                                    assessments: [{
                                        subject_id: "row-3",
                                        decision: "keep",
                                        basis: ["ok"],
                                    }],
                                },
                            },
                        },
                    },
                    {
                        audit_id: "text-keep",
                        user_id: "editor-10",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: "plain body" },
                    },
                ],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const editSummary = await screen.findByText("1 cell changed · Revision 4");
        fireEvent.click(editSummary);
        expect(screen.getByText("Row 3")).toBeInTheDocument();
        expect(screen.getByText("Column C")).toBeInTheDocument();
        expect(screen.getByText("a → b")).toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-edit-keep")).toBeInTheDocument();

        const preview = screen.getByTestId("canvas-preview-text-keep");
        fireEvent.click(preview);
        expect(screen.getByText("plain body")).toBeInTheDocument();

        const assessment = screen.getByText("Saved assessment");
        expect(assessment.closest("details")).not.toHaveAttribute("open");
        fireEvent.click(assessment);
        expect(screen.getByText("Subject: row-3")).toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-text-keep")).toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("previews saved plain text lazily in Activity with top-level IDs only", async () => {
        const body = "# Heading\n\n<b>not bold</b>\n  indented";
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [{
                    audit_id: "text-1",
                    user_id: "user-top",
                    action_type: "update",
                    canvas_type: "document",
                    summary: "Canvas content updated",
                    restorable: true,
                    details: {
                        user_id: "spoof-user",
                        audit_id: "spoof-audit",
                        content: body,
                    },
                }],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        const toggle = await screen.findByTestId("canvas-preview-text-1");
        expect(toggle).toHaveAttribute("aria-expanded", "false");
        expect(screen.queryByText(/not bold/)).not.toBeInTheDocument();
        expect(screen.queryByText("No saved text.")).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-text-1")).toBeInTheDocument();

        fireEvent.click(toggle);

        expect(toggle).toHaveAttribute("aria-expanded", "true");
        const previewBody = document.querySelector(".whitespace-pre-wrap");
        expect(previewBody).not.toBeNull();
        expect(previewBody?.textContent).toBe(body);
        expect(previewBody?.querySelector("b")).toBeNull();
        expect(previewBody).toHaveClass("whitespace-pre-wrap", "break-words", "max-h-48", "overflow-auto");
        expect(screen.getByText("Edited by: user-top")).toBeInTheDocument();
        expect(screen.getByText("Audit ID: text-1")).toBeInTheDocument();
        expect(screen.queryByText(/spoof/)).not.toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("previews data fallbacks and envelopes in Versions and switches records", async () => {
        mockGet.mockImplementation((url: string) => Promise.resolve({
            data: String(url).includes("versions_only")
                ? {
                    success: true,
                    history: [
                        {
                            audit_id: "v-data",
                            action_type: "update",
                            canvas_type: "markdown",
                            restorable: true,
                            details: { data: "older data body" },
                        },
                        {
                            audit_id: "v-envelope",
                            action_type: "create",
                            canvas_type: "docs",
                            restorable: true,
                            details: { data: { content: "nested envelope body" } },
                        },
                        {
                            audit_id: "v-content-envelope",
                            action_type: "update",
                            canvas_type: "code",
                            restorable: true,
                            details: { content: { content: "content envelope body" } },
                        },
                    ],
                }
                : { success: true, history: [] },
        }));
        render(<CanvasVersionHistory canvasId="c-1" />);
        fireEvent.click(screen.getByRole("button", { name: "Versions" }));

        await waitFor(() => expect(screen.getByTestId("canvas-preview-v-data")).toBeInTheDocument());
        expect(screen.getAllByRole("button", { name: "Preview saved text" })).toHaveLength(3);

        fireEvent.click(screen.getByTestId("canvas-preview-v-data"));
        expect(screen.getByText("older data body")).toBeInTheDocument();

        fireEvent.click(screen.getByTestId("canvas-preview-v-envelope"));
        expect(screen.getByText("nested envelope body")).toBeInTheDocument();
        expect(screen.queryByText("older data body")).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-preview-v-data")).toHaveAttribute("aria-expanded", "false");

        fireEvent.click(screen.getByTestId("canvas-preview-v-content-envelope"));
        expect(screen.getByText("content envelope body")).toBeInTheDocument();
        expect(screen.queryByText("nested envelope body")).not.toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("renders an explicit empty state and resets expansion when switching views", async () => {
        mockGet.mockImplementation((url: string) => Promise.resolve({
            data: String(url).includes("versions_only")
                ? {
                    success: true,
                    history: [{
                        audit_id: "text-v",
                        action_type: "update",
                        canvas_type: "markdown",
                        restorable: true,
                        details: { content: "versions body" },
                    }],
                }
                : {
                    success: true,
                    history: [{
                        audit_id: "text-empty",
                        action_type: "create",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: "" },
                    }],
                },
        }));
        render(<CanvasVersionHistory canvasId="c-1" />);

        const activityToggle = await screen.findByTestId("canvas-preview-text-empty");
        expect(screen.queryByText("No saved text.")).not.toBeInTheDocument();
        fireEvent.click(activityToggle);
        expect(screen.getByText("No saved text.")).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "Versions" }));
        await waitFor(() => expect(screen.getByTestId("canvas-preview-text-v")).toBeInTheDocument());
        expect(screen.queryByText("No saved text.")).not.toBeInTheDocument();
        expect(screen.queryByText("versions body")).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-preview-text-v")).toHaveAttribute("aria-expanded", "false");

        fireEvent.click(screen.getByTestId("canvas-preview-text-v"));
        expect(screen.getByText("versions body")).toBeInTheDocument();
        expect(screen.queryByText("No saved text.")).not.toBeInTheDocument();
    });

    it("skips nontext, capability edits, malformed bodies, and bad types", async () => {
        mockGet.mockResolvedValue({
            data: {
                success: true,
                history: [
                    {
                        audit_id: "sheet-body",
                        action_type: "update",
                        canvas_type: "sheet",
                        restorable: true,
                        details: { content: "sheet secret" },
                    },
                    {
                        audit_id: "cap-body",
                        action_type: "capability_edit",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: "capability secret" },
                    },
                    {
                        audit_id: "bad-type",
                        action_type: "update",
                        canvas_type: 123,
                        restorable: true,
                        details: { content: "bad type body" },
                    },
                    {
                        audit_id: "blank-type",
                        action_type: "update",
                        canvas_type: "   ",
                        restorable: true,
                        details: { content: "blank type body" },
                    },
                    {
                        audit_id: "missing-type",
                        action_type: "update",
                        restorable: true,
                        details: { content: "missing type body" },
                    },
                    {
                        audit_id: "bad-content",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: 42 },
                    },
                    {
                        audit_id: "bad-data",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: { data: { nested: "value" } },
                    },
                    {
                        audit_id: "missing-body",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: {},
                    },
                    {
                        audit_id: "content-null",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: null, data: "fallback should not appear" },
                    },
                    {
                        audit_id: "bad-details",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: true,
                        details: "details secret",
                    },
                    {
                        audit_id: "not-restorable",
                        action_type: "update",
                        canvas_type: "document",
                        restorable: false,
                        details: { content: "not restorable body" },
                    },
                    {
                        audit_id: "no-action",
                        canvas_type: "document",
                        restorable: true,
                        details: { content: "missing action body" },
                    },
                    {
                        audit_id: "valid-alias",
                        action_type: "update",
                        canvas_type: "generic",
                        restorable: true,
                        details: { data: "alias body" },
                    },
                    null,
                ],
            },
        });
        render(<CanvasVersionHistory canvasId="c-1" />);

        await waitFor(() => expect(screen.getByTestId("canvas-preview-valid-alias")).toBeInTheDocument());
        expect(screen.getAllByRole("button", { name: "Preview saved text" })).toHaveLength(1);
        expect(screen.queryByText(/secret/)).not.toBeInTheDocument();
        expect(screen.queryByText(/fallback should not appear/)).not.toBeInTheDocument();
        expect(screen.queryByText(/not restorable body/)).not.toBeInTheDocument();
        expect(screen.queryByText(/missing action body/)).not.toBeInTheDocument();
        expect(screen.queryByText(/blank type body/)).not.toBeInTheDocument();
        expect(screen.queryByText(/missing type body/)).not.toBeInTheDocument();
        expect(screen.getByTestId("canvas-restore-valid-alias")).toBeInTheDocument();

        fireEvent.click(screen.getByTestId("canvas-preview-valid-alias"));
        expect(screen.getByText("alias body")).toBeInTheDocument();
        expect(mockPost).not.toHaveBeenCalled();
    });

    it("shows the empty message when the canvas has no history", async () => {
        mockGet.mockResolvedValue({ data: { success: true, history: [] } });
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getByText("No history available.")).toBeInTheDocument());
    });

    it("a failed restore does not fire onRestored", async () => {
        mockPost.mockRejectedValue(new Error("boom"));
        const onRestored = jest.fn();
        const errSpy = jest.spyOn(console, "error").mockImplementation(() => {});
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        jest.spyOn(window, "confirm").mockReturnValue(true);
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        await waitFor(() => expect(errSpy).toHaveBeenCalled());
        expect(onRestored).not.toHaveBeenCalled();
        errSpy.mockRestore();
    });
});
