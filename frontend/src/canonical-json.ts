/** Preserve the server's JSON number lexemes (1.0 vs 1) for strict C provenance checks. */
import { safeRandomHex32 } from "./cryptoCompat";

export function canonicalJson(value: unknown): string {
  if (Array.isArray(value))
    return "[" + value.map(canonicalJson).join(",") + "]";
  if (value && typeof value === "object")
    return (
      "{" +
      Object.entries(value)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, item]) => JSON.stringify(key) + ":" + canonicalJson(item))
        .join(",") +
      "}"
    );
  return JSON.stringify(value);
}
export function extractDisplayMapping(raw: string): string {
  const match = /"display_mapping"\s*:\s*/.exec(raw);
  if (!match) throw new Error("정규 표시 문맥이 없습니다.");
  const start = match.index + match[0].length;
  if (raw[start] !== "{") throw new Error("정규 표시 문맥이 객체가 아닙니다.");
  let level = 0,
    quoted = false,
    escaped = false;
  for (let index = start; index < raw.length; index++) {
    const character = raw[index];
    if (quoted) {
      if (escaped) escaped = false;
      else if (character === "\\") escaped = true;
      else if (character === '"') quoted = false;
      continue;
    }
    if (character === '"') {
      quoted = true;
      continue;
    }
    if (character === "{" || character === "[") level++;
    else if (character === "}" || character === "]") {
      level--;
      if (level === 0) {
        const mapping = raw.slice(start, index + 1);
        JSON.parse(mapping);
        return mapping;
      }
    }
  }
  throw new Error("정규 표시 문맥 JSON이 완전하지 않습니다.");
}
export function encodeRequest(path: string, data: unknown): string {
  const request = data as any;
  if (path !== "/reviews" || !request?.wire_display_mapping)
    return JSON.stringify(data);
  const raw = request.wire_display_mapping;
  if (
    typeof raw !== "string" ||
    canonicalJson(JSON.parse(raw)) !==
      canonicalJson(request.draft?.display_mapping)
  )
    throw new Error("보존한 정규 표시 문맥과 저장 요청이 다릅니다.");
  const { wire_display_mapping, ...payload } = request;
  const original = JSON.stringify(payload);
  let marker: string;
  do {
    marker = "PACS_CANONICAL_" + safeRandomHex32();
  } while (original.includes(marker));
  return JSON.stringify({
    ...payload,
    draft: { ...payload.draft, display_mapping: marker },
  }).replace(JSON.stringify(marker), raw);
}
