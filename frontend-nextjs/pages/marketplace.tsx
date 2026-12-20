"use client"

// This page is fully client-rendered (fetches from the API at runtime). Opt out
// of static prerendering so `next build` (standalone output) doesn't try to SSG
// it — which fails with "Cannot access 'H' before initialization" (a TDZ in the
// prerender pass for client components with module-scoped refs).
export const dynamic = 'force-dynamic'

import React from 'react'
import WorkflowTemplateCatalog from '@/components/Automations/WorkflowTemplateCatalog'

export default function MarketplacePage() {
    return (
        <WorkflowTemplateCatalog
            heading="Workflow Marketplace"
            description="Discover and import pre-built automation workflows."
        />
    )
}

// Force dynamic rendering (skip SSG). The page is fully client-rendered
// (fetches from the API at runtime); `output: 'standalone'` still attempts
// to prerender Pages-Router pages unless getInitialProps is present, which
// hit a minified TDZ ('Cannot access H before initialization'). Attaching
// getInitialProps marks the page dynamic and skips the prerender pass.
MarketplacePage.getInitialProps = async () => ({})
