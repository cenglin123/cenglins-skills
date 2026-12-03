# -*- coding: utf-8 -*-
"""Offline tests for snapshot-pup-state.py and diff-pup-snapshots.py.

No registry or system state is read: the snapshot test only lists a temporary
directory, and the diff tests operate on generated fixture JSON.

Run directly: python tests/snapshot-diff-tests.py
Exit code 0 means all checks passed.
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest.mock as mock
import warnings

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(BASE, "scripts")
SNAPSHOT = os.path.join(SCRIPTS, "snapshot-pup-state.py")
DIFF = os.path.join(SCRIPTS, "diff-pup-snapshots.py")
FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print("PASS " + name)
    else:
        print("FAIL " + name + (" " + detail if detail else ""))
        FAILURES.append(name)


def run(args, timeout=120):
    proc = subprocess.run([sys.executable] + args, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def base_snapshot(label, coverage_ok=True):
    sections = ["uninstall", "services", "svchost", "autostart", "startup", "critical",
                "ie", "shell", "tasks", "dirs", "top", "pending", "hosts", "processes"]
    return {
        "schemaVersion": 1,
        "meta": {
            "label": label,
            "at": "2026-12-01T10:00:00+0800",
            "computer": "FIXTURE",
            "coverage": {name: ("ok" if coverage_ok else "unknown") for name in sections},
            "errors": [],
            "warnings": [],
            "truncated": False,
        },
    }


def fixture_pair():
    before = base_snapshot("before")
    after = base_snapshot("after")
    before.update({
        "uninstall": {
            r"HKLM64\A": {"DisplayName": "PUP A", "DisplayVersion": "1.0", "Publisher": "Vendor"},
            r"HKLM64\B": {"DisplayName": "Other", "Publisher": "Other"},
        },
        "services": {"PupSvc": {"DisplayName": "Pup", "ImagePath": r"C:\Pup\p.exe"}},
        "drivers": {"PupDrv": {"ImagePath": r"C:\Pup\d.sys"}},
        "svchost_groups": {"PupGp": ["PupSvc"]},
        "autostart": {r"HKLM\Run": {"Pup": r"C:\Pup\p.exe"}},
        "startup_approved": {r"HKLM\Run": {"Pup": "0x02"}},
        "critical": {
            "winlogon": {"Shell": "explorer.exe"},
            "appinit": {"AppInit_DLLs": r"C:\Pup\a.dll"},
            "ifeo": {"taskmgr.exe": {"Debugger": r"C:\Pup\x.exe"}},
        },
        "ie": {r"HKU64\Main": {"Start Page": "http://hao.example/?a"}},
        "bho": {r"HKLM64\{1}": {"InprocServer32": r"C:\Pup\b.dll"}},
        "context_menus": {r"SOFTWARE\Classes\*\shellex\ContextMenuHandlers\Pup": {"": "{1}"}},
        "overlays": {r"HKLM64\ Pup": {"": "{1}"}},
        "tasks": {"Pup/Task": {"actions": [{"type": "Exec", "command": r"C:\Pup\p.exe", "arguments": "/run"}]}},
        "dirs": {r"C:\Pup": {"files": {"a.exe": [1000, 1, 1], "sub/b.dll": [2000, 1, 1]},
                             "count": 2, "bytes": 3000, "truncated": False}},
        "top_level": {r"C:\Program Files": {"items": {"Pup": [1, 1, 1]}}},
        "pending_file_rename": [r"\??\C:\Pup\old.dll", ""],
        "hosts": {"sha256": "aaa", "size": 10, "mtime": 1, "entries": 1},
        "processes": {"1|pup.exe": {"name": "pup.exe", "path": r"C:\Pup\p.exe"}},
    })
    after.update({
        "uninstall": {r"HKLM64\B": {"DisplayName": "Other", "Publisher": "Other"}},
        "services": {},
        "drivers": {},
        "svchost_groups": {},
        "autostart": {r"HKLM\Run": {}},
        "startup_approved": {r"HKLM\Run": {}},
        "critical": {"winlogon": {"Shell": "explorer.exe"}, "appinit": {"AppInit_DLLs": None}, "ifeo": {}},
        "ie": {r"HKU64\Main": {"Start Page": "about:blank"}},
        "bho": {},
        "context_menus": {},
        "overlays": {},
        "tasks": {},
        "dirs": {r"C:\Pup": {"files": {}, "count": 0, "bytes": 0, "truncated": False}},
        "top_level": {r"C:\Program Files": {"items": {}}},
        "pending_file_rename": [r"\??\C:\Pup\old.dll", "", r"\??\C:\Pup\a.exe", ""],
        "hosts": {"sha256": "bbb", "size": 12, "mtime": 2, "entries": 2},
        "processes": {},
    })
    targets = {
        "uninstall": ["PUP A"],
        "services": ["PupSvc"],
        "drivers": ["PupDrv"],
        "tasks": ["Pup/Task"],
        "autostart": ["Pup"],
        "paths": [r"C:\Pup"],
        "homepage": ["about:blank"],
    }
    return before, after, targets


def main():
    with tempfile.TemporaryDirectory(prefix="pup-snapshot-tests-") as work:
        code, out, err = run([SNAPSHOT, "--help"])
        check("snapshot-help", code == 0 and "--sections" in out, err)
        code, out, err = run([DIFF, "--help"])
        check("diff-help", code == 0 and "--targets" in out, err)

        snapshot_mod = load_script("snapshot_pup_state", SNAPSHOT)
        fake_args = types.SimpleNamespace(
            host="fixture-host", section_set={"uninstall", "pending"}, label="remote-auth",
            out=os.path.join(work, "remote-auth.json"), max_files=10, dirs=[], top=[])
        snap = snapshot_mod.Snapshot(fake_args)
        snap.denied_sections = {"uninstall", "pending"}
        snap.coverage = {"uninstall": "partial", "pending": "partial"}
        snap.errors = [{"section": "uninstall", "error": "access denied: fixture"}]
        snap.data = {"dirs": {}}
        data = snap.prepare()
        check("snapshot-remote-auth-hint",
              "net use" in snap.remote_auth_hint and "IPC$" in snap.remote_auth_hint and
              any(item.get("section") == "remote-auth" for item in data["meta"]["errors"]),
              snap.remote_auth_hint)
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(io.StringIO()):
            snap.write(data)
        check("snapshot-remote-auth-stderr", "warning:" in captured.getvalue() and "IPC$" in captured.getvalue(),
              captured.getvalue())

        summary = snapshot_mod.render_summary({
            "meta": {"coverage": {"uninstall": "partial", "processes": "unavailable"},
                     "errors": [{"section": "uninstall", "error": "fixture"}] * 4},
            "uninstall": {}, "processes": {},
        })
        check("snapshot-summary-does-not-write-zero",
              "| 卸载项 | 不完整（4 项错误） |" in summary and
              "| 进程 | 不可用 |" in summary and "| 卸载项 | 0 |" not in summary,
              summary)

        dir_summary = snapshot_mod.render_summary({
            "meta": {"coverage": {"dirs": "partial"},
                     "errors": [{"section": "dirs", "error": "access denied"}]},
            "dirs": {r"C:\Unreadable": {"state": "unreadable", "files": {}, "count": 0,
                                          "bytes": 0, "error": "access denied"}},
        })
        check("snapshot-summary-directory-not-zero",
              "| C:\\Unreadable | - | - | 不可读 |" in dir_summary and
              r"| C:\Unreadable | 0 | 0.0 |" not in dir_summary,
              dir_summary)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            empty_settings = snapshot_mod.parse_task_xml("<Task><Settings/></Task>")
        check("snapshot-empty-settings-no-warning",
              empty_settings["enabled"] is None and
              not any(issubclass(item.category, DeprecationWarning) for item in caught),
              repr([(item.category.__name__, str(item.message)) for item in caught]))
        check("snapshot-settings-enabled",
              snapshot_mod.parse_task_xml(
                  "<Task><Settings><Enabled>false</Enabled></Settings></Task>")["enabled"] == "false")

        # B3: svchost groups are named values, not subkeys.
        snap3 = snapshot_mod.Snapshot(types.SimpleNamespace(
            host="", section_set={"svchost", "ie", "shell"}, label="b3",
            out=os.path.join(work, "b3.json"), max_files=10, dirs=[], top=[]))
        snap3.values = lambda hive, path, section, *args, **kwargs: {
            "FixtureGp": ["FixtureSvcA", "FixtureSvcB"]}
        snap3.sec_svchost()
        check("snapshot-svchost-values",
              snap3.data["svchost_groups"].get("FixtureGp") == ["FixtureSvcA", "FixtureSvcB"],
              repr(snap3.data.get("svchost_groups")))

        # B3: machine SearchScopes live beside Main, not under Main.
        snap4 = snapshot_mod.Snapshot(types.SimpleNamespace(
            host="", section_set={"ie"}, label="b3-ie",
            out=os.path.join(work, "b3-ie.json"), max_files=10, dirs=[], top=[]))
        snap4.user_profiles = lambda section: []

        def fake_values(hive, path, section, *args, **kwargs):
            if path.endswith(r"Internet Explorer\Main"):
                return {"Start Page": "http://fixture/"}
            if path.endswith(r"Internet Explorer\SearchScopes"):
                return {"URL": "http://search.fixture/"}
            if path.endswith(r"SearchScopes\FixtureScope"):
                return {"URL": "http://search.fixture/"}
            return {}
        snap4.values = fake_values
        snap4.key_names = lambda hive, path, section, *args, **kwargs: (
            ["FixtureScope"] if path.endswith(r"Internet Explorer\SearchScopes") else [])
        snap4.sec_ie()
        scopes = [key for key in snap4.data["ie"] if "SearchScopes\\FixtureScope" in key]
        check("snapshot-searchscopes-machine-path",
              any(key.startswith("HKLM64\\SearchScopes\\") for key in scopes) and
              any(key.startswith("HKLM32\\SearchScopes\\") for key in scopes) and
              not any("Main\\SearchScopes" in key for key in scopes), repr(list(snap4.data["ie"])))

        # B3: default registry value is the empty string name, not None.
        snap5 = snapshot_mod.Snapshot(types.SimpleNamespace(
            host="", section_set={"shell"}, label="b3-shell",
            out=os.path.join(work, "b3-shell.json"), max_files=10, dirs=[], top=[]))
        snap5.user_profiles = lambda section: []
        names = []
        snap5.key_names = lambda hive, path, section, *args, **kwargs: (
            ["{FIXTURE}"] if "Browser Helper Objects" in path else [])
        snap5.value = lambda hive, path, name, section, *args, **kwargs: (
            names.append(name) or (r"C:\Fixture\bho.dll" if name == "" else None))
        snap5.sec_shell()
        check("snapshot-bho-default-value",
              "" in names and snap5.data["bho"][r"HKLM64\{FIXTURE}"]["InprocServer32"] == r"C:\Fixture\bho.dll",
              "names=%r bho=%r" % (names, snap5.data.get("bho")))

        missing_state = snapshot_mod.list_directory(os.path.join(work, "does-not-exist"), 10)
        denied = OSError(13, "access denied")
        denied.winerror = 5
        unreachable = OSError(53, "network path not found")
        unreachable.winerror = 53
        check("snapshot-directory-state-classification",
              missing_state["state"] == "missing" and
              snapshot_mod.path_error_state(denied) == "unreadable" and
              snapshot_mod.path_error_state(unreachable) == "unreachable",
              repr(missing_state))

        fixture = os.path.join(work, "fixture")
        os.makedirs(os.path.join(fixture, "sub"))
        with open(os.path.join(fixture, "a.txt"), "wb") as handle:
            handle.write(b"hello")
        with open(os.path.join(fixture, "sub", "b.bin"), "wb") as handle:
            handle.write(b"0123456789")
        snap = os.path.join(work, "snap.json")
        code, out, err = run([SNAPSHOT, "--label", "fixture", "--out", snap,
                              "--sections", "dirs", "--no-default-top", "--dir", fixture])
        check("snapshot-dirs-exit", code == 0, out + err)
        check("snapshot-dirs-summary", os.path.isfile(os.path.splitext(snap)[0] + ".md"))
        data = json.load(open(snap, encoding="utf-8"))
        entry = data["dirs"][fixture]
        check("snapshot-dirs-count", entry["count"] == 2 and entry["bytes"] == 15, str(entry))
        check("snapshot-dirs-coverage", data["meta"]["coverage"]["dirs"] == "ok", str(data["meta"]["coverage"]))

        snap_trunc = os.path.join(work, "trunc.json")
        code, out, err = run([SNAPSHOT, "--label", "trunc", "--out", snap_trunc,
                              "--sections", "dirs", "--no-default-top", "--max-files", "1",
                              "--dir", fixture])
        data = json.load(open(snap_trunc, encoding="utf-8"))
        check("snapshot-truncated-partial", code == 2 and data["meta"]["truncated"] is True,
              "exit=%d truncated=%r" % (code, data["meta"].get("truncated")))

        before, after, targets = fixture_pair()
        before_path = os.path.join(work, "before.json")
        after_path = os.path.join(work, "after.json")
        targets_path = os.path.join(work, "targets.json")
        json.dump(before, open(before_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after, open(after_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(targets, open(targets_path, "w", encoding="utf-8"), ensure_ascii=False)
        diff_md = os.path.join(work, "diff.md")
        diff_json = os.path.join(work, "diff.json")
        code, out, err = run([DIFF, before_path, after_path, "-o", diff_md, "--json", diff_json,
                              "--targets", targets_path])
        check("diff-targeted-exit", code == 0, out + err)
        result = json.load(open(diff_json, encoding="utf-8"))
        summary = result["summary"]
        check("diff-summary-counts",
              summary["uninstall_removed"] == 1 and summary["services_removed"] == 1 and
              summary["drivers_removed"] == 1 and summary["tasks_removed"] == 1 and
              summary["files_removed"] == 2 and summary["bytes_removed"] == 3000,
              str(summary))
        check("diff-pending-added", summary["pending_added"] == 1, str(summary))
        check("diff-no-unexpected", summary["unexpected_count"] == 0 and not result["coverage_gaps"],
              str(result.get("unexpected")))
        markdown = open(diff_md, encoding="utf-8").read()
        check("diff-markdown-sections",
              "## 卸载项" in markdown and "## 目录与文件" in markdown and
              "## 意外变化" in markdown and "2.9 KB" in markdown)
        check("diff-json-meta-only",
              "before" not in result and "after" not in result and
              result["snapshots"]["before"]["label"] == "before" and
              result["snapshots"]["after"]["label"] == "after")

        # An added uninstall entry is unexpected even with a targets file.
        after2 = json.loads(json.dumps(after))
        after2["uninstall"][r"HKLM64\NEW"] = {"DisplayName": "Unexpected Package"}
        after2_path = os.path.join(work, "after2.json")
        json.dump(after2, open(after2_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before_path, after2_path, "-o", os.path.join(work, "diff2.md"),
                              "--targets", targets_path])
        check("diff-added-is-unexpected", code == 2, "exit=%d" % code)

        # Missing coverage must be reported, not treated as a clean result.
        after3 = json.loads(json.dumps(after))
        after3["meta"]["coverage"]["processes"] = "unavailable"
        after3_path = os.path.join(work, "after3.json")
        json.dump(after3, open(after3_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before_path, after3_path, "-o", os.path.join(work, "diff3.md")])
        check("diff-coverage-gap-is-partial", code == 2, "exit=%d" % code)

        # An unavailable section on one side must not be reported as deletion.
        before4 = base_snapshot("before4")
        after4 = base_snapshot("after4")
        before4["services"] = {"PupSvc": {"DisplayName": "Pup", "ImagePath": r"C:\Pup\p.exe"}}
        after4["services"] = {}
        after4["meta"]["coverage"]["services"] = "unavailable"
        before4_path = os.path.join(work, "before4.json")
        after4_path = os.path.join(work, "after4.json")
        diff4_json = os.path.join(work, "diff4.json")
        diff4_md = os.path.join(work, "diff4.md")
        json.dump(before4, open(before4_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after4, open(after4_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before4_path, after4_path, "-o", diff4_md, "--json", diff4_json])
        result4 = json.load(open(diff4_json, encoding="utf-8"))
        markdown4 = open(diff4_md, encoding="utf-8").read()
        check("diff-unavailable-not-deleted",
              code == 2 and result4["summary"]["services_removed"] == 0 and
              result4["summary"]["unjudgeable_items"] >= 1 and
              result4["sections"]["services"]["judgeable"] is False and
              result4["sections"]["services"]["removed"] == [] and
              "不可判为删除" in markdown4 and "覆盖不完整" in markdown4,
              "exit=%d summary=%s" % (code, result4["summary"]))

        # Remote snapshots omit processes on both sides: design limitation, no gap.
        before5 = base_snapshot("before5")
        after5 = base_snapshot("after5")
        for item in (before5, after5):
            item["meta"]["host"] = "fixture-host"
            item["meta"]["coverage"]["processes"] = "unavailable"
        before5_path = os.path.join(work, "before5.json")
        after5_path = os.path.join(work, "after5.json")
        json.dump(before5, open(before5_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after5, open(after5_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before5_path, after5_path, "-o", os.path.join(work, "diff5.md")])
        check("diff-remote-processes-not-a-gap", code == 0, "exit=%d %s" % (code, out + err))

        # B2: two-sided unavailable on a non-process face is still a gap.
        before5b = base_snapshot("before5b")
        after5b = base_snapshot("after5b")
        for item in (before5b, after5b):
            item["meta"]["coverage"]["services"] = "unavailable"
        before5b_path = os.path.join(work, "before5b.json")
        after5b_path = os.path.join(work, "after5b.json")
        diff5b_json = os.path.join(work, "diff5b.json")
        diff5b_md = os.path.join(work, "diff5b.md")
        json.dump(before5b, open(before5b_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after5b, open(after5b_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before5b_path, after5b_path, "-o", diff5b_md, "--json", diff5b_json])
        result5b = json.load(open(diff5b_json, encoding="utf-8"))
        check("diff-two-sided-unavailable-is-gap",
              code == 2 and any("services" in gap for gap in result5b["coverage_gaps"]) and
              "两侧均不可用" in open(diff5b_md, encoding="utf-8").read(),
              "exit=%d gaps=%r" % (code, result5b.get("coverage_gaps")))

        # B1: unreadable directory must go through the real list_directory/sec_dirs
        # path; a hand-written "unreadable" field would not catch a WinError-5
        # regression in probe_path().
        def dir_snapshot(label, dir_entries, coverage_state="ok"):
            item = base_snapshot(label)
            item["meta"]["coverage"]["dirs"] = coverage_state
            item["dirs"] = dir_entries
            return item

        def take_dir_snapshot(label, path, patch_stat=False):
            item = base_snapshot(label)
            item["meta"]["coverage"]["dirs"] = "ok"
            fake_args = types.SimpleNamespace(
                host="", section_set={"dirs"}, label=label,
                out=os.path.join(work, "unused.json"), max_files=100,
                dirs=[path], top=[])
            snap = snapshot_mod.Snapshot(fake_args)
            if patch_stat:
                real_stat = snapshot_mod.os.stat

                def denied_stat(target, *args, **kwargs):
                    if os.path.normcase(str(target)) == os.path.normcase(str(path)):
                        exc = OSError(5, "access denied")
                        exc.winerror = 5
                        raise exc
                    return real_stat(target, *args, **kwargs)

                with mock.patch.object(snapshot_mod.os, "stat", side_effect=denied_stat):
                    snap.sec_dirs()
            else:
                snap.sec_dirs()
            item["dirs"] = snap.data["dirs"]
            item["meta"]["coverage"]["dirs"] = snap.coverage["dirs"]
            return item

        unreadable_dir = os.path.join(work, "unreadable-dir")
        os.makedirs(unreadable_dir)
        for index in range(5):
            with open(os.path.join(unreadable_dir, "f%d.txt" % index), "wb") as handle:
                handle.write(b"1234")
        before8 = take_dir_snapshot("before8", unreadable_dir)
        after8 = take_dir_snapshot("after8", unreadable_dir, patch_stat=True)
        check("snapshot-unreadable-state-from-real-chain",
              after8["dirs"][unreadable_dir]["state"] == "unreadable" and
              after8["meta"]["coverage"]["dirs"] == "partial",
              repr(after8["dirs"].get(unreadable_dir)))
        before8_path = os.path.join(work, "before8.json")
        after8_path = os.path.join(work, "after8.json")
        diff8_json = os.path.join(work, "diff8.json")
        diff8_md = os.path.join(work, "diff8.md")
        json.dump(before8, open(before8_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after8, open(after8_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before8_path, after8_path, "-o", diff8_md, "--json", diff8_json])
        result8 = json.load(open(diff8_json, encoding="utf-8"))
        check("diff-unreadable-directory-not-deleted",
              code == 2 and result8["summary"]["files_removed"] == 0 and
              result8["sections"]["dirs"]["unjudged_files"] == 5 and
              "不可判为删除" in open(diff8_md, encoding="utf-8").read(),
              "exit=%d summary=%s" % (code, result8["summary"]))

        gone_dir = os.path.join(work, "gone-dir")
        os.makedirs(gone_dir)
        for name, size in (("a", 10), ("b", 20), ("c", 30)):
            with open(os.path.join(gone_dir, name), "wb") as handle:
                handle.write(b"x" * size)
        before9 = take_dir_snapshot("before9", gone_dir)
        after9 = take_dir_snapshot("after9", gone_dir)
        # Explicit removal: the directory no longer exists in the after snapshot.
        missing_entry = snapshot_mod.list_directory(os.path.join(work, "definitely-gone"), 100)
        after9["dirs"][gone_dir] = missing_entry
        before9_path = os.path.join(work, "before9.json")
        after9_path = os.path.join(work, "after9.json")
        diff9_json = os.path.join(work, "diff9.json")
        json.dump(before9, open(before9_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after9, open(after9_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before9_path, after9_path, "-o", os.path.join(work, "diff9.md"),
                              "--json", diff9_json])
        result9 = json.load(open(diff9_json, encoding="utf-8"))
        check("diff-ok-to-missing-is-deletion",
              code == 0 and result9["summary"]["files_removed"] == 3 and
              result9["summary"]["bytes_removed"] == 60,
              "exit=%d summary=%s" % (code, result9["summary"]))

        # B: an entry absent from the after snapshot means "not collected", not deleted.
        before11 = take_dir_snapshot("before11", gone_dir)
        after11 = base_snapshot("after11")
        after11["dirs"] = {}
        before11_path = os.path.join(work, "before11.json")
        after11_path = os.path.join(work, "after11.json")
        diff11_json = os.path.join(work, "diff11.json")
        diff11_md = os.path.join(work, "diff11.md")
        json.dump(before11, open(before11_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after11, open(after11_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before11_path, after11_path, "-o", diff11_md, "--json", diff11_json])
        result11 = json.load(open(diff11_json, encoding="utf-8"))
        check("diff-absent-directory-is-not-deleted",
              code == 2 and result11["summary"]["files_removed"] == 0 and
              result11["sections"]["dirs"]["unjudged_files"] == 3 and
              "未采集" in open(diff11_md, encoding="utf-8").read(),
              "exit=%d summary=%s" % (code, result11["summary"]))

        # A: legacy snapshots without meta.coverage cannot count directory deletions.
        def legacy_snapshot(label):
            return {"schemaVersion": 1, "meta": {"label": label, "at": "2026-01-01T00:00:00+0800",
                                                  "computer": "LEGACY"}}

        before14 = legacy_snapshot("before14")
        after14 = legacy_snapshot("after14")
        before14["dirs"] = {r"C:\Legacy": {"files": {"a": [4321, 1, 1]},
                                            "count": 1, "bytes": 4321}}
        after14["dirs"] = {r"C:\Legacy": {"missing": True, "files": {}, "count": 0, "bytes": 0}}
        before14_path = os.path.join(work, "before14.json")
        after14_path = os.path.join(work, "after14.json")
        diff14_json = os.path.join(work, "diff14.json")
        diff14_md = os.path.join(work, "diff14.md")
        json.dump(before14, open(before14_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after14, open(after14_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before14_path, after14_path, "-o", diff14_md, "--json", diff14_json])
        result14 = json.load(open(diff14_json, encoding="utf-8"))
        check("diff-legacy-directory-is-unjudgeable",
              code == 2 and result14["summary"]["files_removed"] == 0 and
              result14["sections"]["dirs"]["unjudged_files"] == 1 and
              "覆盖未知" in open(diff14_md, encoding="utf-8").read(),
              "exit=%d summary=%s" % (code, result14["summary"]))

        before15 = legacy_snapshot("before15")
        after15 = legacy_snapshot("after15")
        before15["top_level"] = {r"C:\LegacyTop": {"items": {"Pup": [1, 1, 1]}}}
        after15["top_level"] = {r"C:\LegacyTop": {"missing": True, "items": {}}}
        before15_path = os.path.join(work, "before15.json")
        after15_path = os.path.join(work, "after15.json")
        diff15_json = os.path.join(work, "diff15.json")
        diff15_md = os.path.join(work, "diff15.md")
        json.dump(before15, open(before15_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after15, open(after15_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before15_path, after15_path, "-o", diff15_md, "--json", diff15_json])
        result15 = json.load(open(diff15_json, encoding="utf-8"))
        check("diff-legacy-top-is-unjudgeable",
              code == 2 and result15["sections"]["top"]["rows"][0]["judgeable"] is False and
              len(result15["sections"]["top"]["rows"][0]["unjudged_removed"]) == 1 and
              "覆盖未知" in open(diff15_md, encoding="utf-8").read(),
              "exit=%d top=%r" % (code, result15["sections"].get("top")))

        # B5: readable directory deletions and out-of-scope changes still report
        # even when another directory in the same section is unreadable.
        before13 = dir_snapshot("before13", {
            r"C:\Target": {"state": "ok", "files": {"t": [10, 1, 1]}, "count": 1, "bytes": 10},
            r"C:\Other": {"state": "ok", "files": {"o": [20, 1, 1]}, "count": 1, "bytes": 20},
        })
        after13 = dir_snapshot("after13", {
            r"C:\Target": {"state": "unreadable", "files": {}, "count": 0, "bytes": 0,
                           "error": "access denied"},
            r"C:\Other": {"state": "ok", "files": {}, "count": 0, "bytes": 0},
        }, "partial")
        before13_path = os.path.join(work, "before13.json")
        after13_path = os.path.join(work, "after13.json")
        targets13 = os.path.join(work, "targets13.json")
        diff13_json = os.path.join(work, "diff13.json")
        json.dump(before13, open(before13_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after13, open(after13_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump({"paths": [r"C:\Target"]}, open(targets13, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before13_path, after13_path, "-o", os.path.join(work, "diff13.md"),
                              "--json", diff13_json, "--targets", targets13])
        result13 = json.load(open(diff13_json, encoding="utf-8"))
        check("diff-readable-directory-still-reported",
              result13["summary"]["files_removed"] == 1 and
              any(r"C:\Other" in item for item in result13["unexpected"]),
              "summary=%s unexpected=%r" % (result13["summary"], result13.get("unexpected")))

        # B: a truncated after listing is not a deletion count.
        before12 = take_dir_snapshot("before12", gone_dir)
        after12 = take_dir_snapshot("after12", gone_dir)
        after12["dirs"][gone_dir]["truncated"] = True
        after12["dirs"][gone_dir]["files"] = {}
        after12["dirs"][gone_dir]["count"] = 0
        before12_path = os.path.join(work, "before12.json")
        after12_path = os.path.join(work, "after12.json")
        diff12_md = os.path.join(work, "diff12.md")
        diff12_json = os.path.join(work, "diff12.json")
        json.dump(before12, open(before12_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after12, open(after12_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before12_path, after12_path, "-o", diff12_md, "--json", diff12_json])
        result12 = json.load(open(diff12_json, encoding="utf-8"))
        check("diff-truncated-directory-is-not-deleted",
              code == 2 and result12["summary"]["files_removed"] == 0 and
              "截断" in open(diff12_md, encoding="utf-8").read(),
              "exit=%d summary=%s" % (code, result12["summary"]))

        before10 = base_snapshot("before10")
        after10 = base_snapshot("after10")
        before10["meta"]["coverage"]["top"] = "ok"
        after10["meta"]["coverage"]["top"] = "partial"
        before10["top_level"] = {r"C:\Top": {"state": "ok", "items": {"Pup": [1, 1, 1]}}}
        after10["top_level"] = {r"C:\Top": {"state": "unreadable", "items": {},
                                            "error": "access denied"}}
        before10_path = os.path.join(work, "before10.json")
        after10_path = os.path.join(work, "after10.json")
        diff10_md = os.path.join(work, "diff10.md")
        json.dump(before10, open(before10_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after10, open(after10_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before10_path, after10_path, "-o", diff10_md])
        check("diff-unreadable-top-not-deleted",
              code == 2 and "不可判为删除" in open(diff10_md, encoding="utf-8").read(),
              "exit=%d" % code)

        # Task command/argument changes must be visible as changed, not removed/added.
        before6 = base_snapshot("before6")
        after6 = base_snapshot("after6")
        before6["tasks"] = {"Pup/Task": {"actions": [{"type": "Exec", "command": "p.exe", "arguments": "/old"}],
                                         "author": "Vendor", "enabled": "true"}}
        after6["tasks"] = {"Pup/Task": {"actions": [{"type": "Exec", "command": "p.exe", "arguments": "/new"}],
                                        "author": "Vendor", "enabled": "true"}}
        before6_path = os.path.join(work, "before6.json")
        after6_path = os.path.join(work, "after6.json")
        diff6_json = os.path.join(work, "diff6.json")
        diff6_md = os.path.join(work, "diff6.md")
        json.dump(before6, open(before6_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after6, open(after6_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before6_path, after6_path, "-o", diff6_md, "--json", diff6_json])
        result6 = json.load(open(diff6_json, encoding="utf-8"))
        check("diff-task-value-change",
              result6["sections"]["tasks"]["changed"] and
              result6["summary"]["tasks_removed"] == 0 and
              "/old" in open(diff6_md, encoding="utf-8").read() and
              "/new" in open(diff6_md, encoding="utf-8").read(),
              "changed=%r" % result6["sections"]["tasks"].get("changed"))

        # Missing <Enabled> means default-enabled; null vs "true" is not a change.
        before7 = base_snapshot("before7")
        after7 = base_snapshot("after7")
        before7["tasks"] = {"Pup/Task": {"actions": [{"type": "Exec", "command": "p.exe", "arguments": "/run"}]}}
        after7["tasks"] = {"Pup/Task": {"actions": [{"type": "Exec", "command": "p.exe", "arguments": "/run"}],
                                        "enabled": "true"}}
        before7_path = os.path.join(work, "before7.json")
        after7_path = os.path.join(work, "after7.json")
        diff7_json = os.path.join(work, "diff7.json")
        json.dump(before7, open(before7_path, "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(after7, open(after7_path, "w", encoding="utf-8"), ensure_ascii=False)
        code, out, err = run([DIFF, before7_path, after7_path, "-o", os.path.join(work, "diff7.md"),
                              "--json", diff7_json])
        result7 = json.load(open(diff7_json, encoding="utf-8"))
        check("diff-task-default-enabled-not-change",
              result7["sections"]["tasks"]["changed"] == [],
              "changed=%r" % result7["sections"]["tasks"].get("changed"))

    if FAILURES:
        print("FAILED: " + ", ".join(FAILURES))
        return 1
    print("all snapshot/diff checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
