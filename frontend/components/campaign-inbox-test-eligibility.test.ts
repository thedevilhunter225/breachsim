import { describe, expect, it } from "vitest";

import { supportsInboxTest } from "@/components/campaigns-console";
import type { Campaign } from "@/lib/client-api";

const campaign: Campaign = {
  id: "campaign",
  name: "Employee campaign",
  channel: "email",
  campaign_type: "one_time",
  status: "approved",
  sandbox_mode: false,
  approved_by_user_id: "administrator",
  requires_second_approval: false,
  throttling_per_hour: 25,
  learning_objective: "Recognize suspicious messages.",
  target_filters: {},
  target_count: 1,
  scenario_count: 1,
};

describe("dedicated inbox-test eligibility", () => {
  it.each(["email", "qr"])("never opens a fixed-inbox practice panel for a live %s campaign", (channel) => {
    for (const status of ["draft", "pending_approval", "approved", "scheduled", "active", "completed"]) {
      expect(supportsInboxTest({ ...campaign, channel, status })).toBe(false);
    }
  });

  it.each(["approved", "scheduled", "active"])("retains an explicit approved preview-only %s inbox test", (status) => {
    expect(supportsInboxTest({ ...campaign, sandbox_mode: true, status })).toBe(true);
  });

  it.each(["draft", "pending_approval", "completed"])("hides the practice panel on a %s campaign", (status) => {
    expect(supportsInboxTest({ ...campaign, sandbox_mode: true, status })).toBe(false);
  });

  it("requires administrator approval even for a preview-only campaign", () => {
    expect(supportsInboxTest({ ...campaign, sandbox_mode: true, approved_by_user_id: null })).toBe(false);
  });

  it.each(["sms", "vishing", "deepfake"])("does not offer Email/QR inbox tests for %s", (channel) => {
    expect(supportsInboxTest({ ...campaign, sandbox_mode: true, channel })).toBe(false);
  });
});
