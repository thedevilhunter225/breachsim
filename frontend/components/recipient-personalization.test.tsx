import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AttemptPreview, RecipientAttemptPreviews } from "@/components/campaigns-console";
import type { DeliveryAttempt, Employee } from "@/lib/client-api";
import { personalizePreviewPayload } from "@/lib/recipient-preview";

const ali: Employee = {
  id: "employee-ali", employee_id: "1", full_name: "Ali Khan", email: "ali@example.test",
  phone: "+923001234501", role_title: "Analyst", department_name: "Finance",
  training_preferences: [], consent_status: "consented", risk_score: 0, status: "active",
};

const arun: Employee = {
  ...ali, id: "employee-arun", employee_id: "2", full_name: "Arun Lal", email: "arun@example.test",
  phone: "+923001234502", department_name: "Engineering",
};

function makeAttempt(employee: Employee, payload: DeliveryAttempt["preview_payload"] = {}): DeliveryAttempt {
  return {
    id: `attempt-${employee.id}`, campaign_id: "campaign", employee_id: employee.id,
    channel: "email", status: "preview", sandbox_mode: false, retry_count: 0,
    preview_payload: {
      subject: "Update for {{first_name}}", body_copy: "Hi {{first_name}},\nYour record is ready.",
      cta_text: "Review update", preview_url: `https://example.test/training/synthetic-${employee.id}`,
      ...payload,
    },
  };
}

afterEach(() => vi.unstubAllGlobals());

describe("recipient-local preview personalization", () => {
  it("uses the same template for Ali and Arun without changing the saved template", () => {
    const payload = Object.freeze({
      subject: "Update for {{first_name}}",
      body_copy: "Hi {{first_name}},\n{{full_name}} in {{department}} at {{company_name}} has an update.",
    });
    const aliPayload = personalizePreviewPayload(payload, ali, "BreachSim");
    const arunPayload = personalizePreviewPayload(payload, arun, "BreachSim");

    expect(aliPayload.subject).toBe("Update for Ali");
    expect(arunPayload.subject).toBe("Update for Arun");
    expect(aliPayload.body_copy).toBe("Hi Ali,\nAli Khan in Finance at BreachSim has an update.");
    expect(arunPayload.body_copy).toBe("Hi Arun,\nArun Lal in Engineering at BreachSim has an update.");
    expect(payload.body_copy).toContain("{{first_name}}");
    expect(aliPayload).not.toBe(payload);
    expect(arunPayload).not.toBe(payload);
  });

  it.each([
    "subject", "body_text", "body_copy", "cta_text", "landing_page_copy", "email_subject",
    "email_body", "poster_title", "poster_body", "message_text",
  ])("personalizes the %s display field", (field) => {
    const payload = { [field]: "{{first_name}} | {{full_name}} | {{department}} | {{company_name}}" };
    const result = personalizePreviewPayload(payload, ali, "BreachSim");
    expect(result[field]).toBe("Ali | Ali Khan | Finance | BreachSim");
    expect(payload[field]).toContain("{{first_name}}");
  });

  it("keeps tracking URLs, QR image data, identifiers, and unknown fields untouched", () => {
    const payload = {
      body_copy: "Hi {{first_name}},",
      preview_url: "https://example.test/training/synthetic-ali?literal={{first_name}}",
      scan_url: "https://example.test/q/synthetic-ali?literal={{full_name}}",
      qr_image_data_url: "data:image/svg+xml,synthetic-{{first_name}}",
      landing_hostname: "{{company_name}}.example.test",
      source_employee_id: "employee-ali",
      diagnostic: "{{first_name}} is not a display field",
    };
    const before = structuredClone(payload);
    const result = personalizePreviewPayload(payload, ali, "BreachSim");
    for (const key of ["preview_url", "scan_url", "qr_image_data_url", "landing_hostname", "source_employee_id", "diagnostic"] as const) {
      expect(result[key]).toBe(payload[key]);
    }
    expect(payload).toEqual(before);
  });

  it("sets the selected recipient address using the channel without sharing the wrong contact", () => {
    const payload = { body_copy: "Hi {{first_name}}," };
    expect(personalizePreviewPayload(payload, ali, "BreachSim").recipient).toBe(ali.email);
    expect(personalizePreviewPayload(payload, ali, "BreachSim", "sms").recipient).toBe(ali.phone);
    expect(personalizePreviewPayload(payload, ali, "BreachSim", "qr").recipient).toBe(ali.email);
    expect(personalizePreviewPayload(payload, ali, "BreachSim").recipient_name).toBe(ali.full_name);
    expect(payload).not.toHaveProperty("recipient");
  });

  it("preserves a recorded recipient address after the directory contact changes", () => {
    const emailPayload = { body_copy: "Hi {{first_name}},", recipient: "recorded@example.test" };
    const smsPayload = { message_text: "Hi {{first_name}},", recipient: "+923001111111" };
    expect(personalizePreviewPayload(emailPayload, ali, "BreachSim").recipient).toBe(emailPayload.recipient);
    expect(personalizePreviewPayload(smsPayload, ali, "BreachSim", "sms").recipient).toBe(smsPayload.recipient);
    const markup = renderToStaticMarkup(<AttemptPreview attempt={makeAttempt(ali, emailPayload)} employee={ali} onCopy={vi.fn()} />);
    expect(markup).toContain(emailPayload.recipient);
    expect(markup).not.toContain(ali.email);
  });
});

