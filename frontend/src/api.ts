import type { Session } from "./types";
import {
  encodeRequest,
  extractDisplayMapping,
  canonicalJson,
} from "./canonical-json";

export const ERROR_TEXT: Record<number, string> = {
  400: "입력 내용을 확인하세요.",
  401: "인증에 실패했습니다. 다시 로그인하세요.",
  403: "이 자료를 열거나 변경할 권한이 없습니다.",
  404: "요청한 기록이나 원본이 없습니다.",
  409: "다른 저장과 충돌했습니다. 현재 초안을 유지했습니다.",
  413: "20 MB를 초과하는 파일은 업로드할 수 없습니다.",
  422: "지원 조건 또는 원본 참조를 확인하세요.",
  429: "요청이 너무 빠르게 반복되고 있습니다. 잠시 후 다시 시도하세요.",
  502: "저장소 또는 외부 서비스 요청에 실패했습니다.",
  503: "서비스 또는 Orthanc 연결을 사용할 수 없습니다.",
  504: "응답 대기 시간을 초과했습니다. 저장 요청은 보존했으니 같은 요청으로 다시 시도하세요.",
};
export class ApiError extends Error {
  constructor(
    public status: number,
    public payload: any = null,
  ) {
    super(
      ERROR_TEXT[status] ||
        "요청에 실패했습니다. 연결 상태를 확인하고 다시 시도하세요.",
    );
    this.name = "ApiError";
  }
  get code(): string {
    return typeof this.payload?.code === "string"
      ? this.payload.code
      : `http_${this.status}`;
  }
}
export class StaleRequest extends Error {
  constructor() {
    super("취소된 요청");
    this.name = "AbortError";
  }
}
export class ApiClient {
  private session: Session | null = null;
  private epoch = 0;
  private sessionController = new AbortController();
  constructor(
    private expired: () => void = () => {},
    private base = "/api/v1",
  ) {}
  setSession(session: Session | null) {
    this.sessionController.abort();
    this.sessionController = new AbortController();
    this.session = session;
    this.epoch++;
  }
  getSession() {
    return this.session;
  }
  private async consume<T>(
    response: Response,
    epoch: number,
    kind: "json" | "blob" | "text",
  ): Promise<T> {
    const data = await response[kind]();
    if (epoch !== this.epoch) throw new StaleRequest();
    return data as T;
  }
  async response(
    path: string,
    init: RequestInit = {},
    authenticated = true,
  ): Promise<Response> {
    const epoch = this.epoch;
    const session = this.session;
    if (authenticated && !session) throw new ApiError(401);
    const headers = new Headers(init.headers);
    if (authenticated)
      headers.set("Authorization", `Bearer ${session!.id_token}`);
    let response: Response;
    try {
      response = await fetch(this.base + path, {
        ...init,
        signal: AbortSignal.any([
          this.sessionController.signal,
          AbortSignal.timeout(120000),
          ...(init.signal ? [init.signal] : []),
        ]),
        headers,
        cache: "no-store",
        redirect: "error",
      });
    } catch (error) {
      if ((error as Error).name === "AbortError") throw error;
      if ((error as Error).name === "TimeoutError") throw new ApiError(504);
      throw new ApiError(0);
    }
    if (epoch !== this.epoch) throw new StaleRequest();
    if (!response.ok) {
      let data: any = null;
      try {
        data = await response.json();
      } catch {
        /* HTML gateway failures remain explicit errors. */
      }
      if (epoch !== this.epoch) throw new StaleRequest();
      if (response.status === 401 && authenticated) {
        this.setSession(null);
        this.expired();
      }
      throw new ApiError(response.status, data?.detail ?? data);
    }
    return response;
  }
  async get<T>(
    path: string,
    authenticated = true,
    signal?: AbortSignal,
  ): Promise<T> {
    const epoch = this.epoch;
    const response = await this.response(path, { signal }, authenticated);
    if (path.split("?")[0].endsWith("/context")) {
      const raw = await this.consume<string>(response, epoch, "text"),
        context = JSON.parse(raw),
        mapping = extractDisplayMapping(raw);
      if (
        canonicalJson(JSON.parse(mapping)) !==
        canonicalJson(context.display_mapping)
      )
        throw new Error("정규 표시 문맥을 보존하지 못했습니다.");
      return { ...context, display_mapping_json: mapping } as T;
    }
    return this.consume<T>(response, epoch, "json");
  }
  async post<T>(
    path: string,
    data: unknown,
    authenticated = true,
    signal?: AbortSignal,
  ): Promise<T> {
    const epoch = this.epoch;
    const response = await this.response(
      path,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: encodeRequest(path, data),
        signal,
      },
      authenticated,
    );
    return this.consume<T>(response, epoch, "json");
  }
  async upload<T>(path: string, form: FormData): Promise<T> {
    const epoch = this.epoch;
    const response = await this.response(path, { method: "POST", body: form });
    return this.consume<T>(response, epoch, "json");
  }
  async binary(path: string, data?: unknown, signal?: AbortSignal) {
    const epoch = this.epoch;
    const response = await this.response(
      path,
      data === undefined
        ? { signal }
        : {
            signal,
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(data),
          },
    );
    return {
      blob: await this.consume<Blob>(response, epoch, "blob"),
      headers: response.headers,
    };
  }
}
export function query(
  values: Record<string, string | number | boolean | null | undefined>,
): string {
  const result = new URLSearchParams();
  for (const [name, value] of Object.entries(values))
    if (value !== undefined && value !== null && value !== "")
      result.set(name, String(value));
  return result.size ? "?" + result : "";
}
export const segment = (value: string) => encodeURIComponent(value);
export const seriesPath = (study: string, series: string) =>
  `/studies/${segment(study)}/series/${segment(series)}`;
export function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function assertUpload(file: File) {
  if (file.size > 20 * 1024 * 1024) throw new ApiError(413);
  if (!file.size) throw new ApiError(422);
}
export async function collectPages<T>(
  loader: (token: string) => Promise<{ items: T[]; next: string }>,
): Promise<T[]> {
  let token = "";
  const seen = new Set<string>();
  const items: T[] = [];
  for (;;) {
    const result = await loader(token);
    items.push(...result.items);
    if (!result.next) return items;
    if (seen.has(result.next))
      throw new ApiError(502, { code: "repeated_page_token" });
    seen.add(result.next);
    token = result.next;
  }
}
