// Typed client for the SADS API. The bearer token lives in sessionStorage only: it is
// gone when the tab closes, and it never appears in a URL. A sign-in link carries a
// one-time code instead, which is exchanged once for the token.

const PREFIX = "/api/v1";
const TOKEN_KEY = "sads.token";

export type Json = Record<string, unknown>;

export interface Check {
  ok: boolean;
  detail: string;
}
export interface Health {
  status: string;
  version: string;
  checks: Record<string, Check>;
  services: Record<string, Check>;
}
export interface KnowledgeDoc {
  id: string;
  scope: string;
  project_id: string | null;
  kind: string;
  source: string;
  path: string;
  title: string;
  body: string;
  task_id: string | null;
  promoted_from: string | null;
  edited_by: string | null;
  updated_at: string;
}
export interface KnowledgeHit {
  doc: KnowledgeDoc;
  snippet: string;
}
export interface IndexReport {
  added: number;
  updated: number;
  removed: number;
  unchanged: number;
}
export interface RunStats {
  role: string;
  provider_id: string;
  model: string;
  runs: number;
  succeeded: number;
  failed: number;
  success_rate: number | null;
  avg_duration_s: number | null;
}
export interface GateStats {
  gate: string;
  runs: number;
  passed: number;
  failed: number;
  skipped: number;
  pass_rate: number | null;
}
export interface Metrics {
  since: string;
  runs: RunStats[];
  gates: GateStats[];
  queue: Record<string, number>;
  tasks_by_state: Record<string, number>;
}
export interface Project {
  id: string;
  name: string;
  repo_path: string;
  default_branch: string;
  protected_branches: string[];
  classification: string;
  status: string;
  config: Json;
  /** Per-task budget chosen in SADS: null follows .sads/project.yaml, {} is no limit. */
  budget_override?: { per_task_usd?: number } | null;
  created_at: string;
}
export interface Mission {
  id: string;
  project_id: string;
  goal: string;
  status: string;
  plan: Json | null;
  integration_branch: string | null;
  delivered_commit: string | null;
  created_at: string;
  updated_at: string;
}
export interface QueuedMission {
  id: string;
  project_id: string;
  title: string;
  goal: string;
  status: "waiting" | "started";
  roadmap_id: string | null;
  mission_id: string | null;
  added_by: string;
  created_at: string;
  started_at: string | null;
}
export interface MissionQueue {
  project_id: string;
  waiting: QueuedMission[];
  started: QueuedMission[];
  blocked_by: { id: string; goal: string; status: string } | null;
  paused: boolean;
  mission_status: Record<string, string>;
}
export interface RoadmapMission {
  title: string;
  goal: string;
  phase: string;
}
export interface RoadmapProposal {
  summary: string;
  missions: RoadmapMission[];
}
export interface Roadmap {
  id: string;
  project_id: string;
  spec_path: string;
  instructions: string;
  status: "planning" | "proposed" | "approved" | "rejected" | "failed";
  proposal: RoadmapProposal | null;
  error: string;
  run_id: string | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
}
export interface Task {
  id: string;
  project_id: string;
  mission_id: string | null;
  plan_key: string | null;
  role: string;
  title: string;
  spec: string;
  kind: string;
  priority: number;
  state: string;
  attempt: number;
  max_attempts: number;
  required_gates: string[];
  branch: string | null;
  head_commit: string | null;
  last_error: string;
  handoff: string;
  updated_at: string;
  depends_on?: string[];
}
export interface MissionDetail extends Mission {
  tasks: Task[];
}
export interface Run {
  id: string;
  task_id: string | null;
  mission_id: string | null;
  purpose: string;
  role: string;
  provider_id: string;
  model: string;
  runtime: string;
  outcome: string;
  summary: string;
  error: string;
  denials: string[];
  tokens_in: number;
  tokens_out: number;
  cost_estimate: number;
  cost_is_estimate: boolean;
  started_at: string;
  ended_at: string | null;
}
export interface Transcript {
  run_id: string;
  truncated: boolean;
  entries: Json[];
}
export interface GateResult {
  id: string;
  task_id: string | null;
  mission_id: string | null;
  gate: string;
  command: string;
  status: string;
  exit_code: number | null;
  duration_s: number;
  log_sha256: string | null;
  commit_sha: string;
  created_at: string;
}
export interface AuditEvent {
  seq: number;
  ts: string;
  actor: string;
  action: string;
  target: string;
  decision: string;
  reason: string;
}
export interface AuditReport {
  ok: boolean;
  checked: number;
  first_broken_seq: number | null;
  detail: string;
}
export interface CostRow {
  day: string;
  provider_id: string;
  model: string;
  runs: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  estimated: boolean;
}
export interface Costs {
  since: string;
  total_usd: number;
  rows: CostRow[];
}
export interface Approval {
  id: string;
  project_id: string;
  task_id: string | null;
  mission_id: string | null;
  kind: string;
  payload: Json;
  requested_by: string;
  status: string;
  decided_by: string | null;
  reason: string;
  created_at: string;
}
export interface Preview {
  approval_id: string;
  kind: string;
  payload: Json;
  command: string | null;
  stat: string;
  diff: string;
  diff_truncated: boolean;
}
export interface ProviderModel {
  name: string;
  runtime: string;
  capabilities: string[];
  declared: string[]; // what providers.yaml says; capabilities adds the runtime's own
  rank: number;
  context_window: number | null;
  max_output_tokens: number;
  pricing: { input_per_mtok: number; output_per_mtok: number } | null;
  verification: string;
}
export interface ModelIn {
  name: string;
  capabilities: string[];
  rank: number;
  max_output_tokens: number;
  context_window: number | null;
  input_per_mtok: number | null;
  output_per_mtok: number | null;
}
export interface ProviderChange {
  enabled?: boolean;
  daily_budget_usd?: number | null;
  description?: string | null;
  base_url?: string | null;
  command?: string | null;
  timeout_s?: number | null;
  data_location?: string;
  api_key?: string; // the key itself: kept in the OS keychain
  api_key_ref?: string | null; // env://VAR or secret://name; null removes the key
}
export interface ProviderNew {
  id: string;
  type: string;
  description: string;
  data_location: string;
  base_url: string | null;
  command: string | null;
  api_key?: string;
  api_key_ref?: string | null;
  model: ModelIn;
}
export interface Routing {
  strategy: "quality" | "cost" | "local-first";
  preferences: string[];
  role_overrides: Record<string, string>;
  require_verified: boolean;
}
export interface ProviderSettings {
  routing: Routing;
  types: string[];
  capabilities: string[];
  data_locations: string[];
  editable: string[];
}
export interface Provider {
  id: string;
  type: string;
  enabled: boolean;
  data_location: string;
  description: string;
  has_api_key: boolean;
  api_key_ref: string | null;
  base_url: string | null;
  command: string | null;
  command_template: string[] | null;
  timeout_s: number;
  daily_budget_usd: number | null;
  paused: ProviderPause | null;
  models: ProviderModel[];
}
export interface SchedulerWorker {
  worker_id: string;
  host: string;
  pid: number;
  started_at: string;
  seen_at: string;
  active: number;
  alive: boolean;
}
export interface SchedulerState {
  running: boolean;
  detail: string;
  paused: boolean;
  paused_by: string | null;
  paused_since: string | null;
  concurrency: number | null;
  default_concurrency: number;
  max_concurrency: number;
  workers: SchedulerWorker[];
  started_from_dashboard: boolean;
}
export type SeriesGroup = "outcome" | "role" | "provider" | "model" | "project";
export interface Series {
  key: string;
  values: (number | null)[];
}
export interface SeriesSet {
  start: string;
  end: string;
  step: number;
  group: SeriesGroup;
  project: string | null;
  buckets: string[];
  panels: Record<"runs" | "active" | "duration" | "cost" | "tokens" | "gates" | "tasks", Series[]>;
  totals: {
    runs: number;
    cost: number;
    tokens: number;
    gates_passed: number;
    gates_failed: number;
    tasks_done: number;
    tasks_failed: number;
    peak_agents: number;
  };
}
export type WebhookKind = "slack" | "teams" | "discord" | "json";
export interface WebhookView {
  name: string;
  kind: WebhookKind;
  url_ref: string;
  events: string[];
  projects: string[];
  enabled: boolean;
  signed: boolean;
  last_ok_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
  waiting: number; // notices waiting to be sent again
}
export interface NotificationsState {
  language: "en" | "fr";
  dashboard_url: string | null;
  links_to: string;
  groups: Record<string, string[]>;
  kinds: string[];
  webhooks: WebhookView[];
}
export interface WebhookNew {
  name: string;
  kind: WebhookKind;
  url: string;
  events: string[];
}
export interface ProviderPause {
  reason: "credit" | "usage_limit" | "rate_limit" | "outage" | "network";
  since: string;
  until: string;
  detail: string;
  label: string;
}
export interface Event {
  seq: number;
  ts: string;
  topic: string;
  project_id: string | null;
  payload: Json;
}
export interface Verification {
  mission_id: string;
  commit: string;
  passed: boolean;
  results: Record<string, string>;
  report: string;
}
export interface Delivery {
  delivered: boolean;
  commit: string;
  approval: Approval;
}

