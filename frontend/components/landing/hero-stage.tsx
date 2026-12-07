"use client";

import { useEffect, useRef, useState } from "react";

import { BrandShield } from "@/components/brand-logo";

import type { BreachScene, SceneEvent } from "./breach-scene";

type Status = "loading" | "ready" | "fallback";
type FeedItem = SceneEvent & { id: number };
type Totals = { delivered: number; reported: number; clicked: number };

// The feed is a readable sample of what the scene shows, not every lure that lands.
const FEED_INTERVAL_MS = 1600;
const FEED_LENGTH = 3;

const numberFormat = new Intl.NumberFormat("en-US");
const percentFormat = new Intl.NumberFormat("en-US", { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 });

type ConnectionHint = { saveData?: boolean; effectiveType?: string };

/**
 * Data-saver connections, slow networks and low-memory devices keep the static shield,
 * so they never download three.js or spin up the GPU.
 */
function prefersStaticHero() {
  if (typeof window.WebGL2RenderingContext === "undefined") return true;
  const hints = navigator as Navigator & { connection?: ConnectionHint; deviceMemory?: number };
  if (hints.connection?.saveData) return true;
  const effectiveType = hints.connection?.effectiveType;
  if (effectiveType && effectiveType !== "4g") return true;
  if (typeof hints.deviceMemory === "number" && hints.deviceMemory < 4) return true;
  return navigator.hardwareConcurrency > 0 && navigator.hardwareConcurrency < 4;
}

/** Runs the callback once the page has loaded and the main thread is idle. */
function whenIdle(callback: () => void) {
  let idleHandle = 0;
  let timeoutHandle = 0;
  const schedule = () => {
    if (typeof window.requestIdleCallback === "function") {
      idleHandle = window.requestIdleCallback(callback, { timeout: 2000 });
    } else {
      timeoutHandle = window.setTimeout(callback, 250);
    }
  };
  if (document.readyState === "complete") schedule();
  else window.addEventListener("load", schedule, { once: true });
  return () => {
    window.removeEventListener("load", schedule);
    if (idleHandle) window.cancelIdleCallback(idleHandle);
    if (timeoutHandle) window.clearTimeout(timeoutHandle);
  };
}

function formatSeconds(seconds: number) {
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${String(seconds % 60).padStart(2, "0")}s`;
}

/**
 * The hero's 3D stage. three.js is only fetched once the page has loaded and gone idle,
 * so it never competes with the copy, fonts or styles; until then (and on devices that
 * prefer it) a static shield stands in. The scene pauses whenever the hero is off-screen
 * or the tab is hidden.
 */
export function HeroStage() {
  const hostRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [feed, setFeed] = useState<FeedItem[]>([]);
  // Illustrative starting totals for a campaign already under way.
  const [totals, setTotals] = useState<Totals>({ delivered: 2418, reported: 911, clicked: 167 });

  useEffect(() => {
    const host = hostRef.current;
    const heroElement = host?.closest<HTMLElement>("[data-hero]");
    if (!host || !heroElement) return;
    const hero: HTMLElement = heroElement;

    let cancelled = false;
    let scene: BreachScene | null = null;
    let lastFeedAt = 0;
    let nextId = 0;
    let onScreen = true;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const syncActive = () => scene?.setActive(onScreen && document.visibilityState === "visible");

    const handleEvent = (event: SceneEvent) => {
      setTotals((current) => ({
        delivered: current.delivered + 1,
        reported: current.reported + (event.kind === "reported" ? 1 : 0),
        clicked: current.clicked + (event.kind === "clicked" ? 1 : 0),
      }));
      if (event.kind === "delivered") return;
      const now = performance.now();
      if (now - lastFeedAt < FEED_INTERVAL_MS) return;
      lastFeedAt = now;
      const item = { ...event, id: nextId++ };
      setFeed((items) => [item, ...items].slice(0, FEED_LENGTH));
    };

    let cancelIdle: (() => void) | undefined;
    if (prefersStaticHero()) {
      setStatus("fallback");
    } else {
      cancelIdle = whenIdle(() => {
        import("./breach-scene")
          .then(({ createBreachScene }) => {
            if (cancelled) return;
            scene = createBreachScene({
              container: host,
              focus: hero.querySelector<HTMLElement>("[data-hero-focus]"),
              reducedMotion,
              onReady: () => {
                if (!cancelled) setStatus("ready");
              },
              onError: () => {
                if (!cancelled) setStatus("fallback");
              },
              onEvent: handleEvent,
            });
            measure();
            syncActive();
          })
          .catch(() => {
            if (!cancelled) setStatus("fallback");
          });
      });
    }

    // Scroll progress through the hero drives both the scene and the copy's exit.
    let frame = 0;
    function measure() {
      frame = 0;
      const rect = hero.getBoundingClientRect();
      const progress = Math.min(1, Math.max(0, -rect.top / Math.max(rect.height, 1)));
      hero.style.setProperty("--hero-p", progress.toFixed(4));
      scene?.setScroll(progress);
    }
    const onScroll = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    measure();

    const observer = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      syncActive();
    });
    observer.observe(hero);
    document.addEventListener("visibilitychange", syncActive);

    return () => {
      cancelled = true;
      cancelIdle?.();
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("visibilitychange", syncActive);
      observer.disconnect();
      scene?.dispose();
      scene = null;
    };
  }, []);

  const reportRate = totals.reported / Math.max(totals.delivered, 1);
  const clickRate = totals.clicked / Math.max(totals.delivered, 1);

  return (
    <>
      <div className="lp-stage" data-status={status} aria-hidden="true">
        <div className="lp-stage-placeholder">
          <div className="lp-stage-placeholder-glow" />
          <BrandShield className="lp-stage-placeholder-shield" />
        </div>
        <div ref={hostRef} className="lp-stage-canvas" />
      </div>

      {status === "ready" ? (
        <aside className="lp-feed" aria-hidden="true">
          <header className="lp-feed-head">
            <span className="lp-feed-title">Simulation preview</span>
            <span className="lp-feed-live">
              <span className="lp-live-dot" />
              Live
            </span>
          </header>
          <dl className="lp-feed-stats">
            <div>
              <dt>Delivered</dt>
              <dd>{numberFormat.format(totals.delivered)}</dd>
            </div>
            <div>
              <dt>Reported</dt>
              <dd className="lp-tone-teal">{percentFormat.format(reportRate)}</dd>
            </div>
            <div>
              <dt>Clicked</dt>
              <dd className="lp-tone-red">{percentFormat.format(clickRate)}</dd>
            </div>
          </dl>
          <ol className="lp-feed-list">
            {feed.length === 0 ? (
              <li className="lp-feed-empty">Waiting for the first lure to land…</li>
            ) : (
              feed.map((item) => (
                <li key={item.id} className="lp-feed-item" data-kind={item.kind}>
                  <span className="lp-feed-dot" />
                  <div className="min-w-0 flex-1">
                    <div className="lp-feed-meta">
                      <span>{item.employee}</span>
                      <span className="lp-feed-sep">·</span>
                      <span>{item.department}</span>
                    </div>
                    <div className="lp-feed-text">
                      {item.kind === "reported" ? "Reported" : "Opened"} “{item.lure}”
                    </div>
                  </div>
                  <span className="lp-feed-time">
                    {item.kind === "reported" ? formatSeconds(item.seconds) : "→ training"}
                  </span>
                </li>
              ))
            )}
          </ol>
          <footer className="lp-feed-foot">Illustrative data · pseudonymised IDs</footer>
        </aside>
      ) : null}
    </>
  );
}
