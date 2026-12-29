import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "msedge" });
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(15000);
  await page.goto("http://127.0.0.1:3000");
  const click = name => page.getByRole("button", {name, exact:true}).click();
  await page.getByPlaceholder("Enter API key").fill(process.env.TEST_KEY);
  await click("Connect");
  await click("Register source");
  await page.getByLabel("Title").fill("Test policy");
  await page.getByLabel("External ID").fill(crypto.randomUUID());
  await page.getByLabel("Content").fill("Within 30 days.");
  await click("Save source");
  await click("New revision");
  await page.getByLabel("Content").fill("Within 15 days.");
  await click("Save revision");
  await page.getByText("Comparison · numeric").waitFor();
  assert.equal(await page.locator("details").count(),2);
  await page.setViewportSize({width:390,height:844});
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await click("Disconnect");
  await page.getByPlaceholder("Enter API key").waitFor();
  console.log("Dashboard source workflow passed");
} finally {
  await browser.close();
}
