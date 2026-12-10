/**
 * Jest Setup File for Atom Mobile Tests
 *
 * This file configures Jest with global mocks for Expo modules and React Native components.
 * It is loaded automatically by jest-expo via setupFilesAfterEnv configuration.
 *
 * Mocks provided:
 * - expo-camera: Camera permissions and picture capture
 * - expo-location: Location permissions and position data
 * - expo-notifications: Notification permissions and scheduling
 * - expo-local-authentication: Biometric authentication
 * - expo-secure-store: Secure key-value storage
 * - @react-native-async-storage/async-storage: In-memory storage
 * - expo-device: Device information
 */

// ============================================================================
// Mock SettingsManager BEFORE any other imports to prevent TurboModule errors
// ============================================================================

// Mock the Settings module entirely
jest.mock('react-native/Libraries/Settings/Settings.ios.js', () => ({
  default: {
    get: jest.fn(() => ({})),
    set: jest.fn(() => {}),
    watchKeys: jest.fn(() => ({ remove: jest.fn() })),
  },
}), { virtual: true });

jest.mock('react-native/Libraries/Settings/NativeSettingsManager', () => ({
  default: {
    getSettings: jest.fn(() => ({})),
    setSettings: jest.fn(() => {}),
    watchSettings: jest.fn(() => ({ remove: jest.fn() })),
  },
}), { virtual: true });

// Shared, lazy Alert singleton. A function declaration is hoisted, so the
// mock factories below can safely reference it even if they run before this
// file's top-level declarations are initialized. Lazily creating the object
// also avoids depending on Alert's subpath mock being registered first.
function mockAlertSingleton() {
  if (!mockAlertSingleton.instance) {
    mockAlertSingleton.instance = {
      alert: jest.fn(),
    };
  }
  return mockAlertSingleton.instance;
}

// ============================================================================
// Mock react-native with SettingsManager support BEFORE @testing-library/jest-native
// ============================================================================

jest.mock('react-native', () => {
  const ReactNative = jest.requireActual('react-native');

  // Mock SettingsManager to prevent TurboModule errors
  const MockSettingsManager = {
    settings: {},
    getSettings: jest.fn(() => ({})),
    setSettings: jest.fn(() => {}),
    watchSettings: jest.fn(() => ({ remove: jest.fn() })),
  };

  // Copy property descriptors instead of values. React Native 0.83 exports
  // most of its API through lazy getters; eagerly reading every export (the
  // previous reducer) invoked the real unmocked DevMenu and crashed every
  // suite on SDK55. Copying descriptors keeps those getters lazy and
  // preserves platform resolution.
  const mockReactNativeDescriptors =
    Object.getOwnPropertyDescriptors(ReactNative);

  // Drop the real Settings accessor without evaluating it.
  delete mockReactNativeDescriptors.Settings;

  // Replace the exports we mock with plain data descriptors. This must happen
  // before defineProperties: React Native defines many exports as getter-only
  // accessors, so assigning to them afterwards would be a silent no-op.
  mockReactNativeDescriptors.NativeModules = {
    configurable: true,
    enumerable: true,
    writable: true,
    value: {
      ...ReactNative.NativeModules,
      SettingsManager: MockSettingsManager,
    },
  };

  mockReactNativeDescriptors.Settings = {
    configurable: true,
    enumerable: true,
    writable: true,
    value: {
      get: jest.fn(() => ({})),
      set: jest.fn(() => {}),
      watchKeys: jest.fn(() => ({ remove: jest.fn() })),
    },
  };

  // Resolve the Alert subpath mock lazily so per-test overrides (e.g.
  // `{ alert: jest.fn() }`) record calls on the spy tests actually assert on.
  // This factory can run before that mock is initialized, so fall back to the
  // hoisted singleton when the subpath has no spyable alert yet.
  mockReactNativeDescriptors.Alert = {
    configurable: true,
    enumerable: true,
    get() {
      const mock = jest.requireMock('react-native/Libraries/Alert/Alert');
      const resolved = mock.default ?? mock;
      return resolved.alert ? resolved : mockAlertSingleton();
    },
  };

  mockReactNativeDescriptors.TurboModuleRegistry = {
    configurable: true,
    enumerable: true,
    writable: true,
    value: {
      // Expo Native Screens requests optional modules via get() and expects
      // null when the native module is not available.
      get: jest.fn((name) => {
        if (name === 'SettingsManager') {
          return MockSettingsManager;
        }
        return null;
      }),
      getEnforcing: jest.fn((name) => {
        if (name === 'SettingsManager') {
          return MockSettingsManager;
        }
        return {};
      }),
    },
  };

  return Object.defineProperties({}, mockReactNativeDescriptors);
});

// Load jest-native matchers after React Native is mocked. Use require here
// (not a static import) so Babel cannot hoist this above the mock setup.
require('@testing-library/jest-native');

// ============================================================================
// Testing Library Configuration
// ============================================================================

// RNTL v12 excludes elements hidden from accessibility (e.g. react-native-paper
// wraps icons in accessibilityElementsHidden views) from queries by default.
// The app's screens use paper IconButtons heavily, so include hidden elements
// in queries to keep getByTestId/getByText working across the suite.
const { configure } = require('@testing-library/react-native');
configure({ defaultIncludeHiddenElements: true });

