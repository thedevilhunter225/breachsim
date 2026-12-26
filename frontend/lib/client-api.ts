export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1";

/** Absolute URL for a public media clip served by its single-use access token. */
export function mediaUrl(token: string): string {
  return `${API_BASE}/public/media/${token}`;
}

export interface SessionUser {
  id: string;
  email: string;
  full_name: string;
  roles: string[];
  organization_id: string;
}

export interface SessionData {
  // Always blank in the browser. Authentication is the HttpOnly session cookie.
  access_token: "";
  token_type: string;
  user: SessionUser;
  access_token_expires_in_seconds?: number | null;
}

export interface OperatorAccount {
  id: string;
  email: string;
  full_name: string;
  roles: string[];
  is_active: boolean;
  created_at: string;
}

export interface Department {
  id: string;
  name: string;
  code: string;
}

export interface OrganizationProfile {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  retention_days: number;
  privacy_notice: string;
  reporting_identity_mode: "pseudonymous" | "named";
}

export interface ContextProfile {
  id: string;
  employee_context_profile: string;
  likely_scenario_themes: string[];
  allowed_channels: string[];
  sensitivity_tags: string[];
  created_at: string;
}

export interface Employee {
  id: string;
  employee_id: string;
  full_name: string;
  email: string;
  phone?: string | null;
  role_title: string;
  approved_context_summary?: string | null;
  approved_public_profile_summary?: string | null;
  training_preferences: string[];
  consent_status: string;
  risk_score: number;
  status: string;
  department_id?: string | null;
  department_name?: string | null;
  latest_context_profile?: ContextProfile | null;
}

export interface EmployeeRiskHistoryPoint {
  date: string;
  score: number;
}

export interface EmployeeBehaviorSummary {
  opened_emails: number;
  clicked_links: number;
  visited_landing_pages: number;
  reported: number;
  submitted_forms: number;
  training_completed: number;
  last_event_at?: string | null;
}

export interface EmployeeReportEvent {
  id: string;
  is_preview?: boolean;
  event_type: string;
  channel?: string | null;
  occurred_at: string;
  metadata: Record<string, unknown>;
}

export interface EmployeeTrainingAssignment {
  id: string;
  status: string;
  assigned_reason_codes: string[];
  retest_scheduled_for?: string | null;
  module_title: string;
  module_body: string;
  guidance_points: string[];
}

export interface EmployeeRiskReport {
  employee: Employee;
  current_risk_score: number;
  trend: string;
  latest_breakdown: Record<string, number>;
  risk_history: EmployeeRiskHistoryPoint[];
  behavior_summary: EmployeeBehaviorSummary;
  events: EmployeeReportEvent[];
  training_assignments: EmployeeTrainingAssignment[];
}

export interface Policy {
  id: string;
  organization_id: string;
  name: string;
  allowed_themes: string[];
  prohibited_words: string[];
  allowed_sender_names: string[];
  approved_training_domains: string[];
  allowed_delivery_channels: string[];
  difficulty_levels: string[];
  maximum_frequency_per_employee: number;
  working_hours_start: number;
  working_hours_end: number;
  opt_out_respected: boolean;
  prohibited_topics: string[];
}

/** One decision point in an interactive (voice or synthetic-media) simulation. */
export interface ScriptStep {
  key: string;
  index: number;
  speaker_line: string;
  pressure_tactic?: string | null;
  hint?: string | null;
  options: Array<{ key: string; label: string }>;
}

export interface SyntheticArtifact {
  key: string;
  label: string;
  detail: string;
  timestamp_hint?: string | null;
  revealed_upfront?: boolean;
}

export interface ChannelPayload {
  module?: string;
  channel?: string;
  header?: Record<string, any>;
  persona?: Record<string, any>;
  voice_profile?: Record<string, any>;
  transcript?: string;
  script?: Array<ScriptStep & { options: Array<Record<string, any>> }>;
  synthetic_artifacts?: SyntheticArtifact[];
  detection_tells?: string[];
  red_flags?: string[];
  verification_procedure?: string;
  debrief?: string;
  safety_notice?: string;
}

export interface ScenarioVersion {
  id: string;
  version_number: number;
  subject: string;
  body_copy: string;
  preview_body_copy?: string | null;
  cta_text: string;
  landing_page_copy: string;
  rationale_metadata: Record<string, unknown>;
  detected_persuasion_triggers: string[];
  difficulty_score: number;
  validation_result: Record<string, unknown>;
  notes?: string | null;
  channel_payload?: ChannelPayload;
  created_at: string;
}

export interface Scenario {
  id: string;
  title: string;
  channel: string;
  theme: string;
  difficulty_level: string;
  status: string;
  detected_persuasion_triggers: string[];
  policy_validation: Record<string, unknown>;
  approved_at?: string | null;
  persona_id?: string | null;
  persona_display_name?: string | null;
  latest_version?: ScenarioVersion | null;
}

export type PersonaStatus = "draft" | "pending_consent" | "approved" | "revoked" | "expired";
export type MediaModality = "voice_note" | "voicemail" | "video_message" | "live_video_call";

