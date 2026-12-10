import { describe, expect, it, vi } from "vitest";
import {
  ApiClient,
  ApiError,
  assertUpload,
  collectPages,
  query,
  seriesPath,
} from "../shared/api";
const session = {
  uid: "owner",
  email: "qa@example.com",
  id_token: "memory-token",
};
describe("authenticated transport", () => {
  it("sends bearer only to protected same-origin API paths", async () => {
    const fetch = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("{}"));
    const api = new ApiClient();
    api.setSession(session);
    await api.get("/studies");
    expect(
      new Headers(fetch.mock.calls[0][1]?.headers).get("Authorization"),
    ).toBe("Bearer memory-token");
    expect(fetch.mock.calls[0][0]).toBe("/api/v1/studies");
    fetch.mockResolvedValue(new Response("{}"));
    await api.get("/health", false);
    expect(
      new Headers(fetch.mock.calls[1][1]?.headers).has("Authorization"),
    ).toBe(false);
  });
  it.each([401, 403, 409, 413, 503])(
    "preserves HTTP %i as a failure instead of an empty list",
    async (status) => {
      const expired = vi.fn();
      vi.spyOn(globalThis, "fetch").mockResolvedValue(
        new Response(JSON.stringify({ detail: { code: "specific" } }), {
          status,
        }),
      );
      const api = new ApiClient(expired);
      api.setSession(session);
      await expect(api.get("/studies")).rejects.toMatchObject({
        status,
        payload: { code: "specific" },
      });
      expect(expired).toHaveBeenCalledTimes(status === 401 ? 1 : 0);
      expect(api.getSession()).toEqual(status === 401 ? null : session);
    },
  );
  it("rejects a delayed response after logout or account replacement", async () => {
    let resolve!: (r: Response) => void;
    vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise((r) => (resolve = r)),
    );
    const api = new ApiClient();
    api.setSession(session);
    const request = api.get("/studies");
    api.setSession({ ...session, uid: "other", id_token: "other" });
    resolve(new Response("{}"));
    await expect(request).rejects.toMatchObject({ name: "AbortError" });
  });
  it("checks the epoch again after the response body finishes", async () => {
    let resolve!: (data: unknown) => void;
    const response = {
      ok: true,
      json: () => new Promise((r) => (resolve = r)),
    } as Response;
    vi.spyOn(globalThis, "fetch").mockResolvedValue(response);
    const api = new ApiClient();
    api.setSession(session);
    const request = api.get("/studies");
    await Promise.resolve();
    await Promise.resolve();
    api.setSession(null);
    resolve({ studies: ["old-owner"] });
    await expect(request).rejects.toMatchObject({ name: "AbortError" });
  });
  it("blocks empty and oversized uploads before issuing network requests", () => {
    expect(() => assertUpload(new File([], "empty.dcm"))).toThrow(ApiError);
    expect(() => assertUpload({ size: 20 * 1024 * 1024 + 1 } as File)).toThrow(
      ApiError,
    );
    expect(() =>
      assertUpload({ size: 20 * 1024 * 1024 } as File),
    ).not.toThrow();
  });
  it("keeps a slow upload alive while bytes move and times out stalled server processing", async () => {
    vi.useFakeTimers();
    const xhr = {
      upload: {} as { onprogress: (event: Partial<ProgressEvent>) => void; onload: () => void },
      open: vi.fn(),
      setRequestHeader: vi.fn(),
      send: vi.fn(),
      onabort: () => {},
      onloadend: () => {},
      abort() { this.onabort(); this.onloadend(); },
    };
    vi.stubGlobal("XMLHttpRequest", class { constructor() { return xhr; } });
    try {
      const api = new ApiClient();
      api.setSession(session);
      const progress = vi.fn();
      const upload = api.upload("/instances", new FormData(), progress);
      const timedOut = expect(upload).rejects.toMatchObject({ status: 504 });
      await vi.advanceTimersByTimeAsync(90_000);
      xhr.upload.onprogress({ loaded: 8, total: 16, lengthComputable: true });
      await vi.advanceTimersByTimeAsync(90_000);
      expect(progress).toHaveBeenLastCalledWith(50);
      xhr.upload.onload();
      expect(progress).toHaveBeenLastCalledWith(100);
      await vi.advanceTimersByTimeAsync(120_000);
      await timedOut;
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });
  it("names the Firestore failure instead of a generic gateway error", async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          detail: { code: "firestore_quota_exceeded", message: "server text" },
        }),
        { status: 429, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    try {
      const client = new ApiClient();
      client.setSession(session);
      const error = (await client.get("/studies").catch((e) => e)) as ApiError;
      expect(error).toBeInstanceOf(ApiError);
      expect(error.status).toBe(429);
      expect(error.code).toBe("firestore_quota_exceeded");
      expect(error.message).toContain("Firestore");
      expect(new ApiError(503, { code: "firestore_unavailable" }).message).toContain("연결할 수 없습니다");
      expect(new ApiError(502).message).toBe("저장소 또는 외부 서비스 요청에 실패했습니다.");
    } finally {
      vi.unstubAllGlobals();
    }
  });
  it("escapes identifiers and query text without path injection", () => {
    expect(seriesPath("a/b", "c?d")).toBe("/studies/a%2Fb/series/c%3Fd");
    expect(query({ issuer: "A&B", frame: 0, empty: "" })).toBe(
      "?issuer=A%26B&frame=0",
    );
  });
});
describe("pagination", () => {
  it("loads more than 50 slices, and detects repeated cursor corruption", async () => {
    const load = vi.fn(async (token: string) => ({
      items: Array.from({ length: 50 }, (_, i) => Number(token || 0) + i),
      next: token ? "" : "50",
    }));
    expect(await collectPages(load)).toHaveLength(100);
    expect(load.mock.calls).toEqual([[""], ["50"]]);
    await expect(
      collectPages(async () => ({ items: [], next: "repeat" })),
    ).rejects.toMatchObject({ status: 502 });
  });
});
