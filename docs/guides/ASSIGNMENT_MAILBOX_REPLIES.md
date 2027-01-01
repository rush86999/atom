# Wait for an Outlook reply in an assignment

When an assignment is waiting for a specific fact, its owner can tell Atom
which mailbox and sender to watch. For example, if an assignment needs a
vendor's unit price, it can wait for that price and continue on the same
assignment once the expected reply arrives.

## Set up the wait

1. Connect Outlook or Microsoft 365 in Atom and enroll the connection for
   incoming message events. This requires workflow management access and a
   reachable public callback configured by your operator. The workflow
   editor's **Connected event** control manages enrollment where the
   Automations feature is available.
2. Open the assignment. Under **Missing information**, choose **Wait for a
   mailbox reply** on the question that is waiting for external evidence.
3. Choose the enrolled mailbox, enter the expected sender's email address,
   select **Text**, **Number**, or **True or false**, and set a reply deadline.
   Then choose **Set up reply**.
4. Include the displayed `[atom-reply:…]` marker in the subject when you ask
   for the information. Ask the sender to begin their reply with
   `Answer: ` and the value, for example `Answer: 12.50`. Setup only configures
   the wait. You send the request separately.

Atom reads the current Outlook reply text. The answer must be on its first
nonblank line. For numbers, use digits with an optional sign and decimal
point. For true or false, use `true` or `false`. A reply from a different
mailbox or sender, or one that is incomplete or late, leaves the wait open
unless the assignment has already moved on. Outlook must record the reply
before the deadline, and Atom must admit it before the deadline. If delivery
is interrupted until after the cutoff, the owner can review the answer and
resolve the question in the assignment.

## Configure the callback

For a self-hosted instance, set `ATOM_PUBLIC_WEBHOOK_BASE_URL` on the
backend to the approved public HTTPS base URL. Microsoft Graph calls
`POST /api/v1/workflows/event-sources/{connection_id}/notifications`
under that base. If you use a reverse proxy, route that callback to the backend
and preserve its query string and request body. Graph must be able to reach
the callback for subscription validation as well as delivery. A localhost
URL can serve an OAuth redirect in your browser but is unreachable from Graph.

Sign in as the owner of the active Outlook or Microsoft 365 connection with
workflow management permission. Check that the source is listed and that
enrollment reports a registered source before binding a reply. An OAuth
success page confirms the sign-in flow reached its redirect. Enrollment and
callback delivery have their own readbacks.

## Follow a reply through Atom

1. The owner binds an enrolled mailbox, expected sender and deadline to
   the question, then sends a request containing the reply marker.
2. Microsoft Graph notifies Atom. Atom checks the enrollment and reads
   the message before checking it against the bound question.
3. The first eligible answer applies to the original assignment. The
   assignment can continue once its remaining prerequisites are met.
   A duplicate or nonmatching reply leaves the answer unchanged.

```mermaid
sequenceDiagram
    participant Owner
    participant Assignment
    participant Graph as Microsoft Graph
    participant Intake as Atom reply intake
    Owner->>Assignment: Bind an enrolled mailbox, sender and deadline
    Owner->>Graph: Send the request with its reply marker
    Graph->>Intake: Notify Atom of a new message
    Intake->>Intake: Verify registration, client state and subscription
    Intake->>Graph: Read the subscription and message
    Graph-->>Intake: Return message evidence
    Intake->>Intake: Store verified observation and match the bound wait
    alt First eligible answer
        Intake->>Assignment: Apply the answer to the original assignment
    else Already applied
        Intake-->>Graph: Acknowledge without a second resumption
    else Reply fails the wait match
        Intake-->>Graph: Acknowledge without satisfying the wait
    end
```

Subscription validation happens separately during enrollment. If Atom cannot
read or persist provider evidence, the callback returns an error so delivery
can be retried. When a notification is replayed, Atom can reuse its stored
observation.

## Recover and check the result

If setup reports that it could not confirm the response, use **Retry reply
setup** to submit the same settings. If you reload after setup saved, choose
**Recover reply marker** on the same question. Recovery preserves the
original marker and deadline.

Open the original assignment to see whether the answer was accepted and
whether additional work is still waiting. Accepting an answer satisfies its
matching question. It does not approve a later action or establish that the
whole assignment succeeded. Captured replies are used once even if Outlook
redelivers a notification or Atom catches up after an interruption.

## Verification scope

The [implementation and review record](https://github.com/rush86999/atom/pull/1161)
covers a served browser, the real assignment and webhook handlers, and
scratch-database startup recovery with simulated Microsoft Graph responses.
A separate live test confirmed one approved Outlook send and a matching
reply in the same conversation, followed by authenticated manual intake
into the original assignment. Live automatic callback-to-resume delivery,
stronger sender authentication, and an elapsed multi-day run with a live
provider remain open.
