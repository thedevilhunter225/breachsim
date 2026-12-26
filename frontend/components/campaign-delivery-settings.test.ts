import { describe, expect, it } from "vitest";

import { campaignDeliverySettings } from "@/components/campaigns-console";

describe("campaign delivery without a mode checkbox", () => {
  it.each(["email", "qr"])("prepares %s drafts for explicit launch using the selected sender", (channel) => {
    expect(campaignDeliverySettings(channel, "landing", "sender")).toEqual({
      sandbox_mode: false,
      landing_domain_id: "landing",
      email_connection_id: "sender",
    });
  });

  it("does not route SMS through an email connection left over from another channel", () => {
    expect(campaignDeliverySettings("sms", "old-landing", "old-sender")).toEqual({
      sandbox_mode: false,
      landing_domain_id: null,
      email_connection_id: null,
    });
  });

  it.each(["vishing", "deepfake"])("keeps %s inside the browser", (channel) => {
    expect(campaignDeliverySettings(channel, "old-landing", "old-sender")).toEqual({
      sandbox_mode: true,
      landing_domain_id: null,
      email_connection_id: null,
    });
  });

  it("does not invent sender or landing configuration", () => {
    expect(campaignDeliverySettings("email", "", "")).toEqual({
      sandbox_mode: false,
      landing_domain_id: null,
      email_connection_id: null,
    });
  });
});
