import { type Page, expect, test } from "@playwright/test";

const TOKEN = process.env.SADS_E2E_TOKEN ?? "";

async function login(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByLabel("API token").fill(TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();
}

async function menu(page: Page, name: string): Promise<void> {
  // The main menu only: pages also hold links whose text contains these words.
  await page.getByRole("navigation", { name: "main" }).getByRole("link", { name, exact: true }).click();
}

async function api(page: Page, method: string, path: string, body?: unknown): Promise<unknown> {
  const response = await page.request.fetch(`/api/v1${path}`, {
    method,
    headers: { Authorization: `Bearer ${TOKEN}` },
    data: body,
  });
  expect(response.ok(), `${method} ${path}`).toBeTruthy();
  return response.json();
}

test.describe.configure({ mode: "serial" });

test.beforeEach(({ page }) => {
  // Any console error (including a CSP violation) fails the test.
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));
  (page as Page & { errors: string[] }).errors = errors;
});

test.afterEach(({ page }) => {
  const errors = (page as Page & { errors?: string[] }).errors ?? [];
  // HTTP errors the tests provoke on purpose are logged by the browser as "Failed to load
  // resource"; script errors and CSP violations ("Refused to ...") still fail the test.
  expect(errors.filter((e) => !e.startsWith("Failed to load resource"))).toEqual([]);
});

test("a wrong token is refused and a right one connects, live", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("API token").fill("not-the-token");
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText("This token was refused.")).toBeVisible();
  await page.getByLabel("API token").fill(TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByTestId("live-status")).toHaveText("Live");
  const headers = (await page.request.get("/")).headers();
  expect(headers["content-security-policy"]).toContain("default-src 'self'");
});

