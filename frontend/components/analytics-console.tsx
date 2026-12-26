"use client";

import { Activity, ArrowUpRight, CheckCheck, MousePointerClick, RefreshCw, Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { TrendChart } from "@/components/charts";
import { DataState } from "@/components/data-state";
import { hasReporting, insightChannels, InsightsHeader, InsightsStats, linkChannels, recipientDetail, reportOrRiskStat } from "@/components/insights-ui";
import { useSession } from "@/components/session-provider";
import { useTheme } from "@/components/theme-provider";
import { getDashboard, type ChannelPerformance, type DashboardData } from "@/lib/client-api";

const bands: Record<string, { label: string; color: string }> = {
  "0-24": { label: "Low", color: "bg-signal" },
  "25-49": { label: "Moderate", color: "bg-brand-500" },
  "50-74": { label: "High", color: "bg-caution" },
  "75-100": { label: "Critical", color: "bg-breach" },
};

const count = (value?: number) => value?.toLocaleString() ?? "—";
const reached = (row: ChannelPerformance) => row.reached ?? row.participants ?? row.delivered;
const rate = (value: number | undefined, denominator: number) =>
  denominator > 0 && value != null ? `${value}%` : "—";

export function AnalyticsConsole() {
  const { session } = useSession();
  if (!session) return <DataState label="Analytics" />;
  return <WorkspaceAnalytics key={`${session.user.organization_id}-${session.user.id}`} token={session.access_token} />;
}

function WorkspaceAnalytics({ token }: { token: string }) {
  const { theme } = useTheme();
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [reload, setReload] = useState(0);
  const refresh = () => setReload((value) => value + 1);

  useEffect(() => {
    let current = true;
    setError(null);
    setRefreshing(true);
    void getDashboard(token)
      .then((data) => { if (current) setDashboard(data); })
      .catch(() => { if (current) setError("We couldn’t load the latest analytics. Please try again."); })
      .finally(() => { if (current) setRefreshing(false); });
    return () => { current = false; };
  }, [token, reload]);

  if (!dashboard) return <DataState label="Analytics" error={error} onRetry={refresh} />;

  return (
    <div className="min-w-0 space-y-5">
      <InsightsHeader
        title="Analytics"
        description="All-time campaign results, recent employee activity and current risk scores."
        actions={
          <button type="button" className="btn-secondary btn-sm" onClick={refresh} disabled={refreshing}>
            <RefreshCw size={14} className={refreshing ? "animate-spin" : ""} aria-hidden="true" />
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        }
      />
      {error && <p className="workspace-error" role="alert">{error} Showing the previous results.</p>}
      <AnalyticsSummary dashboard={dashboard} theme={theme} />
      <ChannelTable rows={dashboard.channel_performance} />
    </div>
  );
}

export function AnalyticsSummary({ dashboard, theme }: { dashboard: DashboardData; theme: "light" | "dark" }) {
  const { delivery_overview: delivery, trend, risk_distribution: distribution } = dashboard;
  // Link KPIs count an employee once per campaign. Provider totals count individual attempts.
  const linked = dashboard.channel_performance.filter((row) => linkChannels.has(row.channel));
  const recipients = linked.reduce((sum, row) => sum + reached(row), 0);
  const clicks = linked.reduce((sum, row) => sum + row.clicks, 0);
  const kpi = (label: string) => dashboard.kpis.find((item) => item.label === label)?.value;
  const interactions = trend.reduce((total, point) => total + point.value, 0);
  const employees = distribution.reduce((total, band) => total + band.count, 0);

  return (
    <>
      <InsightsStats items={[
        { label: "Accepted by provider", value: count(delivery?.provider_accepted), icon: Send,
          detail: delivery ? `${count(delivery.submitted_attempts)} total ${delivery.submitted_attempts === 1 ? "submission" : "submissions"}` : "Submission data unavailable" },
        { label: "Recorded deliveries", value: count(delivery?.delivery_confirmed), icon: CheckCheck,
          detail: "Marked as delivered" },
        { label: "Click or scan rate", value: rate(kpi("Click Rate"), recipients), icon: MousePointerClick,
          detail: recipientDetail(clicks, recipients) },
        reportOrRiskStat(dashboard),
      ]} />

      <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <section className="card flex flex-col px-5 py-4" aria-labelledby="interactions-heading">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="interactions-heading" className="text-lg font-semibold tracking-tight text-ink">Employee interactions</h2>
              <p className="mt-1 text-[13px] text-muted">Last 7 days · UTC</p>
            </div>
            <span className="badge badge-neutral numeric">{count(interactions)} total</span>
          </div>
          {interactions > 0 ? (
            <div className="mt-4">
              <TrendChart data={trend} theme={theme} label="Interactions" compact />
              <ul className="sr-only">
                {trend.map(({ date, value }) => <li key={date}>{date.slice(0, 10)} — {count(value)}</li>)}
              </ul>
            </div>
          ) : (
            <div className="flex min-h-44 flex-1 flex-col items-center justify-center gap-2 py-6 text-center">
              <Activity size={26} className="text-brand-500" aria-hidden="true" />
              <p className="text-sm font-medium text-ink">No interactions in the last 7 days</p>
              <p className="text-[13px] text-muted">This chart excludes previews and delivery updates.</p>
            </div>
          )}
        </section>

        <section className="card flex flex-col px-5 py-4" aria-labelledby="distribution-heading">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="distribution-heading" className="text-lg font-semibold tracking-tight text-ink">Risk distribution</h2>
            <Link href="/risk-intelligence" className="workspace-text-link">Risk insights <ArrowUpRight size={14} aria-hidden="true" /></Link>
          </div>
          <p className="mt-1 text-[13px] text-muted">
            {count(employees)} active {employees === 1 ? "employee" : "employees"} by current score
          </p>
          <ul className="mt-4 flex flex-1 flex-col justify-evenly gap-4">
            {distribution.map(({ band, count: people }) => {
              const { label, color } = bands[band] ?? { label: "Other", color: "bg-muted" };
              const share = employees ? (people / employees) * 100 : 0;
              return (
                <li key={band}>
                  <div className="flex items-baseline gap-2 text-[13px]">
                    <span className="font-medium text-ink">{label}</span>
                    <span className="numeric text-muted">{band.replace("-", "–")}</span>
                    <span className="numeric ml-auto font-semibold text-ink">{count(people)}</span>
                  </div>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-sunken" aria-hidden="true">
                    <div className={`h-full rounded-full ${color}`} style={{ width: `${share}%` }} />
                  </div>
                </li>
              );
            })}
          </ul>
          <p className="mt-4 text-xs leading-5 text-muted">Employees with no recorded activity start at zero.</p>
        </section>
      </div>
    </>
  );
}

export function ChannelTable({ rows }: { rows: ChannelPerformance[] }) {
  const [view, setView] = useState<"Recipients" | "Behavior">("Recipients");
  const behavior = view === "Behavior";
  const showReports = rows.some(hasReporting);
  const headings = behavior
    ? ["Reached", "Risky actions", "Protective actions", "Risk rate", "Resilience rate"]
    : ["Accepted", "Delivered", "Reached", "Clicked or scanned", ...(showReports ? ["Reported"] : [])];

  return (
    <section className="card overflow-hidden" aria-labelledby="channels-heading">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div>
          <h2 id="channels-heading" className="text-lg font-semibold tracking-tight text-ink">Channel performance</h2>
          <p className="mt-1 text-[13px] text-muted">All time · Each recipient counts once per campaign.</p>
        </div>
        <div role="group" aria-label="Channel metrics" className="inline-flex rounded-lg border border-line bg-surface-muted p-1">
          {(["Recipients", "Behavior"] as const).map((option) => (
            <button key={option} type="button" aria-pressed={view === option} onClick={() => setView(option)}
              className="rounded-md px-3 py-1.5 text-[13px] font-medium text-muted hover:text-ink aria-pressed:bg-surface aria-pressed:text-brand-500 aria-pressed:shadow-sm">
              {option}
            </button>
          ))}
        </div>
      </div>
      {rows.length ? (
        <div className="table-scroll" role="region" aria-label={`Channel metrics by ${view.toLowerCase()}`} tabIndex={0}>
          <table className="data-table max-md:block md:whitespace-nowrap">
            <caption className="sr-only">All-time channel performance by {view.toLowerCase()}</caption>
            <thead className="max-md:sr-only">
              <tr>
                <th scope="col" className="sticky left-0 bg-surface-muted">Channel</th>
                {headings.map((label) => <th key={label} scope="col" className="!text-right">{label}</th>)}
              </tr>
            </thead>
            <tbody className="max-md:block">
              {rows.map((row) => {
                const { name, icon: Icon } = insightChannels[row.channel] ?? { name: row.channel, icon: Activity };
                const recipients = reached(row);
                const linked = linkChannels.has(row.channel);
                const values = behavior
                  ? [count(recipients), count(row.risky_actions), count(row.protective_actions),
                    rate(row.failure_rate, recipients), rate(row.resilience_rate, recipients)]
                  : [count(row.accepted), count(row.delivered), count(recipients),
                    linked ? count(row.clicks) : "—"];
                if (!behavior && showReports) values.push(hasReporting(row) ? count(row.reports) : "—");
                const hasActivity = recipients > 0 || (row.risky_actions ?? 0) > 0 || (row.protective_actions ?? 0) > 0;
                return (
                  <tr key={row.channel} className="max-md:grid max-md:grid-cols-2 max-md:gap-x-5 max-md:gap-y-2 max-md:px-5 max-md:py-3.5">
                    <th scope="row" className="!text-[13px] !text-ink max-md:!p-0 md:sticky md:left-0 md:bg-surface">
                      <span className="flex items-center gap-2">
                        <Icon size={15} className="text-brand-500" aria-hidden="true" />{name}
                      </span>
                    </th>
                    {values.map((value, index) => {
                      const label = headings[index];
                      const layout = label === "Reached"
                        ? "max-md:flex max-md:justify-end max-md:font-medium"
                        : hasActivity ? "max-md:order-last max-md:flex max-md:justify-between" : "max-md:hidden";
                      return (
                        <td key={label} className={`numeric text-right max-md:items-baseline max-md:gap-2 max-md:!p-0 ${layout} ${value === "—" || value === "0" ? "text-muted" : "text-ink"}`}>
                          <span className="text-left text-xs font-normal text-muted md:hidden" aria-hidden="true">{label}</span>
                          <span className="min-w-0 [overflow-wrap:anywhere]">{value}</span>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : <p className="border-t border-line px-5 py-6 text-sm text-muted">No channel activity recorded.</p>}
      <div className="space-y-1 border-t border-line px-5 py-3 text-xs leading-5 text-muted">
        {behavior ? (
          <>
            <p>Action counts include repeat events. Rates use recipients reached. A dash means no recipients were reached or the rate is unavailable.</p>
            <p>The risk rate includes anyone who took a risky action. Resilience requires a protective action with no risky actions.</p>
          </>
        ) : (
          <>
            <p>Reach includes anyone who interacted or whose message the provider accepted. Some providers only report acceptance.</p>
            <p>Click and scan rates cover email, SMS and QR. {showReports && "Report rates include only recipients who could report in BreachSim. "}A dash means the metric is unavailable.</p>
          </>
        )}
      </div>
    </section>
  );
}
