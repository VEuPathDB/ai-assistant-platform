# Log

## 2026-12-07

- assistant-core 0.9.0b20: elision and digest compaction are deleted (`elide_consumed`,
  `is_elided`, `compaction.py`); `HISTORY_PROCESSORS` holds `pair_orphans` only.
  `conversation.history.context_compaction(target_tokens, reference_tools)` builds
  pydantic-ai-harness `TieredCompaction` (harness 0.77.0, with pydantic-ai-slim 2.77.0): old
  results of every tool but the reference tools become `CLEARED_RESULT`, then the run's model
  summarizes with a tail of a quarter of the target, then the oldest messages drop, only past
  the target. `is_summary_request` marks the summary request and `history_tokens` estimates a
  history, for a scripted model. `graph.thread_history` adds `RunMessagesTap` (a run's messages
  after each request and node), `ForeignCallsAsText` (a past call to a tool the request does not
  offer, and its result, as text), `settled_history(..., stopped=True)` (a stopped turn keeps
  its prompt), `dump_thread_history(..., note=)` and `keep_the_stopped_history` (a cancelled
  turn's settled history written as the node that ran). `AssistantSpec.turn_cancel` returns
  `Awaitable[str | None]`: the host's note on what the stop undid, which its runner passes to
  `keep_the_stopped_history`. `advanced_history` writes a parked turn's settled part and
  prompt, and appends a resumed run's messages from the response that made the parked call to
  the history the thread holds then; `single_agent_graph` writes through it, so a card
  abandoned by typing leaves its prompt. A resumed run appends no message the thread already
  holds, and after a later turn's answer it follows the user message "The task from an earlier
  message finished.", so Gemini reads a function call after a user turn. `keep_the_stopped_history` keeps the stopped turn's
  prompt when no node left a pending write. The thread history decision now names
  compaction as its bound and records the summarizer rejection as superseded
  ([the thread carries its own messages across turns](decisions/the-thread-carries-its-own-messages-across-turns.md)).

## 2026-12-05

- assistant-core 0.9.0b19: `capabilities.stable_instructions` is deleted. Its section updates carried `dynamic_ref`,
  which pydantic-ai reads as a dynamic system prompt: from the first update on, the OpenAI
  Responses model moved the instructions out of the cached input into the top-level field, and
  every later request of the run missed the whole cache. A host registers a section that
  changes mid-run with `agent.instructions(name=..., on_change="append")(render)`, whose
  changes carry no `dynamic_ref` (`tests/unit/models/test_a_section_change_keeps_the_prefix.py`).
  Compaction carries `InstructionDeltaPart`s whole, and the scripted model reads every user part
  as the user's. `build_model_settings` sets `framing_announcement="always"`: on Anthropic the
  default added the framing note to the system prompt at the first change, which rewrote the
  cached prefix there. The test builds both providers' request bodies offline and holds each
  later body to the earlier one, cache markers aside.

- Protocol 3.0.2, assistant-core 0.9.0b18 and `@veupathdb/assistant-client` 0.9.0-beta.6.
  `truncate_summary` ends a cut line on a whole word and "...", within the limit, and
  `ToolSummaryPayload` allows that one trailing mark; section 6.3 says so. A line within the
  limit carries no mark.
- assistant-core 0.9.0b17: an exception a tool or the host raises during a run reaches the client as "This turn
  stopped on an error before it could finish. Reference: <message id>." and never as its own text;
  the log line carries the text and the message id. A pydantic-ai `AgentRunError` (a provider
  failure, a usage limit) keeps its own words (`PinnedVercelAIEventStream.on_error`).
- assistant-core 0.9.0b16: `ConversationRepository.removed_by_delete` returns a `ThreadRemoval` (the
  thread, whether the delete cascades, and the thread ids read once), and
  `ConversationRepository.delete(removal)` deletes exactly those threads. A thread forked
  between the read and the delete keeps its row, with no parent.
- Protocol 3.0.0, assistant-core 0.9.0b12 and `@veupathdb/assistant-client` 0.9.0-beta.4.
  `data-tool-summary` carries `action` (what the call did, in the assistant's words) and
  `result` (what it returned, or absent) in place of the one `summary` sentence.
  `with_summary` and `summary_chunks` take them as keyword arguments and normalize both
  with `truncate_summary`; a result that normalizes to nothing is no result. The reducers
  fold them onto the call as `summaryAction` and `summaryResult`, and a client's
  `TraceRow` carries `action` and `result`. A call the runtime hands back names the tool
  as its action and the reason as its result. `UntrustedOutputToolset` writes no summary:
  the runtime holds no words for a source's call.
- `build_model_settings` asks every provider for readable thinking (`thinking_summary`)
  whenever it sets an effort, so an OpenAI Responses model returns its reasoning summary.
  The pydantic-ai floor is 2.77.0, which reads that setting on every provider.
- assistant-core 0.9.0b13: `TurnEpilogue` is a protocol a host calls with the conversation id
  and the turn's `message_id`, so the epilogue names the message its chunks belong to.
- Protocol 3.0.1, assistant-core 0.9.0b14 and `@veupathdb/assistant-client` 0.9.0-beta.5. A
  tail ends without a `done` when its thread is deleted: `iter_sse` looks for the thread after
  every silent interval, and a stream closed that way is counted as `thread-gone`.
- assistant-core 0.9.0b15: `stop_turns_before_delete` takes the threads a delete removes, and
  `ConversationRepository.removed_by_delete` names them, so a cascade stops the turn of every
  branch it removes before the rows go. `stop_turn_before_delete` is gone.
- veupathdb-mcp-conformance 0.9.0b2 (tag v0.9.0b16): family 3 records the outcome of its sample write
  (`WriteCall.outcome`), and `test_the_sample_write_returns_a_result` fails a write that
  raises or answers `isError`. A refused write no longer passes as a write that removed nothing.

## 2026-12-02

- `ModelInjectionJudge` takes `capabilities`, which wrap every judgement, a failed one
  included, so a host can meter what the judge spends. `embeddings/usage.py` is new:
  `OpenAIEmbedder` hands each request's billed tokens (`EmbeddingUsage`) to the reporter a
  host installs with `use_embedding_usage_reporter`, and `EmbeddingBatch` reads the
  response's `usage`. The catalog's copy of the embedder in `veupathdb-mcp` reports the same
  way.
- An OpenAI model's settings carry `openai_cache_instructions`, so each request marks a
  cache breakpoint after the agent's static instructions. GPT-5.6 and later read a cache only
  up to a breakpoint, so without it the first request of every run read none; with it a run's
  first request reads the instructions every run of that agent shares.

## 2026-12-01

- Protocol 2.5.0, assistant-core 0.9.0b10 and `@veupathdb/assistant-client` 0.9.0-beta.3.
  `ChatEventWriter` writes consecutive deltas of one part that arrive within
  `delta_window_seconds` (0.1 s) as one row, and is an async context manager that writes
  the held delta on exit; a write the caller cancels still lands. `completion_turn` opens
  its writer that way. `conversation.open_parts` replaces `open_tool_calls`: `OpenParts`
  tracks text and reasoning parts beside tool calls, `close_open_parts` writes a `text-end`
  or `reasoning-end` for each open part and a `tool-output-error` for each open call, and
  `close_logged_open_parts` reads the turn's log for a released turn. Section 9 states that
  a part takes `providerMetadata` from its start and that a delta or an end that carries it
  replaces it; the client's `reduceTurn` now keeps it, so a mark a host puts on a
  `text-end` survives a reload.

- assistant-core 0.9.0b9. `tasks.service.task_answer_is_due` replaces `has_active_task` and
  reads `ANSWER_DUE_TASK_STATES` (`pending`, `running`, `result_ready`), published beside
  `ACTIVE_TASK_STATES` on the task repository. The old private set counted `resuming` and
  left out `result_ready`: a tail asked after the completion turn's `done` waited while the
  runner had not yet completed the row, and a tail asked after the result and before its
  completion turn closed while a turn was still owed. A `resuming` row's completion turn is
  already writing, so a host's own open-log check covers it.

- assistant-core 0.9.0b8. `ConversationRepository.create` stores an empty name when the
  caller names none, and `DEFAULT_CONVERSATION_NAME` is gone. An empty name is the one
  sign of an unnamed thread, so a host gives such a thread its first title and never takes
  a stored placeholder for a name. A display fallback belongs to the client that shows it.
  Revision `2026_12_01_0007` clears the name of every thread named `New Conversation` or
  `New Conversation (<n>)`, the forms the earlier default stored; its downgrade changes
  nothing, as the cleared rows cannot be told from threads created unnamed.

## 2026-11-24

- assistant-core 0.9.0b7. `ToolRepetitionGuard.check_repeat` runs the identical-arguments rule
  alone for a host that answers a repeat itself: the held call is the second of its streak, it
  spends no call cap, and an escalated streak stops the run as `check` does. A host that holds
  every repeat builds the guard with no `read_only_tools`, so `check` counts only the caps.

- assistant-core 0.9.0b6. A digest of an elided tool result ends `<elided to control
  context size>` and no longer tells the model not to fetch it again: a host that holds
  the result answers a second identical read from it. `is_elided` reads whether a tool
  return holds a digest, so a host can tell a result the model still sees from one it
  does not.

## 2026-11-23

- assistant-core 0.9.0b5. `lifespan_checkpointer` runs `setup()` without the turn's
  checkpoint deadline: LangGraph's `CREATE INDEX CONCURRENTLY` waits for every older
  snapshot in the database, so a host that writes while it starts held the setup past 30
  seconds, the deadline cancelled the build and the app exited. A cancelled concurrent build
  leaves an invalid index that `IF NOT EXISTS` then skips, so the entry now rebuilds every
  invalid index of the three checkpoint tables with `REINDEX INDEX CONCURRENTLY`. The
  scripted helpers read a refusal by either error outcome: `refused_returns` replaces
  `retried_returns` and also holds a `CallRefused` result (`outcome="failed"`), and
  `tool_return_parts` holds neither.

## 2026-11-07

- assistant-core 0.9.0b4. pydantic-ai 2.66 streams three deltas a client sends back to rebuild
  the run's history: `data-model-settings-delta`, `data-tool-availability-delta` and
  `data-capability-load-delta`. The runtime keeps the history in its checkpoint and a client
  sends no history, so `PhaseStreamEmitter` drops the three events before the stream and no
  chunk reaches the event log. Revision `2026_11_07_0006` deletes the three from
  `conversation_events`, so a thread logged before the change replays without them.

## 2026-11-06

- Protocol 2.4.1, assistant-core 0.9.0b3 and `@veupathdb/assistant-client` 0.9.0-beta.2.
  Section 12.2 states that the values of `mode` belong to the assistant, and a mode it does
  not know is refused with `422`, as an unknown `phaseModels` id is; section 12.5 names the
  refusal. The `submit-message` example sends no `mode`, so a host that refuses an unknown
  mode accepts the page's examples as written. The client's `captured.json` is synced.
  veupathdb-mcp-conformance is unchanged at 0.9.0b1.
- Every package takes the PathFinder release line: assistant-core 0.9.0b2,
  `@veupathdb/assistant-client` 0.9.0-beta.1, veupathdb-mcp-conformance 0.9.0b1. No code change.
- assistant-core 0.9.0b1. pydantic-ai is 2.66.0, and the floor is 2.63.0. From 2.60 a tool
  retry is the call's own `ToolReturnPart` with `outcome="retried"` and an output retry is a
  `RetryFeedbackPart`; `RetryPromptPart` is deprecated. `vercel_adapter` marks a retried
  result corrected, as before. Pairing counts a retried return as an answer to its call and
  never as a duplicate of a later return on the same id, so a script that reuses one call id
  keeps its last request. Elision leaves retried returns and typed tool returns whole, and
  compaction digests a retried return as `retry: <reason>`. `models.scripted.tool_return_parts`
  holds no retried return, and `retried_returns` replaces `retry_prompt_parts`.

## 2026-11-04

- assistant-core 0.3.0b17. Raises authlib, dnspython, fastmcp-slim, joserfc, pyasn1, langgraph
  1.2.14, langgraph-sdk and opentelemetry-api to versions with a published fix, and holds
  minimatch at 11 in the workspace.

## 2026-11-02

- assistant-core 0.3.0b16. `build_model_settings` no longer sets
  `openai_send_reasoning_ids=False`. With it off, pydantic-ai sent an earlier
  reasoning item only as assistant text in think tags and never sent its
  `encrypted_content`, so each call of a run started without the model's own
  reasoning. pydantic-ai's default sends each reasoning item with its id and
  encrypted content, followed by the item it preceded. No history processor
  splits a `ModelResponse`: pairing and elision change requests only, and
  compaction keeps or drops a response whole.
  `tests/unit/models/test_reasoning_carry_over.py` reads the request body for
  OpenAI and for Anthropic, whose signed thinking blocks need no setting. On
  the live Responses API the request is accepted after elision, after
  compaction, after a response that holds only reasoning, and with reasoning
  items replayed a day after they were returned.

## 2026-10-31

- assistant-core 0.3.0b15 and assistant-client 0.3.0-beta.5. The offline
  `FakeEmbedder` computes its vectors in a worker thread with NumPy's
  `default_rng`, so a large batch no longer holds the event loop. The copy in
  veupathdb-mcp 0.2.0b60 is the same code.
- Protocol 2.4.0: `data-tool-approval` records the user's answer to one
  approval, as `{toolCallId, approvalId, approved, reason?}` with the
  `approvalId` as its `id`. `approval_answer_events` in `graph/approvals.py`
  builds one part per entry of `TurnStart.approval_responses`, and a host
  writes them after the answering turn's `start`, before the graph runs, so
  the part precedes the re-entered `tool-input-available` and no step opens
  before it. Both reducers keep it as a data part. No tool state of the AI
  SDK schema carries an answer while the call runs: `input-available` types
  `approval` as never, and `approval-responded` makes
  `lastAssistantMessageIsCompleteWithApprovalResponses` send the message
  again. A reader shows the answer of a running call from the part. The
  reference producer closes a turn that wrote `tool-approval-request` or
  `data-background-task-started` with `finishReason: "other"`, as section 6
  states and `open_message_of` reads; it wrote `stop`.
- assistant-core 0.3.0b14 and assistant-client 0.3.0-beta.4. The offline
  `FakeEmbedder` sums one seeded vector per word of a text, so texts that share
  words lie close and a title finds the text that holds it. One text still gives
  one vector, and the live embedder is unchanged. The copy in veupathdb-mcp
  0.2.0b59 is the same code.
- Protocol 2.3.0: section 9 states the `approval` a reduced tool part carries.
  The log holds no chunk for the user's answer, so both reducers read it from
  the outcome: `{id, approved: true}` on `output-available` and `output-error`
  of a call that asked, `{id, approved: false}` on `output-denied`, and none on
  the re-entered `input-available`, which the SDK's `uiMessageSchema` types
  without one. The client reducer dropped the approval from an approved call,
  and the runtime's reducer kept `{id}` with no `approved` on every state. The
  client's `ToolPart` types the field on the two outcome states, and
  `toTraceParts` keeps it.

## 2026-10-24

- assistant-core 0.3.0b13: `MessagesRepository.upsert_message` updates a row
  only when the conversation it names owns that row. A message id that names a
  row of another conversation leaves that row unchanged and raises
  `MessageOwnedElsewhereError`, a new `AssistantCoreError`. `write_turn_message`
  logs that refusal and returns `None`, as it does for a failed write, so the
  turn ends normally; the warning names the `message_id` and the `error` type,
  so a refusal reads apart from a database failure. A host that copies a thread
  keeps its writes inside the copy. `MessagesRepository.mark_turn_completed` is
  removed: nothing called it, and it wrote a row by id alone. The
  `MessageMetadata.turn_completed` field (`turnCompleted`) goes with it, since
  nothing writes or reads it; an old row that carries the key still parses,
  because the model allows extra keys. `CapturingModel`
  dumps the messages by alias, so a captured tool return carries the keys the
  model receives (pydantic-ai serializes a tool return by alias) instead of the
  field names. The request pool is sized by `db_pool_size` (2),
  `db_max_overflow` (10) and `db_pool_timeout_seconds` (30) on
  `RuntimeSettings`, where it was 5 and 10 in code. Every chat stream of a
  process listens on one shared connection (`conversation/listen_hub.py`),
  where each stream opened its own; when that connection drops, the hub
  listens again and wakes every stream to read what it missed, where a stream
  waited for good. A channel is registered only once its LISTEN succeeded, the
  hub connection asks the server for TCP keepalives (30 s idle, 10 s interval,
  3 probes), and a host closes it with `close_listen_hub()` at shutdown.
  `advisory_lease` takes an optional `engine`, so a host can hold its long
  leases on a pool of their own.
- assistant-core 0.3.0b12: `langgraph-checkpoint-postgres` 3.1.2 -> 3.1.3, the
  fix for CVE-2026-115883, and `langgraph-checkpoint` 4.2.0 -> 4.3.0, which 3.1.3
  requires. `langgraph` stays at 1.2.11, which accepts 4.3.0. The store now
  refuses a namespace label that is empty or holds a period on every read and
  delete, not only on a write, so such a label raises `InvalidNamespaceError`
  where it read nothing before. A checkpoint's pending writes return in
  `(task_path, task_id, idx)` order. A value that the serializer cannot rebuild
  from its constructor returns its stored payload instead of `None`; a pydantic
  model keeps its own fallback. No code in this package changes.

## 2026-10-23

- assistant-core 0.3.0b11: every line the runner writes about a durable task
  names it. `run_durable_task` binds `task_id`, `conversation_id`, `tool_name`
  and the owner `mark_running` now returns (`RETURNING user_id`) around the
  rest of the call, and `settle_unfinished_task` binds the same keys from its
  row, so the `durable tool failed` line, the settle lines and the completion
  turn carry them. The body's lines carry `site_id` from the turn context. The
  completion turn's lines no longer pass `thread_id`.

## 2026-10-22

- assistant-core 0.3.0b10: `single_agent_graph` takes a `SingleAgent` (the agent
  factory, the deps builder, optional `UsageLimits`, optional `TypedReply`). A
  typed reply runs as the output type; the node drops every chunk of its output
  tool, refused or accepted, and every text chunk the model streams, and writes
  the text the host renders from the accepted reply. A
  check on the reply is an `after_output_validate` hook. A run stopped at a
  usage limit ends on the emitter's `error` chunk, keeps the thread history and
  is charged what it spent. `settled_history` keeps a tail whose request returns
  every call of the response before it. One decision is new: a one-agent reply
  can be typed, and its turn can be bounded.

## 2026-10-18

- assistant-core 0.3.0b9: `stop_turns_and_wait` cancels the chat job of a turn no worker
  has started (`close_queued_turn`, `tasks/maintenance.py`) and closes that turn as a
  stopped one (`data-turn-stopped`, `finish` with `other`, `done`), so a new message waits
  only for a turn a worker runs. A job a worker holds is left to its worker.
- Protocol 2.2.1: a turn suspended on an approval closes with `finishReason:
  "other"`, and a `start` that names the open message continues it from the
  cursor before its first `start`. `open_message_of` keeps that cursor, so a
  snapshot's `openMessage` replays the message whole after an approval.

## 2026-10-17

- Protocol 2.2.0: `data-tool-summary` `status` `corrected`. The emitter writes
  one after every `RetryPromptPart`, the reason as its summary, so a call
  handed back to the model reads apart from a call that failed. A tool that
  refuses a call as a failed call, to spend no retry, raises `CallRefused`, and
  `MarkRefusedCalls` carries the same summary on that call's result. The client reads an `output-error` call whose line says `corrected`
  as a `corrected` row, and a call that answered never as one.

## 2026-10-09

- A stalled job the sweep or a stop releases is failed and deleted in one call,
  so its row does not keep the request and the sign-in token it carried. The
  host's worker deletes every other job when it reaches a final state.

- Protocol 2.1.0: `data-turn-withdrawn`. A run that raises `ModelDeclinedError`,
  or a bare `ContentFilterError`, is a decline: the emitter writes the part,
  naming the prompt that opened the turn, before the `error` chunk, because the
  AI SDK stops reading a turn at its `error` chunk. A host words the notice by
  raising `ModelDeclinedError` itself. The one-agent graph never advances its
  history past a run that raised, so the prompt is not sent again. The client's
  snapshot reduction drops the prompt the part names and shows the turn as the
  part alone, and a withdrawn turn closes its open work as failed. A turn that
  resumes a parked call withdraws its run alone: its part names no prompt.
  `assistant-core` is 0.3.0b5 and `@veupathdb/assistant-client` is
  0.3.0-beta.2.

- pydantic-ai is 2.54. Its packaged profile knows that Claude Sonnet 5.5 and
  Opus 5.5 are never forced to a tool, so `models.claude_profiles` keeps only
  the Claude Haiku 5.5 entry, which 2.54 does not know: adaptive thinking at an
  effort, thinking when the request does not set it, no budget and no sampling
  settings, a JSON schema output. A `before_model_request` hook now changes only
  the request, so `StableInstructions` writes each system note to the run's
  history through `RunContext.messages`. `assistant-core` is 0.3.0b4.

## 2026-10-08

- A host prices its own models. `pricing.install_model_prices` puts a host's
  `HostModelPrice` rows (input, cache read, cache write and output per 1M tokens,
  and the prices a prompt over a size pays) ahead of the packaged `genai-prices`
  snapshot for every price reader of the process, and `reset_model_prices`
  restores the snapshot. `cost_for_run` returns the per-request cost sum
  pydantic-ai accumulates before it prices summed tokens, so a long-prompt price
  holds per request. `models.claude_profiles.ClaudeProvider` lays the measured
  request surface of Claude Haiku, Sonnet and Opus 5.5 over the packaged
  pydantic-ai profile: Haiku 5.5 thinks adaptively at an effort, and Sonnet and
  Opus 5.5 are never forced to a tool. One decision is new: a host prices its own
  models, and a run costs the sum of its requests.

## 2026-10-06

- Every response has an output cap. `build_model_settings` sets `max_tokens` to
  32,000, and to 64,000 at `xhigh` and `max`, where the reasoning counts against
  the cap; 64,000 is the smallest output limit of a served model. A model that
  loops inside one response used to stream to its own limit, because the request
  timeout ends a silent stream and not one that keeps sending. Anthropic received
  pydantic-ai's 4,096 default before, and now receives the same cap.
  `assistant-core` is 0.3.0b2.

## 2026-10-05

- A section update reaches the model as a system note.
  `StableInstructions.before_model_request` sends each kept update as a
  `SystemPromptPart` in place, the same way on every request, so a model never
  reads it as a new message from the user; OpenAI receives it in the system role,
  and a model without inline system prompts receives pydantic-ai's tagged text.
  `section_update(sections)` is the one text an update carries:
  `SECTION_UPDATE_LEAD`, which says it is no message from the user, then the
  sections separated by a rule line. `is_section_update` and `briefing_now` read
  it in either voice, and compaction carries it in either. The scripted model
  declares inline system prompts, so its scripts read the history OpenAI reads.
- A note is valid only in the run that sent it. A note names its run in
  `dynamic_ref`, and each request drops the section notes of earlier runs: a new
  run's instructions already hold every section as it stands, and a note of an
  earlier run would contradict them.

`assistant-core` is 0.3.0a25.

## 2026-10-04

A deployment can run a model at its highest effort.
`assistant_core.platform.types.ReasoningEffort` adds `xhigh` and `max`, so
`phaseReasoning`, `PhaseOverrides`, the task row a completion turn reads back
and the lead-usage part's `reasoningEffort` all take them.
`models/settings.py::build_model_settings` sends `low` to `xhigh` as
pydantic-ai's unified `thinking`. The unified setting stops at `xhigh`, so
`max` is `openai_reasoning_effort` on an `openai:` model, which the Responses
API reads before `thinking`, and `thinking="xhigh"` on every other provider.
pydantic-ai sends `openai_reasoning_effort` whatever the model's profile says,
so a deployment pairs `max` only with a reasoning model. `PROTOCOL.md` and the
TypeScript client name no effort value and are unchanged.
`assistant-core` is 0.3.0a22.

- `elide_consumed` digests consumed tool returns in whole blocks of
  `ELIDE_BLOCK` (8). With `n` calls in the history, the oldest
  `((n - KEEP_RECENT_TOOL_PAIRS) // ELIDE_BLOCK) * ELIDE_BLOCK` call ids are
  eligible, and none while that is zero. Each request between two block edges
  is the request before it plus the new messages, unchanged, so a provider's
  prefix cache can read the earlier request back; only a block edge rewrites
  an earlier message. The digest text, the size floor, pairing and idempotence
  are unchanged.
- `assistant_core.platform.observability.ReasoningEffortOnSpan` is a capability
  that writes each model request's reasoning effort on its `chat` span as
  `gen_ai.request.reasoning_effort`, which a tracing backend reads as a model
  parameter. It reads the merged settings before the model prepares them:
  `openai_reasoning_effort` when set, because the provider reads it before
  `thinking`, else a `thinking` level. A bool or absent `thinking` writes
  nothing. pydantic-ai's instrumentation is the outermost capability and opens
  the span before the handler chain, so the span in force is the request's
  own. A host adds the capability to each agent it builds; the runtime adds it
  to none.
- `capabilities.stable_instructions.StableInstructions` holds each instruction
  section a run reads to the text the run first read, so every request of a run
  reads the same instructions. A section a tool call changes is sent after that
  call's result, as content after the tool's return: `SECTION_UPDATE_LEAD`,
  then each changed section as its own item; a section that stops rendering is
  named as no longer applying. A new run reads every section as it stands.
  `briefing_now(instructions, messages)` is the briefing a model reads after
  those updates, each updated section in its place.
- `capabilities.allowed_tools.AllowedTools` keeps every function tool on every
  request and passes the tools no rule withholds as a `ToolOrOutput` choice,
  which reaches OpenAI as `allowed_tools`. The scratchpad toolset no longer
  filters its tools: `scratchpad.toolset.withhold_scratchpad_tools` is the rule
  that withholds every tool but `note` while the thread holds no note, and a
  read tool after two consecutive calls; it reads no notes for a request that
  carries no scratchpad tool. A withheld tool a provider lets the model call
  anyway is refused before it runs.
- `capabilities.stable_instructions.is_section_update` tells a section update
  from the user's words. The scripted model's `user_texts` and `current_turn`
  read no user message and start no turn at one, and compaction carries every
  section update of the compacted messages whole after its digest, never as
  something the user said.
- `models/capture.py` writes a request's settings through
  `pydantic_core.to_jsonable_python`, so a `tool_choice` the gate sets is
  captured as data.

`assistant-core` is 0.3.0a23.

## 2026-09-28

Tracing is the runtime's, installed once per process.
`assistant_core.platform.observability.install_observability` reads the
standard `OTEL_EXPORTER_OTLP_*` variables and nothing vendor-specific; without
an endpoint it installs nothing and returns `False`, and with one it installs
the tracer provider, `Agent.instrument_all` with the host's `include_content`,
the two httpx distributions, and SQLAlchemy when the host passes an engine.
The protocol must be `http/protobuf`. `traced(TraceScope)` opens one root span
per turn and stamps `session.id` and `user.id` on every span beneath it, so a
backend groups a turn's model calls, tool calls and cost under the conversation
and the researcher; `current_trace_id` gives the host the id its message row
records. `PricedSpanExporter` copies pydantic-ai's `operation.cost` onto
`gen_ai.usage.cost`, so the exported cost is the one the runtime metered and no
backend price table is needed. The durable runner runs each durable body under
its own root span on the same session. A host that runs turns in a worker
installs tracing there; a host that installs it only in its API process traces
no model call.

A compaction whose replacement notes exceed the token ceiling is refused whole
with `CompactionOverBudgetError`, and the notes it would replace stay. The set
was trimmed from the oldest replacement before, which dropped notes the
compactor's own validator had accepted.

`assistant-core` is 0.3.0a21.

## 2026-09-27

The repetition guard stops a run only on a call the model made after it read
the warning. `ToolRepetitionGuard.check` takes `run_step`, a required keyword,
and `RepetitionGuard.wrap_tool_execute` passes `RunContext.run_step`, which
every call of one model response shares. Each rule records the step of its
first refusal, per tool for a cap and per streak for identical arguments, and
escalates only when a later step refuses again; the other calls of the warned
response get the warning. Before this, a response with ten parallel calls to a
tool capped at eight got the warning on the ninth and the stop on the tenth.
The guard names the rule that stopped the run in `stopped_rule` beside
`stopped_call_id`, so a host can word a cap stop apart from a repeat stop.
`assistant-core` is 0.3.0a20.

## 2026-09-24

Every monthly usage row names who paid. `assistant_core.platform.types.PaidBy`
is `deployment` or `user`; `quota.accumulate` takes `paid_by` with no default
and refuses an unknown value before it writes, and the upsert keys on the user,
the application, the period and the payer. `quota.get_current` counts
deployment-paid rows only, and `quota.get_period_totals` reads one payer's spend
for the period. Revision `2026_09_24_0005` adds `monthly_usage.paid_by` as NOT
NULL, moves every existing row to `deployment`, drops the column default, adds
`ck_monthly_usage_paid_by` and swaps the unique key for
`monthly_usage_user_app_period_payer_key`. The wire is unchanged:
`data-turn-usage` states what a turn cost whoever paid, and no monthly summary
crosses it. Released as assistant-core 0.3.0a17.

## 2026-09-22

A sub-agent step carries its return. `SubAgentStepPayload.result` holds the tool's
return in JSON form, capped by the emitter, beside the one-line `resultSummary`;
the TypeScript client reads it into the merged item's `output` and the trace row.
Released as assistant-core 0.3.0a16 and assistant-client 0.3.0-alpha.5.

## 2026-09-21

The lead-usage part states the reasoning effort the lead ran with.
`conversation/stream_parts/agent_topology.py::LeadUsagePayload` carries
`reasoningEffort`, one of `none`, `low`, `medium` and `high`, and
`lead_usage_event` takes it as a keyword that defaults to None, which means the
run states none. The sub-agent parts are unchanged. The kind is not in the
protocol's vocabulary, so `PROTOCOL.md` and the TypeScript client are untouched:
an assistant with a lead topology registers the kind itself, and the client
reads the payload field by field. Released as assistant-core 0.3.0a15.

## 2026-09-18

A turn's memory retrieval issues one search per ranked kind at once.
`memory/retrieval.py::retrieve_relevant_memories` reads the listed kinds first
and then gathers the searches, so the turn waits for the slowest ranked
namespace instead of the sum of them all; the answer is unchanged, because the
dedup against the listed keys, the scope filter and the hybrid ranking all run
over the collected hits. One embedding for several namespaces is not available
to a caller: the store's `asearch` takes a query string and no vector, and a
namespace prefix search cannot hold a separate budget per kind. The searches
still cost one embeddings request per turn, not one per kind, because
`AsyncPostgresStore` embeds the operations that are in flight together in one
call; that request carries the same query text once per ranked kind, so the
embedding tokens are billed per kind. The listed read stays out of that batch:
a batch that holds a query embeds before any SQL and fails every read in it,
the query-less listing included. An unreachable embedding backend therefore
answers the listed kinds and nothing for the ranked ones. A search that raises
for another reason still fails the whole retrieval. Released as assistant-core
0.3.0a14.

## 2026-09-13

Input screening is one model judgement. `capabilities/injection_judge.py`
states what a prompt injection is and runs an agent with no tools and no
history over one text, clipped to 30000 characters; the host names the model
and writes the paragraph that says what a normal message looks like in its
product, and the verdict's confidence is the risk score the refusal carries.
The call is bounded by a 20 second
timeout the runtime owns, so a provider that stops answering fails the turn in
seconds. The turn's boundary runs the Unicode scan first and the judge second,
and `capabilities/tool_result_screen.py` puts the same judgement in front of a
tool source's result, replacing an injected one with a fixed sentence and
caching verdicts by the digest of the whole text in a bounded LRU. A tool
result is read whole: it is cut into windows of 30000 characters, the windows
are judged together, any injected window withholds the result, and a result
that needs more than eight windows is withheld unjudged, because a boundary
that cannot read a text does not pass it. The ONNX classifier, the `screening`
extra, the phrase whitelist that let short affirmatives past that classifier
and the session-exit hook the ONNX destructors needed are all gone, and so is
the decision that recorded the hook. `tests/fixtures/injection_corpus.jsonl` is
the 88 labelled messages, and the opt-in `live_judge` test is the acceptance
run over them. `assistant-core` is 0.3.0a12.

A durable call leaves a `background_tasks` row only for a job the queue
accepted. The decorator writes the row first, because the worker reads it by
the id the payload carries and marks it running at once, and it removes the
row through `discard_background_task` when the defer raises or is cancelled,
under `asyncio.shield`, so nothing is deferred and nothing is left behind.
Before this, a refused defer left a `pending` row no worker held and no sweep
settled, because the sweep releases jobs and that row has none, and
`has_active_task` answered `True` for that thread for good. The removal is a
`DELETE` on a `pending` row only, since a row that ran owns chunks and
progress rows that name it with `ondelete="CASCADE"`, and a removal that fails
rides the queue's own error as a note rather than replacing it. The
`DurableDeferral` and the `data-background-task-started` chunk are still
written after the defer returns, so a caller is told about a job that exists.
`assistant-core` is 0.3.0a11. What this does not reach is a process that stops
between the row and the defer, which is
[a pending task row the queue holds no job for](backlog/a-pending-row-the-queue-holds-no-job-for.md).

Each read of the durable event tail owns its cursor, its headers and its abort
signal. `DurableChatTransport` opens the tail itself rather than through the
SDK's reconnect helper, so two reads on one transport no longer share one
resume flag and one request record: a read the SDK supersedes leaves the read
that replaced it its message filter and its chain across tail boundaries, and
hands on no turn of its own. A chain ends where its signal has already fired,
instead of opening a tail the fetch refuses and throwing that refusal into the
reader, and a turn held by a read whose signal fires after the hold is dropped
rather than adopted, because the body that carries the rest of that chain
errors with the signal.

The SDK seeds a resumed read with no message, so a resumed tail replays the
open message whole and the prefix it repeats reaches the reader as one write; a
read that dropped the frames the client already holds would rebuild that
message without them. For the same reason a prefix that ends before the cursor
the client holds is dropped rather than written: a rebuild from less than the
client has deletes parts a page already shows. The peer range on the SDK is the
major whose resumed read starts empty, because the range's earlier half seeds
that read with the held message and turns the same replay into duplicated
parts. `resumeDurableThread` keeps the rule that a thread holds each id once:
the SDK appends a rebuilt message when the id it names is not the thread's last
one, so the rebuild takes the place of the entry it repeats, and a turn the
thread already opened is not opened a second time. The repeated entry stands
until the read that rebuilt it ends, which for a parked durable task is the
rest of that task's run, so a thread whose open message is not its last entry
shows that message twice for as long as the read lasts.
`@veupathdb/assistant-client` is 0.3.0-alpha.4.

## 2026-09-12

The turn that answers a durable call runs under the state that call carried.
The body ran inside `restore(...)` and the completion turn opened after that
block closed, so every tool of the answering turn read an empty host context: a
deployment that carries a credential had the turn's first call refused, and a
durable tool the turn started captured nothing. `_answer_and_settle` now holds
the carried scope around the completion turn on all four paths that open one,
and the stalled-job sweep reads the carried state back off the job's payload
through `StalledDurableTask`, which keeps it as JSON because only the host's
own state type validates it without dropping its fields. One job therefore
enters `restore` twice, once around the body and once around the turn.

One sweep at a time releases one job, and a half-done settlement is finished by
the next. `_release_job` holds `assistant_core.platform.lease.advisory_lease`,
a session-level database lock on a connection of its own, across the settlement
and the `finish_job` after it, because the sweep is periodic and holds no job
lock: without it a second pass re-entered a settlement whose row was still
active across a whole completion turn and opened a duplicate turn on the same
thread, once a minute. The lock is the connection, so a settler that stops
releases it. `settle_unfinished_task` now reads the row into three cases: a
closed row has its parked call answered again and writes nothing else, an open
row that recorded a result announces `data-task-completed` and delivers it, and
an open row that recorded nothing fails with the reason. Every step of a
settlement before the job is released is safe to run twice.

A memory kind can be listed instead of ranked by similarity.
`retrieve_relevant_memories` takes one `RetrievalScope`, the five values a
caller states together: `kinds`, `always_kinds`, `keep`, `top_k` and
`always_top_k`. A kind named in `always_kinds` is listed and not searched: the
newest `always_top_k` of it that the scope admits come first, and the
similarity ranking over the remaining kinds follows with its own `top_k`
slots, so a listed kind never crowds the ranking out and neither half falls
back on the store's own row limit. A kind named in both sequences is listed
once. A standing preference is short and rarely resembles the request that
should apply it, so ranking it by similarity dropped it below the kinds that
do; listing its kind does not.

A tool has a per-run call budget, not only a repeated-arguments rule.
`ToolRepetitionGuard` takes `call_caps`, a tool name mapped onto the most
calls one run may make to it whatever the arguments. The call past the cap is
refused with a message naming the tool and the count and asking for a report
of what the tool has returned so far, and the second call past the cap ends
the run through `stopped_call_id`, as the identical-arguments escalation does.
The count is a budget and no intervening call resets it. `CALL_CAP_MARKER`
opens that refusal and `REPETITION_MARKER` the other, so a captured run tells
the two apart. Before this, a run could read one tool without bound as long as
it retyped its arguments. `assistant-core` is 0.3.0a10.

The stalled-job sweep settles a durable task, not only a chat turn.
`release_stalled_jobs` releases every job no live worker holds, and it now
reports the released `durable:<tool>` job through the door the worker's own
failure path uses: `settle_unfinished_task` answers a task that already
recorded an outcome with it, fails a task that recorded none with the reason
the released job carries, and opens the completion turn either way. The
released job's reason is worded for the work it was doing, so a durable task
reads "The worker running this task stopped". Before this, a killed worker left
its `background_tasks` row in an active status for good, so `has_active_task`
answered true for ever, the thread reopened as work in progress and the tasks
rail spun with nothing coming. `assistant-core` is 0.3.0a9.

A snapshot says whether a turn is running. `AssistantClient.snapshot` answers
`turnInFlight` beside `messages` and `cursor`, true when the last chunk of the
snapshot is a prompt envelope, which is the shape a snapshot takes while a turn
the host has not terminated is running. Section 4 of `PROTOCOL.md` states the
rule the fact serves: such a reader opens a tail from the snapshot's cursor,
and a `204` there means the turn ended without writing, so the snapshot stands.
A client that followed `openMessage` alone read a running turn as an idle
thread, because a running turn's snapshot ends at its prompt and names no open
message. PROTOCOL 2.0.1.

## 2026-09-11

A host serves three endpoints and starts a worker from this repository alone.
`docs/knowledge/conventions/embedding-the-runtime-in-a-host.md` names, for each
endpoint `PROTOCOL.md` specifies, the runtime call that serves it, the ten
steps a chat handler runs in order, the seven installs a worker makes before
its first job, and the seven refusals a host maps onto status codes. The write
path reads a thread it did not create through `get_owned_conversation`, so a
turn is refused before it is written onto a thread another account holds, and
a unit test resolves every name the page prints, so a page that outlives a
symbol fails here rather than in a host.
`packages/assistant-core/README.md` states what the distribution is and points
at both.

Which assistant answers a turn is the runtime's rule.
`assistant_core.registry.assistant_for_turn` is the rule with no database in
it, `resolve_turn_assistant` reads the thread's row and applies it, and
`AssistantMismatchError` carries the requested and the existing id. A thread
never changes assistant, and the status code that refusal is rendered as is the
host's.

The data-part table is checked against the builders something here calls, not
against the registry alone. `data-scratchpad-updated` is a core kind, because
the runtime's own scratchpad tools emit it. `data-lead-usage`,
`data-sub-agent-call` and `data-sub-agent-step` are not: nothing here emits
them and they describe one agent topology, so they moved to
`assistant_core.conversation.stream_parts.agent_topology`, which an assistant
with a lead and sub-agents registers itself. Section 6's rule for closing a
part that carries its own state names no kind now, because it holds for any
such part. PROTOCOL 2.0.0.

An assistant declares what a turn opens with and what a stopped turn undoes.
`AssistantSpec.turn_prologue` runs before the graph and answers a token the
runtime never reads; `AssistantSpec.turn_cancel` receives that token on a turn
the user stopped. Both default to a no-op, so a driver calls them
unconditionally and an assistant that owns no state outside the thread reads
nothing per turn.

The runtime records its own instruments. `assistant_core.platform.metrics`
holds five turn series and six event-stream series, and each is recorded by the
code that observes the event: the chunk writer times the turn it writes, the
turn's message carries its tokens, and one SSE subscription counts its own
frames and says how it ended. `install_meter_provider(provider)` names the
provider the instruments are built on, and a process that installs none records
on the global metrics API, which is a no-op sink until something configures it.
A test that reads points owns its provider, so what one suite records is not
what another reads.

The write-through store and the fire-and-forget spawner are the runtime's.
`assistant_core.platform.store.WriteThruStore` caches an entity and writes its
row outside the caller's turn, retrying a write that failed on the transport;
`assistant_core.platform.spawn.spawn` holds every task it schedules until the
task finishes, and closes a coroutine handed to it outside a loop. `tenacity`
is a declared dependency, because the store retries.

A tool server declares its hints under the namespace its own deployment names.
`assistant_core.mcp.untrusted.DEFAULT_MCP_META_NAMESPACE` is
`org.veupathdb.assistant`, `install_mcp_meta_namespace` names another for a
process and `reset_mcp_meta_namespace` puts the default back, and the
conformance suite takes the namespace from its runner as
`--mcp-meta-namespace`, so a server annotated for its own deployment is
reported on what it declared instead of as a server that declared nothing. One
decision is new: the tool-hint namespace is a value a deployment names.

The runtime states the shape of a memory kind and no longer its set.
`MemoryValue.kind` is a non-empty snake_case string, which is what the store,
the retriever and the tombstone index always took, and `MemoryKind` is gone.
An assistant declares the kinds it publishes on `AssistantSpec.memory_kinds`
and serves them itself, so a second consumer adds a kind in its own code and
its memories cross the wire like any other. The runtime's own scratchpad names
no kind either: `build_scratchpad_toolset(promoted_kind=...)` states the kind a
promoted note is written under. The wire document is unchanged:
`PROTOCOL.md` names no memory kind, and the memory payload the runtime writes
has always carried the kind as a string. PathFinder declares its five kinds,
`gene_set`, `strategy`, `preference`, `knowledge` and `case`, in its own
schema, and regenerates its TypeScript types, because the generated union is a
string until the host narrows it.

`AdmissionRecord.credential_mode` is a non-empty snake_case string too. The
runtime interprets one value, `NO_CREDENTIAL`, under which a source is never
asked for a credential; every other mode reaches the host's credential callback
with the whole record, so a deployment admits a source under a mode it names
itself and no release adds a word the runtime ignores. PathFinder declares
`veupathdb_user` in its own admission configuration, where it already sits, and
its callback keeps matching on it.

The memory draft's field descriptions are the tool schema a model reads, so
they name a short recall-friendly title and optional retrieval tags and no
example from any domain. A deployment that wants its own examples writes them
on its own memory tool, beside the scratchpad guidance it already supplies.
PathFinder puts its title example, its tag vocabulary and its note about the
site id on its `remember` tool.

`retrieve_relevant_memories` takes a `keep` predicate in place of `site_id`.
The runtime searches, withholds what the writer marked not auto-retrieve,
scores and ranks; which memories are in scope is the caller's rule, so the
decision that keeps `siteId`, `mode` and `phase` on the generic turn state is
true of the code again: the runtime carries the three and branches on none.
PathFinder passes the predicate at its one call site, keeping today's rule that
a memory of another data host is out of scope.

The queue durable tool jobs run on is named by the host.
`install_task_app(app, durable_queue=...)` carries it, `durable_task_queue()`
answers it, `worker_queues()` replaces `WORKER_QUEUES`, and the runtime's
default is `durable`, which says what runs on the queue and names no product.
An operator reading a queue dashboard reads a name for the work, and a
deployment keeps a queue it already runs by naming it. PathFinder declares
`verification`, the queue its jobs are already on, and drains nothing.
`assistant-core` is 0.3.0a7, `veupathdb-mcp-conformance` is 0.1.3 and
`@veupathdb/assistant-client` is 0.3.0-alpha.2.

The conformance suite takes its bearer minimum from the runner.
`--mcp-bearer-minimum`, with the `MCP_CONFORMANCE_BEARER_MINIMUM` fallback the
other options have, states the shortest secret the deployment under test
admits; the default is 32 and a target is refused a credential shorter than the
minimum it states. The report's redaction floor stays half the suite's own
default, so a relaxed target cannot lower it. A third-party server now runs the
admission suite against its own bearer policy. PathFinder passes
`--mcp-bearer-minimum 32` when it moves the tag, which is the value it was held
to before.

`assistant_core.platform.pydantic_base` publishes `computed`, a computed field
a type checker reads as the value it computes. A `@computed_field` stacked on
`@property` is a decorated property, which mypy refuses and which reads as a
bound method without the `@property`; `computed` wraps the property itself, so
the attribute is typed as its value under both checkers and serializes like a
field. `assistant-core` is 0.3.0a6.

A test run that imported the ONNX Runtime leaves on pytest's own status. The
runtime aborts in its static destructors at interpreter shutdown, which turned
a green unit run into exit 134 in most runs on one machine, and CI reads the
exit code. The suite's `pytest_sessionfinish` hook is the outermost wrapper
around the session, so it runs after the summary is written; it flushes both
streams and exits with the status pytest computed, and a failing run still
fails. One decision is new: the test process exits with pytest's status before
the ONNX destructors run.

## 2026-09-10

Three backlog items are closed and the backlog is empty. A tool source an
assistant declares as optional and the deployment does not admit is now
reported once, at INFO, naming the source id the deployment admits by. The set
that answers the question remembers what it has already said is absent, so a
host that installs one set for the process reads one line however many turns
resolve it, whatever local names the assistants gave that source; a source
declared required keeps its warning and its refusal on every turn. `assistant-core` is 0.3.0a5.

The conformance suite holds its credentials in `SecretStr`. A check that errors
renders a mask where pytest used to shorten the value, so there is nothing for
a report to match on, and `redact` now takes out every run of a credential
sixteen characters or longer, wherever in the text it sits, so a shortened
value cannot carry one either. Sixteen is half the shortest secret a deployment
admits, so a run that long is the credential and not prose, and the suite's own
name survives a report. The suite refuses a bearer shorter than that secret
before it opens a session, because no deployment could admit one, and an empty
option reads as no bearer at all. `__version__` reads the distribution's own number
instead of a second literal that had already drifted from it.
`veupathdb-mcp-conformance` is 0.1.2.

`scripts/check-knowledge.mjs` resolves a citation of another repository. A
prefix names a checkout beside this one, a path that checkout does not have
fails, and a citation is reported as unverified when there is no checkout to
read. A citation written without the space after the colon fails on its form
rather than passing unread. Three repositories share the script and its test; `ai-wdk-mcp` carries
neither a bundle nor a scripts directory.

The last two duplications the placement sweep left are decided rather than
removed. `CamelModel` stays written in `assistant_core/platform/pydantic_base.py`
and in `veupathdb/model.py`, and the testcontainers Postgres fixture stays
written in each repository's own conftest: the two distributions may not depend
on each other, and a third distribution for a twenty-line base class and a test
fixture is a pin, a tag and a CI lane every consumer pays for one class. One
decision is new: the camelCase model base and the test-database bootstrap are
written per distribution. It records what a drift between the two `CamelModel`s
would cost, and names the embedder drift gate the consuming application already
runs as the shape to copy if that ever happens.

## 2026-09-09

The durable-task subsystem moved in whole. `assistant_core.tasks` holds the
`@durable_tool` decorator, the declaration registry, the payload, the progress
emitter, the runner, the completion turn, the task service and read queries,
and the stalled-job release. `background_tasks` and `task_progress` joined the
chain as revision `2026_09_09_0004`, `OWNED_TABLES` is ten names, and the
host-table contract is now `users` alone. The baseline no longer creates
`conversation_events.task_id`'s foreign key; the fourth revision adds it after
creating the table it points at.

`procrastinate` is a dependency of this package, and the application it runs on
is not: a host builds it and calls `install_task_app`. Three more seams carry
what the runtime cannot know: `install_worker_context` builds the turn context
a body reads, `install_completion_turn` drives the turn a finished task opens,
and `install_durable_job_context` carries state the worker cannot re-derive, so
no product's credential is named here. `assistant_core.tasks.names` declares
the queues and the two job names a host wires.

The three strings that had to match became one value.
`declare_durable_tool` returns a `DurableTool`; the decorator and the body
registration take it, and `register_durable_jobs` derives the procrastinate
job. A registration naming an undeclared tool is refused at import with a
sentence that says what to pass.

`release_dead_turn` came with the queue, so the `release_dead_turn` argument
of `stop_turns_and_wait`, `stop_turn_before_delete` and `cancel_active_turn` is
gone; a stop releases the job itself. `assistant_core.registry` grew
`install_assistant_registry`, because the completion turn resolves a thread's
assistant with no request to read one from.

Nothing on the wire changed. `data-background-task-started`,
`data-task-progress` and `data-task-completed` are built by the same three
functions, the coalescing rule is five percentage points or ten seconds, the
suspended turn still ends with `finishReason: "other"`, and
`assistant-client-ts`'s `durableTask.test.ts` passes unchanged.

Two decisions are new: the runtime defers onto the host's queue; a durable tool
is declared once. `The runtime owns its task tables` is stable, and the
durable-task convention this bundle now carries came from the consuming
application's own instructions.

The credential a host carries onto a worker is now typed. `DurableJobState` is
the model a host subclasses, `CarriedSecret` is the field type that masks
itself in a repr, and `install_job_payload_redaction` keeps the value out of
the queue's own log lines, so no host filter matches on a product's key name;
it names the worker's own logger and `setup_logging` attaches it again, so
neither call order leaves the line unscrubbed.
The heartbeat moved with the window that reads it:
`assistant_core.tasks.heartbeat` writes the beat, `RuntimeSettings` carries
`worker_heartbeat_interval_seconds` and refuses a beat too slow for
`worker_dead_heartbeat_seconds`. Each installed seam grew a `reset_*` in its
own module, so a test installs and resets through the public surface.
`assistant_core.tasks.chat_turn` publishes the two fields the stalled-job
sweep reads out of a host's chat-turn payload.

The scratchpad moved in whole: `assistant_core.scratchpad` holds the note
models, the ids, the notebook that opens one session per call, the nine tools,
the toolset that hides what an empty scratchpad cannot use and breaks a read
streak, the rendered index and the compaction run.
`assistant_core.persistence.repositories.scratchpad.ScratchpadRepository` owns
the rows, including the fork copy and the revert cut, so a host never writes a
statement against the runtime's tables. `scratchpad_notes` and
`scratchpad_compactions` joined the chain as revision `2026_09_09_0003`, and
`OWNED_TABLES` is eight names.

Two seams keep the product out. `render_scratchpad` takes a
`ScratchpadGuidance` of two strings, so what the model is told to write down is
the host's sentence and the runtime's default is empty. `compact_scratchpad`
takes the compactor agent, so no model id and no rewriting instruction lives
here; the runtime keeps the gate, the input rendering, the token trim, the cost
and the transaction. A failed compaction run now reaches the caller instead of
being swallowed twice.

The tools no longer name another distribution's tool-error type: a turn with no
thread returns `ScratchpadUnavailable`, the same three fields under the same
`NOT_FOUND` code. `data-scratchpad-updated` is unchanged; the runtime already
built that chunk and now owns what emits it.

Two decisions are new: the scratchpad is the runtime's and the coaching is the
host's; the compactor agent is supplied by the host.

The scratchpad seams took their review round:

- `ScratchpadGuidance` carries a third string, `promote`.
  `build_scratchpad_toolset(guidance=...)` appends it to the description of
  `promote_to_memory`, which is the text the model reads when it decides what
  is worth keeping. An empty string appends nothing.
- `compact_scratchpad` takes a factory for the compactor agent rather than a
  built one, and calls it once after both ceilings are read. A host builds an
  agent per compaction, not per turn.
- The read-streak filter is private again as `_read_tools_to_hide`. Its only
  caller is the toolset's own prepare step, and the behaviour is proved through
  the tools a turn is offered.

The runtime took the budget, the ownership rule and the stop protocol.
`assistant_core.quota` counts spend per user per application into
`monthly_usage` and reports a period snapshot against a limit the caller
supplies; `assistant_core.pricing` reads one headline price pair from the
packaged snapshot, at an instant the caller may name. `assistant_core.conversation.authz` answers ownership as
user plus application, over a `ConversationLookup` protocol whose one member is
`get_by_id`. The generic `ConversationRepository` that creates, reads, lists,
renames, dismisses, restores and deletes a thread satisfies it, and so does a
host's own store.
`assistant_core.conversation.cancellation` writes the stop row the running
worker polls, and takes `release_dead_turn` from the host because the runtime
owns no job queue. The refusals are `AssistantCoreError` subclasses in
`assistant_core.errors`, so no HTTP status is named here.

`chat_turn_cancellations` and `monthly_usage` joined the chain as revision
`2026_09_09_0002`, which no-ops on a database whose host chain built both and
refuses one that holds only one of them. `OWNED_TABLES` is six names now, and
each revision freezes the tables it created in its own `CREATES`, so the two
stay reconciled by a test rather than by one shared literal that history would
have to follow.

Three decisions are new: the runtime counts the cost and the host sets the
limit; ownership is answered here and the status code is the host's; a stop is
a row and the host releases the job.

The runtime got a migration chain of its own: `assistant_core/alembic/`,
the version table `alembic_version_assistant_core`, and
`assistant_core.migrate.upgrade_head(connection)` for a host that runs it
beside its own on one connection. The baseline asks the inspector before it
builds, so a database whose host chain already created all four tables is
stamped by running the chain rather than by hand; a database holding some of
them is refused by name, and the baseline never downgrades. `OWNED_TABLES` and
`include_object` in `assistant_core.migrate` are the four names and the
autogenerate filter that keeps a host's tables out of this chain's revisions.

Three decisions are new: the runtime ships its own migration chain; the
runtime owns its task tables and `users` is its one host-table contract
(proposed, executed when the task subsystem moves); the embedder is copied
into two distributions and the one host that installs both gates the drift.

The client is `@veupathdb/assistant-client` 0.3.0-alpha.1. Four readers the
consuming application held moved into it: the turn and thread usage fold, one
durable task's lifecycle and its lanes, the running phase of a dispatch, and
the AI SDK part conversion `toTraceParts`. The core ring exports them beside
`isToolPart`, `isDataPart`, `readSubAgentStep`, `PartLike` and `MessageLike`,
and `./ai-sdk` exports `toTraceParts`. The tool-summary status list is one
exported constant the reducer, the trace and the SDK fold all read.

Two usage rules are reconciled on the library's reading: a count whose type
the wire does not state reads as nothing spent, and a dispatch that names no
phase counts toward the turn's total. `runningPhase` sits in
`core/dispatch.ts` beside the payload reader the trace uses, rather than
inside `core/trace.ts`, which the package's line cap refuses.
`isKnownChunkKind` stays permissive for every `data-` kind: gating it on the
captured list drops the kinds an assistant registers.

Three decisions are new: the client scope names the organisation; the part
readers belong to the client; a registered data kind is not a protocol kind.

## 2026-09-08

Input screening arrived: `assistant_core/capabilities/piguard.py` and
`assistant_core/capabilities/input_screening.py`, with the model directory as a
constructor argument, `ScreeningRejectionError` in place of an HTTP-shaped
error, and the ONNX runtime behind the `screening` extra. `setup_logging` now
assigns its handler onto the root logger, so a second call leaves one handler.
Two decisions are new: input screening is configured by the host; the process
logging setup is written once per served distribution.

Bundle created. The runtime, protocol, client and conformance decisions that had
been living in the consuming application's bundle moved here, and their
`verified` stamps were refreshed against the code as it stands today. Three
decisions are new: `site_id`, `mode` and `phase` are core request fields;
the runtime's stored defaults name no product; the settings-source scaffold is
written once per distribution.

`conventions/verification-gates.md` carries the three package gate sets, which
had been three sections of the consuming application's own gates page.

PROTOCOL 1.7.1: the product-extension table of section 12.2 is empty and the
request examples carry a neutral site, mode and tool name.