export interface Persona {
  id: string;
  reference_code: string;
  display_name: string;
  role_title: string;
  relationship_to_targets: string;
  modality: MediaModality;
  created_by_user_id?: string | null;
  status: PersonaStatus;
  is_real_person: boolean;
  linked_employee_id?: string | null;
  consent_reference?: string | null;
  consent_granted_at?: string | null;
  consent_expires_at?: string | null;
  revoked_at?: string | null;
  revocation_reason?: string | null;
  voice_profile: Record<string, any>;
  detection_tells: string[];
  synthetic_disclosure_text: string;
  usage_count: number;
  created_at: string;
  approved_by_user_id?: string | null;
  usable: boolean;
  voice_clone_provider?: string | null;
  voice_clone_ref?: string | null;
  has_face_image?: boolean;
}

/** Access tokens for real cloned media rendered for a scenario version. */
export interface SimulationMedia {
  audio_token?: string | null;
  video_token?: string | null;
  video_pending?: boolean;
}

/** Payload returned by the public simulation runtime, one step at a time. */
export interface SimulationState {
  token: string;
  module: string;
  channel: string;
  media?: SimulationMedia;
  campaign_name?: string | null;
  employee_first_name?: string | null;
  header: Record<string, any>;
  persona: Record<string, any>;
  voice_profile: Record<string, any>;
  transcript?: string | null;
  safety_notice?: string | null;
  total_steps: number;
  completed_steps: number;
  current_step?: ScriptStep | null;
  finished: boolean;
  scenario_title?: string | null;
  delivery_channel: string;
  visible_artifacts: SyntheticArtifact[];
}

export interface SimulationStepResult {
  recorded: boolean;
  outcome: "safe" | "unsafe" | "neutral";
  safe: boolean;
  followup_line?: string | null;
  coaching?: string | null;
  terminal: boolean;
  next_step?: ScriptStep | null;
  finished: boolean;
  assignment_id?: string | null;
  risk_score: number;
}

export interface SimulationSummary {
  token: string;
  outcome: "resilient" | "recovered" | "compromised" | "abandoned";
  headline: string;
  net_risk_weight: number;
  current_risk_score?: number | null;
  steps_taken: number;
  safe_actions: number;
  unsafe_actions: number;
  decision_trail: Array<{
    step_key: string;
    step_prompt: string;
    response_label: string;
    safe: boolean;
    risk_weight: number;
    elapsed_ms: number;
  }>;
  breaking_point?: { step_key: string; response_label: string } | null;
  red_flags: string[];
  detection_tells: string[];
  synthetic_artifacts: SyntheticArtifact[];
  verification_procedure?: string | null;
  debrief?: string | null;
  safety_notice?: string | null;
  scenario_title?: string | null;
  channel: string;
}

export interface Campaign {
  id: string;
  name: string;
  description?: string | null;
  channel: string;
  campaign_type: string;
  status: string;
  schedule_at?: string | null;
  throttling_per_hour: number;
  requires_second_approval: boolean;
  sandbox_mode: boolean;
  learning_objective: string;
  target_filters: Record<string, unknown>;
  target_count: number;
  scenario_count: number;
  landing_domain_id?: string | null;
  email_connection_id?: string | null;
  approved_by_user_id?: string | null;
  second_approved_by_user_id?: string | null;
}

export interface DeliveryAttempt {
  id: string;
  campaign_id: string;
  employee_id: string;
  channel: string;
  status: string;
  sandbox_mode: boolean;
  preview_payload: Record<string, any>;
  delivered_at?: string | null;
  campaign_run_id?: string | null;
  provider_message_id?: string | null;
  retry_count: number;
  next_attempt_at?: string | null;
  last_error_code?: string | null;
  link_expires_at?: string | null;
}

export interface CampaignContentPreview {
  campaign_id: string;
  channel: string;
  recipients: Array<{
    employee_id: string;
    preview_payload: DeliveryAttempt["preview_payload"];
  }>;
}

export interface OrganizationDomain {
  id: string;
  hostname: string;
  purpose: "landing" | "recipient" | "sender";
  kind: "platform" | "custom";
  status: "pending" | "verified" | "active" | "failed" | "deactivated";
  dns_instructions: Record<string, string>;
  validation_error?: string | null;
  is_primary: boolean;
  verified_at?: string | null;
  deactivated_at?: string | null;
  verification_value?: string | null;
}

export interface OrganizationBranding {
  id: string;
  organization_id: string;
  logo_url?: string | null;
  primary_color: string;
  accent_color: string;
  sender_name: string;
  legal_footer: string;
  approved_template_ids: string[];
}

export const emailProviderNames = {
  microsoft_graph: "Microsoft 365",
  google_workspace: "Google Workspace",
  business_smtp: "Business SMTP",
} as const;

