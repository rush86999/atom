import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import EventSourcePicker from '../EventSourcePicker';
import NodeConfigSidebar from '../NodeConfigSidebar';
import { useProductProfile } from '@/lib/product-profile';
jest.mock('@/lib/product-profile', () => ({
    ...jest.requireActual('@/lib/product-profile'), useProductProfile: jest.fn(),
}));
jest.mock('../VariablePicker', () => () => null);
jest.mock('../ManageConnectionsModal', () => () => null);
const binding = { connection_id: 'mail/one', source: 'outlook', event_type: 'message.created', enabled: true };
const row = { connection_id: 'mail/one', name: 'My inbox', source: 'outlook', events: [{ key: 'message.created', label: 'New email' }], registration: null };
const reply = (body: any, ok = true) => ({ ok, status: ok ? 200 : 503, json: async () => body } as Response);
let wire: jest.Mock;
beforeEach(() => {
    jest.mocked(useProductProfile).mockReturnValue({ profile: { profile: 'core' },
        isCapabilityEnabled: () => false } as any);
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

const recoverable = { ...row, registration: { phase: 'registered', enabled: true,
    operation_id: 'original-registration', delivery_status: 'registered', recovery_status: 'reset_required',
    recovery_revision: 4, recovery_restart_allowed: true } };
it('requires explicit history-gap acknowledgement and restarts the exact current revision', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [recoverable] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Restart event recovery' });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    wire.mockResolvedValueOnce(reply({ status: 'recovery_requested', verification: { status: 'verified' } }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [{ ...recoverable, registration: {
            ...recoverable.registration, recovery_status: 'not_started', recovery_restart_allowed: false,
            history_gap_acknowledged: true } }] }));
    fireEvent.click(button);
    await screen.findByText('Recovery checks available events only. Unavailable history may be missing.');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/recover');
    expect(JSON.parse(posts[0][1].body)).toEqual({ registration_id: 'original-registration',
        expected_revision: 4, acknowledge_history_gap: true });
    expect(screen.queryByRole('button', { name: 'Restart event recovery' })).not.toBeInTheDocument();
});
it.each(['transport', 'effect_unknown'])('locks recovery after %s until a verified GET refresh', async outcome => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [recoverable] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Restart event recovery' });
    fireEvent.click(screen.getByRole('checkbox'));
    if (outcome === 'transport') wire.mockRejectedValueOnce(new Error('lost'));
    else wire.mockResolvedValueOnce(reply({ status: 'effect_unknown', do_not_repeat: true }, false));
    fireEvent.click(button);
    await screen.findByText(outcome === 'transport'
        ? 'Recovery confirmation was lost. Refresh source status before continuing. No setup was repeated.'
        : 'Recovery could not be confirmed. Refresh source status before continuing. No setup was repeated.');
    await waitFor(() => expect(button).toBeDisabled());
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await waitFor(() => expect(screen.getByRole('checkbox')).not.toBeDisabled());
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    expect(button).toBeDisabled();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});
it.each([false, undefined])('does not offer unsupported recovery when allowance is %s', async allowed => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [{ ...recoverable,
        registration: { ...recoverable.registration, recovery_restart_allowed: allowed } }] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event history needs review before recovery can continue.');
    expect(screen.queryByRole('button', { name: 'Restart event recovery' })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
});

const replaceable = { ...row, registration: { phase: 'registered', enabled: true,
    operation_id: 'stable-source', delivery_status: 'recovery_required', recovery_status: 'caught_up',
    delivery_generation: 0, replacement_allowed: true } };
