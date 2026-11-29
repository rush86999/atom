import React from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { renderWithProviders as render } from '../../tests/test-utils';
import '@testing-library/jest-dom';
import { rest } from 'msw';
import { server } from '@/tests/mocks/server';

const mockToast = jest.fn();
const mockPost = jest.fn();
jest.mock('@/components/ui/use-toast', () => ({
  useToast: () => ({ toast: mockToast, dismiss: jest.fn(), toasts: [] }),
  ToastProvider: ({ children }: any) => children,
}));
jest.mock('../../lib/api-client', () => ({ apiClient: { post: (...args: any[]) => mockPost(...args) } }));
jest.mock('@/lib/user-role', () => ({ useUserRole: () => ({ isSupervisor: true, loading: false, userId: 'review-owner' }) }));
jest.mock('next/router', () => ({ useRouter: () => ({ pathname: '/settings', query: {}, push: jest.fn() }) }));
jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: require('../../tests/helpers/wsMock').createWebSocketMock({ isConnectedOf: () => false }),
}));
jest.mock('@/components/Voice/VoiceInput', () => ({ VoiceInput: () => <div /> }));
import { GlobalChatWidget } from '../GlobalChatWidget';

beforeEach(() => {
  jest.clearAllMocks();
  localStorage.clear();
  server.resetHandlers();
  server.use(
    rest.get('/api/agents/approvals/pending', (_req, res, ctx) => res(ctx.json([
      { id: 'review-one', action_type: 'never_autonomous_task', reason: 'Review the saved task' },
    ]))),
    rest.get('*/api/maturity/proposals', (_req, res, ctx) => res(ctx.json({ proposals: [] }))),
  );
});

async function openApproval() {
  render(<GlobalChatWidget />);
  fireEvent.click(document.querySelector('button.rounded-full') as HTMLElement);
  return await screen.findByRole('button', { name: 'Approve' });
}

it.each(['legacy', 'alias'])('shows continuing, not complete, for the %s response envelope', async shape => {
  const resume = { kind: 'agent_job', status: 'scheduled', resumed: false, job_id: 'original-job', execution_id: 'original-execution' };
  mockPost.mockResolvedValue({ data: shape === 'legacy' ? { success: true, data: { resume } } : { success: true, resume } });
  fireEvent.click(await openApproval());
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
    title: 'Action approved', description: 'Permission recorded. Your original task is continuing; completion is not yet confirmed.',
  })));
  expect(mockPost).toHaveBeenCalledWith('/api/agents/approvals/review-one', { decision: 'approved' }, { retry: false });
  expect(screen.queryByText('Approval Required')).not.toBeInTheDocument();
});

it('disables both decisions and sends once while confirmation is pending', async () => {
  let resolve!: (value: any) => void;
  mockPost.mockImplementation(() => new Promise(r => { resolve = r; }));
  const approve = await openApproval();
  fireEvent.click(approve); fireEvent.click(approve);
  expect(approve).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  resolve({ data: { success: true } });
  await waitFor(() => expect(screen.queryByText('Approval Required')).not.toBeInTheDocument());
});

it('keeps the review and gives reconciliation guidance after lost confirmation', async () => {
  mockPost.mockRejectedValue(new Error('controlled unavailable confirmation'));
  fireEvent.click(await openApproval());
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
    title: 'Decision confirmation unavailable',
    description: 'Refresh approvals and inspect the original task before trying again.',
  })));
  expect(screen.getByText('Approval Required')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
  expect(mockPost).toHaveBeenCalledTimes(1);
});


it('retains the original locator and authorized progress when decision confirmation is lost', async () => {
  server.use(
    rest.get('/api/agents/approvals/pending', (_req, res, ctx) => res(ctx.json([
      { id: 'review-one', action_type: 'never_autonomous_task', reason: 'Review the saved task',
        task_job: { agent_id: 'a1', job_id: 'original-job', execution_id: 'original-execution' } },
    ]))),
    rest.get('*/api/agents/a1/jobs/original-job', (_req, res, ctx) => res(ctx.json({
      data: { agent_id: 'a1', job_id: 'original-job', execution_id: 'original-execution', job_status: 'running' },
    }))),
  );
  mockPost.mockRejectedValue(new Error('controlled lost response'));
  fireEvent.click(await openApproval());
  await waitFor(() => expect(screen.getByTestId('agent-job-status')).toHaveTextContent('Working'));
  expect(JSON.parse(localStorage.getItem('atom.agent-job.last.review-owner')!))
    .toEqual({ agentId: 'a1', jobId: 'original-job' });
  expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Decision confirmation unavailable' }));
  expect(mockPost).toHaveBeenCalledTimes(1);
});

it('reloads an opaque cached locator through the existing job GET without another decision', async () => {
  localStorage.setItem('atom.agent-job.last.review-owner', JSON.stringify({ agentId: 'a1', jobId: 'original-job' }));
  server.use(rest.get('*/api/agents/a1/jobs/original-job', (_req, res, ctx) => res(ctx.json({
    data: { agent_id: 'a1', job_id: 'original-job', execution_id: 'original-execution',
      job_status: 'success', result: { status: 'success', output: 'Verified original output' } },
  }))));
  render(<GlobalChatWidget />);
  fireEvent.click(document.querySelector('button.rounded-full') as HTMLElement);
  await waitFor(() => expect(screen.getByTestId('agent-job-status')).toHaveTextContent('Completed'));
  expect(screen.getByText('Verified original output')).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

it('refreshes an earlier waiting read after the decision is acknowledged', async () => {
  let reads = 0;
  let acknowledge!: (value: any) => void;
  server.use(
    rest.get('/api/agents/approvals/pending', (_req, res, ctx) => res(ctx.json([
      { id: 'review-one', action_type: 'never_autonomous_task', reason: 'Review the saved task',
        task_job: { agent_id: 'a1', job_id: 'original-job', execution_id: 'original-execution' } },
    ]))),
    rest.get('*/api/agents/a1/jobs/original-job', (_req, res, ctx) => {
      reads += 1;
      return res(ctx.json({ data: { agent_id: 'a1', job_id: 'original-job',
        execution_id: 'original-execution', job_status: reads === 1 ? 'waiting' : 'running',
        wait_unavailable: reads === 1 } }));
    }),
  );
  mockPost.mockImplementation(() => new Promise(resolve => { acknowledge = resolve; }));
  fireEvent.click(await openApproval());
  await waitFor(() => expect(screen.getByTestId('agent-job-status')).toHaveTextContent('Waiting'));
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  acknowledge({ data: { success: true, resume: { kind: 'agent_job', status: 'scheduled', resumed: false } } });
  await waitFor(() => expect(screen.getByTestId('agent-job-status')).toHaveTextContent('Working'));
  expect(reads).toBeGreaterThanOrEqual(2);
  expect(mockPost).toHaveBeenCalledTimes(1);
});
