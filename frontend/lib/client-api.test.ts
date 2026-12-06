import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AUTH_EXPIRED_EVENT,
  ApiError,
  acceptInvitationRequest,
  createCampaign,
  formatErrorDetail,
  getSessionRequest,
  isMfaSetupRequired,
  recordSessionActivityRequest,
  refreshSessionRequest,
} from "./client-api";

afterEach(() => vi.unstubAllGlobals());

it("submits administrator activation to the platform invitation endpoint", async () => {
  const fetcher = vi.fn(async () => new Response('{"status":"accepted"}', { status: 201 }));
  vi.stubGlobal("fetch", fetcher);
  const payload = { token: "fake-invitation-token", full_name: "Test Administrator", password: "TestPassword123!" };

  await expect(acceptInvitationRequest(payload)).resolves.toMatchObject({ status: "accepted" });
  expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/platform\/invitations\/accept$/), expect.objectContaining({
    method: "POST",
    body: JSON.stringify(payload),
  }));
});

describe("browser session requests", () => {
  it("handles a quiet session check without recursively dispatching an expired event", async () => {
    const win = new EventTarget();
    const expired = vi.fn();
    win.addEventListener(AUTH_EXPIRED_EVENT, expired);
    vi.stubGlobal("window", win);
    vi.stubGlobal("document", { cookie: "breachsim_csrf=test-value" });
    const fetcher = vi.fn(async () => new Response('{"detail":"invalid"}', { status: 401 }));
    vi.stubGlobal("fetch", fetcher);

    await expect(getSessionRequest(false)).rejects.toMatchObject({ status: 401 });
    await expect(refreshSessionRequest()).rejects.toMatchObject({ status: 401 });
    await expect(recordSessionActivityRequest()).rejects.toMatchObject({ status: 401 });
    expect(expired).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/auth\/activity$/), expect.objectContaining({
      method: "POST",
      credentials: "include",
      headers: new Headers({ "Content-Type": "application/json", "X-CSRF-Token": "test-value" }),
    }));
  });

  it("notifies the session provider without repeating a rejected campaign write", async () => {
    const win = new EventTarget();
    const expired = vi.fn();
    win.addEventListener(AUTH_EXPIRED_EVENT, expired);
    vi.stubGlobal("window", win);
    vi.stubGlobal("document", { cookie: "" });
    const fetcher = vi.fn(async () => new Response('{"detail":"invalid"}', { status: 401 }));
    vi.stubGlobal("fetch", fetcher);

    await expect(createCampaign("", { name: "Test" })).rejects.toMatchObject({ status: 401 });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(expired).toHaveBeenCalledTimes(1);
  });
});

describe("formatErrorDetail", () => {
  it("returns plain string details without JSON quotes", () => {
    expect(formatErrorDetail("Invalid credentials")).toBe("Invalid credentials");
  });

  it("turns FastAPI validation errors into field messages", () => {
    const detail = [
      { type: "string_too_short", loc: ["body", "password"], msg: "String should have at least 14 characters" },
      { type: "missing", loc: ["body", "full_name"], msg: "Field required" },
    ];
    expect(formatErrorDetail(detail)).toBe(
      "password: String should have at least 14 characters; full name: Field required",
    );
  });

  it("prefers a message field on object details", () => {
    expect(formatErrorDetail({ code: "policy_blocked", message: "Theme is not allowed" })).toBe("Theme is not allowed");
  });

  it("joins policy error lists", () => {
    expect(formatErrorDetail({ errors: ["Theme is not allowed.", "Prohibited word."] })).toBe(
      "Theme is not allowed. Prohibited word.",
    );
  });

  it("falls back to JSON for unknown shapes", () => {
    expect(formatErrorDetail({ code: 7 })).toBe('{"code":7}');
  });
});

describe("isMfaSetupRequired", () => {
  const setupDetail = { code: "mfa_setup_required", message: "MFA enrollment is required for this account" };

  it("recognises the sign-in refusal that asks for two-step setup", () => {
    expect(isMfaSetupRequired(new ApiError(setupDetail.message, 403, { detail: setupDetail }))).toBe(true);
  });

  it("ignores other refusals, including a wrong code or a plain 403", () => {
    expect(isMfaSetupRequired(new ApiError("A valid MFA code is required", 401, { detail: "A valid MFA code is required" }))).toBe(false);
    expect(isMfaSetupRequired(new ApiError("Insufficient permissions", 403, { detail: "Insufficient permissions" }))).toBe(false);
    expect(isMfaSetupRequired(new ApiError(setupDetail.message, 401, { detail: setupDetail }))).toBe(false);
    expect(isMfaSetupRequired(new ApiError("Forbidden", 403, null))).toBe(false);
    expect(isMfaSetupRequired(new Error("network"))).toBe(false);
  });
});
