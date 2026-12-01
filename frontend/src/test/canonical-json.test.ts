import { expect, it, vi } from "vitest";
import {
  canonicalJson,
  encodeRequest,
  extractDisplayMapping,
} from "../shared/lib/canonical-json";
import { ApiClient } from "../shared/api";

const mapping =
  '{"pixel":{"rows":128,"columns":160,"rescale_slope":1.0,"rescale_intercept":-1024.0},"display_mapping":{"center":40.0,"width":400.0,"inverted":false},"note":"a } bracket and \\" quote"}';
it("extracts the complete canonical object including nested braces and escaped text", () => {
  const value = JSON.stringify({
    source_ref: { patient_id: "safe" },
    display_mapping: { a: 'nested } brace and " quote', nested: { value: 1 } },
    calibration: {},
  });
  expect(JSON.parse(extractDisplayMapping(value))).toEqual(
    JSON.parse(value).display_mapping,
  );
  expect(() => extractDisplayMapping('{"display_mapping":{')).toThrow();
});
it("preserves server float lexemes while stripping client wire metadata from the API envelope", () => {
  const raw =
    '{"pixel":{"rows":128,"rescale_slope":1.0},"display_mapping":{"center":40.0,"width":400.0}}';
  const request = {
    draft: {
      schema: "pacs_review_v1",
      display_mapping: JSON.parse(raw),
      annotations: [],
    },
    expected_version: null,
    operation_id: "a".repeat(32),
    wire_display_mapping: raw,
  };
  const encoded = encodeRequest("/reviews", request);
  expect(encoded).toContain('"rescale_slope":1.0');
  expect(encoded).toContain('"rows":128');
  expect(encoded).toContain('"center":40.0');
  expect(encoded).not.toContain("wire_display_mapping");
  expect(JSON.parse(encoded)).toEqual({
    draft: request.draft,
    expected_version: null,
    operation_id: request.operation_id,
  });
  expect(request.draft.display_mapping.pixel.rescale_slope).toBe(1);
});
it("rejects altered raw provenance and never inserts unchecked fragments", () => {
  expect(() =>
    encodeRequest("/reviews", {
      draft: { display_mapping: { x: 1 } },
      wire_display_mapping: '{"x":2}',
    }),
  ).toThrow();
  expect(() =>
    encodeRequest("/reviews", {
      draft: { display_mapping: { x: 1 } },
      wire_display_mapping: '{"x":1},"intruder":true',
    }),
  ).toThrow();
  expect(canonicalJson({ b: [1, 2], a: 3 })).toBe(
    canonicalJson({ a: 3, b: [1, 2] }),
  );
});
it("captures canonical context from the response text before JS normalizes its numeric representation", async () => {
  const raw =
    '{"source_ref":{"schema":"pacs_source_ref_v1"},"display_mapping":{"pixel":{"rescale_slope":1.0},"display_mapping":{"center":40.0}},"calibration":{}}';
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(raw));
  const api = new ApiClient();
  api.setSession({ uid: "owner", email: "qa@example.com", id_token: "memory" });
  const result = await api.get<any>(
    "/studies/a/series/b/instances/c/frames/0/context",
  );
  expect(result.display_mapping_json).toContain("1.0");
  expect(result.display_mapping_json).toContain("40.0");
  expect(result.display_mapping.pixel.rescale_slope).toBe(1);
});
