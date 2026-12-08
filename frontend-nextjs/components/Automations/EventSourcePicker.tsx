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
interface Registration {
    phase: string; enabled: boolean; delivery_status?: string;
    operation_id?: string; recovery_status?: string; setup_repeat_allowed?: boolean;
    recovery_revision?: number; recovery_restart_allowed?: boolean; history_gap_acknowledged?: boolean;
    delivery_generation?: number; replacement_allowed?: boolean; replacement_continue_allowed?: boolean;
    event_contract_version?: number; contract_upgrade_allowed?: boolean; contract_upgrade_completed?: boolean;
    ownership_verification_allowed?: boolean; ownership_verified?: boolean; ownership_operation_id?: string;
    recovery_creation_coverage?: boolean;
}
interface EventDomain {
    domain: string;
    label: string;
    selected_domain: string | null;
    events: { key: string; label: string }[];
    registration: Registration | null;
}
interface Source {
    connection_id: string;
    name: string;
    source: string;
    events: { key: string; label: string }[];
    registration: Registration | null;
    event_domains?: EventDomain[];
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
    coverage_only: 'Coverage only: missed calendar creations could not be recovered.',
    paused: 'Event recovery is paused.',
    unverified: 'Event recovery status could not be verified.',
};

function validEvents(value: unknown): value is { key: string; label: string }[] {
    return Array.isArray(value) && value.every(event => event &&
        typeof event.key === 'string' && typeof event.label === 'string');
}

function validRegistration(value: unknown): value is Registration | null {
    return value === null || (!!value && typeof value === 'object' &&
        typeof (value as Registration).phase === 'string' &&
        typeof (value as Registration).enabled === 'boolean');
}

function validDomains(value: unknown): boolean {
    return value == null || (Array.isArray(value) && value.every((row: EventDomain) => row &&
        typeof row.domain === 'string' && typeof row.label === 'string' &&
        (row.selected_domain == null || typeof row.selected_domain === 'string') &&
        validEvents(row.events) && validRegistration(row.registration)));
}

/** The top-level events/registration stay the legacy default mail view. */
function sourceDomains(source: Source): EventDomain[] {
    const explicit = Array.isArray(source.event_domains) && source.event_domains.length
        ? source.event_domains : [];
    const legacy: EventDomain = { domain: 'mail', label: 'Mail', selected_domain: null,
        events: source.events, registration: source.registration };
    if (explicit.length === 0) return [legacy];
    return explicit.some(row => row.selected_domain == null || row.domain === 'mail')
        ? explicit : [legacy, ...explicit];
}

function defaultDomain(domains: EventDomain[]): EventDomain | undefined {
    return domains.find(row => row.selected_domain == null) ||
        domains.find(row => row.domain === 'mail') || domains[0];
}

function uncertaintyKey(connectionId: string, domain: EventDomain): string {
    return `${connectionId}\u0000${domain.domain}`;
}

function freshRegistration(source: Source | undefined, domain: string): Registration | null | undefined {
    if (!source) return undefined;
    return sourceDomains(source).find(row => row.domain === domain)?.registration;
}

