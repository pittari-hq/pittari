import { useEffect, useRef } from "react";
import * as THREE from "three";
import { build, type Built } from "./scenes";

/**
 * The landing page's moving background. It follows the pointer, and drifts on
 * its own when there is no pointer to follow (touch screens, or a still mouse).
 */
export default function Backdrop() {
  const holder = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const host = holder.current;
    if (!host) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: false, alpha: false });
    } catch {
      return; // No WebGL: the page works without the background.
    }
    const canvas = renderer.domElement;
    canvas.style.cssText = "display:block;width:100%;height:100%";
    host.appendChild(canvas);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(dpr);

    const still =
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let w = 0;
    let h = 0;
    let built: Built | null = null;
    const rebuild = () => {
      w = window.innerWidth;
      h = window.innerHeight;
      renderer.setSize(w, h, false);
      built?.dispose();
      built = build(renderer, w, h);
    };
    rebuild();

    // Pointer, in pixels from the centre with y up.
    let tx = w * 0.18;
    let ty = 0;
    let px = tx;
    let py = ty;
    let lastMove = -Infinity;
    const onMove = (e: PointerEvent) => {
      tx = e.clientX - w / 2;
      ty = h / 2 - e.clientY;
      lastMove = performance.now();
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerdown", onMove, { passive: true });

    let resizeTimer = 0;
    const onResize = () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(rebuild, 120);
    };
    window.addEventListener("resize", onResize);

    let frame = 0;
    let last = performance.now();
    const start = last;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (document.hidden || !built) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = (now - start) / 1000;
      if (now - lastMove > 2500) {
        tx = Math.sin(t * 0.31) * w * 0.34;
        // Centred on the horizon, so the sun rises clear of it and sets fully behind it.
        ty = h * (-0.27 + Math.sin(t * 0.47 + 1.3) * 0.15);
      }
      const ease = Math.min(1, dt * 7);
      px += (tx - px) * ease;
      py += (ty - py) * ease;
      built.frame(renderer, t, dt, px, py);
    };

    if (still) {
      // No animation: draw the picture as it looks once it has settled.
      for (let i = 0; i < 90; i++)
        built!.frame(
          renderer,
          60 + i / 60,
          1 / 60,
          px + Math.sin(i / 14) * w * 0.2,
          py,
        );
    } else {
      frame = requestAnimationFrame(tick);
    }

    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(resizeTimer);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerdown", onMove);
      window.removeEventListener("resize", onResize);
      built?.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    };
  }, []);

  return (
    <div
      ref={holder}
      aria-hidden
      className="pointer-events-none fixed inset-0"
    />
  );
}
