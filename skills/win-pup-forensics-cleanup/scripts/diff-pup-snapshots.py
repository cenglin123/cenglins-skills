# -*- coding: utf-8 -*-
"""Diff two PUP state snapshots produced by snapshot-pup-state.py.

The diff is meant to audit any cleanup, including cleanup done by a third-party
tool (HiBit, Geek Uninstaller, vendor uninstallers) where the agent did not run
every deletion itself. It reports what disappeared, what appeared, how many
files and bytes were removed, new reboot-pending entries, homepage changes and
changes that fall outside the declared target list.

Usage:
  python diff-pup-snapshots.py before.json after.json
  python diff-pup-snapshots.py before.json after.json -o diff.md --json diff.json
  python diff-pup-snapshots.py before.json after.json --targets targets.json

Targets file (optional; makes out-of-scope changes explicit):
  {
    "uninstall": ["VendorName", "*PUP*"],
    "services": ["VendorGuard"],
    "drivers": ["VendorProtect"],
    "tasks": ["VendorTask"],
    "paths": ["C:\\\\Program Files (x86)\\\\Vendor"],
    "homepage": ["about:blank", "https://intranet.example/"]
  }
Patterns are case-insensitive substrings; a leading and/or trailing `*` narrows
the match to a prefix/suffix. Without a targets file the diff still lists every
change, but it cannot label removals as out of scope.

Exit codes: 0 diff written, no unexpected change and no coverage gap;
2 diff written but unexpected change or coverage gap; 1 fatal.
"""
import argparse
import json
import os
import sys

SCHEMA_VERSION = 1
TEXT_LIMIT = 200
ALL_SECTIONS = (
    "uninstall", "services", "svchost", "autostart", "startup", "critical",
    "ie", "shell", "tasks", "dirs", "top", "pending", "hosts", "processes",
)


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("snapshot is not a JSON object: %s" % path)
    version = data.get("schemaVersion")
    if version is not None and version != SCHEMA_VERSION:
        raise ValueError("unsupported snapshot schemaVersion %r in %s" % (version, path))
    return data


def meta(data):
    return data.get("meta") or {}


def meta_summary(data):
    source = meta(data)
    keys = ("label", "at", "host", "computer", "sections", "coverage", "truncated", "errors")
    return {key: source.get(key) for key in keys if key in source}


def label(data):
    return meta(data).get("label") or "snapshot"


def at(data):
    return meta(data).get("at") or ""


def host(data):
    return meta(data).get("host") or meta(data).get("computer") or "local"


def coverage(data):
    cov = meta(data).get("coverage")
    if cov is None:
        return {name: "unknown" for name in ALL_SECTIONS}
    return {name: cov.get(name, "skipped") for name in ALL_SECTIONS}


COVERAGE_FOR = {
    "uninstall": "uninstall",
    "services": "services",
    "drivers": "services",
    "svchost": "svchost",
    "autostart": "autostart",
    "startup_approved": "startup",
    "critical": "critical",
    "ie": "ie",
    "bho": "shell",
    "context_menus": "shell",
    "overlays": "shell",
    "tasks": "tasks",
    "processes": "processes",
    "dirs": "dirs",
    "top": "top",
    "pending": "pending",
    "hosts": "hosts",
}


def section_judgement(before, after, key):
    name = COVERAGE_FOR.get(key, key)
    cov_a = coverage(before).get(name, "unknown")
    cov_b = coverage(after).get(name, "unknown")
    return cov_a, cov_b


def is_remote_snapshot(data):
    return bool(meta(data).get("host"))


def is_design_incomparable(name, cov_a, cov_b, before, after):
    if cov_a == cov_b == "skipped":
        return True
    # Only the process face is intentionally absent on remote snapshots.
    return (name == "processes" and cov_a == cov_b == "unavailable" and
            is_remote_snapshot(before) and is_remote_snapshot(after))


def dir_entry_state(info):
    if info is None:
        return "uncollected"
    if not isinstance(info, dict):
        return "missing"
    state = info.get("state")
    if state in ("ok", "missing", "unreadable", "unreachable"):
        return state
    if info.get("missing"):
        return "missing"
    if info.get("error"):
        return "unreadable"
    return "ok"


def dir_entry_judgement(info_a, info_b, state_a, state_b, cov_a="ok", cov_b="ok"):
    """Return (judgeable, reason) for one directory entry."""
    if cov_a == "unknown" or cov_b == "unknown":
        return False, "覆盖未知（旧快照），不可判为删除"
    if info_a is None or info_b is None:
        return False, "未采集（另一侧没有该目录条目）"
    if info_a.get("truncated") or info_b.get("truncated"):
        return False, "采集被截断"
    if state_a in ("unreadable", "unreachable") or state_b in ("unreadable", "unreachable"):
        return False, "目录不可读/不可达"
    return True, ""


def map_section(data, name):
    if name == "dirs":
        return data.get("dirs") or data.get("pup_dirs") or {}
    if name == "top":
        return data.get("top_level") or {}
    if name == "critical":
        return data.get("critical") or {
            "winlogon": data.get("winlogon") or {},
            "appinit": data.get("appinit") or {},
            "ifeo": data.get("ifeo") or {},
        }
    return data.get(name) or {}


def key_set(mapping):
    return set(mapping.keys()) if isinstance(mapping, dict) else set()


def sorted_list(items):
    return sorted(items, key=lambda item: str(item).lower())


def text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    value = str(value).replace("\r", " ").replace("\n", " ")
    return value if len(value) <= TEXT_LIMIT else value[:TEXT_LIMIT] + "..."


def fmt_bytes(value):
    value = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return "%.1f %s" % (value, unit)
        value /= 1024.0


