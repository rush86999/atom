import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useRouter } from 'next/router';
import {
  Card,
  CardHeader,
  CardContent,
  CardFooter,
  CardTitle,
  CardDescription,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Progress } from "@/components/ui/progress";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import { useToast } from "@/components/ui/use-toast";
import {
  Plus,
  CheckCircle,
  X,
  Edit,
  Trash2,
  Eye,
  ArrowRight,
  Settings,
  Clock,
  MessageSquare,
  Mail,
  Paperclip,
  ChevronDown,
  RefreshCw,
  Loader2,
  Layout as LayoutIcon,
  List,
  Play,
  AlertTriangle,
  FileText,
  Activity,
  History, // [Lesson 3]
  GitBranch, // [Lesson 3]
  Sparkles,
  Download,
} from "lucide-react";

interface WorkflowTemplate {
  id: string;
  template_id?: string; // For backend parity
  name: string;
  description: string;
  category: string;
  icon: string;
  steps: WorkflowStep[];
  input_schema: any;
}

interface WorkflowStep {
  id: string;
  type: string;
  service?: string;
  action?: string;
  parameters: Record<string, any>;
  name: string;
}

// Node-based (graph) workflow shapes persisted by the v1 workflows API
// ({nodes, connections}); optional because step-based workflows omit them.
interface WorkflowNodeConnection {
  id: string;
  source: string;
  target: string;
  // The backend treats this as an optional, opaque string. It is not parsed or
  // converted into an event contract here.
  condition?: string;
}

interface WorkflowNodeDefinition {
  id: string;
  type: string;
  title?: string;
  description?: string;
  position?: { x: number; y: number };
  config?: Record<string, any>;
  connections?: WorkflowNodeConnection[];
}

// Persisted audit entries returned by the v1 workflow GET/PUT responses.
// The backend owns these values; the UI only renders them.
interface WorkflowCorrection {
  who?: string;
  when?: string;
  reason?: string;
  before_revision?: number | string;
  after_revision?: number | string;
}

interface WorkflowDefinition {
  id: string;
  name: string;
  description: string;
  version?: string;
  revision?: number | string;
  created_from_template?: string;
  steps: WorkflowStep[];
  input_schema: any;
  created_at?: string;
  updated_at: string;
  // The v1 workflow response serializes the creation date in camelCase.
  createdAt?: string;
  steps_count?: number;
  nodes?: WorkflowNodeDefinition[];
  connections?: WorkflowNodeConnection[];
  // Persisted values are owned by the backend; keep them verbatim when an
  // existing graph is reused. Triggers are a string array, not event objects.
  triggers?: string[];
  enabled?: boolean;
  corrections?: WorkflowCorrection[];
  // Server-computed edit capability for the visible list projection. Only an
  // explicit boolean `true` may unlock editing; absence is not permission.
  can_edit?: boolean;
}

const isRecord = (value: any): value is Record<string, any> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

const isCompletedStatus = (status: string | undefined): boolean =>
  String(status || '').toLowerCase() === 'completed';

const isPartialStatus = (status: string | undefined): boolean =>
  String(status || '').toLowerCase() === 'partial';

const isEventExecutionId = (executionId: string | undefined): boolean =>
  typeof executionId === 'string' && executionId.startsWith('evt_');

// Backend-supplied hint for ordinary manual branch runs that are receipts even
// though their execution id does not use the event (`evt_`) prefix.
const isManualGraphReceipt = (receiptKind: string | undefined): boolean =>
  receiptKind === 'manual_graph';

// The v1 list/detail responses serialize createdAt, while legacy fixtures and
// rows may carry created_at. Prefer a valid server camelCase date, fall back to
// a valid snake_case date, and return null when neither is usable so the UI can
// omit the Created copy instead of showing "Invalid Date".
const formatWorkflowCreatedDate = (workflow: {
  created_at?: string;
  createdAt?: string;
}): string | null => {
  const candidates = [workflow.createdAt, workflow.created_at];
  for (const candidate of candidates) {
    if (typeof candidate !== 'string' || !candidate.trim()) continue;
    const date = new Date(candidate);
    if (!Number.isNaN(date.getTime())) {
      return date.toLocaleDateString();
    }
  }
  return null;
};

const WorkflowCreatedDate: React.FC<{
  workflow: Pick<WorkflowDefinition, 'createdAt' | 'created_at'>;
}> = ({ workflow }) => {
  const createdDate = formatWorkflowCreatedDate(workflow);
  return (
    <CardContent>
      {createdDate && (
        <p className="text-xs text-gray-500 dark:text-gray-400">
          Created: {createdDate}
        </p>
      )}
    </CardContent>
  );
};

// Durable engine outputs persist each step as
// {status, service, action, result, timestamp, execution_method}. Only a real
// service_registry connector envelope may carry outcome flags, and the Outlook
// flags live directly on that envelope's immediate `result`. Never recurse:
// nested payloads, arrays, supplied input, and other user data are not proof of
// a provider outcome.
const getConnectorOutcomeFlags = (
  stepOutput: any
): { providerAccepted: boolean; effectUncertain: boolean } => {
  const flags = { providerAccepted: false, effectUncertain: false };

  if (
    !isRecord(stepOutput) ||
    stepOutput.execution_method !== 'service_registry' ||
    typeof stepOutput.service !== 'string' ||
    stepOutput.service.trim() === '' ||
    typeof stepOutput.action !== 'string' ||
    stepOutput.action.trim() === ''
  ) {
    return flags;
  }

  const connectorResult = stepOutput.result;
  if (!isRecord(connectorResult)) {
    return flags;
  }

  if (connectorResult.provider_accepted === true) flags.providerAccepted = true;
  if (connectorResult.effect_uncertain === true) flags.effectUncertain = true;

  return flags;
};

function getClassificationSummary(step: unknown): {
  category: string | null;
  model: string | null;
  provider: string | null;
  identityVerified: boolean;
  responseModelBuild: string | null;
} | null {
  if (!isRecord(step)) return null;
  if (step.service !== 'ai' || step.action !== 'classify_text') return null;

  const outerResult = step.result;
  if (!isRecord(outerResult)) return null;
  if (
    outerResult.action !== 'classify_text' ||
    outerResult.status !== 'success'
  ) {
    return null;
  }

  const inner = outerResult.result;
  if (!isRecord(inner)) return null;

  const { category, matched } = inner;
  if (category !== null && (typeof category !== 'string' || !category.trim())) return null;
  if (typeof matched !== 'boolean' || matched !== (category !== null)) {
    return null;
  }

  const normalizeOptionalText = (value: unknown): string | null => {
    if (typeof value !== 'string') return null;
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : null;
  };

  const model = normalizeOptionalText(outerResult.model);
  const provider = normalizeOptionalText(outerResult.provider);
  const identityVerified =
    model !== null &&
    provider !== null &&
    outerResult.response_model_identity === 'verified';

  // Optional server-provided concrete build metadata for display only. Keep it
  // to a short, plain provider identifier and never show it for an unverified
  // record or as a duplicate of the route/model label.
  const rawBuild = outerResult.response_model_build;
  const trimmedBuild =
    typeof rawBuild === 'string' ? rawBuild.trim() : '';
  const boundedBuild =
    trimmedBuild.length > 0 &&
    trimmedBuild.length <= 128 &&
    /^[A-Za-z0-9._:@/+~-]+$/.test(trimmedBuild)
      ? trimmedBuild
      : null;
  const responseModelBuild =
    identityVerified &&
    boundedBuild !== null &&
    boundedBuild !== model
      ? boundedBuild
      : null;

  return {
    category,
    model,
    provider,
    identityVerified,
    responseModelBuild,
  };
}

const getStepOutcomeLabel = (
  stepOutput: any
): { title: string; description: string; uncertain: boolean } | null => {
  const { providerAccepted, effectUncertain } =
    getConnectorOutcomeFlags(stepOutput);

  // An uncertain effect must never be presented as an accepted outcome, even
  // when the envelope also records provider_accepted=true.
  if (effectUncertain) {
    return {
      title: 'Effect uncertain',
      description:
        'Outcome uncertain: the provider may have processed this request. Check before retrying.',
      uncertain: true,
    };
  }

  if (providerAccepted) {
    return {
      title: 'Provider accepted',
      description:
        'The provider accepted the request. Final effect is not confirmed.',
      uncertain: false,
    };
  }

  return null;
};

// Normalize only the fields the workflow audit contract declares. Missing
// fields stay missing so the UI can show a neutral fallback instead of
// inventing sample history.
const normalizeWorkflowCorrections = (value: any): WorkflowCorrection[] => {
  if (!Array.isArray(value)) return [];
  return value.filter(isRecord).map((entry) => ({
    who: typeof entry.who === 'string' ? entry.who : undefined,
    when: typeof entry.when === 'string' ? entry.when : undefined,
    reason: typeof entry.reason === 'string' ? entry.reason : undefined,
    before_revision: entry.before_revision,
    after_revision: entry.after_revision,
  }));
};

// The contract field is `corrections`; accept the obvious history aliases so a
// persisted audit payload is not silently dropped if the server names the
// collection differently. An absent collection stays undefined so callers can
// distinguish "not returned" from "returned empty".
const getPersistedWorkflowCorrections = (
  data: any
): WorkflowCorrection[] | undefined => {
  if (!isRecord(data)) return undefined;
  const candidates = [
    data.corrections,
    data.correction_history,
    data.change_history,
  ];
  for (const candidate of candidates) {
    if (Array.isArray(candidate)) {
      return normalizeWorkflowCorrections(candidate);
    }
  }
  return undefined;
};

const formatCorrectionValue = (
  value: number | string | undefined
): string =>
  value === undefined || value === null || value === ''
    ? 'Unknown'
    : String(value);

// Builder node data is intentionally flat (label/service/action plus the
// action's parameter values), but older/other callers may also supply a nested
// `parameters` bag and/or a `config` object edited by NodeConfigSidebar.
const BUILDER_DATA_META_KEYS = new Set([
  'id',
  'label',
  'description',
  'service',
  'serviceId',
  'action',
  'config',
  'parameters',
  '_workflowId',
  '_analytics',
]);

// The execution engine reads these at the config root (not as action inputs),
// so they must survive a builder round-trip without being folded into
// `parameters`.
const ROOT_CONFIG_META_KEYS = new Set([
  'require_qualified_model',
  'event_subscription',
  'workspace_table_trigger',
  'continue_on_error',
  'timeout',
  'input_schema',
  'output_schema',
]);

const WORKSPACE_TABLE_TRIGGER_KEY = 'workspace_table_trigger';
const WORKSPACE_TABLE_TRIGGER_ACTION_ID = 'row_changed';
const WORKSPACE_TABLE_TRIGGER_ACTION_ALIASES = new Set([
  'row_changed',
  'row-changed',
  'rowchanged',
  'when_row_changes',
  'when-row-changes',
  'when_a_row_changes',
  'workspace_table.row_changed',
  'workspace-table.row_changed',
]);

const isWorkspaceTableTriggerNodeData = (data: any): boolean => {
  if (!isRecord(data)) return false;
  const nestedConfig = isRecord(data.config) ? data.config : {};
  const serviceCandidates = [
    data.serviceId,
    data.service,
    nestedConfig.serviceId,
    nestedConfig.service,
  ].filter((value): value is string => typeof value === 'string');
  const actionCandidates = [data.action, nestedConfig.action].filter(
    (value): value is string => typeof value === 'string'
  );
  const serviceMatches = serviceCandidates.some(
    (service) =>
      findNativePiece(service)?.id === 'workspace_table' ||
      findNativePieceTrigger(service, WORKSPACE_TABLE_TRIGGER_ACTION_ID)
  );
  const actionMatches = actionCandidates.some((action) => {
    const actionKey = action.trim().toLowerCase();
    return (
      WORKSPACE_TABLE_TRIGGER_ACTION_ALIASES.has(actionKey) ||
      serviceCandidates.some(
        (service) => Boolean(findNativePieceTrigger(service, action))
      )
    );
  });
  const nestedParameters = isRecord(nestedConfig.parameters)
    ? nestedConfig.parameters
    : {};
  const explicitParameters = isRecord(data.parameters) ? data.parameters : {};
  const hasTriggerConfig =
    isRecord(nestedConfig[WORKSPACE_TABLE_TRIGGER_KEY]) ||
    isRecord(data[WORKSPACE_TABLE_TRIGGER_KEY]) ||
    isRecord(nestedParameters[WORKSPACE_TABLE_TRIGGER_KEY]) ||
    isRecord(explicitParameters[WORKSPACE_TABLE_TRIGGER_KEY]);

  return Boolean(
    (serviceMatches && (actionMatches || hasTriggerConfig)) ||
      (!data.serviceId &&
        !data.service &&
        !data.action &&
        hasTriggerConfig)
  );
};