it('restores the original source generation only after explicit acknowledgement', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [replaceable] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Restore event delivery' });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    wire.mockResolvedValueOnce(reply({ status: 'registered' }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [{ ...replaceable, registration: {
            ...replaceable.registration, delivery_status: 'registered', replacement_allowed: false,
            delivery_generation: 1, history_gap_acknowledged: true } }] }));
    fireEvent.click(button);
    await screen.findByText('Recovery checks available events only. Unavailable history may be missing.');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/replace');
    expect(JSON.parse(posts[0][1].body)).toEqual({ registration_id: 'stable-source',
        expected_generation: 0, acknowledge_history_gap: true });
    expect(screen.queryByRole('button', { name: 'Restore event delivery' })).not.toBeInTheDocument();
});
it('does not repeat an uncertain replacement after refreshing its status', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [replaceable] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Restore event delivery' });
    fireEvent.click(screen.getByRole('checkbox'));
    wire.mockResolvedValueOnce(reply({ status: 'effect_unknown', do_not_repeat: true }, false));
    fireEvent.click(button);
    await screen.findByText('Delivery restoration could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [{ ...replaceable, registration: {
        ...replaceable.registration, delivery_status: 'replacement_pending', replacement_allowed: false,
        replacement_continue_allowed: false } }] }));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('Replacement delivery is waiting for confirmation. Do not repeat setup.');
    expect(screen.queryByRole('button', { name: 'Restore event delivery' })).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});
it('offers known-none recovery after reconnect while retaining acknowledgement and source identity', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [{ ...replaceable,
        registration: { ...replaceable.registration, delivery_status: 'replacement_ready',
            replacement_allowed: false, replacement_continue_allowed: true } }] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event delivery restoration is ready to continue. Review and acknowledge the history gap.');
    const button = screen.getByRole('button', { name: 'Restore event delivery' });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    wire.mockResolvedValueOnce(reply({ status: 'registered' }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [{ ...replaceable,
            registration: { ...replaceable.registration, delivery_status: 'registered',
                replacement_allowed: false, delivery_generation: 1 } }] }));
    fireEvent.click(button);
    await screen.findByText('Event delivery registered');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({ registration_id: 'stable-source',
        expected_generation: 0, acknowledge_history_gap: true });
});


const legacyUpgradeRow = { ...row, registration: { phase: 'registered', enabled: true,
    operation_id: 'original-enrollment', delivery_status: 'registered', recovery_status: 'legacy_limited',
    event_contract_version: 0, contract_upgrade_allowed: true } };
