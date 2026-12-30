import { execSync } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { expectAccessible, signIn, state } from "./helpers";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const outbox = process.env.DPDP_OUTBOX_DIR ?? "/tmp/dpdp-e2e-outbox";

// These tests start only the API, so the worker is run by hand. A deployed server has its own worker and outbox.
const work = () => execSync(`${process.env.PYTHON ?? "python"} -m dpdp.worker --once`, { cwd: root, stdio: "pipe",
  env: { ...process.env, DPDP_OUTBOX_DIR: outbox, DPDP_ENV: process.env.DPDP_ENV ?? "test" } });

test("import existing customers, re-notice them, and answer from the personal link", async ({ page }) => {
  test.skip(!!process.env.E2E_BASE_URL, "needs the worker and the outbox on this machine");
  test.setTimeout(90_000);
  const who = `legacy.${state().slug}@example.com`;
  await signIn(page);
  await page.getByRole("link", { name: "Import & re-notice" }).click();
  await page.getByLabel("CSV file").setInputFiles({ name: "cbs.csv", mimeType: "text/csv", buffer: Buffer.from(
    `CIF,Mail,Product,Consent,Dt,Remarks\r\nL1,${who},marketing_email,Y,05/04/2021,"two\r\nlines, quoted"\r\nL2,,marketing_email,Y,05/04/2021,\r\nL3,,marketing_email,perhaps,05/04/2021,\r\n`) });
  await page.getByLabel("Where the records come from").fill("Core banking");
  for (const [label, col] of [[/^Customer ID/, "CIF"], [/^Purpose code/, "Product"], [/^Consent given/, "Consent"], [/^Consent date/, "Dt"], [/^Email/, "Mail"]] as const)
    await page.getByLabel(label).selectOption(col);
  await expectAccessible(page, "import with column matching");
  await page.getByRole("button", { name: "Upload and check" }).click();
  await expect(page.getByText("2 rows ready, 1 rejected")).toBeVisible();
  await expect(page.getByText("status not understood")).toBeVisible();
  page.on("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Start import" }).click();
  await expect(page.getByText("running", { exact: true })).toBeVisible();
  work();
  await expect(page.getByText("2 consents recorded")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Check proof" }).click();
  await expect(page.getByText("proof valid")).toBeVisible();

  await page.getByLabel("Campaign name").fill("Section 5(2) notice");
  await page.getByLabel("Notice to send").selectOption("web_signup");
  await page.getByRole("button", { name: "Save draft" }).click();
  await page.getByRole("button", { name: "Review and launch" }).click();
  await expect(page.getByText("1 of 2 people will get a message")).toBeVisible();
  await expectAccessible(page, "campaign preview");
  await page.getByRole("button", { name: "Send to 1 people" }).click();
  await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();
  work(); work();
  await expect(page.getByText("1 of 2 (50%)")).toBeVisible({ timeout: 15_000 });

  const mail = readdirSync(outbox).filter((f) => f.includes("-renotice")).map((f) => JSON.parse(readFileSync(path.join(outbox, f), "utf8"))).find((m) => m.to === who);
  await page.goto(/\/ui\/notice\/\S+/.exec(mail.body)![0]);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("How we use your personal data");
  await expectAccessible(page, "notice page");
  await page.getByRole("combobox").selectOption("hi-IN");
  await expect(page.getByRole("button", { name: "मेरे विकल्प सहेजें" })).toBeVisible();
  await page.getByRole("combobox").selectOption("en-IN");
  await page.getByLabel("Withdraw my consent").check();
  await page.getByRole("button", { name: "Save my choices" }).click();
  await expect(page.getByText("Your choices are saved.")).toBeVisible();
  await expect(page.getByText("withdrawn", { exact: true })).toBeVisible();
  await expectAccessible(page, "notice page, answered");
  await page.goto(`/ui/notice/${state().slug}#not-a-real-link`);
  await expect(page.getByRole("alert")).toContainText("not valid or has expired");
});
