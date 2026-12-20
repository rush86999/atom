/**
 * Mobile API Service
 * Handles all HTTP requests to the backend API
 */

import axios, { AxiosInstance, AxiosRequestConfig, AxiosResponse } from 'axios';
// #6 fix: removed dead `import { AsyncStorage } from 'react-native'`
// (RN core dropped AsyncStorage in 0.59). The secureTokenStorage helpers
// use @react-native-async-storage/async-storage internally.
import { secureSet, secureGet, secureDelete } from '../storage/secureTokenStorage';
import { ApiResponse } from '../types/common';
import { getApiOrigin } from '../config/backendOrigin';

// API base URL - resolved once, shared by every REST/socket client.
const API_BASE_URL = getApiOrigin();

/**
 * Extract a safe, readable message from an API error detail.
 * FastAPI validation errors arrive as arrays of typed objects, while other
 * endpoints may return a typed object or a simple string. Never stringify
 * arbitrary objects or include validation `input` values.
 */
function normalizeApiErrorDetail(detail: unknown): string | null {
  if (typeof detail === 'string') {
    return detail.trim() ? detail : null;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((entry) => {
        if (typeof entry === 'string') {
          return entry.trim() ? entry : null;
        }
        if (entry && typeof entry === 'object') {
          const candidate = entry as Record<string, unknown>;
          for (const key of ['msg', 'message']) {
            const value = candidate[key];
            if (typeof value === 'string' && value.trim()) {
              return value;
            }
          }
        }
        return null;
      })
      .filter((message): message is string => message !== null);

    return messages.length > 0 ? messages.join('; ') : null;
  }

  if (detail && typeof detail === 'object') {
    const candidate = detail as Record<string, unknown>;
    for (const key of ['message', 'msg', 'error']) {
      const value = candidate[key];
      if (typeof value === 'string' && value.trim()) {
        return value;
      }
    }
  }

  return null;
}

function getApiErrorMessage(error: any): string {
  const detailMessage = normalizeApiErrorDetail(error?.response?.data?.detail);
  if (detailMessage) {
    return detailMessage;
  }
  return error?.message || 'Request failed';
}

class ApiService {
  private client: AxiosInstance;
  private token: string | null = null;

  constructor() {
    this.client = axios.create({
      baseURL: API_BASE_URL,
      timeout: 30000,
      headers: {
        'Content-Type': 'application/json',
      },
    });

    // Request interceptor to add auth token
    this.client.interceptors.request.use(
      async (config) => {
        // AuthContext writes the canonical token directly to secure storage on
        // native login/refresh and removes it on logout. Read it for every
        // request so ordinary callers do not depend on setToken()/getToken()
        // having run first, and so app restarts pick up the stored session.
        const token = await this.readStoredToken();
        this.token = token;

        const headers: any = config.headers || {};
        const explicitAuthorization =
          headers.Authorization !== undefined ||
          headers.authorization !== undefined ||
          (typeof headers.get === 'function' &&
            (headers.get('Authorization') != null ||
              headers.get('authorization') != null));

        if (!explicitAuthorization && token) {
          headers.Authorization = `Bearer ${token}`;
          config.headers = headers;
          // Remember which token this request actually used. A late 401 must
          // not clear a newer session created by a concurrent refresh.
          (config as any).__authToken = token;
        }

        return config;
      },
      (error) => Promise.reject(error)
    );

    // Response interceptor for error handling
    this.client.interceptors.response.use(
      (response) => response,
      async (error) => {
        if (error.response?.status === 401) {
          const usedToken: string | undefined = (error.config as any)?.__authToken;
          if (usedToken) {
            const currentToken = await this.readStoredToken();
            // Only clear the session if this request used the token that is
            // still current. Requests with no token (e.g. a public endpoint)
            // or with a token from before a refresh must not erase the session.
            if (currentToken === usedToken) {
              // Token expired - clear token and redirect to login
              await this.clearToken();
              // TODO: Navigate to login screen
            } else {
              this.token = currentToken;
            }
          }
        }
        return Promise.reject(error);
      }
    );
  }

  /**
   * Read the canonical token from secure storage.
   */
  private async readStoredToken(): Promise<string | null> {
    try {
      return await secureGet('atom_access_token');
    } catch {
      return null;
    }
  }

  /**
   * Set authentication token
   */
  async setToken(token: string): Promise<void> {
    this.token = token;
    // #6 fix: use the same key AuthContext uses ('atom_access_token'),
    // not 'auth_token' which was never written by anything.
    await secureSet('atom_access_token', token);
  }

  /**
   * Get authentication token
   */
  async getToken(): Promise<string | null> {
    if (!this.token) {
      this.token = await this.readStoredToken();
    }
    return this.token;
  }

  /**
   * Clear authentication token
   */
  async clearToken(): Promise<void> {
    this.token = null;
    // #6 fix: setToken/getToken use 'atom_access_token' — clear the SAME key,
    // plus the legacy 'auth_token' key so old stores are cleaned too.
    await secureDelete('atom_access_token');
    await secureDelete('auth_token');
  }

  /**
   * Generic GET request
   */
  async get<T>(url: string, config?: AxiosRequestConfig): Promise<ApiResponse<T>> {
    try {
      const response: AxiosResponse<T> = await this.client.get(url, config);
      return { success: true, data: response.data };
    } catch (error: any) {
      return {
        success: false,
        error: getApiErrorMessage(error),
      };
    }
  }

  /**
   * Generic POST request
   */
  async post<T>(url: string, data?: any, config?: AxiosRequestConfig): Promise<ApiResponse<T>> {
    try {
      const response: AxiosResponse<T> = await this.client.post(url, data, config);
      return { success: true, data: response.data };
    } catch (error: any) {
      return {
        success: false,
        error: getApiErrorMessage(error),
      };
    }
  }

  /**
   * Generic PUT request
   */
  async put<T>(url: string, data?: any, config?: AxiosRequestConfig): Promise<ApiResponse<T>> {
    try {
      const response: AxiosResponse<T> = await this.client.put(url, data, config);
      return { success: true, data: response.data };
    } catch (error: any) {
      return {
        success: false,
        error: getApiErrorMessage(error),
      };
    }
  }

  /**
   * Generic DELETE request
   */
  async delete<T>(url: string, config?: AxiosRequestConfig): Promise<ApiResponse<T>> {
    try {
      const response: AxiosResponse<T> = await this.client.delete(url, config);
      return { success: true, data: response.data };
    } catch (error: any) {
      return {
        success: false,
        error: getApiErrorMessage(error),
      };
    }
  }
}

// Export singleton instance
export const apiService = new ApiService();
export default apiService;
