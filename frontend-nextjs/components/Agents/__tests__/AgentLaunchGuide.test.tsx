/**
 * AgentLaunchGuide tests
 *
 * Locks the guided first-employee launch journey contract:
 * - Fresh state defaults to a vendor-neutral General / Team Assistant role
 *   with no preset connectors, no Gmail fallback, and a neutral Data hint
 * - Role picker drives app MATCHING from the live ingestion registry
 *   (wildcards: sales prefers zoho* -> falls through to salesforce/hubspot)
 * - Connect CTAs per matched app; "Set up" deep-link for apps without a
 *   direct OAuth flow
 * - Auto-hides once every matched app is connected AND a role agent exists
 * - Unconfigured server-side OAuth surfaces env-var guidance instead of a
 *   doomed consent redirect
 * - Hire posts POST /api/agents/custom with the role category and refreshes
 *   the parent list
 * - Sync posts /api/data-ingestion/sync/{app}?agent_id= scoped to the
 *   employee and surfaces fetched/ingested counts
 * - Stored valid role preferences (including Sales) restore; invalid or
 *   prototype-like keys fall back safely to General
 */

import React from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import userEvent from '@testing-library/user-event';

const mockApiClient = {
  get: jest.fn(),
  post: jest.fn(),
};

jest.mock('../../../lib/api', () => ({
  __esModule: true,
  apiClient: mockApiClient,
  default: mockApiClient,
}));

const mockApi = {
  listTrainingProposals: jest.fn(),
};

jest.mock('../../../lib/maturity-api', () => ({
  __esModule: true,
  listTrainingProposals: mockApi.listTrainingProposals,
}));

const mockIsCapabilityEnabled = jest.fn();

jest.mock('@/lib/product-profile', () => ({
  __esModule: true,
  useProductProfile: () => ({ isCapabilityEnabled: mockIsCapabilityEnabled }),
}));

import { AgentLaunchGuide } from '../AgentLaunchGuide';

const ROLE_KEY = 'atom.agent_launch_guide.role.v1';

const seedRole = (role: string) => {
  localStorage.setItem(ROLE_KEY, role);
};

const flushPromises = async () => {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0));
  });
};

const connectedBoth = {
  data: {
    integrations: [
      { provider: 'zoho', status: 'active' },
      { provider: 'microsoft', status: 'active' },
      { provider: 'google', status: 'active' },
    ],
  },
};

const configuredBoth = { data: { zoho: true, microsoft: true } };
const nothingConnected = {
  data: { integrations: [] as Array<{ provider: string; status: string }> },
};

const fullRegistry = {
  // Axios response shape: response.data is the BaseAPIRouter envelope
  // { success, data }, so the id list lives at .data.data.
  data: {
    data: [
      { id: 'zoho' },
      { id: 'gmail' },
      { id: 'slack' },
      { id: 'shopify' },
      { id: 'zendesk' },
    ],
  },
};

