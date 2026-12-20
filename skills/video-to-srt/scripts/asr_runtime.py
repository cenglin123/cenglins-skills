"""Isolate ASR dependencies from the launcher and from other skills."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

from speaker_labels import ActivityError


BAD_ACTIVITY = 65
HOME = Path.home() / ".video-to-srt"
MODELS = HOME / "models"
QWEN_PYTHON = "VIDEO_TO_SRT_QWEN_PYTHON"
DIAR_PYTHON = "VIDEO_TO_SRT_DIAR_PYTHON"
DIAR_PACKAGES = (
    "torch==2.6.0", "torchaudio==2.6.0", "transformers==5.27.1",
    "numpy==1.26.4", "soundfile>=0.13.0", "soxr>=0.5.0",
)
QWEN_PACKAGES = (
    "torch==2.6.0", "torchaudio==2.6.0", "torchvision==0.21.0",
    "qwen-asr==0.0.6", "numpy==1.26.4", "huggingface-hub>=0.34,<1",
)
WHISPER_PACKAGES = ("faster-whisper>=1.1,<2", "tqdm>=4", "huggingface-hub>=0.24,<1")


def offline():
    return os.environ.get("HF_HUB_OFFLINE", "").strip().upper() in {"1", "TRUE", "YES", "ON"}


def runtime_env():
    env = os.environ.copy()
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    env.pop("PYTHONPATH", None)
    if offline():
        env["HF_HUB_OFFLINE"] = "1"
    for key, path in {
        "UV_CACHE_DIR": "cache/uv", "PIP_CACHE_DIR": "cache/pip",
        "HF_HOME": "cache/hf", "NUMBA_CACHE_DIR": "cache/numba",
        "TORCH_HOME": "cache/torch", "HF_HUB_DISABLE_XET": "1",
        "UV_HTTP_TIMEOUT": "180", "HF_HUB_DOWNLOAD_TIMEOUT": "90",
        "TRANSFORMERS_VERBOSITY": "error", "HF_HUB_DISABLE_TELEMETRY": "1",
    }.items():
        env.setdefault(key, str(HOME / path) if "/" in path else path)
    return env


def managed_python(engine):
    return HOME / f"{engine}-venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _can_start(python):
    try:
        proc = subprocess.run(
            [str(python), "-I", "-B", "-c", "import sys; sys.exit(sys.prefix == sys.base_prefix)"],
            capture_output=True, timeout=15, env=runtime_env(),
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def install(engine, cuda, repair=False):
    """Create/repair only our own venv. Never install into a discovered environment."""
    if offline():
        raise RuntimeError("离线模式，跳过依赖安装")
    if engine not in ("qwen", "whisper", "download", "diar"):
        raise ValueError(engine)
    python = managed_python(engine)
    root = python.parent.parent
    if root.is_symlink() or root.resolve() != HOME.resolve() / f"{engine}-venv":
        raise RuntimeError(f"拒绝修改外部虚拟环境：{root}")
    if root.exists() and not (root / "pyvenv.cfg").is_file():
        raise RuntimeError(f"拒绝修改非虚拟环境目录：{root}")
    env = runtime_env()
    uv = shutil.which("uv")
    HOME.mkdir(parents=True, exist_ok=True)
    print(f"[video-to-srt] 安装或修复 {engine} 独立环境：{root}", flush=True)

    def run(cmd):
        subprocess.run(cmd, env=env, check=True, timeout=1200)

    # A clean pip environment repairs transitive imports without replacing the
    # selected CUDA wheels with the defaults from the main package index.
    torch_packages = {"qwen": 3, "diar": 2}.get(engine, 0)
    clean_pip = torch_packages and repair and not uv
    if root.exists() and (clean_pip or not python.is_file() or not _can_start(python)):
        # Keep a failed interpreter intact. Never clear an arbitrary directory.
        backup = root.with_name(f"{root.name}.broken-{uuid.uuid4().hex}")
        if backup.resolve().parent != HOME.resolve() or backup.exists():
            raise RuntimeError("无法安全备份损坏的虚拟环境")
        root.rename(backup)
        print(f"[video-to-srt] 已保留原环境：{backup}", flush=True)
    if not python.is_file():
        if uv:
            run([uv, "venv", "--python", "3.11", str(root)])
        else:
            run([sys.executable, "-m", "venv", str(root)])
    packages = {"qwen": QWEN_PACKAGES, "whisper": WHISPER_PACKAGES, "diar": DIAR_PACKAGES,
                "download": ("yt-dlp>=2025.1.0",)}[engine]
    if uv:
        cmd = [uv, "pip", "install", "--python", str(python)]
        if torch_packages and sys.platform in ("win32", "linux"):
            cmd.extend(["--torch-backend", "cu124" if cuda else "cpu"])
        if repair:
            cmd.append("--reinstall")
        run([*cmd, *packages])
    else:
        if subprocess.run([str(python), "-B", "-c", "import pip"], capture_output=True,
                          env=env, timeout=30).returncode:
            run([str(python), "-m", "ensurepip", "--upgrade"])
        cmd = [str(python), "-m", "pip", "install"]
        if repair and not clean_pip:
            cmd.append("--force-reinstall")
        if torch_packages and sys.platform in ("win32", "linux"):
            backend = "cu124" if cuda else "cpu"
            run([*cmd, *packages[:torch_packages], "--index-url", f"https://download.pytorch.org/whl/{backend}"])
            packages = packages[torch_packages:]
        run([*cmd, *packages])
    return python


def ensure_managed(engine, probe):
    """Repair a failed managed interpreter once; never repair external environments."""
    python = managed_python(engine)
    exists = python.is_file()
    try:
        info = probe(python) if exists else None
    except (OSError, subprocess.TimeoutExpired):
        info = None
    if not info:
        python = install(engine, False, repair=exists)
        info = probe(python)
        if not info:
            raise RuntimeError(f"{engine} 依赖不可用")
    return python, info


def _run_torch(engine, override, args, video, output, options):
    custom = os.environ.get(override)
    python = Path(custom).expanduser() if custom else managed_python(engine)
    cuda_build = (args.device == "cuda" or (engine == "qwen" and args.device != "cpu")
                  or bool(shutil.which("nvidia-smi")))
    installed = False
    exists = python.is_file()
    if custom and not exists:
        raise FileNotFoundError(f"{override} 不可用：{python}")
    if not custom and (not exists or not _can_start(python)):
        if engine == "qwen" and args.engine == "auto" and not shutil.which("nvidia-smi"):
            raise RuntimeError("未发现 NVIDIA 环境")
        python = install(engine, cuda_build, repair=exists)
        installed = True
    env = runtime_env()
    script = Path(__file__).with_name(f"{engine}_backend.py")
    cmd = [str(python), "-B", str(script), str(video), str(output),
           "--model-dir", str(Path(args.model_dir or MODELS).expanduser().resolve()), *options]
    try:
        status = subprocess.run(cmd, env=env).returncode
    except OSError:
        if custom or installed:
            raise
        status = 78
    if status == 78 and not (custom or installed):
        install(engine, cuda_build, repair=True)
        status = subprocess.run(cmd, env=env).returncode
    if engine == "qwen" and args.diarize and status == BAD_ACTIVITY:
        raise ActivityError("说话人时间轴不可用")
    if engine == "qwen" and status == 42:
        raise RuntimeError("自动检测为非中文")
    if status or not output.is_file() or not output.stat().st_size:
        task = "Qwen3-ASR 转写" if engine == "qwen" else "Nemotron 说话人分段"
        raise RuntimeError(f"{task}失败（退出码 {status}）")


def run_diarization(args, video, activity):
    _run_torch("diar", DIAR_PYTHON, args, video, activity, ["--device", args.device])


def run_qwen(args, video, output, duration):
    options = ["--duration", str(duration), "--language", args.language,
               "--device", "cpu" if args.device == "cpu" else "cuda",
               "--batch-size", str(args.qwen_batch_size)]
    if args.diarize:
        options.extend(["--activity", str(output.with_suffix(".activity.npy"))])
    _run_torch("qwen", QWEN_PYTHON, args, video, output, options)
