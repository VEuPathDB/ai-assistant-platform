# The assistant runtime wire protocol

**Version 3.1.0.** This document specifies the bytes a client exchanges with an
assistant built on `assistant_core`. It is written so a consumer in any
language can implement a client from this page alone, with no reference to the
JavaScript SDK that inspired the chunk vocabulary. Section 14 records what each
version added.

The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are to be interpreted
as described in RFC 2119.

Every example below is captured from a real turn by
`tests/integration/conversation/test_protocol_document.py`, which fails when
the runtime's output and this page disagree. Generated identifiers read as
`00000000-0000-0000-0000-000000000000` and generated instants as
`2026-01-01T00:00:00Z`; nothing else is edited.

## 1. Model

A **thread** is an ordered, append-only log of **chunks**. A **turn** is the
slice of that log between a `start` chunk and the `done` chunk that terminates
it. Every chunk row carries a monotonically increasing integer **cursor**, and
a client resumes by naming the last cursor it saw.

The log is the source of truth for what the assistant said. A client MUST be
able to rebuild the full conversation from the log alone; nothing the user sees
is carried only by a live connection.

One message id names one message. A rebuilt conversation therefore holds each
id once, and a client that meets an id twice in a log MUST keep the first
message that id names rather than refuse the thread.

## 2. Transport

An event stream MUST be served as `text/event-stream`. The runtime's own
streams also carry `x-vercel-ai-ui-message-stream: v1`, which names the chunk
vocabulary in section 5.

Two reads are defined:

- **Tail.** `GET <thread>/events?after=<cursor>` streams every chunk after
  `cursor` and then follows the log live. `after` defaults to `0`, which means
  the whole thread.
- **Snapshot.** `GET <thread>/events/snapshot` returns
  `{chunks, cursor, openMessage?}` for the completed history: every chunk up to
  and including the most recent turn terminator, plus the prompt that opened an
  in-flight turn when one exists.

The runtime guarantees that a snapshot followed by a tail from the snapshot's
cursor yields exactly the chunks a reader would have seen live, in the same
order, with the same bytes.

One write is defined: `POST <api-root>/chat` starts a turn and answers with a
tail. The thread is named in the body, not in the path. Section 12 specifies
that body, the identity a request must prove, and how the response relates to
the two reads.

## 3. Framing

A frame is a sequence of lines terminated by a blank line. Two frame shapes
are defined and a client MUST reject any third shape.

**Event frame.** Exactly two lines:

```
id: <cursor>\n
data: <payload>\n
\n
```

`<cursor>` is a decimal integer. `<payload>` is either a JSON object with no
embedded newline, or the literal `[DONE]`.

**Comment frame.** One line beginning with a colon:

```
: keep-alive\n
\n
```

A comment frame carries no cursor and no payload. The runtime sends one after
every interval of silence (15 seconds by default) so an idle stream is not
closed by an intermediary. A client MUST ignore comment frames and MUST NOT
advance its cursor on one.

## 4. Cursors and resumption

- Cursors MUST be strictly increasing within a thread. They are not dense: a
  client MUST NOT assume `n + 1` is the next cursor.
- Cursors are per-deployment, not per-thread. Two threads written at the same
  time interleave their cursors and never share one.
- `after` is exclusive. A reader that saw cursor `n` and reconnects with
  `after=n` receives the chunk after `n` and never repeats one.
- A client SHOULD persist the last cursor it observed for each thread and send
  it on reconnect. A client that has lost its cursor MUST take a snapshot
  rather than tailing from `0` mid-turn, because a tail from `0` replays parts
  the client may already hold.

A client that holds a message a turn left open SHOULD resume that message from
its own first `start` chunk: it names a cursor before that `start`, ignores every
chunk the tail delivers before it, and rebuilds the message whole. A turn that
ends with `finishReason` `stop` or `error` closes its message, and a client
resumes such a thread after the turn's `done`. A later `start` that names the
open message continues it and moves no cursor, so the message rebuilds whole.
Section 6.1 is the reason the rule exists: the chunks a durable task writes after `done` belong to the
message that started the task, and a reader that meets them without that
message's `start` cannot place them.

A snapshot names that message when its last one is still open: `openMessage`
carries the message's `messageId` and, as `after`, the exclusive cursor a tail
replays it from. It is absent when the last message is closed. A client that has lost
its cursor therefore reads the thread and its resume point in one request, and
never tails from `0`.

A client that reads a snapshot whose last chunk is a prompt envelope opens a
tail from the snapshot's cursor, because the turn that prompt opened has not
terminated; a `204` answer means the turn ended without writing, and the client
falls back to the snapshot.

A tail ends at the first `done` it serves (section 6.1), so a client reading an
open message across a durable gap issues a second tail from that `done`'s
cursor. The whole gap belongs to the message the first tail replayed, and the
client MUST NOT open a new message for it.

A tail also ends without a `done` when its thread is deleted: the runtime
looks for the thread after every interval of silence and closes the stream once
it is gone. A client MUST take that close as the end of the read, and the
thread's own routes then answer as they do for a thread that does not exist.

A host MAY answer a tail request with `204 No Content` when the thread has no
turn in flight. A client that receives it MUST fall back to the snapshot. A
client that cannot hold a long-lived connection MAY poll the snapshot instead;
the ordering and the bytes are identical either way.

## 5. Chunk vocabulary

