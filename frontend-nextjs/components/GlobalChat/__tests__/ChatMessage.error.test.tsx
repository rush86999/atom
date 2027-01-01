/**
 * ChatMessage error-variant render tests.
 *
 * Verifies that a message with type "error" (e.g. a budget-exceeded halt)
 * renders as a visually distinct error block — not a normal assistant bubble.
 * This is the machine-readable budget-failure UI that useChatInterface surfaces
 * when the backend returns error_code="budget_exceeded".
 */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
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

  it.each([
    {
      label: 'an incomplete read-only lookup',
      id: 'outcome-lookup',
      content: 'Looked up the inbox but could not finish before timing out.',
    },
    {
      label: 'a request that may have written',
      id: 'outcome-write',
      content: 'May have created the calendar event before the connection dropped.',
    },
  ])(
    'renders the same conditional guidance and original content for $label',
    ({ id, content }) => {
      const errorMsg: ChatMessageData = {
        id,
        type: 'error',
        errorCode: 'outcome_unconfirmed',
        content,
        timestamp: new Date(),
      };

      render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

      const alert = screen.getByRole('alert');
      expect(alert).toHaveTextContent('Result unconfirmed');
      expect(alert).toHaveTextContent(
        'I could not verify the result. If you requested a change, check the destination before retrying to avoid a duplicate.',
      );
      expect(alert).toHaveTextContent(content);
    },
  );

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

  it('renders a collapsed Check answer disclosure for an assistant message with a model', () => {
    const assistantMsg: ChatMessageData = {
      id: 'assistant-model-1',
      type: 'assistant',
      content: 'Here is the answer.',
      timestamp: new Date(),
      provider: 'openai',
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={assistantMsg} onActionClick={baseActionClick} />);

    const summary = screen.getByText('Check answer');
    const details = summary.closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(screen.getByTitle('Actual answering provider/model')).toHaveTextContent(
      'via openai/gpt-4.1',
    );
  });

  it('opens the Check answer disclosure when the summary is clicked', () => {
    const assistantMsg: ChatMessageData = {
      id: 'assistant-model-2',
      type: 'assistant',
      content: 'Here is the answer.',
      timestamp: new Date(),
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={assistantMsg} onActionClick={baseActionClick} />);

    const summary = screen.getByText('Check answer');
    const details = summary.closest('details') as HTMLDetailsElement;
    expect(details.open).toBe(false);

    fireEvent.click(summary);

    expect(details.open).toBe(true);
    expect(screen.getByText(/Compare the record ID, version and units/i)).toBeInTheDocument();
  });

  it('links the Check answer guidance to Assignments', () => {
    const assistantMsg: ChatMessageData = {
      id: 'assistant-model-3',
      type: 'assistant',
      content: 'Here is the answer.',
      timestamp: new Date(),
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={assistantMsg} onActionClick={baseActionClick} />);

    fireEvent.click(screen.getByText('Check answer'));

    const link = screen.getByRole('link', { name: 'Assignments' });
    expect(link).toHaveAttribute('href', '/assignments');
  });

  it('does not render the Check answer disclosure on an error message', () => {
    const errorMsg: ChatMessageData = {
      id: 'error-with-model',
      type: 'error',
      content: 'Budget limit reached.',
      timestamp: new Date(),
      provider: 'openai',
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);

    expect(screen.queryByText('Check answer')).not.toBeInTheDocument();
  });

  it('renders the model badge but not the Check answer disclosure on a system message', () => {
    const systemMsg: ChatMessageData = {
      id: 'system-with-model',
      type: 'system',
      content: 'System context.',
      timestamp: new Date(),
      provider: 'openai',
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={systemMsg} onActionClick={baseActionClick} />);

    expect(screen.getByTitle('Actual answering provider/model')).toHaveTextContent(
      'via openai/gpt-4.1',
    );
    expect(screen.queryByText('Check answer')).not.toBeInTheDocument();
  });

  it('does not render the Check answer disclosure on a user message', () => {
    const userMsg: ChatMessageData = {
      id: 'user-with-model',
      type: 'user',
      content: 'What is the total?',
      timestamp: new Date(),
      provider: 'openai',
      model: 'gpt-4.1',
    };

    render(<ChatMessage message={userMsg} onActionClick={baseActionClick} />);

    expect(screen.queryByText('Check answer')).not.toBeInTheDocument();
  });

  it('does not render the Check answer disclosure when the model is missing or blank', () => {
    const assistantMsg: ChatMessageData = {
      id: 'assistant-no-model',
      type: 'assistant',
      content: 'Here is the answer.',
      timestamp: new Date(),
    };

    const { rerender } = render(
      <ChatMessage message={assistantMsg} onActionClick={baseActionClick} />,
    );
    expect(screen.queryByText('Check answer')).not.toBeInTheDocument();

    rerender(
      <ChatMessage
        message={{ ...assistantMsg, model: '   ' }}
        onActionClick={baseActionClick}
      />,
    );
    expect(screen.queryByText('Check answer')).not.toBeInTheDocument();
  });

  it('renders one collapsed, expandable partial status with intact assistant content', () => {
    const partialMsg: ChatMessageData = {
      id: 'partial-1',
      type: 'assistant',
      content: 'Useful partial draft with raw details.',
      timestamp: new Date(),
      outcome: 'partial',
    };

    render(<ChatMessage message={partialMsg} onActionClick={baseActionClick} />);

    const status = screen.getByRole('status', { name: 'Partially complete' });
    expect(status).toHaveTextContent('Partially complete');
    expect(screen.getAllByText('Partially complete')).toHaveLength(1);

    const details = screen.getByText('Partially complete').closest('details') as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    expect(details).toHaveTextContent(
      'Atom could not confirm every step. Check the draft or evidence before acting.',
    );
    expect(screen.getByText('Useful partial draft with raw details.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Partially complete'));

    expect(details.open).toBe(true);
    expect(status).toHaveTextContent(
      'Atom could not confirm every step. Check the draft or evidence before acting.',
    );
    expect(screen.getByText('Useful partial draft with raw details.')).toBeInTheDocument();
  });

  it('does not render partial status without the marker or on non-assistant messages', () => {
    const assistantMsg: ChatMessageData = {
      id: 'complete-1',
      type: 'assistant',
      content: 'Complete answer.',
      timestamp: new Date(),
    };

    const { rerender } = render(
      <ChatMessage message={assistantMsg} onActionClick={baseActionClick} />,
    );
    expect(screen.queryByText('Partially complete')).not.toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    const errorMsg: ChatMessageData = {
      id: 'partial-error',
      type: 'error',
      content: 'Failed turn.',
      timestamp: new Date(),
      outcome: 'partial',
    };
    rerender(<ChatMessage message={errorMsg} onActionClick={baseActionClick} />);
    expect(screen.queryByText('Partially complete')).not.toBeInTheDocument();

    const systemMsg: ChatMessageData = {
      id: 'partial-system',
      type: 'system',
      content: 'System note.',
      timestamp: new Date(),
      outcome: 'partial',
    };
    rerender(<ChatMessage message={systemMsg} onActionClick={baseActionClick} />);
    expect(screen.queryByText('Partially complete')).not.toBeInTheDocument();

    const userMsg: ChatMessageData = {
      id: 'partial-user',
      type: 'user',
      content: 'User question.',
      timestamp: new Date(),
      outcome: 'partial',
    };
    rerender(<ChatMessage message={userMsg} onActionClick={baseActionClick} />);
    expect(screen.queryByText('Partially complete')).not.toBeInTheDocument();
  });
});
