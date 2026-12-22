"""Explicit Spark job client. Python standard library plus ffmpeg, no local models."""
import argparse
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode, urlsplit
import wave

sys.dont_write_bytecode = True
import srt_guard


MIB = 1024 * 1024
ACTIVE = {"validating", "queued", "running"}
FINISHED = {"done", "failed", "aborted", "cancelled", "expired"}
LABEL = re.compile(r"【(?:说话人[1-8](?:·重叠)?|未确定)】")
HTTP_ERRORS = {
    401: "请检查令牌", 403: "无权访问作业", 404: "未找到接口或作业", 409: "请求键冲突或结果未就绪",
    410: "结果已过期", 413: "音频超限", 415: "音频格式不支持", 422: "媒体无效",
    429: "当前限额已满", 503: "服务暂不接单",
}


class SparkError(RuntimeError):
    pass


def check_id(value, size=128):
    if not isinstance(value, str) or not 1 <= len(value) <= size or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"标识须为 1–{size} 个英文字母、数字、短横线或下划线")
    return value


def check_token_file(path):
    if not path.is_file() or path.is_symlink():
        raise SparkError("请设置 VIDEO_TO_SRT_SPARK_TOKEN 或准备普通文件 ~/.video-to-srt/spark.token")
    if os.name != "nt":
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SparkError("请由当前用户持有 spark.token，权限设为 0600，或使用环境变量")
        return
    # Windows mode bits do not describe who can read a file. Inspect only metadata with the OS tool.
    check = """
    $ErrorActionPreference = 'Stop'
    $sid = [Security.Principal.SecurityIdentifier]
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [IO.File]::GetAccessControl($env:V2S_TOKEN_ACL_PATH)
    $rules = $acl.GetAccessRules($true, $true, $sid)
    if ($acl.GetOwner($sid) -ne $me -or -not $rules.Count) { exit 1 }
    foreach ($rule in $rules) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference -ne $me -and
            ($rule.FileSystemRights -band [Security.AccessControl.FileSystemRights]::ReadData)) { exit 1 }
    }
    exit 0
    """
    exe = Path(os.environ.get("SystemRoot", "")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        if exe.is_absolute() and subprocess.run(
                [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", check],
                env=dict(os.environ, V2S_TOKEN_ACL_PATH=str(path)), timeout=15, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise SparkError("无法确认 spark.token 仅当前用户可读，请检查 Windows 权限或使用环境变量")


def read_token():
    token = os.environ.get("VIDEO_TO_SRT_SPARK_TOKEN", "").strip()
    if not token:
        try:
            path = Path.home() / ".video-to-srt" / "spark.token"
        except RuntimeError:
            raise SparkError("无用户目录，请通过 VIDEO_TO_SRT_SPARK_TOKEN 配置访问凭据") from None
        try:
            check_token_file(path)
            with path.open(encoding="utf-8-sig") as f:
                token = f.read(4098)
                if len(token) > 4097:
                    raise SparkError("Spark 令牌文件过长")
                token = token.strip()
        except (OSError, UnicodeError):
            raise SparkError("请设置 VIDEO_TO_SRT_SPARK_TOKEN 或准备 ~/.video-to-srt/spark.token") from None
    if not re.fullmatch(r"[!-~]{1,4096}", token):
        raise SparkError("Spark 令牌必须是单行可打印的 ASCII 字符")
    return token


def endpoint(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or "?" in url or "#" in url or "\\" in url or not re.fullmatch(r"[!-~]+", url)
                or parsed.port == 0 or parsed.netloc.endswith(":") or not re.fullmatch(r"[/A-Za-z0-9._~-]*", parsed.path)
                or ".." in parsed.path.split("/")):
            raise ValueError
        if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise SparkError("非回环地址必须使用 HTTPS，或先建立 SSH 隧道")
        return parsed
    except ValueError:
        raise SparkError("请将 VIDEO_TO_SRT_SPARK_URL 设为有效的服务根地址") from None


def validate_job(obj, expected=None):
    try:
        job_id = check_id(obj.get("job_id"))
    except ValueError:
        raise SparkError("服务未返回有效作业号") from None
    state = obj.get("state")
    if expected is not None and job_id != expected:
        raise SparkError("返回的作业号不匹配")
    if not isinstance(state, str) or state not in ACTIVE | FINISHED:
        raise SparkError("作业状态无效")
    return job_id


class Client:
    def __init__(self, timeout=1800):
        self.url = endpoint(os.environ.get("VIDEO_TO_SRT_SPARK_URL", ""))
        self.token = read_token()
        self.deadline = time.monotonic() + timeout
        self._requires_verified = False

    def remaining(self):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise SparkError("远程等待超时，作业可能仍在运行")
        return seconds

    def request(self, method, path, *, upload=None, result=False):
        # Direct connections only. Never forward the token through a redirect or environment proxy.
        u = self.url
        conn_type = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        headers = {"Authorization": "Bearer " + self.token, "Accept-Encoding": "identity"}
        limit = (16 if result else 1) * MIB
        for attempt in range(3):
            conn = conn_type(u.hostname, u.port, timeout=min(90 if upload else 30, self.remaining()))
            try:
                route = u.path.rstrip("/") + path
                if upload:
                    headers.update({"Content-Type": "application/octet-stream", "Content-Length": str(upload.stat().st_size)})
                    with upload.open("rb") as stream:
                        conn.request(method, route, stream, headers)
                else:
                    conn.request(method, route, headers=headers)
                with conn.getresponse() as response:
                    status = response.status
                    if status not in ((200,) if method == "GET" else (200, 202)):
                        raise SparkError(f"Spark HTTP {status}，{HTTP_ERRORS.get(status, '请求未成功')}")
                    if (response.headers.get_content_type() != ("text/plain" if result else "application/json")
                            or response.getheader("Content-Encoding", "identity").lower() != "identity"
                            or (result and response.headers.get_content_charset() != "utf-8")):
                        raise SparkError("服务响应类型错误")
                    length = response.length
                    if ((result and (length is None or response.getheader("Transfer-Encoding") is not None))
                            or len(response.headers.get_all("Content-Length", [])) > 1
                            or (length is not None and length > limit)):
                        raise SparkError("服务响应长度无效或超限")
                    raw = response.read(limit + 1)
                    if len(raw) > limit or (length is not None and length != len(raw)):
                        raise SparkError("服务响应超限或不完整")
                self.remaining()
                if result:
                    return raw
                try:
                    obj = json.loads(raw.decode("utf-8"))
                    if not isinstance(obj, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    raise SparkError("服务未返回有效的 JSON 对象") from None
                if method == "POST":
                    if status == 200 and obj.get("dedup") is not True:
                        raise SparkError("服务未确认重复提交")
                    if status == 202:
                        probe = obj.get("probe_ms")
                        if (type(probe) not in (int, float) or probe < 0
                                or (isinstance(probe, float) and not math.isfinite(probe))):
                            raise SparkError("服务未返回有效的音频探测耗时")
                if method == "DELETE":
                    validate_job(obj)
                    if ((status == 202 and (obj.get("cancel_requested") is not True or obj["state"] not in ACTIVE))
                            or (status == 200 and obj["state"] not in FINISHED)):
                        raise SparkError("服务未确认取消请求或最终状态")
                return obj
            except (OSError, http.client.HTTPException):
                if method != "GET" or attempt == 2:
                    raise SparkError("Spark 连接失败，请检查服务地址、证书或隧道，勿换键重投") from None
            finally:
                conn.close()
            time.sleep(min(attempt + 1, self.remaining()))

    def capabilities(self, *, submit=False, diarize=False):
        obj = self.request("GET", "/capabilities")
        if type(obj.get("api_version")) is not int or obj["api_version"] != 1:
            raise SparkError("需要 Spark 远程作业接口 v1")
        if (any(type(obj.get(k)) is not bool for k in ("accepting", "maintenance", "latched", "align", "diarize"))
                or any(type(obj.get(k)) is not int or obj[k] < 1 for k in ("max_upload_mb", "max_duration_s"))
                or not isinstance(obj.get("device"), str) or not isinstance(obj.get("config_errors"), list)
                or not isinstance(obj.get("engine_allowed"), list)):
            raise SparkError("服务能力字段不完整")
        # A later capability response cannot downgrade a resident job to legacy v1.
        if "service_mode" in obj or obj.get("service") == "spark-resident-asr-control-plane":
            self._requires_verified = True
        if submit and (not obj["accepting"] or obj["maintenance"] or obj["latched"] or obj["config_errors"]):
            raise SparkError("Spark 未开放接单，请联系维护方")
        # Previously completed jobs and cancellations must remain accessible during maintenance.
        if submit and (obj["device"] != "cuda" or "qwen" not in obj["engine_allowed"] or not obj["align"]
                       or (diarize and not obj["diarize"])):
            raise SparkError("Spark 未提供请求的 Qwen、CUDA、对齐或说话人能力")
        return obj

    def job(self, job_id, *, cancel=False):
        obj = self.request("DELETE" if cancel else "GET", "/jobs/" + check_id(job_id))
        validate_job(obj, job_id)
        return obj

    def wait_result(self, job_id, audio_hash, diarize):
        while True:
            job = self.job(job_id)
            if job["state"] not in ACTIVE:
                break
            time.sleep(min(2, self.remaining()))
        if job["state"] != "done":
            raise SparkError(f"远程作业未完成，终态 {job['state']}")
        if (job.get("engine_used") != "qwen" or job.get("diarize") is not diarize
                or job.get("audio_sha256") != audio_hash):
            raise SparkError("作业输入、引擎或说话人模式不匹配")
        if job.get("tree_empty") is not True or job.get("input_deleted") is not True:
            raise SparkError("未确认作业清理及输入删除，停止取回")
        if self.capabilities()["latched"]:
            raise SparkError("服务已保护停单，暂不发布字幕")
        if self._requires_verified or "verified" in job:
            if job.get("verified") is not True:
                raise SparkError("作业未通过验证，verified 必须为布尔值 true，停止取回")
        else:
            print("旧版 v1 未提供 verified，继续核对其余校验项", file=sys.stderr)
        result = self.request("GET", f"/jobs/{job_id}/result", result=True)
        if hashlib.sha256(result).hexdigest() != job.get("result_sha256"):
            raise SparkError("字幕摘要校验失败")
        if re.search(rb"\r(?!\n)", result):
            raise SparkError("远程字幕换行格式错误")
        return result


def prepare_audio(video, target, caps, *, timeout=None):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-protocol_whitelist", "file", "-i", str(video),
           "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-bitexact",
           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-af", "asetpts=N/SR/TB"]
    if caps:
        # One extra second detects clipping. The current upload limits do not apply to a read-only resume.
        stop = min(caps["max_duration_s"], caps["max_upload_mb"] * MIB // 32000) + 1
        cmd.extend(["-t", str(stop)])
    cmd.append(str(target))
    env = os.environ.copy()
    env.pop("VIDEO_TO_SRT_SPARK_TOKEN", None)
    try:
        if subprocess.run(cmd, env=env, stderr=subprocess.DEVNULL, timeout=timeout).returncode:
            raise SparkError("ffmpeg 无法提取音频")
    except subprocess.TimeoutExpired:
        raise SparkError("本机音频提取超时，未上传") from None
    except FileNotFoundError:
        raise SparkError("未找到 ffmpeg，请先安装并加入 PATH") from None
    with wave.open(str(target), "rb") as wav:
        frames = wav.getnframes()
        if wav.getparams()[:3] != (1, 2, 16000) or not frames:
            raise SparkError("提取的音频无效")
    if caps and (frames > caps["max_duration_s"] * 16000 or target.stat().st_size > caps["max_upload_mb"] * MIB):
        raise SparkError("音频超过远程服务的时长或大小上限，未上传")
    sha = hashlib.sha256()
    with target.open("rb") as f:
        for chunk in iter(lambda: f.read(MIB), b""):
            sha.update(chunk)
    return sha.hexdigest(), (frames + 15) // 16


def check_srt(path, duration_ms, diarize):
    def milliseconds(t):
        h, m, s, ms = map(int, re.split("[:,]", t))
        if m >= 60 or s >= 60:
            raise SparkError("字幕时间格式错误")
        return ((h * 60 + m) * 60 + s) * 1000 + ms

    try:
        entries = srt_guard.parse_srt(path)
    except ValueError:
        raise SparkError("远程字幕不是有效的 UTF-8 SRT") from None
    end = 0
    for i, entry in enumerate(entries, 1):
        start, stop = map(milliseconds, entry.timestamp.split(" --> "))
        if entry.index != i or not end <= start < stop <= duration_ms:
            raise SparkError(f"第 {i} 条字幕序号、时间顺序或时长错误")
        end = stop
        label = LABEL.match(entry.text)
        body = entry.text[label.end():] if label else entry.text
        if (bool(label) != diarize or not body.strip() or "\0" in body or "-->" in body
                or re.search(r"[【\[［](?:说话人|未确定)", body)):
            raise SparkError(f"第 {i} 条字幕正文或说话人标签错误")


def transcribe(args, video, staged):
    client = Client(args.spark_timeout or 1800)
    job_id = getattr(args, "resume_job", None)
    caps = client.capabilities(submit=not job_id, diarize=args.diarize)
    if caps["latched"]:
        raise SparkError("服务已保护停单，暂不发布字幕")
    with tempfile.TemporaryDirectory(prefix="video-to-srt-audio-") as tmp:
        audio = Path(tmp) / "input.wav"
        audio_hash, duration_ms = prepare_audio(video, audio, None if job_id else caps, timeout=client.remaining())
        if not job_id:
            flag = int(args.diarize)
            payload = f"video-to-srt/1\nzh\nqwen\n1\n{flag}\n{audio_hash}"
            key = getattr(args, "request_id", None) or hashlib.sha256(payload.encode("ascii")).hexdigest()
            query = urlencode(dict(idem=key, lang="zh", engine="qwen", batch=1, diarize=flag))
            print(f"Spark 请求键 {key}，响应丢失时请沿用此键", flush=True)
            job_id = validate_job(client.request("POST", "/jobs?" + query, upload=audio))
    print(f"Spark 作业 {job_id}，断线后可用 --resume-job={job_id} 续取", flush=True)
    staged.write_bytes(client.wait_result(job_id, audio_hash, args.diarize))
    check_srt(staged, duration_ms, args.diarize)


def main():
    parser = argparse.ArgumentParser(description="检查 Spark 接单状态、查询或取消作业")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check")
    for action in ("status", "cancel"):
        commands.add_parser(action).add_argument("job_id", type=check_id)
    args = parser.parse_args()
    try:
        client = Client(60)
        if args.action == "check":
            caps = client.capabilities(submit=True)
            print(f"Spark v1 可接单，限 {caps['max_duration_s']} 秒、{caps['max_upload_mb']} MiB，"
                  f"说话人标注 {'可用' if caps['diarize'] else '不可用'}")
        else:
            client.capabilities()
            job = client.job(args.job_id, cancel=args.action == "cancel")
            print(f"作业 {args.job_id} 当前状态 {job['state']}")
            if args.action == "cancel" and job["state"] in ACTIVE:
                print("已请求取消，请继续查询直到终态")
        return 0
    except KeyboardInterrupt:
        print("已中断客户端，请查询服务端作业状态", file=sys.stderr)
        return 130
    except SparkError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
