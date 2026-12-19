import React from 'react';
import Head from 'next/head';
import WorkflowTemplateCatalog from '@/components/Automations/WorkflowTemplateCatalog';

/**
 * Workflow Templates Page
 * 
 * Browse and use pre-built workflow automation templates
 * Activepieces-style template marketplace
 */
export default function TemplatesPage() {
    return (
        <>
            <Head>
                <title>Workflow Templates | Atom</title>
                <meta name="description" content="Browse pre-built workflow automation templates. Get started in minutes with templates for Sales, Marketing, Support, and more." />
            </Head>
            <div className="min-h-screen">
                <WorkflowTemplateCatalog
                    heading="Workflow Templates"
                    description="Browse pre-built workflow automation templates. Get started in minutes with templates for Sales, Marketing, Support, and more."
                />
            </div>
        </>
    );
}