test("a sign-in link from 'sads open' signs in once, then leaves the address", async ({
  page,
}) => {
  const { code } = (await api(page, "POST", "/e2e/login-code")) as { code: string };
  await page.goto(`/#/login/${code}`);
  await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();
  await expect(page).toHaveURL(/#\/overview$/);
  await expect(page.getByTestId("live-status")).toHaveText("Live");

  // The same link a second time (in a fresh tab without the token) is refused.
  const other = await page.context().newPage();
  await other.goto(`/#/login/${code}`);
  await expect(other.getByText("This sign-in link is invalid, expired or already used.", {
    exact: false,
  })).toBeVisible();
  await expect(other.getByLabel("API token")).toBeVisible();
  await other.close();
});

test("overview shows health, task counts and pending approvals", async ({ page }) => {
  await login(page);
  await expect(page.getByText("database:")).toBeVisible();
  const counts = page.getByTestId("task-counts");
  await expect(counts).toContainText("needs_human");
  await expect(counts).toContainText("running");
  await expect(page.getByTestId("pending-count")).toHaveText("2");
});

test("the interface switches to French and remembers it", async ({ page }) => {
  await login(page);
  await page.getByLabel("Language").selectOption("fr");
  await expect(page.getByRole("link", { name: "Vue d'ensemble" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Approbations" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: "Missions et tâches" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "fr");
  await page.getByLabel("Langue").selectOption("en");
  await expect(page.getByRole("link", { name: "Overview" })).toBeVisible();
});

test("mission board, dependencies and a task's evidence", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  const board = page.getByTestId("board");
  await expect(board.locator(".column").nth(0)).toContainText("Show the new prices");
  await expect(board.locator(".column").nth(1)).toContainText("Audit the pricing change");
  await expect(board.locator(".column").nth(5)).toContainText("Update the price API");
  await expect(page.getByTestId("dependencies")).toContainText(
    "Show the new prices ← Update the price API",
  );
  await board.getByText("Update the price API").click();
  await expect(page.getByLabel("last-error")).toContainText("gate 'unit' failed");
  await expect(page.getByTestId("gate-table")).toContainText("unit");
  await page.getByRole("button", { name: "Log" }).click();
  await expect(page.getByTestId("gate-log")).toContainText("FAILED test_price.py::test_vat");
});

test("a waiting task names what it waits for, in French too", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  await page.getByTestId("board").getByText("Show the new prices").click();
  const facts = page.locator(".facts").first();
  await expect(facts).toContainText("Branch");
  await expect(facts).toContainText("not created yet");
  const prerequisites = page.getByTestId("prerequisites");
  await expect(prerequisites).toContainText("Update the price API");
  await expect(prerequisites).toContainText("starts on its own");
  await prerequisites.getByRole("link", { name: "Update the price API" }).click();
  await expect(page.getByLabel("last-error")).toContainText("gate 'unit' failed");
  await page.goBack();
  await page.getByLabel("Language").selectOption("fr");
  await expect(page.locator(".facts").first()).toContainText("Rôle");
  await expect(page.getByTestId("prerequisites")).toContainText("démarrera d'elle-même");
  await page.getByLabel("Langue").selectOption("en");
});

test("requeueing a task updates it and streams the event live", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  await page.getByTestId("board").getByText("Update the price API").click();
  await page.getByRole("button", { name: "Requeue" }).click();
  await expect(page.locator(".facts").first()).toContainText("ready");
  await menu(page, "Overview");
  await expect(page.getByTestId("live-events")).toContainText("needs_human → ready");
});

test("an event from outside the browser appears without reloading", async ({ page }) => {
  await login(page);
  await expect(page.getByTestId("live-status")).toHaveText("Live");
  const tasks = (await api(page, "GET", "/tasks?state=running")) as { id: string }[];
  const running = tasks[0];
  expect(running).toBeDefined();
  await api(page, "POST", `/tasks/${running?.id}/cancel`, { reason: "e2e" });
  await expect(page.getByTestId("live-events")).toContainText("running → cancelled");
});

test("runs show the transcript and refused actions", async ({ page }) => {
  await login(page);
  await menu(page, "Runs");
  await page.getByTestId("run-list").getByText("task · backend-engineer").click();
  await expect(page.getByTestId("transcript")).toContainText("[finish] Raised PRICE to 12.");
  await expect(page.getByText("pushing is reserved to SADS after approval")).toBeVisible();
  await expect(page.getByText("0.0123 (estimate)")).toBeVisible();
});

test("approvals preview the exact command and the delivery diff", async ({ page }) => {
  await login(page);
  await menu(page, "Approvals");
  const pending = page.getByTestId("pending-approvals");
  await expect(pending.getByLabel("command")).toHaveText("git reset --hard HEAD~1");
  await expect(pending.getByLabel("stat")).toContainText("app.py");
  await pending.getByText("diff", { exact: true }).click();
  await expect(pending.getByLabel("diff")).toContainText("+PRICE = 12");

  const command = pending.locator("article").filter({ hasText: "git reset --hard HEAD~1" });
  await command.getByLabel("Reason (optional)").fill("checked by e2e");
  await command.getByRole("button", { name: "Approve" }).click();
  await expect(pending.locator("article")).toHaveCount(1);
  await expect(page.getByText("checked by e2e")).toBeVisible();
});

test("security shows an intact chain and filters refusals", async ({ page }) => {
  await login(page);
  await menu(page, "Security");
  await expect(page.getByTestId("chain-status")).toContainText("Intact:");
  const table = page.getByTestId("audit-table");
  await expect(table).toContainText("tool:write_file");
  await page.getByLabel("Refusals only").check();
  await expect(table).not.toContainText("tool:write_file");
  await expect(table).toContainText("git push");
});

test("costs and providers", async ({ page }) => {
  await login(page);
  await menu(page, "Costs");
  await expect(page.getByTestId("cost-total")).toContainText("$0.0123");
  await menu(page, "Providers");
  await expect(page.getByText("local-llm (openai_compat)")).toBeVisible();
  await expect(page.getByRole("cell", { name: "coder", exact: true })).toBeVisible();
  await expect(page.getByText("unverified")).toBeVisible();
});

test("a provider out of credit is explained and can be resumed", async ({ page }) => {
  await login(page);
  const notice = page.getByTestId("paused-local-llm");
  await expect(notice).toContainText("local-llm has no credit or quota left.");
  await expect(notice).toContainText("without losing attempts");
  await expect(notice).toContainText("Top up the account");
  await expect(page.getByTestId("live-events")).toContainText("Provider local-llm paused: no credit left");
  await menu(page, "Providers");
  const onProviders = page.getByTestId("paused-local-llm");
  await expect(onProviders).toBeVisible();
  await onProviders.getByRole("button", { name: "Resume now" }).click();
  await expect(page.getByTestId("paused-local-llm")).toHaveCount(0);
  await menu(page, "Overview");
  await expect(page.getByTestId("paused-providers")).toHaveCount(0);
  await expect(page.getByTestId("live-events")).toContainText("Provider local-llm resumed");
});

test("projects can be registered from the dashboard, with errors shown", async ({ page }) => {
  await login(page);
  await menu(page, "Projects");
  await expect(page.getByRole("cell", { name: "shop", exact: true })).toBeVisible();
  await page.getByLabel("Repository path").fill("Z:/no/such/repository");
  await page.getByRole("button", { name: "Register a project" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
});

test("disconnecting forgets the token", async ({ page }) => {
  await login(page);
  await menu(page, "Settings");
  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByLabel("API token")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("API token")).toBeVisible();
});

test("knowledge stays within the selected project and lessons can be edited", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Knowledge", exact: true }).click();
  const list = page.getByTestId("knowledge-list");
  // Global only: shipped knowledge, no project entries.
  await expect(list).toContainText("Handling secrets in code and tests");
  await expect(list).not.toContainText("Pricing rules");
  await expect(list).not.toContainText("Warehouse stock plan");

  await page.getByLabel("Project").selectOption({ label: "shop" });
  await expect(list).toContainText("Pricing rules");
  await expect(list).toContainText("Lesson: Update the price API");
  await expect(list).not.toContainText("Warehouse stock plan");

  // The word "prices" is in both projects' documents; only shop's is found.
  await page.getByLabel("Words to look for").fill("prices");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(list).toContainText("Pricing rules");
  await expect(list).not.toContainText("Warehouse");

  await list.getByText("Pricing rules").click();
  await expect(page.getByText("This entry comes from files (repo)")).toBeVisible();
  await expect(page.getByLabel("knowledge-body")).toContainText("rounded to the cent");

  await page.getByLabel("Words to look for").fill("");
  await page.getByRole("button", { name: "Search" }).click();
  await list.getByText("Lesson: Update the price API").click();
  await expect(page.getByLabel("Content")).toHaveValue(/0\.1 \+ 0\.2 != 0\.3/);
  await page.getByLabel("Title", { exact: true }).fill("Round money with Decimal");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByTestId("knowledge-message")).toHaveText("Saved.");
  await expect(list).toContainText("Round money with Decimal");

  await page.getByRole("button", { name: "Request promotion to global" }).click();
  await expect(page.getByTestId("knowledge-message")).toContainText("Promotion requested");
  await menu(page, "Approvals");
  await expect(page.getByTestId("pending-approvals")).toContainText("knowledge_promote");
});