export interface EnterpriseEmailConnection {
  id: string;
  provider: keyof typeof emailProviderNames;
  display_name: string;
  customer_tenant_id?: string | null;
  sender_email: string;
  sender_name: string;
  delegated_subject?: string | null;
  smtp_host?: string | null;
  smtp_credential_ref?: string | null;
  reconciliation_secret_ref?: string | null;
  scopes: string[];
  status: "pending" | "healthy" | "degraded" | "revoked";
  rate_limit_per_minute: number;
  last_health_check_at?: string | null;
  last_error?: string | null;
  authorized_at?: string | null;
  revoked_at?: string | null;
}

export interface EmailConnectionTest {
  connection: EnterpriseEmailConnection;
  provider_authorized: boolean;
  sender_domain_verified: boolean;
  spf_present: boolean;
  dmarc_present: boolean;
  dkim_present: boolean;
  test_message_status?: string | null;
}

export interface GoogleDomainWideDelegationSetup {
  connection_id: string;
  admin_console_url: string;
  oauth_client_id: string;
  oauth_scope: string;
  delegated_subject: string;
}

export interface DeliverySuppression {
  id: string;
  reference: string;
  reason: "administrative" | "opt_out" | "hard_bounce" | "inactive" | "invalid_domain";
  provider?: EnterpriseEmailConnection["provider"] | null;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface CampaignRun {
  id: string;
  campaign_id: string;
  status: string;
  scheduled_for?: string | null;
  target_count: number;
  queued_count: number;
  processing_count: number;
  accepted_count: number;
  bounced_count: number;
  suppressed_count: number;
  failed_count: number;
  unknown_count: number;
  reporting_identity_mode: "pseudonymous" | "named";
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
}

export interface ScimCredential {
  id: string;
  token_prefix: string;
  description: string;
  created_at: string;
  last_used_at?: string | null;
  revoked_at?: string | null;
  token?: string | null;
}

export interface SsoConnection {
  id: string;
  provider: "entra" | "google";
  issuer: string;
  client_id: string;
  allowed_domains: string[];
  group_role_mappings: Record<string, string>;
  status: string;
}

export interface PlatformOrganization {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  reporting_identity_mode: "pseudonymous" | "named";
  suspended_at?: string | null;
  platform_url: string;
  onboarding: Record<string, boolean>;
  invite_token?: string | null;
  invite_url?: string | null;
  invite_expires_at?: string | null;
  invite_email_status?: "not_requested" | "sent" | "unavailable" | "failed";
}

export interface InvitationAcceptance {
  status: "accepted";
  user_id: string;
  login_url: string;
  mfa_provisioning_uri: string;
  mfa_qr_image_data_url?: string;
  mfa_recovery_codes: string[];
}

/** What an authenticator app needs, issued once when two-step sign-in is set up. */
export interface MfaSetup {
  secret: string;
  provisioning_uri: string;
  recovery_codes: string[];
  qr_image_data_url?: string | null;
}

export interface ChannelPerformance {
  channel: string;
  delivered: number;
  accepted?: number;
  reached?: number;
  reportable_recipients?: number;
  participants?: number;
  clicks: number;
  reports: number;
  risky_actions?: number;
  protective_actions?: number;
  failure_rate?: number;
  resilience_rate?: number;
}

export interface DashboardData {
  kpis: Array<{ label: string; value: number; delta?: number | null }>;
  delivery_overview?: {
    submitted_attempts: number;
    provider_accepted: number;
    delivery_confirmed: number;
    bounced: number;
    failed: number;
    unknown: number;
    submission_success_rate: number;
  };
  risk_distribution: Array<{ band: string; count: number }>;
  channel_performance: ChannelPerformance[];
  vulnerable_departments: Array<{ department: string; avg_risk_score: number; click_rate: number; report_rate: number; improvement_score: number }>;
  trend: Array<{ date: string; value: number }>;
}

export interface BehaviorSignal {
  label: string;
  value: number;
}

export interface DepartmentBehaviorReport {
  department_id: string;
  department: string;
  employee_count: number;
  avg_risk_score: number;
  link_recipients: number;
  reportable_recipients?: number;
  email_recipients: number;
  click_rate: number;
  report_rate: number;
  opened_email_rate: number;
  training_completion_count: number;
  risky_interactions: number;
  report_events: number;
  last_activity_at?: string | null;
  behavior_trend: Array<{ date: string; value: number }>;
  risk_trend: Array<{ date: string; value: number }>;
  top_behavior_signals: BehaviorSignal[];
}

export interface AdaptiveRecommendation {
  employee_id: string;
  employee_name: string;
  employee_email: string;
  department?: string | null;
  current_risk_score: number;
  weak_channel: string;
  weak_triggers: string[];
  recommended_theme: string;
  recommended_channel: string;
  recommended_difficulty: string;
  estimated_fall_likelihood: number;
  priority_score: number;
  confidence: number;
  risk_band: string;
  recommended_action: string;
  learning_objective: string;
  retest_window_days: number;
  reason_breakdown: Record<string, number>;
  rationale: string;
  evidence: string[];
}

export interface EmployeeRiskSummary {
  employee_id: string;
  employee_name: string;
  department: string | null;
  risk_score: number;
  risky_actions: number;
  link_clicks: number;
  qr_scans: number;
  reports: number;
  training_completed: number;
  last_interaction_at: string | null;
}

export interface RiskIntelligenceData {
  can_view_identities: boolean;
  employee_summaries: EmployeeRiskSummary[];
  overview: {
    monitored_employees: number;
    high_risk_employees: number;
    average_risk_score: number;
    improving_employees: number;
    departments_flagged: number;
  };
  department_reports: DepartmentBehaviorReport[];
  adaptive_recommendations: AdaptiveRecommendation[];
}

export interface AuditLog {
  id: string;
  actor?: string;
  action: string;
  resource_type: string;
  resource_id?: string | null;
  details: Record<string, unknown>;
  occurred_at: string;
}

export interface EmailIntegration {
  email_provider_enabled: boolean;
  email_provider_mode: string;
  smtp_host?: string | null;
  smtp_port: number;
  smtp_username?: string | null;
  smtp_from_email?: string | null;
  smtp_sender_name?: string | null;
  smtp_recipient_allowlist: string[];
  has_password: boolean;
}

export interface SmsIntegration {
  sms_provider_enabled: boolean;
  sms_provider_mode: string;
  sms_api_base_url?: string | null;
  sms_account_sid?: string | null;
  sms_from_number?: string | null;
  sms_recipient_allowlist: string[];
  has_auth_token: boolean;
}

export interface ImpersonationSettings {
  impersonation_enabled: boolean;
  impersonation_disclosure_text: string;
  approved_persona_count: number;
  voice_provider_enabled: boolean;
  voice_provider_mode: string;
  voice_clone_provider?: string;
  voice_clone_configured?: boolean;
  video_clone_provider?: string;
  video_clone_configured?: boolean;
}

export interface EmployeeImportResult {
  created: number;
  updated: number;
  errors: Array<Record<string, unknown>>;
}

export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

export const AUTH_EXPIRED_EVENT = "breachsim.auth_expired";

/**
 * True when sign-in was refused only because this account must use two-step sign-in
 * and has not set it up yet. The API marks that case with a code so the login screen
 * can offer the setup step instead of showing a dead-end error.
 */
export function isMfaSetupRequired(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 403) return false;
  const detail = (error.payload as { detail?: unknown } | null)?.detail;
  return Boolean(detail && typeof detail === "object" && (detail as { code?: unknown }).code === "mfa_setup_required");
}

