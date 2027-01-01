# Backend AGENTS.md

FastAPI + SQLModel + PostgreSQL 18。模型调用和 Agent 编排只在 `ai-gateway/`。通常由网关维护提示词。课程资源是现有例外，后端 `resource_service.py` 使用 `app/orchestration/agents/` 模板拼装教材证据、教学规则和动画要求，通过内部接口交给网关调用。不要在两端复制模板。

## 数据库会话

- 同步的数据库路由写成 `def`，不写 `async def`，否则会阻塞事件循环。
- 异步代码里用 `database.run_db`，它在线程里创建、使用并关闭一个短 Session。Session 不跨线程传递。
- **等待模型、网关或联网搜索时不占数据库连接**：先用短事务读完，关闭 Session，等结果回来再用新事务写入。

## 校验

- 模型的输出不可信。教材引用、课程来源、报告里的数字等，都要在这里用代码核对，通过后才入库；不能只靠提示词约束。
- 课程分“用教材”和“AI 编写”两种来源，规则集中在 `app/orchestration/source_mode.py`，不要在别处另写判断。

## 表结构

- 改 `app/models.py` 时，同时新增 `migrations/versions/` 下的 Alembic 迁移。生产环境只认迁移，启动时版本不是最新就会拒绝运行。
- 开发库由 `init_db` 和 `app/schema_upgrades.py` 升级，它们不能代替迁移。
- 已经合并的迁移不再修改，用新的迁移修正。

## 测试

- 用 `TEST_DATABASE_URL` 显式指定独立测试库，或将 `DATABASE_URL` 指向以 `_test` 结尾的库。每次运行分配带有运行编号和所有权标记的 `onetree_pytest_*` schema，见 `tests/postgres.py`。使用 PostgreSQL 18，不直接写 public。
- 同一库不要同时启动两次 pytest。常规用例可用 xdist 并行，单独串行执行 `tests/deployment/test_migration_manifest.py` 的进程信号测试。
- 测试里用假的网关和嵌入服务，不请求真实模型。

## 其他

- 教材整理和搜索索引由独立进程 `python -m app.workers` 执行，靠数据库任务的租约和心跳恢复，不要放进请求里做。
- 改完 Python 后运行 `uv run ruff check --fix app tests` 和 `uv run ruff format app tests`。
