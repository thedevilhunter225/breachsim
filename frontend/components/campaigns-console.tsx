"use client";

import clsx from "clsx";
import {
  Activity,
  CheckCircle2,
  Copy,
  ExternalLink,
  Loader2,
  Mail,
  MessageSquare,
  PhoneCall,
  QrCode,
  Rocket,
  Send,
  ShieldCheck,
  Target,
  Trash2,
  Video,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { QrPosterPreview } from "@/components/qr-poster-preview";
import { CampaignEmailTestPanel } from "@/components/campaign-email-test-panel";
import { StatusBadge } from "@/components/status-badge";
import { useSession } from "@/components/session-provider";
import { DataState } from "@/components/data-state";
import {
  approveCampaign,
  completeCampaign,
  createCampaign,
  createCampaignRun,
  deleteCampaign,
  deliverCampaign,
  emailProviderNames,
  getCampaignEmailTestAvailability,
  getCampaigns,
  getCampaignContentPreview,
  getCurrentOrg,
  getDeliveryAttempts,
  getCampaignRuns,
  getEnterpriseEmailConnections,
  getEmployees,
  getOrganizationDomains,
  getScenarios,
  getSmsIntegration,
  launchCampaignSandbox,
  requestCampaignApproval,
  type Campaign,
  type CampaignContentPreview,
  type CampaignRun,
  type DeliveryAttempt,
  type Employee,
  type Scenario,
  type EnterpriseEmailConnection,
  type OrganizationDomain,
} from "@/lib/client-api";
import { canManageContent, isAdministrator } from "@/lib/roles";
import { personalizePreviewPayload } from "@/lib/recipient-preview";

const CHANNELS: Array<{ value: string; label: string; icon: LucideIcon; deliverLabel: string }> = [
  { value: "email", label: "Email", icon: Mail, deliverLabel: "Launch email" },
  { value: "sms", label: "SMS", icon: MessageSquare, deliverLabel: "Launch SMS" },
  { value: "qr", label: "QR", icon: QrCode, deliverLabel: "Launch QR email" },
  { value: "vishing", label: "Voice", icon: PhoneCall, deliverLabel: "Activate call session" },
  { value: "deepfake", label: "Deepfake", icon: Video, deliverLabel: "Activate media session" },
];

function channelMeta(channel: string) {
  return CHANNELS.find((entry) => entry.value === channel) ?? CHANNELS[0];
}

export function supportsInboxTest(campaign: Campaign) {
  // Fixed-inbox practice tests are not the preview for live employee campaigns.
  return campaign.sandbox_mode === true && Boolean(campaign.approved_by_user_id) &&
    (campaign.channel === "email" || campaign.channel === "qr") &&
    ["approved", "scheduled", "active"].includes(campaign.status);
}

function isOutboundChannel(channel: string) {
  return channel === "email" || channel === "qr" || channel === "sms";
}

export function canLaunchCampaign(campaign: Campaign) {
  return campaign.status === "approved" || campaign.status === "scheduled";
}

export function canPreviewCampaign(campaign: Campaign) {
  return isOutboundChannel(campaign.channel)
    ? ["draft", "pending_approval", "approved", "scheduled"].includes(campaign.status)
    : canLaunchCampaign(campaign);
}

export function campaignDeliverySettings(channel: string, landingDomainId: string, emailConnectionId: string) {
  const emailOrQr = channel === "email" || channel === "qr";
  return {
    sandbox_mode: !isOutboundChannel(channel),
    landing_domain_id: emailOrQr ? landingDomainId || null : null,
    email_connection_id: emailOrQr ? emailConnectionId || null : null,
  };
}

function readError(error: unknown): string {
  if (error && typeof error === "object" && "message" in error) {
    const raw = String((error as Error).message);
    try {
      const parsed = JSON.parse(raw);
      return typeof parsed === "string" ? parsed : raw;
    } catch {
      return raw;
    }
  }
  return "Action failed.";
}

export function CampaignsConsole() {
  const { session } = useSession();
  const canManage = canManageContent(session);
  const canApprove = isAdministrator(session);
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [attempts, setAttempts] = useState<DeliveryAttempt[]>([]);
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [domains, setDomains] = useState<OrganizationDomain[]>([]);
  const [connections, setConnections] = useState<EnterpriseEmailConnection[]>([]);
  const [organizationName, setOrganizationName] = useState<string>();
  const [contentPreviews, setContentPreviews] = useState<Record<string, { preview?: CampaignContentPreview; error?: string }>>({});
  const [runs, setRuns] = useState<CampaignRun[]>([]);
  const [emailTestAvailable, setEmailTestAvailable] = useState(false);
  const [smsReady, setSmsReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [selectedEmployees, setSelectedEmployees] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [form, setForm] = useState({
    name: "",
    description: "",
    channel: "email",
    scenario_id: "",
    learning_objective: "Recognize social engineering patterns.",
    landing_domain_id: "",
    email_connection_id: "",
  });

  const loadData = useCallback(async () => {
    if (!session) return;
    const [campaignRows, attemptRows, employeeRows, scenarioRows, domainRows, connectionRows, emailTest, smsIntegration, organization] = await Promise.all([
      getCampaigns(session.access_token),
      getDeliveryAttempts(session.access_token),
      getEmployees(session.access_token),
      getScenarios(session.access_token),
      // Read-only roles (auditor) may not list senders or domains; those are only needed to compose.
      getOrganizationDomains(session.access_token).catch(() => []),
      getEnterpriseEmailConnections(session.access_token).catch(() => []),
      canApprove
        ? getCampaignEmailTestAvailability(session.access_token).catch(() => ({ available: false }))
        : { available: false },
      canManage ? getSmsIntegration(session.access_token).catch(() => null) : null,
      getCurrentOrg(session.access_token).catch(() => null),
    ]);
    const [campaignRunRows, previewRows] = await Promise.all([
      Promise.all(campaignRows.map((campaign) => getCampaignRuns(session.access_token, campaign.id).catch(() => []))),
      Promise.all(campaignRows.filter((campaign) => canManage && isOutboundChannel(campaign.channel) && canPreviewCampaign(campaign)).map(async (campaign) => {
        try {
          return [campaign.id, { preview: await getCampaignContentPreview(session.access_token, campaign.id) }] as const;
        } catch {
          return [campaign.id, { error: "Couldn't load this recipient preview. Use Preview campaign to retry." }] as const;
        }
      })),
    ]);
    const runRows = campaignRunRows.flat();
    const approved = scenarioRows.filter((scenario) => scenario.status === "approved");
    setCampaigns(campaignRows);
    setAttempts(attemptRows);
    setEmployees(employeeRows);
    setScenarios(approved);
    setDomains(domainRows);
    setConnections(connectionRows);
    setOrganizationName(organization?.name);
    setContentPreviews(Object.fromEntries(previewRows));
    setRuns(runRows);
    setEmailTestAvailable(emailTest.available);
    setSmsReady(Boolean(
      smsIntegration?.sms_provider_enabled &&
      (smsIntegration.sms_provider_mode === "lab" || smsIntegration.sms_provider_mode === "infobip") &&
      (smsIntegration.sms_provider_mode !== "lab" || Boolean(smsIntegration.sms_account_sid)) &&
      (smsIntegration.sms_provider_mode !== "infobip" || Boolean(smsIntegration.sms_api_base_url)) &&
      smsIntegration.sms_from_number &&
      smsIntegration.has_auth_token &&
      smsIntegration.sms_recipient_allowlist.length,
    ));
    setForm((current) => {
      const channelScenarios = approved.filter((scenario) => scenario.channel === current.channel);
      const landingDomains = domainRows.filter((row) => row.purpose === "landing" && row.status === "active");
      const healthyConnections = connectionRows.filter((row) => row.status === "healthy");
      return {
        ...current,
        scenario_id: channelScenarios.some((row) => row.id === current.scenario_id) ? current.scenario_id : channelScenarios[0]?.id ?? "",
        landing_domain_id: landingDomains.some((row) => row.id === current.landing_domain_id)
          ? current.landing_domain_id
          : (landingDomains.find((row) => row.is_primary) ?? landingDomains[0])?.id ?? "",
        email_connection_id: healthyConnections.some((row) => row.id === current.email_connection_id)
          ? current.email_connection_id
          : healthyConnections[0]?.id ?? "",
      };
    });
  }, [canApprove, canManage, session]);

  useEffect(() => {
    setLoading(true);
    setLoadError(null);
    void loadData().catch(() => setLoadError("We couldn't retrieve campaign records. Check your connection and try again.")).finally(() => setLoading(false));
  }, [loadData, reload]);

  const channelScenarios = useMemo(
    () => scenarios.filter((scenario) => scenario.channel === form.channel),
    [scenarios, form.channel],
  );

  const employeeGroups = useMemo(() => {
    const grouped = new Map<string, Employee[]>();
    for (const employee of employees) {
      const department = employee.department_name?.trim() || "Unassigned";
      grouped.set(department, [...(grouped.get(department) ?? []), employee]);
    }
    return [...grouped.entries()]
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([department, rows]) => ({ department, employees: rows }));
  }, [employees]);

  function updateChannel(channel: string) {
    const next = scenarios.find((scenario) => scenario.channel === channel)?.id ?? "";
    setForm({ ...form, channel, scenario_id: next });
  }

  async function runAction<T>(
    key: string,
    action: () => Promise<T>,
    success: string | ((result: T) => string),
    { refresh = true } = {},
  ) {
    setBusy(key);
    setNotice(null);
    try {
      const result = await action();
      setNotice({ tone: "ok", text: typeof success === "function" ? success(result) : success });
      if (refresh) await loadData();
    } catch (error) {
      setNotice({ tone: "error", text: readError(error) });
    } finally {
      setBusy(null);
    }
  }

  async function handleCreate() {
    if (!session || !selectedEmployees.length || !form.scenario_id) return;
    await runAction(
      "create",
      () =>
        createCampaign(session.access_token, {
          name: form.name,
          description: form.description,
          channel: form.channel,
          campaign_type: "one_time",
          throttling_per_hour: 25,
          target_employee_ids: selectedEmployees,
          scenario_ids: [form.scenario_id],
          ...campaignDeliverySettings(form.channel, form.landing_domain_id, form.email_connection_id),
          learning_objective: form.learning_objective,
          target_filters: { created_from_ui: true },
        }),
      "Campaign draft created. Review it, approve it, then launch when ready.",
    );
    setForm((current) => ({ ...current, name: "", description: "" }));
    setSelectedEmployees([]);
  }

  async function handleDelete(campaign: Campaign) {
    if (!session) return;
    if (!window.confirm(`Delete campaign "${campaign.name}"? This cannot be undone.`)) return;

    setBusy(campaign.id);
    setNotice(null);
    try {
      const result = await deleteCampaign(session.access_token, campaign.id);
      setNotice({ tone: "ok", text: `Deleted "${result.label}".` });
      await loadData();
    } catch (error) {
      const message = readError(error);
      // The API refuses to erase recorded evidence unless the caller opts in explicitly.
      if (message.toLowerCase().includes("purge_evidence")) {
        const confirmedPurge = window.confirm(
          `"${campaign.name}" holds recorded simulation evidence.\n\n` +
            `Deleting it destroys the proof that this exercise ran, including employee ` +
            `interactions and training assignments.\n\nPurge the evidence and delete anyway?`,
        );
        if (confirmedPurge) {
          try {
            const result = await deleteCampaign(session.access_token, campaign.id, true);
            const events = result.removed?.events ?? 0;
            setNotice({
              tone: "ok",
              text: `Deleted "${result.label}" and purged ${events} recorded event(s). The purge is in the audit trail.`,
            });
            await loadData();
          } catch (purgeError) {
            setNotice({ tone: "error", text: readError(purgeError) });
          }
        }
      } else {
        setNotice({ tone: "error", text: message });
      }
    } finally {
      setBusy(null);
    }
  }

  function copyValue(value?: string) {
    if (!value) return;
    void navigator.clipboard?.writeText(value);
    setNotice({ tone: "ok", text: "Copied to clipboard." });
  }

  const landingDomains = domains.filter((row) => row.purpose === "landing" && row.status === "active");
  const healthyConnections = connections.filter((row) => row.status === "healthy");
  const selectedConnection = healthyConnections.find((row) => row.id === form.email_connection_id);
  const hasLandingDomain = landingDomains.some((row) => row.id === form.landing_domain_id);
  const liveReady = form.channel === "sms" ? smsReady : hasLandingDomain && Boolean(selectedConnection);
  const firstTestCampaign = emailTestAvailable
    ? campaigns.find(supportsInboxTest)
    : undefined;
  const canCreate = Boolean(
    form.name.trim() &&
      form.scenario_id &&
      selectedEmployees.length &&
      (!isOutboundChannel(form.channel) || liveReady),
  );

  if (loading || loadError) return <DataState label="Campaigns" error={loadError} onRetry={() => setReload((value) => value + 1)} />;

  return (
    <div className="space-y-4">
      <section className="workspace-page-header">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0">
            <div className="section-title">Campaign operations</div>
            <h1 className="display-font mt-1.5 text-2xl font-bold text-ink">Campaign control</h1>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted">
              Create campaigns, review approvals, and track delivery status. Live delivery supports Email, QR and SMS.
            </p>
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            <Stat icon={Target} label="Directory" value={employees.length} />
            <Stat icon={CheckCircle2} label="Approved" value={scenarios.length} tone="text-signal" />
            <Stat icon={Activity} label="Campaigns" value={campaigns.length} />
          </div>
        </div>
      </section>

      {notice ? (
        <div
          role={notice.tone === "ok" ? "status" : "alert"}
          className={clsx(
            "rounded-xl border px-4 py-3 text-[0.85rem]",
            notice.tone === "ok"
              ? "border-signal/25 bg-signal/8 text-signal"
              : "border-breach/25 bg-breach/8 text-breach",
          )}
        >
          {notice.text}
        </div>
      ) : null}

      <div className={canManage ? "grid gap-4 xl:grid-cols-[400px_minmax(0,1fr)]" : "grid gap-4"}>
        {/* Composer */}
        {canManage ? <section className="card min-w-0 self-start overflow-hidden p-5">
          <div className="flex flex-wrap items-center gap-3">
            <div className="grid h-10 w-10 place-items-center rounded-xl bg-brand-500/10 text-brand-500">
              <Send size={18} />
            </div>
            <div>
              <div className="section-title">Composer</div>
              <h2 className="display-font mt-0.5 text-lg font-bold text-ink">Create campaign</h2>
            </div>
          </div>

          <div className="mt-5 grid gap-4">
            {form.channel === "email" || form.channel === "qr" ? (
              <>
                <div>
                  <label className="field-label" htmlFor="campaign-landing-domain">Landing domain</label>
                  <select id="campaign-landing-domain" className="field" value={form.landing_domain_id} onChange={(event) => setForm({ ...form, landing_domain_id: event.target.value })}>
                    <option value="">Select verified landing domain</option>
                    {landingDomains.map((row) => <option key={row.id} value={row.id}>{row.hostname}{row.is_primary ? " · primary" : ""}</option>)}
                  </select>
                </div>
                <div>
                  <label className="field-label" htmlFor="campaign-email-connection">Authorized sender</label>
                  <select id="campaign-email-connection" className="field" value={form.email_connection_id} onChange={(event) => setForm({ ...form, email_connection_id: event.target.value })}>
                    <option value="">Select authorized sender</option>
                    {healthyConnections.map((row) => <option key={row.id} value={row.id}>{emailProviderNames[row.provider]} · {row.sender_email}</option>)}
                  </select>
                  {!liveReady ? (
                    <p className="field-hint text-caution">
                      {hasLandingDomain ? "Connect an authorized sender" : "Verify a landing domain and connect an authorized sender"} in Settings → Launch setup.
                    </p>
                  ) : null}
                </div>
              </>
            ) : form.channel === "sms" ? (
              <p className="text-xs leading-5 text-muted">
                SMS uses the configured provider and workspace recipient allowlist.
                {!smsReady ? " Enable the SMS integration in Settings first." : ""}
              </p>
            ) : null}

            <div>
              <label className="field-label" htmlFor="campaign-name">
                Campaign name
              </label>
              <input
                id="campaign-name"
                className="field"
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
            </div>

            <div>
              <label className="field-label" htmlFor="campaign-description">
                Description
              </label>
              <textarea
                id="campaign-description"
                className="field min-h-20"
                value={form.description}
                onChange={(event) => setForm({ ...form, description: event.target.value })}
                placeholder="What this campaign is testing and why."
              />
            </div>

            <div>
              <span className="field-label">Channel</span>
              <div className="grid grid-cols-5 gap-1.5">
                {CHANNELS.map((channel) => {
                  const Icon = channel.icon;
                  const active = form.channel === channel.value;
                  const available = scenarios.some((scenario) => scenario.channel === channel.value);
                  return (
                    <button
                      key={channel.value}
                      type="button"
                      onClick={() => updateChannel(channel.value)}
                      className={clsx(
                        "flex flex-col items-center gap-1.5 rounded-lg border px-1 py-2.5 transition",
                        active
                          ? "border-brand-500 bg-brand-500/10 text-brand-600"
                          : "border-line bg-surface text-muted hover:border-line-strong hover:text-ink",
                        !available && !active && "opacity-45",
                      )}
                      title={available ? channel.label : `No approved ${channel.label} scenario yet`}
                    >
                      <Icon size={16} />
                      <span className="text-[0.62rem] font-bold">{channel.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <label className="field-label" htmlFor="campaign-scenario">
                Approved scenario
              </label>
              <select
                id="campaign-scenario"
                className="field"
                value={form.scenario_id}
                onChange={(event) => setForm({ ...form, scenario_id: event.target.value })}
                disabled={channelScenarios.length === 0}
              >
                {channelScenarios.length === 0 ? (
                  <option value="">No approved {channelMeta(form.channel).label} scenario</option>
                ) : (
                  channelScenarios.map((scenario) => (
                    <option key={scenario.id} value={scenario.id}>
                      {scenario.title}
                    </option>
                  ))
                )}
              </select>
              {channelScenarios.length === 0 ? (
                <p className="field-hint">
                  Generate and approve a {channelMeta(form.channel).label} scenario in Scenario Studio first.
                </p>
              ) : null}
              {(form.channel === "email" || form.channel === "qr") && selectedConnection?.provider === "business_smtp" ? (
                <p className="field-hint">
                  Each selected employee receives this scenario with their own name and tracking link.
                </p>
              ) : null}
            </div>

            <div>
              <div className="flex items-center justify-between">
                <span className="field-label !mb-0">Target employees</span>
                <span className="text-[0.72rem] font-semibold text-muted">{selectedEmployees.length} selected</span>
              </div>
              <div className="mt-2 max-h-64 space-y-2 overflow-y-auto rounded-xl border border-line bg-surface-muted p-2">
                {employeeGroups.length === 0 ? (
                  <p className="px-2.5 py-2 text-[0.78rem] text-subtle">No employees in the directory yet.</p>
                ) : (
                  employeeGroups.map((group) => {
                    const groupIds = group.employees.map((employee) => employee.id);
                    const selectedInGroup = groupIds.filter((id) => selectedEmployees.includes(id)).length;
                    const allSelected = selectedInGroup === groupIds.length;
                    const someSelected = selectedInGroup > 0 && !allSelected;
                    return (
                      <div key={group.department} className="overflow-hidden rounded-lg border border-line/70 bg-surface">
                        <label className="flex cursor-pointer items-center gap-2.5 border-b border-line/70 px-2.5 py-2">
                          <input
                            type="checkbox"
                            checked={allSelected}
                            ref={(element) => {
                              if (element) element.indeterminate = someSelected;
                            }}
                            onChange={(event) =>
                              setSelectedEmployees((current) =>
                                event.target.checked
                                  ? [...current, ...groupIds.filter((id) => !current.includes(id))]
                                  : current.filter((id) => !groupIds.includes(id)),
                              )
                            }
                          />
                          <span className="min-w-0 flex-1 truncate text-[0.7rem] font-bold uppercase tracking-wide text-ink">
                            {group.department}
                          </span>
                          <span className="shrink-0 text-[0.68rem] font-semibold text-subtle">
                            {selectedInGroup}/{groupIds.length}
                          </span>
                        </label>
                        <div className="space-y-0.5 p-1">
                          {group.employees.map((employee) => {
                            const checked = selectedEmployees.includes(employee.id);
                            return (
                              <label
                                key={employee.id}
                                className={clsx(
                                  "flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[0.8rem] transition",
                                  checked ? "bg-brand-500/10 text-ink" : "text-muted hover:bg-surface-muted",
                                )}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={(event) =>
                                    setSelectedEmployees((current) =>
                                      event.target.checked
                                        ? [...current, employee.id]
                                        : current.filter((id) => id !== employee.id),
                                    )
                                  }
                                />
                                <span className="min-w-0 flex-1 truncate">
                                  <span className="font-semibold">{employee.full_name}</span>
                                  <span className="ml-1.5 text-subtle">{form.channel === "sms" ? (employee.phone || "No phone") : employee.email}</span>
                                </span>
                                <span className="numeric shrink-0 text-[0.7rem] font-bold text-subtle">
                                  {employee.risk_score}
                                </span>
                              </label>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            <p className="flex items-center gap-1.5 text-[0.82rem] text-muted">
              <ShieldCheck size={14} className="shrink-0 text-brand-500" />
              One administrator approves the campaign before it can launch.
            </p>

            <div>
              <label className="field-label" htmlFor="campaign-objective">
                Learning objective
              </label>
              <input
                id="campaign-objective"
                className="field"
                value={form.learning_objective}
                onChange={(event) => setForm({ ...form, learning_objective: event.target.value })}
              />
            </div>

            <button
              type="button"
              onClick={() => void handleCreate()}
              disabled={!canCreate || busy === "create"}
              className="btn-primary w-full"
            >
              {busy === "create" ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />}
              Create campaign
            </button>
          </div>
        </section> : null}

        {/* Workflow */}
        <section className="min-w-0 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="section-title">Launch queue</div>
              <h2 className="display-font mt-0.5 text-xl font-bold text-ink">Campaign workflow</h2>
            </div>
            <span className="badge badge-neutral">{campaigns.length} total</span>
          </div>

          {campaigns.length === 0 ? (
            <div className="card px-5 py-16 text-center">
              <Rocket className="mx-auto text-subtle" size={30} />
              <p className="mt-3 text-[0.92rem] font-semibold text-ink">No campaigns yet</p>
              <p className="mx-auto mt-1.5 max-w-sm text-[0.83rem] leading-relaxed text-muted">
                {canManage ? "Create one from the composer once you have an approved scenario." : "Campaigns appear here once they are created."}
              </p>
            </div>
          ) : (
            campaigns.map((campaign) => {
              const meta = channelMeta(campaign.channel);
              const ChannelIcon = meta.icon;
              const campaignAttempts = attempts.filter((row) => row.campaign_id === campaign.id);
              const attempt = campaignAttempts[0];
              const latestRun = runs.filter((row) => row.campaign_id === campaign.id).sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
              const launchable = canLaunchCampaign(campaign);
              const previewable = canPreviewCampaign(campaign);
              const contentPreview = contentPreviews[campaign.id];
              const showContentPreview = canManage && isOutboundChannel(campaign.channel) && previewable;
              const emailOrQr = campaign.channel === "email" || campaign.channel === "qr";
              const deliverable = !campaign.sandbox_mode && (emailOrQr || campaign.channel === "sms") && launchable;
              const smtpConnection = !campaign.sandbox_mode && connections.find((row) => row.id === campaign.email_connection_id && row.provider === "business_smtp");
              const showInboxTest = canApprove && emailTestAvailable && supportsInboxTest(campaign);
              const canSendTest = showInboxTest;

              return (
                <article key={campaign.id} className="card overflow-hidden">
                  <div className="flex flex-col gap-3 border-b border-line p-5 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="badge badge-brand">
                          <ChannelIcon size={11} />
                          {meta.label}
                        </span>
                        <StatusBadge value={campaign.status} />
                      </div>
                      <h3 className="display-font mt-2.5 text-lg font-bold text-ink">{campaign.name}</h3>
                      {campaign.description ? (
                        <p className="mt-1 text-[0.83rem] leading-relaxed text-muted">{campaign.description}</p>
                      ) : null}
                    </div>
                    <div className="flex shrink-0 gap-4 text-center">
                      <div>
                        <div className="numeric display-font text-lg font-bold text-ink">{campaign.target_count}</div>
                        <div className="text-[0.62rem] font-bold uppercase tracking-wide text-subtle">Targets</div>
                      </div>
                      <div>
                        <div className="numeric display-font text-lg font-bold text-ink">{campaign.scenario_count}</div>
                        <div className="text-[0.62rem] font-bold uppercase tracking-wide text-subtle">Variants</div>
                      </div>
                    </div>
                  </div>

                  {smtpConnection ? (
                    <p className="border-b border-line px-5 py-3 text-sm text-muted">
                      This campaign sends the approved scenario from <strong>{smtpConnection.sender_email}</strong>, personalized for each recipient.
                    </p>
                  ) : null}
                  {showInboxTest && session ? (
                    <CampaignEmailTestPanel
                      key={`${session.user.organization_id}-${session.user.id}-${campaign.id}`}
                      token={session.access_token}
                      campaignId={campaign.id}
                      isQr={campaign.channel === "qr"}
                      canSend={canSendTest}
                      initiallyOpen={campaign.id === firstTestCampaign?.id}
                      onCopy={copyValue}
                    />
                  ) : null}

                  {showContentPreview ? (
                    <div className="border-b border-line bg-surface-muted p-5">
                      {contentPreview?.preview ? (
                        <CampaignContentPreviewPanel preview={contentPreview.preview} employees={employees} organizationName={organizationName} onCopy={copyValue} />
                      ) : (
                        <p className="text-sm text-breach">{contentPreview?.error ?? "Recipient preview is loading."}</p>
                      )}
                    </div>
                  ) : null}

                  {attempt && (!showContentPreview || latestRun) && canSendTest ? (
                    <details className="border-b border-line bg-surface-muted px-5 py-3">
                      <summary className="cursor-pointer text-sm font-semibold text-ink">
                        {attempt.sandbox_mode ? "Sandbox scenario preview" : "Campaign delivery details"}
                      </summary>
                      <div className="mt-3">
                        <RecipientAttemptPreviews attempts={campaignAttempts} employees={employees} organizationName={organizationName} onCopy={copyValue} showLinks={canManage} />
                      </div>
                    </details>
                  ) : attempt && (!showContentPreview || latestRun) ? (
                    <div className="border-b border-line bg-surface-muted p-5">
                      {showContentPreview && latestRun ? <h4 className="mb-3 text-sm font-semibold text-ink">Recorded delivery details</h4> : null}
                      {attempt.sandbox_mode && emailOrQr ? (
                        <h4 className="mb-3 text-sm font-semibold text-ink">Sandbox scenario preview</h4>
                      ) : null}
                      <RecipientAttemptPreviews attempts={campaignAttempts} employees={employees} organizationName={organizationName} onCopy={copyValue} showLinks={canManage} />
                    </div>
                  ) : null}

                  {latestRun ? (
                    <div className="grid gap-px border-b border-line bg-line sm:grid-cols-4 lg:grid-cols-8">
                      <RunMetric label="State" value={latestRun.status} />
                      <RunMetric label="Queued" value={latestRun.queued_count} />
                      <RunMetric label="Processing" value={latestRun.processing_count} />
                      <RunMetric label="Accepted" value={latestRun.accepted_count} tone="text-signal" />
                      <RunMetric label="Bounced" value={latestRun.bounced_count} />
                      <RunMetric label="Suppressed" value={latestRun.suppressed_count} />
                      <RunMetric label="Failed" value={latestRun.failed_count} tone="text-breach" />
                      <RunMetric label="Unknown" value={latestRun.unknown_count} tone="text-caution" />
                    </div>
                  ) : null}

                  <div className="flex flex-wrap gap-2.5 p-5">
                    {canManage && campaign.status === "draft" ? (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={busy === campaign.id}
                        onClick={() =>
                          void runAction(
                            campaign.id,
                            () => requestCampaignApproval(session!.access_token, campaign.id),
                            "Approval requested.",
                          )
                        }
                      >
                        Request approval
                      </button>
                    ) : null}

                    {canApprove && campaign.status === "pending_approval" ? (
                      <button
                        type="button"
                        className="btn-primary btn-sm"
                        disabled={busy === campaign.id}
                        onClick={() =>
                          void runAction(
                            campaign.id,
                            () => approveCampaign(session!.access_token, campaign.id),
                            "Campaign approved and ready to launch.",
                          )
                        }
                      >
                        <CheckCircle2 size={13} />
                        Approve
                      </button>
                    ) : null}

                    {canManage && previewable ? (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={busy === campaign.id}
                        onClick={() =>
                          void runAction(
                            campaign.id,
                            async () => {
                              if (isOutboundChannel(campaign.channel)) {
                                const preview = await getCampaignContentPreview(session!.access_token, campaign.id);
                                setContentPreviews((current) => ({ ...current, [campaign.id]: { preview } }));
                              } else {
                                await launchCampaignSandbox(session!.access_token, campaign.id);
                              }
                            },
                            "Preview generated. No messages were sent.",
                            { refresh: !isOutboundChannel(campaign.channel) },
                          )
                        }
                      >
                        Preview campaign
                      </button>
                    ) : null}

                    {canManage && deliverable ? (
                      <button
                        type="button"
                        className="btn-primary btn-sm"
                        disabled={busy === campaign.id}
                        onClick={() =>
                          void runAction(
                            campaign.id,
                            async () => {
                              if (campaign.channel === "sms") {
                                await deliverCampaign(session!.access_token, campaign.id);
                              } else {
                                await createCampaignRun(session!.access_token, campaign.id, campaign.schedule_at);
                              }
                            },
                            campaign.channel === "sms"
                              ? "SMS campaign sent through the configured provider."
                              : `${meta.label} campaign queued for provider submission.`,
                          )
                        }
                      >
                        {busy === campaign.id ? (
                          <Loader2 size={13} className="animate-spin" />
                        ) : (
                          <Rocket size={13} />
                        )}
                        {meta.deliverLabel}
                      </button>
                    ) : null}

                    {canManage && (campaign.status === "active" || campaign.status === "paused") ? (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={busy === campaign.id}
                        title="Stop further launches and mark this campaign as completed in reports"
                        onClick={() => {
                          if (!window.confirm(`Mark "${campaign.name}" as completed? It cannot be launched again.`)) return;
                          void runAction(
                            campaign.id,
                            () => completeCampaign(session!.access_token, campaign.id),
                            "Campaign completed. Links already sent keep recording responses until they expire.",
                          );
                        }}
                      >
                        <CheckCircle2 size={13} />
                        Complete
                      </button>
                    ) : null}

                    {canApprove ? (
                      <button
                        type="button"
                        className="btn-danger btn-sm ml-auto"
                        disabled={busy === campaign.id}
                        onClick={() => void handleDelete(campaign)}
                        title="Delete this campaign"
                      >
                        {busy === campaign.id ? (
                          <Loader2 size={13} className="animate-spin" />
                        ) : (
                          <Trash2 size={13} />
                        )}
                        Delete
                      </button>
                    ) : null}
                  </div>
                </article>
              );
            })
          )}
        </section>
      </div>

      {/* Delivery ledger */}
      <section className="card overflow-hidden">
        <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-4">
          <h2 className="display-font text-lg font-bold text-ink">Delivery attempts</h2>
          <span className="badge badge-neutral">{attempts.length} recorded</span>
        </div>
        {attempts.length === 0 ? (
          <p className="px-5 py-12 text-center text-[0.85rem] text-muted">
            No delivery attempts yet. Launch a campaign to populate the ledger.
          </p>
        ) : (
          <ul className="divide-y divide-line">
            {attempts.map((attempt) => {
              const meta = channelMeta(attempt.channel);
              const ChannelIcon = meta.icon;
              const employee = employees.find((row) => row.id === attempt.employee_id);
              const preview = personalizePreviewPayload(attempt.preview_payload, canManage ? employee : undefined, organizationName, attempt.channel);
              return (
                <li key={attempt.id} className="p-5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="badge badge-brand">
                      <ChannelIcon size={11} />
                      {meta.label}
                    </span>
                    <StatusBadge value={attempt.status} />
                    {attempt.sandbox_mode ? <span className="badge badge-neutral">Sandbox</span> : null}
                    <span className="ml-auto text-[0.74rem] text-subtle">
                      {attempt.delivered_at ? new Date(attempt.delivered_at).toLocaleString() : "Not delivered"}
                    </span>
                  </div>
                  <div className="mt-2.5 text-[0.9rem] font-semibold text-ink">
                    {preview.subject ?? "Simulation asset"}
                  </div>
                  <div className="mt-3">
                    <AttemptPreview attempt={attempt} employee={employee} organizationName={organizationName} onCopy={copyValue} compact showLinks={canManage} />
                  </div>
                  {attempt.preview_payload.sandbox_reason ? (
                    <p className="mt-3 rounded-lg border border-caution/25 bg-caution/8 px-3 py-2 text-[0.8rem] leading-relaxed text-caution">
                      {attempt.preview_payload.sandbox_reason}
                    </p>
                  ) : null}
                  {attempt.preview_payload.error ? (
                    <p className="mt-3 rounded-lg border border-breach/20 bg-breach/8 px-3 py-2 text-[0.8rem] text-breach">
                      {attempt.preview_payload.error}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}

/* ------------------------------------------------- channel-aware previews */

export function CampaignContentPreviewPanel({
  preview, employees, organizationName, onCopy,
}: {
  preview: CampaignContentPreview;
  employees: Employee[];
  organizationName?: string;
  onCopy: (value?: string) => void;
}) {
  // Display models only: these are never persisted as deliveries or issued tokens.
  const displayAttempts: DeliveryAttempt[] = preview.recipients.map((recipient) => ({
    id: `content-preview-${recipient.employee_id}`,
    campaign_id: preview.campaign_id,
    employee_id: recipient.employee_id,
    channel: preview.channel,
    status: "preview",
    sandbox_mode: true,
    preview_payload: recipient.preview_payload,
    retry_count: 0,
  }));
  return (
    <div className="space-y-3">
      <h4 className="text-sm font-semibold text-ink">Recipient preview</h4>
      {displayAttempts.length ? (
        <RecipientAttemptPreviews attempts={displayAttempts} employees={employees} organizationName={organizationName} onCopy={onCopy} showLinks />
      ) : (
        <p className="text-sm text-muted">No eligible recipients are available for this campaign.</p>
      )}
      <p className="text-xs text-muted">Review each recipient before approval. Previewing does not send messages or record activity. Personalized links and QR codes are created at launch.</p>
    </div>
  );
}

export function RecipientAttemptPreviews({
  attempts, employees, organizationName, onCopy, showLinks,
}: {
  attempts: DeliveryAttempt[];
  employees: Employee[];
  organizationName?: string;
  onCopy: (value?: string) => void;
  showLinks: boolean;
}) {
  const [selectedEmployeeId, setSelectedEmployeeId] = useState("");
  const seenEmployees = new Set<string>();
  const unique = attempts.filter((attempt) => {
    if (seenEmployees.has(attempt.employee_id)) return false;
    seenEmployees.add(attempt.employee_id);
    return true;
  });
  const employeesById = new Map(employees.map((employee) => [employee.id, employee]));
  const current = unique.find((row) => row.employee_id === selectedEmployeeId) ?? unique[0];
  if (!current) return null;
  const employee = showLinks ? employeesById.get(current.employee_id) : undefined;
  return (
    <div className="space-y-3">
      {showLinks && unique.length > 1 ? (
        <div>
          <label className="field-label" htmlFor={`preview-recipient-${current.campaign_id}`}>Preview recipient</label>
          <select id={`preview-recipient-${current.campaign_id}`} className="field" value={current.employee_id} onChange={(event) => setSelectedEmployeeId(event.target.value)}>
            {unique.map((attempt, index) => {
              const recipient = employeesById.get(attempt.employee_id);
              return <option key={attempt.employee_id} value={attempt.employee_id}>{recipient ? `${recipient.full_name} · ${recipient.email}` : `Recipient ${index + 1}`}</option>;
            })}
          </select>
        </div>
      ) : null}
      <AttemptPreview attempt={current} employee={employee} organizationName={organizationName} onCopy={onCopy} showLinks={showLinks} />
    </div>
  );
}

export function AttemptPreview({
  attempt,
  employee,
  organizationName,
  onCopy,
  compact = false,
  showLinks = true,
}: {
  attempt: DeliveryAttempt;
  employee?: Employee;
  organizationName?: string;
  onCopy: (value?: string) => void;
  compact?: boolean;
  /** Exercise links act on the employee's behalf, so read-only roles do not see them. */
  showLinks?: boolean;
}) {
  const recipient = showLinks && employee?.id === attempt.employee_id ? employee : undefined;
  const payload = personalizePreviewPayload(attempt.preview_payload ?? {}, recipient, organizationName, attempt.channel);
  const expired = Boolean(attempt.link_expires_at && new Date(attempt.link_expires_at).getTime() <= Date.now());

  if (!attempt.sandbox_mode && payload.provider === "business_smtp") {
    return (
      <div className="space-y-2.5">
        <div className="grid gap-2.5 sm:grid-cols-2">
          <Row label="Business SMTP sender" value={payload.sender_email} />
          {recipient ? <Row label="Recipient" value={`${recipient.full_name} <${payload.recipient ?? recipient.email}>`} /> : null}
          <Row label="Subject" value={payload.subject} />
          <Row label="Action" value={payload.cta_text} />
          <Row label="Landing domain" value={payload.landing_hostname} />
        </div>
        <p className="whitespace-pre-line text-sm leading-relaxed text-ink">{payload.body_text}</p>
      </div>
    );
  }

  if (attempt.channel === "qr") {
    if (!showLinks) {
      return <p className="text-[0.8rem] text-muted">The QR code is visible to campaign managers and administrators.</p>;
    }
    return <QrPosterPreview payload={payload} compact={compact} />;
  }

  if (attempt.channel === "vishing") {
    return (
      <div className="space-y-2.5">
        <div className="grid gap-2.5 sm:grid-cols-2">
          <Row label="Caller ID" value={payload.caller_id_display} mono />
          <Row label="Presents as" value={payload.spoofed_display_name} />
          <Row label="Call reason" value={payload.call_reason} />
          <Row label="Decision points" value={payload.script_step_count} />
        </div>
        {showLinks ? <LinkRow label="Call session" url={payload.call_url} onCopy={onCopy} expired={expired} /> : null}
        {payload.delivery_note ? <Note text={payload.delivery_note} /> : null}
      </div>
    );
  }

  if (attempt.channel === "deepfake") {
    return (
      <div className="space-y-2.5">
        <div className="grid gap-2.5 sm:grid-cols-2">
          <Row label="Impersonates" value={payload.sender_display_name} />
          <Row label="Modality" value={String(payload.modality ?? "").replace(/_/g, " ")} />
          <Row label="Requested action" value={payload.requested_action} />
          <Row label="Synthetic tells" value={payload.artifact_count} />
        </div>
        {showLinks ? <LinkRow label="Media session" url={payload.media_url} onCopy={onCopy} expired={expired} /> : null}
        {payload.delivery_note ? <Note text={payload.delivery_note} /> : null}
      </div>
    );
  }

  if (attempt.channel === "sms") {
    return (
      <div className="space-y-2.5">
        <div className="grid gap-2.5 sm:grid-cols-2">
          <Row label="Recipient" value={payload.recipient ?? "Preview only"} mono />
          <Row
            label="Length"
            value={
              payload.message_text !== attempt.preview_payload.message_text
                ? `${String(payload.message_text ?? "").length} chars · personalized preview`
                : payload.character_count
                ? `${payload.character_count} chars · ${payload.encoding ?? "GSM-7"} · ${payload.segment_count} segment(s)`
                : "—"
            }
          />
        </div>
        {payload.message_text ? (
          <p className="rounded-lg border border-line bg-surface p-3 text-[0.83rem] leading-relaxed text-ink">
            {payload.message_text}
          </p>
        ) : null}
        {showLinks && payload.preview_url ? (
          <LinkRow
            label={attempt.sandbox_mode ? "Sandbox landing page" : "Tracking link"}
            url={payload.preview_url}
            onCopy={onCopy}
            expired={expired}
          />
        ) : null}
      </div>
    );
  }

  return (
    <div className="space-y-2.5">
      <div className="grid gap-2.5 sm:grid-cols-2">
        {recipient ? <Row label="Recipient" value={`${recipient.full_name} <${payload.recipient ?? recipient.email}>`} /> : null}
        {!attempt.sandbox_mode ? (
          <>
            <Row
              label="From"
              value={payload.sender_name && payload.from_email ? `${payload.sender_name} <${payload.from_email}>` : payload.from_email}
            />
            <Row label="To" value={payload.recipient} mono />
          </>
        ) : null}
        <Row label="Subject" value={payload.subject} />
        <Row label="CTA" value={payload.cta_text} />
      </div>
      {payload.body_copy ? (
        <p className="whitespace-pre-line rounded-lg border border-line bg-surface p-3 text-[0.83rem] leading-relaxed text-ink">
          {payload.body_copy}
        </p>
      ) : null}
      {showLinks ? (
        <LinkRow label={attempt.sandbox_mode ? "Sandbox landing page" : "Tracking link"} url={payload.preview_url} onCopy={onCopy} expired={expired} />
      ) : null}
    </div>
  );
}

function Row({ label, value, mono }: { label: string; value?: React.ReactNode; mono?: boolean }) {
  return (
    <div>
      <div className="eyebrow">{label}</div>
      <div className={clsx("mt-0.5 text-[0.83rem] font-medium text-ink", mono && "numeric font-mono text-[0.79rem]")}>
        {value ?? "—"}
      </div>
    </div>
  );
}

function LinkRow({
  label,
  url,
  onCopy,
  expired = false,
}: {
  label: string;
  url?: string;
  onCopy: (value?: string) => void;
  expired?: boolean;
}) {
  if (!url) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2">
      <span className="eyebrow">{label}</span>
      <span className={clsx("numeric min-w-0 flex-1 truncate font-mono text-[0.76rem] text-muted", expired && "line-through")}>{url}</span>
      {expired ? (
        <span className="badge badge-neutral" title="This link no longer opens. Launch the campaign again for fresh links.">
          Expired
        </span>
      ) : (
        <>
          <button type="button" className="btn-ghost btn-sm" onClick={() => onCopy(url)}>
            <Copy size={12} />
            Copy
          </button>
          <a href={url} target="_blank" rel="noreferrer" className="btn-ghost btn-sm">
            <ExternalLink size={12} />
            Open
          </a>
        </>
      )}
    </div>
  );
}

function Note({ text }: { text: string }) {
  return (
    <p className="rounded-lg border border-brand-500/20 bg-brand-500/6 px-3 py-2 text-[0.78rem] leading-relaxed text-muted">
      {text}
    </p>
  );
}

function RunMetric({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="bg-surface px-4 py-3">
      <div className="text-[0.62rem] font-bold uppercase tracking-[0.1em] text-subtle">{label}</div>
      <div className={clsx("numeric mt-1 text-sm font-bold capitalize text-ink", tone)}>{String(value).replace(/_/g, " ")}</div>
    </div>
  );
}

function Stat({
  icon: Icon,
  label,
  value,
  tone,
}: {
  icon: LucideIcon;
  label: string;
  value: number;
  tone?: string;
}) {
  return (
    <div className="card-muted min-w-[94px] px-3 py-2.5">
      <div className="flex items-center gap-1.5 text-subtle">
        <Icon size={12} />
        <span className="text-[0.58rem] font-bold uppercase tracking-[0.1em]">{label}</span>
      </div>
      <div className={clsx("numeric display-font mt-1 text-lg font-bold", tone ?? "text-ink")}>{value}</div>
    </div>
  );
}
