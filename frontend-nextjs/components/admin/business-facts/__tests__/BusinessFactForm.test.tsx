/**
 * BusinessFactForm component tests.
 *
 * Covers the REAL BusinessFactForm (components/admin/business-facts/BusinessFactForm.tsx):
 * - Create mode: empty fields, validation toasts (fact/domain/citations required),
 *   successful createFact call with parsed citations, onSubmit + toast on success,
 *   error toast on API failure, Cancel calls onCancel
 * - Edit mode: pre-filled values (incl. verification status select), updateFact
 *   called with fact id + verification_status + expected revision, success
 *   toast + onSubmit
 * - Revision conflicts: draft retention, latest-version comparison, explicit
 *   acknowledgment, retryable latest load, and stale response protection
 *
 * businessFactsAPI is mocked at module level (it wraps axios); the toast hook is
 * mocked following components/Settings/__tests__/ThirdPartyIntegrations.test.tsx.
 */
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { BusinessFactForm } from '../BusinessFactForm';
import { businessFactsAPI } from '@/lib/api-admin';
import type { BusinessFact } from '@/types/jit-verification';

const mockToast = { toast: jest.fn(), dismiss: jest.fn(), toasts: [] };
jest.mock('@/components/ui/use-toast', () => ({
  useToast: () => mockToast,
  ToastProvider: ({ children }: { children: any }) => children,
}));

jest.mock('@/lib/api-admin', () => ({
  businessFactsAPI: {
    createFact: jest.fn(),
    updateFact: jest.fn(),
    getFact: jest.fn(),
  },
}));

const createFactMock = businessFactsAPI.createFact as jest.Mock;
const updateFactMock = businessFactsAPI.updateFact as jest.Mock;
const getFactMock = businessFactsAPI.getFact as jest.Mock;

const editFact: BusinessFact = {
  id: 'fact-1',
  fact: 'Invoices over $500 require VP approval',
  citations: [
    'https://bucket.s3.amazonaws.com/policy.pdf',
    'https://bucket.s3.amazonaws.com/handbook.pdf',
  ],
  reason: 'Ensures proper oversight of large expenditures',
  domain: 'finance',
  verification_status: 'verified',
  created_at: '2026-01-01T00:00:00Z',
  last_verified: '2026-01-01T00:00:00Z',
  revision: 'rev-1',
};

