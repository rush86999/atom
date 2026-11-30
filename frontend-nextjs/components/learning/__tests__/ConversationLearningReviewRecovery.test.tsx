import React from "react";
import {act,fireEvent,render,screen,waitFor} from "@testing-library/react";
import "@testing-library/jest-dom";
jest.mock("@/lib/conversation-learning-api", () => ({
  __esModule: true,
  listLearningCandidates: jest.fn(),
  listLearningEmployees: jest.fn(),
  getLearningCandidate: jest.fn(),
  getLearningProposalIntent: jest.fn(),
  getLearningCandidateHistory: jest.fn(),
  createLearningCandidate: jest.fn(),
  reviseLearningCandidate: jest.fn(),
  resolveLearningDependency: jest.fn(),
  confirmLearningCandidate: jest.fn(),
  promoteLearningCandidate: jest.fn(),
  applyLearningCandidate: jest.fn(),
  rejectLearningCandidate: jest.fn(),
}));

import * as api from "@/lib/conversation-learning-api";
import {ConversationLearningReview} from "../ConversationLearningReview";
function payload(overrides: Record<string, any> = {}) {
  const review = {
    candidate_id: "lc-1",
    status: "needs_clarification",
    revision: 1,
    digest: "digest-1",
    review_ready: false,
    proposed_lesson: "Use the approved rates workbook for pricing.",
    where_it_applies: { applies_to: ["pricing"], context: {} },
    referenced_data_and_versions: [{
      reference: "the attached workbook",
      relation: "attachment",
      status: "ambiguous",
      basis: "multiple_attachments",
      resource_id: null,
      file_name: null,
      sheet: null,
      source_version: null,
      candidates: [{
        resource_id: "ds-1",
        dataset_name: "rates",
        original_file_name: "rates.xlsx",
        sheet: "Rates",
        source_version: "v1",
        status: "active",
      }],
    }],
    method_and_assumptions: {
      method_status: "explicit",
      method: {
        intended_outcome: "Price the order",
        operation: "multiply_sum",
        inputs: [
          { concept: "quantity", column: "Qty", unit: "units" },
          { concept: "unit_price", column: "Price", unit: "USD" },
        ],
        transformation: "quantity * unit_price",
        assumptions: ["Prices exclude tax"],
        exceptions: [],
      },
    },
    exceptions: [{ field: "Region", equals: "north" }],
    unresolved_questions: [{
      dependency_id: "dep-1",
      kind: "attachment",
      status: "ambiguous",
      question: "Which resource did 'the attached workbook' mean?",
      resource_id: null,
    }],
    supporting_messages: [{
      message_id: "m1",
      is_authority: true,
    }],
    authority: {
      message_id: "m1",
      excerpt: "Use the attached workbook",
    },
    confirmed_by: null,
    confirmed_revision: null,
    rejected_by: null,
    rejected_reason: "",
    invalidated_reason: "",
    promoted_entry_id: null,
    ...overrides,
  };
  return {
    candidate: { agent_id: "agent-1", created_by: "user-1", candidate_id: "lc-1", revision: review.revision, thread_id: "thread-1", source_kind: "email" },
    review,
    review_ready: review.review_ready,
    blocking: [],
  };
}

