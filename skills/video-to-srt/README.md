# video-to-srt

从本地音视频、B 站或 YouTube 生成 SRT。中文默认采用 [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) 与 [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) 做本地识别和字词对齐，使用 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 作为备用。支持批量转写、样稿备份、结构校验、字幕校对和纯文本导出。

## 快速开始

准备 Python 3.10+、ffmpeg 和 ffprobe。推荐 uv 和 Python 3.11。在技能根目录执行以下命令，路径按实际文件替换。

```powershell
python scripts/transcribe.py "演讲.m4a" -l zh
python scripts/transcribe.py "访谈.m4a" -l zh --diarize
python scripts/batch_transcribe.py "Videos" -l zh
python scripts/srt_to_txt.py "演讲.srt"
```

仅需字幕时，可先用 `python scripts/download.py --audio-only "<URL>"` 获取音轨。下载脚本使用 yt-dlp，支持分享短链和文件列表。完整操作和校对流程见 [SKILL.md](SKILL.md)。

## 本机引擎选择

| 需求 | 参数 |
|---|---|
| 中文或以中文为主的混说 | `-l zh`，默认优先使用 CUDA 上的 Qwen，失败整片切换 Whisper Turbo |
| 语言未知 | 不传语言。自动模式先检查首批语音，未发现中文时交给 Whisper 检测语言 |
| 强制使用 Qwen，失败直接报告 | `--engine qwen -l zh`，显存不足可加 `--qwen-batch-size 1` |
| 指定 Whisper 或进行双引擎对照 | `--engine whisper -m turbo -l zh -o whisper.srt` |
| 非中文或 CPU | 例如 `-l en` 或 `--device cpu` 默认使用 Whisper，CPU 默认 int8 |

单条和批量共用参数。指定 `--model`、`--compute-type`、`--beam-size` 或 `--no-vad` 会选择 Whisper。显式 `--engine qwen --device cpu` 可以用 CPU 跑 Qwen。日志末行显示实际引擎。已有字幕默认保留，`--force` 仅在成功后替换输出。

## 可选的 Spark 远程转写

默认 `--backend local`，即使已配置服务也不会自动发送音频。仅在有权将媒体交给指定服务处理时显式使用 `--backend spark -l zh`。远程转写需要兼容 v1 的专用作业服务，普通聊天接口无法处理。客户端只需 Python 3.10+ 标准库和 ffmpeg。

由维护方提供 `VIDEO_TO_SRT_SPARK_URL`，可用可信 HTTPS 根地址或 SSH 隧道的回环 HTTP 地址。不要在 URL 中放用户名、密码或查询参数。令牌优先使用环境变量 `VIDEO_TO_SRT_SPARK_TOKEN`，也可用仅当前用户可读的单行 UTF-8 文件 `~/.video-to-srt/spark.token`。Windows 通过系统自带的 Windows PowerShell 检查文件所有者和读取权限。POSIX 使用 0600。若 WSL 挂载盘不能限制读取，请改用 Linux 用户目录或环境变量。不在脚本、命令参数或日志中写令牌。

```powershell
python scripts/spark_client.py check
python scripts/transcribe.py "演讲.m4a" --backend spark -l zh
python scripts/transcribe.py "访谈.mp4" --backend spark -l zh --diarize
python scripts/batch_transcribe.py "Videos" --backend spark -l zh
```

- `check` 只读能力信息。转写时先核验版本、接单状态及上限，再提取第一路音频，仅提交去除元数据的 16 kHz 单声道 16 位 PCM WAV。服务端使用 Qwen 和强制对齐，按需加说话人标注。批量串行，遇错停止。远程失败不触发本地模型。
- 每个文件默认等待 1800 秒，可用 `--spark-timeout` 调整。超时不代表已取消。用 `python scripts/spark_client.py status <job_id>` 查询，需取消时使用 `cancel <job_id>` 后再查询。用原单文件命令加 `--resume-job <job_id>` 核对并下载，不再上传。请保留原媒体、说话人选项和相同的 ffmpeg 环境。
- 无作业号时重复同一命令会沿用基于 WAV 和参数生成的请求键。仅在确需重新推理时指定新的 `--request-id`（1–64 个英文字母、数字、短横线或下划线）。不能与续取合用。`--force` 只影响本地输出。
- 下载前核对作业、输入摘要、实际引擎、说话人模式、作业清理和输入删除。常驻服务的 `tree_empty` 仅确认本次作业已清理，模型可能继续驻留。
- 新提交和续取都会检查完成状态中的 `verified`。任一次能力查询含 `service_mode` 或服务名为 `spark-resident-asr-control-plane` 时，必须返回布尔值 `true`。旧版 v1 缺少该字段时会提示并继续其余检查。所有服务返回的 `false`、`1`、`"true"` 或 `null` 都会在下载前被拒绝。
- 下载后核对结果摘要、字幕编号、时长和标签。即使指定 `--force`，核验失败也保留原文件。运行 `python -B scripts/test_spark.py` 可用合成音频和本机回环服务自测，无需真实凭据或 GPU。

## 说话人标注

单文件和批量都可加 `--diarize`。例如 `访谈.m4a` 会生成 `访谈.speakers.srt`，与普通的 `访谈.srt` 分开保存。[NVIDIA Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) 在本地跟踪整段录音中至多 8 名发言人。Qwen 根据对齐后的字词拆分换人，Whisper 仅按每条字幕的主要发言人打标。分段失败时不会发布无标签字幕。

编号仅在当前文件内有效。`【说话人1】` 表示匿名发言人，`·重叠` 提醒可能有多人同时说话，`【未确定】` 提醒需要复听。短回应和相互打断容易漏记或归错人。该功能不识别真实身份，也不提取单独音轨。

## 本机环境与限制

- Qwen 独立环境、模型和缓存默认位于 `~/.video-to-srt/`，首次运行需要下载依赖和约 6.5 GB 权重。可用 `VIDEO_TO_SRT_QWEN_PYTHON` 指定已有 Python 可执行文件。使用 PyTorch CUDA 12.4 环境时需兼容的 NVIDIA 驱动和显卡。
- 说话人分段按需自动准备 `~/.video-to-srt/diar-venv` 和约 397 MB 权重，另需 PyTorch 等依赖。可用 `VIDEO_TO_SRT_DIAR_PYTHON` 指定独立解释器。模型和依赖齐全后可设 `HF_HUB_OFFLINE=1` 离线运行。
- Whisper 优先复用指定或自动发现的环境。缺失时创建受管环境。仅在受管环境安装转写依赖。`requirements.txt` 供手动准备下载、Whisper 和辅助脚本依赖，Qwen 依赖单独管理。
- 保留语音内容及时间轴。多人抢话、音乐转场、专名、数字和中英切换需要复听。
- 离线测试使用 `python -B scripts/self_test.py`、`python -B scripts/test_asr.py` 和 `python -B scripts/test_diarization.py`（时间轴测试需 NumPy）。模型、媒体、字幕、凭据和生成物均保存在技能目录之外。
