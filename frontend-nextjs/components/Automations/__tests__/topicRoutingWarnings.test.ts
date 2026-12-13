import type { Edge, Node } from 'reactflow';
import { topicRoutingWarnings } from '../topicRoutingWarnings';

type NodeOptions = {
  id?: string;
  label?: unknown;
  categories?: unknown;
  action?: unknown;
  serviceId?: unknown;
  service?: unknown;
  data?: unknown;
};

const makeNode = (options: NodeOptions = {}): Node => {
  const {
    id = 'classify',
    label = 'Classify topic',
    categories = ['Billing', 'Support'],
    action = 'classify_text',
    serviceId = 'ai',
    service,
    data,
  } = options;

  return {
    id,
    position: { x: 0, y: 0 },
    data:
      data !== undefined
        ? data
        : { action, serviceId, service, categories, label },
  } as unknown as Node;
};

let edgeNumber = 0;

const makeEdge = (
  condition?: string,
  overrides: Record<string, unknown> = {},
): Edge =>
  ({
    id: `edge-${edgeNumber++}`,
    source: 'classify',
    target: 'action',
    ...(condition === undefined ? {} : { condition }),
    ...overrides,
  }) as unknown as Edge;

const makeDataEdge = (condition: string, source = 'classify'): Edge =>
  makeEdge(undefined, { source, data: { condition } });

describe('topicRoutingWarnings', () => {
  it('returns no warnings for the clean starter', () => {
    const edges = [
      makeEdge('${classify.result.result.matched}'),
      makeEdge('not ${classify.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });

  it('warns when two unmatched items and a matched item have actions', () => {
    const edges = [
      makeEdge('${classify.result.result.matched}'),
      makeEdge('not ${classify.result.result.matched}'),
      makeEdge('not ${classify.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual(
      expect.arrayContaining([
        expect.stringContaining('multiple actions for unmatched items'),
      ]),
    );
  });

  it('warns for an unconditional action and a nested unmatched condition', () => {
    const edges = [
      makeEdge(),
      makeDataEdge('not ${classify.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual(
      expect.arrayContaining([
        expect.stringContaining('multiple actions for unmatched items'),
      ]),
    );
  });

  it('warns about stale categories after a routing rename', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
      makeEdge('${classify.result.result.category} == "Accounts"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: unknown category "Accounts"',
      'Classify topic: no route for category "Support"',
    ]);
  });

  it('warns when a broad route overlaps a specific route', () => {
    const edges = [
      makeEdge('${classify.result.result.matched}'),
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: multiple actions for category "Billing"',
    ]);
  });

  it('warns once when several matched broad routes are configured', () => {
    const edges = [
      makeEdge('${classify.result.result.matched}'),
      makeEdge('${classify.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: multiple broad routes',
    ]);
  });

  it('warns once when an unconditional route overlaps a matched route', () => {
    const edges = [
      makeEdge(),
      makeEdge('${classify.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: multiple broad routes',
    ]);
  });

  it('does not repeat the broad route warning per category', () => {
    const edges = [
      makeEdge('${classify.result.result.matched}'),
      makeEdge('${classify.result.result.matched}'),
      makeEdge('${classify.result.result.category} == "Billing"'),
      makeEdge('${classify.result.result.category} == "Support"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: multiple broad routes',
    ]);
  });

  it('warns when several exact routes target the same category', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(
      topicRoutingWarnings([makeNode({ categories: ['Billing'] })], edges),
    ).toEqual([
      'Classify topic: multiple actions for category "Billing"',
    ]);
  });

  it('warns about configured categories with no route', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([
      'Classify topic: no route for category "Support"',
    ]);
  });

  it('handles punctuation in node ids', () => {
    const nodeId = 'classify.topic/v2 (draft)';
    const node = makeNode({
      id: nodeId,
      categories: ['Billing'],
    });
    const edges = [
      makeEdge('${classify.topic/v2 (draft).result.result.matched}', {
        source: nodeId,
      }),
      makeEdge('not ${classify.topic/v2 (draft).result.result.matched}', {
        source: nodeId,
      }),
    ];

    expect(topicRoutingWarnings([node], edges)).toEqual([]);
  });

  it('accepts reversed category conditions with either quote and extra spaces', () => {
    const edges = [
      makeEdge("  ${classify.result.result.category}   ==   'Billing'  "),
      makeEdge('"Support" == ${classify.result.result.category}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });

  it('supports category conditions from edge data and the edge itself', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
      makeDataEdge('${classify.result.result.category} == "Support"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });

  it('accepts either service field case-insensitively', () => {
    const node = makeNode({
      data: {
        action: 'classify_text',
        service: ' AI ',
        categories: ['Billing'],
        label: 'Classify topic',
      },
    });
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([node], edges)).toEqual([]);
  });

  it('prefers a string condition from edge data', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Support"', {
        data: {
          condition: '${classify.result.result.category} == "Billing"',
        },
      }),
    ];

    expect(
      topicRoutingWarnings([makeNode({ categories: ['Billing'] })], edges),
    ).toEqual([]);
  });

  it('skips classifiers with dynamic categories', () => {
    const node = makeNode({ categories: ['Billing', '${topic}'] });
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([node], edges)).toEqual([]);
  });

  it('normalizes static categories with extra outer spaces', () => {
    const node = makeNode({ categories: ['  Billing  '] });
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([node], edges)).toEqual([]);
  });

  it('does not trim quoted category contents when matching configured labels', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == " Billing "'),
    ];

    expect(
      topicRoutingWarnings([makeNode({ categories: ['Billing'] })], edges),
    ).toEqual([
      'Classify topic: unknown category " Billing "',
      'Classify topic: no route for category "Billing"',
    ]);
  });

  it('skips data without categories instead of applying defaults', () => {
    const node = makeNode({
      data: {
        action: 'classify_text',
        serviceId: 'ai',
        label: 'Classify topic',
      },
    });
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    expect(topicRoutingWarnings([node], edges)).toEqual([]);
  });

  it('skips non-classifier and malformed nodes', () => {
    const nodes = [
      makeNode({ action: 'send_message' }),
      makeNode({ serviceId: 'openai' }),
      makeNode({
        data: { action: 'classify_text', serviceId: 'ai', label: 'Classify topic' },
      }),
      makeNode({ categories: 'Billing' }),
      makeNode({ categories: ['Billing', 3] }),
      makeNode({ label: 42 }),
      makeNode({ data: null }),
    ];
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing"'),
    ];

    for (const node of nodes) {
      expect(topicRoutingWarnings([node], edges)).toEqual([]);
    }
  });

  it('does not infer coverage from compound or unrelated classifier conditions', () => {
    const edges = [
      makeEdge(
        'priority == "High" && ${classify.result.result.category} == "Billing"',
      ),
      makeEdge('${other.result.result.category} == "Accounts"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });

  it('does not infer coverage when custom conditions are present', () => {
    const edges = [
      makeEdge('${classify.result.result.category} == "Billing" && score > 10'),
      makeEdge('${other.result.result.matched}'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });

  it('preserves intentional fan-out to different categories', () => {
    const edges = [
      makeDataEdge('${classify.result.result.category} == "Billing"'),
      makeDataEdge('${classify.result.result.category} == "Support"'),
    ];

    expect(topicRoutingWarnings([makeNode()], edges)).toEqual([]);
  });
});
