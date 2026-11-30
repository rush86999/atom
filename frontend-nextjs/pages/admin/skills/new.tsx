'use client'

import React, { useState, useEffect, useRef } from 'react'
import { useSession } from 'next-auth/react'
import { useRouter } from 'next/router' // Changed from next/navigation for Pages Router
import { Code, FileText, Save, Terminal, Cpu, CheckCircle, AlertTriangle, ArrowLeft } from 'lucide-react'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card' // Assuming generic UI exists or needs adaptation
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { SecurityScanner } from '@/components/ui/SecurityScanner'
import { useSecurityScanner } from '@/hooks/useSecurityScanner'
import { SkillPackageList } from '@/components/admin/skills/SkillPackageList'
import { beginSkillCreation, readSkillCreationIntent, finishSkillCreation, submitSkillCreation,
    recoverSkillCreation, SkillCreationError, SkillCreationIntent } from '@/lib/skill-package-create'

const DEFAULT_SCRIPT = '# write your python script here\n\ndef main():\n    print("Hello from Atom Skill!")\n\nif __name__ == "__main__":\n    main()'

export default function NewSkillPage() {
    const { data: session } = useSession() as any
    const router = useRouter()
    const actorId = typeof session?.user?.id === 'string' ? session.user.id : ''
    const viewer = useRef(actorId); viewer.current = actorId
    const activeOperation = useRef<string | null>(null)
    const [pending, setPending] = useState<SkillCreationIntent | null>(null)
    const [blocked, setBlocked] = useState(false)

    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [success, setSuccess] = useState<string | null>(null)
    // Bumped after a successful create so the published-package catalogue
    // re-reads and shows the new package without a manual refresh.
    const [packagesRefreshSignal, setPackagesRefreshSignal] = useState(0)

    // Form State
    const [name, setName] = useState('')
    const [description, setDescription] = useState('')
    const [instructions, setInstructions] = useState('')
    const [capabilitiesInput, setCapabilitiesInput] = useState('')
    const [scriptContent, setScriptContent] = useState(DEFAULT_SCRIPT)
    const [scriptName, setScriptName] = useState('script.py')

    useEffect(() => {
        activeOperation.current = null
        setLoading(false); setError(null); setSuccess(null); setPending(null); setBlocked(false)
        setName(''); setDescription(''); setInstructions(''); setCapabilitiesInput(''); setScriptContent(DEFAULT_SCRIPT); setScriptName('script.py'); setPackagesRefreshSignal(0)
        if (!actorId) return
        try { setPending(readSkillCreationIntent(actorId)) }
        catch { setBlocked(true); setError('The previous creation could not be inspected. Do not submit it again.') }
    }, [actorId])

    const confirmed = (intent: SkillCreationIntent) => {
        // An unseen old-view success remains recoverable under its original user.
        if (viewer.current !== intent.actorId) return
        finishSkillCreation(intent)
        setPending(null)
        setSuccess(`Skill '${intent.requestedName}' created successfully`)
        setPackagesRefreshSignal((current) => current + 1)
    }

    const failed = (intent: SkillCreationIntent, err: unknown, allowNone: boolean) => {
        if (allowNone && err instanceof SkillCreationError && err.effect === 'none') {
            try {
                finishSkillCreation(intent)
                if (viewer.current === intent.actorId) setPending(null)
            } catch { /* Retain an intent whose local state could not be confirmed. */ }
        }
        if (viewer.current === intent.actorId) {
            setError(err instanceof SkillCreationError ? err.message : 'The original creation is unverified. Check its status before continuing.')
        }
    }

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault()
        if (!actorId || activeOperation.current || pending || blocked) return
        let intent: SkillCreationIntent
        try { intent = beginSkillCreation(actorId, name) }
        catch {
            try { const earlier = readSkillCreationIntent(actorId); setPending(earlier); setBlocked(!earlier) }
            catch { setBlocked(true) }
            setError('Could not start a new creation. Check any retained original operation first.')
            return
        }
        activeOperation.current = intent.operationId
        setPending(intent); setLoading(true); setError(null); setSuccess(null)
        const payload = { name, description, instructions,
            capabilities: capabilitiesInput.split(',').map(c => c.trim()).filter(Boolean),
            scripts: { [scriptName]: scriptContent } }
        try {
            await submitSkillCreation(intent, payload, session?.backendToken)
            confirmed(intent)
        } catch (err) { failed(intent, err, true) }
        finally {
            if (activeOperation.current === intent.operationId) activeOperation.current = null
            if (viewer.current === intent.actorId) setLoading(false)
        }
    }

    const checkOriginal = async () => {
        const intent = pending
        if (!intent || activeOperation.current) return
        activeOperation.current = intent.operationId
        setLoading(true); setError(null)
        try {
            await recoverSkillCreation(intent, session?.backendToken)
            confirmed(intent)
        } catch (err) { failed(intent, err, false) }
        finally {
            if (activeOperation.current === intent.operationId) activeOperation.current = null
            if (viewer.current === intent.actorId) setLoading(false)
        }
    }

    const { scanSkill, isScanning, results } = useSecurityScanner();

    const handleSecurityScan = () => {
        scanSkill(name || 'Untitled', instructions || '', { [scriptName]: scriptContent });
    };

    return (
        <div className="bg-black min-h-screen p-6">
            <div className="space-y-6 animate-in fade-in duration-500 max-w-5xl mx-auto">
                <div className="flex items-center gap-4 mb-6">
                    <Button variant="ghost" size="icon" onClick={() => router.back()}>
                        <ArrowLeft className="w-4 h-4 text-gray-900 dark:text-white" />
                    </Button>
                    <div>
                        <h1 className="text-3xl font-black text-gray-900 dark:text-white tracking-tight flex items-center gap-3">
                            <Cpu className="text-primary h-8 w-8" />
                            Skill Builder
                        </h1>
                        <p className="text-zinc-400 mt-1">Save instructions and scripts for your agents to use in later tasks.</p>
                    </div>
                </div>

                {error && (
                    <div role="alert" className="p-4 bg-red-500/10 border border-red-500/20 rounded-xl text-red-500 flex items-center gap-2">
                        <AlertTriangle className="w-5 h-5" />
                        {error}
                    </div>
                )}

                {success && (
                    <div className="p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-xl text-emerald-500 flex items-center gap-2">
                        <CheckCircle className="w-5 h-5" />
                        {success}
                    </div>
                )}

                <SkillPackageList refreshSignal={packagesRefreshSignal} />

                {pending && (
                    <div role="status" className="p-4 rounded-xl border border-amber-500/30 space-y-2">
                        <p>Original creation: {pending.requestedName}. Check its status before creating another package.</p>
                        <Button type="button" disabled={loading} onClick={checkOriginal}>Check original creation</Button>
                    </div>
                )}
                {!actorId && <p>Sign in to create a skill package.</p>}

                <form onSubmit={handleSubmit} className="grid grid-cols-1 lg:grid-cols-3 gap-6">

                    {/* Left Column: Metadata */}
                    <div className="lg:col-span-1 space-y-6">
                        <Card className="bg-zinc-900 border-zinc-800">
                            <CardHeader>
                                <CardTitle className="text-gray-900 dark:text-white flex items-center gap-2">
                                    <FileText className="w-4 h-4 text-primary" />
                                    Metadata
                                </CardTitle>
                            </CardHeader>
                            <CardContent className="space-y-4">
                                <div className="space-y-2">
                                    <Label className="text-zinc-400">Skill Name</Label>
                                    <Input
                                        value={name}
                                        onChange={(e) => setName(e.target.value)}
                                        placeholder="e.g., data-scraper"
                                        className="bg-black/50 border-zinc-800 text-gray-900 dark:text-white"
                                        required
                                    />
                                </div>

                                <div className="space-y-2">
                                    <Label className="text-zinc-400">Description</Label>
                                    <Textarea
                                        value={description}
                                        onChange={(e) => setDescription(e.target.value)}
                                        placeholder="What does this skill do?"
                                        className="bg-black/50 border-zinc-800 min-h-[100px] text-gray-900 dark:text-white"
                                        required
                                    />
                                </div>

                                <div className="space-y-2">
                                    <Label className="text-zinc-400">Capabilities (comma separated)</Label>
                                    <Input
                                        value={capabilitiesInput}
                                        onChange={(e) => setCapabilitiesInput(e.target.value)}
                                        placeholder="scrape, interactions"
                                        className="bg-black/50 border-zinc-800 text-gray-900 dark:text-white"
                                    />
                                    <div className="flex flex-wrap gap-2 mt-2">
                                        {capabilitiesInput.split(',').filter(c => c.trim()).map((cap, i) => (
                                            <Badge key={i} variant="secondary" className="text-xs">
                                                {cap.trim()}
                                            </Badge>
                                        ))}
                                    </div>
                                </div>
                            </CardContent>
                        </Card>

                        <Card className="bg-zinc-900 border-zinc-800">
                            <CardHeader>
                                <CardTitle className="text-gray-900 dark:text-white flex items-center gap-2">
                                    <Terminal className="w-4 h-4 text-primary" />
                                    Instructions
                                </CardTitle>
                            </CardHeader>
                            <CardContent>
                                <div className="space-y-2">
                                    <Label className="text-zinc-400">Usage Guide (System Prompt)</Label>
                                    <Textarea
                                        value={instructions}
                                        onChange={(e) => setInstructions(e.target.value)}
                                        placeholder="Tell the agent how to use this skill..."
                                        className="bg-black/50 border-zinc-800 min-h-[150px] text-gray-900 dark:text-white"
                                        required
                                    />
                                </div>
                            </CardContent>
                        </Card>

                        <SecurityScanner
                            isScanning={isScanning}
                            results={results}
                            onScan={handleSecurityScan}
                        />

                        <Button type="submit" className="w-full" disabled={loading || Boolean(pending) || blocked || !actorId}>
                            {loading ? <span className="animate-spin mr-2">⏳</span> : <Save className="w-4 h-4 mr-2" />}
                            {loading ? 'Packaging...' : 'Create Skill Package'}
                        </Button>
                    </div>

                    {/* Right Column: Code Editor */}
                    <div className="lg:col-span-2">
                        <Card className="bg-zinc-900 border-zinc-800 h-full flex flex-col">
                            <CardHeader className="border-b border-zinc-800 pb-4">
                                <div className="flex items-center justify-between">
                                    <CardTitle className="text-gray-900 dark:text-white flex items-center gap-2">
                                        <Code className="w-4 h-4 text-primary" />
                                        Script Editor
                                    </CardTitle>
                                    <div className="flex items-center gap-2">
                                        <Input
                                            value={scriptName}
                                            onChange={(e) => setScriptName(e.target.value)}
                                            className="h-8 w-40 bg-black/50 border-zinc-700 text-xs font-mono text-gray-900 dark:text-white"
                                        />
                                    </div>
                                </div>
                                <CardDescription className="text-zinc-400">
                                    Scripts are packaged for later authorized runs.
                                </CardDescription>
                            </CardHeader>
                            <CardContent className="p-0 flex-1 relative min-h-[500px]">
                                <Textarea
                                    value={scriptContent}
                                    onChange={(e) => setScriptContent(e.target.value)}
                                    className="w-full h-full min-h-[500px] resize-none border-0 rounded-none bg-[#0d0d0d] font-mono text-sm p-6 focus-visible:ring-0 leading-relaxed text-emerald-400"
                                    spellCheck={false}
                                />
                            </CardContent>
                        </Card>
                    </div>

                </form>
            </div>
        </div>
    )
}
