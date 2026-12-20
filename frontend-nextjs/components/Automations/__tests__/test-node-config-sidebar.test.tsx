/**
 * NodeConfigSidebar Component Tests
 *
 * Tests verify the REAL NodeConfigSidebar component
 * (components/Automations/NodeConfigSidebar.tsx):
 *
 * - null render without a selected node
 * - metadata fetch (loading / success / failure) for actions and triggers
 * - field rendering for every prop type (text, long text, number, dropdown,
 *   dynamic, markdown, checkbox, array, object, unknown fallback)
 * - config save flows: every input change calls onUpdateNode with the
 *   merged config
 * - connection flows: fetch, auto-select first, stored connectionId,
 *   empty/error states, dynamic-options fetch on connection change
 *   (DROPDOWN-without-options AND DYNAMIC fields)
 * - auth flow: popup open, AUTH_SUCCESS / AUTH_ERROR / AUTH_CANCEL message
 *   handling, authorize failure + throw toasts
 * - Save/Cancel buttons, Manage Connections modal wiring
 * - node switch refetch (metadata + connections reload)
 *
 * Radix Select is mocked (context pattern from JiraIntegration.test.tsx);
 * ManageConnectionsModal is mocked so its own contract is tested separately
 * (test-manage-connections-modal.test.tsx).
 *
 * NOTE on timing: the metadata fetch resolves in a microtask OUTSIDE act(),
 * so React commits the update a scheduler tick later. Every test therefore
 * waits for a METADATA-DEPENDENT element (service icon via getByAltText, a
 * field placeholder, or the connection section) rather than the node label
 * (which renders instantly as a fallback and races the fetch).
 */

import React from 'react';
import userEvent from '@testing-library/user-event';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import NodeConfigSidebar from '../NodeConfigSidebar';
import { apiClient } from '@/lib/api-client';

jest.mock('@/components/ui/use-toast', () => {
  const mockToast = jest.fn();
  return {
    useToast: () => ({ toast: mockToast, dismiss: jest.fn(), toasts: [] }),
    ToastProvider: ({ children }: any) => children,
    __mockToast: mockToast,
  };
});

jest.mock('@/components/ui/select', () => {
  const { createContext, useContext, useState } = jest.requireActual('react');
  const SelectCtx = createContext(null);

  const Select = ({ value, onValueChange, children }: any) => {
    const [open, setOpen] = useState(false);
    return (
      <SelectCtx.Provider value={{ value, onValueChange, open, setOpen }}>
        <div data-testid="select-root">{children}</div>
      </SelectCtx.Provider>
    );
  };
  const SelectTrigger = ({ children, className, ...props }: any) => {
    const { setOpen } = useContext(SelectCtx);
    return (
      <button type="button" className={className} onClick={() => setOpen((o: boolean) => !o)} {...props}>
        {children}
      </button>
    );
  };
  const SelectContent = ({ children }: any) => {
    const { open } = useContext(SelectCtx);
    return open ? <div data-testid="select-content">{children}</div> : null;
  };
  const SelectItem = ({ value, children }: any) => {
    const { onValueChange, setOpen } = useContext(SelectCtx);
    return (
      <span onClick={() => { onValueChange(value); setOpen(false); }}>{children}</span>
    );
  };
  const SelectValue = ({ placeholder }: any) => <span data-testid="select-value">{placeholder}</span>;
  return { Select, SelectTrigger, SelectContent, SelectItem, SelectValue };
});

jest.mock('../ManageConnectionsModal', () => {
  const React = jest.requireActual('react');
  const api: any = { props: null };
  const Mock = (props: any) => {
    api.props = props;
    return React.createElement(
      'div',
      { 'data-testid': 'manage-connections-modal' },
      props.isOpen ? 'Manage modal open' : 'Manage modal closed'
    );
  };
  return { __esModule: true, default: Mock, __testApi: api };
});

const toastMock = () =>
  (jest.requireMock('@/components/ui/use-toast') as any).__mockToast as jest.Mock;
const mcmApi = () =>
  (jest.requireMock('../ManageConnectionsModal') as any).__testApi;

const jsonResponse = (body: any, ok = true, _status?: number) => ({
  ok,
  status: ok ? 200 : 500,
  statusText: ok ? 'OK' : 'Error',
  json: async () => body,
});

const metadata = {
  serviceId: 'slack',
  name: 'Slack',
  icon: 'https://example.com/slack.png',
  auth: { oauth2: true },
  actions: [
    {
      name: 'send_message',
      displayName: 'Send Message',
      description: 'Send a message to a channel',
      props: {
        channel: {
          type: 'DROPDOWN',
          displayName: 'Channel',
          required: true,
          options: { options: [{ label: 'General', value: 'C1' }, { label: 'Random', value: 'C2' }] },
        },
        text: { type: 'SHORT_TEXT', displayName: 'Text', required: true, description: 'Message text', defaultValue: 'hello' },
        body: { type: 'LONG_TEXT', displayName: 'Body', description: 'Long text here' },
        count: { type: 'NUMBER', displayName: 'Count' },
        dry: { type: 'CHECKBOX', displayName: 'Dry run' },
        tags: { type: 'ARRAY', displayName: 'Tags' },
        payload: { type: 'OBJECT', displayName: 'Payload' },
        info: { type: 'MARKDOWN', description: 'Line1\nLine2' },
        dynamic_field: { type: 'DYNAMIC', displayName: 'Dynamic Field' },
        mystery: { type: 'WEIRD_TYPE', displayName: 'Mystery' },
      },
    },
  ],
  triggers: [],
};

const node = {
  id: 'n1',
  type: 'action',
  data: {
    service: 'Slack',
    serviceId: 'slack',
    action: 'send_message',
    label: 'Send Message',
    config: {},
  },
};

const connections = [
  { id: 'conn-1', name: 'Workspace A', status: 'active' },
  { id: 'conn-2', name: 'Workspace B', status: 'expired' },
];

const openSelect = (index = 0) => {
  fireEvent.click(screen.getAllByTestId('select-root')[index].querySelector('button')!);
};

const selectOption = (optionText: string, index = 0) => {
  openSelect(index);
  fireEvent.click(screen.getByText(optionText));
};

// Waits until the metadata has been fetched AND committed (icon renders).
const waitForMetadata = (alt = 'Slack') =>
  waitFor(() => {
    expect(screen.getByAltText(alt)).toBeInTheDocument();
  });

