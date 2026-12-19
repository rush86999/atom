'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
    Plus, Trash2, Save, X, Database, ArrowUpDown, RefreshCw, History, AlertCircle
} from 'lucide-react';
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import * as apiClientModule from '@/lib/api-client';
import apiClientDefault, { apiClient as namedApiClient } from '@/lib/api-client';
import * as apiModule from '@/lib/api';

// Resolve the single shared authenticated axios instance regardless of which
// module path a caller (or test double) exposes it through.
const apiClient: any =
    [namedApiClient, apiClientDefault, apiClientModule, (apiModule as any).apiClient, (apiModule as any).default]
        .find((candidate) => candidate && typeof candidate.get === 'function') ??
    namedApiClient ?? apiClientDefault;

const TABLES_API = '/api/workspace-tables';

const COLUMN_TYPES: TableColumn['type'][] = [
    'text', 'number', 'date', 'boolean', 'select', 'url', 'email',
];

// Table schema definition
export interface TableColumn {
    id: string;
    name: string;
    type: 'text' | 'number' | 'date' | 'boolean' | 'select' | 'url' | 'email';
    required?: boolean;
    options?: string[]; // For select type
    position?: number;
}

export interface TableRow {
    id: string;
    data: Record<string, any>;
    revision?: number;
    createdAt: string;
    updatedAt: string;
}

export interface AutomationTable {
    id: string;
    name: string;
    description?: string;
    columns: TableColumn[];
    rows: TableRow[];
    createdAt: string;
    updatedAt: string;
    versionId?: number;
    connectedFlows?: string[];
}

export interface CorrectionReceipt {
    id: string;
    tableId: string;
    rowId: string;
    action: string;
    eventType: string;
    source: string;
    reason?: string;
    beforeState?: Record<string, any> | null;
    afterState?: Record<string, any> | null;
    beforeRevision?: number | null;
    afterRevision?: number | null;
    createdAt: string;
}

function encodeId(value: string): string {
    return encodeURIComponent(String(value));
}

function normalizeColumnType(raw: unknown): TableColumn['type'] {
    const type = String(raw ?? '').toLowerCase();
    if ((COLUMN_TYPES as string[]).includes(type)) {
        return type as TableColumn['type'];
    }
    if (type === 'str' || type === 'string' || type === 'long_text' || type === 'textarea') {
        return 'text';
    }
    if (type === 'int' || type === 'integer' || type === 'float' || type === 'decimal') {
        return 'number';
    }
    if (type === 'bool' || type === 'checkbox') {
        return 'boolean';
    }
    return 'text';
}

function mapColumn(raw: any): TableColumn {
    return {
        id: String(raw?.id ?? ''),
        name: String(raw?.name ?? ''),
        type: normalizeColumnType(raw?.type ?? raw?.column_type),
        required: Boolean(raw?.required),
        options: Array.isArray(raw?.options) ? raw.options.map(String) : undefined,
        position: typeof raw?.position === 'number' ? raw.position : undefined,
    };
}

function mapRow(raw: any): TableRow {
    const revision = raw?.revision === undefined || raw?.revision === null
        ? 0
        : Number(raw.revision);
    return {
        id: String(raw?.id ?? ''),
        data: raw?.data && typeof raw.data === 'object' && !Array.isArray(raw.data)
            ? { ...raw.data }
            : {},
        revision: Number.isFinite(revision) ? revision : 0,
        createdAt: String(raw?.created_at ?? raw?.createdAt ?? ''),
        updatedAt: String(raw?.updated_at ?? raw?.updatedAt ?? ''),
    };
}

function mapTable(raw: any): AutomationTable {
    return {
        id: String(raw?.id ?? ''),
        name: String(raw?.name ?? ''),
        description: raw?.description ?? undefined,
        columns: Array.isArray(raw?.columns) ? raw.columns.map(mapColumn) : [],
        rows: Array.isArray(raw?.rows) ? raw.rows.map(mapRow) : [],
        createdAt: String(raw?.created_at ?? raw?.createdAt ?? ''),
        updatedAt: String(raw?.updated_at ?? raw?.updatedAt ?? ''),
        versionId: raw?.version_id ?? raw?.versionId,
    };
}

function mapReceipt(raw: any): CorrectionReceipt {
    return {
        id: String(raw?.id ?? ''),
        tableId: String(raw?.table_id ?? raw?.tableId ?? ''),
        rowId: String(raw?.row_id ?? raw?.rowId ?? ''),
        action: String(raw?.action ?? ''),
        eventType: String(raw?.event_type ?? raw?.eventType ?? ''),
        source: String(raw?.source ?? ''),
        reason: raw?.reason ?? undefined,
        beforeState: raw?.before_state ?? raw?.beforeState ?? null,
        afterState: raw?.after_state ?? raw?.afterState ?? null,
        beforeRevision: raw?.before_revision ?? raw?.beforeRevision ?? null,
        afterRevision: raw?.after_revision ?? raw?.afterRevision ?? null,
        createdAt: String(raw?.created_at ?? raw?.createdAt ?? ''),
    };
}

/**
 * Axios responses are normally wrapped as { data: payload }. Test doubles and
 * a few helpers sometimes return the payload directly. Handle both without
 * confusing a raw RowRead (which itself owns `data`) for an Axios envelope.
 */
function unwrapResponse<T = any>(response: any): T {
    if (response && typeof response === 'object' && !Array.isArray(response)) {
        const looksLikeRawRow =
            'id' in response &&
            'revision' in response &&
            'data' in response &&
            !('status' in response) &&
            !('config' in response) &&
            !('headers' in response);
        if (looksLikeRawRow) {
            return response as T;
        }
        if ('data' in response) {
            return response.data as T;
        }
    }
    return response as T;
}

function getErrorStatus(error: any): number | undefined {
    const status = error?.response?.status ?? error?.status;
    return typeof status === 'number' ? status : undefined;
}

function extractErrorMessage(error: any): string {
    const data = error?.response?.data ?? error?.data;
    const detail = data?.detail ?? data?.message ?? data?.error;

    if (typeof detail === 'string' && detail.trim()) {
        return detail;
    }
    if (Array.isArray(detail)) {
        return detail
            .map((item: any) => {
                if (typeof item === 'string') return item;
                const rawLoc = Array.isArray(item?.loc) ? item.loc : [];
                const loc = rawLoc.filter((part: any) => part !== 'body').join('.');
                const message = item?.msg ?? item?.message ?? JSON.stringify(item);
                return loc ? `${loc}: ${message}` : message;
            })
            .join('; ');
    }
    if (detail && typeof detail === 'object') {
        const field = detail.field ? `${detail.field}: ` : '';
        return `${field}${detail.message ?? detail.error ?? JSON.stringify(detail)}`;
    }
    if (typeof data === 'string' && data.trim()) {
        return data;
    }
    if (typeof error?.message === 'string' && error.message) {
        return error.message;
    }
    return '';
}

