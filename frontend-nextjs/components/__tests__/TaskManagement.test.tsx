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
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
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

});
