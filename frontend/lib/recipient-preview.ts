import type { DeliveryAttempt, Employee } from "@/lib/client-api";

const COPY_FIELDS = [
  "subject", "body_text", "body_copy", "cta_text", "landing_page_copy",
  "email_subject", "email_body", "poster_title", "poster_body", "message_text",
] as const;

/** Render a display copy only. Stored templates and per-recipient links stay untouched. */
export function personalizePreviewPayload(
  payload: DeliveryAttempt["preview_payload"],
  employee?: Employee,
  organizationName?: string,
  channel = "email",
): DeliveryAttempt["preview_payload"] {
  const preview = { ...payload };
  if (!employee) return preview;
  const firstName = employee.full_name.trim().split(/\s+/)[0] || "Colleague";
  const replacements: Record<string, string> = {
    "{{first_name}}": firstName,
    "{{full_name}}": employee.full_name,
    "{{department}}": employee.department_name || "your department",
  };
  if (organizationName) replacements["{{company_name}}"] = organizationName;
  for (const field of COPY_FIELDS) {
    const value = preview[field];
    if (typeof value !== "string") continue;
    preview[field] = Object.entries(replacements).reduce(
      (copy, [placeholder, replacement]) => copy.split(placeholder).join(replacement), value,
    );
  }
  preview.recipient_name = employee.full_name;
  preview.recipient ??= channel === "sms" ? employee.phone : employee.email;
  return preview;
}
