/**
 * Agent Types
 * Type definitions for agents, chat messages, and agent interactions
 */

// Agent maturity levels. UNKNOWN is explicit: the catalogue API never invents
// a tier when the backend status is not one of the canonical governance tiers.
export enum AgentMaturity {
  STUDENT = 'STUDENT',
  INTERN = 'INTERN',
  SUPERVISED = 'SUPERVISED',
  AUTONOMOUS = 'AUTONOMOUS',
  UNKNOWN = 'UNKNOWN',
}

// Agent availability. Only values the backend actually reports belong here;
// the catalogue's AgentRegistry.status is not always an availability signal.
export enum AgentStatus {
  ONLINE = 'online',
  OFFLINE = 'offline',
  BUSY = 'busy',
  MAINTENANCE = 'maintenance',
  UNKNOWN = 'unknown',
}

// Runtime statuses the published AgentInfo route can expose through
// AgentRegistry.status. They are availability/runtime labels, never maturity
// tiers.
export type AgentAvailability =
  | AgentStatus
  | 'idle'
  | 'running'
  | 'failed'
  | 'success';

// Agent capability
export interface AgentCapability {
  name: string;
  enabled: boolean;
}

// Agent registry.
//
// The mounted catalogue endpoints return a deliberately small projection:
//   GET /api/agents/     -> id, name, description, status, last_run, category
//   GET /api/agents/{id} -> the above plus confidence_score, version, etc.
//
// `status` is overloaded by the legacy registry: it may be a governance tier
// (STUDENT/INTERN/SUPERVISED/AUTONOMOUS) or a runtime label. The service
// splits that into `maturity_level` and `status`, and leaves fields the API
// does not return (capabilities, created_at, ...) absent rather than
// fabricating them.
export interface Agent {
  id: string;
  name: string;
  description?: string;
  category?: string;
  maturity_level: AgentMaturity;
  status: AgentAvailability;
  /** Raw backend status, retained for diagnostics/UI transparency. */
  raw_status?: string;
  capabilities?: AgentCapability[];
  created_at?: string;
  version?: number;
  confidence_score?: number;
  last_execution_at?: string;
  module_path?: string;
  class_name?: string;
  configuration?: Record<string, unknown>;
  schedule_config?: Record<string, unknown> | null;
}

// Chat message
export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: string;
  agent_id?: string;
  agent_name?: string;
  is_streaming?: boolean;
  governance_badge?: {
    maturity: AgentMaturity;
    confidence: number;
    requires_supervision: boolean;
  };
  metadata?: {
    canvas_presented?: boolean;
    canvas_id?: string;
    episode_references?: string[];
    tool_calls?: string[];
  };
}

// Chat session
export interface ChatSession {
  id: string;
  agent_id: string;
  agent_name: string;
  messages: ChatMessage[];
  created_at: string;
  updated_at: string;
  is_active: boolean;
}

// Agent list filters. `category` is the only filter the mounted catalogue
// endpoint accepts server-side; the rest are applied client-side only when the
// returned projection actually carries the field.
export interface AgentFilters {
  category?: string;
  maturity?: AgentMaturity | 'ALL';
  status?: AgentAvailability | 'ALL';
  capability?: string;
  search_query?: string;
  sort_by?: 'name' | 'created_at' | 'last_execution';
  sort_order?: 'asc' | 'desc';
}

// Streaming chunk
export interface StreamingChunk {
  token: string;
  is_complete: boolean;
  metadata?: {
    canvas_presented?: boolean;
    canvas_id?: string;
    governance_badge?: {
      maturity: AgentMaturity;
      confidence: number;
    };
  };
}

// Episode context
export interface EpisodeContext {
  id: string;
  title: string;
  summary: string;
  created_at: string;
  relevance_score: number;
  canvas_context?: {
    canvas_id: string;
    canvas_type: string;
    action: string;
  };
  feedback_context?: {
    average_rating: number;
    feedback_count: number;
  };
}
