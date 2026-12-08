/**
 * AddStepEdge tests (components/Automations/AddStepEdge.tsx)
 *
 * Custom reactflow edge that renders an "Add step here" button and a
 * connection-condition control at the edge label position. Covers:
 * - the add-step button renders with the expected title
 * - clicking it calls data.onAddStep with the edge id
 * - clicking is safe when no onAddStep callback is provided
 * - the condition control shows the current condition and opens a labelled,
 *   single-line editor prefilled with it in a portal-backed popover
 * - applying, clearing and cancelling behave correctly (cancel is local-only)
 * - closing the popover returns focus to the condition control
 *
 * BaseEdge/EdgeLabelRenderer are stubbed (they depend on reactflow
 * render context); getBezierPath is the real implementation.
 */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import AddStepEdge from '@/components/Automations/AddStepEdge';

jest.mock('reactflow', () => {
  const actual = jest.requireActual('reactflow');
  return {
    ...actual,
    BaseEdge: ({ path }: { path: string }) => (
      <div data-testid="base-edge" data-path={path} />
    ),
    EdgeLabelRenderer: ({ children }: { children: React.ReactNode }) => (
      <div data-testid="edge-label-renderer">{children}</div>
    ),
  };
});

// AddStepEdge only reads id/data in these tests (BaseEdge/EdgeLabelRenderer
// are stubbed), so the required edge source/target node ids are satisfied via
// a cast instead of inventing node ids.
const baseProps = {
  id: 'edge-1',
  sourceX: 0,
  sourceY: 0,
  targetX: 100,
  targetY: 100,
  sourcePosition: 'right' as const,
  targetPosition: 'left' as const,
} as unknown as React.ComponentProps<typeof AddStepEdge>;

describe('AddStepEdge', () => {
  it('renders the edge path, label renderer and add-step button', () => {
    render(<AddStepEdge {...baseProps} />);

    const baseEdge = screen.getByTestId('base-edge');
    expect(baseEdge.getAttribute('data-path')).toContain('C');
    expect(screen.getByTestId('edge-label-renderer')).toBeInTheDocument();

    const button = screen.getByRole('button', { name: /add step here/i });
    expect(button).toBeInTheDocument();
    // The positioned label wrapper carries the reactflow nodrag/nopan classes
    expect(
      button.closest('div[class*="nodrag"]')!.className
    ).toContain('nopan');
  });

  it('calls data.onAddStep with the edge id when clicked', () => {
    const onAddStep = jest.fn();
    render(<AddStepEdge {...baseProps} data={{ onAddStep }} />);

    fireEvent.click(screen.getByRole('button', { name: /add step here/i }));

    expect(onAddStep).toHaveBeenCalledTimes(1);
    expect(onAddStep).toHaveBeenCalledWith('edge-1');
  });

  it('does not throw when data.onAddStep is missing', () => {
    render(<AddStepEdge {...baseProps} data={{}} />);

    expect(() =>
      fireEvent.click(screen.getByRole('button', { name: /add step here/i }))
    ).not.toThrow();
  });

  it('shows the current condition and edits it through the labelled popover', () => {
    const onConditionChange = jest.fn();
    const condition = "${input.event.payload.subject} == 'invoice'";
    render(
      <AddStepEdge
        {...baseProps}
        data={{ condition, onConditionChange }}
      />
    );

    const control = screen.getByRole('button', { name: /edit condition/i });
    expect(control).toHaveTextContent(condition);

    fireEvent.click(control);
    const input = screen.getByLabelText('Connection condition');
    expect(input.tagName).toBe('INPUT');
    expect(input).toHaveValue(condition);
    expect(control).toHaveAttribute('aria-expanded', 'true');
    // The editor is portaled out of the edge label so React Flow overlays
    // cannot cover its controls.
    expect(screen.getByTestId('edge-label-renderer')).not.toContainElement(
      input
    );

    fireEvent.change(input, { target: { value: "status == 'paid'" } });
    fireEvent.click(
      screen.getByRole('button', { name: /apply connection condition/i })
    );

    expect(onConditionChange).toHaveBeenCalledTimes(1);
    expect(onConditionChange).toHaveBeenCalledWith(
      'edge-1',
      "status == 'paid'"
    );
    expect(screen.queryByLabelText('Connection condition')).not.toBeInTheDocument();
  });

  it('adds a condition when none exists', () => {
    const onConditionChange = jest.fn();
    render(<AddStepEdge {...baseProps} data={{ onConditionChange }} />);

    const control = screen.getByRole('button', {
      name: /add connection condition/i,
    });
    expect(control).toHaveTextContent(/add condition/i);

    fireEvent.click(control);
    const input = screen.getByLabelText('Connection condition');
    expect(input).toHaveValue('');

    fireEvent.change(input, {
      target: { value: "  status == 'paid'  " },
    });
    fireEvent.click(
      screen.getByRole('button', { name: /apply connection condition/i })
    );

    expect(onConditionChange).toHaveBeenCalledWith('edge-1', "status == 'paid'");
    expect(screen.queryByLabelText('Connection condition')).not.toBeInTheDocument();
  });

  it('does not mutate the edge when the condition edit is cancelled', () => {
    const onConditionChange = jest.fn();
    const condition = "status == 'open'";
    render(
      <AddStepEdge
        {...baseProps}
        data={{ condition, onConditionChange }}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /edit condition/i }));
    const input = screen.getByLabelText('Connection condition');
    fireEvent.change(input, { target: { value: "status == 'closed'" } });
    fireEvent.click(
      screen.getByRole('button', { name: /cancel connection condition/i })
    );

    expect(onConditionChange).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Connection condition')).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /edit condition/i })
    ).toHaveTextContent(condition);
  });

  it('restores focus to the condition control when the popover closes', () => {
    render(
      <AddStepEdge
        {...baseProps}
        data={{ condition: "status == 'open'", onConditionChange: jest.fn() }}
      />
    );

    const control = screen.getByRole('button', { name: /edit condition/i });
    control.focus();
    fireEvent.click(control);
    expect(screen.getByLabelText('Connection condition')).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('button', { name: /cancel connection condition/i })
    );

    expect(screen.queryByLabelText('Connection condition')).not.toBeInTheDocument();
    expect(control).toHaveFocus();
  });

  it('clears the current condition through the form', () => {
    const onConditionChange = jest.fn();
    render(
      <AddStepEdge
        {...baseProps}
        data={{ condition: "status == 'open'", onConditionChange }}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /edit condition/i }));
    fireEvent.click(
      screen.getByRole('button', { name: /clear connection condition/i })
    );

    expect(onConditionChange).toHaveBeenCalledWith('edge-1', '');
    expect(screen.queryByLabelText('Connection condition')).not.toBeInTheDocument();
  });
});