describe("recipient-aware campaign previews", () => {
  it("renders each employee's name and own tracking link from the same scenario", () => {
    const aliAttempt = makeAttempt(ali);
    const arunAttempt = makeAttempt(arun);
    const aliMarkup = renderToStaticMarkup(<AttemptPreview attempt={aliAttempt} employee={ali} organizationName="BreachSim" onCopy={vi.fn()} />);
    const arunMarkup = renderToStaticMarkup(<AttemptPreview attempt={arunAttempt} employee={arun} organizationName="BreachSim" onCopy={vi.fn()} />);
    expect(aliMarkup).toContain("Hi Ali,");
    expect(aliMarkup).toContain(ali.email);
    expect(aliMarkup).toContain(aliAttempt.preview_payload.preview_url);
    expect(aliMarkup).not.toContain("Hi Arun,");
    expect(arunMarkup).toContain("Hi Arun,");
    expect(arunMarkup).toContain(arun.email);
    expect(arunMarkup).toContain(arunAttempt.preview_payload.preview_url);
    expect(arunMarkup).not.toContain(aliAttempt.preview_payload.preview_url);
    expect(aliAttempt.preview_payload.body_copy).toContain("{{first_name}}");
    expect(arunAttempt.preview_payload.body_copy).toContain("{{first_name}}");
  });

  it("does not insert another employee's name when the attempt belongs to someone else", () => {
    const markup = renderToStaticMarkup(<AttemptPreview attempt={makeAttempt(ali)} employee={arun} organizationName="BreachSim" onCopy={vi.fn()} />);
    expect(markup).not.toContain(arun.full_name);
    expect(markup).not.toContain(arun.email);
    expect(markup).not.toContain("Hi Arun,");
  });

  it("does not add employee identity or token links to a read-only preview", () => {
    const attempt = makeAttempt(ali);
    const markup = renderToStaticMarkup(<AttemptPreview attempt={attempt} employee={ali} organizationName="BreachSim" showLinks={false} onCopy={vi.fn()} />);
    expect(markup).not.toContain(ali.full_name);
    expect(markup).not.toContain(ali.email);
    expect(markup).not.toContain("Hi Ali,");
    expect(markup).not.toContain(attempt.preview_payload.preview_url);
  });

  it("escapes an employee name as text instead of executing markup", () => {
    const employee = { ...ali, full_name: '<img/src=x/onerror="alert(1)">' };
    const markup = renderToStaticMarkup(<AttemptPreview attempt={makeAttempt(employee)} employee={employee} organizationName="BreachSim" onCopy={vi.fn()} />);
    expect(markup).toContain("&lt;img/src=x/onerror=&quot;alert(1)&quot;&gt;");
    expect(markup).not.toContain('<img/src=x/onerror="alert(1)">');
    expect(markup).not.toContain("dangerouslySetInnerHTML");
  });

  it("offers a per-recipient selector without sending or fetching messages", () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    const aliAttempt = makeAttempt(ali);
    const arunAttempt = makeAttempt(arun);
    const markup = renderToStaticMarkup(<RecipientAttemptPreviews attempts={[aliAttempt, arunAttempt]} employees={[ali, arun]} organizationName="BreachSim" onCopy={vi.fn()} showLinks />);
    expect(markup).toContain("Preview recipient");
    expect(markup).toContain(ali.full_name);
    expect(markup).toContain(arun.full_name);
    expect(markup).toContain(ali.email);
    expect(markup).toContain(arun.email);
    expect(markup).toContain("Hi Ali,");
    expect(markup).not.toContain("Hi Arun,");
    expect(markup).toContain(aliAttempt.preview_payload.preview_url);
    expect(markup).not.toContain(arunAttempt.preview_payload.preview_url);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("does not repeat a selector option when one employee has multiple attempts", () => {
    const first = makeAttempt(ali);
    const repeated = { ...makeAttempt(ali), id: "second-ali-attempt" };
    const markup = renderToStaticMarkup(<RecipientAttemptPreviews attempts={[first, repeated, makeAttempt(arun)]} employees={[ali, arun]} organizationName="BreachSim" onCopy={vi.fn()} showLinks />);
    expect(markup.match(/<option\b/g)).toHaveLength(2);
  });

  it("does not show a recipient selector or employee identity to a read-only viewer", () => {
    const markup = renderToStaticMarkup(<RecipientAttemptPreviews attempts={[makeAttempt(ali), makeAttempt(arun)]} employees={[ali, arun]} organizationName="BreachSim" onCopy={vi.fn()} showLinks={false} />);
    expect(markup).not.toContain("Preview recipient");
    for (const employee of [ali, arun]) {
      expect(markup).not.toContain(employee.full_name);
      expect(markup).not.toContain(employee.email);
      expect(markup).not.toContain(`Hi ${employee.full_name.split(" ")[0]},`);
    }
  });

  it("personalizes QR copy without injecting a generic or duplicate greeting", () => {
    const attempt = {
      ...makeAttempt(ali, {
        email_subject: "Update for {{first_name}}", email_body: "Hi {{first_name}},\nYour record is ready.",
        poster_title: "Update for {{first_name}}", poster_body: "Hi {{first_name}},\nYour record is ready.",
        scan_url: "https://example.test/q/synthetic-ali",
      }),
      channel: "qr",
    };
    const markup = renderToStaticMarkup(<AttemptPreview attempt={attempt} employee={ali} organizationName="BreachSim" onCopy={vi.fn()} />);
    expect(markup).toContain("Hi Ali,");
    expect(markup.match(/Hi Ali,/g)).toHaveLength(1);
    expect(markup).not.toContain("Dear User");
    expect(markup).not.toContain("Dear Ali");
    expect(markup).toContain(attempt.preview_payload.scan_url);
    expect(attempt.preview_payload.email_body).toContain("{{first_name}}");
  });
});
