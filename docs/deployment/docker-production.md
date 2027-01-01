# OneTree Docker 生产部署

本文档用于当前生产环境：Ubuntu Server 24.04 LTS x86_64、root、服务器公网 IP `1.12.69.26`。独立部署时 OneTree 可通过 IP HTTPS 访问；与 DOM 同机部署时，公网 IP HTTPS 入口转发给 DOM，OneTree 继续通过 `https://onetree.chat` 访问。两者共用现有 Nginx 和 IP 证书续期流程。

首次部署只有一个服务器命令。脚本会安装 Docker、配置国内回退源、导入现有数据库和教材、生成数据库/JWT 密钥、申请 HTTPS 证书，并检查服务、数据库和真实登录。

## 1. 部署前确认

执行部署前确认以下条件已经成立：

- 腾讯云安全组允许公网访问 `80/tcp` 和 `443/tcp`。
- 本地 `backend/.env` 精确包含当前可用的 `DATABASE_URL`。
- 本地 PostgreSQL 18 的 `pg_dump`、`pg_restore` 和 `psql` 可用。
- 生产栈包含 `ai-gateway`（TypeScript/Pi，端口 8100，仅容器网络内可达）。Nginx 把 `/api/ai/`、`/api/chat/message`、`/api/forest/ai/stream` 等 AI 路径转发给它，`/internal/` 对公网封闭。`INTERNAL_API_TOKEN` 与 `MODEL_SECRET_ENCRYPTION_KEY` 由 bootstrap 生成，backend、worker、ai-gateway 必须共用同一份，缺失时后端生产配置校验会拒绝启动。平台不再持有全局 LLM 密钥，所有模型由用户在页面“模型配置”里自行填写；知识库与视频检索使用的联网搜索服务由 `WEB_SEARCH_BASE_URL`/`WEB_SEARCH_API_KEY` 可选配置，未配置时视频小节逐节降级为“暂无视频”。

`onetree.chat` 和 `www.onetree.chat` 尚未完成 ICP 备案时，腾讯云会拦截域名 HTTP 请求。该状态不影响 IP HTTPS 部署，不要在此阶段执行域名证书签发。

## 2. 本地导出数据库和教材

在本机项目根目录执行：

```bash
cd /Users/torch/torch/opt/mutiagent
./deploy/bin/export-local-data "$HOME/Desktop/onetree-migration.tar.gz"
./deploy/bin/verify-bundle "$HOME/Desktop/onetree-migration.tar.gz"
```

**导出前停止后端和 worker 的写入**。确认打印的目录正确，优先级依次为 `--uploads-source`、环境变量、`backend/.env` 中的 `KNOWLEDGE_BASE_UPLOAD_DIR`、默认的 `backend/.codex-artifacts/knowledge-base-uploads`。配置里的相对路径以 backend 目录为准。导出会核对文件清单与数据库引用，变更时失败。迁移包包含账号、加密凭据和教材，按私密数据保管。

自 `0020` 起，上传教材和待清理文件只保存受管的相对文件名。升级时按当前上传根目录识别历史路径，切换磁盘前应先在原目录完成升级。导入时校验教材归属和文件存在性，旧版快照按恢复位置重建绝对路径，外部网址保持原样。回退到旧应用前需同时恢复对应的数据库和教材快照。

首次导入停用开发种子学生，保留其学习记录。默认开发密钥加密的个人模型凭据会换成新生产密钥。若源机有自定义密钥，请通过独立秘密管理渠道在部署 shell 注入 `ONETREE_SOURCE_MODEL_KEY`，完成后立即 unset。不要把它放进包、命令行或日志。密钥不匹配、文件缺失、账号冲突均须先在源端处理。普通快照恢复要求保留原生产密钥。

如果本地库的结构对应 Alembic `0016`，但没有版本表，新导出的包会显示 `previous_unversioned`，版本号为 `null`。旧版工具把同一结构标为 `current_unversioned`，这类包仍可直接导入，无需修改清单或提前升级源库。导入时，脚本先在临时库核对实际表结构、试跑迁移并检查账号，全部通过后才会写入目标库和教材目录。

## 3. 上传迁移包

目标路径固定使用：

```text
/root/onetree-migration.tar.gz
```

OrcaTerm 可使用任一方式：

1. 将本地 `onetree-migration.tar.gz` 拖入终端窗口，上传后移动或重命名到上述路径。
2. 在 OrcaTerm 的文件管理/SFTP 面板上传到 `/root`。
3. 本地支持 SSH 时执行：

