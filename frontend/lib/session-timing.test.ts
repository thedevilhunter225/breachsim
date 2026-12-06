import { describe, expect, it } from "vitest";

import { sessionTokenTiming } from "./session-timing";

describe("session token renewal timing", () => {
  it("schedules a 30-minute token for renewal at 25 minutes", () => {
    expect(sessionTokenTiming(30 * 60, 1000)).toEqual({
      renewAt: 1000 + 25 * 60_000,
      expiresAt: 1000 + 30 * 60_000,
    });
  });

  it("adjusts when restoring a token with less than five minutes left", () => {
    expect(sessionTokenTiming(120, 1000)).toEqual({ renewAt: 97_000, expiresAt: 121_000 });
    expect(sessionTokenTiming(0, 1000)).toEqual({ renewAt: 1000, expiresAt: 1000 });
  });

  it("uses conservative timing when a rolling deployment omits the expiry", () => {
    expect(sessionTokenTiming(undefined, 0)).toEqual({
      renewAt: 20 * 60_000,
      expiresAt: 25 * 60_000,
    });
  });
});