const getWorkspaceTableTriggerPayload = (
  data: any
): { table_id: string; event_type: string } | null => {
  if (!isRecord(data) || !isWorkspaceTableTriggerNodeData(data)) return null;
  const nestedConfig = isRecord(data.config) ? data.config : {};
  const nestedParameters = isRecord(nestedConfig.parameters)
    ? nestedConfig.parameters
    : {};
  const explicitParameters = isRecord(data.parameters) ? data.parameters : {};
  const candidates = [
    nestedConfig[WORKSPACE_TABLE_TRIGGER_KEY],
    data[WORKSPACE_TABLE_TRIGGER_KEY],
    nestedParameters[WORKSPACE_TABLE_TRIGGER_KEY],
    explicitParameters[WORKSPACE_TABLE_TRIGGER_KEY],
  ];
  for (const candidate of candidates) {
    if (isRecord(candidate)) {
      const tableId =
        typeof candidate.table_id === 'string' ? candidate.table_id : '';
      const eventType =
        typeof candidate.event_type === 'string' ? candidate.event_type : '';
      if (tableId || eventType) {
        return { table_id: tableId, event_type: eventType };
      }
    }
  }
  if (
    typeof data.table_id === 'string' ||
    typeof data.event_type === 'string'
  ) {
    return {
      table_id: typeof data.table_id === 'string' ? data.table_id : '',
      event_type:
        typeof data.event_type === 'string' ? data.event_type : '',
    };
  }
  return null;
};

const mergeParameterRecords = (
  ...sources: Array<Record<string, any> | undefined>
): Record<string, any> => {
  const merged: Record<string, any> = {};
  sources.forEach((source) => {
    if (!isRecord(source)) return;
    Object.keys(source).forEach((key) => {
      if (source[key] !== undefined) merged[key] = source[key];
    });
  });
  return merged;
};

const getBuilderNodeParameters = (data: any): Record<string, any> => {
  if (!isRecord(data)) return {};
  const isWorkspaceTableTrigger = isWorkspaceTableTriggerNodeData(data);

  const flat: Record<string, any> = {};
  Object.keys(data).forEach((key) => {
    if (
      !BUILDER_DATA_META_KEYS.has(key) &&
      !ROOT_CONFIG_META_KEYS.has(key) &&
      data[key] !== undefined &&
      !(
        isWorkspaceTableTrigger &&
        (key === 'table_id' || key === 'event_type')
      )
    ) {
      flat[key] = data[key];
    }
  });

  const explicitParameters = isRecord(data.parameters) ? data.parameters : {};
  const nestedConfig = isRecord(data.config) ? data.config : {};
  const nestedParameters = isRecord(nestedConfig.parameters)
    ? nestedConfig.parameters
    : {};
  const configFields: Record<string, any> = {};
  Object.keys(nestedConfig).forEach((key) => {
    if (
      key !== 'parameters' &&
      key !== 'service' &&
      key !== 'action' &&
      key !== 'description' &&
      !ROOT_CONFIG_META_KEYS.has(key)
    ) {
      configFields[key] = nestedConfig[key];
    }
  });

  // The nested config (edited most recently by the sidebar) wins over any
  // stale flat copies left on the node.
  const merged = mergeParameterRecords(
    flat,
    explicitParameters,
    nestedParameters,
    configFields
  );
  if (isWorkspaceTableTrigger) {
    // Internal table trigger configuration belongs at the node config root,
    // never inside action parameters.
    delete merged[WORKSPACE_TABLE_TRIGGER_KEY];
    delete merged.table_id;
    delete merged.event_type;
  }
  delete merged.require_qualified_model;
  return merged;
};

const getBuilderNodeService = (data: any): any =>
  isRecord(data?.config) && data.config.service !== undefined
    ? data.config.service
    : data?.service;

const getBuilderNodeAction = (data: any): any =>
  isRecord(data?.config) && data.config.action !== undefined
    ? data.config.action
    : data?.action;

// Native pieces are declared in the sidebar catalog. Only actions that expose
// input props need the builder's canonical service id when persisted: their
// config UI is rehydrated by looking the action up in that catalog. Actions
// without declared props, metadata, and external integrations keep the
// service value the builder supplied.
const getNativePieceActionWithProps = (
  service: any,
  action: any
): ReturnType<typeof findNativePieceAction> => {
  if (typeof service !== 'string' || typeof action !== 'string') {
    return undefined;
  }
  const nativeAction = findNativePieceAction(service, action);
  if (
    !nativeAction ||
    !isRecord(nativeAction.props) ||
    Object.keys(nativeAction.props).length === 0
  ) {
    return undefined;
  }
  return nativeAction;
};

const getNativeTriggerForNode = (service: any, trigger: any) => {
  if (typeof service !== 'string' || typeof trigger !== 'string') {
    return undefined;
  }
  return findNativePieceTrigger(service, trigger);
};

const getBuilderNodeCanonicalService = (
  data: any,
  action: any
): string | undefined => {
  const serviceId = isRecord(data) ? data.serviceId : undefined;
  const service = getBuilderNodeService(data);
  if (typeof action === 'string') {
    if (
      typeof serviceId === 'string' &&
      getNativePieceActionWithProps(serviceId, action)
    ) {
      return serviceId;
    }

    if (
      typeof serviceId === 'string' &&
      getNativeTriggerForNode(serviceId, action)
    ) {
      return findNativePiece(serviceId)?.id || serviceId;
    }

    if (
      typeof service === 'string' &&
      getNativePieceActionWithProps(service, action)
    ) {
      return service;
    }

    if (
      typeof service === 'string' &&
      getNativeTriggerForNode(service, action)
    ) {
      return findNativePiece(service)?.id || service;
    }
  }

  if (isWorkspaceTableTriggerNodeData(data)) {
    return 'workspace_table';
  }

  return undefined;
};

const getBuilderNodeDescription = (data: any): string =>
  data?.description ??
  (isRecord(data?.config) ? data.config.description : undefined) ??
  '';

const getBuilderNodeRootConfig = (data: any): Record<string, any> => {
  if (!isRecord(data)) return {};
  const nestedConfig = isRecord(data.config) ? data.config : {};
  const rootConfig: Record<string, any> = {};
  const isWorkspaceTableTrigger = isWorkspaceTableTriggerNodeData(data);
  ROOT_CONFIG_META_KEYS.forEach((key) => {
    if (isWorkspaceTableTrigger && key === 'event_subscription') return;
    if (nestedConfig[key] !== undefined) {
      rootConfig[key] = nestedConfig[key];
    } else if (data[key] !== undefined) {
      rootConfig[key] = data[key];
    }
  });
  if (isWorkspaceTableTrigger) {
    const trigger = getWorkspaceTableTriggerPayload(data);
    if (trigger) {
      rootConfig[WORKSPACE_TABLE_TRIGGER_KEY] = {
        table_id: trigger.table_id,
        event_type: trigger.event_type,
      };
    }
  }
  return rootConfig;
};

const builderNodeToSavedConfig = (data: any): Record<string, any> => {
  const isWorkspaceTableTrigger = isWorkspaceTableTriggerNodeData(data);
  const rawAction = getBuilderNodeAction(data);
  const action =
    rawAction !== undefined
      ? rawAction
      : isWorkspaceTableTrigger
        ? WORKSPACE_TABLE_TRIGGER_ACTION_ID
        : undefined;
  // The engine does an exact service lookup. For a declared native action with
  // props, persist the catalog's canonical service id instead of the
  // human-readable name the builder uses for display.
  const service =
    getBuilderNodeCanonicalService(data, action) ??
    (isWorkspaceTableTrigger ? 'workspace_table' : getBuilderNodeService(data));
  return {
    ...(service !== undefined ? { service } : {}),
    ...(action !== undefined ? { action } : {}),
    ...getBuilderNodeRootConfig(data),
    parameters: getBuilderNodeParameters(data),
  };
};

const savedNodeToBuilderNode = (node: WorkflowNodeDefinition): any => {
  const config = isRecord(node.config) ? node.config : {};
  const nestedParameters = isRecord(config.parameters) ? { ...config.parameters } : {};
  delete nestedParameters.require_qualified_model;
  const flatParameters: Record<string, any> = {};
  Object.keys(config).forEach((key) => {
    if (key !== 'parameters' && key !== 'service' && key !== 'action' && key !== 'description') {
      flatParameters[key] = config[key];
    }
  });

  let service = config.service ?? nestedParameters.service;
  let action = config.action ?? nestedParameters.action;
  const hasWorkspaceTableTriggerConfig =
    isRecord(config[WORKSPACE_TABLE_TRIGGER_KEY]) ||
    isRecord(nestedParameters[WORKSPACE_TABLE_TRIGGER_KEY]);
  if (node.type === 'trigger' && hasWorkspaceTableTriggerConfig) {
    if (service === undefined || service === null || service === '') {
      service = 'workspace_table';
    }
    if (action === undefined || action === null || action === '') {
      action = WORKSPACE_TABLE_TRIGGER_ACTION_ID;
    }
  }
  const description = node.description ?? config.description ?? '';
  // Persisted configs store the canonical service id for native actions with
  // props and native triggers. Mark the builder node with that id so its
  // catalog-driven config UI can still resolve the action after a reopen.
  let serviceId: string | undefined;
  if (
    typeof service === 'string' &&
    getNativePieceActionWithProps(service, action)
  ) {
    serviceId = service;
  } else if (
    hasWorkspaceTableTriggerConfig ||
    (typeof service === 'string' &&
      typeof action === 'string' &&
      getNativeTriggerForNode(service, action))
  ) {
    serviceId =
      (typeof service === 'string' ? findNativePiece(service)?.id : undefined) ||
      (typeof action === 'string' && typeof service === 'string'
        ? findNativePieceTrigger(service, action)
          ? findNativePiece(service)?.id
          : undefined
        : undefined);
    if (!serviceId && hasWorkspaceTableTriggerConfig) {
      serviceId = 'workspace_table';
    }
  }

  return {
    id: node.id,
    type: node.type,
    position: node.position || { x: 250, y: 0 },
    data: {
      ...mergeParameterRecords(nestedParameters, flatParameters),
      label: node.title ?? node.id,
      description,
      ...(service !== undefined ? { service } : {}),
      ...(serviceId !== undefined ? { serviceId } : {}),
      ...(action !== undefined ? { action } : {}),
    },
  };
};

const savedConnectionToBuilderEdge = (connection: WorkflowNodeConnection): any => {
  const edge: any = {
    id: connection.id,
    source: connection.source,
    target: connection.target,
    type: 'addStepEdge',
  };

  const originalData = isRecord((connection as any).data)
    ? (connection as any).data
    : undefined;
  const condition =
    typeof connection.condition === 'string'
      ? connection.condition
      : typeof originalData?.condition === 'string'
        ? originalData.condition
        : undefined;

  if (originalData || condition !== undefined) {
    edge.data = {
      ...(originalData || {}),
      ...(condition !== undefined ? { condition } : {}),
    };
  }
  return edge;
};

const builderEdgeToSavedConnection = (edge: any): WorkflowNodeConnection => {
  const connection: WorkflowNodeConnection = {
    id: edge.id,
    source: edge.source,
    target: edge.target,
  };
  const condition =
    typeof edge?.data?.condition === 'string'
      ? edge.data.condition
      : typeof edge?.condition === 'string'
        ? edge.condition
        : undefined;

  if (condition !== undefined) connection.condition = condition;
  return connection;
};

// Reusable "Topic routing" starter: a manual, trigger-less graph rooted at the
// native classifier. It is expressed in the same persisted node/connection
// shape as a saved workflow, then opened through the standard builder mappers
// below. Nothing is subscribed, executed, or sent until the user saves/runs it.
const TOPIC_ROUTING_STARTER_TEXT = 'A customer requests a copy of their invoice.';
const TOPIC_ROUTING_STARTER_CATEGORIES = ['billing', 'support'];

