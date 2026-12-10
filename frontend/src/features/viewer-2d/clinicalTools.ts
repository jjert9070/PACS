import { download } from "../../shared/lib/download";
import dicomParser from "dicom-parser";
import type { Pane } from "../../entities";
import { formatDrawingLabel, formatMeasurement } from "../../entities/report";

export type DicomTagEntry = {
  tag: string;
  name: string;
  vr: string;
  value: string;
};

const TAG_NAMES: Record<string, string> = {
  "0002,0000": "FileMetaInformationGroupLength",
  "0002,0001": "FileMetaInformationVersion",
  "0002,0002": "MediaStorageSOPClassUID",
  "0002,0003": "MediaStorageSOPInstanceUID",
  "0002,0010": "TransferSyntaxUID",
  "0002,0012": "ImplementationClassUID",
  "0002,0013": "ImplementationVersionName",
  "0008,0016": "SOPClassUID",
  "0008,0018": "SOPInstanceUID",
  "0008,0008": "ImageType",
  "0008,0020": "StudyDate",
  "0008,0021": "SeriesDate",
  "0008,0030": "StudyTime",
  "0008,0031": "SeriesTime",
  "0008,0050": "AccessionNumber",
  "0008,0060": "Modality",
  "0008,0070": "Manufacturer",
  "0008,0080": "InstitutionName",
  "0008,1030": "StudyDescription",
  "0008,103e": "SeriesDescription",
  "0010,0010": "PatientName",
  "0010,0020": "PatientID",
  "0010,0021": "IssuerOfPatientID",
  "0010,0030": "PatientBirthDate",
  "0010,0040": "PatientSex",
  "0018,0015": "BodyPartExamined",
  "0018,0050": "SliceThickness",
  "0018,0060": "KVP",
  "0018,0088": "SpacingBetweenSlices",
  "0018,1164": "ImagerPixelSpacing",
  "0020,000d": "StudyInstanceUID",
  "0020,000e": "SeriesInstanceUID",
  "0020,0010": "StudyID",
  "0020,0011": "SeriesNumber",
  "0020,0012": "AcquisitionNumber",
  "0020,0013": "InstanceNumber",
  "0020,0032": "ImagePositionPatient",
  "0020,0037": "ImageOrientationPatient",
  "0020,0052": "FrameOfReferenceUID",
  "0020,1040": "PositionReferenceIndicator",
  "0020,1041": "SliceLocation",
  "0020,4000": "ImageComments",
  "0028,0002": "SamplesPerPixel",
  "0028,0004": "PhotometricInterpretation",
  "0028,0008": "NumberOfFrames",
  "0028,0010": "Rows",
  "0028,0011": "Columns",
  "0028,0030": "PixelSpacing",
  "0028,0100": "BitsAllocated",
  "0028,0101": "BitsStored",
  "0028,0102": "HighBit",
  "0028,0103": "PixelRepresentation",
  "0028,1050": "WindowCenter",
  "0028,1051": "WindowWidth",
  "0028,1052": "RescaleIntercept",
  "0028,1053": "RescaleSlope",
  "0028,1054": "RescaleType",
};

export async function parseDicomTags(blob: Blob): Promise<DicomTagEntry[]> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const dataSet = dicomParser.parseDicom(bytes);
  const entries: DicomTagEntry[] = [];
  for (const [rawKey, el] of Object.entries(dataSet.elements)) {
    if (rawKey === "x7fe00010") {
      entries.push({
        tag: "7FE0,0010",
        name: "PixelData",
        vr: el.vr || "OW",
        value: `[Binary ${el.length.toLocaleString()} bytes]`,
      });
      continue;
    }
    const clean = rawKey.replace(/^x/, "").toLowerCase();
    if (clean.length !== 8) continue;
    const formatted = `${clean.slice(0, 4)},${clean.slice(4, 8)}`;
    const tagUpper = formatted.toUpperCase();
    let value = "";
    try {
      if (el.vr === "US") value = String(dataSet.uint16(rawKey) ?? "");
      else if (el.vr === "SS") value = String(dataSet.int16(rawKey) ?? "");
      else if (el.vr === "UL") value = String(dataSet.uint32(rawKey) ?? "");
      else if (el.vr === "SL") value = String(dataSet.int32(rawKey) ?? "");
      else if (el.vr === "FL") value = String(dataSet.float(rawKey) ?? "");
      else if (el.vr === "FD") value = String(dataSet.double(rawKey) ?? "");
      else if (el.length <= 256) value = (dataSet.string(rawKey) || "").trim();
      else value = `[${el.length} bytes]`;
    } catch {
      value = `[${el.length} bytes]`;
    }
    entries.push({
      tag: tagUpper,
      // Odd groups are private by DICOM rule; anything else is a standard tag missing from this short list.
      name:
        TAG_NAMES[formatted] ||
        (parseInt(clean.slice(0, 4), 16) % 2
          ? "Private Tag"
          : "(표준 태그 · 이름 미등록)"),
      vr: el.vr || "-",
      value: value || "-",
    });
  }
  return entries.sort((a, b) => a.tag.localeCompare(b.tag));
}