async function parseResponse<T>(response: Response, reportExpiredSession = true): Promise<T> {
  const text = await response.text();
  let payload: any = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: "The server returned an invalid response." };
    }
  }
  if (!response.ok) {
    if (reportExpiredSession && response.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    throw new ApiError(payload?.detail ? formatErrorDetail(payload.detail) : response.statusText, response.status, payload);
  }
  return payload as T;
}

// FastAPI returns `detail` as a string, a list of validation errors, or an object. Turn
// each into a sentence an operator can act on instead of showing raw JSON.
export function formatErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (!item || typeof item !== "object") return String(item);
        const { loc, msg } = item as { loc?: unknown[]; msg?: string };
        const field = Array.isArray(loc) ? loc.filter((part) => part !== "body" && typeof part === "string").join(".") : "";
        const label = field ? `${field.replace(/_/g, " ")}: ` : "";
        return `${label}${msg ?? "Invalid value"}`;
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (Array.isArray(record.errors) && record.errors.every((item) => typeof item === "string")) {
      return record.errors.join(" ");
    }
    for (const key of ["message", "detail", "reason", "error"]) {
      if (typeof record[key] === "string") return record[key] as string;
    }
  }
  return JSON.stringify(detail);
}

function authHeaders(_token: string, initHeaders?: HeadersInit): HeadersInit {
  // Browser requests authenticate with the HttpOnly session cookie. `token` remains in
  // the signature temporarily so existing components and non-browser SDK callers do
  // not need a flag-day migration.
  const csrf = csrfToken();
  return {
    "Content-Type": "application/json",
    ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    ...(initHeaders ?? {}),
  };
}

function csrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const name = "breachsim_csrf=";
  const item = document.cookie.split("; ").find((entry) => entry.startsWith(name));
  return item ? decodeURIComponent(item.slice(name.length)) : null;
}

async function request<T>(path: string, init?: RequestInit, reportExpiredSession = true): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const headers = new Headers(init?.headers);

  // Read-only requests do not need CSRF protection and usually have no body. Keeping
  // JSON/CSRF headers on GET and HEAD turns every cross-origin read into an OPTIONS
  // preflight. Settings loads several resources together, so those needless
  // preflights create avoidable connection pressure (and noisy transient failures in
  // React development mode). Unsafe requests continue to send both headers.
  if (method === "GET" || method === "HEAD") {
    headers.delete("Content-Type");
    headers.delete("X-CSRF-Token");
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
    cache: "no-store",
    signal: init?.signal ?? AbortSignal.timeout(20_000),
  });
  return parseResponse<T>(response, reportExpiredSession);
}