describe('NodeConfigSidebar', () => {
  let fetchSpy: jest.SpyInstance;
  let onUpdateNode: jest.Mock;
  let onClose: jest.Mock;
  let openSpy: jest.SpyInstance;

  beforeEach(() => {
    fetchSpy = jest
      .spyOn(global as any, 'fetch')
      .mockResolvedValue(jsonResponse({}));
    onUpdateNode = jest.fn();
    onClose = jest.fn();
    openSpy = jest.spyOn(window, 'open').mockImplementation(() => null as any);
  });

  it('renders nothing when no node is selected', () => {
    const { container } = render(
      <NodeConfigSidebar
        selectedNode={null}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );
    expect(container.firstChild).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('fetches metadata and shows the loading state while in flight', () => {
    let resolveMetadata: (r: any) => void;
    fetchSpy.mockImplementationOnce(
      () => new Promise((res) => { resolveMetadata = res; })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    expect(screen.getByText('Loading parameters...')).toBeInTheDocument();
    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/external-integrations/slack');

    act(() => {
      resolveMetadata!(jsonResponse(metadata));
    });
  });

  it('shows the fallback icon and service name while metadata is missing', () => {
    let resolveMetadata: (r: any) => void;
    fetchSpy.mockImplementationOnce(
      () => new Promise((res) => { resolveMetadata = res; })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    // header falls back to the node's service name
    expect(screen.getByText('Slack')).toBeInTheDocument();
    expect(screen.getByText('action')).toBeInTheDocument();
    // info box falls back to the node label + generic description
    expect(screen.getByText('Send Message')).toBeInTheDocument();
    expect(screen.getByText('Configure the parameters for this step.')).toBeInTheDocument();

    act(() => {
      resolveMetadata!(jsonResponse(metadata));
    });
  });

  it('renders the action fields from metadata and saves edits to onUpdateNode', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[node]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    // The action info box shows the action's description from metadata
    expect(screen.getByText('Send a message to a channel')).toBeInTheDocument();

    // SHORT_TEXT with default value
    const textInput = screen.getByDisplayValue('hello') as HTMLInputElement;
    fireEvent.change(textInput, { target: { value: 'hello world' } });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({
        config: expect.objectContaining({ text: 'hello world' }),
      })
    );
  });

  it('renders and saves the native Atom Goals create_goal inputs without bridge metadata', async () => {
    const nativeNode = {
      id: 'goal-1',
      type: 'action',
      data: {
        service: 'Atom Goals',
        serviceId: 'goal_management',
        action: 'create_goal',
        label: 'Create Goal',
        config: {},
      },
    };
    render(
      <NodeConfigSidebar
        selectedNode={nativeNode}
        allNodes={[nativeNode]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    // Native catalog props render immediately; no metadata lookup is needed.
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(screen.getByText('Goal title')).toBeInTheDocument();
    expect(screen.getByText('Target date')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Enter a goal title')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('YYYY-MM-DD')).toBeInTheDocument();

    const [titleField, targetDateField] = screen.getAllByRole('textbox');
    fireEvent.change(titleField, {
      target: { value: 'Launch the new workspace' },
    });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'goal-1',
      expect.objectContaining({
        config: expect.objectContaining({ title: 'Launch the new workspace' }),
      })
    );

    fireEvent.change(targetDateField, {
      target: { value: '2026-12-31' },
    });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'goal-1',
      expect.objectContaining({
        config: expect.objectContaining({ target_date: '2026-12-31' }),
      })
    );
  });
  it('syncs classify_text category drafts across node and config updates', async () => {
    const user = userEvent.setup();
    const node = (id: string, categories: string[]) => ({
      id, type: 'action',
      data: {
        service: 'Atom AI', serviceId: 'ai', action: 'classify_text', label: 'Classify Text',
        config: { categories },
      },
    });
    const first = node('ai-1', []), second = node('ai-2', ['history']);
    const view = (selectedNode: typeof first) => (
      <NodeConfigSidebar selectedNode={selectedNode} allNodes={[first, second]} onClose={onClose} onUpdateNode={onUpdateNode} />
    );
    const { rerender } = render(view(first));
    expect(screen.getByText(/test a clear match/i)).toBeInTheDocument();
    let input = screen.getAllByRole('textbox')[1];
    await user.click(input);
    await user.type(input, 'course enrollment, library access ');
    expect(input).toHaveValue('course enrollment, library access ');
    expect(onUpdateNode).toHaveBeenLastCalledWith('ai-1', expect.objectContaining({
      config: expect.objectContaining({ categories: ['course enrollment', 'library access'] }),
    }));
    rerender(view(node('ai-1', ['course enrollment', 'library access'])));
    expect(screen.getAllByRole('textbox')[1]).toHaveValue('course enrollment, library access ');
    await user.tab();
    expect(screen.getAllByRole('textbox')[1]).toHaveValue('course enrollment, library access');
    rerender(view(node('ai-1', ['science', 'math'])));
    expect(screen.getAllByRole('textbox')[1]).toHaveValue('science, math');
    await user.type(screen.getAllByRole('textbox')[1], ', art ');
    rerender(view(second));
    input = screen.getAllByRole('textbox')[1];
    expect(input).toHaveValue('history');
  });

  it('renders and saves the native Atom AI classify_text inputs without bridge metadata', async () => {
    const nativeNode = {
      id: 'ai-1',
      type: 'action',
      data: {
        service: 'Atom AI',
        serviceId: 'ai',
        action: 'classify_text',
        label: 'Classify Text',
        config: {},
      },
    };
    render(
      <NodeConfigSidebar
        selectedNode={nativeNode}
        allNodes={[nativeNode]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    // Native catalog props render immediately; no metadata lookup is needed.
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(screen.getByText('Text')).toBeInTheDocument();
    expect(screen.getByText('Categories (List)')).toBeInTheDocument();

    const [textField, categoriesField] = screen.getAllByRole('textbox');
    fireEvent.change(textField, { target: { value: 'I need a refund' } });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'ai-1',
      expect.objectContaining({
        config: expect.objectContaining({ text: 'I need a refund' }),
      })
    );

    fireEvent.change(categoriesField, {
      target: { value: 'billing, support' },
    });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'ai-1',
      expect.objectContaining({
        config: expect.objectContaining({ categories: ['billing', 'support'] }),
      })
    );
  });

  it('saves qualification as classifier configuration without changing the inputs', () => {
    const classifier = {
      id: 'qualified-ai', type: 'action',
      data: {
        service: 'Atom AI', serviceId: 'ai', action: 'classify_text', label: 'Classify Text',
        config: { text: 'Synthetic billing question', categories: ['Billing', 'Scheduling'] },
      },
    };
    const other = {
      ...classifier, id: 'ordinary-ai',
      data: { ...classifier.data, action: 'summarize_text' },
    };
    const view = (selectedNode: typeof classifier) => (
      <NodeConfigSidebar
        selectedNode={selectedNode} allNodes={[classifier, other]}
        onClose={onClose} onUpdateNode={onUpdateNode}
      />
    );
    const { rerender } = render(view(classifier));
    const setting = screen.getByRole('checkbox', { name: 'Require a qualified model' });
    expect(setting).not.toBeChecked();
    expect(onUpdateNode).not.toHaveBeenCalled();
    fireEvent.click(setting);
    expect(onUpdateNode).toHaveBeenLastCalledWith('qualified-ai', expect.objectContaining({
      config: { ...classifier.data.config, require_qualified_model: true },
    }));
    expect(setting).toBeChecked();
    fireEvent.click(setting);
    expect(onUpdateNode).toHaveBeenLastCalledWith('qualified-ai', expect.objectContaining({
      config: { ...classifier.data.config, require_qualified_model: false },
    }));
    rerender(view(other));
    expect(screen.queryByRole('checkbox', { name: 'Require a qualified model' })).not.toBeInTheDocument();
  });

  it('renders every supported prop type', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    // LONG_TEXT
    expect(screen.getByPlaceholderText('Long text here')).toBeInTheDocument();
    // NUMBER (label is not associated via htmlFor, so target the spinbutton)
    expect(screen.getByRole('spinbutton')).toBeInTheDocument();
    // DROPDOWN static options render once the select is open
    openSelect(1); // select #0 is the connection select, #1 the channel field
    expect(screen.getByText('General')).toBeInTheDocument();
    expect(screen.getByText('Random')).toBeInTheDocument();
    // CHECKBOX (the only switch; the label is not htmlFor-associated)
    expect(screen.getByRole('switch')).toBeInTheDocument();
    // ARRAY
    expect(screen.getByPlaceholderText('Item 1, Item 2...')).toBeInTheDocument();
    // OBJECT
    expect(screen.getByPlaceholderText('{ "key": "value" }')).toBeInTheDocument();
    // MARKDOWN (description split into lines; text nodes are separated by <br>)
    expect(screen.getByText(/Line1/)).toBeInTheDocument();
    expect(screen.getByText(/Line2/)).toBeInTheDocument();
    // DYNAMIC field falls back to "Select an option" before options load
    expect(screen.getByText('Dynamic Field')).toBeInTheDocument();
    // Unknown type fallback
    expect(screen.getByText('Mystery')).toBeInTheDocument();
    expect(screen.getByText('(WEIRD_TYPE)')).toBeInTheDocument();
    // Required badge is rendered for the required SHORT_TEXT field
    expect(screen.getByText('Text')).toBeInTheDocument();
  });

  it('saves NUMBER, ARRAY and CHECKBOX field edits through onUpdateNode', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    const countInput = screen.getByRole('spinbutton');
    fireEvent.change(countInput, { target: { value: '42' } });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({ config: expect.objectContaining({ count: 42 }) })
    );

    fireEvent.change(screen.getByPlaceholderText('Item 1, Item 2...'), {
      target: { value: 'a, b ,c' },
    });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({
        config: expect.objectContaining({ tags: ['a', 'b', 'c'] }),
      })
    );

    fireEvent.click(screen.getByRole('switch'));
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({ config: expect.objectContaining({ dry: true }) })
    );
  });

  it('parses valid JSON in OBJECT fields and ignores invalid JSON', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    const jsonField = screen.getByPlaceholderText('{ "key": "value" }');
    fireEvent.change(jsonField, { target: { value: '{"a": 1}' } });
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({ config: expect.objectContaining({ payload: { a: 1 } }) })
    );

    fireEvent.change(jsonField, { target: { value: '{invalid json' } });
    // invalid JSON is not committed to config
    expect(onUpdateNode.mock.calls.length).toBe(1);
  });

  it('selects a static dropdown option and saves it', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    selectOption('Random', 1);
    expect(onUpdateNode).toHaveBeenLastCalledWith(
      'n1',
      expect.objectContaining({ config: expect.objectContaining({ channel: 'C2' }) })
    );
  });

  it('uses trigger metadata when the action matches a trigger', async () => {
    fetchSpy.mockResolvedValue(
      jsonResponse({
        serviceId: 'gmail',
        name: 'Gmail',
        icon: 'https://example.com/gmail.png',
        actions: [],
        triggers: [
          {
            name: 'new_email',
            displayName: 'New Email',
            description: 'Fires on new email',
            props: {
              folder: { type: 'SHORT_TEXT', displayName: 'Folder', description: 'Which folder' },
            },
          },
        ],
      })
    );
    render(
      <NodeConfigSidebar
        selectedNode={{
          id: 'n2',
          type: 'trigger',
          data: { service: 'Gmail', serviceId: 'gmail', action: 'new_email', label: 'New Email', config: {} },
        }}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata('Gmail');
    expect(screen.getByText('Fires on new email')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Which folder')).toBeInTheDocument();
  });

  it('shows the no-parameters empty state and survives metadata fetch failure', async () => {
    fetchSpy.mockRejectedValueOnce(new Error('metadata down'));
    const { rerender } = render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(
        screen.getByText('No configurable parameters found for this action.')
      ).toBeInTheDocument();
    });

    // Successful fetch of an action with no props also hits the empty state
    fetchSpy.mockResolvedValue(
      jsonResponse({ serviceId: 'x', name: 'X', icon: 'https://example.com/x.png', auth: null, actions: [{ name: 'a', displayName: 'A' }], triggers: [] })
    );
    rerender(
      <NodeConfigSidebar
        selectedNode={{ ...node, data: { ...node.data, serviceId: 'x', action: 'a' } }}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );
    await waitForMetadata('X');
    await waitFor(() => {
      expect(
        screen.getByText('No configurable parameters found for this action.')
      ).toBeInTheDocument();
    });
  });

  it('survives a metadata response that is not ok', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata, false));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(
        screen.getByText('No configurable parameters found for this action.')
      ).toBeInTheDocument();
    });
  });

  it('fetches connections for auth pieces and auto-selects the first one', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValue(jsonResponse(connections));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/connections?integration_id=slack'
      );
    });
    await waitFor(() => {
      expect(onUpdateNode).toHaveBeenCalledWith(
        'n1',
        expect.objectContaining({ config: expect.objectContaining({ connectionId: 'conn-1' }) })
      );
    });
    // dynamic options are fetched for the DYNAMIC field after connection change
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/integrations/dynamic-options',
        expect.objectContaining({ method: 'POST' })
      );
    });
    const dynamicBody = JSON.parse(
      fetchSpy.mock.calls.find(([url]: any) => url === '/api/v1/integrations/dynamic-options')![1].body
    );
    expect(dynamicBody).toMatchObject({
      pieceId: 'slack',
      actionName: 'send_message',
      propertyName: 'dynamic_field',
      connectionId: 'conn-1',
    });
  });

  it('restores the stored connectionId from the node config', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValue(jsonResponse(connections));
    const storedNode = {
      ...node,
      data: { ...node.data, config: { connectionId: 'conn-2' } },
    };
    render(
      <NodeConfigSidebar
        selectedNode={storedNode}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      // Auto-selection of conn-1 must NOT happen; no update with conn-1
      expect(onUpdateNode).not.toHaveBeenCalledWith(
        'n1',
        expect.objectContaining({ config: expect.objectContaining({ connectionId: 'conn-1' }) })
      );
    });
  });

  it('shows the empty connection state and survives connection fetch failure', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([], false));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Select a connection')).toBeInTheDocument();
    });
    // open the connection dropdown -> empty state message
    openSelect(0);
    expect(
      screen.getByText('No connections found. Add one below.')
    ).toBeInTheDocument();
  });

  it('survives a malformed (non-array) connections response', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse({ not: 'an array' }));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    // Sidebar must not crash and must still render the fields
    await waitFor(() => {
      expect(screen.getByAltText('Slack')).toBeInTheDocument();
    });
    expect(screen.getByDisplayValue('hello')).toBeInTheDocument();
    openSelect(0);
    expect(
      screen.getByText('No connections found. Add one below.')
    ).toBeInTheDocument();
  });

  it('changes the selected connection and refetches dynamic options', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse(connections));
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ options: [{ label: 'Sales', value: 'team-sales' }] })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith('/api/v1/connections?integration_id=slack');
    });

    openSelect(0);
    fireEvent.click(screen.getByText('Workspace B'));

    await waitFor(() => {
      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'n1',
        expect.objectContaining({ config: expect.objectContaining({ connectionId: 'conn-2' }) })
      );
    });
    // the LAST dynamic-options call carries the newly selected connection
    const dynamicBody = JSON.parse(
      fetchSpy.mock.calls.filter(
        ([url]: any) => url === '/api/v1/integrations/dynamic-options'
      ).pop()![1].body
    );
    expect(dynamicBody).toMatchObject({ propertyName: 'dynamic_field', connectionId: 'conn-2' });
  });

  it('renders dynamic options fetched for a DROPDOWN field without static options', async () => {
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({
        ...metadata,
        actions: [
          {
            ...metadata.actions[0],
            props: {
              ...metadata.actions[0].props,
              region: { type: 'DROPDOWN', displayName: 'Region', options: undefined },
            },
          },
        ],
      })
    );
    fetchSpy.mockResolvedValueOnce(jsonResponse(connections));
    // dynamic_field (DYNAMIC) fetches first, then region (DROPDOWN, no options)
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ options: [{ label: 'Sales', value: 'team-sales' }] })
    );
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ options: [{ label: 'EMEA', value: 'region-emea' }] })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByText('Region')).toBeInTheDocument();
    });
    // connection auto-selection triggers the region options fetch
    await waitFor(() => {
      const regionCall = fetchSpy.mock.calls.find(([url, init]: any) => {
        if (url !== '/api/v1/integrations/dynamic-options') return false;
        return JSON.parse(init.body).propertyName === 'region';
      });
      expect(regionCall).toBeDefined();
    });
    // select the returned dynamic option (select index: 0=connection,
    // 1=channel, 2=dynamic_field, 3=region)
    openSelect(3);
    fireEvent.click(screen.getByText('EMEA'));
    await waitFor(() => {
      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'n1',
        expect.objectContaining({ config: expect.objectContaining({ region: 'region-emea' }) })
      );
    });
  });

  it('opens the auth popup and refetches connections on AUTH_SUCCESS', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([]));
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ url: 'https://oauth.example.com/start' })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Add New Connection'));

    await waitFor(() => {
      expect(openSpy).toHaveBeenCalledWith(
        'https://oauth.example.com/start',
        'Connect Integration',
        expect.stringContaining('width=600')
      );
    });

    const before = fetchSpy.mock.calls.length;
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'AUTH_SUCCESS' },
        })
      );
    });
    await waitFor(() => {
      // connections were refetched after auth success
      expect(fetchSpy.mock.calls.length).toBeGreaterThan(before);
    });
    // Add New Connection is re-enabled after auth success
    expect(screen.getByTitle('Add New Connection')).toBeEnabled();
  });

  it('stops the auth loading state on AUTH_ERROR', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([]));
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ url: 'https://oauth.example.com/start' })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Add New Connection'));
    expect(screen.getByTitle('Add New Connection')).toBeDisabled();

    // wait for the popup to open (the message listener is registered right
    // after window.open) so the AUTH_ERROR message cannot be lost
    await waitFor(() => {
      expect(openSpy).toHaveBeenCalled();
    });
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', { data: { type: 'AUTH_ERROR' } })
      );
    });
    // button is enabled again after the error message
    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeEnabled();
    });
  });

  it('stops the auth loading state on AUTH_CANCEL', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([]));
    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ url: 'https://oauth.example.com/start' })
    );
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Add New Connection'));
    await waitFor(() => {
      expect(openSpy).toHaveBeenCalled();
    });
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', { data: { type: 'AUTH_CANCEL' } })
      );
    });
    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeEnabled();
    });
  });

  it('toasts when the authorize API fails', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([]));
    fetchSpy.mockResolvedValueOnce(jsonResponse({}, false, 500));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Add New Connection'));

    await waitFor(() => {
      expect(toastMock()).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Authentication Failed',
          description: 'Could not initiate the authentication flow. Please try again.',
          variant: 'error',
        })
      );
    });
    expect(openSpy).not.toHaveBeenCalled();
  });

  it('toasts when the authorize request throws', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse([]));
    fetchSpy.mockRejectedValueOnce(new Error('network'));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(screen.getByTitle('Add New Connection')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Add New Connection'));

    await waitFor(() => {
      expect(toastMock()).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Authentication Failed' })
      );
    });
  });

  it('fetches dynamic options for fields refreshed by a changed field', async () => {
    const refreshMetadata = {
      ...metadata,
      actions: [
        {
          ...metadata.actions[0],
          props: {
            ...metadata.actions[0].props,
            region: {
              type: 'DROPDOWN',
              displayName: 'Region',
              options: { options: [{ label: 'US', value: 'us' }] },
              refreshers: ['team'],
            },
            team: {
              type: 'DROPDOWN',
              displayName: 'Team',
              options: { options: [{ label: 'Team A', value: 'team-a' }] },
            },
          },
        },
      ],
    };
    fetchSpy.mockResolvedValue(jsonResponse(refreshMetadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitForMetadata();
    // changing 'team' triggers the refresher for 'region'
    // (select index: 0=connection, 1=channel, 2=dynamic_field, 3=region, 4=team)
    selectOption('Team A', 4);
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/integrations/dynamic-options',
        expect.anything()
      );
    });
    const body = JSON.parse(
      fetchSpy.mock.calls.find(([url]: any) => url === '/api/v1/integrations/dynamic-options')![1].body
    );
    expect(body.propertyName).toBe('region');
  });

  it('survives a dynamic-options fetch failure', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValueOnce(jsonResponse(connections));
    fetchSpy.mockRejectedValueOnce(new Error('dynamic down'));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith('/api/v1/connections?integration_id=slack');
    });
    await waitFor(() => {
      expect(onUpdateNode).toHaveBeenCalledWith(
        'n1',
        expect.objectContaining({ config: expect.objectContaining({ connectionId: 'conn-1' }) })
      );
    });
    // no crash: fields still render with the default value
    expect(screen.getByDisplayValue('hello')).toBeInTheDocument();
  });

  it('shows draft guidance and closes via the Close step settings and Done buttons', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );
    await waitForMetadata();

    expect(
      screen.getByText('Edits stay in this draft. Select Save in the workflow toolbar to keep them.')
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /close step settings/i }));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /^done$/i }));
    expect(onClose).toHaveBeenCalledTimes(2);

    expect(screen.queryByRole('button', { name: /cancel/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /save step/i })).not.toBeInTheDocument();
  });

  it('opens the manage connections modal and wires onConnectionsUpdated', async () => {
    fetchSpy.mockResolvedValueOnce(jsonResponse(metadata));
    fetchSpy.mockResolvedValue(jsonResponse(connections));
    render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    // wait for THIS test's metadata to commit (connection section renders)
    await waitFor(() => {
      expect(screen.getByTitle('Manage Connections')).toBeInTheDocument();
    });
    expect(mcmApi().props).not.toBeNull();
    expect(mcmApi().props.integrationId).toBe('slack');
    expect(mcmApi().props.integrationName).toBe('Slack');
    expect(mcmApi().props.isOpen).toBe(false);

    fireEvent.click(screen.getByTitle('Manage Connections'));
    expect(mcmApi().props.isOpen).toBe(true);

    // onConnectionsUpdated triggers a connections refetch
    const before = fetchSpy.mock.calls.filter(([url]: any) =>
      String(url).startsWith('/api/v1/connections')
    ).length;
    act(() => {
      mcmApi().props.onConnectionsUpdated();
    });
    await waitFor(() => {
      expect(
        fetchSpy.mock.calls.filter(([url]: any) =>
          String(url).startsWith('/api/v1/connections')
        ).length
      ).toBeGreaterThan(before);
    });
  });

  it('refetches metadata when the selected node changes', async () => {
    fetchSpy.mockResolvedValue(jsonResponse(metadata));
    const { rerender } = render(
      <NodeConfigSidebar
        selectedNode={node}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );
    await waitForMetadata();
    const metadataCalls = fetchSpy.mock.calls.filter(([url]: any) =>
      String(url).includes('/api/v1/external-integrations/')
    ).length;

    rerender(
      <NodeConfigSidebar
        selectedNode={{ ...node, id: 'n2', data: { ...node.data, serviceId: 'gmail' } }}
        allNodes={[]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );
    await waitFor(() => {
      expect(
        fetchSpy.mock.calls.filter(([url]: any) =>
          String(url).includes('/api/v1/external-integrations/')
        ).length
      ).toBeGreaterThan(metadataCalls);
    });
    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/external-integrations/gmail');
  });

  describe('native Atom Tables > Create Row', () => {
    const workspaceTablesPayload = [
      {
        id: 'tbl_customers',
        name: 'Customers',
        description: 'Customer records',
        columns: [
          { id: 'col_name', name: 'Full name', column_type: 'text', required: true, position: 0 },
          { id: 'col_age', name: 'Age', column_type: 'number', required: false, position: 1 },
          { id: 'col_active', name: 'Active', column_type: 'checkbox', required: false, position: 2 },
          { id: 'col_status', name: 'Status', column_type: 'select', required: false, options: ['New', 'Qualified'], position: 3 },
          { id: 'col_joined', name: 'Joined', column_type: 'date', required: false, position: 4 },
        ],
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-02T00:00:00Z',
      },
      {
        id: 'tbl_orders',
        name: 'Orders',
        description: 'Order records',
        columns: [
          { id: 'col_total', name: 'Total', column_type: 'number', required: false, position: 0 },
          { id: 'col_note', name: 'Note', column_type: 'text', required: false, position: 1 },
        ],
        created_at: '2026-01-03T00:00:00Z',
        updated_at: '2026-01-04T00:00:00Z',
      },
    ];

    let apiClientGetSpy: jest.SpyInstance;

    beforeEach(() => {
      apiClientGetSpy = jest.spyOn(apiClient, 'get').mockResolvedValue({ data: workspaceTablesPayload });
    });

    afterEach(() => {
      apiClientGetSpy.mockRestore();
    });

    const workspaceNode = (config: Record<string, any> = {}, id = 'table-1') => ({
      id,
      type: 'action',
      data: {
        service: 'Atom Tables',
        serviceId: 'workspace_table',
        action: 'create_row',
        label: 'Create Row',
        config,
      },
    });

    const renderWorkspaceNode = (selectedNode: any = workspaceNode()) => (
      <NodeConfigSidebar
        selectedNode={selectedNode}
        allNodes={[selectedNode]}
        onClose={onClose}
        onUpdateNode={onUpdateNode}
      />
    );

    it('loads workspace tables via apiClient with a loading state and selects by stable ID', async () => {
      let resolveTables!: (r: any) => void;
      apiClientGetSpy.mockImplementationOnce(
        () => new Promise((res) => { resolveTables = res; })
      );
      render(renderWorkspaceNode());

      expect(apiClientGetSpy).toHaveBeenCalledWith('/api/workspace-tables');
      expect(fetchSpy).not.toHaveBeenCalled();
      expect(screen.getByText('Loading workspace tables...')).toBeInTheDocument();

      act(() => {
        resolveTables!({ data: workspaceTablesPayload });
      });

      await waitFor(() => {
        expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
      });
      selectOption('Customers', 0);
      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'table-1',
        expect.objectContaining({
          config: expect.objectContaining({ table_id: 'tbl_customers', data: {} }),
        })
      );
      expect(screen.getByLabelText('Full name')).toBeInTheDocument();
      expect(screen.getByLabelText('Age')).toBeInTheDocument();
    });

    it('shows an empty state when the workspace has no tables', async () => {
      apiClientGetSpy.mockResolvedValueOnce({ data: [] });
      render(renderWorkspaceNode());

      await screen.findByText('No tables available.');
      expect(screen.getByText(/Create a table in Atom Tables/)).toBeInTheDocument();
    });

    it('shows a failed state and retries the table listing', async () => {
      apiClientGetSpy.mockRejectedValueOnce(Object.assign(
        new Error('Request failed with status code 500'),
        { response: { status: 500, data: { detail: 'Server error' } } }
      ));
      render(renderWorkspaceNode());

      await screen.findByText('Failed to load workspace tables.');
      expect(screen.getByRole('alert')).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: /retry/i }));
      await waitFor(() => {
        expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
      });
      expect(apiClientGetSpy).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('Failed to load workspace tables.')).not.toBeInTheDocument();
    });

    it('persists typed values including false and 0 from checkbox column_type and clears stale values on table switch', async () => {
      render(renderWorkspaceNode());
      await waitFor(() => {
        expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
      });

      selectOption('Customers', 0);
      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Ada' } });
      fireEvent.change(screen.getByLabelText('Age'), { target: { value: '0' } });
      const activeSwitch = screen.getByRole('switch', { name: 'Active' });
      fireEvent.click(activeSwitch);
      fireEvent.click(activeSwitch);

      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'table-1',
        expect.objectContaining({
          config: expect.objectContaining({
            table_id: 'tbl_customers',
            data: { 'Full name': 'Ada', Age: 0, Active: false },
          }),
        })
      );

      selectOption('Orders', 0);
      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'table-1',
        expect.objectContaining({
          config: expect.objectContaining({ table_id: 'tbl_orders', data: {} }),
        })
      );
      expect(screen.getByLabelText('Total')).toBeInTheDocument();
      expect(screen.queryByLabelText('Full name')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Age')).not.toBeInTheDocument();
    });

    it('reuses the loaded table list when the same node ID rerenders with edit-driven data', async () => {
      const initialNode = workspaceNode();
      const { rerender } = render(renderWorkspaceNode(initialNode));
      await waitFor(() => {
        expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
      });
      expect(apiClientGetSpy).toHaveBeenCalledTimes(1);

      selectOption('Customers', 0);
      const afterTableSelect = onUpdateNode.mock.calls[onUpdateNode.mock.calls.length - 1][1];
      rerender(renderWorkspaceNode({ ...initialNode, data: afterTableSelect }));
      expect(apiClientGetSpy).toHaveBeenCalledTimes(1);
      expect(screen.getByLabelText('Full name')).toBeInTheDocument();

      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Ada' } });
      const afterNameEdit = onUpdateNode.mock.calls[onUpdateNode.mock.calls.length - 1][1];
      rerender(renderWorkspaceNode({ ...initialNode, data: afterNameEdit }));

      expect(apiClientGetSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByText('Loading workspace tables...')).not.toBeInTheDocument();
      expect((screen.getByLabelText('Full name') as HTMLInputElement).value).toBe('Ada');

      fireEvent.change(screen.getByLabelText('Age'), { target: { value: '0' } });
      const afterAgeEdit = onUpdateNode.mock.calls[onUpdateNode.mock.calls.length - 1][1];
      rerender(renderWorkspaceNode({ ...initialNode, data: afterAgeEdit }));

      expect(apiClientGetSpy).toHaveBeenCalledTimes(1);
      expect((screen.getByLabelText('Full name') as HTMLInputElement).value).toBe('Ada');
      expect((screen.getByLabelText('Age') as HTMLInputElement).value).toBe('0');
    });

    it('retains stored values for the same table on reopen and honors false and 0', async () => {
      const storedNode = workspaceNode({
        table_id: 'tbl_customers',
        data: { 'Full name': 'Ada', Age: 0, Active: false, Status: 'New' },
      });
      const { rerender } = render(renderWorkspaceNode(storedNode));

      await waitFor(() => {
        expect((screen.getByLabelText('Full name') as HTMLInputElement).value).toBe('Ada');
      });
      expect((screen.getByLabelText('Age') as HTMLInputElement).value).toBe('0');
      expect(screen.getByRole('switch', { name: 'Active' })).not.toBeChecked();

      rerender(renderWorkspaceNode(null as any));
      rerender(renderWorkspaceNode(storedNode));
      await waitFor(() => {
        expect((screen.getByLabelText('Full name') as HTMLInputElement).value).toBe('Ada');
      });
      expect((screen.getByLabelText('Age') as HTMLInputElement).value).toBe('0');
      expect(screen.getByRole('switch', { name: 'Active' })).not.toBeChecked();

      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Ada Lovelace' } });
      expect(onUpdateNode).toHaveBeenLastCalledWith(
        'table-1',
        expect.objectContaining({
          config: expect.objectContaining({
            table_id: 'tbl_customers',
            data: expect.objectContaining({
              'Full name': 'Ada Lovelace',
              Age: 0,
              Active: false,
            }),
          }),
        })
      );
    });

    it('ignores a stale table listing response after the selected node changes', async () => {
      let resolveFirst!: (r: any) => void;
      let resolveSecond!: (r: any) => void;
      apiClientGetSpy
        .mockImplementationOnce(() => new Promise((res) => { resolveFirst = res; }))
        .mockImplementationOnce(() => new Promise((res) => { resolveSecond = res; }));

      const firstNode = workspaceNode({}, 'table-a');
      const secondNode = workspaceNode({}, 'table-b');
      const { rerender } = render(renderWorkspaceNode(firstNode));
      expect(apiClientGetSpy).toHaveBeenCalledTimes(1);

      rerender(renderWorkspaceNode(secondNode));
      await waitFor(() => {
        expect(apiClientGetSpy).toHaveBeenCalledTimes(2);
      });

      act(() => {
        resolveSecond({
          data: [{
            id: 'tbl_orders',
            name: 'Orders',
            description: 'Order records',
            columns: [{ id: 'col_total', name: 'Total', column_type: 'number', required: false, position: 0 }],
            created_at: '2026-01-03T00:00:00Z',
            updated_at: '2026-01-04T00:00:00Z',
          }],
        });
      });
      await waitFor(() => {
        expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
      });
      selectOption('Orders', 0);
      expect(screen.getByLabelText('Total')).toBeInTheDocument();

      act(() => {
        resolveFirst({ data: workspaceTablesPayload });
      });
      await waitFor(() => {
        expect(screen.getByLabelText('Total')).toBeInTheDocument();
      });
      expect(screen.queryByText('Customers')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Full name')).not.toBeInTheDocument();
    });

    describe('When a row changes', () => {
      let apiClientPostSpy: jest.SpyInstance;

      beforeEach(() => {
        apiClientPostSpy = jest.spyOn(apiClient, 'post').mockResolvedValue({ data: {} });
      });

      afterEach(() => {
        apiClientPostSpy.mockRestore();
      });

      const triggerNode = (
        config: Record<string, any> = {},
        id = 'trigger-1',
        extraData: Record<string, any> = {}
      ) => ({
        id,
        type: 'trigger',
        data: {
          service: 'Atom Tables',
          serviceId: 'workspace_table',
          action: 'row_changed',
          label: 'When a row changes',
          config,
          ...extraData,
        },
      });

      const savedWorkflowFor = (
        triggerConfig: Record<string, any>,
        nodeId = 'trigger-1',
        workflowId = 'wf-1'
      ) => ({
        id: workflowId,
        nodes: [
          {
            id: nodeId,
            type: 'trigger',
            config: {
              workspace_table_trigger: triggerConfig,
            },
          },
        ],
      });

      const bindingFor = (overrides: Record<string, any> = {}) => ({
        id: 'binding-1',
        table_id: 'tbl_customers',
        workflow_id: 'wf-1',
        trigger_node_id: 'trigger-1',
        event_type: 'row_created',
        enabled: false,
        revision: 1,
        ...overrides,
      });

      it('uses the shared table loading/retry state, renders event types, and saves exact trigger config', async () => {
        apiClientGetSpy
          .mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 500'), {
            response: { status: 500 },
          }))
          .mockResolvedValueOnce({ data: workspaceTablesPayload });

        render(renderWorkspaceNode(triggerNode()));

        expect(apiClientGetSpy).toHaveBeenCalledWith('/api/workspace-tables');
        expect(fetchSpy).not.toHaveBeenCalled();
        expect(screen.getByText('Loading workspace tables...')).toBeInTheDocument();
        await screen.findByText('Failed to load workspace tables.');

        fireEvent.click(screen.getByRole('button', { name: /retry/i }));
        await waitFor(() => {
          expect(screen.getByLabelText('Workspace table')).toBeInTheDocument();
        });
        expect(apiClientGetSpy).toHaveBeenCalledTimes(2);

        openSelect(1);
        expect(screen.getByText('Row created')).toBeInTheDocument();
        expect(screen.getByText('Row updated')).toBeInTheDocument();
        expect(screen.getByText('Row deleted')).toBeInTheDocument();
        expect(screen.getByText('row_created')).toBeInTheDocument();
        expect(screen.getByText('row_updated')).toBeInTheDocument();
        expect(screen.getByText('row_deleted')).toBeInTheDocument();
        fireEvent.click(screen.getByText('Row created'));

        selectOption('Customers', 0);
        expect(onUpdateNode).toHaveBeenLastCalledWith(
          'trigger-1',
          expect.objectContaining({
            config: expect.objectContaining({
              workspace_table_trigger: {
                table_id: 'tbl_customers',
                event_type: 'row_created',
              },
            }),
          })
        );

        selectOption('row_deleted', 1);
        const savedConfig = onUpdateNode.mock.calls[onUpdateNode.mock.calls.length - 1][1].config;
        expect(savedConfig).toEqual({
          workspace_table_trigger: {
            table_id: 'tbl_customers',
            event_type: 'row_deleted',
          },
        });
        expect(savedConfig.event_subscription).toBeUndefined();
        expect(savedConfig.parameters).toBeUndefined();
        expect(screen.getByText(/save the workflow first/i)).toBeInTheDocument();
      });

      it('explains save first for new/unsaved triggers and rejects a changed selection before reading bindings', async () => {
        const savedConfig = { table_id: 'tbl_customers', event_type: 'row_updated' };
        const workflowReads: string[] = [];
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            workflowReads.push(url);
            return Promise.resolve({
              data: savedWorkflowFor(savedConfig),
            });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return Promise.resolve({
              data: [bindingFor({ event_type: 'row_updated', enabled: true, revision: 2 })],
            });
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });

        // Brand-new trigger with no saved workflow id: no readback/binding calls.
        const view = render(renderWorkspaceNode(triggerNode({})));
        await screen.findByLabelText('Workspace table');
        expect(screen.getByText(/save the workflow first/i)).toBeInTheDocument();
        expect(apiClientGetSpy).toHaveBeenCalledTimes(1);
        expect(workflowReads).toHaveLength(0);

        // Saved workflow whose saved trigger config differs from the current draft.
        const editedTrigger = triggerNode({
          workspace_table_trigger: { table_id: 'tbl_customers', event_type: 'row_deleted' },
        }, 'trigger-1', { _workflowId: 'wf-1' });
        view.rerender(renderWorkspaceNode(editedTrigger));
        await screen.findByText(/save the workflow first/i);
        expect(workflowReads).toHaveLength(1);
        expect(
          apiClientGetSpy.mock.calls.some(([url]: any) =>
            String(url).endsWith('/bindings')
          )
        ).toBe(false);
        expect(apiClientPostSpy).not.toHaveBeenCalled();
      });

      it('ignores stale binding list and transition responses after the selection changes', async () => {
        const savedConfig = { table_id: 'tbl_customers', event_type: 'row_updated' };
        let resolveBindings!: (r: any) => void;
        const bindingsPromise = new Promise((res) => { resolveBindings = res; });
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            return Promise.resolve({ data: savedWorkflowFor(savedConfig) });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return bindingsPromise;
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });

        const savedTrigger = triggerNode(
          { workspace_table_trigger: savedConfig },
          'trigger-1',
          { _workflowId: 'wf-1' }
        );
        const view = render(renderWorkspaceNode(savedTrigger));
        await waitFor(() => {
          expect(apiClientGetSpy).toHaveBeenCalledWith(
            '/api/workspace-tables/tbl_customers/bindings'
          );
        });
        await screen.findByLabelText('Workspace table');
        expect(screen.getByText('Checking the saved trigger...')).toBeInTheDocument();

        // Changing the event invalidates the in-flight old binding list.
        selectOption('row_deleted', 1);
        await screen.findByText(/save the workflow first/i);
        act(() => {
          resolveBindings({
            data: [bindingFor({ event_type: 'row_updated', enabled: true, revision: 5 })],
          });
        });
        await waitFor(() => {
          expect(screen.getByText(/save the workflow first/i)).toBeInTheDocument();
        });
        expect(screen.queryByText('Enabled')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^disable$/i })).not.toBeInTheDocument();

        // A transition response that resolves after the selection changes must
        // also be ignored instead of switching the new selection's state.
        view.unmount();
        let resolveEnable!: (r: any) => void;
        const enablePromise = new Promise((res) => { resolveEnable = res; });
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            return Promise.resolve({ data: savedWorkflowFor(savedConfig) });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return Promise.resolve({
              data: [bindingFor({ event_type: 'row_updated', enabled: false, revision: 6 })],
            });
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });
        apiClientPostSpy.mockImplementationOnce(() => enablePromise);

        render(renderWorkspaceNode(savedTrigger));
        await screen.findByText('Disabled');
        await screen.findByLabelText('Workspace table');
        fireEvent.click(screen.getByRole('button', { name: /^enable$/i }));
        await waitFor(() => {
          expect(apiClientPostSpy).toHaveBeenCalledWith(
            '/api/workspace-tables/tbl_customers/bindings/binding-1/enable',
            { expected_revision: 6 }
          );
        });

        selectOption('row_deleted', 1);
        await screen.findByText(/save the workflow first/i);
        act(() => {
          resolveEnable({
            data: bindingFor({ event_type: 'row_updated', enabled: true, revision: 7 }),
          });
        });
        await waitFor(() => {
          expect(screen.getByText(/save the workflow first/i)).toBeInTheDocument();
        });
        expect(screen.queryByText('Enabled')).not.toBeInTheDocument();
        expect(screen.queryByText('Disabled')).not.toBeInTheDocument();
      });

      it('creates a disabled binding for a saved trigger, then enables and disables with exact expected_revision payloads', async () => {
        const savedConfig = { table_id: 'tbl_customers', event_type: 'row_created' };
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            return Promise.resolve({ data: savedWorkflowFor(savedConfig) });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return Promise.resolve({ data: [] });
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });

        const created = bindingFor({ enabled: false, revision: 1 });
        const enabled = bindingFor({ enabled: true, revision: 2 });
        const disabled = bindingFor({ enabled: false, revision: 3 });
        apiClientPostSpy
          .mockResolvedValueOnce({ data: created })
          .mockResolvedValueOnce({ data: enabled })
          .mockResolvedValueOnce({ data: disabled });

        render(
          renderWorkspaceNode(
            triggerNode(
              { workspace_table_trigger: savedConfig },
              'trigger-1',
              { _workflowId: 'wf-1' }
            )
          )
        );

        await screen.findByText('Disabled');
        expect(apiClientPostSpy).toHaveBeenCalledTimes(1);
        expect(apiClientPostSpy).toHaveBeenNthCalledWith(
          1,
          '/api/workspace-tables/tbl_customers/bindings',
          {
            workflow_id: 'wf-1',
            trigger_node_id: 'trigger-1',
            event_type: 'row_created',
          }
        );
        expect(screen.getByText('Binding revision 1')).toBeInTheDocument();
        expect(apiClientPostSpy.mock.calls.some(([url]: any) => String(url).endsWith('/enable'))).toBe(false);

        fireEvent.click(screen.getByRole('button', { name: /^enable$/i }));
        await waitFor(() => {
          expect(apiClientPostSpy).toHaveBeenCalledTimes(2);
        });
        expect(apiClientPostSpy).toHaveBeenNthCalledWith(
          2,
          '/api/workspace-tables/tbl_customers/bindings/binding-1/enable',
          { expected_revision: 1 }
        );
        await screen.findByText('Enabled');
        expect(screen.getByText('Binding revision 2')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: /^disable$/i }));
        await waitFor(() => {
          expect(apiClientPostSpy).toHaveBeenCalledTimes(3);
        });
        expect(apiClientPostSpy).toHaveBeenNthCalledWith(
          3,
          '/api/workspace-tables/tbl_customers/bindings/binding-1/disable',
          { expected_revision: 2 }
        );
        await screen.findByText('Disabled');
        expect(screen.getByText('Binding revision 3')).toBeInTheDocument();
        expect(apiClientPostSpy).toHaveBeenCalledTimes(3);
      });

      it('shows authoritative binding state and keeps old state truthful on stale and mismatch errors', async () => {
        const savedConfig = { table_id: 'tbl_customers', event_type: 'row_created' };
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            return Promise.resolve({ data: savedWorkflowFor(savedConfig) });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return Promise.resolve({
              data: [
                bindingFor({ enabled: true, revision: 4 }),
                bindingFor({
                  id: 'binding-other',
                  event_type: 'row_deleted',
                  enabled: false,
                  revision: 9,
                }),
              ],
            });
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });
        apiClientPostSpy
          .mockRejectedValueOnce({
            response: {
              status: 409,
              data: {
                detail: {
                  error: 'stale_revision',
                  message: 'Binding revision is stale',
                  current_revision: 5,
                },
              },
            },
          })
          .mockRejectedValueOnce({
            response: {
              status: 409,
              data: {
                detail: {
                  error: 'binding_mismatch',
                  message: 'Trigger node event_type does not match the binding event_type',
                },
              },
            },
          });

        render(
          renderWorkspaceNode(
            triggerNode(
              { workspace_table_trigger: savedConfig },
              'trigger-1',
              { _workflowId: 'wf-1' }
            )
          )
        );

        await screen.findByText('Enabled');
        expect(screen.getByText('Binding revision 4')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /^disable$/i })).toBeInTheDocument();
        expect(apiClientPostSpy).not.toHaveBeenCalled();

        fireEvent.click(screen.getByRole('button', { name: /^disable$/i }));
        await waitFor(() => {
          expect(screen.getByRole('alert')).toHaveTextContent('Binding revision is stale');
        });
        expect(screen.getByRole('alert')).toHaveTextContent('stale_revision');
        expect(screen.getByText('Enabled')).toBeInTheDocument();
        expect(screen.getByText('Binding revision 4')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /^disable$/i })).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: /^disable$/i }));
        await waitFor(() => {
          expect(screen.getByRole('alert')).toHaveTextContent(
            'Trigger node event_type does not match the binding event_type'
          );
        });
        expect(screen.getByRole('alert')).toHaveTextContent('binding_mismatch');
        expect(screen.getByText('Enabled')).toBeInTheDocument();
        expect(screen.getByText('Binding revision 4')).toBeInTheDocument();
        expect(apiClientPostSpy).toHaveBeenCalledTimes(2);
        expect(apiClientPostSpy).toHaveBeenNthCalledWith(
          1,
          '/api/workspace-tables/tbl_customers/bindings/binding-1/disable',
          { expected_revision: 4 }
        );
      });

      it('reopens a saved trigger with stable binding state across same-node rerenders', async () => {
        const savedConfig = { table_id: 'tbl_customers', event_type: 'row_updated' };
        apiClientGetSpy.mockImplementation((url: string) => {
          if (url === '/api/workspace-tables') {
            return Promise.resolve({ data: workspaceTablesPayload });
          }
          if (url === '/api/v1/workflows/workflows/wf-1') {
            return Promise.resolve({ data: savedWorkflowFor(savedConfig) });
          }
          if (url === '/api/workspace-tables/tbl_customers/bindings') {
            return Promise.resolve({
              data: [
                bindingFor({
                  event_type: 'row_updated',
                  enabled: false,
                  revision: 2,
                }),
              ],
            });
          }
          return Promise.reject(new Error(`unexpected GET ${url}`));
        });
        const storedNode = triggerNode(
          { workspace_table_trigger: savedConfig },
          'trigger-1',
          { _workflowId: 'wf-1' }
        );

        const view = render(renderWorkspaceNode(storedNode));
        await screen.findByText('Disabled');
        expect(screen.getByText('Binding revision 2')).toBeInTheDocument();
        const getCallsAfterLoad = apiClientGetSpy.mock.calls.length;
        expect(getCallsAfterLoad).toBe(3);

        view.rerender(
          renderWorkspaceNode({
            ...storedNode,
            data: {
              ...storedNode.data,
              description: 'Same saved trigger refreshed by parent',
            },
          })
        );
        await waitFor(() => {
          expect(screen.getByText('Disabled')).toBeInTheDocument();
        });
        expect(apiClientGetSpy.mock.calls.length).toBe(getCallsAfterLoad);
        expect(screen.getByText('Binding revision 2')).toBeInTheDocument();

        view.rerender(renderWorkspaceNode(null as any));
        view.rerender(renderWorkspaceNode(storedNode));
        await screen.findByText('Disabled');
        expect(screen.getByText('Binding revision 2')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /^enable$/i })).toBeInTheDocument();
      });
    });
  });
});
