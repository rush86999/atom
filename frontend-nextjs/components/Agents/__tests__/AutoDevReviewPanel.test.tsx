/**
 * AutoDevReviewPanel tests — the supervisor journey for the evolution
 * harness: pending fix proposals (Memento skills / AlphaEvolver tool
 * mutations) render with approve/reject, approved-but-not-applied skills get
 * a separate explicit typed Apply step, applied/promoted lessons keep their
 * current instructions while a reviewer drafts a correction, tool-error
 * patterns surface for the selected agent, and empty states explain the
 * contract.
 */

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();

// The panel reads frames through the socket's `onMessage` listener, so the mock
// delivers to listeners as well as to the state slot.
import { wsMock } from '../../../tests/helpers/wsMock';

jest.mock('@/hooks/useWebSocket', () => ({
  __esModule: true,
  useWebSocket: require('../../../tests/helpers/wsMock').createWebSocketMock(),
}));

jest.mock('@/lib/api', () => ({
  __esModule: true,
  apiClient: {
    get: (...args: unknown[]) => mockGet(...args),
    post: (...args: unknown[]) => mockPost(...args),
    put: (...args: unknown[]) => mockPut(...args),
  },
}));

import { AutoDevReviewPanel } from '../AutoDevReviewPanel';

const PENDING_MUTATION = {
  kind: 'mutation',
  id: 'mut-1',
  agent_id: null,
  name: 'outlook.search_emails',
  description: 'Proposed fix for recurring tool failure in outlook.search_emails',
  failure: "tool_error: 400 Syntax error: character '@' is not valid",
  code: 'def search_emails(...): ...',
  status: 'pending',
  created_at: '2026-09-02T12:00:00Z',
};

const PENDING_SKILL = {
  kind: 'skill',
  id: 'skill-1',
  agent_id: 'agent-1',
  name: 'repair_outlook_search',
  description: 'repair outlook customer email search failures',
  failure: 'outlook search failed on the customer email',
  code: 'def repair_outlook_search():\n    return []',
  status: 'pending',
  created_at: '2026-09-02T11:00:00Z',
};

const VALIDATED_SKILL = {
  ...PENDING_SKILL,
  status: 'validated',
  reviewed: true,
  apply_eligible: true,
  created_at: '2026-09-02T13:00:00Z',
};

// Machine validation writes `validated` without a human review binding.
const MACHINE_VALIDATED_SKILL = {
  ...PENDING_SKILL,
  id: 'skill-machine',
  status: 'validated',
  reviewed: false,
  apply_eligible: false,
};

// A review exists but no longer matches the current material/scope.
const STALE_BINDING_SKILL = {
  ...PENDING_SKILL,
  id: 'skill-stale',
  status: 'validated',
  reviewed: true,
  apply_eligible: false,
};

const VALIDATED_MUTATION = {
  ...PENDING_MUTATION,
  id: 'mut-validated',
  status: 'validated',
};

const PROMOTED_SKILL = {
  ...PENDING_SKILL,
  id: 'skill-promoted',
  status: 'promoted',
  replacement_eligible: true,
  reviewed_instructions: 'Always search by the verified customer email before quoting.',
};

const INELIGIBLE_PROMOTED_SKILL = {
  ...PROMOTED_SKILL,
  id: 'skill-promoted-ineligible',
  replacement_eligible: false,
};

const PROMOTED_MUTATION = {
  ...PENDING_MUTATION,
  id: 'mut-promoted',
  status: 'promoted',
  replacement_eligible: true,
  reviewed_instructions: 'Never send mail without confirmation.',
};

const TOOL_ERRORS_RESPONSE = {
  data: {
    tool_errors: [
      {
        signature: 'outlook.search_emails',
        count: 3,
        last_error: "tool_error: 400 Syntax error: character '@' is not valid",
        last_seen: '2026-09-02T12:00:00+00:00',
      },
    ],
    count: 1,
  },
};

const GUIDANCE_RESPONSE = {
  data: {
    guidance: [
      {
        id: 'g1',
        agent_id: 'agent-1',
        kind: 'tool_error_pattern',
        title: 'outlook.search_emails has failed 3× recently',
        detail: "tool_error: 400 Syntax error: character '@' is not valid",
        importance: 2,
        timestamp: '2026-09-02T12:00:00Z',
      },
    ],
    count: 1,
  },
};

