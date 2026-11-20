# 并发与镜像实测（2026-11-20）

> 本文记录**真跑数字**，替代此前 README 里「未实测」的表述。
> 口径：本机单进程 + TestClient + Mock LLM（确定性、不花钱）。
> **这些数字不等于生产容量** —— 生产需在目标部署形态下复测。

---

## 一、并发实测

命令：

```bash
MOCK_LLM=true AUTH_ENABLED=false REDIS_URL="" POSTGRES_DSN="" MILVUS_HOST="" \
  venv/Scripts/python.exe scripts/bench_concurrency.py --concurrency 8 --requests 40
```

### 实测结果

| 场景 | 总耗时 | 吞吐 | 成功率 | 缓存命中 | P50 | P95 |
|---|---|---|---|---|---|---|
| 并发 8 · 40 请求 | 43.93s | 0.91 req/s | 1.0 | **0.6** | 95.2ms | **22,607ms** |
| 并发 8 · 16 请求（紧接上一轮） | 0.16s | **102.3 req/s** | 1.0 | **1.0** | 100.7ms | 108.9ms |
| 并发 8 · 40 请求 · 关工具并行（workers=1） | 0.37s | 107.5 req/s | 1.0 | 1.0 | 58.1ms | 127.0ms |

### 结论：长尾来自**缓存冷启动**，不是并发本身

- 同样的 40 请求套件，**缓存命中率 0.6 时 P95 = 22.6s**；命中率 1.0 时 **P95 = 0.11s** ——
  相差 **200 倍**。
- 命中率 0.6 说明**首批 ~16 个请求是缓存未命中**，它们各自跑完整条流水线；
  后续请求直接吃缓存。**未命中的那些请求贡献了几乎全部耗时**。
- 因此「多进程/多副本容量未测」这句话**归因不准**：瓶颈不在并发能力，
  而在**首次请求的冷启动代价**。

### 可操作建议

1. **预热优于扩容**：上线前对高频问题跑一轮预热（或直接预热到 response/semantic cache），
   比加副本更能改善 P95。
2. **缓存命中率要进监控**：它是 P95 的先行指标。命中率掉 = 长尾要来了。
3. **要真测多副本容量**：需先固定缓存状态（全命中或全未命中），否则数字会被冷启动污染。

### 复现注意

- 本脚本用 `TestClient` + 线程池，**单进程**；`--workers 1` 关工具并行做对照。
- 想复现「冷启动长尾」：先清空 `data/cache/` 再跑；想复现「热态」：连跑两轮。

---

## 二、镜像体积

| 项 | 结果 |
|---|---|
| Docker CLI | 29.5.3 可用 |
| Docker **daemon** | ❌ **未运行**（`npipe:////./pipe/dockerDesktopLinuxEngine` 找不到） |
| 前端 `vite build` | ✅ 成功（有 chunk >500kB 的警告，非阻塞） |
| 镜像构建 | ❌ 未能执行 —— daemon 未启动 |

### 结论：**本机仍未能实测**，但根因已彻底定位

README 里「本机三个镜像源当时全部不可用」的表述**不准确**。真实原因是：

| 层级 | 状态 |
|---|---|
| Docker CLI | ✅ 29.5.3（`D:\program\Docker\DockerDesktop\resources\bin\docker`） |
| Docker Desktop 安装 | ✅ 正常（`install-log-admin.txt` 显示 2026-09-07 安装成功） |
| WSL2 功能 / `docker-desktop` 发行版 | ✅ 已注册，但 **STATE=Stopped** |
| Docker Desktop GUI 进程 | ❌ **无法常驻**（多次启动后 tasklist 中无进程） |
| Linux 引擎（npipe） | ❌ 因 GUI 未起而不可用 |

即：CLI 在、Desktop 装了，但**承载 Linux 引擎的 WSL 发行版起不来**，GUI 进程也留不住
（无交互桌面会话时常见）。前端 `vite build` 本身成功。

### 下一步（谁做都行）

1. **手动**在 Windows 里双击「Docker Desktop」等它把引擎跑起来（界面右下角变绿），然后：

   ```bash
   docker build -f Dockerfile.prod -t da-agent:probe .
   docker image inspect da-agent:probe --format '{{.Size}}'   # 目标 < 2GB
   docker history da-agent:probe --format '{{.Size}}\t{{.CreatedBy}}' | head -20
   ```

2. **或等 CI**：`image` job（仅 main push 触发）有 `< 2GB` 硬门并输出体积，
   合入 main 后即得真实数字 —— 这是本项目既有的保障，不必本机补测。

### 补充：`wsl -d docker-desktop` 能让发行版转 Running，但引擎仍起不来

实测：`wsl -d docker-desktop echo ok` 之后 `wsl -l -v` 显示 `docker-desktop STATE=Running`，
但 `docker info` 仍报 npipe 不存在。原因：**引擎由 Docker Desktop GUI 编排启动**，
GUI 进程在此环境留不住（无交互桌面会话），backend 日志停在
「registering new settings subscriber」后进程退出。

结论不变：本机无法补测镜像体积，**以 CI 的 `image` job 为准**（有 `< 2GB` 硬门）。

### 已知非阻塞项

- 前端构建有 `chunk > 500 kB` 警告（rolldown 提示可做 code-splitting），不影响功能。

