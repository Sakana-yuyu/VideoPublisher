<p align="center">
  <img src="src-tauri/icons/icon.png" width="76" alt="映发图标">
</p>

<h1 align="center">映发 · VideoPublisher</h1>

<p align="center">选一次视频，写一份文案，设置一张封面，在 Windows 上管理八个平台的发布任务。</p>

<p align="center">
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
3. 选择发布平台，查看封面预览，核对版权、受众和可见性等平台专属设置。
4. 点击「一键发布」或设置本机定时任务，在「发布记录」中查看各站进度。

> [!IMPORTANT]
> 「查看预览」只在本地生成图片。**「仅检查」会把素材上传到平台**，可能留下草稿。「一键发布」会直接提交。若提交结果显示「待核实」，请先在对应平台确认，避免重复投稿。

### 平台适配

下表列出当前版本的默认封面尺寸及应用内的投稿设置。平台可能对成片和封面再次处理。

| 平台 | 默认封面 | 投稿时注意 | 评论助手 |
| --- | --- | --- | :---: |
| 抖音 | 1080 × 1440 | 没有独立标题框时，标题放在正文首行 | 支持 |
| 小红书 | 1080 × 1440 | 标题最多 20 字 | 支持 |
| 哔哩哔哩 Bilibili | 1600 × 1000 | 至少一个标签，转载需填写来源 | 支持 |
| 微信视频号 | 1080 × 1440 | 可单独设置 6 至 16 字短标题 | — |
| 快手 | 1080 × 1440 | 核对描述、封面及确认发布弹窗 | — |
| 百家号 | 1280 × 720 | 标题最多 30 字，标题和简介分别填写 | — |
| TikTok | 1080 × 1920 | 需要网页版提供外部封面上传入口 | — |
| YouTube | 1280 × 720 | 每次确认儿童受众和视频可见性 | — |

本机最多并行运行三个后台浏览器，同一平台的任务依次执行。每个平台单独上传视频，会分别占用上行带宽。关闭窗口后应用会留在系统托盘，电脑休眠或从托盘退出会中断后台工作。

## 评论助手

为自己的单条视频设置关键词和回复。每个视频最多 12 组规则，每组最多 20 个关键词。同一条评论命中多组时，只使用排在最前的一组。

![评论助手示例，关键词「参数」匹配到拍摄设置的回复](docs/images/comments.png)

| 操作 | 使用的评论 | 是否公开回复 |
| --- | --- | --- |
| 试一试匹配 | 手动输入的模拟评论 | 否，完全在本地预览 |
| 试填不发送 | 作品页已有的一级评论 | 否，匹配后断网试填、回读并清空 |
| 开启 | 开启后新增的一级评论 | 是，确认规则后在后台运行 |

规则保存后默认关闭。正式运行时，映发会跳过本人评论和已识别到作者回复的评论。发送前按平台、作品和评论编号写入本机去重记录。若回执不明确，任务会暂停，程序不会自动重发。

每轮最多回复 3 条，结束约 90 秒后再次检查。网页排序、折叠和分页可能导致漏回。切换账号、暂停后重新开启、删除规则等行为详见[评论助手说明](docs/usage.md#评论助手)。

## 从源码运行

当前版本为 **0.3.1**。仓库提供源码。以下命令适用于 Windows x64 和 PowerShell 7。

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
| [backend/comments.py](backend/comments.py) · [comment_pages.py](backend/comment_pages.py) | 评论规则、去重、断网试填和网页操作 |
| [tests/](tests/) | 媒体处理、发布流程、评论助手及桌面回归测试 |

## 使用边界与数据安全

- 仅在平台允许的场景使用自己的账号和有权发布的内容。遇到安全验证、特殊声明或平台权限限制时，请在官方页面处理。
- 本机配置目录为 `%LOCALAPPDATA%\local.videopublisher.desktop\publisher`。不要分享浏览器配置、数据库、登录凭据或含分享参数的完整链接。删除数据库也会清除本机去重记录。
- 本地回归测试覆盖模拟投稿与评论流程。抖音和 B 站在已登录网页上验证过读取、匹配、填入和清空。小红书真实网页验证到读取和匹配，填框使用本地模拟页。真实公开回复与八站实际投稿结果仍需按账号验收。

更多说明见[升级与回退](docs/usage.md#从旧版切换)、[异常处理](docs/usage.md#处理异常)和[实现参考](docs/usage.md#实现参考)。

## 致谢

视频投稿流程参考了 [PostFlow](https://github.com/jefftko/PostFlow)，仓库保留了对应的[第三方许可声明](PostFlow-LICENSE)。