A chunk is a JSON object whose `type` field discriminates it. Field names are
camelCase. A field the runtime has nothing to say about is omitted, never sent
as `null`. A client MUST ignore a chunk whose `type` it does not know, and MUST
ignore unknown fields on a chunk it does know.

### 5.1 Stream chunks

<!-- chunks:begin -->

| Kind | Meaning |
| --- | --- |
| `start` | The turn begins. `messageId` names the assistant message it builds. |
| `start-step` | A step of the turn begins. |
| `text-start` | A text part begins. `id` identifies the part. |
| `text-delta` | More text for the part named by `id`. |
| `text-end` | The text part named by `id` is complete. |
| `reasoning-start` | A reasoning part begins. |
| `reasoning-delta` | More reasoning text for the part named by `id`. |
| `reasoning-end` | The reasoning part named by `id` is complete. |
| `tool-input-start` | A tool call begins. `toolCallId` identifies it. |
| `tool-input-delta` | More raw input text for the call. |
| `tool-input-available` | The call's input is complete and valid. |
| `tool-input-error` | The call's input could not be parsed. |
| `tool-approval-request` | The call needs the user's approval before it runs. |
| `tool-output-available` | The call returned. |
| `tool-output-error` | The call failed. |
| `tool-output-denied` | The user refused the call. |
| `file` | A file the assistant produced. |
| `source-url` | A web source the assistant cited. |
| `source-document` | A document source the assistant cited. |
| `message-metadata` | Metadata to merge onto the assistant message. |
| `finish-step` | The step ends. |
| `error` | The turn hit an error. The turn is not necessarily over. |
| `abort` | The run was aborted. |
| `finish` | The turn ends. `finishReason` says how. |
| `done` | The turn's terminator. Its payload is the literal `[DONE]`. |

<!-- chunks:end -->

### 5.2 Data parts

A data part is a chunk whose `type` begins with `data-` and whose `data` field
carries the payload. A data part with `transient: true` MUST NOT be persisted
onto the message a client renders from history; it is a live indicator only. A
data part with an `id` reconciles: a later chunk with the same `type` and `id`
replaces the payload of the earlier one rather than appending a second part.

The runtime defines these. An assistant MAY register more.

<!-- data_parts:begin -->

| Kind | Meaning |
| --- | --- |
| `data-turn-status` | A human-readable hint about what the turn is doing. |
| `data-turn-usage` | Running tokens and cost for the turn. Transient. |
| `data-turn-stopped` | The user stopped this turn. |
| `data-turn-failed` | This turn ended in a failure. Carries the failure's text. |
| `data-turn-withdrawn` | The model declined this turn's request, so the turn withdraws its run, and the prompt that opened it when there is one. Carries the reader's text and, for a turn opened by a prompt, the prompt's `messageId`. |
| `data-conversation-title` | The thread's generated title. |
| `data-scratchpad-updated` | The assistant's notes changed. A reader that shows them reads them again. |
| `data-background-task-started` | A durable tool was deferred to a worker. |
| `data-task-progress` | Progress of a durable tool. |
| `data-task-completed` | A durable tool finished. |
| `data-tool-summary` | What a tool call did and what it returned, as two fields. Patches the call's part. |
| `data-tool-approval` | The user's answer to one approval. Carries the `toolCallId`, the `approvalId`, `approved` and, when the user gave one, `reason`. Its `id` is the `approvalId`. |

<!-- data_parts:end -->

### 5.3 Log envelopes

Three kinds are written to the log and MUST NOT be framed onto the wire. They
record the prompt side of a thread so a snapshot can rebuild the whole
conversation, and a client reads them from the snapshot's `chunks` array.

<!-- envelopes:begin -->

| Kind | Meaning |
| --- | --- |
| `user-message` | The user's message, as a complete message object. |
| `system-message` | A system message, as a complete message object. |
| `assistant-message` | A whole assistant message, not built from deltas. |

<!-- envelopes:end -->

## 6. The shape of a turn

A turn MUST begin with exactly one `start` chunk and MUST end with exactly one
`finish` chunk followed by exactly one `done` chunk. A client MAY treat `done`
as the only reliable turn boundary.

`finishReason` reports how the turn ended:

| Value | Meaning |
| --- | --- |
| `stop` | The turn ran to completion. |
| `error` | The turn's driver raised. |
| `other` | The turn was stopped by the user, or suspended on a durable task or on an approval. |

An `error` chunk does not end a turn: the runtime converts a failure inside the
agent's stream into an `error` chunk, continues, and still closes the turn with
`finish` and `done`. A turn that streamed an `error` chunk and then completed
therefore reports `finishReason: "stop"`. A client MUST use the `error` chunk,
not `finishReason`, to decide whether to show a failure.

A stopped turn writes `data-turn-stopped` before `finish`, so the stopped state
survives a reload.

A turn whose driver failed writes `data-turn-failed` beside the `error` chunk,
carrying the same text, before `finish`. The `error` chunk stays the live
signal a client shows while the turn streams; the part is its durable
footprint, because the reduction rules of section 9 keep the part and keep no
trace of the `error` chunk.

A turn whose model declined the request writes `data-turn-withdrawn` before the
`error` chunk, carrying the same text. It comes first because a reader that
stops reading a turn at its `error` chunk still meets it. The turn's run is
withdrawn: nothing it produced reaches a later model request, and the turn's
own message keeps the withdrawn part as its only content. A turn opened by a
prompt also names that `user-message` in `messageId`; the runtime never sends
the prompt to a model again, and a reader removes the message it names from the
conversation it shows, so the notice stands in the prompt's place. A turn that
resumes a parked call opens with no prompt, so its part carries no `messageId`.