def match_pattern(value, patterns):
    value = ("" if value is None else str(value)).lower()
    for pattern in patterns or []:
        pattern = str(pattern).strip().lower()
        if not pattern:
            continue
        if pattern.startswith("*") and pattern.endswith("*") and len(pattern) > 2:
            if pattern[1:-1] in value:
                return True
        elif pattern.startswith("*"):
            if value.endswith(pattern[1:]):
                return True
        elif pattern.endswith("*"):
            if value.startswith(pattern[:-1]):
                return True
        elif pattern == value or pattern in value:
            return True
    return False


def under_paths(path, roots):
    path = str(path).replace("/", "\\").lower()
    for root in roots or []:
        root = str(root).replace("/", "\\").lower().rstrip("\\")
        if root and (path == root or path.startswith(root + "\\")):
            return True
    return False


# ---------- section diffs ----------
def diff_plain(before, after, name):
    a, b = map_section(before, name), map_section(after, name)
    changed = [{"key": key, "before": a.get(key), "after": b.get(key)}
               for key in sorted_list(key_set(a) & key_set(b)) if a.get(key) != b.get(key)]
    return {
        "removed": sorted_list(key_set(a) - key_set(b)),
        "added": sorted_list(key_set(b) - key_set(a)),
        "changed": changed,
        "before": a,
        "after": b,
    }


def diff_nested(before, after, name):
    a, b = map_section(before, name), map_section(after, name)
    removed, added, changed = [], [], []
    for key in sorted_list(key_set(a) | key_set(b)):
        va, vb = a.get(key) or {}, b.get(key) or {}
        if not isinstance(va, dict) or not isinstance(vb, dict):
            if va != vb:
                changed.append({"key": key, "before": va, "after": vb})
            continue
        for item in sorted_list(key_set(va) - key_set(vb)):
            removed.append({"key": key, "name": item, "value": va.get(item)})
        for item in sorted_list(key_set(vb) - key_set(va)):
            added.append({"key": key, "name": item, "value": vb.get(item)})
        for item in sorted_list(key_set(va) & key_set(vb)):
            if va.get(item) != vb.get(item):
                changed.append({"key": key, "name": item, "before": va.get(item), "after": vb.get(item)})
    return {"removed": removed, "added": added, "changed": changed, "before": a, "after": b}


def flatten_critical(data):
    result = {}
    section = map_section(data, "critical")
    for group, values in section.items():
        if isinstance(values, dict):
            for name, value in values.items():
                result["%s\\%s" % (group, name)] = value
    return result


def diff_critical(before, after):
    a, b = flatten_critical(before), flatten_critical(after)
    return {
        "changed": [{"key": key, "before": a.get(key), "after": b.get(key)}
                    for key in sorted_list(key_set(a) | key_set(b)) if a.get(key) != b.get(key)],
        "before": a,
        "after": b,
    }


def flatten_ie(data):
    result = {}
    section = map_section(data, "ie")
    for group, values in section.items():
        if isinstance(values, dict):
            for name, value in values.items():
                result["%s\\%s" % (group, name)] = value
        else:
            result[group] = values
    return result


def diff_ie(before, after):
    a, b = flatten_ie(before), flatten_ie(after)
    return {
        "changed": [{"key": key, "before": a.get(key), "after": b.get(key)}
                    for key in sorted_list(key_set(a) | key_set(b)) if a.get(key) != b.get(key)],
        "before": a,
        "after": b,
    }


def task_text(record):
    record = record or {}
    if record.get("parse_error"):
        return record.get("parse_error")
    if record.get("Command") is not None:  # snapshot schema used before tasks were parsed
        return "%s %s" % (record.get("Command") or "", record.get("Arguments") or "")
    parts = []
    for action in record.get("actions") or []:
        if action.get("type") == "Exec":
            parts.append("%s %s" % (action.get("command") or "", action.get("arguments") or ""))
        else:
            parts.append("[%s]" % (action.get("type") or "unknown"))
    return " ; ".join(parts)


def task_signature(record):
    record = record or {}
    if record.get("parse_error"):
        return ("parse_error", record.get("parse_error"))
    if record.get("Command") is not None:  # snapshot schema used before tasks were parsed
        actions = [{"type": "Exec", "command": record.get("Command"), "arguments": record.get("Arguments")}]
    else:
        actions = record.get("actions") or []
    action_sig = tuple(
        (action.get("type"), action.get("command"), action.get("arguments"), action.get("classId"))
        for action in actions
    )
    enabled = record.get("Enabled") if record.get("Enabled") is not None else record.get("enabled")
    if enabled is None:
        # Task XML omits <Enabled> for the default (enabled) state.
        enabled = "true"
    return (
        action_sig,
        record.get("Author") or record.get("author"),
        enabled,
        record.get("Hidden") if record.get("Hidden") is not None else record.get("hidden"),
    )


def diff_tasks(before, after):
    a, b = map_section(before, "tasks"), map_section(after, "tasks")
    return {
        "removed": [{"key": key, "record": a.get(key)} for key in sorted_list(key_set(a) - key_set(b))],
        "added": [{"key": key, "record": b.get(key)} for key in sorted_list(key_set(b) - key_set(a))],
        "changed": [{"key": key, "before": a.get(key), "after": b.get(key)}
                    for key in sorted_list(key_set(a) & key_set(b))
                    if task_signature(a.get(key)) != task_signature(b.get(key))],
        "before": a,
        "after": b,
    }


def process_set(data):
    values = data.get("processes") or {}
    result = set()
    for value in values.values():
        if isinstance(value, dict):
            result.add("%s|%s" % (value.get("name") or "", value.get("path") or ""))
        else:
            result.add(text(value))
    return result


def diff_processes(before, after):
    cov_a = coverage(before).get("processes", "unknown")
    cov_b = coverage(after).get("processes", "unknown")
    comparable = cov_a not in ("unavailable", "skipped") and cov_b not in ("unavailable", "skipped")
    if not comparable:
        return {"comparable": False, "removed": [], "added": [], "coverage": [cov_a, cov_b]}
    a, b = process_set(before), process_set(after)
    return {
        "comparable": True,
        "removed": sorted_list(a - b),
        "added": sorted_list(b - a),
        "coverage": [cov_a, cov_b],
    }


