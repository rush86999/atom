import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AgentReasoningAudit from '../../../components/Agents/AgentReasoningAudit';
import { apiClient } from '../../../lib/api-client';
jest.mock('../../../lib/api-client', () => ({ apiClient: { get: jest.fn(), post: jest.fn() } }));
jest.mock('next-auth/react', () => ({ useSession: () => ({ data: { user: { id: 'viewer' } } }) }));
jest.mock('../../../lib/user-role', () => ({ useUserRole: () => ({ userId: 'viewer' }) }));
jest.mock('../../../components/ui/use-toast', () => ({ useToast: () => ({ toast: jest.fn() }) }));
const get = apiClient.get as jest.Mock;
const post = apiClient.post as jest.Mock;
const execution = 'original:opaque:execution';
const chain = { execution_id: execution, agent_id: 'agent-one', source: 'durable', steps: [{ id: 'opaque-step-not-an-agent', step_number: 4, thought: 'Original recorded thought', type: 'thought' }] };
const op = 'agent:feedback:audit-intent';
beforeEach(() => {
  jest.clearAllMocks(); sessionStorage.clear();
  Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: () => 'audit-intent' });
  get.mockImplementation((url: string) => Promise.resolve({ data: url === '/api/audit/executions'
    ? { items: [{ execution_id: execution, agent_id: 'agent-one' }] } : { data: chain } }));
  post.mockResolvedValue({ data: { data: { operation_id: op, audit_id: op, feedback_id: 'feedback', verification: { status: 'verified', effect: 'committed' } } } });
});
test('actual audit list selects an opaque execution and feedback binds its original step material', async () => {
  render(<AgentReasoningAudit agentId="agent-one" />);
  fireEvent.click(await screen.findByText('Reasoning Process (1 steps)'));
  expect(screen.getByText('Original recorded thought')).toBeInTheDocument();
  const up = screen.getAllByRole('button').find(button => button.querySelector('.lucide-thumbs-up'))!;
  await waitFor(() => expect(up).not.toBeDisabled()); fireEvent.click(up);
  await screen.findByText('Feedback recorded.');
  expect(get).toHaveBeenCalledWith('/api/audit/executions', expect.objectContaining({ params: { agent_id: 'agent-one', limit: 50 } }));
  expect(get).toHaveBeenCalledWith('/api/reasoning/chain/'+encodeURIComponent(execution), expect.anything());
  expect(post).toHaveBeenCalledWith('/api/reasoning/feedback', expect.objectContaining({ agent_id: 'agent-one', execution_id: execution, run_id: execution, step_number: 4, step_index: 0, step_content: expect.objectContaining({ thought: 'Original recorded thought' }) }), expect.objectContaining({ retry: false }));
});
test('a mismatched execution response cannot expose or train peer material', async () => {
  get.mockImplementation((url: string) => Promise.resolve({ data: url === '/api/audit/executions'
    ? { items: [{ execution_id: execution, agent_id: 'agent-one' }] }
    : { data: { ...chain, execution_id: 'peer-execution', steps: [{ thought: 'Peer secret' }] } } }));
  render(<AgentReasoningAudit agentId="agent-one" />);
  await screen.findByRole('alert'); expect(screen.queryByText('Peer secret')).not.toBeInTheDocument(); expect(post).not.toHaveBeenCalled();
});
test('no audited run is an explicit empty state, never an invented agent-as-chain request', async () => {
  get.mockResolvedValue({ data: { items: [] } });
  render(<AgentReasoningAudit agentId="agent-one" />);
  await screen.findByText('No audited runs are available for this agent in your current scope.');
  expect(get).toHaveBeenCalledTimes(1); expect(post).not.toHaveBeenCalled();
});
test('late source from a previous agent is discarded', async () => {
  let resolveOld!: (value: unknown) => void;
  get.mockImplementation((url: string, config: any) => url === '/api/audit/executions'
    ? Promise.resolve({ data: { items: [{ execution_id: config.params.agent_id === 'agent-one' ? execution : 'second', agent_id: config.params.agent_id }] } })
    : url.includes(encodeURIComponent(execution)) ? new Promise(resolve => { resolveOld = resolve; })
    : Promise.resolve({ data: { data: { ...chain, execution_id: 'second', agent_id: 'agent-two', steps: [{ id: 'step2', thought: 'Second thought' }] } } }));
  const view = render(<AgentReasoningAudit agentId="agent-one" />);
  await waitFor(() => expect(resolveOld).toBeDefined());
  view.rerender(<AgentReasoningAudit agentId="agent-two" />);
  fireEvent.click(await screen.findByText('Reasoning Process (1 steps)'));
  await screen.findByText('Second thought');
  resolveOld({ data: { data: chain } });
  await waitFor(() => expect(screen.queryByText('Original recorded thought')).not.toBeInTheDocument());
  expect(post).not.toHaveBeenCalled();
});

test('a negative correction retains polarity and the original subject', async () => {
  render(<AgentReasoningAudit agentId="agent-one" />);
  fireEvent.click(await screen.findByText('Reasoning Process (1 steps)'));
  const comment = screen.getAllByRole('button').find(button => button.querySelector('.lucide-message-square-plus'))!;
  await waitFor(() => expect(comment).not.toBeDisabled()); fireEvent.click(comment);
  fireEvent.change(screen.getByPlaceholderText('What was wrong or how can I improve?'), { target: { value: 'Check the source' } });
  fireEvent.click(screen.getByText('Submit Correction'));
  await screen.findByText('Feedback recorded.');
  expect(post).toHaveBeenCalledWith('/api/reasoning/feedback', expect.objectContaining({ feedback_type: 'thumbs_down', comment: 'Check the source', step_content: expect.objectContaining({ thought: 'Original recorded thought' }) }), expect.anything());
});
test('a lost feedback response offers original-operation recovery instead of a success claim', async () => {
  post.mockRejectedValue(new Error('synthetic response lost'));
  render(<AgentReasoningAudit agentId="agent-one" />);
  fireEvent.click(await screen.findByText('Reasoning Process (1 steps)'));
  const up = screen.getAllByRole('button').find(button => button.querySelector('.lucide-thumbs-up'))!;
  await waitFor(() => expect(up).not.toBeDisabled()); fireEvent.click(up);
  await screen.findByRole('button', { name: 'Check original reasoning feedback' });
  expect(up.className).not.toContain('text-green-600'); expect(up).toBeDisabled();
  expect(post).toHaveBeenCalledTimes(1);
});
