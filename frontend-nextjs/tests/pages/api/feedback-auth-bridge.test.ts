import agentWrite from '../../../pages/api/agents/[agent_id]/feedback/index';
import agentRead from '../../../pages/api/agents/[agent_id]/feedback/operations/[operation_id]';
import reasoning from '../../../pages/api/reasoning/feedback';
import canvasWrite from '../../../pages/api/canvas/[canvas_id]/chat-feedback/clear';
import canvasRead from '../../../pages/api/canvas/[canvas_id]/chat-feedback/operations/[operation_id]';
import { getToken } from 'next-auth/jwt';
jest.mock('next-auth/jwt', () => ({ getToken: jest.fn() }));
jest.mock('../../../lib/web-auth-config', () => ({ resolveConfiguredBackend: () => 'http://backend.example.invalid',
  resolveWebAuthSecret: () => 'synthetic-session-config' }));
const fetcher = jest.fn();
beforeEach(() => {
  jest.clearAllMocks(); global.fetch = fetcher;
  fetcher.mockResolvedValue({ status: 200, json: async () => ({ success: true }) });
  (getToken as jest.Mock).mockResolvedValue({ backendToken: 'synthetic-backend-session' });
});
function response() {
  const res: any = { setHeader: jest.fn(), status: jest.fn(), json: jest.fn() };
  res.status.mockReturnValue(res); return res;
}
const cases: any[] = [
  [agentWrite, 'POST', { agent_id: 'agent-one' }, '/api/agents/agent-one/feedback'],
  [agentRead, 'GET', { agent_id: 'agent-one', operation_id: 'operation-one' }, '/api/agents/agent-one/feedback/operations/operation-one'],
  [reasoning, 'POST', {}, '/api/reasoning/feedback'],
  [canvasWrite, 'POST', { canvas_id: 'canvas-one' }, '/api/canvas/canvas-one/chat-feedback/clear'],
  [canvasRead, 'GET', { canvas_id: 'canvas-one', operation_id: 'operation-one' }, '/api/canvas/canvas-one/chat-feedback/operations/operation-one'],
];

test.each(cases)('feedback route reuses SDK-cookie bridge %p', async (handler, method, query, path) => {
  const req: any = { method, query: { ...query, expected_actor_id: 'viewer-one' }, headers: {},
    cookies: { 'next-auth.session-token': 'synthetic-sdk-container' }, body: { value: 'Synthetic feedback' } };
  const res = response(); await handler(req, res);
  const [url, init] = fetcher.mock.calls[0];
  expect(url).toBe(`http://backend.example.invalid${path}?expected_actor_id=viewer-one`);
  expect(init.headers.Authorization).toBe('Bearer synthetic-backend-session');
  expect(init.method).toBe(method);
  expect(res.status).toHaveBeenCalledWith(200);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

test('explicit invalid bearer never falls back to a valid SDK cookie', async () => {
  const res = response();
  await reasoning({ method: 'POST', query: {}, headers: { authorization: 'invalid bearer' },
    cookies: { 'next-auth.session-token': 'synthetic-sdk-container' } } as any, res);
  expect(res.status).toHaveBeenCalledWith(401);
  expect(getToken).not.toHaveBeenCalled(); expect(fetcher).not.toHaveBeenCalled();
});

test('legacy bearer is forwarded exactly and backend remains authority', async () => {
  const res = response();
  await reasoning({ method: 'POST', query: {}, headers: { authorization: 'Bearer synthetic-legacy-session' }, cookies: {}, body: {} } as any, res);
  expect(fetcher.mock.calls[0][1].headers.Authorization).toBe('Bearer synthetic-legacy-session');
  expect(getToken).not.toHaveBeenCalled();
});

test('dot-segment target cannot escape the feedback route', async () => {
  const res = response();
  await agentWrite({ method: 'POST', query: { agent_id: '..' }, headers: {}, cookies: {} } as any, res);
  expect(res.status).toHaveBeenCalledWith(400); expect(fetcher).not.toHaveBeenCalled();
});

test('lost backend confirmation is unknown and never re-dispatched', async () => {
  fetcher.mockRejectedValue(Error('Synthetic transport loss'));
  const res = response();
  await reasoning({ method: 'POST', query: {}, headers: { authorization: 'Bearer synthetic-session' }, cookies: {}, body: {} } as any, res);
  expect(res.status).toHaveBeenCalledWith(503);
  expect(res.json).toHaveBeenCalledWith(expect.objectContaining({ effect: 'unknown', replay: 'do_not_repeat' }));
  expect(fetcher).toHaveBeenCalledTimes(1);
});