```bash
scp "$HOME/Desktop/onetree-migration.tar.gz" root@1.12.69.26:/root/onetree-migration.tar.gz
```

在服务器确认文件存在：

```bash
ls -lh /root/onetree-migration.tar.gz
```

## 4. 服务器一条命令部署

在服务器 root 终端完整执行这一行：

```bash
curl -fL --retry 5 --connect-timeout 10 https://raw.githubusercontent.com/innovationpuls-creator/onetree/main/deploy/bin/bootstrap -o /root/onetree-bootstrap && chmod 700 /root/onetree-bootstrap && /root/onetree-bootstrap
```

脚本依次询问四项内容：

1. `Let's Encrypt email`：证书到期通知邮箱。
2. `Migration bundle path`：填写 `/root/onetree-migration.tar.gz`。
3. `Smoke account`：填写导入后仍启用的专用普通账号。空业务库可做恢复演练，登录验收前需要准备有效账号。
4. `Smoke password`：上一步账号的真实密码，输入时不回显。

数据库密码、JWT 密钥和维护检查 token 由脚本自动生成，不需要填写。生产配置保存到 `/opt/onetree/.env.production`，权限为 `0600`。

若 `/opt/onetree/bin/deploy` 已存在，说明首次部署已经完成，后续更新只使用该命令，不要重新导入迁移包。若首次部署中途失败且该命令尚不存在，重新执行同一条 bootstrap 命令；脚本会复用已生成的数据库和 JWT 密钥、停止未完成部署的业务容器，再从原迁移包安全重试。

成功后访问 `https://1.12.69.26`。生产配置中的精确模式为 `NGINX_CONFIG_MODE=production-ip`。

## 5. 部署后检查

自动检查覆盖服务、数据库、Worker 心跳、首页、HTTPS 和真实登录。完整学习流程继续人工测试。

```bash
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml ps
curl -fsS https://1.12.69.26/api/health/live
curl -fsS https://1.12.69.26/api/health/ready
curl -fsS https://1.12.69.26/api/health/deep
curl -I http://1.12.69.26
curl -I https://1.12.69.26
```

`http://1.12.69.26` 应返回 HTTPS 跳转；live 和 ready 均应成功。deep 成功时返回 `status: ok`、`database: connected` 和 `knowledge_base_worker: connected`。live 只检查应用进程，ready 只检查数据库；Worker 心跳由 deep 单独检查。

## 6. 后续一条命令更新

