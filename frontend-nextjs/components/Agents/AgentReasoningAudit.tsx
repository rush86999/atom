import React, { useEffect, useRef, useState } from 'react';
import { apiClient } from '@/lib/api-client';
import { Button } from '@/components/ui/button';
import { ReasoningChain, type ReasoningStep } from './ReasoningChain';

type AuditedRun = { execution_id: string; agent_id: string; started_at?: string; status?: string };
type Chain = { execution_id: string; agent_id: string; source: string; steps: Array<ReasoningStep & { id: string; step_number?: number }> };

/** Choose actual owner-scoped executions; opaque identifiers are never parsed. */
export default function AgentReasoningAudit({ agentId }: { agentId: string }) {
    const [runs, setRuns] = useState<AuditedRun[]>([]);
    const [selected, setSelected] = useState('');
    const [chain, setChain] = useState<Chain | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [revision, setRevision] = useState(0);
    const scope = useRef(agentId);
    scope.current = agentId;
    useEffect(() => {
        let cancelled = false;
        setRuns([]); setSelected(''); setChain(null); setError(''); setLoading(true);
        apiClient.get('/api/audit/executions', { params: { agent_id: agentId, limit: 50 }, retry: false })
            .then(response => {
                if (cancelled || scope.current !== agentId) return;
                const body = response.data?.data ?? response.data;
                if (!Array.isArray(body?.items)) throw new Error('Invalid run list');
                const items = body.items.filter((run: AuditedRun) => run.agent_id === agentId
                    && typeof run.execution_id === 'string' && run.execution_id.length > 0);
                setRuns(items); setSelected(items[0]?.execution_id ?? '');
                if (!items.length) setLoading(false);
            }).catch(() => { if (!cancelled && scope.current === agentId) {
                setError('The audited runs could not be loaded.'); setLoading(false);
            } });
        return () => { cancelled = true; };
    }, [agentId, revision]);
    useEffect(() => {
        let cancelled = false;
        setChain(null);
        if (!selected) return;
        setLoading(true); setError('');
        apiClient.get(`/api/reasoning/chain/${encodeURIComponent(selected)}`, { retry: false })
            .then(response => {
                if (cancelled || scope.current !== agentId) return;
                const body = response.data?.data ?? response.data;
                if (body?.execution_id !== selected || body?.agent_id !== agentId || !Array.isArray(body?.steps)
                    || !['durable', 'tracker'].includes(body.source)) throw new Error('Unmatched source');
                setChain(body); setLoading(false);
            }).catch(() => { if (!cancelled && scope.current === agentId) {
                setError('The original reasoning source is unavailable in your current scope.'); setLoading(false);
            } });
        return () => { cancelled = true; };
    }, [agentId, selected, revision]);
    return <div>
        {!!runs.length && <label>Audited run
            <select aria-label="Audited run" value={selected} onChange={event => setSelected(event.target.value)}>
                {runs.map(run => <option key={run.execution_id} value={run.execution_id}>
                    {run.started_at || run.execution_id} · {run.status || 'unknown'}
                </option>)}
            </select>
        </label>}
        {loading && <p role="status">Loading original reasoning…</p>}
        {error && <div role="alert">{error}<Button onClick={() => setRevision(value => value + 1)}>Retry reasoning read</Button></div>}
        {!loading && !error && !runs.length && <p>No audited runs are available for this agent in your current scope.</p>}
        {chain?.agent_id === agentId && <ReasoningChain key={JSON.stringify([agentId, chain.execution_id])}
            agentId={agentId} runId={chain.execution_id}
            executionId={chain.source === 'durable' ? chain.execution_id : undefined}
            steps={chain.steps.map(step => ({ ...step, step: step.step_number,
                thought: chain.source === 'durable' ? step.thought
                    : step.thought ?? step.description ?? JSON.stringify({ inputs: step.inputs, outputs: step.outputs }),
            }))} />}
    </div>;
}
