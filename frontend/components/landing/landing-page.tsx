import { EyeOff, KeyRound, ScrollText } from "lucide-react";
import type { CSSProperties } from "react";

import { ConsoleLink } from "./console-link";
import { HeroStage } from "./hero-stage";
import { LandingEffects } from "./landing-effects";
import { LandingNav } from "./landing-nav";
import {
  CapabilitiesSection,
  FinalCta,
  GuardrailsSection,
  LandingFooter,
  SecuritySection,
  WorkflowSection,
} from "./landing-sections";
import { ProductPreview } from "./product-preview";

const enter = (step: number) => ({ "--e": step }) as CSSProperties;

const TICKER = [
  "AI scenario generation",
  "Microsoft Graph delivery",
  "Gmail API delivery",
  "Business SMTP verification",
  "Unique expiring links",
  "QR code campaigns",
  "Per-person risk scoring",
  "Adaptive retests",
  "Evidence packs",
  "Pseudonymous analytics",
  "Employee opt-out portal",
  "Hash-chained audit log",
  "MFA and role-based access",
  "Field-level encryption",
];

function Hero() {
  return (
    <section id="top" data-hero className="lp-hero" aria-labelledby="hero-title">
      <HeroStage />
      <div className="lp-hero-shade" aria-hidden="true" />
      <div className="lp-hero-grain" aria-hidden="true" />

      <div className="lp-container lp-hero-inner">
        <div className="lp-hero-copy">
          <div className="lp-chip lp-enter" style={enter(0)}>
            <span className="lp-live-dot" aria-hidden="true" />
            Email and QR simulations are live
          </div>
          <h1 id="hero-title" className="lp-h1 lp-enter" style={enter(1)}>
            Find the click <span className="lp-h1-accent">before the attacker does.</span>
          </h1>
          <p className="lp-hero-lead lp-enter" style={enter(2)}>
            BreachSim runs authorized phishing simulations through your own Microsoft 365, Google Workspace or business
            mailbox, scores human risk by person and department, and turns every click into targeted training. No
            password is ever captured.
          </p>
          <div className="lp-hero-actions lp-enter" style={enter(3)}>
            <ConsoleLink className="lp-btn lp-btn-primary lp-btn-lg" signedOutLabel="Sign in to console" />
            <a href="#workflow" className="lp-btn lp-btn-ghost lp-btn-lg">
              See how it works
            </a>
          </div>
          <ul className="lp-proof lp-enter" style={enter(4)}>
            <li>
              <KeyRound size={15} aria-hidden="true" />
              No credential capture
            </li>
            <li>
              <EyeOff size={15} aria-hidden="true" />
              Pseudonymous by default
            </li>
            <li>
              <ScrollText size={15} aria-hidden="true" />
              Hash-chained audit log
            </li>
          </ul>
        </div>

        {/* The 3D scene centres the shield on this box, so CSS decides where it sits. */}
        <div className="lp-hero-focus" data-hero-focus aria-hidden="true">
          <div className="lp-focus-frame">
            <i />
            <i />
            <i />
            <i />
            <span className="lp-focus-label">BreachSim core · live simulation</span>
          </div>
          <div className="lp-legend">
            <span className="text-[#22e6c8]">
              <i />
              Reported
            </span>
            <span className="text-[#ff4b55]">
              <i />
              Clicked
            </span>
            <span className="text-[#7cc0ff]">
              <i />
              Delivered
            </span>
          </div>
        </div>
      </div>

      <a href="#platform" className="lp-scroll-cue">
        Scroll
        <span aria-hidden="true" />
      </a>
    </section>
  );
}

function Ticker() {
  const items = TICKER.map((item) => <li key={item}>{item}</li>);
  return (
    <section className="lp-marquee" aria-label="Capabilities at a glance">
      <div className="lp-marquee-track">
        <ul>{items}</ul>
        <ul aria-hidden="true">{items}</ul>
      </div>
    </section>
  );
}

function PlatformSection() {
  return (
    <section id="platform" className="lp-section lp-section-preview" aria-labelledby="platform-title">
      <div className="lp-container">
        <div className="mx-auto max-w-3xl text-center" data-reveal>
          <div className="lp-eyebrow justify-center">Command Center</div>
          <h2 id="platform-title" className="lp-h2 mt-5">
            One console for your <span className="lp-gradient-text">whole human attack surface.</span>
          </h2>
          <p className="lp-lead mx-auto mt-5">
            See who reports, who clicks and how fast, by person and by department, and know exactly where the next
            simulation should land.
          </p>
        </div>
        <ProductPreview />
      </div>
    </section>
  );
}

export function LandingPage() {
  return (
    <div className="lp">
      <a href="#main" className="lp-skip">
        Skip to content
      </a>
      <LandingNav />
      <main id="main">
        <Hero />
        <Ticker />
        <PlatformSection />
        <WorkflowSection />
        <CapabilitiesSection />
        <GuardrailsSection />
        <SecuritySection />
        <FinalCta />
      </main>
      <LandingFooter />
      <LandingEffects />
    </div>
  );
}