def diff_dirs(before, after):
    a, b = map_section(before, "dirs"), map_section(after, "dirs")
    cov_a = coverage(before).get("dirs", "unknown")
    cov_b = coverage(after).get("dirs", "unknown")
    rows = []
    issues = []
    total_files = 0
    total_bytes = 0
    unjudged_files = 0
    unjudged_bytes = 0
    for path in sorted_list(key_set(a) | key_set(b)):
        info_a = a.get(path)
        info_b = b.get(path)
        state_a, state_b = dir_entry_state(info_a), dir_entry_state(info_b)
        files_a = (info_a or {}).get("files") or {}
        files_b = (info_b or {}).get("files") or {}
        removed = [name for name in sorted_list(key_set(files_a) - key_set(files_b))]
        added = [name for name in sorted_list(key_set(files_b) - key_set(files_a))]
        changed = [name for name in sorted_list(key_set(files_a) & key_set(files_b))
                   if files_a.get(name) != files_b.get(name)]
        bytes_removed = 0
        for name in removed:
            value = files_a.get(name)
            if isinstance(value, list) and value and isinstance(value[0], int):
                bytes_removed += value[0]
        judgeable, reason = dir_entry_judgement(info_a, info_b, state_a, state_b, cov_a, cov_b)
        if not (removed or added or changed or state_a != state_b):
            continue
        truncated = bool((info_a or {}).get("truncated") or (info_b or {}).get("truncated"))
        row = {
            "path": path,
            "judgeable": judgeable,
            "unjudgeable_reason": reason,
            "state_before": state_a,
            "state_after": state_b,
            "removed": removed,
            "added": added,
            "changed": changed,
            "bytes_removed": bytes_removed,
            "missing_before": state_a == "missing",
            "missing_after": state_b == "missing",
            "truncated": truncated,
        }
        if judgeable:
            total_files += len(removed)
            total_bytes += bytes_removed
        else:
            row["unjudged_removed"] = row["removed"]
            row["unjudged_added"] = row["added"]
            row["unjudged_changed"] = row["changed"]
            row["unjudged_bytes"] = row["bytes_removed"]
            row["removed"] = []
            row["added"] = []
            row["changed"] = []
            row["bytes_removed"] = 0
            unjudged_files += len(row["unjudged_removed"])
            unjudged_bytes += row["unjudged_bytes"]
            if cov_a == "unknown" or cov_b == "unknown":
                issues.append("目录覆盖未知（旧快照）：%s（需重新快照后才能计数）" % path)
            elif state_a == "uncollected" or state_b == "uncollected":
                issues.append("目录未采集：%s（一侧快照没有该目录条目）" % path)
            if truncated:
                issues.append("目录采集被截断：%s（数量为下界，不能判为删除）" % path)
        rows.append(row)
    return {
        "rows": rows,
        "files_removed": total_files,
        "bytes_removed": total_bytes,
        "unjudged_files": unjudged_files,
        "unjudged_bytes": unjudged_bytes,
        "issues": issues,
    }


def diff_top(before, after):
    a, b = map_section(before, "top"), map_section(after, "top")
    cov_a = coverage(before).get("top", "unknown")
    cov_b = coverage(after).get("top", "unknown")
    rows = []
    issues = []
    for path in sorted_list(key_set(a) | key_set(b)):
        info_a, info_b = a.get(path), b.get(path)
        state_a, state_b = dir_entry_state(info_a), dir_entry_state(info_b)
        items_a = (info_a or {}).get("items") or {}
        items_b = (info_b or {}).get("items") or {}
        removed = sorted_list(key_set(items_a) - key_set(items_b))
        added = sorted_list(key_set(items_b) - key_set(items_a))
        judgeable, reason = dir_entry_judgement(info_a, info_b, state_a, state_b, cov_a, cov_b)
        if not (removed or added or state_a != state_b):
            continue
        truncated = bool((info_a or {}).get("truncated") or (info_b or {}).get("truncated"))
        row = {
            "path": path,
            "judgeable": judgeable,
            "unjudgeable_reason": reason,
            "state_before": state_a,
            "state_after": state_b,
            "removed": removed,
            "added": added,
            "truncated": truncated,
        }
        if not judgeable:
            row["unjudged_removed"] = row["removed"]
            row["unjudged_added"] = row["added"]
            row["removed"] = []
            row["added"] = []
            if cov_a == "unknown" or cov_b == "unknown":
                issues.append("顶层目录覆盖未知（旧快照）：%s（需重新快照后才能计数）" % path)
            elif state_a == "uncollected" or state_b == "uncollected":
                issues.append("顶层目录未采集：%s（一侧快照没有该目录条目）" % path)
            if truncated:
                issues.append("顶层目录采集被截断：%s" % path)
        rows.append(row)
    return {"rows": rows, "issues": issues}


def pending_pairs(values):
    values = values or []
    pairs = []
    for index in range(0, len(values) - 1, 2):
        pairs.append((values[index], values[index + 1]))
    if len(values) % 2:
        pairs.append((values[-1], None))
    return pairs


def diff_pending(before, after):
    a = pending_pairs(before.get("pending_file_rename"))
    b = pending_pairs(after.get("pending_file_rename"))
    set_a, set_b = set(a), set(b)
    return {
        "before_count": len(a),
        "after_count": len(b),
        "added": [{"source": item[0], "target": item[1]} for item in sorted(set_b - set_a, key=str)],
        "removed": [{"source": item[0], "target": item[1]} for item in sorted(set_a - set_b, key=str)],
    }


def hosts_record(data):
    hosts = data.get("hosts")
    if isinstance(hosts, dict):
        return hosts
    legacy = data.get("hosts_sha_len")
    if isinstance(legacy, list):
        return {"size": legacy[0], "mtime": legacy[1] if len(legacy) > 1 else None, "legacy": True}
    return {}


