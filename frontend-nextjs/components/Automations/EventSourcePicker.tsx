import React, { useEffect, useRef, useState } from 'react';
import { authFetch } from '@/lib/auth-headers';
import { Button } from '@/components/ui/button';
import { useProductProfile } from '@/lib/product-profile';

export interface EventBinding {
    connection_id: string;
    source: string;
    event_type: string;
    enabled: boolean;
}
interface Source {
    connection_id: string;
    name: string;
    source: string;
    events: { key: string; label: string }[];
    registration: { phase: string; enabled: boolean; delivery_status?: string;
        operation_id?: string; recovery_status?: string; setup_repeat_allowed?: boolean;
        recovery_revision?: number; recovery_restart_allowed?: boolean; history_gap_acknowledged?: boolean;
        delivery_generation?: number; replacement_allowed?: boolean; replacement_continue_allowed?: boolean;
        event_contract_version?: number; contract_upgrade_allowed?: boolean; contract_upgrade_completed?: boolean;
        ownership_verification_allowed?: boolean; ownership_verified?: boolean; ownership_operation_id?: string } | null;
}
const endpoint = '/api/v1/workflows/event-sources';
const deliveryLabels: Record<string, string> = {
    registered: 'Event delivery registered',
    setup_pending: 'Event delivery setup is pending.',
    confirmation_pending: 'Event delivery is waiting for confirmation. Refresh status before trying setup again.',
    setup_refused: 'Event delivery setup was refused. The original setup needs review.',
    expired: 'Event delivery has expired and needs attention.',
    waiting_credentials: 'Connection credentials need attention. Restore the same account, then refresh status.',
    replacement_pending: 'Replacement delivery is waiting for confirmation. Do not repeat setup.',
    replacement_ready: 'Event delivery restoration is ready to continue. Review and acknowledge the history gap.',
    replacement_refused: 'Replacement delivery was refused. Review the connection permissions before continuing.',
    renewal_pending: 'Event delivery renewal is waiting for confirmation.',
    renewal_refused: 'Event delivery renewal needs attention.',
    recovery_required: 'Event delivery needs recovery before it can continue.',
    disabled: 'Event delivery is disabled.',
    upgrade_pending: 'Event delivery upgrade is waiting for confirmation. Existing pending work is retained. Do not repeat setup.',
    unverified: 'Event delivery status could not be verified.',
};
const recoveryLabels: Record<string, string> = {
    pending: 'Missed events are waiting for recovery.',
    catching_up: 'Recovering missed events.',
    caught_up: 'The latest event recovery check is complete.',
    not_started: 'Event history recovery has not started.',
    reset_required: 'Event history needs review before recovery can continue.',
    legacy_limited: 'Recovery of earlier missed events is not available for this connection.',
    paused: 'Event recovery is paused.',
    unverified: 'Event recovery status could not be verified.',
};

