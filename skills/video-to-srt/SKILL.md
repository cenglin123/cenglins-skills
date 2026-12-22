---
name: video-to-srt
description: >-
  还原 B 站/YouTube 等平台分享短链并下载视频，中文默认使用 Qwen3-ASR 转写并对齐 SRT 字幕
  （Whisper 备用），支持 Nemotron 3 说话人标注、显式选用 Spark 远程转写、批量处理、
  GPU/CPU 自动选择、环境自动发现、多模型交叉验证、本地多模型
  集成校对、Agent 校对、高可信双语字幕，并按需导出纯文本。遇到视频转字幕、语音
  转录、B 站或 URL 视频下载、b23.tv/BV 链接还原、批量转写、字幕校对或修正、
  多模型交叉验证、双语字幕、SRT 转 TXT 等任务时使用；支持 Windows、macOS 和
  Linux，按实际硬件选择 CPU 或 CUDA，不强制依赖 Ollama。
compatibility: Python 3.10+；ffmpeg/ffprobe；推荐 uv 与 Python 3.11；Qwen 和说话人分段各使用独立环境；下载器等依赖见 requirements.txt；可选 ollama（本地多模型校对）、Node.js（YouTube 下载）、FunASR（交叉验证）。
---

# 视频转字幕工作流

按需执行「还原链接 → 下载 → 转写 → 校对/交叉验证 → 结构校验 → 双语/导出」。已有本地媒体时从转写开始，已有 SRT 时从校对开始。

## 准备环境

将本技能目录记为 `<SKILL_DIR>`。使用 Python 3.10+，在 PATH 中准备 ffmpeg 与 ffprobe。Windows 先设置 `$env:PYTHONUTF8 = '1'`。默认使用本机，不上传音频。用户明确要求通过指定的 Spark 服务转写时，直接按下面的远程步骤操作，跳过本机模型准备。不要因为已配置地址、本机缺少显卡或转写失败而自行改用远程服务。

### 本机转写环境

- 中文长视频和中文为主的中英混说使用 `-l zh`。默认 `--engine auto` 在 NVIDIA CUDA 上优先运行 Qwen3-ASR-1.7B 和 Qwen3-ForcedAligner-0.6B。ffmpeg 流式解码为 16 kHz 单声道，通常在 36–45 秒内按低能量点切块，按显存分批，再依字词对齐结果、停顿和标点断句。需要标明谁在说话时加 `--diarize`，由单独的说话人模型给字词分配匿名编号。
- 首次运行优先用 uv 创建 Python 3.11 独立环境。没有 uv 时尝试当前 Python 的 venv 与 pip。环境、缓存和模型默认外置于 `~/.video-to-srt/`。Qwen 两份模型权重合计约 6.5 GB，另需 PyTorch 等依赖。首次下载需联网，预装后可设 `HF_HUB_OFFLINE=1` 跳过依赖安装及模型下载，也识别 true、on 和 yes。仅自动修复技能管理的环境，不修改用户提供的解释器。受管解释器无法启动或需用 pip 重建 Qwen 或说话人环境时，在同级 .broken-* 目录保留原环境。
- 已知非中文语言、显式 CPU 或指定 Whisper 参数时走 faster-whisper。未知语言保留 `-l auto`，由首批有效结果判断是否有中文，未发现中文时交给 Whisper 自动识别。片头可能与正片语言不同，已知语言时显式指定。
- 自动模式下，Qwen 缺依赖、加载或推理失败、对齐失败或无有效字幕时整片回退 Whisper Turbo。Whisper 优先复用可用环境，探测 CUDA 并在有 tiny 缓存时试算，GPU 转写失败重试 CPU int8。核对最后的 `SRT 已保存 [qwen]` 或 `[whisper]`，告知用户实际引擎及回退原因。
- 下载脚本优先使用当前解释器中的 yt-dlp，缺失时自动准备外置下载环境。不要在技能目录或全局 Python 中写入依赖。可选增强为 FunASR、Ollama 及 YouTube 所用的 Node.js。

| 变量 | 作用 |
|---|---|
| `VIDEO_TO_SRT_QWEN_PYTHON` | 指定可导入 qwen_asr 的 Python 可执行文件，按原样使用 |
| `VIDEO_TO_SRT_DIAR_PYTHON` | 指定含 PyTorch 和支持 Nemotron 3 的 Transformers 的 Python 可执行文件，按原样使用 |
| `VIDEO_TO_SRT_VENV` | 指定已有的 Whisper 虚拟环境目录 |
| `VIDEO_TO_SRT_SKIP_DISCOVERY` | 设为 `1` 跳过 Whisper 环境扫描，先尝试当前解释器 |
| `VIDEO_TO_SRT_MODEL_DIR` | 转写与说话人分段的模型根目录，优先级低于 `--model-dir`。Qwen 使用 `Qwen3-ASR-1.7B` 和 `Qwen3-ForcedAligner-0.6B` 两个子目录。分段使用 `Nemotron-3-Diarization` 子目录。未指定时 Whisper 优先复用发现的环境旁的 models 目录 |

