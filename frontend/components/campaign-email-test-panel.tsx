"use client";

import { ChevronDown, Copy, ExternalLink, Loader2, RefreshCw, Send } from "lucide-react";
import { useEffect, useState } from "react";

import {
  ApiError, getCampaignEmailTestPreview, getInboxTestResult, sendCampaignEmailTest,
  type CampaignEmailTestPreview, type InboxTestResult,
} from "@/lib/client-api";

export function CampaignEmailTestPanel({
  token, campaignId, isQr, initiallyOpen, canSend, onCopy,
}: {
  token: string;
  campaignId: string;
  isQr: boolean;
  initiallyOpen: boolean;
  canSend: boolean;
  onCopy: (url: string) => void;
}) {
  const [open, setOpen] = useState(initiallyOpen);
  const [preview, setPreview] = useState<CampaignEmailTestPreview | null>(null);
  const [loadError, setLoadError] = useState("");
  const [revision, setRevision] = useState(0);
  const [scoreRevision, setScoreRevision] = useState(0);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState<{ error: boolean; text: string } | null>(null);

  useEffect(() => {
    if (!open || !canSend) return;
    let current = true;
    setPreview(null);
    setLoadError("");
    void getCampaignEmailTestPreview(token, campaignId).then(
      (message) => { if (current) setPreview(message); },
      (error: unknown) => { if (current) setLoadError(error instanceof Error ? error.message : "Could not load the test message."); },
    );
    return () => { current = false; };
  }, [token, campaignId, open, revision, canSend]);

  async function sendTest() {
    if (!preview || sending) return;
    setSending(true);
    setNotice(null);
    try {
      await sendCampaignEmailTest(token, campaignId, preview.preview_id);
      setNotice({ error: false, text: `The mail server accepted the test for ${preview.recipient}.` });
      setScoreRevision((current) => current + 1);
    } catch (error) {
      if (error instanceof ApiError && error.status === 412) {
        setPreview(null);
        setNotice({ error: true, text: "The message changed. Review the updated preview before sending." });
        setRevision((value) => value + 1);
      } else {
        setNotice({ error: true, text: error instanceof Error ? error.message : "Could not confirm the test send." });
      }
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="border-b border-line bg-surface-muted p-5">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={`inbox-test-${campaignId}`}
        className="flex w-full items-center justify-between text-left text-sm font-semibold text-ink"
        disabled={sending}
        onClick={() => { setOpen(!open); setPreview(null); setLoadError(""); setNotice(null); }}
      >
        {canSend ? "Inbox test preview and practice score" : "Inbox test practice score"}
        <ChevronDown size={16} aria-hidden="true" className={open ? "rotate-180" : undefined} />
      </button>
      <div id={`inbox-test-${campaignId}`} hidden={!open}>
        {open && (
          <div className="mt-3 space-y-3">
            {notice && <p role={notice.error ? "alert" : "status"} className={notice.error ? "text-sm text-breach" : "text-sm text-signal"}>{notice.text}</p>}
            {canSend && (loadError ? (
              <div className="space-y-2">
                <p role="alert" className="text-sm text-breach">{loadError}</p>
                <button type="button" className="btn-secondary btn-sm" onClick={() => setRevision((value) => value + 1)}>Retry preview</button>
              </div>
            ) : preview ? (
              <>
                <InboxTestMessage preview={preview} isQr={isQr} onCopy={onCopy} />
                <button type="button" className="btn-primary btn-sm" disabled={sending} onClick={() => void sendTest()}>
                  {sending ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />}
                  {isQr ? "Send QR test" : "Send email test"}
                </button>
              </>
            ) : <p role="status" className="text-sm text-muted">Loading test message…</p>)}
            <PracticeResult token={token} campaignId={campaignId} revision={scoreRevision} />
          </div>
        )}
      </div>
    </section>
  );
}

function PracticeResult({ token, campaignId, revision }: { token: string; campaignId: string; revision: number }) {
  const [result, setResult] = useState<InboxTestResult | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let current = true;
    setResult(null);
    setError("");
    void getInboxTestResult(token, campaignId).then(
      (value) => { if (current) setResult(value); },
      () => { if (current) setError("Could not load the practice score."); },
    );
    return () => { current = false; };
  }, [token, campaignId, refresh, revision]);

  return (
    <div className="flex flex-wrap items-start justify-between gap-2 border-t border-line pt-3 text-sm">
      <div>
        <h4 className="font-semibold text-ink">Latest inbox practice score</h4>
        <p role="status" className="mt-1 text-muted">
          {error || (result ? inboxResultLabel(result) : "Loading result…")}
        </p>
      </div>
      <button type="button" className="btn-ghost btn-sm" disabled={!result && !error} onClick={() => setRefresh((value) => value + 1)}>
        <RefreshCw size={12} aria-hidden="true" /> Refresh score
      </button>
    </div>
  );
}

export function inboxResultLabel(result: InboxTestResult): string {
  switch (result.status) {
    case "scored": return `${result.points} practice points`;
    case "pending": return "Awaiting confirmation from the test inbox";
    case "expired": return "Test link expired before confirmation";
    case "not_sent": return "No practice test sent yet";
  }
}

export function InboxTestMessage({ preview, isQr, onCopy }: {
  preview: CampaignEmailTestPreview;
  isQr: boolean;
  onCopy: (url: string) => void;
}) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">The delivered link includes a code for recording a practice score. Employee risk scores come from live campaign links.</p>
      <div className="overflow-hidden rounded-xl border border-line bg-surface">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 px-4 py-3 text-sm">
          <dt className="text-muted">From</dt>
          <dd className="break-words text-ink">{preview.sender_name} &lt;{preview.sender_email}&gt;</dd>
          <dt className="text-muted">To</dt>
          <dd className="break-words text-ink">{preview.recipient}</dd>
          <dt className="text-muted">Subject</dt>
          <dd className="break-words font-semibold text-ink">{preview.subject}</dd>
        </dl>
        <iframe
          title={isQr ? "QR test email body" : "Test email body"}
          className={`block w-full border-0 border-t border-line bg-white [color-scheme:light] ${isQr ? "h-[34rem]" : "h-64"}`}
          sandbox="allow-popups allow-popups-to-escape-sandbox"
          referrerPolicy="no-referrer"
          srcDoc={preview.html_body}
        />
      </div>
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
        <span className="font-medium text-muted">Landing page</span>
        <a href={preview.cta_url} target="_blank" rel="noopener noreferrer" className="min-w-0 break-all text-brand-600 underline">
          {preview.cta_url}<ExternalLink size={11} className="ml-1 inline" aria-hidden="true" />
        </a>
        <button type="button" className="btn-ghost btn-sm" onClick={() => onCopy(preview.cta_url)} aria-label="Copy test landing page link">
          <Copy size={12} aria-hidden="true" /> Copy
        </button>
      </div>
    </div>
  );
}
