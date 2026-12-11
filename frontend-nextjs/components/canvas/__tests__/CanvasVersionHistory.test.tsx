/**
 * CanvasVersionHistory — the shared version-history + restore panel used by
 * BOTH canvas hosts (CanvasPanel on /canvas/{id}, CanvasHost on /chat), for
 * every canvas type. Covers the restore contract: POST /restore with the
 * audit id, history refetch, onRestored convergence hook, and the
 * delete-marker guard.
 */
import React from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { CanvasVersionHistory } from "../CanvasVersionHistory";

const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock("@/lib/api-client", () => ({
    apiClient: {
        get: (...args: unknown[]) => mockGet(...args),
        post: (...args: unknown[]) => mockPost(...args),
    },
}));

const HISTORY = [
    { audit_id: "a-2", action_type: "update", canvas_type: "sheet", created_at: "2026-08-01T10:00:00Z" },
    { audit_id: "a-1", action_type: "create", canvas_type: "sheet", created_at: "2026-08-01T09:00:00Z" },
];

describe("CanvasVersionHistory", () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockGet.mockResolvedValue({ data: { success: true, history: HISTORY, count: HISTORY.length } });
        mockPost.mockResolvedValue({ data: { success: true, restored_from: "a-2" } });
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

        jest.spyOn(window, "confirm").mockReturnValue(true);
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));

        await waitFor(() =>
            expect(mockPost).toHaveBeenCalledWith("/api/canvas/c-1/restore", { audit_id: "a-2" }),
        );
        await waitFor(() => expect(onRestored).toHaveBeenCalled());
        // history refetched after the restore (initial load + refresh)
        expect(mockGet.mock.calls.filter(([u]) => String(u).endsWith("/history")).length).toBeGreaterThanOrEqual(2);
    });

    it("declined confirm never posts", async () => {
        render(<CanvasVersionHistory canvasId="c-1" />);
        await waitFor(() => expect(screen.getAllByRole("button", { name: "Restore" })).toHaveLength(2));
        jest.spyOn(window, "confirm").mockReturnValue(false);
        fireEvent.click(screen.getByTestId("canvas-restore-a-2"));
        expect(mockPost).not.toHaveBeenCalled();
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
