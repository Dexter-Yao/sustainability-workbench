// ABOUTME: 匿名浏览器烟测，覆盖公开登录入口的语义、标签与无写入边界。
// ABOUTME: 本测试不需要账户，不调用模型，也不向任何业务端点提交数据。
import { expect, test } from "@playwright/test";

import { guardBusinessWrites } from "./request-safety";

test("an unsigned tab is directed to the local launcher", async ({ page }) => {
  const blocked = await guardBusinessWrites(page);
  await page.goto("/intake/info");
  await expect(page.locator('[data-screen-id="login"]')).toBeVisible();
  await expect(page.getByText(/请从本机启动器打开工作台|Open the workbench from the local launcher/)).toBeVisible();
  expect(blocked).toEqual([]);
});
