import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import WorkflowBuilder from '@/pages/workflows/builder';

const mockToast = jest.fn();
jest.mock('@/components/ui/use-toast', () => ({ useToast: () => ({ toast: mockToast }) }));
jest.mock('next/router', () => ({ useRouter: () => ({ query: {}, isReady: true }) }));
jest.mock('reactflow', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MiniMap: () => null,
  Controls: () => null,
  Background: () => null,
  Panel: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  useNodesState: (initial: unknown) => [...React.useState(initial), jest.fn()],
  useEdgesState: (initial: unknown) => [...React.useState(initial), jest.fn()],
}));

beforeEach(() => mockToast.mockClear());
afterEach(() => jest.restoreAllMocks());

test.each([
  ['completed', 'Completed!'],
  [' RUNNING ', 'Running'],
  ['paused', 'Paused'],
  ['failed', 'Failed'],
  ['cancelled', 'Cancelled'],
  ['pending', 'Unknown Status'],
  ['constructor', 'Unknown Status'],
  [undefined, 'Unknown Status'],
])('reports %s as %s after a launch', async (status, title) => {
  const template = { template_id: 'fixture-1', name: 'Synthetic starter', steps: [] };
  const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async (input) => {
    const path = String(input);
    const data = path.endsWith('/execute') ? { workflow_status: status }
      : path.endsWith('/fixture-1') ? template : [template];
    return { ok: true, json: async () => data } as Response;
  });
  render(<WorkflowBuilder />);
  await screen.findByRole('option', { name: 'Synthetic starter' });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'fixture-1' } });
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Loaded' })));
  mockToast.mockClear();
  fireEvent.click(screen.getByRole('button', { name: 'Run', exact: true }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title })));
  expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith('/execute'))).toHaveLength(1);
});
