import {
  Fingerprint,
  FileText,
  LayoutDashboard,
  Radar,
  Send,
  SlidersHorizontal,
  Sparkles,
  Target,
  Users,
} from "lucide-react";

import { BrandShield } from "@/components/brand-logo";

/*
 * An illustrative Command Center built in HTML, so it stays sharp at any size and can
 * be staged in 3D. Every figure is sample data; the page labels it as such.
 */

const NAV = [
  { icon: LayoutDashboard, label: "Command Center", active: true },
  { icon: Send, label: "Campaigns" },
  { icon: Sparkles, label: "Scenario Studio" },
  { icon: Users, label: "Directory" },
  { icon: Radar, label: "Risk Intelligence" },
  { icon: FileText, label: "Reports" },
  { icon: SlidersHorizontal, label: "Governance" },
];

const KPIS = [
  { label: "Report rate", value: "38.2", unit: "%", delta: "+6.1 pts" },
  { label: "Click rate", value: "7.4", unit: "%", delta: "−2.3 pts" },
  { label: "Median time to report", value: "3m 12s", unit: "", delta: "−48s" },
  { label: "Human risk index", value: "41", unit: "/100", delta: "−9" },
];

const DEPARTMENTS = [
  { name: "Finance", score: 62, tone: "red" },
  { name: "Sales", score: 48, tone: "amber" },
  { name: "Operations", score: 37, tone: "amber" },
  { name: "People", score: 29, tone: "blue" },
  { name: "Engineering", score: 18, tone: "teal" },
] as const;

const EVENTS = [
  { id: "EMP-4F2A", department: "Finance", text: "Reported “Invoice overdue”", meta: "41s", tone: "teal" },
  { id: "EMP-91C0", department: "Sales", text: "Scanned QR “Parcel held at depot”", meta: "Training", tone: "red" },
  { id: "EMP-7D3E", department: "People", text: "Reported “Benefits enrolment”", meta: "2m 05s", tone: "teal" },
  { id: "EMP-2B88", department: "Operations", text: "Delivered “MFA re-enrolment”", meta: "Sent", tone: "blue" },
] as const;

// Twelve weeks of a falling human-risk index.
const SERIES = [68, 66, 67, 61, 58, 59, 54, 51, 49, 46, 44, 41];
const CHART = { width: 480, height: 150, min: 30, max: 75, pad: 8 };

function chartPoints() {
  const step = (CHART.width - CHART.pad * 2) / (SERIES.length - 1);
  return SERIES.map((value, index) => {
    const x = CHART.pad + index * step;
    const y = CHART.pad + ((CHART.max - value) / (CHART.max - CHART.min)) * (CHART.height - CHART.pad * 2);
    return [Number(x.toFixed(1)), Number(y.toFixed(1))] as const;
  });
}

function smoothPath(points: ReadonlyArray<readonly [number, number]>) {
  return points.reduce((path, [x, y], index) => {
    if (index === 0) return `M${x} ${y}`;
    const [px, py] = points[index - 1];
    const mid = (px + x) / 2;
    return `${path} C${mid} ${py} ${mid} ${y} ${x} ${y}`;
  }, "");
}

const POINTS = chartPoints();
const LINE = smoothPath(POINTS);
const AREA = `${LINE} L${POINTS[POINTS.length - 1][0]} ${CHART.height} L${POINTS[0][0]} ${CHART.height} Z`;
const LAST = POINTS[POINTS.length - 1];

