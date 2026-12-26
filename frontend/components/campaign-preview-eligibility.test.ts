import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CampaignContentPreviewPanel, canLaunchCampaign, canPreviewCampaign, supportsInboxTest } from "@/components/campaigns-console";
import { getCampaignContentPreview, type Campaign, type CampaignContentPreview, type Employee } from "@/lib/client-api";

const campaign: Campaign = {
  id: "campaign-preview", name: "Employee campaign", channel: "email", campaign_type: "one_time",
  status: "draft", sandbox_mode: false, approved_by_user_id: null, requires_second_approval: false,
  throttling_per_hour: 25, learning_objective: "Recognize suspicious messages.", target_filters: {},
  target_count: 2, scenario_count: 1,
};

afterEach(() => vi.unstubAllGlobals());

describe("campaign preview before approval", () => {
  it.each(["email", "qr", "sms"])("allows %s content previews throughout the review workflow", (channel) => {
    for (const status of ["draft", "pending_approval", "approved", "scheduled"]) {
      expect(canPreviewCampaign({ ...campaign, channel, status })).toBe(true);
    }
  });

  it.each(["draft", "pending_approval"])("allows a %s preview without authorizing a launch", (status) => {
    const unapproved = { ...campaign, status, approved_by_user_id: null };
    expect(canPreviewCampaign(unapproved)).toBe(true);
    expect(canLaunchCampaign(unapproved)).toBe(false);
    expect(supportsInboxTest(unapproved)).toBe(false);
    expect(unapproved.status).toBe(status);
    expect(unapproved.approved_by_user_id).toBeNull();
  });

  it.each(["approved", "scheduled"])("retains the explicit %s launch stage", (status) => {
    const approved = { ...campaign, status, approved_by_user_id: "administrator" };
    expect(canPreviewCampaign(approved)).toBe(true);
    expect(canLaunchCampaign(approved)).toBe(true);
    expect(supportsInboxTest(approved)).toBe(false);
  });

  it.each(["active", "completed", "cancelled", "paused", "unknown"])("does not offer a new launch or content generation for %s campaigns", (status) => {
    expect(canPreviewCampaign({ ...campaign, status })).toBe(false);
    expect(canLaunchCampaign({ ...campaign, status })).toBe(false);
  });

  it.each(["vishing", "deepfake"])("does not expand the existing %s sandbox activation workflow", (channel) => {
    for (const status of ["draft", "pending_approval"]) {
      expect(canPreviewCampaign({ ...campaign, channel, status, sandbox_mode: true })).toBe(false);
      expect(canLaunchCampaign({ ...campaign, channel, status, sandbox_mode: true })).toBe(false);
    }
    for (const status of ["approved", "scheduled"]) {
      expect(canPreviewCampaign({ ...campaign, channel, status, sandbox_mode: true })).toBe(true);
      expect(canLaunchCampaign({ ...campaign, channel, status, sandbox_mode: true })).toBe(true);
    }
  });

  it.each(["email", "qr", "sms"])("does not bring the fixed-inbox practice panel back to live %s campaigns", (channel) => {
    for (const status of ["draft", "pending_approval", "approved", "scheduled"]) {
      expect(supportsInboxTest({ ...campaign, channel, status, approved_by_user_id: "administrator" })).toBe(false);
    }
  });
});

describe("read-only campaign content preview request", () => {
  it("loads recipient copy with one authenticated GET and no launch, delivery, or token request", async () => {
    const preview = {
      campaign_id: campaign.id,
      channel: "email",
      recipients: [
        { employee_id: "ali", preview_payload: { subject: "Record update", body_copy: "Hi Ali, your record is ready." } },
        { employee_id: "arun", preview_payload: { subject: "Record update", body_copy: "Hi Arun, your record is ready." } },
      ],
    };
    const fetcher = vi.fn(async () => Response.json(preview));
    vi.stubGlobal("fetch", fetcher);
    vi.stubGlobal("document", { cookie: "breachsim_csrf=synthetic-csrf" });

    await expect(getCampaignContentPreview("synthetic-session-token", campaign.id)).resolves.toEqual(preview);
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/campaigns\/campaign-preview\/preview$/);
    expect(init.method ?? "GET").toBe("GET");
    expect(init.body).toBeUndefined();
    expect(init.credentials).toBe("include");
    expect(new Headers(init.headers).get("Content-Type")).toBeNull();
    expect(new Headers(init.headers).get("X-CSRF-Token")).toBeNull();
    expect(url).not.toMatch(/launch-sandbox|\/runs|\/deliver|\/public\/|\?token=/);
    expect(url).not.toContain("synthetic-session-token");
  });

  it("surfaces a refused preview without falling back to a send or sandbox launch", async () => {
    const fetcher = vi.fn(async () => Response.json({ detail: "Insufficient permissions" }, { status: 403 }));
    vi.stubGlobal("fetch", fetcher);

    await expect(getCampaignContentPreview("", campaign.id)).rejects.toMatchObject({
      status: 403, message: "Insufficient permissions",
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/campaigns\/campaign-preview\/preview$/), expect.not.objectContaining({ method: "POST" }));
  });
});