## 下载媒体

```powershell
python "<SKILL_DIR>\scripts\download.py" <url1> <url2>
```

默认输出到当前工作目录的 `Videos/<上传者>/`。`b23.tv`、`youtu.be` 等分享短链会自动还原为网页端 URL 再下载（`--no-resolve` 关闭）。如果当前目录存在 `cookies.txt`，脚本会把它传给 yt-dlp；也可用 `--cookies` 指定。Cookie 是私密凭据：不要读取、打印、提交或打包其内容。

常用参数：

- `--input-file <path>`：从 UTF-8 文本逐行读取 URL。
- `--output-dir <path>`：指定输出目录。
- `--cookies <path>`：指定 Cookie 文件（B 站会员清晰度/充电视频需要登录态）。
- `--quality worst`：最低画质，只为转录省流量。
- `--audio-only`：只保留音频。B 站仅需转写时优先选此项，直接选取可用的 m4a 音轨。
- `--with-danmaku`：同时下载弹幕。

平台说明（脚本已内置，无需手写）：

- **B 站**：`-f "bv*+ba/b"` 合流 mp4；免费清晰度一般到 720P，转录够用即可。
- **YouTube**：自动加 `--js-runtimes node --extractor-args "youtube:player_client=android"`（默认 web/ios/tv 客户端常返回 403 或缺格式），`-f 18`（360p 合流）。需要本机装有 Node.js。

## 本机生成字幕

单文件：

```powershell
python "<SKILL_DIR>\scripts\transcribe.py" <media-file> -l zh
```

批量处理目录：

```powershell
python "<SKILL_DIR>\scripts\batch_transcribe.py" <media-directory> -l zh
```

需要严格对照时显式指定引擎，分别保存输出。单文件和批量共用引擎参数。

```powershell
python "<SKILL_DIR>\scripts\transcribe.py" <media-file> -l zh --engine qwen -o qwen.srt
python "<SKILL_DIR>\scripts\transcribe.py" <media-file> -l zh --engine whisper -m turbo -o whisper.srt
```

- `--engine qwen` 只接受 zh / auto，失败返回非零，不允许悄悄换模型。显存紧张可加 `--qwen-batch-size 1`，也可显式选 `--engine qwen --device cpu`（较慢）。
- `-m/--model`、`--compute-type`、`--beam-size`、`--no-vad` 是 Whisper 专用参数，任一传入会使自动模式选择 Whisper。中文默认调用省略这些选项。
- 批量递归处理视频和音频（含 m4a），跳过已有 SRT。同目录同名不同扩展名会保留原扩展名，例如 `talk.mp4.srt` 和 `talk.m4a.srt`。仅在用户要求重跑时使用 `--force`。校验完成后发布完整 SRT，失败保留原文件。

## 使用 Spark 远程转写

确认本次媒体获准发往指定服务。下载和链接还原仍在本机完成。远程转写客户端只需 Python 标准库和 ffmpeg，无需在本机安装 CUDA、PyTorch 或模型。仅支持中文 Qwen、字词对齐、批大小 1。需要区分说话人时加 `--diarize`。

1. 由用户或维护方预先配置 `VIDEO_TO_SRT_SPARK_URL`。只用已核验的 HTTPS 服务根地址或已建立 SSH 隧道的本地回环 HTTP。使用环境变量 `VIDEO_TO_SRT_SPARK_TOKEN` 或仅当前用户可读的 `~/.video-to-srt/spark.token`，前者优先。Windows 检查文件所有者与读取权限，POSIX 使用 0600。无法收紧权限时使用环境变量。不要在对话、命令行、日志或技能目录中粘贴令牌。
2. 先检查服务，再按需执行一条转写命令。检查不提交媒体。命令会再检查接口版本、接单状态、功能和限制，仅上传第一路音频转出的 16 kHz 单声道 PCM WAV，不发送视频、原文件名、路径、链接或 Cookie。

```powershell
python "<SKILL_DIR>\scripts\spark_client.py" check
python "<SKILL_DIR>\scripts\transcribe.py" "访谈.mp4" --backend spark -l zh --diarize
python "<SKILL_DIR>\scripts\batch_transcribe.py" "Videos" --backend spark -l zh
```

