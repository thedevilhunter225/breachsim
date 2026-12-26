import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import TrainingPage from "@/app/training/[token]/page";
import * as api from "@/lib/api";
import { revealForDecision, TrainingSimulator } from "./training-simulator";

afterEach(() => vi.restoreAllMocks());

describe("assessment-only campaign landing", () => {
  it("routes an older live SMS link through its scoring entry once", async () => {
    const token = "synthetic-sms-token";
    vi.spyOn(api, "getTrainingToken").mockResolvedValue({
      token, landing_type: "sms", training_banner: "", assessment_only: false,
      assessment_entry_path: null, entry_redirect_path: `/s/${token}`, sandbox_preview: false,
    });
    const params = Promise.resolve({ token });
    await expect(TrainingPage({ params, searchParams: Promise.resolve({}) })).rejects.toMatchObject({
      digest: expect.stringContaining(`;/s/${token};`),
    });
    const html = renderToStaticMarkup(await TrainingPage({ params, searchParams: Promise.resolve({ entry: "sms" }) }));
    expect(html).toContain("Mobile verification");
  });

  it("shows an expired-link message without mounting the simulator", async () => {
    const token = "expired-training-token";
    vi.spyOn(api, "getTrainingToken").mockResolvedValue({
      token, landing_type: "sms", training_banner: "", assessment_only: false,
      assessment_entry_path: null, sandbox_preview: true, unavailable: true,
    });
    const html = renderToStaticMarkup(await TrainingPage({ params: Promise.resolve({ token }), searchParams: Promise.resolve({}) }));
    expect(html).toContain("This link is no longer active");
    expect(html).not.toContain("Event timeline");
  });

  it.each([false, true])("renders a receipt for sandbox=%s without mounting the simulator", async (sandbox) => {
    const token = "test-exercise-token";
    vi.spyOn(api, "getTrainingToken").mockResolvedValue({
      token, landing_type: "email", training_banner: "", assessment_only: true, sandbox_preview: sandbox,
      assessment_entry_path: sandbox ? `/l/${token}` : null,
    });
    const html = renderToStaticMarkup(await TrainingPage({ params: Promise.resolve({ token }), searchParams: Promise.resolve({}) }));
    expect(html).toContain(sandbox ? "Campaign preview" : "Phishing simulation");
    expect(html).toContain(sandbox ? "no effect on employee risk scores" : "measures interaction");
    expect(html).toContain('href="/legal/privacy"');
    expect(html.includes(`/employee-portal#t=${token}`)).toBe(!sandbox);
    expect(html).not.toContain("Event timeline");
    expect(html).not.toContain("<button");
    expect(html).not.toContain("<form");
  });

  it.each([["email", "l"], ["qr", "q"]])("uses the validated %s entry route just once for older live links", async (channel, route) => {
    const token = "test-exercise-token";
    const entryPath = `/${route}/${token}`;
    vi.spyOn(api, "getTrainingToken").mockResolvedValue({
      token, landing_type: channel, training_banner: "", assessment_only: true, sandbox_preview: false, assessment_entry_path: entryPath,
    });
    const params = Promise.resolve({ token });
    await expect(TrainingPage({ params, searchParams: Promise.resolve({}) })).rejects.toMatchObject({
      digest: expect.stringContaining(`;${entryPath};`),
    });
    const html = renderToStaticMarkup(await TrainingPage({ params, searchParams: Promise.resolve({ entry: channel }) }));
    expect(html).toContain("Phishing simulation");
  });
});

describe("training landing privacy", () => {
  it("offers behavior choices without accepting credentials or verification codes", () => {
    const html = renderToStaticMarkup(
      <TrainingSimulator
        token="synthetic-training-token"
        landing={{ landing_type: "email", campaign_name: "Synthetic example" }}
      />,
    );

    expect(html).toContain("I would provide details");
    expect(html).toContain("Verify independently");
    expect(html).toContain("Report suspicious");
    expect(html).not.toContain('type="password"');
    expect(html).not.toContain("Verification code");
    expect(html).not.toContain('name="email"');
  });

  it("shows the recorded result instead of the choices when the link was already answered", () => {
    const html = renderToStaticMarkup(
      <TrainingSimulator
        token="synthetic-training-token"
        landing={{
          landing_type: "email",
          campaign_name: "Synthetic example",
          recorded_decision: { event_type: "clicked_report", occurred_at: "2026-10-21T15:00:00Z" },
        }}
      />,
    );

    expect(html).toContain("Good response: you reported it");
    expect(html).not.toContain("I would provide details");
    expect(html).toContain("/employee-portal#t=synthetic-training-token");
  });

  it("maps recorded answers to their result", () => {
    expect(revealForDecision("submitted_form_boolean")).toBe("submit");
    expect(revealForDecision("marked_spam")).toBe("report");
    expect(revealForDecision("verified_out_of_band")).toBe("verify");
    expect(revealForDecision(undefined)).toBe("none");
  });
});
