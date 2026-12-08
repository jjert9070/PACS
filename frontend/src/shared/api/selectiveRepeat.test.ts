import { describe, expect, it } from "vitest";
import { runSelectiveRepeat, SelectiveRepeatWindowQueue } from "./selectiveRepeat";

describe("Application-layer Selective Repeat ARQ", () => {
  it("pipelines up to windowSize frames, respects sendBase advancement, and selectively retransmits only the failed frame", async () => {
    const items = ["f0", "f1", "f2", "f3", "f4", "f5"];
    let active = 0;
    let maxActive = 0;
    const attemptsByItem: Record<string, number> = {};
    const retransmitted: number[] = [];

    const summary = await runSelectiveRepeat(
      items,
      async (item, seq, attempt) => {
        active++;
        maxActive = Math.max(maxActive, active);
        attemptsByItem[item] = (attemptsByItem[item] ?? 0) + 1;
        await new Promise((r) => setTimeout(r, seq === 0 ? 25 : 5));
        active--;
        // Only frame 1 fails on its first attempt; frames 0 and 2 succeed without retransmission.
        if (seq === 1 && attempt === 1) {
          throw Object.assign(new Error("rate limited"), { status: 429 });
        }
        return `ack:${item}`;
      },
      {
        windowSize: 3,
        maxRetries: 2,
        getRetryDelayMs: (err) => ((err as { status?: number }).status === 429 ? 10 : null),
        onRetransmit: (seq) => retransmitted.push(seq),
      },
    );

    expect(maxActive).toBe(3);
    expect(summary.ackedCount).toBe(6);
    expect(summary.retransmissions).toBe(1);
    expect(retransmitted).toEqual([1]);
    expect(attemptsByItem).toEqual({
      f0: 1,
      f1: 2,
      f2: 1,
      f3: 1,
      f4: 1,
      f5: 1,
    });
    expect(summary.results).toEqual(["ack:f0", "ack:f1", "ack:f2", "ack:f3", "ack:f4", "ack:f5"]);
  });

  it("stops dispatching new frames when a non-retryable fatal error occurs", async () => {
    const dispatched: number[] = [];
    await expect(
      runSelectiveRepeat(
        [0, 1, 2, 3, 4, 5],
        async (_item, seq) => {
          dispatched.push(seq);
          if (seq === 1) throw new Error("fatal-400");
          await new Promise((r) => setTimeout(r, 15));
          return seq;
        },
        {
          windowSize: 2,
          getRetryDelayMs: () => null,
        },
      ),
    ).rejects.toThrow("fatal-400");

    // Window size 2 means seq 0 and 1 were launched; seq 2..5 must never be dispatched after fatal error.
    expect(dispatched).toEqual([0, 1]);
  });

  it("SelectiveRepeatWindowQueue downloads concurrently within windowSize, retries transient errors, and never retries AbortError", async () => {
    const queue = new SelectiveRepeatWindowQueue({
      windowSize: 3,
      maxRetries: 2,
      getRetryDelayMs: (err) => ((err as { status?: number }).status === 503 ? 5 : null),
    });

    let active = 0;
    let maxActive = 0;
    const calls: Record<string, number> = {};

    const tasks = ["a", "b", "c", "d", "e"].map((id) =>
      queue.enqueue(async (attempt) => {
        active++;
        maxActive = Math.max(maxActive, active);
        calls[id] = (calls[id] ?? 0) + 1;
        await new Promise((r) => setTimeout(r, 10));
        active--;
        if (id === "b" && attempt === 1) {
          throw Object.assign(new Error("transient 503"), { status: 503 });
        }
        return `ok:${id}`;
      }),
    );

    const out = await Promise.all(tasks);
    expect(maxActive).toBe(3);
    expect(out).toEqual(["ok:a", "ok:b", "ok:c", "ok:d", "ok:e"]);
    expect(calls).toEqual({ a: 1, b: 2, c: 1, d: 1, e: 1 });

    // AbortError must not retry
    const controller = new AbortController();
    let abortAttempts = 0;
    const aborted = queue.enqueue(async () => {
      abortAttempts++;
      controller.abort();
      throw new DOMException("Aborted", "AbortError");
    }, controller.signal);
    await expect(aborted).rejects.toThrow("Aborted");
    expect(abortAttempts).toBe(1);
  });

  it("holds sendBase when ACKs arrive out of order and slides window across contiguous ACKs once sendBase arrives", async () => {
    let releaseSeq0!: () => void;
    const dispatched: number[] = [];

    const run = runSelectiveRepeat(
      [0, 1, 2, 3, 4, 5],
      async (_item, seq) => {
        dispatched.push(seq);
        if (seq === 0) {
          await new Promise<void>((resolve) => {
            releaseSeq0 = resolve;
          });
        }
        return seq;
      },
      { windowSize: 3 },
    );

    // Wait a tick for seq 1 and seq 2 to ACK out of order while seq 0 is still un-ACKed.
    await new Promise((r) => setTimeout(r, 20));
    expect(dispatched).toEqual([0, 1, 2]);

    // Releasing seq 0 advances sendBase from 0 -> 3 across contiguous ACKs (0,1,2) and launches 3,4,5.
    releaseSeq0();
    const summary = await run;
    expect(summary.ackedCount).toBe(6);
    expect(dispatched).toEqual([0, 1, 2, 3, 4, 5]);
  });

  it("cancels an in-progress selective retransmission sleep immediately on AbortSignal", async () => {
    const controller = new AbortController();
    const started = Date.now();
    const run = runSelectiveRepeat(
      ["only"],
      async () => {
        throw Object.assign(new Error("rate limited"), { status: 429 });
      },
      {
        windowSize: 2,
        maxRetries: 2,
        signal: controller.signal,
        getRetryDelayMs: () => 5000,
        onRetransmit: () => {
          setTimeout(() => controller.abort(), 15);
        },
      },
    );

    await expect(run).rejects.toThrow("Aborted");
    expect(Date.now() - started).toBeLessThan(1000);
  });
});
