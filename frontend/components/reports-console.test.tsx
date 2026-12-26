import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { campaignFile, ReportCatalog } from "@/components/reports-console";
import type { ReportableCampaign, SessionData } from "@/lib/client-api";

const campaign: ReportableCampaign = {
  id: "campaign-id", name: "Quarterly review", channel: "qr", status: "completed",
  target_count: 3, created_at: "2026-11-30T20:00:00Z",
};

function renderCatalog(role: string, campaigns = [campaign], month = "2026-12") {
  const session: SessionData = {
    access_token: "", token_type: "bearer",
    user: { id: "viewer", organization_id: "workspace", full_name: "Viewer", email: "viewer@example.org", roles: [role] },
  };
  return renderToStaticMarkup(
    <ReportCatalog session={session} campaigns={campaigns} period={{ month, timezone: "Asia/Karachi" }} />,
  );
}

describe("report time periods and access", () => {
  it("limits campaign HTML to the selected month and keeps CSV independent of it", () => {
    expect(campaignFile(campaign, "html", "2026-12")).toMatchObject({
      path: "/reports/campaign/campaign-id/download?format=html&month=2026-12",
      filename: "breachsim-quarterly-review-2026-12.html",
    });
    expect(campaignFile(campaign, "csv", "")).toMatchObject({
      path: "/reports/campaign/campaign-id/download?format=csv",
      filename: "breachsim-quarterly-review.csv",
    });
    expect(campaignFile(campaign, "csv", "2026-12")).toEqual(campaignFile(campaign, "csv", "2025-08"));
  });

  it("shows every campaign and uses the workspace timezone even for month-boundary creation dates", () => {
    const html = renderCatalog("campaign_manager", [campaign, { ...campaign, id: "older", name: "Prior year", created_at: "2025-11-01T00:00:00Z" }]);
    expect(html).toContain("Asia/Karachi");
    expect(html).toContain("Created Dec 1, 2026");
    expect(html).toContain("Prior year");
    expect(html).toContain("Monthly HTML for Quarterly review December 2026");
    expect(html).toContain("Full CSV for Quarterly review");
    expect(html).toContain("QR code");
    expect(html).not.toContain("Audit log");
    expect(html).not.toContain('href="/audit"');
  });

  it.each(["admin", "auditor"])("keeps audit exports and the workspace report available to a %s without campaigns", (role) => {
    const html = renderCatalog(role, []);
    expect(html).toContain("No campaigns yet");
    expect(html).toContain("Download HTML");
    expect(html).toContain('href="/audit"');
    expect(html).toContain("Download CSV");
  });

  it("requires a valid month for both HTML downloads while retaining CSV access", () => {
    const html = renderCatalog("campaign_manager", [campaign], "");
    expect(html).toContain("Enter a month");
    expect(html.match(/<button [^>]*disabled=""/g)).toHaveLength(2);
    expect(html).not.toMatch(/<button [^>]*disabled=""[^>]*aria-label="Full CSV/);
  });
});
