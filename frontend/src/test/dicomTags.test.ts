import { expect, it } from "vitest";
import { parseDicomTags } from "../features/viewer-2d/clinicalTools";

const el = (group: number, element: number, vr: string, text: string) => {
  const value = new TextEncoder().encode(text.length % 2 ? text + " " : text);
  const out = new Uint8Array(8 + value.length), view = new DataView(out.buffer);
  view.setUint16(0, group, true); view.setUint16(2, element, true);
  out.set(new TextEncoder().encode(vr), 4); view.setUint16(6, value.length, true);
  out.set(value, 8);
  return out;
};
const ul = (group: number, element: number, n: number) => {
  const out = new Uint8Array(12), view = new DataView(out.buffer);
  view.setUint16(0, group, true); view.setUint16(2, element, true);
  out.set(new TextEncoder().encode("UL"), 4); view.setUint16(6, 4, true); view.setUint32(8, n, true);
  return out;
};

it("names file-meta tags and tells private tags from unlisted standard tags", async () => {
  const meta = [el(2, 0x0002, "UI", "1.2.840.10008.5.1.4.1.1.2\0"), el(2, 0x0010, "UI", "1.2.840.10008.1.2.1\0")];
  const metaLength = meta.reduce((n, part) => n + part.length, 0);
  const parts = [new Uint8Array(128), new TextEncoder().encode("DICM"), ul(2, 0, metaLength), ...meta,
    el(8, 0x0005, "CS", "ISO_IR 100"), el(9, 0x0010, "LO", "QA PRIV"), el(0x10, 0x0010, "PN", "SYN^QA")];
  const tags = await parseDicomTags(new Blob(parts));
  const name = (tag: string) => tags.find((row) => row.tag === tag)?.name;
  expect(name("0002,0000")).toBe("FileMetaInformationGroupLength");
  expect(name("0002,0002")).toBe("MediaStorageSOPClassUID");
  expect(name("0009,0010")).toBe("Private Tag");
  expect(name("0008,0005")).toBe("(표준 태그 · 이름 미등록)");
  expect(name("0010,0010")).toBe("PatientName");
});

it("names the standard tags the live inspector showed as unlisted", async () => {
  const meta = [el(2, 0x0010, "UI", "1.2.840.10008.1.2.1\0")];
  const parts = [new Uint8Array(128), new TextEncoder().encode("DICM"), ul(2, 0, meta[0].length), ...meta,
    el(0x10, 0x0021, "LO", "PACS-EDU-SYNTH"), el(0x20, 0x0010, "SH", "STUDY-CT"),
    el(0x20, 0x0052, "UI", "2.25.1\0"), el(0x20, 0x4000, "LT", "phantom")];
  const tags = await parseDicomTags(new Blob(parts));
  const name = (tag: string) => tags.find((row) => row.tag === tag)?.name;
  expect(name("0010,0021")).toBe("IssuerOfPatientID");
  expect(name("0020,0010")).toBe("StudyID");
  expect(name("0020,0052")).toBe("FrameOfReferenceUID");
  expect(name("0020,4000")).toBe("ImageComments");
});
