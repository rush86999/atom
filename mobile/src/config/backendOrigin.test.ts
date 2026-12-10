jest.mock('expo-constants', () => ({
  __esModule: true,
  default: { expoConfig: { extra: {} } },
}));

jest.mock('react-native', () => ({
  Platform: { OS: 'ios' },
}));

import {
  DEFAULT_ANDROID_EMULATOR_API_ORIGIN,
  DEFAULT_IOS_SIMULATOR_API_ORIGIN,
  DEFAULT_PRODUCTION_API_ORIGIN,
  DEFAULT_PRODUCTION_SOCKET_ORIGIN,
  resolveBackendOrigins,
} from './backendOrigin';

describe('resolveBackendOrigins', () => {
  it('keeps the iOS simulator loopback default in development', () => {
    expect(
      resolveBackendOrigins({ extra: {}, platform: 'ios', isDev: true })
    ).toEqual({
      apiOrigin: DEFAULT_IOS_SIMULATOR_API_ORIGIN,
      socketOrigin: 'ws://localhost:8000',
    });
  });

  it('uses the Android emulator host alias in development', () => {
    expect(
      resolveBackendOrigins({ extra: {}, platform: 'android', isDev: true })
    ).toEqual({
      apiOrigin: DEFAULT_ANDROID_EMULATOR_API_ORIGIN,
      socketOrigin: 'ws://10.0.2.2:8000',
    });
  });

  it('honours an explicit real-device/self-host API override', () => {
    expect(
      resolveBackendOrigins({
        extra: { API_BASE_URL: 'http://192.168.1.25:8000/' },
        platform: 'android',
        isDev: true,
      })
    ).toEqual({
      apiOrigin: 'http://192.168.1.25:8000',
      socketOrigin: 'ws://192.168.1.25:8000',
    });
  });

  it('derives the socket origin from the API unless explicitly overridden', () => {
    expect(
      resolveBackendOrigins({
        extra: { API_BASE_URL: 'https://staging-api.atom-platform.com' },
        platform: 'ios',
        isDev: false,
      })
    ).toEqual({
      apiOrigin: 'https://staging-api.atom-platform.com',
      socketOrigin: 'wss://staging-api.atom-platform.com',
    });

    expect(
      resolveBackendOrigins({
        extra: {
          API_BASE_URL: 'https://staging-api.atom-platform.com',
          WEBSOCKET_URL: 'wss://socket.atom-platform.com',
        },
        platform: 'ios',
        isDev: false,
      }).socketOrigin
    ).toBe('wss://socket.atom-platform.com');
  });

  it('preserves the configured production defaults', () => {
    expect(
      resolveBackendOrigins({ extra: {}, platform: 'ios', isDev: false })
    ).toEqual({
      apiOrigin: DEFAULT_PRODUCTION_API_ORIGIN,
      socketOrigin: DEFAULT_PRODUCTION_SOCKET_ORIGIN,
    });
  });

  it('does not let the production placeholder mask local dev defaults', () => {
    expect(
      resolveBackendOrigins({
        extra: { apiBaseURL: DEFAULT_PRODUCTION_API_ORIGIN },
        platform: 'android',
        isDev: true,
      }).apiOrigin
    ).toBe(DEFAULT_ANDROID_EMULATOR_API_ORIGIN);
  });

  it('honours an explicit override even when it matches the production default', () => {
    expect(
      resolveBackendOrigins({
        extra: {
          API_BASE_URL: DEFAULT_PRODUCTION_API_ORIGIN,
          apiBaseURLExplicit: true,
          WEBSOCKET_URL: DEFAULT_PRODUCTION_SOCKET_ORIGIN,
          websocketURLExplicit: true,
        },
        platform: 'ios',
        isDev: true,
      })
    ).toEqual({
      apiOrigin: DEFAULT_PRODUCTION_API_ORIGIN,
      socketOrigin: DEFAULT_PRODUCTION_SOCKET_ORIGIN,
    });
  });
});