type SessionResponse = Omit<SessionData, "access_token"> & { access_token?: string | null };

function browserSession(payload: SessionResponse): SessionData {
  return { ...payload, access_token: "" };
}

export async function loginRequest(email: string, password: string, mfaCode?: string) {
  const payload = await request<SessionResponse>("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, mfa_code: mfaCode || null }),
  });
  return browserSession(payload);
}

/**
 * Starts two-step sign-in setup for an account that is required to use it. There is no
 * session yet, so the password identifies the operator, as it does for sign-in. Nothing
 * is switched on until the next sign-in succeeds with a code from the authenticator.
 */
export function beginMfaSetupRequest(email: string, password: string) {
  return request<MfaSetup>("/auth/mfa/setup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
}

export function acceptInvitationRequest(payload: { token: string; full_name: string; password: string }) {
  return request<InvitationAcceptance>("/platform/invitations/accept", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function getSessionRequest(reportExpiredSession = true) {
  return browserSession(await request<SessionResponse>("/auth/me", undefined, reportExpiredSession));
}

export async function refreshSessionRequest() {
  const payload = await request<SessionResponse>("/auth/refresh", {
    method: "POST",
    headers: authHeaders(""),
  }, false);
  return browserSession(payload);
}

export async function recordSessionActivityRequest(): Promise<void> {
  await request("/auth/activity", { method: "POST", headers: authHeaders("") }, false);
}

export function logoutRequest(token: string) {
  return request<{ status: string }>("/auth/logout", {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function getOperators(token: string) {
  return request<OperatorAccount[]>("/users", { headers: authHeaders(token) });
}

export function createOperator(token: string, payload: Record<string, unknown>) {
  return request<OperatorAccount>("/users", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function updateOperator(token: string, userId: string, payload: Record<string, unknown>) {
  return request<OperatorAccount>(`/users/${userId}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function resetOperatorPassword(token: string, userId: string, newPassword: string) {
  return request<{ status: string }>(`/users/${userId}/reset-password`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ new_password: newPassword }),
  });
}

export function getDashboard(token: string) {
  return request<DashboardData>("/analytics/dashboard", { headers: authHeaders(token) });
}

export function getRiskIntelligence(token: string) {
  return request<RiskIntelligenceData>("/analytics/risk-intelligence", { headers: authHeaders(token) });
}

export function getCurrentOrg(token: string) {
  return request<OrganizationProfile>("/orgs/current", { headers: authHeaders(token) });
}

export function getOrganizationDomains(token: string) {
  return request<OrganizationDomain[]>("/orgs/current/domains", { headers: authHeaders(token) });
}

export function addOrganizationDomain(token: string, payload: { hostname: string; purpose: string }) {
  return request<OrganizationDomain>("/orgs/current/domains", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function verifyOrganizationDomain(token: string, domainId: string) {
  return request<OrganizationDomain>(`/orgs/current/domains/${domainId}/verify`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({}),
  });
}

export function rotateOrganizationDomainVerification(token: string, domainId: string) {
  return request<OrganizationDomain>(`/orgs/current/domains/${domainId}/rotate-verification`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function setPrimaryOrganizationDomain(token: string, domainId: string) {
  return request<OrganizationDomain>(`/orgs/current/domains/${domainId}/set-primary`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function getOrganizationBranding(token: string) {
  return request<OrganizationBranding>("/orgs/current/branding", { headers: authHeaders(token) });
}

export function updateOrganizationBranding(
  token: string,
  payload: Omit<OrganizationBranding, "id" | "organization_id">,
) {
  return request<OrganizationBranding>("/orgs/current/branding", {
    method: "PUT",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getEnterpriseEmailConnections(token: string) {
  return request<EnterpriseEmailConnection[]>("/email-connections", { headers: authHeaders(token) });
}

export interface EmailConnectionSetupOptions {
  business_smtp_credential_mode: "key_vault" | "encrypted_password";
}

export function getEmailConnectionSetupOptions(token: string) {
  return request<EmailConnectionSetupOptions>("/email-connections/setup-options", { headers: authHeaders(token) });
}

export function createEnterpriseEmailConnection(token: string, payload: Record<string, unknown>) {
  return request<EnterpriseEmailConnection>("/email-connections", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function checkEnterpriseEmailConnection(token: string, connectionId: string) {
  return request<EmailConnectionTest>(`/email-connections/${connectionId}/health`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function testEnterpriseEmailConnection(token: string, connectionId: string) {
  return request<EmailConnectionTest>(`/email-connections/${connectionId}/test`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function revokeEnterpriseEmailConnection(token: string, connectionId: string) {
  return request<EnterpriseEmailConnection>(`/email-connections/${connectionId}/revoke`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function startMicrosoftAdminConsent(token: string, connectionId: string) {
  return request<{ authorization_url: string }>(`/email-connections/${connectionId}/microsoft-admin-consent`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function getGoogleDomainWideDelegationSetup(token: string, connectionId: string) {
  return request<GoogleDomainWideDelegationSetup>(
    `/email-connections/${connectionId}/google-domain-wide-delegation`,
    { headers: authHeaders(token) },
  );
}

export function getDeliverySuppressions(token: string) {
  return request<DeliverySuppression[]>("/orgs/current/delivery-suppressions", {
    headers: authHeaders(token),
  });
}

export function createDeliverySuppression(token: string, email: string) {
  return request<DeliverySuppression>("/orgs/current/delivery-suppressions", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ email, reason: "administrative" }),
  });
}

export function deactivateDeliverySuppression(token: string, suppressionId: string) {
  return request<DeliverySuppression>(`/orgs/current/delivery-suppressions/${suppressionId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function getScimCredentials(token: string) {
  return request<ScimCredential[]>("/orgs/current/scim-credentials", { headers: authHeaders(token) });
}

export function createScimCredential(token: string, description: string) {
  return request<ScimCredential>("/orgs/current/scim-credentials", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ description }),
  });
}

export function getSsoConnections(token: string) {
  return request<SsoConnection[]>("/orgs/current/sso-connections", { headers: authHeaders(token) });
}

export function createSsoConnection(token: string, payload: Record<string, unknown>) {
  return request<SsoConnection>("/orgs/current/sso-connections", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getPlatformOrganizations(token: string) {
  return request<PlatformOrganization[]>("/platform/organizations", { headers: authHeaders(token) });
}

export function createPlatformOrganization(token: string, payload: Record<string, unknown>) {
  return request<PlatformOrganization>("/platform/organizations", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function setPlatformOrganizationState(token: string, organizationId: string, action: "suspend" | "reactivate") {
  return request<PlatformOrganization>(`/platform/organizations/${organizationId}/${action}`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function updateCurrentOrg(token: string, payload: Record<string, unknown>) {
  return request<OrganizationProfile>("/orgs/current", {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getEmployees(token: string) {
  return request<Employee[]>("/employees", { headers: authHeaders(token) });
}

export function getDepartments(token: string) {
  return request<Department[]>("/departments", { headers: authHeaders(token) });
}

export function createDepartment(token: string, payload: Record<string, unknown>) {
  return request<Department>("/departments", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function createEmployee(token: string, payload: Record<string, unknown>) {
  return request<Employee>("/employees", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function updateEmployee(token: string, employeeId: string, payload: Record<string, unknown>) {
  return request<Employee>(`/employees/${employeeId}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getEmployeeReport(token: string, employeeId: string) {
  return request<EmployeeRiskReport>(`/employees/${employeeId}/report`, {
    headers: authHeaders(token),
  });
}

export function importEmployees(token: string, payload: Record<string, unknown>) {
  return request<EmployeeImportResult>("/employees/import", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getPolicy(token: string) {
  return request<Policy>("/policies/current", { headers: authHeaders(token) });
}

export function updatePolicy(token: string, payload: Record<string, unknown>) {
  return request<Policy>("/policies/current", {
    method: "PUT",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getScenarios(token: string) {
  return request<Scenario[]>("/scenarios", { headers: authHeaders(token) });
}

export function generateScenario(token: string, payload: Record<string, unknown>) {
  return request<Scenario>("/scenarios/generate", {
    method: "POST",
    headers: authHeaders(token),
    signal: AbortSignal.timeout(120_000),
    body: JSON.stringify(payload),
  });
}

export interface DeletionResult {
  resource: string;
  resource_id: string;
  label: string;
  removed: Record<string, number>;
}

export function deleteScenario(token: string, scenarioId: string) {
  return request<DeletionResult>(`/scenarios/${scenarioId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

/** Deleting a campaign with recorded evidence requires an explicit purge. */
export function deleteCampaign(token: string, campaignId: string, purgeEvidence = false) {
  return request<DeletionResult>(
    `/campaigns/${campaignId}${purgeEvidence ? "?purge_evidence=true" : ""}`,
    { method: "DELETE", headers: authHeaders(token) },
  );
}

export function deleteEmployee(token: string, employeeId: string) {
  return request<DeletionResult>(`/employees/${employeeId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function deleteDepartment(token: string, departmentId: string) {
  return request<DeletionResult>(`/departments/${departmentId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function deletePersona(token: string, personaId: string) {
  return request<DeletionResult>(`/personas/${personaId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function approveScenario(token: string, scenarioId: string) {
  return request<Scenario>(`/scenarios/${scenarioId}/approve`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function editScenario(token: string, scenarioId: string, payload: Record<string, unknown>) {
  return request<Scenario>(`/scenarios/${scenarioId}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getCampaigns(token: string) {
  return request<Campaign[]>("/campaigns", { headers: authHeaders(token) });
}

export function getCampaignContentPreview(token: string, campaignId: string) {
  return request<CampaignContentPreview>(`/campaigns/${campaignId}/preview`, {
    headers: authHeaders(token),
    cache: "no-store",
  });
}

export function createCampaign(token: string, payload: Record<string, unknown>) {
  return request<Campaign>("/campaigns", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function requestCampaignApproval(token: string, campaignId: string) {
  return request<Campaign>(`/campaigns/${campaignId}/request-approval`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function approveCampaign(token: string, campaignId: string) {
  return request<Campaign>(`/campaigns/${campaignId}/approve`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function completeCampaign(token: string, campaignId: string) {
  return request<Campaign>(`/campaigns/${campaignId}/complete`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function launchCampaignSandbox(token: string, campaignId: string) {
  return request<DeliveryAttempt[]>(`/campaigns/${campaignId}/launch-sandbox`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export interface CampaignEmailTestPreview {
  sender_name: string;
  sender_email: string;
  recipient: string;
  subject: string;
  body_text: string;
  cta_text: string;
  cta_url: string;
  html_body: string;
  content_source: "training_lesson" | "delivery_check";
  preview_id: string;
}

export function getCampaignEmailTestPreview(token: string, campaignId: string) {
  return request<CampaignEmailTestPreview>(`/campaigns/${campaignId}/test-email/preview`, {
    headers: authHeaders(token),
  });
}

export interface InboxTestResult {
  status: "not_sent" | "pending" | "expired" | "scored";
  points: number | null;
  channel: "email" | "qr";
  sent_at: string | null;
  confirmed_at: string | null;
  expires_at: string | null;
}

export function getInboxTestResult(token: string, campaignId: string) {
  return request<InboxTestResult>(`/campaigns/${campaignId}/test-email/result`, { headers: authHeaders(token) });
}

export async function confirmInboxTest(receipt: string) {
  const response = await fetch(`${API_BASE}/public/inbox-test/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    signal: AbortSignal.timeout(20_000),
    body: JSON.stringify({ token: receipt }),
  });
  return parseResponse<{ status: "scored"; points: number }>(response, false);
}

export function sendCampaignEmailTest(token: string, campaignId: string, previewId: string) {
  return request<{ status: "accepted" }>(`/campaigns/${campaignId}/test-email`, {
    method: "POST",
    headers: authHeaders(token, { "If-Match": `"${previewId}"` }),
  });
}

export function deliverCampaignEmail(token: string, campaignId: string) {
  return request<DeliveryAttempt[]>(`/campaigns/${campaignId}/deliver-email`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

/** Channel-agnostic delivery: sends on email/SMS, activates the session elsewhere. */
export function deliverCampaign(token: string, campaignId: string) {
  return request<DeliveryAttempt[]>(`/campaigns/${campaignId}/deliver`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function createCampaignRun(token: string, campaignId: string, scheduledFor?: string | null) {
  return request<CampaignRun>(`/campaigns/${campaignId}/runs`, {
    method: "POST",
    headers: authHeaders(token, { "Idempotency-Key": crypto.randomUUID() }),
    body: JSON.stringify({ scheduled_for: scheduledFor || null }),
  });
}

export function getCampaignRuns(token: string, campaignId: string) {
  return request<CampaignRun[]>(`/campaigns/${campaignId}/runs`, { headers: authHeaders(token) });
}

export function updateCampaignRun(token: string, runId: string, action: "pause" | "resume" | "cancel" | "retry-failed") {
  return request<CampaignRun>(`/campaign-runs/${runId}/${action}`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

/* ---------------------------------------------------------------- personas */

export function getPersonas(token: string) {
  return request<Persona[]>("/personas", { headers: authHeaders(token) });
}

export function createPersona(token: string, payload: Record<string, unknown>) {
  return request<Persona>("/personas", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function approvePersona(token: string, personaId: string) {
  return request<Persona>(`/personas/${personaId}/approve`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function revokePersona(token: string, personaId: string, reason: string) {
  return request<Persona>(`/personas/${personaId}/revoke`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ reason }),
  });
}

export interface MediaProviderStatus {
  voice: { configured: boolean; provider: string; supports_cloning: boolean };
  video: { configured: boolean; provider: string; supports_talking_head: boolean };
  max_upload_mb: number;
  retention_days: number;
}

export function getMediaProviders(token: string) {
  return request<MediaProviderStatus>("/media/providers", { headers: authHeaders(token) });
}

/** Upload a consented voice sample and enrol it with the cloning provider. */
export async function uploadVoiceSample(token: string, personaId: string, file: File) {
  return uploadFile<{ asset_id: string; provider: string | null; cloned: boolean; voice_ref: string | null }>(
    token,
    `/personas/${personaId}/voice-sample`,
    file,
  );
}

/** Upload a consented face image for talking-head video. */
export async function uploadFaceImage(token: string, personaId: string, file: File) {
  return uploadFile<{ asset_id: string; has_face_image: boolean }>(
    token,
    `/personas/${personaId}/face-image`,
    file,
  );
}

async function uploadFile<T>(token: string, path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  // No Content-Type header: the browser sets the multipart boundary itself.
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
    cache: "no-store",
  });
  return parseResponse<T>(response);
}

/* ------------------------------------------------- public simulation runtime
   These endpoints are intentionally unauthenticated: the tokenized link is the
   credential, exactly as the simulated message would be in the real world. */

export function getSimulation(simulationToken: string) {
  return request<SimulationState>(`/public/simulation/${simulationToken}`);
}

export function postSimulationResponse(
  simulationToken: string,
  payload: { step_key: string; response_key: string; elapsed_ms?: number },
) {
  return request<SimulationStepResult>(`/public/simulation/${simulationToken}/respond`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function completeSimulation(simulationToken: string) {
  return request<SimulationSummary>(`/public/simulation/${simulationToken}/complete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
}

export function getDeliveryAttempts(token: string) {
  return request<DeliveryAttempt[]>("/delivery-attempts", { headers: authHeaders(token) });
}

export function getAuditLogs(token: string) {
  return request<AuditLog[]>("/audit-logs", { headers: authHeaders(token) });
}

export interface ReportableCampaign {
  id: string;
  name: string;
  channel: string;
  status: string;
  target_count: number;
  created_at: string;
}

export function getReportableCampaigns(token: string) {
  return request<ReportableCampaign[]>("/reports/campaigns", { headers: authHeaders(token) });
}

export function getMonthlyReportPeriod(token: string) {
  return request<{ month: string; timezone: string }>("/reports/monthly/period", { headers: authHeaders(token) });
}

/**
 * Fetch an export with the cookie session and CSRF controls, then hand the browser a blob to save.
 * A plain anchor href cannot carry the Authorization header, so the download has to be
 * driven from script rather than markup.
 */
export async function downloadReport(
  token: string,
  path: string,
  filename: string,
): Promise<void> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (!response.ok) {
    if (response.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    throw new ApiError(`Export failed (${response.status})`, response.status, null);
  }

  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Revoke on the next tick so the click has already been handled.
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function getEmailIntegration(token: string) {
  return request<EmailIntegration>("/integrations/email", { headers: authHeaders(token) });
}

export function getCampaignEmailTestAvailability(token: string) {
  return request<{ available: boolean }>("/integrations/email/campaign-test", {
    headers: authHeaders(token),
  });
}

export function updateEmailIntegration(token: string, payload: Record<string, unknown>) {
  return request<EmailIntegration>("/integrations/email", {
    method: "PUT",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function getSmsIntegration(token: string) {
  return request<SmsIntegration>("/integrations/sms", { headers: authHeaders(token) });
}

export function updateSmsIntegration(token: string, payload: Record<string, unknown>) {
  return request<SmsIntegration>("/integrations/sms", {
    method: "PUT",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function sendSmsDemo(token: string, recipient: string) {
  return request<{ message_id: string; status: string }>("/integrations/sms/demo-send", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ recipient }),
  });
}

export function getImpersonationSettings(token: string) {
  return request<ImpersonationSettings>("/integrations/impersonation", { headers: authHeaders(token) });
}

export function updateImpersonationSettings(token: string, payload: Record<string, unknown>) {
  return request<ImpersonationSettings>("/integrations/impersonation", {
    method: "PUT",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------------------
// Employee self-service portal (authenticated by the employee's own exercise link)
// ---------------------------------------------------------------------------------------

export type PortalConsentStatus = "consented" | "pending" | "opted_out" | "redaction_requested";

export interface PortalTrainingItem {
  id: string;
  status: string;
  title: string;
  body: string;
  guidance_points: string[];
  assigned_at: string | null;
  retest_scheduled_for: string | null;
}

export interface EmployeePortalSummary {
  first_name: string;
  organization_name: string | null;
  privacy_notice: string | null;
  consent_status: PortalConsentStatus;
  trend: "improving" | "worsening" | "stable";
  training: PortalTrainingItem[];
}

// Employees have no operator session: send no cookies and never raise the operator
// "session expired" event, so an employee visit cannot sign an operator out.
async function portalRequest<T>(path: string, portalToken: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Portal-Token": portalToken },
    credentials: "omit",
    cache: "no-store",
    signal: AbortSignal.timeout(20_000),
  });
  const text = await response.text();
  let payload: any = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = null;
  }
  if (!response.ok) {
    throw new ApiError(payload?.detail ? formatErrorDetail(payload.detail) : response.statusText, response.status, payload);
  }
  return payload as T;
}

export function getPortalSummary(portalToken: string) {
  return portalRequest<EmployeePortalSummary>("/public/portal", portalToken);
}

export function portalOptOut(portalToken: string) {
  return portalRequest<EmployeePortalSummary>("/public/portal/opt-out", portalToken, { method: "POST" });
}

export function portalRequestRedaction(portalToken: string) {
  return portalRequest<EmployeePortalSummary>("/public/portal/redaction-request", portalToken, { method: "POST" });
}

export function portalCompleteTraining(portalToken: string, assignmentId: string, dwellSeconds: number) {
  return portalRequest<EmployeePortalSummary>(`/public/portal/training/${assignmentId}/complete`, portalToken, {
    method: "POST",
    body: JSON.stringify({ dwell_seconds: Math.max(0, Math.min(3600, Math.round(dwellSeconds))) }),
  });
}
