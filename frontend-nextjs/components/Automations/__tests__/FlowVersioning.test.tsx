/**
 * FlowVersioning Component Tests
 *
 * Synthetic frontend regression coverage for the real version-history UI:
 * - loads real workflows, active workflow/ETag, and real version history
 * - loading / empty / error states
 * - View renders actual historical snapshot data
 * - Compare renders actual server diff data
 * - Restore requires a reason and current revision, sends both, verifies the
 *   active readback, and reloads history before claiming success
 * - legacy history-only responses, partial effects, conflicts, and readback
 *   failures never claim success; conflicts retain the user's reason
 */

import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import userEvent from '@testing-library/user-event';
import FlowVersioning, { FlowVersion } from '../FlowVersioning';
import { apiClient } from '@/lib/api-client';

jest.mock('@/lib/api-client', () => ({
  __esModule: true,
  apiClient: { get: jest.fn(), post: jest.fn() },
  default: { get: jest.fn(), post: jest.fn() },
}));

const mockedGet = apiClient.get as jest.Mock;
const mockedPost = apiClient.post as jest.Mock;

const axiosResponse = (data: any, headers: Record<string, string> = {}) => ({
  data,
  status: 200,
  statusText: 'OK',
  headers,
});

const defaultWorkflows = [
  { id: 'wf-1', name: 'Lead Enrichment' },
  { id: 'wf-2', name: 'Invoice Sync' },
];

const defaultVersions = [
  {
    workflow_id: 'wf-1',
    version: '2.0.0',
    version_type: 'minor',
    change_type: 'auto',
    created_at: '2026-01-03T10:00:00Z',
    created_by: 'alice',
    commit_message: 'Added Slack step',
    tags: ['release'],
    parent_version: '1.0.0',
    branch_name: 'main',
    checksum: 'checksum-2',
    is_active: true,
  },
  {
    workflow_id: 'wf-1',
    version: '1.0.0',
    version_type: 'major',
    change_type: 'auto',
    created_at: '2026-01-01T09:00:00Z',
    created_by: 'bob',
    commit_message: 'Initial version',
    tags: [],
    parent_version: null,
    branch_name: 'main',
    checksum: 'checksum-1',
    is_active: true,
  },
];

const defaultActive = {
  body: {
    id: 'wf-1',
    name: 'Lead Enrichment',
    version: '2.0.0',
    nodes: [
      { id: 'n1', title: 'HubSpot Trigger' },
      { id: 'n2', title: 'Send Email' },
      { id: 'n3', title: 'Slack Notification' },
    ],
    connections: [{ from: 'n1', to: 'n2' }, { from: 'n2', to: 'n3' }],
  },
  etag: '"rev-1"',
};

const defaultSnapshot = {
  workflow_id: 'wf-1',
  version: '1.0.0',
  workflow_data: {
    name: 'Lead Enrichment',
    description: 'Historical definition',
    version: '1.0.0',
    nodes: [
      { id: 'n1', title: 'HubSpot Trigger' },
      { id: 'n2', title: 'Send Email' },
    ],
    connections: [{ from: 'n1', to: 'n2' }],
  },
  metadata: {},
  checksum: 'checksum-1',
};

const defaultDiff = {
  workflow_id: 'wf-1',
  from_version: '1.0.0',
  to_version: '2.0.0',
  impact_level: 'high',
  added_steps_count: 1,
  removed_steps_count: 0,
  modified_steps_count: 2,
  structural_changes: ['Added Slack notification step'],
  dependency_changes: [],
  parametric_changes: { threshold: { from: 10, to: 20 } },
  metadata_changes: {},
};

interface MockFixture {
  workflows?: any[];
  active?: any;
  history?: any[];
  snapshot?: any;
  diff?: any;
}

