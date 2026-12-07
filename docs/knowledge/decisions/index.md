# Decisions

Choices made deliberately, each naming the alternative that was rejected and why.

## The wire

- [The wire protocol is a written spec](the-wire-protocol-is-a-written-spec.md) - PROTOCOL.md is prose a non-JS consumer implements from, and a package test captures every example from a real turn
- [Part kinds keep their names](part-kinds-keep-their-names.md) - the data-part registry opened without namespacing the kinds, because every kind string is persisted and replayed
- [A resumed stream reads one turn](a-resumed-stream-reads-one-turn.md) - the transport ends a resumed stream at the `start` that opens another turn and serves the rest to the next resume
- [siteId, mode and phase are core request fields](site-id-is-a-core-request-field.md) - the runtime carries all three unread, so they stay typed on the generic turn state
- [A registered data kind is not a protocol kind](a-registered-data-kind-is-not-a-protocol-kind.md) - every `data-` kind reaches the client, because an assistant may register kinds the document does not name
- [Deltas of one part are written as one row](deltas-of-one-part-are-written-as-one-row.md) - the writer joins the deltas of one part inside a short window and writes the held one on exit, so a streamed reply costs a few rows a second
- [The readers over a message's parts belong to the client](the-part-readers-belong-to-the-client.md) - the trace, the usage totals, a task's lanes and the running phase are one fold each, read with the types the wire states

## The runtime

- [The checkpoint allowlist binds at construction](the-checkpoint-allowlist-binds-at-construction.md) - the allowlist is the argument the serializer is built with, so every decode enforces it
- [The thread carries its own messages across turns](the-thread-carries-its-own-messages-across-turns.md) - a turn runs over the checkpointed thread history; a stopped run keeps what settled (`RunMessagesTap`, `keep_the_stopped_history`), a call to a tool the request does not offer goes as text (`ForeignCallsAsText`), and the host bounds it with `context_compaction`, whose summary tier supersedes the earlier rejection of a summarizer
- [A one-agent reply can be typed, and its turn can be bounded](a-one-agent-reply-can-be-typed-and-its-turn-bounded.md) - a typed reply runs as the output type and reaches the client only as the text the host renders, and a run stopped at a usage limit ends on the emitter's error chunk
- [A tool source's session belongs to the turn](a-tool-source-session-belongs-to-the-turn.md) - the turn's driver opens and closes every declared MCP session
- [The admitted tool sources are installed by the host](admitted-tool-sources-are-installed-by-the-host.md) - admission is a value a host installs once, never a field parsed from the environment
- [The tool-hint namespace is a value a deployment names](the-meta-namespace-is-a-value-a-deployment-names.md) - a server declares its typed part under `<namespace>/streamPart`, and the default names this organisation
- [The runtime's stored defaults name no product](the-runtime-defaults-name-no-product.md) - the application and assistant defaults are `default`, and a host stamps its own id
- [A set only a host can enumerate is a validated string](a-closed-set-the-host-owns-is-a-validated-string.md) - a memory kind and a credential mode are checked for shape and never for membership
- [Retrieval ranks, and the caller says which memories are in scope](the-scope-of-a-memory-is-the-callers.md) - the scope rule is a predicate the host passes, so the runtime reads no request field of its own
- [Input screening is configured by the host](input-screening-is-configured-by-the-host.md) - a model judges the text against the runtime's definition of an injection, the host supplies the model and the product context, and the rejection is a plain error
- [Ownership is answered here and the status code is the host's](ownership-is-answered-here-and-the-status-code-is-the-hosts.md) - a thread belongs to a user under one application, and the refusal is a plain error the host maps
- [A stop is a row, and the host releases the job](a-stop-is-a-row-and-the-host-releases-the-job.md) - the running worker polls a durable row, and a dead worker's turn ends by failing the job that holds it
- [A host prices its own models, and a run costs the sum of its requests](a-host-prices-its-own-models.md) - a host's prices for named models come ahead of the packaged snapshot for every price reader, a run's cost is the per-request sum pydantic-ai accumulates, and the Claude provider carries the measured Claude 5.5 request surface; waiting for a snapshot release, a price argument on cost_for_run and pricing summed tokens were rejected
- [The runtime counts the cost and the host sets the limit](the-runtime-counts-the-cost-and-the-host-sets-the-limit.md) - spend is accumulated per user per application per payer, the cap counts the deployment's spend, and the budget arrives as an argument
- [The scratchpad is the runtime's and the coaching is the host's](the-scratchpad-is-the-runtimes-and-the-coaching-is-the-hosts.md) - the notes, the nine tools and the index are the runtime's; what the model is told to write down is a guidance argument
- [The compactor agent is supplied by the host](the-compactor-agent-is-supplied-by-the-host.md) - the gate, the trim, the cost and the write-back are the runtime's; the agent that rewrites the notes is an argument
- [The runtime defers onto the host's queue](the-runtime-defers-onto-the-hosts-queue.md) - the deferral, the parked call, the progress and the completion turn are the runtime's; the procrastinate application and four seams are installed by the host
- [A durable tool is declared once](a-durable-tool-is-declared-once.md) - one declaration names the decorator, the job and the worker body, so the three strings cannot drift
- [The host names the durable queue](the-host-names-the-durable-queue.md) - `install_task_app` carries the queue name, and the runtime's default says what runs on it
- [A host-started task writes nothing to the thread](a-host-started-task-writes-nothing-to-the-thread.md) - a task no model call started defers under the host's lock, reports to `task_progress` only, opens no turn and is not an active task

## Persistence

- [The runtime ships its own migration chain](the-runtime-ships-its-own-migration-chain.md) - the four tables it owns are created by an alembic history it packs, and the baseline no-ops on a database a host chain already built
- [The runtime owns its task tables](the-runtime-owns-its-task-tables.md) - `background_tasks` and `task_progress` are the runtime's, and `users` is the one table a host supplies

## Packaging

- [The client is a package with three rings](the-client-is-a-package-with-three-rings.md) - a dependency-free protocol core, one AI-SDK-coupled transport, and the legacy task dialect
- [The client scope names the organisation](the-client-scope-names-the-organisation.md) - the package publishes as `@veupathdb/assistant-client`, because the wire is not one product's
- [The conformance suite is a separate distribution](the-conformance-suite-is-a-separate-distribution.md) - the families ship inside a pip-installable plugin, and a skipped check is not a pass
- [The settings-source scaffold is written per distribution](the-settings-source-scaffold-is-written-per-distribution.md) - four copies of fifteen lines are accepted, and a fifth micro-distribution is not
- [The process logging setup is written per distribution](the-process-logging-setup-is-written-per-distribution.md) - the runtime and the MCP server each configure structlog, and the copies are reconciled by hand
- [The embedder is copied, and a host gates the drift](the-embedder-is-copied-and-a-host-gates-the-drift.md) - the two distributions may not depend on each other, so the copy stays and the application that installs both compares them
- [The camelCase model base and the test-database bootstrap are written per distribution](the-model-base-and-the-test-database-are-written-per-distribution.md) - `CamelModel` twice and the testcontainers fixture three times, because a third distribution for one base class is a dependency every consumer pays
