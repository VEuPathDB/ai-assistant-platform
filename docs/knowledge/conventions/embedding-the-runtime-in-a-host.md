---
type: Convention
title: Embedding the runtime in a host
description: The three endpoints PROTOCOL.md specifies, the runtime call each one makes, the order a chat handler runs, the installs a worker makes before its first job, the vocabularies the host bounds a turn with, and the errors a host maps onto status codes.
tags: [assistant-core, protocol, host-integration]
generated: { by: claude-code/opus-5, at: 2026-09-11T00:00:00Z }
status: stable
---

The runtime serves no HTTP and depends on no web framework.
`PROTOCOL.md` specifies three endpoints; a host writes them, and each one is a
call into this package. This page is the map between the two. It names no
application: everything below is in `assistant_core`.

# The two reads

| Endpoint | What the handler calls |
| --- | --- |
| `GET <thread>/events?after=<cursor>` | `conversation.authz.assert_owner(session, conversation_id, user_id)`, then `conversation.event_stream.iter_sse(conversation_id=..., after=...)` |
| `GET <thread>/events/snapshot` | `assert_owner`, then `conversation.event_stream.fetch_snapshot_chunks(conversation_id)`, which answers an `EventsSnapshot` |

`iter_sse` yields whole SSE frames, terminator included, and ends at the `done`
that closes the turn it attached to. The response carries
`text/event-stream` and the headers of
`conversation.vercel_adapter.VERCEL_AI_DSP_HEADERS`.

A tail with nothing to follow is a choice the host makes, not the runtime:
`conversation.event_stream.latest_event(conversation_id)` says whether the
newest chunk closed a turn, and `tasks.service.task_answer_is_due` whether a
durable task a turn started still owes the thread an answer: its row is
`pending`, `running` or `result_ready`. A `resuming` row's completion turn is
already writing its chunks, so `latest_event` covers it.

# The one write

`POST <api-root>/chat` starts a turn and answers with a tail. The handler runs
this order.

1. **Resolve the assistant.**
   `registry.resolve_turn_assistant(registry=..., conversation_id=..., requested_id=...)`
   reads the thread's row and answers the spec the turn runs under. A thread
   that does not exist yet takes the requested assistant or the registry's
   default.
2. **Run the identity gate.** The spec's `identity_gate`, when it declares
   one. It runs before the job is deferred, so a turn a caller may not open
   never reaches the worker.
3. **Open the thread, and refuse one the caller does not own.** The host
   creates or reads the row with
   `persistence.repositories.conversation.ConversationRepository`, stamping
   `assistant_id` with the spec's id. A row that already exists is read
   through `conversation.authz.get_owned_conversation(repo, conversation_id,
   user_id)`, so a thread held by another account or another application is
   refused before this turn writes anything to it. The row is the authority:
   a concurrent first turn can create the thread under another assistant
   between the resolve and the insert, so a host that finds another id there
   refuses the turn the way `AssistantMismatchError` is refused.
4. **Stop the turn in flight.** `conversation.cancellation.cancel_in_flight_turn`.
5. **Screen the user's text**, when the deployment screens it:
   `capabilities.input_screening.UserInputScanner(judge=...)`, whose refusal is
   `ScreeningRejectionError`. The judge is
   `capabilities.injection_judge.ModelInjectionJudge(model=..., context=...,
   timeout_seconds=...)`: the host names the model and writes the paragraph
   that says what a normal message looks like in its product, the runtime
   states what an injection is, and the call is bounded by a default timeout
   the host may replace. The same judge screens a tool source's result through
   `capabilities.tool_result_screen.screened_output(judge=...)`, which answers
   the `scan` that `mcp.resolution.ResolvedToolSources` takes; that path reads
   a long result in windows and withholds one too long for its window budget.
   The scanner reads the message's text only: an attached file is never
   screened.
6. **Append the user's message.**
   `persistence.repositories.message.MessagesRepository.insert_message` writes
   the turn's metadata row, and
   `conversation.event_writer.append_user_message_once` writes the envelope a
   client rebuilds its thread from. The second call is a no-op for a message
   id the log already carries, so a regenerate leaves one message.
7. **Read the tail's baseline.**
   `conversation.event_stream.latest_turn_boundary(conversation_id)`, before
   the job exists.
