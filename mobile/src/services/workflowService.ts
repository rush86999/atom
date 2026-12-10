/**
 * Workflow Service
 * API calls for workflow management
 */

import apiService from './api';
import {
  Workflow,
  WorkflowExecution,
  WorkflowTriggerRequest,
  WorkflowTriggerResponse,
  WorkflowFilters,
  ExecutionLog,
  WorkflowStep,
} from '../types/workflow';

/**
 * Normalize backend execution/step status casing for the mobile unions.
 * Legacy engine paths persist uppercase values (e.g. CANCELLED), while the
 * mobile endpoint starts executions lowercase. Missing/unknown values are
 * preserved rather than replaced with a fabricated status.
 */
const normalizeStatus = <T extends string | null | undefined>(status: T): T => {
  if (typeof status !== 'string') return status;
  return status.toLowerCase() as T;
};

/**
 * Fetch all workflows with optional filtering
 */
export const getWorkflows = async (
  filters?: WorkflowFilters
): Promise<{ workflows: Workflow[]; total: number }> => {
  const params = new URLSearchParams();

  if (filters?.status) params.append('status', filters.status);
  if (filters?.category) params.append('category', filters.category);
  if (filters?.search) params.append('search', filters.search);
  if (filters?.sort_by) params.append('sort_by', filters.sort_by);
  if (filters?.sort_order) params.append('sort_order', filters.sort_order);

  const response = await apiService.get<Workflow[]>(
    `/api/mobile/workflows?${params.toString()}`
  );

  if (response.success && response.data) {
    return {
      workflows: response.data,
      total: response.data.length,
    };
  }

  throw new Error(response.error || 'Failed to fetch workflows');
};

/**
 * Get workflow details by ID
 */
export const getWorkflowById = async (
  workflowId: string
): Promise<Workflow> => {
  const response = await apiService.get<Workflow>(
    `/api/mobile/workflows/${workflowId}`
  );

  if (response.success && response.data) {
    return response.data;
  }

  throw new Error(response.error || 'Failed to fetch workflow');
};

/**
 * Trigger workflow execution
 */
export const triggerWorkflow = async (
  request: WorkflowTriggerRequest
): Promise<WorkflowTriggerResponse> => {
  const response = await apiService.post<WorkflowTriggerResponse>(
    '/api/mobile/workflows/trigger',
    request
  );

  if (response.success && response.data) {
    return response.data;
  }

  throw new Error(response.error || 'Failed to trigger workflow');
};

/**
 * Get execution details
 */
export const getExecutionById = async (
  executionId: string
): Promise<WorkflowExecution> => {
  const response = await apiService.get<WorkflowExecution>(
    `/api/mobile/workflows/executions/${executionId}`
  );

  if (response.success && response.data) {
    return {
      ...response.data,
      status: normalizeStatus(response.data.status),
    };
  }

  throw new Error(response.error || 'Failed to fetch execution');
};

interface MobileExecutionLogsResponse {
  logs: Array<{
    id: string;
    execution_id?: string;
    level: ExecutionLog['level'];
    message: string;
    timestamp: string;
    step_id?: string;
    metadata?: Record<string, any>;
  }>;
}

/**
 * Get execution logs
 */
export const getExecutionLogs = async (
  workflowId: string,
  executionId: string
): Promise<ExecutionLog[]> => {
  const response = await apiService.get<MobileExecutionLogsResponse>(
    `/api/mobile/workflows/${workflowId}/executions/${executionId}/logs`
  );

  if (response.success && response.data) {
    return (response.data.logs || []).map((log) => ({
      id: log.id,
      execution_id: log.execution_id,
      level: log.level,
      message: log.message,
      timestamp: log.timestamp,
      step_id: log.step_id,
      metadata: log.metadata,
    }));
  }

  throw new Error(response.error || 'Failed to fetch execution logs');
};

interface MobileExecutionStepsResponse {
  steps: Array<{
    step_id: string;
    step_name: string;
    step_type: WorkflowStep['type'];
    sequence_order?: number;
    status?: WorkflowStep['status'];
    started_at?: string;
    completed_at?: string;
    duration_ms?: number;
    error_message?: string;
  }>;
}

/**
 * Get execution steps with status
 */
export const getExecutionSteps = async (
  workflowId: string,
  executionId: string
): Promise<WorkflowStep[]> => {
  const response = await apiService.get<MobileExecutionStepsResponse>(
    `/api/mobile/workflows/${workflowId}/executions/${executionId}/steps`
  );

  if (response.success && response.data) {
    return (response.data.steps || []).map((step) => ({
      id: step.step_id,
      name: step.step_name,
      type: step.step_type,
      status: normalizeStatus(step.status),
      started_at: step.started_at,
      completed_at: step.completed_at,
      duration_ms: step.duration_ms,
      error: step.error_message,
    }));
  }

  throw new Error(response.error || 'Failed to fetch execution steps');
};

/**
 * Cancel a running execution
 */
export const cancelExecution = async (
  executionId: string,
  userId: string
): Promise<{ message: string }> => {
  const response = await apiService.post<{ message: string }>(
    `/api/mobile/workflows/executions/${executionId}/cancel`,
    undefined,
    { params: { user_id: userId } }
  );

  if (response.success && response.data) {
    return response.data;
  }

  throw new Error(response.error || 'Failed to cancel execution');
};

/**
 * Get recent executions for a workflow
 */
export const getWorkflowExecutions = async (
  workflowId: string,
  limit: number = 10
): Promise<WorkflowExecution[]> => {
  const response = await apiService.get<WorkflowExecution[]>(
    `/api/mobile/workflows/${workflowId}/executions?limit=${limit}`
  );

  if (response.success && response.data) {
    return response.data.map((execution) => ({
      ...execution,
      status: normalizeStatus(execution.status),
    }));
  }

  throw new Error(response.error || 'Failed to fetch workflow executions');
};

/**
 * Search workflows by query
 */
export const searchWorkflows = async (
  query: string
): Promise<Workflow[]> => {
  const response = await apiService.get<Workflow[]>(
    `/api/mobile/workflows?search=${encodeURIComponent(query)}`
  );

  if (response.success && response.data) {
    return response.data;
  }

  throw new Error(response.error || 'Failed to search workflows');
};
