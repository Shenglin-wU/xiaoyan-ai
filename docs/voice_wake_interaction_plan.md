# 語音互動(賈維斯式)— 分階段實作計畫 + 評估

> **狀態:規劃 + 評估(2026-06-25 更新)。今天先規劃，不硬接。**
> 用「成熟開源、不手搓」心法:底層 STT/TTS/KWS 借成熟開源庫，包成小言自己的合格工具
> (麥克風授權閘 + 只聽主人 + 本機處理),不搬別人架構。打字介面目前**完全可用**,
> 語音是錦上添花;**核心可靠度永遠優先於語音**。真要動工前依
> `skill_architecture_plan.md`「加新 SKILL 鐵則」「參考開源、內化成工具」單獨立案。
> 工程量誠實標記:**🟢 接個庫就好 / 🟡 數天 / 🔴 數週工程**。

---

## 〇、現有骨架盤點(估工的基準 — 已在 repo,不用重做)

接語音**不是從零開始**。接口都預留好了,缺的是「填真實本機引擎」那一塊:

| 既有檔 | 已具備 | 缺什麼 |
|---|---|---|
| `app/voice/stt/base.py` | `STTProvider` ABC(`enabled` 旗標、`transcribe()`、`available()`) | — |
| `app/voice/stt/cloud_provider.py` | `CloudSTT`(OpenAI Whisper API,`enabled=True`,有 key 就能用) | 需雲端 key(非本機) |
| `app/voice/stt/local_provider.py` | `LocalSTT` **空殼**(`enabled=False`、`transcribe()` raise) | **← 階段1 就是填這個** |
| `app/interfaces/input/voice_input.py` | `transcribe_audio()` 已會「挑可用 provider→轉錄→回文字」 | — |
| `app/api/voice.py` | `/voice/transcribe`(收音檔)、`/voice/mic-auth`、`/voice/standby`、`/voice/transcribe` 端點都在 | — |
| `app/voice/tts_provider_registry.py` | TTS 註冊表(優先序 + `select()` + `status()`) | 加新 provider 即可 |
| `app/voice/providers/windows_sapi.py` | **可用的離線 SAPI** TTS(小言已能出聲) | 音質普通 |
| `app/voice/providers/{cosyvoice,gpt_sovits}.py` | 既有 TTS 骨架(較重) | 未接後端 |
| `app/voice/wakeword/{base,disabled,transcript_detector}.py` | wakeword ABC + 瀏覽器 Web Speech 轉錄觸發 | **本機常駐 KWS 引擎未接** |
| `app/voice/session.py` | 待命狀態機(always_ready/listening/recording/speaking)、連續對話視窗 | — |

> **重點:server-STT 的整條管線(端點→挑 provider→轉錄→回文字)已經通了。**
> 階段1 主要就是把 `LocalSTT.transcribe()` 接上 faster-whisper、把 `enabled` 打開,
> 加上麥克風授權閘與前端錄音按鈕。這讓階段1 比想像中小。

---

## 階段 1:STT(你「用講的」代替打字)🟡 數天(非數週)

**目標**:按一下麥克風 → 說話 → 轉成文字 → 走現有 Agent Core(跟打字同一條)。
**先不做常駐聽**(那是階段3);階段1 是**按鈕觸發**,單純又安全。

### 選庫(2026)

| 方案 | 授權 | 本機 | 中文 | 評估 |
|---|---|---|---|---|
| **faster-whisper** | MIT | ✅ CPU ~2x / NVIDIA ~4x | ✅ 很好 | **首選**:生產級、CTranslate2 量化、API 乾淨、純 Python 好接 |
| **whisper.cpp** | MIT | ✅ 純 C/C++、任何硬體/Apple Silicon | ✅ 很好 | **次選/低階機**:無 Python 相依、跨硬體最強(但要包 binding) |
| Qwen3-ASR | 看模型授權(需逐版確認) | ✅ 本機可跑 | ✅ **中文最強** | **中國開發**,你要再決定避不避;先不列預設,當「中文準度不夠時的升級選項」 |
| Voxtral | Apache-2.0 | ⚠️ **吃顯卡** | ✅ | 授權好但 GPU 需求高,不符「CPU 也要能跑」,**暫不選** |

**決策建議**:預設 **faster-whisper**(MIT、CPU 可跑、中文好、最好接);低階機備案 whisper.cpp;
中文準度真的不夠再評估 Qwen3-ASR(授權/來源你定)。

### 工程量評估(誠實)

- 🟢 **填 `LocalSTT`**:實作 `available()` + `transcribe(audio)`(呼叫 faster-whisper),把
  `enabled=False`→`True`。管線其餘(`voice_input.transcribe_audio` / `/voice/transcribe`)**不用動**。