test("monitoring shows services, queue and statistics", async ({ page }) => {
  await login(page);
  await menu(page, "Monitoring");
  const services = page.getByTestId("services");
  await expect(services).toContainText("scheduler");
  await expect(services).toContainText("sads run");
  await expect(services).toContainText("provider:local-llm");
  await expect(page.getByTestId("queue")).toContainText("pending");
  await expect(page.getByTestId("run-stats")).toContainText("backend-engineer");
  await expect(page.getByTestId("gate-stats")).toContainText("unit");
  await expect(page.getByTestId("gate-stats")).toContainText("0%");
});

test("the start page checks readiness and launches a mission", async ({ page }) => {
  await login(page);
  await menu(page, "Start");
  const ready = page.getByTestId("readiness");
  await expect(ready).toContainText("A model provider is configured");
  await expect(ready).toContainText("The scheduler is running");
  await expect(ready).toContainText("start it with 'sads up'"); // no scheduler in this fixture
  await page.getByLabel("Project").selectOption({ label: "shop" });
  await page.getByLabel("Goal").fill("Show prices with two decimals everywhere");
  await page.getByRole("button", { name: "Create the mission and propose a plan" }).click();
  // Planning runs in the background; the mission page opens at once.
  await expect(page).toHaveURL(/#\/missions\/[0-9a-f]+$/);
  await expect(page.getByRole("heading", { name: "Show prices with two decimals everywhere" })).toBeVisible();
});

test("projects show their configuration, reload, and start from a template", async ({ page }) => {
  await login(page);
  const projects = (await api(page, "GET", "/projects")) as { name: string; repo_path: string }[];
  const shop = projects.find((p) => p.name === "shop");
  expect(shop).toBeDefined();
  const parent = (shop?.repo_path ?? "").replace(/[\\/][^\\/]+$/, "");

  await menu(page, "Projects");
  const row = page.getByTestId("project-table").getByRole("row", { name: /shop/ }).first();
  await row.getByRole("button", { name: "Configuration" }).click();
  await expect(page.getByLabel("config-shop")).toContainText("unit:");
  await expect(page.getByLabel("config-shop")).toContainText("command: [pytest]");
  // This fixture registered 'shop' without committing a project file: reloading says so.
  await row.getByRole("button", { name: "Reload" }).click();
  await expect(row.getByRole("alert")).toContainText("has no .sads/project.yaml");

  const form = page.getByTestId("template-form");
  await form.getByLabel("Template").selectOption("static-web");
  await form.getByLabel("Folder to create (absolute path)").fill(`${parent}/studio`);
  await form.getByLabel("Description (agents read it)").fill("Showcase for a photo studio.");
  await form.getByRole("button", { name: "Create the project" }).click();
  await expect(page.getByTestId("template-created")).toContainText("Project studio created");
  await expect(page.getByTestId("project-table")).toContainText("site-check");
  const studio = page.getByTestId("project-table").getByRole("row", { name: /studio/ }).first();
  await studio.getByRole("button", { name: "Reload" }).click();
  await expect(studio.getByText("Configuration reloaded.")).toBeVisible();

  // The same folder again: refused, nothing overwritten.
  await form.getByLabel("Folder to create (absolute path)").fill(`${parent}/studio`);
  await form.getByRole("button", { name: "Create the project" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "studio" })).toContainText("nothing was written");
});