// ============================================================================
// Mock Expo environment variables
// ============================================================================

// Note: expo/virtual/env is not available in Jest, use process.env instead
process.env.EXPO_PUBLIC_API_URL = 'http://localhost:8000';

// Mock the expo/virtual/env module to prevent import errors
jest.mock('expo/virtual/env', () => ({
  EXPO_PUBLIC_API_URL: 'http://localhost:8000',
}), { virtual: true });

// ============================================================================
// expo-camera Mock
// ============================================================================

jest.mock('expo-camera', () => {
  const React = require('react');
  const { View } = require('react-native');

  const CameraType = {
    front: 'front',
    back: 'back',
    Front: 'front',
    Back: 'back',
  };

  const requestCameraPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  });

  const getCameraPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  });

  const isAvailableAsync = jest.fn().mockResolvedValue(true);

  // Top-level takePictureAsync/recordAsync — helpers (mockExpoModules) and
  // older tests access them on the module root, not just CameraView.
  const takePictureAsync = jest.fn().mockResolvedValue({
    uri: 'file:///mock/photo.jpg',
    width: 1920,
    height: 1080,
  });
  const recordAsync = jest.fn().mockResolvedValue({
    uri: 'file:///mock/video.mp4',
  });

  const savePhotoToLibraryAsync = jest.fn().mockResolvedValue(undefined);

  // SDK 52's CameraView is a mountable component with its availability and
  // permission helpers exposed as statics. Render a native View so component
  // tests can mount it and fire props such as onMountError, while keeping the
  // existing statics available to service tests.
  const CameraView = React.forwardRef((props, ref) => {
    return React.createElement(View, { ...props, ref });
  });
  CameraView.displayName = 'CameraView';
  CameraView.requestCameraPermissionsAsync = requestCameraPermissionsAsync;
  CameraView.getCameraPermissionsAsync = getCameraPermissionsAsync;
  CameraView.isAvailableAsync = isAvailableAsync;
  CameraView.takePictureAsync = takePictureAsync;
  CameraView.recordAsync = recordAsync;
  CameraView.savePhotoToLibraryAsync = savePhotoToLibraryAsync;

  return {
    requestCameraPermissionsAsync,
    getCameraPermissionsAsync,
    isAvailableAsync,
    takePictureAsync,
    recordAsync,
    Camera: {
      Constants: {
        Type: CameraType,
        FlashMode: {
          off: 'off',
          on: 'on',
          auto: 'auto',
          torch: 'torch',
        },
        CameraPermissionStatus: {
          granted: 'granted',
          denied: 'denied',
          notAsked: 'notAsked',
        },
      },
      Type: CameraType,
      requestCameraPermissionsAsync,
      getCameraPermissionsAsync,
      isAvailableAsync,
      useCameraPermissions: () => [
        { granted: true, canAskAgain: true, status: 'granted' },
        jest.fn().mockResolvedValue({ granted: true }),
      ],
      takePictureAsync,
    },
    PermissionStatus: {
      GRANTED: 'granted',
      DENIED: 'denied',
      UNDETERMINED: 'undetermined',
    },
    CameraView,
    CameraType,
  };
});

// ============================================================================
// expo-location Mock
// ============================================================================

jest.mock('expo-location', () => {
  const requestForegroundPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  });

  const getForegroundPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  });

  const requestBackgroundPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  });

  const getCurrentPositionAsync = jest.fn().mockResolvedValue({
    coords: {
      latitude: 37.7749,
      longitude: -122.4194,
      altitude: 100,
      accuracy: 10,
      altitudeAccuracy: 5,
      heading: 0,
      speed: 0,
    },
    timestamp: Date.now(),
  });

  const mockGeocodeResult = [
    {
      latitude: 37.7749,
      longitude: -122.4194,
      street: '123 Market St',
      city: 'San Francisco',
      region: 'CA',
      country: 'USA',
      postalCode: '94103',
    },
  ];

  return {
    requestForegroundPermissionsAsync,
    getForegroundPermissionsAsync,
    requestBackgroundPermissionsAsync,
    getCurrentPositionAsync,
    getLastKnownPositionAsync: jest.fn().mockResolvedValue(null),
    watchPositionAsync: jest.fn().mockReturnValue({
      remove: jest.fn(),
    }),
    geocodeAsync: jest.fn().mockResolvedValue(mockGeocodeResult),
    reverseGeocodeAsync: jest.fn().mockResolvedValue(mockGeocodeResult),
    Accuracy: {
      Low: 1,
      Balanced: 2,
      High: 3,
      Highest: 4,
    },
    PermissionStatus: {
      GRANTED: 'granted',
      DENIED: 'denied',
      UNDETERMINED: 'undetermined',
    },
  };
});

// ============================================================================
// expo-notifications Mock
// ============================================================================

