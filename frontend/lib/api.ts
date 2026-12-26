import {
  demoAuditLogs,
  demoCampaigns,
  demoDashboard,
  demoDeliveryAttempts,
  demoEmployees,
  demoPolicy,
  demoScenarios,
} from "@/lib/demo-data";

const API_BASE =
  process.env.SERVER_API_BASE_URL ??
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  "http://127.0.0.1:8000/api/v1";
const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "true";

class ApiResponseError extends Error {
  constructor(readonly status: number) {
    super(`BreachSim API request failed (${status})`);
  }
}

async function fetchJSON<T>(path: string, fallback: T, init?: RequestInit): Promise<T> {
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
    if (!response.ok && DEMO_MODE) {
      return fallback;
    }
    if (!response.ok) throw new ApiResponseError(response.status);
    return (await response.json()) as T;
  } catch (error) {
    if (DEMO_MODE) return fallback;
    throw error;
  }
}

export function getDashboard() {
  return fetchJSON("/analytics/dashboard", demoDashboard);
}

export function getEmployees() {
  return fetchJSON("/employees", demoEmployees);
}

export function getPolicy() {
  return fetchJSON("/policies/current", demoPolicy);
}

export function getScenarios() {
  return fetchJSON("/scenarios", demoScenarios);
}

export function getCampaigns() {
  return fetchJSON("/campaigns", demoCampaigns);
}

export function getDeliveryAttempts() {
  return fetchJSON("/delivery-attempts", demoDeliveryAttempts);
}

export function getAuditLogs() {
  return fetchJSON("/audit-logs", demoAuditLogs);
}

export async function getTrainingToken(token: string) {
  const fallback: {
    token: string;
    landing_type: string;
    assessment_only: boolean;
    assessment_entry_path: string | null;
    entry_redirect_path?: string | null;
    sandbox_preview: boolean;
    unavailable?: boolean;
    training_banner: string;
  } = {
    token,
    landing_type: "email",
    assessment_only: false,
    assessment_entry_path: null as string | null,
    entry_redirect_path: null as string | null,
    sandbox_preview: true,
    unavailable: false,
    training_banner: "Training simulation. No real credentials are stored.",
  };
  try {
    return await fetchJSON(`/public/training/${encodeURIComponent(token)}`, fallback);
  } catch (error) {
    if (error instanceof ApiResponseError && (error.status === 404 || error.status === 410)) {
      return { ...fallback, unavailable: true };
    }
    throw error;
  }
}
