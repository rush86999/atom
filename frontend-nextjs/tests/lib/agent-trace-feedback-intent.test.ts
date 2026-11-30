import { apiClient } from '../../lib/api-client';
import { submitStepFeedback, submitVerifiedStepFeedback } from '../../lib/agent-trace-api';
jest.mock('../../lib/api-client', () => ({ apiClient: { post: jest.fn() } }));
const post = apiClient.post as jest.Mock;
const payload: any = { agentId: 'agent-one', runId: 'run-one', stepIndex: 0,
  stepContent: { thought: 'Synthetic thought' }, feedbackType: 'thumbs_down' };
beforeEach(() => post.mockReset());

test('verified ordinary feedback binds the explicit intent and existing step payload', async () => {
  const data = { feedback_id: 'feedback-one', operation_id: 'agent:feedback:one', audit_id: 'agent:feedback:one',
    verification: { status: 'verified', effect: 'committed' } };
  post.mockResolvedValue({ data: { data } });
  expect(await submitVerifiedStepFeedback(payload, 'one')).toEqual(data);
  expect(post).toHaveBeenCalledWith('/api/reasoning/feedback', expect.objectContaining({
    agent_id: 'agent-one', run_id: 'run-one', feedback_type: 'thumbs_down', step_index: 0,
  }), { params: { operation_id: 'one' }, retry: false, baseURL: '' });
});

test('legacy correction requests keep their honest request-only response shape', async () => {
  const data = { id: 'feedback-one', correction_status: 'recorded', applied: false, verified: false };
  post.mockResolvedValue({ data: { data } });
  expect(await submitStepFeedback({ ...payload, correctionRequested: true })).toEqual(data);
  expect(post).toHaveBeenCalledWith('/api/reasoning/feedback', expect.objectContaining({ correction_requested: true }), { retry: false });
});

test('ordinary verified helper cannot convert a correction request into applied feedback', () => {
  expect(() => submitVerifiedStepFeedback({ ...payload, correctionRequested: true }, 'one')).toThrow();
  expect(post).not.toHaveBeenCalled();
});

test('bare success on the verified path remains uncertain and is not retried', async () => {
  post.mockResolvedValue({ data: { data: { id: 'feedback-one' } } });
  await expect(submitVerifiedStepFeedback(payload, 'one')).rejects.toMatchObject({ confirmedNoEffect: false });
  expect(post).toHaveBeenCalledTimes(1);
});
