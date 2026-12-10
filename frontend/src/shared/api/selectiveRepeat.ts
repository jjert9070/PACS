/**
 * Application-layer Selective Repeat ARQ scheduler for PACS uploads and downloads.
 *
 * Unlike Stop-and-Wait (W = 1), Selective Repeat pipelines up to `windowSize` frames
 * within `[sendBase, sendBase + windowSize - 1]`, tracks out-of-order ACKs, advances
 * `sendBase` across contiguous ACKed frames, and selectively retransmits only the
 * specific frames that encounter transient/rate-limit errors.
 */

export interface SelectiveRepeatOptions<T, R> {
  /** Initial sliding window size W (default 3). */
  windowSize?: number;
  /** Minimum sliding window size floor on ACK failure (default 1 when adaptive, else windowSize). */
  minWindowSize?: number;
  /** Maximum sliding window size ceiling on ACK success (default windowSize = fixed window). */
  maxWindowSize?: number;
  /** Consecutive ACKs required to increase W by 1 (default: current W, TCP AIMD style). */
  increaseThreshold?: number;
  /** Maximum selective retransmissions per frame (default 2). */
  maxRetries?: number;
  /** Return delay in ms to selectively retransmit this frame, or null to treat as fatal. */
  getRetryDelayMs?: (error: unknown, attempt: number, item: T, seq: number) => number | null;
  /** Called immediately when frame `seq` is ACKed. Return `false` to stop dispatching further frames. */
  onAck?: (seq: number, result: R, item: T, ackedCount: number) => boolean | void;
  /** Called before a selective retransmission sleep begins. */
  onRetransmit?: (seq: number, attempt: number, delayMs: number, error: unknown, item: T) => void;
  /** Called whenever the adaptive sliding window size changes due to ACK success or failure. */
  onWindowChange?: (nextWindow: number, prevWindow: number, reason: "ack" | "nack") => void;
  /** Optional abort signal to cancel pending dispatches and waits. */
  signal?: AbortSignal;
}