test("the per-task budget of a project is set from the dashboard, without touching its file", async ({ page }) => {
  await login(page);
  await menu(page, "Projects");
  const row = page.getByTestId("project-table").getByRole("row", { name: /shop/ }).first();
  const amount = row.getByLabel("Budget per task for shop (USD)");
  await expect(row).toContainText("from .sads/project.yaml");

  await amount.fill("0");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByRole("alert")).toContainText("above 0 and up to 1000");

  await amount.fill("5");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByRole("status")).toContainText("Saved");
  await expect(row).toContainText("set here");
  let shop = (await api(page, "GET", "/projects/shop")) as { budget_override: unknown; config: { budget?: unknown } };
  expect(shop.budget_override).toEqual({ per_task_usd: 5 });

  await amount.fill("");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(amount).toHaveValue("");
  await expect(amount).toHaveAttribute("placeholder", "no limit");
  shop = (await api(page, "GET", "/projects/shop")) as typeof shop;
  expect(shop.budget_override).toEqual({});

  await row.getByRole("button", { name: "Use the file's value" }).click();
  await expect(row).toContainText("from .sads/project.yaml");
  await expect(row.getByRole("button", { name: "Use the file's value" })).toHaveCount(0);
  shop = (await api(page, "GET", "/projects/shop")) as typeof shop;
  expect(shop.budget_override).toBeNull();
});

test("a mission shows its progress, its graph and a sandboxed preview", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  // Earlier tests requeued one task and cancelled another; cancelled tasks do not count.
  await expect(page.getByTestId("mission-progress")).toContainText("0 of 2 tasks done");
  const graph = page.getByTestId("dependency-graph");
  await expect(graph.locator(".graph-node")).toHaveCount(3);
  await expect(graph.locator(".graph-edge")).toHaveCount(1);
  await expect(graph.locator(".node-cancelled")).toContainText("Audit the pricing change");
  await expect(graph.locator(".node-ready")).toContainText("Update the price API");

  await page.getByRole("button", { name: "Preview the result" }).click();
  const link = page.getByTestId("preview-link");
  await expect(link).toContainText("site/index.html");
  const [preview] = await Promise.all([page.waitForEvent("popup"), link.click()]);
  await expect(preview.getByRole("heading", { name: "New prices" })).toBeVisible();
  // The stylesheet loads under the same signed prefix; the page's script does not run.
  await expect(preview.getByRole("heading", { name: "New prices" })).toHaveCSS(
    "color",
    "rgb(200, 30, 30)",
  );
  await expect(preview).toHaveTitle("Shop");
  const opaque = await preview.evaluate(() => {
    try {
      return sessionStorage.length < 0;
    } catch {
      return true; // a sandboxed page has an opaque origin: no storage
    }
  });
  expect(opaque).toBe(true);
  await preview.close();
});

test("a proposed plan can be edited before approval", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Add a FAQ page").click();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const editor = page.getByTestId("plan-editor");
  const task = (key: string) =>
    editor.locator("fieldset").filter({ has: page.locator("legend", { hasText: new RegExp(`^${key}$`) }) });
  await task("links").getByRole("button", { name: "Remove" }).click();
  await editor.getByLabel("New task key").fill("review");
  await editor.getByRole("button", { name: "Add a task" }).click();
  const review = task("review");
  await review.getByLabel("Title").fill("Review the FAQ");
  await review.getByLabel("Role").selectOption("code-reviewer");
  await review.getByLabel("Kind").selectOption("analysis");
  await review.getByRole("checkbox", { name: "faq" }).check();
  await editor.getByRole("button", { name: "Save the plan" }).click();
  await expect(page.getByTestId("plan-editor")).toHaveCount(0);
  const board = page.getByTestId("board");
  await expect(board).toContainText("Review the FAQ");
  await expect(board).not.toContainText("Link the FAQ from the menu");
  await expect(page.getByTestId("dependencies")).toContainText("Review the FAQ ← Write the FAQ page");
  await expect(page.getByRole("button", { name: "Approve plan" })).toBeVisible();
});

