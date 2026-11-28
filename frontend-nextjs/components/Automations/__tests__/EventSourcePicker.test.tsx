import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import EventSourcePicker from '../EventSourcePicker';
import NodeConfigSidebar from '../NodeConfigSidebar';
jest.mock('../VariablePicker', () => () => null);
jest.mock('../ManageConnectionsModal', () => () => null);
const binding = { connection_id: 'mail/one', source: 'outlook', event_type: 'message.created', enabled: true };
const row = { connection_id: 'mail/one', name: 'My inbox', source: 'outlook', events: [{ key: 'message.created', label: 'New email' }], registration: null };
const reply = (body: any, ok = true) => ({ ok, status: ok ? 200 : 503, json: async () => body } as Response);
let wire: jest.Mock;
beforeEach(() => {
    localStorage.setItem('auth_token', 'synthetic-session');
    wire = jest.fn().mockResolvedValue(reply({ callback_configured: true, sources: [row] }));
    global.fetch = wire;
});
afterEach(() => localStorage.clear());
it('edits the real sidebar, enrolls explicitly once, and reloads its saved binding', async () => {
    const change = jest.fn();
    const node = { id: 'stable-trigger', type: 'trigger', data: { serviceId: 'workflow_event', label: 'Connected event', config: {} } };
    const view = render(<NodeConfigSidebar selectedNode={node} allNodes={[node]} onUpdateNode={change} onClose={jest.fn()} />);
    await screen.findByRole('option', { name: 'My inbox' });
    expect(wire).toHaveBeenCalledTimes(1);
    expect(new Headers(wire.mock.calls[0][1].headers).get('Authorization')).toBe('Bearer synthetic-session');
    fireEvent.change(screen.getByLabelText('Event connection'), { target: { value: row.connection_id } });
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'message.created' } });
    const saved = change.mock.calls.at(-1)[1].config.event_subscription;
    expect(saved).toEqual(binding);
    wire.mockResolvedValueOnce(reply({ status: 'registered' })).mockResolvedValue(reply({ callback_configured: true,
        sources: [{ ...row, registration: { phase: 'registered', enabled: true } }] }));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery registered');
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
    expect(wire.mock.calls[1][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/enroll');
    expect(wire.mock.calls[1][1].body).toBe('{}');
    view.unmount();
    render(<NodeConfigSidebar selectedNode={{ ...node, data: { ...node.data, config: { event_subscription: saved } } }} allNodes={[node]} onUpdateNode={change} onClose={jest.fn()} />);
    await screen.findByText('Event delivery registered');
    expect(screen.getByLabelText('Event connection')).toHaveValue(binding.connection_id);
    expect(screen.getByLabelText('Event')).toHaveValue('message.created');
});
it('clears old event material on connection change', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [row, { ...row, connection_id: 'second', source: 'microsoft365', name: 'Second' }] }));
    const change = jest.fn();
    render(<EventSourcePicker binding={binding} onChange={change} />);
    await screen.findByRole('option', { name: 'Second' });
    fireEvent.change(screen.getByLabelText('Event connection'), { target: { value: 'second' } });
    expect(change).toHaveBeenLastCalledWith({ connection_id: 'second', source: 'microsoft365', event_type: '', enabled: false });
    expect(screen.getByLabelText('Event')).toHaveValue('');
});
it.each(['effect_unknown', 'committed_unverified', 'transport'])('does not repeat after %s', async status => {
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    if (status === 'transport') wire.mockRejectedValueOnce(new Error('disconnected'));
    else wire.mockResolvedValueOnce(reply({ status, do_not_repeat: true }, false));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled());
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});
it('does not connect without callback configuration', async () => {
    wire.mockResolvedValue(reply({ callback_configured: false, sources: [row] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled();
    expect(wire).toHaveBeenCalledTimes(1);
});
it('does not substitute a peer for an unavailable saved connection', async () => {
    const change = jest.fn();
    render(<EventSourcePicker binding={{ ...binding, connection_id: 'removed' }} onChange={change} />);
    await screen.findByRole('alert');
    expect(change).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
});


it('explains that missing credentials need a reconnect without repeating setup', async () => {
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    wire.mockResolvedValueOnce(reply({ status: 'credentials_unavailable', do_not_repeat: true }, false));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery is waiting for connection credentials. Reconnect the account, then refresh source status.');
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

const registeredRow = (recovery = 'pending', delivery = 'registered') => ({ ...row,
    registration: { phase: 'registered', enabled: true, delivery_status: delivery,
        recovery_status: recovery, setup_repeat_allowed: false } });

it.each([
    ['pending', 'Missed events are waiting for recovery.'],
    ['catching_up', 'Recovering missed events.'],
    ['caught_up', 'The latest event recovery check is complete.'],
    ['reset_required', 'Event history needs review before recovery can continue.'],
    ['legacy_limited', 'Recovery of earlier missed events is not available for this connection.'],
])('shows %s recovery separately from registration and refreshes with GET only', async (state, text) => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [registeredRow(state)] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText(text);
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
    wire.mockResolvedValueOnce(reply({ callback_configured: true, sources: [registeredRow('caught_up')] }));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('The latest event recovery check is complete.');
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
    expect(wire.mock.calls.at(-1)[1].cache).toBe('no-store');
});

it('keeps unknown setup locked through refresh until durable status verifies the original', async () => {
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    wire.mockRejectedValueOnce(new Error('disconnected'));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled());
    wire.mockResolvedValueOnce(reply({ callback_configured: true, sources: [{ ...row,
        registration: { phase: 'prepared', enabled: false, delivery_status: 'confirmation_pending',
            recovery_status: 'not_started', setup_repeat_allowed: false } }] }));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('Event delivery is waiting for confirmation. Refresh status before trying setup again.');
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled();
    wire.mockResolvedValueOnce(reply({ callback_configured: true, sources: [registeredRow()] }));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('Missed events are waiting for recovery.');
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

it('does not call verified setup lost when only its subsequent catalogue refresh failed', async () => {
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    wire.mockResolvedValueOnce(reply({ status: 'registered' })).mockResolvedValueOnce(reply({}, false));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery was registered, but its status could not be refreshed. Refresh source status before continuing.');
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled();
    expect(screen.queryByText('Setup confirmation was lost.', { exact: false })).not.toBeInTheDocument();
    wire.mockResolvedValueOnce(reply({ callback_configured: true, sources: [registeredRow()] }));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('Event delivery registered');
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

it('discards an older effect-load response after the current status has arrived', async () => {
    let old!: (value: Response) => void;
    wire.mockReturnValueOnce(new Promise<Response>(resolve => { old = resolve; }))
        .mockResolvedValueOnce(reply({ callback_configured: true, sources: [registeredRow()] }));
    render(<React.StrictMode><EventSourcePicker binding={binding} onChange={jest.fn()} /></React.StrictMode>);
    await screen.findByText('Missed events are waiting for recovery.');
    await act(async () => { old(reply({ callback_configured: true, sources: [row] })); });
    expect(screen.getByText('Missed events are waiting for recovery.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
});

it('marks failed refresh unverified and never displays a raw response or repeats setup', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [registeredRow()] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Missed events are waiting for recovery.');
    wire.mockRejectedValueOnce(new Error('private SQL bound parameters'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('Source status could not be refreshed. No setup was repeated.');
    expect(screen.getByText('Event delivery status could not be verified.')).toBeInTheDocument();
    expect(screen.queryByText('private SQL bound parameters')).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
});

it('permits only an explicit setup continuation proven safe by the server', async () => {
    wire.mockResolvedValueOnce(reply({ callback_configured: true, sources: [{ ...row,
        registration: { phase: 'prepared', enabled: false, delivery_status: 'setup_pending',
            recovery_status: 'not_started', setup_repeat_allowed: true } }] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event delivery setup is pending.');
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeEnabled();
    wire.mockResolvedValueOnce(reply({ status: 'already_applied' }))
        .mockResolvedValueOnce(reply({ callback_configured: true, sources: [registeredRow()] }));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery registered');
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
});

it('locks setup when the server finds retained history behind a lost source record', async () => {
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByRole('button', { name: 'Connect event delivery' });
    wire.mockResolvedValueOnce(reply({ detail: { code: 'SOURCE_REGISTRATION_MISSING', do_not_repeat: true } }, false));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery needs review before setup can continue. Refresh status; do not repeat setup.');
    expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});
