/**
 * useMemorySearch Branch Coverage Tests (wave 119)
 *
 * Covers the communications search contract:
 * - only a valid `{ success: true, results: [...] }` reply succeeds; a valid
 *   empty results array is the only path to the empty state
 * - non-ok HTTP responses and malformed 2xx replies set an independent error
 *   state and clear stale results
 * - stale-response guard: out-of-order fetch must not overwrite newer results
 *   (requestIdRef token, BUG-040), including the finally-block isSearching
 *   guard
 * - clearSearch invalidates in-flight requests and resets state
 */

import { renderHook, act } from '@testing-library/react';

import { useMemorySearch } from '../useMemorySearch';

jest.mock('sonner', () => ({
  toast: {
    error: jest.fn(),
  },
}));

describe('useMemorySearch - Branch Coverage', () => {
  let mockFetch: jest.Mock;

  beforeEach(() => {
    mockFetch = global.fetch = jest.fn();
    jest.clearAllMocks();
  });

  test('uses the communications search endpoint with query, tag, app_id and limit', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ success: true, results: [] }),
    });

    const { result } = renderHook(() =>
      useMemorySearch({ tag: 'finance', appId: 'app-123', limit: 30 })
    );

    await act(async () => {
      await result.current.searchMemory('test query');
    });

    expect(mockFetch).toHaveBeenCalledWith(
      '/api/memory/communications/search?query=test%20query&limit=30&tag=finance&app_id=app-123'
    );
  });

  test('valid successful empty reply produces empty results without an error', async () => {
    const { toast } = require('sonner');
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ success: true, results: [] }),
    });

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('test');
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);
    expect(toast.error).not.toHaveBeenCalled();
  });

  test('success without a results array is an error, not an empty state', async () => {
    const { toast } = require('sonner');
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ success: true }),
    });

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('test');
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBe('Failed to search historical data');
    expect(result.current.isSearching).toBe(false);
    expect(toast.error).toHaveBeenCalledWith('Failed to search historical data');
  });

  test('success:false clears stale results and sets an error', async () => {
    mockFetch
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'stale-result' }],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ success: false, results: [{ id: 'x' }] }),
      });

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('first');
    });
    expect(result.current.results).toEqual([{ id: 'stale-result' }]);

    await act(async () => {
      await result.current.searchMemory('test');
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBe('Failed to search historical data');
  });

  test('shows "failed" toast and error state on non-ok HTTP response', async () => {
    const { toast } = require('sonner');
    mockFetch
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'stale-result' }],
        }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => ({}),
      });

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('first');
    });
    expect(result.current.results).toEqual([{ id: 'stale-result' }]);

    await act(async () => {
      await result.current.searchMemory('test');
    });

    expect(toast.error).toHaveBeenCalledWith('Failed to search historical data');
    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBe('Failed to search historical data');
    expect(result.current.isSearching).toBe(false);
  });

  test('out-of-order stale response does not overwrite newer results', async () => {
    let resolveFirst: (v: any) => void;
    const firstResponse = new Promise<any>(res => {
      resolveFirst = res;
    });

    mockFetch
      .mockReturnValueOnce(firstResponse)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'new-result' }],
        }),
      });

    const { result } = renderHook(() => useMemorySearch());

    let firstSearch: Promise<void>;
    await act(async () => {
      firstSearch = result.current.searchMemory('stale');
      await result.current.searchMemory('fresh');
    });

    expect(result.current.results).toEqual([{ id: 'new-result' }]);

    // Now the stale (first) request resolves — must be discarded
    await act(async () => {
      resolveFirst!({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'stale-result' }],
        }),
      });
      await firstSearch;
    });

    expect(result.current.results).toEqual([{ id: 'new-result' }]);
    expect(result.current.isSearching).toBe(false);
  });

  test('stale response superseded during json() parse is discarded', async () => {
    let resolveJson: (v: any) => void;
    const jsonPromise = new Promise<any>(res => {
      resolveJson = res;
    });

    mockFetch
      .mockResolvedValueOnce({
        ok: true,
        json: () => jsonPromise,
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'newer-result' }],
        }),
      });

    const { result } = renderHook(() => useMemorySearch());

    let firstSearch: Promise<void>;
    await act(async () => {
      firstSearch = result.current.searchMemory('stale');
      // Yield one macrotask so the stale search passes its post-fetch guard
      // and suspends inside res.json() while the token is still 1.
      await new Promise(res => setTimeout(res, 0));
      await result.current.searchMemory('fresh');
    });

    // json of the stale response settles after the newer search finished
    await act(async () => {
      resolveJson!({
        success: true,
        results: [{ id: 'stale-result' }],
      });
      await firstSearch;
    });

    expect(result.current.results).toEqual([{ id: 'newer-result' }]);
    expect(result.current.isSearching).toBe(false);
  });

  test('stale request failure does not clear newer results, toast, or set error', async () => {
    const { toast } = require('sonner');
    let rejectFirst: (v: any) => void;
    const firstResponse = new Promise<any>((_, rej) => {
      rejectFirst = rej;
    });

    mockFetch
      .mockReturnValueOnce(firstResponse)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'fresh-result' }],
        }),
      });

    const { result } = renderHook(() => useMemorySearch());

    let firstSearch: Promise<void>;
    await act(async () => {
      firstSearch = result.current.searchMemory('stale');
      await result.current.searchMemory('fresh');
    });

    expect(result.current.results).toEqual([{ id: 'fresh-result' }]);

    await act(async () => {
      rejectFirst!(new Error('stale network error'));
      await firstSearch.catch(() => {});
    });

    expect(result.current.results).toEqual([{ id: 'fresh-result' }]);
    expect(result.current.error).toBeNull();
    expect(toast.error).not.toHaveBeenCalledWith(
      'Error searching historical data'
    );
    expect(result.current.isSearching).toBe(false);
  });

  test('isSearching stays true while a newer request is in flight', async () => {
    let resolveSecond: (v: any) => void;
    const secondResponse = new Promise<any>(res => {
      resolveSecond = res;
    });

    mockFetch
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ success: true, results: [{ id: 'first' }] }),
      })
      .mockReturnValueOnce(secondResponse);

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('one');
    });

    let secondSearch: Promise<void>;
    await act(async () => {
      secondSearch = result.current.searchMemory('two');
    });

    // First request settled, second in flight → still searching
    expect(result.current.isSearching).toBe(true);

    await act(async () => {
      resolveSecond!({
        ok: true,
        json: async () => ({ success: true, results: [{ id: 'second' }] }),
      });
      await secondSearch;
    });

    expect(result.current.results).toEqual([{ id: 'second' }]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);
  });

  test('clearSearch invalidates a pending success so it cannot populate results', async () => {
    const { toast } = require('sonner');
    let resolvePending: (v: any) => void;
    const pendingResponse = new Promise<any>(res => {
      resolvePending = res;
    });
    mockFetch.mockReturnValueOnce(pendingResponse);

    const { result } = renderHook(() => useMemorySearch());

    let pendingSearch: Promise<void>;
    await act(async () => {
      pendingSearch = result.current.searchMemory('pending');
    });
    expect(result.current.isSearching).toBe(true);

    act(() => {
      result.current.clearSearch();
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);

    await act(async () => {
      resolvePending!({
        ok: true,
        json: async () => ({
          success: true,
          results: [{ id: 'late-result' }],
        }),
      });
      await pendingSearch;
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);
    expect(toast.error).not.toHaveBeenCalled();
  });

  test('clearSearch invalidates a pending failure so it cannot set an error', async () => {
    const { toast } = require('sonner');
    let rejectPending: (v: any) => void;
    const pendingResponse = new Promise<any>((_, rej) => {
      rejectPending = rej;
    });
    mockFetch.mockReturnValueOnce(pendingResponse);

    const { result } = renderHook(() => useMemorySearch());

    let pendingSearch: Promise<void>;
    await act(async () => {
      pendingSearch = result.current.searchMemory('pending');
    });

    act(() => {
      result.current.clearSearch();
    });

    await act(async () => {
      rejectPending!(new Error('late network error'));
      await pendingSearch;
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);
    expect(toast.error).not.toHaveBeenCalled();
  });

  test('clearSearch resets an existing error state', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Unauthorized' }),
    });

    const { result } = renderHook(() => useMemorySearch());

    await act(async () => {
      await result.current.searchMemory('test');
    });
    expect(result.current.error).toBe('Failed to search historical data');

    act(() => {
      result.current.clearSearch();
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(result.current.isSearching).toBe(false);
  });
});
