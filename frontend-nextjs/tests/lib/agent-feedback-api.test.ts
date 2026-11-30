import { apiClient } from '../../lib/api-client';
import { clearCanvasFeedback, recoverCanvasFeedback, submitAgentFeedback, recoverAgentFeedback,
  FeedbackOutcomeError } from '../../lib/agent-feedback-api';
jest.mock('../../lib/api-client', () => ({ apiClient: { post: jest.fn(), get: jest.fn() } }));
const post = apiClient.post as jest.Mock;
const get = apiClient.get as jest.Mock;
const input = { original_output: 'Synthetic output', user_correction: 'Synthetic correction' };
const agent = { operation_id: 'agent:feedback:one', audit_id: 'agent:feedback:one', feedback_id: 'feedback-one',
  verification: { status: 'verified', effect: 'committed' } };
const clear = { operation_id: 'agent:canvas-feedback:one', audit_id: 'agent:canvas-feedback:one', changed: true, cleared: true,
  verification: { status: 'verified', effect: 'committed' } };
beforeEach(() => jest.resetAllMocks());

test('agent submit carries one operation and disables shared retries', async () => {
  post.mockResolvedValue({ data: { data: agent } });
  expect(await submitAgentFeedback('agent/one', 'one', input)).toEqual(agent);
  expect(post).toHaveBeenCalledWith('/api/agents/agent%2Fone/feedback', input,
    { params: { operation_id: 'one' }, retry: false, baseURL: '' });
});

test('agent recovery is GET only with the original operation', async () => {
  get.mockResolvedValue({ data: { data: { ...agent, verification: { status: 'already_applied', effect: 'committed' } } } });
  await recoverAgentFeedback('agent-one', 'one');
  expect(get).toHaveBeenCalledWith('/api/agents/agent-one/feedback/operations/one', { retry: false, baseURL: '' });
  expect(post).not.toHaveBeenCalled();
});

test('clear submit carries an operation with automatic retry disabled', async () => {
  post.mockResolvedValue({ data: clear });
  await clearCanvasFeedback('canvas/one', 'one', 'Synthetic question');
  expect(post).toHaveBeenCalledWith('/api/canvas/canvas%2Fone/chat-feedback/clear',
    { input_summary: 'Synthetic question' }, { params: { operation_id: 'one' }, retry: false, baseURL: '' });
});

test('no-change clear recovery is a verified GET with effect none', async () => {
  const none = { ...clear, changed: false, cleared: false, verification: { status: 'already_applied', effect: 'none' } };
  get.mockResolvedValue({ data: none });
  expect(await recoverCanvasFeedback('canvas-one', 'one')).toEqual(none);
  expect(post).not.toHaveBeenCalled();
});

test.each([{}, { ...agent, operation_id: 'agent:feedback:other' },
  { ...agent, audit_id: 'other' }, { ...agent, feedback_id: undefined },
  { ...agent, verification: { status: 'unavailable', effect: 'unknown' } },
  { ...agent, verification: { status: 'committed_unverified', effect: 'committed' } },
])('bare or mismatched success cannot certify feedback: %j', async data => {
  post.mockResolvedValue({ data: { data } });
  await expect(submitAgentFeedback('agent-one', 'one', input)).rejects.toMatchObject({ confirmedNoEffect: false });
  expect(post).toHaveBeenCalledTimes(1);
  expect(get).not.toHaveBeenCalled();
});

test.each([undefined, { status: 503, data: { detail: { verification: { effect: 'unknown' } } } },
  { status: 403, data: { detail: {} } }])('uncertain errors retain the operation without retry', async response => {
  post.mockRejectedValue({ response, message: 'private transport detail' });
  await expect(submitAgentFeedback('agent-one', 'one', input)).rejects.toMatchObject({
    operationId: 'one', confirmedNoEffect: false, name: 'FeedbackOutcomeError' });
  expect(post).toHaveBeenCalledTimes(1);
});

test('explicit confirmed refusal can release an intent', async () => {
  post.mockRejectedValue({ response: { status: 409, data: { detail: { verification: { effect: 'none' } } } } });
  await expect(submitAgentFeedback('agent-one', 'one', input)).rejects.toMatchObject({ confirmedNoEffect: true });
});


test.each([{ ...clear, cleared: false },
  { ...clear, verification: { status: 'verified', effect: 'none' } },
])('contradictory clear receipt is uncertain: %j', async data => {
  post.mockResolvedValue({ data });
  await expect(clearCanvasFeedback('canvas-one', 'one', 'Synthetic question'))
    .rejects.toMatchObject({ confirmedNoEffect: false });
  expect(post).toHaveBeenCalledTimes(1);
});


test.each([recoverAgentFeedback, recoverCanvasFeedback])('recovery refusal does not prove the original effect absent', async recover => {
  get.mockRejectedValue({ response: { status: 404, data: { detail: { verification: { effect: 'none' } } } } });
  await expect(recover('target-one', 'one')).rejects.toMatchObject({ confirmedNoEffect: false });
  expect(post).not.toHaveBeenCalled();
});