jest.mock('expo-notifications', () => {
  // Both permission APIs return the same NotificationPermissionsStatus shape;
  // keep the iOS defaults identical so services can read `.ios` from either.
  const iosPermissionDefaults = {
    allowsAlert: true,
    allowsBadge: true,
    allowsSound: true,
  };

  const requestPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
    ios: { ...iosPermissionDefaults },
    android: {},
  });

  const getPermissionsAsync = jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
    ios: { ...iosPermissionDefaults },
  });

  const getBadgeCountAsync = jest.fn().mockResolvedValue(0);
  const setBadgeCountAsync = jest.fn().mockResolvedValue(undefined);
  const scheduleNotificationAsync = jest.fn().mockResolvedValue('notification-id-123');
  const cancelScheduledNotificationAsync = jest.fn().mockResolvedValue(undefined);
  const cancelAllScheduledNotificationsAsync = jest.fn().mockResolvedValue(undefined);
  const getAllScheduledNotificationsAsync = jest.fn().mockResolvedValue([]);
  const getExpoPushTokenAsync = jest.fn().mockResolvedValue({
    type: 'expo',
    data: 'ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]',
  });
  const presentNotificationAsync = jest.fn().mockResolvedValue(undefined);
  const dismissNotificationAsync = jest.fn().mockResolvedValue(undefined);
  const dismissAllNotificationsAsync = jest.fn().mockResolvedValue(undefined);
  const getAllNotificationsAsync = jest.fn().mockResolvedValue([]);
  const setNotificationHandler = jest.fn();
  const setNotificationChannelAsync = jest.fn().mockResolvedValue(undefined);
  const addNotificationReceivedListener = jest.fn().mockReturnValue({
    remove: jest.fn(),
  });
  const addNotificationResponseReceivedListener = jest.fn().mockReturnValue({
    remove: jest.fn(),
  });
  const removeNotificationSubscription = jest.fn();

  const mockNotifications = {
    requestPermissionsAsync,
    getPermissionsAsync,
    getBadgeCountAsync,
    setBadgeCountAsync,
    scheduleNotificationAsync,
    cancelScheduledNotificationAsync,
    cancelAllScheduledNotificationsAsync,
    getAllScheduledNotificationsAsync,
    getExpoPushTokenAsync,
    presentNotificationAsync,
    dismissNotificationAsync,
    dismissAllNotificationsAsync,
    getAllNotificationsAsync,
    setNotificationHandler,
    setNotificationChannelAsync,
    addNotificationReceivedListener,
    addNotificationResponseReceivedListener,
    removeNotificationSubscription,
    NotificationContentInput: jest.fn(),
    NotificationRequestInput: jest.fn(),
    AndroidImportance: {
      HIGH: 'high',
      DEFAULT: 'default',
      LOW: 'low',
      MIN: 'min',
    },
    IosAuthorizationStatus: {
      NOT_DETERMINED: 0,
      DENIED: 1,
      AUTHORIZED: 2,
      PROVISIONAL: 3,
      EPHEMERAL: 4,
    },
    IosAlertStyle: {
      NONE: 0,
      BANNER: 1,
      ALERT: 2,
    },
    IosAllowsPreviews: {
      NEVER: 0,
      ALWAYS: 1,
      WHEN_AUTHENTICATED: 2,
    },
    SchedulableTriggerInputTypes: {
      CALENDAR: 'calendar',
      DAILY: 'daily',
      DATE: 'date',
      TIME_INTERVAL: 'timeInterval',
      WEEKLY: 'weekly',
      YEARLY: 'yearly',
    },
  };

  return {
    ...mockNotifications,
    Notifications: mockNotifications,
    Notification: class MockNotification {},
    default: mockNotifications,
  };
});

// ============================================================================
// expo-local-authentication Mock
// ============================================================================

jest.mock('expo-local-authentication', () => {
  const hasHardwareAsync = jest.fn().mockResolvedValue(true);
  const isEnrolledAsync = jest.fn().mockResolvedValue(true);
  const authenticateAsync = jest.fn().mockResolvedValue({
    success: true,
    error: undefined,
    warning: undefined,
  });

  return {
    hasHardwareAsync,
    isEnrolledAsync,
    authenticateAsync,
    supportedAuthenticationTypesAsync: jest.fn().mockResolvedValue([1, 2]),
    getEnrolledLevelAsync: jest.fn().mockResolvedValue(2),
    AuthenticationType: {
      FACIAL_RECOGNITION: 1,
      FINGERPRINT: 2,
      IRIS: 3,
    },
  };
});

// ============================================================================
// expo-secure-store Mock
// ============================================================================

const mockSecureStore = new Map();

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn().mockImplementation(async (key) => {
    return mockSecureStore.get(key) || null;
  }),
  setItemAsync: jest.fn().mockImplementation(async (key, value) => {
    mockSecureStore.set(key, value);
  }),
  deleteItemAsync: jest.fn().mockImplementation(async (key) => {
    mockSecureStore.delete(key);
  }),
  isAvailableAsync: jest.fn().mockResolvedValue(true),
}));

// Export helper to reset mock store for tests
global.__resetSecureStoreMock = () => {
  mockSecureStore.clear();
  // Restore the default map-based implementation. Test helpers (e.g.
  // storageTestHelpers.mockSecureStoreState) replace getItemAsync with
  // mockImplementation(), which persists across tests and keeps serving
  // stale values after the map is cleared.
  const secureStoreMock = require('expo-secure-store');
  if (typeof secureStoreMock.getItemAsync === 'function') {
    secureStoreMock.getItemAsync.mockImplementation(async (key) => {
      return mockSecureStore.get(key) || null;
    });
  }
  if (typeof secureStoreMock.setItemAsync === 'function') {
    secureStoreMock.setItemAsync.mockImplementation(async (key, value) => {
      mockSecureStore.set(key, value);
    });
  }
  if (typeof secureStoreMock.deleteItemAsync === 'function') {
    secureStoreMock.deleteItemAsync.mockImplementation(async (key) => {
      mockSecureStore.delete(key);
    });
  }
};

