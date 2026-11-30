import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('@/lib/api', () => ({ apiClient: {
  get: (...args: unknown[]) => mockGet(...args),
  post: (...args: unknown[]) => mockPost(...args),
} }));
jest.mock('@/hooks/useWebSocket', () => ({
  useWebSocket: require('../../../tests/helpers/wsMock').createWebSocketMock(),
}));
import { AutoDevReviewPanel } from '../AutoDevReviewPanel';
const candidate = { kind: 'skill', id: 'review-skill', agent_id: 'agent-1',
  name: 'Review recovery', description: 'Synthetic skill', failure: '', code: 'return 1',
  status: 'pending', created_at: null, review_version: 'review-version-one' };
beforeEach(() => {
  mockPost.mockReset(); mockGet.mockReset(); window.localStorage.clear();
  mockGet.mockImplementation((url: string) => {
    if (url.includes('/candidates')) return Promise.resolve({ data: { data: {
      candidates: url.includes('status=pending') ? [candidate] : [], count: 1,
      review_context: { principal_id: 'reviewer', tenant_id: 'tenant-review', workspace_id: 'ws-review' },
    } } });
    return Promise.resolve({ data: { data: { guidance: [], tool_errors: [] } } });
  });
});
async function mounted() {
  render(<AutoDevReviewPanel agentId="agent-1" />);
  await screen.findByText('Review recovery');
}
it('uses the viewed version, stable operation query and no automatic mutation retry', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  const [path, , config] = mockPost.mock.calls[0];
  const url = new URL(path, 'http://localhost');
  expect(url.searchParams.get('operation_id')).toBeTruthy();
  expect(url.searchParams.get('expected_review_version')).toBe('review-version-one');
  expect(config).toEqual(expect.objectContaining({ retry: false }));
});
it('synchronously refuses duplicate decision taps', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  await mounted(); const button = screen.getByRole('button', { name: 'Approve' });
  fireEvent.click(button); fireEvent.click(button);
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
});
it('does not invite a new decision after an unknown confirmation', async () => {
  mockPost.mockRejectedValue({ response: { status: 503, data: { detail: {
    error: { code: 'REVIEW_COMMIT_OUTCOME_UNKNOWN' }, verification: { effect: 'unknown' },
  } } } });
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(screen.queryByText(/try again/i)).not.toBeInTheDocument());
  expect(await screen.findByText(/confirmation/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
});
