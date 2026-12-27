# 预置 Skills 来源与许可

本目录中的以下技能从 GitHub 公开仓库复制，保留原始 `SKILL.md`、附属脚本/参考文件与
`LICENSE*`。本机状态（enabled/origin/时间）只写在各自的 `.meta.json`。

| 本地技能 id | 上游仓库 | 上游路径 | 许可 |
|---|---|---|---|
| `xlsx` | [anthropics/skills](https://github.com/anthropics/skills) @ `719bc4d` | `skills/xlsx` | Apache-2.0（见技能目录 `LICENSE.txt`） |
| `pdf` | [anthropics/skills](https://github.com/anthropics/skills) @ `719bc4d` | `skills/pdf` | Apache-2.0（见技能目录 `LICENSE.txt`） |
| `docx` | [anthropics/skills](https://github.com/anthropics/skills) @ `719bc4d` | `skills/docx` | Apache-2.0（见技能目录 `LICENSE.txt`） |
| `pptx` | [anthropics/skills](https://github.com/anthropics/skills) @ `719bc4d` | `skills/pptx` | Apache-2.0（见技能目录 `LICENSE.txt`） |
| `data-science` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) @ `2b04431` | `skills/data-science` | MIT |
| `database-expert` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) @ `2b04431` | `skills/database-expert` | MIT |
| `data-engineering` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) @ `2b04431` | `skills/data-engineering` | MIT |
| `statistics-verifier` | [travisjneuman/.claude](https://github.com/travisjneuman/.claude) @ `2b04431` | `skills/statistics-verifier` | MIT |

其余 `data-ingestion` / `decision-briefing` / `decomposition-attribution` /
`metric-contract` / `statistical-rigor` 为本项目自建技能。

重新导入：`python scripts/seed_mcp_and_skills.py`（幂等，已存在的技能跳过）。
