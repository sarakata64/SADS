import { type Page, expect, test } from "@playwright/test";

const TOKEN = process.env.SADS_E2E_TOKEN ?? "";

async function login(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByLabel("API token").fill(TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();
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

test("requeueing a task updates it and streams the event live", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Missions & tasks" }).click();
  await page.getByTestId("mission-list").getByText("Raise prices by 20 percent").click();
  await page.getByTestId("board").getByText("Update the price API").click();
  await page.getByRole("button", { name: "Requeue" }).click();
  await expect(page.locator(".facts").first()).toContainText("ready");
  await page.getByRole("link", { name: "Overview" }).click();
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
  await page.getByRole("link", { name: "Runs" }).click();
  await page.getByTestId("run-list").getByText("task · backend-engineer").click();
  await expect(page.getByTestId("transcript")).toContainText("[finish] Raised PRICE to 12.");
  await expect(page.getByText("pushing is reserved to SADS after approval")).toBeVisible();
  await expect(page.getByText("0.0123 (estimate)")).toBeVisible();
});

test("approvals preview the exact command and the delivery diff", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Approvals" }).click();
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
  await page.getByRole("link", { name: "Security" }).click();
  await expect(page.getByTestId("chain-status")).toContainText("Intact:");
  const table = page.getByTestId("audit-table");
  await expect(table).toContainText("tool:write_file");
  await page.getByLabel("Refusals only").check();
  await expect(table).not.toContainText("tool:write_file");
  await expect(table).toContainText("git push");
});

test("costs and providers", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Costs" }).click();
  await expect(page.getByTestId("cost-total")).toContainText("$0.0123");
  await page.getByRole("link", { name: "Providers" }).click();
  await expect(page.getByText("local-llm (openai_compat)")).toBeVisible();
  await expect(page.getByRole("cell", { name: "coder" })).toBeVisible();
  await expect(page.getByText("unverified")).toBeVisible();
});

test("projects can be registered from the dashboard, with errors shown", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("cell", { name: "shop", exact: true })).toBeVisible();
  await page.getByLabel("Repository path").fill("Z:/no/such/repository");
  await page.getByRole("button", { name: "Register a project" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
});

test("disconnecting forgets the token", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByLabel("API token")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("API token")).toBeVisible();
});
