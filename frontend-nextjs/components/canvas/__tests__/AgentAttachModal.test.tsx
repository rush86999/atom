/**
 * AgentAttachModal tests — canvas journey step 2 (attach a hire).
 *
 * Covers: agent list render, attach success (onAttached + dialog closes),
 * attach failure surfacing, guided create-and-attach, the HITL
 * pending-approval path (nothing to attach yet), and list-load errors.
 */

import React from "react";
import { useSession } from "next-auth/react";
import { apiClient } from "@/lib/api";
import { CanvasAttachmentError, readCanvasAttachmentIntent, beginCanvasAttachment } from "@/lib/canvas-attachment-intent";
jest.mock("next-auth/react", () => ({ useSession: jest.fn() }));
jest.mock("@/lib/api", () => ({ apiClient: { fetch: jest.fn() } }));
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";

import { AgentAttachModal } from "@/components/canvas/AgentAttachModal";
import {
  attachCanvasAgent,
  listAttachableAgents,
} from "@/lib/canvas-api";
import {
  createGuidedAgent,
  newCreationOperationId,
} from "@/lib/agent-onboarding-api";

jest.mock("@/lib/canvas-api", () => ({
  __esModule: true,
  listAttachableAgents: jest.fn(),
  attachCanvasAgent: jest.fn(),
}));

jest.mock("@/lib/agent-onboarding-api", () => ({
  __esModule: true,
  createGuidedAgent: jest.fn(),
  newCreationOperationId: jest.fn(() => "ui-intent-1"),
}));

const mockedList = listAttachableAgents as jest.Mock;
const mockedAttach = attachCanvasAgent as jest.Mock;
const mockedCreate = createGuidedAgent as jest.Mock;
const mockedNewOperationId = newCreationOperationId as jest.Mock;

function confirmed(intent: any) { return {success:true,requested_role:intent.role,actor_id:intent.actorId,canvas_id:intent.canvasId,agent_id:intent.agentId,
  operation_id:intent.operationId,audit_id:intent.operationId,join_status:'joined',agents:[{agent_id:intent.agentId,name:'Actual hire',canvas_id:intent.canvasId}],
  verification:{status:'verified',effect:'committed',audit_id:intent.operationId}}; }
const AGENTS = [
  { id: "a-1", name: "Alex", category: "finance", status: "student" },
  { id: "a-2", name: "Grace", category: "operations", status: "intern" },
];

function renderModal(overrides: Partial<Parameters<typeof AgentAttachModal>[0]> = {}) {
  const onAttached = jest.fn();
  const onOpenChange = jest.fn();
  const view=render(
    <AgentAttachModal
      canvasId="c-1"
      open
      onOpenChange={onOpenChange}
      onAttached={onAttached}
      {...overrides}
    />,
  );
  return { onAttached, onOpenChange, ...view };
}