数据库镜像带 pgvector，教材向量搜索默认关闭。首次部署带这个镜像的版本前，先看[第 14 节](#14-教材向量搜索)。

**从旧版首次升级到 0020 时**，现有服务器的更新脚本可能仍使用旧的恢复工具。先在 GitHub 确认 main 的 Production readiness 成功，将该次运行的完整 40 位提交号填入下方命令。在服务器的 Bash 里从该提交提取部署工具，保留线上工作目录的旧版本供备份。脚本会再次校验提交号和检查结果。若 main 已变化，脚本在切换代码和停写前退出，此时应重新核对待发布版本。

```bash
(
  set -euo pipefail
  cd /opt/onetree
  sha='<填写已通过检查的完整提交号>'
  [[ "$sha" =~ ^[a-f0-9]{40}$ ]]
  git fetch origin main
  test "$(git rev-parse FETCH_HEAD)" = "$sha"
  tools="$(mktemp -d)"
  trap 'rm -rf -- "$tools"' EXIT
  git archive "$sha" deploy | tar -x -C "$tools"
  "$tools/deploy/bin/deploy" "$sha"
)
```

升级成功后，后续更新仍使用以下命令。若回滚到旧版，下次升级时需再次从已验收提交提取工具。

```bash
/opt/onetree/bin/deploy
```

该命令获取 `origin/main`、构建新镜像、进入维护状态、停止业务写入、创建数据库与教材备份、执行 Alembic migration，并在 smoke 成功后恢复流量。失败时保持维护状态并自动恢复旧提交、旧镜像；已经执行 migration 时同时恢复同一个备份。

## 7. 查看状态和最近 7 天日志

```bash
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml ps
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml logs --since 168h --tail 300
journalctl -u onetree-cert-renew.service --since "7 days ago" --no-pager
```

只查看单个服务时，在 `logs` 命令末尾添加精确服务名：`nginx`、`backend`、`worker`、`postgres` 或 `certbot`。

## 8. 比赛期间停止和重新启动

停止 Docker 服务：

```bash
systemctl stop docker.service docker.socket
```

重新启动：

```bash
systemctl start docker.service
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml ps
```

不要执行 `docker compose down -v`，也不要删除 `postgres_data`、`textbook_uploads`、`letsencrypt` 或 `acme_webroot` volume。

## 9. HTTPS 证书和自动续期

续期定时器每天 `03:00` 和 `15:00` 检查一次：

```bash
systemctl status onetree-cert-renew.timer --no-pager
systemctl list-timers onetree-cert-renew.timer --all
```

手动触发一次续期和校验：

```bash
systemctl start onetree-cert-renew.service
systemctl status onetree-cert-renew.service --no-pager
journalctl -u onetree-cert-renew.service -n 200 --no-pager
```

单独校验证书：

```bash
cd /opt/onetree
./deploy/bin/cert-verify onetree-ip
```

`cert-verify` 在磁盘检查证书链、SAN、私钥和有效期。脚本会从 `.env.production` 读取所需 IP 和签发邮箱。`cert-renew` 在 Nginx 重载后另行核对在线证书序列号。

ICP备案通过后，先确认两个域名均解析到 `1.12.69.26`，再执行：

```bash
cd /opt/onetree
./deploy/bin/cert-issue all
sed -i 's/^NGINX_CONFIG_MODE=.*/NGINX_CONFIG_MODE=production/' /opt/onetree/.env.production
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml up -d --wait --force-recreate nginx
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml --profile operations run --rm smoke
```

切换成功后，`onetree-cert-renew.service` 会同时续期和验证 `onetree-domain` 与 `onetree-ip`。

## 10. 数据库 revision

```bash
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml exec -T backend alembic current
```

生产数据库升级只通过 Alembic 和部署脚本执行，不在容器启动时建表或改表。

## 11. 备份、恢复和回滚

每次部署前会在 `/opt/onetree/backups` 创建数据库与教材完整快照，只保留最近 3 份完整备份。教材原文件保存在 Docker volume 中，备份轮转不会删除原文件。

列出备份 ID：

```bash
find /opt/onetree/backups -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort -r
```

回滚命令契约为：

```text
/opt/onetree/bin/rollback <backup-id>
```

将 `<backup-id>` 替换为上一条命令列出的完整 ID。rollback 会校验清单、进入维护状态、停止写入、恢复对应数据库和教材、切回备份记录的 Git 提交，最后再次执行真实登录 smoke。

## 12. 磁盘检查

```bash
df -h / /opt/onetree
du -sh /opt/onetree/backups
docker system df
```

不要手工删除正在使用的 Docker volume。备份目录由发布脚本自动轮转为最近 3 份。

## 13. 常见故障定位

AI 网关异常（对话、出题、报告无响应）：

```bash
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml ps ai-gateway
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml logs --tail 200 ai-gateway
```

`/api/ai/health/live` 表示进程存活；`/api/ai/health/ready` 在后端不可达或内部令牌不一致时返回 503。

Docker 未启动：

```bash
systemctl status docker --no-pager
journalctl -u docker -n 200 --no-pager
```

IP 证书签发失败：

```bash
ufw status verbose
ss -lntp | grep -E ':(80|443)\b'
cd /opt/onetree
./deploy/bin/cert-verify onetree-ip
```

服务器和腾讯云安全组都必须允许 `80/tcp`、`443/tcp`。域名证书只在 ICP 备案通过后处理。

服务不健康或页面返回错误：

```bash
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml ps
docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml logs --tail 300 nginx backend worker postgres
curl -i https://1.12.69.26/api/health/ready
curl -i https://1.12.69.26/api/health/deep
```

如果 deep 返回 `503` 且 `knowledge_base_worker` 为 `unavailable`，检查 worker 日志；这表示没有可用的 Worker 心跳，不会改变 live 或 ready 的轻量检查语义。

确认生产配置权限，不要输出文件内容：

```bash
stat -c '%a %U:%G %n' /opt/onetree/.env.production
```

正确结果是 root 持有且权限 `600`。

## 14. 教材向量搜索

数据库镜像是按摘要固定的 `pgvector/pgvector:1.0.0-pg18-bookworm`（PostgreSQL 18.7 加 pgvector）。它和原来的 `postgres:18-bookworm` 同为 Debian bookworm，沿用原有的 `postgres_data`。嵌入服务 `embedding`（llama.cpp 加 Qwen3-Embedding-0.6B）默认不启动，只在容器网络内可达。

`/opt/onetree/.env.production` 中的这两行要么都留空，要么一起设置。已部署服务器的文件里没有它们，等同于留空。

```text
COMPOSE_PROFILES=embedding
EMBEDDING_BASE_URL=http://embedding:8080
```

上线分两个阶段。阶段 A 是否单独上线，由项目负责人决定。

下面的命令使用这个简写，每个新终端先执行一次：

```bash
dc() { docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml "$@"; }
```

### 阶段 A：换数据库镜像，不开嵌入服务

这个阶段教材搜索只用全文检索。README 中的教材查找成绩是开启向量搜索时测的，不代表这个阶段。

1. 确认现在的 PostgreSQL 版本不高于 18.7：

   ```bash
   dc exec -T postgres psql -U onetree_maintenance -d onetree -Atc 'SHOW server_version'
   ```

   再确认数据库版本：

   ```bash
   dc exec -T backend alembic current
   ```

   记录源版本并在隔离库演练恢复。新版工具在事务中一并替换 OneTree 管理的表，避免 0007 等后续版本新增外键阻塞旧备份。若存在外部依赖，恢复会失败并回滚，不会级联删除外部对象。首次跨版本升级前应先安装新版维护工具，避免由旧版发布入口启动恢复。

2. 先拉取镜像。部署脚本在维护页期间执行 migration 时才换镜像，那时拉取失败会让部署失败：

   ```bash
   docker pull pgvector/pgvector:1.0.0-pg18-bookworm@sha256:a4ef0e037c156e06c65a59e5633ef42cb70bf7c4008a48b2d36ebad76aa34784
   ```

3. 执行 `/opt/onetree/bin/deploy`。部署前备份仍用旧镜像完成，migration 这一步重建 `postgres` 容器。

4. 确认扩展建在 `public` 下：

   ```bash
   dc exec -T postgres psql -U onetree_maintenance -d onetree -Atc \
     "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
   ```

   应输出 `public`。没有输出说明 `0010` 迁移在换镜像之前已经执行过，手动补建：

   ```bash
   dc exec -T postgres psql -U onetree_maintenance -d onetree -c 'CREATE EXTENSION vector SCHEMA public'
   ```

### 阶段 B：开启嵌入服务

1. 查看内存和 CPU：

   ```bash
   free -h
   nproc
   ```

   建议 `available` 不低于 4 Gi。这是估计值：按这套参数，CI 实测容器内存峰值为 3.1 到 3.6 GiB，随 CPU 型号而不同（模型、重排后的权重、8192 token 的缓存和计算缓冲），容器内存上限为 4 GiB。没有在生产服务器上测过。内存不够时容器会用交换分区，不报错但明显变慢。

2. 拉取嵌入服务镜像：

   ```bash
   dc --profile embedding pull embedding
   ```

   `ghcr.io` 拉不动时，在 `.env.production` 中设置 `LLAMA_CPP_IMAGE=<代理仓库>/ggml-org/llama.cpp` 后重试。标签和摘要不变，拉到的内容相同。

3. 下载模型（约 640 MB）。默认从 ModelScope 下载，也可以把其他下载地址作为参数；SHA-256 不符时不安装。

   ```bash
   /opt/onetree/deploy/bin/fetch-embedding-model
   ```

4. 只启动嵌入服务，先测这台机器够不够快。这一步不改网站的配置和容器，但会占用内存和 CPU，选访问少的时候做：

   ```bash
   dc --profile embedding up -d --wait embedding
   dc run --rm --no-deps -T -e EMBEDDING_BASE_URL=http://embedding:8080 backend python - <<'PY'
   import time
   from app.services.embedding_client import embedding_client_from_env
   sample = "A binary search tree keeps smaller keys left and larger keys right. " * 30
   passages = [f"{number}. {sample}"[:1800] for number in range(16)]
   started = time.monotonic()
   embedding_client_from_env().embed_passages(passages)
   print(f"{time.monotonic() - started:.1f} s")
   PY
   ```

   worker 生成向量时每批 16 段，最多等 60 秒，超过就整本重来。这个样例约 5500 token；按长度估计，真实英文教材的一批多两三成，中文教材的一批可达它的 4 倍。因此英文教材要求打印的时间在 40 秒以内，中文教材在 12 秒以内（估计值）；超过 60 秒会直接报 `ReadTimeout`。参考：CI 的机器上 llama.cpp 只用 2 个线程，实测约 99 到 197 token/秒，一批约 6600 token 的混合样本用时 33 秒到超过 60 秒。

   达不到时执行 `dc --profile embedding rm -sf embedding` 并停在阶段 A：这台机器建不完索引，需要先改代码（缩小批量或放宽超时）。

5. 在 `/opt/onetree/.env.production` 中加上上面那两行（已有就改成这两个值）。

6. 启动。`backend` 和 `worker` 按新配置重建，`nginx` 要跟着重建，否则仍连接旧的 `backend` 地址：

   ```bash
   dc up -d --wait
   dc up -d --wait --force-recreate nginx
   ```

7. 验证：

   ```bash
   dc ps embedding
   dc exec -T postgres psql -X -v ON_ERROR_STOP=1 -U onetree_maintenance -d onetree <<'SQL'
   SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS vector_installed;
   SELECT t.textbook_id, s.index_version, s.embedding_model, s.attempted_at,
          count(i.chunk_index) AS chunks,
          count(i.embedding) AS vectors,
          count(*) FILTER (WHERE cardinality(i.embedding) <> 1024) AS wrong_dimensions
     FROM textbook t
     LEFT JOIN textbookindexstate s USING (textbook_id)
     LEFT JOIN textbooksectionindex i USING (textbook_id)
    WHERE t.student_availability_status = 'published'
    GROUP BY t.textbook_id, s.index_version, s.embedding_model, s.attempted_at;
   SQL
   dc logs --since 10m backend worker
   docker stats --no-stream
   ```

   `embedding` 应为 healthy，`vector_installed` 应为 `t`。若扩展缺失，按阶段 A 补装后再验收。worker 逐本重建索引。对有可检索正文的教材，完成后 `embedding_model` 应为 `qwen3-embedding-0.6b-q8_0`，`vectors` 与 `chunks` 相等且大于零，`wrong_dimensions` 为零。更换模型时同步核对 Compose 中的 `EMBEDDING_DIMENSIONS` 和查询中的 1024。

   已有全文索引、还没有当前模型向量的教材仍可按字面匹配。日志中的 `section_search_degraded` 表示那次搜索退回了全文检索，`section_index_embedding_unavailable` 表示生成向量失败（服务不可用，或一批 16 段超过 60 秒）。

嵌入服务一次只处理一个请求。建索引期间，搜索的查询要排在当前这批之后，等待超过 3 秒就退回全文检索。

### 关闭嵌入服务

先停掉服务，再把 `.env.production` 中那两行改回空值，然后重建：

```bash
dc --profile embedding rm -sf embedding
dc up -d --wait
dc up -d --wait --force-recreate nginx
```

搜索回到全文检索，已生成的向量留在库中。

### 回滚

- 回滚到换镜像之后的备份：照常执行 `/opt/onetree/bin/rollback <backup-id>`。
- 回滚到换镜像之前的备份：旧版本的 Compose 文件里没有 `embedding` 服务，开启过的话先执行 `dc --profile embedding rm -sf embedding`。rollback 会换回 `postgres:18-bookworm`，完成后按下面的步骤删除扩展。

### 回到旧镜像后删除扩展

换回旧镜像不会删掉库里的 `vector` 扩展记录，而旧镜像没有扩展文件。下一次部署会在备份这一步失败：终端里只有一段 Python 报错和 `backup command failed`，不写原因；原因在 `dc logs --since 10m postgres` 里，是 `extension "vector" is not available`。即使要部署的是新版本也一样，因为备份先用旧镜像完成。两种情况会走到这一步：回滚到换镜像之前的备份；换镜像的那次部署在建好扩展后失败，并自动恢复。执行：

```bash
dc exec -T postgres psql -U onetree_maintenance -d onetree -c 'DROP EXTENSION IF EXISTS vector'
```

向量以 `REAL[]` 存储，删除扩展不丢数据。之后再部署新版本时，按阶段 A 第 4 步确认扩展。

部署失败后网站停在维护页。如果部署输出里有 `automatic recovery did not complete`，说明自动恢复没有完成，先不要撤掉维护页，要先排查恢复失败的原因。没有这句话时，用 `dc ps -a` 确认 `postgres`、`backend`、`worker`、`ai-gateway` 和 `nginx` 都在运行，再撤掉维护页：

```bash
dc exec -T nginx rm -f /var/www/certbot/.onetree-maintenance
```

## 15. 发布门禁和入口归属

首次安装、更新脚本均查询 GitHub 的 `production.yml`，只接受对应 SHA 在 main 上最新一次 push 检查成功的版本。检查未完成、失败或 API 不可用时停止发布。回滚可使用已核验的历史快照。Pages 由同一工作流成功事件触发，构建该 SHA 并核对主分支。仓库管理员还需在 main 的规则集中要求 PR、禁止强推和删除，并配置必需检查 backend、migration、frontend、ai-gateway、containers、smoke、embedding。规则生效后用测试 PR 核验失败检查会阻止合并。

独立 IP 部署选 `production-ip`，不依赖 DOM。域名模式选 `production`，OneTree 验收使用 onetree.chat 的 Host 和 SNI。仅部署 OneTree 域名时保留 `ONETREE_DOM_REQUIRED=0`，不要把 IP 入口对外宣传为 OneTree。共机时 DOM 由其运维方独立启动，容器监听 8080。先用以下命令找到 Nginx 所属网络，再将 DOM 容器以 `dom-web` 别名接入。

```bash
dc() { docker compose --env-file /opt/onetree/.env.production -f /opt/onetree/deploy/compose.production.yml "$@"; }
docker inspect --format '{{json .NetworkSettings.Networks}}' "$(dc ps -q nginx)"
docker network connect --alias dom-web "$NETWORK" "$DOM_CONTAINER"
dc exec -T nginx wget -q -O /dev/null http://dom-web:8080/
```

将上面的 NETWORK 和 DOM_CONTAINER 设为实际名称。共机切换前在 .env.production 中设置 `ONETREE_DOM_REQUIRED=1`，让 smoke 单独探测 IP 证书和 DOM 首页。该探测不带登录信息和维护令牌。容器重建后要重新确认别名，建议在 DOM 的 Compose 配置里声明该外部网络。worker 必须先写入属于本次启动的有效心跳，健康检查通过后才会执行登录验收。

## 16. 定时异机恢复点

建议目标为最多丢失 24 小时数据、4 小时恢复，实际值须用演练确认。每日 03:15 的任务会短暂停写，创建并试恢复快照，通过 smoke 后恢复服务，再上传到独立 restic 仓库。该功能需要单独启用。

1. 安装 restic，在独立主机或存储账号上初始化仓库。将 RESTIC_REPOSITORY 和 RESTIC_PASSWORD_FILE 写入仅 root 可读的 /etc/onetree/backup.env。仓库密码与生产 MODEL_SECRET_ENCRYPTION_KEY 分别托管，独立于快照、应用服务器和仓库账号。按业务保留期在存储端设置防删除和轮转策略。
2. 在 /etc/onetree/backup-alert.curl 配置接收故障文本的 HTTPS 地址及所需认证，权限设为 0600。监测任务失败和超过 24 小时未收到新备份两种情况。通过测试告警验证接收人。
3. 安装定时器并人工试跑，确认日志、站点和异机快照后再启用。

```bash
cd /opt/onetree
install -m 0644 deploy/systemd/onetree-backup* /etc/systemd/system/
systemctl daemon-reload
systemctl start onetree-backup.service
journalctl -u onetree-backup.service -n 50
systemctl start onetree-backup-watch.service
systemctl enable --now onetree-backup.timer onetree-backup-watch.timer
```

每日 05:30 的独立检查从仓库读取最新 OneTree 备份的清单。找不到快照、清单异常、清单时间超过 24 小时或超前 5 分钟都会触发同一告警。该检查只读取清单。主机停机时两个定时器都会停止，需在另一台主机监测定时任务是否按期执行。

每月在有仓库只读权限的隔离主机配置相同的 restic 环境变量，使用 Python 3.11 或更高版本运行 `deploy/bin/check-offsite --restore-to /var/tmp/onetree-drill-日期`。使用不存在的新目录。该命令下载近期快照，验证文件长度、摘要和教材归档，通过后才生成目标目录。更早的历史快照可用 `restic snapshots --tag onetree` 选择，再用 `restic restore <快照号> --target <空目录>` 下载。按清单检出对应提交，配置原模型密钥，先在空数据库和独立卷验证，再演练恢复、迁移、登录、教材访问及交卷恢复。记录快照时间、提交、恢复耗时、验证结果和演练负责人。禁止直接对在线库演练。