A turn that ends with `finishReason: "error"`, or that the user stopped, MUST
first close every part it left open: one `tool-output-error` per call whose
input was announced and whose result never arrived, carrying the same text as
the `error` chunk or the stop, and one `text-end` or `reasoning-end` per text
or reasoning part that has a start and no end. A client therefore never renders
a running tool call or a streaming text inside a finished turn.

A data part that carries a state of its own is not closed that way. An
assistant that reports a unit of work as a reconciling part writes it
`started` when the work begins and reconciles it on its `id` when the work
ends, so a turn that is stopped, or killed inside that work, leaves `started`
as the last payload the log holds for it. Closing it is a reader rule: when a
turn ends, a client MUST read every such part the turn left `started` as
**cancelled** if the turn carries `data-turn-stopped`, as **failed** if it
carries `data-turn-failed`, and as **superseded** otherwise. Superseded says
the work outlived its turn: work suspended on a durable task (section 6.1)
resumes in a later turn, whose own part reconciles the earlier one and states
how it really ended. A client MUST NOT show work of a turn that is over as
running, and MUST NOT show a call inside cancelled or failed work as running
either: the turn ended before the call reported, so the call has no result
and never will. Superseded work is the exception, because it is still running
where the turn left it.

A text or reasoning part that would stay empty is never written: the runtime
holds a `text-start` or `reasoning-start` until the first delta with the same
`id` arrives, and drops the start and its end together when the end arrives
first. A reader therefore never receives a part that carries nothing, and a
model that emits a reasoning item with an empty summary before every tool call
does not cut a turn's work into pieces.

A `text-delta` or `reasoning-delta` carries any amount of text, not one model
token. The runtime writes consecutive deltas of one part that arrive within a
short window as one delta, so a reply streamed token by token costs a few rows
a second. A reader MUST NOT give meaning to where one delta ends and the next
begins.

### 6.1 A turn suspended on a durable task

An assistant MAY hand a long-running tool to a worker and suspend the turn. The
turn closes normally, with `finishReason: "other"`, and the work continues
after `done`. The whole lifecycle is on the thread, so a client that reads the
log needs no second channel:

<!-- task_lifecycle:begin -->

| Chunk | Where it lands |
| --- | --- |
| `data-background-task-started` | inside the suspending turn, before its `finish` |
| `data-task-progress` | after that turn's `done`, in the gap before the next turn |
| `data-task-completed` | after the last progress, before the next turn's `start` |

<!-- task_lifecycle:end -->

The assistant's continuation is a new turn: it opens its own `start`, carries
the tool's result, and closes with its own `finish` and `done`.

Chunks in the gap belong to no turn. A client MUST accept a chunk that arrives
outside a turn and MUST NOT treat it as a malformed stream. A tail ends at the
`done` it reads, so a client that wants live progress reconnects with `after`
set to that `done`'s cursor; a snapshot taken while the task runs reports the
completed history and not the gap, and a snapshot taken afterwards holds the
whole sequence.

`data-task-progress` carries the task id as its `id`, suffixed with `:` and a
**lane** when the task runs several sequences at once - a parameter sweep's
variants, for example. The reconciliation rule of section 5.2 therefore
collapses one lane's progress into one part, and a task of five lanes leaves
five parts on the message, each advancing on its own. A task that runs one
sequence carries the bare task id and leaves one part.

A client MUST NOT read the lane out of the `id`, which is an opaque
reconciliation key: the lane names itself in the payload's `toolSpecific`, and
a producer names it there whenever it suffixes an `id`.
`data-background-task-started` and `data-task-completed` carry no `id`: each is
emitted once per task, whatever its lanes.

A reducer that splits the log at each `start` chunk therefore attaches the
gap's chunks to the message that started the task, which is where a reader
expects to see the task's card, its progress and its outcome.

**Progress is coalesced.** The log records a task's progress coarsely, because
it is replayed on every read of the thread for the life of the conversation.
An update reaches the log when it is the first for its task, when the task has
advanced five percentage points since the last one written, or when the last
one written is ten seconds old. The final update before the task ends is always
written. A host MAY offer a finer channel beside the log; section 13 specifies
the one this deployment serves.

`data-task-completed` reports whether the tool produced a result. A resumed
turn that then fails reports that failure itself, through an `error` chunk.

**One turn may suspend on several tasks.** A model step that calls two durable
tools writes one `data-background-task-started` per task before its `finish`,
and the gap then carries each task's progress and outcome as that task reports
it, in whatever order the tasks finish. The continuation is still one turn, and
it opens after the LAST of those tasks completed: it answers every call the
step made, because the run it re-enters owes a result for each of them. A
client MUST NOT read a `data-task-completed` as the end of the gap, and MUST
NOT expect the next `start` to follow it.

### 6.2 A turn suspended on an approval

An assistant MAY mark a tool as one the user must approve. The call is
announced and then stops: the turn carries `tool-input-start`,
`tool-input-available` and `tool-approval-request` for that `toolCallId`, and
closes with `finish` (`finishReason: "other"`) and `done`. The tool has not
run, and the message stays open: the next turn names it in its `start` and
continues it.

