import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  // 必须盖过 spec 里 expect({ timeout }) 的最大值（badges=90s / export=60s）。
  // 此前 30s 时那些 expect 永远等不到——用例先被测试级上限掐断（潜伏的必现 flake）。
  timeout: 120_000,
  expect: { timeout: 5_000 },
  fullyParallel: false,       // demo 服务器单实例，串行跑
  retries: 0,
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: "http://localhost:5173",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
  ],
  // 自动起 vite dev server；ASP 后端需要外部手动启动
  webServer: {
    command: "npm run dev -- --port 5173 --strictPort",
    url: "http://localhost:5173",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
