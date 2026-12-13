/**
 * @jest-environment jsdom
 */
import { createHash } from 'crypto';
import { createBrowserSample } from '../browser-sample';

const SHA = '1e02e1384baa9af5c53d37b0ab7d993ff1f87182';
const DECOY_BEFORE = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
const DECOY_AFTER = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
const RUN_ID = '9b2f6b1a-7c4d-4e2f-8a1b-3c5d7e9f1a2b';
const DOCUMENT_ID = 'doc1';
const DECOY_DOCUMENT_ID = 'doc1-decoy';
const SAMPLE_FILE = 'atom_sample_1e02e1384baa.csv';
const SAMPLE_SHEET = 'atom_sample_1e02e1384baa';
const SAMPLE_DATASET = 'upload_atom_sample_1e02e1384baa__atom_sample_1e02e1384baa';
const LEGACY_FILE = 'sample_quote.csv';
const LEGACY_SHEET = 'sample_quote';
const LEGACY_DATASET = 'upload_sample_quote__sample_quote';
const SOURCES_URL = `/api/assignments/sources?query=${SAMPLE_FILE}&limit=20`;
const COLUMNS = ['Item', 'Price', 'Currency', 'Status', 'Qualification'];
const originalFetch = (globalThis as any).fetch;
const originalFormData = (globalThis as any).FormData;

type FormEntry = { name: string; blob: Blob; filename?: string };
let formEntries: FormEntry[] = [];

class FormDataStub {
  append(name: string, blob: Blob, filename?: string) {
    formEntries.push({ name, blob, filename });
  }
}

function json(body: unknown, ok = true, status = ok ? 200 : 500) {
  return { ok, status, json: async () => body };
}

function source(version: string, externalId: string) {
  return {
    filename: SAMPLE_FILE,
    file_name: SAMPLE_FILE,
    source_version: version,
    kind: 'workbook',
    source: 'upload',
    external_id: externalId,
    sheet: SAMPLE_SHEET,
    dataset_name: SAMPLE_DATASET,
    row_count: 5,
    columns: COLUMNS,
  };
}

function sampleSource(externalId: string) {
  return source(SHA, externalId);
}

function legacySource() {
  return {
    filename: LEGACY_FILE,
    file_name: LEGACY_FILE,
    source_version: SHA,
    kind: 'workbook',
    source: 'upload',
    external_id: `sha1:${SHA}`,
    sheet: LEGACY_SHEET,
    dataset_name: LEGACY_DATASET,
    row_count: 5,
    columns: COLUMNS,
  };
}

function urlOf(input: any) {
  const raw = typeof input === 'string' || input instanceof URL ? String(input) : input.url;
  const url = new URL(raw, 'http://test.local');
  return url.pathname + url.search;
}

function methodOf(input: any, init?: any) {
  return String(init?.method ?? input?.method ?? 'GET').toUpperCase();
}

function callsTo(fetchMock: jest.Mock, method: string, url: string) {
  return fetchMock.mock.calls.filter(
    ([input, init]) => methodOf(input, init) === method && urlOf(input) === url,
  );
}

function bodyOf(call: any[]) {
  const raw = call[1].body;
  return typeof raw === 'string' ? JSON.parse(raw) : raw;
}

async function sha1(blob: Blob) {
  return createHash('sha1')
    .update(new Uint8Array(await blob.arrayBuffer()))
    .digest('hex');
}

function mockSuccessfulFlow(createResponse = json({ run_id: RUN_ID })) {
  const fetchMock = jest.fn(async (input: any, init?: any) => {
    const method = methodOf(input, init);
    const url = urlOf(input);

    if (method === 'POST' && url === '/api/documents/upload') {
      return json({ id: DOCUMENT_ID });
    }
    if (method === 'GET' && url === SOURCES_URL) {
      return json([
        source(DECOY_BEFORE, `sha1:${DECOY_BEFORE}`),
        legacySource(),
        sampleSource(`atom-sample:${SHA}`),
        sampleSource(`atom-sample:${DECOY_DOCUMENT_ID}`),
        sampleSource(`atom-sample:${DOCUMENT_ID}`),
        source(DECOY_AFTER, `sha1:${DECOY_AFTER}`),
      ]);
    }
    if (method === 'POST' && url === '/api/assignments') {
      return createResponse;
    }
    throw new Error(`Unexpected request: ${method} ${url}`);
  });

  (globalThis as any).fetch = fetchMock;
  return fetchMock;
}

