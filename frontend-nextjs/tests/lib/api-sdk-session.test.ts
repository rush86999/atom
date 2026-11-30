import { apiClient } from '../../lib/api';
import { getSession } from 'next-auth/react';
jest.mock('next-auth/react', () => ({ getSession: jest.fn() }));
const sdk = getSession as jest.Mock;
const transport = jest.fn();
beforeEach(() => {
  localStorage.clear(); sdk.mockReset(); transport.mockReset();
  sdk.mockResolvedValue({ user: { id: 'viewer-one' }, backendToken: 'synthetic-sdk-session' });
  transport.mockImplementation(async config => ({ status: 200, statusText: 'OK', headers: {}, data: { success: true }, config }));
  apiClient.defaults.adapter = transport;
});

test('real axios request interceptor supplies SDK-only backend authorization', async () => {
  await apiClient.get('/api/canvas/one/context', { retry: false });
  expect(transport.mock.calls[0][0].headers.get('Authorization')).toBe('Bearer synthetic-sdk-session');
  expect(localStorage.length).toBe(0);
});

test('explicit bearer remains exact instead of silently falling back to SDK or storage', async () => {
  localStorage.setItem('auth_token', 'synthetic-other-session');
  await apiClient.get('/api/canvas/one/context', { headers: { Authorization: 'Bearer explicitly-invalid' }, retry: false });
  expect(transport.mock.calls[0][0].headers.get('Authorization')).toBe('Bearer explicitly-invalid');
  expect(sdk).not.toHaveBeenCalled();
});

test('fetch-style adapter uses the same SDK path and preserves retry false', async () => {
  const response = await apiClient.fetch('/api/canvas/one/context', { method: 'GET', retry: false });
  expect(response.status).toBe(200);
  expect(transport.mock.calls[0][0].headers.get('Authorization')).toBe('Bearer synthetic-sdk-session');
  expect(transport.mock.calls[0][0].retry).toBe(false);
});

test('third-party absolute URLs never receive an automatically injected credential', async () => {
  localStorage.setItem('auth_token', 'synthetic-legacy-session');
  await apiClient.get('https://external.example.invalid/api/upload', { retry: false });
  expect(transport.mock.calls[0][0].headers.has('Authorization')).toBe(false);
  expect(sdk).not.toHaveBeenCalled();
});


test('explicit Axios basic auth does not receive an SDK or legacy credential', async () => {
  localStorage.setItem('auth_token', 'synthetic-legacy-session');
  await apiClient.get('/api/canvas/one/context', { auth: { username: 'synthetic-user', password: 'synthetic-password' }, retry: false });
  expect(transport.mock.calls[0][0].headers.has('Authorization')).toBe(false);
  expect(sdk).not.toHaveBeenCalled();
});
