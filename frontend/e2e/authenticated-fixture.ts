// ABOUTME(en): Restores tab-scoped proof only inside the authorized synthetic snapshot context.
import { readFileSync } from "node:fs";
import { test as base } from "@playwright/test";

export { expect, type Page } from "@playwright/test";
export const test = base.extend({
  page: async ({ page, baseURL }, runTest) => {
    const proof = readFileSync("test-results/.auth/proof", "utf8");
    await page.addInitScript(({ origin, proof }) => {
      if (window.location.origin === origin) {
        sessionStorage.setItem("sustainability_desk.session-proof", proof);
      }
    }, { origin: new URL(baseURL!).origin, proof });
    await runTest(page);
  },
});
