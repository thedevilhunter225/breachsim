import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { OverviewSummary } from "@/components/dashboard-console";
import type { DashboardData, RiskIntelligenceData } from "@/lib/client-api";

function overview(eligible: number) {
  const dashboard: DashboardData = {
    kpis: [{ label: "Total Campaigns", value: 1 }, { label: "Report Rate", value: 0 }],
    channel_performance: [
      { channel: "email", reports: 0, reached: 3, reportable_recipients: eligible, delivered: 0, clicks: 1 },
    ],
    risk_distribution: [{ band: "0-24", count: 4 }, { band: "50-74", count: 1 }, { band: "75-100", count: 1 }],
    vulnerable_departments: [], trend: [],
  };
  const risk: RiskIntelligenceData = {
    can_view_identities: false, employee_summaries: [], adaptive_recommendations: [],
    overview: { monitored_employees: 6, high_risk_employees: 2, average_risk_score: 25, improving_employees: 0, departments_flagged: 0 },
    department_reports: [{
      department_id: "1", department: "Operations", employee_count: 6, avg_risk_score: 25,
      link_recipients: 3, email_recipients: 3, reportable_recipients: eligible,
      click_rate: 33.3, report_rate: 0, opened_email_rate: 0, training_completion_count: 0,
      risky_interactions: 5, report_events: 0, behavior_trend: [], risk_trend: [], top_behavior_signals: [],
    }],
  };
  return renderToStaticMarkup(<OverviewSummary dashboard={dashboard} risk={risk} theme="light" />)
    .replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
}

it("uses measured risk and department actions when recipients cannot report", () => {
  const text = overview(0);
  expect(text).toContain("High or critical risk 2 Employees scoring 50 or above");
  expect(text).toContain("Department People Risky actions Risk score Operations 6 5 25.0");
  expect(text).not.toMatch(/report rate|reporting option/i);
});

it("shows a measured zero only when employees could report", () => {
  const text = overview(2);
  expect(text).toContain("Report rate 0% 0 of 2 recipients");
  expect(text).toContain("Department People Report rate Risk score Operations 6 0% 25.0");
  expect(text).not.toContain("High or critical risk");
});
