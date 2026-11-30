/** Learning source selection: email and native chat are explicitly typed. */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import LearningPage from "@/pages/learning";
import * as learningApi from "@/lib/conversation-learning-api";

let mockSession: any = {data: {user: {id: "user-1"}}, status: "authenticated"};
let mockCurrentUser: any = {userId: null, loading: false};
jest.mock("next-auth/react", () => ({ useSession: () => mockSession }));
jest.mock("@/lib/user-role", () => ({ useUserRole: () => mockCurrentUser }));
const mockReplace = jest.fn();
jest.mock("next/router", () => ({
  useRouter: () => ({
    query: {},
    replace: mockReplace,
    pathname: "/learning",
  }),
}));

jest.mock("@/components/learning/ConversationLearningReview", () => {
  const React = require("react");
  return {
    ConversationLearningReview: (props: any) => React.createElement(
      "div",
      {
        "data-testid": "review",
        "data-thread": props.threadId,
        "data-source": props.sourceKind,
        "data-viewer": props.viewerId,
      },
    ),
  };
});

describe("LearningPage source selection", () => {
  beforeEach(() => {
    mockReplace.mockClear();
    mockSession = {data: {user: {id: "user-1"}}, status: "authenticated"};
    mockCurrentUser = {userId: null, loading: false};
    jest.spyOn(learningApi, "listLearningThreads").mockResolvedValue([
      { thread_id: "email-1", source_kind: "email", subject: "Email thread",
        message_count: 2, last_at: "2026-01-01T00:00:00Z" },
      { thread_id: "chat-1", source_kind: "native_chat", subject: "Chat thread",
        message_count: 3, last_at: "2026-01-02T00:00:00Z" },
    ]);
  });

  test("labels email and chat, requires explicit selection, and passes typed source", async () => {
    render(<LearningPage />);
    const select = await screen.findByTestId("learning-thread-select");
    expect(screen.getByText(/Email · Email thread/)).toBeInTheDocument();
    expect(screen.getByText(/Chat · Chat thread/)).toBeInTheDocument();
    expect(screen.queryByTestId("review")).not.toBeInTheDocument();

    fireEvent.change(select, {
      target: { value: JSON.stringify(["native_chat", "chat-1"]) },
    });
    await waitFor(() => {
      expect(screen.getByTestId("review")).toHaveAttribute(
        "data-source", "native_chat");
    });
    expect(screen.getByTestId("review")).toHaveAttribute("data-thread", "chat-1");
    expect(mockReplace).toHaveBeenCalledWith(
      { pathname: "/learning", query: { thread: "chat-1", source_kind: "native_chat" } },
      undefined,
      { shallow: true },
    );

    fireEvent.change(select, {
      target: { value: JSON.stringify(["email", "email-1"]) },
    });
    await waitFor(() => {
      expect(screen.getByTestId("review")).toHaveAttribute("data-source", "email");
    });

    fireEvent.change(select, { target: { value: "" } });
    await waitFor(() => {
      expect(screen.queryByTestId("review")).not.toBeInTheDocument();
    });
  });
});


test("legacy bearer identity from the canonical current-user hook can open Learning",async()=>{
 mockSession={data:null,status:"unauthenticated"};
 mockCurrentUser={userId:"backend-member",loading:false};
 jest.spyOn(learningApi,"listLearningThreads").mockResolvedValue([
  {thread_id:"email-1",source_kind:"email",subject:"Email thread",message_count:1,last_at:"2026-01-01T00:00:00Z"}]);
 render(<LearningPage/>);
 fireEvent.change(await screen.findByTestId("learning-thread-select"),{target:{value:JSON.stringify(["email","email-1"])}});
 expect(await screen.findByTestId("review")).toHaveAttribute("data-viewer","backend-member");
});
test("finished but unverified identity gives an actionable state instead of endless loading",async()=>{
 mockSession={data:null,status:"unauthenticated"};mockCurrentUser={userId:null,loading:false};
 jest.spyOn(learningApi,"listLearningThreads").mockResolvedValue([
  {thread_id:"email-1",source_kind:"email",subject:"Email thread",message_count:1,last_at:"2026-01-01T00:00:00Z"}]);
 render(<LearningPage/>);
 fireEvent.change(await screen.findByTestId("learning-thread-select"),{target:{value:JSON.stringify(["email","email-1"])}});
 expect(await screen.findByText(/account could not be verified/i)).toBeInTheDocument();
 expect(screen.queryByTestId("review")).not.toBeInTheDocument();
});


test("canonical backend identity scopes the locator instead of a different SDK snapshot",async()=>{
 mockSession={data:{user:{id:"sdk-snapshot"}},status:"authenticated"};
 mockCurrentUser={userId:"current-backend",loading:false};
 jest.spyOn(learningApi,"listLearningThreads").mockResolvedValue([
  {thread_id:"email-1",source_kind:"email",subject:"Email thread",message_count:1,last_at:"2026-01-01T00:00:00Z"}]);
 render(<LearningPage/>);
 fireEvent.change(await screen.findByTestId("learning-thread-select"),{target:{value:JSON.stringify(["email","email-1"])}});
 expect(await screen.findByTestId("review")).toHaveAttribute("data-viewer","current-backend");
});
