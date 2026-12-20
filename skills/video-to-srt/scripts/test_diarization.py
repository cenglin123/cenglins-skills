"""Offline tests for diarization and labelled SRT. No model or media downloads."""

import io
import os
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

import asr_runtime
import batch_transcribe
import diar_backend
import qwen_backend
import speaker_labels as labels
import transcribe
import whisper_backend

try:
    import numpy as np
except ImportError:
    np = None


class RouteTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.video = Path(root.name) / "访谈 1.wav"
        self.video.write_bytes(b"test")
        self.target = self.video.with_suffix(".speakers.srt")
        self.args = transcribe.build_parser().parse_args([str(self.video), "-l", "zh", "--diarize"])

    def test_paths_and_engines(self):
        self.assertEqual(transcribe.select_engine(self.args), "qwen")
        plain = self.video.with_suffix(".srt")
        self.assertEqual(transcribe.subtitle_path(self.video), plain)
        self.assertEqual(transcribe.subtitle_path(self.video, True), self.target)
        self.assertFalse(transcribe.build_parser().parse_args(["a"]).diarize)
        batch = batch_transcribe.build_parser().parse_args(["batch", "--diarize", "-d", "cpu"])
        self.assertTrue(batch.diarize)
        self.assertEqual(transcribe.select_engine(batch), "whisper")
        files = list(map(Path, ["a.mp4", "a.mp3", "b.wav"]))
        self.assertEqual(batch_transcribe.output_paths(files, True),
                         list(map(Path, ["a.mp4.speakers.srt", "a.mp3.speakers.srt", "b.speakers.srt"])))

    def test_fallback_keeps_activity(self):
        def track(args, media, path):
            path.write_bytes(b"timeline")

        def fallback(args, media, path, duration):
            self.assertTrue(args.diarize)
            self.assertEqual(path.with_suffix(".activity.npy").read_bytes(), b"timeline")
            path.write_bytes(b"labelled")

        plain = self.video.with_suffix(".srt")
        plain.write_bytes(b"plain")
        with patch.object(transcribe, "get_duration", return_value=2), \
                patch.object(asr_runtime, "run_diarization", side_effect=track) as worker, \
                patch.object(asr_runtime, "run_qwen", side_effect=RuntimeError("failed")), \
                patch.object(whisper_backend, "run_whisper", side_effect=fallback):
            transcribe.transcribe(self.args)
            worker.assert_called_once()
        self.assertEqual(plain.read_bytes(), b"plain")
        self.assertEqual(self.target.read_bytes(), b"labelled")
        self.assertFalse(list(self.target.parent.glob(".video-to-srt-*")))

    def test_no_fallback_or_publish_if_diarization_fails(self):
        self.target.write_bytes(b"existing")
        self.args.force = True
        with patch.object(transcribe, "get_duration", return_value=2), \
                patch.object(asr_runtime, "run_diarization", side_effect=RuntimeError("failed")), \
                patch.object(asr_runtime, "run_qwen") as qwen, \
                patch.object(whisper_backend, "run_whisper") as whisper:
            with self.assertRaises(RuntimeError):
                transcribe.transcribe(self.args)
            qwen.assert_not_called()
            whisper.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"existing")
        self.assertFalse(list(self.target.parent.glob(".video-to-srt-*")))

    def test_broken_activity_is_not_a_gpu_or_asr_failure(self):
        self.args.video = str(self.video)
        self.args.device = "cuda"
        env = {"venv": Path("venv"), "python": Path(sys.executable), "info": {"ok": True}}
        with patch.dict(os.environ, {asr_runtime.QWEN_PYTHON: sys.executable}), \
                patch.object(whisper_backend, "find_best_whisper_env", return_value=env), \
                patch.object(whisper_backend, "setup_cudnn8_paths"), \
                patch.object(whisper_backend, "_prepare_env_paths"), \
                patch.object(transcribe, "get_duration", return_value=2), \
                patch.object(asr_runtime, "run_diarization"), \
                patch.object(asr_runtime.subprocess, "run",
                             return_value=SimpleNamespace(returncode=asr_runtime.BAD_ACTIVITY)) as run:
            for engine in ("auto", "whisper"):
                self.args.engine = engine
                run.reset_mock()
                with self.assertRaises(labels.ActivityError):
                    transcribe.transcribe(self.args)
                run.assert_called_once()
                self.assertFalse(self.target.exists())

    def test_external_python_never_repaired(self):
        with patch.dict(os.environ, {asr_runtime.DIAR_PYTHON: sys.executable}), \
                patch.object(asr_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=78)), \
                patch.object(asr_runtime, "install") as install:
            with self.assertRaises(RuntimeError):
                asr_runtime.run_diarization(self.args, self.video, self.target)
            install.assert_not_called()

    def test_managed_dependencies_repaired_once(self):
        with patch.dict(os.environ, {asr_runtime.DIAR_PYTHON: ""}), \
                patch.object(asr_runtime, "managed_python", return_value=Path(sys.executable)), \
                patch.object(asr_runtime, "_can_start", return_value=True), \
                patch.object(asr_runtime.subprocess, "run", return_value=SimpleNamespace(returncode=78)) as run, \
                patch.object(asr_runtime, "install") as install:
            with self.assertRaises(RuntimeError):
                asr_runtime.run_diarization(self.args, self.video, self.target)
            self.assertEqual(run.call_count, 2)
            install.assert_called_once()
            self.assertEqual(install.call_args.args[0], "diar")
            self.assertTrue(install.call_args.kwargs["repair"])

    def test_ordinary_qwen_needs_no_timeline(self):
        with patch.object(asr_runtime, "_run_torch") as worker:
            asr_runtime.run_qwen(self.args, self.video, self.target, 2)
            self.assertEqual(worker.call_args.args[-1][-2:],
                             ["--activity", str(self.target.with_suffix(".activity.npy"))])
            self.args.diarize = False
            asr_runtime.run_qwen(self.args, self.video, self.target, 2)
            self.assertNotIn("--activity", worker.call_args.args[-1])