function fullProfile() {
    jest.mocked(useProductProfile).mockReturnValue({ profile: { profile: 'full' },
        isCapabilityEnabled: () => true } as any);
}
it('requires separate explicit consent for a Full-profile legacy upgrade and confirms fresh readback', async () => {
    fullProfile(); const change = jest.fn();
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [legacyUpgradeRow] }));
    const view = render(<EventSourcePicker binding={binding} onChange={change} />);
    const button = await screen.findByRole('button', { name: 'Upgrade event delivery' });
    expect(button).toBeDisabled(); fireEvent.click(button);
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
    fireEvent.click(screen.getByRole('checkbox', { name: /only future events/ }));
    wire.mockResolvedValueOnce(reply({ status: 'registered', verification: { effect: 'committed', status: 'verified' } }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [{ ...legacyUpgradeRow, registration: {
            ...legacyUpgradeRow.registration, event_contract_version: 1, contract_upgrade_allowed: false,
            contract_upgrade_completed: true, recovery_status: 'not_started' } }] }));
    fireEvent.click(button);
    await screen.findByText('Event delivery upgraded. Your existing pending work is retained.');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/upgrade');
    expect(JSON.parse(posts[0][1].body)).toEqual({ registration_id: 'original-enrollment',
        expected_contract_version: 0, acknowledge_history_gap: true, history_mode: 'from_now' });
    expect(change).not.toHaveBeenCalled();
    view.unmount(); render(<EventSourcePicker binding={binding} onChange={change} />);
    await screen.findByText('Event delivery registered');
    expect(screen.queryByRole('button', { name: 'Upgrade event delivery' })).not.toBeInTheDocument();
    expect(screen.getByText('Only events from this upgrade onward start new work. Existing pending work is retained.')).toBeInTheDocument();
});
it.each(['core', 'full-without-server-allowance'])('does not offer legacy upgrade in %s', async mode => {
    if (mode !== 'core') fullProfile();
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [{ ...legacyUpgradeRow,
        registration: { ...legacyUpgradeRow.registration, contract_upgrade_allowed: mode === 'core' } }] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event delivery registered');
    expect(screen.queryByRole('button', { name: 'Upgrade event delivery' })).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
});
it.each(['unknown', 'stale-readback'])('does not claim or repeat an upgrade after %s', async mode => {
    fullProfile(); wire.mockResolvedValue(reply({ callback_configured: true, sources: [legacyUpgradeRow] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Upgrade event delivery' });
    fireEvent.click(screen.getByRole('checkbox', { name: /only future events/ }));
    if (mode === 'unknown') wire.mockResolvedValueOnce(reply({ status: 'effect_unknown', do_not_repeat: true }, false));
    else wire.mockResolvedValueOnce(reply({ status: 'registered', verification: { effect: 'committed', status: 'verified' } }));
    fireEvent.click(button);
    await screen.findByText(/Upgrade could not be confirmed/);
    expect(screen.queryByText('Event delivery upgraded. Your existing pending work is retained.')).not.toBeInTheDocument();
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

const ownershipRow = { ...legacyUpgradeRow, registration: { ...legacyUpgradeRow.registration,
    contract_upgrade_allowed: false, ownership_verified: false, ownership_verification_allowed: true } };
it('verifies ownership separately and requires matching fresh status before offering consent', async () => {
    fullProfile(); const change = jest.fn();
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [ownershipRow] }));
    render(<EventSourcePicker binding={binding} onChange={change} />);
    const button = await screen.findByRole('button', { name: 'Verify connection ownership' });
    expect(screen.queryByRole('button', { name: 'Upgrade event delivery' })).not.toBeInTheDocument();
    wire.mockResolvedValueOnce(reply({ status: 'ownership_verified',registration_id:'original-enrollment',operation_id:'ownership-one',
        verification:{effect:'committed',status:'verified',native_effect:'none'} }))
        .mockResolvedValue(reply({ callback_configured:true,sources:[{...ownershipRow,registration:{...ownershipRow.registration,
            ownership_verified:true,ownership_verification_allowed:false,ownership_operation_id:'ownership-one',contract_upgrade_allowed:true}}] }));
    fireEvent.click(button);
    await screen.findByText('Connection ownership verified. Review the separate upgrade consent before continuing.');
    const upgrade = await screen.findByRole('button', {name:'Upgrade event delivery'});
    expect(upgrade).toBeDisabled();
    const posts=wire.mock.calls.filter(call=>call[1]?.method==='POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/verify-upgrade-ownership');
    expect(JSON.parse(posts[0][1].body)).toEqual({registration_id:'original-enrollment',expected_contract_version:0});
    expect(change).not.toHaveBeenCalled();
});
it.each(['core','full-without-server-allowance'])('does not offer ownership verification in %s', async mode=>{
    if(mode!=='core')fullProfile();
    wire.mockResolvedValue(reply({callback_configured:true,sources:[{...ownershipRow,registration:{...ownershipRow.registration,
        ownership_verification_allowed:mode==='core'}}]}));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event delivery registered');
    expect(screen.queryByRole('button',{name:'Verify connection ownership'})).not.toBeInTheDocument();
});

it.each(['unknown','wrong-operation-readback','foreign-registration-result','native-effect-result'])(
    'does not certify or repeat ownership verification after %s', async mode=>{
    fullProfile();wire.mockResolvedValue(reply({callback_configured:true,sources:[ownershipRow]}));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button=await screen.findByRole('button',{name:'Verify connection ownership'});
    const result={status:'ownership_verified',registration_id:mode==='foreign-registration-result'?'foreign-source':'original-enrollment',
        operation_id:'ownership-one',verification:{effect:'committed',status:'verified',native_effect:mode==='native-effect-result'?'committed':'none'}};
    if(mode==='unknown')wire.mockResolvedValueOnce(reply({status:'effect_unknown',do_not_repeat:true},false));
    else wire.mockResolvedValueOnce(reply(result));
    if(mode==='wrong-operation-readback')wire.mockResolvedValue(reply({callback_configured:true,sources:[{...ownershipRow,
        registration:{...ownershipRow.registration,ownership_verified:true,ownership_operation_id:'other-proof',contract_upgrade_allowed:true}}]}));
    fireEvent.click(button);
    await screen.findByText(/Connection ownership could not be confirmed/);
    expect(screen.queryByText('Connection ownership verified. Review the separate upgrade consent before continuing.')).not.toBeInTheDocument();
    const upgrade=screen.queryByRole('button',{name:'Upgrade event delivery'});
    if(upgrade)expect(upgrade).toBeDisabled();
    fireEvent.click(button);
    expect(wire.mock.calls.filter(call=>call[1]?.method==='POST')).toHaveLength(1);
});

it.each([
    ['SOURCE_OWNERSHIP_UNAVAILABLE','Required provider ownership evidence is unavailable. Event delivery was not changed.'],
    ['SOURCE_OWNERSHIP_REFUTED','This connection could not be matched to the original event delivery. Event delivery was not changed.'],
])('explains %s without rendering provider detail or suggesting upgrade success',async(code,message)=>{
    fullProfile();wire.mockResolvedValue(reply({callback_configured:true,sources:[ownershipRow]}));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    const button=await screen.findByRole('button',{name:'Verify connection ownership'});
    wire.mockResolvedValueOnce(reply({detail:{code,provider_detail:'private diagnostic must not render'}},false));
    fireEvent.click(button);
    await screen.findByText(message);
    expect(screen.queryByText('private diagnostic must not render')).not.toBeInTheDocument();
    expect(screen.queryByRole('button',{name:'Upgrade event delivery'})).not.toBeInTheDocument();
    expect(button).toBeDisabled();
});
it.each(['full','core'])('explains unavailable local proof only within the enabled Full surface: %s',async mode=>{
    if(mode==='full')fullProfile();
    wire.mockResolvedValue(reply({callback_configured:true,sources:[{...ownershipRow,registration:{...ownershipRow.registration,
        ownership_verification_allowed:false}}]}));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('Event delivery registered');
    const message='Ownership evidence is not available for this connection, so event delivery cannot be upgraded yet.';
    if(mode==='full')expect(screen.getByText(message)).toBeInTheDocument();
    else expect(screen.queryByText(message)).not.toBeInTheDocument();
});

// Mounted fixture: one account exposes both native trigger domains. Mail and
// Calendar have independent registration/status state and the legacy top-level
// mail fields remain untouched.
const mailRegistration = { phase: 'registered', enabled: true, operation_id: 'mail-registration',
    delivery_status: 'registered', recovery_status: 'caught_up', setup_repeat_allowed: false };
const calendarRegistration = { phase: 'registered', enabled: true, operation_id: 'calendar-registration',
    delivery_status: 'registered', recovery_status: 'not_started', setup_repeat_allowed: false };
const domainRow = { ...row, registration: mailRegistration, event_domains: [
    { domain: 'mail', label: 'Mail', selected_domain: null,
        events: [{ key: 'message.created', label: 'New email' }], registration: mailRegistration },
    { domain: 'calendar', label: 'Calendar', selected_domain: 'calendar',
        events: [{ key: 'calendar.event.created', label: 'New calendar event' }], registration: null },
] };
const withCalendar = (registration: any) => ({ ...domainRow, event_domains: [
    domainRow.event_domains[0], { ...domainRow.event_domains[1], registration },
] });

it('uses one account to choose the calendar trigger, enrolling that domain only', async () => {
    const change = jest.fn();
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [domainRow] }));
    render(<EventSourcePicker binding={{ ...binding, event_type: '', enabled: false }} onChange={change} />);
    await screen.findByRole('option', { name: 'New calendar event' });
    expect(screen.getAllByRole('option', { name: 'My inbox' })).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'calendar.event.created' } });
    expect(change).toHaveBeenLastCalledWith({ connection_id: 'mail/one', source: 'outlook',
        event_type: 'calendar.event.created', enabled: true });
    expect(screen.getByText('Event delivery is not yet verified')).toBeInTheDocument();
    expect(screen.queryByText('The latest event recovery check is complete.')).not.toBeInTheDocument();
    wire.mockResolvedValueOnce(reply({ status: 'registered' }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [withCalendar(calendarRegistration)] }));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Event delivery registered');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/enroll');
    expect(posts[0][1].body).toBe('{"domain":"calendar"}');
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'message.created' } });
    await screen.findByText('The latest event recovery check is complete.');
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