const buildTopicRoutingStarterDraft = (
  text: string = TOPIC_ROUTING_STARTER_TEXT
): { nodes: any[]; edges: any[] } => {
  const nodes: WorkflowNodeDefinition[] = [
    {
      id: 'classify',
      type: 'action',
      title: 'Classify topic',
      description: 'Sample text and categories are editable before saving.',
      position: { x: 250, y: 0 },
      config: {
        service: 'ai',
        action: 'classify_text',
        parameters: {
          text,
          categories: [...TOPIC_ROUTING_STARTER_CATEGORIES],
        },
      },
      connections: [],
    },
    {
      id: 'notify-matched',
      type: 'action',
      title: 'Notify topic matched',
      description: 'Self-notify when the topic matches a category.',
      position: { x: 40, y: 220 },
      config: {
        service: 'workflow_notification',
        action: 'notify_caller',
        parameters: {
          title: 'Topic matched',
          message:
            'Topic matched: a classified message is ready for follow-up.',
        },
      },
      connections: [],
    },
    {
      id: 'notify-unmatched',
      type: 'action',
      title: 'Notify no topic match',
      description: 'Self-notify when no topic matches.',
      position: { x: 460, y: 220 },
      config: {
        service: 'workflow_notification',
        action: 'notify_caller',
        parameters: {
          title: 'Review unmatched topic',
          message:
            'No topic matched: a classified message needs manual review.',
        },
      },
      connections: [],
    },
  ];

  const connections: WorkflowNodeConnection[] = [
    {
      id: 'edge-classify-matched',
      source: 'classify',
      target: 'notify-matched',
      condition: '${classify.result.result.matched}',
    },
    {
      id: 'edge-classify-unmatched',
      source: 'classify',
      target: 'notify-unmatched',
      condition: 'not ${classify.result.result.matched}',
    },
  ];

  return {
    nodes: nodes.map(savedNodeToBuilderNode),
    edges: connections.map(savedConnectionToBuilderEdge),
  };
};

interface WorkflowExecution {
  execution_id: string;
  workflow_id: string;
  status: "pending" | "running" | "completed" | "failed" | "cancelled" | "paused";
  start_time: string;
  end_time?: string;
  current_step: number;
  total_steps: number;
  trigger_data?: Record<string, any>;
  results?: Record<string, any>;
  errors?: string[];
  has_errors?: boolean;
  // Optional backend hint for non-event receipts, e.g. "manual_graph".
  receipt_kind?: string;
  // Top-level hint for a failed event run that stopped after a possible effect.
  requires_reconciliation?: boolean;
}

interface ServiceInfo {
  name: string;
  actions: string[];
  description: string;
}

import WorkflowBuilder from "./Automations/WorkflowBuilder";
import {
  findNativePiece,
  findNativePieceAction,
  findNativePieceTrigger,
} from "./Automations/PiecesSidebar";
import { extractApiErrorMessage } from "@/lib/api-error";
import { useUserRole } from "@/lib/user-role";


