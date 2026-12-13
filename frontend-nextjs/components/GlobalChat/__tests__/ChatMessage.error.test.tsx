/**
 * ChatMessage error-variant render tests.
 *
 * Verifies that a message with type "error" (e.g. a budget-exceeded halt)
 * renders as a visually distinct error block — not a normal assistant bubble.
 * This is the machine-readable budget-failure UI that useChatInterface surfaces
 * when the backend returns error_code="budget_exceeded".
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { ChatMessage, ChatMessageData } from '../ChatMessage';

describe('ChatMessage error variant', () => {
  const baseActionClick = () => {};

  it('renders an error message with distinct alert styling', () => {
    const errorMsg: ChatMessageData = {
      id: 'budget-1',
      type: 'error',
      content: 'Budget limit reached — execution halted.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    // The content must be present.
    expect(screen.getByText(/Budget limit reached/i)).toBeInTheDocument();

    // The error variant must be marked with role="alert" so it is both
    // accessible and queryable as distinct from a normal assistant bubble.
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('renders an "Error" badge on the error variant', () => {
    const errorMsg: ChatMessageData = {
      id: 'budget-2',
      type: 'error',
      content: 'Budget limit reached.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    // A visible "Error" label distinguishes it from a normal message at a glance.
    expect(screen.getByText(/error/i)).toBeInTheDocument();
  });

  it('renders "Request incomplete" guidance within the alert and retains the original content', () => {
    const errorMsg: ChatMessageData = {
      id: 'objective-1',
      type: 'error',
      errorCode: 'turn_objective_not_met',
      content: 'Original objective failure detail.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Request incomplete');
    expect(alert).toHaveTextContent(
      'Do not rely on this answer yet. Check the source and decision rules, then retry.',
    );
    expect(alert).toHaveTextContent('Original objective failure detail.');
  });

  it('renders "Result unconfirmed" guidance within the alert and retains the original content', () => {
    const errorMsg: ChatMessageData = {
      id: 'outcome-1',
      type: 'error',
      errorCode: 'outcome_unconfirmed',
      content: 'Original outcome failure detail.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Result unconfirmed');
    expect(alert).toHaveTextContent(
      'Check the destination before retrying to avoid a duplicate.',
    );
    expect(alert).toHaveTextContent('Original outcome failure detail.');
  });

  it('leaves ordinary errors unchanged', () => {
    const errorMsg: ChatMessageData = {
      id: 'ordinary-1',
      type: 'error',
      content: 'Budget limit reached.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Budget limit reached.');
    expect(alert).not.toHaveTextContent('Request incomplete');
    expect(alert).not.toHaveTextContent('Result unconfirmed');
  });

  it('does NOT render the error alert for a normal assistant message', () => {
    const assistantMsg: ChatMessageData = {
      id: 'ok-1',
      type: 'assistant',
      content: 'Done! Created the task.',
      timestamp: new Date(),
    };

    render(<ChatMessage message={assistantMsg} onActionClick={baseActionClick} />);

    expect(screen.getByText(/Done! Created the task/i)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('Request incomplete')).not.toBeInTheDocument();
    expect(screen.queryByText('Result unconfirmed')).not.toBeInTheDocument();
  });
});
