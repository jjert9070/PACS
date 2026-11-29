import { triggerDownload } from "./clinicalTools";

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("스냅샷 이미지 합성 실패"));
    img.src = src;
  });
}

export async function captureElementSnapshot(
  container: HTMLElement | null,
  filename: string,
): Promise<boolean> {
  if (!container) return false;
  const rect = container.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));
  const minTargetDim = 1280;
  const adaptiveScale = Math.max(1, minTargetDim / Math.max(width, height));
  const dpr = Math.max(2, Math.min(4, (window.devicePixelRatio || 1) * adaptiveScale));
  const out = document.createElement("canvas");
  out.width = Math.round(width * dpr);
  out.height = Math.round(height * dpr);
  const ctx = out.getContext("2d");
  if (!ctx) return false;
  ctx.scale(dpr, dpr);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.fillStyle = "#000000";
  ctx.fillRect(0, 0, width, height);

  // 0) Ask any active WebGL renderers (VTK.js 3D/MPR or Cornerstone3D 2D) to capture or flush a fresh frame
  //    before reading their drawing buffer (WebGL preserveDrawingBuffer defaults to false).
  const webglCaptures: Array<{
    canvas: HTMLCanvasElement;
    promise: Promise<string>;
  }> = [];
  window.dispatchEvent(
    new CustomEvent("pacs:collect-webgl-snapshots", {
      detail: { captures: webglCaptures },
    }),
  );
  window.dispatchEvent(new CustomEvent("pacs:prepare-snapshot"));

  const capturedImages = new Map<HTMLCanvasElement, HTMLImageElement>();
  if (webglCaptures.length > 0) {
    await Promise.all(
      webglCaptures.map(async ({ canvas, promise }) => {
        try {
          const dataUrl = await promise;
          if (dataUrl) {
            const img = await loadImage(dataUrl);
            capturedImages.set(canvas, img);
          }
        } catch {
          /* Fall back to direct drawImage */
        }
      }),
    );
  }

  // 1) Draw all visible WebGL / 2D canvases (Cornerstone3D or VTK.js 2x2 cells)
  const canvases = Array.from(container.querySelectorAll("canvas"));
  for (const canvas of canvases) {
    const style = window.getComputedStyle(canvas);
    if (style.visibility === "hidden" || style.display === "none") continue;
    const cRect = canvas.getBoundingClientRect();
    if (cRect.width <= 0 || cRect.height <= 0) continue;
    const drawSource = capturedImages.get(canvas) ?? canvas;
    try {
      ctx.save();
      if (style.filter && style.filter !== "none") {
        ctx.filter = style.filter;
      }
      ctx.drawImage(
        drawSource,
        cRect.left - rect.left,
        cRect.top - rect.top,
        cRect.width,
        cRect.height,
      );
      ctx.restore();
    } catch {
      ctx.restore();
      /* Ignore WebGL canvases without preserved drawing buffer */
    }
  }

  // 2) Draw fallback <img> elements if present (preserving object-fit: contain aspect ratio)
  const imgs = Array.from(container.querySelectorAll("img"));
  for (const img of imgs) {
    if (!img.complete || img.naturalWidth === 0) continue;
    const iRect = img.getBoundingClientRect();
    if (iRect.width <= 0 || iRect.height <= 0) continue;
    let dx = iRect.left - rect.left;
    let dy = iRect.top - rect.top;
    let dw = iRect.width;
    let dh = iRect.height;
    const fit = window.getComputedStyle(img).objectFit;
    if (fit === "contain" && img.naturalWidth > 0 && img.naturalHeight > 0) {
      const scale = Math.min(
        iRect.width / img.naturalWidth,
        iRect.height / img.naturalHeight,
      );
      dw = img.naturalWidth * scale;
      dh = img.naturalHeight * scale;
      dx += (iRect.width - dw) / 2;
      dy += (iRect.height - dh) / 2;
    }
    try {
      ctx.drawImage(img, dx, dy, dw, dh);
    } catch {
      /* Ignore tainted images */
    }
  }

  // 3) Draw SVG annotation/drawing overlays (including fallback SVG <image>)
  const svgs = Array.from(container.querySelectorAll("svg.canvas-overlay"));
  const serializer = new XMLSerializer();
  for (const svg of svgs) {
    const sRect = svg.getBoundingClientRect();
    if (sRect.width <= 0 || sRect.height <= 0) continue;
    const clone = svg.cloneNode(true) as SVGSVGElement;
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    if (!clone.hasAttribute("viewBox")) {
      clone.setAttribute(
        "viewBox",
        `0 0 ${Math.round(sRect.width)} ${Math.round(sRect.height)}`,
      );
    }
    clone.setAttribute("width", String(Math.round(sRect.width * dpr)));
    clone.setAttribute("height", String(Math.round(sRect.height * dpr)));
    const xml = serializer.serializeToString(clone);
    const blob = new Blob([xml], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    try {
      const svgImg = await loadImage(url);
      ctx.drawImage(
        svgImg,
        sRect.left - rect.left,
        sRect.top - rect.top,
        sRect.width,
        sRect.height,
      );
    } catch {
      /* Skip SVG if serialization fails */
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  // 4) Draw 4-corner DICOM overlay text and MPR labels
  const labels = Array.from(
    container.querySelectorAll<HTMLElement>(".dicom-overlay, .mpr-label"),
  );
  ctx.font = "12px ui-monospace, SFMono-Regular, Consolas, monospace";
  ctx.fillStyle = "#e2e8f0";
  ctx.shadowColor = "rgba(0,0,0,0.85)";
  ctx.shadowBlur = 3;
  for (const el of labels) {
    const eRect = el.getBoundingClientRect();
    if (eRect.width <= 0 || eRect.height <= 0) continue;
    const lines = (el.innerText || "").split("\n").filter(Boolean);
    ctx.save();
    ctx.beginPath();
    ctx.rect(
      eRect.left - rect.left,
      eRect.top - rect.top,
      eRect.width,
      eRect.height + 4,
    );
    ctx.clip();
    lines.forEach((line, idx) => {
      ctx.fillText(
        line,
        eRect.left - rect.left + 4,
        eRect.top - rect.top + 14 + idx * 15,
      );
    });
    ctx.restore();
  }

  const png = await new Promise<Blob | null>((resolve, reject) => {
    try {
      out.toBlob(resolve, "image/png");
    } catch (error) {
      reject(error);
    }
  }).catch(() => null);
  if (!png) return false;
  triggerDownload(png, filename);
  return true;
}
