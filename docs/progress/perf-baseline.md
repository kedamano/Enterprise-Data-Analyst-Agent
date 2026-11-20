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

### 结论：**仍未实测**，但根因已定位

README 里「本机三个镜像源当时全部不可用」的表述**不准确**。真实原因是
**Docker Desktop 的 daemon 没启动**（CLI 在，引擎不在）。启动 Docker Desktop 后即可构建。

启动后执行：

```bash
docker build -f Dockerfile.prod -t da-agent:probe .
docker image inspect da-agent:probe --format '{{.Size}}'   # 目标 < 2GB（2147483648 bytes）
docker history da-agent:probe --format '{{.Size}}\t{{.CreatedBy}}' | head -20
```

CI 里已有体积门（`image` job 断言 `< 2GB`），所以**合入 main 后 CI 会给出真实数字**，
本机的这次补测只是把「未实测」变成「有数字」。
