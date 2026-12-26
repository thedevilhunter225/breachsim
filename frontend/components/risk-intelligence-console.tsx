"use client";

import { Building2, ChevronDown, Gauge, RefreshCw, Search, ShieldAlert, TrendingDown, UsersRound } from "lucide-react";
import { Fragment, useEffect, useState } from "react";

import { TrendChart } from "@/components/charts";
import { DataState } from "@/components/data-state";
import { insightChannels, InsightsHeader, InsightsStats } from "@/components/insights-ui";
import { useSession } from "@/components/session-provider";
import { StatusBadge } from "@/components/status-badge";
import { useTheme } from "@/components/theme-provider";
import {
  getEmployeeReport, getRiskIntelligence,
  type DepartmentBehaviorReport, type EmployeeRiskReport, type EmployeeRiskSummary, type RiskIntelligenceData,
} from "@/lib/client-api";
import { latestPerDay } from "@/lib/series";

const labelMap: Record<string, string> = {
  provider_accepted: "Accepted by provider", delivered: "Delivery recorded", bounced: "Bounced",
  clicked_link: "Link clicked", scanned_qr: "QR code scanned", clicked_report: "Message reported",
  training_completed: "Training completed", submitted_form_boolean: "Form submitted",
  visited_landing_page: "Page visited", opened_email: "Email opened", replied_sms: "SMS reply",
  repeated_failures: "Repeated risky actions", completion_trend: "Training credits",
  recent_improvement: "Recent protective actions",
};

function eventLabel(key: string) {
  return labelMap[key] ?? key.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
}

function when(timestamp?: string | null) {
  return timestamp ? new Date(timestamp).toLocaleString(undefined, {
    day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit",
  }) : "None yet";
}

function Rate({ value, denominator }: { value: number; denominator: number }) {
  return denominator > 0 ? <>{value}%</> : <span aria-label="No eligible recipients" className="text-muted">—</span>;
}

function hasReportRate(row: DepartmentBehaviorReport) {
  return (row.reportable_recipients ?? 0) > 0;
}

function Score({ value }: { value: number }) {
  const band = value >= 75 ? "Critical" : value >= 50 ? "High" : value >= 25 ? "Moderate" : "Low";
  const color = { Low: "bg-signal", Moderate: "bg-brand-500", High: "bg-caution", Critical: "bg-breach" }[band];
  return (
    <div className="inline-flex items-center gap-3 text-ink">
      <div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-surface-sunken sm:block" aria-hidden>
        <div className={`h-full rounded-full ${color}`} style={{ width: `${value}%` }} />
      </div>
      <span className="numeric whitespace-nowrap font-semibold">{Number(value.toFixed(1))}<span className="font-normal text-muted">/100</span></span>
      <span className="sr-only">{band} risk</span>
    </div>
  );
}

export function RiskIntelligenceConsole() {
  const { session } = useSession();
  if (!session) return <DataState label="Risk insights" />;
  return <RiskWorkspace key={`${session.user.organization_id}-${session.user.id}`} token={session.access_token} />;
}

