import React, { useState } from 'react';
import Head from 'next/head';
import Link from 'next/link';
import { useRouter } from 'next/router';
import {
  Play, LayoutTemplate, Database, History, Plus, Zap, Bot
} from 'lucide-react';
import WorkflowAutomation from '../components/WorkflowAutomation';
import TemplateGallery from '@/components/Automations/TemplateGallery';
import WorkflowTables from '@/components/Automations/WorkflowTables';
import FlowVersioning from '@/components/Automations/FlowVersioning';
import AgentWorkflowGenerator from '@/components/Automations/AgentWorkflowGenerator';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

type TabType = 'flows' | 'agents' | 'templates' | 'tables' | 'versions';

const TABS = [
  { id: 'flows' as TabType, label: 'Flows', icon: Play, description: 'Build and manage your automations' },
  { id: 'agents' as TabType, label: 'AI Agents', icon: Bot, description: 'Specialty agents create workflows' },
  { id: 'templates' as TabType, label: 'Templates', icon: LayoutTemplate, description: 'Pre-built workflow templates' },
  { id: 'tables' as TabType, label: 'Tables', icon: Database, description: 'Data storage for workflows' },
  { id: 'versions' as TabType, label: 'Versions', icon: History, description: 'Version history' },
];

const AutomationsPage: React.FC = () => {
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<TabType>('flows');

  const [triggerNew, setTriggerNew] = useState(0);

  const handleUseTemplate = (template: any) => {
    // Store template and switch to flows tab
    sessionStorage.setItem('selectedTemplate', JSON.stringify(template));
    setActiveTab('flows');
  };

  return (
    <>
      <Head>
        <title>Automations | Atom</title>
        <meta name="description" content="Build powerful workflow automations with AI. Connect your apps and automate tasks." />
      </Head>
      <div className="min-h-screen bg-gray-50 dark:bg-gray-800 flex flex-col">
        {/* Header with Tabs */}
        <div className="bg-white dark:bg-gray-900 border-b">
          <div className="mx-auto w-full min-w-0 max-w-screen-2xl px-2 sm:px-4">
            <div className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4 sm:py-4">
              <div className="flex min-w-0 items-center gap-2 sm:gap-3">
                <div className="shrink-0 rounded-lg bg-violet-600 p-1.5 sm:p-2">
                  <Zap className="h-4 w-4 text-white sm:h-5 sm:w-5" />
                </div>
                <div className="min-w-0">
                  <h1 className="text-lg font-bold sm:text-xl">Automations</h1>
                  <p className="break-words text-xs text-gray-500 dark:text-gray-400 sm:text-sm">Build workflows with AI • 30+ integrations</p>
                </div>
              </div>
              <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:items-center">
                {/* P3.3: link out to the schedule UI so recurring workflows are discoverable. */}
                <Link href="/workflows/schedule" className="block w-full sm:w-auto">
                  <Button variant="outline" className="w-full sm:w-auto">
                    <History className="w-4 h-4 mr-2" />
                    Schedule
                  </Button>
                </Link>
                <Button className="w-full sm:w-auto" onClick={() => { setActiveTab('flows'); setTriggerNew(function(n) { return n + 1; }); }}>
                  <Plus className="w-4 h-4 mr-2" />
                  New Automation
                </Button>
              </div>
            </div>

            {/* Tab Navigation */}
            <div className="grid grid-cols-2 gap-1 sm:flex sm:gap-1">
              {TABS.map((tab) => {
                const Icon = tab.icon;
                return (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    className={cn(
                      "flex min-w-0 items-center justify-center gap-1.5 whitespace-normal break-words border-b-2 px-2 py-2 text-center text-xs font-medium leading-tight transition-colors sm:justify-start sm:gap-2 sm:whitespace-nowrap sm:px-4 sm:py-3 sm:text-left sm:text-sm",
                      activeTab === tab.id
                        ? "border-violet-600 text-violet-600"
                        : "border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-300 hover:border-gray-300 dark:border-gray-600"
                    )}
                  >
                    <Icon className="w-4 h-4 shrink-0" />
                    {tab.label}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Tab Content */}
        <div className="min-w-0 flex-1">
          {activeTab === 'flows' && (
            <WorkflowAutomation triggerNew={triggerNew} />
          )}

          {activeTab === 'agents' && (
            <AgentWorkflowGenerator
              onWorkflowGenerated={(wf) => console.log('Generated:', wf)}
              onDeployWorkflow={(wf, result) => {
                // The child only calls this after the server returned a
                // verified durable deployed/already_deployed result.
                console.log('Deployed:', result);
                setActiveTab('flows');
              }}
              className="h-[calc(100vh-120px)]"
            />
          )}

          {activeTab === 'templates' && (
            <TemplateGallery onUseTemplate={handleUseTemplate} />
          )}

          {activeTab === 'tables' && (
            <WorkflowTables className="h-[calc(100vh-120px)]" />
          )}

          {activeTab === 'versions' && (
            <FlowVersioning className="h-[calc(100vh-120px)]" />
          )}
        </div>
      </div>
    </>
  );
};

export default AutomationsPage;
