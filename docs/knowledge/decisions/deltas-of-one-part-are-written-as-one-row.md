---
type: Decision
title: Deltas of one part are written as one row
description: ChatEventWriter merges consecutive text or reasoning deltas of one part that arrive within a short window into one row, and a turn's writer is an async context manager that writes the held delta on exit; one row per token, merging in the tail, merging in each host and a fixed delta count were rejected.
tags: [assistant-core, chat, persistence, protocol]
generated: { by: claude-code/opus-5, at: 2026-12-01T00:00:00Z }
verified: { by: claude-code/opus-5, at: 2026-12-01T00:00:00Z }
status: stable
---

# What was decided

`conversation.event_writer.ChatEventWriter` holds a `text-delta` or
`reasoning-delta` and joins each following delta of the same kind and part id
to it while the window is open (`delta_window_seconds`, default
`DELTA_WINDOW_SECONDS`, 0.1 s). Two deltas join only when every field but
`delta` is equal, so a delta that carries other `providerMetadata` starts a new
row. Any other chunk, a delta of another part, the end of the window and the
writer's exit write the held delta first, so the rows keep the order of the
chunks. The rule is `conversation.delta_batch`.

A write is shielded from cancellation: a write the caller cancels still lands,
and the writer waits for it before it raises. A held delta is written when the
window ends, by a timer the writer owns, and on `__aexit__`, so a turn's writer
is opened with `async with`. A held delta that the timer cannot write stays
held, and the next write or the exit writes it or raises.

# What was rejected

**One row per token.** Every row is one transaction and one `pg_notify`, so a
4000-character reply streamed by the token was about a thousand of each, and a
snapshot read every one of them back.

**Merging in the tail or the snapshot.** A reader that merged rows would leave
the write cost as it was, and every reader would carry the rule.

**Merging in each host.** Every chunk already passes through the writer, which
also holds the empty-part gate. A rule in each host's turn driver would be a
second copy that a completion turn or a stalled-turn release could miss.

**A fixed count of deltas per row.** A model that pauses inside a reply would
leave the text it already wrote unseen until the count filled. The window
bounds how late a delta is shown, whatever the model's pace.

**A flush the caller must remember.** A `flush()` alone works only when every
path that ends a turn calls it. The context manager writes the held delta on a
return, an error and a cancellation alike.

# Anchor

`packages/assistant-core/tests/unit/conversation/test_a_writer_batches_deltas.py`
and
`packages/assistant-core/tests/integration/conversation/test_deltas_are_written_in_batches.py`:
four hundred deltas are one row with the whole text, a data chunk between
deltas keeps its place, the snapshot rebuilds the same text, and the held delta
is written on exit, on a cancelled turn and when the window ends.
