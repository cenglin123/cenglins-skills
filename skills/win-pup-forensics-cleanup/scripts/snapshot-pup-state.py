# -*- coding: utf-8 -*-
"""Read-only PUP state snapshot for before/after auditing.

Captures uninstall entries, services/drivers, svchost groups, autostart and
StartupApproved, Winlogon/AppInit/IFEO, IE homepage/SearchScopes, BHO/context
menu/shell icon overlays, scheduled tasks, related directory listings, top-level
directory entries, PendingFileRenameOperations, hosts and the local process list.

Works against the local machine and, for registry/tasks/files, against a remote
machine reachable over SMB + RemoteRegistry (see references/remote-forensics.md).
The process list is local only; remote process/memory/event-log deltas are out of
scope and are marked unavailable rather than reported as "gone".

Usage examples:
  python snapshot-pup-state.py --label baseline --out case/snapshots/baseline.json
  python snapshot-pup-state.py --label after --out after.json \
      --dir "C:\\Program Files (x86)\\Vendor" --dir "C:\\ProgramData\\Vendor"
  python snapshot-pup-state.py --host <host> --label baseline --out baseline.json

Exit codes: 0 complete; 2 partial (some section unavailable/truncated, see
meta.coverage and meta.errors); 1 fatal (no snapshot written or bad input).
"""
import argparse
import codecs
import csv
import hashlib
import json
import os
import shutil
import stat as statmod
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

try:
    import winreg
except ImportError:  # pragma: no cover - only on non-Windows hosts
    winreg = None

SCHEMA_VERSION = 1
ALL_SECTIONS = (
    "uninstall", "services", "svchost", "autostart", "startup", "critical",
    "ie", "shell", "tasks", "dirs", "top", "pending", "hosts", "processes",
)
REGISTRY_SECTIONS = {
    "uninstall", "services", "svchost", "autostart", "startup", "critical",
    "ie", "shell", "pending",
}
# KEY_READ must always be combined with the WOW64 view flag.
# Passing only KEY_WOW64_* makes OpenKey fail with access denied; callers that
# swallow that error see an empty result.
READ64 = getattr(winreg, "KEY_READ", 0) | getattr(winreg, "KEY_WOW64_64KEY", 0)

