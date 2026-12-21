# my-cloud-server

单用户、多设备的私有云服务：把本机/局域网磁盘变成可通过浏览器访问的云盘，并提供相册、便签、设备配对与管理后台。后端为 Python + Flask + Waitress，数据落 SQLite，前端为 Vue 3 + Vite。

## 功能特性

- **云盘**：多共享盘、目录浏览、上传/下载、文件夹上传、Range 下载、签名临时 URL、文件夹打包 ZIP、回收站、搜索、缩略图、分片上传（CRC32 + 断点续传）。
- **相册**：整包/分片上传（MD5 秒传、CRC32 分块校验）、内容寻址去重、缩略图、分页/增量同步、回收站、磁盘空间保护。
- **便签**：笔记本/便签 CRUD、置顶、分页、增量同步、`If-Match` 乐观锁、软删除/恢复、附件与缩略图、逐条 txt/JSON 冷备。
- **门户与配对**：`/` 应用宫格、配对码换设备 token、设备撤销；管理后台登录、统计、设备/云盘共享/便签管理。
- **插件化**：每个插件独立 SQLite 数据库与 Alembic 迁移；单插件加载失败不影响整体。
- **TAE 热更新**：开发机打包并按源文件变更自动重新打包，目标机常驻轮询签名清单，自动执行“停服 → 解压替换 → 启服 → 健康检查”，失败可回滚。

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.11、Flask 3、Waitress、SQLite + Alembic |
| 前端 | Vue 3、Vite 5、Element Plus |
| 部署 | TAE（Trusted Action Executor，仓库内 `tae/`） |
| 测试 | pytest |

## 目录结构

```
my-cloud-server/
├── app.py                  # Flask 应用工厂 + Waitress 入口（0.0.0.0:5000）
├── config.py               # 路径/环境变量/业务常量
├── core/                   # 核心：鉴权、数据库、文件存储、任务队列、签名 URL、前端托管
├── plugins/
│   ├── notes/              # 便签插件
│   ├── photos/             # 相册插件
│   ├── drive/              # 云盘插件
│   └── canvas/             # 自由画布插件（Notebook/Section/Page、op-log、资产同步）
├── admin/                  # 管理后台后端 API
├── admin-frontend/         # 管理后台前端源码（构建到 static/admin）
├── web/                    # 门户/相册/云盘前端源码（构建到 static/web）
├── static/                 # 构建产物与占位图（不入库）
├── scripts/                # 配对码、数据库备份、本地部署、TAE 启停辅助等
├── tae/                    # TAE 热更新服务端/客户端
├── tests/                  # 服务端测试
├── .taeignore              # TAE 打包忽略规则
├── tae-config.yaml         # TAE 开发机配置
├── requirements.txt
└── ARCHITECTURE.md         # 架构与接口详细设计
```

## 快速开始

### 1. 环境要求

- Python 3.11 及以上
- Node.js 18 及以上（仅构建前端时需要）
- Windows / Linux 均可

### 2. 创建虚拟环境并安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Linux/macOS 使用 `source .venv/bin/activate`。

### 3. 构建前端

```powershell
# 管理后台 → static/admin
cd admin-frontend
npm install
npm run build

# 门户/相册/云盘 → static/web
cd ..\web
npm install
npm run build

# 回到 server 目录再启动（重要）
cd ..
python app.py
```

注意：`npm run build` 的输出目录是相对各自前端目录配置的（`admin-frontend → ../static/admin`、`web → ../static/web`），因此在 `web` 目录构建完成后必须回到 server 目录再运行 `python app.py`。

也可以运行 `scripts/deploy.ps1` 一键构建：脚本会依次构建管理后台（→ `static/admin`）与云服务前端（→ `static/web`），并检查 server 同级目录下的 `open-note-frontend`、`open-note-mobile`：存在时分别构建桌面/手机便签并复制到 `static/desktop`、`static/mobile`，最后回到 server 目录启动服务。

便签前端（`static/desktop`、`static/mobile`）源码不在本仓库；对应产物缺失时 `/`、`/portal`、`/portal/pair.html`、`/web/note`、`/admin` 会返回 200 的中文构建指引页，而不是 404。

### 4. 启动服务

```powershell
python app.py
```

服务监听 `http://0.0.0.0:5000`，健康检查：`GET /api/health`。

启动时终端会打印本机 URL、局域网 IP URL、`/admin` 与 `/portal/pair.html`；若 `ADMIN_PASSWORD` 仍为默认 `admin123` 会给出警告，前端产物缺失时会提示运行 `scripts/deploy.ps1`。

首次启动会自动创建 `data/`、各插件 SQLite 数据库和占位图。