test("costs show the daily chart and the budget meter", async ({ page }) => {
  await login(page);
  await menu(page, "Costs");
  const meters = page.getByTestId("budget-meters");
  await expect(meters).toContainText("local-llm");
  await expect(meters).toContainText("over 80 %");
  const bars = page.getByTestId("daily-bars");
  await expect(bars.locator(".chart-bar")).toHaveCount(1);
  await bars.locator(".chart-hit").last().hover();
  await expect(page.getByTestId("chart-tip")).toContainText("$0.0123");
  await expect(meters).toContainText("$0.0123 / $0.015");
});

test("an agent at work can be followed live from its task", async ({ page }) => {
  await login(page);
  await expect(page.getByTestId("working-now")).toContainText("task · security-auditor");
  await page.getByTestId("working-now").getByRole("link").first().click();
  await expect(page.getByTestId("live-run")).toBeVisible();
  await expect(page.getByTestId("live-run").getByTestId("transcript")).toContainText(
    "Raised PRICE to 12.",
  );
});

test("the overview charts agents over time and explains events in words", async ({ page }) => {
  await login(page);
  await expect(page.getByTestId("kpi-working")).toContainText("1");
  const timeline = page.getByTestId("run-timeline");
  await expect(timeline).toBeVisible();
  await timeline.locator(".tl-row", { hasText: "security-auditor" }).hover();
  await expect(page.getByTestId("timeline-tip")).toContainText("security-auditor");
  await expect(page.getByTestId("timeline-tip")).toContainText("running");
  // runs per hour, by outcome: the last hour holds the agent at work
  const bars = page.getByTestId("activity-bars");
  await expect(bars.locator(".act-running")).toHaveCount(1);
  await bars.locator(".chart-hit").last().hover();
  await expect(page.getByTestId("activity-tip")).toContainText("1 running");
  // the figures carry their trend lines
  await expect(page.getByTestId("kpi-working").getByRole("img", { name: "Runs per hour, last 24 hours" })).toBeVisible();
  // events are sentences, loaded from history, never raw JSON
  const events = page.getByTestId("live-events");
  await expect(events.locator("li").first()).toBeVisible();
  await expect(events).not.toContainText('{"');
  // the mission page shows the same sessions on its own time axis
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  await expect(page.getByTestId("run-timeline")).toContainText("backend-engineer");
  await expect(page.getByTestId("dependency-graph")).toBeVisible();
});

test("notifications can be switched on in the settings", async ({ page, context }) => {
  await context.grantPermissions(["notifications"]);
  await login(page);
  await menu(page, "Settings");
  const box = page.getByRole("checkbox", { name: /Desktop notification/ });
  await box.click(); // switched on once the browser grants permission (asynchronous)
  await expect(box).toBeChecked();
  expect(await page.evaluate(() => localStorage.getItem("sads.notify"))).toBe("on");
  await box.click();
  await expect(box).not.toBeChecked();
  expect(await page.evaluate(() => localStorage.getItem("sads.notify"))).toBe("off");
});

test("the scheduler and the providers can be steered from the dashboard", async ({ page }) => {
  await login(page);
  const card = page.getByTestId("scheduler");
  await expect(page.getByTestId("scheduler-mode")).toHaveText("Not running");
  await expect(card.getByRole("button", { name: "Start the scheduler" })).toBeVisible();

  await api(page, "POST", "/e2e/heartbeat"); // a scheduler is now alive
  await page.reload();
  await expect(page.getByTestId("scheduler-mode")).toHaveText("Running");
  await expect(card.getByRole("img", { name: "1 of 2 task slots in use" })).toBeVisible();
  await card.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByTestId("scheduler-mode")).toHaveText("Paused");
  await expect(card).toContainText("Paused by user:owner");

  const stepper = page.getByTestId("concurrency");
  await stepper.getByRole("button", { name: "One task more at once" }).click();
  await expect(stepper.locator("output")).toHaveText("3");
  await expect(card.getByRole("img", { name: "1 of 3 task slots in use" })).toBeVisible();
  await stepper.getByRole("button", { name: "back to the default (2)" }).click();
  await expect(stepper.locator("output")).toHaveText("2");
  await card.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByTestId("scheduler-mode")).toHaveText("Running");

  // Settings show the same card, with the processes behind it.
  await menu(page, "Settings");
  await expect(page.getByTestId("scheduler")).toContainText("e2e · pid 4242");

  // Providers: a daily budget and the on/off switch, written to providers.yaml.
  await page.getByRole("navigation", { name: "main" }).getByRole("link", { name: "Providers" }).click();
  const budget = page.getByRole("spinbutton", { name: "Daily budget" });
  await budget.fill("2.5");
  await page.locator(".budget-form").getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
  const providers = (await api(page, "GET", "/providers")) as { daily_budget_usd: number }[];
  expect(providers[0]?.daily_budget_usd).toBe(2.5);
  const toggle = page.getByRole("switch", { name: "In use" });
  await toggle.uncheck({ force: true });
  await expect(page.getByText("off: SADS does not use it")).toBeVisible();
  await expect(toggle).toBeEnabled(); // one change at a time
  await toggle.check({ force: true });
  await expect(toggle).toBeChecked();
});