function mockApi(fixture: MockFixture = {}) {
  const state: any = {
    workflows: fixture.workflows ?? defaultWorkflows,
    active: fixture.active ?? defaultActive,
    activeError: null as any,
    history: fixture.history ?? defaultVersions,
    historyError: null as any,
    historyErrorAfterFirst: null as any,
    historyCalls: 0,
    snapshot: fixture.snapshot ?? defaultSnapshot,
    snapshotError: null as any,
    diff: fixture.diff ?? defaultDiff,
    diffError: null as any,
  };

  mockedGet.mockImplementation(async (url: string) => {
    if (url === '/api/v1/workflows/workflows') {
      return axiosResponse({ workflows: state.workflows });
    }
    if (url === '/api/v1/workflows/workflows/wf-1') {
      if (state.activeError) throw state.activeError;
      if (typeof state.active === 'function') return state.active();
      return axiosResponse(
        state.active.body,
        state.active.etag ? { etag: state.active.etag } : {}
      );
    }
    if (url === '/api/v1/workflows/wf-1/versions') {
      state.historyCalls += 1;
      if (state.historyError) throw state.historyError;
      if (state.historyCalls > 1 && state.historyErrorAfterFirst) throw state.historyErrorAfterFirst;
      if (typeof state.history === 'function') return state.history();
      return axiosResponse(state.history);
    }
    if (url.includes('/api/v1/workflows/wf-1/versions/compare')) {
      if (state.diffError) throw state.diffError;
      return axiosResponse(state.diff);
    }
    if (url.endsWith('/api/v1/workflows/wf-1/versions/1.0.0/data')) {
      if (state.snapshotError) throw state.snapshotError;
      return axiosResponse({ success: true, data: state.snapshot });
    }
    throw new Error(`Unexpected GET ${url}`);
  });
  mockedPost.mockImplementation(async () => {
    throw new Error('Unexpected POST');
  });
  return state;
}

const confirmedRollbackResponse = (overrides: Record<string, any> = {}) => axiosResponse({
  success: true,
  data: {
    workflow_id: 'wf-1',
    rollback_version: '3.0.0',
    target_version: '1.0.0',
    created_at: '2026-01-04T10:00:00Z',
    status: 'active_restored',
    active_restored: true,
    history_recorded: true,
    history_finalized: true,
    possible_effect: true,
    revision: 'rev-2',
    active_revision: 'rev-2',
    operation_id: 'op-1',
    ...overrides,
  },
  message: 'Successfully rolled back to version 1.0.0 and restored the active definition',
});

function mutateToRestored(state: any) {
  state.active = {
    body: { ...defaultActive.body, version: '1.0.0', name: 'Lead Enrichment' },
    etag: '"rev-2"',
  };
  state.history = [
    {
      workflow_id: 'wf-1',
      version: '3.0.0',
      version_type: 'patch',
      change_type: 'rollback',
      created_at: '2026-01-04T10:00:00Z',
      created_by: 'alice',
      commit_message: 'Rollback to 1.0.0',
      tags: [],
      parent_version: '2.0.0',
      branch_name: 'main',
      checksum: 'checksum-3',
      is_active: true,
    },
    ...defaultVersions,
  ];
}

async function openInitialVersionAndRestoreForm(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByText('Initial version');
  await user.click(screen.getAllByText('Initial version')[0]);
  await user.click(screen.getByRole('button', { name: /^restore$/i }));
  const reasonInput = screen.getByLabelText(/reason for restore/i);
  return reasonInput;
}