function formatLoadError(error: any, fallback: string): string {
    const status = getErrorStatus(error);
    const detail = extractErrorMessage(error);
    if (status === 401) return 'Authentication required. Please sign in again.';
    if (status === 403) return 'You do not have permission to view this table.';
    if (status === 404) return detail ? `Not found: ${detail}` : 'Table not found.';
    if (status !== undefined && status >= 500) {
        return detail ? `Server error: ${detail}` : 'Server error. Please reload.';
    }
    return detail ? `${fallback} ${detail}` : fallback;
}

function formatMutationError(error: any, fallback: string): string {
    const status = getErrorStatus(error);
    const detail = extractErrorMessage(error);

    if (status === 409 || status === 412) {
        return detail
            ? `Revision conflict (stale row): ${detail} Reloading latest data.`
            : 'Revision conflict (stale row): this row changed on the server. Reloading latest data.';
    }
    if (status === 422 || status === 400) {
        return detail
            ? `Invalid value: ${detail}`
            : 'Invalid value: check the column type and try again.';
    }
    if (status === 401) return 'Authentication required. Please sign in again.';
    if (403 === status) return 'You do not have permission to modify this table.';
    if (status === 404) {
        return detail ? `Not found: ${detail} Reload to refresh.` : 'Table or row no longer exists. Reload to refresh.';
    }
    if (status !== undefined && status >= 500) {
        return detail ? `Server error: ${detail}` : 'Server error. Please try again.';
    }
    return detail ? `${fallback} ${detail}` : fallback;
}

