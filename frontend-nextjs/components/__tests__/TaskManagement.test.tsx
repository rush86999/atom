/**
 * TaskManagement Component Tests
 *
 * Tests verify the real TaskManagement wrapper
 * (components/TaskManagement.tsx) which fetches /api/v1/tasks and
 * /api/v1/projects and renders the shared TaskManagement board:
 * - loading state before data arrives
 * - tasks bucketed into the board columns with counts
 * - projects rendered with their task counts
 * - creating a task POSTs /api/v1/tasks, toasts, and appends the card
 * - marking a task complete PUTs { status: 'completed' }
 * - deleting a task DELETEs /api/v1/tasks/:id and removes the card
 * - fetch failure toasts "Error fetching data"
 *
 * API: GET/POST /api/v1/tasks, GET/DELETE /api/v1/tasks/:id,
 *      GET /api/v1/projects
 */
import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { rest } from 'msw';
import { server } from '@/tests/mocks/server';

const mockToast = jest.fn();
jest.mock('@/components/ui/use-toast', () => ({
  useToast: (): any => ({ toast: mockToast, dismiss: jest.fn(), toasts: [] }),
  ToastProvider: ({ children }: { children: React.ReactNode }) => children,
}));

import TaskManagementWrapper from '../TaskManagement';

// Upcoming Tasks only shows tasks with dueDate > now — keep fixtures future-dated
// (a fixed date turns into a stale fixture that silently breaks the suite).
const DAY = 24 * 60 * 60 * 1000;
const future = (days: number) => new Date(Date.now() + days * DAY).toISOString();

const tasks = [
  {
    id: 't-1',
    title: 'Write launch post',
    description: 'Draft the announcement',
    status: 'todo',
    priority: 'high',
    dueDate: future(5),
    createdAt: '2026-08-01T00:00:00.000Z',
    updatedAt: '2026-08-01T00:00:00.000Z',
    project:null,tags:[],estimatedHours:0,actualHours:0,color:'#3182CE',metadata:{},
    platform: 'local',
  },
  {
    id: 't-2',
    title: 'Fix login bug',
    description: 'Resolve auth error',
    status: 'in-progress',
    priority: 'medium',
    dueDate: future(10),
    createdAt: '2026-08-02T00:00:00.000Z',
    updatedAt: '2026-08-02T00:00:00.000Z',
    project:null,tags:[],estimatedHours:0,actualHours:0,color:'#3182CE',metadata:{},
    platform: 'local',
  },
  {
    id: 't-3',
    title: 'Deploy v1',
    description:null,
    status: 'completed',
    priority: 'low',
    dueDate: '2026-08-30T00:00:00.000Z',
    createdAt: '2026-08-03T00:00:00.000Z',
    updatedAt: '2026-08-03T00:00:00.000Z',
    project:null,tags:[],estimatedHours:0,actualHours:0,color:'#3182CE',metadata:{},
    platform: 'local',
  },
];

const projectScope = { actor_id: 'project-owner', tenant_id: 'project-tenant', workspace_id: 'project-workspace' };
const projectProof = (body: any) => ({ success: true, operation_id: body.operation_id, audit_id: body.operation_id, verification: { status: 'verified', effect: 'committed', audit_id: body.operation_id } });
const changeReceipt = (overrides: Record<string, unknown> = {}) => ({
  audit_id: 'audit-1',
  operation_id: 'operation-1',
  action: 'task_update',
  recorded_at: '2026-08-03T14:05:00.000Z',
  target_id: 't-1',
  target_type: 'task',
  ...overrides,
});

const projects = [
  {
    id: 'p-1',
    name: 'Website Launch',
    description: 'Marketing site',
    color: '#3182CE',
    progress: 40,
  },
];