beforeEach(() => {
  jest.resetAllMocks();
  mockIsCapabilityEnabled.mockReturnValue(true);
  localStorage.clear();
  // Default world: OAuth configured server-side, nothing connected yet,
  // standard ingestion registry available.
  mockApiClient.get.mockImplementation((url: string) => {
    if (url.includes('/oauth/tokens')) return Promise.resolve(nothingConnected);
    if (url.includes('/config-status')) return Promise.resolve(configuredBoth);
    if (url.includes('/available-integrations')) return Promise.resolve(fullRegistry);
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  mockApi.listTrainingProposals.mockResolvedValue([]);
});

describe('AgentLaunchGuide', () => {
  test('fresh state with connectors defaults to General with no preset connectors or forced vendors', async () => {
    render(<AgentLaunchGuide agents={[]} />);

    await screen.findByTestId('agent-launch-guide');
    await flushPromises();

    expect(screen.getByTestId('launch-role-general')).toHaveClass('bg-indigo-600');
    expect(screen.getByTestId('launch-role-sales')).toBeInTheDocument();
    expect(screen.getByTestId('launch-role-marketing')).toBeInTheDocument();
    expect(screen.getByTestId('launch-role-operations')).toBeInTheDocument();
    expect(screen.getByTestId('launch-role-finance')).toBeInTheDocument();
    expect(screen.getByTestId('launch-role-support')).toBeInTheDocument();

    for (const id of ['general', 'sales', 'marketing', 'operations', 'finance', 'support']) {
      const roleButton = screen.getByTestId(`launch-role-${id}`);
      expect(roleButton).toHaveAttribute('aria-pressed', id === 'general' ? 'true' : 'false');
      expect(roleButton).toHaveClass('min-h-11', 'text-sm');
    }
    // Inactive roles must not borrow the active indigo treatment on hover.
    expect(screen.getByTestId('launch-role-sales')).toHaveClass('hover:bg-gray-100');
    expect(screen.getByTestId('launch-role-sales')).not.toHaveClass('hover:border-indigo-400');
    expect(screen.getByTestId('launch-role-sales')).not.toHaveClass('bg-indigo-600');

    // No vendor/app step is forced on a generic business.
    for (const app of ['zoho', 'outlook', 'gmail', 'salesforce', 'hubspot', 'slack', 'shopify', 'zendesk']) {
      expect(screen.queryByTestId(`launch-step-${app}`)).not.toBeInTheDocument();
    }
    expect(screen.queryByTestId(/^connect-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^setup-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^provider-setup-/)).not.toBeInTheDocument();
    // No empty sync/auto-sync/backfill controls for General.
    expect(screen.queryByTestId(/^sync-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^enable-autosync-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^backfill-/)).not.toBeInTheDocument();
    expect(screen.queryAllByRole('button', { name: /sync|backfill/i })).toHaveLength(0);

    const hint = screen.getByTestId('launch-general-hint');
    expect(screen.getAllByTestId('launch-general-hint')).toHaveLength(1);
    expect(hint).toHaveTextContent(/Data/i);
    expect(hint).toHaveTextContent(/choose a role above/i);
    expect(hint).toHaveTextContent(/relevant apps/i);
    expect(hint).not.toHaveTextContent(/zoho|gmail|outlook|salesforce|hubspot/i);
    expect(screen.getAllByRole('link', { name: 'Data' })).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Data' })).toHaveAttribute('href', '/documents');
    // The role-scoped sync explanation is only meaningful when apps are matched.
    expect(screen.queryByText(/Synced records are tagged/i)).not.toBeInTheDocument();

    const stepHeading = within(screen.getByTestId('launch-step-agent')).getByText('Hire your AI employee');
    expect(stepHeading).toHaveClass('break-words');
    expect(stepHeading).not.toHaveClass('truncate');
    expect(screen.queryByText(/Hire your general employee/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('create-agent-cta')).toHaveClass('min-h-11', 'text-sm');
    expect(screen.getByTestId('create-agent-cta')).toHaveTextContent('Hire Team Assistant');
    expect(screen.getByText('0/1 setup steps complete')).toBeInTheDocument();

    const details = screen.getByTestId('training-details');
    expect(details.tagName).toBe('DETAILS');
    expect(details).not.toHaveAttribute('open');
    const summary = within(details).getByText('How training and review work');
    expect(summary.tagName).toBe('SUMMARY');
    expect(summary).toHaveClass('min-h-11', 'text-sm');
    expect(screen.getByTestId('training-overview')).toHaveTextContent(/limited access/i);
  });

  test('fresh state without connectors defaults to General, defers connectors, and offers Data', async () => {
    mockIsCapabilityEnabled.mockImplementation(
      (capability: string) => capability !== 'connectors'
    );
    render(<AgentLaunchGuide agents={[]} />);

    await screen.findByTestId('agent-launch-guide');
    await flushPromises();

    expect(screen.getByTestId('launch-role-general')).toHaveClass('bg-indigo-600');
    expect(screen.getByTestId('launch-role-general')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByTestId('launch-connectors-deferred')).toHaveLength(1);
    expect(screen.getByTestId('launch-connectors-deferred')).toHaveTextContent(
      /not part of this release/i
    );
    expect(screen.getByTestId('launch-connectors-deferred')).toContainElement(
      screen.getByRole('link', { name: 'Data' })
    );
    expect(screen.queryByTestId('launch-general-hint')).not.toBeInTheDocument();
    expect(screen.queryByText(/Synced records are tagged/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Connector sync is not part of this release/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-zoho')).not.toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-outlook')).not.toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-gmail')).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^connect-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^sync-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId(/^backfill-/)).not.toBeInTheDocument();
    expect(screen.queryAllByRole('button', { name: /sync|backfill/i })).toHaveLength(0);
    expect(screen.getByTestId('create-agent-cta')).toHaveTextContent('Hire Team Assistant');
    expect(screen.getByTestId('create-agent-cta')).toHaveClass('min-h-11', 'text-sm');
    expect(screen.getByTestId('open-data-cta')).toBeInTheDocument();
    expect(screen.getByTestId('open-data-cta')).toHaveClass('min-h-11', 'text-sm');
  });

  test('General is done once a matching employee exists without requiring a connector', async () => {
    render(
      <AgentLaunchGuide
        agents={[{ id: 'general-1', name: 'Team Assistant', category: 'General' }]}
      />
    );

    await flushPromises();
    expect(screen.queryByTestId('agent-launch-guide')).not.toBeInTheDocument();
  });

  test('General can be edited and hired under the General category with a neutral description', async () => {
    const onAgentsChanged = jest.fn();
    mockApiClient.post.mockImplementation(async (
      _url: string, payload: any, config: any
    ) => {
      const op = config?.params?.operation_id;
      return {
        data: {
          success: true,
          data: {
            agent_id: 'general-new-1',
            agent_name: payload.name,
            category: payload.category,
            tenant_id: 'company',
            workspace_id: 'ws-a',
            operation_id: `agent:create:${op}`,
            audit_id: `agent:create:${op}`,
            verification: {
              status: 'verified', effect: 'committed',
              audit_id: `agent:create:${op}`,
            },
          },
        },
      };
    });

    const user = userEvent.setup();
    render(<AgentLaunchGuide agents={[]} onAgentsChanged={onAgentsChanged} />);

    await screen.findByTestId('create-agent-cta');
    await user.click(screen.getByTestId('create-agent-cta'));

    const nameInput = await screen.findByTestId('launch-agent-name-input');
    const descriptionInput = screen.getByTestId('launch-agent-description-input');
    expect(nameInput).toHaveValue('Team Assistant');

    const defaultDescription = (descriptionInput as HTMLTextAreaElement).value;
    expect(defaultDescription).toMatch(/context/i);
    expect(defaultDescription).toMatch(/asks when unsure/i);
    expect(defaultDescription).toMatch(/prepares work for your review/i);

    await user.clear(nameInput);
    await user.type(nameInput, 'Front Desk Helper');
    await user.clear(descriptionInput);
    await user.type(
      descriptionInput,
      'Uses provided context, asks when unsure, and prepares work for review.'
    );
    await user.click(screen.getByTestId('launch-agent-submit'));

    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledWith(
        '/api/agents/custom',
        expect.objectContaining({
          category: 'General',
          name: 'Front Desk Helper',
          description: 'Uses provided context, asks when unsure, and prepares work for review.',
        }),
        expect.objectContaining({
          retry: false,
          params: { operation_id: expect.any(String) },
        })
      );
      expect(onAgentsChanged).toHaveBeenCalledWith('general-new-1');
    });
  });

  test('renders role picker and matched-app steps for a stored Sales preference when nothing is set up', async () => {
    seedRole('sales');
    render(<AgentLaunchGuide agents={[]} />);

    expect(await screen.findByTestId('launch-step-zoho')).toBeInTheDocument();
    expect(screen.getByTestId('launch-role-sales')).toHaveClass('bg-indigo-600');
    expect(screen.getByTestId('launch-role-sales')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('launch-role-general')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('launch-role-picker')).toBeInTheDocument();
    expect(screen.getByTestId('launch-step-outlook')).toBeInTheDocument();
    expect(screen.getByTestId('launch-step-agent')).toBeInTheDocument();
    expect(screen.getByTestId('launch-step-agent')).toHaveTextContent('Hire your sales employee');
    expect(screen.getByTestId('launch-step-ingest')).toBeInTheDocument();
    expect(screen.getByTestId('launch-step-train')).toBeInTheDocument();
    expect(screen.getByTestId('connect-zoho-cta')).toBeInTheDocument();
    expect(screen.getByTestId('connect-zoho-cta')).toHaveClass('min-h-11', 'text-sm');
    expect(screen.getByTestId('connect-outlook-cta')).toBeInTheDocument();
    expect(screen.getByTestId('create-agent-cta')).toBeInTheDocument();
    expect(screen.getByText(/Synced records are tagged/i)).toBeInTheDocument();
    expect(screen.queryByTestId('launch-general-hint')).not.toBeInTheDocument();
    expect(screen.getByTestId('launch-step-train')).toHaveTextContent(
      /review of the employee.s actual work for the role/i
    );
    expect(screen.getByTestId('launch-step-train')).toHaveTextContent(
      /owner exception/i
    );
    // Ingestion actions stay visible but gated until the employee exists.
    expect(screen.getByTestId('sync-zoho-cta')).toBeDisabled();
  });

  test('choosing Sales matches the next CRM preference when zoho is absent', async () => {
    const noZohoRegistry = {
      data: {
        data: [{ id: 'hubspot' }, { id: 'gmail' }, { id: 'slack' }],
      },
    };
    mockApiClient.get.mockImplementation((url: string) => {
      if (url.includes('/oauth/tokens')) return Promise.resolve(nothingConnected);
      if (url.includes('/config-status')) return Promise.resolve(configuredBoth);
      if (url.includes('/available-integrations'))
        return Promise.resolve(noZohoRegistry);
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });

    const user = userEvent.setup();
    render(<AgentLaunchGuide agents={[]} />);

    await screen.findByTestId('agent-launch-guide');
    await flushPromises();
    expect(screen.queryByTestId('launch-step-hubspot')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('launch-role-sales'));

    // Sales prefs walk zoho* -> (miss) -> hubspot (hit).
    await waitFor(() => {
      expect(screen.getByTestId('launch-step-hubspot')).toBeInTheDocument();
    });
    expect(screen.getByTestId('launch-role-sales')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('launch-role-general')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByTestId('launch-step-zoho')).not.toBeInTheDocument();
    // HubSpot has sync ingestion but no direct OAuth flow -> setup deep-link.
    expect(screen.getByTestId('setup-hubspot-cta')).toBeInTheDocument();
    expect(screen.queryByTestId('connect-hubspot-cta')).not.toBeInTheDocument();
  });

  test('switching role re-matches apps from General (finance -> zoho + shopify + outlook)', async () => {
    const user = userEvent.setup();
    render(<AgentLaunchGuide agents={[]} />);

    await screen.findByTestId('agent-launch-guide');
    await flushPromises();
    expect(screen.queryByTestId('launch-step-zoho')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('launch-role-finance'));

    await waitFor(() => {
      expect(screen.getByTestId('launch-step-shopify')).toBeInTheDocument();
    });
    expect(screen.getByTestId('launch-step-zoho')).toBeInTheDocument();
    expect(screen.getByTestId('launch-step-outlook')).toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-gmail')).not.toBeInTheDocument();
  });

  test('auto-hides when every matched app is connected and a Sales agent exists', async () => {
    seedRole('sales');
    mockApiClient.get.mockImplementation((url: string) => {
      if (url.includes('/oauth/tokens')) return Promise.resolve(connectedBoth);
      if (url.includes('/config-status')) return Promise.resolve(configuredBoth);
      if (url.includes('/available-integrations')) return Promise.resolve(fullRegistry);
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });

    render(
      <AgentLaunchGuide
        agents={[{ id: 'a1', name: 'Closer', category: 'Sales' }]}
      />
    );

    await waitFor(() => {
      expect(screen.queryByTestId('agent-launch-guide')).not.toBeInTheDocument();
    });
  });

  test('shows workspace-admin setup guidance instead of server env-var names when provider is unconfigured', async () => {
    seedRole('sales');
    mockApiClient.get.mockImplementation((url: string) => {
      if (url.includes('/oauth/tokens')) return Promise.resolve(nothingConnected);
      if (url.includes('/config-status'))
        return Promise.resolve({ data: { zoho: false, microsoft: false } });
      if (url.includes('/available-integrations')) return Promise.resolve(fullRegistry);
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });

    render(<AgentLaunchGuide agents={[]} />);

    await waitFor(() => {
      expect(screen.getByTestId('provider-setup-zoho')).toHaveTextContent(/workspace admin/i);
    });
    expect(screen.getByTestId('provider-setup-outlook')).toHaveTextContent(/workspace admin/i);
    expect(screen.queryByTestId('connect-zoho-cta')).not.toBeInTheDocument();
    expect(screen.queryByText(/ZOHO_CLIENT_ID|MICROSOFT_CLIENT_ID/)).not.toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Settings' }).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('connect-outlook-cta')).not.toBeInTheDocument();
  });

  test('core profile hides the guide once the role employee exists without connectors', async () => {
    mockIsCapabilityEnabled.mockImplementation(
      (capability: string) => capability !== 'connectors'
    );
    seedRole('sales');
    render(
      <AgentLaunchGuide
        agents={[{ id: 'sales-1', name: 'Sales Employee', category: 'sales' }]}
      />
    );

    await waitFor(() => {
      expect(screen.queryByTestId('agent-launch-guide')).not.toBeInTheDocument();
    });
  });

  test('hire flow posts the Sales category and notifies parent', async () => {
    const onAgentsChanged = jest.fn();
    mockApiClient.post.mockImplementation(async (
      _url: string, _payload: any, config: any
    ) => {
      const op = config?.params?.operation_id;
      return {
        data: {
          success: true,
          data: {
            agent_id: 'new-1',
            agent_name: 'Sales Development Rep',
            category: 'Sales',
            tenant_id: 'company',
            workspace_id: 'ws-a',
            operation_id: `agent:create:${op}`,
            audit_id: `agent:create:${op}`,
            verification: {
              status: 'verified', effect: 'committed',
              audit_id: `agent:create:${op}`,
            },
          },
        },
      };
    });

    const user = userEvent.setup();
    render(<AgentLaunchGuide agents={[]} onAgentsChanged={onAgentsChanged} />);

    await screen.findByTestId('launch-role-sales');
    await user.click(screen.getByTestId('launch-role-sales'));
    await user.click(screen.getByTestId('create-agent-cta'));

    const nameInput = await screen.findByTestId('launch-agent-name-input');
    expect(nameInput).toHaveValue('Sales Development Rep');

    await user.click(screen.getByTestId('launch-agent-submit'));

    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledWith(
        '/api/agents/custom',
        expect.objectContaining({ category: 'Sales', name: 'Sales Development Rep' }),
        expect.objectContaining({
          retry: false,
          params: { operation_id: expect.any(String) },
        })
      );
      expect(onAgentsChanged).toHaveBeenCalledWith('new-1');
    });
  });

  test('does not report a malformed/unverified hire as created', async () => {
    const onAgentsChanged = jest.fn();
    mockApiClient.post.mockImplementation(async (
      _url: string, _payload: any, config: any
    ) => {
      const op = config?.params?.operation_id;
      return {
        data: {
          success: true,
          data: {
            agent_id: 'new-unverified',
            operation_id: `agent:create:${op}`,
            audit_id: `agent:create:${op}`,
            verification: {
              status: 'committed_unverified', effect: 'committed',
              audit_id: `agent:create:${op}`,
            },
          },
        },
      };
    });

    const user = userEvent.setup();
    render(<AgentLaunchGuide agents={[]} onAgentsChanged={onAgentsChanged} />);

    await screen.findByTestId('create-agent-cta');
    await user.click(screen.getByTestId('create-agent-cta'));
    await user.click(screen.getByTestId('launch-agent-submit'));

    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledTimes(1);
    });
    expect(onAgentsChanged).not.toHaveBeenCalled();
  });

  test('sync is scoped to the role employee and reports ingested counts', async () => {
    seedRole('sales');
    mockApiClient.post.mockResolvedValue({
      data: {
        success: true,
        integration_id: 'zoho',
        records_fetched: 42,
        records_ingested: 40,
      },
    });

    const user = userEvent.setup();
    render(
      <AgentLaunchGuide
        agents={[{ id: 'agt-9', name: 'Closer', category: 'sales' }]}
      />
    );

    // The guide stays up until the apps are connected; the sync action must
    // carry the agent id so records are tagged for that employee's memory.
    await waitFor(() => {
      expect(screen.getByTestId('sync-zoho-cta')).toBeEnabled();
    });
    await user.click(screen.getByTestId('sync-zoho-cta'));

    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledWith(
        '/api/data-ingestion/sync/zoho?agent_id=agt-9&force=true'
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId('ingest-results')).toHaveTextContent(
        /fetched 42 records, ingested 40/i
      );
    });
  });

  test('choosing Sales from a fresh General state restores matched apps and scoped sync', async () => {
    mockApiClient.post.mockResolvedValue({
      data: {
        success: true,
        integration_id: 'zoho',
        records_fetched: 5,
        records_ingested: 5,
      },
    });

    const user = userEvent.setup();
    render(
      <AgentLaunchGuide
        agents={[{ id: 'sales-7', name: 'Closer', category: 'Sales' }]}
      />
    );

    await screen.findByTestId('agent-launch-guide');
    await flushPromises();

    // A Sales employee does not satisfy General; the fresh guide stays open
    // with no vendor rows until a role that matches apps is chosen.
    expect(screen.getByTestId('launch-role-general')).toHaveClass('bg-indigo-600');
    expect(screen.getByTestId('launch-general-hint')).toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-zoho')).not.toBeInTheDocument();
    expect(screen.queryByTestId('launch-step-outlook')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sync-zoho-cta')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('launch-role-sales'));

    await waitFor(() => {
      expect(screen.getByTestId('launch-step-zoho')).toBeInTheDocument();
    });
    expect(screen.getByTestId('launch-role-sales')).toHaveClass('bg-indigo-600');
    expect(screen.getByTestId('launch-step-outlook')).toBeInTheDocument();
    expect(screen.queryByTestId('launch-general-hint')).not.toBeInTheDocument();
    expect(localStorage.getItem(ROLE_KEY)).toBe('sales');

    await waitFor(() => {
      expect(screen.getByTestId('sync-zoho-cta')).toBeEnabled();
    });
    await user.click(screen.getByTestId('sync-zoho-cta'));

    await waitFor(() => {
      expect(mockApiClient.post).toHaveBeenCalledWith(
        '/api/data-ingestion/sync/zoho?agent_id=sales-7&force=true'
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId('ingest-results')).toHaveTextContent(
        /fetched 5 records, ingested 5/i
      );
    });
  });

  test('shows pending proposals and keeps the training disclosure collapsed until opened', async () => {
    mockApi.listTrainingProposals.mockResolvedValue([{ id: 'tp-1' }, { id: 'tp-2' }]);
    const user = userEvent.setup();

    render(<AgentLaunchGuide agents={[]} />);

    await waitFor(() => {
      expect(screen.getByTestId('pending-training-badge')).toHaveTextContent(
        '2 training proposals waiting'
      );
    });
    expect(screen.getByTestId('pending-training-badge')).toBeVisible();

    const details = screen.getByTestId('training-details');
    expect(details.tagName).toBe('DETAILS');
    expect(details).not.toHaveAttribute('open');
    expect(screen.getByTestId('training-overview')).toBeVisible();
    expect(screen.getByTestId('training-overview')).toHaveTextContent(/limited access/i);

    const summary = within(details).getByText('How training and review work');
    expect(summary.tagName).toBe('SUMMARY');
    expect(summary).toHaveClass('min-h-11', 'text-sm');

    await user.click(summary);

    expect(details).toHaveAttribute('open');
    expect(within(details).getByText(/New employees are trainees/i)).toBeVisible();
    expect(within(details).getByText(/Run tasks with the Run button/i)).toBeVisible();
    expect(within(details).getByRole('link', { name: 'Approvals' })).toHaveAttribute('href', '/approvals');
    expect(within(details).getByText(/Normal promotion needs readiness/i)).toBeVisible();
    expect(within(details).getByText(/owner exception is recorded with its reason/i)).toBeVisible();
    expect(within(details).getByText(/domain selectors do not create exemptions/i)).toBeVisible();
    expect(within(details).getByText(/A score alone does not promote/i)).toBeVisible();
    expect(within(details).getByText(/Tip: thumbs up\/down after runs teaches it your standards/i)).toBeVisible();
    // Pending proposals stay visible outside the disclosure.
    expect(screen.getByTestId('pending-training-badge')).toBeVisible();
  });

  test.each(['general', 'sales', 'marketing', 'operations', 'finance', 'support'])(
    'restores stored valid %s preference',
    async (savedRole) => {
      seedRole(savedRole);
      render(<AgentLaunchGuide agents={[]} />);

      await screen.findByTestId('agent-launch-guide');
      await waitFor(() => {
        expect(screen.getByTestId(`launch-role-${savedRole}`)).toHaveClass('bg-indigo-600');
      });
    }
  );

  test.each(['__proto__', 'constructor', 'prototype', 'toString', 'valueOf', 'not-a-role', ''])(
    'ignores invalid or special stored preference %p and falls back to General',
    async (savedRole) => {
      seedRole(savedRole);
      render(<AgentLaunchGuide agents={[]} />);

      await screen.findByTestId('agent-launch-guide');
      await flushPromises();

      expect(screen.getByTestId('launch-role-general')).toHaveClass('bg-indigo-600');
      expect(screen.getByTestId('create-agent-cta')).toHaveTextContent('Hire Team Assistant');
      expect(screen.getByTestId('launch-general-hint')).toBeInTheDocument();
      expect(screen.queryByTestId('launch-step-zoho')).not.toBeInTheDocument();
      expect(screen.queryByTestId('launch-step-outlook')).not.toBeInTheDocument();
      expect(screen.queryByTestId('launch-step-gmail')).not.toBeInTheDocument();
    }
  );
});
