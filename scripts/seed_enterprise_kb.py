"""把默认「企业知识库」重置为真实企业数据分析语料（调用服务端运维端点）。

重置逻辑在服务进程内执行（持有 Milvus 锁），本脚本只是触发器并打印结果。
语料内容见 app/core/kb_corpus.py（单一数据源）。

用法：.\\.venv\\Scripts\\python.exe scripts\\seed_enterprise_kb.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("DA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = f"{BASE}/api/v1/knowledge-bases"


def main() -> int:
    req = urllib.request.Request(
        f"{API}/admin/reset-default-kb",
        data=json.dumps({}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        res = json.loads(urllib.request.urlopen(req, timeout=300).read())
    except urllib.error.HTTPError as e:
        print(f"[seed] 失败 HTTP {e.code}: {e.read().decode('utf-8', 'replace')}")
        return 1

    print(f"[seed] 目标库 {res['kb_id']}「{res['kb_name']}」")
    print(f"[seed] 清空旧分块 {res['purged_chunks']} 条")
    for d in res["docs"]:
        print(f"  + {d['name']:32s} chunks={d['chunks']}")
    print(f"[seed] 注入 {res['documents']} 篇，新增 chunks={res['chunks_added']}，"
          f"库总量 chunks={res['chunks_total']}")

    # 检索验证：每条查询的 Top1 应落在真实文档上（不再命中 a/b/豆瓣 等测试桩）
    print("[seed] 检索验证：")
    for q in ["营收口径 含税", "转化率 分母 去重", "留存 同期群 分母",
              "SQL 只读 LIMIT", "日期 左闭右开", "租户A 营收", "豆瓣 电影"]:
        u = f"{API}/{res['kb_id']}/search?q={urllib.parse.quote(q)}&top_k=1"
        hits = json.loads(urllib.request.urlopen(u).read())["hits"]
        top = hits[0]["source"] if hits else "(无命中)"
        print(f"  「{q}」→ {top}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