也可以使用一键脚本（建虚拟环境、装依赖、构建前端、启动）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1
```

### 5. 设备配对

1. 打开 `/admin`，使用默认密码 `admin123` 登录（**正式使用前务必修改**）。
2. 生成配对码（管理后台，或 `python scripts/gen_pair_code.py`）。
3. 打开门户 `/`，进入配对页 `/portal/pair.html`，输入配对码。
4. 配对成功后设备 token 保存在浏览器 `localStorage`，后续 API 自动携带 `Authorization: Bearer <token>`。

### 6. 常用入口

| 入口 | 说明 |
|---|---|
| `/`、`/portal` | 门户应用宫格 |
| `/portal/pair.html` | 设备配对 |
| `/web/album` | 相册 |
| `/web/drive` | 云盘 |
| `/web/note` | 便签（需便签前端构建产物） |
| `/admin` | 管理后台 |
| `/api/health` | 健康检查 |

## 配置

配置从仓库根目录 `.env` 读取（真实环境变量优先），修改后需重启。可参考 `.env.example`。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DATA_DIR` | `<repo>/data` | SQLite 与运行时数据根目录 |
| `PHOTOS_DIR` | `<DATA_DIR>/photos` | 相册原图/缩略图（可指向大容量磁盘） |
| `ATTACH_DIR` | `<DATA_DIR>/files` | 便签附件 |
| `BACKUP_DIR` | `<repo>/backup` | 便签冷备与数据库备份 |
| `ADMIN_PASSWORD` | `admin123` | 管理后台密码 |
| `DRIVE_SHARES_JSON` | 空 | 云盘共享：`{"DATA":"D:/data","MEDIA":"D:/media"}` |
| `SIGN_SECRET` | 空 | 云盘签名 URL 的 HMAC 密钥；空则自动生成并存入 `core.db` |
| `SINGLE_USER_ID` / `SINGLE_USER_NAME` | `1` / `user` | 单用户标识 |

更多常量（分页、回收站保留天数、缩略图规格、分片大小等）见 `config.py`。

### 数据库备份

SQLite 使用 WAL 模式，不能直接拷贝 `.db` 文件；使用内置脚本通过 `sqlite3` 的 backup API 做一致性备份（覆盖已存在的 core / notes / photos / drive / canvas 五个库，并执行 `integrity_check` 校验）：

```powershell
# 默认输出到 {BACKUP_DIR}/db/<时间戳>/
.\.venv\Scripts\python.exe scripts\backup_db.py

# 指定输出目录
.\.venv\Scripts\python.exe scripts\backup_db.py --out D:\backup\db
```

恢复时先停止服务，再用备份目录中的 `core.db` / `notes.db` / `photos.db` / `drive.db` / `canvas.db` 覆盖 `DATA_DIR` 下的同名文件。

### 云盘共享

解析优先级：管理后台维护的 `drive.db.drive_shares` → `DRIVE_SHARES_JSON` → Windows SMB 共享注册表自动发现。云盘默认关闭，需在管理后台开启。

## API 概览

所有 `/api/*` 默认需要设备 token（管理后台、健康检查、配对、下载等白名单除外）。响应统一为 `{code, msg, data}`。

| 模块 | 主要端点 |
|---|---|
| 设备 | `POST /api/devices/pair`、`GET /api/devices/me`、`GET/DELETE /api/devices` |
| 云盘 | `/api/drive/shares`、`/list`、`/upload/*`、`/download`、`/sign`、`/thumb`、`/trash/*` |
| 相册 | `/api/photos`、`/api/photos/upload/*`、`/api/photos/<id>/download`、`/api/photos/sync` |
| 便签 | `/api/notebooks`、`/api/notes`、`/api/attachments/*` |
| 画布 | `/api/canvas/ping`、`/api/canvas/tree`、`/api/canvas/{canvases,sections,pages}/*`、`/api/canvas/ops`、`/api/canvas/snapshots`、`/api/canvas/assets/*`、`/api/canvas/trash/*` |
| 管理 | `/api/admin/login`、`/api/admin/devices/*`、`/api/admin/drive/*` |

云盘下载支持两种鉴权：设备 token，或 `GET /api/drive/sign` 签发的短时签名 URL。详细协议见 `ARCHITECTURE.md` 与 `SPEC-*.md`。

## 测试

```powershell
python -m pip install -r requirements-test.txt
python -m pytest tests -q       # 服务端
python -m pytest tae/tests -q   # TAE（依赖外部 mock_server 的 e2e 在未安装时自动跳过）
```

## 部署与热更新