it('keeps calendar uncertainty independent from the registered mail trigger', async () => {
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [domainRow] }));
    render(<EventSourcePicker binding={{ ...binding, event_type: '', enabled: false }} onChange={jest.fn()} />);
    await screen.findByRole('option', { name: 'New calendar event' });
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'calendar.event.created' } });
    wire.mockRejectedValueOnce(new Error('disconnected'));
    fireEvent.click(screen.getByRole('button', { name: 'Connect event delivery' }));
    await screen.findByText('Setup confirmation was lost. Do not reconnect; refresh source status before continuing.');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled());
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'message.created' } });
    await screen.findByText('The latest event recovery check is complete.');
    expect(screen.queryByRole('button', { name: 'Connect event delivery' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Event'), { target: { value: 'calendar.event.created' } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Connect event delivery' })).toBeDisabled());
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1);
});

it('restarts calendar recovery with its own registration, never the mail registration', async () => {
    const recoverableDomain = withCalendar({ ...calendarRegistration,
        delivery_status: 'recovery_required', recovery_status: 'reset_required',
        recovery_revision: 3, recovery_restart_allowed: true });
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [recoverableDomain] }));
    render(<EventSourcePicker binding={{ ...binding, event_type: 'calendar.event.created' }} onChange={jest.fn()} />);
    const button = await screen.findByRole('button', { name: 'Restart event recovery' });
    expect(screen.getByText('Event history needs review before recovery can continue.')).toBeInTheDocument();
    expect(screen.queryByText('The latest event recovery check is complete.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox'));
    wire.mockResolvedValueOnce(reply({ status: 'recovery_requested', verification: { status: 'verified' } }))
        .mockResolvedValue(reply({ callback_configured: true, sources: [withCalendar({ ...calendarRegistration,
            recovery_status: 'not_started', history_gap_acknowledged: true })] }));
    fireEvent.click(button);
    await screen.findByText('Recovery checks available events only. Unavailable history may be missing.');
    const posts = wire.mock.calls.filter(call => call[1]?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/workflows/event-sources/mail%2Fone/recover');
    expect(JSON.parse(posts[0][1].body)).toEqual({ registration_id: 'calendar-registration',
        expected_revision: 3, acknowledge_history_gap: true });
});