The thread now holds the suspended call. The next turn carries the user's
answer, in the body section 12.3 defines. It records the answer as
`data-tool-approval` after its `start` and before any other chunk for that
call, and opens no step before it. It then re-enters the same call: it
carries `tool-input-available` for that same `toolCallId`, then
`tool-output-available` when the user approved and `tool-output-denied` when
the user refused. No second `tool-input-start` precedes it, because the call
was announced by the turn that suspended: a client MUST treat
`tool-input-available` as opening a call whether or not a start came before
it. The input repeats because a client that lost its history still needs the
call announced before its outcome; a client that holds the part patches it by
`toolCallId` under the rule of section 9 and appends nothing.

A turn that answers nothing - a new user message while a call waits - drops
the suspended call rather than running it. Nothing further is emitted for that
`toolCallId`, and the part stays in `approval-requested`.

### 6.3 A tool that says what it did

A tool MAY say what its call did and what it returned. Both ride a
`data-tool-summary` chunk naming the call:

    { "type": "data-tool-summary",
      "data": { "toolCallId": "call_a1",
                "action": "Filtered samples",
                "result": "6 of 12 Sample",
                "status": "ok" } }

The chunk MAY precede or follow that call's `tool-output-available`,
`tool-output-error` or `tool-output-denied`, in the same turn. A reducer
addresses the summary by `toolCallId`, so the order does not matter. At most one
summary per call reaches the log; a later one replaces an earlier one under the
rule of section 9. A durable tool emits its summary before its output chunk, and
that is conforming.

`action` is the call's action in the assistant's own words, in the past tense:
what the call did, never how it came out. `result` is what the call returned,
and is absent when the call returned nothing a reader needs; a count lives only
here. Each is one line: no newline, plain ASCII, no trailing period, at most
120 characters, and never the call's output re-serialised. A line cut to fit
ends on a whole word and three periods, the one trailing period allowed. A
client composes the two; it never splits one. `status` is `ok`, `empty`, `warn`,
`corrected` or `failed` and defaults to `ok`. `empty` says the call succeeded
and found nothing, which a client SHOULD show differently from a call that found
something, because a silent zero otherwise reads as a success. `failed` says a
tool returned a structured failure payload without raising an unhandled error; a
client SHOULD render it as a failed call rather than a warning.

A failed call carries no `status`, with one exception: `corrected` says the
call was handed back to the model to send again, and nothing failed. Its part
is in `output-error`, its `result` is the reason the call was handed back, and
its `action` is the tool's name when the runtime writes it, because the runtime
holds no words of an assistant. A source reached through a tool server writes
no summary for the runtime to carry, so the runtime writes none for its call.
A client SHOULD show a corrected call apart from a failed one, because a
refusal the model recovers from otherwise reads as a failure. The runtime marks
every call it hands back as a model retry; a tool marks a refusal of its own
that it reports as a failed call.

## 7. Producer envelope

Between a turn's graph and the log, a chunk travels wrapped:

```json
{ "chunk": { "type": "text-delta", "id": "...", "delta": "..." } }
```

This envelope is internal to a deployment. It is unwrapped before the chunk is
written to the log, so it never reaches a client. It is specified here because
an assistant that emits its own chunks MUST use it.

## 8. Captured examples

One example per chunk kind the reference assistant produces. The kinds in
section 5 that are absent here are defined by the protocol and emitted by
assistants that use those capabilities; the reference assistant does not.

<!-- examples:begin -->

#### `data-tool-approval`

```json
{
  "type": "data-tool-approval",
  "id": "call_wipe",
  "data": {
    "approved": true,
    "approvalId": "call_wipe",
    "toolCallId": "call_wipe"
  }
}
```

#### `data-tool-summary`

```json
{
  "type": "data-tool-summary",
  "data": {
    "action": "Added 2 and 3",
    "result": "5",
    "status": "ok",
    "toolCallId": "call_add"
  }
}
```

#### `data-turn-status`

```json
{
  "type": "data-turn-status",
  "data": {
    "label": "Preparing context",
    "waitingOnLlm": false
  }
}
```

#### `data-turn-stopped`

```json
{
  "type": "data-turn-stopped",
  "data": {}
}
```

#### `data-turn-usage`

```json
{
  "type": "data-turn-usage",
  "data": {
    "costUsd": "0",
    "totalTokens": 57
  },
  "transient": true
}
```

#### `done`

```json
"[DONE]"
```

#### `finish`

```json
{
  "type": "finish",
  "finishReason": "stop"
}
```

#### `finish-step`

```json
{
  "type": "finish-step"
}
```

#### `message-metadata`

```json
{
  "type": "message-metadata",
  "messageMetadata": {
    "pydantic_ai": {
      "timestamp": "2026-01-01T00:00:00Z"
    }
  }
}
```

#### `start`

```json
{
  "type": "start",
  "messageId": "00000000-0000-0000-0000-000000000000"
}
```

#### `start-step`

```json
{
  "type": "start-step"
}
```

#### `text-delta`

```json
{
  "type": "text-delta",
  "delta": "You said: which sites do you serve",
  "id": "00000000-0000-0000-0000-000000000000"
}
```

#### `text-end`

```json
{
  "type": "text-end",
  "id": "00000000-0000-0000-0000-000000000000"
}
```

#### `text-start`

```json
{
  "type": "text-start",
  "id": "00000000-0000-0000-0000-000000000000"
}
```

