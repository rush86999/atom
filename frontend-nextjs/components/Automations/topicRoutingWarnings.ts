import type { Edge, Node } from 'reactflow';

type ParsedCondition =
  | { kind: 'matched' }
  | { kind: 'notMatched' }
  | { kind: 'category'; category: string }
  | { kind: 'unconditional' }
  | { kind: 'custom' };

type Classifier = {
  id: string;
  label: string;
  categories: string[];
};

const MATCHED_SUFFIX = '.result.result.matched';
const CATEGORY_SUFFIX = '.result.result.category';

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const isAiService = (data: Record<string, unknown>): boolean =>
  (typeof data.serviceId === 'string' &&
    data.serviceId.trim().toLowerCase() === 'ai') ||
  (typeof data.service === 'string' &&
    data.service.trim().toLowerCase() === 'ai');

const isStaticCategory = (value: unknown): value is string =>
  typeof value === 'string' &&
  value.trim().length > 0 &&
  !value.includes('${') &&
  !value.includes('{{');

const readClassifier = (node: Node): Classifier | undefined => {
  if (!isRecord(node) || typeof node.id !== 'string' || !node.id) {
    return undefined;
  }

  if (!isRecord(node.data)) {
    return undefined;
  }

  const data = node.data;

  if (
    typeof data.action !== 'string' ||
    data.action.trim().toLowerCase() !== 'classify_text' ||
    !isAiService(data)
  ) {
    return undefined;
  }

  if (
    !Array.isArray(data.categories) ||
    !data.categories.every(isStaticCategory)
  ) {
    return undefined;
  }

  if (data.label !== undefined && typeof data.label !== 'string') {
    return undefined;
  }

  const label =
    typeof data.label === 'string' && data.label.trim()
      ? data.label.trim()
      : node.id;

  return {
    id: node.id,
    label,
    categories: Array.from(
      new Set((data.categories as string[]).map((category) => category.trim())),
    ),
  };
};

const readCondition = (edge: Edge): string | undefined => {
  if (!isRecord(edge)) {
    return undefined;
  }

  const savedEdge = edge as unknown as Record<string, unknown>;

  if (
    isRecord(savedEdge.data) &&
    typeof savedEdge.data.condition === 'string'
  ) {
    return savedEdge.data.condition;
  }

  return typeof savedEdge.condition === 'string'
    ? savedEdge.condition
    : undefined;
};

const parseQuotedCategory = (text: string): string | undefined => {
  const quoted = text.trim();
  if (quoted.length < 2) {
    return undefined;
  }

  const quote = quoted.charAt(0);
  if (quote !== '"' && quote !== "'") {
    return undefined;
  }

  if (quoted.charAt(quoted.length - 1) !== quote) {
    return undefined;
  }

  const value = quoted.slice(1, -1);
  if (
    value.includes(quote) ||
    value.includes('\\') ||
    value.includes('${') ||
    value.includes('{{') ||
    /[\r\n]/.test(value)
  ) {
    return undefined;
  }

  return value || undefined;
};

const parseCategoryCondition = (
  condition: string,
  nodeId: string,
): string | undefined => {
  const expression = `\${${nodeId}${CATEGORY_SUFFIX}}`;

  if (condition.startsWith(expression)) {
    const rest = condition.slice(expression.length);
    const operatorIndex = rest.indexOf('==');

    if (
      operatorIndex === -1 ||
      rest.slice(0, operatorIndex).trim() !== ''
    ) {
      return undefined;
    }

    return parseQuotedCategory(rest.slice(operatorIndex + 2));
  }

  const quote = condition.charAt(0);
  if (quote !== '"' && quote !== "'") {
    return undefined;
  }

  const closingIndex = condition.indexOf(quote, 1);
  if (closingIndex === -1) {
    return undefined;
  }

  const quoted = condition.slice(0, closingIndex + 1);
  const rest = condition.slice(closingIndex + 1).trim();

  if (!rest.startsWith('==') || rest.slice(2).trim() !== expression) {
    return undefined;
  }

  return parseQuotedCategory(quoted);
};

