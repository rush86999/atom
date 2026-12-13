const REVISION = "1e02e1384baa9af5c53d37b0ab7d993ff1f87182";
const SAMPLE_FILE_NAME = "atom_sample_1e02e1384baa.csv";
const SAMPLE_SHEET = "atom_sample_1e02e1384baa";
const SAMPLE_DATASET_NAME = "upload_atom_sample_1e02e1384baa__atom_sample_1e02e1384baa";
const SAMPLE_ROW_COUNT = 5;
const SAMPLE_COLUMN = "Price";

const SAMPLE_QUOTE_CSV = `Item,Price,Currency,Status,Qualification
CNC press brake package,84500.00,USD,Approved,licensed
Fiber laser cutter,128000.00,USD,Approved,licensed
Plasma cutter,18900.00,USD,Approved,licensed
Press brake die set,1250.00,USD,Approved,licensed
Laser nozzle pack,340.00,USD,Approved,licensed
`;

const UPLOAD_TIMEOUT_MS = 60_000;
const SOURCES_TIMEOUT_MS = 15_000;
const ASSIGNMENT_TIMEOUT_MS = 60_000;
const SOURCE_ATTEMPTS = 6;

const apiUrl = (path: string) =>
  `${(process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "")}${path}`;

function authHeaders(): Record<string, string> {
  const token =
    typeof localStorage === "undefined"
      ? null
      : localStorage.getItem("token") || localStorage.getItem("auth_token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request<T>(url: string, init: RequestInit, timeoutMs: number): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    if (!response.ok) throw new Error("Request failed");
    return (await response.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

function matchesSampleSource(
  value: unknown,
  expectedExternalId: string
): value is Record<string, unknown> {
  if (!value || typeof value !== "object") return false;
  const s = value as Record<string, unknown>;
  return (
    s.file_name === SAMPLE_FILE_NAME &&
    s.source_version === REVISION &&
    s.kind === "workbook" &&
    s.source === "upload" &&
    s.external_id === expectedExternalId &&
    s.sheet === SAMPLE_SHEET &&
    s.dataset_name === SAMPLE_DATASET_NAME &&
    s.row_count === SAMPLE_ROW_COUNT &&
    Array.isArray(s.columns) &&
    s.columns.includes(SAMPLE_COLUMN)
  );
}

async function findSampleSource(expectedExternalId: string): Promise<Record<string, unknown>> {
  for (let attempt = 0; attempt < SOURCE_ATTEMPTS; attempt += 1) {
    if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, 1000));
    const sources = await request<unknown[]>(
      apiUrl(`/api/assignments/sources?query=${encodeURIComponent(SAMPLE_FILE_NAME)}&limit=20`),
      { method: "GET", headers: authHeaders(), credentials: "include" },
      SOURCES_TIMEOUT_MS
    );
    const matches = sources.filter((source) =>
      matchesSampleSource(source, expectedExternalId)
    );
    if (matches.length === 1) return matches[0];
    if (matches.length > 1) throw new Error("Duplicate sources");
  }
  throw new Error("Source not found");
}

export async function createBrowserSample(): Promise<string> {
  try {
    const form = new FormData();
    form.append("file", new Blob([SAMPLE_QUOTE_CSV], { type: "text/csv" }), SAMPLE_FILE_NAME);
    const upload = await request<{ id: string }>(
      apiUrl("/api/documents/upload"),
      { method: "POST", headers: authHeaders(), body: form, credentials: "include" },
      UPLOAD_TIMEOUT_MS
    );
    if (typeof upload.id !== "string" || upload.id.trim() === "") throw new Error("Upload failed");

    const expectedExternalId = `atom-sample:${upload.id}`;
    const sampleSource = await findSampleSource(expectedExternalId);
    const objective = "Sum Price for the sample quote sheet";
    const assignmentPayload = {
      objective,
      sources: [{
        kind: sampleSource.kind,
        dataset_name: sampleSource.dataset_name,
        source: sampleSource.source,
        external_id: sampleSource.external_id,
        source_version: sampleSource.source_version,
        sheet: sampleSource.sheet,
      }],
      deliverables: [{ kind: "document", description: objective }],
      calculation: { aggregate: { operation: "sum", value_column: SAMPLE_COLUMN } },
      task_context: { business_category: "sales", qualification: "sample" },
      idempotency_key: `sample-browser-v2:${REVISION}`,
    };
    const assignment = await request<{ run_id: string }>(
      apiUrl("/api/assignments"),
      {
        method: "POST",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify(assignmentPayload),
        credentials: "include",
      },
      ASSIGNMENT_TIMEOUT_MS
    );
    if (typeof assignment.run_id !== "string" || assignment.run_id.trim() === "") {
      throw new Error("Assignment failed");
    }
    return assignment.run_id;
  } catch {
    throw new Error("Failed to create browser sample");
  }
}
