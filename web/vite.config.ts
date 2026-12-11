import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "path";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    // 排除产物/测试报告目录：Windows 下 Node 扫描这些目录会触发 scandir UNKNOWN(-4094) 崩溃
    watch: {
      ignored: [
        "**/dist/**",
        "**/playwright-report/**",
        "**/test-results/**",
        "**/shots/**",
        "**/.git/**",
        "**/node_modules/**",
      ],
    },
    proxy: {
      // 开发期把后端 API 代理到 FastAPI 服务
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        // SSE 长连接：禁用代理超时 + 关闭响应缓冲，避免节点长时间静默时连接被掐。
        // KEEPALIVE/01：后端已周期性吐 `: keepalive` comment 帧保活，这里再保证
        // 代理层不缓冲 SSE 帧、不因空闲超时断流（生产 uvicorn 直连不受影响）。
        timeout: 0,
        configure: (proxy) => {
          // http-proxy 对 text/event-stream 本就不缓冲，这里补响应头防止中间层
          // 再做转换/缓冲。真正的空闲超时风险由上面的 timeout:0 + 后端 keepalive
          // comment 帧共同消除。
          proxy.on("proxyRes", (proxyRes) => {
            // 关闭缓冲：让 SSE 帧即时透传到浏览器。
            if (proxyRes.headers["content-type"]?.includes("text/event-stream")) {
              proxyRes.headers["cache-control"] = "no-cache, no-transform";
              proxyRes.headers["x-accel-buffering"] = "no";
            }
          });
        },
      },
    },
  },
  build: {
    outDir: "dist",
  },
});
