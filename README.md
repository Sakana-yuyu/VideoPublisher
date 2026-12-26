<p align="center">
  <img src="src-tauri/icons/icon.png" width="76" alt="映发图标">
</p>

<h1 align="center">映发 · VideoPublisher</h1>

<p align="center">选一次视频，写一份文案，设置一张封面，在 Windows 上管理八个平台的发布任务。</p>

<p align="center">
  <a href="https://github.com/Sakana-yuyu/VideoPublisher/releases/latest">下载 Windows 安装包</a> ·
  <a href="#发布视频">发布视频</a> ·
  <a href="#评论助手">评论助手</a> ·
  <a href="#从源码运行">从源码运行</a> ·
  <a href="docs/usage.md">使用手册</a>
</p>

映发是一款本地桌面工具。你可以保存草稿和模板，按平台预览封面，立即发布或设定时间。每个平台都有独立的登录配置和任务记录。某个平台中途失败时，可以单独处理该平台的任务。

![映发新建发布界面，展示共用文案、八个平台和封面设置](docs/images/publish.png)

## 发布视频

1. 在「账号管理」中登录需要使用的平台。映发的登录状态与日常浏览器分开保存。
2. 拖入视频，填写标题、简介和话题。封面可选 JPG、PNG、WebP，也可以直接从视频截帧。
3. 选择发布平台。想观看自动操作时，请在「投稿设置」上方勾选「显示投稿窗口」。展开设置，核对版权、创作声明、受众和可见性。
4. 点击「一键发布」或设置本机定时任务，在「发布记录」中查看各站进度。

「发布记录」按平台分组，顶部显示有记录的平台和各自的任务数量。点击平台名可单独查看，点击「全部平台」恢复分组。组内按最近创建或重试时间排序。计数包含检查、失败等记录，不代表公开作品数。

> [!IMPORTANT]
> 「查看预览」只在本地生成图片。**「仅检查」会把素材上传到平台**，可能留下草稿。「一键发布」会直接提交。若提交结果显示「待核实」，请先在对应平台确认，避免重复投稿。

新版 B 站投稿页会自动添加标签。映发会移除未指定的标签，等待回显并补填一次。默认保留已接受的标签，跳过的标签会显示在发布记录里。如果所有标签都必须生效，请在「投稿设置」勾选「B 站严格匹配全部标签」。没有标签生效或无法确认页面状态时，映发会停止投稿。

如果 B 站投稿入口提示本地浏览器保存了旧稿，映发会先关闭恢复提示，再上传本次选择的视频，避免文件选择后仍停留在入口页。

### 横屏视频的封面

可以继续共用一张封面。如果准备了多张不同比例的图片，可把 3:4 竖图放在主封面，在「投稿设置」中添加 4:3 横图和 16:9 横图。点击「查看预览」核对各张图。可选横图按原比例上传，平台仍可能再次裁剪。换成竖屏视频时，请移除不适用的横图。

| 使用位置 | 对应图片 |
| --- | --- |
| 抖音竖封面 | 主封面 |
| 抖音横封面、小红书横屏视频、B 站首页 | 4:3 横图 |
| B 站个人空间、百家号、YouTube | 单独选择的横版图 |

### 从本地草稿启动

映发完全退出后，可用 `video-publisher.exe --draft "D:\视频\演示.vp.json"` 打开 UTF-8 编码的本机草稿。文件大小上限为 128 KiB。文件中的 `video`、`cover`、`ratioCover`、`wideCover` 使用本机绝对路径，`title`、`desc`、`tagText` 分别是标题、简介和空格分隔的话题。`platforms` 使用平台代码数组，如 `["dy","xhs","bili"]`，`showBrowser` 为 `true` 时显示投稿窗口。只打开可信草稿。启动参数不会自动提交或覆盖原编辑器缓存，修改后请点击「保存草稿」。

### 平台适配

下表列出当前版本的默认封面尺寸及应用内的投稿设置。平台可能对成片和封面再次处理。