test("team notifications can be added, tested, switched and removed", async ({ page }) => {
  await login(page);
  const hook = (await api(page, "GET", "/e2e/hook")) as { url: string };
  await page.getByRole("navigation", { name: "main" }).getByRole("link", { name: "Settings" }).click();
  const card = page.getByTestId("webhooks");
  await expect(card).toContainText("No webhook yet.");

  const form = page.getByRole("form", { name: "Add a webhook" });
  await form.getByLabel("Name").fill("team");
  await form.getByLabel("Service").selectOption("slack");
  await form.getByLabel("Webhook address").fill("http://hooks.example.test/x");
  await form.getByRole("checkbox", { name: /Problems/ }).uncheck();
  await form.getByRole("button", { name: "Add" }).click();
  await expect(form.getByRole("alert")).toContainText("https://"); // refused, nothing stored

  await form.getByLabel("Webhook address").fill(hook.url);
  await form.getByRole("button", { name: "Add" }).click();
  const row = page.getByTestId("hook-team");
  await expect(row).toContainText("secret://webhook-team");
  await expect(row).toContainText("Needs you, Finished");
  await expect(row.getByTestId("hook-status")).toHaveText("nothing sent yet");
  await expect(form.getByLabel("Webhook address")).toHaveValue("");
  await expect(page.getByText(hook.url)).toHaveCount(0); // the address is never shown

  await row.getByRole("button", { name: "Send a test" }).click();
  await expect(row.getByRole("status")).toHaveText("Test delivered: check the channel.");
  await expect(row.getByTestId("hook-status")).toContainText("✓ sent");
  const received = (await api(page, "GET", "/e2e/hook")) as { received: { text: string }[] };
  expect(received.received.at(-1)?.text).toContain("*Test from SADS*");

  // A new address: typed once, kept in the keychain, never shown again.
  await row.getByRole("button", { name: "Change the address of team" }).click();
  await row.getByLabel("New address").fill("http://hooks.example.test/y");
  await row.getByRole("button", { name: "Save the address" }).click();
  await expect(row.getByRole("alert")).toContainText("https://");
  await row.getByLabel("New address").fill(hook.url);
  await row.getByRole("button", { name: "Save the address" }).click();
  await expect(row.getByText("New address saved: send a test.")).toBeVisible();
  await expect(row.getByLabel("New address")).toHaveCount(0);
  await expect(page.getByText(hook.url)).toHaveCount(0);

  await row.getByRole("switch", { name: "Send to team" }).uncheck({ force: true });
  await expect(row.getByRole("switch", { name: "Send to team" })).not.toBeChecked();
  await card.getByLabel("Language of the messages").selectOption("fr");
  await expect
    .poll(async () => ((await api(page, "GET", "/notifications")) as { language: string }).language)
    .toBe("fr");
  const state = (await api(page, "GET", "/notifications")) as {
    language: string;
    webhooks: { enabled: boolean }[];
  };
  expect(state.language).toBe("fr");
  expect(state.webhooks[0]?.enabled).toBe(false);

  page.once("dialog", (d) => void d.accept());
  await row.getByRole("button", { name: "Remove team" }).click();
  await expect(card).toContainText("No webhook yet.");
});