describe('BusinessFactForm', () => {
  const onSubmit = jest.fn();
  const onCancel = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    createFactMock.mockResolvedValue({ data: { ...editFact } });
    updateFactMock.mockResolvedValue({ data: { ...editFact } });
    getFactMock.mockResolvedValue({ data: { ...editFact, revision: 'rev-2' } });
  });

  const fillCreateForm = () => {
    fireEvent.change(screen.getByLabelText(/Fact \*/), {
      target: { value: 'Invoices over $500 require VP approval' },
    });
    fireEvent.change(screen.getByLabelText(/Domain \*/), {
      target: { value: 'finance' },
    });
    fireEvent.change(screen.getByLabelText(/Citations \*/), {
      target: { value: 'https://bucket.s3.amazonaws.com/policy.pdf\nhttps://bucket.s3.amazonaws.com/handbook.pdf' },
    });
    fireEvent.change(screen.getByLabelText(/Reason/), {
      target: { value: 'Ensures oversight' },
    });
  };

  it('renders the create form with empty fields and correct title', () => {
    render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);

    expect(screen.getByText('Create Business Fact')).toBeInTheDocument();
    expect(screen.getByText('Add a new business fact with citation verification')).toBeInTheDocument();
    expect((screen.getByLabelText(/Fact \*/) as HTMLTextAreaElement).value).toBe('');
    expect((screen.getByLabelText(/Domain \*/) as HTMLInputElement).value).toBe('');
    expect(screen.getByRole('button', { name: 'Create Fact' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
    // Verification status select is edit-only
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('shows validation toast and does not call the API when fact text is missing', () => {
    const { container } = render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.change(screen.getByLabelText(/Domain \*/), { target: { value: 'finance' } });
    fireEvent.change(screen.getByLabelText(/Citations \*/), { target: { value: 'https://a.com' } });
    // Note: dispatch submit directly on the form — jsdom constraint validation
    // blocks click-submits on empty `required` fields (same as a real browser).
    fireEvent.submit(document.querySelector('form')!);

    expect(mockToast.toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Validation error', description: 'Fact text is required' })
    );
    expect(createFactMock).not.toHaveBeenCalled();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('shows validation toast when domain is missing', () => {
    const { container } = render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.change(screen.getByLabelText(/Fact \*/), { target: { value: 'Some fact' } });
    fireEvent.change(screen.getByLabelText(/Citations \*/), { target: { value: 'https://a.com' } });
    fireEvent.submit(document.querySelector('form')!);

    expect(mockToast.toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Validation error', description: 'Domain is required' })
    );
    expect(createFactMock).not.toHaveBeenCalled();
  });

  it('shows validation toast when no citations are provided', () => {
    const { container } = render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.change(screen.getByLabelText(/Fact \*/), { target: { value: 'Some fact' } });
    fireEvent.change(screen.getByLabelText(/Domain \*/), { target: { value: 'finance' } });
    fireEvent.submit(document.querySelector('form')!);

    expect(mockToast.toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Validation error', description: 'At least one citation is required' })
    );
    expect(createFactMock).not.toHaveBeenCalled();
  });

  it('creates a fact: parses newline-separated citations, calls createFact and onSubmit', async () => {
    render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);
    fillCreateForm();

    fireEvent.click(screen.getByRole('button', { name: 'Create Fact' }));

    await waitFor(() => {
      expect(createFactMock).toHaveBeenCalledWith({
        fact: 'Invoices over $500 require VP approval',
        citations: [
          'https://bucket.s3.amazonaws.com/policy.pdf',
          'https://bucket.s3.amazonaws.com/handbook.pdf',
        ],
        reason: 'Ensures oversight',
        domain: 'finance',
      });
    });
    expect(mockToast.toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Fact created' })
    );
    expect(onSubmit).toHaveBeenCalled();
  });

  it('shows an error toast when creation fails and does not call onSubmit', async () => {
    createFactMock.mockRejectedValue({ userMessage: 'backend exploded' });
    render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);
    fillCreateForm();

    fireEvent.click(screen.getByRole('button', { name: 'Create Fact' }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Creation failed', description: 'backend exploded', variant: 'destructive' })
      );
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('pre-fills form values in edit mode including the verification status select', () => {
    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    expect(screen.getByText('Edit Business Fact')).toBeInTheDocument();
    expect((screen.getByLabelText(/Fact \*/) as HTMLTextAreaElement).value).toBe(editFact.fact);
    expect((screen.getByLabelText(/Domain \*/) as HTMLInputElement).value).toBe('finance');
    expect((screen.getByLabelText(/Citations \*/) as HTMLTextAreaElement).value).toContain('policy.pdf');
    expect((screen.getByLabelText(/Reason/) as HTMLTextAreaElement).value).toBe(editFact.reason);
    // Radix Select trigger shows the current value
    expect(screen.getByRole('combobox')).toHaveTextContent('Verified');
  });

  it('updates an existing fact with the selected verification status', async () => {
    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.click(screen.getByRole('combobox'));
    const option = await screen.findByRole('option', { name: 'Unverified' });
    fireEvent.click(option);

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    await waitFor(() => {
      expect(updateFactMock).toHaveBeenCalledWith('fact-1', {
        fact: editFact.fact,
        citations: editFact.citations,
        reason: editFact.reason,
        domain: 'finance',
        verification_status: 'unverified',
        expected_revision: 'rev-1',
      });
    });
    expect(mockToast.toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Fact updated' })
    );
    expect(onSubmit).toHaveBeenCalled();
  });

  it('shows an error toast when the update fails', async () => {
    updateFactMock.mockRejectedValue({ userMessage: 'update failed' });
    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Update failed', description: 'update failed', variant: 'destructive' })
      );
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('keeps the user draft after a 409 and shows the latest saved fields without retrying automatically', async () => {
    const latestFact: BusinessFact = {
      ...editFact,
      fact: 'Latest saved fact text',
      reason: 'Latest saved reason',
      revision: 'rev-2',
    };
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockResolvedValueOnce({ data: latestFact });

    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.change(screen.getByLabelText(/Fact \*/), {
      target: { value: 'My unsaved draft' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    const conflictAlert = await screen.findByRole('alert', {
      name: 'Revision conflict',
    });

    expect(conflictAlert).toHaveTextContent('Compare your draft with the saved version below');
    expect(conflictAlert).toHaveTextContent('Latest saved fact text');
    expect(conflictAlert).toHaveTextContent('Latest saved reason');
    expect((screen.getByLabelText(/Fact \*/) as HTMLTextAreaElement).value).toBe(
      'My unsaved draft'
    );
    expect(updateFactMock).toHaveBeenCalledTimes(1);
    expect(getFactMock).toHaveBeenCalledWith('fact-1');
    expect(screen.getByRole('button', { name: 'Update Fact' })).toBeDisabled();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('requires acknowledgment and sends the latest revision only on the second save', async () => {
    const latestFact: BusinessFact = {
      ...editFact,
      fact: 'Latest saved fact text',
      revision: 'rev-2',
    };
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockResolvedValueOnce({ data: latestFact });

    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.change(screen.getByLabelText(/Fact \*/), {
      target: { value: 'My unsaved draft' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    await screen.findByRole('alert', { name: 'Revision conflict' });

    const updateButton = screen.getByRole('button', { name: 'Update Fact' });
    expect(updateButton).toBeDisabled();

    // Even a direct form submit cannot save before acknowledgment.
    fireEvent.submit(document.querySelector('form')!);
    expect(updateFactMock).toHaveBeenCalledTimes(1);

    const acknowledgeButton = screen.getByRole('button', {
      name: 'I reviewed the saved changes',
    });
    await waitFor(() => expect(acknowledgeButton).not.toBeDisabled());
    fireEvent.click(acknowledgeButton);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Update Fact' })).not.toBeDisabled();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    await waitFor(() => {
      expect(updateFactMock).toHaveBeenCalledTimes(2);
    });

    expect(updateFactMock).toHaveBeenLastCalledWith(
      'fact-1',
      expect.objectContaining({
        fact: 'My unsaved draft',
        expected_revision: 'rev-2',
      })
    );
    expect(onSubmit).toHaveBeenCalled();
  });

  it('allows retrying the latest version load when the conflict fetch fails', async () => {
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockRejectedValueOnce({ userMessage: 'network issue' });

    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    const conflictAlert = await screen.findByRole('alert', {
      name: 'Revision conflict',
    });
    await waitFor(() => {
      expect(conflictAlert).toHaveTextContent('network issue');
    });
    expect(screen.getByRole('button', { name: 'Update Fact' })).toBeDisabled();

    getFactMock.mockResolvedValueOnce({
      data: { ...editFact, revision: 'rev-2', fact: 'Latest saved fact text' },
    });
    const retryButton = screen.getByRole('button', {
      name: 'Retry loading latest',
    });
    await waitFor(() => expect(retryButton).not.toBeDisabled());
    fireEvent.click(retryButton);

    await waitFor(() => {
      expect(getFactMock).toHaveBeenCalledTimes(2);
      expect(
        screen.getByRole('alert', { name: 'Revision conflict' })
      ).toHaveTextContent('Latest saved fact text');
    });
  });

  it('blocks using a latest version that is missing a revision', async () => {
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockResolvedValueOnce({
      data: { ...editFact, revision: undefined },
    });

    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    const conflictAlert = await screen.findByRole('alert', {
      name: 'Revision conflict',
    });
    await waitFor(() => {
      expect(conflictAlert).toHaveTextContent('missing a revision');
    });

    expect(
      screen.queryByRole('button', { name: 'I reviewed the saved changes' })
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update Fact' })).toBeDisabled();
  });

  it('does not allow acknowledging or saving a deleted latest fact', async () => {
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockResolvedValueOnce({
      data: {
        ...editFact,
        revision: 'rev-2',
        verification_status: 'deleted',
      },
    });

    render(<BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />);

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));

    const conflictAlert = await screen.findByRole('alert', {
      name: 'Revision conflict',
    });
    await waitFor(() => {
      expect(conflictAlert).toHaveTextContent('deleted');
    });

    expect(
      screen.queryByRole('button', { name: 'I reviewed the saved changes' })
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update Fact' })).toBeDisabled();

    fireEvent.submit(document.querySelector('form')!);
    expect(updateFactMock).toHaveBeenCalledTimes(1);
  });

  it('ignores a late conflict response after the fact changes', async () => {
    let resolveLatest: (value: { data: BusinessFact }) => void = () => {};
    const latestPromise = new Promise<{ data: BusinessFact }>((resolve) => {
      resolveLatest = resolve;
    });
    updateFactMock.mockRejectedValueOnce({ response: { status: 409 } });
    getFactMock.mockReturnValueOnce(latestPromise);

    const { rerender } = render(
      <BusinessFactForm fact={editFact} onSubmit={onSubmit} onCancel={onCancel} />
    );

    fireEvent.click(screen.getByRole('button', { name: 'Update Fact' }));
    await waitFor(() => {
      expect(getFactMock).toHaveBeenCalledTimes(1);
    });

    const otherFact: BusinessFact = {
      ...editFact,
      id: 'fact-2',
      fact: 'Other fact',
      revision: 'other-rev',
    };
    rerender(
      <BusinessFactForm fact={otherFact} onSubmit={onSubmit} onCancel={onCancel} />
    );

    resolveLatest({
      data: {
        ...editFact,
        revision: 'rev-late',
        fact: 'Late latest fact',
      },
    });

    await waitFor(() => {
      expect((screen.getByLabelText(/Fact \*/) as HTMLTextAreaElement).value).toBe(
        'Other fact'
      );
    });
    expect(screen.queryByText('Late latest fact')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('alert', { name: 'Revision conflict' })
    ).not.toBeInTheDocument();
  });

  it('calls onCancel when Cancel is clicked', () => {
    render(<BusinessFactForm onSubmit={onSubmit} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onCancel).toHaveBeenCalled();
  });
});
