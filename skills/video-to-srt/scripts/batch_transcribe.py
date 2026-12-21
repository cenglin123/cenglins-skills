import argparse
from collections import Counter
import sys
from pathlib import Path


sys.dont_write_bytecode = True

import transcribe


DEFAULT_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".m4a", ".mp3", ".flac", ".ogg", ".wav", ".aac", ".opus")


def collect_videos(root: Path, recursive: bool, extensions: set[str]) -> list[Path]:
    iterator = root.rglob("*") if recursive else root.glob("*")
    return sorted(
        (path for path in iterator if path.is_file() and path.suffix.lower() in extensions),
        key=lambda path: str(path).casefold(),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="批量调用 transcribe.py 生成 SRT")
    parser.add_argument("directory", nargs="?", default="Videos", help="视频目录；默认 Videos")
    transcribe.add_asr_options(parser)
    parser.add_argument("--extensions", default=",".join(DEFAULT_EXTENSIONS))
    parser.add_argument("--no-recursive", action="store_true")
    return parser


def output_paths(videos, diarize=False):
    normal = [transcribe.subtitle_path(v, diarize) for v in videos]
    counts = Counter(str(p).casefold() for p in normal)
    suffix = ".speakers.srt" if diarize else ".srt"
    paths = [v.with_name(v.name + suffix) if counts[str(p).casefold()] > 1 else p
             for v, p in zip(videos, normal)]
    names = {str(p).casefold() for p in paths}
    if len(names) != len(paths) or names.intersection(str(v).casefold() for v in videos):
        raise ValueError("字幕与其他输入或输出重名，请用单文件 -o 指定不同的输出路径")
    return paths


def main() -> int:
    args = build_parser().parse_args()
    root = Path(args.directory).expanduser().resolve()
    if not root.is_dir():
        print(f"目录不存在：{root}", file=sys.stderr)
        return 1

    extensions = {
        item.strip().lower() if item.strip().startswith(".") else "." + item.strip().lower()
        for item in args.extensions.split(",")
        if item.strip()
    }
    videos = collect_videos(root, not args.no_recursive, extensions)
    try:
        transcribe.select_engine(args)
        outputs = output_paths(videos, args.diarize)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(f"找到 {len(videos)} 个视频")

    failed: list[Path] = []
    skipped = succeeded = 0
    for index, (video, output) in enumerate(zip(videos, outputs), start=1):
        if output.exists() and not args.force:
            if not output.is_file() or not output.stat().st_size:
                print(f"无效或空白的已有输出：{output}，请核对后再重跑", file=sys.stderr)
                failed.append(video)
                if args.backend == "spark":
                    break
                continue
            skipped += 1
            print(f"[{index}/{len(videos)}] 跳过已有字幕：{video.name}")
            continue

        print(f"[{index}/{len(videos)}] 转写：{video.name}", flush=True)
        try:
            transcribe.transcribe(argparse.Namespace(**vars(args), video=video, output=output))
            succeeded += 1
        except KeyboardInterrupt:
            print("批次已中断，已提交的远程作业可能仍在运行" if args.backend == "spark"
                  else "批次已中断", file=sys.stderr)
            return 130
        except Exception as exc:
            print(f"错误：{exc}", file=sys.stderr)
            failed.append(video)
            if args.backend == "spark":
                break

    remaining = len(videos) - succeeded - skipped - len(failed)
    print(f"完成：成功 {succeeded}，跳过 {skipped}，失败 {len(failed)}，未处理 {remaining}")
    if failed:
        for path in failed:
            print(f"失败：{path}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