### 本地一键部署

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1
```

脚本会准备虚拟环境、安装依赖、构建前端并启动 `app.py`，不涉及 TAE。

### TAE 是什么

TAE（Trusted Action Executor）是仓库自带的轻量热更新工具：

1. 开发机把项目按 `.taeignore` 打成 `tar.gz`，计算 SHA-256；
2. 启动临时 HTTP 服务，动态生成 **Ed25519 签名**的动作清单（签名私钥每次运行重新生成）；
3. 目标机凭 token 拉取公钥、清单和部署包，验签、校验包哈希后执行动作链；
4. 动作执行状态写入 SQLite，支持失败回滚和断电恢复。

动作链默认为：

```
stop-service（可选） → deploy-package（解压替换） → start-service（可选） → wait-health（可选）
```

其中健康检查失败会触发整链回滚（恢复旧文件、反向执行启停命令）。其他动作失败默认中止，不自动回滚。

### TAE 本体与项目内安装

TAE 本体是独立项目；本仓库的 `tae/` 是安装到本项目里的副本。安装到新项目时，把 TAE 本体的 `tae/` 目录整体复制到项目根目录（或设置 `PYTHONPATH` 指向 TAE 本体），项目侧只需提供 `tae-config.yaml`。升级 TAE 时用本体覆盖副本即可。

首次安装时 `target_dir` 可以指向目标机上一个全新的项目目录：TAE 会自动创建目录，stop-service 在目录不存在时自动跳过（无旧服务可停），随后 start / 健康检查正常执行。这等价于“把本地项目移动到目标机的新项目目录”的安装方式。注意部署包不包含 `.venv` 等被 `.taeignore` 排除的内容，首次安装前需确保生命周期命令使用的 Python/虚拟环境在目标机可用，或先把命令改为目标机已有的解释器路径。

### 安装 TAE 依赖

TAE 依赖的 `cryptography`、`requests` 已包含在 `requirements.txt`。目标机只需要 Python 与 TAE 客户端代码（`tae/` 不会被打进部署包）：

- 目标机保留一份 TAE 本体检出/副本，或使用项目内的 `tae/` 副本；
- 若 TAE 不在目标应用目录内，可设置 `PYTHONPATH` 指向 TAE 本体目录；
- 只安装 TAE 客户端依赖时可执行：`python -m pip install cryptography requests`。

### 配置 tae-config.yaml

```yaml
project_dir: .                  # 开发机项目根目录（相对启动命令的 CWD）
target_dir: D:\apps\my-cloud-server   # 目标机应用目录（必填，绝对路径）
ignore_file: .taeignore

# 生命周期命令在 target_dir 下执行
stop_command: 'if exist scripts\tae_service.py (.venv\Scripts\python.exe scripts\tae_service.py stop) else (exit /b 0)'
start_command: '.venv\Scripts\python.exe scripts\tae_service.py start'
start_detach: false             # 辅助脚本立即返回，不需要 TAE 再后台化
start_log: none                 # 日志由 tae_service.py 写入 data/server.log

health_check_url: http://127.0.0.1:5000/api/health
health_check_timeout: 60

watch_project: false            # 是否默认开启源文件监听
watch_interval: 5               # 源文件指纹检查间隔（秒）

