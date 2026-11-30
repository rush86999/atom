import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReasoningChain } from '../../../components/Agents/ReasoningChain';
import { apiClient } from '../../../lib/api-client';
import { reasoningTextToStep } from '../../../components/GlobalChat/ChatMessage';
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


test.each([
  { step: { type: 'action', thought: '', action: { tool: 'synthetic-read', params: { key: 'value' } }, observation: 'Later observation', step: 4 }, expected: { tool: 'synthetic-read', params: { key: 'value' } } },
  { step: { type: 'observation', thought: '', observation: 'Original observation', step: 4 }, expected: 'Original observation' },
])('display and training share the original action/observation subject: $step.type', async ({ step, expected }) => {
  render(<ReasoningChain {...props} steps={[step]} />); expand();
  expect(screen.getByText(typeof expected === 'string' ? expected : JSON.stringify(expected))).toBeInTheDocument();
  await waitFor(() => expect(up()).not.toBeDisabled()); fireEvent.click(up());
  await screen.findByText('Feedback recorded.');
  expect(post.mock.calls[0][1].step_content.thought).toEqual(expected);
});


test('a REST reasoning summary does not invent a durable step-one locator', async () => {
  const summary = reasoningTextToStep('Aggregate reasoning summary')!;
  render(<ReasoningChain {...props} steps={[summary]} />); expand();
  await waitFor(() => expect(up()).not.toBeDisabled()); fireEvent.click(up());
  await screen.findByText('Feedback recorded.');
  const request = post.mock.calls[0][1];
  expect(request.execution_id).toBe('opaque:run:id');
  expect(request.step_number).toBeUndefined();
  expect(request.step_content.thought).toBe('Aggregate reasoning summary');
});