const parseCondition = (
  rawCondition: string | undefined,
  nodeId: string,
): ParsedCondition => {
  if (rawCondition === undefined || rawCondition.trim() === '') {
    return { kind: 'unconditional' };
  }

  const condition = rawCondition.trim();
  const matchedExpression = `\${${nodeId}${MATCHED_SUFFIX}}`;

  if (condition === matchedExpression) {
    return { kind: 'matched' };
  }

  const notPrefix = condition.match(/^not\s+/i);
  if (notPrefix && condition.slice(notPrefix[0].length) === matchedExpression) {
    return { kind: 'notMatched' };
  }

  const category = parseCategoryCondition(condition, nodeId);
  if (category !== undefined) {
    return { kind: 'category', category };
  }

  return { kind: 'custom' };
};

const warningPrefix = (classifier: Classifier): string => classifier.label;

export function topicRoutingWarnings(
  nodes: readonly Node[],
  edges: readonly Edge[],
): string[] {
  const warnings: string[] = [];
  const safeNodes = Array.isArray(nodes) ? nodes : [];
  const safeEdges = Array.isArray(edges) ? edges : [];

  for (const node of safeNodes) {
    const classifier = readClassifier(node);
    if (!classifier) {
      continue;
    }

    const conditions = safeEdges
      .filter(
        (edge) => isRecord(edge) && edge.source === classifier.id,
      )
      .map((edge) => parseCondition(readCondition(edge), classifier.id));

    const configuredCategories = new Set(classifier.categories);
    const specificCounts = new Map<string, number>();

    for (const condition of conditions) {
      if (condition.kind === 'category') {
        specificCounts.set(
          condition.category,
          (specificCounts.get(condition.category) ?? 0) + 1,
        );
      }
    }

    const matchedCount = conditions.filter(
      (condition) => condition.kind === 'matched',
    ).length;
    const unconditionalCount = conditions.filter(
      (condition) => condition.kind === 'unconditional',
    ).length;
    const notMatchedCount = conditions.filter(
      (condition) => condition.kind === 'notMatched',
    ).length;
    const broadCount = matchedCount + unconditionalCount;
    const hasBroadRoute = broadCount > 0;
    const hasBroadConflict = broadCount > 1;

    if (hasBroadConflict) {
      warnings.push(`${warningPrefix(classifier)}: multiple broad routes`);
    }

    if (notMatchedCount > 0 && notMatchedCount + unconditionalCount > 1) {
      warnings.push(
        `${warningPrefix(classifier)}: multiple actions for unmatched items`,
      );
    }

    for (const category of classifier.categories) {
      const specificCount = specificCounts.get(category) ?? 0;

      if (
        specificCount > 1 ||
        (specificCount === 1 && hasBroadRoute && !hasBroadConflict)
      ) {
        warnings.push(
          `${warningPrefix(classifier)}: multiple actions for category "${category}"`,
        );
      }
    }

    const reportedUnknown = new Set<string>();
    for (const condition of conditions) {
      if (
        condition.kind === 'category' &&
        !configuredCategories.has(condition.category) &&
        !reportedUnknown.has(condition.category)
      ) {
        reportedUnknown.add(condition.category);
        warnings.push(
          `${warningPrefix(classifier)}: unknown category "${condition.category}"`,
        );
      }
    }

    const onlyRecognizedConditions = conditions.every(
      (condition) => condition.kind !== 'custom',
    );

    if (onlyRecognizedConditions && !hasBroadRoute) {
      for (const category of classifier.categories) {
        if (!specificCounts.has(category)) {
          warnings.push(
            `${warningPrefix(classifier)}: no route for category "${category}"`,
          );
        }
      }
    }
  }

  return warnings;
}
