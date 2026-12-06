import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { AttemptPreview } from "@/components/campaigns-console";
import { SmtpCredentialField } from "@/components/enterprise-setup-console";
import type { DeliveryAttempt } from "@/lib/client-api";

it.each(["email", "qr"])("renders the scored %s verification message from the delivery snapshot", (channel) => {
  const attempt: DeliveryAttempt = {
    id: "attempt", campaign_id: "campaign", employee_id: "employee", channel, status: "accepted",
    sandbox_mode: false, retry_count: 0,
    preview_payload: {
      provider: "business_smtp", sender_email: "training@example.test",
      subject: "Verification", body_text: "A labeled verification message.", cta_text: "Open exercise",
      landing_hostname: "training.example.test", body_copy: "Other scenario content",
    },
  };
  const html = renderToStaticMarkup(<AttemptPreview attempt={attempt} onCopy={() => {}} />);
  expect(html).toContain("training@example.test");
  expect(html).toContain("A labeled verification message.");
  expect(html).toContain("Open exercise");
  expect(html).toContain("training.example.test");
  expect(html).not.toContain("Other scenario content");
});

it("requests a private mailbox password only for an encrypted-password deployment", () => {
  const local = renderToStaticMarkup(<SmtpCredentialField mode="encrypted_password" onRetry={() => {}} />);
  const production = renderToStaticMarkup(<SmtpCredentialField mode="key_vault" onRetry={() => {}} />);
  const pending = renderToStaticMarkup(<SmtpCredentialField onRetry={() => {}} />);
  expect(local).toContain('type="password"');
  expect(production).toContain("Azure Key Vault secret name");
  expect(production).not.toContain("smtp_password");
  expect(pending).toContain("Load credential settings");
  expect(pending).not.toContain("smtp_password");
});