export function ProductPreview() {
  return (
    <div className="lp-preview-stage" data-progress>
      <p className="sr-only">
        Illustration of the BreachSim Command Center: report and click rates, median time to report, a falling human-risk
        index, risk by department and a stream of pseudonymous simulation events. All figures are sample data.
      </p>

      <div className="lp-preview" aria-hidden="true">
        <div className="lp-screen">
          <div className="lp-screen-bar">
            <div className="flex items-center gap-1.5">
              <span className="lp-screen-dot" />
              <span className="lp-screen-dot" />
              <span className="lp-screen-dot" />
            </div>
            <div className="lp-screen-url">breachsim.tech/dashboard</div>
            <div className="lp-screen-badge">Sample data</div>
          </div>

          <div className="lp-screen-body">
            <aside className="lp-screen-nav">
              <div className="mb-5 flex items-center gap-2 px-2">
                <BrandShield className="h-5 w-5" />
                <span className="display-font text-[0.82rem] font-bold text-white">BreachSim</span>
              </div>
              <ul className="grid gap-0.5">
                {NAV.map(({ icon: Icon, label, active }) => (
                  <li key={label} className="lp-screen-nav-item" data-active={active ? "" : undefined}>
                    <Icon size={14} strokeWidth={2} />
                    {label}
                  </li>
                ))}
              </ul>
            </aside>

            <div className="lp-screen-main">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                  <div className="lp-mono-label">Command Center</div>
                  <div className="display-font mt-1 text-[1.15rem] font-semibold text-white sm:text-[1.3rem]">
                    Q4 finance readiness
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="lp-pill">Email + QR</span>
                  <span className="lp-pill lp-pill-live">
                    <span className="lp-live-dot" />
                    Running
                  </span>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-2 gap-2.5 xl:grid-cols-4">
                {KPIS.map((kpi) => (
                  <div key={kpi.label} className="lp-kpi">
                    <div className="lp-kpi-label">{kpi.label}</div>
                    <div className="lp-kpi-value">
                      {kpi.value}
                      {kpi.unit ? <span className="lp-kpi-unit">{kpi.unit}</span> : null}
                    </div>
                    <div className="lp-kpi-delta">{kpi.delta}</div>
                  </div>
                ))}
              </div>

              <div className="mt-2.5 grid gap-2.5 lg:grid-cols-[1.5fr_1fr]">
                <div className="lp-panel">
                  <div className="flex items-center justify-between">
                    <span className="lp-panel-title">Human risk index · 12 weeks</span>
                    <span className="lp-panel-chip">−27 pts</span>
                  </div>
                  <svg viewBox={`0 0 ${CHART.width} ${CHART.height}`} className="mt-3 h-auto w-full" preserveAspectRatio="none">
                    <defs>
                      <linearGradient id="lp-area" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0" stopColor="#2b8bff" stopOpacity="0.45" />
                        <stop offset="1" stopColor="#2b8bff" stopOpacity="0" />
                      </linearGradient>
                      <linearGradient id="lp-line" x1="0" y1="0" x2="1" y2="0">
                        <stop offset="0" stopColor="#ff6b70" />
                        <stop offset="0.45" stopColor="#7cc0ff" />
                        <stop offset="1" stopColor="#3dd9c4" />
                      </linearGradient>
                    </defs>
                    {[0.25, 0.5, 0.75].map((ratio) => (
                      <line
                        key={ratio}
                        x1="0"
                        x2={CHART.width}
                        y1={CHART.height * ratio}
                        y2={CHART.height * ratio}
                        stroke="rgba(140,180,255,0.1)"
                        strokeDasharray="3 5"
                      />
                    ))}
                    <path d={AREA} fill="url(#lp-area)" />
                    <path
                      d={LINE}
                      pathLength={1}
                      fill="none"
                      stroke="url(#lp-line)"
                      strokeWidth="2.5"
                      strokeLinecap="round"
                      className="lp-chart-line"
                    />
                    <circle cx={LAST[0]} cy={LAST[1]} r="9" fill="#3dd9c4" opacity="0.18" />
                    <circle cx={LAST[0]} cy={LAST[1]} r="4" fill="#3dd9c4" />
                  </svg>
                </div>

                <div className="lp-panel">
                  <div className="flex items-center justify-between">
                    <span className="lp-panel-title">Risk by department</span>
                    <span className="lp-mono-label">/100</span>
                  </div>
                  <ul className="mt-3 grid gap-2.5">
                    {DEPARTMENTS.map((department) => (
                      <li key={department.name} className="grid grid-cols-[5.5rem_1fr_1.75rem] items-center gap-2.5">
                        <span className="truncate text-[0.72rem] text-[color:var(--lp-text)]">{department.name}</span>
                        <span className="lp-bar-track">
                          <span className="lp-bar" data-tone={department.tone} style={{ width: `${department.score}%` }} />
                        </span>
                        <span className="lp-mono-value text-right">{department.score}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>

              <div className="mt-2.5 grid gap-2.5 lg:grid-cols-[1.5fr_1fr]">
                <div className="lp-panel">
                  <span className="lp-panel-title">Latest interactions</span>
                  <ul className="mt-2.5 grid gap-1.5">
                    {EVENTS.map((event) => (
                      <li key={event.id} className="lp-event" data-tone={event.tone}>
                        <span className="lp-event-dot" />
                        <span className="lp-mono-value hidden w-[4.6rem] shrink-0 sm:inline">{event.id}</span>
                        <span className="min-w-0 flex-1 truncate">{event.text}</span>
                        <span className="lp-event-meta">{event.meta}</span>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="lp-panel lp-panel-accent">
                  <span className="lp-panel-title">Adaptive retest</span>
                  <div className="mt-2.5 text-[0.82rem] font-semibold text-white">Finance · 14 employees</div>
                  <p className="mt-1 text-[0.72rem] leading-5 text-[color:var(--lp-text-dim)]">
                    Harder invoice-fraud variant, recommended in 21 days, with just-in-time training first.
                  </p>
                  <div className="mt-3 inline-flex items-center gap-1.5 rounded-md bg-[#2b8bff] px-2.5 py-1.5 text-[0.7rem] font-semibold text-white">
                    Review scenario
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="lp-callout lp-callout-a">
          <span className="lp-callout-icon">
            <Fingerprint size={15} />
          </span>
          <div>
            <div className="lp-callout-title">Pseudonymous by default</div>
            <div className="lp-callout-text">EMP-4F2A, never a name in analytics</div>
          </div>
        </div>
        <div className="lp-callout lp-callout-b">
          <span className="lp-callout-icon">
            <Target size={15} />
          </span>
          <div>
            <div className="lp-callout-title">Adaptive retests</div>
            <div className="lp-callout-text">Harder variants where risk stays high</div>
          </div>
        </div>
        <div className="lp-callout lp-callout-c">
          <span className="lp-callout-icon">
            <FileText size={15} />
          </span>
          <div>
            <div className="lp-callout-title">Evidence packs</div>
            <div className="lp-callout-text">HTML for print or PDF · CSV for analysis</div>
          </div>
        </div>
      </div>
    </div>
  );
}
