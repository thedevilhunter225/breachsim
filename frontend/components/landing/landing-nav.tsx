"use client";

import { Menu, X } from "lucide-react";
import { useEffect, useState } from "react";

import { BrandShield } from "@/components/brand-logo";

import { ConsoleLink } from "./console-link";

const LINKS = [
  { href: "#platform", label: "Platform" },
  { href: "#workflow", label: "How it works" },
  { href: "#guardrails", label: "Guardrails" },
  { href: "#security", label: "Security" },
];

export function LandingNav() {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const update = () => setScrolled(window.scrollY > 12);
    update();
    window.addEventListener("scroll", update, { passive: true });
    return () => window.removeEventListener("scroll", update);
  }, []);

  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    const collapse = () => {
      if (window.innerWidth >= 1024) setOpen(false);
    };
    window.addEventListener("keydown", close);
    window.addEventListener("resize", collapse);
    return () => {
      window.removeEventListener("keydown", close);
      window.removeEventListener("resize", collapse);
    };
  }, [open]);

  return (
    <header className="lp-nav" data-solid={scrolled || open ? "" : undefined}>
      <div className="lp-container flex h-16 items-center justify-between gap-6">
        <a href="#top" className="lp-wordmark" aria-label="BreachSim, back to top">
          <BrandShield className="h-7 w-7" />
          <span className="display-font">
            Breach<span className="lp-wordmark-accent">Sim</span>
          </span>
        </a>

        <nav aria-label="Primary" className="hidden lg:block">
          <ul className="flex items-center gap-1">
            {LINKS.map((link) => (
              <li key={link.href}>
                <a href={link.href} className="lp-nav-link">
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="flex items-center gap-2">
          <ConsoleLink className="lp-btn lp-btn-primary lp-btn-sm lp-nav-cta" />
          <button
            type="button"
            className="lp-icon-btn lp-nav-toggle"
            aria-expanded={open}
            aria-controls="lp-mobile-menu"
            onClick={() => setOpen((value) => !value)}
          >
            {open ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
            <span className="sr-only">{open ? "Close menu" : "Open menu"}</span>
          </button>
        </div>
      </div>

      <div id="lp-mobile-menu" hidden={!open} className="lp-mobile-menu">
        <nav aria-label="Mobile" className="lp-container pb-5 pt-1">
          <ul className="grid gap-1">
            {LINKS.map((link) => (
              <li key={link.href}>
                <a href={link.href} className="lp-mobile-link" onClick={() => setOpen(false)}>
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
          <ConsoleLink className="lp-btn lp-btn-primary mt-4 w-full justify-center" signedOutLabel="Sign in to console" />
        </nav>
      </div>
    </header>
  );
}
