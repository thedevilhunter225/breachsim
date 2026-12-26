"use client";

import {
  ArrowUpRight, CalendarDays, CheckCircle2, CircleAlert, Download, FileChartColumn, FileSpreadsheet,
  Loader2, RefreshCw, Search, ShieldCheck, X, type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { DataState } from "@/components/data-state";
import { insightChannels, InsightsHeader } from "@/components/insights-ui";
import { useSession } from "@/components/session-provider";
import { StatusBadge } from "@/components/status-badge";
import {
  downloadReport, getMonthlyReportPeriod, getReportableCampaigns,
  type ReportableCampaign, type SessionData,
} from "@/lib/client-api";

type ReportData = { campaigns: ReportableCampaign[]; period: { month: string; timezone: string } };
type ExportFile = { key: string; path: string; filename: string };

export function ReportsConsole() {
  const { session } = useSession();
  if (!session) return <DataState label="Report data" />;
  if (!session.user.roles.some((role) => ["admin", "auditor", "campaign_manager"].includes(role))) {
    return <DataState label="Reporting" error="Your role does not include report access." />;
  }
  return <WorkspaceReports key={`${session.user.organization_id}-${session.user.id}`} session={session} />;
}

function WorkspaceReports({ session }: { session: SessionData }) {
  const [data, setData] = useState<ReportData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void Promise.all([getReportableCampaigns(session.access_token), getMonthlyReportPeriod(session.access_token)])
      .then(([campaigns, period]) => {
        if (!cancelled) setData({ campaigns, period });
      })
      .catch(() => {
        if (!cancelled) setError("We couldn’t load the latest reports. Check your connection and try again.");
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [session, reload]);

  function refresh() {
    setReload((value) => value + 1);
  }

  if (!data) return <DataState label="Report data" error={error} onRetry={refresh} />;

  return (
    <div className="min-w-0 space-y-5">
      <InsightsHeader
        title="Reports"
        description="Download monthly summaries and full campaign results for your workspace."
        actions={
          <button type="button" className="btn-secondary btn-sm" onClick={refresh} disabled={loading}>
            <RefreshCw size={14} className={loading ? "animate-spin" : ""} aria-hidden="true" />
            {loading ? "Refreshing" : "Refresh"}
          </button>
        }
      />
      {error && <div role="alert" className="workspace-error">{error} Showing the previous results.</div>}
      <ReportCatalog session={session} {...data} />
    </div>
  );
}

export function campaignFile(campaign: ReportableCampaign, format: "html" | "csv", month: string): ExportFile {
  const slug = campaign.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60);
  const monthly = format === "html";
  return {
    key: `${campaign.id}-${format}`,
    path: `/reports/campaign/${campaign.id}/download?format=${format}${monthly ? `&month=${encodeURIComponent(month)}` : ""}`,
    filename: `breachsim-${slug || campaign.id}${monthly ? `-${month}` : ""}.${format}`,
  };
}

export function ReportCatalog({ campaigns, period, session }: ReportData & { session: SessionData }) {
  const [selectedMonth, setMonth] = useState<string | null>(null);
  const month = selectedMonth ?? period.month;
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ error: boolean; text: string } | null>(null);
  const canAudit = session.user.roles.some((role) => role === "admin" || role === "auditor");
  const validMonth = /^(?!0000)\d{4}-(0[1-9]|1[0-2])$/.test(month) && month !== "9999-12";
  const monthLabel = validMonth
    ? new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en", { year: "numeric", month: "long", timeZone: "UTC" })
    : "";
  const createdDate = new Intl.DateTimeFormat("en", {
    day: "numeric", month: "short", year: "numeric", timeZone: period.timezone,
  });
  const search = query.trim().toLowerCase();
  const matches = campaigns.filter(({ name, channel, status }) =>
    [name, insightChannels[channel]?.name ?? channel, status.replaceAll("_", " ")]
      .some((text) => text.toLowerCase().includes(search)),
  );

  async function download(file: ExportFile) {
    if (busy) return;
    setBusy(file.key);
    setNotice(null);
    try {
      await downloadReport(session.access_token, file.path, file.filename);
      setNotice({ error: false, text: `Download started for ${file.filename}.` });
    } catch {
      setNotice({ error: true, text: "We couldn’t download this file. Check your connection and try again." });
    } finally {
      setBusy(null);
    }
  }

  function downloadIcon(key: string, Icon: LucideIcon = Download) {
    return busy === key
      ? <Loader2 size={15} aria-hidden="true" className="animate-spin" />
      : <Icon size={15} aria-hidden="true" />;
  }

  return (
    <>
      <section className="card flex flex-wrap items-center justify-between gap-5 px-5 py-5" aria-labelledby="monthly-heading">
        <div className="flex min-w-0 flex-1 basis-80 items-start gap-3">
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-brand-500/10 text-brand-500">
            <FileChartColumn size={21} aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 id="monthly-heading" className="text-lg font-semibold tracking-tight">Monthly workspace report</h2>
            <p className="mt-1 text-[13px] leading-5 text-muted">Review delivery, employee actions and changes in risk scores.</p>
            <p className="mt-2 flex items-center gap-1.5 text-xs text-muted">
              <CalendarDays size={14} aria-hidden="true" /> Calendar month in {period.timezone}
            </p>
          </div>
        </div>
        <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:items-end">
          <div className="min-w-0">
            <label className="field-label" htmlFor="report-month">Report month</label>
            <input
              type="month" id="report-month" className="field min-w-0 [[data-theme=dark]_&]:[color-scheme:dark]" value={month}
              placeholder="YYYY-MM" onChange={(event) => setMonth(event.target.value)}
              aria-invalid={!validMonth} aria-describedby={validMonth ? undefined : "month-error"}
            />
            {!validMonth && <p id="month-error" className="mt-1 text-xs text-breach">Enter a month in YYYY-MM format.</p>}
          </div>
          <button
            type="button" className="btn-primary" disabled={!validMonth || busy !== null}
            onClick={() => void download({
              key: "monthly", path: `/reports/monthly/download?month=${encodeURIComponent(month)}`,
              filename: `breachsim-monthly-${month}.html`,
            })}
          >
            {downloadIcon("monthly")} Download HTML
          </button>
        </div>
      </section>

      <section className="card overflow-hidden" aria-labelledby="campaign-reports-heading">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div>
            <div className="flex items-center gap-2">
              <h2 id="campaign-reports-heading" className="text-[17px] font-semibold tracking-tight">Campaign reports</h2>
              <span className="workspace-count numeric" aria-live="polite">
                {search ? `${matches.length} of ${campaigns.length}` : campaigns.length}
              </span>
            </div>
            <p className="mt-1 text-[13px] text-muted">
              {validMonth ? `HTML covers ${monthLabel}.` : "Choose a month for HTML reports."} CSV covers the full campaign.
            </p>
          </div>
          {campaigns.length > 0 && (
            <label className="relative w-full sm:w-64">
              <span className="sr-only">Search by campaign name, channel or status</span>
              <Search aria-hidden="true" className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" size={15} />
              <input type="search" className="field !pl-9" placeholder="Search campaigns" value={query}
                onChange={(event) => setQuery(event.target.value)} />
            </label>
          )}
        </div>

        {!matches.length ? (
          <div className="px-5 py-10 text-center" role="status">
            <p className="text-sm font-medium">{campaigns.length ? "No matching campaigns" : "No campaigns yet"}</p>
            {campaigns.length ? (
              <button type="button" className="btn-secondary btn-sm mt-3" onClick={() => setQuery("")}>Clear search</button>
            ) : (
              <p className="mt-1 text-[13px] text-muted">You can still download the monthly workspace report.</p>
            )}
          </div>
        ) : (
          <div className="table-scroll">
            <table className="data-table max-md:block">
              <caption className="sr-only">All campaigns by creation date, with monthly HTML and full CSV downloads</caption>
              <thead className="max-md:sr-only">
                <tr>
                  <th scope="col">Campaign</th>
                  <th scope="col">Channel</th>
                  <th scope="col">Status</th>
                  <th scope="col">Audience</th>
                  <th scope="col">Download</th>
                </tr>
              </thead>
              <tbody className="max-md:block">
                {matches.map((campaign) => {
                  const { name, icon: Icon } = insightChannels[campaign.channel] ?? { name: campaign.channel, icon: FileChartColumn };
                  const html = campaignFile(campaign, "html", month);
                  const csv = campaignFile(campaign, "csv", month);
                  return (
                    <tr key={campaign.id} className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:items-center max-md:gap-3 max-md:px-5 max-md:py-4 max-md:[&>td]:!p-0">
                      <td className="min-w-0">
                        <div className="font-semibold [overflow-wrap:anywhere]">{campaign.name}</div>
                        <div className="mt-0.5 text-xs text-muted">Created {createdDate.format(new Date(campaign.created_at))}</div>
                      </td>
                      <td className="max-md:row-start-2">
                        <span className="flex items-center gap-2"><Icon size={15} className="text-muted" aria-hidden="true" />{name}</span>
                      </td>
                      <td className="max-md:text-right"><StatusBadge value={campaign.status} /></td>
                      <td className="numeric max-md:text-right">
                        {campaign.target_count.toLocaleString()}<span className="md:sr-only"> selected</span>
                      </td>
                      <td className="max-md:col-span-2">
                        <div className="flex flex-wrap justify-end gap-2 max-md:[&>button]:flex-1">
                          <button type="button" className="btn-secondary btn-sm" disabled={!validMonth || busy !== null}
                            aria-label={`Monthly HTML for ${campaign.name} ${monthLabel}`}
                            onClick={() => void download(html)}>
                            {downloadIcon(html.key)} Monthly HTML
                          </button>
                          <button type="button" className="btn-secondary btn-sm" disabled={busy !== null}
                            aria-label={`Full CSV for ${campaign.name}`} onClick={() => void download(csv)}>
                            {downloadIcon(csv.key, FileSpreadsheet)} Full CSV
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {canAudit && (
        <section className="card flex flex-wrap items-center justify-between gap-4 px-5 py-4" aria-labelledby="audit-heading">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-surface-muted text-muted">
              <ShieldCheck size={21} aria-hidden="true" />
            </span>
            <div>
              <h2 id="audit-heading" className="text-[17px] font-semibold tracking-tight">Audit log</h2>
              <p className="mt-1 text-[13px] text-muted">All recorded approvals, workspace changes and administrative actions.</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <Link href="/audit" className="workspace-text-link">View log <ArrowUpRight size={14} aria-hidden="true" /></Link>
            <button type="button" className="btn-secondary btn-sm" disabled={busy !== null}
              onClick={() => void download({ key: "audit", path: "/reports/audit/download", filename: "breachsim-audit-log.csv" })}>
              {downloadIcon("audit", FileSpreadsheet)} Download CSV
            </button>
          </div>
        </section>
      )}
      <p className="px-1 text-xs leading-5 text-muted">Open an HTML report in your browser to print it or save it as a PDF. BreachSim logs each export.</p>

      {notice && (
        <div role={notice.error ? "alert" : "status"}
          className="fixed bottom-5 right-5 z-40 flex max-w-[min(28rem,calc(100vw-2.5rem))] items-center gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-sm shadow-floating">
          {notice.error
            ? <CircleAlert className="shrink-0 text-breach" size={17} aria-hidden="true" />
            : <CheckCircle2 className="shrink-0 text-signal" size={17} aria-hidden="true" />}
          <span className="min-w-0 break-words">{notice.text}</span>
          <button type="button" aria-label="Dismiss notification" onClick={() => setNotice(null)} className="rounded p-1 text-muted hover:bg-surface-muted">
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
    </>
  );
}
