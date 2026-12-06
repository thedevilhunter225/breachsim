import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { confirmInboxTest, getCampaignEmailTestPreview, getInboxTestResult, sendCampaignEmailTest, type CampaignEmailTestPreview } from "@/lib/client-api";
import { CampaignEmailTestPanel, InboxTestMessage, inboxResultLabel } from "./campaign-email-test-panel";
import { InboxTestConfirmation } from "./inbox-test-confirmation";

const preview: CampaignEmailTestPreview = {
  sender_name: "Training team",
  sender_email: "training@example.test",
  recipient: "reader@example.test",
  subject: "[BreachSim Test] Invoice/payment approval",
  body_text: "This is a BreachSim email delivery test.",
  cta_text: "Open test page",
  cta_url: "https://example.test/test/confirmation",
  html_body: '<html><body><p>This is a BreachSim email delivery test.</p><a href="https://example.test/test/confirmation">Open test page</a></body></html>',
  content_source: "delivery_check",
  preview_id: "a".repeat(64),
};

afterEach(() => vi.unstubAllGlobals());

describe("campaign inbox test preview", () => {
  it("renders the delivery envelope, complete server HTML, and the actual landing URL", () => {
    const html = renderToStaticMarkup(<InboxTestMessage preview={preview} isQr={false} onCopy={vi.fn()} />);
    expect(html).toContain("Training team &lt;training@example.test&gt;");
    expect(html).toContain(preview.recipient);
    expect(html).toContain(preview.subject);
    const escapedMail = preview.html_body.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    expect(html).toContain(`srcDoc="${escapedMail}"`);
    expect(html).toContain(`href="${preview.cta_url}"`);
    expect(html).not.toContain("workflow.local");
    expect(html).toContain("Employee risk scores come from live campaign links");
  });

  it("shows the QR body and identifies a standard delivery check", () => {
    const qrPreview = { ...preview, html_body: '<table aria-label="QR code"></table>' };
    const html = renderToStaticMarkup(<InboxTestMessage preview={qrPreview} isQr onCopy={vi.fn()} />);
    expect(html).toContain("recording a practice score");
    expect(html).toContain("QR test email body");
    expect(html).toContain("&lt;table aria-label=&quot;QR code&quot;&gt;");
  });

  it("offers sending only after a preview has loaded", () => {
    const html = renderToStaticMarkup(<CampaignEmailTestPanel token="" campaignId="example" initiallyOpen canSend isQr={false} onCopy={vi.fn()} />);
    expect(html).toContain("Loading test message");
    expect(html).not.toContain("Send email test");
  });

  it("retains a read-only, refreshable practice result on completed campaign cards", () => {
    const html = renderToStaticMarkup(<CampaignEmailTestPanel token="" campaignId="done" initiallyOpen canSend={false} isQr={false} onCopy={vi.fn()} />);
    expect(html).toContain("Latest inbox practice score");
    expect(html).toContain("Refresh score");
    expect(html).not.toContain("Send email test");
    expect(html).not.toContain("Loading test message");
    expect(inboxResultLabel({ status: "scored", points: 0, channel: "qr", sent_at: null, confirmed_at: null, expires_at: null })).toBe("0 practice points");
  });

  it("keeps public page loads and result reads separate from explicit score confirmation", async () => {
    const fetcher = vi.fn(async () => Response.json({ status: "scored", points: 20 }));
    vi.stubGlobal("fetch", fetcher);
    expect(renderToStaticMarkup(<InboxTestConfirmation />)).toContain("You can close this page");
    expect(fetcher).not.toHaveBeenCalled();
    await getInboxTestResult("", "example");
    expect(fetcher).toHaveBeenLastCalledWith(expect.stringMatching(/\/campaigns\/example\/test-email\/result$/), expect.not.objectContaining({ method: "POST" }));
    await confirmInboxTest("synthetic-practice-token");
    expect(fetcher).toHaveBeenLastCalledWith(expect.stringMatching(/\/public\/inbox-test\/confirm$/), expect.objectContaining({
      method: "POST", credentials: "omit", body: '{"token":"synthetic-practice-token"}',
    }));
  });

  it("loads the campaign preview without sending and submits the reviewed version", async () => {
    const fetcher = vi.fn(async () => Response.json(preview));
    vi.stubGlobal("fetch", fetcher);
    await getCampaignEmailTestPreview("", "example");
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenLastCalledWith(expect.stringMatching(/\/campaigns\/example\/test-email\/preview$/), expect.not.objectContaining({ method: "POST" }));
    fetcher.mockImplementationOnce(async () => new Response('{"detail":"changed"}', { status: 412 }));
    await expect(sendCampaignEmailTest("", "example", preview.preview_id)).rejects.toMatchObject({ status: 412 });
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher).toHaveBeenLastCalledWith(expect.stringMatching(/\/campaigns\/example\/test-email$/), expect.objectContaining({
      method: "POST",
      headers: new Headers({ "Content-Type": "application/json", "If-Match": `"${preview.preview_id}"` }),
    }));
  });
});