function RiskWorkspace({ token }: { token: string }) {
  const [data, setData] = useState<RiskIntelligenceData | null>(null);
  const [reload, setReload] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => setReload((n) => n + 1);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    void getRiskIntelligence(token)
      .then((result) => { if (current) setData(result); })
      .catch(() => { if (current) setError("We couldn’t load the latest risk scores. Please try again."); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [token, reload]);

  if (!data) return <DataState label="Risk insights" error={error} onRetry={refresh} />;
  const { overview } = data;

  return (
    <div className="min-w-0 space-y-5">
      <InsightsHeader title="Risk insights" description="Review employee scores, the actions behind them and department trends."
        actions={
          <button type="button" className="btn-secondary btn-sm" onClick={refresh} disabled={loading}>
            <RefreshCw size={14} aria-hidden className={loading ? "animate-spin" : ""} />
            {loading ? "Refreshing…" : "Refresh"}
          </button>
        }
      />
      {error && <p role="alert" className="workspace-error">{error} Showing the previous results.</p>}
      <InsightsStats items={[
        { label: "Employees", value: overview.monitored_employees, icon: UsersRound, detail: "Active in this workspace" },
        { label: "Average risk", value: overview.monitored_employees ? `${overview.average_risk_score}/100` : "—",
          icon: Gauge, detail: "Across active employees" },
        { label: "High or critical", value: overview.high_risk_employees, icon: ShieldAlert, detail: "Scores of 50 or above" },
        { label: "Improving", value: overview.improving_employees, icon: TrendingDown, detail: "Below their first recorded score" },
      ]} />
      <RiskDirectory data={data} token={token} />
    </div>
  );
}

export function RiskDirectory({ data, token }: { data: RiskIntelligenceData; token: string }) {
  const [teams, setTeams] = useState(false);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState("");
  const [limit, setLimit] = useState(20);
  // Use the full workspace so a search or page change never moves columns.
  const showDepartmentRates = data.department_reports.some(hasReportRate);
  const showEmployeeReports = showDepartmentRates || data.department_reports.some((row) => row.report_events > 0)
    || data.employee_summaries.some((row) => row.reports > 0);
  const lastInteraction = showEmployeeReports ? "hidden xl:table-cell" : "hidden md:table-cell";
  const search = query.trim().toLowerCase();
  const employees = data.employee_summaries.filter((row) =>
    [row.employee_name, row.department].some((field) => field?.toLowerCase().includes(search)));
  const departments = data.department_reports.filter((row) => row.department.toLowerCase().includes(search));
  const matches = teams ? departments : employees;
  const switchView = (showTeams: boolean) => {
    setTeams(showTeams);
    setQuery("");
    setExpanded("");
    setLimit(20);
  };
  const toggle = (id: string) => setExpanded((current) => current === id ? "" : id);

  return (
    <section className="card overflow-hidden" aria-label="Risk by employee or department">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
        <div className="inline-flex rounded-lg border border-line bg-surface-muted p-1" role="group" aria-label="Risk view">
          {[{ name: "Employees", icon: UsersRound, active: !teams }, { name: "Departments", icon: Building2, active: teams }].map(({ name, icon: Icon, active }) => (
            <button key={name} type="button" aria-pressed={active} onClick={() => switchView(name === "Departments")}
              className="inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-[13px] font-medium text-muted hover:text-ink aria-pressed:bg-surface aria-pressed:text-ink aria-pressed:shadow-xs">
              <Icon size={15} aria-hidden className={active ? "text-brand-500" : ""} />{name}
            </button>
          ))}
        </div>
        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" size={15} aria-hidden />
          <input className="field !pl-9" type="search" value={query} aria-label={teams ? "Search departments" : "Search employees"}
            placeholder={teams ? "Search departments" : "Search by name or department"}
            onChange={(event) => { setQuery(event.target.value); setExpanded(""); setLimit(20); }} />
        </div>
      </div>
      {teams ? (
        <p className="px-5 pb-4 text-[13px] text-muted">
          {data.overview.departments_flagged} of {data.department_reports.length} departments have an average score of 50 or above.
        </p>
      ) : !data.can_view_identities && data.employee_summaries.length > 0 ? (
        <p className="px-5 pb-4 text-[13px] text-muted">Employee names are hidden in this view.</p>
      ) : null}
      {matches.length === 0 ? (
        <div role="status" className="border-t border-line px-5 py-12 text-center text-sm text-muted">
          {search ? <>No results for “{query}”. <button type="button" className="workspace-text-link" onClick={() => setQuery("")}>Clear search</button></>
            : teams ? "No departments in this workspace." : "No active employees in this workspace."}
        </div>
      ) : teams ? (
        <DepartmentRows rows={departments.slice(0, limit)} expanded={expanded} toggle={toggle} showReportRate={showDepartmentRates} />
      ) : (
        <div className="table-scroll">
          <table className="data-table" aria-label="Employee risk scores">
            <thead><tr>
              <th scope="col">Employee</th><th scope="col">Risk indicator</th>
              <th className="hidden md:table-cell" scope="col">Risky actions</th>
              {showEmployeeReports && <th className="hidden md:table-cell" scope="col">Messages reported</th>}
              <th className={lastInteraction} scope="col">Last interaction</th>
              <th className="!w-9 !px-2" scope="col"><span className="sr-only">Details</span></th>
            </tr></thead>
            <tbody>
              {employees.slice(0, limit).map((row) => {
                const id = row.employee_id;
                const open = expanded === id;
                const guidance = data.adaptive_recommendations.find((item) => item.employee_id === id);
                return (
                  <Fragment key={id}>
                    <tr className={open ? "bg-brand-500/5" : ""}>
                      <td className="!pr-1">
                        <button type="button" className="flex max-w-full items-center gap-3 text-left" onClick={() => toggle(id)} aria-expanded={open}>
                          <span className="hidden h-8 w-8 shrink-0 place-items-center rounded-full bg-brand-500/10 text-xs font-semibold text-brand-500 sm:grid" aria-hidden>
                            {row.employee_name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}
                          </span>
                          <span className="min-w-0 [overflow-wrap:anywhere]">
                            <span className="block font-semibold text-ink">{row.employee_name}</span>
                            <span className="mt-0.5 block text-xs text-muted">{row.department || "No department"}</span>
                          </span>
                        </button>
                      </td>
                      <td><Score value={row.risk_score} /></td>
                      <td className="numeric hidden md:table-cell">{row.risky_actions}</td>
                      {showEmployeeReports && <td className="numeric hidden md:table-cell">{row.reports}</td>}
                      <td className={`text-muted ${lastInteraction}`}>{when(row.last_interaction_at)}</td>
                      <td className="!px-2"><Expand name={row.employee_name} open={open} toggle={() => toggle(id)} /></td>
                    </tr>
                    {open && <tr><td className="bg-surface-muted" colSpan={showEmployeeReports ? 6 : 5}>
                      <InteractionCounts row={row} showReports={showEmployeeReports} />
                      {row.risk_score > 0 && row.risky_actions > 0 && guidance?.learning_objective && (
                        <p className="mt-3 text-sm text-muted"><strong className="font-medium text-ink">Training focus</strong> · {guidance.learning_objective}</p>
                      )}
                      {data.can_view_identities && <EmployeeDetail key={id} token={token} row={row} />}
                    </td></tr>}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {matches.length > limit && <button type="button" className="btn-secondary btn-sm mx-5 my-3" onClick={() => setLimit((n) => n + 20)}>Show more</button>}
      <div className="border-t border-line px-5 py-3 text-xs leading-5 text-muted">
        {teams ? "Rates count each eligible recipient once per campaign. A dash means there’s no data for that metric."
          : <>
              <p>Scores start at 0. Risky actions raise the score. {showEmployeeReports ? "Reporting a message or completing training" : "Completing training"} can lower it. Previews and delivery updates add no points.</p>
              {showEmployeeReports && <p>“Messages reported” counts each time an employee selects “Report suspicious” in BreachSim. Marking mail as spam in your inbox doesn’t count.</p>}
            </>}
      </div>
    </section>
  );
}

function Expand({ name, open, toggle }: { name: string; open: boolean; toggle: () => void }) {
  return <button type="button" aria-label={`Details for ${name}`} aria-expanded={open} onClick={toggle}
    className="grid h-9 w-9 place-items-center rounded-md text-muted hover:bg-surface-sunken hover:text-ink">
    <ChevronDown aria-hidden size={17} className={open ? "rotate-180" : ""} />
  </button>;
}

function InteractionCounts({ row, showReports }: { row: EmployeeRiskSummary; showReports: boolean }) {
  return <dl className={`grid grid-cols-2 gap-3 text-muted ${showReports ? "sm:grid-cols-4" : "sm:grid-cols-3"}`}>
    {[
      ["Link clicks", row.link_clicks], ["QR scans", row.qr_scans],
      ...(showReports ? [["Messages reported", row.reports]] : []),
      ["Training completions", row.training_completed],
    ].map(([label, value]) =>
      <div key={label}><dt className="text-xs">{label}</dt><dd className="numeric mt-1 text-lg font-semibold text-ink">{value}</dd></div>)}
  </dl>;
}

function EmployeeDetail({ token, row }: { token: string; row: EmployeeRiskSummary }) {
  const [report, setReport] = useState<EmployeeRiskReport | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const { theme } = useTheme();

  useEffect(() => {
    let current = true;
    setReport(null);
    setFailed(false);
    void getEmployeeReport(token, row.employee_id)
      .then((result) => {
        if (!current) return;
        if (result.employee.id === row.employee_id) setReport(result);
        else setFailed(true);
      })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [token, row, retry]);

  if (failed) return <p role="alert" className="mt-4 text-muted">Couldn’t load this employee’s history. <button
    type="button" className="workspace-text-link" onClick={() => setRetry((n) => n + 1)}>Try again</button></p>;
  if (!report) return <p className="mt-4 text-muted" role="status">Loading history…</p>;
  if (report.current_risk_score !== row.risk_score) return <p className="mt-4 text-muted" role="status">This score has changed. Refresh risk insights to view the latest results.</p>;
  const history = latestPerDay(report.risk_history);
  const factors = Object.entries(report.latest_breakdown).filter(([, points]) => points !== 0);
  return (
    <div className="mt-4 space-y-4 border-t border-line pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Score history</h3>
        <span className="break-all text-xs text-muted">{report.employee.email}</span>
      </div>
      {factors.length > 0 ? (
        <ul className="flex flex-wrap gap-2">
          {factors.map(([key, points]) => <li className="rounded-md border border-line bg-surface px-3 py-1.5" key={key}>
            {eventLabel(key)} <strong className={points > 0 ? "text-breach" : "text-signal"}>{points > 0 && "+"}{points}</strong>
          </li>)}
        </ul>
      ) : <p className="text-muted">No point changes recorded.</p>}
      {history.length > 1 && (
        <div className="min-w-0">
          <p className="mb-2 text-xs text-muted">Last score recorded on each day · UTC</p>
          <TrendChart data={history} theme={theme} compact label="Risk score" />
        </div>
      )}
      {report.training_assignments.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold">Assigned training</h3>
          {report.training_assignments.map((assignment) => (
            <details key={assignment.id} className="mt-2">
              <summary className="cursor-pointer">{assignment.module_title} <StatusBadge value={assignment.status} /></summary>
              <p className="mt-2 max-w-prose text-muted">{assignment.module_body}</p>
              {assignment.retest_scheduled_for && <p className="mt-2 text-xs">Review scheduled for {when(assignment.retest_scheduled_for)}</p>}
            </details>
          ))}
        </div>
      )}
      {report.events.length > 0 && <details>
        <summary className="cursor-pointer font-medium text-ink">Recent activity and delivery updates</summary>
        <ol className="mt-2 max-h-60 divide-y divide-[var(--line)] overflow-auto text-muted">
          {report.events.map((event) => (
            <li key={event.id} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
              <span>{event.is_preview && <span className="badge badge-neutral mr-2">Preview</span>}
                {eventLabel(event.event_type)}{event.channel && ` · ${insightChannels[event.channel]?.name ?? event.channel}`}</span>
              <time dateTime={event.occurred_at} className="text-xs">{when(event.occurred_at)}</time>
            </li>
          ))}
        </ol>
      </details>}
    </div>
  );
}

export function DepartmentRows({ rows, expanded, toggle, showReportRate = rows.some(hasReportRate) }: {
  rows: DepartmentBehaviorReport[];
  expanded: string;
  toggle: (id: string) => void;
  showReportRate?: boolean;
}) {
  const lastInteraction = showReportRate ? "hidden xl:table-cell" : "hidden md:table-cell";
  return (
    <div className="table-scroll">
      <table className="data-table" aria-label="Department risk scores">
        <thead><tr>
          <th scope="col">Department</th><th scope="col">Average risk</th>
          <th scope="col" className="hidden md:table-cell">Click or scan rate</th>
          {showReportRate && <th scope="col" className="hidden md:table-cell">Report rate</th>}
          <th scope="col" className={lastInteraction}>Last interaction</th>
          <th className="!w-9 !px-2" scope="col"><span className="sr-only">Details</span></th>
        </tr></thead>
        <tbody>{rows.map((row) => {
          const open = expanded === row.department_id;
          return <Fragment key={row.department_id}>
            <tr className={open ? "bg-brand-500/5" : ""}>
              <td className="!pr-1">
                <button type="button" className="text-left [overflow-wrap:anywhere]" aria-expanded={open} onClick={() => toggle(row.department_id)}>
                  <span className="block font-semibold text-ink">{row.department}</span>
                  <span className="mt-0.5 block text-xs text-muted">{row.employee_count} {row.employee_count === 1 ? "employee" : "employees"}</span>
                </button>
              </td>
              <td>{row.employee_count ? <Score value={row.avg_risk_score} /> : "—"}</td>
              <td className="numeric hidden md:table-cell"><Rate value={row.click_rate} denominator={row.link_recipients} /></td>
              {showReportRate && <td className="numeric hidden md:table-cell"><Rate value={row.report_rate} denominator={row.reportable_recipients ?? 0} /></td>}
              <td className={`text-muted ${lastInteraction}`}>{when(row.last_activity_at)}</td>
              <td className="!px-2"><Expand name={row.department} open={open} toggle={() => toggle(row.department_id)} /></td>
            </tr>
            {open && <tr><td colSpan={showReportRate ? 6 : 5} className="bg-surface-muted"><DepartmentDetail row={row} /></td></tr>}
          </Fragment>;
        })}</tbody>
      </table>
    </div>
  );
}

function DepartmentDetail({ row }: { row: DepartmentBehaviorReport }) {
  const { theme } = useTheme();
  const reportable = row.reportable_recipients ?? 0;
  const showCount = reportable > 0 || row.report_events > 0;
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(8rem,1fr))]">
        {[
          { label: "Click or scan rate", value: <Rate value={row.click_rate} denominator={row.link_recipients} /> },
          ...(reportable > 0 ? [{ label: "Report rate", value: <Rate value={row.report_rate} denominator={reportable} /> }] : []),
          { label: "Email open rate", value: <Rate value={row.opened_email_rate} denominator={row.email_recipients} /> },
          { label: "Risky actions", value: row.risky_interactions },
          ...(showCount ? [{ label: "Messages reported", value: row.report_events }] : []),
          { label: "Training completions", value: row.training_completion_count },
        ].map(({ label, value }) => (
          <div key={label}><dt className="text-xs text-muted">{label}</dt><dd className="numeric mt-1 text-lg font-semibold">{value}</dd></div>
        ))}
      </dl>
      <p className="text-xs leading-5 text-muted">Eligible recipients · Clicks and scans {row.link_recipients}{reportable > 0 && ` · Reports ${reportable}`} · Email opens {row.email_recipients}</p>
      {row.top_behavior_signals.length > 0 && <ul className="flex flex-wrap gap-2">
        {row.top_behavior_signals.map((signal) => <li className="rounded-md border border-line bg-surface px-3 py-1.5" key={signal.label}>
          {eventLabel(signal.label)} · {signal.value}
        </li>)}
      </ul>}
      <div className="grid gap-5 xl:grid-cols-2">
        {[{ title: "Average risk", series: row.risk_trend }, { title: "Interactions", series: row.behavior_trend }].map(({ title, series }) => (
          <section className="min-w-0" key={title}>
            <h3 className="mb-2 font-semibold text-ink">{title} <span className="ml-1 text-xs font-normal text-muted">Last 7 days · UTC</span></h3>
            {series.some((point) => point.value !== 0)
              ? <TrendChart data={series} theme={theme} label={title} compact />
              : <p className="text-muted">{title === "Average risk" ? "No nonzero scores recorded this week." : "No interactions recorded this week."}</p>}
          </section>
        ))}
      </div>
    </div>
  );
}
