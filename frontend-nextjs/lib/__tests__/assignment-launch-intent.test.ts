import { beginLaunchIntent, readLaunchIntent, runLaunchIntent, finishLaunchIntent, currentLaunchScope } from '../assignment-launch-intent';
import { apiClient } from '../api-client';
jest.mock('../api-client', () => ({ apiClient: { get: jest.fn(), post: jest.fn() } }));
const post = apiClient.post as jest.Mock;
const get = apiClient.get as jest.Mock;
const scope = { actor_id: 'owner', tenant_id: 'tenant', workspace_id: 'workspace' };
const start = () => beginLaunchIntent(scope, { objective: 'Prepare the report', sources: [], deliverables: [] });
function result(intent: ReturnType<typeof start>) {
  return { run_id: 'original', assignment: { status: 'planned' }, launch_operation_id: 'assignment-launch:operation',
    launch_identity: { request_id: intent.requestId, ...scope },
    launch_verification: { status: 'already_applied', effect: 'committed', audit_id: 'assignment-launch:operation' } };
}
beforeEach(() => { sessionStorage.clear(); post.mockReset(); get.mockReset(); Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: require('crypto').randomUUID }); });
it('uses the current server scope rather than a cached role or default workspace', async () => {
  get.mockResolvedValue({ data: { scope } }); expect(await currentLaunchScope()).toEqual(scope);
  get.mockResolvedValue({ data: {} }); await expect(currentLaunchScope()).rejects.toThrow();
});
it('retains the exact original after transport loss and refuses a replacement', async () => {
  const intent = start(); post.mockRejectedValue(new Error('lost'));
  await expect(runLaunchIntent(intent, 'submit')).rejects.toThrow('lost');
  expect(readLaunchIntent(scope)).toEqual(intent); expect(() => start()).toThrow(); expect(post).toHaveBeenCalledTimes(1);
});
it('explicit retry and read-only recovery use the frozen request without automatic retries', async () => {
  const intent = start(); post.mockResolvedValue({ data: result(intent) });
  await runLaunchIntent(intent, 'submit'); await runLaunchIntent(readLaunchIntent(scope)!, 'inspect');
  expect(post.mock.calls[0][1]).toEqual(post.mock.calls[1][1]);
  expect(post.mock.calls[1][0]).toBe('/api/assignments/reconcile-launch');
  expect(post.mock.calls[1][2]).toEqual({ timeout: 60000, retry: false });
  expect(readLaunchIntent(scope)).toEqual(intent); finishLaunchIntent(intent); expect(readLaunchIntent(scope)).toBeNull();
});
it.each(['actor', 'request', 'audit', 'effect'])('retains intent when %s confirmation contradicts the original', async field => {
  const intent = start(); const body = result(intent);
  if (field === 'actor') body.launch_identity.actor_id = 'peer';
  if (field === 'request') body.launch_identity.request_id = 'peer';
  if (field === 'audit') body.launch_verification.audit_id = 'peer';
  if (field === 'effect') body.launch_verification.effect = 'none';
  post.mockResolvedValue({ data: body }); await expect(runLaunchIntent(intent, 'inspect')).rejects.toThrow();
  expect(readLaunchIntent(scope)).toEqual(intent);
});
it('does not expose another account or workspace request', async () => {
  const intent = start(); expect(readLaunchIntent({ ...scope, actor_id: 'peer' })).toBeNull();
  await expect(runLaunchIntent({ ...intent, scope: { ...scope, workspace_id: 'peer' } }, 'submit')).rejects.toThrow();
  expect(post).not.toHaveBeenCalled();
});
it('requires a verified server cancellation and retains uncertainty', async () => {
  const intent = start(); post.mockRejectedValueOnce(new Error('unknown'));
  await expect(runLaunchIntent(intent, 'discard')).rejects.toThrow(); expect(readLaunchIntent(scope)).toEqual(intent);
  const body: any = result(intent); Object.assign(body, { cancelled: true, status: 'cancelled', original_effect: 'none', run_id: null });
  post.mockResolvedValue({ data: body }); await expect(runLaunchIntent(intent, 'discard')).rejects.toThrow();
  body.launch_verification.effect_scope = 'request_cancellation';
  expect(await runLaunchIntent(intent, 'discard')).toEqual(body);
});
it('storage failure prevents any transport', () => {
  const spy = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
  try { expect(start).toThrow(); expect(post).not.toHaveBeenCalled(); } finally { spy.mockRestore(); }
});

it('retains employee mode and reconciles that same original after reload', async () => {
  const intent = beginLaunchIntent(scope, { objective: 'Original employee work', use_model: true }, 'employee_objective');
  post.mockRejectedValueOnce(new Error('lost employee response'));
  await expect(runLaunchIntent(intent, 'submit')).rejects.toThrow();
  expect(readLaunchIntent(scope)).toEqual(intent);
  expect(post.mock.calls[0][0]).toBe('/api/assignments/from-objective');
  const body = { ...result(intent), launch_kind: 'employee_objective' };
  post.mockResolvedValue({ data: body });
  await runLaunchIntent(readLaunchIntent(scope)!, 'inspect');
  expect(post.mock.calls[1][0]).toBe('/api/assignments/from-objective/reconcile-launch');
  expect(post.mock.calls[1][1]).toEqual(post.mock.calls[0][1]);
  expect(() => start()).toThrow();
});
it('employee recovery refuses a response from another launch mode', async () => {
  const intent = beginLaunchIntent(scope, { objective: 'Employee work' }, 'employee_objective');
  post.mockResolvedValue({ data: result(intent) });
  await expect(runLaunchIntent(intent, 'inspect')).rejects.toThrow();
  expect(readLaunchIntent(scope)).toEqual(intent);
});