const WorkflowAutomation: React.FC<{ triggerNew?: number }> = ({ triggerNew }) => {
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowDefinition[]>([]);
  const [executions, setExecutions] = useState<WorkflowExecution[]>([]);
  const [services, setServices] = useState<Record<string, ServiceInfo>>({});
  const [selectedTemplate, setSelectedTemplate] =
    useState<WorkflowTemplate | null>(null);
  const [selectedWorkflow, setSelectedWorkflow] =
    useState<WorkflowDefinition | null>(null);
  const [activeExecution, setActiveExecution] =
    useState<WorkflowExecution | null>(null);
  const [loading, setLoading] = useState(true);
  const [executing, setExecuting] = useState(false);
  const [formData, setFormData] = useState<Record<string, any>>({});
  const [activeTab, setActiveTab] = useState("templates");
  const [viewMode, setViewMode] = useState<"classic" | "builder">("classic");

  // Modal states
  const [isTemplateModalOpen, setIsTemplateModalOpen] = useState(false);
  const [isExecutionModalOpen, setIsExecutionModalOpen] = useState(false);
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const [isResumeModalOpen, setIsResumeModalOpen] = useState(false);
  const [resumeExecutionId, setResumeExecutionId] = useState<string | null>(null);
  const [exportingExecution, setExportingExecution] = useState(false);
  const [exportExecutionError, setExportExecutionError] = useState<string | null>(null);
  const [receiptEditLoading, setReceiptEditLoading] = useState(false);

  const [builderInitialData, setBuilderInitialData] = useState<any>(null); // For AI generated workflows
  const [genPrompt, setGenPrompt] = useState("");
  // Same-ID editing is explicit: a workflow opened with the card Edit action is
  // updated in place, while fresh/AI/template/Run-to-builder paths stay creates.
  const [editingWorkflowId, setEditingWorkflowId] = useState<string | null>(null);
  const [editingRevision, setEditingRevision] = useState<number | string | null>(null);
  const [changeHistory, setChangeHistory] = useState<WorkflowCorrection[]>([]);
  const [savingWorkflow, setSavingWorkflow] = useState(false);
  const [builderSaveError, setBuilderSaveError] = useState<string | null>(null);
  const [builderSaveConflict, setBuilderSaveConflict] = useState(false);
  const [draftWorkflowName, setDraftWorkflowName] = useState("");
  const [builderLoadKey, setBuilderLoadKey] = useState(0);
  const [savedDraftRecovery, setSavedDraftRecovery] = useState<string | null>(
    null
  );
  const saveInFlightRef = useRef(false);
  const editSessionRef = useRef(0);
  const receiptEditInFlightRef = useRef(false);
  const allowNamedDraftSaveRef = useRef(false);
  const savedDraftRecoveryRef = useRef(false);
  // A named draft adopts its new editing id without remounting the builder.
  const adoptedDraftWorkflowIdRef = useRef<string | null>(null);

  const clearSavedDraftRecovery = useCallback(() => {
    savedDraftRecoveryRef.current = false;
    setSavedDraftRecovery(null);
    adoptedDraftWorkflowIdRef.current = null;
  }, []);

  // [Lesson 3] Time-Travel State
  const [isForkModalOpen, setIsForkModalOpen] = useState(false);
  const [forkStepId, setForkStepId] = useState<string | null>(null);
  const [forkVariables, setForkVariables] = useState<Record<string, any>>({});
  // [Lesson 3] UX: Raw string state for editable text area
  const [forkVariablesJson, setForkVariablesJson] = useState<string>("{}");
  const { toast } = useToast();
  // Authoring workflow definitions (new drafts, editing, and saving) is a
  // team-lead+ (supervisor) capability enforced by the backend. Resolve the
  // role through cookie auth as well as bearer tokens so API-first sessions get
  // the same gate. This is UX gating only: viewing workflows, running them, and
  // inspecting executions stay available to members without inviting a 403.
  const { isSupervisor } = useUserRole({ allowCookieAuth: true });
  const canAuthorWorkflows = isSupervisor;

  // Shared reset for any fresh, unsaved builder draft. It intentionally keeps
  // the existing Create Workflow semantics (new create, no selected workflow)
  // and performs no network activity.
  const startFreshBuilderDraft = (initialData: any = null) => {
    if (!canAuthorWorkflows) return;
    editSessionRef.current += 1;
    clearSavedDraftRecovery();
    setEditingWorkflowId(null);
    setEditingRevision(null);
    setChangeHistory([]);
    setBuilderSaveError(null);
    setBuilderSaveConflict(false);
    setDraftWorkflowName("");
    setBuilderInitialData(initialData);
    setSelectedWorkflow(null);
    setViewMode('builder');
  };

  const handleGenerativeCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canAuthorWorkflows || !genPrompt.trim()) return;

    setLoading(true);
    // Mock AI Generation Logic
    // In real app, this would call an LLM endpoint
    setTimeout(() => {
      const generatedNodes = [
        { id: '1', type: 'trigger', position: { x: 250, y: 0 }, data: { label: 'Start: ' + genPrompt.substring(0, 15) + '...', integration: 'Webhook' } },
        { id: '2', type: 'ai_node', position: { x: 250, y: 200 }, data: { label: 'Process Request', prompt: 'Analyze: ' + genPrompt } },
        { id: '3', type: 'action', position: { x: 250, y: 400 }, data: { service: 'Slack', action: 'Notify User' } }
      ];
      const generatedEdges = [
        { id: 'e1-2', source: '1', target: '2' },
        { id: 'e2-3', source: '2', target: '3' }
      ];

      editSessionRef.current += 1;
      clearSavedDraftRecovery();
      setEditingWorkflowId(null);
      setEditingRevision(null);
      setChangeHistory([]);
      setBuilderSaveError(null);
      setBuilderSaveConflict(false);
      setDraftWorkflowName("");
      setBuilderInitialData({ nodes: generatedNodes, edges: generatedEdges });
      setViewMode("builder");
      toast({ title: "Workflow Generated", description: "AI created a draft workflow based on your prompt." });
      setLoading(false);
      setGenPrompt("");
    }, 1000);
  };

  const fetchTemplates = useCallback(async () => {
    try {
      const token = localStorage.getItem('auth_token');
      const response = await fetch("/api/workflow-templates/", {
        headers: {
          ...(token ? { 'Authorization': `Bearer ${token}` } : {})
        }
      }); // Fixed endpoint with trailing slash
      if (response.ok) {
        const data = await response.json();
        // The API returns the list directly, not { success: true, templates: ... }
        // Also map template_id -> id for frontend compatibility
        const mapped = Array.isArray(data) ? data.map((t: any) => ({
          ...t,
          id: t.template_id
        })) : [];
        setTemplates(mapped);
      }
    } catch (e) {
      console.error("Failed to fetch templates", e);
    }
  }, []);

  const fetchWorkflows = useCallback(async () => {
    try {
      const response = await fetch("/api/v1/workflows/workflows");
      const data = await response.json();
      // The v1 endpoint returns List[WorkflowDefinition] directly (not {success, workflows}).
      setWorkflows(Array.isArray(data) ? data : (data.workflows || []));
    } catch (e) {
      console.error("Failed to fetch workflows", e);
    }
  }, []);

  const fetchExecutions = useCallback(async () => {
    try {
      const response = await fetch("/api/v1/workflow-ui/executions");
      const data = await response.json();
      if (data.success) {
        setExecutions(data.executions);
      }
    } catch (e) {
      console.error("Failed to fetch executions", e);
    }
  }, []);

  const fetchServices = useCallback(async () => {
    try {
      const response = await fetch("/api/v1/workflow-ui/services");
      const data = await response.json();
      if (data.success) {
        setServices(data.services);
      }
    } catch (e) {
      console.error("Failed to fetch services", e);
    }

  }, []);

  const fetchWorkflowData = useCallback(async () => {
    try {
      setLoading(true);
      await Promise.all([
        fetchTemplates(),
        fetchWorkflows(),
        fetchExecutions(),
        fetchServices(),
      ]);
    } catch (error) {
      console.error("Error fetching workflow data:", error);
      toast({
        title: "Error",
        description: "Failed to load workflow data",
        variant: "error",
      });
    } finally {
      setLoading(false);
    }
  }, [fetchTemplates, fetchWorkflows, fetchExecutions, fetchServices, toast]);

  const router = useRouter();
  const routerRef = useRef(router);
  routerRef.current = router;
  const draft = router.query.draft;

  useEffect(() => {
    fetchWorkflowData();
  }, [fetchWorkflowData]);

  useEffect(() => {
    if (!canAuthorWorkflows) return;
    if (triggerNew && triggerNew > 0) {
      editSessionRef.current += 1;
      clearSavedDraftRecovery();
      setEditingWorkflowId(null);
      setEditingRevision(null);
      setChangeHistory([]);
      setBuilderSaveError(null);
      setBuilderSaveConflict(false);
      setDraftWorkflowName("");
      setBuilderInitialData(null);
      setSelectedWorkflow(null);
      setViewMode('builder');
    }
  }, [triggerNew, canAuthorWorkflows, clearSavedDraftRecovery]);

  useEffect(() => {
    if (!canAuthorWorkflows) return;
    if (draft) {
      try {
        const draftData = JSON.parse(draft as string);
        editSessionRef.current += 1;
        clearSavedDraftRecovery();
        setEditingWorkflowId(null);
        setEditingRevision(null);
        setChangeHistory([]);
        setBuilderSaveError(null);
        setBuilderSaveConflict(false);
        setDraftWorkflowName("");
        setBuilderInitialData(draftData);
        setViewMode("builder");
        toast({ title: "Draft Loaded", description: "Loaded workflow from chat." });
        // Clean URL
        routerRef.current.replace('/automation', undefined, { shallow: true });
      } catch (e) {
        console.error("Failed to parse draft", e);
      }
    }
  }, [draft, toast, canAuthorWorkflows, clearSavedDraftRecovery]);

  useEffect(() => {
    const hasRunning = executions.some(e => e.status === 'running');
    if (isExecutionModalOpen || hasRunning) {
      const interval = setInterval(fetchExecutions, 2000);
      return () => clearInterval(interval);
    }
  }, [isExecutionModalOpen, executions, fetchExecutions]);

  useEffect(() => {
    if (activeExecution) {
      const updated = executions.find(e => e.execution_id === activeExecution.execution_id);
      if (updated && JSON.stringify(updated) !== JSON.stringify(activeExecution)) {
        setActiveExecution(updated);
      }
    }
  }, [activeExecution, executions]);

  const handleBuilderSave = async (
    builderData: { nodes: any[]; edges: any[] },
    saveOptions?: { reason?: string; saveAsDraft?: boolean } | string
  ) => {
    if (!canAuthorWorkflows) return;
    if (savedDraftRecoveryRef.current) {
      setBuilderSaveError(
        "Reopen the saved draft from My Workflows before saving again."
      );
      return;
    }
    // A pending save must not be duplicated by a second click or a second
    // callback from the canvas.
    if (saveInFlightRef.current) return;
    saveInFlightRef.current = true;

    const editSession = editSessionRef.current;
    const isSameIdEdit = Boolean(editingWorkflowId);
    const requestId = editingWorkflowId;
    const requestRevision = editingRevision;
    const reason =
      (typeof saveOptions === 'string'
        ? saveOptions
        : saveOptions?.reason || ''
      ).trim() || 'Updated via Visual Builder';
    const requestedDraftSave =
      typeof saveOptions === 'object' &&
      saveOptions !== null &&
      saveOptions.saveAsDraft === true;

    try {
      setSavingWorkflow(true);
      setBuilderSaveError(null);
      setBuilderSaveConflict(false);
      const generatedName = `Visual Workflow ${new Date().toLocaleTimeString()}`;

      // Persist to the REAL workflow store. Existing visual workflows loaded
      // from the card Edit action are updated in place with PUT on that exact
      // resource (optimistic revision); fresh/AI/template/Run-to-builder paths
      // keep using the create endpoint.
      const token = localStorage.getItem('auth_token');
      const nodes = (builderData.nodes || []).map((n: any) => ({
        id: n.id,
        type: n.type,
        title: n.data?.label || n.id,
        description: getBuilderNodeDescription(n.data),
        position: n.position || { x: 0, y: 0 },
        config: builderNodeToSavedConfig(n.data),
        connections: [] as WorkflowNodeConnection[],
      }));
      const connections = (builderData.edges || []).map(builderEdgeToSavedConnection);

      // A reused graph is passed through `initialData` from `selectedWorkflow`
      // (without a separate draft). In that case preserve the persisted
      // workflow settings exactly; a fresh canvas keeps the safe defaults.
      const reusingSavedGraph = Boolean(selectedWorkflow) && !builderInitialData;
      // The named disabled draft path exists only for brand-new work. Existing
      // same-ID edits and reused saved graphs keep their persisted settings.
      // Read availability from the ref so even a stale handler cannot turn a
      // draft request into a normal save after the builder state changed.
      const savingAsDraft =
        requestedDraftSave &&
        allowNamedDraftSaveRef.current &&
        !isSameIdEdit &&
        !reusingSavedGraph;
      if (requestedDraftSave && !savingAsDraft) {
        setBuilderSaveError("Draft saving is only available for new workflows.");
        return;
      }
      const namedDraft = draftWorkflowName.trim();
      if (savingAsDraft && !namedDraft) {
        setBuilderSaveError("Enter a name for this draft.");
        return;
      }
      const savedTriggers = savingAsDraft
        ? []
        : reusingSavedGraph && Array.isArray(selectedWorkflow?.triggers)
          ? selectedWorkflow!.triggers
          : [];
      const savedEnabled = savingAsDraft
        ? false
        : reusingSavedGraph && typeof selectedWorkflow?.enabled === 'boolean'
          ? selectedWorkflow!.enabled
          : true;
      const savedName = isSameIdEdit
        ? selectedWorkflow?.name || generatedName
        : savingAsDraft
          ? namedDraft
          : generatedName;
      const savedDescription = isSameIdEdit
        ? selectedWorkflow?.description || ''
        : "Created via Visual Builder";
      const savedVersion = isSameIdEdit
        ? selectedWorkflow?.version || "1.0"
        : "1.0";

      const payload: Record<string, any> = {
        ...(isSameIdEdit
          ? { revision: requestRevision, reason }
          : {}),
        name: savedName,
        description: savedDescription,
        version: savedVersion,
        nodes,
        connections,
        triggers: savedTriggers,
        enabled: savedEnabled,
      };

      const url = isSameIdEdit
        ? `/api/v1/workflows/workflows/${encodeURIComponent(requestId!)}`
        : "/api/v1/workflows/workflows";
      const response = await fetch(url, {
        method: isSameIdEdit ? "PUT" : "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));

      // Do not let a late response from an older edit session replace the
      // workflow the user is currently editing, including unsaved new drafts.
      if (editSession !== editSessionRef.current) return;

      if (isSameIdEdit && response.status === 409) {
        // Keep the builder and its unsaved local graph mounted; the user must
        // explicitly reload the newer persisted revision before retrying.
        setBuilderSaveError(
          "This workflow changed elsewhere. Your local changes are still here."
        );
        setBuilderSaveConflict(true);
        toast({
          title: "Reload required",
          description:
            "This workflow changed elsewhere. Reload the latest version before saving again.",
          variant: "error",
        });
        return;
      }

      if (
        response.status === 400 &&
        typeof data.detail === 'string' &&
        data.detail.trim()
      ) {
        // Surface validation details without discarding the local graph. The
        // user can correct the highlighted inputs and save again.
        setBuilderSaveError(data.detail);
        toast({
          title: "Check workflow inputs",
          description: data.detail,
          variant: "error",
        });
        return;
      }

      if (!response.ok) {
        throw new Error(extractApiErrorMessage(data, "Failed to save", response.status));
      }

      const savedId = isSameIdEdit ? data.id || requestId : data.id;
      const nextRevision =
        data.revision !== undefined ? data.revision : requestRevision;
      const hasUsableDraftId =
        typeof savedId === 'string' && savedId.trim().length > 0;
      const hasUsableDraftRevision =
        (typeof nextRevision === 'string' &&
          nextRevision.trim().length > 0) ||
        (typeof nextRevision === 'number' && Number.isFinite(nextRevision));
      const draftNeedsRecovery =
        savingAsDraft && (!hasUsableDraftId || !hasUsableDraftRevision);

      if (savedId || draftNeedsRecovery) {
        const responseCorrections = getPersistedWorkflowCorrections(data);
        const persistedCorrections =
          responseCorrections ?? selectedWorkflow?.corrections;
        if (!draftNeedsRecovery) {
          if (isSameIdEdit || savingAsDraft) {
            setEditingWorkflowId(savedId);
            setEditingRevision(nextRevision);
            if (savingAsDraft) {
              setBuilderInitialData(null);
              adoptedDraftWorkflowIdRef.current = savedId;
            }
          }
          // The PUT response carries the authoritative persisted corrections.
          // Only replace the visible history when the server actually returned
          // them; a missing field must not erase real audit data.
          if (responseCorrections !== undefined) {
            setChangeHistory(responseCorrections);
          }
        }

        toast({
          title: isSameIdEdit
            ? "Workflow Updated"
            : savingAsDraft
              ? "Draft Saved"
              : "Workflow Saved",
          description: isSameIdEdit
            ? "Your workflow changes have been saved."
            : savingAsDraft
              ? "Your named draft was saved disabled without a schedule."
              : "Your visual workflow has been saved to the database.",
        });

        if (isSameIdEdit || savingAsDraft) {
          if (savingAsDraft) allowNamedDraftSaveRef.current = false;
          if (draftNeedsRecovery) {
            // The create succeeded, but without a usable id/revision it cannot
            // safely enter the revision-bound editor. Lock further saves so a
            // retry cannot create a duplicate, and direct the user to reopen it
            // through the existing My Workflows list/edit flow.
            savedDraftRecoveryRef.current = true;
            setSavedDraftRecovery(data.name || namedDraft);
          }
          // Refresh the list without unmounting the builder. The local save is
          // already authoritative, so it does not need to wait for the list.
          void fetchWorkflows();
        } else {
          await fetchWorkflowData(); // Refresh list — now includes the new workflow
        }

        if (draftNeedsRecovery) return;

        // Update current selected workflow so builder has the ID, revision and
        // graph/settings needed for a subsequent round-trip save.
        const responseNodes = Array.isArray(data.nodes) ? data.nodes : nodes;
        const responseConnections = Array.isArray(data.connections)
          ? data.connections
          : connections;
        const newWorkflow = {
          ...(selectedWorkflow || {}),
          id: savedId,
          name: data.name || savedName,
          description: data.description || savedDescription,
          version: data.version || savedVersion,
          revision: isSameIdEdit || savingAsDraft ? nextRevision : data.revision,
          steps: nodes.map((n: any) => ({
            id: n.id,
            name: n.title,
            type: n.type,
            service: n.config?.service,
            action: n.config?.action,
            parameters: n.config,
          })),
          input_schema: selectedWorkflow?.input_schema || {},
          created_at: selectedWorkflow?.created_at || new Date().toISOString(),
          updated_at: data.updated_at || new Date().toISOString(),
          nodes: responseNodes,
          connections: responseConnections,
          // The values we just sent are the persisted values; only accept a
          // response field when it is actually present.
          triggers: Array.isArray(data.triggers) ? data.triggers : savedTriggers,
          enabled:
            typeof data.enabled === 'boolean' ? data.enabled : savedEnabled,
          corrections: persistedCorrections,
        };
        setSelectedWorkflow(newWorkflow as WorkflowDefinition);
      } else {
        throw new Error(extractApiErrorMessage(data, "Failed to save"));
      }
    } catch (e) {
      console.error("Save error", e);
      toast({ title: "Error", description: "Failed to save workflow", variant: "error" });
    } finally {
      saveInFlightRef.current = false;
      setSavingWorkflow(false);
    }
  };

  const handleTemplateSelect = (template: WorkflowTemplate) => {
    setSelectedTemplate(template);
    setFormData({});
    setIsTemplateModalOpen(true);
  };

  const loadWorkflowForEditing = async (
    workflow: WorkflowDefinition,
    options?: { requireCanEdit?: boolean; apply?: boolean }
  ): Promise<WorkflowDefinition> => {
    const token = localStorage.getItem('auth_token');
    const response = await fetch(
      `/api/v1/workflows/workflows/${encodeURIComponent(workflow.id)}`,
      {
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
      }
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(
        extractApiErrorMessage(data, "Failed to load workflow", response.status)
      );
    }

    const persistedCorrections = getPersistedWorkflowCorrections(data);
    const loadedCorrections =
      persistedCorrections ??
      normalizeWorkflowCorrections(workflow.corrections);
    // The detail response is authoritative for capability; a list projection
    // hint must never bypass a fresh read-only response.
    const freshCanEdit = isRecord(data) ? data.can_edit : undefined;
    const loaded: WorkflowDefinition = {
      ...workflow,
      ...data,
      id: data.id || workflow.id,
      revision: data.revision ?? workflow.revision,
      can_edit:
        typeof freshCanEdit === 'boolean' ? freshCanEdit : undefined,
      corrections: loadedCorrections,
    };

    if (options?.requireCanEdit && loaded.can_edit !== true) {
      throw new Error("Workflow is no longer editable");
    }

    if (options?.apply !== false) {
      editSessionRef.current += 1;
      clearSavedDraftRecovery();
      setBuilderInitialData(null);
      setSelectedWorkflow(loaded);
      setEditingWorkflowId(loaded.id);
      setEditingRevision(loaded.revision ?? null);
      setChangeHistory(loadedCorrections);
      setBuilderSaveError(null);
      setBuilderSaveConflict(false);
      setDraftWorkflowName("");
      setBuilderLoadKey((key) => key + 1);
      setViewMode("builder");
    }
    return loaded;
  };

  const handleWorkflowEdit = async (
    workflow: WorkflowDefinition,
    options?: { requireFreshCanEdit?: boolean; usePageLoading?: boolean }
  ): Promise<boolean> => {
    if (!canAuthorWorkflows) return false;
    const usePageLoading = options?.usePageLoading !== false;
    const requireFreshCanEdit = options?.requireFreshCanEdit === true;
    // Step-based / template-derived workflows keep the canonical route editor.
    // Ordinary node-based (visual) workflows edit in place with the same ID.
    if (!Array.isArray(workflow.nodes) || workflow.created_from_template) {
      try {
        if (requireFreshCanEdit) {
          const loaded = await loadWorkflowForEditing(workflow, {
            requireCanEdit: true,
            apply: false,
          });
          const navigated = await router.push(
            `/workflows/editor/${loaded.created_from_template || loaded.id}`
          );
          return navigated !== false;
        }
        const navigated = await router.push(
          `/workflows/editor/${workflow.created_from_template || workflow.id}`
        );
        return navigated !== false;
      } catch (error) {
        console.error("Failed to open workflow editor", error);
        toast({
          title: "Error",
          description: "Failed to open workflow editor",
          variant: "error",
        });
        return false;
      }
    }

    // Invalidate any save still in flight for a previous edit session.
    editSessionRef.current += 1;
    try {
      if (usePageLoading) setLoading(true);
      await loadWorkflowForEditing(workflow, {
        requireCanEdit: requireFreshCanEdit,
      });
      return true;
    } catch (error) {
      console.error("Failed to load workflow for editing", error);
      toast({
        title: "Error",
        description: "Failed to load workflow",
        variant: "error",
      });
      return false;
    } finally {
      if (usePageLoading) setLoading(false);
    }
  };

  const handleReloadWorkflowEdit = async () => {
    if (!editingWorkflowId) return;
    // Invalidate any save still in flight before replacing the local graph.
    editSessionRef.current += 1;
    const base =
      selectedWorkflow ||
      ({
        id: editingWorkflowId,
        name: "",
        description: "",
        steps: [],
        input_schema: {},
        created_at: "",
        updated_at: "",
      } as WorkflowDefinition);

    try {
      setSavingWorkflow(true);
      await loadWorkflowForEditing(base);
    } catch (error) {
      console.error("Failed to reload workflow", error);
      toast({
        title: "Error",
        description: "Failed to reload workflow",
        variant: "error",
      });
    } finally {
      setSavingWorkflow(false);
    }
  };

  const handleWorkflowSelect = (workflow: WorkflowDefinition) => {
    editSessionRef.current += 1;
    clearSavedDraftRecovery();
    setEditingWorkflowId(null);
    setEditingRevision(null);
    setChangeHistory([]);
    setBuilderSaveError(null);
    setBuilderSaveConflict(false);
    setDraftWorkflowName("");
    setSelectedWorkflow(workflow);
    setFormData({});
    setIsCreateModalOpen(true);
  };

  const handleExecuteWorkflow = async (
    workflowId: string,
    inputData: Record<string, any> = {},
  ) => {
    try {
      setExecuting(true);
      const token = localStorage.getItem('auth_token');
      const response = await fetch(
        `/api/v1/workflows/workflows/${workflowId}/execute`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
          },
          body: JSON.stringify(inputData),
        }
      );

      const data = await response.json();
      if (data.execution_id) {
        const status = String(data.status || "");
        const titles: Record<string, string> = {
          waiting_approval: "Waiting for Approval",
          completed: "Workflow Completed",
          failed: "Workflow Failed",
          running: "Workflow Started",
        };
        toast({
          title: titles[status] || "Execution Recorded",
          description: status === "waiting_approval"
            ? `Execution ${data.execution_id} is waiting for approval; no later step ran.`
            : `Execution ${data.execution_id} — status: ${status || "unknown"}`,
        });

        // Refresh executions list
        await fetchExecutions();

        // Show execution details
        setActiveExecution(data);
        setIsExecutionModalOpen(true);
      } else {
        throw new Error(extractApiErrorMessage(data, "Failed to execute workflow", response.status));
      }
    } catch (error) {
      console.error("Error executing workflow:", error);
      toast({
        title: "Error",
        description: error instanceof Error ? error.message : "Failed to execute workflow",
        variant: "error",
      });
    } finally {
      setExecuting(false);
    }
  };

  const handleExportExecution = async () => {
    if (!activeExecution || exportingExecution) return;
    const executionId = activeExecution.execution_id;
    setExportExecutionError(null);
    setExportingExecution(true);
    try {
      const token = localStorage.getItem("auth_token");
      const response = await fetch(
        `/api/v1/workflows/workflows/executions/${encodeURIComponent(executionId)}/export`,
        {
          method: "GET",
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        }
      );
      if (!response.ok) {
        let message = `Export failed (HTTP ${response.status})`;
        try {
          const data = await response.json();
          const detail = data?.detail;
          if (detail && typeof detail === 'object') {
            message = detail.message || detail.error || message;
          } else {
            message = extractApiErrorMessage(data, message, response.status);
          }
        } catch {
          // non-JSON refusal
        }
        setExportExecutionError(message);
        return;
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const match = /filename="?([^";]+)"?/i.exec(disposition);
      const fallback = `workflow-${String(activeExecution.workflow_id || "workflow").replace(/[^A-Za-z0-9_-]+/g, "-").slice(0, 48)}-execution-${String(executionId).replace(/[^A-Za-z0-9_-]+/g, "-").slice(0, 48)}.json`;
      const filename = (match?.[1] || fallback)
        .replace(/[\\/:*?"<>|\r\n]+/g, "_")
        .slice(0, 160);
      const url = window.URL.createObjectURL(blob);
      const link = window.document.createElement("a");
      link.href = url;
      link.download = filename;
      link.rel = "noopener";
      window.document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
      toast({
        title: "Results downloaded",
        description: filename,
      });
    } catch (error) {
      setExportExecutionError(
        error instanceof Error
          ? error.message
          : "The execution result could not be downloaded. Refresh and retry."
      );
    } finally {
      setExportingExecution(false);
    }
  };

  const handleCancelExecution = async (executionId: string) => {
    try {
      const response = await fetch(
        `/api/v1/workflow-ui/executions/${executionId}/cancel`,
        {
          method: "POST",
        },
      );

      const data = await response.json();
      if (data.success) {
        toast({
          title: "Execution Cancelled",
          description: `Execution ${executionId} has been cancelled`,
        });
        await fetchExecutions();
      } else {
        throw new Error(extractApiErrorMessage(data, "Failed to cancel execution", response.status));
      }
    } catch (error) {
      console.error("Error cancelling execution:", error);
      toast({
        title: "Error",
        description: "Failed to cancel execution",
        variant: "error",
      });
    }
  };

  const handleResumeWorkflow = async (
    executionId: string,
    inputs: Record<string, any> = {}
  ) => {
    try {
      setExecuting(true);
      const response = await fetch(
        `/api/v1/workflows/workflows/${executionId}/resume`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify(inputs),
        }
      );

      const data = await response.json();
      if (data.status === "resumed") {
        toast({
          title: "Execution Resumed",
          description: `Execution ${executionId} has been resumed`,
        });
        await fetchExecutions();
        setIsResumeModalOpen(false);
        setResumeExecutionId(null);
      } else {
        throw new Error(extractApiErrorMessage(data, "Failed to resume execution", response.status));
      }
    } catch (error) {
      console.error("Error resuming execution:", error);
      toast({
        title: "Error",
        description: "Failed to resume execution",
        variant: "error",
      });
    } finally {
      setExecuting(false);
    }
  };

  // [Lesson 3] Time-Travel / Fork Handler
  const handleForkWorkflow = async (stepId?: string, variables?: Record<string, any>) => {
    const targetStepId = stepId || forkStepId;
    const targetVariables = variables || forkVariables;

    if (!activeExecution || !targetStepId) return;

    try {
      setExecuting(true);
      const token = localStorage.getItem('auth_token');
      const response = await fetch(
        `/api/time-travel/workflows/${activeExecution.execution_id}/fork`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({
            step_id: targetStepId,
            new_variables: targetVariables
          }),
        }
      );

      const data = await response.json();
      if (response.ok) {
        toast({
          title: "Timeline Forked! 🌌",
          description: `Created parallel universe: ${data.new_execution_id}`,
        });
        await fetchExecutions(); // Refresh list
        setIsForkModalOpen(false);
        setIsExecutionModalOpen(false); // Close details
      } else {
        throw new Error(extractApiErrorMessage(data, "Fork failed", response.status));
      }
    } catch (error) {
      console.error("Fork Error:", error);
      toast({
        title: "Time-Travel Failed",
        description: "Could not fork timeline.",
        variant: "error",
      });
    } finally {
      setExecuting(false);
    }
  };
  const handleFormChange = (field: string, value: any) => {
    setFormData((prev) => ({
      ...prev,
      [field]: value,
    }));
  };

  const renderServiceIcon = (service: string) => {
    const iconClass = "w-4 h-4 mr-2";
    switch (service) {
      case "calendar":
        return <Clock className={`${iconClass} text-blue-500`} />;
      case "tasks":
        return <CheckCircle className={`${iconClass} text-green-500`} />;
      case "messages":
        return <MessageSquare className={`${iconClass} text-purple-500`} />;
      case "email":
        return <Mail className={`${iconClass} text-red-500`} />;
      case "documents":
        return <Paperclip className={`${iconClass} text-orange-500`} />;
      case "asana":
      case "trello":
      case "notion":
        return <LayoutIcon className={`${iconClass} text-teal-500`} />;
      case "dropbox":
        return <ChevronDown className={`${iconClass} text-blue-500`} />;
      default:
        return <Settings className={`${iconClass} text-gray-500 dark:text-gray-400`} />;
    }
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case "completed":
        return "bg-green-500 hover:bg-green-600";
      case "running":
        return "bg-blue-500 hover:bg-blue-600";
      case "failed":
        return "bg-red-500 hover:bg-red-600";
      case "cancelled":
        return "bg-orange-500 hover:bg-orange-600";
      case "pending":
        return "bg-yellow-500 hover:bg-yellow-600";
      case "paused":
        return "bg-amber-500 hover:bg-amber-600";
      default:
        return "bg-gray-500 hover:bg-gray-600";
    }
  };

  const renderInputField = (field: string, schema: any) => {
    const fieldSchema = schema.properties[field];
    const isRequired = schema.required?.includes(field);

    switch (fieldSchema.type) {
      case "string":
        if (fieldSchema.format === "email") {
          return (
            <div key={field} className="space-y-2">
              <Label htmlFor={field}>
                {fieldSchema.title} {isRequired && "*"}
              </Label>
              <Input
                id={field}
                type="email"
                value={formData[field] || ""}
                onChange={(e) => handleFormChange(field, e.target.value)}
                placeholder={fieldSchema.title}
                required={isRequired}
              />
              {fieldSchema.description && (
                <p className="text-sm text-gray-500 dark:text-gray-400">
                  {fieldSchema.description}
                </p>
              )}
            </div>
          );
        } else if (fieldSchema.format === "date") {
          return (
            <div key={field} className="space-y-2">
              <Label htmlFor={field}>
                {fieldSchema.title} {isRequired && "*"}
              </Label>
              <Input
                id={field}
                type="date"
                value={formData[field] || ""}
                onChange={(e) => handleFormChange(field, e.target.value)}
                required={isRequired}
              />
            </div>
          );
        } else {
          return (
            <div key={field} className="space-y-2">
              <Label htmlFor={field}>
                {fieldSchema.title} {isRequired && "*"}
              </Label>
              <Input
                id={field}
                type="text"
                value={formData[field] || ""}
                onChange={(e) => handleFormChange(field, e.target.value)}
                placeholder={fieldSchema.title}
                required={isRequired}
              />
              {fieldSchema.description && (
                <p className="text-sm text-gray-500 dark:text-gray-400">
                  {fieldSchema.description}
                </p>
              )}
            </div>
          );
        }

      case "array":
        return (
          <div key={field} className="space-y-2">
            <Label htmlFor={field}>
              {fieldSchema.title} {isRequired && "*"}
            </Label>
            <Textarea
              id={field}
              value={
                Array.isArray(formData[field]) ? formData[field].join(", ") : ""
              }
              onChange={(e) =>
                handleFormChange(
                  field,
                  e.target.value.split(",").map((s) => s.trim()),
                )
              }
              placeholder={`Enter ${fieldSchema.title} separated by commas`}
            />
            <p className="text-sm text-gray-500 dark:text-gray-400">
              Separate multiple values with commas
            </p>
          </div>
        );

      default:
        return (
          <div key={field} className="space-y-2">
            <Label htmlFor={field}>
              {fieldSchema.title} {isRequired && "*"}
            </Label>
            <Input
              id={field}
              type="text"
              value={formData[field] || ""}
              onChange={(e) => handleFormChange(field, e.target.value)}
              placeholder={fieldSchema.title}
              required={isRequired}
            />
          </div>
        );
    }
  };

  const activeExecutionCompleted = isCompletedStatus(activeExecution?.status);
  const activeExecutionIsEvent = isEventExecutionId(
    activeExecution?.execution_id
  );
  const activeExecutionIsManualGraphReceipt = isManualGraphReceipt(
    activeExecution?.receipt_kind
  );
  // Reuse the receipt download for ordinary manual branch runs only when the
  // backend explicitly marks them. Compiled results without that hint keep the
  // existing completed-only "Download results" behavior.
  const activeExecutionIsReceipt =
    activeExecutionIsEvent || activeExecutionIsManualGraphReceipt;
  const activeExecutionCanDownload =
    activeExecutionCompleted ||
    (activeExecutionIsReceipt && isPartialStatus(activeExecution?.status));
  const activeDownloadLabel = activeExecutionIsReceipt
    ? 'Download run receipt'
    : 'Download results';
  const activeReceiptScope = activeExecutionIsEvent
    ? 'event'
    : 'manual branch';
  const activeDownloadTitle = activeExecutionCanDownload
    ? activeExecutionIsReceipt
      ? activeExecutionCompleted
        ? `Download the completed ${activeReceiptScope} run receipt as JSON`
        : `Download the partial ${activeReceiptScope} run receipt as JSON`
      : 'Download the completed execution results as JSON'
    : activeExecutionIsReceipt
      ? 'Only a completed run receipt has a downloadable result'
      : 'Only a completed execution has downloadable results';

  // Event run details may offer a shortcut to the current workflow definition.
  // It requires an exact id match in the visible list and an explicit true
  // `can_edit` capability from the server; a missing value is not permission.
  const activeExecutionWorkflow =
    activeExecutionIsEvent && activeExecution
      ? workflows.find(
          (workflow) => workflow.id === activeExecution.workflow_id
        ) ?? null
      : null;
  const activeExecutionWorkflowEditable =
    activeExecutionWorkflow !== null &&
    activeExecutionWorkflow.can_edit === true;

  const handleEditActiveExecutionWorkflow = async () => {
    if (!canAuthorWorkflows) return;
    if (receiptEditInFlightRef.current) return;
    if (
      !activeExecutionWorkflow ||
      activeExecutionWorkflow.can_edit !== true
    ) {
      return;
    }
    receiptEditInFlightRef.current = true;
    setReceiptEditLoading(true);
    try {
      const opened = await handleWorkflowEdit(activeExecutionWorkflow, {
        requireFreshCanEdit: true,
        usePageLoading: false,
      });
      // Keep the receipt open unless the fresh detail response was editable and
      // the editor actually opened.
      if (opened) {
        setIsExecutionModalOpen(false);
      }
    } finally {
      receiptEditInFlightRef.current = false;
      setReceiptEditLoading(false);
    }
  };

  // Even if builder state was entered through a draft URL, trigger prop, or a
  // stale role state, only supervisors may render the authoring canvas.
  const isBuilderView = canAuthorWorkflows && viewMode === "builder";
  // Named disabled drafts are offered only for fresh new work (including
  // starters/AI/URL drafts), never when editing, recovering a saved draft, or
  // reusing a saved workflow.
  const allowNamedDraftSave =
    !editingWorkflowId &&
    !savedDraftRecovery &&
    !(selectedWorkflow && !builderInitialData);
  allowNamedDraftSaveRef.current = allowNamedDraftSave;

  const handleOpenSavedDraftFromList = () => {
    setViewMode("classic");
    setActiveTab("workflows");
    void fetchWorkflows();
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center p-8 space-y-4">
        <Loader2 className="w-12 h-12 animate-spin text-blue-500" />
        <p className="text-gray-600 dark:text-gray-400">Loading workflow automation...</p>
      </div>
    );
  }

  return (
    <div className="min-w-0 space-y-6 p-4 sm:space-y-8 sm:p-8">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <h1 className="break-words text-xl font-bold tracking-tight sm:text-3xl">
            Workflow Automation
          </h1>
          <p className="break-words text-sm text-gray-500 dark:text-gray-400 sm:text-base">
            Automate your tasks and processes across all connected services
          </p>
          {!canAuthorWorkflows && (
            <p
              data-testid="workflow-authoring-role-note"
              className="break-words text-sm text-gray-500 dark:text-gray-400"
            >
              Workflow authoring is limited to team leads and above. You can still view and run workflows.
            </p>
          )}
        </div>
        <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:items-center">
          {canAuthorWorkflows && (
            <Button
              variant="outline"
              className="w-full sm:w-auto"
              onClick={() => setViewMode(viewMode === "classic" ? "builder" : "classic")}
            >
              {viewMode === "classic" ? (
                <>
                  <LayoutIcon className="w-4 h-4 mr-2" />
                  Visual Builder
                </>
              ) : (
                <>
                  <List className="w-4 h-4 mr-2" />
                  Classic View
                </>
              )}
            </Button>
          )}
          {canAuthorWorkflows && (
            <Button
              className="w-full sm:w-auto"
              onClick={() => {
                // "Create Workflow" starts a NEW workflow in the Visual Builder
                // (fresh canvas), sharing the same local-only reset as the
                // starter drafts below.
                startFreshBuilderDraft(null);
              }}
            >
              <Plus className="w-4 h-4 mr-2" />
              Create Workflow
            </Button>
          )}
          {canAuthorWorkflows && viewMode === "classic" && (
            <Button
              size="sm"
              variant="outline"
              className="!h-auto w-full !whitespace-normal py-2 text-left sm:w-auto sm:!whitespace-nowrap"
              data-testid="topic-routing-starter"
              onClick={() => startFreshBuilderDraft(buildTopicRoutingStarterDraft())}
              title="Open an editable Topic routing starter draft"
            >
              <GitBranch className="w-4 h-4 mr-2 shrink-0" />
              Topic Routing Starter
            </Button>
          )}
        </div>
      </div>

      {canAuthorWorkflows && viewMode === "classic" && (
        <details
          data-testid="topic-routing-guidance"
          className="rounded-lg border bg-white p-4 dark:bg-gray-900"
        >
          <summary className="cursor-pointer text-sm font-semibold">
            Check topic routing before automating
          </summary>
          <div className="mt-3 space-y-3 text-sm text-gray-600 dark:text-gray-400">
            <ol className="list-decimal space-y-1 pl-5">
              <li>
                Save and run the original starter. Expect{' '}
                <strong>Topic matched</strong>. Check for billing under Step Results.
              </li>
              <li>
                Save and run the review example as a second separate draft. Expect{' '}
                <strong>Review unmatched topic</strong>.
              </li>
              <li>
                If either result is wrong, keep the workflow manual, adjust and
                repeat with your own examples.
              </li>
            </ol>
            <p>
              Topic matched includes both
              billing and support. For a billing-only action, keep billing as the
              only category, or edit the matching connection to use{' '}
              <code className="break-all whitespace-pre-wrap">{'${classify.result.result.category} == "billing"'}</code>.
              Route other categories separately. The review branch runs only when
              no category matches.
            </p>
            <Button
              size="sm"
              variant="outline"
              data-testid="topic-routing-review-example"
              onClick={() =>
                startFreshBuilderDraft(
                  buildTopicRoutingStarterDraft(
                    'I lost my scarf outside the billing office. Where is lost and found?'
                  )
                )
              }
              title="Open a separate Topic routing draft with the review sample"
            >
              <GitBranch className="w-4 h-4 mr-2 shrink-0" />
              Open review example
            </Button>
          </div>
        </details>
      )}

      {isBuilderView ? (
        <div className="space-y-4">
          {savedDraftRecovery && (
            <Alert data-testid="draft-save-recovery">
              <AlertTriangle className="h-4 w-4" />
              <AlertTitle>Reopen the saved draft to continue</AlertTitle>
              <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
                <span>
                  {`"${savedDraftRecovery}" was saved, but the response did not include enough revision information to edit it safely. Reopen it from My Workflows before saving again.`}
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleOpenSavedDraftFromList}
                >
                  Reopen saved workflow in My Workflows
                </Button>
              </AlertDescription>
            </Alert>
          )}
          {builderSaveError && (
            <Alert variant="destructive" data-testid="builder-save-error">
              <AlertTriangle className="h-4 w-4" />
              <AlertTitle>
                {builderSaveConflict ? "Reload required" : "Check workflow inputs"}
              </AlertTitle>
              <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
                <span>{builderSaveError}</span>
                {builderSaveConflict && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={handleReloadWorkflowEdit}
                    disabled={savingWorkflow}
                  >
                    Reload latest
                  </Button>
                )}
              </AlertDescription>
            </Alert>
          )}
          <WorkflowBuilder
            key={
              editingWorkflowId &&
              editingWorkflowId !== adoptedDraftWorkflowIdRef.current
                ? `${editingWorkflowId}:${builderLoadKey}`
                : undefined
            }
            initialData={builderInitialData || (selectedWorkflow ? {
              // Node-based (graph) workflows persist `nodes`/`connections`; pass
              // them straight through so the original graph, positions, node
              // config/description and connection condition survive. Both flat
              // and nested (`config.parameters`) config forms are accepted.
              // Step-based workflows are linearized into builder nodes/edges.
              nodes: selectedWorkflow.nodes?.length
                ? selectedWorkflow.nodes.map(savedNodeToBuilderNode)
                : (selectedWorkflow.steps || []).map((s, i) => ({
                    id: s.id,
                    type: s.type === 'trigger' ? 'trigger' : 'action',
                    position: { x: 250, y: i * 200 + 50 },
                    data: {
                      label: s.name,
                      service: s.service || 'system',
                      action: s.action || 'execute',
                      ...s.parameters
                    }
                  })),
              edges: selectedWorkflow.nodes?.length
                ? (selectedWorkflow.connections || []).map(savedConnectionToBuilderEdge)
                : (selectedWorkflow.steps || []).slice(0, -1).map((s, i) => ({
                    id: `e${s.id}-${selectedWorkflow.steps[i + 1].id}`,
                    source: s.id,
                    target: selectedWorkflow.steps[i + 1].id,
                    type: 'addStepEdge'
                  }))
            } : undefined)}
            workflowId={selectedWorkflow?.id || selectedTemplate?.id}
            saving={savingWorkflow}
            onSave={handleBuilderSave}
            canAuthor={canAuthorWorkflows}
            allowDraftSave={allowNamedDraftSave}
            draftName={draftWorkflowName}
            onDraftNameChange={setDraftWorkflowName}
          />
          {editingWorkflowId && (
            <details
              data-testid="workflow-change-history"
              className="rounded-lg border bg-white p-4 dark:bg-gray-900"
            >
              <summary
                aria-label="Change history"
                className="cursor-pointer text-sm font-semibold"
              >
                <span>Change history</span>
              </summary>
              <div className="mt-4 space-y-4">
                {changeHistory.length === 0 ? (
                  <p className="text-sm text-gray-500 dark:text-gray-400">
                    No saved changes recorded for this workflow yet.
                  </p>
                ) : (
                  changeHistory.map((correction, index) => (
                    <div
                      key={`${String(correction.after_revision ?? 'revision')}-${index}`}
                      className="border-t pt-3 first:border-t-0 first:pt-0"
                    >
                      <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-[7rem_1fr]">
                        <dt className="font-medium text-gray-500 dark:text-gray-400">
                          Reason
                        </dt>
                        <dd>{correction.reason || 'No reason provided'}</dd>

                        <dt className="font-medium text-gray-500 dark:text-gray-400">
                          Actor
                        </dt>
                        <dd>{correction.who || 'Unknown actor'}</dd>

                        <dt className="font-medium text-gray-500 dark:text-gray-400">
                          Time
                        </dt>
                        <dd>
                          {correction.when ? (
                            <time dateTime={correction.when}>
                              {correction.when}
                            </time>
                          ) : (
                            'Unknown time'
                          )}
                        </dd>

                        <dt className="font-medium text-gray-500 dark:text-gray-400">
                          Revisions
                        </dt>
                        <dd>
                          <span className="sr-only">
                            Before revision{' '}
                            {formatCorrectionValue(correction.before_revision)},
                            after revision{' '}
                            {formatCorrectionValue(correction.after_revision)}.
                          </span>
                          <span aria-hidden="true">
                            {formatCorrectionValue(correction.before_revision)}{' '}
                            &rarr;{' '}
                            {formatCorrectionValue(correction.after_revision)}
                          </span>
                        </dd>
                      </dl>
                    </div>
                  ))
                )}
              </div>
            </details>
          )}
        </div>
      ) : (
        /* Main Content */
        <>
          {canAuthorWorkflows && (
            <form
              onSubmit={handleGenerativeCreate}
              className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-center"
            >
              <Input
                className="w-full min-w-0"
                value={genPrompt}
                onChange={(e) => setGenPrompt(e.target.value)}
                placeholder="Describe a workflow to generate with AI (e.g. send a daily digest)"
                aria-label="AI workflow prompt"
              />
              <Button type="submit" className="w-full sm:w-auto" disabled={loading || executing}>
                <Sparkles className="w-4 h-4 mr-2" />
                Generate with AI
              </Button>
            </form>
          )}
          <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full">
          <TabsList className="grid !h-auto w-full grid-cols-2 gap-1 sm:grid-cols-4">
            <TabsTrigger value="templates" className="h-auto w-full min-w-0 !whitespace-normal !px-2 py-2 !text-xs leading-tight text-center sm:!px-3 sm:py-1.5 sm:!text-sm">Templates</TabsTrigger>
            <TabsTrigger value="workflows" className="h-auto w-full min-w-0 !whitespace-normal !px-2 py-2 !text-xs leading-tight text-center sm:!px-3 sm:py-1.5 sm:!text-sm">My Workflows</TabsTrigger>
            <TabsTrigger value="executions" className="h-auto w-full min-w-0 !whitespace-normal !px-2 py-2 !text-xs leading-tight text-center sm:!px-3 sm:py-1.5 sm:!text-sm">Executions</TabsTrigger>
            <TabsTrigger value="services" className="h-auto w-full min-w-0 !whitespace-normal !px-2 py-2 !text-xs leading-tight text-center sm:!px-3 sm:py-1.5 sm:!text-sm">Services</TabsTrigger>
          </TabsList>

          {/* Templates Tab */}
          <TabsContent value="templates" className="mt-4 sm:mt-6">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 md:gap-6 lg:grid-cols-3">
              {templates.map((template) => (
                <Card
                  key={template.id}
                  className="hover:shadow-md transition-shadow cursor-pointer"
                >
                  <CardHeader>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex min-w-0 items-center">
                        <span className="shrink-0">{renderServiceIcon(template.category)}</span>
                        <CardTitle className="min-w-0 break-words !text-base leading-snug sm:!text-lg">{template.name}</CardTitle>
                      </div>
                      <Badge variant="secondary" className="shrink-0 whitespace-nowrap">
                        {template.steps.length} steps
                      </Badge>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <CardDescription className="mb-4 min-h-[40px] break-words">
                      {template.description}
                    </CardDescription>
                    <div className="space-y-2">
                      {(template.steps || []).slice(0, 3).map((step, index) => (
                        <div key={step.id || index} className="flex min-w-0 items-center text-sm">
                          <Badge
                            variant="outline"
                            className="mr-2 w-5 h-5 shrink-0 flex items-center justify-center p-0"
                          >
                            {index + 1}
                          </Badge>
                          <span className="min-w-0 break-words">{step.name}</span>
                        </div>
                      ))}
                      {(template.steps || []).length > 3 && (
                        <p className="text-xs text-gray-500 dark:text-gray-400 pl-7">
                          +{(template.steps || []).length - 3} more steps
                        </p>
                      )}
                    </div>
                  </CardContent>
                  <CardFooter className="flex-col gap-2 sm:flex-row sm:gap-2">
                    <Button
                      className="w-full"
                      onClick={() => handleTemplateSelect(template)}
                    >
                      Use Template
                    </Button>
                    {canAuthorWorkflows && (
                      <Button
                        variant="outline"
                        className="!h-auto w-full !whitespace-normal py-2 sm:!whitespace-nowrap mt-2"
                        onClick={() => router.push(`/workflows/editor/${template.template_id}`)}
                      >
                        <Edit className="w-4 h-4 mr-2" />
                        Edit in Builder
                      </Button>
                    )}
                  </CardFooter>
                </Card>
              ))}
            </div>
          </TabsContent>

          {/* My Workflows Tab */}
          <TabsContent value="workflows" className="mt-4 sm:mt-6">
            <div className="space-y-4">
              {workflows.map((workflow) => (
                <Card key={workflow.id}>
                  <CardHeader>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 space-y-1">
                        <CardTitle className="break-words">{workflow.name}</CardTitle>
                        <CardDescription className="break-words">{workflow.description}</CardDescription>
                      </div>
                      <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:flex-nowrap">
                        {workflow.enabled === false && (
                          <Badge variant="outline" className="shrink-0">
                            Disabled
                          </Badge>
                        )}
                        <Badge variant="outline" className="shrink-0">
                          {workflow.steps_count ||
                            workflow.steps?.length ||
                            workflow.nodes?.length ||
                            0}{" "}
                          steps
                        </Badge>
                        {canAuthorWorkflows && (
                          <Button
                            variant="ghost"
                            size="icon"
                            className="shrink-0"
                            aria-label="Edit workflow"
                            title={`Edit ${workflow.name}`}
                            onClick={() => handleWorkflowEdit(workflow)}
                          >
                            <Edit className="w-4 h-4" />
                          </Button>
                        )}
                        <Button
                          size="sm"
                          className="w-full sm:w-auto"
                          onClick={() => handleWorkflowSelect(workflow)}
                        >
                          <Play className="w-4 h-4 mr-2" />
                          Run
                        </Button>
                      </div>
                    </div>
                  </CardHeader>
                  <WorkflowCreatedDate workflow={workflow} />
                </Card>
              ))}
              {workflows.length === 0 && (
                <Alert>
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>No workflows yet</AlertTitle>
                  <AlertDescription>
                    {canAuthorWorkflows
                      ? "Create your first workflow using a template or from scratch."
                      : "No workflows are available yet. A team lead can create one."}
                  </AlertDescription>
                </Alert>
              )}
            </div>
          </TabsContent>

          {/* Executions Tab */}
          <TabsContent value="executions" className="mt-4 sm:mt-6">
            <div className="space-y-4">
              {executions.map((execution) => (
                <Card key={execution.execution_id}>
                  <CardContent className="pt-6">
                    <div className="flex flex-col justify-between gap-4 md:flex-row">
                      <div className="min-w-0 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge
                            className={`${getStatusColor(execution.status)} shrink-0`}
                            variant="secondary"
                          >
                            {execution.status}
                          </Badge>
                          <span className="min-w-0 break-words font-semibold">
                            {execution.workflow_id}
                            {/* [Lesson 3] UX: Visual indicator for forked workflows */}
                            {
                              execution.execution_id.includes("-forked-") && (
                                <span className="text-xs text-purple-500 ml-1 font-normal">
                                  (forked)
                                </span>
                              )
                            }
                          </span >
                        </div >
                        <div className="text-sm text-gray-500 dark:text-gray-400 space-y-1">
                          <p>
                            Started:{" "}
                            {new Date(execution.start_time).toLocaleString()}
                          </p>
                          {execution.end_time && (
                            <p>
                              Ended:{" "}
                              {new Date(execution.end_time).toLocaleString()}
                            </p>
                          )}
                        </div>
                      </div >

                      <div className="flex w-full min-w-0 flex-col gap-3 sm:flex-row sm:items-center sm:gap-4 md:w-auto md:min-w-[300px]">
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex justify-between text-xs">
                            <span>Progress</span>
                            <span>
                              {execution.current_step}/{execution.total_steps}
                            </span>
                          </div>
                          <Progress
                            value={
                              (execution.current_step / execution.total_steps) *
                              100
                            }
                            className="h-2"
                          />
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {execution.status === "running" && (
                            <Button
                              size="sm"
                              variant="destructive"
                              className="w-full sm:w-auto"
                              onClick={() =>
                                handleCancelExecution(execution.execution_id)
                              }
                            >
                              Cancel
                            </Button>
                          )}
                          {execution.status === "paused" && (
                            <Button
                              size="sm"
                              variant="outline"
                              className="w-full sm:w-auto"
                              onClick={() => {
                                setResumeExecutionId(execution.execution_id);
                                setFormData({}); // Clear form for new inputs
                                setIsResumeModalOpen(true);
                              }}
                            >
                              <Play className="w-3 h-3 mr-1" /> Resume
                            </Button>
                          )}
                          <Button
                            variant="ghost"
                            size="icon"
                            className="shrink-0"
                            aria-label="View execution details"
                            title={`View execution details for ${execution.execution_id}`}
                            onClick={() => {
                              setActiveExecution(execution);
                              setIsExecutionModalOpen(true);
                            }}
                          >
                            <Eye className="w-4 h-4" />
                          </Button>
                        </div>
                      </div>
                    </div >
                    {execution.status === "failed" &&
                      execution.requires_reconciliation === true && (
                        <Alert
                          role="alert"
                          className="mt-4 w-full min-w-0 border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-50"
                        >
                          <AlertTriangle
                            className="h-5 w-5 shrink-0 text-amber-600 dark:text-amber-300"
                            aria-hidden="true"
                          />
                          <AlertTitle className="font-semibold">
                            Action may already have occurred
                          </AlertTitle>
                          <AlertDescription className="min-w-0 space-y-2 break-words text-amber-900 dark:text-amber-100">
                            <p>
                              This failed event run stopped after a possible
                              effect. Check the destination or activity history
                              before retrying.
                            </p>
                            <p className="break-all font-mono text-xs">
                              Execution ID:{" "}
                              <span className="select-all">
                                {execution.execution_id}
                              </span>
                            </p>
                          </AlertDescription>
                        </Alert>
                      )}
                  </CardContent >
                </Card >
              ))}
              {
                executions.length === 0 && (
                  <Alert>
                    <Activity className="h-4 w-4" />
                    <AlertTitle>No executions yet</AlertTitle>
                    <AlertDescription>
                      Execute a workflow to see execution history here.
                    </AlertDescription>
                  </Alert>
                )
              }
            </div >
          </TabsContent >

          {/* Services Tab */}
          < TabsContent value="services" className="mt-4 sm:mt-6" >
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 md:gap-6 lg:grid-cols-3">
              {Object.entries(services).map(([serviceName, serviceInfo]) => (
                <Card key={serviceName}>
                  <CardHeader>
                    <div className="flex min-w-0 items-center">
                      <span className="shrink-0">{renderServiceIcon(serviceName)}</span>
                      <CardTitle className="min-w-0 break-words !text-lg capitalize">
                        {serviceName}
                      </CardTitle>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <p className="mb-4 min-h-[40px] break-words text-sm text-gray-600 dark:text-gray-400">
                      {serviceInfo.description}
                    </p>
                    <div className="space-y-2">
                      <p className="font-semibold text-sm">Available Actions:</p>
                      <div className="flex flex-wrap gap-2">
                        {serviceInfo.actions.slice(0, 5).map((action) => (
                          <Badge key={action} variant="secondary">
                            {action}
                          </Badge>
                        ))}
                        {serviceInfo.actions.length > 5 && (
                          <span className="text-xs text-gray-500 dark:text-gray-400 flex items-center">
                            +{serviceInfo.actions.length - 5} more
                          </span>
                        )}
                      </div>
                    </div>
                  </CardContent>
                  <CardFooter>
                    <Badge variant="outline" className="ml-auto">
                      {serviceInfo.actions.length} actions
                    </Badge>
                  </CardFooter>
                </Card>
              ))}
            </div>
          </TabsContent >
        </Tabs >
        </>
      )}

      {/* Template Execution Modal */}
      <Dialog open={isTemplateModalOpen} onOpenChange={setIsTemplateModalOpen}>
        <DialogContent className="max-w-2xl max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Use Template: {selectedTemplate?.name}</DialogTitle>
          </DialogHeader>
          {selectedTemplate && (
            <div className="space-y-6">
              <p className="text-gray-600 dark:text-gray-400">{selectedTemplate.description}</p>

              <div className="space-y-2">
                <h3 className="font-semibold">Workflow Steps:</h3>
                <div className="space-y-2 pl-2 border-l-2 border-gray-200 dark:border-gray-700">
                  {selectedTemplate.steps.map((step, index) => (
                    <div key={step.id} className="flex items-start space-x-3">
                      <Badge variant="outline" className="mt-0.5">
                        {index + 1}
                      </Badge>
                      <div>
                        <p className="font-medium text-sm">{step.name}</p>
                        <p className="text-xs text-gray-500 dark:text-gray-400">
                          {step.service}.{step.action}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-4">
                <h3 className="font-semibold">Input Parameters:</h3>
                <div className="space-y-4">
                  {selectedTemplate.input_schema?.properties &&
                    Object.keys(selectedTemplate.input_schema.properties).map(
                      (field) =>
                        renderInputField(field, selectedTemplate.input_schema),
                    )}
                </div>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setIsTemplateModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              onClick={() => {
                if (selectedTemplate) {
                  handleExecuteWorkflow(selectedTemplate.id, formData);
                  setIsTemplateModalOpen(false);
                }
              }}
              disabled={executing}
            >
              {executing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Execute Workflow
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Workflow Execution Modal */}
      <Dialog open={isCreateModalOpen} onOpenChange={setIsCreateModalOpen}>
        <DialogContent className="max-w-2xl max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              Execute Workflow: {selectedWorkflow?.name}
            </DialogTitle>
          </DialogHeader>
          {selectedWorkflow && (
            <div className="space-y-6">
              <p className="text-gray-600 dark:text-gray-400">{selectedWorkflow.description}</p>

              <div className="space-y-2">
                <h3 className="font-semibold">Workflow Steps:</h3>
                <div className="space-y-2 pl-2 border-l-2 border-gray-200 dark:border-gray-700">
                  {selectedWorkflow.steps?.map((step, index) => (
                    <div key={step.id} className="flex items-start space-x-3">
                      <Badge variant="outline" className="mt-0.5">
                        {index + 1}
                      </Badge>
                      <div>
                        <p className="font-medium text-sm">{step.name}</p>
                        <p className="text-xs text-gray-500 dark:text-gray-400">
                          {step.service}.{step.action}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-4">
                <h3 className="font-semibold">Input Parameters:</h3>
                <div className="space-y-4">
                  {selectedWorkflow.input_schema?.properties &&
                    Object.keys(selectedWorkflow.input_schema.properties).map(
                      (field) =>
                        renderInputField(field, selectedWorkflow.input_schema),
                    )}
                </div>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setIsCreateModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              onClick={() => {
                if (selectedWorkflow) {
                  handleExecuteWorkflow(selectedWorkflow.id, formData);
                  setIsCreateModalOpen(false);
                }
              }}
              disabled={executing}
            >
              {executing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Execute Workflow
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Resume Execution Modal */}
      <Dialog open={isResumeModalOpen} onOpenChange={setIsResumeModalOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Resume Execution</DialogTitle>
            <DialogDescription>
              Provide missing parameters to resume the workflow.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label>Parameters</Label>
              {Object.keys(formData).map((key) => (
                <div key={key} className="flex items-center space-x-2">
                  <Input
                    placeholder="Key"
                    value={key}
                    disabled
                    className="flex-1"
                  />
                  <Input
                    placeholder="Value"
                    value={formData[key]}
                    onChange={(e) => handleFormChange(key, e.target.value)}
                    className="flex-1"
                  />
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => {
                      const newData = { ...formData };
                      delete newData[key];
                      setFormData(newData);
                    }}
                  >
                    <Trash2 className="h-4 w-4 text-red-500" />
                  </Button>
                </div>
              ))}

              <div className="flex items-center space-x-2">
                <Input
                  placeholder="New Parameter Key"
                  id="new-param-key"
                />
                <Button
                  variant="outline"
                  size="icon"
                  onClick={() => {
                    const keyInput = document.getElementById('new-param-key') as HTMLInputElement;
                    if (keyInput && keyInput.value) {
                      handleFormChange(keyInput.value, "");
                      keyInput.value = "";
                    }
                  }}
                >
                  <Plus className="h-4 w-4" />
                </Button>
              </div>
              <p className="text-xs text-gray-500 dark:text-gray-400">
                Add keys for any missing parameters required by the workflow step.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsResumeModalOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={() => {
                if (resumeExecutionId) {
                  handleResumeWorkflow(resumeExecutionId, formData);
                }
              }}
              disabled={executing}
            >
              {executing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Resume
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Execution Details Modal */}
      <Dialog
        open={isExecutionModalOpen}
        onOpenChange={setIsExecutionModalOpen}
      >
        <DialogContent className="max-w-3xl max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Execution Details</DialogTitle>
          </DialogHeader>
          {activeExecution && (
            <div className="space-y-6">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 space-y-1">
                  <p className="break-all font-bold">
                    Execution ID: {activeExecution.execution_id}
                  </p>
                  <p className="break-words text-sm text-gray-500 dark:text-gray-400">
                    Workflow: {activeExecution.workflow_id}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {canAuthorWorkflows && activeExecutionWorkflowEditable && (
                    <Button
                      size="sm"
                      variant="link"
                      className="h-auto px-0"
                      title="Edit the current workflow definition"
                      onClick={handleEditActiveExecutionWorkflow}
                      disabled={receiptEditLoading}
                    >
                      {receiptEditLoading ? (
                        <Loader2 className="w-4 h-4 mr-1 animate-spin" />
                      ) : (
                        <Edit className="w-4 h-4 mr-1" />
                      )}
                      Edit current workflow
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={handleExportExecution}
                    disabled={exportingExecution || !activeExecutionCanDownload}
                    title={activeDownloadTitle}
                  >
                    {exportingExecution ? (
                      <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    ) : (
                      <Download className="w-4 h-4 mr-2" />
                    )}
                    {activeDownloadLabel}
                  </Button>
                  <Badge className={getStatusColor(activeExecution.status)}>
                    {activeExecution.status}
                  </Badge>
                </div>
              </div>

              {exportExecutionError && (
                <Alert variant="destructive">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>Download unavailable</AlertTitle>
                  <AlertDescription>{exportExecutionError}</AlertDescription>
                </Alert>
              )}

              <div className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2 sm:gap-4">
                <div>
                  <span className="text-gray-500 dark:text-gray-400">Started:</span>{" "}
                  {new Date(activeExecution.start_time).toLocaleString()}
                </div>
                {activeExecution.end_time && (
                  <div>
                    <span className="text-gray-500 dark:text-gray-400">Ended:</span>{" "}
                    {new Date(activeExecution.end_time).toLocaleString()}
                  </div>
                )}
              </div>

              <div className="space-y-2">
                <div className="flex justify-between text-sm">
                  <span>Progress</span>
                  <span>
                    Step {activeExecution.current_step} of{" "}
                    {activeExecution.total_steps}
                  </span>
                </div>
                <Progress
                  value={
                    (activeExecution.current_step /
                      activeExecution.total_steps) *
                    100
                  }
                  className="h-2"
                />
              </div>

              {activeExecution.results &&
                Object.keys(activeExecution.results).length > 0 && (
                  <div className="space-y-2">
                    <h3 className="font-semibold">Step Results:</h3>
                    <Accordion type="multiple" className="w-full">
                      {Object.entries(activeExecution.results).map(
                        ([stepId, result]) => {
                          const outcomeLabel = getStepOutcomeLabel(result);
                          const classification = getClassificationSummary(result);
                          return (
                          <AccordionItem key={stepId} value={stepId}>
                            <AccordionTrigger>Step: {stepId}</AccordionTrigger>
                            <AccordionContent>
                              {classification && (
                                <div className="mb-3 rounded-md border px-3 py-2 text-xs">
                                  <p className="font-semibold">
                                    {classification.category ?? 'No matching topic'}
                                  </p>
                                  {classification.identityVerified ? (
                                    <div className="flex min-w-0 max-w-full flex-wrap items-baseline gap-x-2 gap-y-1">
                                      <p className="min-w-0 break-words">
                                        Served by {classification.provider} / {classification.model}
                                      </p>
                                      {classification.responseModelBuild && (
                                        <p
                                          data-testid="response-model-build"
                                          className="min-w-0 max-w-full break-all text-[11px] text-gray-600 dark:text-gray-300"
                                        >
                                          <span className="font-medium">Concrete build:</span>{' '}
                                          <span>{classification.responseModelBuild}</span>
                                        </p>
                                      )}
                                    </div>
                                  ) : (
                                    <p className="break-words">Model identity unverified</p>
                                  )}
                                </div>
                              )}
                              {outcomeLabel && (
                                <div
                                  data-testid="step-outcome-label"
                                  role="status"
                                  className={`mb-3 rounded-md border px-3 py-2 text-xs ${
                                    outcomeLabel.uncertain
                                      ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100'
                                      : 'border-blue-200 bg-blue-50 text-blue-900 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-100'
                                  }`}
                                >
                                  <p className="font-semibold">
                                    {outcomeLabel.title}
                                  </p>
                                  <p className="mt-0.5">
                                    {outcomeLabel.description}
                                  </p>
                                </div>
                              )}
                              <div className="flex justify-between items-center mb-2">
                                <span className="font-semibold text-xs text-gray-500 dark:text-gray-400">
                                  Captured State
                                </span>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  className="h-6 text-xs bg-purple-50 text-purple-700 border-purple-200 hover:bg-purple-100"
                                  onClick={() => {
                                    setForkStepId(stepId);
                                    // [Lesson 3] UX Enhancement: Pre-fill with existing data so user can edit
                                    // [Lesson 4] Safe Mode: Strip system keys to prevent accidents
                                    const systemKeys = ['status', 'error', 'timestamp', 'execution_time_ms', 'step_id', 'step_type', 'notes', 'requires_confirmation'];
                                    const safeVariables = { ...result };
                                    systemKeys.forEach(key => delete safeVariables[key]);

                                    setForkVariables(safeVariables);
                                    setForkVariablesJson(JSON.stringify(safeVariables, null, 2));
                                    setIsForkModalOpen(true);
                                  }}
                                >
                                  <GitBranch className="w-3 h-3 mr-1" />
                                  Fork & Time Travel
                                </Button>
                              </div>
                              <pre className="bg-gray-100 dark:bg-gray-800 p-4 rounded-md overflow-x-auto text-xs">
                                {JSON.stringify(result, null, 2)}
                              </pre>
                            </AccordionContent >
                          </AccordionItem >
                          );
                        },
                      )}
                    </Accordion >
                  </div >
                )}
              {
                activeExecution.errors && activeExecution.errors.length > 0 && (
                  <Alert variant="destructive">
                    <AlertTriangle className="h-4 w-4" />
                    <AlertTitle>Errors</AlertTitle>
                    <div className="mt-2">
                      {activeExecution.errors.map((error, index) => (
                        <AlertDescription key={index} className="block">
                          {error}
                        </AlertDescription>
                      ))}
                    </div>
                  </Alert>
                )
              }
            </div >
          )}
          <DialogFooter>
            <Button onClick={() => setIsExecutionModalOpen(false)}>Close</Button>
          </DialogFooter>
        </DialogContent >
      </Dialog >


      {/* [Lesson 3] Fork / Time Travel Modal */}
      < Dialog open={isForkModalOpen} onOpenChange={setIsForkModalOpen} >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center">
              <History className="w-5 h-5 mr-2 text-purple-500" />
              Time Travel: Fork from Step {forkStepId}
            </DialogTitle>
            <DialogDescription>
              Create a parallel universe starting from this step. You can patch variables to fix errors.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-4">
            <Alert className="bg-purple-50 border-purple-200">
              <GitBranch className="h-4 w-4 text-purple-600" />
              <AlertTitle className="text-purple-800">Branching Timeline</AlertTitle>
              <AlertDescription className="text-purple-700 text-xs">
                Original execution {activeExecution?.execution_id} will be preserved. A new execution will function as a &quot;Clone&quot;.
              </AlertDescription>
            </Alert>

            <div className="space-y-4">
              <div className="flex justify-between items-center">
                <Label>Hyperparameters & Variables</Label>
                <Badge variant="outline" className="text-xs font-normal text-gray-500 dark:text-gray-400">
                  {Object.keys(forkVariables).length} params
                </Badge>
              </div>

              {Object.keys(forkVariables).length === 0 ? (
                <div className="text-center py-6 border-2 border-dashed border-gray-200 dark:border-gray-700 rounded-md">
                  <p className="text-sm text-gray-500 dark:text-gray-400">No tunable parameters found for this step.</p>
                  <p className="text-xs text-gray-400 mt-1">Forking will proceed with original state.</p>
                </div>
              ) : (
                <div className="space-y-3 max-h-[300px] overflow-y-auto pr-2">
                  {Object.entries(forkVariables).map(([key, value]) => (
                    <div key={key} className="space-y-1">
                      <Label htmlFor={`param-${key}`} className="text-xs font-medium text-gray-600 dark:text-gray-400">
                        {key}
                      </Label>
                      <Input
                        id={`param-${key}`}
                        className="h-8 text-sm"
                        value={typeof value === 'object' ? JSON.stringify(value) : String(value)}
                        onChange={(e) => {
                          const newVal = e.target.value;
                          // Try to conserve types (number/bool) if possible, otherwise string
                          let typedVal: any = newVal;
                          if (newVal === 'true') typedVal = true;
                          else if (newVal === 'false') typedVal = false;
                          else if (!isNaN(Number(newVal)) && newVal.trim() !== '') typedVal = Number(newVal);

                          setForkVariables(prev => ({ ...prev, [key]: typedVal }));
                        }}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setIsForkModalOpen(false)}>
              Cancel
            </Button>
            <Button
              className="bg-purple-600 hover:bg-purple-700 text-white"
              onClick={() => {
                // [Lesson 4] Safe Mode: Direct Object Submission
                // No parsing needed, form keeps object in sync
                handleForkWorkflow(forkStepId!, forkVariables);
              }}
              disabled={executing}
            >
              {executing ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <GitBranch className="w-4 h-4 mr-2" />}
              Fork Timeline
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog >

    </div >
  );
};

export default WorkflowAutomation;
