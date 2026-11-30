import { act, renderHook } from '@testing-library/react';
import { useFeedbackIntent } from '../../hooks/useFeedbackIntent';
import { FeedbackOutcomeError } from '../../lib/agent-feedback-api';
jest.mock('../../lib/api-client', () => ({ apiClient: {} }));
const receipt: any = { feedback_id: 'feedback-one', verification: { status: 'verified', effect: 'committed' } };
const operation = 'agent:feedback:synthetic-operation';
beforeEach(() => {
  sessionStorage.clear();
  Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: () => 'synthetic-operation' });
});
const setup = () => renderHook(({ viewer, target }) => useFeedbackIntent(viewer, target, 'agent'),
  { initialProps: { viewer: 'user-one', target: 'agent-one' } });

test('double click dispatches once and writes only minimal identity before transport', async () => {
  const { result } = setup();
  let finish!: (r: any) => void;
  const send = jest.fn(() => new Promise<any>(resolve => { finish = resolve; }));
  let first!: Promise<any>;
  act(() => { first = result.current.submit(send); void result.current.submit(send); });
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith(operation);
  const saved = JSON.parse(sessionStorage.getItem(sessionStorage.key(0)!)!);
  expect(saved).toEqual({ viewerId: 'user-one', targetId: 'agent-one', kind: 'agent', operationId: operation });
  expect(result.current.blocked).toBe(true);
  await act(async () => { finish(receipt); await first; });
  expect(result.current.pending).toBeNull();
  expect(sessionStorage.length).toBe(0);
});

test('unknown response survives remount and only original GET recovery is permitted', async () => {
  const first = setup();
  const send = jest.fn().mockRejectedValue(new FeedbackOutcomeError(operation, false));
  await act(async () => { await first.result.current.submit(send); });
  first.unmount();
  const second = setup();
  expect(second.result.current.pending?.operationId).toBe(operation);
  await act(async () => { await second.result.current.submit(send); });
  expect(send).toHaveBeenCalledTimes(1);
  const get = jest.fn().mockResolvedValue(receipt);
  await act(async () => { await second.result.current.recover(get); });
  expect(get).toHaveBeenCalledWith(operation);
  expect(second.result.current.pending).toBeNull();
});

test('confirmed no-effect refusal releases the original intent', async () => {
  const { result } = setup();
  await act(async () => { await result.current.submit(jest.fn().mockRejectedValue(new FeedbackOutcomeError(operation, true))); });
  expect(result.current.pending).toBeNull();
  expect(result.current.blocked).toBe(false);
  expect(sessionStorage.length).toBe(0);
});

test('storage failure refuses transport before any mutation', async () => {
  const { result } = setup();
  const send = jest.fn();
  const storage = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw Error('Synthetic quota'); });
  await act(async () => { await result.current.submit(send); });
  storage.mockRestore();
  expect(send).not.toHaveBeenCalled();
  expect(result.current.blocked).toBe(true);
  expect(result.current.notice).toMatch(/No feedback was sent/);
});

test.each([{ viewer: 'user-two', target: 'agent-one' }, { viewer: 'user-one', target: 'agent-two' }])('account or target switch fences late results and stale handlers: %j', async next => {
  const { result, rerender } = setup();
  let finish!: (r: any) => void;
  const send = jest.fn(() => new Promise<any>(resolve => { finish = resolve; }));
  const oldSubmit = result.current.submit;
  let first!: Promise<any>;
  act(() => { first = oldSubmit(send); });
  rerender(next);
  const never = jest.fn();
  await act(async () => { await oldSubmit(never); });
  expect(never).not.toHaveBeenCalled();
  let returned: any;
  await act(async () => { finish(receipt); returned = await first; });
  expect(returned).toBeNull();
  expect(result.current.notice).toBe('');
  expect(result.current.pending).toBeNull();
});

test('unknown actor cannot persist or dispatch feedback', async () => {
  const { result } = renderHook(() => useFeedbackIntent(null, 'agent-one', 'agent'));
  const send = jest.fn();
  await act(async () => { await result.current.submit(send); });
  expect(send).not.toHaveBeenCalled();
  expect(result.current.blocked).toBe(true);
});


test('unmount fences a delayed successful response', async () => {
  const { result, unmount } = setup();
  let finish!: (r: any) => void;
  const send = jest.fn(() => new Promise<any>(resolve => { finish = resolve; }));
  let work!: Promise<any>;
  act(() => { work = result.current.submit(send); });
  unmount();
  let returned: any;
  await act(async () => { finish(receipt); returned = await work; });
  expect(returned).toBeNull();
  expect(sessionStorage.length).toBe(1);
  const restored = setup();
  expect(restored.result.current.pending?.operationId).toBe(operation);
});


test('same agent in another canvas fences late results from its prior scope', async () => {
  const { result, rerender } = renderHook(({ view }) => useFeedbackIntent('user-one', 'agent-one', 'agent', view),
    { initialProps: { view: 'canvas-one' } });
  let finish!: (r: any) => void;
  const send = jest.fn(() => new Promise<any>(resolve => { finish = resolve; }));
  let work!: Promise<any>;
  act(() => { work = result.current.submit(send); });
  rerender({ view: 'canvas-two' });
  let returned: any;
  await act(async () => { finish(receipt); returned = await work; });
  expect(returned).toBeNull();
  expect(result.current.notice).toBe('');
  expect(result.current.pending).toBeNull();
});


test('two mounted consumers cannot split a synchronous gesture into two intents', async () => {
  const first = setup();
  const second = setup();
  let finish!: (r: any) => void;
  const send = jest.fn(() => new Promise<any>(resolve => { finish = resolve; }));
  let work!: Promise<any>;
  act(() => { work = first.result.current.submit(send); void second.result.current.submit(send); });
  expect(send).toHaveBeenCalledTimes(1);
  await act(async () => { finish(receipt); await work; });
});
