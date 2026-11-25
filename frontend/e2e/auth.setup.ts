// ABOUTME(en): Establishes one authenticated browser context using an isolated launch grant.
import { mkdirSync, writeFileSync } from "node:fs";
import { expect, test as setup } from "@playwright/test";
import { guardBusinessWrites } from "./request-safety";

setup("redeem the isolated workbench launch grant", async ({ page }) => {
  const launch = new URL(process.env.SUSTAINABILITY_DESK_E2E_LAUNCH_URL!);
  const expectedOrigin = new URL(process.env.SUSTAINABILITY_DESK_E2E_BASE_URL!).origin;
  expect(launch.origin).toBe(expectedOrigin);
  expect(launch.pathname).toBe("/login");
  const blocked = await guardBusinessWrites(page);
  const account = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/account" && response.status() === 200,
  );
  await page.goto(launch.toString());
  await account;
  await expect(page).not.toHaveURL(/\/login/);
  expect(blocked).toEqual([]);

  mkdirSync("test-results/.auth", { recursive: true, mode: 0o700 });
  const proof = await page.evaluate(() => sessionStorage.getItem("sustainability_desk.session-proof"));
  expect(proof).toBeTruthy();
  writeFileSync("test-results/.auth/proof", proof!, { mode: 0o600 });
  await page.context().storageState({ path: "test-results/.auth/user.json" });
});