def diff_hosts(before, after):
    a, b = hosts_record(before), hosts_record(after)
    keys = ("sha256", "size", "mtime", "entries")
    changed = {key: [a.get(key), b.get(key)] for key in keys if a.get(key) != b.get(key)}
    return {"changed": bool(changed), "fields": changed, "before": a, "after": b}


# ---------- unexpected ----------
def collect_unexpected(result, targets, before, after):
    sections = result["sections"]
    unexpected = []

    def can(key):
        return sections[key]["judgeable"]

    if can("uninstall"):
        for key in sections["uninstall"]["added"]:
            record = map_section(after, "uninstall").get(key) or {}
            unexpected.append("新增卸载项：%s（%s）" % (record.get("DisplayName") or key, key))
    for name, title in (
        ("services", "服务"), ("drivers", "驱动"), ("tasks", "计划任务"),
        ("svchost", "svchost 私有组"), ("bho", "BHO"),
        ("context_menus", "右键扩展"), ("overlays", "图标叠加"),
    ):
        if not can(name):
            continue
        for key in sections[name]["added"]:
            if name == "tasks":
                key = key.get("key")
            unexpected.append("新增%s：%s" % (title, key))
    if can("autostart"):
        for entry in sections["autostart"]["added"]:
            unexpected.append("新增自启动：%s\\%s = %s" % (entry["key"], entry["name"], text(entry["value"])))

    if targets:
        for name, title, getter in (
            ("uninstall", "卸载项", lambda key: (map_section(before, "uninstall").get(key) or {}).get("DisplayName") or key),
            ("services", "服务", lambda key: key),
            ("drivers", "驱动", lambda key: key),
            ("tasks", "计划任务", lambda key: key),
        ):
            patterns = targets.get(name)
            if not patterns or not can(name):
                continue
            for key in sections[name]["removed"]:
                if name == "tasks":
                    key = key.get("key")
                if not match_pattern(getter(key), patterns):
                    unexpected.append("删除%s不在声明目标：%s" % (title, key))
        auto_patterns = targets.get("autostart") or []
        if not auto_patterns:
            for category in ("uninstall", "services", "drivers", "tasks"):
                auto_patterns = auto_patterns + list(targets.get(category) or [])
        if auto_patterns and can("autostart"):
            for entry in sections["autostart"]["removed"]:
                if not match_pattern(entry["name"], auto_patterns):
                    unexpected.append("删除自启动不在声明目标：%s\\%s" % (entry["key"], entry["name"]))
            for entry in sections["autostart"]["changed"]:
                if not match_pattern(entry["name"], auto_patterns):
                    unexpected.append("自启动值变化不在声明目标：%s\\%s" % (entry["key"], entry["name"]))
        roots = targets.get("paths") or []
        if roots:
            for row in sections["dirs"]["rows"]:
                if row.get("judgeable") and row["removed"] and not under_paths(row["path"], roots):
                    unexpected.append("目录不在声明目标却被删文件：%s（%d 个）" % (row["path"], len(row["removed"])))
        allowed_home = targets.get("homepage")
        if allowed_home and can("ie"):
            for change in sections["ie"]["changed"]:
                key = change["key"]
                if any(token in key for token in ("Start Page", "Search Page", "URL", "SearchScopes")):
                    value = change["after"]
                    if value and not match_pattern(value, allowed_home):
                        unexpected.append("主页/搜索变为未声明值：%s = %s" % (key, text(value)))
    return unexpected


