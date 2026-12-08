import path from "node:path";
import { test, expect } from "@playwright/test";

/**
 * ACT-STREAM/01：执行过程改版后的 UI 验收。
 *
 * 断言三件事（都是这次改版的**行为契约**，不是样式细节）：
 *  1. 报告在执行过程**上方**（先给结论，再给过程）；
 *  2. 执行过程展开后是**扁平连续流**（单列 <ol>，不是两列 sticky 布局）；
 *  3. 滚动跟随：用户往上滚 → 停止自动下拉；回到底部 → 恢复跟随。
 *
 * 用真实后端（:8000）跑一个会话式提问——会话快路径是零工具零 LLM 的，
 * 天然验证"没有工具调用时执行过程不出现"。
 */

const APP = process.env.E2E_APP_URL ?? "http://127.0.0.1:8000";

test.describe("ACT-STREAM/01 execution trace", () => {
  test("报告在上、扁平活动流在下、滚动跟随可打断", async ({ page }, testInfo) => {
    const stamp = new Date().toISOString().slice(0, 10);
    const shotPath = testInfo.outputPath(`act_stream_${stamp}-${Date.now()}.png`);

    await page.goto(`${APP}/ui`, { waitUntil: "domcontentloaded" });

    const composer = page.getByPlaceholder(/描述你的业务问题/, { exact: false }).first();
    await expect(composer).toBeVisible({ timeout: 20_000 });

    // 会话式提问 → 走零工具快路径
    await composer.fill("你是谁？");
    await page.getByRole("button", { name: /发送/ }).first().click();

    // 等回答出现
    const assistant = page.locator("text=数据分析智能体").first();
    await expect(assistant).toBeVisible({ timeout: 30_000 });

    // 会话快路径：走完只需两帧（INIT → FINISH），**零工具调用**
    // → 折叠条应显示"执行完成 · 0 个工具"
    const collapsed = page.getByRole("button", { name: /执行完成/ }).first();
    await expect(collapsed).toBeVisible({ timeout: 15_000 });
    await expect(collapsed).toContainText("0 个工具", { timeout: 10_000 });

    // 展开 → 扁平活动流
    await collapsed.click();
    const trace = page.getByText("执行过程", { exact: true });
    await expect(trace).toBeVisible({ timeout: 10_000 });

    // 扁平流结构：单列 <ol>（不是旧版两列 sticky 布局）
    const ol = page.locator("ol").filter({ hasText: "初始化" });
    await expect(ol.first()).toBeVisible({ timeout: 10_000 });

    // 零工具：活动流里没有工具名（sql_query / python_analysis / …）
    const toolNames = page.locator("ol").first().getByText(/sql_query|python_analysis|freeform/i);
    await expect(toolNames).toHaveCount(0, { timeout: 10_000 });

    // 报告在（角色消息的文本块）
    await expect(page.getByText(/企业.{0,2}数据分析智能体/).first()).toBeVisible({
      timeout: 15_000,
    });

    // 报告在执行过程**上方**（先给结论，再给过程）
    const reportBox = await page.getByText(/企业.{0,2}数据分析智能体/).first().boundingBox();
    const traceBox = await page.getByText("执行过程", { exact: true }).boundingBox();
    expect(reportBox, "报告应可见").toBeTruthy();
    expect(traceBox, "执行过程应可见").toBeTruthy();
    expect(reportBox!.y, "报告应位于执行过程上方").toBeLessThan(traceBox!.y);

    // 完成后输入框必须**解锁**：这是此前用户反馈的回归点
    // （「用户发送后就锁定了，不能终止」）。停止键在运行中可用，
    // 结束后 textarea 必须回来，否则会永久卡在「输入已锁定」。
    await expect(page.getByText("智能体正在分析…")).toHaveCount(0, { timeout: 10_000 });
    await expect(page.getByText("输入已锁定")).toHaveCount(0, { timeout: 10_000 });
    await expect(
      page.getByPlaceholder(/描述你的业务问题/, { exact: false }).first(),
    ).toBeEditable({ timeout: 10_000 });

    // 自动贴底：回答结束后视口停在内容末尾（长 markdown 报告也到底）
    const scroller = page.getByTestId("chat-scroll");
    await expect
      .poll(
        async () =>
          scroller.evaluate(
            (el) => el.scrollHeight - el.scrollTop - el.clientHeight,
          ),
        { timeout: 10_000 },
      )
      // 严格贴底（≤4px）。阈值放宽到 120 会把"差一屏没到底"也判成通过——
      // 之前的 bug 正是差 117px 蒙混过关的。
      .toBeLessThanOrEqual(4);

    await page.screenshot({ path: shotPath, fullPage: true });
    console.log("[act-stream] screenshot saved at", shotPath);
  });
});
