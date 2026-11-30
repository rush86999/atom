import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReasoningChain } from '../../../components/Agents/ReasoningChain';
import { apiClient } from '../../../lib/api-client';
jest.mock('../../../lib/api-client', () => ({ apiClient: { post: jest.fn(), get: jest.fn() } }));
jest.mock('next-auth/react', () => ({ useSession: () => ({ data: { user: { id: 'viewer-one' } } }) }));
jest.mock('../../../lib/user-role', () => ({ useUserRole: () => ({ userId: 'viewer-one' }) }));
jest.mock('../../../components/ui/use-toast', () => ({ useToast: () => ({ toast: jest.fn() }) }));
const op = 'agent:feedback:synthetic-reasoning';
const receipt = { operation_id: op, audit_id: op, feedback_id: 'feedback-one', verification: { status: 'verified', effect: 'committed' } };
const post = apiClient.post as jest.Mock;
const get = apiClient.get as jest.Mock;
const props = { agentId: 'real-agent', runId: 'opaque:run:id', executionId: 'opaque:run:id', steps: [{ thought: 'Actual thought', step: 7 }] };
function expand() { fireEvent.click(screen.getByText(/Reasoning Process/)); }
function up() { return screen.getAllByRole('button').find(button => button.querySelector('.lucide-thumbs-up'))!; }
beforeEach(() => {
  jest.clearAllMocks(); sessionStorage.clear();
  Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: () => 'synthetic-reasoning' });
  post.mockResolvedValue({ data: { data: receipt } });
  get.mockResolvedValue({ data: { data: { ...receipt, verification: { status: 'already_applied', effect: 'committed' } } } });
});
test('verified step uses exact subject, original execution and one stable operation', async () => {
  render(<ReasoningChain {...props} />); expand();
  await waitFor(() => expect(up()).not.toBeDisabled());
  fireEvent.click(up());
  await waitFor(() => expect(up().className).toContain('text-green-600'));
  expect(post).toHaveBeenCalledTimes(1);
  expect(post).toHaveBeenCalledWith('/api/reasoning/feedback', expect.objectContaining({ agent_id: 'real-agent', run_id: 'opaque:run:id', execution_id: 'opaque:run:id', step_number: 7, step_content: expect.objectContaining({ thought: 'Actual thought' }) }), expect.objectContaining({ retry: false, params: { operation_id: op, expected_actor_id: 'viewer-one' } }));
});
test('refused response never selects the thumb and releases only confirmed no-effect', async () => {
  post.mockRejectedValue({ response: { status: 403, data: { detail: { verification: { effect: 'none' } } } } });
  render(<ReasoningChain {...props} />); expand();
  await waitFor(() => expect(up()).not.toBeDisabled()); fireEvent.click(up());
  await screen.findByText('Feedback was refused; no change was made.');
  expect(up().className).not.toContain('text-green-600'); expect(sessionStorage.length).toBe(0);
});
test('lost receipt persists across remount and reconciles by GET without another write', async () => {
  post.mockRejectedValue(new Error('synthetic lost reply'));
  const first = render(<ReasoningChain {...props} />); expand();
  await waitFor(() => expect(up()).not.toBeDisabled()); fireEvent.click(up());
  await screen.findByRole('button', { name: 'Check original reasoning feedback' });
  expect(up()).toBeDisabled(); first.unmount();
  render(<ReasoningChain {...props} />); expand();
  fireEvent.click(await screen.findByRole('button', { name: 'Check original reasoning feedback' }));
  await screen.findByText('Feedback recorded.');
  expect(post).toHaveBeenCalledTimes(1);
  expect(get).toHaveBeenCalledWith('/api/agents/real-agent/feedback/operations/'+encodeURIComponent(op), expect.objectContaining({ retry: false }));
});
test('unknown subject identity cannot silently train the default agent', () => {
  render(<ReasoningChain steps={props.steps} />); expand();
  expect(up()).toBeDisabled(); expect(post).not.toHaveBeenCalled();
  expect(screen.getByText('Feedback requires the original agent and run.')).toBeInTheDocument();
});
