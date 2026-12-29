import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || "msedge",
});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(15000);
  await page.goto("http://127.0.0.1:3000");
  const click = (name) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.getByPlaceholder("Enter API key").fill(process.env.TEST_KEY);
  await click("Connect");
  await click("Register source");
  await page.getByLabel("Title").fill("Test policy");
  const externalId = crypto.randomUUID();
  await page.getByLabel("External ID").fill(externalId);
  await page.getByLabel("Content").fill("Within 30 days.");
  await click("Save source");
  await click("New revision");
  await page.getByLabel("Content").fill("Within 15 days.");
  await click("Save revision");
  await page.getByText("Changed number.").waitFor({ timeout: 60000 });
  assert.deepEqual(await page.locator(".sides pre").allTextContents(), [
    "Within 30 days.",
    "Within 15 days.",
  ]);
  await page.setViewportSize({ width: 390, height: 844 });
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await page.setViewportSize({ width: 1280, height: 900 });
  assert.equal(await page.locator("details").count(), 2);
  const headers = { Authorization: "Bearer " + process.env.TEST_KEY };
  const api = "http://127.0.0.1:8000/v1/";
  const sources = await (
    await page.request.get(api + "sources?limit=100", { headers })
  ).json();
  const source = sources.items.find((row) => row.external_id === externalId);
  const history = await (
    await page.request.get(api + "sources/" + source.id + "/versions", {
      headers,
    })
  ).json();
  const response = await page.request.post(api + "answers", {
    headers,
    data: {
      external_answer_id: externalId,
      question: "What is the deadline?",
      answer: "Within 30 days.",
      delivered_at: new Date().toISOString(),
      sources: [{ kind: "cited", version_id: history.items[1].id }],
    },
  });
  assert.equal(response.status(), 202);
  await click("New revision");
  await page
    .getByLabel("Content")
    .fill("Within 15 days.\n\nKeep your receipt.");
  await click("Save revision");
  await page.getByText("1 added").waitFor({ timeout: 60000 });
  await page.getByLabel("Include unchanged passages").check();
  assert.equal(await page.locator(".change").count(), 2);
  await page.getByLabel("Compare revisions").selectOption("2");
  await page.getByText("Changed number.").waitFor();
  if (process.env.VR_SCREENSHOT)
    await page.screenshot({ path: process.env.VR_SCREENSHOT });
  await click("Answers");
  await page.getByLabel("Search answers").fill(externalId);
  await page.getByText(externalId, { exact: false }).waitFor();
  await page.getByText(/Incomplete tracking/).waitFor({ timeout: 60000 });
  await page
    .getByText(/Test policy · v1 · (unverified|verified support)/)
    .waitFor();
  assert.equal(await page.locator("blockquote").innerText(), "Within 30 days.");
  await page.getByLabel("Tracking status").selectOption("completed");
  await page.getByText("No matching answers.").waitFor();
  await page.getByLabel("Tracking status").selectOption("partial");
  await page.locator("blockquote").waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await click("Disconnect");
  await page.getByPlaceholder("Enter API key").waitFor();
  console.log("Dashboard source and answer workflows passed");
} finally {
  await browser.close();
}
