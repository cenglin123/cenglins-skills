#!/usr/bin/env python3
"""Check em-grep prerequisites, optionally install verified bundled wheels into a vendor dir.

Usage:
  python scripts/check-install.py            # diagnose only (JSON on stdout)
  python scripts/check-install.py --prepare  # install missing wheels, then diagnose

Status / exit codes:
  0 ready                verified dependencies, client data, HTTPS server and account are usable
  3 deps_missing         dependencies absent from the skill vendor; run --prepare
  4 deps_install_failed  wheel selection/installation/verification failed
  5 client_not_found     e-mobile client data directory not found
  6 base_missing         no usable HTTPS server record in the client database
  7 error                unexpected error
  8 account_missing      the current logged-in user could not be identified

The local access token is read only to verify that the current account exists; it is never printed.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import uuid
import zipfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
_ABI = ""
if hasattr(sys, "_is_gil_enabled"):
    try:
        if not sys._is_gil_enabled():
            _ABI = "t"
    except Exception:
        pass
VENDOR_TAG = "%d.%d%s-%s" % (sys.version_info[0], sys.version_info[1], _ABI,
                             sysconfig.get_platform().replace("-", "_").replace(".", "_"))
VENDOR = SKILL_DIR / "vendor" / ("py" + VENDOR_TAG)
WHEELS = SKILL_DIR / "wheels"
SCRIPTS = SKILL_DIR / "scripts"
EXPECTED_PACKAGES = ("cryptography", "cffi", "pycparser", "websocket_client")

VERIFY_CODE = r"""
import os, sys
vendor = os.path.realpath(r"%s")
sys.path.insert(0, vendor)
import websocket
import cryptography
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
for mod in (websocket, cryptography):
    if os.path.commonpath([vendor, os.path.realpath(mod.__file__)]) != vendor:
        raise SystemExit("dependency resolved outside vendor")
