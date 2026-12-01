# bazarr-ai-transcriber

[English](README.md) | **繁體中文** | [简体中文](README.zh-Hans.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md)

> 英文版 [README.md](README.md) 為準，這份翻譯可能稍晚更新。

給沒人做字幕的影片補上字幕。

有些影集和電影永遠等不到字幕：老電視劇、小眾發行、字幕網站不涵蓋的語言。Bazarr 什麼都找不到，
這些項目就一直停在「缺字幕」。這個服務用你自己的 GPU 聽音軌（Whisper，在 M4 Mac 上約 17 倍速），
寫出原語言字幕，再翻譯成你實際看片用的語言。

- **到處都找不到字幕？** 在本機做語音辨識，音訊不會離開你的電腦。
- **想要自己的語言？** 用你已經有的 LLM 帳號翻譯（Gemini、Claude 或 ChatGPT 的命令列工具，
  或任何 OpenAI 相容 API），整部影集的人名保持一致。
- **不用管它。** 每晚排程會在幾天後補上仍然缺的字幕，人工字幕永遠有優先機會，出現時會取代 AI 字幕。

它以 Whisper 字幕來源和翻譯器的身分接上 [Bazarr](https://www.bazarr.media/)；字幕管理還是交給 Bazarr。
*非官方專案，與 Bazarr 專案無關。*

## 運作方式

它本身**不**管理字幕。Bazarr 仍然是唯一的字幕管理者（何時搜尋、檔名、歷史、升級）；
這個服務只回應 Bazarr 本來就會呼叫的兩個 API，另外加上一個選用的每晚排程，替你按 Bazarr 自己的按鈕：

| Bazarr 設定 | 這裡提供的 API | 作用 |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice：`POST /asr`、`POST /detect-language` | 語音 → 原語言 SRT（Whisper large-v3-turbo），重新切成好讀的句子，並去除幻覺 |
| Subtitles → Translating → **Lingarr** | Lingarr：`POST /api/translate/content` | 用 LLM 翻譯字幕：分批處理並附名詞對照表，每部影集記住人名譯法，並檢查每一行都沒有錯位 |
| — | 補字幕排程 | 對超過 N 天仍缺你的語言的項目：請 Bazarr 翻譯現有字幕，或先抓 Whisper 辨識結果 |

Bazarr 「下載」Whisper 字幕的方式和其他字幕來源一樣，只是分數固定偏低，所以人工字幕永遠優先，
出現時會取代它。也因為分數低，Bazarr 自己永遠不會選它；把「缺字幕」變成「有字幕」的是補字幕排程。

## 支援平台

語音辨識預設用 [whisper.cpp](https://github.com/ggml-org/whisper.cpp)：同一套引擎支援所有 GPU，
走的是你的 `whisper-cli` 編譯時用的後端。在 M4 Mac（Metal）上，46 分鐘的一集約 2.5 分鐘
（17 倍速）。模型（`large-v3-turbo`，1.6 GB）第一次使用時下載。

| | Whisper | 取得方式 |
|---|---|---|
| macOS（Apple Silicon） | whisper.cpp，Metal | `brew install whisper-cpp` |
| Linux，NVIDIA / AMD / Intel GPU | whisper.cpp，以 CUDA / ROCm 或 Vulkan / Vulkan 編譯 | 發行版的套件，或自行編譯（安裝程式支援*開發中*） |
| Linux，NVIDIA 不想編譯 | faster-whisper | `pip` extra `[cuda]`（會帶入 CUDA 函式庫，只需要驅動程式） |
| 只有 CPU | 兩者皆可 | 較慢 |
| Docker（Linux） | faster-whisper（CPU / NVIDIA）或 whisper.cpp（CPU / Vulkan） | 社群範例在 [`examples/docker`](examples/docker) |

NVIDIA／AMD／Intel 的路徑是照規格寫的，還沒在實機上測過，歡迎回報。

## 安裝

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` 支援 macOS 和 Linux，需要時會安裝 [uv](https://docs.astral.sh/uv/)，並讓服務在背景執行：
macOS 上是 launchd agent（登入時啟動），Linux 上是 systemd 使用者服務（開啟 linger，開機後不用有人登入就會啟動）。
要更新或改答案就再執行一次；設定檔永遠不會被覆蓋。

Whisper 引擎選項（安裝程式會偵測 GPU 並建議一個）：

| `--whisper` | 適用 | 說明 |
|---|---|---|
| `whisper.cpp` | macOS（Metal），或已經有 `whisper-cli` 的任何機器 | macOS：會提議執行 `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | 只用 pip，只需要 NVIDIA 驅動程式 |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD 或 Intel / AMD ROCm | 把 whisper.cpp 編譯到 `~/.local/bin`（[`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)） |
| `faster-whisper` | 只有 CPU | 9 個 CPU 核心約 3 倍速；whisper.cpp 跑 CPU 約 1.4 倍速 |
| `skip` | 只用翻譯 | |

接著打開 <http://127.0.0.1:6769/>：全新安裝時會自動開啟**設定精靈**。

1. **Bazarr**：URL 和 API key，當場測試（key 存進權限 chmod 600 的檔案，不寫進設定檔）。
2. **Whisper**：檢查 `whisper-cli`、下載模型並顯示進度、試跑一次，並顯示實際使用的後端
   （例如「Apple GPU (Metal)」、「NVIDIA GPU (CUDA)」，或是 CPU 警告）。
3. **翻譯引擎**：選 agy / claude / codex / OpenAI 相容 API，試翻兩行，一次確認登入、模型名稱和額度都沒問題。
4. **讓 Bazarr 連到這裡**：算出 Bazarr 該用的 URL（Docker Desktop / OrbStack 容器用 `host.docker.internal`，
   Linux 用 Docker bridge，Bazarr 在另一台機器時用區網／VPN 位址；絕不用公網位址），用這個 URL 啟用 Bazarr 的
   Whisper 字幕來源和 Lingarr 翻譯器，並設定目標語言和每晚排程。如果這個服務需要監聽 localhost 以外的位址，
   它可以幫你切換、建立 token 並自行重啟。

服務預設用 6769 port（緊鄰 Bazarr 的 6767）。Bazarr 的 Whisper 字幕來源預設填的是舊的 whisper-asr-webservice 用的 `http://127.0.0.1:9000`；設定精靈最後一步會幫你填好正確的位址。

## 更新

服務每 12 小時檢查這個 repository 的 **GitHub Releases**（`update.check`；只看有標籤的版本，不看分支最新的 commit），
有新版本時在網頁介面顯示，並附上版本說明。用 `install.sh` 安裝、且 git 工作目錄沒有本機修改的話，橫幅上會有**更新**按鈕：
它會 checkout 該版本的標籤、重新執行 `./install.sh --yes`（沿用之前的答案），等服務以新版本重新起來；起不來就
**退回**原本的版本。進度和 log 在資料夾裡（`update.json`、`update.json.log`）。

手動更新：`git fetch --tags && git checkout <tag> && ./install.sh --yes`。
Docker 或其他方式安裝的只會收到通知，請用當初安裝的方式更新。

## 網頁介面與設定

<http://127.0.0.1:6769/>：執行中的工作與進度、翻譯引擎與備援狀態、每晚的排程佇列
（立即執行／暫停／立即處理／略過）、紀錄，以及**設定**分頁。

設定檔（`~/.config/bazarr-ai-transcriber/config.yaml`，參考
[`config.example.yaml`](config.example.yaml)）是唯一的依據。設定分頁直接修改同一個檔案，並保留裡面的註解，
所以手動編輯照樣可以；如果儲存時根據的是過時的檔案內容，會被拒絕，不會覆蓋。
儲存後的變更不用重啟就會生效（`server.*` 除外）。

每個設定也都可以用環境變數設定：`BAT_HOST`、`BAT_PORT`、`BAT_TOKEN`、
`BAT_DATA_DIR`、`BAT_CONFIG`，其他設定用 `BAT__<section>__<key>=<yaml>`
（`BAT__translate__engine=openai`）。環境變數優先於設定檔，在介面上會顯示為鎖定。

介面支援 English、繁體中文、简体中文、Deutsch、Français、Español 和 Português
(Brasil)；預設跟隨瀏覽器語言，也可以在頁首切換。介面文字放在
[`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n)，每個語言一個 JSON 檔，以 `en.json` 為原文。
要新增語言：把 `en.json` 複製成 `<code>.json`（BCP 47 標籤），翻譯其中的值，並設定 `_meta.name` / `_meta.locale`；
沒翻到的鍵會退回英文。語言名稱由瀏覽器提供（`Intl.DisplayNames`）。

## 安全

- 預設監聽 `127.0.0.1`。這個服務會以你的帳號執行 AI 工具，不要把它公開到網際網路上。
- 如果綁到區網／Docker bridge 位址，請設定 `server.token`：網頁介面會要求輸入一次，
  Bazarr 則從 Lingarr 的「API key」欄位送出。
- Bazarr 的 Whisper 字幕來源無法傳送 token，所以 `/asr` 只靠
  `server.allow`（預設為私有網段）保護。

## 翻譯引擎

| 引擎 | 驗證 | 模型設定 | 說明 |
|---|---|---|---|
| `agy` | Antigravity CLI 登入 | 對 `agy models` 做 glob，例如 `gemini-[0-9]*-hydrogen` + `effort: medium` | 會刪除自己建立的對話 |
| `claude` | Claude Code 登入 | `sonnet` / `opus` / `haiku` | `--no-session-persistence`，不使用工具 |
| `codex` | Codex CLI 登入 | 對 `codex debug models` 做 glob | `--ephemeral`，唯讀沙箱 |
| `openai` | API key（檔案或環境變數） | `/v1/models` 裡的任何 id | OpenAI、DeepSeek、Gemini API、OpenRouter、Ollama、LiteLLM |

- glob 會對應到符合的最新版本。請把數字固定下來（用 `gemini-[0-9]*-neon`，不要用
  `gemini-*-neon`），才不會比對到不相干的模型。
- `quota_fallback` 會在某個引擎額度用完時改用較便宜的引擎，並設有冷卻時間。
- 訂閱制 CLI 只透過官方的 headless 模式呼叫。用腳本呼叫是否符合你的方案，是你和服務商之間的事，請自行確認條款。

字幕分成編號的批次送出（預設每批 80 句），並附上每個檔案建立一次的人名對照表。某一集決定的人名譯法會記在整部影集
（資料夾裡的 `series-glossary.json`，可編輯），之後的集數沿用。每一行譯文也會附上原文開頭幾個字，
所以如果模型把句子跨行重新排版（每句字幕都晚一行出現，光檢查編號抓不到），那一批會重做。
批次越大越快，但越容易發生這種重新排版。

- `codex` 預設用 `luna` 等級，免費的 ChatGPT 帳號就能用。
- 逐行對齊檢查預設只在 `openai` 引擎開啟（`check_alignment: auto`）：會把句子挪行的是本機和小模型，而這項檢查會讓翻譯時間多約 30%。設成 `on` 或 `off` 可以強制開關。
- 本機的 OpenAI 相容伺服器：如果小模型會照抄原文，或在回答裡塞空白，請設定 `json_mode: object`；
  思考型模型另外設定 `effort: none`。

## 授權

MIT