#### `tool-approval-request`

```json
{
  "type": "tool-approval-request",
  "approvalId": "call_wipe",
  "toolCallId": "call_wipe"
}
```

#### `tool-input-available`

```json
{
  "type": "tool-input-available",
  "toolCallId": "call_add",
  "toolName": "add",
  "input": {
    "a": 2,
    "b": 3
  }
}
```

#### `tool-input-delta`

```json
{
  "type": "tool-input-delta",
  "toolCallId": "call_add",
  "inputTextDelta": "{\"a\":2,\"b\":3}"
}
```

#### `tool-input-start`

```json
{
  "type": "tool-input-start",
  "toolCallId": "call_add",
  "toolName": "add"
}
```

#### `tool-output-available`

```json
{
  "type": "tool-output-available",
  "toolCallId": "call_add",
  "output": 5
}
```

<!-- examples:end -->

## 9. Building a message from chunks

A client reduces a turn's chunks into one assistant message with an ordered
`parts` array. The rules a conforming reducer MUST follow:

- `start` opens the message it names. A reader MUST NOT carry a part it built
  for one message into the next one a `start` opens, whether the two arrive
  on one connection or on two. `message-metadata` and `finish` merge metadata.
- `start-step` appends a `step-start` part.
- `text-start` appends a text part in state `streaming`; `text-delta` appends
  to the part with the same `id`; `text-end` moves it to `done`. Reasoning
  parts follow the same rule.
- A text or reasoning part takes the `providerMetadata` of its start chunk. A
  delta or an end chunk that carries `providerMetadata` replaces the part's,
  and one that carries none leaves it as it is. A producer marks a finished
  part through its end chunk this way.
- Tool chunks address one part by `toolCallId`. The part's `state` walks
  `input-streaming` -> `input-available` -> (`approval-requested`) ->
  `output-available` | `output-error` | `output-denied`. A later chunk for a
  call already in the array patches that part; it never appends a second one.
- `tool-approval-request` sets the part's `approval` to `{id}`, the chunk's
  `approvalId`. The re-entered `tool-input-available` drops `approval`,
  because a part in `input-available` carries none. An `output-available` or
  `output-error` part of a call that asked sets it to `{id, approved: true}`,
  and an `output-denied` part to `{id, approved: false}`. A call that never
  asked carries no `approval`.
- `data-tool-approval` is kept as a data part under the rule below and patches
  no tool part, because no tool state that carries an answer leaves the call
  running. A reader shows the answer of a call in `input-available` from the
  `data-tool-approval` whose `data.toolCallId` names it. A reader MUST NOT move
  the call to `approval-responded`: a client that holds a part in that state
  sends the answer again.
- `data-tool-summary` addresses the tool part named by `data.toolCallId`. It
  sets that part's `summaryAction`, `summaryResult` and `summaryStatus` and
  appends no part. A summary with no `result` removes the part's
  `summaryResult`. A summary
  naming a call the client does not hold is ignored.
- A non-transient data part appends, unless it carries an `id` that matches an
  existing part of the same `type`, in which case it replaces that part's
  `data`.
- A chunk that addresses a part the client does not hold MUST be ignored, not
  treated as an error.
- A message that holds a `data-turn-withdrawn` part is reduced to that part
  alone, and the message its `messageId` names, when it names one, is removed
  from the conversation, whether it came before the turn or is met later in the
  log.

The runtime's own reducer is `assistant_core.conversation.ui_message_reducer`.

## 10. Versioning

This protocol follows the runtime package's contract rule:

- **Additive only within a minor version.** A new chunk kind, a new data part
  or a new optional field is a minor bump. A client written against 1.0.0 MUST
  keep working against any 1.x.
- **Removing or retyping anything is a major version**, and every registered
  assistant must be migrated in the same change.
- A client MUST ignore what it does not recognise, which is what makes the
  additive rule safe.

## 11. What this contract does not cover

Channels a deployment serves beside the log are not part of this contract. The
one this deployment serves is specified in section 13, because it exists and a
consumer will meet it.

## 12. Starting a turn

A turn begins with one `POST <api-root>/chat`. The request names the thread in
its body, carries the message that opens the turn, and answers with a tail of
the log. A thread that does not exist yet is created by the first turn sent to
it, so there is no separate call to open one.

### 12.1 Identity

A request MUST carry one of:

- `Authorization: Bearer <token>`, or
- the host's session cookie.

A cookie-authenticated request that is not a `GET`, `HEAD` or `OPTIONS` MUST
also carry a non-empty `X-Requested-With` header, and is refused with `403`
without it. A browser sets neither that header cross-origin nor an
`Authorization` header, so a forged request can carry neither. A request that
carries a bearer token is exempt, because it was not sent by a browser's
ambient credential. Which bearers a deployment accepts, and how it maps one to
a user, is the deployment's business; this protocol requires only that the
request prove an identity.

### 12.2 The body

The body is JSON. Every field below is camelCase, and a field with nothing to
say is omitted.

**Core fields.** Any assistant on this runtime accepts these.

<!-- request_core:begin -->

