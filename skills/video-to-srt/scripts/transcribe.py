"""Route media to an isolated ASR process and publish one complete SRT."""

import argparse
import errno
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True


def format_timestamp(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def get_duration(video: Path) -> float:
    if not shutil.which("ffprobe"):
        raise RuntimeError("未找到 ffprobe，请先安装 ffmpeg 并加入 PATH")
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
         "format=duration:stream=index", "-of", "json", str(video)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode:
        raise RuntimeError(f"ffprobe 失败：{proc.stderr.strip()}")
    info = json.loads(proc.stdout)
    if not info.get("streams"):
        raise ValueError("媒体不含音频流")
    duration = float(info["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("无效媒体时长")
    return duration


def add_asr_options(parser):
    parser.add_argument("--backend", default="local", type=lambda x: x or "local",
                        choices=("local", "spark"), help="默认本机，仅 spark 会上传提取的音频")
    parser.add_argument("--spark-timeout", type=int, help="每个 Spark 作业的等待秒数，默认 1800")
    parser.add_argument("-l", "--language", default="auto", help="中文用 zh，默认自动识别")
    parser.add_argument("--engine", default="auto", type=lambda x: x or "auto",
                        choices=("auto", "qwen", "whisper"), help="中文优先 Qwen，显式 qwen 不回退")
    parser.add_argument("-m", "--model", help="指定 Whisper 模型或目录，默认 turbo")
    parser.add_argument("-d", "--device", default="auto", type=lambda x: x or "auto",
                        choices=("cpu", "cuda", "auto"))
    parser.add_argument("--compute-type", help="指定 Whisper 的 CTranslate2 计算类型")
    parser.add_argument("--model-dir", help="模型缓存根目录")
    parser.add_argument("--beam-size", type=int, help="Whisper 搜索宽度，默认 5")
    parser.add_argument("--no-vad", action="store_true", help="关闭 Whisper VAD")
    parser.add_argument("--qwen-batch-size", type=int, default=0, help="0 按可用显存选择")
    parser.add_argument("--diarize", action="store_true", help="标注匿名说话人，默认输出 .speakers.srt")
    parser.add_argument("-f", "--force", action="store_true", help="覆盖已存在的输出")


def build_parser():
    parser = argparse.ArgumentParser(description="使用 Qwen3-ASR 或 faster-whisper 生成 SRT")
    parser.add_argument("video", help="本地媒体文件")
    parser.add_argument("-o", "--output", help="输出 SRT，默认与媒体同名")
    add_asr_options(parser)
    job = parser.add_mutually_exclusive_group()
    job.add_argument("--request-id", help="Spark 提交键，默认按音频和参数生成")
    job.add_argument("--resume-job", help="用原媒体核对并续取 Spark 作业，不再上传")
    return parser


def select_engine(args):
    lang = (args.language or "auto").lower().replace("_", "-")
    args.language = "zh" if lang in ("zh-cn", "zh-tw", "zh-hans", "zh-hant", "chinese", "cmn") else lang
    if args.qwen_batch_size < 0 or (args.beam_size is not None and args.beam_size < 1):
        raise ValueError("批大小须非负，beam-size 须为正数")
    whisper_options = args.model or args.compute_type or args.no_vad or args.beam_size
    request_id = getattr(args, "request_id", None)
    resume = getattr(args, "resume_job", None)
    if args.backend == "spark":
        import spark_client
        if (args.language != "zh" or args.engine == "whisper" or whisper_options or args.model_dir
                or args.device == "cpu" or args.qwen_batch_size not in (0, 1)):
            raise ValueError("Spark 仅支持 -l zh、Qwen、CUDA、批大小 1，不能指定本地模型参数")
        if args.spark_timeout is not None and not 1 <= args.spark_timeout <= 2_147_483_647:
            raise ValueError("--spark-timeout 须为正整数，最大 2147483647 秒")
        if request_id is not None:
            spark_client.check_id(request_id, 64)
        if resume is not None:
            spark_client.check_id(resume)
        return "qwen"
    if args.spark_timeout is not None or request_id is not None or resume is not None:
        raise ValueError("远程作业参数需要 --backend spark")
    args.model_dir = args.model_dir or os.environ.get("VIDEO_TO_SRT_MODEL_DIR")
    if args.engine == "qwen":
        if whisper_options or args.language not in ("zh", "auto"):
            raise ValueError("Qwen 仅用于 zh/auto，不能与 Whisper 专用选项一起使用")
        return "qwen"
    if args.engine == "whisper" or whisper_options or args.device == "cpu" or args.language not in ("zh", "auto"):
        return "whisper"
    return "qwen"


def publish(staged, output, force):
    if force:
        os.replace(staged, output)
    elif os.name == "nt":
        os.rename(staged, output)  # Windows refuses to overwrite a concurrent writer.
    else:
        publish_posix(staged, output)


def publish_posix(staged, output):
    try:
        os.link(staged, output)
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.ENOSYS, errno.ENOTSUP, errno.EXDEV, errno.EINVAL}:
            raise
        # Reserve the name exclusively on volumes without hard links (e.g. exFAT).
        # Only the finished SRT is renamed into place, never a partial transcription.
        with output.open("xb") as reservation:
            try:
                os.replace(staged, output)
            except BaseException:
                if output.exists() and os.path.samestat(os.fstat(reservation.fileno()), output.stat()):
                    output.unlink()
                raise


def subtitle_path(video, diarize=False):
    return video.with_suffix(".speakers.srt" if diarize else ".srt")


def transcribe_local(args, engine, video, staged):
    import asr_runtime
    import whisper_backend

    duration = get_duration(video)
    print(f"媒体：{video}，时长：{format_timestamp(duration)}", flush=True)
    if args.diarize:
        # Only the speech recognizer may fall back. A diarization failure must
        # not silently publish an unlabelled file under a speaker filename.
        asr_runtime.run_diarization(args, video, staged.with_suffix(".activity.npy"))
    if engine == "qwen":
        try:
            asr_runtime.run_qwen(args, video, staged, duration)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if args.engine != "auto":
                raise
            print(f"[video-to-srt] {exc}，回退 Whisper", file=sys.stderr, flush=True)
            staged.unlink(missing_ok=True)
            engine = "whisper"
    if engine == "whisper":
        whisper_backend.run_whisper(args, video, staged, duration)
    return engine


def transcribe(args):
    engine = select_engine(args)
    video = Path(args.video).expanduser().resolve(strict=True)
    if not video.is_file():
        raise ValueError(f"输入不是文件：{video}")
    output = Path(args.output).expanduser().absolute() if args.output else subtitle_path(video, args.diarize)
    if output.is_symlink() or (output.exists() and (not output.is_file() or output.samefile(video))):
        raise ValueError(f"无效输出路径：{output}")
    if output.exists() and not args.force:
        raise FileExistsError(f"输出已存在：{output}，使用 --force 覆盖")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".video-to-srt-") as tmp:
        staged = Path(tmp) / "result.srt"
        if args.backend == "spark":
            import spark_client
            spark_client.transcribe(args, video, staged)
            engine = "spark/qwen"
        else:
            engine = transcribe_local(args, engine, video, staged)
        if not staged.stat().st_size:
            raise RuntimeError("字幕为空")
        publish(staged, output, args.force)
    print(f"SRT 已保存 [{engine}]：{output}")
    return output


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--agent-template"]:
        # Hosts render missing fields as empty strings. Keep an empty --resume-job
        # on the normal CLI an error so a missing shell variable cannot trigger an upload.
        empty = {"--resume-job=", "--request-id=", "--spark-timeout="}
        argv = [a for a in argv[1:] if a not in empty]
    args = build_parser().parse_args(argv)
    try:
        transcribe(args)
        return 0
    except KeyboardInterrupt:
        print("已中断客户端，已提交的远程作业可能仍在运行" if args.backend == "spark"
              else "已中断转写", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
