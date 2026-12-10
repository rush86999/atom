import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import GettingStartedCard from '../GettingStartedCard';

const mockPush = jest.fn();

jest.mock('next/router', () => ({
    useRouter: () => ({ push: mockPush }),
}));

jest.mock('@/components/ui/button', () => ({
    Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
        <button {...props}>{children}</button>
    ),
}));

const mockProgress = (payload: Record<string, unknown>) => {
    (global.fetch as jest.Mock).mockResolvedValue({
        ok: true,
        json: async () => ({ data: payload }),
    });
};

describe('GettingStartedCard first result state', () => {
    beforeEach(() => {
        window.localStorage.clear();
        window.localStorage.setItem('token', 'test-token');
        global.fetch = jest.fn();
        mockPush.mockClear();
    });

    it('does not treat legacy first_job_done as a result when the new field is false', async () => {
        mockProgress({
            provider_configured: true,
            has_agent: true,
            first_job_done: true,
            first_completed_result: false,
        });

        render(<GettingStartedCard />);

        await waitFor(() => expect(screen.getByText('1/2 complete')).toBeInTheDocument());
        expect(screen.getByText(/See your first completed result/)).toBeInTheDocument();
        expect(screen.queryByText(/Complete your first result/)).not.toBeInTheDocument();
        expect(screen.getByText(
            'Run the model-free sample from the guide, then open Assignments to see the result.'
        )).toBeInTheDocument();
        expect(screen.queryByText(/Chat \/ attempt/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Try chatting with an agent/)).not.toBeInTheDocument();
        expect(screen.getByTestId('getting-started-step-3-cta')).toHaveTextContent('Open Assignments');
        expect(screen.getByRole('link', { name: 'Sample guide' })).toHaveAttribute(
            'href',
            'https://github.com/rush86999/atom#try-atom-locally'
        );
        expect(screen.getByText(
            'Optional for model-driven work. Add an API key or use free local Ollama.'
        )).toBeInTheDocument();
        expect(screen.getByText('Optional')).toBeInTheDocument();
        expect(screen.queryByText('2/3 complete')).not.toBeInTheDocument();
    });

    it('finishes with a first result and agent even without a provider', async () => {
        mockProgress({
            provider_configured: false,
            has_agent: true,
            first_job_done: false,
            first_completed_result: true,
        });

        render(<GettingStartedCard />);

        await waitFor(() => {
            expect(screen.queryByTestId('getting-started-card')).not.toBeInTheDocument();
        });
    });

    it('does not count the optional provider toward new payload progress', async () => {
        mockProgress({
            provider_configured: false,
            has_agent: true,
            first_job_done: true,
            first_completed_result: false,
        });

        render(<GettingStartedCard />);

        await waitFor(() => expect(screen.getByText('1/2 complete')).toBeInTheDocument());
        expect(screen.getByText(
            'Optional for model-driven work. Add an API key or use free local Ollama.'
        )).toBeInTheDocument();
    });

    it('falls back to an honest chat/attempt step for legacy payloads without the field', async () => {
        mockProgress({
            provider_configured: false,
            has_agent: false,
            first_job_done: true,
        });

        render(<GettingStartedCard />);

        await waitFor(() => expect(screen.getByText('1/3 complete')).toBeInTheDocument());
        expect(screen.getByText(/Try chatting with an agent/)).toBeInTheDocument();
        expect(screen.queryByText(/Chat \/ attempt/)).not.toBeInTheDocument();
        expect(screen.getByText('Add an API key or use free local Ollama.')).toBeInTheDocument();
        expect(screen.queryByText('Optional')).not.toBeInTheDocument();
        expect(screen.queryByTestId('getting-started-sample-guide')).not.toBeInTheDocument();
        expect(screen.queryByTestId('getting-started-step-3-cta')).not.toBeInTheDocument();
    });

    it('keeps the checklist visible for legacy allDone payloads without a provider', async () => {
        mockProgress({
            provider_configured: false,
            has_agent: true,
            first_job_done: true,
        });

        render(<GettingStartedCard />);

        await waitFor(() => expect(screen.getByText('2/3 complete')).toBeInTheDocument());
        expect(screen.getByTestId('getting-started-card')).toBeInTheDocument();
    });
});
