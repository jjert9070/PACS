function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("스냅샷 이미지 합성 실패"));
    img.src = src;
  });
}

/** Use the DOM's actual font and wrapped line positions when exporting labels. */
export function drawSnapshotLabel(
  ctx: CanvasRenderingContext2D,
  el: HTMLElement,
  origin: Pick<DOMRect, "left" | "top">,
) {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  ctx.save();
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    if (!parent) continue;
    const style = window.getComputedStyle(parent);
    if (style.display === "none" || style.visibility === "hidden") continue;
    ctx.font = `${style.fontStyle || "normal"} ${style.fontWeight || "normal"} ${style.fontSize} ${style.fontFamily}`;
    ctx.fillStyle = style.color;
    const text = node.textContent || "";
    let line = "",
      left = 0,
      top = 0;
    const flush = () => {
      if (line.trim()) ctx.fillText(line, left - origin.left, top - origin.top);
      line = "";
    };
    let offset = 0;
    for (const character of text) {
      range.setStart(node, offset);
      offset += character.length;
      range.setEnd(node, offset);
      const box = range.getBoundingClientRect();
      if (!box.width || !box.height || character === "\n") {
        flush();
        continue;
      }
      if (line && Math.abs(box.top - top) > 0.5) flush();
      if (!line) {
        left = box.left;
        top = box.top;
      }
      line += character;
    }
    flush();
  }
  ctx.restore();
}

/** How long to wait for a WebGL renderer to hand over its frame before drawing its canvas directly. */
export const WEBGL_CAPTURE_TIMEOUT_MS = 3000;

export async function captureElementSnapshot(
  container: HTMLElement | null,
): Promise<Blob | null> {
  if (!container) return null;
  const rect = container.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));
  const minTargetDim = 1280;
  const adaptiveScale = Math.max(1, minTargetDim / Math.max(width, height));
  const dpr = Math.max(
    2,
    Math.min(4, (window.devicePixelRatio || 1) * adaptiveScale),
  );
  const out = document.createElement("canvas");
  out.width = Math.round(width * dpr);
  out.height = Math.round(height * dpr);
  const ctx = out.getContext("2d");
  if (!ctx) return null;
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
          // A renderer that never presents a new frame would otherwise hold the snapshot forever.
          const dataUrl = await Promise.race([
            promise,
            new Promise<string>((resolve) => setTimeout(() => resolve(""), WEBGL_CAPTURE_TIMEOUT_MS)),
          ]);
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
  ctx.shadowColor = "rgba(0,0,0,0.85)";
  ctx.shadowBlur = 3;
  for (const el of labels) {
    const eRect = el.getBoundingClientRect();
    if (eRect.width <= 0 || eRect.height <= 0) continue;
    drawSnapshotLabel(ctx, el, rect);
  }

  return new Promise<Blob | null>((resolve) =>
    out.toBlob(resolve, "image/png"),
  ).catch(() => null);
}