/** Native event choices come from the backend; piece labels are not delivery proof. */
export default function EventSourcePicker({ binding, onChange }: {
    binding?: EventBinding; onChange: (binding: EventBinding) => void;
}) {
    const { profile, isCapabilityEnabled } = useProductProfile();
    const [sources, setSources] = useState<Source[]>([]);
    const [connection, setConnection] = useState(binding?.connection_id || '');
    const [configured, setConfigured] = useState(false);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [refreshing, setRefreshing] = useState(false);
    const [statusUnavailable, setStatusUnavailable] = useState(false);
    const [message, setMessage] = useState('');
    const [acknowledgeGap, setAcknowledgeGap] = useState(false);
    const [acknowledgeUpgrade, setAcknowledgeUpgrade] = useState(false);
    const [uncertain, setUncertain] = useState<Record<string, boolean>>({});
    const mounted = useRef(true);
    const request = useRef(0);
    const source = sources.find(row => row.connection_id === connection);
    const registered = source?.registration?.phase === 'registered' && source.registration.enabled;

    async function load() {
        const ticket = ++request.current;
        if (mounted.current) setRefreshing(true);
        try {
            const response = await authFetch(endpoint, { cache: 'no-store' });
            if (!mounted.current || ticket !== request.current) return;
            if (!response.ok) throw new Error();
            const data = await response.json();
            if (!mounted.current || ticket !== request.current) return;
            if (!Array.isArray(data.sources) || !data.sources.every((row: Source) => row &&
                typeof row.connection_id === 'string' && typeof row.source === 'string' &&
                Array.isArray(row.events) && row.events.every(event => typeof event.key === 'string' && typeof event.label === 'string') &&
                (row.registration === null || (row.registration && typeof row.registration.phase === 'string' &&
                    typeof row.registration.enabled === 'boolean')))) throw new Error();
            setSources(data.sources);
            setAcknowledgeGap(false); setAcknowledgeUpgrade(false);
            setStatusUnavailable(false);
            setConfigured(data.callback_configured === true);
            setUncertain(previous => {
                const next = { ...previous };
                for (const row of data.sources as Source[]) {
                    if (row.registration?.setup_repeat_allowed === true ||
                        (row.registration?.phase === 'registered' && row.registration.enabled)) delete next[row.connection_id];
                }
                return next;
            });
            return data.sources as Source[];
        } catch {
            if (mounted.current && ticket === request.current) {
                setStatusUnavailable(true);
                throw new Error('Event sources are unavailable. Check your connection and permissions.');
            }
        } finally {
            if (mounted.current && ticket === request.current) {
                setLoading(false); setRefreshing(false);
            }
        }
    }
    useEffect(() => {
        mounted.current = true;
        load().catch(error => { if (mounted.current) setMessage(error.message); });
        return () => { mounted.current = false; request.current += 1; };
    }, []);

    async function refresh() {
        if (busy || refreshing) return;
        setMessage('');
        try { await load(); }
        catch { if (mounted.current) setMessage('Source status could not be refreshed. No setup was repeated.'); }
    }

    async function enroll() {
        if (!source || busy || refreshing || statusUnavailable || uncertain[connection] ||
            (source.registration && source.registration.setup_repeat_allowed !== true)) return;
        const id = connection;
        setBusy(true);
        setMessage('');
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(id)}/enroll`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
            });
            const result = await response.json();
            if (!mounted.current) return;
            if (response.ok && ['registered', 'already_applied'].includes(result.status)) {
                setMessage('Event delivery is registered. Save the workflow to apply your trigger.');
                setUncertain(previous => ({ ...previous, [id]: true }));
                try { await load(); }
                catch { if (mounted.current) setMessage('Event delivery was registered, but its status could not be refreshed. Refresh source status before continuing.'); }
            } else if (result.detail?.code === 'SOURCE_REGISTRATION_MISSING') {
                setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage('Event delivery needs review before setup can continue. Refresh status; do not repeat setup.');
            } else if (result.status === 'credentials_unavailable') {
                setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage('Event delivery is waiting for connection credentials. Reconnect the account, then refresh source status.');
            } else if (result.do_not_repeat || result.detail?.do_not_repeat === true || ['effect_unknown', 'committed_unverified'].includes(result.status)) {
                setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage('Provider confirmation is pending. Do not reconnect; a verified delivery can reconcile the original setup.');
            } else {
                setMessage('Event delivery was not connected. Check the connection and server callback configuration.');
            }
        } catch {
            if (mounted.current) {
                setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage('Setup confirmation was lost. Do not reconnect; refresh source status before continuing.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    const recovery = source?.registration;
    const canRecover = recovery?.recovery_restart_allowed === true &&
        recovery.recovery_status === 'reset_required' && typeof recovery.operation_id === 'string' &&
        !!recovery.operation_id && Number.isSafeInteger(recovery.recovery_revision) &&
        (recovery.recovery_revision || 0) > 0;

    const canRestore = (recovery?.replacement_allowed === true || recovery?.replacement_continue_allowed === true) &&
        typeof recovery.operation_id === 'string' && !!recovery.operation_id &&
        Number.isSafeInteger(recovery.delivery_generation) && (recovery.delivery_generation ?? -1) >= 0;

    const canUpgrade = profile.profile === 'full' && isCapabilityEnabled('automations') && registered &&
        recovery?.contract_upgrade_allowed === true && recovery.event_contract_version === 0 &&
        recovery.recovery_status === 'legacy_limited' && typeof recovery.operation_id === 'string' &&
        recovery.operation_id.trim().length > 0;

    const canVerifyOwnership = profile.profile === 'full' && isCapabilityEnabled('automations') && registered &&
        recovery?.ownership_verification_allowed === true && recovery.ownership_verified !== true &&
        recovery.event_contract_version === 0 && recovery.recovery_status === 'legacy_limited' &&
        typeof recovery.operation_id === 'string' && recovery.operation_id.trim().length > 0;

    async function verifyOwnership() {
        const id = connection; const registrationId = recovery?.operation_id;
        if (!canVerifyOwnership || busy || refreshing || statusUnavailable || uncertain[id] ||
            typeof registrationId !== 'string') return;
        setBusy(true); setMessage('');
        let refusalMessage = '';
        setUncertain(previous => ({ ...previous, [id]: true }));
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(id)}/verify-upgrade-ownership`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ registration_id: registrationId, expected_contract_version: 0 }),
            });
            const result = await response.json();
            if (!mounted.current) return;
            if (!response.ok) {
                // Render fixed product copy only; provider/SQL detail stays private.
                if (result.detail?.code === 'SOURCE_OWNERSHIP_UNAVAILABLE')
                    refusalMessage = 'Required provider ownership evidence is unavailable. Event delivery was not changed.';
                else if (result.detail?.code === 'SOURCE_OWNERSHIP_REFUTED')
                    refusalMessage = 'This connection could not be matched to the original event delivery. Event delivery was not changed.';
            }
            if (!response.ok || !['ownership_verified', 'already_verified'].includes(result.status) ||
                result.registration_id !== registrationId || typeof result.operation_id !== 'string' ||
                !result.operation_id.trim() || result.verification?.status !== 'verified' ||
                result.verification?.effect !== 'committed' || result.verification?.native_effect !== 'none') throw new Error();
            const fresh = (await load())?.find(row => row.connection_id === id);
            if (!mounted.current) return;
            if (fresh?.registration?.operation_id !== registrationId || fresh.registration.phase !== 'registered' ||
                fresh.registration.enabled !== true || fresh.registration.event_contract_version !== 0 ||
                fresh.registration.ownership_verified !== true || fresh.registration.ownership_operation_id !== result.operation_id ||
                fresh.registration.contract_upgrade_allowed !== true) throw new Error();
            setMessage('Connection ownership verified. Review the separate upgrade consent before continuing.');
        } catch {
            if (mounted.current) {
                setStatusUnavailable(true); setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage(refusalMessage || 'Connection ownership could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    async function upgrade() {
        const id = connection; const registrationId = recovery?.operation_id;
        if (!canUpgrade || !acknowledgeUpgrade || !configured || busy || refreshing ||
            statusUnavailable || uncertain[id] || typeof registrationId !== 'string') return;
        setBusy(true); setMessage('');
        setUncertain(previous => ({ ...previous, [id]: true }));
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(id)}/upgrade`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ registration_id: registrationId, expected_contract_version: 0,
                    acknowledge_history_gap: true, history_mode: 'from_now' }),
            });
            const result = await response.json();
            if (!mounted.current) return;
            setAcknowledgeUpgrade(false);
            if (!response.ok || !['registered', 'already_applied'].includes(result.status) ||
                result.verification?.status !== 'verified' || result.verification?.effect !== 'committed') throw new Error();
            const fresh = (await load())?.find(row => row.connection_id === id);
            if (!mounted.current) return;
            if (fresh?.registration?.operation_id !== registrationId || fresh.registration.phase !== 'registered' ||
                fresh.registration.enabled !== true || fresh.registration.event_contract_version !== 1 ||
                fresh.registration.contract_upgrade_completed !== true) throw new Error();
            setMessage('Event delivery upgraded. Your existing pending work is retained.');
        } catch {
            if (mounted.current) {
                setAcknowledgeUpgrade(false); setStatusUnavailable(true);
                setUncertain(previous => ({ ...previous, [id]: true }));
                setMessage('Upgrade could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    async function restore() {
        if (!canRestore || !acknowledgeGap || busy || refreshing || statusUnavailable) return;
        setBusy(true); setMessage('');
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(connection)}/replace`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ registration_id: recovery?.operation_id,
                    expected_generation: recovery?.delivery_generation, acknowledge_history_gap: true }),
            });
            const result = await response.json();
            if (!mounted.current) return;
            setAcknowledgeGap(false);
            if (response.ok && ['registered', 'already_applied'].includes(result.status)) {
                setMessage('Event delivery restored. Available events will be checked; unavailable history may be missing.');
                try { await load(); }
                catch { if (mounted.current) setMessage('Delivery was restored, but status could not be refreshed. Refresh source status before continuing.'); }
            } else {
                setStatusUnavailable(true);
                setMessage('Delivery restoration could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
            }
        } catch {
            if (mounted.current) {
                setAcknowledgeGap(false); setStatusUnavailable(true);
                setMessage('Delivery restoration confirmation was lost. Refresh source status before continuing. Do not repeat setup.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    async function recover() {
        if (!canRecover || !acknowledgeGap || busy || refreshing || statusUnavailable) return;
        setBusy(true); setMessage('');
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(connection)}/recover`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ registration_id: recovery?.operation_id,
                    expected_revision: recovery?.recovery_revision, acknowledge_history_gap: true }),
            });
            const result = await response.json();
            if (!mounted.current) return;
            setAcknowledgeGap(false);
            if (response.ok && ['recovery_requested', 'already_applied'].includes(result.status) &&
                result.verification?.status === 'verified') {
                setMessage('Recovery requested. Available events will be checked; unavailable history cannot be reconstructed.');
                try { await load(); }
                catch { if (mounted.current) setMessage('Recovery was requested, but status could not be refreshed. Refresh source status before continuing.'); }
            } else {
                setStatusUnavailable(true);
                setMessage('Recovery could not be confirmed. Refresh source status before continuing. No setup was repeated.');
            }
        } catch {
            if (mounted.current) {
                setAcknowledgeGap(false); setStatusUnavailable(true);
                setMessage('Recovery confirmation was lost. Refresh source status before continuing. No setup was repeated.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    return <section aria-label="Connected event source" className="space-y-3 rounded border p-3">
        <h4 className="text-sm font-semibold">Connected event</h4>
        <p className="text-xs">Choose a supported event from one of your existing connections.</p>
        {loading ? <p role="status">Loading event sources…</p> : <>
            <label className="block text-xs">Event connection
                <select aria-label="Event connection" className="block w-full border rounded p-2" value={connection}
                    disabled={busy || refreshing} onChange={event => {
                        const id = event.target.value;
                        setConnection(id); setMessage(''); setAcknowledgeGap(false); setAcknowledgeUpgrade(false);
                        const next = sources.find(row => row.connection_id === id);
                        // Clear the previous binding immediately; a different connection
                        // must never retain another connection's selected event.
                        onChange({ connection_id: id, source: next?.source || '', event_type: '', enabled: false });
                    }}>
                    <option value="">Select a connection</option>
                    {sources.map(row => <option key={row.connection_id} value={row.connection_id}>{row.name || row.source}</option>)}
                </select>
            </label>
            {sources.length === 0 && <p>No supported event connections are available.</p>}
            {binding?.connection_id && !source && <p role="alert">The saved event connection is unavailable. Select a current connection before saving.</p>}
            {source && <>
                <label className="block text-xs">Event
                    <select aria-label="Event" className="block w-full border rounded p-2"
                        value={binding?.connection_id === connection ? binding.event_type || '' : ''}
                        disabled={busy || refreshing} onChange={event => onChange({ connection_id: connection, source: source.source,
                            event_type: event.target.value, enabled: !!event.target.value })}>
                        <option value="">Select an event</option>
                        {source.events.map(event => <option key={event.key} value={event.key}>{event.label}</option>)}
                    </select>
                </label>
                <p role="status">{statusUnavailable ? deliveryLabels.unverified : source.registration?.delivery_status
                    ? deliveryLabels[source.registration.delivery_status] || deliveryLabels.unverified
                    : registered ? 'Event delivery registered' : 'Event delivery is not yet verified'}</p>
                {source.registration?.recovery_status && <p role="status">{statusUnavailable ? recoveryLabels.unverified : recoveryLabels[source.registration.recovery_status] || recoveryLabels.unverified}</p>}
                {source.registration?.contract_upgrade_completed === true && <p role="status">Only events from this upgrade onward start new work. Existing pending work is retained.</p>}
                {source.registration?.history_gap_acknowledged === true && <p role="status">Recovery checks available events only. Unavailable history may be missing.</p>}
                {profile.profile === 'full' && isCapabilityEnabled('automations') && registered &&
                    recovery?.event_contract_version === 0 && recovery.recovery_status === 'legacy_limited' &&
                    recovery.ownership_verified === false && recovery.ownership_verification_allowed === false &&
                    <p>Ownership evidence is not available for this connection, so event delivery cannot be upgraded yet.</p>}
                {canVerifyOwnership && <div className="space-y-2">
                    <p>Check this connection's ownership without changing event delivery. Upgrading requires separate consent.</p>
                    <Button type="button" disabled={busy || refreshing || statusUnavailable || uncertain[connection]}
                        onClick={verifyOwnership}>{busy ? 'Verifying ownership…' : 'Verify connection ownership'}</Button>
                </div>}
                {canUpgrade && <div className="space-y-2">
                    <p>This upgrade keeps existing pending work. Only events from now on will start new work. Delivery can pause, and earlier history may be missing.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeUpgrade}
                            disabled={!configured || busy || refreshing || statusUnavailable || uncertain[connection]}
                            onChange={event => setAcknowledgeUpgrade(event.target.checked)} />
                        I understand only future events will start new work and unavailable history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeUpgrade || !configured || busy || refreshing || statusUnavailable || uncertain[connection]}
                        onClick={upgrade}>{busy ? 'Upgrading delivery…' : 'Upgrade event delivery'}</Button>
                </div>}
                {canRecover && <div className="space-y-2">
                    <p>Restart recovery using the same connection. Previously processed events will not be repeated. Unavailable history cannot be reconstructed.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeGap} disabled={busy || refreshing || statusUnavailable}
                            onChange={event => setAcknowledgeGap(event.target.checked)} />
                        I understand that unavailable event history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeGap || busy || refreshing || statusUnavailable}
                        onClick={recover}>{busy ? 'Requesting recovery…' : 'Restart event recovery'}</Button>
                </div>}
                {canRestore && <div className="space-y-2">
                    <p>Restore expired or missing event delivery using the same connection. Previously processed events will not be repeated.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeGap} disabled={busy || refreshing || statusUnavailable}
                            onChange={event => setAcknowledgeGap(event.target.checked)} />
                        I understand that unavailable event history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeGap || busy || refreshing || statusUnavailable}
                        onClick={restore}>{busy ? 'Restoring delivery…' : 'Restore event delivery'}</Button>
                </div>}
                {!registered && <Button type="button" disabled={!configured || busy || refreshing || statusUnavailable || uncertain[connection] ||
                    !!(source.registration && source.registration.setup_repeat_allowed !== true)}
                    onClick={enroll}>{busy ? 'Connecting…' : 'Connect event delivery'}</Button>}
            </>}
            <Button type="button" disabled={busy || refreshing} onClick={refresh}>
                {refreshing ? 'Refreshing source status…' : 'Refresh source status'}
            </Button>
            {!configured && <p>Event delivery needs a public HTTPS callback configured on this Atom server.</p>}
        </>}
        {message && <p role="status">{message}</p>}
    </section>;
}