export function hangingProtocolFor(
  modality: string,
  hasPrior: boolean,
): { layout: "1x1" | "1x2"; presetIndex: number | null; label: string } {
  const m = (modality || "").toUpperCase();
  if (m === "CT") {
    return {
      layout: hasPrior ? "1x2" : "1x1",
      presetIndex: 0,
      label: hasPrior
        ? "CT Hanging Protocol (1x2 Prior 비교 + Soft Tissue)"
        : "CT Hanging Protocol (1x1 + Soft Tissue)",
    };
  }
  if (m === "CR" || m === "DX" || m === "XA") {
    return {
      layout: hasPrior ? "1x2" : "1x1",
      presetIndex: 1,
      label: hasPrior
        ? `${m} Hanging Protocol (1x2 Prior 비교 + Lung/Chest)`
        : `${m} Hanging Protocol (1x1 + Lung/Chest)`,
    };
  }
  return {
    layout: hasPrior ? "1x2" : "1x1",
    presetIndex: null,
    label: `${m || "DICOM"} Hanging Protocol (${hasPrior ? "1x2 Prior 비교" : "1x1 기본"})`,
  };
}

export function buildMeasurementsCsv(pane: Pane): string {
  const rows: string[][] = [
    ["Frame", "Category", "Kind", "Label", "Measurement", "CalibrationStatus"],
  ];
  const escape = (v: string) => `"${String(v).replaceAll('"', '""')}"`;
  for (const f of Object.values(pane.frames).sort(
    (a, b) => a.ref.frame_index - b.ref.frame_index,
  )) {
    const im = String(f.ref.frame_index + 1);
    for (const a of f.annotations) {
      rows.push([
        im,
        "B_VERIFIED",
        a.kind,
        a.label,
        formatMeasurement(a),
        a.measurement.calibration_status,
      ]);
    }
    for (const d of f.drawings || []) {
      const val =
        d.kind === "angle" || d.kind === "cobb"
          ? `${d.degrees} deg`
          : d.kind === "ctr"
            ? `CTR ${d.ratio} (${(d.ratio * 100).toFixed(1)}%)`
            : d.kind === "probe"
              ? d.value !== null
                ? `${d.value} ${d.unit} (${d.point[0]}, ${d.point[1]})`
                : `(${d.point[0]}, ${d.point[1]})`
              : d.kind === "bidirectional"
                ? d.longMm !== null && d.shortMm !== null
                  ? `${d.longMm} x ${d.shortMm} mm`
                  : `${d.longPx} x ${d.shortPx} px`
                : d.kind === "polygon" ||
                    d.kind === "freehand_roi" ||
                    d.kind === "ellipse" ||
                    d.kind === "magic_wand"
                  ? [
                      d.areaMm2 !== undefined && d.areaMm2 !== null
                        ? `${d.areaMm2} mm2`
                        : d.areaPx !== undefined
                          ? `${d.areaPx} px2`
                          : d.label,
                      d.stats
                        ? `Mean ${d.stats.mean} SD ${d.stats.std} Min ${d.stats.min} Max ${d.stats.max}`
                        : "",
                    ]
                      .filter(Boolean)
                      .join(" | ")
                  : d.kind === "polyline"
                    ? d.lengthMm !== null
                      ? `${d.lengthMm} mm`
                      : `${d.lengthPx} px`
                    : d.kind === "circle3"
                      ? d.radiusMm !== null
                        ? `R=${d.radiusMm} mm`
                        : `R=${d.radiusPx} px`
                      : d.kind === "ref_line"
                        ? d.deltaMm !== null
                          ? `${d.orientation} ${d.deltaMm} mm`
                          : `${d.orientation} ${d.deltaPx} px`
                        : `${formatDrawingLabel(d)} (${d.color})`;
      rows.push([
        im,
        "VIEWER_OVERLAY",
        d.kind,
        formatDrawingLabel(d),
        val,
        "client_overlay",
      ]);
    }
  }
  return "\uFEFF" + rows.map((r) => r.map(escape).join(",")).join("\n");
}

export function exportMeasurementsCsv(pane: Pane) {
  const csv = buildMeasurementsCsv(pane);
  download(
    new Blob([csv], { type: "text/csv;charset=utf-8;" }),
    `pacs-measurements-${pane.source.series.series_id.slice(-8)}.csv`,
  );
}

export function exportStructuredReportJson(pane: Pane) {
  const frames = Object.values(pane.frames).sort(
    (a, b) => a.ref.frame_index - b.ref.frame_index,
  );
  const payload = {
    schema: "pacs_structured_report_export_v1",
    exported_at: new Date().toISOString(),
    study: pane.source.study,
    series: pane.source.series,
    instance: pane.source.instance,
    key_image_frames: frames
      .filter((f) => f.keyImage)
      .map((f) => f.ref.frame_index),
    verified_measurements: frames.flatMap((f) =>
      f.annotations.map((a) => ({
        frame_index: f.ref.frame_index,
        ...a,
      })),
    ),
    viewer_overlays: frames.flatMap((f) =>
      (f.drawings || []).map((d) => ({
        frame_index: f.ref.frame_index,
        ...d,
      })),
    ),
  };
  download(
    new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json;charset=utf-8",
    }),
    `pacs-sr-${pane.source.series.series_id.slice(-8)}.json`,
  );
}
