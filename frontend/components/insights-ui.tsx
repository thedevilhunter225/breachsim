import { Flag, Mail, MessageSquare, PhoneCall, QrCode, ShieldAlert, Video, type LucideIcon } from "lucide-react";
import type { ChannelPerformance, DashboardData } from "@/lib/client-api";

export { PageHeading as InsightsHeader } from "@/components/page-heading";

export const insightChannels: Record<string, { name: string; icon: LucideIcon }> = {
  email: { name: "Email", icon: Mail },
  sms: { name: "SMS", icon: MessageSquare },
  qr: { name: "QR code", icon: QrCode },
  vishing: { name: "Voice", icon: PhoneCall },
  deepfake: { name: "Deepfake", icon: Video },
};

interface InsightStat {
  label: string;
  value: number | string;
  detail: string;
  icon: LucideIcon;
}

export const linkChannels = new Set(["email", "sms", "qr"]);

export function hasReporting(row: ChannelPerformance) {
  return linkChannels.has(row.channel) && ((row.reportable_recipients ?? 0) > 0 || row.reports > 0);
}

export function recipientDetail(total: number, eligible: number) {
  return eligible
    ? `${total.toLocaleString()} of ${eligible.toLocaleString()} ${eligible === 1 ? "recipient" : "recipients"}`
    : "No email, SMS or QR recipients";
}

// Both Overview and Analytics use the same eligibility and risk bands.
export function reportOrRiskStat(dashboard: DashboardData): InsightStat {
  const rows = dashboard.channel_performance.filter(hasReporting);
  if (!rows.length) {
    const highRisk = dashboard.risk_distribution.reduce((sum, { band, count }) =>
      band === "50-74" || band === "75-100" ? sum + count : sum, 0);
    return { label: "High or critical risk", value: highRisk.toLocaleString(), icon: ShieldAlert, detail: "Employees scoring 50 or above" };
  }
  const reports = rows.reduce((sum, row) => sum + row.reports, 0);
  const eligible = rows.reduce((sum, row) => sum + (row.reportable_recipients ?? 0), 0);
  const rate = dashboard.kpis.find((kpi) => kpi.label === "Report Rate")?.value;
  // Preserve historical reports even if the original eligible audience is unknown.
  if (rate == null || !eligible || rows.some((row) => row.reports > (row.reportable_recipients ?? 0))) {
    return { label: "Messages reported", value: reports.toLocaleString(), icon: Flag, detail: "Recorded in BreachSim" };
  }
  return { label: "Report rate", value: `${rate}%`, icon: Flag, detail: recipientDetail(reports, eligible) };
}

export function InsightsStats({ items }: { items: InsightStat[] }) {
  return (
    <dl className="grid grid-cols-2 gap-3 xl:grid-cols-4 xl:gap-4">
      {items.map(({ label, value, detail, icon: Icon }) => (
        <div className="card min-w-0 px-4 py-4 sm:px-5" key={label}>
          <dt className="flex items-center justify-between gap-1.5 text-[13px] font-medium text-muted">
            {label}
            <Icon aria-hidden size={17} className="hidden shrink-0 text-brand-500 sm:block" />
          </dt>
          <dd className="mt-2">
            <span className="numeric text-[26px] font-semibold leading-tight tracking-tight text-ink sm:text-[30px]">{value}</span>
            <span className="mt-1 block text-xs leading-5 text-muted">{detail}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}
