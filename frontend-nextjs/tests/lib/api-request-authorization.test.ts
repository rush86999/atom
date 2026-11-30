import { apiRequestAuthorization } from '../../lib/auth-headers';
import { getSession } from 'next-auth/react';
jest.mock('next-auth/react', () => ({ getSession: jest.fn() }));
const session = getSession as jest.Mock;
const backend = 'http://backend.example.invalid';
beforeEach(() => { localStorage.clear(); session.mockReset(); });

test('SDK-only requests use the canonical session backend credential', async () => {
  session.mockResolvedValue({ user: { id: 'viewer-one' }, backendToken: 'synthetic-sdk-session' });
  expect(await apiRequestAuthorization('/api/canvas/one/context', backend, backend, false))
    .toBe('Bearer synthetic-sdk-session');
  expect(localStorage.length).toBe(0);
});

test('legacy bearer remains first and does not read an unrelated SDK session', async () => {
  localStorage.setItem('auth_token', 'synthetic-legacy-session');
  expect(await apiRequestAuthorization('/api/agents/', backend, backend, false)).toBe('Bearer synthetic-legacy-session');
  expect(session).not.toHaveBeenCalled();
});

test('explicit authorization is never replaced, even when invalid', async () => {
  localStorage.setItem('auth_token', 'synthetic-legacy-session');
  expect(await apiRequestAuthorization('/api/agents/', backend, backend, true)).toBeUndefined();
  expect(session).not.toHaveBeenCalled();
});

test.each(['https://third-party.example.invalid/api/upload', '//third-party.example.invalid/api/upload',
  'http://name:secret@backend.example.invalid/api/upload', 'file:///api/data',
])('no automatic credential is attached outside the trusted API: %s', async url => {
  localStorage.setItem('auth_token', 'synthetic-legacy-session');
  expect(await apiRequestAuthorization(url, backend, backend, false)).toBeUndefined();
  expect(session).not.toHaveBeenCalled();
});

test('an overridden third-party base cannot receive automatic credentials', async () => {
  session.mockResolvedValue({ user: { id: 'viewer-one' }, backendToken: 'synthetic-sdk-session' });
  expect(await apiRequestAuthorization('/api/upload', 'https://third-party.example.invalid', backend, false)).toBeUndefined();
  expect(session).not.toHaveBeenCalled();
});

test('same-origin feedback proxies use the existing session', async () => {
  session.mockResolvedValue({ user: { id: 'viewer-one' }, backendToken: 'synthetic-sdk-session' });
  expect(await apiRequestAuthorization('/api/reasoning/feedback', '', backend, false)).toBe('Bearer synthetic-sdk-session');
});

test.each([null, {}, { backendToken: 'synthetic-sdk-session' },
  { user: { id: 'viewer-one' }, backendToken: 'bad token' },
])('missing or malformed session grants no credential: %j', async value => {
  session.mockResolvedValue(value);
  expect(await apiRequestAuthorization('/api/canvas/one/context', backend, backend, false)).toBeUndefined();
});

test('session lookup failure grants no fallback credential', async () => {
  session.mockRejectedValue(Error('Synthetic session unavailable'));
  expect(await apiRequestAuthorization('/api/canvas/one/context', backend, backend, false)).toBeUndefined();
});
