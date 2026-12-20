"""Qwen3-ASR worker. Keep PyTorch and CUDA out of the Whisper process."""

import argparse
from itertools import islice
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from asr_runtime import BAD_ACTIVITY, offline
from transcribe import format_timestamp
import speaker_labels


RATE = 16000
ASR = "Qwen3-ASR-1.7B"
ALIGNER = "Qwen3-ForcedAligner-0.6B"
WEIGHTS = {
    ASR: ("7278e1e70fe206f11671096ffdd38061171dd6e5", {
        "model-00001-of-00002.safetensors": 4220320824,
        "model-00002-of-00002.safetensors": 478200688,
    }),
    ALIGNER: ("c7cbfc2048c462b0d63a45797104fc9db3ad62b7", {"model.safetensors": 1835544544}),
}


def model_path(root, name):
    from huggingface_hub import snapshot_download

    path = root / name
    revision, sizes = WEIGHTS[name]
    configs = ["config.json", "preprocessor_config.json", "tokenizer_config.json",
               "chat_template.json", "generation_config.json", "merges.txt", "vocab.json"]
    if name == ASR:
        configs.append("model.safetensors.index.json")

    def complete():
        return (all((path / f).is_file() and (path / f).stat().st_size for f in configs)
                and all((path / f).is_file() and (path / f).stat().st_size == size
                        for f, size in sizes.items()))

    if not complete():
        if offline():
            raise RuntimeError(f"离线模式缺少完整模型：{path}")
        print(f"下载 Qwen/{name} → {path}", flush=True)
        snapshot_download(f"Qwen/{name}", revision=revision, local_dir=str(path),
                          allow_patterns=[*configs, *sizes])
        if not complete():
            raise RuntimeError(f"模型下载不完整：{path}")
    return str(path)


