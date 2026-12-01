# bazarr-ai-transcriber

[English](README.md) | [繁體中文](README.zh-Hant.md) | **简体中文** | [Deutsch](README.de.md) | [Français](README.fr.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md)

> 以英文版 [README.md](README.md) 为准，本译文可能更新稍晚。

给没人做字幕的视频配上字幕。

有些剧集和电影始终没有字幕：老电视剧、小众发行，或者字幕网站不覆盖的语言。Bazarr 什么都找不到，
这些项目就永远停在“缺字幕”。本服务在你自己的 GPU 上听音轨（Whisper，M4 Mac 上约 17 倍速），
写出原语言字幕，再把它翻译成你真正看的语言。

- **到处都找不到字幕？** 在本机转写音频，音频不会离开你的机器。
- **想要你自己的语言？** 用你已有的 LLM 账号翻译（Gemini、Claude 或 ChatGPT 的命令行工具，
  或任意 OpenAI 兼容 API），整部剧的人名保持一致。
- **无需操心。** 每晚任务会把过了几天仍然缺的字幕补上，所以人工字幕永远优先，
  出现后会替换掉 AI 字幕。

它以 Whisper 字幕来源和翻译器的身份接入 [Bazarr](https://www.bazarr.media/)，字幕管理仍然由 Bazarr 负责。
*非官方项目，与 Bazarr 项目无关。*

## 工作原理

它本身**不**管理字幕。Bazarr 仍然是唯一的字幕管理器（何时搜索、文件名、历史、升级）；
本服务只实现 Bazarr 本来就会调用的两个 API，外加一个可选的每晚任务，替你去按 Bazarr 自己的按钮：

| Bazarr 设置 | 本服务提供的 API | 作用 |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice：`POST /asr`、`POST /detect-language` | 语音 → 原语言 SRT（Whisper large-v3-turbo），重新切分成易读的字幕句，去除幻觉内容 |
| Subtitles → Translating → **Lingarr** | Lingarr：`POST /api/translate/content` | 用 LLM 分批翻译字幕，附带术语表，按剧集记住人名译法，并检查每一行都没有错位 |
| — | 每晚补字幕 | 对于 N 天后仍缺你的语言的项目：让 Bazarr 翻译现有字幕，或者先获取 Whisper 转写结果 |

Bazarr 会像下载其他字幕来源的结果一样“下载”Whisper 字幕，但分数固定偏低，所以人工字幕总是胜出，
出现后就会替换它。也正因为分数低，Bazarr 不会自己选它；把“缺字幕”变成“有字幕”的是每晚补字幕任务。

## 平台

转写默认使用 [whisper.cpp](https://github.com/ggml-org/whisper.cpp)：一套引擎支持所有 GPU，
具体用哪个后端取决于你的 `whisper-cli` 编译时启用了什么。在 M4 Mac（Metal）上，
46 分钟的一集约需 2.5 分钟（17 倍速）。模型（`large-v3-turbo`，1.6 GB）在首次使用时下载。

| | Whisper | 获取方式 |
|---|---|---|
| macOS（Apple Silicon） | whisper.cpp，Metal | `brew install whisper-cpp` |
| Linux，NVIDIA / AMD / Intel GPU | whisper.cpp，分别用 CUDA / ROCm 或 Vulkan / Vulkan 编译 | 发行版软件包，或自行编译（安装程序支持*开发中*） |
| Linux，NVIDIA，不想编译 | faster-whisper | `pip` extra `[cuda]`（自带 CUDA 库，只需要驱动） |
| 仅 CPU | 两者皆可 | 较慢 |
| Docker（Linux） | faster-whisper（CPU / NVIDIA）或 whisper.cpp（CPU / Vulkan） | 社区示例见 [`examples/docker`](examples/docker) |

NVIDIA/AMD/Intel 的路径按规格编写，尚未在真实硬件上测试，欢迎反馈。

## 安装

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` 支持 macOS 和 Linux，需要时会安装 [uv](https://docs.astral.sh/uv/)，并在后台运行服务：
macOS 上是 launchd agent（登录时启动），Linux 上是 systemd 用户服务（启用 linger，开机即启动，无需有人登录）。
更新或修改选项就是重新运行它；配置文件永远不会被覆盖。

Whisper 引擎选项（安装程序会检测 GPU 并给出建议）：

| `--whisper` | 适用于 | 说明 |
|---|---|---|
| `whisper.cpp` | macOS（Metal），或已经有 `whisper-cli` 的任意机器 | macOS：会提示 `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | 只用 pip，只需要 NVIDIA 驱动 |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD 或 Intel / AMD ROCm | 把 whisper.cpp 编译到 `~/.local/bin`（[`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)） |
| `faster-whisper` | 仅 CPU | 9 个 CPU 核心上约 3 倍速；whisper.cpp 用 CPU 约 1.4 倍速 |
| `skip` | 只用翻译 | |

然后打开 <http://127.0.0.1:6769/>：全新安装时会自动打开**设置向导**。

1. **Bazarr**：URL + API key，当场测试（key 存进权限为 chmod 600 的单独文件，不写进配置）。
2. **Whisper**：检查 `whisper-cli`，下载模型并显示进度，试运行一次，显示实际使用的后端
   （例如“Apple GPU (Metal)”、“NVIDIA GPU (CUDA)”，或者 CPU 警告）。
3. **翻译引擎**：选择 agy / claude / codex / OpenAI 兼容 API，翻译两行测试文本，
   一次性确认登录、模型名称和额度都没问题。
4. **让 Bazarr 指向这里**：算出 Bazarr 应该用的 URL（Docker Desktop / OrbStack 容器里用 `host.docker.internal`，
   Linux 上用 Docker bridge，Bazarr 在另一台机器上时用局域网/VPN 地址；绝不用公网地址），
   用这个 URL 启用 Bazarr 的 Whisper 字幕来源和 Lingarr 翻译器，并设置目标语言和每晚计划。
   如果本服务需要监听 localhost 以外的地址，它可以切换过去、创建 token 并自行重启。

服务默认使用 6769 端口（紧挨 Bazarr 的 6767）。Bazarr 的 Whisper 字幕来源默认填的是旧的 whisper-asr-webservice 使用的 `http://127.0.0.1:9000`；设置向导最后一步会帮你填好正确的地址。

## 更新

服务每 12 小时检查一次本仓库的 **GitHub Releases**（`update.check`；只看打了标签的版本，从不跟随分支最新提交），
并在网页界面上显示新版本及其更新说明。对于用 `install.sh` 安装、且 git 工作区没有本地修改的副本，
横幅上会有**更新**按钮：它会检出该版本标签，重新运行 `./install.sh --yes`（沿用之前的选项），
等服务以新版本重新启动；如果没能启动，就**回退**到之前的版本。进度和日志在数据文件夹中（`update.json`、`update.json.log`）。

手动更新：`git fetch --tags && git checkout <tag> && ./install.sh --yes`。
Docker 或其他方式安装的只会收到通知；请按你安装时的方式更新。

## 网页界面与配置

<http://127.0.0.1:6769/>：正在运行的任务及进度、引擎与额度备用状态、
每晚补字幕队列（立即运行 / 暂停 / 立即处理 / 跳过）、记录，以及**设置**分页。

配置文件（`~/.config/bazarr-ai-transcriber/config.yaml`，参见
[`config.example.yaml`](config.example.yaml)）是唯一依据。设置分页直接原地编辑这个文件，
保留其中的注释，所以手动编辑照样可用；如果保存时基于的是过期的文件内容，会被拒绝，而不是覆盖。
保存的更改无需重启即可生效（`server.*` 除外）。

每项设置也都可以用环境变量设置：`BAT_HOST`、`BAT_PORT`、`BAT_TOKEN`、
`BAT_DATA_DIR`、`BAT_CONFIG`，其他设置用 `BAT__<section>__<key>=<yaml>`
（`BAT__translate__engine=openai`）。环境变量优先于文件，并在界面上显示为锁定。

界面支持 English、繁體中文、简体中文、Deutsch、Français、Español 和 Português
(Brasil)；默认跟随浏览器语言，也可以在页头切换。界面文字放在
[`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n)，每种语言一个 JSON 文件，
以 `en.json` 为源文件。要添加一种语言，把 `en.json` 复制为 `<code>.json`（BCP 47 标签），
翻译其中的值并设置 `_meta.name` / `_meta.locale`；没有翻译的键会回退到英文。
语言名称由浏览器提供（`Intl.DisplayNames`）。

## 安全

- 默认监听 `127.0.0.1`。本服务以你的账号运行 AI 工具，所以不要把它暴露到互联网上。
- 如果绑定到局域网 / Docker bridge 地址，请设置 `server.token`：网页界面会要求输入一次，
  Bazarr 则通过 Lingarr 的“API key”字段发送它。
- Bazarr 的 Whisper 字幕来源无法发送 token，所以 `/asr` 只靠
  `server.allow`（默认是私有地址段）保护。

## 翻译引擎

| 引擎 | 认证 | 模型设置 | 说明 |
|---|---|---|---|
| `agy` | Antigravity CLI 登录 | 对 `agy models` 用 glob 匹配，例如 `gemini-[0-9]*-hydrogen` + `effort: medium` | 会删除它自己创建的对话 |
| `claude` | Claude Code 登录 | `sonnet` / `opus` / `haiku` | `--no-session-persistence`，不启用工具 |
| `codex` | Codex CLI 登录 | 对 `codex debug models` 用 glob 匹配 | `--ephemeral`，只读沙盒 |
| `openai` | API key（文件或环境变量） | `/v1/models` 中的任意 id | OpenAI、DeepSeek、Gemini API、OpenRouter、Ollama、LiteLLM |

- glob 会解析为匹配到的最新版本。请固定一位数字（用 `gemini-[0-9]*-neon`，不要用
  `gemini-*-neon`），以免匹配到无关的模型。
- `quota_fallback` 会在某个引擎额度用完时切换到更便宜的引擎，并有冷却时间。
- 订阅制 CLI 只通过其官方的无头（headless）模式调用。脚本化使用是否符合你的套餐条款，
  由你和服务商之间决定，请自行查看其条款。

字幕按编号分批发送（默认每批 80 句），并附带每个文件生成一次的人名术语表。某一集选定的人名译法会按剧集记住
（数据文件夹中的 `series-glossary.json`，可编辑），并在之后的集数中沿用。每行译文还会复述其原文行的开头几个词，
因此如果模型把句子跨字幕重新排布（每句字幕都晚一行，编号检查发现不了），这一批会重做。
批次越大越快，但也越容易出现这种重新排布。

- `codex` 默认使用 `luna` 档位，免费的 ChatGPT 账号即可使用。
- 逐行对齐检查默认只在 `openai` 引擎开启（`check_alignment: auto`）：会把句子挪行的是本地和小模型，而这项检查会让翻译时间多约 30%。设为 `on` 或 `off` 可以强制开关。
- 本地 OpenAI 兼容服务器：如果小模型照抄原文，或在回答里填充空白，请设置 `json_mode: object`；
  对思考型模型还要设置 `effort: none`。

## 许可证

MIT