const candidateResponse = (candidates: any[]) => ({
  data: { data: {
    candidates: candidates.map(c => c.kind === 'skill' ? { ...c, code_complete: true,
      review_version: `fixture-view-${c.id}-${c.status}-${!!c.apply_eligible}` } : c),
    count: candidates.length,
    review_context: { principal_id: 'reviewer', tenant_id: 'tenant-review', workspace_id: 'ws-review' },
  } },
});
const confirmedReview = (path: string) => {
  const url = new URL(path, 'http://localhost');
  const parts = url.pathname.split('/');
  const id = parts[parts.length - 2];
  return { data: { success: true, data: {
    id, status: url.pathname.endsWith('/approve') ? 'validated' : 'rejected',
    operation_id: url.searchParams.get('operation_id'), audit_id: `audit-${id}`,
    reviewed_version: url.searchParams.get('expected_review_version'),
    verification: { effect: 'committed', status: 'verified' },
  } } };
};
const confirmedScopeUpdate = (path: string) => {
  const url = new URL(path, 'http://localhost');
  const parts = url.pathname.split('/');
  const id = parts[parts.length - 2];
  return { data: { success: true, data: {
    id, status: 'pending',
    operation_id: url.searchParams.get('operation_id'), audit_id: `audit-${id}`,
    reviewed_version: url.searchParams.get('expected_review_version'),
    verification: { effect: 'committed', status: 'verified' },
  } } };
};

function mockLists({
  pending = [] as any[],
  validated = [] as any[],
  promoted = [] as any[],
}: { pending?: any[]; validated?: any[]; promoted?: any[] } = {}) {
  mockGet.mockImplementation((url: string) => {
    const target = String(url);
    if (target.includes('/api/autodev/candidates')) {
      const rows = target.includes('status=validated')
        ? validated
        : target.includes('status=promoted')
          ? promoted
          : pending;
      return Promise.resolve(candidateResponse(rows));
    }
    if (target.includes('/guidance')) {
      return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
    }
    return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
  });
}

const candidateGetCalls = (status: string) =>
  mockGet.mock.calls.filter(
    ([url]) => String(url).includes('/api/autodev/candidates?') &&
      String(url).includes(`status=${status}`)
  );

