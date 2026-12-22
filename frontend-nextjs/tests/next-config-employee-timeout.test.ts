const originalApiUrl = process.env.NEXT_PUBLIC_API_URL;
const originalBackendUrl = process.env.BACKEND_URL;
const originalAllowLoopback = process.env.NEXT_PUBLIC_ALLOW_LOOPBACK;
const configPath = require.resolve('../next.config.js');
const placeholderBackend = 'https://backend.example.invalid';

function loadConfig(apiUrl: string) {
  process.env.NEXT_PUBLIC_API_URL = apiUrl;
  delete process.env.BACKEND_URL;
  delete process.env.NEXT_PUBLIC_ALLOW_LOOPBACK;
  delete require.cache[configPath];
  return require('../next.config.js') as {
    experimental: {
      externalDir: boolean;
      proxyTimeout: number;
    };
    rewrites: () => Promise<{
      afterFiles: Array<{ source: string; destination: string }>;
      fallback: Array<{ source: string; destination: string }>;
    }>;
  };
}

afterAll(() => {
  if (originalApiUrl === undefined) delete process.env.NEXT_PUBLIC_API_URL;
  else process.env.NEXT_PUBLIC_API_URL = originalApiUrl;
  if (originalBackendUrl === undefined) delete process.env.BACKEND_URL;
  else process.env.BACKEND_URL = originalBackendUrl;
  if (originalAllowLoopback === undefined) delete process.env.NEXT_PUBLIC_ALLOW_LOOPBACK;
  else process.env.NEXT_PUBLIC_ALLOW_LOOPBACK = originalAllowLoopback;
  delete require.cache[configPath];
});

describe('employee long-running shared rewrite timeout', () => {
  test('sets a finite shared proxy timeout and preserves externalDir', () => {
    const config = loadConfig(placeholderBackend);
    expect(config.experimental.externalDir).toBe(true);
    expect(config.experimental.proxyTimeout).toBe(310000);
    expect(Number.isFinite(config.experimental.proxyTimeout)).toBe(true);
  });

  test('keeps the fallback destination on the nonlocal backend origin', async () => {
    const config = loadConfig(placeholderBackend);
    const rewrites = await config.rewrites();
    expect(rewrites.fallback).toEqual([
      {
        source: '/api/:path*',
        destination: `${placeholderBackend}/api/:path*`,
      },
    ]);
  });
});