| Field | Type | Meaning |
| --- | --- | --- |
| `conversationId` | uuid | The thread this turn belongs to. Required. |
| `id` | string | The client's id for this request. |
| `trigger` | `submit-message` \| `regenerate-message` | Why the turn is starting. Defaults to `submit-message`. Any other value is refused. |
| `messages` | array | The thread as the client holds it. The last entry opens the turn. |
| `assistantId` | string | Which assistant answers. Read only when the thread is created. |
| `siteId` | string | The data host this turn runs against. |
| `mode` | string | The assistant's own mode for this turn. |
| `phaseModels` | object | Model id per agent role, as the assistant names its roles. |
| `phaseReasoning` | object | Reasoning effort per agent role. |

<!-- request_core:end -->

`mode`, `phaseModels` and `phaseReasoning` are core because the runtime
carries them to the assistant unread. The modes it runs, the role names that
key the two maps, and the model ids a deployment admits, belong to the
assistant: a mode, a key or an id it does not know is refused with `422`.

An entry in `messages` may carry the turn facts section 6 attaches to an
assistant message (`errors`, `aborted`, `finishReason`), and a tool part in
it may carry the stream-recorded `resultProviderMetadata` and the
`summaryAction`, `summaryResult` and `summaryStatus` section 9 folds onto the
call: a client that rehydrated its
thread from the snapshot sends them back verbatim, and the runtime MUST ignore
them rather than refuse the turn.

**Product extensions.** Fields an assistant adds for itself. This document
names none: a host documents the extensions its own assistant reads, and this
runtime ignores every field it does not define. A client for another assistant
does not send them.

<!-- request_extensions:begin -->

| Field | Type | Meaning |
| --- | --- | --- |

<!-- request_extensions:end -->

**Messages.** Each entry is `{id, role, parts}` with `role` one of `system`,
`user` or `assistant`, and `parts` an array of typed parts. A text part is
`{"type": "text", "text": "..."}`. The last entry's `id` becomes the id of the
log row the runtime writes for it, so it MUST be a uuid.

### 12.3 What the last message means

`trigger` names the client's intent and is recorded, not branched on. What the
turn does is decided by the last entry in `messages`.

A normal turn ends `messages` with a `user` message. The runtime persists that
message, writes it to the log as a `user-message` envelope, and starts the
turn. It writes that envelope once per id: a request that ends at a message the
log already holds, which is what a regenerate sends, starts its turn and adds
no second envelope.

An approval answer ends `messages` with an `assistant` message instead: the one
that carries the tool part in state `approval-responded`, whose `approval`
object holds `{id, approved, reason?}`. The runtime reads the answers out of
the body, persists no new user message, and resumes the deferred call inside
the turn the checkpoint already holds. A client MUST NOT invent a user message
to carry an approval.

### 12.4 What the POST answers

The response is a tail, framed exactly as section 3 defines and headed
`text/event-stream`. It begins at the last turn terminator the thread held when
the request arrived, so a client reads the turn it just started from its first
chunk, and never mid-way through a prior turn.

The turn is not the connection. The runtime drives the turn to completion
whether or not the client is still reading, so a client that drops the response
loses nothing: it reconnects with the tail of section 2 from the last cursor it
saw. A client that cannot hold the response at all MAY discard it and poll the
snapshot.

### 12.5 Refusals

| Status | When |
| --- | --- |
| `401` | The request proves no identity, or the one it proves is refused. |
| `403` | A cookie-authenticated write carries no `X-Requested-With`. |
| `404` | `assistantId` names an assistant this deployment does not serve. |
| `409` | `assistantId` names an assistant other than the one the thread was created with. |
| `422` | The body does not validate, including a `mode` or a `phaseModels` value the assistant does not admit. |
| `429` | A deployment-level budget for this caller is exhausted. |

A thread keeps one assistant for its whole life, so replaying it always runs
the same architecture. `409` says the caller is acting on a thread whose shape
it does not know; the fix is to read the thread's assistant, not to retry.

### 12.6 Captured examples

<!-- request_examples:begin -->

#### `submit-message`

```json
{
  "conversationId": "3f1a6f4e-2c3b-4d5e-8a7b-9c0d1e2f3a4b",
  "id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "trigger": "submit-message",
  "siteId": "example-site",
  "messages": [
    {
      "id": "b1d0f6b2-7d0e-4a1e-9f3c-1a2b3c4d5e6f",
      "role": "user",
      "parts": [{ "type": "text", "text": "what can you do" }]
    }
  ]
}
```

#### `approval-response`

```json
{
  "conversationId": "3f1a6f4e-2c3b-4d5e-8a7b-9c0d1e2f3a4b",
  "id": "1b4e28ba-2fa1-11d2-883f-0016d3cca427",
  "trigger": "submit-message",
  "siteId": "example-site",
  "messages": [
    {
      "id": "b1d0f6b2-7d0e-4a1e-9f3c-1a2b3c4d5e6f",
      "role": "user",
      "parts": [{ "type": "text", "text": "clear the workspace" }]
    },
    {
      "id": "c2e1a7c3-8e1f-4b2f-a04d-2b3c4d5e6f70",
      "role": "assistant",
      "parts": [
        {
          "type": "tool-clear_workspace",
          "toolCallId": "call_clear",
          "state": "approval-responded",
          "input": {},
          "approval": {
            "id": "approval_clear",
            "approved": true
          }
        }
      ]
    }
  ]
}
```

<!-- request_examples:end -->

## 13. Legacy channels

A deployment MAY serve a channel beside the log. One exists, it predates this
document, and it is specified here so a consumer that meets it can read it.
**It is deprecated.** Everything it carries is on the thread as of 1.1.0, and a
client SHOULD read the thread instead.