# ---------- rendering ----------
def render(result):
    a, b = result["before"], result["after"]
    summary = result["summary"]
    lines = [
        "# 清理前后差异：%s → %s" % (label(a), label(b)),
        "",
        "- 前快照：%s（%s）" % (at(a), host(a)),
        "- 后快照：%s（%s）" % (at(b), host(b)),
        "",
        "## 摘要",
        "",
        "| 项目 | 数量 |",
        "| --- | --- |",
        "| 删除卸载项 | %d |" % summary["uninstall_removed"],
        "| 删除服务 / 驱动 | %d / %d |" % (summary["services_removed"], summary["drivers_removed"]),
        "| 删除计划任务 | %d |" % summary["tasks_removed"],
        "| 删除自启动值 | %d |" % summary["autostart_removed"],
        "| 删除 BHO / 右键扩展 / 图标叠加 | %d / %d / %d |" % (
            summary["bho_removed"], summary["context_removed"], summary["overlays_removed"]),
        "| 删除文件 | %d |" % summary["files_removed"],
        "| 释放空间 | %s |" % fmt_bytes(summary["bytes_removed"]),
        "| 新增待重启项 | %d |" % summary["pending_added"],
        "| 意外变化 | %d |" % summary["unexpected_count"],
        "| 覆盖不完整的面 | %d |" % summary["unjudgeable_sections"],
        "| 不可判定条目 | %d |" % summary["unjudgeable_items"],
        "",
    ]

    sections = result["sections"]

    def coverage_suffix(data, per_directory=False):
        if data["judgeable"]:
            return ""
        cov_a, cov_b = data["coverage"]
        if per_directory:
            if cov_a == cov_b == "skipped":
                return "（两侧均未采集，逐目录不可判定）"
            if cov_a == cov_b == "unavailable":
                return "（两侧均不可用，覆盖缺口；逐目录判定，只有不可判定目录不计入）"
            return "（本面覆盖不完整：%s / %s；逐目录判定，只有不可判定目录不计入）" % (cov_a, cov_b)
        if cov_a == cov_b == "skipped":
            return "（两侧均未采集，不计入）"
        if cov_a == cov_b == "unavailable":
            return "（两侧均不可用，覆盖缺口，不计入删除/新增）"
        return "（覆盖不完整：%s / %s，不计入删除/新增）" % (cov_a, cov_b)

    def emit_map(title, key, detail):
        data = sections[key]
        source_removed = map_section(a, key)
        source_added = map_section(b, key)
        if data["judgeable"]:
            removed, added, changed = data["removed"], data["added"], data.get("changed", [])
            marks = ("  - ", "  + ", "  ~ ")
            headings = ("删除 %d 项", "新增 %d 项", "变化 %d 项")
        else:
            removed = data.get("unjudged_removed", [])
            added = data.get("unjudged_added", [])
            changed = data.get("unjudged_changed", [])
            marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
            headings = ("不可判为删除 %d 项", "不可判为新增 %d 项", "不可判为变化 %d 项")
        lines.append("## " + title + coverage_suffix(data))
        if not removed and not added and not changed:
            lines.extend(["无变化" if data["judgeable"] else "无可判定项（覆盖不完整）", ""])
            return
        if removed:
            lines.append("### " + headings[0] % len(removed))
            for item in removed[:result["max_items"]]:
                lines.append(marks[0] + detail(item, source_removed))
            if len(removed) > result["max_items"]:
                lines.append("  …（共 %d 项）" % len(removed))
            lines.append("")
        if added:
            lines.append("### " + headings[1] % len(added))
            for item in added[:result["max_items"]]:
                lines.append(marks[1] + detail(item, source_added))
            if len(added) > result["max_items"]:
                lines.append("  …（共 %d 项）" % len(added))
            lines.append("")
        if changed:
            lines.append("### " + headings[2] % len(changed))
            for item in changed[:result["max_items"]]:
                lines.append(marks[2] + "%s: %s → %s" % (item["key"], text(item["before"]), text(item["after"])))
            if len(changed) > result["max_items"]:
                lines.append("  …（共 %d 项）" % len(changed))
            lines.append("")

    def uninstall_detail(key, source):
        record = source.get(key) or {}
        return "%s（%s / %s / %s）" % (
            record.get("DisplayName") or key,
            record.get("DisplayVersion") or "-",
            record.get("Publisher") or "-",
            key,
        )

    def service_detail(key, source):
        record = source.get(key) or {}
        return "%s | %s | %s" % (key, record.get("DisplayName") or "-", record.get("ImagePath") or "-")

    emit_map("卸载项", "uninstall", uninstall_detail)
    emit_map("服务", "services", service_detail)
    emit_map("驱动", "drivers", service_detail)

    svchost = sections["svchost"]
    lines.append("## svchost 私有组" + coverage_suffix(svchost))
    if svchost["judgeable"]:
        removed, added, changed = svchost["removed"], svchost["added"], svchost["changed"]
        marks = ("  - ", "  + ", "  ~ ")
    else:
        removed, added, changed = svchost["unjudged_removed"], svchost["unjudged_added"], svchost["unjudged_changed"]
        marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
    if removed or added or changed:
        for key in removed:
            lines.append(marks[0] + text(key))
        for key in added:
            lines.append(marks[1] + text(key))
        for item in changed:
            lines.append(marks[2] + "%s: %s → %s" % (item["key"], text(item["before"]), text(item["after"])))
    else:
        lines.append("无变化" if svchost["judgeable"] else "无可判定项（覆盖不完整）")
    lines.append("")

    auto = sections["autostart"]
    approved = sections["startup_approved"]
    title = "## 自启动与 StartupApproved"
    if not auto["judgeable"] or not approved["judgeable"]:
        title += "（覆盖不完整：%s / %s；%s / %s，不计入删除/新增）" % (
            auto["coverage"][0], auto["coverage"][1], approved["coverage"][0], approved["coverage"][1])
    lines.append(title)
    any_auto = False
    if auto["judgeable"]:
        auto_removed, auto_added, auto_changed = auto["removed"], auto["added"], auto["changed"]
        auto_marks = ("  - ", "  + ", "  ~ ")
    else:
        auto_removed, auto_added, auto_changed = auto["unjudged_removed"], auto["unjudged_added"], auto["unjudged_changed"]
        auto_marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
    for entry in auto_removed:
        any_auto = True
        lines.append(auto_marks[0] + "[%s] %s = %s" % (entry["key"], entry["name"], text(entry["value"])))
    for entry in auto_added:
        any_auto = True
        lines.append(auto_marks[1] + "[%s] %s = %s" % (entry["key"], entry["name"], text(entry["value"])))
    for entry in auto_changed:
        any_auto = True
        lines.append(auto_marks[2] + "[%s] %s: %s → %s" % (
            entry["key"], entry["name"], text(entry["before"]), text(entry["after"])))
    approved_removed = approved["removed"] if approved["judgeable"] else approved["unjudged_removed"]
    approved_added = approved["added"] if approved["judgeable"] else approved["unjudged_added"]
    approved_changed = approved["changed"] if approved["judgeable"] else approved["unjudged_changed"]
    approved_prefix = "" if approved["judgeable"] else "? 不可判为变化："
    for entry in approved_removed:
        any_auto = True
        lines.append(approved_prefix + "StartupApproved [%s] %s" % (entry["key"], entry["name"]))
    for entry in approved_added:
        any_auto = True
        lines.append(approved_prefix + "StartupApproved [%s] %s" % (entry["key"], entry["name"]))
    for entry in approved_changed:
        any_auto = True
        lines.append(approved_prefix + "StartupApproved [%s] %s" % (entry["key"], entry["name"]))
    if not any_auto:
        lines.append("无变化" if auto["judgeable"] and approved["judgeable"] else "无可判定项（覆盖不完整）")
    lines.append("")

    for title, key in (("Winlogon / AppInit / IFEO", "critical"), ("IE 主页与搜索", "ie")):
        data = sections[key]
        changes = data["changed"] if data["judgeable"] else data["unjudged_changed"]
        lines.append("## " + title + coverage_suffix(data))
        if not changes:
            lines.append("无变化" if data["judgeable"] else "无可判定项（覆盖不完整）")
        else:
            mark = "  ~ " if data["judgeable"] else "  ? 不可判为变化："
            for change in changes:
                lines.append(mark + "%s: %s → %s" % (change["key"], text(change["before"]), text(change["after"])))
        lines.append("")

    for title, key in (("BHO", "bho"), ("右键扩展", "context_menus"), ("图标叠加", "overlays")):
        data = sections[key]
        lines.append("## " + title + coverage_suffix(data))
        if data["judgeable"]:
            removed, added, changed = data["removed"], data["added"], data["changed"]
            marks = ("  - ", "  + ", "  ~ ")
        else:
            removed, added, changed = data["unjudged_removed"], data["unjudged_added"], data["unjudged_changed"]
            marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
        if not removed and not added and not changed:
            lines.append("无变化" if data["judgeable"] else "无可判定项（覆盖不完整）")
        else:
            for item in removed:
                lines.append(marks[0] + text(item))
            for item in added:
                lines.append(marks[1] + text(item))
            for item in changed:
                lines.append(marks[2] + "%s: %s → %s" % (item["key"], text(item["before"]), text(item["after"])))
        lines.append("")

    tasks = sections["tasks"]
    lines.append("## 计划任务" + coverage_suffix(tasks))
    if tasks["judgeable"]:
        task_removed, task_added, task_changed = tasks["removed"], tasks["added"], tasks["changed"]
        task_marks = ("  - ", "  + ", "  ~ ")
    else:
        task_removed, task_added, task_changed = tasks["unjudged_removed"], tasks["unjudged_added"], tasks["unjudged_changed"]
        task_marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
    if not task_removed and not task_added and not task_changed:
        lines.append("无变化" if tasks["judgeable"] else "无可判定项（覆盖不完整）")
    else:
        for item in task_removed[:result["max_items"]]:
            lines.append(task_marks[0] + "%s | %s" % (item["key"], text(task_text(item["record"]))))
        for item in task_added[:result["max_items"]]:
            lines.append(task_marks[1] + "%s | %s" % (item["key"], text(task_text(item["record"]))))
        for item in task_changed[:result["max_items"]]:
            lines.append(task_marks[2] + "%s: %s → %s" % (
                item["key"], text(task_text(item["before"])), text(task_text(item["after"]))))
    lines.append("")

    proc = sections["processes"]
    lines.append("## 进程" + ("" if proc["design_incomparable"] else coverage_suffix(proc)))
    if not proc["comparable"]:
        note = "；两侧同为 %s，属设计性不可比" % proc["coverage"][0] if proc["design_incomparable"] else ""
        lines.append("不可比（覆盖：%s / %s）%s；不把缺失当作进程消失。" % (
            proc["coverage"][0], proc["coverage"][1], note))
    elif not proc["removed"] and not proc["added"]:
        lines.append("无变化")
    else:
        for item in proc["removed"][:result["max_items"]]:
            lines.append("  - " + item.replace("|", " @ "))
        for item in proc["added"][:result["max_items"]]:
            lines.append("  + " + item.replace("|", " @ "))
    lines.append("")

    dirs = sections["dirs"]
    any_unjudged = any(not row["judgeable"] for row in dirs["rows"])
    dir_suffix = coverage_suffix(dirs, per_directory=True)
    if not dir_suffix and any_unjudged:
        dir_suffix = "（部分目录未采集/截断/不可读或旧快照覆盖未知，逐目录单独标注）"
    lines.append("## 目录与文件（释放空间）" + dir_suffix)
    if not dirs["rows"]:
        lines.append("无变化" if dirs["judgeable"] else "无可判定项（覆盖不完整）")
    else:
        if not dirs["judgeable"] or any_unjudged:
            lines.append("部分目录未采集、被截断、不可读/不可达或旧快照覆盖未知，对应变化不计入删除/释放空间；可读目录的确认删除仍照常计入。逐条标为“不可判为删除/新增/变化”。")
            lines.append("")
        lines.extend(["| 目录 | 删除文件 | 释放空间 | 新增文件 | 变更文件 | 备注 |",
                      "| --- | --- | --- | --- | --- | --- |"])
        for row in dirs["rows"]:
            note = []
            if row["state_before"] == "missing":
                note.append("前快照无此目录")
            if row["state_after"] == "missing":
                note.append("后快照无此目录")
            if row["state_before"] in ("unreadable", "unreachable"):
                note.append("前快照%s" % ("不可读" if row["state_before"] == "unreadable" else "不可达"))
            if row["state_after"] in ("unreadable", "unreachable"):
                note.append("后快照%s" % ("不可读" if row["state_after"] == "unreadable" else "不可达"))
            if row["truncated"]:
                note.append("快照截断，数量为下界")
            if not row["judgeable"]:
                note.append("不计入删除：" + (row.get("unjudgeable_reason") or "不可判定"))
            removed = row["removed"] if row["judgeable"] else row["unjudged_removed"]
            added = row["added"] if row["judgeable"] else row["unjudged_added"]
            changed = row["changed"] if row["judgeable"] else row["unjudged_changed"]
            row_bytes = row["bytes_removed"] if row["judgeable"] else row["unjudged_bytes"]
            lines.append("| %s | %d | %s | %d | %d | %s |" % (
                row["path"].replace("|", "\\|"), len(removed), fmt_bytes(row_bytes),
                len(added), len(changed), "；".join(note) or "-"))
        lines.append("")
        for row in dirs["rows"]:
            if row["judgeable"]:
                removed, added, changed = row["removed"], row["added"], row["changed"]
                marks = ("  - ", "  + ", "  ~ ")
            else:
                removed, added, changed = row["unjudged_removed"], row["unjudged_added"], row["unjudged_changed"]
                marks = ("  ? 不可判为删除：", "  ? 不可判为新增：", "  ? 不可判为变化：")
            if not removed and not added and not changed:
                continue
            lines.append("### %s" % row["path"])
            for name in removed[:result["max_items"]]:
                lines.append(marks[0] + name)
            if len(removed) > result["max_items"]:
                lines.append("  …（共 %d 个）" % len(removed))
            for name in added[:result["max_items"]]:
                lines.append(marks[1] + name)
            for name in changed[:result["max_items"]]:
                lines.append(marks[2] + name)
            lines.append("")
    lines.append("")

    top = sections["top"]
    any_top_unjudged = any(not row["judgeable"] for row in top["rows"])
    top_suffix = coverage_suffix(top, per_directory=True)
    if not top_suffix and any_top_unjudged:
        top_suffix = "（部分目录未采集/截断/不可读或旧快照覆盖未知，逐目录单独标注）"
    lines.append("## 顶层目录变化" + top_suffix)
    if not top["rows"]:
        lines.append("无变化" if top["judgeable"] else "无可判定项（覆盖不完整）")
    else:
        for row in top["rows"]:
            removed = row["removed"] if row["judgeable"] else row["unjudged_removed"]
            added = row["added"] if row["judgeable"] else row["unjudged_added"]
            lines.append("  [%s]" % row["path"])
            if not row["judgeable"]:
                lines.append("    ? 不可判定：%s（%s / %s）" % (
                    row.get("unjudgeable_reason") or "未采集或不可读",
                    row["state_before"], row["state_after"]))
            if removed:
                lines.append(("    少了：" if row["judgeable"] else "    ? 不可判为删除：") +
                             "，".join(removed[:40]))
            if added:
                lines.append(("    多了：" if row["judgeable"] else "    ? 不可判为新增：") +
                             "，".join(added[:40]))
    lines.append("")

    pending = sections["pending"]
    lines.append("## PendingFileRenameOperations（待重启项）" + coverage_suffix(pending))
    pending_added = pending["added"] if pending["judgeable"] else pending["unjudged_added"]
    pending_removed = pending["removed"] if pending["judgeable"] else pending["unjudged_removed"]
    if not pending_added and not pending_removed:
        lines.append(("无变化" if pending["judgeable"] else "无可判定项（覆盖不完整）") +
                     "（前 %d 对，后 %d 对）" % (pending["before_count"], pending["after_count"]))
    else:
        lines.append("- 前 %d 对，后 %d 对" % (pending["before_count"], pending["after_count"]))
        marks = ("  - ", "  + ") if pending["judgeable"] else ("  ? 不可判为删除：", "  ? 不可判为新增：")
        for item in pending_added:
            lines.append(marks[1] + "%s → %s" % (item["source"], item["target"] or "（删除）"))
        for item in pending_removed:
            lines.append(marks[0] + "%s → %s" % (item["source"], item["target"] or "（删除）"))
    lines.append("")

    hosts = sections["hosts"]
    lines.append("## hosts" + coverage_suffix(hosts))
    if not hosts["judgeable"]:
        lines.append("覆盖不完整，hosts 差异不计入结论。")
    elif not hosts["changed"]:
        lines.append("无变化")
    else:
        for key, values in hosts["fields"].items():
            lines.append("  ~ %s: %s → %s" % (key, text(values[0]), text(values[1])))
    lines.append("")

    lines.append("## 意外变化")
    if not result["unexpected"]:
        lines.append("未发现声明目标之外的变化。")
    else:
        for item in result["unexpected"]:
            lines.append("  - " + item)
    lines.append("")

    gaps = result["coverage_gaps"]
    if gaps:
        lines.append("## 覆盖限制")
        for gap in gaps:
            lines.append("  - " + gap)
        lines.append("")
    lines.append("")
    return "\n".join(lines)