describe("AgentAttachModal", () => {
  beforeEach(() => {
    jest.resetAllMocks(); sessionStorage.clear();
    (useSession as jest.Mock).mockReturnValue({data:{user:{id:'viewer'},accessToken:'unit-session'},status:'authenticated'});
    mockedAttach.mockImplementation(async (_c,_a,_r,intent)=>confirmed(intent));
    mockedNewOperationId.mockReturnValue("ui-intent-1");
    mockedList.mockResolvedValue(AGENTS);
  });

  it("lists the user's agents with category and tier", async () => {
    renderModal();
    expect(await screen.findByText("Alex")).toBeInTheDocument();
    expect(screen.getByText(/finance · student/)).toBeInTheDocument();
    expect(screen.getByText("Grace")).toBeInTheDocument();
  });

  it("attaches on click and reports the hire", async () => {
    const { onAttached, onOpenChange } = renderModal();

    fireEvent.click(await screen.findByText("Alex"));
    await waitFor(() => expect(mockedAttach).toHaveBeenCalledWith("c-1", "a-1", "collaborator", expect.objectContaining({actorId:'viewer',agentId:'a-1'}), 'unit-session'));
    await waitFor(() => expect(onAttached).toHaveBeenCalled());
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });

  it("surfaces attach failures", async () => {
    mockedAttach.mockRejectedValue({
      response: { data: { error: { message: "Canvas not found" } } },
    });
    renderModal();

    fireEvent.click(await screen.findByText("Alex"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/original attachment is unverified/i);
    expect(screen.queryByRole("dialog")).toBeVisible(); // dialog stays open
  });

  it("creates an agent inline and attaches it", async () => {
    mockedCreate.mockResolvedValue({
      agent_id: "a-new", name: "New Hire", category: "sales", maturity: "student",
      created_by: "employee",
      operation_id: "agent:create:intent-1",
      audit_id: "agent:create:intent-1",
      verification: { status: "verified", effect: "committed" },
    });
    renderModal();

    fireEvent.click(await screen.findByRole("button", { name: /create a new agent/i }));
    fireEvent.change(await screen.findByLabelText(/what should this agent do/i), {
      target: { value: "Track overdue invoices" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create & attach/i }));

    await waitFor(() => expect(mockedCreate).toHaveBeenCalledWith(
      "Track overdue invoices", undefined, { operationId: expect.any(String) }
    ));
    await waitFor(() => expect(mockedAttach).toHaveBeenCalledWith("c-1", "a-new", "collaborator", expect.objectContaining({actorId:'viewer',agentId:'a-new'}), 'unit-session'));
  });

  it("explains HITL pending-approval creations cannot attach yet", async () => {
    mockedCreate.mockResolvedValue({
      status: "pending_approval", hitl_action_id: "h-1", reason: "needs review",
    });
    renderModal();

    fireEvent.click(await screen.findByRole("button", { name: /create a new agent/i }));
    fireEvent.change(await screen.findByLabelText(/what should this agent do/i), {
      target: { value: "Track overdue invoices" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create & attach/i }));

    expect(
      await screen.findByText(/needs approval before it can be attached/i),
    ).toBeInTheDocument();
    expect(mockedAttach).not.toHaveBeenCalled();
  });

  it("does not attach when creation is unverified", async () => {
    mockedCreate.mockRejectedValue({
      code: "UNVERIFIED_CREATE",
      message: "not verified",
    });
    renderModal();

    fireEvent.click(await screen.findByRole("button", { name: /create a new agent/i }));
    fireEvent.change(await screen.findByLabelText(/what should this agent do/i), {
      target: { value: "Track overdue invoices" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create & attach/i }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/could not be verified/i),
    );
    expect(mockedAttach).not.toHaveBeenCalled();
  });

  it("rejects too-short goals without calling the API", async () => {
    renderModal();
    fireEvent.click(await screen.findByRole("button", { name: /create a new agent/i }));
    fireEvent.change(await screen.findByLabelText(/what should this agent do/i), {
      target: { value: "hi" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create & attach/i }));
    expect(await screen.findByText(/few more words/i)).toBeInTheDocument();
    expect(mockedCreate).not.toHaveBeenCalled();
  });

  it("shows a friendly message when the user has no agents", async () => {
    mockedList.mockResolvedValue([]);
    renderModal();
    expect(await screen.findByText(/no agents yet/i)).toBeInTheDocument();
  });

  it("does not close or succeed on a receiptless attachment reply", async()=>{
    mockedAttach.mockResolvedValue({success:true,agents:[{agent_id:'a-1',canvas_id:'c-1',name:'Alex'}]});
    const view=renderModal();fireEvent.click(await screen.findByText('Alex'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/not confirmed/i);
    expect(view.onAttached).not.toHaveBeenCalled();expect(view.onOpenChange).not.toHaveBeenCalled();
    expect(readCanvasAttachmentIntent('viewer','c-1')).not.toBeNull();
    expect(screen.getByTestId('attach-agent-option-a-2')).toBeDisabled();
  });

  it("lost reply survives remount and recovers with GET without another POST", async()=>{
    const actual=jest.requireActual('@/lib/canvas-api');mockedAttach.mockImplementation(actual.attachCanvasAgent);
    const fetchMock=apiClient.fetch as jest.Mock;fetchMock.mockRejectedValueOnce(new Error('lost'));
    const first=renderModal();fireEvent.click(await screen.findByText('Alex'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/confirmation was lost/i);
    const intent=readCanvasAttachmentIntent('viewer','c-1')!;first.unmount();
    fetchMock.mockResolvedValue({ok:true,json:async()=>confirmed(intent)});
    const second=renderModal();fireEvent.click(await screen.findByRole('button',{name:/check original attachment/i}));
    await waitFor(()=>expect(second.onAttached).toHaveBeenCalledTimes(1));
    expect(mockedAttach).toHaveBeenCalledTimes(1);expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');expect(fetchMock.mock.calls[1][1].method).toBe('GET');
    expect(readCanvasAttachmentIntent('viewer','c-1')).toBeNull();
  });

  it("retains original before dispatch and blocks competing clicks", async()=>{
    let complete:(value:any)=>void=()=>{};
    mockedAttach.mockImplementation((_c,_a,_r,intent)=>{
      expect(readCanvasAttachmentIntent('viewer','c-1')).toEqual(intent);
      return new Promise(resolve=>{complete=resolve;});
    });
    const view=renderModal();fireEvent.click(await screen.findByText('Alex'));
    fireEvent.click(screen.getByTestId('attach-agent-option-a-2'));
    expect(mockedAttach).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button',{name:/create a new agent/i})).toBeDisabled();
    await act(async()=>complete(confirmed(mockedAttach.mock.calls[0][3])));
    expect(view.onAttached).toHaveBeenCalledTimes(1);
  });

  it.each(['actor','canvas'])("ignores stale attachment reply after %s changes",async(kind)=>{
    let complete:(value:any)=>void=()=>{};mockedAttach.mockImplementation(()=>new Promise(resolve=>{complete=resolve;}));
    const view=renderModal();fireEvent.click(await screen.findByText('Alex'));
    const original=mockedAttach.mock.calls[0][3];
    if(kind==='actor')(useSession as jest.Mock).mockReturnValue({data:{user:{id:'another-viewer'}},status:'authenticated'});
    view.rerender(<AgentAttachModal canvasId={kind==='canvas'?'c-2':'c-1'} open onAttached={view.onAttached} onOpenChange={view.onOpenChange}/>);
    await act(async()=>complete(confirmed(original)));
    expect(view.onAttached).not.toHaveBeenCalled();expect(view.onOpenChange).not.toHaveBeenCalled();
    expect(readCanvasAttachmentIntent('viewer','c-1')).toEqual(original);
  });

  it("a proven no-effect refusal can end its original intent",async()=>{
    mockedAttach.mockRejectedValue(new CanvasAttachmentError('Access changed; nothing applied','none'));
    renderModal();fireEvent.click(await screen.findByText('Alex'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/nothing applied/i);
    await waitFor(()=>expect(screen.getByTestId('attach-agent-option-a-1')).toBeEnabled());
    expect(readCanvasAttachmentIntent('viewer','c-1')).toBeNull();
  });

  it("corrupt retained status blocks all new attachment and creation",async()=>{
    sessionStorage.setItem('atom.canvas.attachment.viewer.c-1','not-json');renderModal();
    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot be inspected/i);
    expect(screen.getByRole('button',{name:/create a new agent/i})).toBeDisabled();
    expect(mockedAttach).not.toHaveBeenCalled();expect(mockedCreate).not.toHaveBeenCalled();
  });

  it("storage failure prevents the attachment request",async()=>{
    const spy=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('unavailable');});
    renderModal();fireEvent.click(await screen.findByText('Alex'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not start/i);
    expect(mockedAttach).not.toHaveBeenCalled();spy.mockRestore();
  });

  it("stale guided creation cannot attach under a later viewer",async()=>{
    let complete:(value:any)=>void=()=>{};mockedCreate.mockImplementation(()=>new Promise(resolve=>{complete=resolve;}));
    const view=renderModal();fireEvent.click(await screen.findByRole('button',{name:/create a new agent/i}));
    fireEvent.change(await screen.findByLabelText(/what should this agent do/i),{target:{value:'Track overdue invoices'}});
    fireEvent.click(screen.getByRole('button',{name:/create & attach/i}));
    (useSession as jest.Mock).mockReturnValue({data:{user:{id:'another-viewer'}},status:'authenticated'});
    view.rerender(<AgentAttachModal canvasId='c-1' open onAttached={view.onAttached} onOpenChange={view.onOpenChange}/>);
    await act(async()=>complete({agent_id:'a-new'}));expect(mockedAttach).not.toHaveBeenCalled();
  });

});

it('discovers a retained original while closed and keeps a manual recovery entry', async()=>{
  jest.clearAllMocks(); sessionStorage.clear();
  (useSession as jest.Mock).mockReturnValue({data:{user:{id:'viewer'}},status:'authenticated'});
  mockedList.mockResolvedValue(AGENTS);
  const original=beginCanvasAttachment('viewer','c-1','a-1');
  const onOpenChange=jest.fn();
  const view=render(<AgentAttachModal canvasId='c-1' open={false} onOpenChange={onOpenChange}/>);
  await waitFor(()=>expect(onOpenChange).toHaveBeenCalledWith(true));
  const review=screen.getByRole('button',{name:'Review pending attachment'});
  fireEvent.click(review);expect(onOpenChange).toHaveBeenCalledTimes(2);
  expect(readCanvasAttachmentIntent('viewer','c-1')).toEqual(original);
  expect(mockedAttach).not.toHaveBeenCalled();
  (useSession as jest.Mock).mockReturnValue({data:{user:{id:'another-viewer'}},status:'authenticated'});
  view.rerender(<AgentAttachModal canvasId='c-1' open={false} onOpenChange={onOpenChange}/>);
  await waitFor(()=>expect(screen.queryByRole('button',{name:'Review pending attachment'})).not.toBeInTheDocument());
  expect(readCanvasAttachmentIntent('viewer','c-1')).toEqual(original);
});
