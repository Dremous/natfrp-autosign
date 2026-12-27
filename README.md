<div align="center">
  <img src="docs/banner.svg" alt="natfrp-autosign — SakuraFrp 每日自动签到" width="100%" />
</div>

<div align="center">

**SakuraFrp 每日自动签到 · Docker 常驻 + 原生 WebUI**

[![CI](https://github.com/Dremous/natfrp-autosign/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Dremous/natfrp-autosign/actions/workflows/ci.yml)
[![Docker](https://github.com/Dremous/natfrp-autosign/actions/workflows/docker.yml/badge.svg?branch=main)](https://github.com/Dremous/natfrp-autosign/actions/workflows/docker.yml)
[![GHCR](https://img.shields.io/badge/GHCR-ghcr.io%2Fdremous%2Fnatfrp--autosign-6b96ff?logo=docker&logoColor=white)](https://github.com/Dremous/natfrp-autosign/pkgs/container/natfrp-autosign)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-34d6a4)](LICENSE)

</div>

> 为 [SakuraFrp（natfrp.com）](https://www.natfrp.com/user/) 打造的每日自动签到服务：**Docker 常驻部署 + WebUI 管理界面**，纯 HTTP 完成登录与签到，验证码交给自建 [captcha-gateway](https://github.com/Dremous/captcha-gateway) 识别。

- 🐳 **Docker 常驻**：镜像 `ghcr.io/dremous/natfrp-autosign:latest`，`main`、`sha-xxxx` 标签同步提供
- 🔐 **隐私友好**：不需要浏览器、不需要大模型 API Key，资源占用极低；账号密码与打码服务 API Key 全部加密存储，日志不落敏感信息
- 👥 **多账号 & 稳定重试**：每日定时（可叠加随机分钟波动）、错过补签、失败自动换题重试
- 📱 **现代 WebUI**：原生零构建、深浅色主题、手机端卡片化、支持添加到主屏幕（PWA）

## 目录

- [功能特性](#功能特性)
- [工作原理](#工作原理)
- [快速开始](#快速开始)
- [环境变量](#环境变量)
- [设置项说明](#设置项说明)
- [数据与安全](#数据与安全)
- [日志与错误对照](#日志与错误对照)
- [本地开发](#本地开发)
- [目录结构](#目录结构)
- [CI 与镜像](#ci-与镜像)
- [相关项目](#相关项目)
- [致谢与免责声明](#致谢与免责声明)
- [License](#license)

## 功能特性

| 模块 | 说明 |
| --- | --- |
| 仪表盘 | 账号数、今日已签/未签、总签到天数、下次定时（波动后的具体时间 + 倒计时 + 说明）、最近记录；每 20 秒自动刷新且不打断操作，立即签到时对应卡片显示「签到中…」 |
| 账号管理 | 添加/编辑/启用停用/删除多个 natfrp 账号，单个账号「立即签到」；多个账号可同时签到，正在签到的按钮独立禁用 |
| 签到记录 | 时间快捷筛选（全部 / 今天 / 近 7 天 / 近 30 天）、关键字搜索、按状态/账号筛选、点击行展开完整详情、按当前筛选导出 CSV、分页加载更多 |
| 运行日志 | 级别筛选、关键字搜索、「只看 WARN/ERROR」、自动刷新（默认开启，2 秒增量轮询）、跟随最新、一键清空 |
| 设置 | captcha-gateway 地址与 API Key（支持连通性测试并显示地址、HTTP 状态和耗时）、每日签到时间、随机分钟波动、时区、重试次数、重试间隔、gateway 超时、错过补签；输入时实时预览下次实际触发时间；有未保存修改时切换页面会提醒 |
| WebUI 登录 | 通过 `ADMIN_PASSWORD` 开启；登录失败 5 次/IP 限速 5 分钟；登录页支持显示/隐藏密码 |
| 界面体验 | 深色/浅色主题（首次跟随系统，可手动切换并记住）；手机端表格自动转为卡片、工具栏全宽、触控尺寸优化；支持添加到主屏幕（PWA manifest + Service Worker 离线兜底页）；骨架屏、内联错误条重试、键盘焦点样式与 `prefers-reduced-motion` 适配 |
| 静态资源版本 | 首页按静态目录内容哈希注入 `?v=`，静态文件 `Cache-Control: no-cache`，更新镜像后不会残留旧版 JS/CSS |
| 数据维护 | 签到记录自动清理（默认保留 90 天、最多 5000 条）；运行日志保留最近 2000 条；容器访问日志默认只记 4xx/5xx，不被健康检查与轮询刷屏 |

## 工作原理

```text
  WebUI / 调度器 ──► CheckinService ──► captcha-gateway
                       │                 GET /solve（version=3，gt + challenge）
                       │                 ◄── 返回 challenge + validate
                       ▼
  1. GET  natfrp.com/cgi/user/login → 302 → openid.13a.com/oauth/authorize → openid.13a.com/login
  2. GET  openid.13a.com/cgi/captcha?login            取登录验证码 gt/challenge
  3. POST openid.13a.com/cgi/password/login           带 geetest 参数提交登录
  4. GET  openid.13a.com/redirect → natfrp.com/cgi/user/login?code=.. → /user/login?success
  5. GET  natfrp.com/cgi/v4/user/info                 读取 sign.signed
  6. GET  natfrp.com/cgi/v4/user/sign?gt              取签到验证码 gt/challenge
  7. POST natfrp.com/cgi/v4/user/sign                 提交签到
  8. GET  natfrp.com/cgi/v4/user/info                 复查 sign.signed，确认真实生效
```

- 登录、签到两次极验 v3 都只需 `gt` + `challenge`，由 captcha-gateway 用 gtlv + 九宫格求解器完成识别，拿到 `validate` 直接提交。
- 极验登录验证码对低风险会话会直接返回 `result="success"` + `validate`（免识别直接通过），新版 captcha-gateway 会直接回传该 `validate`；若遇到 `space`（3D 空间点选）等暂不支持的题型，或滑块服务端风控 `error_113`（网关统一返回 `50001`），签到服务会自动重新取一张登录验证码重试（单次最多 4 张，失败后先等待 2/4/8 秒）。
- 签到验证码遇到 `50001`（如滑块风控 `error_113`）同样会自动重新取一张签到验证码退避重试（单次最多 4 张，等待 2/4/8 秒）；签到接口返回的文字（如“运气不错，获得 1.6 GiB 流量。”）仅作为奖励展示，**成功与否以复查 `sign.signed` 为准**，未生效会自动换验证码重试。
- 触发 natfrp 风控（如“操作频繁, 请 24 小时后重试”）或密码错误属于不可重试错误，会立即停止，避免加重风控。

## 快速开始

### 1. 准备 captcha-gateway

先部署 [Dremous/captcha-gateway](https://github.com/Dremous/captcha-gateway)，记下它的访问地址和 API Key（对应 gateway 的 `API_KEY` 环境变量）。

> [!WARNING]
> 如果 captcha-gateway 跑在同一台 Docker 主机上，**不要填 `127.0.0.1`**（那指向 natfrp-autosign 容器自己）。请填宿主机局域网 IP（如 `http://192.168.1.10:8000`），或把两个容器放进同一个 Docker 网络后用服务名（如 `http://captcha-gateway:8000`）。

> [!TIP]
> 在设置页填 `http://192.168.1.10:8000` 或完整 `http://192.168.1.10:8000/solve` 都可以，服务会自动补全 `/solve`。

### 2. 部署 natfrp-autosign

**方式 A：使用 GHCR 镜像（推荐）**

```bash
mkdir -p natfrp-autosign && cd natfrp-autosign

# 下载镜像版 compose 文件与 .env 示例
curl -fsSLO https://raw.githubusercontent.com/Dremous/natfrp-autosign/main/docker-compose.image.yml
curl -fsSLO https://raw.githubusercontent.com/Dremous/natfrp-autosign/main/.env.example
cp .env.example .env
# 编辑 .env，把 ADMIN_PASSWORD 改成你自己的强密码

docker compose -f docker-compose.image.yml up -d
```

或者直接 `docker run`：

```bash
docker volume create natfrp-autosign-data
docker run -d --name natfrp-autosign --restart unless-stopped \
  -p 8080:8080 \
  -e ADMIN_PASSWORD='你的管理密码' \
  -v natfrp-autosign-data:/app/data \
  ghcr.io/dremous/natfrp-autosign:latest
```

> [!NOTE]
> 首次推送后 GHCR 包默认是 Private：可在 GitHub 仓库页面右侧 **Packages → natfrp-autosign → Package settings** 把可见性改为 Public；或者先 `docker login ghcr.io` 再拉取。也可以把 `docker-compose.image.yml` 和 `.env.example` 手动下载到同一目录后再执行上面的命令。

**方式 B：本地构建（开发 / 无外网 GHCR）**

```bash
git clone https://github.com/Dremous/natfrp-autosign.git
cd natfrp-autosign
cp .env.example .env
# 修改 .env 里的 ADMIN_PASSWORD
docker compose up -d --build
```

启动后容器监听 `8080`，健康检查为 `GET /api/health`。

### 3. 在 WebUI 完成配置

1. 浏览器打开 `http://<服务器IP>:8080`，输入 `ADMIN_USERNAME`（默认 `admin`）和 `.env` 里的 `ADMIN_PASSWORD` 登录。
2. 打开「设置」：填入 captcha-gateway 地址和 API Key，按需修改每日签到时间（默认 `08:30`，时区 `Asia/Shanghai`），保存后点 **测试连通性**。
3. 打开「账号」：添加 natfrp 账号（**用户名 + 密码**，注意是 natfrp 用户名不是邮箱），支持添加多个账号。
4. 在「账号」或「仪表盘」点 **立即签到** 验证一次；能看到签到成功、奖励和流量变化就说明全链路通了。
5. 之后每天到点自动签到；同一天已签到成功（或已签）的账号再次触发会直接跳过，不会白白请求验证码。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATA_DIR` | 镜像内 `/app/data` | SQLite 数据库与加密密钥目录，必须挂载持久化 |
| `ADMIN_USERNAME` | `admin` | WebUI 登录用户名 |
| `ADMIN_PASSWORD` | 空 | WebUI 登录密码。留空 = 不开启 WebUI 登录（页面会显示警告条，仅建议可信内网使用） |
| `COOKIE_SECURE` | `0` | 通过 HTTPS 反向代理访问时设为 `1`，会话 Cookie 仅 HTTPS 发送 |
| `SCHEDULER_ENABLED` | `1` | 设为 `0` 关闭内置定时调度（仍可手动签到） |
| `TZ` | `Asia/Shanghai` | 容器系统时区；定时逻辑以 WebUI 设置里的时区为准 |
| `RECORD_RETENTION_DAYS` | `90` | 签到记录保留天数，早于该天数的记录会自动删除；`0` = 不按时间清理 |
| `RECORD_MAX_COUNT` | `5000` | 签到记录最多保留条数，超出时删除最旧的记录；`0` = 不按数量清理。两项都为 `0` 时完全关闭自动清理 |
| `ACCESS_LOG` | `errors` | 容器访问日志模式：`errors` 只记录 4xx/5xx 并静默 `/api/health` 与成功请求；`all` 保留 uvicorn 全部访问日志；`off` 关闭访问日志。应用自身的运行日志不受影响 |

## 设置项说明

| 设置 | 默认值 | 说明 |
| --- | --- | --- |
| captcha-gateway 地址 | 空 | 如 `http://192.168.1.10:8000`，保存时自动规范为 `…/solve` |
| API Key | 空 | captcha-gateway 的 `API_KEY`，加密存储，接口只返回“是否已设置” |
| 每日签到时间 | `08:30` | 24 小时制 `HH:MM`，在设定时区内生效 |
| 随机分钟波动 | `10` | 每天在设定时间前后随机浮动 ±N 分钟（0–60）；`0` 表示准点触发。同一天内偏移固定（重启不变），偏移跨午夜时仍按基准日期每天只执行一次；仪表盘「下次定时签到」和倒计时显示的是波动后的实际时间 |
| 时区 | `Asia/Shanghai` | IANA 时区名，决定“每天几点”和“今天”的判断 |
| 失败重试次数 | `3` | 同一账号一次运行内最多尝试次数（含首次），每次重试都会重新取验证码 |
| 重试间隔（秒） | `10` | 两次尝试之间的等待；gateway 返回 `Retry-After` 时取两者较大值 |
| gateway 超时（秒） | `120` | 单次 `/solve` 请求超时，识别较慢可调大 |
| 错过补签 | 开 | 开启：服务在签到时间之后才启动/重启，当天仍会补签；关闭：超过时间则跳过当天 |

## 数据与安全

容器数据卷 `/app/data` 内：

| 文件 | 说明 |
| --- | --- |
| `natfrp-autosign.db` | SQLite：账号、签到记录、日志、设置 |
| `secret.key` | Fernet 加密密钥（加密账号密码与 gateway API Key），权限 0600 |
| `session.key` | WebUI 会话签名密钥，权限 0600 |

- 账号密码与 gateway API Key 落库前加密；任何 API 都不返回明文或密文；日志里不会出现密码与 API Key。
- 签到记录自动清理：默认保留最近 **90 天**且最多 **5000 条**（`RECORD_RETENTION_DAYS` / `RECORD_MAX_COUNT` 可调，`0` 关闭对应维度）。服务启动时清理一次，运行中每写入 50 条新记录触发一次；清理只删除历史 `records` 行，不影响账号表里保存的最近状态/连续天数/流量统计。运行日志单独保留最近 2000 条。
- 容器 stdout 默认只记录 4xx/5xx 访问日志与业务运行日志（`ACCESS_LOG=errors`），不会因为 Docker 健康检查每 30 秒请求 `/api/health` 或 WebUI 轮询接口而刷屏；`docker-compose*.yml` 已配置 `json-file` 日志轮转（单文件 10 MB、最多 3 个）。
- 备份/迁移：复制整个 `/app/data` 卷即可。

> [!CAUTION]
> **丢失 `secret.key` 后已保存的密码和 Key 无法解密，只能重新填写。**
> 容器内以 `uid 10001` 的非 root 用户运行；若改用宿主机目录 bind mount，请先 `chown -R 10001:10001 ./data`。
> 建议放在内网或 HTTPS 反向代理之后；公网暴露时务必设置强 `ADMIN_PASSWORD` 并开启 `COOKIE_SECURE=1`。

## 日志与错误对照

| 日志/提示 | 原因与处理 |
| --- | --- |
| `未配置 captcha-gateway 地址` | 到「设置」填写地址并保存 |
| `无法连接 captcha-gateway` / `超时` | 地址填错、容器网络不通，或同机填了 `127.0.0.1`；检查地址与 gateway 是否运行 |
| `captcha-gateway 拒绝了 API Key（40101）` | API Key 与 gateway 的 `API_KEY` 不一致 |
| `接口路径不存在（40400）` | 地址路径不对，应为 `/solve`；重新保存地址让服务自动补全 |
| `未能识别验证码（50001）` | 打码失败，会自动换题重试；频繁出现请检查 captcha-gateway 的求解器/模型 |
| `登录验证码未通过（…space/error_113…），换一张登录验证码重试` | 登录验证码下发了暂不支持的 `space` 题型或遇到极验风控 `error_113`；服务会自动重新取一张登录验证码，等待 2/4/8 秒后重试，单次最多换 4 张 |
| `登录验证码连续 4 张未通过` | 连续多张登录验证码都无法通过（`space`、`error_113` 等）；建议等待一段时间后再试，或检查网络出口与 captcha-gateway 状态 |
| `签到验证码未通过（…error_113…），换一张签到验证码重试` | 签到验证码遇到 `50001`（例如滑块风控 `error_113`）；服务会自动重新取签到验证码并退避重试，单次最多 4 张 |
| `签到验证码连续 4 张未通过` | 连续多张签到验证码都返回 `50001`，本次尝试失败，等待冷却或检查出口网络后再试 |
| `请求频率超限` / `服务繁忙`（42901/50301/50302） | gateway 限流或并发满，服务会根据 `Retry-After` 等待后重试 |
| `natfrp 登录验证码触发频率限制：操作频繁…` | 触发 natfrp 风控，24 小时内不要再尝试，也不要频繁手动签到 |
| `登录失败：用户名或密码错误` | 核对 natfrp 用户名与密码（Natfrp 使用用户名登录） |
| `签到提交后状态未变更` | 验证码通过但 `sign.signed` 未变为已签，服务已自动换题重试；持续失败请附日志反馈 |
| `今日已签到` | 正常状态：当天已经签过，无需再次请求验证码 |

## 本地开发

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# 启动服务（create_app 为工厂函数）
ADMIN_PASSWORD=admin uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080

# 运行测试（全部使用 httpx.MockTransport 模拟，不会访问真实 natfrp / 打码服务）
pytest -q
```

> [!NOTE]
> 仓库的 CI 在 GitHub Actions 中运行 pytest 与镜像构建；本地提交前跑一遍 `pytest -q` 即可（测试不依赖网络与真实账号）。

## 目录结构

```text
app/
  main.py            FastAPI 应用、HTTP 路由、访问日志过滤器
  config.py          环境变量配置
  service.py         签到编排：重试、加锁、记录、日志
  natfrp.py          natfrp / OpenID 纯 HTTP 协议实现
  captcha_gateway.py captcha-gateway /solve 客户端
  scheduler.py       每日定时判断与后台调度线程
  security.py        Fernet 加密与 HMAC 会话签名
  storage.py         SQLite 数据层与记录自动清理
  timeutil.py        时间、字节格式化、奖励文本解析
  errors.py          业务异常
  static/            原生 WebUI
    index.html / style.css / sw.js / icons/
    js/              原生 ES 模块（core / accounts / records / logs / dashboard / settings / app，零构建）
tests/               pytest 测试（模拟 natfrp 全流程、API、存储清理与日志过滤）
docs/banner.svg      README 横幅
Dockerfile / docker-compose.yml / docker-compose.image.yml
.github/workflows/   ci.yml（测试）与 docker.yml（构建并推送 GHCR）
```

## CI 与镜像

- 推送到 `main`：`.github/workflows/ci.yml` 运行 `pytest`；`.github/workflows/docker.yml` 构建并推送 `ghcr.io/dremous/natfrp-autosign` 的 `latest`、`main`、`sha-<短提交>` 标签，均支持 `workflow_dispatch` 手动触发。
- 不依赖 GitHub Actions 定时任务，签到调度运行在你自己的 Docker 主机上，不受 Actions cron 延迟/停用影响。

## 相关项目

- [Dremous/captcha-gateway](https://github.com/Dremous/captcha-gateway)：自建极验 v3/v4 打码网关，提供 `/solve` 接口与 WebUI 管理，是 natfrp-autosign 登录/签到验证码的识别后端。

## 致谢与免责声明

- 登录/签到协议流程参考了 [claaudy/sakurafrp-auto-sign](https://github.com/claaudy/sakurafrp-auto-sign)（MIT）公开的协议说明，验证码识别由 [Dremous/captcha-gateway](https://github.com/Dremous/captcha-gateway) 提供。
- 本项目仅供学习与个人账号自动化使用，请遵守 SakuraFrp 服务条款；因使用本工具导致的账号风控或损失由使用者自行承担。

## License

[MIT](LICENSE)