describe('FlowVersioning', () => {
  beforeEach(() => {
    mockedGet.mockReset();
    mockedPost.mockReset();
  });

  it('loads active definition/ETag and real workflow history for a deep-linked workflow', async () => {
    mockApi();
    render(<FlowVersioning flowId="wf-1" />);

    expect(await screen.findByText('2 versions')).toBeInTheDocument();
    expect(screen.getByText('Lead Enrichment')).toBeInTheDocument();
    expect(screen.getByText('Added Slack step')).toBeInTheDocument();
    expect(screen.getByText('Initial version')).toBeInTheDocument();
    expect(screen.getByText('v2.0.0')).toBeInTheDocument();
    expect(screen.getByText('v1.0.0')).toBeInTheDocument();

    // Old fabricated sample data is gone.
    expect(screen.queryByText('Added AI enrichment step and Slack notification')).not.toBeInTheDocument();
    expect(screen.queryByText('8 versions')).not.toBeInTheDocument();

    // Only the version matching the active workflow is marked current.
    expect(screen.getAllByText('Current')).toHaveLength(1);
    expect(screen.getByText('rev-1')).toBeInTheDocument();

    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/workflows/wf-1');
    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/wf-1/versions');
    expect(mockedGet).not.toHaveBeenCalledWith('/api/v1/workflows/workflows');
  });

  it('lets the user choose a real workflow from the existing workflow list when no flowId is supplied', async () => {
    const user = userEvent.setup();
    mockApi();
    render(<FlowVersioning />);

    const select = await screen.findByLabelText('Workflow');
    expect(await screen.findByText('Select a Workflow')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Lead Enrichment' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Invoice Sync' })).toBeInTheDocument();

    await user.selectOptions(select, 'wf-1');

    expect(await screen.findByText('Initial version')).toBeInTheDocument();
    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/workflows');
    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/workflows/wf-1');
    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/wf-1/versions');
  });

  it('shows explicit loading, empty, and history error states', async () => {
    // Loading state with a gated response.
    let releaseGate: () => void = () => {};
    const gate = new Promise<void>((resolve) => { releaseGate = resolve; });
    mockedGet.mockImplementation((url: string) => {
      if (url === '/api/v1/workflows/workflows/wf-1') {
        return gate.then(() => axiosResponse(defaultActive.body, { etag: defaultActive.etag }));
      }
      if (url === '/api/v1/workflows/wf-1/versions') {
        return gate.then(() => axiosResponse(defaultVersions));
      }
      return Promise.reject(new Error(`Unexpected GET ${url}`));
    });

    const { unmount } = render(<FlowVersioning flowId="wf-1" />);
    expect(screen.getByText('Loading workflow...')).toBeInTheDocument();
    expect(screen.getByText('Loading version history...')).toBeInTheDocument();
    releaseGate();
    expect(await screen.findByText('Initial version')).toBeInTheDocument();
    unmount();

    // Empty history state.
    mockedGet.mockReset();
    mockApi({ history: [] });
    const empty = render(<FlowVersioning flowId="wf-1" />);
    expect(await screen.findByText('No version history yet')).toBeInTheDocument();
    expect(screen.getByText('No Version History')).toBeInTheDocument();
    expect(screen.queryByText('Select a Version')).not.toBeInTheDocument();
    empty.unmount();

    // Explicit history error state.
    mockedGet.mockReset();
    const state = mockApi();
    state.historyError = new Error('history service unavailable');
    render(<FlowVersioning flowId="wf-1" />);
    expect(await screen.findByText('Unable to load version history')).toBeInTheDocument();
    expect(screen.getByText('history service unavailable')).toBeInTheDocument();
  });

  it('View fetches and renders actual historical version details while preserving the caller callback', async () => {
    const user = userEvent.setup();
    const onViewVersion = jest.fn();
    mockApi();
    render(<FlowVersioning flowId="wf-1" onViewVersion={onViewVersion} />);

    await screen.findByText('Initial version');
    await user.click(screen.getAllByText('Initial version')[0]);
    expect(screen.getByRole('heading', { name: 'v1.0.0' })).toBeInTheDocument();
    expect(screen.queryByText('HubSpot Trigger')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^view$/i }));

    expect(await screen.findByText('Historical Version Details')).toBeInTheDocument();
    expect(await screen.findByText('HubSpot Trigger')).toBeInTheDocument();
    expect(screen.getByText('Send Email')).toBeInTheDocument();
    expect(screen.getByText('checksum-1')).toBeInTheDocument();
    expect(screen.getByText('Historical definition')).toBeInTheDocument();
    expect(mockedGet).toHaveBeenCalledWith('/api/v1/workflows/wf-1/versions/1.0.0/data');

    expect(onViewVersion).toHaveBeenCalledTimes(1);
    const viewed = onViewVersion.mock.calls[0][0] as FlowVersion;
    expect(viewed.id).toBe('1.0.0');
    expect(viewed.version).toBe('1.0.0');
  });

  it('Compare fetches and renders the actual server comparison and keeps callback compatibility', async () => {
    const user = userEvent.setup();
    const onCompareVersions = jest.fn();
    mockApi();
    render(<FlowVersioning flowId="wf-1" onCompareVersions={onCompareVersions} />);

    await screen.findByText('Initial version');
    await user.click(screen.getAllByText('Initial version')[0]);
    await user.click(screen.getByRole('button', { name: /^compare$/i }));

    expect(screen.getByText(/select another version to compare with v1\.0\.0/i)).toBeInTheDocument();

    await user.click(screen.getAllByText('Added Slack step')[0]);

    expect(mockedGet).toHaveBeenCalledWith(
      '/api/v1/workflows/wf-1/versions/compare?from_version=1.0.0&to_version=2.0.0'
    );
    expect(await screen.findByText('Comparison: v1.0.0 → v2.0.0')).toBeInTheDocument();
    expect(screen.getByText('high')).toBeInTheDocument();
    expect(screen.getByText('Added Slack notification step')).toBeInTheDocument();
    expect(screen.getByText(/"threshold"/)).toBeInTheDocument();

    expect(onCompareVersions).toHaveBeenCalledTimes(1);
    const [first, second] = onCompareVersions.mock.calls[0] as [FlowVersion, FlowVersion];
    expect(first.version).toBe('1.0.0');
    expect(second.version).toBe('2.0.0');
  });

  it('Cancel exits compare mode without calling the compare callback or API', async () => {
    const user = userEvent.setup();
    const onCompareVersions = jest.fn();
    mockApi();
    render(<FlowVersioning flowId="wf-1" onCompareVersions={onCompareVersions} />);

    await screen.findByText('Initial version');
    await user.click(screen.getAllByText('Initial version')[0]);
    await user.click(screen.getByRole('button', { name: /^compare$/i }));
    await user.click(screen.getByRole('button', { name: /^cancel$/i }));

    expect(screen.queryByText(/select another version to compare/i)).not.toBeInTheDocument();
    expect(onCompareVersions).not.toHaveBeenCalled();
    expect(mockedGet).not.toHaveBeenCalledWith(expect.stringContaining('/versions/compare'));
  });

  it('requires a reason and current revision, restores with both preconditions, verifies readback, and reloads history', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    const state = mockApi();
    mockedPost.mockImplementation(async (url: string, body: any, config: any) => {
      if (url === '/api/v1/workflows/wf-1/rollback') {
        expect(config).toEqual(expect.objectContaining({ retry: false }));
        mutateToRestored(state);
        return confirmedRollbackResponse();
      }
      throw new Error(`Unexpected POST ${url}`);
    });

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);

    const confirmButton = screen.getByRole('button', { name: /confirm restore/i });
    expect(confirmButton).toBeDisabled();
    expect(screen.getAllByText('rev-1').length).toBeGreaterThan(0);

    await user.type(reasonInput, 'Roll back the bad deploy');
    expect(confirmButton).toBeEnabled();
    await user.click(confirmButton);

    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1));
    expect(mockedPost).toHaveBeenCalledWith(
      '/api/v1/workflows/wf-1/rollback',
      {
        target_version: '1.0.0',
        rollback_reason: 'Roll back the bad deploy',
        expected_revision: 'rev-1',
      },
      expect.objectContaining({
        headers: { 'If-Match': 'rev-1' },
        retry: false,
      })
    );

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Restored active workflow to version 1.0.0. Active definition verified and version history reloaded.'
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    // Active readback after POST and history reload after readback.
    const activeCalls = mockedGet.mock.calls.filter(call => call[0] === '/api/v1/workflows/workflows/wf-1');
    const historyCalls = mockedGet.mock.calls.filter(call => call[0] === '/api/v1/workflows/wf-1/versions');
    expect(activeCalls).toHaveLength(2);
    expect(historyCalls).toHaveLength(2);
    expect(state.historyCalls).toBe(2);

    // Reloaded real history now includes the rollback revision and marks the active version current.
    expect(await screen.findByText('Rollback to 1.0.0')).toBeInTheDocument();
    expect(screen.getByText('rev-2')).toBeInTheDocument();
    expect(screen.getAllByText('Current')).toHaveLength(1);

    expect(onRestoreVersion).toHaveBeenCalledTimes(1);
    expect(onRestoreVersion.mock.calls[0][0].version).toBe('1.0.0');
  });

  it('never claims success for a legacy history-only rollback response and retains the reason', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    mockApi();
    mockedPost.mockResolvedValue(axiosResponse({
      success: true,
      data: {
        workflow_id: 'wf-1',
        rollback_version: '3.0.0',
        target_version: '1.0.0',
        created_at: '2026-01-04T10:00:00Z',
      },
      message: 'Successfully rolled back to version 1.0.0',
    }));

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Keep this reason after legacy response');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore not confirmed');
    expect(alert).toHaveTextContent('history-only response');
    expect(alert).toHaveTextContent('No success is claimed');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByText(/Restored active workflow/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Keep this reason after legacy response');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('never claims success for a partial rollback response (active restored but history unfinalized)', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    mockApi();
    mockedPost.mockResolvedValue(axiosResponse({
      success: false,
      data: {
        workflow_id: 'wf-1',
        rollback_version: '3.0.0',
        target_version: '1.0.0',
        status: 'active_restored_history_unfinalized',
        active_restored: true,
        history_recorded: true,
        history_finalized: false,
        possible_effect: true,
        message: 'The active definition was restored but the history marker could not be finalized. Do not assume no effect.',
      },
    }));

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Retain this partial reason');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore incomplete');
    expect(alert).toHaveTextContent('history_finalized: false');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Retain this partial reason');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('never claims success when the server returns a 503 partial effect after recording history', async () => {
    const user = userEvent.setup();
    const state = mockApi();
    mockedPost.mockRejectedValue({
      response: {
        status: 503,
        data: {
          detail: {
            error: 'workflow_rollback_incomplete',
            status: 'active_restore_failed',
            message: 'The historical rollback revision was recorded, but the active definition was NOT restored.',
            active_restored: false,
            history_recorded: true,
            history_finalized: true,
            possible_effect: true,
            active_possible_effect: false,
            operation_id: 'op-partial',
          },
        },
      },
    });

    render(<FlowVersioning flowId="wf-1" />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Do not lose this reason');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore did not complete cleanly');
    expect(alert).toHaveTextContent('active definition was NOT restored');
    expect(alert).toHaveTextContent('history_recorded: true');
    expect(alert).toHaveTextContent('possible_effect: true');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Do not lose this reason');
    // Partial effects trigger active/history reconciliation.
    await waitFor(() => expect(state.historyCalls).toBeGreaterThanOrEqual(2));
    expect(mockedGet.mock.calls.filter(call => call[0] === '/api/v1/workflows/workflows/wf-1').length).toBeGreaterThanOrEqual(2);
  });

  it('shows a 409 revision conflict, updates the current revision, retains the reason, and allows retry', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    const state = mockApi();
    let postCalls = 0;
    mockedPost.mockImplementation(async () => {
      postCalls += 1;
      if (postCalls === 1) {
        throw {
          response: {
            status: 409,
            data: {
              detail: {
                error: 'workflow_revision_conflict',
                code: 'stale_revision',
                status: 'stale',
                reason: 'stale_revision',
                message: 'Workflow changed while the rollback was being prepared; no active definition was overwritten. Reload the workflow and retry with its current revision.',
                provided_revision: 'rev-1',
                current_revision: 'rev-2',
                active_restored: false,
                possible_effect: false,
              },
            },
          },
        };
      }
      mutateToRestored(state);
      return confirmedRollbackResponse({ revision: 'rev-2', active_revision: 'rev-2' });
    });

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'My carefully written restore reason');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Revision conflict');
    expect(alert).toHaveTextContent('Current revision: rev-2');
    expect(alert).toHaveTextContent('Your revision: rev-1');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('My carefully written restore reason');
    expect(screen.getAllByText('rev-2').length).toBeGreaterThan(0);

    // Retry uses the current revision returned by the conflict while keeping the reason.
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));
    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(2));
    expect(mockedPost.mock.calls[1][1]).toEqual({
      target_version: '1.0.0',
      rollback_reason: 'My carefully written restore reason',
      expected_revision: 'rev-2',
    });
    expect(mockedPost.mock.calls[1][2]).toEqual(expect.objectContaining({
      headers: { 'If-Match': 'rev-2' },
      retry: false,
    }));
    expect(await screen.findByRole('status')).toHaveTextContent('Restored active workflow to version 1.0.0');
    expect(onRestoreVersion).toHaveBeenCalledTimes(1);
  });

  it('does not claim success when the active readback revision does not match the rollback response', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    mockApi();
    // Server claims rev-2, but active readback still returns rev-1.
    mockedPost.mockResolvedValue(confirmedRollbackResponse({ revision: 'rev-2', active_revision: 'rev-2' }));

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Reason kept on readback mismatch');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore verification failed');
    expect(alert).toHaveTextContent('does not match the restore response revision');
    expect(alert).toHaveTextContent('not a confirmed success');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Reason kept on readback mismatch');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('does not claim success when a success response omits revision and readback is the wrong target after a concurrent change', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    const state = mockApi();
    mockedPost.mockImplementation(async () => {
      // A concurrent edit advances the revision but leaves the active
      // workflow on a different version than the requested restore target.
      state.active = {
        body: { ...defaultActive.body, version: '2.0.0', name: 'Lead Enrichment' },
        etag: '"rev-2"',
      };
      return confirmedRollbackResponse({ revision: undefined, active_revision: undefined });
    });

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Reason kept on unverified target');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore verification failed');
    expect(alert).toHaveTextContent('not target version 1.0.0');
    expect(alert).toHaveTextContent('not a confirmed success');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Reason kept on unverified target');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('does not claim success when active readback fails after a confirmed rollback response', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    const state = mockApi();
    mockedPost.mockImplementation(async () => {
      state.activeError = new Error('active readback unavailable');
      return confirmedRollbackResponse();
    });

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Reason kept on readback failure');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore verification failed');
    expect(alert).toHaveTextContent('active workflow readback failed');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Reason kept on readback failure');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('reports a partial result when history reload fails after verified active readback', async () => {
    const user = userEvent.setup();
    const onRestoreVersion = jest.fn();
    const state = mockApi();
    mockedPost.mockImplementation(async () => {
      mutateToRestored(state);
      state.historyErrorAfterFirst = new Error('history reload failed');
      return confirmedRollbackResponse();
    });

    render(<FlowVersioning flowId="wf-1" onRestoreVersion={onRestoreVersion} />);
    const reasonInput = await openInitialVersionAndRestoreForm(user);
    await user.type(reasonInput, 'Reason kept when history reload fails');
    await user.click(screen.getByRole('button', { name: /confirm restore/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Restore applied, but history reload failed');
    expect(alert).toHaveTextContent('history reload failed');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/reason for restore/i)).toHaveValue('Reason kept when history reload fails');
    expect(onRestoreVersion).not.toHaveBeenCalled();
  });

  it('disables restore when the current active revision is unavailable', async () => {
    const user = userEvent.setup();
    const state = mockApi();
    state.activeError = new Error('Active workflow is unavailable');

    render(<FlowVersioning flowId="wf-1" />);
    await screen.findByText('Initial version');
    expect(screen.getByText('Active workflow unavailable')).toBeInTheDocument();
    expect(screen.getByText('Active workflow is unavailable')).toBeInTheDocument();

    await user.click(screen.getAllByText('Initial version')[0]);
    await user.click(screen.getByRole('button', { name: /^restore$/i }));
    await user.type(screen.getByLabelText(/reason for restore/i), 'Cannot restore without revision');

    expect(screen.getByText(/Unavailable — reload the active workflow before restoring/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /confirm restore/i })).toBeDisabled();
  });
});
