import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const websiteRoot = fileURLToPath(new URL("../../", import.meta.url));
const timeout = 60_000;

async function startWebsite(t) {
  const server = spawn(
    "python3",
    ["-u", "-m", "http.server", "0", "--bind", "127.0.0.1", "--directory", websiteRoot],
    { stdio: ["ignore", "pipe", "inherit"] },
  );
  t.after(() => server.kill());

  const output = createInterface({ input: server.stdout });
  const [line] = await Promise.race([
    once(output, "line"),
    once(server, "error").then(([error]) => { throw error; }),
    once(server, "exit").then(([code]) => { throw new Error(`Local server exited with code ${code}`); }),
  ]);
  const address = line.match(/http:\/\/127\.0\.0\.1:\d+\//);
  assert.ok(address, `Could not find the local website address in: ${line}`);
  return new URL("playground.html", address[0]).href;
}

test("a failed binding wheel download can be retried in the same page", { timeout: 240_000 }, async (t) => {
  const url = await startWebsite(t);
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));

  let failDownload = false;
  let interruptedDownloads = 0;
  await page.route(
    (url) => url.hostname === "files.pythonhosted.org" &&
      /\/runtimeconditions_common_integrations-[^/]+\.whl$/.test(url.pathname),
    async (route) => {
      if (!failDownload) {
        await route.continue();
        return;
      }
      interruptedDownloads++;
      await route.fulfill({
        status: 503,
        headers: { "Access-Control-Allow-Origin": "*" },
      });
    },
  );

  await page.goto(url);
  const status = page.getByRole("status");
  const alert = page.getByRole("alert");
  await status.getByText("Ready to generate.", { exact: true }).waitFor({ timeout });

  let navigations = 0;
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) navigations++;
  });

  const source = page.getByLabel("Python source (app.py)");
  const name = page.getByLabel("Profile name");
  const uri = page.getByLabel("Workload URI");
  const generate = page.getByRole("button", { name: "Generate profile", exact: true });
  const yaml = page.getByRole("region", { name: "Profile YAML" });
  const editedSource = '# <example> & note\n' +
    (await source.inputValue()).replace('"REDIS_URL"', '"SESSION_CACHE_URL"');
  const mirror = page.locator("#python-highlight");
  await source.fill(editedSource);
  assert.equal(await mirror.textContent(), editedSource);
  assert.ok(await mirror.locator(".tok-keyword").count());
  await name.fill("session-service");
  await uri.fill("urn:example:session-service");

  await generate.click();
  await status.getByText("Profile generated.", { exact: true }).waitFor({ timeout });
  const expected = await yaml.textContent();
  assert.ok(await yaml.locator(".tok-key").count());
  const literal = 'key: "true & <example> # data"\n';
  const rendered = await page.evaluate((literal) => {
    const code = document.createElement("code");
    window.rcSyntax.render(code, literal, "yaml");
    return code.textContent;
  }, literal);
  assert.equal(rendered, literal);
  assert.match(expected, /kind: RuntimeConditionsProfile/);
  assert.match(expected, /name: SESSION_CACHE_URL/);
  assert.match(expected, /name: session-service/);
  assert.match(expected, /uri: urn:example:session-service/);

  failDownload = true;
  await generate.click();
  await alert.getByText("Could not generate a profile", { exact: true }).waitFor({ timeout });
  assert.match(await alert.textContent(), /HTTP 503/);
  assert.ok(interruptedDownloads > 0);
  assert.equal(await yaml.textContent(), "");
  assert.equal(await source.inputValue(), editedSource);
  assert.equal(await name.inputValue(), "session-service");
  assert.equal(await uri.inputValue(), "urn:example:session-service");
  assert.equal(await generate.isEnabled(), true);

  failDownload = false;
  await generate.press("Enter");
  await status.getByText("Profile generated.", { exact: true }).waitFor({ timeout });
  assert.equal(await yaml.textContent(), expected);
  assert.equal(await alert.textContent(), "");
  assert.equal(navigations, 0);
  assert.deepEqual(errors, []);
});

test("Go generates YAML and language switching preserves each source", { timeout: 240_000 }, async (t) => {
  const url = await startWebsite(t);
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(url);

  const status = page.getByRole("status");
  const ready = () => status.getByText("Ready to generate.", { exact: true }).waitFor({ timeout });
  const generated = () => status.getByText("Profile generated.", { exact: true }).waitFor({ timeout });
  const pythonTab = page.getByRole("tab", { name: "Python", exact: true });
  const goTab = page.getByRole("tab", { name: "Go", exact: true });
  const python = page.getByLabel("Python source (app.py)");
  const go = page.getByLabel("Go source (workload.go)");
  const yaml = page.getByRole("region", { name: "Profile YAML" });
  const button = page.getByRole("button", { name: "Generate profile", exact: true });

  await ready();
  const pythonSource = "# Keep this Python edit\n" + await python.inputValue();
  await python.fill(pythonSource);
  await pythonTab.press("ArrowRight");
  await ready();
  assert.equal(await goTab.getAttribute("aria-selected"), "true");
  assert.ok(await goTab.evaluate((tab) => tab === document.activeElement));
  assert.ok(await go.isVisible());
  assert.equal(await python.isVisible(), false);

  const goSource = (await go.inputValue()).replace('"REDIS_URL"', '"GO_CACHE_URL"');
  await go.fill(goSource.replace("common.Cache(", "common.NotADeclaration("));
  await button.press("Enter");
  const alert = page.getByRole("alert");
  await alert.getByText(/undefined: common.NotADeclaration/).waitFor({ timeout });
  assert.equal(await yaml.textContent(), "");

  await go.fill(goSource);
  assert.equal(await page.locator("#go-highlight").textContent(), goSource);
  await page.getByLabel("Profile name").fill("go-cache");
  await button.press("Enter");
  await generated();
  const profile = await yaml.textContent();
  assert.match(profile, /kind: RuntimeConditionsProfile/);
  assert.match(profile, /name: go-cache/);
  assert.match(profile, /name: GO_CACHE_URL/);
  assert.equal(await alert.textContent(), "");
  assert.ok(await button.evaluate((element) => element === document.activeElement));

  await goTab.press("ArrowLeft");
  await ready();
  assert.equal(await python.inputValue(), pythonSource);
  assert.equal(await yaml.textContent(), "");
  await button.press("Enter");
  await generated();
  assert.match(await yaml.textContent(), /name: REDIS_URL/);

  await goTab.click();
  await ready();
  assert.equal(await go.inputValue(), goSource);
  assert.equal(await yaml.textContent(), "");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.deepEqual(errors, []);
});