export interface PreviewLink {
  url: string;
  commit: string;
  entry: string;
  expires_at: number;
}
export interface Template {
  name: string;
  description: string;
  files: string[];
}
export interface Role {
  name: string;
  title: string;
  description: string;
  read_only: boolean;
}
export interface PlannedTask {
  key: string;
  role: string;
  title: string;
  spec?: string;
  acceptance_criteria?: string[];
  kind?: string;
  priority?: number;
  depends_on?: string[];
  required_capabilities?: string[];
  required_gates?: string[] | null;
  max_attempts?: number;
  timeout_s?: number;
}
export interface Plan {
  summary?: string;
  tasks: PlannedTask[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
  window.dispatchEvent(new Event("sads-auth"));
}

function detailOf(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    return typeof detail === "string" ? detail : JSON.stringify(detail);
  }
  return fallback;
}

/** True when the API accepts ``token``. Nothing is stored. */
export async function checkToken(token: string): Promise<boolean> {
  const response = await fetch(`${PREFIX}/projects`, {
    headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
  });
  return response.ok;
}

/** The one-time sign-in code of a link made by `sads up` / `sads open`, if the address
 * holds one. It sits in the fragment, which the browser never sends to a server. */
export function loginCodeFromHash(): string | null {
  const match = /^#\/login\/([A-Za-z0-9_-]{16,128})$/.exec(location.hash);
  return match?.[1] ?? null;
}