// ============================================================================
// @react-native-async-storage/async-storage Mock
// ============================================================================

const mockAsyncStorage = new Map();

jest.mock('@react-native-async-storage/async-storage', () => {
  // NOTE: named and default exports MUST share the same jest.fn() instances.
  // Services `import AsyncStorage from '@react-native-async-storage/async-storage'`
  // (resolves to the `default` object here) while tests patch the named exports
  // via `require(...)` — separate fns made mockRejectedValueOnce/mockResolvedValue
  // patches silently no-op for whichever export the service consumed.
  const mockFns = {
    getItem: jest.fn().mockImplementation((key) => {
      return Promise.resolve(mockAsyncStorage.get(key) || null);
    }),
    setItem: jest.fn().mockImplementation((key, value) => {
      mockAsyncStorage.set(key, value);
      return Promise.resolve(undefined);
    }),
    removeItem: jest.fn().mockImplementation((key) => {
      mockAsyncStorage.delete(key);
      return Promise.resolve(undefined);
    }),
    mergeItem: jest.fn().mockImplementation((key, value) => {
      const existing = JSON.parse(mockAsyncStorage.get(key) || '{}');
      const merged = { ...existing, ...JSON.parse(value) };
      mockAsyncStorage.set(key, JSON.stringify(merged));
      return Promise.resolve(undefined);
    }),
    clear: jest.fn().mockImplementation(() => {
      mockAsyncStorage.clear();
      return Promise.resolve(undefined);
    }),
    getAllKeys: jest.fn().mockImplementation(() => {
      return Promise.resolve(Array.from(mockAsyncStorage.keys()));
    }),
    multiGet: jest.fn().mockImplementation((keys) => {
      const pairs = keys.map((key) => [key, mockAsyncStorage.get(key) || null]);
      return Promise.resolve(pairs);
    }),
    multiSet: jest.fn().mockImplementation((keyValuePairs) => {
      keyValuePairs.forEach(([key, value]) => {
        mockAsyncStorage.set(key, value);
      });
      return Promise.resolve(undefined);
    }),
    multiRemove: jest.fn().mockImplementation((keys) => {
      keys.forEach((key) => {
        mockAsyncStorage.delete(key);
      });
      return Promise.resolve(undefined);
    }),
    multiMerge: jest.fn().mockImplementation((keyValuePairs) => {
      keyValuePairs.forEach(([key, value]) => {
        const existing = JSON.parse(mockAsyncStorage.get(key) || '{}');
        const merged = { ...existing, ...JSON.parse(value) };
        mockAsyncStorage.set(key, JSON.stringify(merged));
      });
      return Promise.resolve(undefined);
    }),
  };

  return {
    __esModule: true,
    ...mockFns,
    default: mockFns,
  };
});

// Export helper to reset mock storage for tests
global.__resetAsyncStorageMock = () => {
  mockAsyncStorage.clear();
  // Restore the default map-based implementation (see __resetSecureStoreMock
  // for why overrides persist past clearAllMocks). Some test files automock
  // the module, so guard every method and patch both named and default
  // exports when present.
  const asyncStorageMock = require('@react-native-async-storage/async-storage');
  const targets = [asyncStorageMock];
  if (
    asyncStorageMock.default &&
    typeof asyncStorageMock.default.getItem === 'function'
  ) {
    targets.push(asyncStorageMock.default);
  }
  const impls = {
    getItem: async (key) => {
      return mockAsyncStorage.get(key) || null;
    },
    setItem: async (key, value) => {
      mockAsyncStorage.set(key, value);
      return undefined;
    },
    removeItem: async (key) => {
      mockAsyncStorage.delete(key);
      return undefined;
    },
    clear: async () => {
      mockAsyncStorage.clear();
      return undefined;
    },
    getAllKeys: async () => {
      return Array.from(mockAsyncStorage.keys());
    },
  };
  for (const target of targets) {
    for (const [method, impl] of Object.entries(impls)) {
      if (typeof target[method] === 'function') {
        target[method].mockImplementation(impl);
      }
    }
  }
};

// ============================================================================
// expo-constants Mock
// ============================================================================

jest.mock('expo-constants', () => ({
  expoConfig: {
    name: 'Atom',
    slug: 'atom',
    version: '1.0.0',
    orientation: 'portrait',
    icon: './assets/icon.png',
    splash: {
      image: './assets/splash.png',
      resizeMode: 'contain',
      backgroundColor: '#ffffff',
    },
    extra: {
      apiUrl: 'http://localhost:8000',
      socketUrl: 'http://localhost:8000',
      eas: {
        projectId: 'test-project-id',
      },
    },
  },
  default: {
    expoConfig: {
      name: 'Atom',
      slug: 'atom',
      version: '1.0.0',
      extra: {
        apiUrl: 'http://localhost:8000',
        socketUrl: 'http://localhost:8000',
      },
    },
  },
}));

// ============================================================================
// expo-device Mock
// ============================================================================