| 平台 | 默认封面 | 投稿时注意 | 评论助手 |
| --- | --- | --- | :---: |
| 抖音 | 1080 × 1440 | 标题最多 30 字，没有独立标题框时放在正文首行 | 支持 |
| 小红书 | 1080 × 1440 | 标题最多 20 字 | 支持 |
| 哔哩哔哩 Bilibili | 1600 × 1000 | 至少一个标签，自制需选择创作声明，转载需填写来源。分区留空使用平台推荐 | 支持 |
| 微信视频号 | 1080 × 1440 | 可单独设置 6 至 16 字短标题 | — |
| 快手 | 1080 × 1440 | 核对描述、封面及确认发布弹窗 | — |
| 百家号 | 1280 × 720 | 标题最多 30 字，标题和简介分别填写 | — |
| TikTok | 1080 × 1920 | 需要网页版提供外部封面上传入口 | — |
| YouTube | 1280 × 720 | 每次确认儿童受众和视频可见性 | — |

本机最多并行运行三个后台浏览器，同一平台的任务依次执行。每个平台单独上传视频，会分别占用上行带宽。关闭窗口后应用会留在系统托盘，电脑休眠或从托盘退出会中断后台工作。

## 评论助手

默认模式为**人工审核**。勾选视频、选择模型并点「开启人工审核」，映发会在后台为新增一级评论生成草稿。草稿直接显示在原评论下方，也可以打开「待审核」跨平台集中处理，并可全选本页已填好的草稿。修改后点「保存修改」可留到以后处理，点「跳过」可结束处理；跳过的评论可在「统一评论」筛选「已跳过」，再点「恢复审核」撤销。勾选回复后点击「批量确认发送」，核对每条原评论和最终文字，再点击「确认公开发送」。每次最多 30 条。

![人工审核与批量确认，使用模拟评论](docs/images/comment-review.png)

在「评论助手 → 视频管理」切换抖音、小红书或哔哩哔哩，点击「同步作品」或批量导入链接。映发会尝试将三站已提交的投稿与作品库对应，唯一匹配的作品将自动勾选，标题、简介和话题会写入未编辑过的背景。**勾选不会开启自动回复**。查看「映发投稿」可筛选已关联的作品。

视频按平台发布时间从新到旧排列，每页 5 个。每个视频下方直接显示已入库的评论，每次显示 3 条，可单独翻页。切换视频页时保留勾选。缺少发布时间的作品排在最后，点击「同步作品」可补全平台提供的时间。

![视频排序与分页评论示例，使用演示数据](docs/images/comments-ai.png)

「统一评论」默认每 10 分钟静默同步一次三站已登录账号的作品和评论。可以调整间隔或选择「仅手动同步」。保持映发在系统托盘运行即可，关闭电脑或退出映发将停止定时任务。同步、补录和只读入库不会弹出浏览器窗口，也不会开启回复。账号保留上次连接状态，实际登录过期时再重新登录。

支持筛选、查询昵称或正文、查看回复状态以及按页分析。本机使用 SQLite 按平台、视频 ID 和评论 ID 去重。日常同步以已加载的最新评论为主，B 站可选「补录历史」。网页可见范围、作品权限和排序会影响实际条数。

![统一评论的本地演示数据](docs/images/comment-inbox.png)

「模型服务」支持本机 Ollama，也支持兼容 OpenAI Chat Completions、OpenAI Responses、Claude Messages 和 Gemini generateContent 的 HTTPS 中转服务。仅云端服务需要填写 API Key。云端模型会收到视频背景、回复要求和评论正文，可能产生费用。回复前应检查背景与生成效果。

打开已保存的服务或填好新服务的地址和密钥，映发会自动拉取可用模型。选择模型并保存后，在「视频管理」选择批量使用的服务，或在「编辑背景」中单独指定。中转服务未提供模型列表时，可手动输入模型 ID。查询列表不会发送评论和视频背景。

![模型列表演示，使用模拟中转服务](docs/images/model-selection.png)

| 操作 | 模型调用 | 公开发送 |
|---|---|---|
| 同步三站评论、只读入库 | 无 | 否 |
| 本机预览、本机分析本页 | 本机 Ollama | 否 |
| 编辑背景中的生成预览 | 所选模型处理模拟评论 | 否 |
| 试填不发送 | 最多处理 3 条已有的非本人一级评论 | 否，试填前断网并清空 |
| 开启人工审核 | 按视频背景生成草稿 | 否 |
| 批量确认发送 | 不再调用模型，采用审核后的文字 | 仅在再次确认后发送勾选项 |
| 开启自动发送 | 按视频背景处理开启后的新增一级评论 | 是，单独选择此模式并确认后执行 |

### 映发 MCP 服务