3. 保存请求键和作业号。批量按文件串行，出错即停。每个文件默认等待 1800 秒，可设 `--spark-timeout`。超时或断网时作业可能继续运行。已知作业号时用原媒体和相同说话人选项续取，只在本机核对音频，不再上传。

```powershell
python "<SKILL_DIR>\scripts\spark_client.py" status <job_id>
python "<SKILL_DIR>\scripts\transcribe.py" "访谈.mp4" --backend spark -l zh --diarize --resume-job <job_id>
```

4. 提交回执丢失时用原媒体与参数沿用同一键。单文件可指定 `--request-id <key>`，仅在明确要求重新推理时换键。`--force` 只允许覆盖本机字幕。仅在用户要求取消时运行 `spark_client.py cancel <job_id>`，再用 `status` 确认终态。
5. 新提交和续取都要核对作业、音频、引擎、说话人模式、作业清理和输入删除。常驻服务的完成状态必须含布尔值 `verified: true`，否则不下载。旧版 v1 缺少该字段时会提示并继续核验，提供该字段时同样只接受布尔真。常驻服务完成单个作业后，模型可能仍占用显存。
6. 结果摘要和字幕结构都通过核验才发布。成功日志为 `SRT 已保存 [spark/qwen]`。遇到停单、限额、版本不符、超限或结果异常时说明原因，保留已有文件。`--force` 不能跳过验证。不自动改用其他引擎或服务，不操作节点和生产服务。

## 区分说话人

用户要区分发言人、给采访或圆桌标注说话人、输出分角色对话稿时，在单文件或批量命令上加 `--diarize`。普通字幕省略此选项。已有纯文本字幕不足以分辨声音，需从原音频或视频转写。使用独立文件保留普通字幕。

```powershell
python "<SKILL_DIR>\scripts\transcribe.py" "访谈.m4a" -l zh --diarize
python "<SKILL_DIR>\scripts\batch_transcribe.py" "Videos" -l zh --diarize
```

- 默认生成 `访谈.speakers.srt`，单文件可用 `-o` 另行指定。批量遇到同名不同格式时保留扩展名。导出 TXT 时保留发言前缀。
- 本机首次启用时在 `~/.video-to-srt/diar-venv` 自动准备独立环境，下载 [NVIDIA Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) 权重约 397 MB，另需 PyTorch 等依赖。先按整段录音跟踪至多 8 名说话人，再运行转写。长音频的特征占用随时长增长。本机自动选择可用 CUDA 或 CPU。使用 Spark 时由服务端加载模型。
- Qwen 根据字词时间和发声区间拆分换人。Whisper 按整条字幕标主要发言人，可能合并短插话。要求严格使用 Qwen 时加 `--engine qwen`。分段失败时停止并报告原因，不以无标签文件充当结果。
- `【说话人1】` 等编号限同一文件使用，跨文件不可直接对应。持续同时发声时可能标 `【说话人2·重叠】`，证据不足时可能标 `【未确定】`。标签用于定位发言，不确认真实姓名，不能导出分离音轨或保证还原每一句抢话。核对长片前、中、后的编号一致性，抽听短答、重叠和未确定处，再报告实际效果。

## 由执行任务的 Agent 校对（默认路径）

校对由当前执行任务的 Agent 结合上下文完成，不要求部署 Ollama 或其他本地语言模型。

修改前创建备份：

```powershell
python "<SKILL_DIR>\scripts\srt_guard.py" backup <subtitle.srt>
```

多人对话重点回听换人、抢话与相似人声。问号或字幕分行不代表说话人切换。校对时保留说话人标签，身份需有独立依据，不根据语义猜测人名。

逐段检查：

- 人名、机构名、产品名、型号、英文缩写和专业术语。
- 数字、单位、同音误识别、漏字、多字和跨段一致性。
- 保留原意、事实与自然口语，不把字幕改写成文章。
- 保留序号、时间轴、段落数量与顺序；只修改字幕正文。

完成后验证结构：

```powershell
python "<SKILL_DIR>\scripts\srt_guard.py" check <subtitle.srt>.bak <subtitle.srt>
```

长字幕可以分段校对，但由同一个执行 Agent 汇总、复核术语一致性并完成最终结构校验。

## 可选：本地多模型集成校对（有 GPU + ollama 时）

有 GPU（≥16 GB 空闲显存）且本机 `ollama` 可用时，`scripts/proofread_multimodel.py` 提供远快于子代理的本地集成校对：每个 batch 由 `MODELS` 中多个模型并行交叉校对（并集去重），冲突时由 `ARBITER_MODEL` 带上下文裁定；多轮迭代收敛（默认最多 3 轮）且早期修正冻结防翻烧饼；内置 markdown 剥离、`[N]` 前缀剥离、装饰性修改与幻觉改写过滤；按空闲显存自动裁剪模型。