const ready=()=>payload({status:"review_ready",review_ready:true,unresolved_questions:[],referenced_data_and_versions:[{reference:"the attached workbook",relation:"attachment",status:"resolved",basis:"unique_attachment",resource_id:"ds-1",file_name:"rates.xlsx",sheet:"Rates",source_version:"v1",candidates:[]}]});
const confirmed=()=>payload({...ready().review,status:"confirmed",review_ready:true,unresolved_questions:[],confirmed_by:"owner",confirmed_revision:1});
const unknown={response:{status:503,data:{detail:{error:"LEARNING_WRITE_UNCONFIRMED",candidate_id:"lc-1",revision:1,do_not_repeat:true,verification:{effect:"unknown"}}}}};
beforeEach(()=>{
 window.sessionStorage.clear();
 (api.listLearningEmployees as jest.Mock).mockResolvedValue([]);
 (api.listLearningCandidates as jest.Mock).mockResolvedValue([ready()]);
 (api.getLearningCandidate as jest.Mock).mockResolvedValue(ready());
});
function mount(){render(<ConversationLearningReview threadId="thread-1" candidateId="lc-1" reviewer="owner"/>);}
test("unknown confirmation blocks another decision with honest copy",async()=>{
 (api.confirmLearningCandidate as jest.Mock).mockRejectedValue(unknown);
 mount();fireEvent.click(await screen.findByTestId("learning-confirm"));
 await screen.findByTestId("learning-error");
 expect(screen.getByTestId("learning-error")).toHaveTextContent(/confirmation.*unavailable/i);
 expect(screen.getByTestId("learning-reject")).toBeDisabled();
 expect(screen.getByTestId("learning-revise")).toBeDisabled();
});
test("checking the original decision reads its exact candidate without another POST",async()=>{
 (api.confirmLearningCandidate as jest.Mock).mockRejectedValue(unknown);
 mount();fireEvent.click(await screen.findByTestId("learning-confirm"));
 await screen.findByTestId("learning-error");
 (api.getLearningCandidate as jest.Mock).mockResolvedValue(confirmed());
 fireEvent.click(await screen.findByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(screen.getByTestId("learning-promote")).not.toBeDisabled());
 expect(api.getLearningCandidate).toHaveBeenLastCalledWith("thread-1","lc-1","email");
 expect(api.confirmLearningCandidate).toHaveBeenCalledTimes(1);
});
test("same-turn duplicate clicks cannot dispatch twice",async()=>{
 let finish!:(value:any)=>void;
 (api.confirmLearningCandidate as jest.Mock).mockReturnValue(new Promise(resolve=>{finish=resolve;}));
 mount();const button=await screen.findByTestId("learning-confirm");
 act(()=>{fireEvent.click(button);fireEvent.click(button);});
 const count=(api.confirmLearningCandidate as jest.Mock).mock.calls.length;
 await act(async()=>{finish(confirmed());});
 expect(count).toBe(1);
});

test("failed readback keeps the original write blocked",async()=>{
 (api.confirmLearningCandidate as jest.Mock).mockRejectedValue(unknown);
 mount();fireEvent.click(await screen.findByTestId("learning-confirm"));
 await screen.findByTestId("learning-error");
 (api.getLearningCandidate as jest.Mock).mockRejectedValue({response:{status:503}});
 fireEvent.click(screen.getByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(screen.getByTestId("learning-error")).toHaveTextContent("still unavailable"));
 expect(screen.getByTestId("learning-reject")).toBeDisabled();
 expect(api.confirmLearningCandidate).toHaveBeenCalledTimes(1);
});
test("a different candidate response cannot certify the original change",async()=>{
 (api.confirmLearningCandidate as jest.Mock).mockRejectedValue(unknown);
 mount();fireEvent.click(await screen.findByTestId("learning-confirm"));
 await screen.findByTestId("learning-error");
 (api.getLearningCandidate as jest.Mock).mockResolvedValue(payload({...confirmed().review,candidate_id:"foreign-candidate"}));
 fireEvent.click(screen.getByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(screen.getByTestId("learning-error")).toHaveTextContent("still unavailable"));
 expect(screen.getByTestId("learning-reject")).toBeDisabled();
});
test("a late old-conversation write cannot populate the new view",async()=>{
 let finish!:(value:any)=>void;
 (api.confirmLearningCandidate as jest.Mock).mockReturnValue(new Promise(resolve=>{finish=resolve;}));
 const view=render(<ConversationLearningReview threadId="thread-1" candidateId="lc-1"/>);
 fireEvent.click(await screen.findByTestId("learning-confirm"));
 const other=payload({...ready().review,candidate_id:"lc-2",proposed_lesson:"Different conversation lesson"});
 other.candidate={...other.candidate,candidate_id:"lc-2",thread_id:"thread-2"};
 (api.getLearningCandidate as jest.Mock).mockResolvedValue(other);
 view.rerender(<ConversationLearningReview threadId="thread-2" candidateId="lc-2"/>);
 expect(await screen.findByTestId("learning-proposed-lesson")).toHaveTextContent("Different conversation lesson");
 await act(async()=>{finish(confirmed());});
 expect(screen.getByTestId("learning-proposed-lesson")).toHaveTextContent("Different conversation lesson");
 expect(screen.queryByText("Review confirmed.",{exact:false})).not.toBeInTheDocument();
});


