import { authFetch } from "@/lib/auth-headers";
import React, { useState, useEffect, useCallback, useRef } from "react";
import TaskManagement, { Task, Project, normalizeTask, normalizeProject } from "./shared/TaskManagement";
import { beginProjectIntent, finishProjectIntent, readProjectIntent, runProjectIntent,
  projectScope, projectQuote, ProjectScope, ProjectIntent, ProjectQuote } from '@/lib/project-write-intent';
import { beginTaskIntent, readTaskIntent, runTaskIntent, cancelTaskIntent, finishTaskIntent, taskQuote, TaskIntent } from '@/lib/task-write-intent';
import { useToast } from "@/components/ui/use-toast";

const CHANGE_HISTORY_PAGE_SIZE = 20;

type ChangeHistoryItem = {
  audit_id: string;
  operation_id?: string;
  action: string;
  recorded_at: string;
  target_id: string;
  target_type: 'task' | 'project';
};

const CHANGE_ACTION_LABELS: Record<string, string> = {
  task_create: 'Task created',
  task_update: 'Task updated',
  task_delete: 'Task deleted',
  project_create: 'Project created',
  project_update: 'Project updated',
};

const isChangeHistoryItem = (value: unknown): value is ChangeHistoryItem => {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.audit_id === 'string' && item.audit_id.length > 0 &&
    (item.operation_id === undefined || typeof item.operation_id === 'string') &&
    typeof item.action === 'string' && item.action.length > 0 &&
    typeof item.recorded_at === 'string' && !Number.isNaN(Date.parse(item.recorded_at)) &&
    typeof item.target_id === 'string' && item.target_id.length > 0 &&
    (item.target_type === 'task' || item.target_type === 'project')
  );
};