使用前在脚本顶部配置：`BASE`（默认当前工作目录）、`TARGETS`（必填，BASE 下的子目录/频道名）、`SYSTEM_PROMPT`（保持简短聚焦，只举 2-3 类典型错误 + 输出 schema，长规则列表会让模型直接返回 `[]`）、`SAFE_RULES`（硬编码模型反复漏掉的修正）。

关键坑：

- qwen 系 thinking 会静默吃光 `num_ctx`（`done_reason: length`、空 content）；脚本已用 API 顶层 `"think": false` 禁用，不要只靠 `/no_think`。
- 绝不要 `Stop-Process -Force` 杀 ollama——会产生孤儿 `llama-server` 每个永久占数 GB 显存；用 `ollama stop <model>`，跑前 `ollama ps` 检查驻留模型。
- LLM 校对非确定性：跑完后必须用关键词扫描验证残留。

## 多模型交叉验证（重要视频的质量把关）

重要中文视频使用上面的严格双引擎命令跑同一音频，英文视频可比较多种 Whisper 模型。

```powershell
python "<SKILL_DIR>\scripts\transcribe.py" <video> -o xv_turbo.srt -l en -f
python "<SKILL_DIR>\scripts\transcribe.py" <video> -o xv_large-v3.srt -l en -m large-v3 -f
python "<SKILL_DIR>\scripts\transcribe.py" <video> -o xv_small.srt -l en -m small -f
python "<SKILL_DIR>\scripts\compare_srt.py" <dir-with-srts> --bin 10
```

`compare_srt.py` 按时间窗对比多份 SRT（±1 窗容差），也支持把 `.txt`（如 SenseVoice 整段输出）做全文相似度对比。

裁决要点：

- **语言路由差异 ≠ 错误**：中英叠加音轨（原声+口译/配音）会让不同模型各抓一种语言，先判断是「路由」还是「真错」。
- 专名和数字结合原音、画面、简介或官方文稿核对，模型共识只作为线索。
- 重点检查连续重复、漏句、音乐段幻觉、片尾越界及中英切换。SenseVoice 可作为无精确时间轴的额外参考。

SenseVoice（可选，需 `pip install funasr`）：

```python
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess
m = AutoModel(model="FunAudioLLM/SenseVoiceSmall", vad_model="fsmn-vad", hub="hf", disable_update=True)
res = m.generate(input="audio16k.wav", cache={}, language="auto", use_itn=True,
                 batch_size_s=60, merge_vad=True, merge_length_s=15)
text = "\n".join(rich_transcription_postprocess(r["text"]) for r in res)
```

注意 `hub="hf"`（默认 ModelScope 在部分网络会卡死）；音频用 `ffmpeg -i input.mp4 -vn -ac 1 -ar 16000 audio16k.wav` 预处理。

## 高可信双语字幕

1. 以 large-v3 时间轴为骨架（通常最完整），先删重复段与幻觉段。
2. 中文优先用视频自带的口译/配音原文（在 ASR 输出里找对应中文），其余才翻译。
3. 关键术语按交叉验证统一（人名、机构、产品名）。
4. 用 `scripts/build_bilingual.py`（读取 `[{"start","end","en","cn"}, ...]` JSON，时间可用秒或 `HH:MM:SS,mmm`）生成 EN+CN 两行 SRT，支持 `--cn-only`/`--en-only`。
5. 输出后校验：段号/时间轴单调递增、每段行数一致、错误关键词 0 命中、关键术语全命中。

翻译类字幕的时间轴若错位，以原始语言 SRT 为准重新对齐。

## 导出纯文本

```powershell
python "<SKILL_DIR>\scripts\srt_to_txt.py" <subtitle.srt>
```

## 操作边界

- 所有路径作为独立参数传递，避免把未经检查的路径拼成 shell 命令。
- 默认不覆盖已有下载、字幕或备份；需要覆盖时先确认用户意图。
- 不把 Cookie、模型、虚拟环境、媒体、字幕或其他用户数据写入技能目录。
- 校对前务必备份原文件（`.bak`），保留 diff 基准；替换规则一次性加全，避免反复回滚。

维护者可运行确定性自测：

```powershell
python -B "<SKILL_DIR>\scripts\self_test.py"
python -B "<SKILL_DIR>\scripts\test_asr.py"
python -B "<SKILL_DIR>\scripts\test_diarization.py"
python -B "<SKILL_DIR>\scripts\test_spark.py"
```
