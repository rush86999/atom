import Head from "next/head";
import { useRouter } from "next/router";
import { AssignmentPanel } from "@/components/assignments/AssignmentPanel";

export default function AssignmentsPage() {
  const router = useRouter();
  const agentId = typeof router.query.agent === "string"
    ? router.query.agent
    : null;
  return (
    <>
      <Head>
        <title>Assignments · ATOM</title>
      </Head>
      <main className="mx-auto max-w-3xl p-4 sm:p-6">
        <h1 className="mb-4 text-lg font-semibold">Assignments</h1>
        <p className="mb-4 text-sm text-muted-foreground">
          See saved progress, review results, and respond when an assignment
          needs more information.
        </p>
        <AssignmentPanel
          agentId={agentId}
          linkedRunId={typeof router.query.run === "string" ? router.query.run : null}
          linkedQuestionId={typeof router.query.question === "string" ? router.query.question : null}
        />
      </main>
    </>
  );
}
