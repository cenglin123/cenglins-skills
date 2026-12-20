import argparse
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import asr_runtime
import speaker_labels

ENV_VAR = "VIDEO_TO_SRT_VENV"
DEFAULT_MODEL = "turbo"


def setup_cuda_dll_paths():
    """添加当前环境 nvidia 子包中的 CUDA DLL 路径（cudnn/cublas）。"""
    if sys.platform != "win32":
        return
    try:
        site_path = sysconfig.get_path("purelib")
        nvidia_path = Path(site_path) / "nvidia"
        if not nvidia_path.exists():
            return
        cuda_paths = []
        for subdir in ["cudnn", "cublas"]:
            bin_path = nvidia_path / subdir / "bin"
            if bin_path.exists():
                cuda_paths.append(str(bin_path))
        for path in cuda_paths:
            try:
                os.add_dll_directory(path)
            except (OSError, AttributeError):
                pass
            if path not in os.environ.get("PATH", ""):
                os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


def setup_cudnn8_paths():
    """ctranslate2 <=4.3 依赖 cuDNN 8；部分环境 pip 装的 nvidia 子包只带 cuDNN 9，
    GPU 卷积时会卡死并只打一行 "Could not locate cudnn_ops_infer64_8.dll"。

    这里从已知系统路径探测 cuDNN 8 并 prepend 到 PATH，保证 8.x 优先于 9.x。
    """
    if sys.platform != "win32":
        return
    candidates = [
        r"C:\Program Files\NVIDIA Corporation\NVIDIA Canvas",
        r"C:\Program Files\NVIDIA\CUDNN\v8.9\bin",
        r"C:\Program Files\NVIDIA\CUDNN\v8.8\bin",
        r"C:\Program Files\NVIDIA\CUDNN\v8.7\bin",
        r"C:\Program Files\NVIDIA\CUDNN\v8.6\bin",
        r"C:\Program Files\NVIDIA\CUDNN\v8.5\bin",
    ]
    found = []
    for p in candidates:
        d = Path(p)
        if d.is_dir() and (d / "cudnn_ops_infer64_8.dll").exists():
            found.append(str(d))
    if not found:
        return
    for d in found:
        cur = os.environ.get("PATH", "")
        if d not in cur.split(os.pathsep):
            # prepend：让 cudnn 8 在 PATH 上位于 cudnn 9 之前
            os.environ["PATH"] = d + os.pathsep + cur
        try:
            os.add_dll_directory(d)
        except (OSError, AttributeError):
            pass
    print(f"[video-to-srt] 已加入 cuDNN 8 路径 (ctranslate2 <=4.3 兼容): {found[0]}")


def _get_venv_python(venv_path: Path) -> Path | None:
    if sys.platform == "win32":
        python = venv_path / "Scripts" / "python.exe"
    else:
        python = venv_path / "bin" / "python"
    if python.exists():
        return python
    return None