export interface SelectiveRepeatSummary<R> {
  results: (R | undefined)[];
  ackedCount: number;
  retransmissions: number;
  abortedEarly: boolean;
  finalWindowSize: number;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export async function runSelectiveRepeat<T, R>(
  items: readonly T[],
  sendFrame: (item: T, seq: number, attempt: number) => Promise<R>,
  options: SelectiveRepeatOptions<T, R> = {},
): Promise<SelectiveRepeatSummary<R>> {
  const initialWindow = Math.max(1, Math.floor(options.windowSize ?? 3));
  const maxWindowSize = Math.max(initialWindow, Math.floor(options.maxWindowSize ?? initialWindow));
  const isAdaptive =
    options.maxWindowSize !== undefined || options.minWindowSize !== undefined;
  const minWindowSize = Math.max(
    1,
    Math.min(
      initialWindow,
      Math.floor(options.minWindowSize ?? (isAdaptive ? 1 : initialWindow)),
    ),
  );
  const fixedIncreaseThreshold =
    options.increaseThreshold !== undefined
      ? Math.max(1, Math.floor(options.increaseThreshold))
      : undefined;
  let currentWindow = initialWindow;
  let consecutiveAcks = 0;

  const maxRetries = Math.max(0, Math.floor(options.maxRetries ?? 2));
  const total = items.length;
  const results: (R | undefined)[] = new Array(total);
  if (total === 0) {
    return {
      results,
      ackedCount: 0,
      retransmissions: 0,
      abortedEarly: false,
      finalWindowSize: currentWindow,
    };
  }

  let sendBase = 0;
  let nextSeqNum = 0;
  let ackedCount = 0;
  let retransmissions = 0;
  let stopped = false;
  let fatalError: unknown = null;
  let hasFatal = false;

  const acked = new Set<number>();
  const inFlight = new Set<number>();
  const attempts = new Map<number, number>();

  const recordAckSuccess = () => {
    if (!isAdaptive) return;
    consecutiveAcks++;
    const threshold = fixedIncreaseThreshold ?? currentWindow;
    if (consecutiveAcks >= threshold) {
      consecutiveAcks = 0;
      if (currentWindow < maxWindowSize) {
        const prev = currentWindow;
        currentWindow = Math.min(maxWindowSize, currentWindow + 1);
        options.onWindowChange?.(currentWindow, prev, "ack");
      }
    }
  };

  const recordAckFailure = () => {
    if (!isAdaptive) return;
    consecutiveAcks = 0;
    const next = Math.max(minWindowSize, Math.floor(currentWindow / 2));
    if (next !== currentWindow) {
      const prev = currentWindow;
      currentWindow = next;
      options.onWindowChange?.(currentWindow, prev, "nack");
    }
  };

  return await new Promise<SelectiveRepeatSummary<R>>((resolve, reject) => {
    let settled = false;

    const finishIfDone = () => {
      if (settled) return;
      if (inFlight.size > 0) return;
      settled = true;
      if (hasFatal) {
        reject(fatalError);
      } else {
        resolve({
          results,
          ackedCount,
          retransmissions,
          abortedEarly: stopped && ackedCount < total,
          finalWindowSize: currentWindow,
        });
      }
    };

    const advanceWindow = () => {
      while (acked.has(sendBase)) {
        sendBase++;
      }
    };

    const dispatch = () => {
      if (settled) return;
      if (options.signal?.aborted && !hasFatal) {
        stopped = true;
        hasFatal = true;
        fatalError = new DOMException("Aborted", "AbortError");
      }
      if (stopped) {
        finishIfDone();
        return;
      }
      while (
        !stopped &&
        nextSeqNum < total &&
        nextSeqNum < sendBase + currentWindow &&
        inFlight.size < currentWindow
      ) {
        const seq = nextSeqNum++;
        launch(seq);
      }
      if (nextSeqNum >= total && inFlight.size === 0) {
        finishIfDone();
      }
    };

    const launch = (seq: number) => {
      const attempt = (attempts.get(seq) ?? 0) + 1;
      attempts.set(seq, attempt);
      inFlight.add(seq);
      const item = items[seq];

      void Promise.resolve()
        .then(() => sendFrame(item, seq, attempt))
        .then((result) => {
          inFlight.delete(seq);
          results[seq] = result;
          acked.add(seq);
          ackedCount++;
          advanceWindow();
          recordAckSuccess();
          // An in-flight transfer can still succeed after a sibling stops dispatch.
          if (!options.signal?.aborted && options.onAck?.(seq, result, item, ackedCount) === false) {
            stopped = true;
          }
          dispatch();
        })
        .catch(async (error: unknown) => {
          if ((error as Error)?.name !== "AbortError") {
            recordAckFailure();
          }
          const canRetry =
            !stopped &&
            !options.signal?.aborted &&
            attempt <= maxRetries &&
            options.getRetryDelayMs;
          const delayMs = canRetry
            ? options.getRetryDelayMs!(error, attempt, item, seq)
            : null;
          if (delayMs !== null && delayMs >= 0) {
            retransmissions++;
            options.onRetransmit?.(seq, attempt, delayMs, error, item);
            try {
              await sleep(delayMs, options.signal);
            } catch (abortErr) {
              inFlight.delete(seq);
              if (!hasFatal) {
                hasFatal = true;
                fatalError = abortErr;
              }
              stopped = true;
              finishIfDone();
              return;
            }
            inFlight.delete(seq);
            if (!stopped) {
              launch(seq);
            } else {
              finishIfDone();
            }
            return;
          }
          inFlight.delete(seq);
          if (!hasFatal) {
            hasFatal = true;
            fatalError = error;
          }
          stopped = true;
          finishIfDone();
        });
    };

    dispatch();
  });
}

export interface SelectiveRepeatQueueOptions {
  windowSize?: number;
  minWindowSize?: number;
  maxWindowSize?: number;
  increaseThreshold?: number;
  maxRetries?: number;
  getRetryDelayMs?: (error: unknown, attempt: number) => number | null;
  onWindowChange?: (nextWindow: number, prevWindow: number, reason: "ack" | "nack") => void;
}

interface QueuedTask<R> {
  run: (attempt: number) => Promise<R>;
  signal?: AbortSignal;
  resolve: (value: R) => void;
  reject: (reason: unknown) => void;
  attempt: number;
}

/**
 * Streaming Selective Repeat sliding-window queue for concurrent downloads
 * (e.g., series thumbnail and frame prefetching) with AIMD adaptive window
 * sizing and selective retransmission of transient failures.
 */
export class SelectiveRepeatWindowQueue {
  private readonly minWindowSize: number;
  private readonly maxWindowSize: number;
  private readonly isAdaptive: boolean;
  private readonly fixedIncreaseThreshold?: number;
  private readonly maxRetries: number;
  private readonly getRetryDelayMs: (error: unknown, attempt: number) => number | null;
  private readonly onWindowChange?: (nextWindow: number, prevWindow: number, reason: "ack" | "nack") => void;
  private readonly pending: QueuedTask<any>[] = [];
  private active = 0;
  private _currentWindow: number;
  private consecutiveAcks = 0;

