import { describe, expect, it } from "vitest";

import { type ProtocolChunk, isKnownChunkKind } from "../../src/core/chunks.ts";
import { type MessagePart, type ToolPart, isToolPart } from "../../src/core/message.ts";
import { reduceTurn } from "../../src/core/reduce.ts";
import { PROTOCOL_VERSION } from "../../src/protocol/version.ts";

const KIND = "data-tool-summary";
const CALL = "call_rows";
const TOOL = "fetch_rows";
const ACTION = "Fetched the rows for example";
const LINE = "3 rows";

const INPUT = { query: "example", limit: 5 };
const OUTPUT = { rows: 3 };

function lifecycle(): ProtocolChunk[] {
  return [
    { type: "start", messageId: "m1" },
    { type: "tool-input-start", toolCallId: CALL, toolName: TOOL },
    { type: "tool-input-available", toolCallId: CALL, toolName: TOOL, input: INPUT },
    { type: "tool-output-available", toolCallId: CALL, output: OUTPUT },
  ];
}

function summary(result: string | undefined, status?: string): ProtocolChunk {
  const data: Record<string, string> = { toolCallId: CALL, action: ACTION };
  if (result !== undefined) data["result"] = result;
  if (status !== undefined) data["status"] = status;
  return { type: KIND, data };
}

function only(parts: readonly MessagePart[]): ToolPart {
  const part = parts[0];
  if (part === undefined || !isToolPart(part)) {
    throw new Error("the reduced message holds no tool part");
  }
  return part;
}

describe("section 6.3, a tool that says what it did", () => {
  it("sets the action, the result and the status on the call the chunk names", () => {
    const message = reduceTurn([...lifecycle(), summary(LINE, "ok")]);

    expect(message.parts).toHaveLength(1);
    expect(only(message.parts).summaryAction).toBe(ACTION);
    expect(only(message.parts).summaryResult).toBe(LINE);
    expect(only(message.parts).summaryStatus).toBe("ok");
  });

  it("folds no result when the chunk carries none", () => {
    const message = reduceTurn([...lifecycle(), summary(LINE), summary(undefined)]);

    expect(only(message.parts).summaryAction).toBe(ACTION);
    expect(only(message.parts).summaryResult).toBeUndefined();
  });

  it("ignores a chunk that carries no action", () => {
    const message = reduceTurn([
      ...lifecycle(),
      { type: KIND, data: { toolCallId: CALL, result: LINE } },
    ]);

    expect(only(message.parts).summaryResult).toBeUndefined();
  });

  it("appends no data part for the summary itself", () => {
    const message = reduceTurn([...lifecycle(), summary(LINE, "ok")]);

    expect(message.parts.filter((part) => part.type === KIND)).toEqual([]);
  });

  it("leaves the call untouched when the summary names another call", () => {
    const message = reduceTurn([
      ...lifecycle(),
      { type: KIND, data: { toolCallId: "call_elsewhere", action: "Not this one" } },
    ]);

    expect(message.parts).toHaveLength(1);
    expect(only(message.parts).summaryAction).toBeUndefined();
    expect(only(message.parts).summaryStatus).toBeUndefined();
  });

  it("keeps the last summary when a call carries two", () => {
    const message = reduceTurn([
      ...lifecycle(),
      summary("No row", "empty"),
      summary(LINE, "ok"),
    ]);

    expect(only(message.parts).summaryResult).toBe(LINE);
    expect(only(message.parts).summaryStatus).toBe("ok");
  });

  it("carries a summary written before the output through to the output state", () => {
    const [start, inputStart, inputAvailable, output] = lifecycle();
    if (
      start === undefined ||
      inputStart === undefined ||
      inputAvailable === undefined ||
      output === undefined
    ) {
      throw new Error("the lifecycle fixture is incomplete");
    }

    const message = reduceTurn([
      start,
      inputStart,
      inputAvailable,
      summary(LINE, "warn"),
      output,
    ]);

    expect(only(message.parts).state).toBe("output-available");
    expect(only(message.parts).summaryResult).toBe(LINE);
    expect(only(message.parts).summaryStatus).toBe("warn");
  });

  it("defaults the status to ok, and reads empty and failed when the chunk says so", () => {
    const plain = reduceTurn([...lifecycle(), summary(LINE)]);
    const empty = reduceTurn([...lifecycle(), summary("No row matched", "empty")]);
    const failed = reduceTurn([...lifecycle(), summary("Unknown parameter", "failed")]);

    expect(only(plain.parts).summaryStatus).toBe("ok");
    expect(only(empty.parts).summaryStatus).toBe("empty");
    expect(only(failed.parts).summaryStatus).toBe("failed");
  });

  it("ignores a chunk that names no call and one whose status is not a status", () => {
    const nameless = reduceTurn([
      ...lifecycle(),
      { type: KIND, data: { action: ACTION } },
    ]);
    const odd = reduceTurn([...lifecycle(), summary(LINE, "excellent")]);

    expect(only(nameless.parts).summaryAction).toBeUndefined();
    expect(only(odd.parts).summaryStatus).toBe("ok");
  });

  it("names the kind as known and reports a version that carries its two fields", () => {
    expect(isKnownChunkKind(KIND)).toBe(true);
    const [major = 0] = PROTOCOL_VERSION.split(".").map(Number);
    // The action and the result arrived in 3.0.0.
    expect(major).toBeGreaterThanOrEqual(3);
  });
});
