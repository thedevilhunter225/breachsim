import clsx from "clsx";
import {
  CircleCheck,
  EyeOff,
  FileSpreadsheet,
  FileText,
  Flag,
  KeyRound,
  MailCheck,
  QrCode,
  Radar,
  ScrollText,
  Send,
  Server,
  SlidersHorizontal,
  Sparkles,
  UserCheck,
} from "lucide-react";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { BrandShield } from "@/components/brand-logo";

import { ConsoleLink } from "./console-link";

const cssVars = (values: Record<string, string | number>) => values as CSSProperties;

function SectionIntro({
  id,
  eyebrow,
  title,
  accent,
  lead,
  centered = false,
}: {
  id: string;
  eyebrow: string;
  title: string;
  accent?: string;
  lead?: ReactNode;
  centered?: boolean;
}) {
  return (
    <div className={clsx("max-w-3xl", centered && "mx-auto text-center")} data-reveal>
      <div className={clsx("lp-eyebrow", centered && "justify-center")}>{eyebrow}</div>
      <h2 id={id} className="lp-h2 mt-5">
        {title} {accent ? <span className="lp-gradient-text">{accent}</span> : null}
      </h2>
      {lead ? <p className={clsx("lp-lead mt-5", centered && "mx-auto")}>{lead}</p> : null}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Workflow                                                                   */
/* -------------------------------------------------------------------------- */

const STEPS = [
  {
    icon: SlidersHorizontal,
    title: "Set the guardrails",
    body: "Choose which channels, themes, difficulty levels, working hours and frequency caps are allowed. New capabilities ship disabled, so an upgrade never widens your scope.",
    tags: ["Channels", "Themes", "Working hours", "Frequency caps"],
  },
  {
    icon: Sparkles,
    title: "Generate the scenario",
    body: "Scenario Studio drafts a realistic lure from placeholder-only context. Employee records never leave your backend, and every draft passes schema and safety validation.",
    tags: ["AI drafting", "Safety validation"],
  },
  {
    icon: Send,
    title: "Approve and launch",
    body: "An administrator reviews the exercise and its audience before launch. Email and QR exercises use your organization’s mailbox. SMS requires separate authorization and a connected provider.",
    tags: ["Administrator approval", "Authorized channels"],
  },
  {
    icon: Radar,
    title: "Measure and adapt",
    body: "Review employee responses separately from delivery updates. Use department trends and follow-up lessons to decide what to practice in the next exercise.",
    tags: ["Risk trends", "Follow-up training"],
  },
];

export function WorkflowSection() {
  return (
    <section id="workflow" className="lp-section lp-section-grid" aria-labelledby="workflow-title">
      <div className="lp-container">
        <SectionIntro
          id="workflow-title"
          eyebrow="How it works"
          title="From planning to"
          accent="follow-up training."
          lead="Your organization sets the scope for each exercise and reviews the results."
        />

        <div className="lp-steps mt-16" data-progress>
          <div className="lp-beam" aria-hidden="true">
            <span className="lp-beam-fill" />
          </div>
          <ol className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            {STEPS.map(({ icon: Icon, title, body, tags }, index) => (
              <li
                key={title}
                className="lp-card lp-step"
                data-reveal
                data-tilt="5"
                style={cssVars({ "--d": `${index * 90}ms`, "--k": (index / (STEPS.length - 1)).toFixed(3) })}
              >
                <span className="lp-step-node" aria-hidden="true" />
                <div className="flex items-center justify-between">
                  <span className="lp-icon-tile">
                    <Icon size={20} strokeWidth={1.9} aria-hidden="true" />
                  </span>
                  <span className="lp-step-index" aria-hidden="true">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                </div>
                <h3 className="lp-h3 mt-7">{title}</h3>
                <p className="lp-body mt-3">{body}</p>
                <ul className="mt-6 flex flex-wrap gap-1.5" aria-label="Covers">
                  {tags.map((tag) => (
                    <li key={tag} className="lp-tag">
                      {tag}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Capabilities                                                               */
/* -------------------------------------------------------------------------- */

/** A decorative, deterministic QR-style pattern. It encodes nothing. */
function qrPattern(size = 25) {
  let seed = 7;
  const random = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
  const finder = (x: number, y: number) => {
    const corners = [
      [0, 0],
      [size - 7, 0],
      [0, size - 7],
    ];
    for (const [cx, cy] of corners) {
      const dx = x - cx;
      const dy = y - cy;
      if (dx >= 0 && dx < 7 && dy >= 0 && dy < 7) {
        const ring = Math.max(Math.abs(dx - 3), Math.abs(dy - 3));
        return ring === 3 || ring <= 1 ? 1 : 0;
      }
      if (dx >= -1 && dx <= 7 && dy >= -1 && dy <= 7) return 0;
    }
    return -1;
  };
  let path = "";
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const fixed = finder(x, y);
      const on = fixed === -1 ? random() > 0.52 : fixed === 1;
      if (on) path += `M${x} ${y}h1v1h-1z`;
    }
  }
  return path;
}

const QR_PATH = qrPattern();

const CHANNEL_TOGGLES = [
  { label: "Email", state: "Live", on: true },
  { label: "QR code", state: "Live", on: true },
  { label: "SMS", state: "With provider", on: true },
  { label: "Voice", state: "In development", on: false },
  { label: "Synthetic media", state: "In development", on: false },
];

const RISK_BARS = [72, 68, 69, 63, 58, 60, 53, 49, 45, 41];

export function CapabilitiesSection() {
  return (
    <section id="capabilities" className="lp-section lp-section-grid" aria-labelledby="capabilities-title">
      <div className="lp-container">
        <SectionIntro
          id="capabilities-title"
          eyebrow="Capabilities"
          title="Security awareness across"
          accent="email, QR codes and SMS."
          lead="Review AI-assisted scenarios, compare how employees respond and use the results to plan training."
        />

        <div className="mt-16 grid gap-4 lg:grid-cols-6">
          {/* Scenario Studio */}
          <article className="lp-card lp-bento lg:col-span-4" data-reveal data-tilt="3">
            <div className="grid gap-8 md:grid-cols-[0.9fr_1.1fr] md:items-center">
              <div>
                <span className="lp-icon-tile">
                  <Sparkles size={20} strokeWidth={1.9} aria-hidden="true" />
                </span>
                <h3 className="lp-h3 mt-6">Scenario Studio</h3>
                <p className="lp-body mt-3">
                  AI drafts lures from placeholders like {"{{first_name}}"} and {"{{department}}"}. Real values are filled in
                  locally, only after the draft passes validation, and an administrator approves every one.
                </p>
                <p className="lp-fine mt-4">If the model is unavailable, a deterministic generator steps in and says so.</p>
              </div>

              <div className="lp-lure" aria-label="Example lure with its warning signs highlighted" role="img">
                <div className="lp-lure-row">
                  <span className="lp-lure-key">From</span>
                  <span className="truncate">IT Service Desk &lt;it-desk@helpdesk-yourco.example&gt;</span>
                  <span className="lp-flag lp-flag-1">
                    <Flag size={11} aria-hidden="true" />
                    Look-alike domain
                  </span>
                </div>
                <div className="lp-lure-row">
                  <span className="lp-lure-key">Subject</span>
                  <span className="truncate font-semibold text-white">Re-enrol your MFA by 17:00 today</span>
                  <span className="lp-flag lp-flag-2">
                    <Flag size={11} aria-hidden="true" />
                    False urgency
                  </span>
                </div>
                <div className="lp-lure-body">
                  <p>Hi {"{{first_name}}"},</p>
                  <p className="mt-2">
                    Your authenticator for {"{{company_name}}"} expires today. Re-enrol now to keep access to email and
                    payroll.
                  </p>
                  <div className="mt-4 flex flex-wrap items-center gap-3">
                    <span className="lp-lure-button">Re-enrol now</span>
                    <span className="lp-flag lp-flag-3">
                      <Flag size={11} aria-hidden="true" />
                      Unfamiliar link
                    </span>
                  </div>
                </div>
                <div className="lp-lure-foot">
                  <span>
                    <CircleCheck size={12} aria-hidden="true" /> Placeholders only
                  </span>
                  <span>
                    <CircleCheck size={12} aria-hidden="true" /> Safety validated
                  </span>
                  <span className="lp-lure-pending">Awaiting approval</span>
                </div>
              </div>
            </div>
          </article>

          {/* Delivery */}
          <article className="lp-card lp-bento lg:col-span-2" data-reveal data-tilt="4" style={cssVars({ "--d": "80ms" })}>
            <div className="flex items-start justify-between gap-4">
              <span className="lp-icon-tile">
                <QrCode size={20} strokeWidth={1.9} aria-hidden="true" />
              </span>
              <span className="lp-qr-wrap" aria-hidden="true">
                <svg viewBox="-1 -1 27 27" className="lp-qr">
                  <path d={QR_PATH} />
                </svg>
              </span>
            </div>
            <h3 className="lp-h3 mt-6">Three exercise formats</h3>
            <p className="lp-body mt-3">
              Your organization’s mailbox supports email and QR exercises. SMS exercises require separate
              authorization and a connected SMS provider.
            </p>
            <ul className="mt-5 flex flex-wrap gap-1.5">
              {["Microsoft Graph", "Gmail API", "Business SMTP", "SMS provider"].map((provider) => (
                <li key={provider} className="lp-tag">
                  {provider}
                </li>
              ))}
            </ul>
          </article>

          {/* Risk */}
          <article className="lp-card lp-bento lg:col-span-2" data-reveal data-tilt="4">
            <span className="lp-icon-tile">
              <Radar size={20} strokeWidth={1.9} aria-hidden="true" />
            </span>
            <h3 className="lp-h3 mt-6">Risk intelligence</h3>
            <p className="lp-body mt-3">
              Scores start at zero and reflect recorded actions. Compare patterns across departments and review
              recommendations for follow-up training.
            </p>
            <div className="lp-risk mt-6" aria-hidden="true">
              <div className="flex items-baseline justify-between">
                <span className="lp-mono-label">Risk index · 10 weeks</span>
                <span className="lp-risk-value">
                  72 <span className="text-[color:var(--lp-text-dim)]">→</span> 41
                </span>
              </div>
              <div className="lp-risk-bars">
                {RISK_BARS.map((value, index) => (
                  <span key={index} style={cssVars({ "--h": `${value}%`, "--i": index })} />
                ))}
              </div>
            </div>
          </article>

          {/* Governance */}
          <article className="lp-card lp-bento lg:col-span-2" data-reveal data-tilt="4" style={cssVars({ "--d": "80ms" })}>
            <span className="lp-icon-tile">
              <SlidersHorizontal size={20} strokeWidth={1.9} aria-hidden="true" />
            </span>
            <h3 className="lp-h3 mt-6">Governance controls</h3>
            <p className="lp-body mt-3">
              Channels, themes, difficulty, prohibited words, training domains, working hours and per-person frequency
              caps, set once for the whole organization.
            </p>
            <ul className="mt-5 grid gap-1.5" aria-label="Channel availability">
              {CHANNEL_TOGGLES.map((toggle) => (
                <li key={toggle.label} className="lp-toggle-row flex-wrap gap-2">
                  <span>{toggle.label}</span>
                  <span className="flex items-center gap-2">
                    <span className="lp-mono-label">{toggle.state}</span>
                    <span className="lp-switch" data-on={toggle.on ? "" : undefined} aria-hidden="true" />
                  </span>
                </li>
              ))}
            </ul>
          </article>

          {/* Evidence */}
          <article className="lp-card lp-bento lg:col-span-2" data-reveal data-tilt="4" style={cssVars({ "--d": "160ms" })}>
            <span className="lp-icon-tile">
              <FileText size={20} strokeWidth={1.9} aria-hidden="true" />
            </span>
            <h3 className="lp-h3 mt-6">Evidence packs</h3>
            <p className="lp-body mt-3">
              Download a campaign&apos;s evidence as HTML to print or save as PDF, or as CSV for your own analysis.
            </p>
            <div className="lp-docs mt-6" aria-hidden="true">
              <div className="lp-doc lp-doc-back">
                <FileSpreadsheet size={16} />
                <span>interactions.csv</span>
              </div>
              <div className="lp-doc lp-doc-front">
                <FileText size={16} />
                <span>evidence-pack.html</span>
                <span className="lp-doc-lines">
                  <i />
                  <i />
                  <i />
                </span>
              </div>
            </div>
          </article>
        </div>
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Guardrails                                                                 */
/* -------------------------------------------------------------------------- */

const GUARDRAILS = [
  {
    icon: KeyRound,
    title: "No credential capture",
    body: "Landing pages record interaction events only. No password field ever stores a value.",
  },
  {
    icon: UserCheck,
    title: "Consent-governed personas",
    body: "Impersonating a real person needs a signed consent reference and an expiry. Lapsed consent blocks every scenario that uses it.",
  },
  {
    icon: MailCheck,
    title: "Verified scope",
    body: "Live delivery reaches only provisioned employees on domains verified for your organization, and skips opt-outs and hard bounces.",
  },
  {
    icon: ScrollText,
    title: "Append-only audit",
    body: "Every approval, generation, revocation and launch is written to a hash-chained audit log.",
  },
  {
    icon: EyeOff,
    title: "Pseudonymous reporting",
    body: "Analytics use pseudonymous identifiers, and employees can opt out or request redaction themselves.",
  },
  {
    icon: Server,
    title: "Enforced on the server",
    body: "Working hours, frequency caps and suppressions are enforced by the API, never left to the browser.",
  },
];

const SEAL_TEXT = "NO CREDENTIAL CAPTURE · CONSENT GOVERNED · VERIFIED SCOPE · APPEND-ONLY AUDIT · ";

export function GuardrailsSection() {
  return (
    <section id="guardrails" className="lp-section lp-section-alt" aria-labelledby="guardrails-title">
      <div className="lp-container grid gap-16 lg:grid-cols-[0.85fr_1.15fr] lg:items-center">
        <div>
          <SectionIntro
            id="guardrails-title"
            eyebrow="Guardrails"
            title="Built so the simulation"
            accent="can never become the attack."
            lead="BreachSim simulates deception to reduce the harm it causes. The controls that keep it safe are part of the product, not a policy document."
          />
          <div className="lp-seal mt-12" data-reveal data-tilt="10" aria-hidden="true">
            <svg viewBox="0 0 320 320" className="lp-seal-svg">
              <defs>
                <path id="lp-seal-path" d="M160 160 m-128 0 a128 128 0 1 1 256 0 a128 128 0 1 1 -256 0" />
                <linearGradient id="lp-seal-ring" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0" stopColor="#7cc0ff" />
                  <stop offset="1" stopColor="#1e6fe0" stopOpacity="0.2" />
                </linearGradient>
              </defs>
              <circle cx="160" cy="160" r="150" className="lp-seal-dash" />
              <circle cx="160" cy="160" r="112" fill="none" stroke="url(#lp-seal-ring)" strokeWidth="1.2" />
              <circle cx="160" cy="160" r="96" fill="none" stroke="rgba(124,192,255,0.16)" strokeWidth="1" />
              <g className="lp-seal-text">
                <text>
                  <textPath href="#lp-seal-path" textLength="800" lengthAdjust="spacing">
                    {SEAL_TEXT}
                  </textPath>
                </text>
              </g>
            </svg>
            <div className="lp-seal-core">
              <BrandShield className="h-16 w-16" />
            </div>
          </div>
        </div>

        <ul className="grid gap-4 sm:grid-cols-2">
          {GUARDRAILS.map(({ icon: Icon, title, body }, index) => (
            <li key={title} className="lp-card lp-guard" data-reveal style={cssVars({ "--d": `${(index % 2) * 90}ms` })}>
              <span className="lp-guard-icon">
                <Icon size={18} strokeWidth={1.9} aria-hidden="true" />
              </span>
              <h3 className="mt-5 text-[1.02rem] font-semibold tracking-[-0.01em] text-white">{title}</h3>
              <p className="lp-body mt-2">{body}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Security                                                                   */
/* -------------------------------------------------------------------------- */

const POSTURE = [
  { key: "sessions", value: "Revocable server sessions in secure, HttpOnly cookies" },
  { key: "identity", value: "MFA for administrators and role-based access control" },
  { key: "requests", value: "CSRF protection and sign-in rate limiting" },
  { key: "data", value: "Field-level encryption with tenant and hostname binding" },
  { key: "evidence", value: "Hash-chained audit log and pseudonymous exports" },
  { key: "ai", value: "Placeholder-only prompts and a deterministic fallback" },
];

const FACTS = [
  { value: "0", label: "passwords captured, by design" },
  {
    value: String(CHANNEL_TOGGLES.filter((channel) => channel.on).length),
    label: "exercise formats across email, QR codes and SMS",
  },
  { value: "1", label: "administrator can approve and launch end to end" },
];

export function SecuritySection() {
  return (
    <section id="security" className="lp-section" aria-labelledby="security-title">
      <div className="lp-container grid gap-14 lg:grid-cols-[1fr_1.05fr] lg:items-center">
        <div>
          <SectionIntro
            id="security-title"
            eyebrow="Security"
            title="Defense in depth,"
            accent="down to the session cookie."
            lead="A platform that tests your people has to be the safest thing in the building. BreachSim is built that way from the API up."
          />
          <dl className="mt-12 grid grid-cols-3 gap-4" data-reveal style={cssVars({ "--d": "80ms" })}>
            {FACTS.map((fact) => (
              <div key={fact.label} className="lp-fact">
                <dt className="sr-only">{fact.label}</dt>
                <dd>
                  <span className="lp-fact-value">{fact.value}</span>
                  <span className="lp-fact-label" aria-hidden="true">
                    {fact.label}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
        </div>

        <div className="lp-console" data-reveal data-tilt="4" style={cssVars({ "--d": "120ms" })}>
          <div className="lp-console-bar">
            <span className="lp-screen-dot" />
            <span className="lp-screen-dot" />
            <span className="lp-screen-dot" />
            <span className="lp-console-title">security posture</span>
          </div>
          <ul className="lp-console-body">
            {POSTURE.map((row, index) => (
              <li key={row.key} className="lp-console-row" style={cssVars({ "--i": index })}>
                <CircleCheck size={15} className="lp-console-check" aria-hidden="true" />
                <span className="lp-console-key">{row.key}</span>
                <span className="lp-console-value">{row.value}</span>
              </li>
            ))}
            <li className="lp-console-row lp-console-prompt" style={cssVars({ "--i": POSTURE.length })}>
              <span className="lp-console-caret" aria-hidden="true">
                ❯
              </span>
              <span className="lp-console-value">all controls enforced server-side</span>
              <span className="lp-cursor" aria-hidden="true" />
            </li>
          </ul>
        </div>
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Call to action and footer                                                  */
/* -------------------------------------------------------------------------- */

export function FinalCta() {
  return (
    <section className="lp-cta" aria-labelledby="cta-title">
      <div className="lp-cta-sky" aria-hidden="true" />
      <div className="lp-cta-floor" aria-hidden="true" />
      <div className="lp-container relative z-10 flex flex-col items-center text-center">
        <div className="lp-beacon" aria-hidden="true">
          <span className="lp-beacon-ring" />
          <span className="lp-beacon-ring" style={cssVars({ "--delay": "-1.3s" })} />
          <span className="lp-beacon-ring" style={cssVars({ "--delay": "-2.6s" })} />
          <BrandShield className="relative h-16 w-16" />
        </div>
        <h2 id="cta-title" className="lp-h2 mt-10 max-w-4xl" data-reveal>
          Rehearse the breach. <span className="lp-gradient-text">Skip the recovery.</span>
        </h2>
        <p className="lp-lead mx-auto mt-6 max-w-2xl" data-reveal style={cssVars({ "--d": "80ms" })}>
          Sign in to your operator workspace to set your guardrails, approve a scenario and launch your first
          authorized campaign.
        </p>
        <div className="mt-10 flex flex-wrap items-center justify-center gap-3" data-reveal style={cssVars({ "--d": "160ms" })}>
          <ConsoleLink className="lp-btn lp-btn-primary lp-btn-lg" signedOutLabel="Sign in to console" />
          <Link href="/legal/privacy" className="lp-btn lp-btn-ghost lp-btn-lg">
            Read the privacy notice
          </Link>
        </div>
      </div>
    </section>
  );
}

const FOOTER_GROUPS = [
  {
    label: "Product",
    links: [
      { href: "#platform", label: "Platform" },
      { href: "#workflow", label: "How it works" },
      { href: "#guardrails", label: "Guardrails" },
      { href: "#security", label: "Security" },
    ],
  },
  {
    label: "Legal",
    links: [
      { href: "/legal/privacy", label: "Privacy notice" },
      { href: "/legal/terms", label: "Terms" },
      { href: "/legal/employee-notice", label: "Employee notice" },
      { href: "/legal/simulation-authorization", label: "Simulation authorization" },
    ],
  },
];

export function LandingFooter() {
  return (
    <footer className="lp-footer">
      <div className="lp-container grid gap-12 py-16 md:grid-cols-[1.6fr_1fr_1fr_1fr]">
        <div>
          <div className="lp-wordmark">
            <BrandShield className="h-7 w-7" />
            <span className="display-font">
              Breach<span className="lp-wordmark-accent">Sim</span>
            </span>
          </div>
          <p className="lp-fine mt-4 max-w-xs">
            Human risk intelligence: authorized phishing simulation, risk scoring and adaptive awareness training.
          </p>
        </div>
        {FOOTER_GROUPS.map((group) => (
          <nav key={group.label} aria-label={group.label}>
            <div className="lp-mono-label">{group.label}</div>
            <ul className="mt-4 grid gap-2.5">
              {group.links.map((link) => (
                <li key={link.href}>
                  {link.href.startsWith("#") ? (
                    <a href={link.href} className="lp-footer-link">
                      {link.label}
                    </a>
                  ) : (
                    <Link href={link.href} className="lp-footer-link">
                      {link.label}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </nav>
        ))}
        <nav aria-label="Access">
          <div className="lp-mono-label">Access</div>
          <ul className="mt-4 grid gap-2.5">
            <li>
              <ConsoleLink className="lp-footer-link" arrow={false} signedOutLabel="Operator sign in" />
            </li>
            <li>
              <Link href="/legal" className="lp-footer-link">
                Legal centre
              </Link>
            </li>
          </ul>
        </nav>
      </div>
      <div className="lp-container flex flex-col gap-2 border-t border-[color:var(--lp-line)] py-6 text-[0.75rem] text-[color:var(--lp-text-dim)] sm:flex-row sm:items-center sm:justify-between">
        <span>© {new Date().getFullYear()} BreachSim</span>
        <span>Simulations may only be run against organizations that have authorized them.</span>
      </div>
    </footer>
  );
}
