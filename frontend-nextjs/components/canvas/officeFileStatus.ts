const FILE_BACKED_OFFICE_COMPONENTS = new Set(["office_excel", "office_word", "office_pptx"]);

// Real file-backed Office canvases save through OfficeFileCanvas ->
// /api/v1/office/sync-update. The host's own audit/artifact version is never
// advanced by those saves, so a `vN` badge and the generic host-level "Saved"
// footer would be stale. Only suppress for the actual file-backed Office
// shapes; file-less Office stubs and ordinary canvases keep their contracts.
export function isFileBackedOfficeCanvas(state: { component?: string; data?: any } | null | undefined): boolean {
    if (!state || !FILE_BACKED_OFFICE_COMPONENTS.has(state.component || "")) return false;
    const data = state.data;
    if (!data || typeof data !== "object") return false;
    const filePath = data.file_path || data.office_file;
    return typeof filePath === "string" && filePath.trim().length > 0;
}
