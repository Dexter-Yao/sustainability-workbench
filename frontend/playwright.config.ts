// ABOUTME(en): Read-only browser checks against a dedicated local workbench instance.
import { defineConfig, devices, type Project } from "@playwright/test";

const baseURL = process.env.SUSTAINABILITY_DESK_E2E_BASE_URL ?? "http://127.0.0.1:8010";
if (new URL(baseURL).hostname !== "127.0.0.1") {
  throw new Error("Provide the IPv4 loopback address of an isolated workbench.");
}
const projects: Project[] = [{
  name: "anonymous-chromium",
  testMatch: /(anonymous|request-safety)\.spec\.ts/,
  use: { ...devices["Desktop Chrome"] },
}];

if (process.env.SUSTAINABILITY_DESK_E2E_LAUNCH_URL) {
  projects.push(
    {
      name: "auth-setup",
      testMatch: /auth\.setup\.ts/,
      use: { trace: "off", screenshot: "off", video: "off" },
    },
    {
      name: "authenticated-synthetic-chromium",
      testMatch: /(authenticated-(synthetic|gate)|layout-screenshots|report-document-screenshots)\.spec\.ts/,
      dependencies: ["auth-setup"],
      use: { ...devices["Desktop Chrome"], storageState: "test-results/.auth/user.json", trace: "off", video: "off" },
    },
  );
}

export default defineConfig({
  testDir: "./e2e",
  outputDir: "test-results/artifacts",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL,
    locale: process.env.SUSTAINABILITY_DESK_E2E_BROWSER_LOCALE ?? "zh-CN",
    screenshot: "only-on-failure",
  },
  projects,
});
