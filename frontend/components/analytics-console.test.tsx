import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { AnalyticsSummary, ChannelTable } from "@/components/analytics-console";
import type { DashboardData } from "@/lib/client-api";

const dashboard: DashboardData = {
  kpis: [{ label: "Click Rate", value: 33.3 }, { label: "Report Rate", value: 0 }],
  delivery_overview: {
    submitted_attempts: 5, provider_accepted: 4, delivery_confirmed: 0, bounced: 0,
    failed: 1, unknown: 0, submission_success_rate: 80,
  },
  channel_performance: [
    { channel: "email", accepted: 2, delivered: 0, reached: 2, reportable_recipients: 2, clicks: 0, reports: 0 },
    { channel: "qr", accepted: 0, delivered: 0, reached: 1, reportable_recipients: 1, clicks: 1, reports: 0 },
    { channel: "vishing", delivered: 0, reached: 4, clicks: 0, reports: 0 },
  ],
  trend: [{ date: "2026-10-23T00:00:00Z", value: 0 }],
  risk_distribution: [{ band: "0-24", count: 6 }, { band: "75-100", count: 0 }],
  vulnerable_departments: [{ department: "Testing", avg_risk_score: 0, click_rate: 0, report_rate: 0, improvement_score: 0 }],
};

function summary(data: DashboardData) {
  return renderToStaticMarkup(<AnalyticsSummary dashboard={data} theme="light" />).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
}

function channelTable(rows: DashboardData["channel_performance"]) {
  return renderToStaticMarkup(<ChannelTable rows={rows} />).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
}

it("separates submission counts from recorded delivery and recipient rates", () => {
  const text = summary(dashboard);
  expect(text).toContain("Accepted by provider 4 5 total submissions");
  expect(text).toContain("Recorded deliveries 0");
  expect(text).not.toContain("delivery receipt");
  expect(text).toContain("Click or scan rate 33.3% 1 of 3 recipients");
  expect(text).toContain("Report rate 0% 0 of 3 recipients");
});

it("shows the risk count without report controls for an empty workspace", () => {
  const text = summary({ ...dashboard, channel_performance: [], risk_distribution: [] });
  expect(text).toContain("Click or scan rate —");
  expect(text).toContain("High or critical risk 0 Employees scoring 50 or above");
  expect(text).not.toContain("Report rate");
  expect(channelTable([])).not.toMatch(/reported|report rates/i);
});

it("counts only employees in the two highest bands when reporting is unavailable", () => {
  const limited = dashboard.channel_performance.map((row) => ({ ...row, reportable_recipients: 0 }));
  const text = summary({ ...dashboard, channel_performance: limited, risk_distribution: [
    { band: "0-24", count: 9 }, { band: "25-49", count: 1 }, { band: "50-74", count: 3 }, { band: "75-100", count: 2 },
  ] });
  expect(text).toContain("Click or scan rate 33.3% 1 of 3 recipients");
  expect(text).toContain("High or critical risk 5 Employees scoring 50 or above");
  expect(text).not.toMatch(/report rate|reporting option/i);
  expect(channelTable(limited)).not.toMatch(/reported|report rates/i);
});

it("keeps measured zero and positive report rates for eligible channels only", () => {
  const limited = dashboard.channel_performance.map((row) => ({ ...row, reportable_recipients: 0 }));
  const sms = { channel: "sms", delivered: 1, reached: 1, clicks: 0, reports: 0, reportable_recipients: 1 };
  const mixed = [...limited, sms];
  expect(summary({ ...dashboard, channel_performance: mixed })).toContain("Report rate 0% 0 of 1 recipient");
  const table = channelTable(mixed);
  expect(table).toContain("Email Accepted 2 Delivered 0 Reached 2 Clicked or scanned 0 Reported —");
  expect(table).toContain("SMS Accepted — Delivered 1 Reached 1 Clicked or scanned 0 Reported 0");
  expect(summary({ ...dashboard, channel_performance: [...limited, { ...sms, reports: 1 }],
    kpis: [{ label: "Report Rate", value: 100 }] })).toContain("Report rate 100% 1 of 1 recipient");
});

it("preserves historical reports without inferring eligibility from reach", () => {
  const legacy = { ...dashboard.channel_performance[0], reportable_recipients: undefined };
  expect(summary({ ...dashboard, channel_performance: [legacy] })).toContain("High or critical risk 0");
  expect(channelTable([legacy])).not.toContain("Reported");
  const recorded = [{ ...legacy, reports: 1 }];
  const text = summary({ ...dashboard, channel_performance: recorded });
  expect(text).toContain("Messages reported 1 Recorded in BreachSim");
  expect(text).not.toContain("Report rate");
  expect(channelTable(recorded)).toContain("Reported 1");
});

it("keeps recent interactions separate from all-time totals and avoids false department flags", () => {
  const text = summary(dashboard);
  expect(text).toContain("No interactions in the last 7 days");
  expect(text).toContain("6 active employees");
  expect(text).not.toContain("Testing");
  const active = summary({ ...dashboard, trend: [{ date: "2026-10-24T00:00:00Z", value: 2 }] });
  expect(active).toContain("2 total");
  expect(active).toContain("2026-10-24 — 2");
});

it("keeps counts paired with mobile labels and distinguishes non-link channels", () => {
  const html = renderToStaticMarkup(<ChannelTable rows={dashboard.channel_performance} />);
  const text = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
  expect(text).toContain("Email Accepted 2 Delivered 0 Reached 2 Clicked or scanned 0 Reported 0");
  expect(text).toContain("QR code Accepted 0 Delivered 0 Reached 1 Clicked or scanned 1 Reported 0");
  expect(text).toContain("Voice Accepted — Delivered 0 Reached 4 Clicked or scanned — Reported —");
  expect(text).not.toContain("confirm");
  expect(html).toContain('aria-pressed="true"');
  expect(text).toContain("Behavior");
});
