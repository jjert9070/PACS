import dicomParser from "dicom-parser";
import { sha256Hex } from "../../shared/lib/cryptoCompat";
import type { DicomSource, Instance, Series, Study } from "../study/types";

export async function readSource(
  blob: Blob,
  study: Study,
  series: Series,
  instance: Instance,
  expectedHash?: string | null,
): Promise<DicomSource> {
  if (blob.size > 20 * 1024 * 1024 || !blob.size)
    throw new Error("원본 크기가 지원 범위를 벗어났습니다.");
  const buffer = await blob.arrayBuffer();
  const hash = await sha256Hex(buffer);
  if (instance.original_key !== hash + ".dcm" || (expectedHash != null && expectedHash !== hash))
    throw new Error("등록된 원본 해시와 수신한 DICOM이 다릅니다.");
  let ds;
  try {
    ds = dicomParser.parseDicom(new Uint8Array(buffer), {
      untilTag: "x7fe00010",
    });
  } catch {
    throw new Error(
      "원본 DICOM 헤더를 해석하지 못했습니다. 정상 영상으로 표시하지 않습니다.",
    );
  }
  const value = (tag: string) => ds.string(tag)?.trim() || "";
  const rows = ds.uint16("x00280010") || 0,
    columns = ds.uint16("x00280011") || 0;
  const frameCount = Number(value("x00280008") || "1");
  if (
    !rows ||
    !columns ||
    !Number.isInteger(frameCount) ||
    frameCount < 1 ||
    frameCount > 1000 ||
    rows * columns * frameCount > 200_000_000
  )
    throw new Error("원본 크기 또는 프레임 수가 지원 범위를 벗어났습니다.");
  if (
    value("x0020000d") !== study.study_id ||
    value("x0020000e") !== series.series_id ||
    value("x00080018") !== instance.sop_uid ||
    value("x00100020") !== study.patient_id ||
    value("x00100021") !== study.issuer
  )
    throw new Error(
      "선택한 환자·검사·시리즈와 DICOM 원본의 식별 정보가 다릅니다.",
    );
  const metadata: Record<string, string> = {};
  for (const [name, tag] of Object.entries({
    name: "x00100010",
    sex: "x00100040",
    birth: "x00100030",
    acquired: "x00080020",
    description: "x00081030",
    accession: "x00080050",
    physician: "x00080090",
    orientation: "x00200037",
    position: "x00200032",
    pixelSpacing: "x00280030",
    center: "x00281050",
    width: "x00281051",
    burnedIn: "x00280301",
    transferSyntax: "x00020010",
    sopClassUid: "x00080016",
  }))
    metadata[name] = value(tag);
  return {
    blob,
    hash,
    rows,
    columns,
    frameCount,
    metadata,
    modality: value("x00080060") || series.modality,
    study,
    series,
    instance,
  };
}