describe('AutoDevReviewPanel', () => {
  beforeEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
    mockPut.mockReset();
    window.localStorage.clear();
    mockPost.mockImplementation((url: string) => Promise.resolve(confirmedReview(url)));
    wsMock().reset();
  });

  it('renders pending fix proposals and approves them', async () => {
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('/candidates')) {
        return Promise.resolve(candidateResponse([PENDING_MUTATION]));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: GUIDANCE_RESPONSE });
      }
      return Promise.resolve({ data: TOOL_ERRORS_RESPONSE });
    });
    mockPost.mockResolvedValue({ data: { success: true } });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getAllByText('outlook.search_emails').length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText(/400 Syntax error/).length).toBeGreaterThan(0);
    expect(screen.getByText(/has failed 3/)).toBeInTheDocument();
    // A pending tool mutation keeps its approve/reject lifecycle and has no
    // typed prompt-skill Apply path.
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith('/api/autodev/mutations/mut-1/approve');
    });
  });

  it('surfaces recent tool errors for the selected agent', async () => {
    mockGet.mockImplementation((url: string) => {
      if (String(url).includes('/candidates')) {
        return Promise.resolve(candidateResponse([]));
      }
      return Promise.resolve({ data: TOOL_ERRORS_RESPONSE });
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByText('outlook.search_emails')).toBeInTheDocument();
      expect(screen.getByText('3×')).toBeInTheDocument();
    });
  });

  it('shows the nothing-pending contract when empty', async () => {
    mockLists();

    render(<AutoDevReviewPanel />);

    await waitFor(() => {
      expect(
        screen.getByText(/No pending fixes/)
      ).toBeInTheDocument();
    });
    expect(screen.queryByText('Recent tool errors')).not.toBeInTheDocument();
    expect(screen.queryByTestId('autodev-approved-skills')).not.toBeInTheDocument();
  });

  it('requests pending and approved lists in the selected employee scope', async () => {
    mockLists();

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(mockGet).toHaveBeenCalledWith(
        '/api/autodev/candidates?status=pending&agent_id=agent-1'
      );
      expect(mockGet).toHaveBeenCalledWith(
        '/api/autodev/candidates?status=validated&agent_id=agent-1'
      );
    });
  });

  it('keeps approval separate from application (approve does not apply)', async () => {
    let approved = false;
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('/api/autodev/candidates')) {
        const rows = target.includes('status=validated')
          ? (approved ? [VALIDATED_SKILL] : [])
          : (approved ? [] : [PENDING_SKILL]);
        return Promise.resolve(candidateResponse(rows));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
      }
      return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
    });
    mockPost.mockImplementation((url: string) => {
      if (String(url).split('?')[0] === '/api/autodev/skills/skill-1/approve') {
        approved = true;
        return Promise.resolve(confirmedReview(url));
      }
      return Promise.resolve({ data: { success: true } });
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByText('repair_outlook_search')).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(expect.stringMatching(/^\/api\/autodev\/skills\/skill-1\/approve\?/), undefined, expect.objectContaining({ retry: false }));
      expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
    });
    // Approval records the review; it never triggers the typed apply endpoint
    // (or any execution path) on the reviewer's behalf.
    expect(
      mockPost.mock.calls.some(([url]) => String(url).endsWith('/apply'))
    ).toBe(false);
    expect(
      mockPost.mock.calls.some(([url]) => /execute|run/.test(String(url)))
    ).toBe(false);
  });

  it('keeps machine-validated skills reviewable when eligibility is false or absent', async () => {
    const unflagged = {
      ...PENDING_SKILL,
      id: 'skill-unflagged',
      status: 'validated',
    };
    mockLists({ validated: [MACHINE_VALIDATED_SKILL, unflagged] });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByTestId('autodev-approved-skill-skill-machine')).toBeInTheDocument();
      expect(screen.getByTestId('autodev-approved-skill-skill-unflagged')).toBeInTheDocument();
    });
    // Neither false nor a missing flag is treated as permission to apply.
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Reject' })).toHaveLength(2);

    fireEvent.click(screen.getAllByRole('button', { name: 'Approve' })[0]);

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(expect.stringMatching(/^\/api\/autodev\/skills\/skill-machine\/approve\?/), undefined, expect.objectContaining({ retry: false }));
    });
  });

  it('re-reviews a stale-binding skill and offers Apply only after the fresh approval', async () => {
    let reReviewed = false;
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('/api/autodev/candidates')) {
        const rows = target.includes('status=validated')
          ? [reReviewed ? { ...STALE_BINDING_SKILL, apply_eligible: true } : STALE_BINDING_SKILL]
          : [];
        return Promise.resolve(candidateResponse(rows));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
      }
      return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
    });
    mockPost.mockImplementation((url: string) => {
      if (String(url).split('?')[0] === '/api/autodev/skills/skill-stale/approve') {
        reReviewed = true;
      }
      return Promise.resolve(confirmedReview(url));
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByTestId('autodev-approved-skill-skill-stale')).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(expect.stringMatching(/^\/api\/autodev\/skills\/skill-stale\/approve\?/), undefined, expect.objectContaining({ retry: false }));
      expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument();
  });

  it('applies a validated skill through the typed endpoint and refreshes truthfully', async () => {
    let applied = false;
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('/api/autodev/candidates')) {
        const rows = target.includes('status=validated')
          ? (applied ? [] : [VALIDATED_SKILL])
          : [];
        return Promise.resolve(candidateResponse(rows));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
      }
      return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
    });
    mockPost.mockImplementation((url: string) => {
      if (String(url) === '/api/autodev/skills/skill-1/apply') {
        applied = true;
        return Promise.resolve({
          data: { data: { status: 'promoted', already_applied: false } },
        });
      }
      return Promise.resolve({ data: { success: true } });
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByTestId('autodev-approved-skills')).toBeInTheDocument();
      expect(screen.getByText('repair_outlook_search')).toBeInTheDocument();
    });
    expect(candidateGetCalls('validated')).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith('/api/autodev/skills/skill-1/apply');
      expect(
        screen.getByText(/applied as a typed prompt skill/i)
      ).toBeInTheDocument();
    });
    // The row is removed only because the refreshed server list no longer
    // carries it — not optimistically.
    await waitFor(() => {
      expect(
        screen.queryByTestId('autodev-approved-skill-skill-1')
      ).not.toBeInTheDocument();
    });
    expect(candidateGetCalls('validated')).toHaveLength(2);
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  it('reports an already-applied result without claiming a new application', async () => {
    mockLists({ validated: [VALIDATED_SKILL] });
    mockPost.mockResolvedValue({
      data: { data: { status: 'promoted', already_applied: true } },
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(screen.getByText(/already applied/i)).toBeInTheDocument();
    });
  });

  it('shows a refusal, keeps the approved skill, and refreshes from the server', async () => {
    mockLists({ validated: [VALIDATED_SKILL] });
    mockPost.mockRejectedValue({
      response: {
        status: 409,
        data: { detail: 'stale_review: reviewed material changed' },
      },
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(
        screen.getByTestId('autodev-approved-skill-skill-1')
      ).toBeInTheDocument();
    });
    expect(candidateGetCalls('validated')).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(
        screen.getByText(/stale_review: reviewed material changed/)
      ).toBeInTheDocument();
    });
    // The refusal is not converted into an optimistic success, and the list
    // is re-read so the card reflects server truth.
    expect(candidateGetCalls('validated')).toHaveLength(2);
    expect(
      screen.getByTestId('autodev-approved-skill-skill-1')
    ).toBeInTheDocument();
    expect(
      mockPost.mock.calls.some(([url]) => String(url).endsWith('/approve'))
    ).toBe(false);
  });

  it('does not offer typed apply for a validated tool mutation', async () => {
    mockLists({ validated: [VALIDATED_MUTATION] });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByText(/No pending fixes/)).toBeInTheDocument();
    });
    expect(screen.queryByTestId('autodev-approved-skills')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
  });

  it('shows the agent display name on workspace-wide pending and validated skills', async () => {
    const otherSkill = {
      ...PENDING_SKILL,
      id: 'skill-2',
      agent_id: 'agent-2',
      name: 'repair_calendar_conflicts',
    };
    mockLists({
      pending: [PENDING_SKILL, otherSkill],
      validated: [VALIDATED_SKILL],
    });

    render(
      <AutoDevReviewPanel
        agentNames={{
          'agent-1': 'Ada Lovelace',
          'agent-2': 'Grace Hopper',
        }}
      />
    );

    await waitFor(() => {
      // Pending and validated cards both carry the reviewer-facing name.
      expect(screen.getAllByText('Agent: Ada Lovelace')).toHaveLength(2);
      expect(screen.getByText('Agent: Grace Hopper')).toBeInTheDocument();
    });
    // Opaque agent IDs stay out of the reviewer UI.
    expect(screen.queryByText(/agent-1|agent-2/)).not.toBeInTheDocument();
  });

  it('falls back gracefully without leaking an agent ID when no name is known', async () => {
    mockLists({ pending: [PENDING_SKILL], validated: [VALIDATED_SKILL] });

    render(<AutoDevReviewPanel agentNames={{ 'someone-else': 'Grace Hopper' }} />);

    await waitFor(() => {
      expect(screen.getAllByText('Agent: Unnamed agent')).toHaveLength(2);
    });
    expect(screen.queryByText(/agent-1/)).not.toBeInTheDocument();
    // A missing name never blocks the review action.
    expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Approve' }).length).toBeGreaterThan(0);
  });

  it('marks legacy candidates without recorded applicability as unscoped', async () => {
    mockLists({ pending: [PENDING_SKILL], validated: [VALIDATED_SKILL] });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      // Pending and validated cards both make the legacy absence explicit.
      expect(screen.getAllByTestId('autodev-scope-absent')).toHaveLength(2);
    });
    // Absence is not presented as permission to apply everywhere.
    expect(screen.queryByText(/global|all tasks/i)).not.toBeInTheDocument();
  });

  it('does not use a colliding agentNames entry as the reviewed subject label', async () => {
    const applicability_summary = {
      state: 'usable',
      subject_required: true,
      dimensions: {
        difficulty: ['easy', 'medium'],
        category: ['support'],
        domain: ['email'],
      },
    };
    mockLists({
      pending: [{ ...PENDING_SKILL, applicability_summary }],
      validated: [{ ...VALIDATED_SKILL, applicability_summary }],
    });

    render(
      <AutoDevReviewPanel
        agentNames={{
          'subject-record-1': 'Ada Lovelace',
          'agent-1': 'Grace Hopper',
        }}
      />
    );

    await waitFor(() => {
      // The candidate's own agent name still renders normally.
      expect(screen.getAllByText('Agent: Grace Hopper')).toHaveLength(2);
      // The subject has no reviewer-facing identity here. A coincidentally
      // matching agentNames key must never be used as its label.
      expect(
        screen.getAllByTestId('autodev-scope-subject-unavailable')
      ).toHaveLength(2);
    });
    expect(screen.queryByText(/Ada Lovelace/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/Specific record required/)).toHaveLength(2);
    expect(screen.getAllByText(/identity label unavailable/)).toHaveLength(2);
    // Available dimensions remain visible despite the missing subject label.
    expect(screen.getAllByText(/difficulty: easy, medium/)).toHaveLength(2);
    expect(screen.getAllByText(/category: support/)).toHaveLength(2);
    expect(screen.getAllByText(/domain: email/)).toHaveLength(2);
    // The opaque subject identifier itself is never rendered.
    expect(screen.queryByText(/subject-record-1/)).not.toBeInTheDocument();
  });

  it('shows dimensions for an explicitly subject-free scope', async () => {
    const applicability_summary = {
      state: 'usable',
      subject_required: false,
      dimensions: { domain: ['billing'] },
    };
    mockLists({
      pending: [{ ...PENDING_SKILL, applicability_summary }],
      validated: [{ ...VALIDATED_SKILL, applicability_summary }],
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getAllByText('Allowed task scope:')).toHaveLength(2);
    });
    expect(screen.getAllByText(/domain: billing/)).toHaveLength(2);
    expect(
      screen.queryByTestId('autodev-scope-subject-unavailable')
    ).not.toBeInTheDocument();
  });

  it('keeps an unavailable summary distinct from legacy absence', async () => {
    mockLists({
      pending: [{
        ...PENDING_SKILL,
        applicability_summary: {
          state: 'unavailable',
          subject_required: false,
          dimensions: {},
        },
      }],
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByTestId('autodev-scope-unavailable')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('autodev-scope-absent')).not.toBeInTheDocument();
    expect(screen.queryByText(/subject-record-1/)).not.toBeInTheDocument();
  });

  it('saves an edited lesson scope without approving or applying anything', async () => {
    const originalSummary = {
      state: 'usable',
      subject_required: false,
      dimensions: {
        difficulty: ['easy'],
        category: ['support'],
        domain: ['email'],
      },
    };
    const updatedSummary = {
      state: 'usable',
      subject_required: false,
      dimensions: {
        difficulty: ['hard'],
        domain: ['billing', 'payments'],
      },
    };
    let saved = false;
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('/api/autodev/candidates')) {
        const rows = target.includes('status=validated')
          ? []
          : [{
              ...PENDING_SKILL,
              applicability_summary: saved ? updatedSummary : originalSummary,
            }];
        return Promise.resolve(candidateResponse(rows));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
      }
      return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
    });
    mockPut.mockImplementation((url: string) => {
      saved = true;
      return Promise.resolve(confirmedScopeUpdate(url));
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /edit scope/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /edit scope/i }));
    expect(screen.getByTestId('autodev-scope-editor')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('difficulty'), {
      target: { value: 'hard' },
    });
    fireEvent.change(screen.getByLabelText('category'), {
      target: { value: '' },
    });
    fireEvent.change(screen.getByLabelText('domain'), {
      target: { value: 'billing, payments' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save scope/i }));

    await waitFor(() => {
      expect(mockPut).toHaveBeenCalledTimes(1);
    });
    const [url, body, options] = mockPut.mock.calls[0];
    const parsed = new URL(String(url), 'http://localhost');
    expect(parsed.pathname).toBe(
      '/api/autodev/skills/skill-1/applicability'
    );
    expect(parsed.searchParams.get('operation_id')).toMatch(
      /^reviewed-skill-decision:/
    );
    expect(parsed.searchParams.get('expected_review_version')).toBe(
      'fixture-view-skill-1-pending-false'
    );
    expect(body).toEqual({
      schema: 'atom-reviewed-applicability-1',
      dimensions: {
        difficulty: ['hard'],
        domain: ['billing', 'payments'],
      },
    });
    expect(options).toEqual({ retry: false });

    await waitFor(() => {
      expect(
        screen.getByText(/Review this proposal again/)
      ).toBeInTheDocument();
      expect(screen.getAllByText(/difficulty: hard/).length).toBeGreaterThan(0);
    });
    expect(candidateGetCalls('pending')).toHaveLength(2);
    // Updating scope changes no review or apply decision on its own.
    expect(mockPost).not.toHaveBeenCalled();
  });

  it('requires at least one dimension and cancels without sending', async () => {
    mockLists({
      pending: [{
        ...PENDING_SKILL,
        applicability_summary: {
          state: 'usable',
          subject_required: false,
          dimensions: { domain: ['email'] },
        },
      }],
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /edit scope/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /edit scope/i }));
    fireEvent.change(screen.getByLabelText('domain'), {
      target: { value: '   ' },
    });

    expect(
      screen.getByRole('button', { name: /save scope/i })
    ).toBeDisabled();
    expect(screen.getByText(/Enter at least one scope value/)).toBeInTheDocument();
    expect(mockPut).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByTestId('autodev-scope-editor')).not.toBeInTheDocument();
    expect(mockPut).not.toHaveBeenCalled();
  });

  it('offers no scope edit control for subject-bound or unavailable records', async () => {
    const subjectBound = {
      ...PENDING_SKILL,
      id: 'skill-subject',
      applicability_summary: {
        state: 'usable',
        subject_required: true,
        dimensions: { domain: ['email'] },
      },
    };
    const unavailable = {
      ...VALIDATED_SKILL,
      id: 'skill-unavailable',
      applicability_summary: {
        state: 'unavailable',
        subject_required: false,
        dimensions: {},
      },
    };
    mockLists({ pending: [subjectBound], validated: [unavailable] });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByTestId('autodev-approved-skill-skill-unavailable'))
        .toBeInTheDocument();
      expect(screen.getAllByText('repair_outlook_search').length)
        .toBeGreaterThan(0);
    });
    expect(screen.queryByRole('button', { name: /edit scope/i }))
      .not.toBeInTheDocument();
    expect(screen.queryByText('Edit scope')).not.toBeInTheDocument();
  });

  it('replays an unconfirmed scope update with the same operation and payload', async () => {
    mockLists({
      pending: [{
        ...PENDING_SKILL,
        applicability_summary: {
          state: 'usable',
          subject_required: false,
          dimensions: { difficulty: ['easy'], domain: ['email'] },
        },
      }],
    });
    mockPut
      .mockRejectedValueOnce({ response: { data: {} } })
      .mockImplementationOnce((url: string) =>
        Promise.resolve(confirmedScopeUpdate(url))
      );

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /edit scope/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /edit scope/i }));
    fireEvent.change(screen.getByLabelText('difficulty'), {
      target: { value: 'hard' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save scope/i }));

    await waitFor(() => {
      expect(screen.getByTestId('autodev-scope-update-pending'))
        .toBeInTheDocument();
    });
    expect(mockPut).toHaveBeenCalledTimes(1);
    // The server still shows the old scope; the UI did not move optimistically.
    expect(screen.getAllByText(/difficulty: easy/).length).toBeGreaterThan(0);
    const firstCall = mockPut.mock.calls[0];

    fireEvent.click(
      screen.getByRole('button', { name: /check original scope update/i })
    );

    await waitFor(() => {
      expect(mockPut).toHaveBeenCalledTimes(2);
    });
    const secondCall = mockPut.mock.calls[1];
    expect(secondCall[0]).toBe(firstCall[0]);
    expect(secondCall[1]).toEqual(firstCall[1]);
    expect(secondCall[2]).toEqual(firstCall[2]);
    await waitFor(() => {
      expect(screen.queryByTestId('autodev-scope-update-pending'))
        .not.toBeInTheDocument();
    });
  });

  it('drafts an applied lesson replacement with the item review version and refreshes pending candidates', async () => {
    mockLists({
      promoted: [PROMOTED_SKILL, INELIGIBLE_PROMOTED_SKILL, PROMOTED_MUTATION],
    });
    mockPost.mockResolvedValue({
      data: {
        data: {
          // The replacement creates a new successor, not another version of
          // the applied source candidate.
          candidate_id: 'skill-promoted-replacement',
          status: 'pending',
          operation_id: 'replacement-receipt-1',
          audit_id: 'replacement-receipt-1',
          verification: 'verified',
        },
      },
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(
        screen.getByTestId('autodev-promoted-skill-skill-promoted')
      ).toBeInTheDocument();
    });
    // Only explicit replacement_eligible skill rows are shown.
    expect(
      screen.queryByTestId('autodev-promoted-skill-skill-promoted-ineligible')
    ).not.toBeInTheDocument();
    expect(
      screen.queryByTestId('autodev-promoted-skill-mut-promoted')
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(PROMOTED_SKILL.reviewed_instructions)
    ).toBeInTheDocument();
    expect(candidateGetCalls('pending')).toHaveLength(1);

    expect(
      screen.getAllByText(/separate approve and apply is required/i).length
    ).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText('Corrected instructions'), {
      target: { value: 'Search by verified email, then ask before quoting.' },
    });
    fireEvent.click(screen.getByTestId('autodev-replacement-submit'));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledTimes(1);
    });
    const [url, body, options] = mockPost.mock.calls[0];
    expect(url).toBe('/api/autodev/skills/skill-promoted/replacement');
    expect(body).toEqual({
      instructions: 'Search by verified email, then ask before quoting.',
      // The source item's review_version is the expected review version.
      expected_review_version: 'fixture-view-skill-promoted-promoted-false',
      operation_id: expect.stringMatching(/^reviewed-skill-replacement:/),
    });
    expect(options).toEqual({ retry: false });
    // Drafting never invokes the separate approval or application paths.
    expect(
      mockPost.mock.calls.some(([path]) => String(path).endsWith('/approve'))
    ).toBe(false);
    expect(
      mockPost.mock.calls.some(([path]) => String(path).endsWith('/apply'))
    ).toBe(false);

    await waitFor(() => {
      expect(screen.getByText(/Replacement drafted/)).toBeInTheDocument();
    });
    expect(candidateGetCalls('pending')).toHaveLength(2);
  });

  it('keeps the applied lesson and editor on an unverified replacement and retries with the same operation', async () => {
    mockLists({ promoted: [PROMOTED_SKILL] });
    mockPost.mockResolvedValue({
      data: {
        data: {
          candidate_id: 'skill-promoted-replacement-unverified',
          status: 'pending',
          operation_id: 'replacement-receipt-unverified',
          audit_id: 'replacement-receipt-unverified',
          verification: 'unverified',
        },
      },
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(
        screen.getByTestId('autodev-promoted-skill-skill-promoted')
      ).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText('Corrected instructions'), {
      target: { value: 'Search by verified email only.' },
    });
    fireEvent.click(screen.getByTestId('autodev-replacement-submit'));

    await waitFor(() => {
      expect(screen.getByText(/not verified/i)).toBeInTheDocument();
    });
    // The existing panel, editor and typed content stay visible.
    expect(
      screen.getByTestId('autodev-promoted-skill-skill-promoted')
    ).toBeInTheDocument();
    expect(screen.getByTestId('autodev-replacement-editor')).toBeInTheDocument();
    expect(screen.getByLabelText('Corrected instructions')).toHaveValue(
      'Search by verified email only.'
    );
    expect(candidateGetCalls('pending')).toHaveLength(1);

    fireEvent.click(screen.getByTestId('autodev-replacement-submit'));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledTimes(2);
    });
    const firstBody = mockPost.mock.calls[0][1];
    const secondBody = mockPost.mock.calls[1][1];
    expect(secondBody.operation_id).toBe(firstBody.operation_id);
    expect(secondBody.instructions).toBe(firstBody.instructions);
    expect(secondBody.expected_review_version).toBe(
      firstBody.expected_review_version
    );
  });

  it('keeps pending fixes visible when the promoted read is unavailable', async () => {
    mockGet.mockImplementation((url: string) => {
      const target = String(url);
      if (target.includes('status=promoted')) {
        return Promise.reject(new Error('promoted read unavailable'));
      }
      if (target.includes('/api/autodev/candidates')) {
        return Promise.resolve(candidateResponse([PENDING_SKILL]));
      }
      if (target.includes('/guidance')) {
        return Promise.resolve({ data: { data: { guidance: [], count: 0 } } });
      }
      return Promise.resolve({ data: { data: { tool_errors: [], count: 0 } } });
    });

    render(<AutoDevReviewPanel agentId="agent-1" />);

    await waitFor(() => {
      expect(screen.getByText('repair_outlook_search')).toBeInTheDocument();
      expect(
        screen.getByTestId('autodev-promoted-unavailable')
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByText(/Could not load Auto-Dev review data/)
    ).not.toBeInTheDocument();
  });
});
