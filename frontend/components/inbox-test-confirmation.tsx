"use client";

import { useEffect, useState } from "react";
import { ApiError, confirmInboxTest } from "@/lib/client-api";

export function InboxTestConfirmation() {
  const [receipt, setReceipt] = useState<string | null>(null);
  const [points, setPoints] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    function readReceipt() {
      setReceipt(new URLSearchParams(window.location.hash.slice(1)).get("test"));
      setError("");
      setPoints(null);
    }
    readReceipt();
    window.addEventListener("hashchange", readReceipt);
    return () => window.removeEventListener("hashchange", readReceipt);
  }, []);

  async function confirm() {
    if (!receipt || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await confirmInboxTest(receipt);
      setPoints(result.points);
      window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
      setReceipt(null);
    } catch (reason) {
      if (reason instanceof ApiError && [404, 410, 422].includes(reason.status)) {
        setReceipt(null);
        setError("This test link has expired or is invalid. Open the latest inbox test email.");
      } else {
        setError("Could not confirm the practice score. Please try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 space-y-4">
      {error && <p role="alert" className="text-sm text-breach">{error}</p>}
      {points !== null ? (
        <p role="status" className="text-ink">Recorded a practice score of <strong>{points} points</strong>.</p>
      ) : receipt ? (
        <>
          <p className="text-muted">Confirm this inbox test to record a practice score. Employee risk scores are calculated separately.</p>
          <button type="button" className="btn-primary" disabled={busy} onClick={() => void confirm()}>
            {busy ? "Recording…" : "Record practice score"}
          </button>
        </>
      ) : <p className="text-muted">You can close this page.</p>}
    </div>
  );
}
