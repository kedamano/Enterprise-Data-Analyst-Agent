# ALMA-01 参考 Alma 的分析任务板

日期：2026-12-26

## 参考

GitHub: `yetone/alma`（AI agent harness + GUI client）。

重点参考 `docs/board.md` 的看板模型：

- 四列固定状态：`todo` / `doing` / `review` / `done`；
- 卡片启动后由服务端跟踪状态，客户端只展示；
- `doing` 中等待用户输入 → `needsYou`；
- 分析结束 → `review`，由人验收后才进 `done`；
- 自动排队：`parallel` 控制同时运行数量；
- 卡片保留 `lastReply`、错误、历史事件。

## 落地

### 后端

- 新增 `app/core/boards/analysis_board.py`：
  - `Board` / `BoardCard` / `BoardStore`（JSON 原子写、线程安全）；
  - 四列看板、卡片 CRUD、历史事件（最多 40 条）；
  - `run_card` 后台线程调用现有 `run_analysis`；
  - `FINISH` → `review` + `last_reply` + 完整报告；
  - `CLARIFY` → `doing` + `needs_you` + 澄清问题；
  - `ERROR/FAILED` → `doing` + `error`；
  - `auto_run` + `parallel` 自动启动下一张待办卡；
  - `answer_card` 把用户回答并入任务后重跑。
- 新增 `app/api/routes/boards.py`：
  - `GET/POST /api/v1/boards`
  - `GET/PATCH/DELETE /api/v1/boards/{board_id}`
  - `POST /api/v1/boards/{board_id}/cards`
  - `PATCH/DELETE /api/v1/boards/cards/{card_id}`
  - `POST /api/v1/boards/cards/{card_id}/run`
  - `POST /api/v1/boards/cards/{card_id}/answer`
- `app/main.py` 注册 boards router。

### 前端

- 新增 `BoardView`：四列看板、任务卡、状态徽标、报告展开、待确认回答、
  自动排队开关、并行数步进、新建任务板/任务卡。
- `SideRail` 新增「分析任务板」入口；`App` 支持 `#view=boards`。
- `web/src/lib/api.ts` 新增 boards 类型与 API 客户端。
- README 新增 `docs/assets/screenshots/07-boards.png` 截图与说明。

## 验证

- 后端：`tests/test_analysis_boards.py` 3 用例通过（CRUD、同步运行到 review、API CRUD）。
- 前端：`BoardView.test.tsx` 2 用例通过；`npm run build` 通过。
- 本地实测：创建「周度经营分析」任务板，3 张任务卡，运行「各区域营收趋势」
  后自动进入「待验收」并带 `last_reply`。
