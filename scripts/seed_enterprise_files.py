"""把企业文件库重置为统一的企业级数据分析资产（调用服务端运维端点）。

文件内容与默认知识库共用 ``app.core.enterprise_assets`` 单一数据源。
重置必须在 API 服务进程内执行，脚本只负责触发并打印结果。

用法：.\\.venv\\Scripts\\python.exe scripts\\seed_enterprise_files.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


BASE = os.environ.get("DA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = f"{BASE}/api/v1/files"


def main() -> int:
    req = urllib.request.Request(
        f"{API}/admin/reset-enterprise",
        data=json.dumps({}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            result = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        print(f"[seed] 失败 HTTP {exc.code}: {detail}")
        return 1
    except urllib.error.URLError as exc:
        print(f"[seed] 无法连接 {BASE}: {exc.reason}")
        return 1

    print(
        "[seed] 文件库已重建："
        f"清理 nodes={result['cleared_nodes']} blobs={result['cleared_blobs']}；"
        f"当前 folders={result['folders']} files={result['files']} bytes={result['bytes']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
