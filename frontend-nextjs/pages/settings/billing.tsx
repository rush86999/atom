import React from 'react';
import Head from 'next/head';
import NextLink from 'next/link';
import { Box, Button, Container, Heading, SimpleGrid, Stack, Text } from '@chakra-ui/react';

const cardProps = {
    borderWidth: '1px',
    borderRadius: 'lg',
    p: { base: 5, md: 6 },
};

const BillingPage = () => (
    <>
        <Head>
            <title>Billing and usage limits | Atom</title>
            <meta
                name="description"
                content="Next steps for provider credits exhausted or workspace budget reached."
            />
        </Head>
        <Container as="main" maxW="3xl" py={{ base: 6, md: 10 }} px={{ base: 4, md: 6 }}>
            <Stack gap={{ base: 6, md: 8 }}>
                <Stack gap={3}>
                    <Heading as="h1" size="xl">Billing and usage limits</Heading>
                    <Text fontSize={{ base: 'md', md: 'lg' }}>
                        Match the message in Chat to the next step below. This page does not check balances or change limits.
                    </Text>
                </Stack>
                <SimpleGrid columns={{ base: 1, md: 2 }} gap={5}>
                    <Box {...cardProps}>
                        <Heading as="h2" size="md" mb={3}>Provider credits exhausted</Heading>
                        <Text>Ask the provider account owner to check the available credits and the next reset date with the provider.</Text>
                    </Box>
                    <Box {...cardProps}>
                        <Heading as="h2" size="md" mb={3}>Workspace budget reached</Heading>
                        <Text>Ask your workspace administrator to review the budget and confirm when you can retry.</Text>
                    </Box>
                </SimpleGrid>
                <Stack direction={{ base: 'column', sm: 'row' }} gap={3}>
                    <Button asChild colorPalette="blue">
                        <NextLink href="/chat">Chat</NextLink>
                    </Button>
                    <Button asChild variant="outline">
                        <NextLink href="/settings/ai">AI settings</NextLink>
                    </Button>
                    <Button asChild variant="outline">
                        <NextLink href="/settings/local-models">Local models</NextLink>
                    </Button>
                </Stack>
                <Text>Once the limit clears, return to Chat and retry your request.</Text>
            </Stack>
        </Container>
    </>
);

export default BillingPage;