def coverage_gaps(before, after):
    gaps = []
    cov_a, cov_b = coverage(before), coverage(after)
    for name in sorted(set(cov_a) | set(cov_b)):
        value_a, value_b = cov_a.get(name, "unknown"), cov_b.get(name, "unknown")
        if is_design_incomparable(name, value_a, value_b, before, after):
            continue
        if value_a != "ok" or value_b != "ok":
            gaps.append("%s 覆盖：%s / %s（不是干净结果；对应条目只列为不可判定，不计入删除/新增）" % (name, value_a, value_b))
    return gaps


def apply_judgement(sections, before, after):
    """A section is judgeable only when both sides were collected with ok coverage.

    When either side is partial/unavailable, key differences can be caused by the
    read itself. Move them to unjudged_* so summaries and "unexpected" logic cannot
    report them as deletions/additions.
    """
    unjudgeable_sections = 0
    unjudgeable_items = 0
    for key, sec in sections.items():
        cov_a, cov_b = section_judgement(before, after, key)
        name = COVERAGE_FOR.get(key, key)
        sec["coverage"] = [cov_a, cov_b]
        sec["judgeable"] = cov_a == "ok" and cov_b == "ok"
        sec["design_incomparable"] = is_design_incomparable(name, cov_a, cov_b, before, after)
        sec["unjudged_removed"] = []
        sec["unjudged_added"] = []
        sec["unjudged_changed"] = []
        if not sec["judgeable"]:
            if not sec["design_incomparable"]:
                unjudgeable_sections += 1
            for field in ("removed", "added", "changed"):
                if isinstance(sec.get(field), list):
                    sec["unjudged_" + field] = sec[field]
                    sec[field] = []
                    unjudgeable_items += len(sec["unjudged_" + field])
            if key == "dirs":
                # Per-directory judgement is already applied by diff_dirs();
                # do not discard readable directories just because another one
                # was unreadable or not collected.
                if sec["judgeable"] and any(not row.get("judgeable", True) for row in sec.get("rows", [])):
                    unjudgeable_sections += 1
                unjudgeable_items += sec.get("unjudged_files", 0)
            elif key == "top":
                if sec["judgeable"] and any(not row.get("judgeable", True) for row in sec.get("rows", [])):
                    unjudgeable_sections += 1
                unjudgeable_items += sum(
                    len(row.get("removed", [])) + len(row.get("added", [])) +
                    len(row.get("unjudged_removed", [])) + len(row.get("unjudged_added", []))
                    for row in sec.get("rows", []))
    return unjudgeable_sections, unjudgeable_items