function isPlainRecord(value: unknown): value is Record<string, any> {
    return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

/**
 * The backend RowRead contract (reference/workspace_table_routes.py) always
 * returns the persisted row id, table id, integer revision, and normalized
 * data object. Mutation bodies must satisfy that contract before they can be
 * treated as persisted state.
 */
function parseVerifiedRow(
    raw: any,
    tableId: string,
    expectedRowId?: string,
): TableRow | null {
    if (!isPlainRecord(raw)) return null;
    if (typeof raw.id !== 'string' || raw.id.length === 0) return null;
    if (expectedRowId !== undefined && raw.id !== expectedRowId) return null;
    if (raw.table_id !== undefined && raw.table_id !== null && String(raw.table_id) !== tableId) {
        return null;
    }
    if (
        typeof raw.revision !== 'number' ||
        !Number.isFinite(raw.revision) ||
        !Number.isInteger(raw.revision) ||
        raw.revision < 0
    ) {
        return null;
    }
    if (!isPlainRecord(raw.data)) return null;
    return mapRow(raw);
}

async function readPersistedRow(
    tableId: string,
    rowId: string,
): Promise<{ row: TableRow | null; error?: unknown }> {
    try {
        const response = await apiClient.get(
            `${TABLES_API}/${encodeId(tableId)}/rows/${encodeId(rowId)}`,
        );
        return { row: parseVerifiedRow(unwrapResponse<any>(response), tableId, rowId) };
    } catch (error) {
        return { row: null, error };
    }
}

function verificationErrorMessage(prefix: string, detailError?: unknown): string {
    const detail = detailError ? extractErrorMessage(detailError) : '';
    return detail
        ? `${prefix} (${detail}) Reload to check the latest data.`
        : `${prefix} Reload to check the latest data.`;
}

function emptyValueForType(type: TableColumn['type']): any {
    if (type === 'boolean') return false;
    if (type === 'number') return null;
    return '';
}

function coerceCellValue(col: TableColumn, raw: any): any {
    if (col.type === 'boolean') {
        if (typeof raw === 'boolean') return raw;
        return raw === 'true' || raw === 1 || raw === '1';
    }
    if (col.type === 'number') {
        if (raw === null || raw === undefined) return null;
        if (typeof raw === 'number') return raw;
        const trimmed = String(raw).trim();
        if (trimmed === '') return null;
        const parsed = Number(trimmed);
        return Number.isNaN(parsed) ? trimmed : parsed;
    }
    if (raw === null || raw === undefined) return '';
    return String(raw);
}

function inputTypeForColumn(type: TableColumn['type']): string {
    switch (type) {
        case 'email': return 'email';
        case 'url': return 'url';
        // Free-form inputs keep invalid/stale values submittable so the backend
        // can return a clear validation error instead of silently dropping text.
        default: return 'text';
    }
}

interface WorkflowTablesProps {
    onSelectTable?: (table: AutomationTable) => void;
    className?: string;
}

const WorkflowTables: React.FC<WorkflowTablesProps> = ({ onSelectTable, className }) => {
    const [tables, setTables] = useState<AutomationTable[]>([]);
    const [selectedTableId, setSelectedTableId] = useState<string | null>(null);
    const [rowsByTable, setRowsByTable] = useState<Record<string, TableRow[]>>({});
    const [receiptsByTable, setReceiptsByTable] = useState<Record<string, CorrectionReceipt[]>>({});
    const [receiptErrorsByTable, setReceiptErrorsByTable] = useState<Record<string, string | undefined>>({});

    const [loadingTables, setLoadingTables] = useState(true);
    const [tablesError, setTablesError] = useState<string | null>(null);
    const [loadingRowsTableId, setLoadingRowsTableId] = useState<string | null>(null);
    const [rowsError, setRowsError] = useState<string | null>(null);
    const [mutationError, setMutationError] = useState<string | null>(null);
    const [mutationWarning, setMutationWarning] = useState<string | null>(null);
    const [savingRowId, setSavingRowId] = useState<string | null>(null);
    const [busyAction, setBusyAction] = useState<string | null>(null);

    const [searchQuery, setSearchQuery] = useState('');
    const [isCreating, setIsCreating] = useState(false);
    const [newTableName, setNewTableName] = useState('');
    const [createError, setCreateError] = useState<string | null>(null);

    const [isAddingColumn, setIsAddingColumn] = useState(false);
    const [newColumnName, setNewColumnName] = useState('');
    const [newColumnType, setNewColumnType] = useState<TableColumn['type']>('text');
    const [newColumnRequired, setNewColumnRequired] = useState(false);

    const [editingCell, setEditingCell] = useState<{ rowId: string; colId: string } | null>(null);
    const [editValue, setEditValue] = useState('');

    const [selectedReceipt, setSelectedReceipt] = useState<CorrectionReceipt | null>(null);
    const [loadingReceiptId, setLoadingReceiptId] = useState<string | null>(null);
    const [receiptActionError, setReceiptActionError] = useState<string | null>(null);

    const mountedRef = useRef(true);
    const tablesRequestRef = useRef(0);
    const rowsRequestRef = useRef(0);
    const receiptRequestRef = useRef<Record<string, number>>({});
    const selectedTableIdRef = useRef<string | null>(null);
    const rowsByTableRef = useRef<Record<string, TableRow[]>>({});
    const editingCellRef = useRef<{ rowId: string; colId: string } | null>(null);

    useEffect(() => {
        rowsByTableRef.current = rowsByTable;
    }, [rowsByTable]);

    useEffect(() => {
        editingCellRef.current = editingCell;
    }, [editingCell]);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            tablesRequestRef.current += 1;
            rowsRequestRef.current += 1;
        };
    }, []);

    const selectedTable = selectedTableId
        ? tables.find((table) => table.id === selectedTableId) ?? null
        : null;
    const selectedRows = selectedTable ? (rowsByTable[selectedTable.id] ?? []) : [];
    const selectedReceipts = selectedTable ? (receiptsByTable[selectedTable.id] ?? []) : [];
    const selectedReceiptError = selectedTable ? receiptErrorsByTable[selectedTable.id] : undefined;
    const isLoadingRows = selectedTable ? loadingRowsTableId === selectedTable.id : false;

    const filteredTables = tables.filter((table) => {
        const query = searchQuery.toLowerCase();
        return (
            table.name.toLowerCase().includes(query) ||
            (table.description ?? '').toLowerCase().includes(query)
        );
    });

    const loadReceipts = useCallback(async (tableId: string) => {
        const nextRequest = (receiptRequestRef.current[tableId] ?? 0) + 1;
        receiptRequestRef.current[tableId] = nextRequest;
        try {
            const response = await apiClient.get(`${TABLES_API}/${encodeId(tableId)}/receipts`);
            const payload = unwrapResponse<any[]>(response);
            const list = Array.isArray(payload)
                ? payload
                    .filter((item: any) => (
                        item &&
                        typeof item === 'object' &&
                        item.id !== undefined &&
                        ('action' in item || 'event_type' in item || 'row_id' in item)
                    ))
                    .map(mapReceipt)
                : [];
            if (!mountedRef.current || receiptRequestRef.current[tableId] !== nextRequest) return;
            setReceiptsByTable((prev) => ({ ...prev, [tableId]: list }));
            setReceiptErrorsByTable((prev) => ({ ...prev, [tableId]: undefined }));
        } catch (error) {
            if (!mountedRef.current || receiptRequestRef.current[tableId] !== nextRequest) return;
            setReceiptErrorsByTable((prev) => ({
                ...prev,
                [tableId]: formatLoadError(error, 'Correction receipts could not be loaded.'),
            }));
        }
    }, []);

    const loadRows = useCallback(async (tableId: string): Promise<boolean> => {
        const requestId = ++rowsRequestRef.current;
        setRowsError(null);
        setLoadingRowsTableId(tableId);
        try {
            const response = await apiClient.get(`${TABLES_API}/${encodeId(tableId)}/rows`);
            const payload = unwrapResponse<any[]>(response);
            if (!Array.isArray(payload)) {
                throw new Error('The server returned a malformed rows response.');
            }
            const rows = payload.map(mapRow);
            if (!mountedRef.current || requestId !== rowsRequestRef.current) return false;
            if (selectedTableIdRef.current !== tableId) return false;
            setRowsByTable((prev) => ({ ...prev, [tableId]: rows }));
            return true;
        } catch (error) {
            if (!mountedRef.current || requestId !== rowsRequestRef.current) return false;
            if (selectedTableIdRef.current !== tableId) return false;
            setRowsError(formatLoadError(error, 'Failed to load rows.'));
            return false;
        } finally {
            if (mountedRef.current && requestId === rowsRequestRef.current) {
                setLoadingRowsTableId((current) => (current === tableId ? null : current));
            }
        }
    }, []);

    const loadTables = useCallback(async () => {
        const requestId = ++tablesRequestRef.current;
        setLoadingTables(true);
        setTablesError(null);
        try {
            const response = await apiClient.get(TABLES_API);
            const payload = unwrapResponse<any[]>(response);
            const rawTables = Array.isArray(payload) ? payload : [];
            if (!mountedRef.current || requestId !== tablesRequestRef.current) return;
            const mapped = rawTables.map(mapTable);
            setTables(mapped);

            // A list response may optionally include embedded rows. Seed them
            // when present, but never require them for the sidebar to render.
            const seededRows: Record<string, TableRow[]> = {};
            rawTables.forEach((raw: any) => {
                if (Array.isArray(raw?.rows)) {
                    seededRows[String(raw.id)] = raw.rows.map(mapRow);
                }
            });
            if (Object.keys(seededRows).length > 0) {
                setRowsByTable((prev) => ({ ...prev, ...seededRows }));
            }

            if (
                selectedTableIdRef.current &&
                !mapped.some((table) => table.id === selectedTableIdRef.current)
            ) {
                selectedTableIdRef.current = null;
                setSelectedTableId(null);
                setRowsError(null);
                setMutationError(null);
                setMutationWarning(null);
                setSelectedReceipt(null);
            }
        } catch (error) {
            if (!mountedRef.current || requestId !== tablesRequestRef.current) return;
            setTablesError(formatLoadError(error, 'Failed to load tables.'));
            setTables([]);
        } finally {
            if (mountedRef.current && requestId === tablesRequestRef.current) {
                setLoadingTables(false);
            }
        }
    }, []);

    useEffect(() => {
        void loadTables();
    }, [loadTables]);

    const applyRowToState = useCallback((tableId: string, updatedRow: TableRow) => {
        setRowsByTable((prev) => {
            const rows = prev[tableId] ?? [];
            const exists = rows.some((row) => row.id === updatedRow.id);
            return {
                ...prev,
                [tableId]: exists
                    ? rows.map((row) => (row.id === updatedRow.id ? updatedRow : row))
                    : [...rows, updatedRow],
            };
        });
    }, []);

    const handleSelectTable = useCallback((table: AutomationTable) => {
        selectedTableIdRef.current = table.id;
        setSelectedTableId(table.id);
        setEditingCell(null);
        editingCellRef.current = null;
        setEditValue('');
        setMutationError(null);
        setMutationWarning(null);
        setRowsError(null);
        setSelectedReceipt(null);
        setReceiptActionError(null);
        setIsAddingColumn(false);
        onSelectTable?.({
            ...table,
            rows: rowsByTableRef.current[table.id] ?? table.rows ?? [],
        });
        void loadRows(table.id);
        void loadReceipts(table.id);
    }, [onSelectTable, loadRows, loadReceipts]);

    const handleCreateTable = async () => {
        const name = newTableName.trim();
        if (!name) {
            setCreateError('Table name is required.');
            return;
        }
        setCreateError(null);
        setBusyAction('create-table');
        try {
            const response = await apiClient.post(TABLES_API, {
                name,
                columns: [{ name: 'Column 1', type: 'text' }],
            });
            const rawTable = unwrapResponse<any>(response);
            const created = mapTable(rawTable);
            if (!Array.isArray(rawTable?.columns)) {
                created.columns = [
                    { id: 'Column 1', name: 'Column 1', type: 'text', required: false },
                ];
            }
            if (!mountedRef.current) return;

            setTables((prev) => [...prev, created]);
            setRowsByTable((prev) => ({ ...prev, [created.id]: created.rows ?? [] }));
            setReceiptsByTable((prev) => ({ ...prev, [created.id]: [] }));
            setNewTableName('');
            setIsCreating(false);

            // Locally select the newly created table without invoking the
            // external selection callback (matches table creation semantics).
            rowsRequestRef.current += 1;
            selectedTableIdRef.current = created.id;
            setSelectedTableId(created.id);
            setEditingCell(null);
            editingCellRef.current = null;
            setMutationError(null);
            setMutationWarning(null);
            setRowsError(null);
            setSelectedReceipt(null);
            setLoadingRowsTableId(null);
        } catch (error) {
            if (!mountedRef.current) return;
            setCreateError(formatMutationError(error, 'Failed to create table.'));
        } finally {
            if (mountedRef.current) setBusyAction((current) => (current === 'create-table' ? null : current));
        }
    };

    const handleAddRow = async () => {
        if (!selectedTable || busyAction === 'add-row') return;
        const tableId = selectedTable.id;
        const initialData = selectedTable.columns.reduce<Record<string, any>>((acc, col) => {
            acc[col.name] = emptyValueForType(col.type);
            return acc;
        }, {});
        setMutationError(null);
        setMutationWarning(null);
        setBusyAction('add-row');
        try {
            const response = await apiClient.post(`${TABLES_API}/${encodeId(tableId)}/rows`, {
                data: initialData,
            });
            const rawRow = unwrapResponse<any>(response);
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;

            let persistedRow = parseVerifiedRow(rawRow, tableId);
            let warning: string | null = null;

            if (!persistedRow) {
                const candidateId = isPlainRecord(rawRow) &&
                    (typeof rawRow.id === 'string' || typeof rawRow.id === 'number') &&
                    String(rawRow.id).trim().length > 0
                    ? String(rawRow.id)
                    : null;

                let readBackError: unknown = null;
                if (candidateId) {
                    const readBack = await readPersistedRow(tableId, candidateId);
                    persistedRow = readBack.row;
                    readBackError = readBack.error;
                }
                if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;

                if (persistedRow) {
                    warning = 'The row creation response could not be verified; loaded the persisted row from the server.';
                } else {
                    // Without a trustworthy persisted row, reload the
                    // authoritative row list through the same API.
                    const reloaded = await loadRows(tableId);
                    if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
                    if (!reloaded) {
                        setMutationError(verificationErrorMessage(
                            'The new row could not be verified: the server returned a malformed or empty response and the persisted row could not be confirmed.',
                            readBackError,
                        ));
                        return;
                    }
                    warning = 'The row creation response could not be verified; reloaded rows from the server.';
                }
            }

            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            if (persistedRow) {
                applyRowToState(tableId, persistedRow);
            }
            setMutationWarning(warning);
            await loadReceipts(tableId);
        } catch (error) {
            if (!mountedRef.current) return;
            setMutationError(formatMutationError(error, 'Failed to add row.'));
        } finally {
            if (mountedRef.current) setBusyAction((current) => (current === 'add-row' ? null : current));
        }
    };

    const openAddColumn = () => {
        if (!selectedTable) return;
        setNewColumnName(`Column ${selectedTable.columns.length + 1}`);
        setNewColumnType('text');
        setNewColumnRequired(false);
        setMutationError(null);
        setMutationWarning(null);
        setIsAddingColumn(true);
    };

    const handleAddColumn = async () => {
        if (!selectedTable || busyAction === 'add-column') return;
        const tableId = selectedTable.id;
        const name = newColumnName.trim();
        if (!name) {
            setMutationError('Invalid value: column name is required.');
            return;
        }
        setMutationError(null);
        setMutationWarning(null);
        setBusyAction('add-column');
        try {
            const columnPayload: { name: string; type: TableColumn['type']; required?: boolean } = {
                name,
                type: newColumnType,
            };
            if (newColumnRequired) columnPayload.required = true;
            const response = await apiClient.post(`${TABLES_API}/${encodeId(tableId)}/columns`, columnPayload);
            const rawColumn = unwrapResponse<any>(response);
            const column: TableColumn = rawColumn && rawColumn.id !== undefined
                ? mapColumn(rawColumn)
                : {
                    id: `col-${Date.now()}`,
                    name,
                    type: newColumnType,
                    required: newColumnRequired,
                };
            if (!mountedRef.current) return;
            setTables((prev) => prev.map((table) => (
                table.id === tableId
                    ? { ...table, columns: [...table.columns, column] }
                    : table
            )));
            setIsAddingColumn(false);
            setNewColumnName('');
        } catch (error) {
            if (!mountedRef.current) return;
            setMutationError(formatMutationError(error, 'Failed to add column.'));
        } finally {
            if (mountedRef.current) setBusyAction((current) => (current === 'add-column' ? null : current));
        }
    };

    const startEditing = (row: TableRow, col: TableColumn, value: any) => {
        if (!selectedTable) return;
        setMutationError(null);
        setMutationWarning(null);
        setEditingCell({ rowId: row.id, colId: col.id });
        editingCellRef.current = { rowId: row.id, colId: col.id };
        setEditValue(value === null || value === undefined ? '' : String(value));
    };

    const cancelEditing = () => {
        setEditingCell(null);
        editingCellRef.current = null;
        setEditValue('');
    };

    const saveCellValue = async (row: TableRow, col: TableColumn, rawValue: any) => {
        if (!selectedTable) return;
        const tableId = selectedTable.id;
        const nextValue = coerceCellValue(col, rawValue);
        const previousRow = row;
        const nextData = { ...(row.data ?? {}), [col.name]: nextValue };
        const optimisticRow: TableRow = { ...row, data: nextData };

        setEditingCell(null);
        editingCellRef.current = null;
        setEditValue('');
        setMutationError(null);
        setMutationWarning(null);
        setSavingRowId(row.id);
        applyRowToState(tableId, optimisticRow);

        try {
            const response = await apiClient.patch(
                `${TABLES_API}/${encodeId(tableId)}/rows/${encodeId(row.id)}`,
                {
                    expected_revision: row.revision ?? 0,
                    data: nextData,
                },
            );
            const rawRow = unwrapResponse<any>(response);
            let persistedRow = parseVerifiedRow(rawRow, tableId, row.id);
            let warning: string | null = null;

            if (!persistedRow) {
                // The 2xx body was malformed or empty. Never synthesize the
                // next revision or trust optimistic state; read the persisted
                // row back from the authoritative API instead.
                const readBack = await readPersistedRow(tableId, row.id);
                persistedRow = readBack.row;

                if (persistedRow) {
                    warning = 'The save response could not be verified; loaded the persisted row from the server.';
                } else if (!mountedRef.current || selectedTableIdRef.current !== tableId) {
                    return;
                } else {
                    applyRowToState(tableId, previousRow);
                    setMutationError(verificationErrorMessage(
                        'The save could not be verified: the server returned a malformed or empty response and the persisted row could not be read.',
                        readBack.error,
                    ));
                    return;
                }
            }

            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            if (!persistedRow) return;
            // Server-normalized data is authoritative; replace the optimistic
            // row exactly rather than merging stale optimistic values back in.
            applyRowToState(tableId, persistedRow);
            setMutationWarning(warning);
            await loadReceipts(tableId);
        } catch (error) {
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            const status = getErrorStatus(error);
            setMutationError(formatMutationError(error, 'Failed to save changes.'));
            setMutationWarning(null);
            // Roll back the optimistic edit; stale rows then reload fresh
            // revisions from the server so the next retry is not stale.
            applyRowToState(tableId, previousRow);
            if (status === 409 || status === 412) {
                await loadRows(tableId);
            }
        } finally {
            if (mountedRef.current) {
                setSavingRowId((current) => (current === row.id ? null : current));
            }
        }
    };

    const handleDeleteRow = async (row: TableRow) => {
        if (!selectedTable) return;
        const tableId = selectedTable.id;
        setMutationError(null);
        setMutationWarning(null);
        setSavingRowId(row.id);
        try {
            await apiClient.delete(
                `${TABLES_API}/${encodeId(tableId)}/rows/${encodeId(row.id)}`,
                { data: { expected_revision: row.revision ?? 0 } },
            );
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            setRowsByTable((prev) => ({
                ...prev,
                [tableId]: (prev[tableId] ?? []).filter((item) => item.id !== row.id),
            }));
            if (editingCellRef.current?.rowId === row.id) {
                cancelEditing();
            }
            await loadReceipts(tableId);
        } catch (error) {
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            const status = getErrorStatus(error);
            setMutationError(formatMutationError(error, 'Failed to delete row.'));
            if (status === 409 || status === 412) {
                await loadRows(tableId);
            }
        } finally {
            if (mountedRef.current) {
                setSavingRowId((current) => (current === row.id ? null : current));
            }
        }
    };

    const handleReadReceipt = async (receipt: CorrectionReceipt) => {
        if (!selectedTable) return;
        const tableId = selectedTable.id;
        setReceiptActionError(null);
        setLoadingReceiptId(receipt.id);
        try {
            const response = await apiClient.get(
                `${TABLES_API}/${encodeId(tableId)}/receipts/${encodeId(receipt.id)}`,
            );
            const rawReceipt = unwrapResponse<any>(response);
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            const readReceipt = rawReceipt && rawReceipt.id !== undefined
                ? mapReceipt(rawReceipt)
                : receipt;
            setSelectedReceipt(readReceipt);
        } catch (error) {
            if (!mountedRef.current || selectedTableIdRef.current !== tableId) return;
            setReceiptActionError(formatLoadError(error, 'Failed to load receipt.'));
        } finally {
            if (mountedRef.current) {
                setLoadingReceiptId((current) => (current === receipt.id ? null : current));
            }
        }
    };

    const renderStateEntries = (state: Record<string, any> | null | undefined) => {
        if (!state || typeof state !== 'object') {
            return <span className="text-xs text-gray-500">—</span>;
        }
        const entries = Object.entries(state);
        if (entries.length === 0) {
            return <span className="text-xs text-gray-500">—</span>;
        }
        return (
            <dl className="grid grid-cols-1 gap-0.5 text-xs">
                {entries.map(([key, value]) => (
                    <div key={key} className="flex gap-1">
                        <dt className="font-medium text-gray-600 dark:text-gray-300">{key}:</dt>
                        <dd className="break-all text-gray-700 dark:text-gray-200">
                            {value === null || value === undefined ? '—' : String(value)}
                        </dd>
                    </div>
                ))}
            </dl>
        );
    };

    const renderCellValue = (col: TableColumn, row: TableRow, rowIndex: number) => {
        // Backend row data is keyed by the exact column name, never by id.
        const value = row.data?.[col.name];
        const isEditing = editingCell?.rowId === row.id && editingCell?.colId === col.id;
        const isSaving = savingRowId === row.id;

        if (isEditing) {
            return (
                <div className="flex min-w-[9rem] items-center gap-1">
                    <Input
                        value={editValue}
                        type={inputTypeForColumn(col.type)}
                        aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                        onChange={(e) => setEditValue(e.target.value)}
                        className="h-7 min-w-0 text-xs"
                        autoFocus
                        disabled={isSaving}
                        onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                                e.preventDefault();
                                void saveCellValue(row, col, editValue);
                            }
                            if (e.key === 'Escape') {
                                e.preventDefault();
                                cancelEditing();
                            }
                        }}
                    />
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-6 w-6 p-0"
                        aria-label={`Save ${col.name} for row ${rowIndex + 1}`}
                        disabled={isSaving}
                        onClick={() => void saveCellValue(row, col, editValue)}
                    >
                        <Save className="h-3 w-3" />
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-6 w-6 p-0"
                        aria-label={`Cancel editing ${col.name} for row ${rowIndex + 1}`}
                        disabled={isSaving}
                        onClick={cancelEditing}
                    >
                        <X className="h-3 w-3" />
                    </Button>
                </div>
            );
        }

        switch (col.type) {
            case 'boolean':
                return (
                    <input
                        type="checkbox"
                        checked={value === true || value === 'true'}
                        disabled={isSaving}
                        aria-label={`${col.name} for row ${rowIndex + 1}`}
                        onChange={(e) => void saveCellValue(row, col, e.target.checked)}
                        className="h-4 w-4 accent-teal-600"
                    />
                );
            case 'select':
                return (
                    <button
                        type="button"
                        className="rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500"
                        aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                        onClick={() => startEditing(row, col, value)}
                    >
                        <Badge
                            variant="secondary"
                            className={cn(
                                "cursor-pointer text-xs",
                                value === 'New' && "bg-blue-100 text-blue-700",
                                value === 'Qualified' && "bg-green-100 text-green-700",
                                value === 'High' && "bg-red-100 text-red-700",
                                value === 'Urgent' && "bg-red-200 text-red-800",
                            )}
                        >
                            {value || '-'}
                        </Badge>
                    </button>
                );
            case 'email': {
                if (!value) {
                    return (
                        <button
                            type="button"
                            className="rounded px-1 text-sm text-gray-500 hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:hover:bg-gray-800"
                            aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                            onClick={() => startEditing(row, col, value)}
                        >
                            -
                        </button>
                    );
                }
                return (
                    <a
                        href={`mailto:${value}`}
                        className="text-sm text-blue-600 hover:underline"
                        onClick={(e) => {
                            e.preventDefault();
                            startEditing(row, col, value);
                        }}
                    >
                        {value}
                    </a>
                );
            }
            case 'url': {
                if (!value) {
                    return (
                        <button
                            type="button"
                            className="rounded px-1 text-sm text-gray-500 hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:hover:bg-gray-800"
                            aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                            onClick={() => startEditing(row, col, value)}
                        >
                            -
                        </button>
                    );
                }
                return (
                    <a
                        href={value}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-sm text-blue-600 hover:underline"
                        onClick={(e) => {
                            e.preventDefault();
                            startEditing(row, col, value);
                        }}
                    >
                        {value}
                    </a>
                );
            }
            case 'number':
                return (
                    <button
                        type="button"
                        className="cursor-pointer rounded px-1 font-mono text-sm hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:hover:bg-gray-800"
                        aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                        onClick={() => startEditing(row, col, value)}
                    >
                        {value ?? '-'}
                    </button>
                );
            default:
                return (
                    <button
                        type="button"
                        className="cursor-pointer rounded px-1 text-left text-sm hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:hover:bg-gray-800"
                        aria-label={`Edit ${col.name} for row ${rowIndex + 1}`}
                        onClick={() => startEditing(row, col, value)}
                    >
                        {value || '-'}
                    </button>
                );
        }
    };

    return (
        <div
            className={cn("flex h-full min-h-0 w-full flex-col md:flex-row", className)}
            data-testid="workflow-tables"
        >
            {/* Tables List Sidebar */}
            <aside
                aria-label="Tables sidebar"
                className="flex max-h-72 w-full shrink-0 flex-col border-b bg-gray-50 dark:bg-gray-800 md:max-h-none md:w-64 md:border-b-0 md:border-r"
            >
                <div className="border-b bg-white p-4 dark:bg-gray-900">
                    <div className="mb-3 flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                            <Database className="h-5 w-5 text-teal-600" />
                            <h3 className="font-bold">Tables</h3>
                        </div>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            aria-label="Create table"
                            onClick={() => {
                                setCreateError(null);
                                setIsCreating(true);
                            }}
                        >
                            <Plus className="h-3 w-3" />
                        </Button>
                    </div>
                    <Input
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Search tables..."
                        aria-label="Search tables"
                        className="text-sm"
                    />
                </div>

                {isCreating && (
                    <form
                        className="border-b bg-teal-50 p-3"
                        onSubmit={(e) => {
                            e.preventDefault();
                            void handleCreateTable();
                        }}
                    >
                        <Input
                            value={newTableName}
                            onChange={(e) => {
                                setNewTableName(e.target.value);
                                if (createError) setCreateError(null);
                            }}
                            placeholder="Table name..."
                            aria-label="Table name"
                            className="mb-2 text-sm"
                            autoFocus
                            disabled={busyAction === 'create-table'}
                        />
                        {createError && (
                            <p role="alert" className="mb-2 text-xs text-red-600">{createError}</p>
                        )}
                        <div className="flex gap-2">
                            <Button type="submit" size="sm" disabled={busyAction === 'create-table'}>
                                {busyAction === 'create-table' ? 'Creating...' : 'Create'}
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                disabled={busyAction === 'create-table'}
                                onClick={() => {
                                    setIsCreating(false);
                                    setCreateError(null);
                                    setNewTableName('');
                                }}
                            >
                                Cancel
                            </Button>
                        </div>
                    </form>
                )}

                <div className="flex-1 overflow-auto p-2">
                    {loadingTables ? (
                        <div role="status" className="p-3 text-sm text-gray-500 dark:text-gray-400">
                            Loading tables...
                        </div>
                    ) : tablesError ? (
                        <div role="alert" className="p-3 text-sm text-red-600">
                            <p>{tablesError}</p>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="mt-2"
                                onClick={() => void loadTables()}
                            >
                                Reload
                            </Button>
                        </div>
                    ) : filteredTables.length === 0 ? (
                        <div className="p-3 text-sm text-gray-500 dark:text-gray-400">
                            {searchQuery ? 'No tables match your search.' : 'No tables available.'}
                        </div>
                    ) : (
                        filteredTables.map((table) => {
                            const loadedRows = rowsByTable[table.id];
                            return (
                                <button
                                    type="button"
                                    key={table.id}
                                    aria-pressed={selectedTable?.id === table.id}
                                    onClick={() => handleSelectTable(table)}
                                    className={cn(
                                        "mb-1 w-full rounded-lg p-3 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500",
                                        selectedTable?.id === table.id
                                            ? "bg-teal-100 text-teal-900"
                                            : "hover:bg-gray-100 dark:hover:bg-gray-700"
                                    )}
                                >
                                    <div className="text-sm font-medium">{table.name}</div>
                                    <div className="mt-1 flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
                                        {loadedRows !== undefined && (
                                            <span>{loadedRows.length} rows</span>
                                        )}
                                    </div>
                                </button>
                            );
                        })
                    )}
                </div>
            </aside>

            {/* Table View */}
            <main className="flex min-h-0 min-w-0 flex-1 flex-col">
                {selectedTable ? (
                    <>
                        {/* Table Header */}
                        <div className="flex flex-wrap items-start justify-between gap-3 border-b bg-white p-4 dark:bg-gray-900">
                            <div className="min-w-0">
                                <h2 className="text-lg font-bold">{selectedTable.name}</h2>
                                {selectedTable.description && (
                                    <p className="text-sm text-gray-500 dark:text-gray-400">{selectedTable.description}</p>
                                )}
                            </div>
                            <div className="flex flex-wrap gap-2">
                                {!isAddingColumn && (
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        disabled={busyAction === 'add-column'}
                                        onClick={openAddColumn}
                                    >
                                        <Plus className="mr-1 h-3 w-3" /> Column
                                    </Button>
                                )}
                                <Button
                                    type="button"
                                    size="sm"
                                    disabled={busyAction === 'add-row'}
                                    onClick={() => void handleAddRow()}
                                >
                                    <Plus className="mr-1 h-3 w-3" /> Row
                                </Button>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    aria-label="Reload table rows"
                                    disabled={isLoadingRows}
                                    onClick={() => {
                                        setMutationError(null);
                                        setMutationWarning(null);
                                        void loadRows(selectedTable.id);
                                        void loadReceipts(selectedTable.id);
                                    }}
                                >
                                    <RefreshCw className={cn("h-3 w-3", isLoadingRows && "animate-spin")} />
                                </Button>
                            </div>
                        </div>

                        {isAddingColumn && (
                            <form
                                aria-label="Add column"
                                className="flex flex-wrap items-end gap-2 border-b bg-teal-50 p-3"
                                onSubmit={(e) => {
                                    e.preventDefault();
                                    void handleAddColumn();
                                }}
                            >
                                <div className="flex min-w-[8rem] flex-1 flex-col gap-1">
                                    <label htmlFor="new-column-name" className="text-xs font-medium text-gray-600">
                                        Column name
                                    </label>
                                    <Input
                                        id="new-column-name"
                                        value={newColumnName}
                                        onChange={(e) => setNewColumnName(e.target.value)}
                                        placeholder="Column name"
                                        className="h-8 text-sm"
                                        autoFocus
                                        disabled={busyAction === 'add-column'}
                                    />
                                </div>
                                <div className="flex flex-col gap-1">
                                    <label htmlFor="new-column-type" className="text-xs font-medium text-gray-600">
                                        Column type
                                    </label>
                                    <select
                                        id="new-column-type"
                                        value={newColumnType}
                                        onChange={(e) => setNewColumnType(e.target.value as TableColumn['type'])}
                                        className="h-8 rounded-md border border-gray-300 bg-white px-2 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500"
                                        disabled={busyAction === 'add-column'}
                                    >
                                        {COLUMN_TYPES.map((type) => (
                                            <option key={type} value={type}>{type}</option>
                                        ))}
                                    </select>
                                </div>
                                <label className="flex h-8 items-center gap-1 text-xs text-gray-600">
                                    <input
                                        type="checkbox"
                                        checked={newColumnRequired}
                                        onChange={(e) => setNewColumnRequired(e.target.checked)}
                                        disabled={busyAction === 'add-column'}
                                    />
                                    Required
                                </label>
                                <div className="flex gap-2">
                                    <Button type="submit" size="sm" disabled={busyAction === 'add-column'}>
                                        {busyAction === 'add-column' ? 'Adding...' : 'Add column'}
                                    </Button>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        disabled={busyAction === 'add-column'}
                                        onClick={() => setIsAddingColumn(false)}
                                    >
                                        Cancel
                                    </Button>
                                </div>
                            </form>
                        )}

                        {mutationError && (
                            <div
                                role="alert"
                                data-testid="mutation-error"
                                className="flex flex-wrap items-center justify-between gap-2 border-b bg-red-50 px-4 py-2 text-sm text-red-700"
                            >
                                <span className="flex items-start gap-2">
                                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                                    {mutationError}
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={() => {
                                        setMutationError(null);
                                        setMutationWarning(null);
                                        void loadRows(selectedTable.id);
                                        void loadReceipts(selectedTable.id);
                                    }}
                                >
                                    Reload
                                </Button>
                            </div>
                        )}

                        {mutationWarning && !mutationError && (
                            <div
                                role="status"
                                data-testid="mutation-warning"
                                className="flex flex-wrap items-center justify-between gap-2 border-b bg-amber-50 px-4 py-2 text-sm text-amber-800"
                            >
                                <span className="flex items-start gap-2">
                                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                                    {mutationWarning}
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={() => {
                                        setMutationWarning(null);
                                        void loadRows(selectedTable.id);
                                        void loadReceipts(selectedTable.id);
                                    }}
                                >
                                    Reload
                                </Button>
                            </div>
                        )}

                        {rowsError && !mutationError && (
                            <div
                                role="alert"
                                data-testid="rows-error"
                                className="flex flex-wrap items-center justify-between gap-2 border-b bg-red-50 px-4 py-2 text-sm text-red-700"
                            >
                                <span className="flex items-start gap-2">
                                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                                    {rowsError}
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={() => {
                                        setMutationError(null);
                                        setMutationWarning(null);
                                        void loadRows(selectedTable.id);
                                    }}
                                >
                                    Reload rows
                                </Button>
                            </div>
                        )}

                        {/* Table Content */}
                        <div className="flex-1 overflow-auto">
                            {isLoadingRows && selectedRows.length === 0 ? (
                                <div role="status" className="p-6 text-center text-sm text-gray-500 dark:text-gray-400">
                                    Loading rows...
                                </div>
                            ) : rowsError && selectedRows.length === 0 ? (
                                <div className="p-6 text-center text-sm text-gray-500 dark:text-gray-400">
                                    Rows could not be loaded. Use reload above.
                                </div>
                            ) : (
                                <table className="w-full min-w-max">
                                    <thead className="sticky top-0 bg-gray-50 dark:bg-gray-800">
                                        <tr>
                                            {selectedTable.columns.map((col) => (
                                                <th
                                                    key={col.id}
                                                    scope="col"
                                                    className="border-b px-4 py-2 text-left text-xs font-semibold text-gray-600 dark:text-gray-400"
                                                >
                                                    <div className="flex items-center gap-1 whitespace-nowrap">
                                                        <span>{col.name}</span>
                                                        <span className="text-[10px] font-normal text-gray-400">{col.type}</span>
                                                        <ArrowUpDown className="h-3 w-3 text-gray-400" aria-hidden="true" />
                                                    </div>
                                                </th>
                                            ))}
                                            <th scope="col" className="w-10 border-b">
                                                <span className="sr-only">Actions</span>
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {selectedRows.map((row, idx) => (
                                            <tr
                                                key={row.id}
                                                className={cn(
                                                    "border-b hover:bg-gray-50 dark:hover:bg-gray-800",
                                                    idx % 2 === 0 ? "bg-white dark:bg-gray-900" : "bg-gray-50/50"
                                                )}
                                            >
                                                {selectedTable.columns.map((col) => (
                                                    <td key={col.id} className="px-4 py-2 text-sm">
                                                        {renderCellValue(col, row, idx)}
                                                    </td>
                                                ))}
                                                <td className="px-2">
                                                    <Button
                                                        type="button"
                                                        size="sm"
                                                        variant="ghost"
                                                        className="h-6 w-6 p-0 text-gray-400 hover:text-red-500"
                                                        aria-label={`Delete row ${idx + 1}`}
                                                        disabled={savingRowId === row.id}
                                                        onClick={() => void handleDeleteRow(row)}
                                                    >
                                                        <Trash2 className="h-3 w-3" />
                                                    </Button>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            )}

                            {!isLoadingRows && !rowsError && selectedRows.length === 0 && (
                                <div className="py-12 text-center text-gray-500 dark:text-gray-400">
                                    <Database className="mx-auto mb-3 h-12 w-12 opacity-30" />
                                    <p className="font-medium">No data yet</p>
                                    <p className="text-sm">Add rows manually or connect a flow to populate this table</p>
                                    <Button
                                        type="button"
                                        size="sm"
                                        className="mt-4"
                                        disabled={busyAction === 'add-row'}
                                        onClick={() => void handleAddRow()}
                                    >
                                        <Plus className="mr-1 h-3 w-3" /> Add Row
                                    </Button>
                                </div>
                            )}
                        </div>

                        {/* Durable correction receipts */}
                        <section
                            aria-label="Correction receipts"
                            className="border-t bg-gray-50 p-3 dark:bg-gray-800"
                        >
                            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                                <div className="flex items-center gap-2 text-sm font-medium text-gray-700 dark:text-gray-200">
                                    <History className="h-4 w-4" />
                                    Correction receipts
                                </div>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    aria-label="Reload receipts"
                                    onClick={() => void loadReceipts(selectedTable.id)}
                                >
                                    <RefreshCw className="h-3 w-3" />
                                </Button>
                            </div>

                            {selectedReceiptError && (
                                <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-amber-700">
                                    <span>{selectedReceiptError}</span>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        onClick={() => void loadReceipts(selectedTable.id)}
                                    >
                                        Reload receipts
                                    </Button>
                                </div>
                            )}

                            {selectedReceipts.length === 0 ? (
                                <p className="text-xs text-gray-500 dark:text-gray-400">
                                    No correction receipts yet.
                                </p>
                            ) : (
                                <ul className="space-y-1">
                                    {selectedReceipts.map((receipt) => (
                                        <li
                                            key={receipt.id}
                                            className="flex flex-wrap items-center justify-between gap-2 rounded border bg-white px-2 py-1.5 text-xs dark:bg-gray-900"
                                        >
                                            <div className="flex min-w-0 flex-wrap items-center gap-2">
                                                <Badge variant="secondary" className="text-[10px] uppercase">
                                                    {receipt.action || 'change'}
                                                </Badge>
                                                <button
                                                    type="button"
                                                    className="font-mono text-gray-600 underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:text-gray-300"
                                                    aria-label={`Open receipt ${receipt.id}`}
                                                    disabled={loadingReceiptId === receipt.id}
                                                    onClick={() => void handleReadReceipt(receipt)}
                                                >
                                                    {receipt.id}
                                                </button>
                                                {receipt.rowId && (
                                                    <span className="text-gray-500 dark:text-gray-400">
                                                        row {receipt.rowId}
                                                    </span>
                                                )}
                                                {receipt.beforeRevision !== null && receipt.beforeRevision !== undefined && (
                                                    <span className="text-gray-500 dark:text-gray-400">
                                                        rev {receipt.beforeRevision}
                                                        {receipt.afterRevision !== null && receipt.afterRevision !== undefined
                                                            ? ` → ${receipt.afterRevision}`
                                                            : ''}
                                                    </span>
                                                )}
                                                {receipt.reason && (
                                                    <span className="truncate text-gray-600 dark:text-gray-300">
                                                        {receipt.reason}
                                                    </span>
                                                )}
                                            </div>
                                            <Button
                                                type="button"
                                                size="sm"
                                                variant="outline"
                                                className="h-6 text-xs"
                                                aria-label={`View receipt ${receipt.id}`}
                                                disabled={loadingReceiptId === receipt.id}
                                                onClick={() => void handleReadReceipt(receipt)}
                                            >
                                                {loadingReceiptId === receipt.id ? 'Loading...' : 'View receipt'}
                                            </Button>
                                        </li>
                                    ))}
                                </ul>
                            )}

                            {receiptActionError && (
                                <p role="alert" className="mt-2 text-xs text-red-600">{receiptActionError}</p>
                            )}

                            {selectedReceipt && (
                                <div
                                    role="region"
                                    aria-label="Receipt details"
                                    className="mt-2 rounded border bg-white p-2 text-xs dark:bg-gray-900"
                                >
                                    <div className="mb-1 flex flex-wrap items-center gap-2 font-medium">
                                        <span>Receipt {selectedReceipt.id}</span>
                                        <Badge variant="secondary" className="text-[10px] uppercase">
                                            {selectedReceipt.action}
                                        </Badge>
                                        {selectedReceipt.eventType && (
                                            <span className="text-gray-500">{selectedReceipt.eventType}</span>
                                        )}
                                    </div>
                                    {selectedReceipt.reason && (
                                        <p className="mb-1 text-gray-600 dark:text-gray-300">
                                            Reason: {selectedReceipt.reason}
                                        </p>
                                    )}
                                    <div className="grid gap-2 sm:grid-cols-2">
                                        <div>
                                            <p className="mb-0.5 font-medium text-gray-600 dark:text-gray-300">Before</p>
                                            {renderStateEntries(selectedReceipt.beforeState)}
                                        </div>
                                        <div>
                                            <p className="mb-0.5 font-medium text-gray-600 dark:text-gray-300">After</p>
                                            {renderStateEntries(selectedReceipt.afterState)}
                                        </div>
                                    </div>
                                </div>
                            )}
                        </section>
                    </>
                ) : (
                    <div className="flex flex-1 items-center justify-center p-6 text-gray-500 dark:text-gray-400">
                        <div className="text-center">
                            <Database className="mx-auto mb-4 h-16 w-16 opacity-30" />
                            {!loadingTables && !tablesError && tables.length === 0 ? (
                                <>
                                    <h3 className="mb-1 text-lg font-semibold">No tables yet</h3>
                                    <p className="text-sm">Create your first table to store workflow data.</p>
                                    <Button
                                        type="button"
                                        size="sm"
                                        className="mt-4"
                                        onClick={() => {
                                            setCreateError(null);
                                            setIsCreating(true);
                                        }}
                                    >
                                        <Plus className="mr-1 h-3 w-3" /> Create your first table
                                    </Button>
                                </>
                            ) : (
                                <>
                                    <h3 className="mb-1 text-lg font-semibold">Select a table</h3>
                                    <p className="text-sm">Choose a table from the sidebar or create a new one</p>
                                </>
                            )}
                        </div>
                    </div>
                )}
            </main>
        </div>
    );
};

export default WorkflowTables;