def chunks(stream):
    """Cut at the quietest 100 ms between 36 and 45 s. Offsets count real PCM samples."""
    import numpy as np

    offset = 0
    tail = b""
    while True:
        data = tail + stream.read(46 * RATE * 2 - len(tail))
        if not data:
            break
        audio = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
        if len(audio) >= 46 * RATE:
            window = audio[36 * RATE:45 * RATE].reshape(-1, RATE // 10)
            cut = 36 * RATE + int(np.argmin(np.mean(window ** 2, axis=1))) * (RATE // 10) + RATE // 20
        else:
            cut = len(audio)
        yield offset / RATE, audio[:cut]
        offset += cut
        tail = data[2 * cut:]


def aligned_cues(text, stamps, length, activity=None, offset=0):
    """Recover punctuation from the original ASR text, using actual token boundaries."""
    text = " ".join(text.split())
    if not any(c.isalnum() for c in text):
        return []
    # The aligner strips punctuation, including dots inside a token such as "2.0".
    positions = [i for i, c in enumerate(text) if c.isalnum() or c == "'"]
    raw = "".join(text[i] for i in positions)
    tokens = list(stamps or [])
    if not tokens or "".join(t.text for t in tokens) != raw:
        raise ValueError("对齐字词与转写不一致")
    cursor = 0
    spans = []
    for token in tokens:
        i = cursor
        cursor += len(token.text)
        start = float(token.start_time)
        end = float(token.end_time)
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
            raise ValueError("字词时间无效")
        if spans and start < spans[-1][1]:
            raise ValueError("字词时间倒序")
        left = positions[i] if i else 0
        right = positions[cursor] if cursor < len(positions) else len(text)
        # A last syllable can absorb a long music bed. Bound only that token,
        # retaining its measured start and the next token's real time.
        if end - start > 7 or (cursor == len(raw) and end - start > 3):
            end = min(end, start + min(5.0, 1.2 + 0.3 * len(token.text)))
        spans.append((min(start, length), min(end, length), text[left:right]))
    if activity is not None:
        return speaker_labels.labeled_cues(spans, length, activity, offset, group_spans)
    return group_spans(spans, length)


def group_spans(spans, length):
    """Choose line breaks jointly so a size cap does not strand a word or punctuation."""
    n = len(spans)
    costs = [math.inf] * n + [0.0]
    cuts = [n] * n
    for i in reversed(range(n)):
        width = 0
        start = spans[i][0]
        for j in range(i, n):
            _, end, part = spans[j]
            width += sum(1 if ord(c) > 255 else 0.55 for c in part)
            elapsed = end - start
            if j > i and (width > 31 or elapsed > 7) and math.isfinite(costs[i]):
                break
            gap = spans[j + 1][0] - end if j + 1 < n else length - end
            mark = part.rstrip().rstrip('”’」』）】"')[-1:]
            # A short clause may stay with its neighbour. Avoid cuts inside
            # unpunctuated words and prefer even lengths when a split is needed.
            penalty = 0 if j == n - 1 or gap >= 0.45 or mark in "。！？!?；;." else (
                1 if mark in "，、：,:…" else 3 if gap >= 0.12 or part.endswith(" ") else 8
            )
            cost = (costs[j + 1] + 1 + penalty + ((width - 16) / 10) ** 2
                    + 6 * max(0, 0.9 - elapsed) + max(0, elapsed - 5) ** 2)
            if cost < costs[i]:
                costs[i], cuts[i] = cost, j + 1
            if gap >= 0.70 or (mark in "？?" and elapsed >= 0.65):
                break
    cues = []
    i = 0
    while i < n:
        j = cuts[i]
        start = spans[i][0]
        limit = spans[j][0] if j < n else length
        stop = min(limit, max(spans[j - 1][1] + 0.10, start + 0.65))
        caption = "".join(s[2] for s in spans[i:j]).strip()
        if stop <= start:
            if not cues:
                raise ValueError("整段对齐无有效时长")
            a, b, prev = cues[-1]
            cues[-1] = a, b, prev + caption
        else:
            cues.append((start, stop, caption))
        i = j
    return cues


def coalesce(cues, diarize=False):
    """Join a clipped syllable across chunk boundaries without bridging a pause."""
    merged = []
    for start, stop, text in cues:
        original = text
        if merged:
            left, right, prev = merged[-1]
            prefix = ""
            if diarize:
                label, close, body = text.partition("】")
                prefix = label + close
                if not close or not body or not prev.startswith(prefix):
                    merged.append((start, stop, text))
                    continue
                prev, text = prev[len(prefix):], body
            if (start - right <= 400 and stop - left <= 7000
                    and (right - left < 600 or stop - start < 600)
                    and not prev.endswith(("？", "?"))
                    and len(prev) + len(text) <= 31):
                sep = " " if prev[-1].isascii() and text[0].isascii() else ""
                merged[-1] = left, stop, prefix + prev + sep + text
                continue
        merged.append((start, stop, original))
    return speaker_labels.pad_short(merged) if diarize else merged


def run(args, torch, model_class):
    activity = speaker_labels.load_activity(args.activity) if args.activity else None
    if args.device == "cuda":
        if not torch.cuda.is_available():
            raise RuntimeError("Qwen 未发现可用 CUDA 设备")
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        free_gb = torch.cuda.mem_get_info()[0] / 2**30
        batch_size = args.batch_size or (8 if free_gb >= 11 else 4 if free_gb >= 9 else 1)
    else:
        dtype = torch.float32
        batch_size = args.batch_size or 1
    options = dict(dtype=dtype, device_map=args.device, local_files_only=True)
    print(f"[video-to-srt] {ASR} + {ALIGNER}，{args.device} {dtype}，batch={batch_size}", flush=True)
    model = model_class.from_pretrained(
        model_path(args.model_dir, ASR), forced_aligner=model_path(args.model_dir, ALIGNER),
        forced_aligner_kwargs=options, max_inference_batch_size=batch_size, max_new_tokens=512,
        **options,
    )
    start = time.perf_counter()
    language = None if args.language == "auto" else "Chinese"
    cues = []
    next_report = 0
    last_ms = 0
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(args.video),
           "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    with tempfile.TemporaryFile() as errors:
        decoder = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors)
        try:
            source = chunks(decoder.stdout)
            while batch := list(islice(source, batch_size)):
                end = batch[-1][0] + len(batch[-1][1]) / RATE
                voiced = [(t, a) for t, a in batch if abs(a).max() > 0.0001]
                if voiced:
                    results = model.transcribe(audio=[(a, RATE) for _, a in voiced],
                                               language=language, return_time_stamps=True)
                    if language is None and not cues:
                        langs = [x.language for x in results if x.text.strip()]
                        if langs and not any("Chinese" in x for x in langs):
                            return 42
                    for (offset, a), result in zip(voiced, results, strict=True):
                        length = min(len(a) / RATE, args.duration - offset)
                        if length <= 0:
                            raise ValueError("音频长度超过容器时长")
                        rows = aligned_cues(result.text, result.time_stamps, length, activity, offset)
                        for left, right, text in rows:
                            a_ms, b_ms = round((offset + left) * 1000), round((offset + right) * 1000)
                            if not last_ms <= a_ms < b_ms <= round(args.duration * 1000):
                                raise ValueError("字幕时间越界或重叠")
                            last_ms = b_ms
                            cues.append((a_ms, b_ms, text))
                percent = min(100, round(100 * end / args.duration))
                if percent >= next_report:
                    print(f"Qwen 进度：{format_timestamp(end)} ({percent}%)，{len(cues)} 条", flush=True)
                    next_report = (percent // 5 + 1) * 5
            if decoder.wait():
                errors.seek(0)
                raise RuntimeError(f"ffmpeg 解码失败：{errors.read(2048).decode(errors='replace')}")
        finally:
            decoder.stdout.close()
            if decoder.poll() is None:
                decoder.kill()
            decoder.wait()
    if not cues:
        raise RuntimeError("Qwen 未识别到语音")
    cues = coalesce(cues, activity is not None)
    with args.output.open("w", encoding="utf-8", newline="\n") as out:
        for count, (a_ms, b_ms, text) in enumerate(cues, 1):
            out.write(f"{count}\n{format_timestamp(a_ms / 1000)} --> "
                      f"{format_timestamp(b_ms / 1000)}\n{text}\n\n")
    print(f"Qwen 转写及对齐：{len(cues)} 条，{time.perf_counter() - start:.2f}s", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--language", required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--activity", type=Path)
    parser.add_argument("--batch-size", type=int, required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        import torch
        from qwen_asr import Qwen3ASRModel
    except (ImportError, OSError, RuntimeError) as exc:
        print(f"Qwen 依赖缺失：{exc}", file=sys.stderr)
        return 78
    try:
        return run(args, torch, Qwen3ASRModel)
    except speaker_labels.ActivityError as exc:
        print(exc, file=sys.stderr)
        return BAD_ACTIVITY
    except Exception as exc:
        print(f"Qwen 转写失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