test("charts show the period, zoom by dragging, isolate a series and show a table", async ({ page }) => {
  await login(page);
  await menu(page, "Charts");
  await expect(page.getByRole("button", { name: "24 h" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("stat-runs")).toContainText("2");
  const runs = page.getByTestId("panel-runs");
  await expect(runs.getByRole("button", { name: /failed/ })).toBeVisible();
  await expect(runs.getByRole("button", { name: /running/ })).toBeVisible();
  await expect(page.getByTestId("panel-gates").getByRole("button", { name: /failed\s*1/ })).toBeVisible();

  // The legend isolates one series, and a second click shows them all again.
  const failed = runs.getByRole("button", { name: /failed/ });
  await failed.click();
  await expect(failed).toHaveAttribute("aria-pressed", "true");
  await expect(runs.getByRole("img")).not.toHaveAccessibleName(/running/);
  await failed.click();
  await expect(runs.getByRole("img")).toHaveAccessibleName(/running/);

  // Hovering shows the values of that moment; every panel follows the same crosshair.
  const plot = page.getByTestId("panel-runs-plot");
  const box = (await plot.boundingBox())!;
  // The running run is in the last 15-minute interval, or in the one before when the clock
  // passed a quarter hour since the server started: hover the last few intervals.
  // (retried: the first move can land while the panel still animates)
  const step = box.width / 96; // 24 h in 15-minute intervals
  await expect(async () => {
    let seen = "";
    for (let k = 0; k < 4 && !seen.includes("running"); k++) {
      const x = box.x + box.width - 3 - k * step;
      await page.mouse.move(x - 2, box.y + box.height / 2);
      await page.mouse.move(x, box.y + box.height / 2);
      const tip = page.getByTestId("panel-runs-tip");
      seen = (await tip.count()) ? ((await tip.textContent()) ?? "") : "";
    }
    expect(seen).toContain("running");
  }).toPass({ timeout: 10_000 });

  // Dragging across the plot zooms in; Back returns to the previous range.
  const before = await page.getByTestId("charts-range").textContent();
  await page.mouse.move(box.x + box.width * 0.5, box.y + 20);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width - 2, box.y + 30, { steps: 6 });
  await page.mouse.up();
  await expect(page.getByRole("button", { name: "24 h" })).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("charts-range")).not.toHaveText(before ?? "");
  await page.getByRole("button", { name: "Back" }).click();
  await expect(page.getByRole("button", { name: "24 h" })).toHaveAttribute("aria-pressed", "true");

  // The same numbers as a table, then grouped by role.
  await runs.getByRole("button", { name: "Table" }).click();
  await expect(runs.getByRole("table")).toContainText("failed");
  await runs.getByRole("button", { name: "Chart" }).click();
  await page.getByLabel("Group by").selectOption("role");
  await expect(runs.getByRole("button", { name: /security-auditor/ })).toBeVisible();
  await expect(page.getByTestId("panel-runs").getByRole("heading")).toHaveText("Runs started, by role");

  // The address carries the view: opened elsewhere, it shows the same period and grouping.
  await page.getByRole("button", { name: "7 days" }).click();
  await expect(page).toHaveURL(/#\/charts\?range=7d&group=role/);
  const link = page.url();
  await menu(page, "Overview");
  await page.goto(link);
  await expect(page.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Group by")).toHaveValue("role");
  await expect(page.getByTestId("panel-runs").getByRole("heading")).toHaveText("Runs started, by role");
});

test("providers can be edited, given a key and models, added and removed", async ({ page }) => {
  await login(page);
  await menu(page, "Providers");

  // How SADS chooses a model.
  const routing = page.getByRole("form", { name: "How SADS chooses a model" });
  await routing.getByLabel("Strategy").selectOption("cost");
  await routing.getByRole("button", { name: "Save" }).click();
  await expect(routing.getByRole("status")).toContainText("Saved");
  const conf = (await api(page, "GET", "/providers/settings")) as { routing: { strategy: string } };
  expect(conf.routing.strategy).toBe("cost");

  // A typed key goes to the keychain: only its reference is shown.
  await page.getByRole("button", { name: "Edit the settings of local-llm" }).click();
  const form = page.getByRole("form", { name: "Edit the settings of local-llm" });
  await form.getByLabel("Timeout of one call (s)").fill("120");
  await form.getByRole("radio", { name: "type a key" }).check();
  await form.getByLabel("The key").fill("sk-e2e-secret");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form).toHaveCount(0);
  await expect(page.getByTestId("key-local-llm")).toHaveText("secret://provider-local-llm");
  await expect(page.getByText("sk-e2e-secret")).toHaveCount(0);

  // A second model with its prices, then removed.
  await page.getByRole("button", { name: "Add a model" }).click();
  const model = page.getByRole("form", { name: "Add a model" });
  await model.getByLabel("Model name (as the provider writes it)").fill("org/big");
  await model.getByLabel("$ per million input tokens").fill("1");
  await model.getByLabel("$ per million output tokens").fill("4");
  await model.getByRole("checkbox", { name: "tool_use" }).check();
  await model.getByRole("button", { name: "Add the model" }).click();
  const row = page.getByRole("row", { name: /org\/big/ });
  await expect(row).toContainText("$1 / $4");
  await expect(row).toContainText("sads_agent");
  page.once("dialog", (d) => void d.accept());
  await row.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByRole("row", { name: /org\/big/ })).toHaveCount(0);

  // A new provider for a local model server, then removed.
  await page.getByRole("button", { name: "Add a provider" }).click();
  const add = page.getByRole("form", { name: "Add a provider" });
  await add.getByLabel("Name (lowercase, digits, - and _)").fill("ollama");
  await add.getByLabel("API address").fill("http://127.0.0.1:11434/v1");
  await add.getByLabel("Data location").selectOption("local");
  await add.getByLabel("Model name (as the provider writes it)").fill("qwen2.5-coder");
  await add.getByRole("button", { name: "Add the provider" }).click();
  const card = page.locator("section", { has: page.getByRole("heading", { name: "ollama (openai_compat)" }) });
  await expect(card).toContainText("qwen2.5-coder");
  await expect(card).toContainText("local");
  page.once("dialog", (d) => void d.accept());
  await card.getByRole("button", { name: "Remove" }).first().click();
  await expect(page.getByRole("heading", { name: "ollama (openai_compat)" })).toHaveCount(0);
  const left = (await api(page, "GET", "/providers")) as { id: string }[];
  expect(left.map((x) => x.id)).toEqual(["local-llm"]);
});

