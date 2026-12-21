/**
 * lib/backendAuth tests — loginWithBackend error mapping and
 * persistBackendToken storage behavior.
 */

import { signIn } from 'next-auth/react';
import {
  establishWebSession,
  getNetworkErrorMessage,
  loginWithBackend,
  persistBackendToken,
} from '../backendAuth';

jest.mock('next-auth/react', () => ({
  signIn: jest.fn(),
}));

const mockFetch = jest.fn();

describe('lib/backendAuth', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (global as any).fetch = mockFetch;
    (signIn as jest.Mock).mockResolvedValue({
      ok: true,
      error: null,
      status: 200,
      url: null,
    });
  });

  const jsonResponse = (ok: boolean, data: any, status = ok ? 200 : 401) => ({
    ok,
    status,
    json: async () => data,
  });

  const captureLoginError = async (data: any): Promise<string> => {
    mockFetch.mockResolvedValue(jsonResponse(false, data, 422));
    try {
      await loginWithBackend('a@b.c', 'pw');
    } catch (error) {
      return (error as Error).message;
    }
    throw new Error('Expected loginWithBackend to reject');
  };

  it('logs in and returns the response with access_token', async () => {
    mockFetch.mockResolvedValue(jsonResponse(true, { access_token: 'at-1', token_type: 'bearer' }));
    const result = await loginWithBackend('a@b.c', 'pw');
    expect(result.access_token).toBe('at-1');
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/login'),
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ username: 'a@b.c', password: 'pw' }),
      },
    );
  });

  it('includes the totp code when provided', async () => {
    mockFetch.mockResolvedValue(jsonResponse(true, { access_token: 'at' }));
    await loginWithBackend('a@b.c', 'pw', '123456');
    const body = JSON.parse(mockFetch.mock.calls[0][1].body);
    expect(body.totp_code).toBe('123456');
  });

  it('maps network failures to a friendly message', async () => {
    mockFetch.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(loginWithBackend('a@b.c', 'pw')).rejects.toThrow(
      'Unable to connect to the server. Please check your internet connection and try again.',
    );
  });

  it('throws the backend detail on failed login', async () => {
    mockFetch.mockResolvedValue(jsonResponse(false, { detail: 'Invalid email or password' }));
    await expect(loginWithBackend('a@b.c', 'wrong')).rejects.toThrow('Invalid email or password');
  });

  it('preserves a nonblank string backend detail', async () => {
    const detail = 'Account is temporarily locked';
    mockFetch.mockResolvedValue(jsonResponse(false, { detail }));
    await expect(loginWithBackend('a@b.c', 'wrong')).rejects.toThrow(detail);
  });

  it('maps a 422 FastAPI validation array to a friendly sign-in form message without leaking input', async () => {
    const message = await captureLoginError({
      detail: [
        {
          loc: ['body', 'username'],
          msg: 'Please enter a valid email address',
          type: 'value_error',
          input: 'secret-email@example.com',
        },
        {
          loc: ['body', 'password'],
          msg: 'Password must be 8–128 characters',
          type: 'string_too_short',
          input: 'secret-password',
        },
      ],
    });
    expect(message).toBe('Please check your sign-in details and try again.');
    expect(message).not.toContain('[object Object]');
    expect(message).not.toContain('secret-email@example.com');
    expect(message).not.toContain('secret-password');
    expect(message).not.toContain('Password must');
    expect(message).not.toContain('8–128');
    expect(message).not.toContain('Please enter a valid email address');
  });

  it.each([
    ['empty array', []],
    [
      'array with malformed entries',
      [
        null,
        'secret-raw-string',
        { msg: { nested: 'secret-message' }, loc: 'not-an-array', input: 'secret-input' },
        { loc: ['body', 'password'], msg: 12345, input: ['secret-array-input'] },
      ],
    ],
  ])('maps a 422 %s to the same friendly sign-in form message', async (_label, detail) => {
    const message = await captureLoginError({ detail });
    expect(message).toBe('Please check your sign-in details and try again.');
    expect(message).not.toContain('[object Object]');
    expect(message).not.toContain('secret-raw-string');
    expect(message).not.toContain('secret-message');
    expect(message).not.toContain('secret-input');
    expect(message).not.toContain('secret-array-input');
  });

  it.each([
    ['arbitrary object', { msg: 'secret-message', input: 'secret-input' }],
    ['nested object', { detail: { nested: { message: 'secret-message' }, input: 'secret-input' } }],
    ['null', null],
    ['number', 422],
    ['boolean', true],
  ])('falls back to the generic error for a failed login with %s detail', async (_label, detail) => {
    const message = await captureLoginError({ detail });
    expect(message).toBe('Invalid email or password');
    expect(message).not.toContain('[object Object]');
    expect(message).not.toContain('secret-message');
    expect(message).not.toContain('secret-input');
  });

  it.each(['', '   ', '\n\t ', '\u00a0'])(
    'falls back to the generic error for blank string detail %j',
    async (detail) => {
      const message = await captureLoginError({ detail });
      expect(message).toBe('Invalid email or password');
    },
  );

  it('throws a generic message when the failed login has no detail', async () => {
    mockFetch.mockResolvedValue({ ok: false, status: 401, json: async () => ({}) });
    await expect(loginWithBackend('a@b.c', 'wrong')).rejects.toThrow('Invalid email or password');
  });

  it('tolerates a non-JSON error response', async () => {
    mockFetch.mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => { throw new Error('not json'); },
    });
    await expect(loginWithBackend('a@b.c', 'pw')).rejects.toThrow('Invalid email or password');
  });

  it('returns the response when 2FA is required', async () => {
    mockFetch.mockResolvedValue(
      jsonResponse(true, { two_factor_required: true, access_token: undefined }),
    );
    const result = await loginWithBackend('a@b.c', 'pw');
    expect(result.two_factor_required).toBe(true);
  });

  it('throws when the response lacks an access token', async () => {
    mockFetch.mockResolvedValue(jsonResponse(true, {}));
    await expect(loginWithBackend('a@b.c', 'pw')).rejects.toThrow(
      'Login response did not include an access token',
    );
  });
});