describe("pre-approval recipient content panel", () => {
  const ali: Employee = {
    id: "employee-ali", employee_id: "1", full_name: "Ali Khan", email: "ali@example.test",
    phone: "+923001234501", role_title: "Analyst", department_name: "Finance",
    training_preferences: [], consent_status: "consented", risk_score: 0, status: "active",
  };
  const arun: Employee = {
    ...ali, id: "employee-arun", employee_id: "2", full_name: "Arun Lal", email: "arun@example.test",
    phone: "+923001234502", department_name: "Engineering",
  };
  const preview: CampaignContentPreview = {
    campaign_id: campaign.id,
    channel: "email",
    recipients: [ali, arun].map((employee) => ({
      employee_id: employee.id,
      preview_payload: {
        subject: "Record update", body_copy: "Hi {{first_name}},\nYour {{department}} record is ready.",
        cta_text: "Review update",
      },
    })),
  };

  it("shows the recipient selector and first recipient copy without fetching, sending, or changing input", () => {
    const fetcher = vi.fn();
    const onCopy = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    const before = structuredClone(preview);
    const markup = renderToStaticMarkup(createElement(CampaignContentPreviewPanel, {
      preview, employees: [ali, arun], organizationName: "BreachSim", onCopy,
    }));

    expect(markup).toContain("Recipient preview");
    expect(markup).toContain("Preview recipient");
    expect(markup).toContain(ali.full_name);
    expect(markup).toContain(arun.full_name);
    expect(markup).toContain(ali.email);
    expect(markup).toContain(arun.email);
    expect(markup).toContain("Hi Ali,");
    expect(markup).toContain("Your Finance record is ready.");
    expect(markup).not.toContain("Hi Arun,");
    expect(markup).not.toContain("{{first_name}}");
    expect(markup).not.toContain("href=");
    expect(markup).not.toContain("Tracking link");
    expect(markup).toContain("Previewing does not send messages or record activity");
    expect(markup).toContain("Personalized links and QR codes are created at launch");
    expect(markup).not.toContain("content-preview-employee-ali");
    expect(fetcher).not.toHaveBeenCalled();
    expect(onCopy).not.toHaveBeenCalled();
    expect(preview).toEqual(before);
  });

  it("renders QR text before launch without a scan URL, tracking link, or remotely loaded QR image", () => {
    const qrPreview: CampaignContentPreview = {
      ...preview, channel: "qr",
      recipients: preview.recipients.map((recipient) => ({
        employee_id: recipient.employee_id,
        preview_payload: {
          email_subject: "Record update", email_body: "Hi {{first_name}},\nYour record is ready.",
          cta_text: "Review update",
        },
      })),
    };
    const before = structuredClone(qrPreview);
    const markup = renderToStaticMarkup(createElement(CampaignContentPreviewPanel, {
      preview: qrPreview, employees: [ali, arun], organizationName: "BreachSim", onCopy: vi.fn(),
    }));

    expect(markup).toContain("Hi Ali,");
    expect(markup).not.toContain("Dear User");
    expect(markup).not.toContain("href=");
    expect(markup).not.toContain("<img");
    expect(markup).not.toContain("Scan URL");
    expect(markup).not.toContain("Landing URL");
    expect(markup).not.toContain("https://");
    expect(qrPreview).toEqual(before);
  });

  it("explains an empty recipient list without inventing a delivery or rendering a selector", () => {
    const markup = renderToStaticMarkup(createElement(CampaignContentPreviewPanel, {
      preview: { ...preview, recipients: [] }, employees: [ali, arun], onCopy: vi.fn(),
    }));
    expect(markup).toContain("No eligible recipients are available for this campaign");
    expect(markup).not.toContain("Preview recipient");
    expect(markup).not.toContain("Hi Ali,");
    expect(markup).not.toContain("href=");
  });
});
