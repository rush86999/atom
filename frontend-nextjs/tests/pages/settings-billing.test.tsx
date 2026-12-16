import React from 'react';
import { render, screen } from '@testing-library/react';
import { ChakraProvider, defaultSystem } from '@chakra-ui/react';
import BillingPage from '../../pages/settings/billing';

// Chakra v3 recipes clone their default recipe objects with structuredClone
// during render. The jest jsdom sandbox does not expose the Node global, so
// provide a JSON-based fallback (recipes are plain serializable objects).
if (typeof globalThis.structuredClone !== "function") {
  (globalThis as any).structuredClone = (value: unknown) => {
    if (typeof value !== "object" || value === null) return value;
    return JSON.parse(JSON.stringify(value));
  };
}

jest.mock('next/head', () => {
    return function MockHead() {
        return null;
    };
});

const renderPage = () =>
    render(
        <ChakraProvider value={defaultSystem}>
            <BillingPage />
        </ChakraProvider>
    );

describe('BillingPage', () => {
    it('shows both headings and all advice', () => {
        renderPage();
        expect(screen.getByRole('heading', { level: 1, name: 'Billing and usage limits' })).toBeInTheDocument();
        expect(screen.getByText('Match the message in Chat to the next step below. This page does not check balances or change limits.')).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 2, name: 'Provider credits exhausted' })).toBeInTheDocument();
        expect(screen.getByText('Ask the provider account owner to check the available credits and the next reset date with the provider.')).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 2, name: 'Workspace budget reached' })).toBeInTheDocument();
        expect(screen.getByText('Ask your workspace administrator to review the budget and confirm when you can retry.')).toBeInTheDocument();
        expect(screen.getByText('Once the limit clears, return to Chat and retry your request.')).toBeInTheDocument();
    });

    it('links to chat, AI settings, and local models', () => {
        renderPage();
        expect(screen.getByRole('link', { name: 'Chat' })).toHaveAttribute('href', '/chat');
        expect(screen.getByRole('link', { name: 'AI settings' })).toHaveAttribute('href', '/settings/ai');
        expect(screen.getByRole('link', { name: 'Local models' })).toHaveAttribute('href', '/settings/local-models');
    });
});