- 🟡 **相依管理**:faster-whisper + CTranslate2 + 模型權重(~數百 MB,首次下載)。依
  `CANONICAL_MODULES` 規則「主 `.venv` 不放重依賴」→ 放 `runtime/voice_engines/…` 獨立 venv,
  或評估 faster-whisper 是否夠輕可進主環境(CTranslate2 是 C++ wheel,需驗證)。**這是主要工**。
- 🟡 **麥克風授權閘**:`/voice/mic-auth` 端點已在;要把「未授權→誠實拒絕、不錄音」串起來,
  並確保**只在按鈕按下時錄音**(非常駐)。
- 🟡 **前端錄音按鈕**:瀏覽器 `MediaRecorder` 錄一段 → POST `/voice/transcribe` → 拿到文字
  填入輸入框或直接送 Agent。(註:目前前端有 Web Speech 即時轉錄走 `/voice/interrupt`;
  server-STT 走 faster-whisper 更穩、可離線,兩者可並存。)
- **串流**:階段1 **先不做串流**(錄完一段再轉錄,最簡單可靠)。串流(邊說邊出字)留階段1.5,
  需 VAD 分段 + chunk 串接(`app/voice/speech_chunker.py` 已起草),屬加分非必需。

**風險**:低。最大不確定是「相依/模型在這台 Windows 的安裝與啟動時間」,要真機驗;
模型載入慢→首次延遲,可預載。**整體:接個庫 + 串管線 + 前端按鈕,數天等級。**

---

## 階段 2:TTS(小言「出聲回應」)🟡 數天(MeloTTS)/ 🔴 偏數週(ChatTTS 調感覺)

**目標**:把 `speakable_text` 唸出來,音質與「賈維斯感」比現有 SAPI 好。
**現狀**:SAPI 已能離線出聲(墊底永遠在),所以這階段是**升級音質**,不是從零。

### 選庫(2026)

| 方案 | 授權 | 本機 | 中英 | 評估 |
|---|---|---|---|---|
| **MeloTTS** | MIT | ✅ **CPU 可跑** | ✅ 中英好 | **首選**:授權乾淨、CPU 即時、好接、比 CosyVoice 輕 |
| **ChatTTS** | 看版本授權(需確認商用條款) | ⚠️ 偏 GPU、CPU 慢 | ✅ | **最貼近賈維斯對話感**,但較重 + 授權要逐版確認;當「要那個味道」的升級 |
| CosyVoice(既有骨架) | Apache-2.0 | ⚠️ 較重 | ✅ | repo 已有骨架;比 MeloTTS 重,優先序可降 |
| GPT-SoVITS(既有骨架) | MIT | ⚠️ 需訓練/較重 | ✅ | 要克隆特定音色才值得;一般對話過重 |

**決策建議**:預設 **MeloTTS**(MIT、CPU、好接)作階段2 主力;要更強對話感再上 ChatTTS。
既有 CosyVoice/GPT-SoVITS 骨架保留為可選,不擋路。

### 工程量評估(誠實)

- 🟢 **加 provider**:照 `tts_provider_registry` 既有介面(`available()/synthesize()/diagnose()/priority`)
  寫 `MeloTTS` provider,塞進優先序(MeloTTS → …既有… → SAPI 墊底)。註冊表機制不用改。
- 🟡 **相依 + venv**:MeloTTS 的相依放 `runtime/voice_engines/` 獨立環境(主 `.venv` 不放重依賴);
  模型權重下載。MeloTTS CPU 即時,風險比 ChatTTS 低。
- 🟡 **前端播放 + barge-in**:把合成 wav 在前端播放;「說『停』打斷 TTS」的 barge-in 走既有
  interrupt channel(`session.py` 已起草),要串起來測。
- 🔴 **ChatTTS(若選)**:相依重、可能要 GPU、授權逐版確認、調出穩定不破音的對話感**較耗時**。

**風險**:MeloTTS 低-中(主要在相依與即時性,CPU 應可);ChatTTS 中-高(重、授權、調音質)。
**整體:MeloTTS 數天;ChatTTS 偏數週(主要花在音質/穩定/授權)。SAPI 墊底確保永遠能出聲。**

---

## 階段 3:喚醒詞(喊「小言」才醒)🔴 數週工程(最難,最後做)

**目標**:常駐背景聽,聽到「小言」才開始錄音/辨識(像「Hey Siri」)。

### 選庫(2026)

| 方案 | 授權 | 本機 | 自訂中文「小言」 | 評估(誠實) |
|---|---|---|---|---|
| **sherpa-onnx KWS** | Apache-2.0 | ✅ onnxruntime | ✅ open-vocabulary,可給中文關鍵詞 | **免費可商用最佳路**:要提供關鍵詞 token 序列 + **調誤觸發/漏聽門檻**,非零工 |
| openWakeWord | 程式 Apache-2.0;**預訓模型 CC BY-NC-SA 禁商用** | ✅ | ⚠️ 官方僅英文,中文要自備 TTS 自訓 | 中文要自己訓,工程量大;預訓模型禁商用 |
| Picovoice Porcupine | SDK Apache-2.0;**模型商用付費** | ✅ | ✅ Console 幾秒產中文喚醒詞,品質好 | 最省事但**付費**(企業級,參考 $6k 級) |

