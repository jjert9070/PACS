import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import dicomParser from "dicom-parser";
import { expect, it } from "vitest";
import { readSource } from "../dicom";

it("compares received DICOM to the registered hash even without an HTTP digest", async () => {
  const bytes = Uint8Array.from(readFileSync("../samples/dicom/ct_phantom.dcm"));
  const hash = createHash("sha256").update(bytes).digest("hex");
  const dicom = dicomParser.parseDicom(bytes);
  const study = {
    issuer: dicom.string("x00100021")!,
    patient_id: dicom.string("x00100020")!,
    study_id: dicom.string("x0020000d")!,
  };
  const series = {
    study_id: study.study_id,
    series_id: dicom.string("x0020000e")!,
    modality: "CT",
    body_region: "",
  };
  const instance = {
    sop_uid: dicom.string("x00080018")!,
    sop_class_uid: dicom.string("x00080016")!,
    frame_count: 1,
    modality: "CT",
    body_region: "",
    original_key: hash + ".dcm",
  };
  const blob = { size: bytes.length, arrayBuffer: async () => bytes.buffer } as Blob;
  expect((await readSource(blob, study, series, instance)).hash).toBe(hash);
  const other = "0".repeat(64);
  await expect(readSource(blob, study, series, { ...instance, original_key: other + ".dcm" }, hash))
    .rejects.toThrow("등록된 원본 해시");
  await expect(readSource(blob, study, series, instance, other))
    .rejects.toThrow("등록된 원본 해시");
});