host: 0.0.0.0
port: 8000
token: change-me-token          # 必须替换，客户端使用同一 token
```

要点：

- `target_dir` 是目标机上的应用目录，不要求事先存在：首次安装时 TAE 会自动创建目录，`stop-service` 在目录不存在时自动跳过，随后部署包解压到该目录并执行 `start-service` / 健康检查。建议其父目录已存在且可写；生命周期命令依赖的 Python/虚拟环境需在目标机预先可用。
- 命令一律在 `target_dir` 下执行，Windows 下由 `cmd.exe` 解释。
- `start_detach: false` 表示 TAE 会等待启动命令返回；`scripts/tae_service.py start` 会拉起后台服务并立即返回，因此配合健康检查确认就绪。
- 目标机若用 Linux，把示例命令换成 `.venv/bin/python` 或系统 Python 即可。
- `tae-config.yaml`、`.env` 已加入 `.taeignore`，不会随包上传到目标机。

### 方式一：一次性热部署

开发机（改完代码后执行）：

```powershell
python -m tae serve --config tae-config.yaml
```

输出会包含服务地址、公钥指纹、包哈希，以及可直接复制的客户端命令。保持该进程运行，然后在目标机执行：

```powershell
python -m tae deploy --server http://<开发机IP>:8000 --token change-me-token --workspace D:\tae\workspace
```

部署完成即退出。之后每次改代码，需要重新启动 `serve` 打包，再执行一次 `deploy`。

### 方式二：常驻自动热更新（推荐）

开发机开启源文件监听：

```powershell
python -m tae serve --config tae-config.yaml --watch
```

目标机启动常驻监听：

```powershell
python -m tae watch --server http://<开发机IP>:8000 --token change-me-token --workspace D:\tae\workspace --interval 10
```

完整流程：

1. 开发机 `serve --watch` 每隔 `watch_interval` 秒计算源文件指纹（相对路径 + 大小 + mtime），发现变化即重新打包并原子切换当前包；
2. 目标机 `watch` 每隔 `--interval` 秒拉取签名动作清单，**先验签和检查时效**，再读取部署包哈希；
3. 把包哈希与工作目录中的 `applied_revision.json` 比较；一致则跳过，不下载、不重启；
4. 发现新哈希则流式下载部署包、校验 SHA-256，执行“停服 → 解压替换 → 启服 → 健康检查”；
5. 成功后写入新的已应用版本；网络/下载等未执行失败不推进版本，下一轮重试；
6. 健康检查失败时自动回滚旧文件和启停命令；应用失败（含健康检查回滚）的包哈希会被暂停重试，直到开发机发布新的包；网络类错误按指数退避重试。

`--workspace` 用于持久化下载缓存、SQLite 状态和已应用版本，建议固定并放在与 `target_dir` **同一磁盘分区**（Windows 跨盘 `os.replace` 会失败）。同一工作目录有锁文件保护，避免重复启动；确认没有其他 watch 进程后，遗留锁可加 `--force` 清理。

### 生命周期辅助脚本

`scripts/tae_service.py` 用 PID 文件管理 `app.py`，适合直接写进 `tae-config.yaml`：

```powershell
python scripts/tae_service.py start    # 后台启动，写 data/server.pid
python scripts/tae_service.py stop     # 停止；未运行时返回 0（幂等）
python scripts/tae_service.py status   # 查看状态
```

服务日志写入 `data/server.log`。生产环境建议改用 systemd、NSSM、WinSW 或任务计划程序托管。

### 安全与限制

- 服务端与客户端之间是 **HTTP + Bearer token**，token 会出现在命令行历史/进程列表；请只在可信内网（如 Tailscale）使用，或在外层加 HTTPS 反向代理。
- 签名私钥每次 `serve` 重新生成，客户端从同一服务端获取公钥，主要用于防传输篡改，不能防御能同时替换公钥的攻击者。
- TAE 不是 Windows 服务管理器；目标机的 `watch` 需自行设为开机自启/服务。
- `archive.extract` 只覆盖/新增文件，**不会删除**源项目中已删除的文件；需要清理时手动处理。
- 手动 `deploy` 不会写入 `applied_revision.json`，之后首次启动 `watch` 会再部署一次，随后进入跳过逻辑。
- 前端源码目录 `web/`、`admin-frontend/` 不进部署包；修改前端后需先 `npm run build`，再等 TAE 重新打包 `static/` 产物。
- 若目标机与应用目录不在同一台机器，`health_check_url` 要用目标机本地可访问的地址（`127.0.0.1` 指目标机）。

### TAE 命令速查

| 场景 | 命令 |
|---|---|
| 仅打包 | `python -m tae package --config tae-config.yaml` |
| 开发机热部署服务 | `python -m tae serve --config tae-config.yaml` |
| 开发机服务 + 自动重新打包 | `python -m tae serve --config tae-config.yaml --watch` |
| 目标机一次性部署 | `python -m tae deploy --server URL --token TOKEN --workspace DIR` |
| 目标机常驻热更新 | `python -m tae watch --server URL --token TOKEN --workspace DIR --interval 10` |
| 目标机状态 | `python scripts/tae_service.py status` |

## 文档索引

- `ARCHITECTURE.md`：总体架构、插件协议、云盘/相册/便签设计、TAE 动作协议。
- `SERVER_SKELETON.md`：服务端骨架与演进计划。
- `SPEC-CLOUD-PORTAL.md`：门户与配对。
- `SPEC-WEB-FRONTEND.md`：门户/相册/云盘前端。
- `SPEC-UPLOAD-TRANSPORT.md`：分片上传与校验传输。
- `SPEC-CLOUD-RECYCLE-RECOVERY.md`：回收站与恢复。

## 已知说明

- 单用户多设备模型，不适合直接暴露到公网多租户使用。
- 云盘默认关闭，需在管理后台开启；共享目录由管理后台或 `DRIVE_SHARES_JSON` 配置。
- 管理后台会话保存在进程内存，重启后需重新登录。
- 生产环境请修改 `ADMIN_PASSWORD`、`token`，并妥善保管 `.env` 与 `data/`。
