/**
 * React Native App Configuration for Production
 *
 * Handles code splitting, performance optimizations, and platform-specific configs.
 */

const packageName = require('./package.json').name;

const DEFAULT_API_BASE_URL = 'https://api.atom-platform.com';
const DEFAULT_WEBSOCKET_URL = 'wss://api.atom-platform.com';

const apiBaseURL = process.env.API_BASE_URL || DEFAULT_API_BASE_URL;
const websocketURL = process.env.WEBSOCKET_URL || DEFAULT_WEBSOCKET_URL;
const environment = process.env.ENVIRONMENT || 'production';

export default {
  name: packageName,
  displayName: 'Atom AI',

  // Production optimizations
  production: {
    // Enable Hermes for improved performance
    hermes: true,

    // Code splitting
    splitChunks: true,

    // Minify code
    minify: true,

    // Remove console statements
    removeConsole: true,

    // Enable inline requires
    inlineRequires: true,
  },

  // Platform-specific configs
  ios: {
    bundleIdentifier: 'com.atomplatform.ai',
    version: '1.0.0',
    buildNumber: '1',
    supportsTablet: true,
  },

  android: {
    package: 'com.atomplatform.ai',
    versionCode: 1,
    versionName: '1.0.0',
    permissions: [
      'CAMERA',
      'ACCESS_FINE_LOCATION',
      'ACCESS_COARSE_LOCATION',
      'ACCESS_BACKGROUND_LOCATION',
      'RECORD_AUDIO',
      'INTERNET',
      'ACCESS_NETWORK_STATE',
      'POST_NOTIFICATIONS'
    ]
  },

  // Deep linking
  scheme: ['atom'],

  // Deep linking configuration for React Navigation
  linking: {
    prefixes: ['atom://', 'https://atom.ai'],
    config: {
      // Auth screens
      screens: {
        Login: 'auth/login',
        Register: 'auth/register',
        ForgotPassword: 'auth/reset',
        BiometricAuth: 'auth/biometric',

        // Main app screens
        Main: {
          screens: {
            WorkflowsTab: {
              screens: {
                WorkflowsList: 'workflows',
                WorkflowDetail: 'workflow/:workflowId',
                WorkflowTrigger: 'workflow/:workflowId/trigger',
                ExecutionProgress: 'execution/:executionId',
                WorkflowLogs: 'execution/:executionId/logs',
              },
            },
            AnalyticsTab: 'analytics',
            AgentsTab: {
              screens: {
                AgentList: 'agents',
                AgentChat: 'agent/:agentId',
              },
            },
            ChatTab: {
              screens: {
                ChatTab: 'chat',
                AgentChat: 'chat/:conversationId',
              },
            },
            SettingsTab: 'settings',
          },
        },

        // Specific resource deep links
        Canvas: 'canvas/:canvasId',
        Workflow: 'workflow/:workflowId',
        Agent: 'agent/:agentId',
      },
    },
  },

  // Expo runtime configuration. These values are exposed to the app as
  // Constants.expoConfig.extra, which is what the shared backend origin
  // resolver reads. Keep the existing camelCase keys for compatibility and
  // mirror the env names so API_BASE_URL/WEBSOCKET_URL overrides land here.
  extra: {
    eas: {
      projectId: 'your-project-id-here',
    },
    apiBaseURL,
    apiUrl: apiBaseURL,
    websocketURL,
    socketUrl: websocketURL,
    environment,
    API_BASE_URL: apiBaseURL,
    WEBSOCKET_URL: websocketURL,
    // Let the resolver distinguish a real override from the production
    // placeholder when the app is running in development.
    apiBaseURLExplicit: Boolean(process.env.API_BASE_URL),
    websocketURLExplicit: Boolean(process.env.WEBSOCKET_URL),
  },

  // Environment variables
  env: {
    API_BASE_URL: apiBaseURL,
    WEBSOCKET_URL: websocketURL,
    ENVIRONMENT: environment,
    SENTRY_DSN: process.env.SENTRY_DSN,
    ANALYTICS_KEY: process.env.ANALYTICS_KEY,
  },

  // Performance optimizations
  performance: {
    // Lazy load heavy components
    lazyImports: {
      '@react-navigation/native-stack': 'react-native-screens',
      '@react-navigation/bottom-tabs': 'react-native-tab-view',
    },
  },

  // Asset handling
  assets: ['./src/assets/'],
};
