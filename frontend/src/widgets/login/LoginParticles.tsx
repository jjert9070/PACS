import { useEffect, useRef } from "react";

export function LoginParticles({ paused }: { paused: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const element = canvas.current;
    if (!element || !window.matchMedia || paused) return;
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (preference.matches) return;
    const context = element.getContext("2d");
    if (!context) return;
    let frame = 0,
      stopped = false,
      width = 1,
      height = 1,
      last = 0;
    const points = Array.from({ length: 48 }, (_, i) => ({
      x: Math.random(),
      y: Math.random(),
      size: 1 + Math.random(),
      alpha: 0.12 + Math.random() * 0.18,
      cyan: i % 4 === 0,
    }));
    const resize = () => {
      const bounds = element.getBoundingClientRect(),
        ratio = Math.min(2, window.devicePixelRatio || 1);
      width = Math.max(1, bounds.width);
      height = Math.max(1, bounds.height);
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
    };
    const draw = (now: number) => {
      if (stopped || preference.matches || document.hidden) return;
      const delta = last ? Math.min(2, (now - last) / 16.667) : 1;
      last = now;
      context.clearRect(0, 0, width, height);
      for (const point of points) {
        point.y -= (0.15 * delta) / height;
        if (point.y < 0) point.y = 1;
        context.globalAlpha = point.alpha;
        context.fillStyle = point.cyan ? "#38BDF8" : "#94A3B8";
        context.beginPath();
        context.arc(
          point.x * width,
          point.y * height,
          point.size / 2,
          0,
          Math.PI * 2,
        );
        context.fill();
      }
      context.globalAlpha = 1;
      frame = requestAnimationFrame(draw);
    };
    const restart = () => {
      cancelAnimationFrame(frame);
      context.clearRect(0, 0, width, height);
      last = 0;
      if (!preference.matches && !document.hidden)
        frame = requestAnimationFrame(draw);
    };
    const observer = new ResizeObserver(() => {
      resize();
      restart();
    });
    observer.observe(element);
    resize();
    restart();
    preference.addEventListener("change", restart);
    document.addEventListener("visibilitychange", restart);
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      preference.removeEventListener("change", restart);
      document.removeEventListener("visibilitychange", restart);
      element.width = 0;
      element.height = 0;
    };
  }, [paused]);
  return <canvas ref={canvas} className="login-particles" aria-hidden="true" />;
}
