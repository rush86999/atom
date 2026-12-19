/**
 * WorkflowTables Component Tests
 *
 * Synthetic tests for the real API-backed WorkflowTables component.
 */

import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import userEvent from '@testing-library/user-event';
import { apiClient } from '@/lib/api-client';
import WorkflowTables from '../WorkflowTables';

jest.mock('@/lib/api-client', () => {
  const client = {
    get: jest.fn(),
    post: jest.fn(),
    patch: jest.fn(),
    delete: jest.fn(),
  };
  return {
    __esModule: true,
    apiClient: client,
    default: client,
  };
});

const mockedGet = apiClient.get as unknown as jest.Mock;
const mockedPost = apiClient.post as unknown as jest.Mock;
const mockedPatch = apiClient.patch as unknown as jest.Mock;
const mockedDelete = apiClient.delete as unknown as jest.Mock;

const leadsTable = {
  id: 't-leads',
  workspace_id: 'w-1',
  tenant_id: 'tenant-1',
  name: 'Sales Leads',
  description: 'Track and manage incoming leads',
  version_id: 1,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  columns: [
    { id: 'col-name', name: 'Name', type: 'text', required: true, position: 0 },
    { id: 'col-email', name: 'Email', type: 'email', position: 1 },
    { id: 'col-score', name: 'Lead Score', type: 'number', position: 2 },
    { id: 'col-status', name: 'Status', type: 'select', position: 3 },
  ],
};

const supportTable = {
  id: 't-support',
  workspace_id: 'w-1',
  tenant_id: 'tenant-1',
  name: 'Support Tickets',
  description: 'Customer support requests',
  version_id: 1,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  columns: [
    { id: 'col-title', name: 'Title', type: 'text', required: true, position: 0 },
    { id: 'col-resolved', name: 'Resolved', type: 'boolean', position: 1 },
  ],
};

const leadRow = {
  id: 'row-1',
  table_id: 't-leads',
  revision: 3,
  data: {
    // Backend keys are exact column names, never column ids.
    Name: 'John Doe',
    Email: 'john@acme.com',
    'Lead Score': 85,
    Status: 'New',
  },
  created_at: '2024-01-15T00:00:00Z',
  updated_at: '2024-01-15T00:00:00Z',
};

const receiptFixture = {
  id: 'rct-1',
  workspace_id: 'w-1',
  tenant_id: 'tenant-1',
  table_id: 't-leads',
  row_id: 'row-1',
  action: 'update',
  event_type: 'row.updated',
  source: 'api',
  reason: 'Corrected typo in CRM',
  before_state: null,
  after_state: null,
  before_revision: 3,
  after_revision: 4,
  created_at: '2024-01-16T00:00:00Z',
};

function mockLeadsGet(overrides: Record<string, any> = {}) {
  mockedGet.mockImplementation((url: string) => {
    if (overrides[url] !== undefined) return Promise.resolve(overrides[url]);
    if (url === '/api/workspace-tables') {
      return Promise.resolve({ data: [leadsTable, supportTable] });
    }
    if (url === '/api/workspace-tables/t-leads/rows') {
      return Promise.resolve({ data: [leadRow] });
    }
    if (url === '/api/workspace-tables/t-support/rows') {
      return Promise.resolve({
        data: [
          {
            id: 'row-support-1',
            table_id: 't-support',
            revision: 1,
            data: { Title: 'Login issue', Resolved: false },
            created_at: '2024-01-15T00:00:00Z',
            updated_at: '2024-01-15T00:00:00Z',
          },
        ],
      });
    }
    if (url.endsWith('/receipts')) {
      return Promise.resolve({ data: [] });
    }
    return Promise.reject(new Error(`Unexpected GET ${url}`));
  });
}

