"""Generate one speaker activity timeline for an entire recording on the local device."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from asr_runtime import offline


MODEL = "Nemotron-3-Diarization"
REVISION = "52a432672732425e4c19765b9fec9b5810e6f4ba"
FILES = {"config.json": 1458, "processor_config.json": 623, "model.safetensors": 396954592}
RATE = 16000
HOP = 160


def model_path(root):
    from huggingface_hub import snapshot_download

    path = root / MODEL

    def complete():
        return all((path / f).is_file() and (path / f).stat().st_size == size
                   for f, size in FILES.items())

    if not complete():
        if offline():
            raise RuntimeError(f"离线模式缺少完整说话人模型：{path}")
        print(f"下载 nvidia/{MODEL} → {path}", flush=True)
        snapshot_download(f"nvidia/{MODEL}", local_dir=str(path), revision=REVISION,
                          allow_patterns=list(FILES))
        if not complete():
            raise RuntimeError(f"说话人模型下载不完整：{path}")
    return str(path)


def audio_windows(stream, seconds=90):
    """Decode with context on both sides of a window to preserve the 10 ms grid."""
    step, pad = seconds * RATE * 2, HOP * 2 * 10
    left = b""
    data = stream.read(step + pad)
    while data:
        used = min(len(data), step)
        frames = (used // 2 + HOP - 1) // HOP
        yield left + data, len(left) // (2 * HOP), frames
        if used < step:
            return
        left = data[step - pad:step]
        data = data[step:] + stream.read(step)


def features(video, extractor, device):
    import numpy as np
    import torch

    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(video),
           "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    parts = []
    with tempfile.TemporaryFile() as errors:
        decoder = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors)
        try:
            for content, offset, frames in audio_windows(decoder.stdout):
                samples = np.frombuffer(content, dtype="<i2").astype(np.float32) / 32768
                batch = extractor(samples, sampling_rate=RATE, return_tensors="pt", center=True)
                part = batch.input_features[:, offset:offset + frames]
                if part.shape[1] != frames:
                    raise ValueError("说话人特征帧数不符")
                parts.append(part.contiguous())
            if decoder.wait():
                errors.seek(0)
                raise RuntimeError(f"ffmpeg 解码失败：{errors.read(2048).decode(errors='replace')}")
        finally:
            decoder.stdout.close()
            if decoder.poll() is None:
                decoder.kill()
                decoder.wait()
    if not parts:
        raise ValueError("无可用的音频")
    return torch.cat(parts, dim=1).to(device)


def run(args, torch, processor_class, model_class):
    import numpy as np

    start = time.perf_counter()
    torch.set_num_threads(min(4, torch.get_num_threads()))
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    path = model_path(args.model_dir)
    processor = processor_class.from_pretrained(path, local_files_only=True)
    model = model_class.from_pretrained(path, local_files_only=True).eval().to(device)
    print(f"[video-to-srt] {MODEL}，{device}，全片说话人分段", flush=True)
    with torch.inference_mode():
        mel = features(args.video, processor.feature_extractor, device)
        # One offline call. Transformers manages its chunking and speaker cache.
        # Calling it independently for each ASR segment would reset speaker IDs.
        scores = model(input_features=mel).logits[0].sigmoid().cpu().numpy()
    if scores.shape != (mel.shape[1], 8) or not np.isfinite(scores).all():
        raise ValueError("说话人模型输出异常")
    count = int((scores > .5).any(axis=0).sum())
    if not count:
        raise ValueError("没有检测到可区分的语音")
    with args.output.open("xb") as stream:
        np.save(stream, scores, allow_pickle=False)
    print(f"检测到 {count} 路活跃说话人，分段耗时 {time.perf_counter() - start:.2f}s", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        import torch
        from transformers import AutoModelForAudioFrameClassification, AutoProcessor
    except (ImportError, OSError, RuntimeError) as exc:
        print(f"说话人分段依赖缺失：{exc}", file=sys.stderr)
        return 78
    try:
        run(args, torch, AutoProcessor, AutoModelForAudioFrameClassification)
        return 0
    except Exception as exc:
        print(f"说话人分段失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