describe('lib/backendAuth establishWebSession', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (signIn as jest.Mock).mockResolvedValue({
      ok: true,
      error: null,
      status: 200,
      url: null,
    });
  });

  it('awaits the installed SDK credentials sign-in with the issued bearer', async () => {
    await establishWebSession('issued-bearer');
    const call = (signIn as jest.Mock).mock.calls[0];
    expect(call[0]).toBe('credentials');
    expect(call[1].redirect).toBe(false);
    expect(call[1].backendToken === 'issued-bearer').toBe(true);
  });

  it.each(['', '   ', '\t\n', 'not a single token'])(
    'refuses malformed bearer %j without dispatching signIn',
    async (token) => {
      await expect(establishWebSession(token)).rejects.toThrow(
        'Unable to establish a secure web session',
      );
      expect(signIn).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['undefined', undefined],
    ['null', null],
    ['number', 42],
    ['object', {}],
    ['array', []],
    ['boolean', true],
  ])('refuses non-string bearer %s before the SDK', async (_name, token) => {
    await expect(establishWebSession(token as any)).rejects.toThrow(
      'Unable to establish a secure web session',
    );
    expect(signIn).not.toHaveBeenCalled();
  });

  it.each([
    [{ ok: false, error: null }],
    [{ ok: true, error: 'CredentialsSignin' }],
    [undefined],
  ])('refuses an unsuccessful SDK response %j', async (result) => {
    (signIn as jest.Mock).mockResolvedValue(result);
    await expect(establishWebSession('issued-bearer')).rejects.toThrow(
      'Unable to establish a secure web session',
    );
  });

  it('maps a transport failure to a sanitized refusal', async () => {
    (signIn as jest.Mock).mockRejectedValue(
      new Error('private transport failure'),
    );
    await expect(establishWebSession('issued-bearer')).rejects.toThrow(
      'Unable to establish a secure web session',
    );
  });
});

describe('lib/backendAuth persistBackendToken', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    global.localStorage.clear();
    document.cookie = 'auth_token=; path=/; max-age=0';
    document.cookie = 'next-auth.session-token=; path=/; max-age=0';
  });

  it('persists the raw token for direct backend API callers only', () => {
    persistBackendToken('tok-1');
    expect(global.localStorage.getItem('auth_token')).toBe('tok-1');
    expect(global.localStorage.getItem('token')).toBe('tok-1');
    expect(global.localStorage.getItem('atom_explicit_logout')).toBeNull();
    expect(document.cookie).toContain('auth_token=tok-1');
    // The SDK owns every session-token name and encryption format.
    expect(document.cookie).not.toContain('next-auth.session-token');
  });
});

describe('lib/backendAuth network error guidance', () => {
  const genericMessage =
    'Unable to connect to the server. Please check your internet connection and try again.';

  it.each([
    [
      '127.0.0.1 page with credentials, query and hash',
      new URL(
        'http://alice:hunter2@127.0.0.1:4321/login?redirect=https://evil.example&token=secret#frag',
      ),
      'http://localhost:8000',
      'This app is open at 127.0.0.1 but the API uses localhost. Open http://localhost:4321 instead.',
    ],
    [
      '127.0.0.1 page over https without a port',
      new URL('https://127.0.0.1/login'),
      'http://localhost:8000/',
      'This app is open at 127.0.0.1 but the API uses localhost. Open https://localhost instead.',
    ],
    [
      'localhost page with a localhost API',
      new URL('http://localhost:3000/login'),
      'http://localhost:8000',
      'Check your private connection and make sure the local app is running.',
    ],
  ])('gives actionable local guidance for a %s', (_label, pageUrl, apiBase, expected) => {
    const message = getNetworkErrorMessage(pageUrl, apiBase);
    expect(message).toBe(expected);
    expect(message).not.toContain('Unable to connect to the server.');
  });

  it.each([
    ['127.0.0.1 page with a 127.0.0.1 API', new URL('http://127.0.0.1:3000/login'), 'http://127.0.0.1:8000'],
    ['localhost page with a remote API', new URL('http://localhost:3000/login'), 'https://api.example.com'],
    ['remote page with a localhost API', new URL('http://app.example.com:3000/login'), 'http://localhost:8000'],
    ['127.0.0.1 page without a configured API', new URL('http://127.0.0.1:3000/login'), ''],
    ['localhost page without a configured API', new URL('http://localhost:3000/login'), ''],
  ])('keeps the generic fallback for a %s', (_label, pageUrl, apiBase) => {
    expect(getNetworkErrorMessage(pageUrl, apiBase)).toBe(genericMessage);
  });
});
