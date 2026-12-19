/**
 * Dynamic Expo app configuration.
 *
 * Expo reads app.json and passes the resulting static config to this function.
 * Build on top of that config so the app identity, plugins, and platform
 * settings are preserved while removing references that are not valid on a
 * clean checkout.
 */

const DEFAULT_API_BASE_URL = 'https://api.atom-platform.com';
const DEFAULT_WEBSOCKET_URL = 'wss://api.atom-platform.com';
const DEFAULT_ENVIRONMENT = 'production';
const ICON_PATH = './assets/icon.png';
const SPLASH_BACKGROUND_COLOR = '#ffffff';
const PLACEHOLDER_PROJECT_ID = 'your-project-id-here';
const EXCLUDED_PLUGINS = new Set(['expo-splash-screen']);

function isConfiguredValue(value) {
  return (
    typeof value === 'string' &&
    value.trim().length > 0 &&
    !value.includes(PLACEHOLDER_PROJECT_ID)
  );
}

function getPluginName(plugin) {
  return Array.isArray(plugin) ? plugin[0] : plugin;
}

export default function appConfig({ config = {} } = {}) {
  const {
    icon: _suppliedIcon,
    splash: suppliedSplash = {},
    ios: suppliedIos = {},
    android: suppliedAndroid = {},
    web: suppliedWeb = {},
    plugins: suppliedPlugins = [],
    extra: suppliedExtra = {},
    updates: suppliedUpdates = {},
    scheme: suppliedScheme,
    ...remainingConfig
  } = config;

  const apiBaseURL = process.env.API_BASE_URL || DEFAULT_API_BASE_URL;
  const websocketURL = process.env.WEBSOCKET_URL || DEFAULT_WEBSOCKET_URL;
  const environment = process.env.ENVIRONMENT || DEFAULT_ENVIRONMENT;

  const projectId = [
    process.env.EAS_PROJECT_ID,
    process.env.EXPO_PROJECT_ID,
    suppliedExtra && suppliedExtra.eas && suppliedExtra.eas.projectId,
  ].find(isConfiguredValue);

  const configuredUpdateUrl = [
    process.env.EAS_UPDATE_URL,
    process.env.EXPO_UPDATE_URL,
    process.env.EXPO_UPDATES_URL,
    suppliedUpdates && suppliedUpdates.url,
  ].find(isConfiguredValue);
  const updateUrl =
    configuredUpdateUrl ||
    (projectId ? `https://u.expo.dev/${projectId}` : undefined);

  const {
    adaptiveIcon: _adaptiveIcon,
    googleServicesFile: _googleServicesFile,
    ...android
  } = suppliedAndroid;

  const { favicon: _favicon, ...webRest } = suppliedWeb;
  const web = Object.keys(webRest).length > 0 ? webRest : undefined;

  const { entitlements: suppliedEntitlements, ...iosRest } = suppliedIos;
  const iosBundleIdentifier = [
    process.env.ATOM_IOS_BUNDLE_IDENTIFIER,
    suppliedIos.bundleIdentifier,
  ].find((value) => typeof value === 'string' && value.trim().length > 0);
  const remainingEntitlements =
    suppliedEntitlements && typeof suppliedEntitlements === 'object'
      ? Object.fromEntries(
          Object.entries(suppliedEntitlements).filter(
            ([key]) => key !== 'com.apple.developer.associated-domains'
          )
        )
      : undefined;
  const ios = {
    ...iosRest,
    ...(iosBundleIdentifier ? { bundleIdentifier: iosBundleIdentifier } : {}),
    ...(remainingEntitlements && Object.keys(remainingEntitlements).length > 0
      ? { entitlements: remainingEntitlements }
      : {}),
  };

  const plugins = (Array.isArray(suppliedPlugins) ? suppliedPlugins : []).filter(
    (plugin) => !EXCLUDED_PLUGINS.has(getPluginName(plugin))
  );

  const suppliedEas =
    suppliedExtra && suppliedExtra.eas && typeof suppliedExtra.eas === 'object'
      ? { ...suppliedExtra.eas }
      : {};
  if (projectId) {
    suppliedEas.projectId = projectId;
  } else {
    delete suppliedEas.projectId;
  }
  const { eas: _suppliedEas, ...extraRest } = suppliedExtra || {};
  const extra = {
    ...extraRest,
    ...(Object.keys(suppliedEas).length > 0 ? { eas: suppliedEas } : {}),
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
  };

  const splash = {
    ...(suppliedSplash && typeof suppliedSplash === 'object'
      ? suppliedSplash
      : {}),
    image: ICON_PATH,
    resizeMode:
      (suppliedSplash && suppliedSplash.resizeMode) || 'contain',
    backgroundColor:
      (suppliedSplash && suppliedSplash.backgroundColor) ||
      SPLASH_BACKGROUND_COLOR,
  };

  return {
    ...remainingConfig,
    icon: ICON_PATH,
    splash,
    scheme: suppliedScheme || 'atom',
    ios,
    android,
    ...(web ? { web } : {}),
    plugins,
    extra,
    // Mirror the values for existing consumers of the top-level env block.
    env: {
      API_BASE_URL: apiBaseURL,
      WEBSOCKET_URL: websocketURL,
      ENVIRONMENT: environment,
      SENTRY_DSN: process.env.SENTRY_DSN,
      ANALYTICS_KEY: process.env.ANALYTICS_KEY,
    },
    ...(updateUrl
      ? {
          updates: {
            ...(suppliedUpdates && typeof suppliedUpdates === 'object'
              ? suppliedUpdates
              : {}),
            url: updateUrl,
          },
        }
      : {}),
  };
}