### 為什麼是數週(難點)

1. **常駐聽麥克風的隱私/資源/信任架構**:24h 待命 ≠ 24h 錄音(規則明訂)。常駐進程 CPU/記憶體、
   只在本機處理不外傳、何時真正開始錄音的邊界 → 這是**架構 + 信任**問題,不是接個庫。
2. **中文「小言」誤觸發/漏聽調校**:自訂中文喚醒詞的門檻調校是專門難題,要當**硬性驗收項**。
3. **聲學前處理**:VAD、降噪、回音消除,吵雜環境也要準。
4. **互動細節**:喚醒後接哪條 SKILL、與打字/連續對話不打架(`session.py` 已起草部分)。

**決策建議**:先試 **sherpa-onnx KWS**(免費可商用);把誤觸發調校列硬性驗收;真要省事再評估付費 Porcupine。
**整體:數週工程,放最後,主線 + 階段1/2 穩定後才碰。**

---

## 跨階段共通(每階段都要遵守)

- **底層借力、核心自持**:STT/TTS/KWS 庫只做最底層(音檔↔文字、聽到詞→觸發);
  **麥克風授權 / 只聽主人 / 本機處理 / 觸發後走哪條 SKILL** 全是小言自己的碼。
- **接口已預留,Agent Core 不變**:語音只是另一個輸入/輸出模態(`interfaces/input|output`)。
- **合格工具 + 鐵則**:新能力仍要 schema/handler/capability/**麥克風授權閘**/讀後驗證 + 特性測試;
  能離線測的先離線測(用預錄音檔當 fixture 測 STT、用固定文字測 TTS 合成)。
- **重依賴隔離**:faster-whisper / MeloTTS / ChatTTS / sherpa 的重相依放 `runtime/voice_engines/`
  獨立 venv,**主 `.venv` 不放重依賴**(`CANONICAL_MODULES` 硬規則);SAPI 墊底永遠在。
- **誠實**:未接的後端一律 `enabled=False` + 誠實拒絕,絕不假裝聽到/唸出。

## 誠實總評(一眼看難度)

| 階段 | 能力 | 主庫 | 授權 | 本機 | 工程量 |
|---|---|---|---|---|---|
| 1 | STT「用講的」 | faster-whisper | MIT | ✅ CPU | 🟡 數天(管線已通,主要在相依+前端按鈕) |
| 2 | TTS「出聲」 | MeloTTS | MIT | ✅ CPU | 🟡 數天(SAPI 已墊底,加 provider) / ChatTTS 🔴 偏數週 |
| 3 | 喚醒詞「喊小言」 | sherpa-onnx KWS | Apache-2.0 | ✅ | 🔴 數週(常駐聽的隱私/資源/誤觸發架構) |

## 排程建議

- **先做階段1(STT)**:CP 值最高、管線已通、風險低、立刻能「用講的」。
- **再做階段2(TTS)**:MeloTTS 升級音質;ChatTTS 視「要不要那個賈維斯味」再上。
- **最後階段3(喚醒詞)**:最難,放主線 + 1/2 穩定之後當獨立專案。
- **今天:只規劃,不硬接。** 你看過挑先做哪階段,我再依鐵則離線先建、單獨立案。

---

### 來源(本次調查)

- [SYSTRAN/faster-whisper (GitHub)](https://github.com/SYSTRAN/faster-whisper) — MIT、本機、CTranslate2
- [ggml-org/whisper.cpp (GitHub)](https://github.com/ggml-org/whisper.cpp) — MIT、純 C/C++、跨硬體
- [Qwen3-ASR](https://github.com/QwenLM) / [Voxtral (Mistral)](https://mistral.ai) — 中文最強(中國開發)/ Apache-2.0 但吃顯卡
- [myshell-ai/MeloTTS (GitHub)](https://github.com/myshell-ai/MeloTTS) — MIT、CPU 即時、中英
- [2noise/ChatTTS (GitHub)](https://github.com/2noise/ChatTTS) — 對話式 TTS(授權逐版確認)
- [k2-fsa/sherpa-onnx (GitHub)](https://github.com/k2-fsa/sherpa-onnx) + [KWS 文件](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) — Apache-2.0、離線 STT+KWS+TTS+VAD、中文
- [dscripka/openWakeWord](https://github.com/dscripka/openWakeWord) — 程式 Apache-2.0、預訓模型 CC BY-NC-SA、官方僅英文
- [Picovoice Porcupine](https://github.com/Picovoice/porcupine) — SDK Apache-2.0、模型商用付費