describe('WorkflowTables', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockedGet.mockReset();
    mockedPost.mockReset();
    mockedPatch.mockReset();
    mockedDelete.mockReset();
  });

  it('loads real tables and rows keyed by exact column names, with no sample workflows', async () => {
    const user = userEvent.setup();
    mockLeadsGet();

    render(<WorkflowTables />);

    expect(screen.getByText('Loading tables...')).toBeInTheDocument();
    expect(await screen.findByText('Sales Leads')).toBeInTheDocument();
    expect(screen.getByText('Support Tickets')).toBeInTheDocument();
    expect(screen.queryByText('Campaign Tracker')).not.toBeInTheDocument();

    await user.click(screen.getByText('Sales Leads'));

    expect(await screen.findByText('John Doe')).toBeInTheDocument();
    expect(await screen.findByText('Lead Score')).toBeInTheDocument();
    expect(screen.getByText('85')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'john@acme.com' })).toHaveAttribute(
      'href',
      'mailto:john@acme.com',
    );
    expect(mockedGet).toHaveBeenCalledWith('/api/workspace-tables');
    expect(mockedGet).toHaveBeenCalledWith('/api/workspace-tables/t-leads/rows');
    expect(screen.queryByText(/Connected flows/i)).not.toBeInTheDocument();
    expect(screen.queryByText('lead-enrichment')).not.toBeInTheDocument();
    expect(screen.queryByText('Connect to Flow')).not.toBeInTheDocument();
  });

  it('switches tables without letting a stale rows response overwrite the current table', async () => {
    const user = userEvent.setup();
    let resolveLeadsRows: (value: any) => void = () => undefined;
    const leadsRowsPromise = new Promise((resolve) => {
      resolveLeadsRows = resolve;
    });

    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/workspace-tables') {
        return Promise.resolve({ data: [leadsTable, supportTable] });
      }
      if (url === '/api/workspace-tables/t-leads/rows') {
        return leadsRowsPromise;
      }
      if (url === '/api/workspace-tables/t-support/rows') {
        return Promise.resolve({
          data: [
            {
              id: 'row-support-1',
              table_id: 't-support',
              revision: 1,
              data: { Title: 'Login issue', Resolved: false },
              created_at: '2024-01-15T00:00:00Z',
              updated_at: '2024-01-15T00:00:00Z',
            },
          ],
        });
      }
      if (url.endsWith('/receipts')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.reject(new Error(`Unexpected GET ${url}`));
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');

    await user.click(screen.getByText('Sales Leads'));
    await user.click(screen.getByText('Support Tickets'));

    expect(await screen.findByText('Login issue')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Support Tickets' })).toBeInTheDocument();

    // The first table's response arrives late and must be ignored.
    resolveLeadsRows({ data: [leadRow] });
    await waitFor(() => {
      expect(screen.queryByText('John Doe')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Support Tickets' })).toBeInTheDocument();
    expect(screen.getByText('Login issue')).toBeInTheDocument();
  });

  it('creates a table through the authenticated API and selects it', async () => {
    const user = userEvent.setup();
    mockedGet.mockResolvedValue({ data: [] });
    mockedPost.mockResolvedValue({
      data: {
        id: 't-new',
        name: 'Campaign Tracker',
        description: null,
        columns: [{ id: 'col-1', name: 'Column 1', type: 'text', required: false }],
        created_at: '2024-01-17T00:00:00Z',
        updated_at: '2024-01-17T00:00:00Z',
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('No tables yet');

    await user.click(screen.getByRole('button', { name: /create table/i }));
    await user.type(screen.getByPlaceholderText('Table name...'), 'Campaign Tracker');
    await user.click(screen.getByRole('button', { name: /^create$/i }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        '/api/workspace-tables',
        expect.objectContaining({
          name: 'Campaign Tracker',
          columns: expect.any(Array),
        }),
      );
    });

    expect(await screen.findByRole('heading', { name: 'Campaign Tracker' })).toBeInTheDocument();
    expect(screen.getByText('0 rows')).toBeInTheDocument();
    expect(screen.getByText('No data yet')).toBeInTheDocument();
  });

  it('creates a typed column with the backend column name and type', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedPost.mockResolvedValue({
      data: {
        id: 'col-priority',
        table_id: 't-leads',
        name: 'Priority',
        type: 'number',
        required: false,
        position: 4,
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByRole('button', { name: /column/i }));
    const nameInput = screen.getByLabelText('Column name');
    await user.clear(nameInput);
    await user.type(nameInput, 'Priority');
    await user.selectOptions(screen.getByLabelText('Column type'), 'number');
    await user.click(screen.getByRole('button', { name: /add column/i }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        '/api/workspace-tables/t-leads/columns',
        { name: 'Priority', type: 'number' },
      );
    });
    expect(await screen.findByText('Priority')).toBeInTheDocument();
    expect(screen.queryByText('Column 5')).not.toBeInTheDocument();
  });

  it('creates a row using exact column-name keys, not column ids', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedPost.mockResolvedValue({
      data: {
        id: 'row-2',
        table_id: 't-leads',
        revision: 1,
        data: { Name: '', Email: '', 'Lead Score': null, Status: '' },
        created_at: '2024-01-18T00:00:00Z',
        updated_at: '2024-01-18T00:00:00Z',
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByRole('button', { name: /^row$/i }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledTimes(1);
    });
    const [url, body] = mockedPost.mock.calls[0];
    expect(url).toBe('/api/workspace-tables/t-leads/rows');
    expect(body.data).toEqual({ Name: '', Email: '', 'Lead Score': null, Status: '' });
    expect(body.data).not.toHaveProperty('col-name');
    expect(await screen.findByText('2 rows')).toBeInTheDocument();
  });

  it('edits a cell with the exact revision and refreshes durable receipts', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedPatch.mockResolvedValue({
      data: {
        ...leadRow,
        revision: 4,
        data: { ...leadRow.data, Name: 'John Smith' },
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, 'John Smith');
    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(mockedPatch).toHaveBeenCalledWith(
        '/api/workspace-tables/t-leads/rows/row-1',
        {
          expected_revision: 3,
          data: {
            Name: 'John Smith',
            Email: 'john@acme.com',
            'Lead Score': 85,
            Status: 'New',
          },
        },
      );
    });
    expect(await screen.findByText('John Smith')).toBeInTheDocument();
    await waitFor(() => {
      const receiptCalls = mockedGet.mock.calls.filter(
        ([url]) => url === '/api/workspace-tables/t-leads/receipts',
      );
      expect(receiptCalls.length).toBeGreaterThanOrEqual(2);
    });
  });

  it('shows a stale revision conflict, reloads rows and rolls back the optimistic edit', async () => {
    const user = userEvent.setup();
    let rowsCalls = 0;
    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/workspace-tables') {
        return Promise.resolve({ data: [leadsTable] });
      }
      if (url === '/api/workspace-tables/t-leads/rows') {
        rowsCalls += 1;
        if (rowsCalls === 1) {
          return Promise.resolve({ data: [leadRow] });
        }
        return Promise.resolve({
          data: [
            {
              ...leadRow,
              revision: 6,
              data: { ...leadRow.data, Name: 'Server Fresh Name' },
            },
          ],
        });
      }
      if (url.endsWith('/receipts')) return Promise.resolve({ data: [] });
      return Promise.reject(new Error(`Unexpected GET ${url}`));
    });
    mockedPatch.mockRejectedValue({
      response: {
        status: 409,
        data: { detail: 'expected revision 3 does not match current revision 6' },
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, 'Local Stale Edit');
    await user.keyboard('{Enter}');

    const alert = await screen.findByTestId('mutation-error');
    expect(alert).toHaveTextContent(/revision conflict/i);
    expect(alert).toHaveTextContent(/stale row/i);
    expect(alert).toHaveTextContent(/expected revision 3/i);

    await waitFor(() => {
      expect(rowsCalls).toBe(2);
    });
    expect(await screen.findByText('Server Fresh Name')).toBeInTheDocument();
    expect(screen.queryByText('Local Stale Edit')).not.toBeInTheDocument();
  });

  it('shows an invalid value error and restores the previous cell value', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedPatch.mockRejectedValue({
      response: {
        status: 422,
        data: { detail: { field: 'Name', message: 'Name must be text' } },
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, '!!!');
    await user.keyboard('{Enter}');

    const alert = await screen.findByTestId('mutation-error');
    expect(alert).toHaveTextContent(/invalid value/i);
    expect(alert).toHaveTextContent(/Name must be text/i);
    expect(screen.getByText('John Doe')).toBeInTheDocument();
    expect(screen.queryByText('!!!')).not.toBeInTheDocument();
  });

  it('deletes a row with the exact revision and refreshes receipts', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedDelete.mockResolvedValue({ status: 204, data: '' });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByRole('button', { name: /delete row 1/i }));

    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        '/api/workspace-tables/t-leads/rows/row-1',
        { data: { expected_revision: 3 } },
      );
    });
    await waitFor(() => {
      expect(screen.queryByText('John Doe')).not.toBeInTheDocument();
    });
    expect(screen.getByText('No data yet')).toBeInTheDocument();
    await waitFor(() => {
      const receiptCalls = mockedGet.mock.calls.filter(
        ([url]) => url === '/api/workspace-tables/t-leads/receipts',
      );
      expect(receiptCalls.length).toBeGreaterThanOrEqual(2);
    });
  });

  it('reads a durable correction receipt back from the backend', async () => {
    const user = userEvent.setup();
    mockLeadsGet({
      '/api/workspace-tables/t-leads/receipts': { data: [receiptFixture] },
      '/api/workspace-tables/t-leads/receipts/rct-1': {
        data: {
          ...receiptFixture,
          before_state: { Name: 'Jon Doe' },
          after_state: { Name: 'John Doe' },
        },
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    expect(await screen.findByText('rct-1')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /view receipt rct-1/i }));

    await waitFor(() => {
      expect(mockedGet).toHaveBeenCalledWith(
        '/api/workspace-tables/t-leads/receipts/rct-1',
      );
    });
    const details = await screen.findByRole('region', { name: 'Receipt details' });
    expect(within(details).getByText(/Corrected typo in CRM/i)).toBeInTheDocument();
    expect(within(details).getByText('Jon Doe')).toBeInTheDocument();
    expect(within(details).getByText('John Doe')).toBeInTheDocument();
  });

  it('shows clear load error state and can reload tables', async () => {
    const user = userEvent.setup();
    let calls = 0;
    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/workspace-tables') {
        calls += 1;
        if (calls === 1) {
          return Promise.reject(new Error('network down'));
        }
        return Promise.resolve({ data: [leadsTable] });
      }
      if (url.endsWith('/receipts')) return Promise.resolve({ data: [] });
      return Promise.resolve({ data: [] });
    });

    render(<WorkflowTables />);

    expect(await screen.findByText(/failed to load tables/i)).toBeInTheDocument();
    expect(screen.getByText(/network down/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /reload/i }));
    expect(await screen.findByText('Sales Leads')).toBeInTheDocument();
  });

  it('reads the persisted row and true revision back after a malformed save success body', async () => {
    const user = userEvent.setup();
    const persistedRow = {
      ...leadRow,
      revision: 9,
      data: {
        Name: 'Server Normalized Name',
        Email: 'normalized@acme.com',
        'Lead Score': 85,
        Status: 'qualified',
      },
    };

    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/workspace-tables') {
        return Promise.resolve({ data: [leadsTable] });
      }
      if (url === '/api/workspace-tables/t-leads/rows') {
        return Promise.resolve({ data: [leadRow] });
      }
      if (url === '/api/workspace-tables/t-leads/rows/row-1') {
        return Promise.resolve({ data: persistedRow });
      }
      if (url.endsWith('/receipts')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.reject(new Error(`Unexpected GET ${url}`));
    });
    mockedPatch
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({
        data: {
          ...persistedRow,
          revision: 10,
          data: { ...persistedRow.data, Name: 'Second Edit' },
        },
      });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, 'John Optimistic');
    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(mockedGet).toHaveBeenCalledWith('/api/workspace-tables/t-leads/rows/row-1');
    });
    expect(await screen.findByText('Server Normalized Name')).toBeInTheDocument();
    expect(screen.queryByText('John Optimistic')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'normalized@acme.com' })).toBeInTheDocument();
    expect(await screen.findByTestId('mutation-warning')).toHaveTextContent(/could not be verified/i);

    // The next write must use the persisted revision read back from the API,
    // not a locally fabricated previous + 1 revision.
    await user.click(screen.getByText('Server Normalized Name'));
    const secondInput = screen.getByDisplayValue('Server Normalized Name');
    await user.clear(secondInput);
    await user.type(secondInput, 'Second Edit');
    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(mockedPatch).toHaveBeenCalledTimes(2);
    });
    expect(mockedPatch.mock.calls[0][1]).toEqual(expect.objectContaining({
      expected_revision: 3,
    }));
    expect(mockedPatch.mock.calls[1][1]).toEqual(expect.objectContaining({
      expected_revision: 9,
    }));
    expect(await screen.findByText('Second Edit')).toBeInTheDocument();
  });

  it('shows an honest error and does not fabricate a revision when save readback verification fails', async () => {
    const user = userEvent.setup();
    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/workspace-tables') {
        return Promise.resolve({ data: [leadsTable] });
      }
      if (url === '/api/workspace-tables/t-leads/rows') {
        return Promise.resolve({ data: [leadRow] });
      }
      if (url === '/api/workspace-tables/t-leads/rows/row-1') {
        return Promise.resolve({
          data: { id: 'row-1', table_id: 't-leads' },
        });
      }
      if (url.endsWith('/receipts')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.reject(new Error(`Unexpected GET ${url}`));
    });
    mockedPatch
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({
        data: {
          ...leadRow,
          revision: 4,
          data: { ...leadRow.data, Name: 'Second Attempt' },
        },
      });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, 'Optimistic Unverified');
    await user.keyboard('{Enter}');

    const alert = await screen.findByTestId('mutation-error');
    expect(alert).toHaveTextContent(/could not be verified/i);
    expect(mockedGet).toHaveBeenCalledWith('/api/workspace-tables/t-leads/rows/row-1');
    expect(screen.getByText('John Doe')).toBeInTheDocument();
    expect(screen.queryByText('Optimistic Unverified')).not.toBeInTheDocument();

    // Retrying still sends the last verified revision (3), never a fabricated 4.
    await user.click(screen.getByText('John Doe'));
    const retryInput = screen.getByDisplayValue('John Doe');
    await user.clear(retryInput);
    await user.type(retryInput, 'Second Attempt');
    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(mockedPatch).toHaveBeenCalledTimes(2);
    });
    expect(mockedPatch.mock.calls[1][1]).toEqual(expect.objectContaining({
      expected_revision: 3,
    }));
    expect(await screen.findByText('Second Attempt')).toBeInTheDocument();
  });

  it('replaces optimistic data with the exact server-normalized row without stale keys', async () => {
    const user = userEvent.setup();
    mockLeadsGet();
    mockedPatch.mockResolvedValue({
      data: {
        id: 'row-1',
        table_id: 't-leads',
        revision: 5,
        data: { Name: 'Server Normalized' },
        created_at: '2024-01-20T00:00:00Z',
        updated_at: '2024-01-20T00:00:00Z',
      },
    });

    render(<WorkflowTables />);
    await screen.findByText('Sales Leads');
    await user.click(screen.getByText('Sales Leads'));
    await screen.findByText('John Doe');

    await user.click(screen.getByText('John Doe'));
    const input = screen.getByDisplayValue('John Doe');
    await user.clear(input);
    await user.type(input, '  John Raw  ');
    await user.keyboard('{Enter}');

    expect(await screen.findByText('Server Normalized')).toBeInTheDocument();
    expect(screen.queryByText('  John Raw  ')).not.toBeInTheDocument();
    // The server omitted these keys, so stale optimistic values must not be
    // merged back into the persisted row.
    expect(screen.queryByRole('link', { name: 'john@acme.com' })).not.toBeInTheDocument();
    expect(screen.queryByText('85')).not.toBeInTheDocument();
    expect(screen.queryByTestId('mutation-warning')).not.toBeInTheDocument();
    expect(screen.queryByTestId('mutation-error')).not.toBeInTheDocument();
  });
});