assert hasattr(websocket, "WebSocket") and hasattr(websocket, "create_connection")
Cipher(algorithms.AES(b"0" * 32), modes.CTR(b"1" * 16)).encryptor()
print("ok")
"""


def probe_deps():
    """Import dependencies in a fresh process so this process never locks vendor DLLs."""
    if not VENDOR.is_dir():
        return False
    try:
        proc = subprocess.run([sys.executable, "-c", VERIFY_CODE % str(VENDOR)],
                              capture_output=True, timeout=120)
    except Exception:
        return False
    return proc.returncode == 0


def missing_modules():
    return [] if probe_deps() else ["websocket", "cryptography"]


def read_sums():
    sums = WHEELS / "SHA256SUMS"
    if not sums.is_file():
        raise ValueError("wheels/SHA256SUMS is missing")
    out = {}
    for line in sums.read_text(encoding="ascii").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise ValueError("malformed wheels/SHA256SUMS")
        out[parts[1]] = parts[0]
    return out


def _version_tuple(text):
    nums = re.findall(r"\d+", text)
    return tuple(int(x) for x in nums[:4])


def _py_ok(tag):
    cur = (sys.version_info[0], sys.version_info[1])
    if tag.startswith("py3"):
        return True
    if tag.startswith("cp") and tag[2:].isdigit():
        digits = tag[2:]
        if len(digits) == 2:
            v = (int(digits[0]), int(digits[1]))
        elif len(digits) == 3:
            v = (int(digits[0]), int(digits[1:]))
        else:
            return False
        return cur >= v
    return False


def _abi_ok(abi, py_tag):
    cur = (sys.version_info[0], sys.version_info[1])
    if abi == "none":
        return True
    if abi == "abi3":
        digits = py_tag[2:]
        v = (int(digits[0]), int(digits[1])) if len(digits) == 2 else (int(digits[0]), int(digits[1:]))
        return cur >= v
    if abi.startswith("cp") and abi[2:].isdigit():
        digits = abi[2:]
        v = (int(digits[0]), int(digits[1])) if len(digits) == 2 else (int(digits[0]), int(digits[1:]))
        if _ABI and not abi.endswith("t"):
            return False
        if not _ABI and abi.endswith("t"):
            return False
        return cur == v
    return False


def _requires_python(path):
    try:
        with zipfile.ZipFile(path) as z:
            meta = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
            if not meta:
                return ""
            for line in z.read(meta[0]).decode("utf-8", "replace").splitlines():
                if line.lower().startswith("requires-python:"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        return ""
    return ""


def _spec_ok(spec, current):
    for part in (spec or "").split(","):
        m = re.match(r"\s*(>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+)*)", part)
        if not m:
            continue
        op, ver = m.group(1), tuple(int(x) for x in m.group(2).split("."))
        cur = current + (0,) * max(0, len(ver) - len(current))
        ver = ver + (0,) * max(0, len(cur) - len(ver))
        if op == ">=" and not cur >= ver:
            return False
        if op == ">" and not cur > ver:
            return False
        if op == "<=" and not cur <= ver:
            return False
        if op == "<" and not cur < ver:
            return False
        if op == "==" and not cur == ver:
            return False
        if op == "!=" and not cur != ver:
            return False
    return True


def select_wheels():
    sums = read_sums()
    on_disk = {p.name for p in WHEELS.glob("*.whl")}
    if on_disk != set(sums):
        raise ValueError("wheels directory does not match SHA256SUMS")
    candidates = {}
    for name, digest in sums.items():
        p = WHEELS / name
        if hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("wheel digest mismatch: " + name)
        parts = name[:-4].split("-")
        if len(parts) < 5:
            continue
        package, version, py_tag, abi, platform = parts[0], parts[1], parts[-3], parts[-2], parts[-1]
        if platform != "any" and not platform.startswith("win_amd64"):
            continue
        if not _py_ok(py_tag) or not _abi_ok(abi, py_tag):
            continue
        if not _spec_ok(_requires_python(p), (sys.version_info[0], sys.version_info[1])):
            continue
        candidates.setdefault(package, []).append((_version_tuple(version), p))
    selected = []
    for package in EXPECTED_PACKAGES:
        if package not in candidates:
            raise ValueError("no compatible wheel for " + package)
        selected.append(sorted(candidates[package], key=lambda x: x[0])[-1][1])
    return selected


def _acquire_lock():
    lock = VENDOR.parent / (VENDOR.name + ".lock")
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_RDWR)
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _release_lock(fd):
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        os.close(fd)
    except Exception:
        pass


def install_worker():
    """Run in a fresh process that never imports vendor modules, so it can replace the directory."""
    try:
        wheels = select_wheels()
    except ValueError as exc:
        print("deps_install_failed: %s" % exc)
        return 4
    tmp = VENDOR.with_name(VENDOR.name + ".tmp-" + uuid.uuid4().hex[:8])
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        tmp.mkdir(parents=True)
    except OSError as exc:
        print("deps_install_failed: cannot create vendor directory: %s" % exc.__class__.__name__)
        return 4
    cmd = [sys.executable, "-m", "pip", "--isolated", "install",
           "--no-index", "--no-deps", "--target", str(tmp), *[str(p) for p in wheels]]
    env = dict(os.environ)
    env["PIP_CONFIG_FILE"] = os.devnull
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=300, env=env)
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        print("deps_install_failed: pip failed to start: %s" % exc.__class__.__name__)
        return 4
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        print("deps_install_failed: pip exit %s" % proc.returncode)
        return 4
    check = subprocess.run([sys.executable, "-c", VERIFY_CODE % str(tmp)], capture_output=True, timeout=120)
    if check.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        print("deps_install_failed: installed dependencies failed verification")
        return 4
    fd = _acquire_lock()
    if fd is None:
        shutil.rmtree(tmp, ignore_errors=True)
        print("deps_install_failed: another install is in progress")
        return 4
    old = VENDOR.with_name(VENDOR.name + ".old-" + uuid.uuid4().hex[:8])
    try:
        try:
            if VENDOR.exists():
                os.replace(str(VENDOR), str(old))
            os.replace(str(tmp), str(VENDOR))
        except OSError as exc:
            if old.exists() and not VENDOR.exists():
                os.replace(str(old), str(VENDOR))
            shutil.rmtree(tmp, ignore_errors=True)
            print("deps_install_failed: cannot replace vendor directory: %s" % exc.__class__.__name__)
            return 4
        shutil.rmtree(old, ignore_errors=True)
    finally:
        _release_lock(fd)
    return 0


def install_wheels():
    cmd = [sys.executable, str(Path(__file__).resolve()), "--install-worker"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=600)
    except Exception as exc:
        return False, "install worker failed to start: %s" % exc.__class__.__name__
    if proc.returncode != 0:
        tail = (proc.stdout or proc.stderr).decode("utf-8", "replace").strip().splitlines()[-1:]
        return False, (tail[0] if tail else "install worker failed")
    if not probe_deps():
        return False, "dependencies failed verification"
    return True, "installed"


def inspect():
    sys.path.insert(0, str(SCRIPTS))
    result = {"python": "%d.%d" % sys.version_info[:2], "platform": VENDOR_TAG}
    missing = missing_modules()
    result["deps"] = {name: ("ok" if name not in missing else "missing") for name in ("websocket", "cryptography")}
    try:
        import em_grep
    except Exception:
        return {"status": "error", "detail": "cannot import em_grep"}

    try:
        root = em_grep.resolve_root(None)
    except SystemExit:
        result.update(status="client_not_found", root="missing")
        return result
    result["root"] = "found"
    try:
        base = em_grep.trusted_base(root, None)
        result["base"] = "found"
    except SystemExit:
        base = None
        result["base"] = "missing"
    if base:
        token, uid, name = em_grep.client_identity(root, base)
    else:
        token = uid = name = None
    result["account"] = "found" if (token and uid) else "missing"
    if missing:
        result["status"] = "deps_missing"
    elif result["base"] != "found":
        result["status"] = "base_missing"
    elif result["account"] != "found":
        result["status"] = "account_missing"
    else:
        result["status"] = "ready"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prepare", action="store_true", help="install missing wheels from <skill>/wheels")
    parser.add_argument("--install-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.install_worker:
        return install_worker()

    if missing_modules() and args.prepare:
        ok, detail = install_wheels()
        if not ok:
            print(json.dumps({"status": "deps_install_failed", "detail": detail}, ensure_ascii=False))
            return 4
        if missing_modules():
            print(json.dumps({"status": "deps_install_failed", "detail": "still missing after install"}, ensure_ascii=False))
            return 4

    result = inspect()
    print(json.dumps(result, ensure_ascii=False))
    return {
        "ready": 0, "deps_missing": 3, "deps_install_failed": 4,
        "client_not_found": 5, "base_missing": 6, "error": 7, "account_missing": 8,
    }.get(result.get("status"), 7)


if __name__ == "__main__":
    sys.exit(main())