beforeEach(() => {
  formEntries = [];
  (globalThis as any).FormData = FormDataStub;
});

afterEach(() => {
  (globalThis as any).FormData = originalFormData;
  if (originalFetch === undefined) {
    delete (globalThis as any).fetch;
  } else {
    (globalThis as any).fetch = originalFetch;
  }
  jest.restoreAllMocks();
});

test('returns the assignment run id after uploading the sample and selecting its source version', async () => {
  const fetchMock = mockSuccessfulFlow();

  await expect(createBrowserSample()).resolves.toBe(RUN_ID);

  const uploads = callsTo(fetchMock, 'POST', '/api/documents/upload');
  const sourceQueries = callsTo(fetchMock, 'GET', SOURCES_URL);
  const creates = callsTo(fetchMock, 'POST', '/api/assignments');
  expect(uploads).toHaveLength(1);
  expect(sourceQueries).toHaveLength(1);
  expect(creates).toHaveLength(1);

  expect(formEntries).toHaveLength(1);
  expect(formEntries[0].name).toBe('file');
  expect(formEntries[0].filename).toBe(SAMPLE_FILE);
  await expect(sha1(formEntries[0].blob)).resolves.toBe(SHA);

  const body = bodyOf(creates[0]);
  expect(body).toMatchObject({
    calculation: { aggregate: { operation: 'sum', value_column: 'Price' } },
    idempotency_key: `sample-browser-v2:${SHA}`,
  });

  expect(body.sources).toEqual([
    {
      kind: 'workbook',
      source: 'upload',
      source_version: SHA,
      external_id: `atom-sample:${DOCUMENT_ID}`,
      sheet: SAMPLE_SHEET,
      dataset_name: SAMPLE_DATASET,
    },
  ]);
  expect(Object.keys(body.sources[0]).sort()).toEqual([
    'dataset_name',
    'external_id',
    'kind',
    'sheet',
    'source',
    'source_version',
  ]);
  expect(body.deliverables).toEqual([
    { kind: 'document', description: expect.any(String) },
  ]);

  const bodyJson = JSON.stringify(body);
  expect(body.sources[0].external_id).toBe(`atom-sample:${DOCUMENT_ID}`);
  expect(bodyJson).not.toContain(`sha1:${SHA}`);
  expect(bodyJson).not.toContain(`atom-sample:${SHA}`);
  expect(bodyJson).not.toContain(`atom-sample:${DECOY_DOCUMENT_ID}`);
  expect(bodyJson).not.toContain(LEGACY_FILE);
  expect(bodyJson).not.toContain(LEGACY_SHEET);
  expect(bodyJson).not.toContain(LEGACY_DATASET);
  expect(bodyJson).not.toContain(DECOY_BEFORE);
  expect(bodyJson).not.toContain(DECOY_AFTER);
  expect(bodyJson).not.toMatch(/agent|outbound/i);

  for (const [input] of fetchMock.mock.calls) {
    expect(urlOf(input)).not.toMatch(/agent|outbound/i);
  }
  expect(fetchMock).toHaveBeenCalledTimes(3);
});

test('rejects an upload failure without making further calls', async () => {
  const fetchMock = jest.fn(async () => json({ error: 'upload failed' }, false));
  (globalThis as any).fetch = fetchMock;

  await expect(createBrowserSample()).rejects.toBeDefined();

  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(callsTo(fetchMock, 'POST', '/api/documents/upload')).toHaveLength(1);
});

test('does not retry when creating the assignment fails', async () => {
  const fetchMock = mockSuccessfulFlow(json({ error: 'create failed' }, false));

  await expect(createBrowserSample()).rejects.toBeDefined();

  expect(callsTo(fetchMock, 'POST', '/api/assignments')).toHaveLength(1);
  expect(fetchMock).toHaveBeenCalledTimes(3);
});
