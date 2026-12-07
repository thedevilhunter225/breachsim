"use client";

import { useEffect } from "react";

/**
 * Page-wide motion for the server-rendered landing sections:
 *  - [data-reveal] elements rise into view once, as they enter the viewport;
 *  - [data-progress] elements receive --p (0 → 1) as they scroll into view;
 *  - [data-tilt] cards lean towards the pointer, with a glare that follows it.
 * Content stays fully visible without JavaScript and with reduced motion.
 */
export function LandingEffects() {
  useEffect(() => {
    const root = document.querySelector<HTMLElement>(".lp");
    if (!root) return;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const cleanups: Array<() => void> = [];

    if (!reducedMotion && "IntersectionObserver" in window) {
      root.classList.add("lp-motion");
      const observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            entry.target.setAttribute("data-revealed", "");
            observer.unobserve(entry.target);
          }
        },
        { rootMargin: "0px 0px -8% 0px", threshold: 0.08 },
      );
      root.querySelectorAll("[data-reveal]").forEach((element) => observer.observe(element));
      cleanups.push(() => {
        observer.disconnect();
        root.classList.remove("lp-motion");
      });
    }

    const tracked = Array.from(root.querySelectorAll<HTMLElement>("[data-progress]"));
    if (tracked.length) {
      let frame = 0;
      const measure = () => {
        frame = 0;
        const viewport = window.innerHeight;
        for (const element of tracked) {
          const rect = element.getBoundingClientRect();
          // 0 when the element's top meets the bottom of the viewport, 1 once it reaches the top fifth.
          const progress = reducedMotion ? 1 : Math.min(1, Math.max(0, (viewport - rect.top) / (viewport * 0.8)));
          element.style.setProperty("--p", progress.toFixed(4));
        }
      };
      const schedule = () => {
        if (!frame) frame = requestAnimationFrame(measure);
      };
      measure();
      window.addEventListener("scroll", schedule, { passive: true });
      window.addEventListener("resize", schedule);
      cleanups.push(() => {
        cancelAnimationFrame(frame);
        window.removeEventListener("scroll", schedule);
        window.removeEventListener("resize", schedule);
      });
    }

    const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    if (finePointer && !reducedMotion) {
      root.querySelectorAll<HTMLElement>("[data-tilt]").forEach((element) => {
        const strength = Number(element.dataset.tilt) || 6;
        const move = (event: PointerEvent) => {
          const rect = element.getBoundingClientRect();
          const x = (event.clientX - rect.left) / rect.width;
          const y = (event.clientY - rect.top) / rect.height;
          element.style.setProperty("--rx", `${((0.5 - y) * strength).toFixed(2)}deg`);
          element.style.setProperty("--ry", `${((x - 0.5) * strength).toFixed(2)}deg`);
          element.style.setProperty("--gx", `${(x * 100).toFixed(1)}%`);
          element.style.setProperty("--gy", `${(y * 100).toFixed(1)}%`);
          element.setAttribute("data-tilting", "");
        };
        const leave = () => {
          element.style.setProperty("--rx", "0deg");
          element.style.setProperty("--ry", "0deg");
          element.removeAttribute("data-tilting");
        };
        element.addEventListener("pointermove", move);
        element.addEventListener("pointerleave", leave);
        cleanups.push(() => {
          element.removeEventListener("pointermove", move);
          element.removeEventListener("pointerleave", leave);
        });
      });
    }

    return () => cleanups.forEach((cleanup) => cleanup());
  }, []);

  return null;
}