**Per-task progress.** `GET <thread>/tasks/<task_id>/events` streams one
durable task's progress at the rate the worker records it, rather than at the
coalesced rate of section 6.1. It is served as `text/event-stream` and it does
not carry `x-vercel-ai-ui-message-stream`.

Its frames are not the frames of section 3. Each is `event: stream` followed by
`data: <json>`, and the payload wraps the chunk in an envelope of its own:

- `{"type": "custom", "kind": "<chunk kind>", "data": {...}}` for a chunk,
- `{"type": "done", "reason": "completed" | "error"}` to end the stream.

There is no `id` line, so the stream carries no cursor and nothing on it can be
resumed. On connect it replays the task's whole progress history and then
follows it live, ending when the task reaches a terminal status.

Two payloads differ from their logged counterparts. `data-task-progress` sends
`toolSpecific: null` where the log omits the field, and `data-task-completed`
reports the task row's own status, so a tool that produced a result and then
failed to resume reads as `failed` here and as `success` on the thread.

<!-- legacy_frames:begin -->

```text
event: stream
data: {"type":"custom","kind":"data-task-progress","data":{"taskId":"00000000-0000-0000-0000-000000000000","percent":0.25,"message":"loading data","toolSpecific":{"step":"a"}}}

event: stream
data: {"type":"custom","kind":"data-task-completed","data":{"taskId":"00000000-0000-0000-0000-000000000000","status":"success","error":null}}

event: stream
data: {"type":"done","reason":"completed"}

```

<!-- legacy_frames:end -->

## 14. Changelog

<!-- changelog:begin -->