async function loseProposal() {
 (api.listLearningCandidates as jest.Mock).mockResolvedValue([]);
 (api.listLearningEmployees as jest.Mock).mockResolvedValue([{id:"agent-1",name:"Learning Agent"}]);
 (api.createLearningCandidate as jest.Mock).mockRejectedValue(new Error("Network unavailable"));
 const view=render(<ConversationLearningReview threadId="thread-1" {...({viewerId:"user-1"} as any)}/>);
 fireEvent.change(await screen.findByTestId("learning-employee-select"),{target:{value:"agent-1"}});
 fireEvent.change(screen.getByTestId("learning-lesson-input"),{target:{value:"Use reviewed source"}});
 fireEvent.change(screen.getByTestId("learning-column-1"),{target:{value:"Price"}});
 fireEvent.click(screen.getByTestId("learning-draft-button"));
 await screen.findByTestId("learning-error");
 return view;
}
test("proposal dispatch carries one opaque intent before response loss",async()=>{
 await loseProposal();
 const body=(api.createLearningCandidate as jest.Mock).mock.calls[0][0];
 expect(body.operation_id).toMatch(/^[A-Za-z0-9_-]{1,128}$/);
 expect(api.createLearningCandidate).toHaveBeenCalledTimes(1);
});
test("response-less proposal reload recovers by original intent GET without POST",async()=>{
 const view=await loseProposal();view.unmount();
 (api.getLearningProposalIntent as jest.Mock).mockResolvedValue(ready());
 render(<ConversationLearningReview threadId="thread-1" {...({viewerId:"user-1"} as any)}/>);
 fireEvent.click(await screen.findByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(api.getLearningProposalIntent).toHaveBeenCalledTimes(1));
 expect(api.createLearningCandidate).toHaveBeenCalledTimes(1);
});


test("pending proposal stores only the scoped opaque locator",async()=>{
 await loseProposal();
 const value=JSON.parse(sessionStorage.getItem("atom.learning.proposal.pending.v1")!);
 expect(Object.keys(value).sort()).toEqual(["agentId","operationId","scope"]);
 expect(JSON.stringify(value)).not.toContain("Use reviewed source");
});
test("an account change cannot restore the former user's proposal",async()=>{
 const view=await loseProposal();view.unmount();
 render(<ConversationLearningReview threadId="thread-1" viewerId="user-2"/>);
 await waitFor(()=>expect(sessionStorage.getItem("atom.learning.proposal.pending.v1")).toBeNull());
 expect(screen.queryByRole("button",{name:"Check original change"})).not.toBeInTheDocument();
 expect(api.getLearningProposalIntent).not.toHaveBeenCalled();
});
test("failed proposal lookup after reload keeps creation blocked",async()=>{
 const view=await loseProposal();view.unmount();
 (api.getLearningProposalIntent as jest.Mock).mockRejectedValue({response:{status:404}});
 render(<ConversationLearningReview threadId="thread-1" viewerId="user-1"/>);
 fireEvent.click(await screen.findByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(screen.getByTestId("learning-error")).toHaveTextContent("still unavailable"));
 expect(screen.getByTestId("learning-draft-button")).toBeDisabled();
 expect(api.createLearningCandidate).toHaveBeenCalledTimes(1);
});
test("a foreign employee result cannot certify a pending proposal",async()=>{
 await loseProposal();
 const foreign=ready();foreign.candidate={...foreign.candidate,agent_id:"agent-foreign"};
 (api.getLearningProposalIntent as jest.Mock).mockResolvedValue(foreign);
 fireEvent.click(screen.getByRole("button",{name:"Check original change"}));
 await waitFor(()=>expect(screen.getByTestId("learning-error")).toHaveTextContent("still unavailable"));
 expect(screen.getByTestId("learning-draft-button")).toBeDisabled();
});
test("unavailable locator storage refuses creation before dispatch",async()=>{
 const storage=jest.spyOn(Storage.prototype,"setItem").mockImplementation(()=>{throw new Error("Storage unavailable");});
 try {await loseProposal();expect(api.createLearningCandidate).not.toHaveBeenCalled();}
 finally {storage.mockRestore();}
});
