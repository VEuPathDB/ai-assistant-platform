import { readUIMessageStream, type UIMessage, type UIMessageChunk } from "ai";
import { describe, expect, it } from "vitest";

import { type ProtocolChunk } from "../../src/core/chunks.ts";
import { reduceTurn } from "../../src/core/reduce.ts";
import { reduceSnapshot } from "../../src/core/snapshot.ts";

const MARK = { host: { withdrawn: true } };
const EARLIER = { host: { source: "start" } };

async function sdkParts(chunks: ProtocolChunk[]): Promise<UIMessage["parts"]> {
  const stream = new ReadableStream<UIMessageChunk>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk as UIMessageChunk);
      controller.close();
    },
  });
  let last: UIMessage | undefined;
  for await (const message of readUIMessageStream({ stream })) last = message;
  if (last === undefined) throw new Error("the replay built no message");
  return last.parts;
}

const WITHDRAWN: ProtocolChunk[] = [
  { type: "start", messageId: "m1" },
  { type: "text-start", id: "t1" },
  { type: "text-delta", id: "t1", delta: "draft" },
  { type: "text-end", id: "t1", providerMetadata: MARK },
  { type: "text-start", id: "t2" },
  { type: "text-delta", id: "t2", delta: "reply" },
  { type: "text-end", id: "t2" },
];

const CARRIED: ProtocolChunk[] = [
  { type: "start", messageId: "m1" },
  { type: "reasoning-start", id: "r1", providerMetadata: EARLIER },
  { type: "reasoning-delta", id: "r1", delta: "why" },
  { type: "reasoning-end", id: "r1" },
  { type: "text-start", id: "t1", providerMetadata: EARLIER },
  { type: "text-delta", id: "t1", delta: "a", providerMetadata: MARK },
  { type: "text-end", id: "t1" },
];

describe("section 9, a part's providerMetadata", () => {
  it("takes a text-end's metadata onto the text part", () => {
    const message = reduceTurn(WITHDRAWN);

    expect(message.parts).toEqual([
      { type: "text", text: "draft", state: "done", providerMetadata: MARK },
      { type: "text", text: "reply", state: "done" },
    ]);
  });

  it("keeps the metadata the SDK's own reducer keeps", async () => {
    const sdk = await sdkParts(WITHDRAWN);
    const ours = reduceTurn(WITHDRAWN).parts;

    expect(
      ours.map((part) =>
        "providerMetadata" in part ? part.providerMetadata : undefined,
      ),
    ).toEqual(
      sdk.map((part) =>
        "providerMetadata" in part ? part.providerMetadata : undefined,
      ),
    );
  });

  it("lets a later chunk's metadata replace the start's, as the SDK does", async () => {
    const sdk = await sdkParts(CARRIED);
    const ours = reduceTurn(CARRIED).parts;

    expect(
      ours.map((part) =>
        "providerMetadata" in part ? part.providerMetadata : undefined,
      ),
    ).toEqual(
      sdk.map((part) =>
        "providerMetadata" in part ? part.providerMetadata : undefined,
      ),
    );
    expect(ours).toEqual([
      { type: "reasoning", text: "why", state: "done", providerMetadata: EARLIER },
      { type: "text", text: "a", state: "done", providerMetadata: MARK },
    ]);
  });

  it("survives the snapshot a thread is rebuilt from", () => {
    const [message] = reduceSnapshot([
      ...WITHDRAWN,
      { type: "finish" },
      { type: "done" },
    ]);

    expect(message?.parts[0]).toEqual({
      type: "text",
      text: "draft",
      state: "done",
      providerMetadata: MARK,
    });
  });
});