「评论助手 → MCP 服务」提供本机配置。可信客户端通过标准输入输出启动 `publisher.exe --mcp`，无需开放网络端口。支持读取账号、视频、背景、评论、楼中楼、统计、历史回复，请求同步以及在本机预览和分析。没有公开评论、提交投稿或开启自动回复的工具。使用方式与限制见[使用手册](docs/usage.md#映发-mcp-服务)。

## 从源码运行

当前源码版本为 **0.1.4**。以下命令适用于 Windows x64 和 PowerShell 7。

准备 Git、Node.js 24、uv、Python 3.13、Rust MSVC、Visual Studio C++ 构建工具及 Windows SDK。运行桌面端需要 WebView2 和 Chrome 或 Edge。本地浏览器测试使用 Chrome。

```powershell
git clone https://github.com/Sakana-yuyu/VideoPublisher.git
Set-Location VideoPublisher
uv venv --python 3.13
uv pip install -r requirements.txt
npm.cmd ci
.\scripts\pack.ps1 -WorkerOnly
npm.cmd run desktop
```

只运行 `npm.cmd run dev` 可查看 Vue 界面。账号登录、视频处理和后台任务依赖 Tauri 桌面端。

### 测试与打包

```powershell
# 本地回归测试使用合成素材和拦截网络的模拟网页
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd run build

# 构建 Python 后台、桌面程序及 NSIS 安装包
.\scripts\pack.ps1
```

安装包输出到 `src-tauri/target/release/bundle/nsis/`。可选的 [Windows 桌面测试](tests/desktop-smoke.ps1) 还需要将 FFmpeg 加入 PATH。运行前请退出日常使用的映发实例。

### 项目结构

| 路径 | 职责 |
| --- | --- |
| [src/](src/) | Vue 3、TypeScript 界面，发布表单、账号与评论规则管理 |
| [src-tauri/](src-tauri/) | Rust 桌面外壳、系统托盘、单实例与后台通信 |
| [backend/main.py](backend/main.py) | SQLite 存储、账号和发布任务调度 |
| [backend/media.py](backend/media.py) | 视频指纹、截帧和封面适配 |
| [backend/platforms.py](backend/platforms.py) | Playwright 浏览器及八个平台的投稿流程 |
| [backend/comments.py](backend/comments.py) · [comment_ai.py](backend/comment_ai.py) · [comment_pages.py](backend/comment_pages.py) | 视频监控、模型生成、去重、断网试填和网页操作 |
| [comment_center.py](backend/comment_center.py) · [comment_store.py](backend/comment_store.py) · [comment_feed.py](backend/comment_feed.py) | 三站同步、投稿关联、评论归档与查询 |
| [publisher_mcp.py](backend/publisher_mcp.py) | 映发本机 MCP 服务 |
| [comment_review.py](backend/comment_review.py) · [ReviewEditor.vue](src/ReviewEditor.vue) | 人工审核、草稿编辑、确认发送与跳过 |
| [tests/](tests/) | 媒体处理、发布流程、评论助手及桌面回归测试 |

## 使用边界与数据安全

- 仅在平台允许的场景使用自己的账号和有权发布的内容。遇到安全验证、特殊声明或平台权限限制时，请在官方页面处理。
- 本机配置目录为 `%LOCALAPPDATA%\local.videopublisher.desktop\publisher`。不要分享浏览器配置、数据库、登录凭据或含分享参数的完整链接。删除数据库也会清除本机去重记录。
- 本地回归测试覆盖模拟投稿与评论流程。抖音和 B 站在已登录网页上验证过读取、匹配、填入和清空。小红书真实网页验证到读取和匹配，填框使用本地模拟页。真实公开回复与八站实际投稿结果仍需按账号验收。

更多说明见[升级与回退](docs/usage.md#从旧版切换)、[异常处理](docs/usage.md#处理异常)和[实现参考](docs/usage.md#实现参考)。

## 开源协议与致谢

映发采用 [GNU Affero General Public License v3.0](LICENSE)（`AGPL-3.0-only`）。在 [GitHub Releases](https://github.com/Sakana-yuyu/VideoPublisher/releases) 中，每个版本均提供对应标签的源码。第三方组件保留各自的许可声明。

视频投稿流程参考了 [PostFlow](https://github.com/jefftko/PostFlow)，仓库保留了对应的[第三方许可声明](PostFlow-LICENSE)。
