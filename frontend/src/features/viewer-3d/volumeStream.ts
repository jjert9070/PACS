import type { VtkBundle } from "../../entities";
import { decodeVolume } from "./volume";

export type VolumePreview = {
  plane: string;
  png_b64: string;
  width: number;
  height: number;
  row_spacing_mm: number;
  column_spacing_mm: number;
  position_mm: number;
};

export async function readVolumeResponse(
  response: Response,
  expectedSeries: string,
  onPreview: (previews: VolumePreview[]) => void,
  onProgress: (percent: number) => void,
) {
  if (!response.headers.get("Content-Type")?.startsWith("application/octet-stream")) {
    const bundle: VtkBundle = await response.json();
    if (bundle.series_uid !== expectedSeries) throw new Error("볼륨 시리즈 식별 정보가 다릅니다.");
    return { bundle, scalars: decodeVolume(bundle.vtk_image_data) };
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error("볼륨 스트림을 열지 못했습니다.");
  let chunk = new Uint8Array(0) as Uint8Array<ArrayBufferLike>;
  let offset = 0;
  async function fill(target: Uint8Array, progress = false) {
    let percent = -1;
    for (let written = 0; written < target.length;) {
      if (offset === chunk.length) {
        const next = await reader!.read();
        if (next.done) throw new Error("볼륨 스트림이 도중에 끊겼습니다.");
        chunk = next.value;
        offset = 0;
      }
      const count = Math.min(target.length - written, chunk.length - offset);
      target.set(chunk.subarray(offset, offset + count), written);
      written += count;
      offset += count;
      const next = Math.floor(written * 100 / target.length);
      if (progress && next !== percent) {
        percent = next;
        onProgress(next);
      }
    }
  }
  try {
    const length = new Uint8Array(4);
    await fill(length);
    const size = new DataView(length.buffer).getUint32(0, true);
    if (!size || size > 12 * 1024 * 1024) throw new Error("볼륨 헤더 크기가 올바르지 않습니다.");
    const header = new Uint8Array(size);
    await fill(header);
    const { bundle, preview } = JSON.parse(new TextDecoder().decode(header)) as {
      bundle: VtkBundle; preview: VolumePreview[];
    };
    if (bundle.series_uid !== expectedSeries) throw new Error("볼륨 시리즈 식별 정보가 다릅니다.");
    const data = bundle.vtk_image_data;
    if (!Number.isInteger(data.scalars_length) || data.scalars_length < 1 ||
        data.scalars_length > 64_000_000 || data.scalars_dtype !== "float32" ||
        data.scalars_length !== data.dimensions?.reduce((total, size) => total * size, 1)) {
      throw new Error("볼륨 스칼라 규격이 올바르지 않습니다.");
    }
    if (Array.isArray(preview) && preview.length === 3) onPreview(preview);
    const bytes = new Uint8Array(data.scalars_length * 4);
    await fill(bytes, true);
    if (offset !== chunk.length || !(await reader.read()).done)
      throw new Error("볼륨 스트림 바이트 수가 다릅니다.");
    return { bundle, scalars: decodeVolume(data, bytes) };
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
