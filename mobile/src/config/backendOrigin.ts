/**
 * Shared backend origin resolver.
 *
 * This is the single place that decides where the mobile app talks to the
 * backend. REST clients and Socket.IO clients both read from it so an
 * API_BASE_URL / WEBSOCKET_URL override cannot drift between transports.
 *
 * Resolution rules:
 * - An explicit configured API URL always wins.
 * - In development, the production placeholder is treated as "not set" so
 *   the platform-appropriate local backend is used:
 *     iOS simulator     -> http://localhost:8000
 *     Android emulator  -> http://10.0.2.2:8000 (official Android alias)
 * - In production, the configured production URL is preserved.
 * - WebSocket origin is derived from the API origin (http -> ws,
 *   https -> wss) unless an explicit non-placeholder WebSocket URL is given.
 */

import Constants from 'expo-constants';
import { Platform } from 'react-native';

export const DEFAULT_IOS_SIMULATOR_API_ORIGIN = 'http://localhost:8000';
export const DEFAULT_ANDROID_EMULATOR_API_ORIGIN = 'http://10.0.2.2:8000';
export const DEFAULT_PRODUCTION_API_ORIGIN = 'https://api.atom-platform.com';
export const DEFAULT_PRODUCTION_SOCKET_ORIGIN = 'wss://api.atom-platform.com';

export interface BackendOriginConfig {
  // Uppercase aliases let .env overrides survive under Constants.expoConfig.extra.
  API_BASE_URL?: string;
  WEBSOCKET_URL?: string;

  // Existing camelCase keys used by the app config / clients.
  apiBaseURL?: string;
  apiUrl?: string;
  websocketURL?: string;
  socketUrl?: string;

  // Set by app.config.js when the corresponding .env value was present, so
  // an explicit override is honoured even if it matches a production default.
  apiBaseURLExplicit?: boolean;
  websocketURLExplicit?: boolean;

  environment?: string;
}

export interface BackendOriginOptions {
  extra?: BackendOriginConfig | null;
  platform?: string;
  isDev?: boolean;
  productionApiOrigin?: string;
}

export interface BackendOrigins {
  apiOrigin: string;
  socketOrigin: string;
}

function firstConfigured(
  ...values: Array<string | undefined | null>
): string | undefined {
  for (const value of values) {
    if (typeof value === 'string' && value.trim().length > 0) {
      return value.trim();
    }
  }
  return undefined;
}

export function normalizeOrigin(value: string): string {
  return value.trim().replace(/\/+$/, '');
}

export function toSocketOrigin(apiOrigin: string): string {
  const normalized = normalizeOrigin(apiOrigin);

  if (/^https:\/\//i.test(normalized)) {
    return normalized.replace(/^https:/i, 'wss:');
  }
  if (/^http:\/\//i.test(normalized)) {
    return normalized.replace(/^http:/i, 'ws:');
  }
  return normalized;
}

function isProductionApiDefault(
  value: string,
  productionApiOrigin: string
): boolean {
  return (
    normalizeOrigin(value).toLowerCase() ===
    normalizeOrigin(productionApiOrigin).toLowerCase()
  );
}

function isProductionSocketDefault(value: string): boolean {
  return (
    normalizeOrigin(value).toLowerCase() ===
    normalizeOrigin(DEFAULT_PRODUCTION_SOCKET_ORIGIN).toLowerCase()
  );
}

export function resolveBackendOrigins(
  options: BackendOriginOptions = {}
): BackendOrigins {
  const extra =
    options.extra !== undefined
      ? options.extra
      : (Constants.expoConfig?.extra as BackendOriginConfig | undefined);
  const platform = options.platform ?? Platform.OS;
  const isDev =
    options.isDev ?? (typeof __DEV__ !== 'undefined' ? __DEV__ : false);
  const productionApiOrigin = options.productionApiOrigin
    ? normalizeOrigin(options.productionApiOrigin)
    : DEFAULT_PRODUCTION_API_ORIGIN;

  // Prefer the env-style keys so an explicit API_BASE_URL always wins.
  const configuredApi = firstConfigured(
    extra?.API_BASE_URL,
    extra?.apiBaseURL,
    extra?.apiUrl
  );
  const configuredApiIsProductionDefault = configuredApi
    ? isProductionApiDefault(configuredApi, productionApiOrigin)
    : false;
  const apiIsExplicit = extra?.apiBaseURLExplicit === true;

  let apiOrigin: string;
  if (
    configuredApi &&
    (!isDev || apiIsExplicit || !configuredApiIsProductionDefault)
  ) {
    apiOrigin = normalizeOrigin(configuredApi);
  } else if (isDev) {
    apiOrigin =
      platform === 'android'
        ? DEFAULT_ANDROID_EMULATOR_API_ORIGIN
        : DEFAULT_IOS_SIMULATOR_API_ORIGIN;
  } else {
    apiOrigin = configuredApi
      ? normalizeOrigin(configuredApi)
      : productionApiOrigin;
  }

  const configuredSocket = firstConfigured(
    extra?.WEBSOCKET_URL,
    extra?.websocketURL,
    extra?.socketUrl
  );

  // The production socket placeholder is not an explicit override. Ignoring
  // it lets the socket follow the API in both development and production.
  const socketIsExplicit =
    extra?.websocketURLExplicit === true ||
    (configuredSocket !== undefined &&
      !isProductionSocketDefault(configuredSocket));
  const socketOrigin =
    configuredSocket && socketIsExplicit
      ? normalizeOrigin(configuredSocket)
      : toSocketOrigin(apiOrigin);

  return { apiOrigin, socketOrigin };
}

export function getBackendOrigins(): BackendOrigins {
  return resolveBackendOrigins();
}

export function getApiOrigin(): string {
  return getBackendOrigins().apiOrigin;
}

export function getSocketOrigin(): string {
  return getBackendOrigins().socketOrigin;
}

const backendOrigin = {
  getApiOrigin,
  getSocketOrigin,
  resolveBackendOrigins,
};

export default backendOrigin;