| Version | What it added |
| --- | --- |
| `3.1.0` | `data-tool-summary` `status` `failed` (section 6.3): a tool that returns a structured failure payload without raising an unhandled error marks its summary as `failed` so a client renders it as a failed call rather than a warning. |
| `3.0.2` | Section 6.3 states that a summary line cut to fit ends on a whole word and three periods, the one trailing period a line may carry. Before this a cut line ended on a bare word, so a reader could not tell a cut line from a whole one. |
| `3.0.1` | Section 4 states that a tail ends without a `done` when its thread is deleted. Before this a tail ended only at a `done`, and a turn whose thread was deleted while it ran could write no `done`, so a reader of that thread waited on comment frames for as long as it held the connection. |
| `3.0.0` | `data-tool-summary` carries `action` and `result` in place of `summary` (sections 5.2, 6.3, 9, 12.2), and a reducer folds them onto the call as `summaryAction` and `summaryResult`. A call reached through a tool server carries no summary the runtime wrote. Before this a summary was one sentence, so a client that showed what a call did apart from what it returned had to split the sentence by its words, and a count could sit anywhere in it. |
| `2.5.0` | Section 9 states how a text or reasoning part takes `providerMetadata`: from its start, replaced by a delta or an end that carries one, as the AI SDK reduces it. Section 6 closes a text or reasoning part a failed or stopped turn left open with its end chunk, as it closes an open tool call, and states that a delta carries any amount of text, because the runtime writes the deltas of one part that arrive within a short window as one. Before this a reader rebuilt from the snapshot dropped the metadata an end chunk carried, and a part cut off by a stop stayed `streaming` for the life of the thread. |
| `2.4.1` | Section 12.2 states that the values of `mode` belong to the assistant, and that a mode it does not know is refused with `422`, as a `phaseModels` id it does not admit is; section 12.5 names the refusal. The `submit-message` example sends no `mode`. Before this the page named no refusal for `mode`, and the example sent a value the reference assistant does not define, so a host that refused an unknown mode refused the page's own example. |
| `2.4.0` | `data-tool-approval` (sections 5.2, 6.2, 9): the turn that carries the user's answer records it before it re-enters the call, and a reducer keeps it as a data part. Before this no chunk recorded the answer, and a call the user approved showed no answer after a reload until its output arrived, because a part in `input-available` carries no `approval`. |
| `2.3.0` | Section 9 states the `approval` a reduced tool part carries: `{id, approved: true}` on the outcome of an approved call, `{id, approved: false}` on a refused one, and none on a re-entered call that is still running. Before this a reducer kept the approval on a refused call and dropped it from an approved one, so a thread rebuilt from the snapshot showed the refusal and no record of the approval. |
| `2.2.1` | A turn suspended on an approval closes with `finishReason: "other"` (sections 6 and 6.2), and a `start` that names the open message continues it from the cursor before its first `start` (section 4). Before this the turn closed with `stop`, the next turn reopened the same message, and a client that resumed it rebuilt it from the later `start` and dropped every part written before the approval. |
| `2.2.0` | `data-tool-summary` `status` `corrected` (section 6.3): a call handed back to the model to send again is marked apart from a call that failed. Before this both reached the client as `output-error` with nothing between them, so every refusal the model recovered from read as a failure. |
| `2.1.0` | `data-turn-withdrawn` (sections 5.2, 6, 9): a turn whose model declined the request withdraws the prompt that opened it, and a reader removes that prompt and shows the turn's notice alone; a turn that resumes a parked call withdraws its run and names no prompt. Before this a declined prompt stayed in the thread, every later turn sent it to the model again, and the model declined each of them. |
| `2.0.1` | Section 4 states what a client does with a snapshot whose last chunk is a prompt envelope: it opens a tail from the snapshot's cursor, and falls back to the snapshot when that tail answers `204`. Before this the section named the resume rule for an open message alone, and a running turn's snapshot ends at its prompt and names no open message, so a client had no rule that told it to follow the turn and showed the prompt with nothing after it. |
| `2.0.0` | `data-lead-usage`, `data-sub-agent-call` and `data-sub-agent-step` leave the core vocabulary: the runtime emits none of them, and they describe one agent topology, so an assistant with a lead and sub-agents registers them itself. Section 6's rule for closing a part that carries its own state names no kind now, because it holds for any such part. `data-scratchpad-updated` joins the table: the runtime's own scratchpad tools emit it, and a reader that shows the notes reads them again when it arrives. Before this a client written from this page alone met a kind the page did not name, and implemented three kinds nothing here produces. |
| `1.7.1` | Section 12.2's product-extension table is empty: the document names no host's own request field, and says a host documents the extensions its assistant reads. Before this the table carried one deployment's field, so a reader took a product's extension for part of the wire. The request examples carry a neutral site, mode and tool name for the same reason. |
| `1.7.0` | The snapshot carries `openMessage` (sections 2, 4): the `messageId` of the message its last turn left open and the exclusive cursor a tail replays it from. Before this a client that had lost its cursor could recover the thread but not its resume point, so it tailed from `0` mid-turn. Section 4 also states the second tail a client opens across a durable gap, because a tail ends at the first `done` it serves. |
| `1.6.1` | Section 4 states how a client resumes a message a turn left open: from a cursor before that message's `start`, dropping what the tail delivers before it, so the message is rebuilt whole. Before this the section named only the last observed cursor, and a reader that resumed from one met the gap's chunks of section 6.1 with no `start` to place them on. |
| `1.6.0` | `data-lead-usage` and `data-sub-agent-call` carry `contextTokens` and `contextWindow`: the input size of the agent's latest request, and the model's context window. Both are optional and 0 means unknown. Before this the parts carried cumulative `tokens` only, so a client could not show how full an agent's window was, and history the runtime sheds mid-run was invisible. |
| `1.5.3` | Section 6.1 states what a turn suspended on several durable tasks emits: one `data-background-task-started` per task, each task's progress and outcome in the gap in completion order, and one continuation turn after the last outcome. Before this the section read as one task per suspension, so a client could take the first `data-task-completed` for the end of the gap. |
| `1.5.2` | Section 9 states that `start` opens the message it names and that a reader carries no part across it. Before this the rule was only implied by section 6.1, and a reader that builds one message per connection copied a suspended turn's parts into the continuation turn that follows it in the same tail. |
| `1.5.1` | Section 6 states how a reader closes a dispatch its turn left open: `cancelled` under `data-turn-stopped`, `failed` under `data-turn-failed`, `superseded` otherwise, and the calls inside a cancelled or failed dispatch are closed with it. Before this a stopped turn's `data-sub-agent-call` stayed `started` for the life of the thread, because nothing the graph writes after a stop reaches the log. |
| `1.5.0` | A `data-task-progress` `id` may name a lane inside the task (section 6.1), so a fan-out leaves one part per lane instead of one part the lanes overwrite in turn. Section 6.2 states the resume sequence the runtime emits: the resumed turn repeats `tool-input-available` alone, with no second `tool-input-start`, so a client opens a call on the input chunk. |
| `1.4.1` | Section 6: a text or reasoning part that would stay empty is never written; a start followed by its end with no delta between them is dropped whole. Before this a model's empty reasoning items reached the log as empty parts. |
| `1.4.0` | `data-tool-summary` (sections 5.2, 6.3, 9): a tool may carry one line saying what its call did, so a reader sees the work without the call's JSON. Before this the only description of a call on the wire was its raw input and its raw output. A resent tool part may carry the folded `summary` and `summaryStatus`, and the runtime ignores them (section 12.2). |
| `1.3.1` | A turn that ends with `finishReason: "error"` closes its open tool calls with `tool-output-error` first (section 6). Before this a turn killed inside a tool left the call with an input and no result, and a client rendered it as still running inside a turn that had finished. |
| `1.3.0` | `data-turn-failed`, written beside the `error` chunk of a turn whose driver failed (section 6). The `error` chunk leaves no part behind, so before this a reloaded thread showed a truncated answer with nothing saying the turn died. |
| `1.2.2` | A request's `messages` may carry the section 6 turn facts (`errors`, `aborted`, `finishReason`) on an assistant entry, and `resultProviderMetadata` on a tool part; the runtime ignores them instead of refusing the turn, so a thread rehydrated from the snapshot can keep talking. |
| `1.2.1` | The repetition guard's refusal is ordinary `tool-output-available` output, never `tool-output-error` and never a model retry: a retry raised by the guard shares the tool's retry budget and could abort a run whose tool had already retried once. The `tool-output-error` example is removed because no reference turn produces the kind; the kind itself remains in the chunk table. |
| `1.2.0` | The approval cycle a turn really runs (section 6.2): the reference assistant now emits `tool-approval-request` where it used to emit an `error`. |
| `1.1.0` | The request side (section 12), the durable-task lifecycle on the thread (section 6.1), and the legacy per-task channel written down (section 13). |
| `1.0.0` | The first specification: framing, cursors, the chunk vocabulary, the turn's shape and the reduction rules. |

<!-- changelog:end -->