/** Trade a one-time code for the API token. Null when the code is refused. */
export async function exchangeLoginCode(code: string): Promise<string | null> {
  const response = await fetch(`${PREFIX}/auth/exchange`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ code }),
  });
  if (!response.ok) return null;
  const data = (await response.json()) as { token?: unknown };
  return typeof data.token === "string" ? data.token : null;
}

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(PREFIX + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  const data: unknown = text ? JSON.parse(text) : null;
  if (response.status === 401) setToken(null);
  if (!response.ok) throw new ApiError(response.status, detailOf(data, response.statusText));
  return data as T;
}

const q = (params: Record<string, string | number | undefined>): string => {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== "");
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : "";
};

export const api = {
  health: () => request<Health>("GET", "/health"),
  projects: () => request<Project[]>("GET", "/projects"),
  addProject: (path: string) => request<Project>("POST", "/projects", { path }),
  reloadProject: (ref: string) =>
    request<Project>("POST", `/projects/${encodeURIComponent(ref)}/reload`),
  setProjectBudget: (ref: string, body: { follow_file?: boolean; per_task_usd?: number | null }) =>
    request<Project>("PUT", `/projects/${encodeURIComponent(ref)}/budget`, body),
  templates: () => request<Template[]>("GET", "/templates"),
  initProject: (body: { path: string; template: string; name?: string; description?: string }) =>
    request<Project>("POST", "/projects/init", body),
  roles: () => request<Role[]>("GET", "/roles"),
  editPlan: (id: string, plan: Plan) => request<Task[]>("PUT", `/missions/${id}/plan`, { plan }),
  previewLink: (id: string) => request<PreviewLink>("POST", `/missions/${id}/preview`),
  missions: (projectId?: string) =>
    request<Mission[]>("GET", `/missions${q({ project_id: projectId })}`),
  mission: (id: string) => request<MissionDetail>("GET", `/missions/${id}`),
  createMission: (project: string, goal: string) =>
    request<Mission>("POST", `/projects/${encodeURIComponent(project)}/missions`, { goal }),
  planAuto: (id: string) => request<Json>("POST", `/missions/${id}/plan-auto`),
  queue: (project: string) => request<MissionQueue>("GET", `/projects/${project}/queue`),
  addToQueue: (project: string, goals: { goal: string; title?: string }[]) =>
    request<MissionQueue>("POST", `/projects/${project}/queue`, { goals }),
  changeQueued: (id: string, change: { goal?: string; title?: string; index?: number }) =>
    request<MissionQueue>("PATCH", `/queue/${id}`, change),
  removeQueued: (id: string) => request<MissionQueue>("DELETE", `/queue/${id}`),
  roadmaps: (project: string) => request<Roadmap[]>("GET", `/projects/${project}/roadmaps`),
  proposeRoadmap: (project: string, spec: string, instructions: string) =>
    request<Roadmap>("POST", `/projects/${project}/roadmaps`, { spec, instructions }),
  editRoadmap: (id: string, proposal: RoadmapProposal) =>
    request<Roadmap>("PUT", `/roadmaps/${id}`, { proposal }),
  approveRoadmap: (id: string) => request<MissionQueue>("POST", `/roadmaps/${id}/approve`),
  rejectRoadmap: (id: string) => request<Roadmap>("POST", `/roadmaps/${id}/reject`, {}),
  approvePlan: (id: string, reason: string) =>
    request<Mission>("POST", `/missions/${id}/approve`, { reason }),
  cancelMission: (id: string, reason: string) =>
    request<Mission>("POST", `/missions/${id}/cancel`, { reason }),
  verifyMission: (id: string) => request<Verification>("POST", `/missions/${id}/verify`),
  deliverMission: (id: string) => request<Delivery>("POST", `/missions/${id}/deliver`),
  tasks: (params: { state?: string; mission_id?: string } = {}) =>
    request<Task[]>("GET", `/tasks${q(params)}`),
  task: (id: string) => request<Task>("GET", `/tasks/${id}`),
  cancelTask: (id: string, reason: string) =>
    request<Task>("POST", `/tasks/${id}/cancel`, { reason }),
  requeueTask: (id: string, reason: string) =>
    request<Task>("POST", `/tasks/${id}/requeue`, { reason }),
  runs: (params: { task_id?: string; mission_id?: string; limit?: number } = {}) =>
    request<Run[]>("GET", `/runs${q(params)}`),
  run: (id: string) => request<Run>("GET", `/runs/${id}`),
  transcript: (id: string) => request<Transcript>("GET", `/runs/${id}/transcript`),
  gates: (params: { task_id?: string; mission_id?: string } = {}) =>
    request<GateResult[]>("GET", `/gates${q(params)}`),
  gateLog: (id: string) => request<Transcript>("GET", `/gates/${id}/log`),
  audit: (params: { decision?: string; before?: number } = {}) =>
    request<AuditEvent[]>("GET", `/audit${q(params)}`),
  verifyAudit: () => request<AuditReport>("GET", "/audit/verify"),
  costs: (days = 30) => request<Costs>("GET", `/costs${q({ days })}`),
  approvals: (status?: string) => request<Approval[]>("GET", `/approvals${q({ status })}`),
  preview: (id: string) => request<Preview>("GET", `/approvals/${id}/preview`),
  decide: (id: string, approve: boolean, reason: string) =>
    request<Approval>("POST", `/approvals/${id}/${approve ? "approve" : "reject"}`, { reason }),
  providers: () => request<Provider[]>("GET", "/providers"),
  providerSettings: () => request<ProviderSettings>("GET", "/providers/settings"),
  changeRouting: (change: Partial<Pick<Routing, "strategy" | "preferences" | "require_verified">>) =>
    request<ProviderSettings>("PUT", "/providers/routing", change),
  addProvider: (p: ProviderNew) => request<Provider>("POST", "/providers", p),
  removeProvider: (id: string) => request<Provider[]>("DELETE", `/providers/${encodeURIComponent(id)}`),
  putModel: (id: string, m: ModelIn) => request<Provider>("POST", `/providers/${encodeURIComponent(id)}/models`, m),
  removeModel: (id: string, model: string) =>
    request<Provider>("DELETE", `/providers/${encodeURIComponent(id)}/models/${model.split("/").map(encodeURIComponent).join("/")}`),
  changeProvider: (id: string, change: ProviderChange) =>
    request<Provider>(
      "PATCH",
      `/providers/${encodeURIComponent(id)}`,
      change,
    ),
  series: (p: { from: string; to: string; group: SeriesGroup; project?: string; step?: number }) =>
    request<SeriesSet>("GET", `/metrics/series${q({ from: p.from, to: p.to, group: p.group, project: p.project, step: p.step })}`),
  notifications: () => request<NotificationsState>("GET", "/notifications"),
  addWebhook: (hook: WebhookNew) => request<NotificationsState>("POST", "/notifications/webhooks", hook),
  changeWebhook: (name: string, change: { enabled?: boolean; events?: string[]; url?: string; url_ref?: string }) =>
    request<NotificationsState>("PATCH", `/notifications/webhooks/${encodeURIComponent(name)}`, change),
  removeWebhook: (name: string) =>
    request<NotificationsState>("DELETE", `/notifications/webhooks/${encodeURIComponent(name)}`),
  testWebhook: (name: string) =>
    request<{ ok: boolean; error: string | null }>("POST", `/notifications/webhooks/${encodeURIComponent(name)}/test`),
  notificationSettings: (change: { language?: "en" | "fr"; dashboard_url?: string | null }) =>
    request<NotificationsState>("PUT", "/notifications/settings", change),
  scheduler: () => request<SchedulerState>("GET", "/scheduler"),
  pauseScheduler: () => request<SchedulerState>("POST", "/scheduler/pause"),
  resumeScheduler: () => request<SchedulerState>("POST", "/scheduler/resume"),
  startScheduler: () => request<SchedulerState>("POST", "/scheduler/start"),
  setConcurrency: (value: number | null) =>
    request<SchedulerState>("PUT", "/scheduler/concurrency", { value }),
  resumeProvider: (id: string) =>
    request<{ woken: number }>("POST", `/providers/${encodeURIComponent(id)}/resume`),
  testModel: (provider: string, model: string) =>
    request<{ ok: boolean; checks: Json; duration_s: number }>(
      "POST",
      `/providers/${encodeURIComponent(provider)}/models/${encodeURIComponent(model)}/test`,
    ),
  events: (after = 0, limit = 50) => request<Event[]>("GET", `/events${q({ after, limit })}`),
  latestEvents: (limit = 25) => request<Event[]>("GET", `/events${q({ latest: "true", limit })}`),
  knowledge: (project?: string) => request<KnowledgeDoc[]>("GET", `/knowledge${q({ project })}`),
  searchKnowledge: (query: string, project?: string) =>
    request<KnowledgeHit[]>("GET", `/knowledge/search${q({ q: query, project })}`),
  knowledgeDoc: (id: string) => request<KnowledgeDoc>("GET", `/knowledge/${id}`),
  editKnowledge: (id: string, title: string, body: string) =>
    request<KnowledgeDoc>("PUT", `/knowledge/${id}`, { title, body }),
  promoteKnowledge: (id: string) => request<Approval>("POST", `/knowledge/${id}/promote`),
  reindexKnowledge: (project?: string) =>
    request<IndexReport>("POST", `/knowledge/reindex${q({ project })}`),
  metrics: (days = 7) => request<Metrics>("GET", `/metrics${q({ days })}`),
};

/** Live events over the WebSocket. Authenticates with the first message and resumes
 * from the last sequence number after a reconnect. Returns a function that closes it. */
export function subscribe(
  onEvent: (event: Event) => void,
  onStatus: (connected: boolean) => void,
): () => void {
  let socket: WebSocket | null = null;
  let last: number | undefined;
  let stopped = false;
  let retry: ReturnType<typeof setTimeout> | undefined;

  const connect = () => {
    const token = getToken();
    if (!token || stopped) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}${PREFIX}/ws`);
    socket.onopen = () => socket?.send(JSON.stringify({ token, after: last }));
    socket.onmessage = (message) => {
      const data = JSON.parse(String(message.data)) as Json;
      if (data.type === "ready") {
        last = Number(data.after);
        onStatus(true);
      } else if (data.type === "event") {
        const event = data as unknown as Event;
        last = event.seq;
        onEvent(event);
      }
    };
    socket.onclose = (closed) => {
      onStatus(false);
      if (closed.code === 4401) {
        setToken(null);
        return;
      }
      if (!stopped) retry = setTimeout(connect, 2000);
    };
  };
  connect();
  return () => {
    stopped = true;
    if (retry) clearTimeout(retry);
    socket?.close();
  };
}