def build(before, after, targets, max_items):
    result = {
        "schemaVersion": SCHEMA_VERSION,
        "before": before,
        "after": after,
        "max_items": max_items,
        "coverage_gaps": coverage_gaps(before, after),
    }
    sections = {}
    sections["uninstall"] = diff_plain(before, after, "uninstall")
    sections["services"] = diff_plain(before, after, "services")
    sections["drivers"] = diff_plain(before, after, "drivers")
    sections["svchost"] = diff_plain(before, after, "svchost_groups")
    sections["autostart"] = diff_nested(before, after, "autostart")
    sections["startup_approved"] = diff_nested(before, after, "startup_approved")
    sections["critical"] = diff_critical(before, after)
    sections["ie"] = diff_ie(before, after)
    sections["bho"] = diff_plain(before, after, "bho")
    sections["context_menus"] = diff_plain(before, after, "context_menus")
    sections["overlays"] = diff_plain(before, after, "overlays")
    sections["tasks"] = diff_tasks(before, after)
    sections["processes"] = diff_processes(before, after)
    sections["dirs"] = diff_dirs(before, after)
    sections["top"] = diff_top(before, after)
    sections["pending"] = diff_pending(before, after)
    sections["hosts"] = diff_hosts(before, after)
    result["sections"] = sections
    result["coverage_gaps"].extend(sections["dirs"].get("issues", []))
    result["coverage_gaps"].extend(sections["top"].get("issues", []))
    unjudgeable_sections, unjudgeable_items = apply_judgement(sections, before, after)
    result["unexpected"] = collect_unexpected(result, targets, before, after)
    result["summary"] = {
        "uninstall_removed": len(sections["uninstall"]["removed"]),
        "services_removed": len(sections["services"]["removed"]),
        "drivers_removed": len(sections["drivers"]["removed"]),
        "tasks_removed": len(sections["tasks"]["removed"]),
        "autostart_removed": len(sections["autostart"]["removed"]),
        "bho_removed": len(sections["bho"]["removed"]),
        "context_removed": len(sections["context_menus"]["removed"]),
        "overlays_removed": len(sections["overlays"]["removed"]),
        "files_removed": sections["dirs"]["files_removed"],
        "bytes_removed": sections["dirs"]["bytes_removed"],
        "pending_added": len(sections["pending"]["added"]),
        "unexpected_count": len(result["unexpected"]),
        "unjudgeable_sections": unjudgeable_sections,
        "unjudgeable_items": unjudgeable_items,
    }
    # Keep the rendered snapshot bodies out of the JSON: they are large and
    # remain available in the input files.
    for key in ("uninstall", "services", "drivers", "svchost", "autostart",
                "startup_approved", "bho", "context_menus", "overlays", "tasks"):
        for field in ("before", "after"):
            sections[key].pop(field, None)
    for key in ("critical", "ie"):
        for field in ("before", "after"):
            sections[key].pop(field, None)
    return result


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Diff two PUP state snapshots (before/after cleanup audit).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("Targets JSON keys: uninstall, services, drivers, tasks, autostart, paths, homepage.\n"
                "Patterns are case-insensitive substrings; leading/trailing * narrows to prefix/suffix.\n"
                "Exit codes: 0 no unexpected change, 2 unexpected change or coverage gap, 1 fatal."),
    )
    parser.add_argument("before", help="snapshot JSON before cleanup")
    parser.add_argument("after", help="snapshot JSON after cleanup")
    parser.add_argument("-o", "--out", default="", help="Markdown output path (default diff-<before>-<after>.md)")
    parser.add_argument("--json", default="", help="structured JSON output path (default <out>.json)")
    parser.add_argument("--no-json", action="store_true", help="do not write the structured JSON file")
    parser.add_argument("--targets", default="", help="optional JSON target declaration used to flag out-of-scope changes")
    parser.add_argument("--max-items", type=int, default=200, help="max detail lines per category in Markdown (default 200)")
    args = parser.parse_args(argv)
    if args.max_items < 1:
        parser.error("--max-items must be positive")
    if not args.out:
        args.out = "diff-%s-%s.md" % (os.path.splitext(os.path.basename(args.before))[0],
                                       os.path.splitext(os.path.basename(args.after))[0])
    if not args.no_json and not args.json:
        args.json = os.path.splitext(args.out)[0] + ".json"
    return args


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        before = load(args.before)
        after = load(args.after)
        targets = {}
        if args.targets:
            with open(args.targets, "r", encoding="utf-8") as handle:
                targets = json.load(handle)
            if not isinstance(targets, dict):
                raise ValueError("targets file is not a JSON object")
        result = build(before, after, targets, args.max_items)
        markdown = render(result)
        out = os.path.abspath(args.out)
        parent = os.path.dirname(out)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown)
        if args.json:
            json_result = {key: value for key, value in result.items() if key not in ("before", "after")}
            json_result["snapshots"] = {
                "before": meta_summary(before),
                "after": meta_summary(after),
            }
            with open(os.path.abspath(args.json), "w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(json_result, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print("diff written: " + out)
        if args.json:
            print("json written: " + os.path.abspath(args.json))
        summary = result["summary"]
        print("removed: uninstall=%d services=%d drivers=%d tasks=%d autostart=%d files=%d bytes=%d" % (
            summary["uninstall_removed"], summary["services_removed"], summary["drivers_removed"],
            summary["tasks_removed"], summary["autostart_removed"], summary["files_removed"],
            summary["bytes_removed"]))
        print("unexpected: %d; coverage gaps: %d; pending added: %d" % (
            summary["unexpected_count"], len(result["coverage_gaps"]), summary["pending_added"]))
        return 2 if summary["unexpected_count"] or result["coverage_gaps"] else 0
    except Exception as exc:
        sys.stderr.write("fatal: %s: %s\n" % (type(exc).__name__, exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
