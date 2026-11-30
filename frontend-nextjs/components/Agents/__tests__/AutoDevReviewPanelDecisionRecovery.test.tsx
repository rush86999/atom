import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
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
  status: 'pending', created_at: null, code_complete: true, review_version: 'review-version-one' };
let mockPending: any[];
let mockValidated: any[];
let mockContext: any;
beforeEach(() => {
  mockPost.mockReset(); mockGet.mockReset(); window.localStorage.clear();
  mockPending = [candidate]; mockValidated = [];
  mockContext = { principal_id: 'reviewer', tenant_id: 'tenant-review', workspace_id: 'ws-review' };
  mockGet.mockImplementation((url: string) => {
    if (url.includes('/candidates')) return Promise.resolve({ data: { data: {
      candidates: url.includes('status=pending') ? mockPending : mockValidated, count: 1,
      review_context: mockContext,
    } } });
    return Promise.resolve({ data: { data: { guidance: [], tool_errors: [] } } });
  });
});
async function mounted() {
  const rendered = render(<AutoDevReviewPanel agentId="agent-1" />);
  await screen.findByText('Review recovery');
  return rendered;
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
  act(() => { fireEvent.click(button); fireEvent.click(button); });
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

function confirmed(path: string) {
  const url = new URL(path, 'http://localhost');
  return { data: { success: true, data: {
    id: 'review-skill', status: url.pathname.endsWith('/approve') ? 'validated' : 'rejected',
    operation_id: url.searchParams.get('operation_id'), audit_id: 'review-audit',
    reviewed_version: url.searchParams.get('expected_review_version'),
    verification: { effect: 'committed', status: 'verified' },
  } } };
}
it('confirms only the bound receipt and refreshes to the separate Apply step', async () => {
  mockPost.mockImplementation((path: string) => {
    mockPending = [];
    mockValidated = [{ ...candidate, status: 'validated', apply_eligible: true, review_version: 'after-review' }];
    return Promise.resolve(confirmed(path));
  });
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(await screen.findByText('Approved.')).toBeInTheDocument();
  expect(await screen.findByRole('button', { name: 'Apply' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Check original decision' })).not.toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledTimes(1); // Never auto-apply after review.
});
it('reload retains the original operation and requires explicit reconciliation', async () => {
  mockPost.mockRejectedValue({ response: { status: 503, data: { detail: { verification: { effect: 'unknown' } } } } });
  const first = await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await screen.findByText(/confirmation unavailable/i);
  const original = new URL(mockPost.mock.calls[0][0], 'http://localhost');
  const stored = Object.keys(window.localStorage).filter(k => k.startsWith('atom.skill-review.ref.'));
  expect(stored).toHaveLength(1);
  expect(window.localStorage.getItem(stored[0])).not.toContain('return 1');
  first.unmount();
  mockPending = []; mockValidated = [{ ...candidate, status: 'validated', apply_eligible: true, review_version: 'after-review' }];
  await mounted();
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  mockPost.mockImplementation((path: string) => Promise.resolve(confirmed(path)));
  fireEvent.click(screen.getByRole('button', { name: 'Check original decision' }));
  expect(await screen.findByText('Original review decision confirmed.')).toBeInTheDocument();
  const replay = new URL(mockPost.mock.calls[1][0], 'http://localhost');
  expect(replay.searchParams.get('operation_id')).toBe(original.searchParams.get('operation_id'));
  expect(replay.searchParams.get('expected_review_version')).toBe('review-version-one');
  expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled();
});
it('a different server principal cannot inherit the cached decision', async () => {
  mockPost.mockRejectedValue(new Error('synthetic transport loss'));
  const first = await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await screen.findByText(/confirmation unavailable/i); first.unmount();
  mockContext = { ...mockContext, principal_id: 'another-reviewer' };
  await mounted();
  expect(screen.queryByRole('button', { name: 'Check original decision' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled();
  expect(mockPost).toHaveBeenCalledTimes(1);
});
it('does not call an unverified HTTP200 an approval', async () => {
  mockPost.mockResolvedValue({ data: { success: true } });
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await screen.findByText(/confirmation unavailable/i);
  expect(screen.queryByText('Approved.')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
});
it('an explicit no-effect conflict is a refusal, never already recorded success', async () => {
  mockPost.mockRejectedValue({ response: { status: 409, data: { detail: {
    error: { code: 'STALE_REVIEW_VIEW' }, verification: { effect: 'none' },
  } } } });
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(await screen.findByText(/decision was refused/i)).toBeInTheDocument();
  expect(screen.queryByText(/already recorded/i)).not.toBeInTheDocument();
  expect(screen.queryByText('Approved.')).not.toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledTimes(1);
});
it('does not dispatch when the intention cannot be retained safely', async () => {
  await mounted();
  const blocked = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('storage unavailable'); });
  try {
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText(/No decision was sent/i)).toBeInTheDocument();
    expect(mockPost).not.toHaveBeenCalled();
  } finally { blocked.mockRestore(); }
});

it('does not accept a malformed audit identity as a confirmed receipt', async () => {
  mockPost.mockImplementation((path: string) => {
    const response = confirmed(path);
    response.data.data.audit_id = true as any;
    return Promise.resolve(response);
  });
  await mounted(); fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await screen.findByText(/confirmation unavailable/i);
  expect(screen.queryByText('Approved.')).not.toBeInTheDocument();
});
it('explains why an incomplete proposal cannot be reviewed', async () => {
  mockPending = [{ ...candidate, code_complete: false }];
  await mounted();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
  expect(screen.getByText(/load the complete current proposal/i)).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});
