import { test, expect } from "@playwright/test";

const views: { hash: string; heading: string }[] = [
  { hash: "#view=boards", heading: "分析任务板" },
  { hash: "#view=leads", heading: "分析主管" },
  { hash: "#view=governance", heading: "治理中心" },
  { hash: "#view=support", heading: "零权限支持助手" },
  { hash: "#view=swarms", heading: "协作板" },
  { hash: "#view=team", heading: "团队工作区" },
  { hash: "#view=plugins", heading: "分析插件" },
  { hash: "#view=rearview", heading: "运行足迹" },
];

test.describe("Alma views", () => {
  for (const v of views) {
    test(`${v.heading} 页面可打开`, async ({ page }) => {
      await page.goto(`/${v.hash}`, { waitUntil: "networkidle" });
      await expect(page.getByRole("heading", { name: v.heading })).toBeVisible({ timeout: 15_000 });
    });
  }

  test("治理中心 tab 切换", async ({ page }) => {
    await page.goto("/#view=governance", { waitUntil: "networkidle" });
    await expect(page.getByRole("heading", { name: "治理中心" })).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: /质量闭环/ }).click();
    await expect(page.getByText("反馈案例").first()).toBeVisible();
  });
});
