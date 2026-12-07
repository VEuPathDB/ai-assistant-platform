---
type: Decision
title: A turn runs over the thread's own messages, carried on the checkpoint and bounded by the host's compaction
description: TurnState.thread_messages_json holds the thread's pydantic-ai messages, trimmed to the last complete exchange; a stopped run keeps what settled, a past call to a tool the request does not offer goes as text, and the host bounds the history with context_compaction, whose summary tier is now the chosen bound. Rebuilding the history from the durable chunk log, and one runtime-wide window for every assistant, were rejected; the earlier rejection of a summarizer is superseded.
tags: [assistant-core, graph, conversations, checkpointing, compaction]
generated: { by: claude-code/opus-5, at: 2026-08-27T00:00:00Z }
verified: { by: claude-code/opus-5-5, at: 2026-10-22T00:00:00Z }
status: stable
---

# What was decided

`TurnState.thread_messages_json` carries the thread's own pydantic-ai messages
between turns. The agent node of `single_agent_graph` writes it from
`result.all_messages()` when the run reports a result, and `_turn_for` reads it
back as the run's `message_history` for every turn that is not answering a
parked approval. The codec is `ModelMessagesTypeAdapter`, which is what a
parked approval already uses for the run it resumes, so one serialization
serves both. The field is a `str`, so the checkpoint allowlist that every
assistant shares needs no new type.

The thread carries whole exchanges: `settled_history` drops trailing messages
until the tail is one that pydantic-ai accepts a new prompt over. That is a
`ModelResponse` with no tool calls and a state other than `suspended` - the two
tails `UserPromptNode` refuses - or a request that returns every call of the
response before it, which is how a run with a typed reply ends. A run that parks a
call keeps its settled part and its prompt the way a stopped run does, and leaves the
parked call out of the thread, because pydantic-ai refuses a new prompt over a history
that holds an unprocessed call (`_agent_graph.UserPromptNode`), and the card's own
resume history holds that call anyway. A card the user abandons by typing therefore
leaves its prompt and its settled reads for the next turn. When a resumed run settles,
`advanced_history(stored, messages, resumed=<the parked call>, stopped=...)` appends its
messages from the response that made the parked call onward to the history the thread
holds then, so a turn that ran between a park and its answer stays, the parked turn's
settled part is not written twice, and each call stays beside its result. The response is
found by the parked call's id, because compaction may have rewritten the messages before
it; a run whose compaction dropped that response is appended from its start. Either way a
message the thread already holds is not appended again: a request whose parts the thread
holds, such as the first user message compaction keeps, and a response equal to a held
one. When the history ends on an answer and the appended part starts with a response, one
user message, "The task from an earlier message finished.", goes between them, because
Gemini refuses a function call turn that does not follow a user or function response turn. In the stock graph, a
turn that produced no result at all - cancelled, or stopped by the repetition guard -
leaves the thread where the last settled turn left it. A host that stopped a run passes
`stopped=True`: a stopped turn that settled nothing keeps its own prompt, without any part
of a response, so the next turn reads what was asked and a stop note follows a user
message.

**A host reads a run's messages as it goes.** `RunMessagesTap`, a capability, holds the run's
messages after every model request and every node, so a host whose run raised or was cancelled
still has them. `dump_thread_history(messages, stopped=..., note=...)` writes the settled part,
the prompt of a stopped turn and an optional note after them. `keep_the_stopped_history(graph,
config, note)` writes the same into the checkpoint of a turn the runner cancelled, as the node
that was running, so the next turn continues from what settled. When no node left a pending
write, it keeps the turn's own prompt, if the turn brought a new message and wrote no history
before the stop, and the note after it.

**A past call to a tool the request does not offer goes as text.** One thread may be read by
agents that offer different tools. `ForeignCallsAsText`, a capability, rewrites each call to a
tool the request does not offer (function or output tool) and its result as text before the
request, with `with_foreign_calls_as_text`; the stored history keeps the call form. A refused
call reads as "<tool> was refused: ...". Whether a provider accepts a call to an undeclared tool
is not documented, so every provider gets the text form.

**The history is bounded by compaction.** `conversation.history.context_compaction(target_tokens,
reference_tools)` builds pydantic-ai-harness `TieredCompaction` over three tiers, cheapest
first: old results of every tool but the reference tools become `CLEARED_RESULT`; then the run's
own model summarizes the older messages, keeping a recent tail of a quarter of the target and
the first user message; then the oldest messages drop when the summary failed or the history is
still over. The tiers run only past the target, so the requests between two compactions keep
the cached prefix, and the run's stored messages are the compacted ones. The host passes the
capability to its run and chooses the target and the reference tools; the stock
`single_agent_graph` adds none. The elision that cut old results by call count
(`elide_consumed`, `is_elided`) and the digest compaction are deleted;
`HISTORY_PROCESSORS` holds `pair_orphans` only.

# What was rejected

**Rebuilding the history from `conversation_events`.** The durable log already
holds every turn, so a turn could read the log and reconstruct the messages.
It was rejected because the log holds AI SDK v6 chunks, not model messages: the
reconstruction is a second translator, running in the opposite direction from
`vercel_adapter`, and it has to invent what the wire does not carry - which
tool call each result belongs to as pydantic-ai pairs them, retry prompts,
instructions, and the parts a renderer dropped. A wrong pairing there is a
provider error on the next turn, not a rendering defect.

**A state class of its own for the one-agent graph.** The field could live on a
subclass that only assistants running `single_agent_graph` adopt, which would
keep it off `PipelineState`, whose cross-turn context is typed and whose own
raw message trace was deleted for that reason. It was rejected because the
stock graph is generic over `StateT: TurnState` and site help runs it on the
bare `TurnState`: a subclass makes every one-agent assistant declare a state
type, and a new checkpoint type, to get the behavior the graph already needs.
Strategist's state inherits the field, and both of its agents read and write it.

**One window in the runtime for every assistant.** The runtime could keep the last N
turns, or a token budget, or fold older turns into a summary. It was rejected
because no assistant has yet measured a thread that costs too much, and a bound
chosen without that measurement is a guess that silently drops what a user
said. pydantic-ai already offers the bound as `history_processors` on the agent
itself, which is where an assistant that measures the cost declares it, and
`assistant_core.conversation.history` ships the processors it declares. A
runtime window would apply one policy to every assistant, including the ones
whose threads are three turns long. That still holds: the bound is a capability the host
adds with its own target.

**A summarizer (superseded).** This decision first rejected folding older turns into a summary,
because no thread had been measured too expensive. A Strategist turn then measured the cost of
the alternative: elision by call count cut a search's schema to 220 characters while the context
was about 30,000 tokens of a 1.05M window, and the model fetched it again for most of a turn of
92 calls. A bound by size, with a summary only past it, keeps what the model works from and
still bounds the history, so the summary tier is now the chosen bound.
