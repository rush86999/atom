/**
 * Focused coverage for the opt-in document payment option editor:
 * exact percent -> fraction conversion, live example math, review/confirm
 * saving through the existing teach action, rejected-save state retention,
 * state clearing, journal summaries, and revisioned corrections.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockApi = {
  getCanvasTrainingContext: jest.fn(),
  getAgentGraduationProgress: jest.fn(),
  getGraduationReadiness: jest.fn(),
  getTeachingHistory: jest.fn(),
  requestQualificationReview: jest.fn(),
  fetchSelfDirectedProgress: jest.fn(),
  teachAgent: jest.fn(),
  updateTrainingGuidance: jest.fn(),
  appendTrainingTask: jest.fn(),
  updateTeachingPoint: jest.fn(),
  deleteTeachingPoint: jest.fn(),
  completeTrainingSession: jest.fn(),
  approveTrainingProposal: jest.fn(),
  rejectTrainingProposal: jest.fn(),
  promoteAgent: jest.fn(),
  isQualificationReviewPending: () => false,
  qualificationStateLabel: (state: string) => state,
};

jest.mock('@/lib/maturity-api', () => ({
  __esModule: true,
  ...mockApi,
}));

const mockPost = jest.fn();

jest.mock('@/lib/api-client', () => ({
  __esModule: true,
  apiClient: {
    post: (...args: unknown[]) => mockPost(...args),
  },
}));

const mockPlaybookApi = {
  listPlaybooks: jest.fn(),
  createPlaybook: jest.fn(),
  updatePlaybook: jest.fn(),
  approvePlaybook: jest.fn(),
  retirePlaybook: jest.fn(),
};

jest.mock('@/lib/playbook-api', () => ({
  __esModule: true,
  ...mockPlaybookApi,
}));

jest.mock('@/lib/identity', () => ({
  __esModule: true,
  getCurrentUserId: () => 'user-1',
}));

import { TrainingPanel } from '../TrainingPanel';
import {
  EMPTY_PAYMENT_POLICY_DRAFT,
  PaymentPolicyEditor,
  fractionStringToPercent,
  paymentPolicyExample,
  paymentPolicyFromDraft,
  percentToFractionString,
} from '../PaymentPolicyEditor';
import type { PaymentPolicyDraft } from '../PaymentPolicyEditor';

const EVIDENCE_OK = {
  episodes: 3,
  successes: 3,
  success_ratio: 1,
  window_started_at: null,
  required_episodes: 3,
};

function makeContext(overrides: Record<string, unknown> = {}) {
  return {
    canvas_id: 'cv-1',
    agent: {
      id: 'agent-1',
      name: 'Hire One',
      tier: 'student',
      confidence: 0.3,
      domain: 'email',
    },
    linked_session: {
      id: 'sess-1',
      agent_id: 'agent-1',
      status: 'in_progress',
      started_at: null,
      completed_at: null,
      lesson_plan: { objective: 'Triage inbox', tasks: ['Read the inbox'] },
      supervisor_note: null,
      canvas_id: 'cv-1',
      promoted_to_intern: false,
      performance_score: null,
      evidence: EVIDENCE_OK,
    },
    pending_proposal: null,
    viewer_is_supervisor: true,
    ...overrides,
  };
}

function baseDraft(overrides: Partial<PaymentPolicyDraft> = {}): PaymentPolicyDraft {
  return {
    ...EMPTY_PAYMENT_POLICY_DRAFT,
    method: 'credit_card',
    currency: 'USD',
    allowedCategories: 'books, supplies',
    maxTotal: '500',
    thresholdMode: 'inclusive',
    feeThreshold: '100',
    feeRatePercent: '2.9',
    exampleSubtotal: '100',
    exampleTax: '8.25',
    exampleFreight: '12.5',
    ...overrides,
  };
}

function fillPaymentPolicy(prefix = 'payment-policy', overrides: Partial<PaymentPolicyDraft> = {}) {
  const draft = baseDraft(overrides);
  fireEvent.change(screen.getByTestId(`${prefix}-method`), {
    target: { value: draft.method },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-currency`), {
    target: { value: draft.currency },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-categories`), {
    target: { value: draft.allowedCategories },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-max-total`), {
    target: { value: draft.maxTotal },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-fee-threshold`), {
    target: { value: draft.feeThreshold },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-threshold-mode`), {
    target: { value: draft.thresholdMode },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-fee-rate`), {
    target: { value: draft.feeRatePercent },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-example-subtotal`), {
    target: { value: draft.exampleSubtotal },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-example-tax`), {
    target: { value: draft.exampleTax },
  });
  fireEvent.change(screen.getByTestId(`${prefix}-example-freight`), {
    target: { value: draft.exampleFreight },
  });
  return draft;
}

function successfulTeachAgentResponse(args: unknown[]) {
  const options = args[4] as { formatSpec?: unknown } | undefined;
  return { status: 'ok', format_spec: options?.formatSpec };
}

beforeEach(() => {
  jest.resetAllMocks();
  mockPlaybookApi.listPlaybooks.mockResolvedValue([]);
  mockApi.getCanvasTrainingContext.mockResolvedValue(makeContext());
  mockApi.getAgentGraduationProgress.mockResolvedValue({
    current_tier: 'student',
    next_tier: 'intern',
    episode_count: 4,
    next_threshold_episodes: 10,
  });
  mockApi.fetchSelfDirectedProgress.mockRejectedValue(
    new Error('no self-directed progress')
  );
  mockApi.getGraduationReadiness.mockResolvedValue({
    ready: false,
    score: 41,
    gaps: ['needs more clean runs'],
    recommendation: 'Keep training',
    assessment: { allowed: true, required: true, state: 'valid' },
  });
  mockApi.teachAgent.mockImplementation((...args: unknown[]) =>
    Promise.resolve(successfulTeachAgentResponse(args))
  );
  mockApi.updateTeachingPoint.mockResolvedValue(undefined);
  mockPost.mockResolvedValue({ data: { success: true, message: 'on it' } });
});

describe('payment policy helpers', () => {
  it.each([
    ['2.9', '0.029'],
    ['3', '0.03'],
    ['0.5', '0.005'],
    ['1.25', '0.0125'],
    ['2.95', '0.0295'],
    ['10', '0.1'],
    ['0', '0'],
    ['100', '1'],
    ['0.10', '0.001'],
  ])('converts %s%% exactly to %s', (percent, fraction) => {
    expect(percentToFractionString(percent)).toBe(fraction);
  });

  it.each(['', 'abc', '-1', '101', '2,9', '1e1'])(
    'rejects an invalid percent (%s)',
    (percent) => {
      expect(percentToFractionString(percent)).toBeNull();
    }
  );

  it('converts stored fraction strings back to exact percentages', () => {
    expect(fractionStringToPercent('0.029')).toBe('2.9');
    expect(fractionStringToPercent('0.0005')).toBe('0.05');
    expect(fractionStringToPercent('1')).toBe('100');
    expect(fractionStringToPercent('0')).toBe('0');
  });

  it('builds the exact policy shape with fee_from or fee_above', () => {
    const inclusive = paymentPolicyFromDraft(baseDraft(), { id: 'policy-1' });
    expect(inclusive.error).toBeUndefined();
    expect(inclusive.policy).toEqual({
      id: 'policy-1',
      revision: 1,
      method: 'credit_card',
      currency: 'USD',
      allowed_categories: ['books', 'supplies'],
      max_total: '500',
      fee_from: '100',
      fee_rate: '0.029',
    });
    expect(inclusive.policy).not.toHaveProperty('fee_above');

    const exclusive = paymentPolicyFromDraft(
      baseDraft({ thresholdMode: 'exclusive', feeThreshold: '120.75' }),
      { id: 'policy-2' }
    );
    expect(exclusive.policy).toEqual({
      id: 'policy-2',
      revision: 1,
      method: 'credit_card',
      currency: 'USD',
      allowed_categories: ['books', 'supplies'],
      max_total: '500',
      fee_above: '120.75',
      fee_rate: '0.029',
    });
    expect(exclusive.policy).not.toHaveProperty('fee_from');
  });

  it('bumps an existing policy revision only for a material edit and preserves unknown keys', () => {
    const existing = {
      id: 'policy-existing',
      revision: 4,
      method: 'credit_card',
      currency: 'USD',
      allowed_categories: ['books'],
      max_total: '500',
      fee_from: '100',
      fee_rate: '0.029',
      internal_label: 'keep me',
    };
    const draft = baseDraft({ allowedCategories: 'books' });

    const unchanged = paymentPolicyFromDraft(draft, { existing });
    expect(unchanged.materialChange).toBe(false);
    expect(unchanged.policy?.revision).toBe(4);
    expect(unchanged.policy?.internal_label).toBe('keep me');

    const changed = paymentPolicyFromDraft(
      { ...draft, feeRatePercent: '3.5', thresholdMode: 'exclusive', feeThreshold: '150' },
      { existing }
    );
    expect(changed.materialChange).toBe(true);
    expect(changed.policy).toMatchObject({
      id: 'policy-existing',
      revision: 5,
      fee_above: '150',
      fee_rate: '0.035',
      internal_label: 'keep me',
    });
    expect(changed.policy).not.toHaveProperty('fee_from');
  });

  it('shows a readable live example with the fee on the full rounded total after tax and freight', () => {
    const inclusive = paymentPolicyExample(baseDraft());
    expect(inclusive).toContain('USD 100.00 items + USD 8.25 tax + USD 12.50 freight = USD 120.75 full rounded total after tax and freight.');
    expect(inclusive).toContain('Fee applies because the full total is at least USD 100.00.');
    expect(inclusive).toContain('The fee is 2.9% of the base total USD 120.75 = USD 3.50.');
    expect(inclusive).toContain('Final total including fee: USD 124.25 (base USD 120.75 + fee USD 3.50).');

    const rounded = paymentPolicyExample(
      baseDraft({
        exampleSubtotal: '100',
        exampleTax: '8.255',
        exampleFreight: '12.5',
        feeRatePercent: '10',
        feeThreshold: '120.75',
        thresholdMode: 'exclusive',
      })
    );
    expect(rounded).toContain('USD 120.76 full rounded total after tax and freight.');
    expect(rounded).toContain('The fee is 10% of the base total USD 120.76 = USD 12.08.');
    expect(rounded).toContain('Final total including fee: USD 132.84 (base USD 120.76 + fee USD 12.08).');

    const exclusiveAtThreshold = paymentPolicyExample(
      baseDraft({ thresholdMode: 'exclusive', feeThreshold: '120.75' })
    );
    expect(exclusiveAtThreshold).toContain('No fee: the full total is not above USD 120.75; the fee applies only when the full total is above that amount.');
    expect(exclusiveAtThreshold).not.toContain('Final total including fee');
    expect(exclusiveAtThreshold).not.toContain('fee_above');

    const aboveMaximum = paymentPolicyExample(baseDraft({ exampleSubtotal: '600' }));
    expect(aboveMaximum).toContain('USD 620.75 full rounded total after tax and freight.');
    expect(aboveMaximum).toContain('Not allowed: the full total exceeds the maximum total of USD 500.00.');
    expect(aboveMaximum).not.toContain('Fee applies');
    expect(aboveMaximum).not.toContain('The fee is');
    expect(aboveMaximum).not.toContain('Final total including fee');
  });
});

describe('PaymentPolicyEditor control', () => {
  it('labels every control, converts the rate live, and has no preset lists', () => {
    function Harness() {
      const [draft, setDraft] = React.useState<PaymentPolicyDraft>({ ...EMPTY_PAYMENT_POLICY_DRAFT });
      return <PaymentPolicyEditor draft={draft} onChange={setDraft} />;
    }
    render(<Harness />);

    expect(screen.getByLabelText('Payment method')).toHaveValue('');
    expect(screen.getByLabelText('Currency')).toHaveValue('');
    expect(screen.getByLabelText('Allowed categories (comma separated)')).toHaveValue('');
    expect(screen.getByLabelText('Maximum total')).toHaveValue('');
    expect(screen.getByLabelText('Fee threshold')).toHaveValue('');
    expect(screen.getByLabelText('Fee threshold applies')).toHaveValue('inclusive');
    expect(screen.getByLabelText('Fee rate (%)')).toHaveValue('');
    expect(screen.getByLabelText('Example items subtotal')).toHaveValue('');
    expect(screen.getByLabelText('Example tax')).toHaveValue('');
    expect(screen.getByLabelText('Example freight')).toHaveValue('');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(document.querySelector('datalist')).toBeNull();

    fireEvent.change(screen.getByLabelText('Fee rate (%)'), { target: { value: '2.95' } });
    expect(screen.getByTestId('payment-policy-rate-fraction')).toHaveTextContent(
      'Saved exactly as 0.0295.'
    );

    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'USD' } });
    fireEvent.change(screen.getByLabelText('Fee threshold'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Example items subtotal'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Example tax'), { target: { value: '8.25' } });
    fireEvent.change(screen.getByLabelText('Example freight'), { target: { value: '12.5' } });

    const example = screen.getByTestId('payment-policy-example');
    expect(example).toHaveAttribute('aria-live', 'polite');
    expect(example).toHaveTextContent('USD 120.75 full rounded total after tax and freight.');
    expect(example).toHaveTextContent('The fee is 2.95% of the base total USD 120.75 = USD 3.56.');
    expect(example).toHaveTextContent('Final total including fee: USD 124.31 (base USD 120.75 + fee USD 3.56).');
  });

  it('refuses an over maximum example without calculating a fee', () => {
    function Harness() {
      const [draft, setDraft] = React.useState<PaymentPolicyDraft>({ ...EMPTY_PAYMENT_POLICY_DRAFT });
      return <PaymentPolicyEditor draft={draft} onChange={setDraft} />;
    }
    render(<Harness />);

    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'USD' } });
    fireEvent.change(screen.getByLabelText('Maximum total'), { target: { value: '500' } });
    fireEvent.change(screen.getByLabelText('Fee threshold'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Fee rate (%)'), { target: { value: '2.9' } });
    fireEvent.change(screen.getByLabelText('Example items subtotal'), { target: { value: '600' } });
    fireEvent.change(screen.getByLabelText('Example tax'), { target: { value: '8.25' } });
    fireEvent.change(screen.getByLabelText('Example freight'), { target: { value: '12.5' } });

    const example = screen.getByTestId('payment-policy-example');
    expect(example).toHaveTextContent('USD 620.75 full rounded total after tax and freight.');
    expect(example).toHaveTextContent('Not allowed: the full total exceeds the maximum total of USD 500.00.');
    expect(example).not.toHaveTextContent('Fee applies');
    expect(example).not.toHaveTextContent('The fee is');
    expect(example).not.toHaveTextContent('Final total including fee');
    expect(example).not.toHaveTextContent('2.9%');
  });
});

describe('TrainingPanel payment option teach flow', () => {
  const LESSON = 'Charge the listed card fee on document invoices.';

  it('is opt-in for document lessons, reviews before saving, and sends the policy with the existing lesson text', async () => {
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teach-lesson-input')).toBeInTheDocument());

    expect(screen.queryByTestId('teach-payment-option')).not.toBeInTheDocument();
    fireEvent.change(screen.getByTestId('teach-lesson-input'), { target: { value: LESSON } });
    fireEvent.click(screen.getByTestId('teach-applies-document'));

    expect(screen.getByTestId('teach-payment-option')).toBeInTheDocument();
    expect(screen.getByTestId('teach-payment-opt-in')).not.toBeChecked();
    expect(screen.queryByTestId('payment-policy-editor')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    fillPaymentPolicy();

    expect(screen.getByTestId('payment-policy-example')).toHaveTextContent(
      'USD 120.75 full rounded total after tax and freight.'
    );
    expect(screen.getByTestId('payment-policy-example')).toHaveTextContent(
      'The fee is 2.9% of the base total USD 120.75 = USD 3.50.'
    );
    expect(screen.getByTestId('payment-policy-example')).toHaveTextContent(
      'Final total including fee: USD 124.25 (base USD 120.75 + fee USD 3.50).'
    );

    fireEvent.click(screen.getByTestId('teach-submit'));
    expect(mockApi.teachAgent).not.toHaveBeenCalled();
    expect(screen.getByTestId('payment-policy-review')).toBeInTheDocument();
    const reviewSummary = screen.getByTestId('payment-policy-review-summary');
    expect(reviewSummary).toHaveTextContent('credit_card');
    expect(reviewSummary).toHaveTextContent('2.9% fee rate');
    expect(reviewSummary).toHaveTextContent('fee applies at or above 100');
    expect(reviewSummary).not.toHaveTextContent('fee_from');
    expect(reviewSummary).not.toHaveTextContent('fee_above');
    expect(screen.getByTestId('payment-policy-review-lesson')).toHaveTextContent(LESSON);
    expect(screen.getByTestId('teach-submit')).toBeDisabled();

    fireEvent.click(screen.getByTestId('payment-policy-confirm'));
    await waitFor(() => expect(mockApi.teachAgent).toHaveBeenCalledTimes(1));

    const [agentId, text, topic, canvasId, options] = mockApi.teachAgent.mock.calls[0];
    expect(agentId).toBe('agent-1');
    expect(text).toBe(LESSON);
    expect(topic).toBeUndefined();
    expect(canvasId).toBe('cv-1');
    expect(options.appliesTo).toEqual(['document']);
    expect(options.formatSpec).toEqual({
      payment_policies: {
        credit_card: {
          id: expect.any(String),
          revision: 1,
          method: 'credit_card',
          currency: 'USD',
          allowed_categories: ['books', 'supplies'],
          max_total: '500',
          fee_from: '100',
          fee_rate: '0.029',
        },
      },
    });
    const policy = options.formatSpec.payment_policies.credit_card;
    expect(policy.id.trim().length).toBeGreaterThan(0);
    expect(policy).not.toHaveProperty('fee_above');

    await waitFor(() => expect(screen.getByTestId('teach-lesson-input')).toHaveValue(''));
    expect(screen.queryByTestId('teach-payment-option')).not.toBeInTheDocument();
    expect(screen.queryByTestId('payment-policy-editor')).not.toBeInTheDocument();
  });

  it('keeps the new document lesson and policy draft after a rejected save and reuses the stable id', async () => {
    mockApi.teachAgent
      .mockRejectedValueOnce(new Error('Lesson save failed'))
      .mockImplementationOnce((...args: unknown[]) =>
        Promise.resolve(successfulTeachAgentResponse(args))
      );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teach-lesson-input')).toBeInTheDocument());

    fireEvent.change(screen.getByTestId('teach-lesson-input'), { target: { value: LESSON } });
    fireEvent.click(screen.getByTestId('teach-applies-document'));
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    fillPaymentPolicy();

    fireEvent.click(screen.getByTestId('teach-submit'));
    expect(screen.getByTestId('payment-policy-confirm')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('payment-policy-confirm'));

    await waitFor(() => expect(screen.getByText('Lesson save failed')).toBeInTheDocument());
    expect(screen.getByTestId('teach-lesson-input')).toHaveValue(LESSON);
    expect(screen.getByTestId('payment-policy-method')).toHaveValue('credit_card');
    expect(screen.getByTestId('payment-policy-currency')).toHaveValue('USD');
    expect(screen.getByTestId('payment-policy-categories')).toHaveValue('books, supplies');
    expect(screen.getByTestId('payment-policy-max-total')).toHaveValue('500');
    expect(screen.getByTestId('payment-policy-fee-threshold')).toHaveValue('100');
    expect(screen.getByTestId('payment-policy-fee-rate')).toHaveValue('2.9');
    expect(screen.getByTestId('payment-policy-example-freight')).toHaveValue('12.5');
    expect(screen.getByTestId('teach-payment-opt-in')).toBeChecked();

    const firstId =
      mockApi.teachAgent.mock.calls[0][4].formatSpec.payment_policies.credit_card.id;
    expect(firstId.trim().length).toBeGreaterThan(0);

    fireEvent.click(screen.getByTestId('payment-policy-confirm'));
    await waitFor(() => expect(mockApi.teachAgent).toHaveBeenCalledTimes(2));
    const secondId =
      mockApi.teachAgent.mock.calls[1][4].formatSpec.payment_policies.credit_card.id;
    expect(secondId).toBe(firstId);
    expect(mockApi.teachAgent.mock.calls[1][1]).toBe(LESSON);
    expect(mockApi.teachAgent.mock.calls[1][4].formatSpec).toEqual(
      mockApi.teachAgent.mock.calls[0][4].formatSpec
    );
    await expect(mockApi.teachAgent.mock.results[1].value).resolves.toEqual({
      status: 'ok',
      format_spec: mockApi.teachAgent.mock.calls[1][4].formatSpec,
    });

    await waitFor(() => expect(screen.getByTestId('teach-lesson-input')).toHaveValue(''));
  });

  it('clears draft state when the opt-in or document output is disabled and when the agent changes', async () => {
    mockApi.getCanvasTrainingContext.mockImplementation((_canvasId: string, hint?: string) =>
      Promise.resolve(
        hint === 'agent-2'
          ? makeContext({
              agent: { id: 'agent-2', name: 'Hire Two', tier: 'student' },
            })
          : makeContext()
      )
    );
    const { rerender } = render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teach-lesson-input')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('teach-applies-document'));
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    fillPaymentPolicy('payment-policy', { method: 'credit_card', currency: 'USD' });

    // Disabling the opt-in clears the draft; re-enabling starts empty.
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    expect(screen.queryByTestId('payment-policy-editor')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    expect(screen.getByTestId('payment-policy-method')).toHaveValue('');
    expect(screen.getByTestId('payment-policy-currency')).toHaveValue('');
    expect(screen.getByTestId('payment-policy-fee-rate')).toHaveValue('');

    fillPaymentPolicy('payment-policy', { method: 'credit_card', currency: 'USD' });

    // Disabling document output removes the editor and clears the opt-in.
    fireEvent.click(screen.getByTestId('teach-applies-document'));
    expect(screen.queryByTestId('teach-payment-option')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teach-applies-document'));
    expect(screen.getByTestId('teach-payment-opt-in')).not.toBeChecked();
    expect(screen.queryByTestId('payment-policy-editor')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    expect(screen.getByTestId('payment-policy-method')).toHaveValue('');

    fillPaymentPolicy('payment-policy', { method: 'credit_card', currency: 'USD' });

    // Switching agents clears the payment draft and opt-in.
    rerender(<TrainingPanel canvasId="cv-1" agentIdHint="agent-2" />);
    await waitFor(() =>
      expect(screen.getByTestId('training-agent-name')).toHaveTextContent('Hire Two')
    );
    await waitFor(() =>
      expect(screen.getByTestId('teach-payment-opt-in')).not.toBeChecked()
    );
    expect(screen.queryByTestId('payment-policy-editor')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('teach-payment-opt-in'));
    expect(screen.getByTestId('payment-policy-method')).toHaveValue('');
    expect(screen.getByTestId('payment-policy-fee-rate')).toHaveValue('');
  });
});

describe('TrainingPanel payment option journal and corrections', () => {
  const EXISTING_POLICIES = {
    credit_card: {
      id: 'policy-card-1',
      revision: 1,
      method: 'credit_card',
      currency: 'USD',
      allowed_categories: ['books', 'supplies'],
      max_total: '500',
      fee_from: '100',
      fee_rate: '0.029',
      internal_label: 'keep me',
    },
    bank_transfer: {
      id: 'policy-bank-1',
      revision: 4,
      method: 'bank_transfer',
      currency: 'USD',
      allowed_categories: ['services'],
      max_total: '2000',
      fee_above: '250',
      fee_rate: '0.01',
      network: { label: 'ACH' },
    },
  };

  function documentPoint(overrides: Record<string, unknown> = {}) {
    return {
      id: 'tp-doc-1',
      source: 'teacher',
      topic: 'document billing',
      text: 'Show the payment option on document invoices.',
      learned_at: '2026-08-30T10:00:00+00:00',
      revision: 3,
      applies_to: ['document'],
      format_spec: {
        font_name: 'Arial',
        line_spacing: 1.5,
        payment_policies: EXISTING_POLICIES,
      },
      ...overrides,
    };
  }

  it('shows readable policy summaries in the journal instead of object Object', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ teaching_points: [documentPoint()] })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teaching-point')).toBeInTheDocument());

    const summaries = screen.getAllByTestId('teaching-point-payment-policy');
    expect(summaries).toHaveLength(2);
    expect(summaries[0]).toHaveTextContent('credit_card');
    expect(summaries[0]).toHaveTextContent('USD');
    expect(summaries[0]).toHaveTextContent('2.9% fee rate');
    expect(summaries[0]).toHaveTextContent('fee applies at or above 100');
    expect(summaries[0]).not.toHaveTextContent('fee_from');
    expect(summaries[0]).not.toHaveTextContent('fee_above');
    expect(summaries[1]).toHaveTextContent('bank_transfer');
    expect(summaries[1]).toHaveTextContent('1% fee rate');
    expect(summaries[1]).toHaveTextContent('fee applies only above 250');
    expect(summaries[1]).not.toHaveTextContent('fee_from');
    expect(summaries[1]).not.toHaveTextContent('fee_above');
    expect(screen.getByTestId('teaching-point-scope')).not.toHaveTextContent('[object Object]');
    expect(screen.getByTestId('teaching-point-scope')).toHaveTextContent('font_name=Arial');
    expect(screen.getByTestId('teaching-point-scope')).not.toHaveTextContent('payment_policies=');
  });

  it('corrects one policy with captured expected_revision, bumps its revision, and preserves other methods and unknown keys', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ teaching_points: [documentPoint()] })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teaching-point')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    const paymentEditor = screen.getByTestId('teaching-point-payment-editor');
    expect(paymentEditor).toBeInTheDocument();
    expect(screen.getByTestId('point-payment-policy-method')).toHaveValue('credit_card');
    expect(screen.getByTestId('point-payment-policy-method')).toHaveAttribute('readonly');
    expect(screen.getByTestId('point-payment-policy-currency')).toHaveValue('USD');
    expect(screen.getByTestId('point-payment-policy-categories')).toHaveValue('books, supplies');
    expect(screen.getByTestId('point-payment-policy-max-total')).toHaveValue('500');
    expect(screen.getByTestId('point-payment-policy-fee-threshold')).toHaveValue('100');
    expect(screen.getByTestId('point-payment-policy-threshold-mode')).toHaveValue('inclusive');
    expect(screen.getByTestId('point-payment-policy-fee-rate')).toHaveValue('2.9');
    expect(screen.getByTestId('teaching-point-payment-summary-bank_transfer')).toHaveTextContent(
      'bank_transfer'
    );

    fireEvent.change(screen.getByTestId('point-payment-policy-fee-rate'), {
      target: { value: '3.5' },
    });
    expect(screen.getByTestId('point-payment-policy-rate-fraction')).toHaveTextContent(
      'Saved exactly as 0.035.'
    );

    fireEvent.click(screen.getByTestId('teaching-point-save'));
    expect(mockApi.updateTeachingPoint).not.toHaveBeenCalled();
    expect(screen.getByTestId('point-payment-policy-review')).toBeInTheDocument();
    const correctionReviewSummary = screen.getByTestId('point-payment-policy-review-summary');
    expect(correctionReviewSummary).toHaveTextContent('3.5% fee rate');
    expect(correctionReviewSummary).toHaveTextContent('fee applies at or above 100');
    expect(correctionReviewSummary).not.toHaveTextContent('fee_from');
    expect(correctionReviewSummary).not.toHaveTextContent('fee_above');
    expect(screen.getByTestId('point-payment-policy-review-revision')).toHaveTextContent(
      'Policy revision 1 → 2'
    );
    expect(screen.getByTestId('teaching-point-save')).toBeDisabled();

    fireEvent.click(screen.getByTestId('point-payment-policy-confirm'));
    await waitFor(() => expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1));

    expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-doc-1', {
      text: 'Show the payment option on document invoices.',
      topic: 'document billing',
      format_spec: {
        payment_policies: {
          credit_card: {
            id: 'policy-card-1',
            revision: 2,
            method: 'credit_card',
            currency: 'USD',
            allowed_categories: ['books', 'supplies'],
            max_total: '500',
            fee_from: '100',
            fee_rate: '0.035',
            internal_label: 'keep me',
          },
          bank_transfer: EXISTING_POLICIES.bank_transfer,
        },
      },
      expected_revision: 3,
    });
    const patch = mockApi.updateTeachingPoint.mock.calls[0][2];
    expect(patch.format_spec.payment_policies.credit_card).not.toHaveProperty('fee_above');
    expect(patch.format_spec).not.toHaveProperty('line_spacing');
    expect(patch.format_spec).not.toHaveProperty('font_name');
    expect(patch.format_spec.payment_policies.bank_transfer).toEqual(
      EXISTING_POLICIES.bank_transfer
    );

    await waitFor(() =>
      expect(screen.queryByTestId('teaching-point-editor')).not.toBeInTheDocument()
    );
  });

  it('does not bump or send the policy when only lesson text or example amounts change', async () => {
    mockApi.getCanvasTrainingContext.mockResolvedValue(
      makeContext({ teaching_points: [documentPoint()] })
    );
    render(<TrainingPanel canvasId="cv-1" />);
    await waitFor(() => expect(screen.getByTestId('teaching-point')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('teaching-point-edit'));
    fireEvent.change(screen.getByTestId('teaching-point-text-input'), {
      target: { value: 'Show the payment option on every document invoice.' },
    });
    fireEvent.change(screen.getByTestId('point-payment-policy-example-subtotal'), {
      target: { value: '250' },
    });
    fireEvent.click(screen.getByTestId('teaching-point-save'));

    await waitFor(() => expect(mockApi.updateTeachingPoint).toHaveBeenCalledTimes(1));
    expect(mockApi.updateTeachingPoint).toHaveBeenCalledWith('agent-1', 'tp-doc-1', {
      text: 'Show the payment option on every document invoice.',
      topic: 'document billing',
      expected_revision: 3,
    });
    expect(screen.queryByTestId('point-payment-policy-review')).not.toBeInTheDocument();
  });
});