def _probe_venv_python(python_exe: Path) -> dict | None:
    """探测环境是否可用，并尝试实际加载 tiny 模型验证 CUDA/cuDNN 真可用。"""
    code = (
        "import json, sys, sysconfig, pathlib, os\n"
        "from pathlib import Path\n"
        "site = Path(sysconfig.get_path('purelib'))\n"
        "nvidia_dll_dirs = []\n"
        "nvidia = site / 'nvidia'\n"
        "if nvidia.exists():\n"
        "    for p in nvidia.rglob('bin'):\n"
        "        if any(p.glob('*.dll')) or any(p.glob('*.so*')):\n"
        "            nvidia_dll_dirs.append(str(p))\n"
        "            os.environ['PATH'] = str(p) + os.pathsep + os.environ.get('PATH', '')\n"
        "            try:\n"
        "                os.add_dll_directory(str(p))\n"
        "            except Exception:\n"
        "                pass\n"
        "res = {'faster_whisper': False, 'torch_cuda': False, 'ctranslate2_cuda': False, 'nvidia_dll_dirs': nvidia_dll_dirs, 'site_path': str(site), 'whisper_gpu_load_ok': False}\n"
        "try:\n"
        "    import faster_whisper\n"
        "    res['faster_whisper'] = True\n"
        "    res['faster_whisper_version'] = getattr(faster_whisper, '__version__', 'unknown')\n"
        "except Exception as e:\n"
        "    res['faster_whisper_error'] = str(e)\n"
        "try:\n"
        "    import torch\n"
        "    res['torch_cuda'] = torch.cuda.is_available()\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    import ctranslate2\n"
        "    res['ctranslate2_cuda'] = getattr(ctranslate2, 'get_cuda_device_count', lambda: 0)() > 0\n"
        "    res['ctranslate2_version'] = getattr(ctranslate2, '__version__', 'unknown')\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    import faster_whisper\n"
        "    from faster_whisper import WhisperModel\n"
        "    if res.get('torch_cuda') or res.get('ctranslate2_cuda'):\n"
        "        model = WhisperModel('tiny', device='cuda', compute_type='float16', local_files_only=True)\n"
        "        next(model.transcribe(__import__('numpy').zeros(16000,dtype='float32'), language='zh')[0], None)\n"
        "        res['whisper_gpu_load_ok'] = True\n"
        "except (OSError, ValueError) as e:\n"
        "    res['whisper_gpu_load_ok'] = None\n"
        "    res['whisper_gpu_load_error'] = str(e)\n"
        "except Exception as e:\n"
        "    res['whisper_gpu_load_error'] = str(e)\n"
        "print(json.dumps(res))\n"
    )
    try:
        proc = subprocess.run(
            [str(python_exe), "-B", "-c", code],
            env=asr_runtime.runtime_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        if proc.returncode != 0:
            return None
        lines = [line for line in proc.stdout.strip().splitlines() if line]
        if not lines:
            return None
        data = json.loads(lines[-1])
        if not data.get("faster_whisper"):
            return None
        return data
    except Exception:
        return None


def _is_gpu_capable(info: dict) -> bool:
    """When tiny is not cached, let the isolated real model try CUDA."""
    ok = info.get("whisper_gpu_load_ok")
    return bool(info.get("ctranslate2_cuda")) if ok is None else bool(ok)


def _scan_for_venvs(root: Path, max_depth: int = 3):
    names = {".venv", "venv", "env"}
    try:
        for dirpath, dirnames, _ in os.walk(root):
            depth = dirpath.count(os.sep) - str(root).count(os.sep)
            if depth >= max_depth:
                del dirnames[:]
                continue
            for name in list(dirnames):
                if name in names:
                    yield Path(dirpath) / name
                    dirnames.remove(name)
    except Exception:
        return


def _iter_candidate_venvs():
    seen = set()
    candidates = []

    def add_path(path: Path):
        try:
            resolved = path.resolve(strict=False)
            if resolved in seen:
                return
            seen.add(resolved)
            if resolved.exists():
                candidates.append(resolved)
        except Exception:
            return

    env_override = os.environ.get(ENV_VAR)
    if env_override:
        add_path(Path(env_override))

    fixed = [
        Path("C:/Project/faster-whisper/whisper-srt/.venv"),
        Path("C:/Project/faster-whisper/whisper-srt/venv"),
        asr_runtime.HOME / "whisper-venv",
        Path.cwd() / ".venv",
        Path.cwd() / "venv",
        Path.home() / ".venvs" / "faster-whisper",
    ]
    for p in fixed:
        add_path(p)

    project_root = Path("C:/Project")
    if project_root.exists():
        for venv in _scan_for_venvs(project_root, max_depth=3):
            add_path(venv)

    try:
        for proj in Path.home().glob("Project*"):
            if proj.is_dir():
                for venv in _scan_for_venvs(proj, max_depth=3):
                    add_path(venv)
    except Exception:
        pass

    yield from candidates


def _model_folder(root: Path, name: str) -> Path:
    # Only model IDs are cached. Existing explicit local paths bypass this helper.
    key = name.replace("/", "--")
    if not key or key in (".", "..") or "\\" in key or ":" in key:
        raise ValueError(f"无效 Whisper 模型名或目录不存在：{name}")
    return root / key


def _complete_model(folder: Path) -> bool:
    try:
        return all((folder / f).is_file() and (folder / f).stat().st_size > 0
                   for f in ("model.bin", "config.json", "tokenizer.json"))
    except OSError:
        return False


def _discover_venv_models(venv_path: Path, name: str = DEFAULT_MODEL) -> Path | None:
    """Read an adjacent cache only when the requested model is present."""
    candidates = []
    if venv_path.name.lower() in {".venv", "venv", "env"}:
        candidates.append(venv_path.parent / "models")
    candidates.extend([
        venv_path / "models",
        venv_path.parent / "models",
    ])
    for p in candidates:
        try:
            if _complete_model(_model_folder(p, name)):
                return p.resolve()
        except Exception:
            pass
    return None


def current_env():
    python = Path(sys.executable)
    return {"venv": Path(sys.prefix), "python": python, "info": _probe_venv_python(python)}


def find_best_whisper_env():
    env_override = os.environ.get(ENV_VAR)
    if os.environ.get("VIDEO_TO_SRT_SKIP_DISCOVERY") == "1":
        return current_env()
    if env_override:
        venv = Path(env_override).expanduser()
        py = _get_venv_python(venv)
        if py:
            info = _probe_venv_python(py)
            if info:
                return {"venv": venv, "python": py, "info": info}
        print(f"[video-to-srt] {env_override} 不可用，尝试当前解释器")
        return current_env()

    best_cpu = None
    for venv in _iter_candidate_venvs():
        python = _get_venv_python(venv)
        if python is None:
            continue
        info = _probe_venv_python(python)
        if info is None:
            continue
        entry = {"venv": venv, "python": python, "info": info}
        if _is_gpu_capable(info):
            return entry
        if best_cpu is None:
            best_cpu = entry

    return best_cpu or current_env()


def _prepare_env_paths(env: dict):
    for d in (env.get("info") or {}).get("nvidia_dll_dirs", []):
        p = Path(d)
        if not p.exists():
            continue
        try:
            os.add_dll_directory(str(p))
        except (OSError, AttributeError):
            pass
        if str(p) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = str(p) + os.pathsep + os.environ.get("PATH", "")

    scripts_dir = env["venv"] / ("Scripts" if sys.platform == "win32" else "bin")
    if scripts_dir.exists() and str(scripts_dir) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(scripts_dir) + os.pathsep + os.environ.get("PATH", "")


def run_whisper(args, video, output, duration):
    setup_cudnn8_paths()
    env = find_best_whisper_env()
    if not env["info"]:
        python, info = asr_runtime.ensure_managed("whisper", _probe_venv_python)
        env = {"venv": python.parent.parent, "python": python, "info": info}
    _prepare_env_paths(env)
    name = args.model or DEFAULT_MODEL
    root = args.model_dir or asr_runtime.MODELS
    if not args.model_dir and not Path(name).expanduser().is_dir():
        adjacent = _discover_venv_models(env["venv"], name)
        if adjacent:
            # Pass the complete path as a local model, never a download destination.
            name = str(_model_folder(adjacent, name))
    device = resolve_device(args.device, env["info"])
    payload = dict(vars(args), video=str(video), output=str(output), duration=duration,
                   model_dir=str(root), model=name, device=device)
    print(f"[video-to-srt] Whisper 环境：{env['python']}", flush=True)
    # CTranslate2 can terminate the process on missing GPU DLLs. A subprocess
    # lets us catch native failures as well as errors during lazy iteration.
    child_env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for attempt in range(2):
        status = subprocess.run([str(env["python"]), "-B", str(Path(__file__).resolve())],
                                input=json.dumps(payload).encode(), env=child_env).returncode
        if status == 0:
            if not output.is_file() or not output.stat().st_size:
                raise RuntimeError("Whisper 未识别到语音，未生成字幕")
            return
        if args.diarize and status == asr_runtime.BAD_ACTIVITY:
            raise speaker_labels.ActivityError("说话人时间轴不可用")
        if attempt or device != "cuda":
            raise RuntimeError(f"Whisper 转写失败（退出码 {status}）")
        print("Whisper GPU 转写失败，回退 CPU int8", file=sys.stderr, flush=True)
        output.unlink(missing_ok=True)
        payload.update(device="cpu", compute_type="int8")


def resolve_device(requested: str, info: dict | None = None) -> str:
    if requested != "auto":
        return requested
    # 环境探测里已经实际加载过 tiny 模型时，以它为准
    if info is not None and "whisper_gpu_load_ok" in info:
        return "cuda" if _is_gpu_capable(info) else "cpu"
    try:
        import ctranslate2

        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:
        return "cpu"


def download_model(model_name: str, model_dir: Path) -> str:
    local_dir = _model_folder(model_dir, model_name)
    if _complete_model(local_dir):
        print(f"模型已存在：{local_dir}")
        return str(local_dir)
    if asr_runtime.offline():
        raise RuntimeError(f"离线模式缺少完整 Whisper 模型：{local_dir}")
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "缺少 huggingface_hub；请在项目虚拟环境中安装 requirements.txt"
        ) from exc
    model_mapping = {
        "tiny": "Systran/faster-whisper-tiny",
        "base": "Systran/faster-whisper-base",
        "small": "Systran/faster-whisper-small",
        "medium": "Systran/faster-whisper-medium",
        "large-v1": "Systran/faster-whisper-large-v1",
        "large-v2": "Systran/faster-whisper-large-v2",
        "large-v3": "Systran/faster-whisper-large-v3",
        "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    }
    repo_id = model_mapping.get(model_name, model_name)
    print(f"下载模型：{repo_id}")
    local_dir.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id, local_dir=str(local_dir))
    print(f"模型下载完成：{local_dir}")
    return str(local_dir)


