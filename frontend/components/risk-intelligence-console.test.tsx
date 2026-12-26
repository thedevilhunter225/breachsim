import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { DepartmentRows, RiskDirectory } from "@/components/risk-intelligence-console";
import { ThemeProvider } from "@/components/theme-provider";
import type { DepartmentBehaviorReport, RiskIntelligenceData } from "@/lib/client-api";

const data: RiskIntelligenceData = {
  can_view_identities: false,
  overview: { monitored_employees: 10, high_risk_employees: 0, average_risk_score: 2, improving_employees: 0, departments_flagged: 0 },
  employee_summaries: Array.from({ length: 10 }, (_, index) => ({
    employee_id: `anon-${index}`, employee_name: `Employee A${index}`, department: "Operations",
    risk_score: index ? 0 : 20, risky_actions: index ? 0 : 1, link_clicks: index ? 0 : 1,
    qr_scans: 0, training_completed: 0, reports: 0, last_interaction_at: null,
  })),
  adaptive_recommendations: [],
  department_reports: [],
};

const department: DepartmentBehaviorReport = {
  department_id: "1", department: "Operations", employee_count: 2,
  avg_risk_score: 0, link_recipients: 2, email_recipients: 2, reportable_recipients: 0,
  click_rate: 0, report_rate: 0, opened_email_rate: 0, training_completion_count: 0,
  risky_interactions: 0, report_events: 0, behavior_trend: [], risk_trend: [], top_behavior_signals: [],
};

it("shows every employee's current score without a recommendation or default estimate", () => {
  const html = renderToStaticMarkup(<RiskDirectory token="" data={data} />);
  const text = html.replaceAll("</td>", " ").replace(/<[^>]*>/g, "");
  expect(text).toContain("Employee A9");
  expect(text).not.toContain("Messages reported");
  expect(text).not.toContain("Report suspicious");
  expect(text).toContain("Last interaction");
  expect(text).toContain("20/100");
  expect(text.match(/\b0\/100/g)).toHaveLength(9);
  expect(text).not.toContain("30/100");
  expect(text).not.toContain("Priority Employee");
  expect(text).toContain("Employee names are hidden");
  expect(html).not.toContain("@");
});

it("distinguishes an empty directory from zero scores", () => {
  const empty = renderToStaticMarkup(<RiskDirectory token="" data={{ ...data, employee_summaries: [] }} />);
  expect(empty).toContain("No active employees");
  expect(empty).not.toContain("/100");
});

it("preserves active reporting and reports from employees outside the visible page or a department", () => {
  const render = (patch: Partial<RiskIntelligenceData>) =>
    renderToStaticMarkup(<RiskDirectory token="" data={{ ...data, ...patch }} />);
  expect(render({ department_reports: [department] })).not.toContain("Messages reported");
  expect(render({ department_reports: [{ ...department, reportable_recipients: 1 }] })).toContain("Messages reported");
  const employees = Array.from({ length: 21 }, (_, i) => ({
    ...data.employee_summaries[0], employee_id: String(i), reports: i === 20 ? 1 : 0, department: null,
  }));
  expect(render({ employee_summaries: employees })).toContain("Messages reported");
});

function renderTeams(rows: DepartmentBehaviorReport[], expanded = "1") {
  return renderToStaticMarkup(
    <ThemeProvider><DepartmentRows rows={rows} expanded={expanded} toggle={() => {}} /></ThemeProvider>,
  );
}

it("hides unsupported report metrics in the department table and its detail panel", () => {
  for (const reportable_recipients of [undefined, 0]) {
    const html = renderTeams([{ ...department, reportable_recipients }]);
    expect(html).not.toMatch(/Report rate|Messages reported|· Reports/);
    expect(html).toContain("Training completions");
    expect(html).toContain("Click or scan rate");
    expect(html).toMatch(/colspan="5"/i);
  }
  const history = renderTeams([{ ...department, report_events: 2 }]);
  expect(history).toContain("Messages reported");
  expect(history).not.toContain("Report rate");
});

it("distinguishes a zero reporting rate from a department without the option", () => {
  const rows = [department, { ...department, department_id: "2", reportable_recipients: 1 }];
  const first = renderTeams(rows);
  expect(first.match(/Report rate/g)).toHaveLength(1);
  expect(first).toContain("No eligible recipients");
  expect(first).not.toContain("Messages reported");
  expect(first).toMatch(/colspan="6"/i);
  const second = renderTeams(rows, "2");
  expect(second.match(/Report rate/g)).toHaveLength(2);
  expect(second.match(/>0%<\/td>/g)).toHaveLength(3);
  expect(second).toContain("Messages reported");
  expect(second).toContain("· Reports 1");
});
