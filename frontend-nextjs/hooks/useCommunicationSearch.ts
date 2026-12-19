import { useMemorySearch } from './useMemorySearch';

export interface SearchResult {
    id: string;
    content: string;
    sender: string;
    timestamp: string;
    app_type: string;
}

export function useCommunicationSearch() {
    const { results, isSearching, error, searchMemory, clearSearch } = useMemorySearch();

    return {
        results: results as SearchResult[],
        isSearching,
        error,
        searchMessages: searchMemory,
        clearSearch,
    };
}