  constructor(options: SelectiveRepeatQueueOptions = {}) {
    const initialWindow = Math.max(1, Math.floor(options.windowSize ?? 3));
    this.isAdaptive =
      options.maxWindowSize !== undefined || options.minWindowSize !== undefined;
    this.maxWindowSize = Math.max(initialWindow, Math.floor(options.maxWindowSize ?? initialWindow));
    this.minWindowSize = Math.max(
      1,
      Math.min(
        initialWindow,
        Math.floor(options.minWindowSize ?? (this.isAdaptive ? 1 : initialWindow)),
      ),
    );
    this.fixedIncreaseThreshold =
      options.increaseThreshold !== undefined
        ? Math.max(1, Math.floor(options.increaseThreshold))
        : undefined;
    this._currentWindow = initialWindow;
    this.maxRetries = Math.max(0, Math.floor(options.maxRetries ?? 2));
    this.onWindowChange = options.onWindowChange;
    this.getRetryDelayMs =
      options.getRetryDelayMs ??
      ((error: unknown, attempt: number) => {
        if ((error as Error)?.name === "AbortError") return null;
        const status = (error as { status?: number })?.status;
        if (status === 429 || status === 502 || status === 503 || status === 504 || status === 0) {
          return Math.min(2000, 250 * 2 ** (attempt - 1));
        }
        return null;
      });
  }

  get currentWindowSize(): number {
    return this._currentWindow;
  }

  private recordAckSuccess(): void {
    if (!this.isAdaptive) return;
    this.consecutiveAcks++;
    const threshold = this.fixedIncreaseThreshold ?? this._currentWindow;
    if (this.consecutiveAcks >= threshold) {
      this.consecutiveAcks = 0;
      if (this._currentWindow < this.maxWindowSize) {
        const prev = this._currentWindow;
        this._currentWindow = Math.min(this.maxWindowSize, this._currentWindow + 1);
        this.onWindowChange?.(this._currentWindow, prev, "ack");
      }
    }
  }

  private recordAckFailure(): void {
    if (!this.isAdaptive) return;
    this.consecutiveAcks = 0;
    const next = Math.max(this.minWindowSize, Math.floor(this._currentWindow / 2));
    if (next !== this._currentWindow) {
      const prev = this._currentWindow;
      this._currentWindow = next;
      this.onWindowChange?.(this._currentWindow, prev, "nack");
    }
  }

  enqueue<R>(run: (attempt: number) => Promise<R>, signal?: AbortSignal): Promise<R> {
    if (signal?.aborted) {
      return Promise.reject(new DOMException("Aborted", "AbortError"));
    }
    return new Promise<R>((resolve, reject) => {
      this.pending.push({ run, signal, resolve, reject, attempt: 0 });
      this.pump();
    });
  }

  private pump(): void {
    while (this.active < this._currentWindow && this.pending.length > 0) {
      const task = this.pending.shift()!;
      if (task.signal?.aborted) {
        task.reject(new DOMException("Aborted", "AbortError"));
        continue;
      }
      this.execute(task);
    }
  }

  private execute(task: QueuedTask<any>): void {
    this.active++;
    task.attempt++;
    void Promise.resolve()
      .then(() => task.run(task.attempt))
      .then((value) => {
        this.active--;
        this.recordAckSuccess();
        task.resolve(value);
        this.pump();
      })
      .catch(async (error: unknown) => {
        if ((error as Error)?.name !== "AbortError") {
          this.recordAckFailure();
        }
        const delayMs =
          !task.signal?.aborted && task.attempt <= this.maxRetries
            ? this.getRetryDelayMs(error, task.attempt)
            : null;
        if (delayMs !== null && delayMs >= 0) {
          try {
            await sleep(delayMs, task.signal);
          } catch (abortErr) {
            this.active--;
            task.reject(abortErr);
            this.pump();
            return;
          }
          this.active--;
          if (task.signal?.aborted) {
            task.reject(new DOMException("Aborted", "AbortError"));
            this.pump();
            return;
          }
          this.execute(task);
          return;
        }
        this.active--;
        task.reject(error);
        this.pump();
      });
  }
}