def transcribe(args: argparse.Namespace) -> Path:
    try:
        from faster_whisper import WhisperModel
        from tqdm import tqdm
    except ImportError as exc:
        raise RuntimeError(
            "缺少转写依赖；请在项目虚拟环境中安装 requirements.txt"
        ) from exc

    from transcribe import format_timestamp
    setup_cuda_dll_paths()
    video, output = Path(args.video), Path(args.output)
    activity = None
    if args.diarize:
        print("[video-to-srt] Whisper 按整条字幕标注主要说话人，条内不拆分", flush=True)
        activity = speaker_labels.load_activity(output.with_suffix(".activity.npy"))
    duration, device = args.duration, args.device
    compute_type = args.compute_type or ("float16" if device == "cuda" else "int8")
    model_dir = Path(args.model_dir).expanduser().resolve()

    # --model 既可以是模型名，也可以是已下载的本地模型目录
    if Path(args.model).expanduser().is_dir():
        model_ref = str(Path(args.model).expanduser().resolve())
        print(f"模型已存在：{model_ref}")
    else:
        model_ref = download_model(args.model, model_dir)

    print(f"模型：{args.model}；设备：{device}；计算类型：{compute_type}", flush=True)
    model = WhisperModel(model_ref, device=device, compute_type=compute_type)
    language = None if args.language in (None, "", "auto") else args.language
    segments, info = model.transcribe(
        str(video),
        language=language,
        beam_size=args.beam_size or 5,
        vad_filter=not args.no_vad,
        word_timestamps=False,
    )
    print(f"检测语言：{info.language}（置信度 {info.language_probability:.1%}）")

    index = last_ms = next_report = 0
    interactive = sys.stderr.isatty()
    with output.open("w", encoding="utf-8", newline="\n") as handle, \
            tqdm(total=duration, unit="s", desc="转写进度", disable=not interactive) as progress:
        for segment in segments:
            text = " ".join(segment.text.split())
            start_ms = max(last_ms, round(segment.start * 1000))
            end_ms = min(round(segment.end * 1000), round(duration * 1000))
            if not text or end_ms <= start_ms:
                continue
            if activity is not None:
                text = speaker_labels.tag(activity, start_ms / 1000, end_ms / 1000) + text
            index += 1
            last_ms = end_ms
            handle.write(f"{index}\n{format_timestamp(start_ms / 1000)} --> "
                         f"{format_timestamp(end_ms / 1000)}\n{text}\n\n")
            progress.update(end_ms / 1000 - progress.n)
            percent = int(end_ms / (duration * 10))
            if not interactive and percent >= next_report:
                print(f"Whisper 进度：{format_timestamp(end_ms / 1000)} ({percent}%)", flush=True)
                next_report = (percent // 5 + 1) * 5
    return output


if __name__ == "__main__":
    try:
        transcribe(argparse.Namespace(**json.load(sys.stdin)))
    except speaker_labels.ActivityError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(asr_runtime.BAD_ACTIVITY)