describe('TaskManagement', () => {
  let postedBodies: any[];
  let updatedIds: string[];
  let deletedIds: string[];
  let postedProjectBodies: any[];
  let updatedProjectIds: string[];

  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    Object.defineProperty(globalThis.crypto, "randomUUID", { configurable: true, value: require("crypto").randomUUID });
    postedBodies = [];
    updatedIds = [];
    deletedIds = [];
    postedProjectBodies = [];
    updatedProjectIds = [];

    server.resetHandlers();
    server.use(
      rest.get('/api/v1/tasks', (req, res, ctx) => {
        return res(ctx.status(200), ctx.json({ tasks }));
      }),
      rest.get('/api/v1/projects', (req, res, ctx) => {
        return res(ctx.status(200), ctx.json({ projects, scope: projectScope }));
      }),
      rest.post('/api/v1/tasks', async (req, res, ctx) => {
        postedBodies.push(req.body);const body=req.body as any;
        return res(ctx.status(200),ctx.json({...projectProof(body),task:{
          id:'t-new',title:body.title,description:body.description ?? null,
          status:body.status ?? 'todo',priority:body.priority ?? 'medium',dueDate:body.dueDate ?? null,
          project:body.project ?? null,tags:body.tags ?? [],estimatedHours:body.estimatedHours ?? 0,
          actualHours:body.actualHours ?? 0,color:body.color ?? '#3182CE',metadata:body.metadata ?? {},
          createdAt:'2026-08-07T00:00:00.000Z',updatedAt:'2026-08-07T00:00:00.000Z',platform:'local'}}));
      }),
      rest.put('/api/v1/tasks/:id', async (req,res,ctx) => {
        updatedIds.push(String(req.params.id));const body=req.body as any;
        const original=tasks.find(task => task.id === String(req.params.id))!;
        const {operation_id,expected_task,expected_actor_id,expected_tenant_id,expected_workspace_id,...changes}=body;
        return res(ctx.status(200),ctx.json({...projectProof(body),task:{...original,...changes,id:String(req.params.id)}}));
      }),
      rest.delete('/api/v1/tasks/:id', (req,res,ctx) => {
        deletedIds.push(String(req.params.id));
        return res(ctx.status(200),ctx.json({...projectProof(req.body),deleted:String(req.params.id)}));
      }),
      rest.post('/api/v1/projects', async (req, res, ctx) => {
        postedProjectBodies.push(req.body);
        return res(
          ctx.status(201),
          ctx.json({
            ...projectProof(req.body),
            project: {
              id: 'p-new',
              tasks: [],
              name: (req.body as any)?.name,
              description: (req.body as any)?.description,
              color: (req.body as any)?.color,
              progress: 0,
            },
          })
        );
      }),
      rest.put('/api/v1/projects/:id', async (req, res, ctx) => {
        updatedProjectIds.push(String(req.params.id));
        return res(
          ctx.status(200),
          ctx.json({
            ...projectProof(req.body),
            project: {
              id: String(req.params.id),
              tasks: [],
              name: (req.body as any)?.name ?? 'Website Launch',
              description: (req.body as any)?.description ?? 'Marketing site',
              color: (req.body as any)?.color ?? '#3182CE',
              progress: 40,
            },
          })
        );
      })
    );
  });

  it('shows the loading state before data arrives', () => {
    server.use(
      rest.get('/api/v1/tasks', (req, res, ctx) => {
        return res(ctx.delay(1000), ctx.json({ tasks }));
      })
    );
    render(<TaskManagementWrapper />);
    expect(screen.getByText('Loading tasks...')).toBeInTheDocument();
  });

  it('renders the board with tasks bucketed by status', async () => {
    render(<TaskManagementWrapper />);

    expect(await screen.findByText('Task Management')).toBeInTheDocument();
    expect(screen.getByText('3 tasks')).toBeInTheDocument();
    expect(screen.getAllByText('Write launch post').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Fix login bug').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Deploy v1')).toBeInTheDocument();
    expect(screen.getByText('TODO (1)')).toBeInTheDocument();
    expect(screen.getByText('IN PROGRESS (1)')).toBeInTheDocument();
    expect(screen.getByText('COMPLETED (1)')).toBeInTheDocument();
    expect(screen.getByText('BLOCKED (0)')).toBeInTheDocument();
  });

  it('renders projects with their task counts', async () => {
    render(<TaskManagementWrapper />);

    expect(await screen.findByText('Website Launch')).toBeInTheDocument();
    expect(screen.getByText('Marketing site')).toBeInTheDocument();
    expect(screen.getByText(/0 tasks • 40% complete/)).toBeInTheDocument();
  });

  it('creates a task via the dialog, POSTs and appends it to the board', async () => {
    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');

    fireEvent.click(screen.getByTestId('new-task-btn'));
    await screen.findByRole('dialog');

    fireEvent.change(screen.getByTestId('task-title'), { target: { value: 'Ship docs' } });
    fireEvent.change(screen.getByPlaceholderText('Task description'), {
      target: { value: 'Write the manual' },
    });
    fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement, {
      target: { value: '2026-09-15' },
    });
    fireEvent.click(screen.getByTestId('task-submit'));

    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    const body = postedBodies[0] as any;
    expect(body.title).toBe('Ship docs');
    expect(body.description).toBe('Write the manual');
    expect(body.status).toBe('todo');
    expect(body.priority).toBe('medium');

    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Task created' }));
    await waitFor(() => {
      expect(screen.getAllByText('Ship docs').length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText('4 tasks')).toBeInTheDocument();
  });

  it('marks a task complete via the check button and PUTs the update', async () => {
    render(<TaskManagementWrapper />);
    await screen.findAllByText('Write launch post');

    const todoCol = screen.getByText('TODO (1)').parentElement as HTMLElement;
    const completeBtn = todoCol.querySelector('button svg[class*="check"]')?.closest('button');
    expect(completeBtn).toBeTruthy();
    fireEvent.click(completeBtn as HTMLElement);

    await waitFor(() => {
      expect(updatedIds).toContain('t-1');
    });
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Task updated' }));
  });

  it('deletes a task and removes it from the board', async () => {
    render(<TaskManagementWrapper />);
    await screen.findAllByText('Write launch post');

    const upcomingRow = screen
      .getAllByText('Write launch post')
      .map((el) => el.closest('.flex.justify-between'))
      .find((el) => el && el.querySelector('svg.lucide-trash')) as HTMLElement;
    expect(upcomingRow).toBeTruthy();

    const deleteBtn = upcomingRow.querySelector('button svg.lucide-trash')?.closest('button');
    fireEvent.click(deleteBtn as HTMLElement);

    await waitFor(() => {
      expect(deletedIds).toContain('t-1');
    });
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Task deleted' }));
    expect(screen.queryByText('Write launch post')).not.toBeInTheDocument();
    expect(screen.getByText('2 tasks')).toBeInTheDocument();
  });

  it('toasts an error when the initial fetch fails', async () => {
    server.use(
      rest.get('/api/v1/tasks', (req, res, ctx) => {
        return res(ctx.status(500));
      }),
      rest.get('/api/v1/projects', (req, res, ctx) => {
        return res(ctx.status(200), ctx.json({ projects, scope: projectScope }));
      })
    );

    render(<TaskManagementWrapper />);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Error fetching data' }));
    });
    expect(screen.getByRole('alert')).toHaveTextContent('Unable to load tasks and projects');
    expect(screen.getByRole('button', { name: /try again/i })).toBeEnabled();
  });

  it('edits a task via the dialog and PUTs the update', async () => {
    render(<TaskManagementWrapper />);
    await screen.findAllByText('Write launch post');

    fireEvent.click(screen.getAllByText('Write launch post')[0].closest('.cursor-pointer') as HTMLElement);
    await screen.findByRole('dialog');
    expect(screen.getByText('Edit Task')).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('task-title'), { target: { value: 'Rewrite launch post' } });
    fireEvent.click(screen.getByTestId('task-submit'));

    await waitFor(() => {
      expect(updatedIds).toContain('t-1');
    });
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Task updated' }));
    await waitFor(() => {
      expect(screen.getAllByText('Rewrite launch post').length).toBeGreaterThanOrEqual(1);
    });
  });

  it('creates a project via the dialog, POSTs and shows it', async () => {
    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');

    fireEvent.click(screen.getByRole('button', { name: /new project/i }));
    await screen.findByRole('dialog');
    fireEvent.change(screen.getByPlaceholderText('Project name'), { target: { value: 'Q4 Rebrand' } });
    fireEvent.change(screen.getByPlaceholderText('Project description'), {
      target: { value: 'Brand refresh' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));

    await waitFor(() => {
      expect(postedProjectBodies).toHaveLength(1);
    });
    expect((postedProjectBodies[0] as any).name).toBe('Q4 Rebrand');
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Project created' }));
    await waitFor(() => {
      expect(screen.getAllByText('Q4 Rebrand').length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText(/0 tasks • 0% complete/)).toBeInTheDocument();
  });

  it('edits a project via the project card and PUTs the update', async () => {
    render(<TaskManagementWrapper />);
    await screen.findByText('Website Launch');

    fireEvent.click(screen.getByText('Website Launch').closest('.cursor-pointer') as HTMLElement);
    await screen.findByRole('dialog');
    expect(screen.getByText('Edit Project')).toBeInTheDocument();
    expect((screen.getByPlaceholderText('Project name') as HTMLInputElement).value).toBe(
      'Website Launch',
    );

    fireEvent.change(screen.getByPlaceholderText('Project name'), { target: { value: 'Rebrand 2026' } });
    fireEvent.click(screen.getByRole('button', { name: 'Update Project' }));

    await waitFor(() => {
      expect(updatedProjectIds).toContain('p-1');
    });
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Project updated' }));
    await waitFor(() => {
      expect(screen.getAllByText('Rebrand 2026').length).toBeGreaterThanOrEqual(1);
    });
  });

  it('toasts failure when task creation fails', async () => {
    server.use(
      rest.post('/api/v1/tasks', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );
    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');

    fireEvent.click(screen.getByTestId('new-task-btn'));
    await screen.findByRole('dialog');
    fireEvent.change(screen.getByTestId('task-title'), { target: { value: 'Doomed' } });
    fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement, {
      target: { value: '2026-12-01' },
    });
    fireEvent.click(screen.getByTestId('task-submit'));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Failed to create task' }));
    });
  });

  it('toasts failure when task update fails', async () => {
    server.use(
      rest.put('/api/v1/tasks/:id', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );
    render(<TaskManagementWrapper />);
    await screen.findAllByText('Write launch post');

    const todoCol = screen.getByText('TODO (1)').parentElement as HTMLElement;
    const completeBtn = todoCol.querySelector('button svg[class*="check"]')?.closest('button');
    fireEvent.click(completeBtn as HTMLElement);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Failed to update task' }));
    });
  });

  it('toasts failure when task deletion fails', async () => {
    server.use(
      rest.delete('/api/v1/tasks/:id', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );
    render(<TaskManagementWrapper />);
    await screen.findAllByText('Write launch post');

    const upcomingRow = screen
      .getAllByText('Write launch post')
      .map((el) => el.closest('.flex.justify-between'))
      .find((el) => el && el.querySelector('svg.lucide-trash')) as HTMLElement;
    const deleteBtn = upcomingRow.querySelector('button svg.lucide-trash')?.closest('button');
    fireEvent.click(deleteBtn as HTMLElement);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Failed to delete task' }));
    });
  });

  it('toasts failure when project creation fails', async () => {
    server.use(
      rest.post('/api/v1/projects', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );
    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');

    fireEvent.click(screen.getByRole('button', { name: /new project/i }));
    await screen.findByRole('dialog');
    fireEvent.change(screen.getByPlaceholderText('Project name'), { target: { value: 'Doomed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Failed to create project' }));
    });
  });

  it('toasts failure when project update fails', async () => {
    server.use(
      rest.put('/api/v1/projects/:id', (req, res, ctx) => {
        return res(ctx.status(500));
      })
    );
    render(<TaskManagementWrapper />);
    await screen.findByText('Website Launch');

    fireEvent.click(screen.getByText('Website Launch').closest('.cursor-pointer') as HTMLElement);
    await screen.findByRole('dialog');
    fireEvent.change(screen.getByPlaceholderText('Project name'), { target: { value: 'Doomed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Update Project' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Failed to update project' }));
    });
  });

  it('retains a lost save across remount and checks the original without another save', async () => {
    let original: any; let saves=0; let checks=0;
    const saved = () => ({ id:'recovered-project',name:original.name,description:original.description,color:original.color,tasks:[],progress:0 });
    server.use(
      rest.post('/api/v1/projects', (req,res) => { saves++;original=req.body;return res.networkError('controlled response loss'); }),
      rest.post('/api/v1/projects/operations/:operation/reconcile', (req,res,ctx) => {
        checks++;expect((req.body as any).request).toEqual(original);
        return res(ctx.json({...projectProof(original),verification:{status:'already_applied',effect:'committed',audit_id:original.operation_id},project:saved()}));
      })
    );
    const first=render(<TaskManagementWrapper />);await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button',{name:/new project/i}));
    fireEvent.change(await screen.findByPlaceholderText('Project name'),{target:{value:'Retained original'}});
    fireEvent.click(screen.getByRole('button',{name:'Create Project'}));
    await screen.findByRole('button',{name:'Check original project save'});
    await waitFor(()=>expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({title:'Failed to create project'})));
    expect(saves).toBe(1);first.unmount();render(<TaskManagementWrapper />);
    fireEvent.click(await screen.findByRole('button',{name:'Check original project save'}));
    await waitFor(()=>expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({title:'Original project save confirmed'})));
    expect(saves).toBe(1);expect(checks).toBe(1);expect(sessionStorage.length).toBe(0);
    expect(await screen.findByText('Retained original')).toBeInTheDocument();
  });

  it('explicit retry preserves the frozen request after a missing original check', async () => {
    const bodies:any[]=[];let checks=0;
    server.use(
      rest.post('/api/v1/projects',(req,res,ctx)=>{
        bodies.push(req.body);
        if(bodies.length===1)return res.networkError('controlled pre-request loss');
        const body=req.body as any;
        return res(ctx.json({...projectProof(body),project:{id:'retried-original',name:body.name,description:body.description,color:body.color,tasks:[],progress:0}}));
      }),
      rest.post('/api/v1/projects/operations/:operation/reconcile',(_req,res,ctx)=>{checks++;return res(ctx.status(503),ctx.json({status:'effect_unknown',verification:{effect:'unknown'}}));})
    );
    render(<TaskManagementWrapper />);await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button',{name:/new project/i}));
    fireEvent.change(await screen.findByPlaceholderText('Project name'),{target:{value:'Exact original'}});
    fireEvent.click(screen.getByRole('button',{name:'Create Project'}));
    fireEvent.click(await screen.findByRole('button',{name:'Check original project save'}));
    await screen.findByText('The original save is still unconfirmed. No replacement save was started.');
    expect(bodies).toHaveLength(1);expect(checks).toBe(1);
    fireEvent.click(screen.getByRole('button',{name:'Retry original save'}));
    await waitFor(()=>expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({title:'Original project save confirmed'})));
    expect(bodies).toHaveLength(2);expect(bodies[1]).toEqual(bodies[0]);expect(sessionStorage.length).toBe(0);
  });

  it('recovers a lost task save after remount without another submission',async()=>{
    let saved:any=null;let original:any=null;let inspected:any=null;let writes=0;
    server.use(
      rest.get('/api/v1/tasks',(_req,res,ctx)=>res(ctx.json({tasks:saved?[...tasks,saved]:tasks}))),
      rest.post('/api/v1/tasks',(req,res,ctx)=>{
        original=req.body as any;writes++;
        saved={...tasks[0],...original,id:'recovered-task'};
        return res(ctx.status(503),ctx.json({status:'effect_unknown',operation_id:original.operation_id}));
      }),
      rest.post('/api/v1/tasks/operations/:id/reconcile',(req,res,ctx)=>{
        inspected=(req.body as any).request;return res(ctx.json({...projectProof(original),task:saved}));
      }),
    );
    const first=render(<TaskManagementWrapper />);await screen.findByText('Task Management');
    fireEvent.click(screen.getByTestId('new-task-btn'));await screen.findByRole('dialog');
    fireEvent.change(screen.getByTestId('task-title'),{target:{value:'One recovered task'}});
    fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement,{target:{value:'2031-05-06'}});
    fireEvent.click(screen.getByTestId('task-submit'));
    await screen.findByRole('button',{name:'Check original task operation'});expect(writes).toBe(1);
    first.unmount();render(<TaskManagementWrapper />);
    fireEvent.click(await screen.findByRole('button',{name:'Check original task operation'}));
    await waitFor(()=>expect(screen.queryByRole('button',{name:'Check original task operation'})).not.toBeInTheDocument());
    expect(inspected).toEqual(original);expect(writes).toBe(1);expect(screen.getByText('4 tasks')).toBeInTheDocument();
  });

  it('explicitly discards a refused original and permits a fresh action while preserving the peer',async()=>{
    let listed=tasks;let refused:any=null;let cancellationCalls=0;
    server.use(
      rest.get('/api/v1/tasks',(_req,res,ctx)=>res(ctx.json({tasks:listed}))),
      rest.put('/api/v1/tasks/:id',(req,res,ctx)=>{
        refused=req.body as any;listed=tasks.map(task=>task.id==='t-1'?{...task,title:'Peer winner'}:task);
        return res(ctx.status(409),ctx.json({status:'conflict',error_code:'STALE_TARGET',verification:{status:'refuted',effect:'none'}}));
      }),
      rest.post('/api/v1/tasks/operations/:id/cancel',(req,res,ctx)=>{
        cancellationCalls++;const original=(req.body as any).request;
        expect(original).toEqual(refused);
        return res(ctx.json({success:true,status:'cancelled',cancelled:true,original_effect:'none',original_kind:'update',task_id:'t-1',operation_id:original.operation_id,audit_id:original.operation_id,
          verification:{status:'verified',effect:'committed',effect_scope:'request_cancellation',audit_id:original.operation_id}}));
      }),
    );
    render(<TaskManagementWrapper />);await screen.findAllByText('Write launch post');
    fireEvent.click(screen.getAllByText('Write launch post')[0].closest('.cursor-pointer') as HTMLElement);
    await screen.findByRole('dialog');fireEvent.change(screen.getByTestId('task-title'),{target:{value:'Stale edit'}});
    fireEvent.click(screen.getByTestId('task-submit'));
    await waitFor(()=>expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({title:'Failed to update task'})));
    fireEvent.click(screen.getByRole('button',{name:'Cancel',exact:true}));
    fireEvent.click(await screen.findByRole('button',{name:'Discard pending task request'}));
    await screen.findAllByText('Peer winner');expect(cancellationCalls).toBe(1);
    expect(screen.queryByRole('button',{name:'Check original task operation'})).not.toBeInTheDocument();
    expect(mockToast).not.toHaveBeenCalledWith(expect.objectContaining({title:'Task updated'}));
    fireEvent.click(screen.getByTestId('new-task-btn'));await screen.findByRole('dialog');
    fireEvent.change(screen.getByTestId('task-title'),{target:{value:'Fresh chosen task'}});
    fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement,{target:{value:'2031-05-06'}});
    fireEvent.click(screen.getByTestId('task-submit'));
    await waitFor(()=>expect(postedBodies).toHaveLength(1));
    expect(postedBodies[0].operation_id).not.toBe(refused.operation_id);
    await screen.findAllByText('Fresh chosen task');expect(screen.getAllByText('Peer winner').length).toBeGreaterThan(0);
  });

  it('loads and renders change history only after it is expanded', async () => {
    const requests: string[] = [];
    const receipts = [
      changeReceipt({
        audit_id: 'audit-task-create',
        operation_id: 'operation-task-create',
        action: 'task_create',
        recorded_at: '2026-08-05T10:15:00.000Z',
        target_id: 't-1',
        target_type: 'task',
      }),
      changeReceipt({
        audit_id: 'audit-project-update',
        operation_id: 'operation-project-update',
        action: 'project_update',
        recorded_at: '2026-08-04T09:10:00.000Z',
        target_id: 'p-1',
        target_type: 'project',
      }),
      changeReceipt({
        audit_id: 'audit-task-delete',
        operation_id: 'operation-task-delete',
        action: 'task_delete',
        recorded_at: '2026-08-03T08:05:00.000Z',
        target_id: 'missing-task',
        target_type: 'task',
      }),
    ];
    server.use(
      rest.get('*/api/audit/task-project-receipts', (req, res, ctx) => {
        requests.push(req.url.search);
        return res(ctx.json({ items: receipts, has_more: false }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    expect(requests).toEqual([]);

    const toggle = screen.getByRole('button', { name: 'Change history' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('list', { name: 'Change history entries' })).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(await screen.findByText('Loading change history...')).toBeInTheDocument();

    const list = await screen.findByRole('list', { name: 'Change history entries' });
    expect(requests).toEqual(['?limit=20&offset=0']);
    expect(screen.getByText(/current names, not names captured at save time/)).toBeInTheDocument();
    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(3);

    expect(within(rows[0]).getByText('Task created')).toBeInTheDocument();
    expect(within(rows[0]).queryByText('task_create')).not.toBeInTheDocument();
    expect(within(rows[0]).getByText('Write launch post')).toBeInTheDocument();
    expect(within(rows[0]).getByText('(current name)')).toBeInTheDocument();
    expect(within(rows[0]).getByText('t-1')).toHaveClass('break-all');
    expect(within(rows[0]).getByText('audit-task-create')).toHaveClass('break-all');
    expect(within(rows[0]).getByText('operation-task-create')).toBeInTheDocument();
    const firstTime = rows[0].querySelector('time');
    expect(firstTime).toHaveAttribute('dateTime', '2026-08-05T10:15:00.000Z');
    expect(firstTime?.textContent).not.toBe('');

    expect(within(rows[1]).getByText('Project updated')).toBeInTheDocument();
    expect(within(rows[1]).queryByText('project_update')).not.toBeInTheDocument();
    expect(within(rows[1]).getByText('Website Launch')).toBeInTheDocument();
    expect(within(rows[1]).getByText('(current name)')).toBeInTheDocument();
    expect(within(rows[1]).getByText('p-1')).toHaveClass('break-all');
    expect(within(rows[1]).getByText('audit-project-update')).toHaveClass('break-all');

    expect(within(rows[2]).getByText('Task deleted')).toBeInTheDocument();
    expect(within(rows[2]).queryByText('task_delete')).not.toBeInTheDocument();
    expect(within(rows[2]).getByText('missing-task')).toHaveClass('break-all');
    expect(within(rows[2]).getByText('audit-task-delete')).toHaveClass('break-all');

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.queryByRole('button', { name: 'Load older' })).not.toBeInTheDocument();
    expect(screen.queryByText('No change history recorded yet.')).not.toBeInTheDocument();
  });

  it('refreshes change history from page zero to show newly saved receipts', async () => {
    const requests: string[] = [];
    const initialReceipt = changeReceipt({
      audit_id: 'audit-initial',
      operation_id: 'op-initial',
      action: 'task_update',
      target_id: 't-1',
    });
    const freshReceipt = changeReceipt({
      audit_id: 'audit-fresh',
      operation_id: 'op-fresh',
      action: 'task_create',
      target_id: 't-2',
    });
    let receipts = [initialReceipt];
    server.use(
      rest.get('*/api/audit/task-project-receipts', (req, res, ctx) => {
        requests.push(req.url.search);
        return res(ctx.json({ items: receipts, has_more: false }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button', { name: 'Change history' }));

    const initialList = await screen.findByRole('list', { name: 'Change history entries' });
    expect(within(initialList).getByText('audit-initial')).toBeInTheDocument();
    expect(requests).toEqual(['?limit=20&offset=0']);

    receipts = [freshReceipt, initialReceipt];
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    await waitFor(() => {
      expect(
        within(screen.getByRole('list', { name: 'Change history entries' })).getByText('audit-fresh')
      ).toBeInTheDocument();
    });
    expect(requests).toEqual(['?limit=20&offset=0', '?limit=20&offset=0']);
    const refreshedRows = within(screen.getByRole('list', { name: 'Change history entries' })).getAllByRole('listitem');
    expect(refreshedRows).toHaveLength(2);
    expect(within(refreshedRows[0]).getByText('audit-fresh')).toBeInTheDocument();
    expect(within(refreshedRows[0]).getByText('Task created')).toBeInTheDocument();
    expect(within(refreshedRows[1]).getByText('audit-initial')).toBeInTheDocument();
  });

  it('loads older change history pages and appends them in order', async () => {
    const requests: string[] = [];
    const firstPage = [
      changeReceipt({ audit_id: 'audit-21', operation_id: 'op-21', target_id: 't-2' }),
    ];
    const olderPage = [
      changeReceipt({
        audit_id: 'audit-1',
        operation_id: 'op-1',
        action: 'project_create',
        target_id: 'p-1',
        target_type: 'project',
      }),
    ];
    server.use(
      rest.get('*/api/audit/task-project-receipts', (req, res, ctx) => {
        requests.push(req.url.search);
        const offset = req.url.searchParams.get('offset');
        return res(ctx.json({
          items: offset === '0' ? firstPage : olderPage,
          has_more: offset === '0',
        }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button', { name: 'Change history' }));

    const firstList = await screen.findByRole('list', { name: 'Change history entries' });
    expect(within(firstList).getByText('audit-21')).toBeInTheDocument();
    expect(within(firstList).queryByText('audit-1')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Load older' }));
    await waitFor(() => {
      expect(within(screen.getByRole('list', { name: 'Change history entries' })).getByText('audit-1')).toBeInTheDocument();
    });

    expect(requests).toEqual(['?limit=20&offset=0', '?limit=20&offset=20']);
    const rows = within(screen.getByRole('list', { name: 'Change history entries' })).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText('audit-21')).toBeInTheDocument();
    expect(within(rows[1]).getByText('audit-1')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Website Launch')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load older' })).not.toBeInTheDocument();
  });

  it('keeps loaded history when an older page fails and retries that page', async () => {
    const offsets: string[] = [];
    let olderAttempts = 0;
    server.use(
      rest.get('*/api/audit/task-project-receipts', (req, res, ctx) => {
        const offset = req.url.searchParams.get('offset') || '0';
        offsets.push(offset);
        if (offset === '0') {
          return res(ctx.json({
            items: [changeReceipt({ audit_id: 'audit-first', operation_id: 'op-first' })],
            has_more: true,
          }));
        }
        olderAttempts += 1;
        if (olderAttempts === 1) return res(ctx.status(500));
        return res(ctx.json({
          items: [changeReceipt({ audit_id: 'audit-older', operation_id: 'op-older', target_id: 't-2' })],
          has_more: false,
        }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button', { name: 'Change history' }));
    expect(await screen.findByText('audit-first')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Load older' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Unable to load older changes.');
    expect(screen.getByText('audit-first')).toBeInTheDocument();
    expect(screen.queryByText('audit-older')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load older' })).not.toBeInTheDocument();

    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('audit-older')).toBeInTheDocument();
    expect(screen.getByText('audit-first')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(offsets).toEqual(['0', '20', '20']);
  });

  it('shows an honest empty state when change history has no receipts', async () => {
    let requests = 0;
    server.use(
      rest.get('*/api/audit/task-project-receipts', (_req, res, ctx) => {
        requests += 1;
        return res(ctx.json({ items: [], has_more: false }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button', { name: 'Change history' }));

    expect(await screen.findByText('No change history recorded yet.')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Change history entries' })).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load older' })).not.toBeInTheDocument();
    expect(requests).toBe(1);
  });

  it('shows change history errors honestly and retries without duplicating entries', async () => {
    let requests = 0;
    server.use(
      rest.get('*/api/audit/task-project-receipts', (_req, res, ctx) => {
        requests += 1;
        if (requests === 1) return res(ctx.status(500), ctx.json({ detail: 'audit unavailable' }));
        return res(ctx.json({
          items: [changeReceipt({ audit_id: 'audit-retry', operation_id: 'op-retry' })],
          has_more: false,
        }));
      })
    );

    render(<TaskManagementWrapper />);
    await screen.findByText('Task Management');
    fireEvent.click(screen.getByRole('button', { name: 'Change history' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Unable to load change history.');
    expect(screen.queryByText('No change history recorded yet.')).not.toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Change history entries' })).not.toBeInTheDocument();

    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    const list = await screen.findByRole('list', { name: 'Change history entries' });
    expect(within(list).getByText('audit-retry')).toBeInTheDocument();
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(requests).toBe(2);
  });

});
