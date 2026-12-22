"""Offline Spark contract tests. Loopback only, no real credentials or models."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
import batch_transcribe
import spark_client as spark
import transcribe


def digest(data):
    return hashlib.sha256(data).hexdigest()


def cli(video, *options):
    return transcribe.build_parser().parse_args([str(video), "-l", "zh", "--backend", "spark", *options])


class Api(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle_request(self):
        case = self.server.case
        route = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        case.calls.append((self.command, route.path, body))
        if self.command == case.disconnect and case.drops:
            case.drops -= 1
            self.close_connection = True
            return
        if self.headers.get("Authorization") != "Bearer " + case.token:
            return self.send(401, {})
        if case.error:
            return self.send(case.error, {"error": case.token})
        if route.path == "/api/capabilities":
            if case.latch_after_submit and any(m == "POST" for m, _, _ in case.calls):
                return self.send(200, dict(case.caps, latched=True))
            return self.send(200, case.caps)
        if self.command == "POST" and route.path == "/api/jobs":
            case.query = {k: v[0] for k, v in parse_qs(route.query).items()}
            case.request_type = self.headers.get_content_type()
            case.job.setdefault("audio_sha256", digest(body))
            return self.send(case.submit_code, case.receipt)
        if route.path == "/api/jobs/test-1":
            if self.command == "DELETE":
                return self.send(case.cancel_code, case.cancel_receipt)
            if case.waits:
                case.waits -= 1
                return self.send(200, {"job_id": "test-1", "state": "running"})
            return self.send(200, case.job)
        if route.path == "/api/jobs/test-1/result":
            return self.send(200, case.result)
        return self.send(404, {})

    do_GET = do_POST = do_DELETE = handle_request

    def send(self, code, obj):
        is_srt = isinstance(obj, bytes)
        data = obj if is_srt else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", self.server.case.mime if is_srt else "application/json; charset=utf-8")
        if not is_srt or self.server.case.length is not None:
            self.send_header("Content-Length", str(len(data) + (self.server.case.length if is_srt else 0)))
        self.end_headers()
        self.wfile.write(data)


class SparkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.server.case = self
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media = self.root / "中文 test.wav"
        with wave.open(str(self.media), "wb") as f:
            f.setparams((2, 2, 8000, 0, "NONE", ""))
            f.writeframes(b"\1\0" * 16000)
        self.token = os.urandom(16).hex()
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/"
        env = patch.dict(os.environ, VIDEO_TO_SRT_SPARK_URL=self.url, VIDEO_TO_SRT_SPARK_TOKEN=self.token)
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.error = self.waits = 0
        self.disconnect = ""
        self.drops = 0
        self.latch_after_submit = False
        self.mime = "text/plain; charset=utf-8"
        self.length = 0
        self.cancel_code = 202
        self.cancel_receipt = dict(job_id="test-1", state="running", cancel_requested=True)
        self.caps = dict(api_version=1, accepting=True, maintenance=False, latched=False, config_errors=[],
                         engine_allowed=["qwen"], device="cuda", align=True, diarize=True,
                         max_duration_s=300, max_upload_mb=32)
        self.result = "1\n00:00:00,000 --> 00:00:01,000\n测试。\n".encode()
        self.submit_code = 202
        self.receipt = dict(job_id="test-1", state="queued", probe_ms=2.0)
        self.job = dict(job_id="test-1", state="done", engine_used="qwen", diarize=False, verified=True,
                        tree_empty=True, input_deleted=True, result_sha256=digest(self.result))

    def test_local_default_and_invalid_options(self):
        args = transcribe.build_parser().parse_args([str(self.media), "-l", "zh"])
        self.assertEqual(args.backend, "local")
        self.assertEqual(transcribe.select_engine(args), "qwen")
        for opts in [("-l", "en"), ("-l", "auto"), ("--engine", "whisper"), ("-m", "tiny"),
                     ("--device", "cpu"), ("--model-dir", "models"), ("--qwen-batch-size", "4"),
                     ("--request-id", "a/b"), ("--resume-job", "bad?"), ("--spark-timeout", "0")]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                transcribe.select_engine(cli(self.media, *opts))
        self.assertFalse(self.calls)

    def test_audio_only_and_idempotency(self):
        out = transcribe.transcribe(cli(self.media))
        self.assertEqual(out.read_bytes(), self.result)
        media, = [b for method, _, b in self.calls if method == "POST"]
        self.assertEqual(self.request_type, "application/octet-stream")
        with wave.open(io.BytesIO(media)) as f:
            self.assertEqual(f.getparams()[:4], (1, 2, 16000, 16000))
        key = digest(("video-to-srt/1\nzh\nqwen\n1\n0\n" + digest(media)).encode())
        self.assertEqual(self.query, dict(lang="zh", engine="qwen", diarize="0", batch="1", idem=key))
        self.submit_code = 200
        self.receipt.update(dedup=True, state="done")
        self.assertEqual(transcribe.transcribe(cli(self.media, "--force")), out)
        self.assertEqual(self.query["idem"], key)
        self.calls.clear()
        self.caps.update(maintenance=True, accepting=False)
        self.assertEqual(transcribe.transcribe(cli(self.media, "--resume-job", "test-1", "--force")), out)
        self.assertNotIn("POST", [m for m, _, _ in self.calls])

    def test_speakers_never_start_local_models(self):
        self.result = self.result.replace("测试".encode(), "【说话人2·重叠】测试".encode())
        self.job.update(diarize=True, result_sha256=digest(self.result))
        with patch.dict(sys.modules, {"asr_runtime": None, "whisper_backend": None}):
            out = transcribe.transcribe(cli(self.media, "--diarize", "--request-id", "retry_01"))
        self.assertEqual(out, self.media.with_suffix(".speakers.srt"))
        self.assertEqual(self.query["idem"], "retry_01")
        self.assertEqual(self.query["diarize"], "1")
        self.assertEqual(out.read_bytes(), self.result)

    def test_no_upload_if_ineligible(self):
        for key, bad in [("api_version", None), ("api_version", True), ("maintenance", True),
                         ("latched", True), ("accepting", False), ("align", False), ("diarize", False),
                         ("device", "cpu"), ("max_duration_s", 0), ("config_errors", ["degraded"])]:
            with self.subTest(key=key), patch.dict(self.caps, {key: bad}), self.assertRaises(spark.SparkError):
                transcribe.transcribe(cli(self.media, "--diarize"))
        self.assertNotIn("POST", [m for m, _, _ in self.calls])

    def test_preserve_existing_when_unconfirmed(self):
        out = self.media.with_suffix(".srt")
        out.write_bytes(b"original")
        for key, bad in [("state", "failed"), ("job_id", "another"), ("audio_sha256", "0"*64),
                         ("tree_empty", None), ("tree_empty", False), ("input_deleted", False),
                         ("result_sha256", "0"*64), ("engine_used", "whisper"), ("diarize", True)]:
            with self.subTest(key=key), patch.dict(self.job, {key: bad}), self.assertRaises(spark.SparkError):
                transcribe.transcribe(cli(self.media, "--force"))
            self.assertEqual(out.read_bytes(), b"original")
        self.assertFalse(list(self.root.glob(".video-to-srt-*")))

    def test_unverified_results_never_download_or_replace(self):
        out = self.media.with_suffix(".srt")
        out.write_bytes(b"original")
        for caps in ({}, {"service_mode": "resident-controlled"}):
            for value in (False, "true", 1, None, [], {}):
                with self.subTest(caps=caps, value=value), patch.dict(self.caps, caps), patch.dict(self.job, verified=value):
                    with self.assertRaisesRegex(spark.SparkError, "verified"):
                        transcribe.transcribe(cli(self.media, "--force"))
                    self.assertEqual(out.read_bytes(), b"original")
        self.assertFalse(any(path.endswith("/result") for _, path, _ in self.calls))
        self.assertFalse(list(self.root.glob(".video-to-srt-*")))

    def test_verified_required_on_submit_and_resume_for_resident(self):
        self.caps["service_mode"] = "resident-controlled"
        out = transcribe.transcribe(cli(self.media))
        self.assertEqual(out.read_bytes(), self.result)
        out.write_bytes(b"keep")
        del self.job["verified"]
        for opts in ((), ("--resume-job", "test-1")):
            self.calls.clear()
            with self.subTest(opts=opts), self.assertRaisesRegex(spark.SparkError, "verified"):
                transcribe.transcribe(cli(self.media, "--force", *opts))
            self.assertEqual(out.read_bytes(), b"keep")
            self.assertFalse(any(path.endswith("/result") for _, path, _ in self.calls))
            self.assertEqual(sum(m == "POST" for m, _, _ in self.calls), int(not opts))

    def test_legacy_v1_compatibility_and_changing_capabilities(self):
        del self.job["verified"]
        with patch.object(sys, "stderr", io.StringIO()) as log:
            out = transcribe.transcribe(cli(self.media))
        self.assertIn("旧版 v1 未提供 verified", log.getvalue())
        self.assertEqual(out.read_bytes(), self.result)
        self.calls.clear()
        for marker in ({"service_mode": "resident-controlled"}, {"service": "spark-resident-asr-control-plane"},
                       {"service_mode": None}):
            for first, last in ((marker, {}), ({}, marker)):
                client = spark.Client()
                with patch.dict(self.caps, first):
                    client.capabilities()
                with self.subTest(first=first, last=last), patch.dict(self.caps, last):
                    with self.assertRaisesRegex(spark.SparkError, "verified"):
                        client.wait_result("test-1", self.job["audio_sha256"], False)
        self.assertFalse(any(path.endswith("/result") for _, path, _ in self.calls))

    def test_no_redirect_or_error_echo(self):
        for code in (302, 401, 403, 409, 410, 413, 415, 429, 503):
            self.error = code
            with self.assertRaises(spark.SparkError) as error:
                transcribe.transcribe(cli(self.media))
            self.assertNotIn(self.token, str(error.exception))
            self.assertIn(str(code), str(error.exception))
        self.assertEqual(len(self.calls), 9)

    def test_offline_local_and_empty_template_defaults(self):
        args = transcribe.build_parser().parse_args([str(self.media), "--language=zh", "--engine=", "--backend=",
                                                   "--model=", "--model-dir=", "--device="])
        with patch.object(transcribe, "transcribe_local") as local:
            def stub(args, engine, video, staged):
                staged.write_bytes(self.result)
                return engine
            local.side_effect = stub
            self.assertEqual(transcribe.transcribe(args).read_bytes(), self.result)
            local.assert_called_once()
        for arg in ("--resume-job=test-1", "--spark-timeout=20", "--request-id=sample"):
            args = transcribe.build_parser().parse_args([str(self.media), arg])
            with self.assertRaises(ValueError):
                transcribe.select_engine(args)
        self.assertEqual(self.calls, [])

    def test_server_url_and_token_rules(self):
        for url in ["", "http://example.org", "ftp://localhost", "https://user:pass@example.org",
                    "http://127.0.0.1:0", self.url + "?secret", self.url + "#token", self.url + "../api",
                    self.url + "\n", "http://localhost.example.org", "http://[::1]:70000"]:
            with self.subTest(url=url), self.assertRaises(spark.SparkError):
                spark.endpoint(url)
        for url in ("https://example.org/v1", self.url, "http://[::1]:8080", "http://localhost:8000"):
            self.assertTrue(spark.endpoint(url).hostname)
        token_file = self.root / ".video-to-srt" / "spark.token"
        token_file.parent.mkdir()
        token_file.write_text("from-file\n", encoding="utf-8-sig")
        with patch.object(Path, "home", return_value=self.root):
            self.assertEqual(spark.read_token(), self.token)
            os.environ.pop("VIDEO_TO_SRT_SPARK_TOKEN")
            if os.name == "nt":
                # Only adjust this test's generated dummy file, never the user's token.
                exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                setup = """
                $ErrorActionPreference = 'Stop'
                $me = [Security.Principal.WindowsIdentity]::GetCurrent().User
                $acl = [Security.AccessControl.FileSecurity]::new()
                $acl.SetOwner($me)
                $acl.SetAccessRuleProtection($true, $false)
                $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($me, 'FullControl', 'Allow'))
                if ($env:V2S_TEST_PUBLIC -eq '1') {
                    $other = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
                    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($other, 'Read', 'Allow'))
                }
                [IO.File]::SetAccessControl($env:V2S_TEST_FILE, $acl)
                """
                for shared in ("1", "0"):
                    subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", setup],
                                   env=dict(os.environ, V2S_TEST_FILE=str(token_file), V2S_TEST_PUBLIC=shared), check=True)
                    if shared == "1":
                        with self.assertRaises(spark.SparkError):
                            spark.read_token()
            else:
                token_file.chmod(0o644)
                with self.assertRaises(spark.SparkError):
                    spark.read_token()
                token_file.chmod(0o600)
                if token_file.stat().st_mode & 0o077:  # e.g. WSL on a Windows mount without metadata
                    with self.assertRaises(spark.SparkError):
                        spark.read_token()
                    return
            self.assertEqual(spark.read_token(), "from-file")
            os.environ["VIDEO_TO_SRT_SPARK_TOKEN"] = "one\ntwo"
            with self.assertRaises(spark.SparkError):
                spark.read_token()

    def test_agent_template_resume_and_maintenance_without_models(self):
        with wave.open(str(self.media), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(b"\x00\x00" * 32000)
        argv = ["transcribe.py", "--agent-template", str(self.media), "--language=zh", "--engine=",
                "--backend=spark", "--model=", "--device=", "--model-dir=", "--request-id=", "--spark-timeout="]
        with patch.object(sys, "argv", argv + ["--resume-job="]):
            self.assertEqual(transcribe.main(), 0)
        self.calls.clear()
        self.caps.update(maintenance=True, accepting=False, engine_allowed=[], align=False, diarize=False,
                         device="offline", max_duration_s=1)
        with patch.object(sys, "argv", argv + ["--resume-job=test-1", "--force"]):
            self.assertEqual(transcribe.main(), 0)
        for action in ("status", "cancel"):
            with patch.object(sys, "argv", ["spark_client.py", action, "test-1"]):
                self.assertEqual(spark.main(), 0)
        self.assertNotIn("POST", [m for m, _, _ in self.calls])
        self.assertIn("DELETE", [m for m, _, _ in self.calls])
        with self.assertRaises(ValueError):
            transcribe.select_engine(cli(self.media, "--resume-job="))

    def test_limits_by_frames_and_actual_wav_bytes(self):
        def create(frames):
            with wave.open(str(self.media), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes(b"\0\0" * frames)
        for seconds, frames in [(1, 16000), (99, (spark.MIB - 44) // 2)]:
            with self.subTest(seconds=seconds):
                self.caps.update(max_duration_s=seconds, max_upload_mb=1)
                target = self.root / f"exact-{seconds}.wav"
                create(frames)
                sha, ms = spark.prepare_audio(self.media, target, self.caps)
                self.assertEqual((sha, ms), (digest(target.read_bytes()), (frames + 15)//16))
                self.assertEqual(target.stat().st_size, 44 + 2*frames)
                create(frames + 1)
                with self.assertRaisesRegex(spark.SparkError, "未上传"):
                    transcribe.transcribe(cli(self.media))
        self.assertNotIn("POST", [m for m, _, _ in self.calls])

    def test_strip_metadata_and_select_first_stream(self):
        source = self.root / "two streams.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(self.media), "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2", "-map", "0:a", "-map", "1:a",
                        "-metadata", "title=private-title-123", "-c:a", "pcm_s16le", str(source)], check=True)
        self.assertIn(b"private-title-123", source.read_bytes())
        transcribe.transcribe(cli(source))
        body, = [b for m, _, b in self.calls if m == "POST"]
        self.assertNotIn(b"private-title-123", body)
        self.assertNotIn(b"two streams", body)
        self.assertEqual(len(body), 32044)

    def test_srt_validation_including_multi_line_labels(self):
        temp = self.root / "check.srt"
        stamp = "1\n00:00:00,000 --> 00:00:00,500\n"
        second = "\n\n2\n00:00:00,500 --> 00:00:01,000\n"
        for text in ["【说话人8】一\n二", "【未确定】三", "【说话人3·重叠】四"]:
            temp.write_bytes(("\ufeff" + stamp + text + second + text).replace("\n", "\r\n").encode())
            spark.check_srt(temp, 1000, True)
        invalid = ["", "x", stamp, stamp + "\x00", stamp + "【说话人1】普通", stamp + "一" + second + "【未确定】二",
                   stamp.replace("1\n", "2\n") + "a", stamp.replace("00,500", "00,000") + "b",
                   stamp + "c" + second.replace("00,500", "00,499") + "d",
                   stamp + "e" + second.replace("01,000", "01,001") + "f",
                   stamp + "g" + second.replace("2\n", "3\n") + "h"]
        bad = [(x, False) for x in invalid] + [(stamp + x, True) for x in
               ["没有标签", "【未确定】", "【说话人9】x", "【说话人2】x\n【说话人2】y", "【说话人1】【未确定】z"]]
        for text, diarize in bad:
            with self.subTest(data=text), self.assertRaises(spark.SparkError):
                temp.write_bytes(text.encode())
                spark.check_srt(temp, 1000, diarize)
        temp.write_bytes(self.result + b"\xff")
        with self.assertRaises(spark.SparkError):
            spark.check_srt(temp, 1000, False)

    def test_status_cancel_and_expiry(self):
        client = spark.Client()
        self.assertTrue(client.job("test-1", cancel=True)["cancel_requested"])
        self.cancel_code = 200
        with self.assertRaises(spark.SparkError):
            client.job("test-1", cancel=True)
        self.cancel_receipt = dict(job_id="test-1", state="done")
        self.assertEqual(client.job("test-1", cancel=True)["state"], "done")
        for state in ("cancelled", "failed", "aborted", "expired", "restored", "unknown"):
            with self.subTest(state=state), patch.dict(self.job, state=state), self.assertRaises(spark.SparkError):
                client.wait_result("test-1", "", False)
        self.assertFalse(any(path.endswith("/result") for _, path, _ in self.calls))

    def test_read_retries_only_and_submission_lost(self):
        self.disconnect, self.drops = "GET", 2
        with patch.object(spark.time, "sleep"):
            self.assertTrue(spark.Client().capabilities()["accepting"])
        self.assertEqual(len(self.calls), 3)
        self.disconnect, self.drops = "POST", 1
        with self.assertRaises(spark.SparkError):
            transcribe.transcribe(cli(self.media))
        self.assertEqual([m for m, _, _ in self.calls].count("POST"), 1)
        self.assertFalse(self.media.with_suffix(".srt").exists())
        self.disconnect, self.drops = "DELETE", 1
        with self.assertRaises(spark.SparkError):
            spark.Client().job("test-1", cancel=True)
        self.assertEqual([m for m, _, _ in self.calls].count("DELETE"), 1)

    def test_wait_timeout_does_not_cancel_or_resubmit(self):
        self.waits = 30
        with self.assertRaisesRegex(spark.SparkError, "超时"):
            transcribe.transcribe(cli(self.media, "--spark-timeout", "1"))
        self.assertEqual([m for m, _, _ in self.calls if m != "GET"], ["POST"])
        self.assertFalse(self.media.with_suffix(".srt").exists())

    def test_fail_closed_on_bad_receipts_and_result(self):
        old = self.media.with_suffix(".srt")
        old.write_bytes(b"keep")
        for code, changes in [(202, {"job_id": "../bad"}), (202, {"probe_ms": False}),
                              (202, {"state": None}), (200, {}), (200, {"dedup": 1})]:
            with self.subTest(code=code, changes=changes), patch.dict(self.receipt, changes), self.assertRaises(spark.SparkError):
                self.submit_code = code
                transcribe.transcribe(cli(self.media, "--force"))
        self.submit_code = 202
        self.latch_after_submit = True
        with self.assertRaises(spark.SparkError):
            transcribe.transcribe(cli(self.media, "--force"))
        self.assertFalse(any(path.endswith("/result") for _, path, _ in self.calls))
        self.latch_after_submit = False
        for mime, length in [(self.mime, None), (self.mime, 1), ("text/html", 0), ("text/plain; charset=gbk", 0)]:
            self.mime, self.length = mime, length
            with self.subTest(mime=mime, length=length), self.assertRaises(spark.SparkError):
                transcribe.transcribe(cli(self.media, "--force"))
        self.assertEqual(old.read_bytes(), b"keep")

    def test_batch_stops_on_refusal(self):
        (self.root / "other.wav").write_bytes(self.media.read_bytes())
        self.error = 503
        with patch.object(sys, "argv", ["batch_transcribe.py", str(self.root), "--backend", "spark", "-l", "zh"]):
            self.assertEqual(batch_transcribe.main(), 1)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(list(self.root.glob("*.srt")))


if __name__ == "__main__":
    unittest.main()