it('labels calendar coverage-only recovery and withholds the unavailable recovery action', async () => {
    const coverageOnly = withCalendar({ ...calendarRegistration,
        delivery_status: 'registered', recovery_status: 'coverage_only',
        recovery_creation_coverage: false, recovery_restart_allowed: true, recovery_revision: 2 });
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [coverageOnly] }));
    render(<EventSourcePicker binding={{ ...binding, event_type: 'calendar.event.created' }} onChange={jest.fn()} />);
    await screen.findByText('Coverage only: missed calendar creations could not be recovered.');
    expect(screen.queryByText('Event history needs review before recovery can continue.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Restart event recovery' })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(wire.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0);
});

it('preserves a legacy top-level mail selection and recovery status', async () => {
    const legacy = { ...row, registration: { phase: 'registered', enabled: true,
        operation_id: 'legacy-mail-registration', delivery_status: 'registered',
        recovery_status: 'caught_up', setup_repeat_allowed: false } };
    wire.mockResolvedValue(reply({ callback_configured: true, sources: [legacy] }));
    render(<EventSourcePicker binding={binding} onChange={jest.fn()} />);
    await screen.findByText('The latest event recovery check is complete.');
    expect(screen.getByLabelText('Event')).toHaveValue('message.created');
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh source status' }));
    await screen.findByText('The latest event recovery check is complete.');
    expect(wire.mock.calls.every(call => call[1]?.method !== 'POST')).toBe(true);
    expect(wire.mock.calls.at(-1)[1].cache).toBe('no-store');
});
