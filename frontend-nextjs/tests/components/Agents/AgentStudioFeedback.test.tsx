import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AgentStudio from '../../../components/Agents/AgentStudio';
import { apiClient } from '../../../lib/api';
jest.mock('../../../lib/api', () => {
  const client = { get: jest.fn(), post: jest.fn() };
  return { __esModule: true, apiClient: client, default: client };
});
let mockBackendViewerId: string | null = 'user-one';
jest.mock('../../../lib/user-role', () => ({ useUserRole: () => ({ userId: mockBackendViewerId }) }));
let mockFeedbackSession: any;
jest.mock('next-auth/react', () => ({ useSession: () => mockFeedbackSession }));
const mockToast = jest.fn();
jest.mock('../../../components/ui/use-toast', () => ({ useToast: () => ({ toast: mockToast }) }));
const mockOnMessage = jest.fn(() => () => {});
const mockSubscribe = jest.fn();
jest.mock('../../../hooks/useWebSocket', () => ({ useWebSocket: () => ({ isConnected: false, onMessage: mockOnMessage, subscribe: mockSubscribe }) }));
jest.mock('../../../components/Agents/AutoDevReviewPanel', () => ({ AutoDevReviewPanel: () => null }));
jest.mock('../../../components/ui/dialog', () => ({
  Dialog: ({ open, children }: any) => open ? <div>{children}</div> : null,
  DialogContent: ({ children }: any) => <div>{children}</div>,
  DialogHeader: ({ children }: any) => <div>{children}</div>,
  DialogTitle: ({ children }: any) => <h2>{children}</h2>,
  DialogFooter: ({ children }: any) => <div>{children}</div>,
}));
const get = apiClient.get as jest.Mock;
const post = apiClient.post as jest.Mock;
const agent = { id: 'agent-one', name: 'Synthetic agent', category: 'Operations', status: 'student' };
const op = 'agent:feedback:synthetic-operation';
const receipt = { operation_id: op, audit_id: op, feedback_id: 'feedback-one', adjudication: 'pending',
  verification: { status: 'verified', effect: 'committed' } };
beforeEach(() => {
  jest.clearAllMocks(); sessionStorage.clear();
  mockBackendViewerId = 'user-one';
  mockFeedbackSession = { status: 'authenticated', data: { user: { id: 'user-one' } } };
  Object.defineProperty(globalThis.crypto, 'randomUUID', { configurable: true, value: () => 'synthetic-operation' });
  get.mockImplementation((url: string) => Promise.resolve(url === '/api/agents/' ? { data: [agent] }
    : { data: { data: { ...receipt, verification: { status: 'already_applied', effect: 'committed' } } } }));
  post.mockImplementation((url: string) => Promise.resolve(url.endsWith('/run')
    ? { data: { status: 'completed', result: { steps: [{ step: 1, thought: 'Synthetic thought', output: 'Synthetic output' }] } } }
    : { data: { data: receipt } }));
});
async function openFeedback() {
  fireEvent.click(await screen.findByRole('button', { name: 'Configure' }));
  fireEvent.change(screen.getByPlaceholderText('Enter a task to run now...'), { target: { value: 'Synthetic task' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run test task' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Give feedback on step 1' }));
  fireEvent.change(screen.getByPlaceholderText('Explain what the agent should have done...'), { target: { value: 'Synthetic correction' } });
}

test('actual correction handler submits one stable intent and reports pending review honestly', async () => {
  render(<AgentStudio />);
  await openFeedback();
  fireEvent.click(screen.getByRole('button', { name: 'Submit Correction' }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
    title: 'Feedback recorded', description: 'Your correction is recorded and awaiting review.',
  })));
  const writes = post.mock.calls.filter(([url]) => url.endsWith('/feedback'));
  expect(writes).toHaveLength(1);
  expect(writes[0][2]).toEqual({ params: { operation_id: op, expected_actor_id: 'user-one' }, retry: false, baseURL: '' });
  expect(sessionStorage.length).toBe(0);
});

test('lost confirmation survives actual component remount and offers GET recovery without another POST', async () => {
  post.mockImplementation((url: string) => url.endsWith('/feedback')
    ? Promise.reject({ response: { status: 503, data: { detail: { verification: { effect: 'unknown' } } } } })
    : Promise.resolve({ data: { status: 'completed', result: { steps: [{ step: 1, thought: 'Synthetic thought' }] } } }));
  const first = render(<AgentStudio />);
  await openFeedback();
  fireEvent.click(screen.getByRole('button', { name: 'Submit Correction' }));
  await screen.findByRole('button', { name: 'Check original feedback' });
  expect(screen.getByRole('button', { name: 'Submit Correction' })).toBeDisabled();
  first.unmount();
  render(<AgentStudio />);
  fireEvent.click(await screen.findByRole('button', { name: 'Configure' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Check original feedback' }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Original feedback found' })));
  expect(post.mock.calls.filter(([url]) => url.endsWith('/feedback'))).toHaveLength(1);
  expect(get).toHaveBeenCalledWith(`/api/agents/agent-one/feedback/operations/${encodeURIComponent(op)}`, { retry: false, baseURL: '' });
});


test('SDK-only canonical identity binds the feedback intent without a legacy token identity', async () => {
  mockBackendViewerId = null;
  mockFeedbackSession = { status: 'authenticated', data: { user: { id: 'sdk-viewer' } } };
  render(<AgentStudio />);
  await openFeedback();
  fireEvent.click(screen.getByRole('button', { name: 'Submit Correction' }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Feedback recorded' })));
  const writes = post.mock.calls.filter(([url]) => url.endsWith('/feedback'));
  expect(writes[0][2]).toEqual({ params: { operation_id: op, expected_actor_id: 'sdk-viewer' }, retry: false, baseURL: '' });
});

test('unavailable backend and SDK identity cannot dispatch feedback', async () => {
  mockBackendViewerId = null;
  mockFeedbackSession = { status: 'unauthenticated', data: null };
  render(<AgentStudio />);
  await openFeedback();
  expect(screen.getByRole('button', { name: 'Submit Correction' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Submit Correction' }));
  expect(post.mock.calls.filter(([url]) => url.endsWith('/feedback'))).toHaveLength(0);
});
