"""Offline routing, timing and file-safety regressions. No models required."""

import errno
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

import asr_runtime
import batch_transcribe
import download
import qwen_backend
import transcribe
import whisper_backend


def args(*options):
    return transcribe.build_parser().parse_args(["example.wav", *options])


class RoutingTests(unittest.TestCase):
    def test_language_and_backwards_compatibility(self):
        for lang in ("zh", "ZH-CN", "zh_TW", "auto", ""):
            self.assertEqual(transcribe.select_engine(args("-l", lang)), "qwen")
        for opts in (("-l", "en"), ("--engine", "whisper"), ("-m", "turbo"),
                     ("-m", "large-v3"), ("--compute-type", "int8"),
                     ("--no-vad",), ("--beam-size", "3"), ("-d", "cpu")):
            self.assertEqual(transcribe.select_engine(args(*opts)), "whisper")
        empty = args("--model=", "--language=", "--device=", "--engine=", "--model-dir=")
        self.assertEqual(transcribe.select_engine(empty), "qwen")
        self.assertEqual(transcribe.select_engine(args("--engine", "qwen", "-d", "cpu")), "qwen")
        for opts in (("-m", "tiny"), ("-l", "en"), ("--qwen-batch-size", "-1")):
            with self.assertRaises(ValueError):
                transcribe.select_engine(args("--engine", "qwen", *opts))

    def test_batch_uses_same_default_and_distinct_paths(self):
        ns = batch_transcribe.build_parser().parse_args(["media", "-l", "zh"])
        self.assertEqual(transcribe.select_engine(ns), "qwen")
        paths = list(map(Path, ["a.mp4", "a.m4a", "b.mkv"]))
        self.assertEqual(batch_transcribe.output_paths(paths),
                         list(map(Path, ["a.mp4.srt", "a.m4a.srt", "b.srt"])))
        with self.assertRaises(ValueError):
            batch_transcribe.output_paths(paths + [Path("a.mp4.mkv")])

    def test_skip_discovery(self):
        with patch.dict(os.environ, {"VIDEO_TO_SRT_SKIP_DISCOVERY": "1"}), \
                patch.object(whisper_backend, "_probe_venv_python", return_value=None), \
                patch.object(whisper_backend, "_iter_candidate_venvs") as scan:
            self.assertIsNone(whisper_backend.find_best_whisper_env()["info"])
            scan.assert_not_called()
        self.assertEqual(whisper_backend.resolve_device("auto", {
            "whisper_gpu_load_ok": None, "ctranslate2_cuda": True}), "cuda")

    def test_current_venv_reuses_adjacent_model(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            model = project / "models" / "turbo"
            model.mkdir(parents=True)
            with patch.dict(os.environ, {"VIDEO_TO_SRT_SKIP_DISCOVERY": "1"}), \
                    patch.object(sys, "prefix", str(project / ".venv")), \
                    patch.object(whisper_backend, "_probe_venv_python", return_value={"ok": True}):
                env = whisper_backend.find_best_whisper_env()
                discover = whisper_backend._discover_venv_models
                self.assertIsNone(discover(env["venv"]))
                for filename in ("model.bin", "config.json", "tokenizer.json"):
                    (model / filename).write_bytes(b"test")
                self.assertEqual(discover(env["venv"]), model.parent.resolve())
                self.assertIsNone(discover(env["venv"], "large-v3"))
                (model / "model.bin").write_bytes(b"")
                self.assertIsNone(discover(env["venv"]))

    def test_whisper_probe_disables_bytecode(self):
        with patch.object(whisper_backend.subprocess, "run") as run:
            whisper_backend._probe_venv_python(Path(sys.executable))
            self.assertIn("-B", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["env"]["PYTHONDONTWRITEBYTECODE"], "1")

    def test_offline_flags(self):
        for flag in ("1", "on", "TRUE", " yes "):
            with patch.dict(os.environ, {"HF_HUB_OFFLINE": flag}):
                self.assertTrue(asr_runtime.offline())
                self.assertEqual(asr_runtime.runtime_env()["HF_HUB_OFFLINE"], "1")
                with self.assertRaises(RuntimeError):
                    asr_runtime.install("qwen", True)
        for flag in ("", "0", "False", "no"):
            with patch.dict(os.environ, {"HF_HUB_OFFLINE": flag}):
                self.assertFalse(asr_runtime.offline())

    def test_pip_qwen_repair_rebuilds_only_managed_env(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(asr_runtime, "HOME", Path(temp)), \
                patch.dict(os.environ, {"HF_HUB_OFFLINE": "0"}), \
                patch.object(asr_runtime, "_can_start", return_value=True), \
                patch.object(asr_runtime.shutil, "which", return_value=None), \
                patch.object(asr_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            exe = asr_runtime.managed_python("qwen")
            exe.parent.mkdir(parents=True)
            exe.touch()
            (exe.parent.parent / "pyvenv.cfg").touch()
            asr_runtime.install("qwen", True, repair=True)
            old, = Path(temp).glob("qwen-venv.broken-*")
            self.assertTrue((old / "pyvenv.cfg").is_file())
            self.assertEqual(run.call_args_list[0].args[0][-2:], ["venv", str(exe.parent.parent)])
            self.assertNotIn("--force-reinstall", run.call_args.args[0])
            self.assertIn("qwen-asr==0.0.6", run.call_args.args[0])

    def test_broken_managed_python_retained(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(asr_runtime, "HOME", Path(temp)), \
                patch.dict(os.environ, {"HF_HUB_OFFLINE": "0"}), \
                patch.object(asr_runtime, "_can_start", return_value=False), \
                patch.object(asr_runtime.shutil, "which", return_value="uv"), \
                patch.object(asr_runtime.subprocess, "run") as run:
            exe = asr_runtime.managed_python("qwen")
            exe.parent.mkdir(parents=True)
            exe.touch()
            (exe.parent.parent / "pyvenv.cfg").touch()
            with patch.dict(os.environ, {"HF_HUB_OFFLINE": "1"}):
                with self.assertRaises(RuntimeError):
                    asr_runtime.install("qwen", True, repair=True)
                self.assertTrue(exe.exists())
                run.assert_not_called()
            asr_runtime.install("qwen", True, repair=True)
            old, = Path(temp).glob("qwen-venv.broken-*")
            self.assertTrue((old / "pyvenv.cfg").is_file())
            self.assertIn("venv", run.call_args_list[0].args[0])

    def test_qwen_interpreter_repair_limited_to_once(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(asr_runtime, "HOME", Path(temp)), \
                patch.dict(os.environ, {asr_runtime.QWEN_PYTHON: ""}), \
                patch.object(asr_runtime, "_can_start", return_value=False), \
                patch.object(asr_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=78)):
            exe = asr_runtime.managed_python("qwen")
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.object(asr_runtime, "install", return_value=exe) as install:
                with self.assertRaises(RuntimeError):
                    asr_runtime.run_qwen(args("--engine", "qwen"), Path("clip"), Path(temp)/"out", 5)
                install.assert_called_once_with("qwen", True, repair=True)

    def test_managed_repair_once(self):
        for name in ("whisper", "download"):
            with tempfile.TemporaryDirectory() as temp, patch.object(asr_runtime, "HOME", Path(temp)):
                exe = asr_runtime.managed_python(name)
                exe.parent.mkdir(parents=True)
                exe.touch()
                results = iter([False, True])
                with patch.object(asr_runtime, "install", return_value=exe) as install:
                    self.assertEqual(asr_runtime.ensure_managed(name, lambda _: next(results)), (exe, True))
                    install.assert_called_once_with(name, False, repair=True)
                with patch.object(asr_runtime, "install", return_value=exe) as install:
                    with self.assertRaises(RuntimeError):
                        asr_runtime.ensure_managed(name, lambda _: False)
                    install.assert_called_once_with(name, False, repair=True)

    def test_empty_output_never_counts_as_completed(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(sys, "argv", ["batch_transcribe.py", temp]):
            (Path(temp) / "clip.mp4").touch()
            (Path(temp) / "clip.srt").touch()
            self.assertEqual(batch_transcribe.main(), 1)

    def test_no_speech_is_not_a_gpu_error(self):
        env = {"venv": Path("venv"), "python": Path(sys.executable),
               "info": {"whisper_gpu_load_ok": True}}
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(whisper_backend, "find_best_whisper_env", return_value=env), \
                patch.object(whisper_backend, "setup_cudnn8_paths"), \
                patch.object(whisper_backend, "_prepare_env_paths"), \
                patch.object(whisper_backend.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            with self.assertRaisesRegex(RuntimeError, "未识别到语音"):
                whisper_backend.run_whisper(args(), Path("clip"), Path(temp)/"missing.srt", 10)
            run.assert_called_once()

    def test_custom_python_is_never_modified(self):
        with patch.dict(os.environ, {asr_runtime.QWEN_PYTHON: sys.executable}), \
                patch.object(asr_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=78)), \
                patch.object(asr_runtime, "install") as install:
            with self.assertRaises(RuntimeError):
                asr_runtime.run_qwen(args("-l", "zh"), Path("m"), Path("s"), 5)
            install.assert_not_called()

    def test_audio_only(self):
        opts = download.platform_args("https://www.bilibili.com/video/example", "auto", True)
        self.assertEqual(opts, ["-f", "ba[ext=m4a]/ba/b"])
        self.assertEqual(download.platform_args("https://example.org/?q=bilibili.com", "auto"), [])


class TimingTests(unittest.TestCase):
    def test_restore_punctuation_and_acronyms(self):
        stamps = [SimpleNamespace(text=t, start_time=i * .4, end_time=(i + 1) * .4)
                  for i, t in enumerate(("中", "文", "AI", "20", "好", "吗", "好"))]
        cues = qwen_backend.aligned_cues("中文 AI 2.0 好吗？好！", stamps, 2.8)
        self.assertEqual([c[2] for c in cues], ["中文 AI 2.0 好吗？", "好！"])
        self.assertLessEqual(cues[0][1], cues[1][0])
        self.assertLessEqual(cues[-1][1], 2.8)
        with self.assertRaises(ValueError):
            qwen_backend.aligned_cues("缺字", stamps, 2.8)
        self.assertEqual(qwen_backend.aligned_cues("", None, 5), [])

    def test_inside_sustained_vowel(self):
        stamps = [SimpleNamespace(text="好", start_time=0, end_time=2.8),
                  SimpleNamespace(text="的", start_time=2.8, end_time=3.1)]
        self.assertEqual(qwen_backend.aligned_cues("好的", stamps, 4)[0][2], "好的")

    def test_music_tail_and_cross_chunk_fragment(self):
        stamps = [SimpleNamespace(text="谢", start_time=0, end_time=.3),
                  SimpleNamespace(text="谢", start_time=.3, end_time=11)]
        cues = qwen_backend.aligned_cues("谢谢。", stamps, 20)
        self.assertEqual(len(cues), 1)
        self.assertLess(cues[0][1], 2.1)
        self.assertEqual(qwen_backend.coalesce([(0, 320, "如"), (350, 3100, "今很好。")]),
                         [(0, 3100, "如今很好。")])
        self.assertEqual(len(qwen_backend.coalesce([(0, 320, "如"), (3000, 5000, "今")])), 2)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.input = Path(root.name) / "测试 input.wav"
        self.input.write_bytes(b"media")
        self.output = self.input.with_suffix(".srt")

    def request(self, *options):
        ns = args("-l", "zh", *options)
        ns.video = self.input
        with patch.object(transcribe, "get_duration", return_value=1.0):
            return transcribe.transcribe(ns)

    def test_no_overwrite_even_with_force_on_source(self):
        self.output.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.request()
        with self.assertRaises(ValueError):
            self.request("-f", "-o", str(self.input))
        self.assertEqual(self.input.read_bytes(), b"media")
        self.assertEqual(self.output.read_bytes(), b"existing")

    @staticmethod
    def broken(args, media, dst, duration):
        dst.write_bytes(b"partial")
        raise RuntimeError("simulated backend failure")

    def test_strict_and_double_failure_preserve_target(self):
        self.output.write_bytes(b"existing")
        with patch.object(asr_runtime, "run_qwen", side_effect=self.broken), \
                patch.object(whisper_backend, "run_whisper", side_effect=self.broken) as fallback:
            with self.assertRaises(RuntimeError):
                self.request("-f", "--engine", "qwen")
            fallback.assert_not_called()
            with self.assertRaises(RuntimeError):
                self.request("-f")
            fallback.assert_called_once()
        self.assertEqual(self.output.read_bytes(), b"existing")
        self.assertFalse(list(self.input.parent.glob(".video-to-srt-*")))

    def test_auto_recovers_once(self):
        def fallback(args, media, dst, duration):
            self.assertFalse(dst.exists())
            dst.write_bytes(b"complete")
        with patch.object(asr_runtime, "run_qwen", side_effect=self.broken), \
                patch.object(whisper_backend, "run_whisper", side_effect=fallback) as worker:
            self.assertEqual(self.request(), self.output)
            worker.assert_called_once()
        self.assertEqual(self.output.read_bytes(), b"complete")

    def test_posix_volume_without_links(self):
        with patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "no links")):
            with self.output.open("xb") as f:
                f.write(b"other writer")
            with self.assertRaises(FileExistsError):
                transcribe.publish_posix(self.input, self.output)
            self.assertEqual(self.output.read_bytes(), b"other writer")
            self.output.unlink()
            if os.name == "posix":
                transcribe.publish_posix(self.input, self.output)
                self.assertEqual(self.output.read_bytes(), b"media")


if __name__ == "__main__":
    unittest.main()