/** Native event choices come from the backend; piece labels are not delivery proof. */
export default function EventSourcePicker({ binding, onChange }: {
    binding?: EventBinding; onChange: (binding: EventBinding) => void;
}) {
    const { profile, isCapabilityEnabled } = useProductProfile();
    const [sources, setSources] = useState<Source[]>([]);
    const [connection, setConnection] = useState(binding?.connection_id || '');
    const [selectedEvent, setSelectedEvent] = useState(binding?.event_type || '');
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
    const domains = source ? sourceDomains(source) : [];
    const boundDomain = source && selectedEvent
        ? domains.find(row => row.events.some(event => event.key === selectedEvent)) : undefined;
    const activeDomain = boundDomain || defaultDomain(domains);
    const registration = activeDomain?.registration || null;
    const registered = registration?.phase === 'registered' && registration.enabled;
    const currentUncertaintyKey = activeDomain ? uncertaintyKey(connection, activeDomain) : connection;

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
                validEvents(row.events) && validRegistration(row.registration) &&
                validDomains(row.event_domains))) throw new Error();
            setSources(data.sources);
            setAcknowledgeGap(false); setAcknowledgeUpgrade(false);
            setStatusUnavailable(false);
            setConfigured(data.callback_configured === true);
            setUncertain(previous => {
                const next = { ...previous };
                for (const row of data.sources as Source[]) {
                    for (const domain of sourceDomains(row)) {
                        if (domain.registration?.setup_repeat_allowed === true ||
                            (domain.registration?.phase === 'registered' && domain.registration.enabled))
                            delete next[uncertaintyKey(row.connection_id, domain)];
                    }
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
    useEffect(() => {
        setSelectedEvent(binding?.connection_id === connection ? binding.event_type || '' : '');
    }, [binding?.connection_id, binding?.event_type, connection]);

    async function refresh() {
        if (busy || refreshing) return;
        setMessage('');
        try { await load(); }
        catch { if (mounted.current) setMessage('Source status could not be refreshed. No setup was repeated.'); }
    }

    async function enroll() {
        if (!source || !activeDomain || busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey] ||
            (registration && registration.setup_repeat_allowed !== true)) return;
        const id = connection;
        const key = currentUncertaintyKey;
        const selectedDomain = activeDomain.selected_domain ??
            (activeDomain.domain === 'mail' ? null : activeDomain.domain);
        const body = selectedDomain && selectedDomain !== 'mail'
            ? JSON.stringify({ domain: selectedDomain }) : '{}';
        setBusy(true);
        setMessage('');
        try {
            const response = await authFetch(`${endpoint}/${encodeURIComponent(id)}/enroll`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
            });
            const result = await response.json();
            if (!mounted.current) return;
            if (response.ok && ['registered', 'already_applied'].includes(result.status)) {
                setMessage('Event delivery is registered. Save the workflow to apply your trigger.');
                setUncertain(previous => ({ ...previous, [key]: true }));
                try { await load(); }
                catch { if (mounted.current) setMessage('Event delivery was registered, but its status could not be refreshed. Refresh source status before continuing.'); }
            } else if (result.detail?.code === 'SOURCE_REGISTRATION_MISSING') {
                setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage('Event delivery needs review before setup can continue. Refresh status; do not repeat setup.');
            } else if (result.status === 'credentials_unavailable') {
                setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage('Event delivery is waiting for connection credentials. Reconnect the account, then refresh source status.');
            } else if (result.do_not_repeat || result.detail?.do_not_repeat === true || ['effect_unknown', 'committed_unverified'].includes(result.status)) {
                setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage('Provider confirmation is pending. Do not reconnect; a verified delivery can reconcile the original setup.');
            } else {
                setMessage('Event delivery was not connected. Check the connection and server callback configuration.');
            }
        } catch {
            if (mounted.current) {
                setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage('Setup confirmation was lost. Do not reconnect; refresh source status before continuing.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    const recovery = registration;
    // Creation coverage is reported per registration. When the server says it
    // is absent, a restart cannot recover missed calendar creations, so never
    // offer that action even if a stale allowance flag says otherwise.
    const creationCoverageAvailable = recovery?.recovery_creation_coverage !== false;
    const canRecover = creationCoverageAvailable && recovery?.recovery_restart_allowed === true &&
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
        const id = connection; const key = currentUncertaintyKey; const selectedDomain = activeDomain?.domain;
        const registrationId = recovery?.operation_id;
        if (!canVerifyOwnership || !selectedDomain || busy || refreshing || statusUnavailable ||
            uncertain[key] || typeof registrationId !== 'string') return;
        setBusy(true); setMessage('');
        let refusalMessage = '';
        setUncertain(previous => ({ ...previous, [key]: true }));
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
            const freshRow = freshRegistration(fresh, selectedDomain);
            if (freshRow?.operation_id !== registrationId || freshRow.phase !== 'registered' ||
                freshRow.enabled !== true || freshRow.event_contract_version !== 0 ||
                freshRow.ownership_verified !== true || freshRow.ownership_operation_id !== result.operation_id ||
                freshRow.contract_upgrade_allowed !== true) throw new Error();
            setMessage('Connection ownership verified. Review the separate upgrade consent before continuing.');
        } catch {
            if (mounted.current) {
                setStatusUnavailable(true); setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage(refusalMessage || 'Connection ownership could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    async function upgrade() {
        const id = connection; const key = currentUncertaintyKey; const selectedDomain = activeDomain?.domain;
        const registrationId = recovery?.operation_id;
        if (!canUpgrade || !selectedDomain || !acknowledgeUpgrade || !configured || busy || refreshing ||
            statusUnavailable || uncertain[key] || typeof registrationId !== 'string') return;
        setBusy(true); setMessage('');
        setUncertain(previous => ({ ...previous, [key]: true }));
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
            const freshRow = freshRegistration(fresh, selectedDomain);
            if (freshRow?.operation_id !== registrationId || freshRow.phase !== 'registered' ||
                freshRow.enabled !== true || freshRow.event_contract_version !== 1 ||
                freshRow.contract_upgrade_completed !== true) throw new Error();
            setMessage('Event delivery upgraded. Your existing pending work is retained.');
        } catch {
            if (mounted.current) {
                setAcknowledgeUpgrade(false); setStatusUnavailable(true);
                setUncertain(previous => ({ ...previous, [key]: true }));
                setMessage('Upgrade could not be confirmed. Refresh source status before continuing. Do not repeat setup.');
            }
        } finally { if (mounted.current) setBusy(false); }
    }

    async function restore() {
        if (!canRestore || !acknowledgeGap || busy || refreshing || statusUnavailable ||
            uncertain[currentUncertaintyKey]) return;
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
        if (!canRecover || !acknowledgeGap || busy || refreshing || statusUnavailable ||
            uncertain[currentUncertaintyKey]) return;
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
                        setConnection(id); setSelectedEvent(''); setMessage('');
                        setAcknowledgeGap(false); setAcknowledgeUpgrade(false);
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
                        value={selectedEvent}
                        disabled={busy || refreshing} onChange={event => {
                            setSelectedEvent(event.target.value);
                            setMessage(''); setAcknowledgeGap(false); setAcknowledgeUpgrade(false);
                            onChange({ connection_id: connection, source: source.source,
                                event_type: event.target.value, enabled: !!event.target.value });
                        }}>
                        <option value="">Select an event</option>
                        {domains.length > 1 ? domains.map(domain => <optgroup key={domain.domain}
                            label={domain.label || domain.domain}>
                            {domain.events.map(event => <option key={`${domain.domain}:${event.key}`}
                                value={event.key}>{event.label}</option>)}
                        </optgroup>) : (domains[0]?.events || []).map(event =>
                            <option key={event.key} value={event.key}>{event.label}</option>)}
                    </select>
                </label>
                <p role="status">{statusUnavailable ? deliveryLabels.unverified : registration?.delivery_status
                    ? deliveryLabels[registration.delivery_status] || deliveryLabels.unverified
                    : registered ? 'Event delivery registered' : 'Event delivery is not yet verified'}</p>
                {registration?.recovery_status && <p role="status">{statusUnavailable ? recoveryLabels.unverified : recoveryLabels[registration.recovery_status] || recoveryLabels.unverified}</p>}
                {registration?.contract_upgrade_completed === true && <p role="status">Only events from this upgrade onward start new work. Existing pending work is retained.</p>}
                {registration?.history_gap_acknowledged === true && <p role="status">Recovery checks available events only. Unavailable history may be missing.</p>}
                {profile.profile === 'full' && isCapabilityEnabled('automations') && registered &&
                    recovery?.event_contract_version === 0 && recovery.recovery_status === 'legacy_limited' &&
                    recovery.ownership_verified === false && recovery.ownership_verification_allowed === false &&
                    <p>Ownership evidence is not available for this connection, so event delivery cannot be upgraded yet.</p>}
                {canVerifyOwnership && <div className="space-y-2">
                    <p>Check this connection's ownership without changing event delivery. Upgrading requires separate consent.</p>
                    <Button type="button" disabled={busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                        onClick={verifyOwnership}>{busy ? 'Verifying ownership…' : 'Verify connection ownership'}</Button>
                </div>}
                {canUpgrade && <div className="space-y-2">
                    <p>This upgrade keeps existing pending work. Only events from now on will start new work. Delivery can pause, and earlier history may be missing.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeUpgrade}
                            disabled={!configured || busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                            onChange={event => setAcknowledgeUpgrade(event.target.checked)} />
                        I understand only future events will start new work and unavailable history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeUpgrade || !configured || busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                        onClick={upgrade}>{busy ? 'Upgrading delivery…' : 'Upgrade event delivery'}</Button>
                </div>}
                {canRecover && <div className="space-y-2">
                    <p>Restart recovery using the same connection. Previously processed events will not be repeated. Unavailable history cannot be reconstructed.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeGap} disabled={busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                            onChange={event => setAcknowledgeGap(event.target.checked)} />
                        I understand that unavailable event history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeGap || busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                        onClick={recover}>{busy ? 'Requesting recovery…' : 'Restart event recovery'}</Button>
                </div>}
                {canRestore && <div className="space-y-2">
                    <p>Restore expired or missing event delivery using the same connection. Previously processed events will not be repeated.</p>
                    <label className="block text-xs">
                        <input type="checkbox" checked={acknowledgeGap} disabled={busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                            onChange={event => setAcknowledgeGap(event.target.checked)} />
                        I understand that unavailable event history may be missing.
                    </label>
                    <Button type="button" disabled={!acknowledgeGap || busy || refreshing || statusUnavailable || uncertain[currentUncertaintyKey]}
                        onClick={restore}>{busy ? 'Restoring delivery…' : 'Restore event delivery'}</Button>
                </div>}
                {!registered && <Button type="button" disabled={!configured || busy || refreshing || statusUnavailable ||
                    uncertain[currentUncertaintyKey] || !!(registration && registration.setup_repeat_allowed !== true)}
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
