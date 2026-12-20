# video-to-srt

从本地音视频、B 站或 YouTube 生成 SRT。中文默认采用 [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) 与 [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) 做本地识别和字词对齐，使用 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 作为备用。支持批量转写、样稿备份、结构校验、字幕校对和纯文本导出。

## 快速开始

准备 Python 3.10+、ffmpeg 和 ffprobe。推荐 uv 和 Python 3.11。在技能根目录执行以下命令，路径按实际文件替换。

```powershell
python scripts/transcribe.py "演讲.m4a" -l zh
python scripts/batch_transcribe.py "Videos" -l zh
python scripts/srt_to_txt.py "演讲.srt"
```

仅需字幕时，可先用 `python scripts/download.py --audio-only "<URL>"` 获取音轨。下载脚本使用 yt-dlp，支持分享短链和文件列表。完整操作和校对流程见 [SKILL.md](SKILL.md)。

## 引擎选择

| 需求 | 参数 |
|---|---|
| 中文或以中文为主的混说 | `-l zh`，默认优先使用 CUDA 上的 Qwen，失败整片切换 Whisper Turbo |
| 语言未知 | 不传语言。自动模式先检查首批语音，未发现中文时交给 Whisper 检测语言 |
| 强制使用 Qwen，失败直接报告 | `--engine qwen -l zh`，显存不足可加 `--qwen-batch-size 1` |
| 指定 Whisper 或进行双引擎对照 | `--engine whisper -m turbo -l zh -o whisper.srt` |
| 非中文或 CPU | 例如 `-l en` 或 `--device cpu` 默认使用 Whisper，CPU 默认 int8 |

单条和批量共用参数。指定 `--model`、`--compute-type`、`--beam-size` 或 `--no-vad` 会选择 Whisper。显式 `--engine qwen --device cpu` 可以用 CPU 跑 Qwen。日志末行显示实际引擎。已有字幕默认保留，`--force` 仅在成功后替换输出。

## 环境与限制

- Qwen 独立环境、模型和缓存默认位于 `~/.video-to-srt/`，首次运行需要下载依赖和约 6.5 GB 权重。可用 `VIDEO_TO_SRT_QWEN_PYTHON` 指定已有 Python 可执行文件。使用 PyTorch CUDA 12.4 环境时需兼容的 NVIDIA 驱动和显卡。
- Whisper 优先复用指定或自动发现的环境。缺失时创建受管环境。仅在受管环境安装转写依赖。`requirements.txt` 供手动准备下载、Whisper 和辅助脚本依赖，Qwen 依赖单独管理。
- 保留语音内容及时间轴。多人抢话、音乐转场、专名、数字和中英切换需要复听。当前不输出说话人身份。
- 离线测试使用 `python -B scripts/self_test.py` 和 `python -B scripts/test_asr.py`。模型、媒体、字幕、凭据和生成物均保存在技能目录之外。