class TimingTests(unittest.TestCase):
    def test_window_boundaries_at_10ms(self):
        for samples in [0, 1, 159, 160, 15999, 16000, 16001, 17600, 32000, 50161]:
            pcm = b"0123456789" * (samples // 5 + 1)
            pcm = pcm[:samples * 2]
            parts = list(diar_backend.audio_windows(io.BytesIO(pcm), seconds=1))
            self.assertEqual(sum(n for _, _, n in parts), (samples + 159) // 160)
            self.assertEqual(b"".join(data[320*k:320*(k+n)] for data, k, n in parts), pcm)
            for i, (_, k, _) in enumerate(parts):
                self.assertEqual(k, 10 if i else 0)

    def test_preserve_labels_across_chunks(self):
        cues = [(0, 330, "【说话人1】可"), (350, 1600, "【说话人1】以。"),
                (1600, 1830, "【说话人2】嗯。"), (1830, 3000, "【说话人2·重叠】继续。")]
        joined = qwen_backend.coalesce(cues, True)
        self.assertEqual([t for a, b, t in joined], ["【说话人1】可以。", "【说话人2】嗯。", "【说话人2·重叠】继续。"])
        self.assertEqual(joined[1][1] - joined[1][0], 450)
        self.assertTrue(all(b <= c for (_, b, _), (c, _, _) in zip(joined, joined[1:])))

    def test_short_replies_never_overlap(self):
        rng = random.Random(71)
        for _ in range(50):
            cues = []
            end = 0
            for i in range(60):
                start = end + rng.randint(0, 250)
                end = start + rng.randint(1, 3000)
                cues.append((start, end, i))
            last = 0
            for (a, b, t), (old_a, old_b, old_t) in zip(labels.pad_short(cues), cues):
                self.assertTrue(last <= a < b <= end)
                self.assertEqual(t, old_t)
                self.assertLessEqual(max(abs(a - old_a), abs(b - old_b)), 200)
                last = b


@unittest.skipIf(np is None, "Install NumPy or use the diarization environment for timeline tests")
class LabelTests(unittest.TestCase):
    def test_word_split_and_offset(self):
        x = np.zeros((400, 8), dtype=np.float32)
        x[:200, 7] = 1
        x[200:280, 0] = 1
        x[280:360, 1] = 1
        stamps = [SimpleNamespace(text=s, start_time=i * .4, end_time=(i + 1) * .4)
                  for i, s in enumerate(("好", "吗", "可", "以"))]
        rows = qwen_backend.aligned_cues("好吗？可以。", stamps, 2, x, 2)
        self.assertEqual([s for _, _, s in rows], ["【说话人1】好吗？", "【说话人2】可以。"])
        self.assertLessEqual(rows[0][1], rows[1][0])

    def test_zero_length_final_syllable(self):
        x = np.zeros((300, 8), dtype=np.float32)
        x[:80, 4] = 1
        x[180:280, 2] = 1
        spans = [(0, .4, "好"), (.4, .8, "多"), (1.8, 1.8, "了。"), (1.8, 2.8, "是。")]
        rows = labels.labeled_cues(spans, 3, x, 0, qwen_backend.group_spans)
        self.assertEqual([t for _, _, t in rows], ["【说话人5】好多了。", "【说话人3】是。"])
        self.assertEqual(labels.labeled_cues([], 3, x, 0, qwen_backend.group_spans), [])

    def test_overlap_unknown_and_end(self):
        x = np.zeros((200, 8), dtype=np.float32)
        x[:100, 7] = 1
        x[25:60, 2] = 1
        self.assertEqual(labels.tag(x, 0, 1), "【说话人8·重叠】")
        self.assertEqual(labels.tag(x, 0, .3), "【说话人8】")
        self.assertEqual(labels.tag(x, 1, 2), "【未确定】")
        self.assertEqual(labels.tag(x, 2, 2.1), "【未确定】")
        self.assertEqual(labels.assign_words([(2, 2, "好")], x, 0), [0])

    def test_corrupt_timeline_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "scores.npy"
            for contents in (b"", b"not an array"):
                p.write_bytes(contents)
                with self.assertRaises(labels.ActivityError):
                    labels.load_activity(p)
            for data in [np.zeros((0, 8)), np.zeros((5, 9)), np.zeros((5, 8), np.int32),
                         np.full((2, 8), np.nan, np.float32), np.full((1, 8), 1.1, np.float32)]:
                np.save(p, data)
                with self.assertRaises(ValueError):
                    labels.load_activity(p)
            np.save(p, np.zeros((3, 8), np.float32))
            self.assertEqual(labels.load_activity(p).shape, (3, 8))


if __name__ == "__main__":
    unittest.main()