jest.mock('expo-device', () => {
  const Device = {
    osName: 'iOS',
    osVersion: '16.0',
    modelName: 'iPhone 14',
    modelId: 'iPhone14,7',
    brand: 'Apple',
    manufacturerName: 'Apple',
    platformApiLevel: 16,
    deviceYearClass: 2022,
    totalMemory: 6 * 1024 * 1024 * 1024, // 6GB
    supportedCpuArchitectures: ['arm64'],
    isDevice: true, // Add isDevice property to Device object
  };

  // Support both `import * as Device` and `import { Device }` patterns
  return {
    default: Device,
    ...Device,
    Device,
  };
});

// ============================================================================
// react-native-mmkv Mock (for existing tests)
// ============================================================================

// Create storage map at module level for persistence
const mockMmkvStorage = new Map();

jest.mock('react-native-mmkv', () => {
  // Create mock instance inside the factory function
  const createMMKVMock = () => ({
    set: jest.fn((key, value) => {
      mockMmkvStorage.set(key, value);
    }),
    get: jest.fn((key) => {
      return mockMmkvStorage.has(key) ? mockMmkvStorage.get(key) : undefined;
    }),
    getString: jest.fn((key) => {
      // This is the critical fix - return string or null
      return mockMmkvStorage.has(key) ? String(mockMmkvStorage.get(key)) : null;
    }),
    getNumber: jest.fn((key) => {
      const val = mockMmkvStorage.get(key);
      return typeof val === 'number' ? val : null;
    }),
    getBoolean: jest.fn((key) => {
      const val = mockMmkvStorage.get(key);
      return typeof val === 'boolean' ? val : null;
    }),
    delete: jest.fn((key) => {
      mockMmkvStorage.delete(key);
    }),
    remove: jest.fn((key) => {
      mockMmkvStorage.delete(key);
    }),
    get size() {
      return Array.from(mockMmkvStorage.entries()).reduce((acc, [key, value]) => {
        return acc + key.length + String(value).length;
      }, 0);
    },
    contains: jest.fn((key) => {
      return mockMmkvStorage.has(key);
    }),
    getAllKeys: jest.fn(() => {
      return Array.from(mockMmkvStorage.keys());
    }),
    removeAll: jest.fn(() => {
      mockMmkvStorage.clear();
    }),
    getSizeInBytes: jest.fn(() => {
      return Array.from(mockMmkvStorage.entries()).reduce((acc, [key, value]) => {
        return acc + key.length + String(value).length;
      }, 0);
    }),
  });

  // Create a single global MMKV instance that will be used by all tests
  const globalMMKVInstance = createMMKVMock();

  // Support both MMKV() constructor and direct module usage
  const MMKVConstructor = jest.fn(() => globalMMKVInstance);

  const mockModule = {
    MMKV: MMKVConstructor,
    createMMKV: jest.fn(() => globalMMKVInstance),
  };

  // Store instance globally for reset access
  global.__mmkvGlobalInstance = globalMMKVInstance;

  // Default export
  Object.defineProperty(mockModule, 'default', {
    value: mockModule,
    enumerable: false,
  });
  return mockModule;
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// Export helper to reset mock MMKV storage for tests
global.__resetMmkvMock = () => {
  mockMmkvStorage.clear();
  // Clear all mock call history
  if (global.__mmkvGlobalInstance) {
    global.__mmkvGlobalInstance.set.mockClear();
    global.__mmkvGlobalInstance.get.mockClear();
    global.__mmkvGlobalInstance.getString.mockClear();
    global.__mmkvGlobalInstance.getNumber.mockClear();
    global.__mmkvGlobalInstance.getBoolean.mockClear();
    global.__mmkvGlobalInstance.delete.mockClear();
    global.__mmkvGlobalInstance.contains.mockClear();
    global.__mmkvGlobalInstance.getAllKeys.mockClear();
    global.__mmkvGlobalInstance.removeAll.mockClear();
    global.__mmkvGlobalInstance.getSizeInBytes.mockClear();
  }
};

// ============================================================================
// @react-native-community/netinfo Mock
// ============================================================================

jest.mock('@react-native-community/netinfo', () => {
  const mockFetch = jest.fn().mockResolvedValue({
    isConnected: true,
    isInternetReachable: true,
    type: 'wifi',
    details: {
      isConnectionExpensive: false,
      ssid: 'TestNetwork',
    },
  });

  const mockModule = {
    fetch: mockFetch,
    // Real @react-native-community/netinfo addEventListener returns an
    // unsubscribe FUNCTION — mirror the API contract so effects that
    // `return unsubscribe` clean up properly (returning `{ remove }`
    // previously made React fail with "destroy is not a function" on unmount).
    addEventListener: jest.fn().mockReturnValue(jest.fn()),
    useNetInfo: jest.fn().mockReturnValue({
      isConnected: true,
      isInternetReachable: true,
      type: 'wifi',
    }),
  };

  return {
    NetInfoStateType: {
      unknown: 'unknown',
      none: 'none',
      cellular: 'cellular',
      wifi: 'wifi',
      bluetooth: 'bluetooth',
      ethernet: 'ethernet',
      wimax: 'wimax',
      vpn: 'vpn',
      other: 'other',
    },
    NetInfoCellularGeneration: {
      '2g': '2g',
      '3g': '3g',
      '4g': '4g',
      '5g': '5g',
    },
    default: mockModule,
    ...mockModule,
  };
});

// ============================================================================
// expo-media-library Mock
// ============================================================================

jest.mock('expo-media-library', () => ({
  requestPermissionsAsync: jest.fn().mockResolvedValue({
    status: 'granted',
    canAskAgain: true,
    granted: true,
    expires: 'never',
  }),
  saveToLibraryAsync: jest.fn().mockResolvedValue(undefined),
  createAssetAsync: jest.fn().mockResolvedValue({ uri: 'file:///mock/asset.jpg' }),
}));

// ============================================================================
// Alert Mock (React Native)
// ============================================================================

jest.mock('react-native/Libraries/Alert/Alert', () => {
  // Reuse the lazily-created singleton so react-native's Alert export and
  // direct subpath consumers share the same spyable object.
  const mockAlert = mockAlertSingleton();

  return {
    __esModule: true,
    // RN 0.83's index getter reads `.default`; keep the named export too for
    // direct subpath consumers. Both point at the same spyable jest.fn().
    default: mockAlert,
    alert: mockAlert.alert,
  };
});

// ============================================================================
// expo-image-manipulator Mock
// ============================================================================

jest.mock('expo-image-manipulator', () => ({
  manipulateAsync: jest.fn().mockResolvedValue({
    uri: 'file:///mock/manipulated.jpg',
    width: 1920,
    height: 1080,
  }),
  ImageManipulator: {
    SaveFormat: {
      JPEG: 'jpeg',
      PNG: 'png',
    },
  },
}), { virtual: true });

// ============================================================================
// expo-file-system/legacy Mock
// ============================================================================

jest.mock('expo-file-system/legacy', () => {
  const mockFileSystem = {
    documentDirectory: '/mock/documents/',
    cacheDirectory: '/mock/cache/',
    getInfoAsync: jest.fn().mockResolvedValue({
      exists: true,
      isDirectory: false,
      uri: 'file:///mock/file.txt',
      size: 1024,
    }),
    readAsStringAsync: jest.fn().mockResolvedValue('mock file content'),
    writeAsStringAsync: jest.fn().mockResolvedValue(undefined),
    deleteAsync: jest.fn().mockResolvedValue(undefined),
    makeDirectoryAsync: jest.fn().mockResolvedValue(undefined),
  };

  // Named, default, and `FileSystem` consumers all share the same mock
  // instances so patches on one export are observed by the others.
  return {
    __esModule: true,
    ...mockFileSystem,
    FileSystem: mockFileSystem,
    default: mockFileSystem,
  };
}, { virtual: true });

// ============================================================================
// expo-web-browser Mock
// ============================================================================

jest.mock('expo-web-browser', () => ({
  maybeCompleteAuthSession: jest.fn(),
  openBrowserAsync: jest.fn().mockResolvedValue(undefined),
  WebBrowser: {
    dismissBrowser: jest.fn().mockResolvedValue(undefined),
    openAuthSessionAsync: jest.fn().mockResolvedValue({
      type: 'success',
      url: 'http://localhost:8000/auth/callback',
    }),
  },
}), { virtual: true });

// ============================================================================
// expo-font Mock
// ============================================================================

jest.mock('expo-font', () => ({
  Font: {
    isLoaded: jest.fn((fontFamily: any) => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
    getLoadedFonts: jest.fn(() => []),
  },
  ExpoFontLoader: {
    getLoadedFonts: jest.fn(() => []),
  },
}), { virtual: true });

// ============================================================================
// @expo/vector-icons Mock
// ============================================================================

jest.mock('@expo/vector-icons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const createIconSet = () => {
    const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
      return React.createElement(View, {
        ...props,
        ref,
        testID: `icon-${name}`,
        style: { width: size, height: size, color },
      });
    });
    Icon.Font = {
      isLoaded: jest.fn(() => true),
      loadAsync: jest.fn().mockResolvedValue(undefined),
    };
    return Icon;
  };

  const Ionicons = createIconSet();
  const MaterialIcons = createIconSet();
  const FontAwesome = createIconSet();

  return {
    __esModule: true,
    Ionicons,
    MaterialIcons,
    FontAwesome,
    default: Ionicons,
  };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// react-native-paper's MaterialCommunityIcon requires the subpath
// '@expo/vector-icons/MaterialCommunityIcons' directly — mock it too.
jest.mock('@expo/vector-icons/MaterialCommunityIcons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, MaterialCommunityIcons: Icon };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// jest-expo maps react-native-vector-icons/* to @expo/vector-icons/* — the
// Ionicons subpath is imported by several components (SyncProgressModal, etc.).
jest.mock('@expo/vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// ============================================================================
// expo-haptics Mock
// ============================================================================

jest.mock('expo-haptics', () => ({
  ImpactFeedbackStyle: {
    Light: 0,
    Medium: 1,
    Heavy: 2,
    Rigid: 3,
    Soft: 4,
  },
  NotificationFeedbackType: {
    Success: 0,
    Warning: 1,
    Error: 2,
  },
  SelectionFeedbackType: {
    Change: 0,
  },
  impactAsync: jest.fn().mockResolvedValue(undefined),
  notificationAsync: jest.fn().mockResolvedValue(undefined),
  selectionAsync: jest.fn().mockResolvedValue(undefined),
}), { virtual: true });

// ============================================================================
// react-native-svg Mock (for Victory charts in AnalyticsDashboardScreen)
// ============================================================================

jest.mock('react-native-svg', () => ({
  Svg: 'Svg',
  Circle: 'Circle',
  Ellipse: 'Ellipse',
  G: 'G',
  Text: 'Text',
  TSpan: 'TSpan',
  Path: 'Path',
  Line: 'Line',
  Rect: 'Rect',
  Use: 'Use',
  Image: 'Image',
  Symbol: 'Symbol',
  Defs: 'Defs',
  LinearGradient: 'LinearGradient',
  RadialGradient: 'RadialGradient',
  Stop: 'Stop',
  ClipPath: 'ClipPath',
  Pattern: 'Pattern',
  Mask: 'Mask',
}), { virtual: true });

// ============================================================================
// victory-native Mock (charts render through react-native-svg; light View
// stand-ins keep Victory's shared-event machinery from crashing in Jest)
// ============================================================================

jest.mock('victory-native', () => {
  const React = require('react');
  const { View } = require('react-native');

  const MockVictory = (props) => React.createElement(View, { ...props, pointerEvents: 'none' });

  return {
    VictoryChart: MockVictory,
    VictoryLine: MockVictory,
    VictoryArea: MockVictory,
    VictoryAxis: MockVictory,
    VictoryLegend: MockVictory,
    VictoryTooltip: MockVictory,
    VictoryVoronoiContainer: MockVictory,
    VictoryScatter: MockVictory,
    VictoryBar: MockVictory,
    VictoryPie: MockVictory,
    VictoryLabel: MockVictory,
    VictoryTheme: {
      material: {},
      grayscale: {},
    },
    default: {},
  };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// ============================================================================
// expo-sharing Mock
// ============================================================================

jest.mock('expo-sharing', () => ({
  shareAsync: jest.fn().mockResolvedValue(undefined),
  isAvailableAsync: jest.fn().mockResolvedValue(true),
  Sharing: {
    shareAsync: jest.fn().mockResolvedValue(undefined),
    isAvailableAsync: jest.fn().mockResolvedValue(true),
  },
}), { virtual: true });

// ============================================================================
// react-native-safe-area-context Mock
// ============================================================================

jest.mock('react-native-safe-area-context', () => {
  const React = require('react');
  const { View } = require('react-native');

  const defaultMetrics = {
    insets: { top: 0, right: 0, bottom: 0, left: 0 },
    frame: { x: 0, y: 0, width: 320, height: 640 },
  };

  // react-navigation (bottom-tabs, elements) consumes these contexts directly
  // via SafeAreaInsetsContext.Consumer / useContext — they must be defined,
  // otherwise rendering throws "Cannot read properties of undefined (reading
  // 'Consumer' / '_context')".
  const SafeAreaInsetsContext = React.createContext(defaultMetrics.insets);
  const SafeAreaFrameContext = React.createContext(defaultMetrics.frame);

  const SafeAreaProvider = ({ children, initialMetrics }) => {
    const metrics = initialMetrics || defaultMetrics;

    return React.createElement(
      SafeAreaInsetsContext.Provider,
      { value: metrics.insets },
      React.createElement(
        SafeAreaFrameContext.Provider,
        { value: metrics.frame },
        children
      )
    );
  };

  const SafeAreaView = ({ children, style, edges }) => {
    return React.createElement(View, { style }, children);
  };

  const useSafeAreaInsets = () => {
    return React.useContext(SafeAreaInsetsContext);
  };

  const useSafeAreaFrame = () => {
    return React.useContext(SafeAreaFrameContext);
  };

  return {
    SafeAreaProvider,
    SafeAreaView,
    SafeAreaContext: SafeAreaInsetsContext,
    SafeAreaInsetsContext,
    SafeAreaFrameContext,
    initialWindowMetrics: defaultMetrics,
    initialMetrics: defaultMetrics,
    useSafeAreaInsets,
    useSafeAreaFrame,
    default: SafeAreaProvider,
  };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// ============================================================================
// Mock Timers for Async Tests
// ============================================================================

beforeEach(() => {
  // Use fake timers for all tests to prevent flaky async behavior
  jest.useFakeTimers();

  // Reset Alert mock before each test
  jest.requireMock('react-native/Libraries/Alert/Alert').alert.mockClear();
});

afterEach(() => {
  // Restore real timers after each test
  jest.useRealTimers();
  jest.clearAllMocks();

  // Reset MMKV mock storage
  if (global.__resetMmkvMock) {
    global.__resetMmkvMock();
  }

  // Reset AsyncStorage mock storage
  if (global.__resetAsyncStorageMock) {
    global.__resetAsyncStorageMock();
  }

  // Reset SecureStore mock storage (secureGet migrations can write into it)
  if (global.__resetSecureStoreMock) {
    global.__resetSecureStoreMock();
  }
});

// ============================================================================
// Mock WebSocket (for service layer tests)
// ============================================================================

global.MockWebSocket = class MockWebSocket {
  static url: string;
  static protocols: string | string[];
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  onopen: ((event: any) => void) | null = null;
  onmessage: ((event: any) => void) | null = null;
  onerror: ((event: any) => void) | null = null;
  onclose: ((event: any) => void) | null = null;

  readyState = MockWebSocket.OPEN;
  url: string;

  constructor(url: string, protocols?: string | string[]) {
    this.url = url;
    MockWebSocket.url = url;
    MockWebSocket.protocols = protocols || [];

    // Simulate connection in next tick
    setTimeout(() => {
      this.readyState = MockWebSocket.OPEN;
      if (this.onopen) {
        this.onopen({ type: 'open' });
      }
    }, 0);
  }

  send(data: string) {
    // Simulate message handling
    setTimeout(() => {
      if (this.onmessage) {
        this.onmessage({
          type: 'message',
          data: JSON.stringify({ type: 'pong', data: JSON.parse(data) }),
        });
      }
    }, 0);
  }

  close(code?: number, reason?: string) {
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) {
      this.onclose({
        type: 'close',
        code: code || 1000,
        reason: reason || '',
        wasClean: true,
      });
    }
  }

  addEventListener(type: string, listener: (event: any) => void) {
    if (type === 'open') this.onopen = listener;
    if (type === 'message') this.onmessage = listener;
    if (type === 'error') this.onerror = listener;
    if (type === 'close') this.onclose = listener;
  }

  removeEventListener(type: string, listener: (event: any) => void) {
    if (type === 'open' && this.onopen === listener) this.onopen = null;
    if (type === 'message' && this.onmessage === listener) this.onmessage = null;
    if (type === 'error' && this.onerror === listener) this.onerror = null;
    if (type === 'close' && this.onclose === listener) this.onclose = null;
  }
};

// ============================================================================
// AppState Mock
// ============================================================================

/** Registry of AppState listeners for test utilities */
global.appStateListeners = [];

jest.mock('react-native/Libraries/AppState/AppState', () => {
  const listeners = [];
  global.appStateListeners = listeners;

  return {
    currentState: 'active',
    addEventListener: jest.fn((type, callback) => {
      if (type === 'change') {
        listeners.push(callback);
      }
      return {
        remove: jest.fn(() => {
          const index = listeners.indexOf(callback);
          if (index > -1) {
            listeners.splice(index, 1);
          }
        }),
      };
    }),
  };
}, { virtual: true });

// Components also import react-native-vector-icons/Ionicons directly
// (jest-expo maps it to @expo/vector-icons/Ionicons, but the registry check
// happens before mapping when the real module exists at the mapped path).
jest.mock('react-native-vector-icons/Ionicons', () => {
  const React = require('react');
  const { View } = require('react-native');

  const Icon = React.forwardRef(({ name, size, color, ...props }: any, ref: any) => {
    return React.createElement(View, {
      ...props,
      ref,
      testID: `icon-${name}`,
      style: { width: size, height: size, color },
    });
  });
  Icon.Font = {
    isLoaded: jest.fn(() => true),
    loadAsync: jest.fn().mockResolvedValue(undefined),
  };

  return { __esModule: true, default: Icon, Ionicons: Icon };
}, { virtual: true });

// ============================================================================
// expo-linking Mock
// ============================================================================

jest.mock('expo-linking', () => ({
  parse: jest.fn((url) => {
    try {
      // Parse scheme://authority/path?query#fragment without relying on
      // WHATWG URL, which would swallow the first path segment of custom
      // schemes (atom://auth/login would treat "auth" as the hostname).
      const withoutFragment = url.split('#')[0];
      const schemeMatch = withoutFragment.match(/^([a-zA-Z][a-zA-Z0-9+.-]*):\/\//);

      let pathWithQuery = withoutFragment;
      let scheme = null;
      let hostname = null;
      if (schemeMatch) {
        scheme = schemeMatch[1];
        // Everything after scheme:// is path + query (custom schemes have no
        // meaningful authority for the app's deep link routes).
        pathWithQuery = withoutFragment.slice(schemeMatch[0].length);
        // Standard web schemes DO carry a meaningful authority — real
        // expo-linking parses https://atom.ai/workflow/x as hostname
        // 'atom.ai' with path '/workflow/x', so mirror that here.
        if (scheme === 'http' || scheme === 'https') {
          const [authority, ...rest] = pathWithQuery.split('/');
          hostname = authority || null;
          pathWithQuery = rest.join('/');
        }
      }

      const [path, queryString = ''] = pathWithQuery.split('?');
      const queryParams = {};
      new URLSearchParams(queryString).forEach((value, key) => {
        queryParams[key] = value;
      });

      return {
        path: path || null,
        hostname,
        scheme,
        queryParams,
        pathSegments: (path || '').split('/').filter(Boolean),
      };
    } catch (error) {
      // Handle malformed URLs gracefully
      return {
        path: url,
        hostname: null,
        scheme: null,
        queryParams: {},
        pathSegments: [],
      };
    }
  }),
  createURL: jest.fn((path) => `atom://${path}`),
  openURL: jest.fn().mockResolvedValue(undefined),
  canOpenURL: jest.fn().mockResolvedValue(true),
  getInitialURL: jest.fn().mockResolvedValue(null),
  addEventListener: jest.fn(() => jest.fn()),
  removeEventListener: jest.fn(),
}), { virtual: true });
