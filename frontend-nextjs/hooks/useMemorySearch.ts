import { useState, useCallback, useRef } from 'react';
import { toast } from 'sonner';

export interface MemorySearchResult {
    id: string;
    content: string;
    sender: string;
    timestamp: string;
    app_type: string;
    subject?: string;
    tags?: string[];
    metadata?: any;
}

interface UseMemorySearchOptions {
    tag?: string;
    appId?: string;
    limit?: number;
}

interface MemorySearchResponse {
    success?: boolean;
    results?: MemorySearchResult[];
}

const SEARCH_ENDPOINT = '/api/memory/communications/search';
const HTTP_ERROR_MESSAGE = 'Failed to search historical data';
const NETWORK_ERROR_MESSAGE = 'Error searching historical data';

export function useMemorySearch(options: UseMemorySearchOptions = {}) {
    const [results, setResults] = useState<MemorySearchResult[]>([]);
    const [isSearching, setIsSearching] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const { tag, appId, limit = 20 } = options;

    // Request-token guard: prevents an out-of-order (stale) fetch from
    // overwriting newer results. Each searchMemory call increments the token;
    // only the latest call's results are applied (BUG-040).
    const requestIdRef = useRef(0);

    const resetSearchState = useCallback(() => {
        // Invalidate any in-flight request so its late response cannot
        // repopulate results or surface an error after the reset.
        requestIdRef.current += 1;
        setResults([]);
        setIsSearching(false);
        setError(null);
    }, []);

    const searchMemory = useCallback(async (query: string) => {
        if (!query.trim()) {
            resetSearchState();
            return;
        }

        const myRequestId = ++requestIdRef.current;
        setIsSearching(true);
        setError(null);
        try {
            let url = `${SEARCH_ENDPOINT}?query=${encodeURIComponent(query)}&limit=${limit}`;
            if (tag) url += `&tag=${encodeURIComponent(tag)}`;
            if (appId) url += `&app_id=${encodeURIComponent(appId)}`;

            const res = await fetch(url);
            // Guard: discard this response if a newer search superseded it.
            if (myRequestId !== requestIdRef.current) return;

            if (!res.ok) {
                console.error("Memory search failed");
                toast.error(HTTP_ERROR_MESSAGE);
                setResults([]);
                setError(HTTP_ERROR_MESSAGE);
                return;
            }

            const data: MemorySearchResponse = await res.json();
            if (myRequestId !== requestIdRef.current) return; // re-check after await

            if (data && data.success === true && Array.isArray(data.results)) {
                setResults(data.results);
                setError(null);
            } else {
                // A 2xx reply that does not satisfy the success contract is a
                // failure, not an empty result set.
                console.error("Memory search failed: invalid response");
                toast.error(HTTP_ERROR_MESSAGE);
                setResults([]);
                setError(HTTP_ERROR_MESSAGE);
            }
        } catch (err) {
            // Guard: a superseded (stale) request's failure must not toast,
            // log, or update state — only the latest search's outcome is
            // user-visible (BUG-040).
            if (myRequestId !== requestIdRef.current) return;
            console.error("Memory search error:", err);
            toast.error(NETWORK_ERROR_MESSAGE);
            setResults([]);
            setError(NETWORK_ERROR_MESSAGE);
        } finally {
            if (myRequestId === requestIdRef.current) {
                setIsSearching(false);
            }
        }
    }, [tag, appId, limit, resetSearchState]);

    const clearSearch = useCallback(() => {
        resetSearchState();
    }, [resetSearchState]);

    return {
        results,
        isSearching,
        error,
        searchError: error,
        searchMemory,
        clearSearch
    };
}
