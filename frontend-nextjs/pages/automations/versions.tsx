import React from 'react';
import Head from 'next/head';
import { useRouter } from 'next/router';
import FlowVersioning from '@/components/Automations/FlowVersioning';

/**
 * Flow Version History Page
 *
 * View and manage workflow version history
 * Git-like version control for workflows
 */
export default function VersionHistoryPage() {
    const router = useRouter();
    const rawFlowId = router.query?.flowId;
    const flowId = Array.isArray(rawFlowId) ? rawFlowId[0] : rawFlowId;

    return (
        <>
            <Head>
                <title>Version History | Atom</title>
                <meta name="description" content="View and manage workflow version history. Compare, restore, and track changes to your automations." />
            </Head>
            <div className="h-screen">
                <FlowVersioning
                    flowId={flowId || undefined}
                    className="h-full"
                />
            </div>
        </>
    );
}