const TaskManagementWrapper: React.FC = () => {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { toast } = useToast();
  const [scope, setScope] = useState<ProjectScope | null>(null);
  const [pendingProject, setPendingProject] = useState<ProjectIntent | null>(null);
  const [projectRecoveryError, setProjectRecoveryError] = useState<string | null>(null);
  const [recoveringProject, setRecoveringProject] = useState(false);
  const projectQuotes = useRef(new Map<string, ProjectQuote>());
  const taskQuotes = useRef(new Map<string, Record<string, unknown>>());
  const [pendingTask, setPendingTask] = useState<TaskIntent | null>(null);
  const [taskRecoveryError, setTaskRecoveryError] = useState<string | null>(null);
  const [recoveringTask, setRecoveringTask] = useState(false);
  const [taskWriteBusy, setTaskWriteBusy] = useState(false);
  const taskWriteInFlight = useRef(false);
  const taskRecoveryInFlight = useRef(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyItems, setHistoryItems] = useState<ChangeHistoryItem[]>([]);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [historyStarted, setHistoryStarted] = useState(false);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [historyNextOffset, setHistoryNextOffset] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyErrorOffset, setHistoryErrorOffset] = useState(0);
  const historyRequestInFlight = useRef(false);
  const historyMounted = useRef(true);

  const fetchData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const allTasks = async () => {
        const tasks = [];
        const seen = new Set<string>();
        const pageSize = 100;
        // Bound resource use without ever presenting a partial population as complete.
        for (let page = 0; page < 1000; page++) {
          const response = await authFetch(`/api/v1/tasks?limit=${pageSize}&offset=${page * pageSize}`);
          if (!response.ok) throw new Error("Unable to load tasks");
          const payload = await response.json();
          if (!Array.isArray(payload?.tasks) || payload.tasks.length > pageSize) {
            throw new Error("Invalid task collection");
          }
          for (const task of payload.tasks) {
            if (!task || typeof task.id !== "string" || !task.id || seen.has(task.id)) {
              throw new Error("Task collection changed while loading");
            }
            seen.add(task.id);
            tasks.push(task);
          }
          if (payload.tasks.length < pageSize) return { tasks };
        }
        throw new Error("Task collection exceeds this view's loading limit");
      };
      const [tasksData, projectsRes] = await Promise.all([
        allTasks(),
        authFetch("/api/v1/projects")
      ]);

      if (projectsRes.ok) {
        const projectsData = await projectsRes.json();
        if (!Array.isArray(projectsData?.projects)) throw new Error("Invalid project collection");

        const currentScope = projectScope(projectsData.scope);
        projectQuotes.current = new Map<string, ProjectQuote>(projectsData.projects.map((value: unknown): [string, ProjectQuote] => {
          const quote = projectQuote(value); return [quote.id, quote];
        }));
        setScope(currentScope);
        try { setPendingProject(readProjectIntent(currentScope)); setProjectRecoveryError(null); }
        catch { setProjectRecoveryError('The previous project save cannot be inspected. Do not start another save.'); }
        taskQuotes.current = new Map(tasksData.tasks.map((value: unknown): [string, Record<string, unknown>] => {
          const quote=taskQuote(value); return [quote.id as string,quote];
        }));
        try { setPendingTask(readTaskIntent(currentScope)); setTaskRecoveryError(null); }
        catch { setTaskRecoveryError('The previous task operation cannot be inspected. Do not submit a replacement.'); }
        const parsedTasks = tasksData.tasks.map(normalizeTask);

        const parsedProjects = projectsData.projects.map((p: Project) => normalizeProject({
          ...p,
          tasks: parsedTasks.filter((t: Task) => t.project === p.id)
        }));

        setTasks(parsedTasks);
        setProjects(parsedProjects);
      } else {
        throw new Error("Failed to fetch data");
      }
    } catch (error) {
      console.error("Error fetching task/project data");
      setLoadError("Unable to load tasks and projects. Please try again.");
      toast({
        title: "Error fetching data",
        variant: "error",
      });
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  useEffect(() => {
    historyMounted.current = true;
    return () => { historyMounted.current = false; };
  }, []);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-8">
        <p className="mt-4 text-sm text-muted-foreground">Loading tasks...</p>
      </div>
    );
  }

  if (loadError) {
    return (
      <div role="alert" className="p-6">
        <p>{loadError}</p>
        <button type="button" onClick={() => void fetchData()} className="mt-3 underline">Try again</button>
      </div>
    );
  }

  const saveTaskInProjects = (saved: Task) => {
    setProjects(previous => previous.map(project => ({
      ...project,
      tasks: [...project.tasks.filter(task => task.id !== saved.id), ...(project.id === saved.project ? [saved] : [])],
    })));
  };

  const acceptTaskResult = (intent: TaskIntent, body: any): Task | null => {
    if (intent.kind === 'delete') {
      taskQuotes.current.delete(intent.taskId!);
      setTasks(previous => previous.filter(task => task.id !== intent.taskId));
      setProjects(previous => previous.map(project => ({...project,tasks:project.tasks.filter(task => task.id !== intent.taskId)})));
      return null;
    }
    const quote=taskQuote(body.task);taskQuotes.current.set(quote.id as string,quote);
    const saved=normalizeTask(body.task);
    setTasks(previous => [...previous.filter(task => task.id !== saved.id),saved]);
    saveTaskInProjects(saved);return saved;
  };
  const submitTask = async (kind: TaskIntent['kind'], taskId: string | null, request: unknown): Promise<Task | null> => {
    if (!scope) throw new Error('Current task access is unavailable.');
    if (taskWriteInFlight.current || taskRecoveryInFlight.current) throw new Error('Finish the current task operation first.');
    const intent=beginTaskIntent(scope,kind,taskId,request);setPendingTask(intent);setTaskRecoveryError(null);
    taskWriteInFlight.current=true;setTaskWriteBusy(true);let body:any;
    try {
      body=await runTaskIntent(intent);finishTaskIntent(intent);setPendingTask(null);
    } catch (error) {
      setTaskRecoveryError('The original task operation is not confirmed. Check it before starting another.');throw error;
    } finally {taskWriteInFlight.current=false;setTaskWriteBusy(false);}
    if (body.cancelled===true) {
      await fetchData();throw new Error('The original request was discarded. Choose a fresh action.');
    }
    return acceptTaskResult(intent,body);
  };
  const handleCreateTask = async (task: Task): Promise<Task> => (await submitTask('create',null,task))!;
  const handleUpdateTask = async (taskId: string, updates: Partial<Task>): Promise<Task> => {
    const quote=taskQuotes.current.get(taskId);
    if (!quote) throw new Error('Refresh the original task before editing.');
    return (await submitTask('update',taskId,{...updates,expected_task:quote}))!;
  };
  const handleDeleteTask = async (taskId: string): Promise<boolean> => {
    const quote=taskQuotes.current.get(taskId);
    if (!quote) throw new Error('Refresh the original task before deleting.');
    await submitTask('delete',taskId,{expected_task:quote});return true;
  };
  const recoverTask = async (inspectOnly: boolean) => {
    if (!pendingTask || taskRecoveryInFlight.current || taskWriteInFlight.current) return;
    taskRecoveryInFlight.current=true;setRecoveringTask(true);setTaskRecoveryError(null);
    try {
      const body=await runTaskIntent(pendingTask,inspectOnly);finishTaskIntent(pendingTask);setPendingTask(null);
      if (body.cancelled===true) {await fetchData();toast({title:'Pending task request discarded'});}
      else acceptTaskResult(pendingTask,body);
    } catch {setTaskRecoveryError('The original task operation is not confirmed. Check it before starting another.');}
    finally {taskRecoveryInFlight.current=false;setRecoveringTask(false);}
  };
  const discardTask = async () => {
    if (!pendingTask || taskRecoveryInFlight.current || taskWriteInFlight.current) return;
    taskRecoveryInFlight.current=true;setRecoveringTask(true);setTaskRecoveryError(null);
    try {
      const body=await cancelTaskIntent(pendingTask);finishTaskIntent(pendingTask);setPendingTask(null);
      if (body.cancelled!==true) acceptTaskResult(pendingTask,body);
      await fetchData();
      toast({title:body.cancelled===true?'Pending task request discarded':'Original task operation was already completed'});
    } catch {setTaskRecoveryError('The request could not be safely discarded. Keep the original and check it again.');}
    finally {taskRecoveryInFlight.current=false;setRecoveringTask(false);}
  };

  const acceptProject = (value: unknown): Project => {
    const quote = projectQuote(value);
    projectQuotes.current.set(quote.id, quote);
    const saved = normalizeProject(value as Project);
    setProjects(previous => [...previous.filter(project => project.id !== saved.id), saved]);
    return saved;
  };

  const submitProject = async (kind: 'create' | 'update', projectId: string | null, values: unknown): Promise<Project> => {
    if (!scope) throw new Error('Current project access is unavailable');
    const intent = beginProjectIntent(scope, kind, projectId, values);
    setPendingProject(intent);
    const value = await runProjectIntent(intent);
    const saved = acceptProject(value);
    finishProjectIntent(intent);
    setPendingProject(null); setProjectRecoveryError(null);
    return saved;
  };

  const handleCreateProject = (project: Project): Promise<Project> => submitProject('create', null, project);
  const handleUpdateProject = (projectId: string, updates: Partial<Project>): Promise<Project> => {
    const quote = projectQuotes.current.get(projectId);
    if (!quote) throw new Error('Refresh the project before editing');
    return submitProject('update', projectId, { ...updates, expected_project: quote });
  };

  const recoverProject = async (inspectOnly: boolean): Promise<void> => {
    if (!pendingProject || recoveringProject) return;
    setRecoveringProject(true); setProjectRecoveryError(null);
    try {
      const value = await runProjectIntent(pendingProject, inspectOnly);
      acceptProject(value);
      finishProjectIntent(pendingProject);
      setPendingProject(null);
      toast({ title: 'Original project save confirmed' });
    } catch {
      setProjectRecoveryError('The original save is still unconfirmed. No replacement save was started.');
    } finally { setRecoveringProject(false); }
  };

  const loadHistoryPage = async (offset: number) => {
    if (historyRequestInFlight.current) return;
    historyRequestInFlight.current = true;
    setHistoryStarted(true);
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const apiBase = process.env.NEXT_PUBLIC_API_URL || '';
      const response = await authFetch(
        `${apiBase}/api/audit/task-project-receipts?limit=${CHANGE_HISTORY_PAGE_SIZE}&offset=${offset}`
      );
      if (!response.ok) throw new Error('Change history request failed');
      const payload = await response.json();
      if (
        !payload ||
        typeof payload !== 'object' ||
        !Array.isArray(payload.items) ||
        !payload.items.every(isChangeHistoryItem) ||
        typeof payload.has_more !== 'boolean' ||
        (payload.has_more && payload.items.length === 0)
      ) {
        throw new Error('Invalid change history response');
      }
      if (!historyMounted.current) return;
      const page = payload.items as ChangeHistoryItem[];
      setHistoryItems(previous => {
        if (offset === 0) return page;
        const seen = new Set(previous.map(item => `${item.audit_id}\u0000${item.operation_id || ''}`));
        return [
          ...previous,
          ...page.filter(item => !seen.has(`${item.audit_id}\u0000${item.operation_id || ''}`)),
        ];
      });
      setHistoryHasMore(payload.has_more);
      setHistoryNextOffset(offset + CHANGE_HISTORY_PAGE_SIZE);
      setHistoryLoaded(true);
    } catch {
      if (!historyMounted.current) return;
      setHistoryErrorOffset(offset);
      setHistoryError(offset === 0 ? 'Unable to load change history.' : 'Unable to load older changes.');
    } finally {
      historyRequestInFlight.current = false;
      if (historyMounted.current) setHistoryLoading(false);
    }
  };

  const toggleHistory = () => {
    if (historyOpen) {
      setHistoryOpen(false);
      return;
    }
    setHistoryOpen(true);
    if (!historyStarted && !historyRequestInFlight.current) void loadHistoryPage(0);
  };

  const historyTargetName = (item: ChangeHistoryItem): string | null => {
    if (item.target_type === 'task') {
      const task = tasks.find(candidate => candidate.id === item.target_id);
      if (task?.title) return task.title;
    } else {
      const project = projects.find(candidate => candidate.id === item.target_id);
      if (project?.name) return project.name;
    }
    return null;
  };

  return (
    <>
    {(pendingProject || projectRecoveryError) && (
      <div role="status" className="mx-4 my-3 rounded border p-3">
        <p>A previous project save needs confirmation. Check it before starting another project save.</p>
        {projectRecoveryError && <p>{projectRecoveryError}</p>}
        {pendingProject && <div className="mt-2 flex gap-3">
          <button type="button" disabled={recoveringProject} onClick={() => void recoverProject(true)}>Check original project save</button>
          <button type="button" disabled={recoveringProject} onClick={() => void recoverProject(false)}>Retry original save</button>
        </div>}
      </div>
    )}
    {(pendingTask || taskRecoveryError) && <div role="alert" className="m-4 rounded border p-4">
      <p>{taskRecoveryError || 'A previous task operation needs confirmation. Check the original before submitting another.'}</p>
      <p className="text-sm">Discarding stops only a pending request. If it already completed, Atom confirms the original instead.</p>
      {pendingTask && <div className="mt-2 flex gap-3">
        <button type="button" disabled={recoveringTask || taskWriteBusy} onClick={() => void recoverTask(true)}>Check original task operation</button>
        <button type="button" disabled={recoveringTask || taskWriteBusy} onClick={() => void recoverTask(false)}>Retry original task operation</button>
        <button type="button" disabled={recoveringTask || taskWriteBusy} onClick={() => void discardTask()}>Discard pending task request</button>
      </div>}
    </div>}
    <section aria-label="Change history" className="mx-4 my-4 rounded border">
      <button
        type="button"
        aria-expanded={historyOpen}
        onClick={toggleHistory}
        className="flex w-full items-center justify-between p-3 text-left text-sm font-medium"
      >
        <span>Change history</span>
        <span aria-hidden="true">{historyOpen ? '▾' : '▸'}</span>
      </button>
      {historyOpen && (
        <div className="border-t p-3 text-sm">
          <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
            <p className="text-xs text-muted-foreground">
              Task and project names are resolved from current records, so they are current names, not names captured at save time.
            </p>
            <button
              type="button"
              className="shrink-0 underline disabled:opacity-50"
              disabled={historyLoading}
              onClick={() => void loadHistoryPage(0)}
            >
              Refresh
            </button>
          </div>
          {historyLoading && historyItems.length === 0 && (
            <p role="status">Loading change history...</p>
          )}
          {historyError && (
            <div role="alert" className="space-y-2">
              <p>{historyError}</p>
              <button
                type="button"
                className="underline disabled:opacity-50"
                disabled={historyLoading}
                onClick={() => void loadHistoryPage(historyErrorOffset)}
              >
                Try again
              </button>
            </div>
          )}
          {historyLoaded && historyItems.length === 0 && !historyError && !historyLoading && (
            <p>No change history recorded yet.</p>
          )}
          {historyItems.length > 0 && (
            <ul aria-label="Change history entries" className="space-y-3">
              {historyItems.map(item => {
                const targetName = historyTargetName(item);
                return (
                  <li key={item.audit_id} className="rounded border p-2">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-medium">
                        {CHANGE_ACTION_LABELS[item.action] || item.action}
                      </span>
                      <time className="text-xs text-muted-foreground" dateTime={item.recorded_at}>
                        {new Date(item.recorded_at).toLocaleString()}
                      </time>
                    </div>
                    <p className="mt-1">
                      <span className="capitalize">{item.target_type}</span>
                      {targetName ? (
                        <>
                          {': '}
                          <span>{targetName}</span>{' '}
                          <span className="text-xs text-muted-foreground">(current name)</span>
                        </>
                      ) : (
                        <span className="text-xs text-muted-foreground"> (not in current records)</span>
                      )}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Target ID: <span className="font-mono break-all">{item.target_id}</span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Receipt ID: <span className="font-mono break-all">{item.audit_id}</span>
                    </p>
                    {item.operation_id && item.operation_id !== item.audit_id && (
                      <p className="text-xs text-muted-foreground">
                        Operation ID: <span className="font-mono break-all">{item.operation_id}</span>
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {historyLoaded && historyHasMore && !historyError && (
            <button
              type="button"
              className="mt-3 underline disabled:opacity-50"
              disabled={historyLoading}
              onClick={() => void loadHistoryPage(historyNextOffset)}
            >
              {historyLoading ? 'Loading...' : 'Load older'}
            </button>
          )}
        </div>
      )}
    </section>
    <TaskManagement
      showNavigation={true}
      compactView={false}
      tasks={tasks}
      projects={projects}
      onTaskCreate={handleCreateTask}
      onTaskUpdate={handleUpdateTask}
      onTaskDelete={handleDeleteTask}
      onProjectCreate={handleCreateProject}
      onProjectUpdate={handleUpdateProject}
    />
    </>
  );
};

export default TaskManagementWrapper;