UNINSTALL_PATHS = (
    ("HKLM64", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKLM32", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
)
RUN_SUBPATHS = (
    r"Software\Microsoft\Windows\CurrentVersion\Run",
    r"Software\Microsoft\Windows\CurrentVersion\RunOnce",
    r"Software\Microsoft\Windows\CurrentVersion\RunServices",
    r"Software\Microsoft\Windows\CurrentVersion\RunServicesOnce",
    r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer\Run",
    r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
    r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce",
)
STARTUP_SUBKEYS = ("Run", "Run32", "RunOnce", "RunOnce32", "StartupFolder")
CONTEXT_MENU_PATHS = (
    r"SOFTWARE\Classes\*\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\Directory\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\Directory\Background\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\Folder\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\Drive\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\AllFilesystemObjects\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\WOW6432Node\*\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\WOW6432Node\Directory\shellex\ContextMenuHandlers",
    r"SOFTWARE\Classes\WOW6432Node\Folder\shellex\ContextMenuHandlers",
)
DEFAULT_TOP_DIRS = (
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
    r"C:\Users\Public\Desktop",
    r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
)


class Snapshot(object):
    def __init__(self, args):
        self.args = args
        self.host = args.host or ""
        self.local = not self.host
        self.errors = []
        self.warnings = []
        self.denied_sections = set()
        self.remote_auth_hint = ""
        self.coverage = {name: "skipped" for name in ALL_SECTIONS if name in args.section_set}
        self.sections = args.section_set
        self.roots = {}
        self.data = {"schemaVersion": SCHEMA_VERSION}

    # ---------- helpers ----------
    def err(self, section, message):
        text = str(message)
        self.errors.append({"section": section, "error": text})
        lowered = text.lower()
        if "access denied" in lowered or "winerror 5" in lowered or "拒绝访问" in text:
            self.denied_sections.add(section)
        if self.coverage.get(section) != "unavailable":
            self.coverage[section] = "partial"

    def unavailable(self, section, message):
        self.errors.append({"section": section, "error": str(message)})
        self.coverage[section] = "unavailable"

    def warn(self, message):
        self.warnings.append(str(message))

    def done(self, section):
        """Mark a section complete unless a read already downgraded it."""
        if self.coverage.get(section) in (None, "skipped"):
            self.coverage[section] = "ok"

    def reg_root(self, hive):
        if hive in self.roots:
            return self.roots[hive]
        if winreg is None:
            raise RuntimeError("winreg is unavailable; run on Windows")
        if self.local:
            root = getattr(winreg, "HKEY_" + hive)
        else:
            root = winreg.ConnectRegistry("\\\\" + self.host, getattr(winreg, "HKEY_" + hive))
        self.roots[hive] = root
        return root

    def open_key(self, hive, path, section, access=READ64, strict=True):
        try:
            return winreg.OpenKey(self.reg_root(hive), path, 0, access)
        except FileNotFoundError:
            return None
        except PermissionError as exc:
            if strict:
                self.err(section, "access denied: %s: %s" % (path, exc))
            else:
                self.warn("access denied (optional value skipped): %s" % path)
            return None
        except OSError as exc:
            if strict:
                self.err(section, "cannot open %s\\%s: %s" % (hive, path, exc))
            else:
                self.warn("cannot open (optional value skipped): %s\\%s" % (hive, path))
            return None

    def key_names(self, hive, path, section, access=READ64, strict=True):
        key = self.open_key(hive, path, section, access, strict)
        if key is None:
            return []
        names = []
        try:
            for index in range(winreg.QueryInfoKey(key)[0]):
                try:
                    names.append(winreg.EnumKey(key, index))
                except OSError as exc:
                    self.err(section, "cannot enumerate %s\\%s[%d]: %s" % (hive, path, index, exc))
        finally:
            winreg.CloseKey(key)
        for name in names:
            if name != name.strip() or name == "*":
                self.warn("registry key name needs literal handling: %s\\%s\\%r" % (hive, path, name))
        return names

    def values(self, hive, path, section, access=READ64, strict=True):
        key = self.open_key(hive, path, section, access, strict)
        if key is None:
            return {}
        result = {}
        try:
            for index in range(winreg.QueryInfoKey(key)[1]):
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError as exc:
                    self.err(section, "cannot read value %s\\%s[%d]: %s" % (hive, path, index, exc))
                    continue
                result[name] = jsonable(value)
        finally:
            winreg.CloseKey(key)
        return result

    def value(self, hive, path, name, section, access=READ64, strict=True):
        return self.values(hive, path, section, access, strict).get(name)

    def user_profiles(self, section):
        """Return [(sid, profile_path)] for loaded human user hives under HKU."""
        profiles = {}
        base = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
        for sid in self.key_names("LOCAL_MACHINE", base, section):
            if not sid.startswith("S-1-5-21-"):
                continue
            profile = self.value("LOCAL_MACHINE", base + "\\" + sid, "ProfileImagePath", section)
            if profile:
                profiles[sid] = profile
        return sorted(profiles.items())

    def unc(self, path):
        """Map C:\\x to \\\\host\\C$\\x for remote file reads."""
        if self.local or path.startswith("\\\\"):
            return path
        drive, tail = os.path.splitdrive(path)
        if not drive:
            return path
        return "\\\\%s\\%s$%s" % (self.host, drive[0], tail)

    # ---------- sections ----------
    def sec_uninstall(self):
        result = {}
        entries = list(UNINSTALL_PATHS)
        for sid, _profile in self.user_profiles("uninstall"):
            entries.append(("HKU\\%s" % sid, sid + r"\Software\Microsoft\Windows\CurrentVersion\Uninstall"))
            entries.append(("HKU\\%s-32" % sid, sid + r"\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"))
        for label, path in entries:
            for name in self.key_names("LOCAL_MACHINE" if not label.startswith("HKU") else "USERS",
                                       path, "uninstall"):
                full = path + "\\" + name
                hive = "LOCAL_MACHINE" if not label.startswith("HKU") else "USERS"
                values = self.values(hive, full, "uninstall")
                if values.get("DisplayName"):
                    result["%s\\%s" % (label, name)] = {
                        key: values.get(key) for key in (
                            "DisplayName", "DisplayVersion", "Publisher", "InstallDate",
                            "InstallLocation", "UninstallString", "QuietUninstallString",
                            "DisplayIcon", "SystemComponent", "ParentKeyName",
                        )
                    }
        self.data["uninstall"] = result
        self.done("uninstall")

    def sec_services(self):
        root = r"SYSTEM\CurrentControlSet\Services"
        services, drivers = {}, {}
        names = self.key_names("LOCAL_MACHINE", root, "services")
        if not names:
            self.unavailable("services", "service registry root not readable")
        for name in names:
            base = root + "\\" + name
            values = self.values("LOCAL_MACHINE", base, "services")
            kind = values.get("Type")
            if not isinstance(kind, int):
                kind = 0
            record = {
                "DisplayName": values.get("DisplayName"),
                "ImagePath": values.get("ImagePath"),
                "Start": values.get("Start"),
                "Type": kind,
                "ObjectName": values.get("ObjectName"),
                "Description": values.get("Description"),
                "ServiceDll": self.value("LOCAL_MACHINE", base + r"\Parameters", "ServiceDll", "services", strict=False),
                "ParametersImagePath": self.value("LOCAL_MACHINE", base + r"\Parameters", "ImagePath", "services", strict=False),
                "Group": values.get("Group"),
            }
            if kind & 1 or kind & 2:
                drivers[name] = record
            else:
                services[name] = record
        self.data["services"] = services
        self.data["drivers"] = drivers
        if not drivers and names:
            self.err("services", "no drivers classified; check Type values")
        self.done("services")

    def sec_svchost(self):
        path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Svchost"
        # Groups are named REG_MULTI_SZ values under this key, not subkeys.
        groups = self.values("LOCAL_MACHINE", path, "svchost")
        self.data["svchost_groups"] = groups
        self.done("svchost")

    def sec_autostart(self):
        autostart = {}
        approved = {}
        for path in RUN_SUBPATHS:
            values = self.values("LOCAL_MACHINE", path, "autostart")
            if values:
                autostart["HKLM\\" + path] = values
        for sid, profile in self.user_profiles("autostart"):
            for path in RUN_SUBPATHS:
                full = sid + "\\" + path
                values = self.values("USERS", full, "autostart")
                if values:
                    autostart["HKU\\%s\\%s" % (profile, path)] = values
        for sub in STARTUP_SUBKEYS:
            path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\\" + sub
            values = self.values("LOCAL_MACHINE", path, "startup")
            if values:
                approved["HKLM\\" + path] = values
        for sid, profile in self.user_profiles("autostart"):
            for sub in STARTUP_SUBKEYS:
                path = sid + r"\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\\" + sub
                values = self.values("USERS", path, "startup")
                if values:
                    approved["HKU\\%s\\%s" % (profile, path)] = values
        self.data["autostart"] = autostart
        self.data["startup_approved"] = approved
        self.done("autostart")
        self.done("startup")

    def sec_critical(self):
        winlogon = {}
        for name in ("Shell", "Userinit", "AppInit_DLLs", "LoadAppInit_DLLs", "GinaDLL", "Taskman"):
            winlogon[name] = self.value("LOCAL_MACHINE",
                                        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon",
                                        name, "critical")
        appinit = self.values("LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Windows", "critical")
        appinit = {name: appinit.get(name) for name in ("AppInit_DLLs", "LoadAppInit_DLLs", "IconServiceLib")}
        appinit32 = self.values("LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Microsoft\Windows NT\CurrentVersion\Windows", "critical")
        appinit32 = {name: appinit32.get(name) for name in ("AppInit_DLLs", "LoadAppInit_DLLs")}
        ifeo = {}
        path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
        for name in self.key_names("LOCAL_MACHINE", path, "critical"):
            full = path + "\\" + name
            values = self.values("LOCAL_MACHINE", full, "critical")
            if values.get("Debugger") or values.get("VerifierDlls") or values.get("GlobalFlag"):
                ifeo[name] = {key: values.get(key) for key in ("Debugger", "VerifierDlls", "GlobalFlag")}
        self.data["critical"] = {
            "winlogon": winlogon,
            "appinit": appinit,
            "appinit32": appinit32,
            "ifeo": ifeo,
        }
        self.done("critical")

    def sec_ie(self):
        ie = {}
        sources = [
            ("HKLM64", "LOCAL_MACHINE", r"SOFTWARE\Microsoft\Internet Explorer"),
            ("HKLM32", "LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Microsoft\Internet Explorer"),
            ("HKLM64-policy", "LOCAL_MACHINE", r"SOFTWARE\Policies\Microsoft\Internet Explorer"),
        ]
        for label, hive, base in sources:
            values = self.values(hive, base + r"\Main", "ie")
            if values:
                ie[label] = values
            self._collect_scopes(ie, label, hive, base + r"\SearchScopes")
        for sid, profile in self.user_profiles("ie"):
            for label, base in (
                ("HKU64", sid + r"\Software\Microsoft\Internet Explorer"),
                ("HKU32", sid + r"\Software\WOW6432Node\Microsoft\Internet Explorer"),
            ):
                prefix = "%s\\%s" % (profile, label)
                values = self.values("USERS", base + r"\Main", "ie")
                if values:
                    ie[prefix] = values
                self._collect_scopes(ie, prefix, "USERS", base + r"\SearchScopes")
        self.data["ie"] = ie
        self.done("ie")

    def _collect_scopes(self, result, label, hive, path):
        for scope in self.key_names(hive, path, "ie"):
            full = path + "\\" + scope
            values = self.values(hive, full, "ie")
            if values:
                result["%s\\SearchScopes\\%s" % (label, scope)] = values

    def sec_shell(self):
        bho = {}
        for label, hive, base, clsid_root in (
            ("HKLM64", "LOCAL_MACHINE",
             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects",
             r"SOFTWARE\Classes\CLSID"),
            ("HKLM32", "LOCAL_MACHINE",
             r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects",
             r"SOFTWARE\Classes\WOW6432Node\CLSID"),
        ):
            for clsid in self.key_names(hive, base, "shell"):
                bho["%s\\%s" % (label, clsid)] = {
                    "InprocServer32": self.value(hive, clsid_root + "\\" + clsid + r"\InprocServer32", "", "shell"),
                }
        for sid, profile in self.user_profiles("shell"):
            for label, base, clsid_root in (
                ("HKU64", sid + r"\Software\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects",
                 sid + r"\Software\Classes\CLSID"),
                ("HKU32", sid + r"\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Explorer\Browser Helper Objects",
                 sid + r"\Software\Classes\WOW6432Node\CLSID"),
            ):
                for clsid in self.key_names("USERS", base, "shell"):
                    bho["%s\\%s\\%s" % (profile, label, clsid)] = {
                        "InprocServer32": self.value("USERS", clsid_root + "\\" + clsid + r"\InprocServer32", "", "shell"),
                    }
        context = {}
        for path in CONTEXT_MENU_PATHS:
            for name in self.key_names("LOCAL_MACHINE", path, "shell"):
                full = path + "\\" + name
                values = self.values("LOCAL_MACHINE", full, "shell")
                if values:
                    context[full] = values
        for sid, profile in self.user_profiles("shell"):
            for path in (
                sid + r"\Software\Classes\*\shellex\ContextMenuHandlers",
                sid + r"\Software\Classes\Directory\shellex\ContextMenuHandlers",
                sid + r"\Software\Classes\Directory\Background\shellex\ContextMenuHandlers",
                sid + r"\Software\Classes\Folder\shellex\ContextMenuHandlers",
            ):
                for name in self.key_names("USERS", path, "shell"):
                    full = path + "\\" + name
                    values = self.values("USERS", full, "shell")
                    if values:
                        context["HKU\\" + full] = values
        overlays = {}
        for label, path in (
            ("HKLM64", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\ShellIconOverlayIdentifiers"),
            ("HKLM32", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Explorer\ShellIconOverlayIdentifiers"),
        ):
            for name in self.key_names("LOCAL_MACHINE", path, "shell"):
                overlays["%s\\%s" % (label, name)] = self.values("LOCAL_MACHINE", path + "\\" + name, "shell")
        for sid, profile in self.user_profiles("shell"):
            path = sid + r"\Software\Microsoft\Windows\CurrentVersion\Explorer\ShellIconOverlayIdentifiers"
            for name in self.key_names("USERS", path, "shell"):
                overlays["%s\\HKU\\%s" % (profile, name)] = self.values("USERS", path + "\\" + name, "shell")
        self.data["bho"] = bho
        self.data["context_menus"] = context
        self.data["overlays"] = overlays
        self.done("shell")

    def task_dir(self):
        if self.local:
            return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "Tasks")
        return "\\\\%s\\%s$\\Windows\\System32\\Tasks" % (self.host, self.args.system_drive)

    def sec_tasks(self):
        root = self.task_dir()
        tasks = {}
        if not os.path.isdir(root):
            self.unavailable("tasks", "task directory not readable: %s" % root)
            self.data["tasks"] = tasks
            return

        def on_error(exc):
            self.err("tasks", "cannot walk %s: %s" % (root, exc))

        for current, dirs, files in os.walk(root, onerror=on_error):
            for name in files:
                full = os.path.join(current, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                try:
                    size = os.path.getsize(full)
                    if size > self.args.max_task_bytes:
                        tasks[rel] = {"parse_error": "task XML larger than %d bytes" % self.args.max_task_bytes}
                        self.err("tasks", "task XML truncated at cap: %s" % rel)
                        continue
                    with open(full, "rb") as handle:
                        raw = handle.read(self.args.max_task_bytes)
                except OSError as exc:
                    tasks[rel] = {"parse_error": "read failed: %s" % exc}
                    self.err("tasks", "cannot read task %s: %s" % (rel, exc))
                    continue
                text = decode_task_xml(raw)
                if text is None:
                    tasks[rel] = {"parse_error": "cannot decode task XML"}
                    self.err("tasks", "cannot decode task %s" % rel)
                    continue
                try:
                    tasks[rel] = parse_task_xml(text)
                except ET.ParseError as exc:
                    tasks[rel] = {"parse_error": "XML parse error: %s" % exc}
                    self.err("tasks", "cannot parse task %s: %s" % (rel, exc))
        self.data["tasks"] = tasks
        self.done("tasks")

    def sec_dirs(self):
        result = {}
        for path in self.args.dirs:
            entry = list_directory(self.unc(path), self.args.max_files)
            entry["sourcePath"] = path
            if entry.get("state") in ("unreadable", "unreachable"):
                self.err("dirs", "%s: %s (%s)" % (path, entry["state"], entry.get("error", "")))
            if entry.get("truncated"):
                self.err("dirs", "%s: listing truncated at %d files" % (path, self.args.max_files))
            result[path] = entry
        self.data["dirs"] = result
        self.done("dirs")

    def sec_top(self):
        result = {}
        for path in self.args.top:
            entry = list_top_level(self.unc(path))
            if entry.get("state") in ("unreadable", "unreachable"):
                self.err("top", "%s: %s (%s)" % (path, entry["state"], entry.get("error", "")))
            result[path] = entry
        self.data["top_level"] = result
        self.done("top")

    def sec_pending(self):
        path = r"SYSTEM\CurrentControlSet\Control\Session Manager"
        pending = self.value("LOCAL_MACHINE", path, "PendingFileRenameOperations", "pending")
        if isinstance(pending, str):
            pending = [pending]
        self.data["pending_file_rename"] = pending or []
        self.done("pending")

    def sec_hosts(self):
        system_root = os.environ.get("SystemRoot", r"C:\Windows") if self.local else \
            "%s:\\Windows" % self.args.system_drive
        path = os.path.join(system_root, "System32", "drivers", "etc", "hosts")
        real = self.unc(path)
        try:
            with open(real, "rb") as handle:
                data = handle.read()
            stat = os.stat(real)
            lines = data.decode("utf-8", "replace").splitlines()
            self.data["hosts"] = {
                "path": path,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
                "mtime": int(stat.st_mtime),
                "entries": sum(1 for line in lines if line.strip() and not line.lstrip().startswith("#")),
            }
        except OSError as exc:
            self.data["hosts"] = {"path": path, "error": str(exc)}
            self.err("hosts", "%s: %s" % (path, exc))
        self.done("hosts")

    def sec_processes(self):
        if not self.local:
            self.data["processes"] = {}
            self.data["process_source"] = "unavailable-remote"
            self.warn("remote process listing is not collected; use SCM-guided tasklist and treat as partial evidence")
            self.coverage["processes"] = "unavailable"
            return
        processes, source, error = collect_processes()
        self.data["processes"] = processes
        self.data["process_source"] = source
        if error:
            self.err("processes", error)
        self.done("processes")

    # ---------- run ----------
    def run(self):
        order = [
            ("uninstall", self.sec_uninstall),
            ("services", self.sec_services),
            ("svchost", self.sec_svchost),
            ("autostart", self.sec_autostart),
            ("critical", self.sec_critical),
            ("ie", self.sec_ie),
            ("shell", self.sec_shell),
            ("tasks", self.sec_tasks),
            ("dirs", self.sec_dirs),
            ("top", self.sec_top),
            ("pending", self.sec_pending),
            ("hosts", self.sec_hosts),
            ("processes", self.sec_processes),
        ]
        # sec_autostart also fills startup; no separate alias needed.
        for section, function in order:
            if section not in self.sections:
                continue
            try:
                function()
            except Exception as exc:  # keep the remaining sections collectable
                self.unavailable(section, "%s: %s" % (type(exc).__name__, exc))
        prepared = self.prepare()
        self.write(prepared)
        return 0 if all(v == "ok" for v in self.coverage.values()) and not self.data["meta"]["truncated"] else 2

    def prepare(self):
        truncated = any(entry.get("truncated") for entry in self.data.get("dirs", {}).values())
        computer = self.host or os.environ.get("COMPUTERNAME", "")
        if self.host:
            requested_registry = self.sections & REGISTRY_SECTIONS
            if requested_registry and requested_registry <= self.denied_sections:
                self.remote_auth_hint = (
                    "远程注册表全部被拒：多半是没有已认证的 IPC$ 会话（winreg 使用当前登录令牌）。"
                    "先执行 net use \\\\%s\\IPC$ /user:<账号> * 再重跑；"
                    "收尾用 net use \\\\%s\\IPC$ /delete（不要删除别人的会话）。"
                    % (self.host, self.host)
                )
                self.errors.append({"section": "remote-auth", "error": self.remote_auth_hint})
        self.data["meta"] = {
            "schemaVersion": SCHEMA_VERSION,
            "label": self.args.label,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "host": self.host,
            "computer": computer,
            "sections": sorted(self.sections),
            "coverage": self.coverage,
            "errors": self.errors,
            "warnings": self.warnings,
            "truncated": truncated,
            "maxFiles": self.args.max_files,
            "dirs": list(self.args.dirs),
            "top": list(self.args.top),
        }
        return self.data

    def write(self, data):
        out = os.path.abspath(self.args.out)
        parent = os.path.dirname(out)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True)
        with open(out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
        summary = os.path.splitext(out)[0] + ".md"
        with open(summary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(render_summary(data))
        print("snapshot written: " + out)
        print("summary written: " + summary)
        print("coverage: " + ", ".join("%s=%s" % item for item in sorted(self.coverage.items())))
        if self.remote_auth_hint:
            sys.stderr.write("warning: " + self.remote_auth_hint + "\n")
            sys.stderr.flush()
        if self.errors:
            print("partial: %d section error(s); see meta.errors" % len(self.errors))


def jsonable(value):
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value


def decode_task_xml(raw):
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16")
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig")
    for encoding in ("utf-8", "utf-16-le"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def child_text(node, name):
    for child in node:
        if local_name(child.tag) == name:
            return child.text
    return None


def child(node, name):
    for item in node:
        if local_name(item.tag) == name:
            return item
    return None


def parse_task_xml(text):
    root = ET.fromstring(text)
    registration = child(root, "RegistrationInfo")
    actions = []
    actions_node = child(root, "Actions")
    if actions_node is not None:
        for action in actions_node:
            kind = local_name(action.tag)
            record = {"type": kind}
            if kind == "Exec":
                record["command"] = child_text(action, "Command")
                record["arguments"] = child_text(action, "Arguments")
                record["workingDirectory"] = child_text(action, "WorkingDirectory")
            elif kind == "ComHandler":
                record["classId"] = child_text(action, "ClassId")
            actions.append(record)
    triggers = []
    triggers_node = child(root, "Triggers")
    if triggers_node is not None:
        for trigger in triggers_node:
            triggers.append({
                "type": local_name(trigger.tag),
                "enabled": child_text(trigger, "Enabled"),
            })
    principal = child(root, "Principals")
    principal_record = {}
    if principal is not None:
        first = next(iter(principal), None)
        if first is not None:
            principal_record = {
                "userId": child_text(first, "UserId"),
                "runLevel": child_text(first, "RunLevel"),
                "groupId": child_text(first, "GroupId"),
            }
    settings = child(root, "Settings")
    return {
        "uri": child_text(root, "URI"),
        "author": child_text(root, "Author") or (child_text(registration, "Author") if registration is not None else None),
        "enabled": child_text(settings, "Enabled") if settings is not None else None,
        "hidden": child_text(settings, "Hidden") if settings is not None else None,
        "actions": actions,
        "triggers": triggers,
        "principal": principal_record,
    }


def path_error_state(exc):
    code = getattr(exc, "winerror", None)
    if code in (53, 64, 67, 1231):
        return "unreachable"
    return "unreadable"


def probe_path(path):
    """Return (state, detail): ok / missing / unreadable / unreachable."""
    try:
        info = os.stat(path)
    except OSError as exc:
        code = getattr(exc, "winerror", None)
        if code in (53, 64, 67, 1231):
            return "unreachable", str(exc)
        if code in (2, 3) or isinstance(exc, FileNotFoundError):
            return "missing", "path does not exist"
        return "unreadable", str(exc)
    if not statmod.S_ISDIR(info.st_mode):
        return "missing", "not a directory"
    return "ok", ""


def list_directory(path, max_files):
    state, detail = probe_path(path)
    result = {"state": state, "files": {}, "truncated": False, "reparse_skipped": [], "count": 0, "bytes": 0}
    if state != "ok":
        result["missing"] = state == "missing"
        if detail:
            result["error"] = detail
        return result
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            result["state"] = path_error_state(exc)
            result["error"] = "%s: %s" % (current, exc)
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                result["state"] = path_error_state(exc)
                result["error"] = "%s: %s" % (entry.path, exc)
                continue
            rel = os.path.relpath(entry.path, path).replace(os.sep, "/")
            attrs = getattr(info, "st_file_attributes", 0)
            if entry.is_dir(follow_symlinks=False):
                if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
                    result["reparse_skipped"].append(rel)
                    continue
                stack.append(entry.path)
                continue
            if result["count"] >= max_files:
                result["truncated"] = True
                return result
            result["files"][rel] = [info.st_size, int(info.st_mtime), int(info.st_ctime)]
            result["count"] += 1
            result["bytes"] += info.st_size
            if attrs & 0x0400:
                result["reparse_skipped"].append(rel)
    return result


def list_top_level(path):
    state, detail = probe_path(path)
    result = {"state": state, "items": {}}
    if state != "ok":
        result["missing"] = state == "missing"
        if detail:
            result["error"] = detail
        return result
    try:
        for entry in os.scandir(path):
            try:
                info = entry.stat(follow_symlinks=False)
                result["items"][entry.name] = [1 if entry.is_dir(follow_symlinks=False) else 0,
                                               int(info.st_mtime), int(info.st_ctime)]
            except OSError as exc:
                result["items"][entry.name] = None
                result["state"] = path_error_state(exc)
                result["error"] = "%s: %s" % (entry.path, exc)
    except OSError as exc:
        result["state"] = path_error_state(exc)
        result["error"] = "%s: %s" % (path, exc)
    return result


def collect_processes():
    first_error = ""
    powershell = None
    for name in ("powershell.exe", "pwsh.exe"):
        for candidate in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                       "System32", "WindowsPowerShell", "v1.0", name), name):
            if os.path.isfile(candidate):
                powershell = candidate
                break
        if not powershell:
            powershell = shutil.which(name)
        if powershell:
            break
    if powershell:
        script = ("$ErrorActionPreference='Stop'; "
                  "Get-CimInstance Win32_Process | Select-Object ProcessId,Name,ExecutablePath | "
                  "ConvertTo-Json -Compress")
        try:
            proc = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                  capture_output=True, text=True, timeout=120)
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if isinstance(data, dict):
                    data = [data]
                result = {}
                for item in data:
                    pid = item.get("ProcessId")
                    name = item.get("Name") or ""
                    result["%s|%s" % (pid, name)] = {"name": name, "path": item.get("ExecutablePath")}
                return result, "cim", None
            first_error = "CIM process query returned exit %d" % proc.returncode
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            first_error = "CIM process query failed: %s" % exc
    else:
        first_error = "PowerShell not found"
    try:
        proc = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return {}, "unavailable", first_error + "; tasklist exit %d" % proc.returncode
        result = {}
        for row in csv.reader(proc.stdout.splitlines()):
            if len(row) < 2:
                continue
            name, pid = row[0], row[1]
            result["%s|%s" % (pid, name)] = {"name": name, "path": None}
        return result, "tasklist", first_error
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, "unavailable", first_error + "; tasklist failed: %s" % exc


def render_summary(data):
    meta = data.get("meta", {})
    coverage = meta.get("coverage", {})

    def status_cell(section, count):
        state = coverage.get(section, "skipped")
        if state == "ok":
            return str(count)
        if state == "unavailable":
            return "不可用"
        if state == "skipped":
            return "未采集"
        errors = sum(1 for item in meta.get("errors", []) if item.get("section") == section)
        return "不完整（%d 项错误）" % errors if errors else "不完整"

    lines = [
        "# 状态快照：%s" % meta.get("label", ""),
        "",
        "- 时间：%s" % meta.get("at", ""),
        "- 主机：%s" % (meta.get("host") or meta.get("computer") or "local"),
        "- 覆盖：%s" % "，".join("%s=%s" % (key, value) for key, value in sorted(coverage.items())),
        "",
        "| 类别 | 数量/状态 |",
        "| --- | --- |",
        "| 卸载项 | %s |" % status_cell("uninstall", len(data.get("uninstall", {}))),
        "| 服务 | %s |" % status_cell("services", len(data.get("services", {}))),
        "| 驱动 | %s |" % status_cell("services", len(data.get("drivers", {}))),
        "| svchost 私有组 | %s |" % status_cell("svchost", len(data.get("svchost_groups", {}))),
        "| 自启动键 | %s |" % status_cell("autostart", len(data.get("autostart", {}))),
        "| StartupApproved 键 | %s |" % status_cell("startup", len(data.get("startup_approved", {}))),
        "| BHO | %s |" % status_cell("shell", len(data.get("bho", {}))),
        "| 右键扩展 | %s |" % status_cell("shell", len(data.get("context_menus", {}))),
        "| 图标叠加 | %s |" % status_cell("shell", len(data.get("overlays", {}))),
        "| 计划任务 | %s |" % status_cell("tasks", len(data.get("tasks", {}))),
        "| 进程 | %s |" % status_cell("processes", len(data.get("processes", {}))),
        "| PendingFileRenameOperations | %s |" % status_cell("pending", len(data.get("pending_file_rename", []))),
        "| 相关目录 | %s |" % status_cell("dirs", sum((item.get("count") or 0) for item in data.get("dirs", {}).values())),
        "",
    ]
    dirs = data.get("dirs", {})
    if dirs:
        lines += ["| 目录 | 文件数 | 大小(MB) | 状态 |", "| --- | --- | --- | --- |"]
        dir_state = coverage.get("dirs", "skipped")
        for path, info in sorted(dirs.items()):
            entry_state = info.get("state") or ("missing" if info.get("missing") else "ok")
            if dir_state in ("unavailable", "skipped") and entry_state == "ok":
                entry_state = "unavailable" if dir_state == "unavailable" else "skipped"
            if entry_state == "unreadable":
                count_text, size_text, state = "-", "-", "不可读"
            elif entry_state == "unreachable":
                count_text, size_text, state = "-", "-", "不可达"
            elif entry_state == "unavailable":
                count_text, size_text, state = "-", "-", "不可用"
            elif entry_state == "skipped":
                count_text, size_text, state = "-", "-", "未采集"
            elif entry_state == "missing":
                count_text, size_text, state = "0", "0.0", "缺失"
            else:
                count_text = str(info.get("count", 0))
                size_text = "%.1f" % ((info.get("bytes") or 0) / 1048576.0)
                state = "截断" if info.get("truncated") else "完整"
            lines.append("| %s | %s | %s | %s |" % (
                path.replace("|", "\\|"), count_text, size_text, state))
        lines.append("")
    if meta.get("warnings"):
        lines += ["## 需字面处理的键名", ""]
        for warning in meta["warnings"][:50]:
            lines.append("- " + warning)
        lines.append("")
    if meta.get("errors"):
        lines += ["## 覆盖错误", ""]
        for error in meta["errors"][:50]:
            lines.append("- [%s] %s" % (error.get("section"), error.get("error")))
        lines.append("")
    return "\n".join(lines) + "\n"


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Read-only PUP state snapshot (local or SMB/RemoteRegistry target).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit codes: 0 complete, 2 partial, 1 fatal.",
    )
    parser.add_argument("--label", default="snapshot", help="snapshot label recorded in meta (e.g. baseline)")
    parser.add_argument("--out", default="snapshot.json", help="output JSON path; a .md summary is written next to it")
    parser.add_argument("--host", default="", help="remote host name or IP; omit for the local machine")
    parser.add_argument("--dir", dest="dirs", action="append", default=[], help="directory to list (repeatable)")
    parser.add_argument("--dirs-file", default="", help="file with one directory per line; # comments allowed")
    parser.add_argument("--top", action="append", default=[], help="top-level directory to list (repeatable)")
    parser.add_argument("--sections", default=",".join(ALL_SECTIONS),
                        help="comma-separated sections: " + ",".join(ALL_SECTIONS))
    parser.add_argument("--max-files", type=int, default=20000, help="per-directory file cap (default 20000)")
    parser.add_argument("--max-task-bytes", type=int, default=262144, help="per-task XML read cap (default 262144)")
    parser.add_argument("--system-drive", default="C", help="remote system drive letter for task/hosts paths (default C)")
    parser.add_argument("--no-default-top", action="store_true", help="do not add built-in top-level directories")
    args = parser.parse_args(argv)
    selected = [item.strip() for item in args.sections.split(",") if item.strip()]
    unknown = [item for item in selected if item not in ALL_SECTIONS]
    if unknown:
        parser.error("unknown sections: " + ", ".join(unknown))
    if not selected:
        parser.error("--sections must not be empty")
    if "startup" in selected and "autostart" not in selected:
        selected.append("autostart")
    if "autostart" in selected and "startup" not in selected:
        selected.append("startup")
    args.section_set = set(selected)
    if args.max_files < 1:
        parser.error("--max-files must be positive")
    if args.dirs_file:
        with open(args.dirs_file, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    args.dirs.append(line)
    if not args.no_default_top and "top" in args.section_set:
        args.top = list(args.top) + [path for path in DEFAULT_TOP_DIRS if path not in args.top]
    return args


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    snapshot = Snapshot(args)
    try:
        return snapshot.run()
    except Exception as exc:
        sys.stderr.write("fatal: %s: %s\n" % (type(exc).__name__, exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