test("goals wait in the mission queue, and a roadmap from a specification joins it", async ({ page }) => {
  await login(page);
  await menu(page, "Start");
  await page.getByRole("tab", { name: "Several missions, one after another" }).click();
  await expect(page).toHaveURL(/#\/queue\//);
  await expect(page.getByRole("navigation", { name: "main" }).getByRole("link", { name: "Start" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.getByRole("combobox", { name: "Project" }).selectOption({ label: "shop" });
  // shop has missions that are not delivered: the queue waits for the oldest one.
  await expect(page.getByTestId("queue-status")).toContainText("starts when this one is delivered or cancelled");

  await page.getByLabel("Add goals (one per paragraph)").fill(
    "Write the FAQ answers\n\nTranslate the FAQ into French",
  );
  await page.getByRole("button", { name: "Add 2 to the queue" }).click();
  const waiting = page.getByTestId("queue-waiting").locator(":scope > li");
  await expect(waiting).toHaveCount(2);
  await waiting.nth(1).getByRole("button", { name: "Move up" }).click();
  await expect(waiting.first()).toContainText("Translate the FAQ into French");

  await page.getByRole("button", { name: "Edit Translate the FAQ into French" }).click();
  await waiting.first().getByLabel("Title (optional)").fill("French FAQ");
  await waiting.first().getByRole("button", { name: "Save" }).click();
  await expect(waiting.first()).toContainText("French FAQ");
  page.once("dialog", (d) => void d.accept());
  await waiting.nth(1).getByRole("button", { name: "Remove" }).click();
  await expect(waiting).toHaveCount(1);

  // A document outside the repository is refused.
  await page.getByLabel("Document (path in the repository)").fill("../secret.md");
  await page.getByRole("button", { name: "Propose the missions" }).click();
  await expect(page.getByRole("alert")).toContainText("inside the repository");

  // A proposal as the Project Manager makes it: edited, trimmed, then approved.
  await api(page, "POST", "/e2e/roadmap");
  await page.reload();
  await page.getByRole("combobox", { name: "Project" }).selectOption({ label: "shop" });
  const proposal = page.getByTestId("roadmap-proposal");
  await expect(proposal).toContainText("2 missions proposed from README.md");
  await expect(proposal).toContainText("Phase: Phase 2");
  // In the order they will run; the order can change before approval.
  await proposal.getByRole("button", { name: "Move Price history up" }).click();
  await expect(proposal.getByLabel("Title (optional)").first()).toHaveValue("Price history");
  await proposal.getByRole("button", { name: "Move Price history down" }).click();
  await expect(proposal.getByLabel("Title (optional)").first()).toHaveValue("Price list page");
  await proposal.getByRole("button", { name: "Remove Price history" }).click();
  await proposal.getByLabel("Title (optional)").fill("Price list page for customers");
  await proposal.getByRole("button", { name: "Approve and queue 1" }).click();
  await expect(page.getByTestId("roadmap-status")).toContainText("Missions from README.md queued");
  await expect(waiting).toHaveCount(2);
  await expect(waiting.nth(1)).toContainText("Price list page for customers");
  const queue = (await api(page, "GET", "/projects/shop/queue")) as { waiting: { roadmap_id: string | null }[] };
  expect(queue.waiting.map((i) => i.roadmap_id !== null)).toEqual([false, true]);
});

test("an archived project is not offered for a new mission", async ({ page }) => {
  await login(page);
  await api(page, "POST", "/projects/warehouse/archive");
  for (const where of ["Missions & tasks", "Start", "Several missions"]) {
    if (where === "Several missions") {
      await page.getByRole("tab", { name: "Several missions, one after another" }).click();
    } else await menu(page, where);
    const options = page.getByRole("combobox", { name: "Project" }).locator("option");
    await expect(options.filter({ hasText: "shop" })).toHaveCount(1);
    await expect(options.filter({ hasText: "warehouse" })).toHaveCount(0);
  }
});