8. **Say the turn is queued.** `conversation.event_writer.ChatEventWriter`
   writes `graph.stream_events.turn_status_event(label=...)`, so the status
   can never land after the worker's first chunk.
9. **Defer the job.** `tasks.chat_turn.defer_chat_turn(conversation_id=...,
   payload=...)` puts one job on the runtime's chat-turn queue, locked on the
   thread id, because every turn of one thread writes one checkpoint thread.
   The payload is the host's; `tasks.chat_turn.ChatTurnJobPayload` states the
   two fields the runtime reads back out of it, and a payload without them is
   refused before the job exists. The host registers the body of
   `tasks.names.CHAT_TURN_TASK` on its own procrastinate application, because
   the body drives the host's turn driver.
10. **Answer with a tail.** `iter_sse(conversation_id=..., after=<the baseline
    of step 7>)`.

An attached file travels with the turn. The host passes the message's `file`
parts as `spec.TurnStart.user_files` (pydantic-ai's `FileUIPart`), the state
keeps them before the text in `TurnState.user_parts`, and
`TurnState.user_content` is what a graph hands the model: the text as a string,
or, with a file, a list in which each file is the content pydantic-ai's Vercel
AI adapter makes of it (`BinaryContent` for a data URL). The stock single-agent
graph starts its run from `user_content`, and the file stays in the thread's
history on later turns.

Spend is the host's decision on the runtime's count: `quota.get_current(session,
user_id, limit_usd=...)` takes the budget as an argument, and what a caller at
the limit is told is the host's. Every charge names its payer:
`quota.accumulate(session, user_id=..., tokens=..., cost_usd=..., paid_by=...)`
has no default for `paid_by`, because only the host knows whose provider key a
model call ran on. The limit counts `PaidBy.DEPLOYMENT` rows only, and
`quota.get_period_totals(session, user_id, paid_by=...)` reads one payer's spend.
A model the packaged price snapshot does not know costs nothing; a process that
runs or shows one installs its prices first with
`pricing.install_model_prices(prices)`, a list of `pricing.HostModelPrice`.
An Anthropic model is built on `models.claude_profiles.ClaudeProvider`.

# The worker

Turns run in a worker process, not in the process that serves the write. The
worker installs the seams before it consumes its first job, because a
declaration resolves when a job runs and not when the module is imported.

| Install | What it gives the runtime |
| --- | --- |
| `tasks.app.install_task_app(app, durable_queue=...)` | The procrastinate application every deferral opens, and the name of the queue this deployment runs its durable work on. Also needed in the process that serves `POST /chat`. |
| `registry.install_assistant_registry(registry)` | The assistants, to work that carries no request. |
| `tasks.runner.install_worker_context(build)` | The turn context a durable body reads. |
| `tasks.runner.register_durable_jobs(app)` | One procrastinate job per declared durable tool. |
| `tasks.completion_turn.install_completion_turn(run)` | The turn a finished task opens. |
| `tasks.job_context.install_durable_job_context(ctx)` | State a worker cannot re-derive, such as a carried credential. |
| `mcp.admission.install_admitted_sources(admitted)` | The tool servers this deployment admits. |

A worker consumes the queues `tasks.app.worker_queues()` lists, which are the
runtime's own three and the durable queue this process named, and writes its
beat with `tasks.heartbeat.HeartbeatThread`, which is what the stalled-job
sweep reads. A missing install is not reported at start: it raises when the
first job needs it, as `TaskAppNotInstalledError`,
`RegistryNotInstalledError`, `WorkerContextNotInstalledError` or
`CompletionTurnNotInstalledError`.

The turn's own driver is the host's: it reads the spec's `turn_prologue`
before the graph, its `turn_cancel` on a turn the user stopped, and its
`turn_epilogue` after the graph, with the conversation id and the turn's message id
(`message_id`), and it writes every chunk through a
`ChatWriter`. The `ChatEventWriter` under it holds a delta for up to
`delta_window_seconds`, so the host opens it with `async with`, which writes the
held delta however the turn ends. A turn that fails or is stopped closes what it
left open with `conversation.open_parts.close_open_parts(writer, parts, text)`,
where `OpenParts` observed every chunk the turn wrote. `turn_cancel` returns a note on what
the stop undid, or `None`, and the driver passes it to
`graph.thread_history.keep_the_stopped_history`, which ends the thread's history on it.

# What the host bounds

Two rules read a vocabulary the host writes, because the names are the
product's and the runtime knows none of them.

`capabilities.repetition_guard.ToolRepetitionGuard` holds both, one guard per
turn on the agent's deps, run before every tool call by the capability
`capabilities.repetition_guard.RepetitionGuard`.

| Vocabulary | The rule it drives |
| --- | --- |
| `read_only_tools` | The `threshold`-th consecutive call with identical arguments is refused. An intervening call clears the streak. |
| `call_caps` | The call past a tool's cap is refused, whatever the arguments. The count is a per-run budget: no intervening call resets it. |

Both refusals are the tool's own result and never a `ModelRetry`, so a tool
that already retried keeps its retry budget. `check` takes the run step of the
call (`RunContext.run_step`, one per model request); every refusal of a rule in
the step of its first refusal is the warning again, because the model has read
none of them. The first refusal of a rule in a later step names its call in
`stopped_call_id` and its rule in `stopped_rule`, and the turn ends once that
call's result has reached the client. The first sentence of the
identical-arguments refusal holds `REPETITION_MARKER` and that of the cap
refusal `CALL_CAP_MARKER`, so a reader of a captured run tells the two apart.

`memory.retrieval.retrieve_relevant_memories` takes one
`memory.retrieval.RetrievalScope`, the five values a caller states together:
the `kinds` a request ranks by similarity, the `always_kinds` listed whatever
the request, the `keep` predicate that says which memories are in scope,
`top_k` for the ranking and `always_top_k` for the listing. A listed kind is
read with `list_all` and not searched, and the newest `always_top_k` of it
come before the ranking, which keeps its own `top_k` slots, so an answer holds
at most the two budgets added together. A kind named in both sequences is
listed once. That is how a standing preference reaches a turn whose request
does not resemble it. A host that arrives from an older version passes the
scope where it passed those values one by one, and a test that reads the
signature by name reads `scope`.

# A run's prompt only grows

A provider reuses a cached request only when the next request extends it
unchanged, tools and instructions first. The host adds these to each agent it
builds, so every request of a run extends the one before it.

- Each instruction section a tool call can change is registered with
  pydantic-ai's own `agent.instructions(name=..., on_change="append")(render)`.
  A run sends the prefix its first request read; a changed section follows as a
  system note in the history, and a stored history keeps the prefix when a run
  resumes from it. Compaction keeps the latest text of every appended
  instruction section. `models.settings.build_model_settings`
  sets `framing_announcement="always"`, so a provider with no mid-conversation
  system role (Anthropic) reads the same system prompt from the first request.
- `capabilities.allowed_tools.AllowedTools` sends every function tool on every
  request. Each of its rules names the tools the model may not call now; OpenAI
  receives an `allowed_tools` choice and a provider without one filters the
  list. The scratchpad toolset lists its nine tools whatever the thread holds,
  and `withhold_scratchpad_tools`, beside it, is its rule.
- `conversation.history.context_compaction` builds the run's compaction from
  pydantic-ai-harness: old results of every tool but the reference tools become
  `conversation.history.CLEARED_RESULT`, then the run's model summarizes, then
  the oldest messages drop, until the history fits `target_tokens`.
  Compaction above `target_tokens` is the one place a run's earlier messages
  are rewritten, so the cached prefix breaks at that point.
  The summary request carries one fixed instruction, and
  `conversation.history.is_summary_request` reads that mark, so a scripted
  model or a test guard knows the request without the harness's wording.
  `conversation.history.history_tokens` is the harness's text estimate of a
  history, for a scripted model that reports the input it was sent.

# The refusals

No error here names an HTTP status. A host maps them.

| Error | What it means |
| --- | --- |
| `errors.ConversationNotFoundError` | No such thread, or one the caller may not see |
| `errors.ConversationForbiddenError` | The thread belongs to another user or another application, which is what step 3 of the write refuses |
| `errors.TurnStillRunningError` | The worker did not close the turn inside the stop window |
| `registry.UnknownAssistantError` | The request names an assistant this deployment does not serve |
| `registry.AssistantMismatchError` | The request names an assistant other than the thread's |
| `capabilities.input_screening.ScreeningRejectionError` | The judge or the Unicode scan refused the user's text |
| `mcp.resolution.ToolSourceUnavailableError` | A source the assistant declared as required did not resolve |

`errors.AssistantCoreError` is the base of the first three.
