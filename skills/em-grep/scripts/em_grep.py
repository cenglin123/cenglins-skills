# -*- coding: utf-8 -*-
"""em-grep — read local and online data from an e-mobile 7 desktop client (read-only).

Security model:
  * Server is bound to the client's own login record (sqlite3/em7.db); HTTPS only.
  * TLS is always verified; redirects are rejected everywhere (HTTP, CDP, WebSocket).
  * The supplied access token must equal the token stored by the current client login.
  * IM endpoint must be WSS and the login server or an enterprise-private address.
  * CDP is explicit, loopback-only, and bound to the recorded server origin.
  * Only the current server's local data is read; credential files are excluded and
    secret fields are always masked (no opt-out).
  * Content is written to a local file (--out) or printed only when explicitly asked (--print).
"""

import argparse
import base64
import hashlib
import hmac as hmac_mod
import html
import ipaddress
import json
import os
import re
import sqlite3
import sys
import time
import threading
import queue
import uuid
import sysconfig
import xml.etree.ElementTree as ET
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

_SCRIPT_DIR = Path(__file__).resolve().parent
_SKILL_DIR = _SCRIPT_DIR.parent


def _vendor_dir():
    abi = ""
    if hasattr(sys, "_is_gil_enabled"):
        try:
            if not sys._is_gil_enabled():
                abi = "t"
        except Exception:
            pass
    tag = "%d.%d%s-%s" % (sys.version_info[0], sys.version_info[1], abi,
                          sysconfig.get_platform().replace("-", "_").replace(".", "_"))
    return _SKILL_DIR / "vendor" / ("py" + tag)


_VENDOR = _vendor_dir()
if _VENDOR.is_dir():
    sys.path.insert(0, str(_VENDOR))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CRYPTO_KEY = hashlib.sha256(b"weaveremobilepc").digest()
SECRET_KEY_RE = re.compile(
    r"pass|pwd|token|secret|credential|cookie|session|auth|remember|autologin|accesstk|access[_-]?key|app[_-]?key",
    re.I,
)
LOCAL_SKIP_RE = re.compile(r"(?i)login|credential|secret|token", re.I)
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,252})$")
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9._@-]{1,80}$")


class ProtocolError(RuntimeError):
    pass


class AuthExpired(RuntimeError):
    pass


# ----------------------------------------------------------------------------
# Client data discovery (current user, current server only)
# ----------------------------------------------------------------------------
def is_client_data_dir(path):
    return os.path.isfile(os.path.join(path, "sqlite3", "em7.db"))


def discover_roots(appdata):
    out = []
    try:
        names = os.listdir(appdata)
    except OSError:
        return out
    for name in sorted(names):
        p = os.path.join(appdata, name)
        if os.path.isdir(p) and is_client_data_dir(p):
            out.append(p)
    return out


def _inside(base, path):
    base = os.path.realpath(base)
    path = os.path.realpath(path)
    return os.path.commonpath([base, path]) == base


def resolve_root(explicit=None):
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise SystemExit("APPDATA is not set (this tool runs on Windows clients only)")
    base = os.path.realpath(appdata)
    if explicit:
        if _has_reparse_in_path(explicit):
            raise SystemExit("--root must not traverse a link or junction")
        p = os.path.realpath(explicit)
        if not _inside(base, p):
            raise SystemExit("--root must be inside %APPDATA%")
        if not is_client_data_dir(p):
            raise SystemExit("not a client data directory (sqlite3/em7.db not found)")
        return p
    roots = [os.path.realpath(p) for p in discover_roots(appdata)
             if _inside(base, p) and not _has_reparse_in_path(p)]
    if len(roots) == 1:
        return roots[0]
    if not roots:
        raise SystemExit("no e-mobile client data directory under %APPDATA%; start the client and log in once")
    raise SystemExit("multiple client data directories found; pass --root <dir>")


def _db_uri(path):
    return Path(path).resolve().as_uri() + "?mode=ro"


def recorded_server(root):
    db = os.path.join(root, "sqlite3", "em7.db")
    if not os.path.isfile(db) or not _inside(root, db) or _has_reparse_in_path(db):
        raise SystemExit("client database not found")
    try:
        con = sqlite3.connect(_db_uri(db), uri=True)
        try:
            row = con.execute("select url from urls order by lastLoginTime desc").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        raise SystemExit("cannot read the client server list")
    if not row or not isinstance(row[0], str) or not row[0].strip():
        raise SystemExit("no server address recorded; log in with the client once")
    return row[0]


def normalize_base(url):
    text = (url or "").strip()
    p = urlparse(text)
    if p.scheme != "https" or not p.hostname:
        raise SystemExit("server address must be HTTPS")
    if p.username or p.password or p.query or p.fragment:
        raise SystemExit("server address must not contain credentials, query or fragment")
    if p.path.rstrip("/") not in ("", "/emweb", "/emp"):
        raise SystemExit("server address must point at the host root or /emweb//emp")
    port = p.port
    netloc = p.hostname.lower() + (":%d" % port if port and port != 443 else "")
    return "https://%s/emp" % netloc


def trusted_base(root, override=None):
    recorded = normalize_base(recorded_server(root))
    if override:
        cand = normalize_base(override)
        if urlparse(cand).netloc != urlparse(recorded).netloc:
            raise SystemExit("--base must be the same host (and port) as the client login record")
        return cand
    return recorded


def current_host(root):
    host = urlparse(trusted_base(root)).hostname
    if not host:
        raise SystemExit("recorded server address has no host")
    return host


def local_host_dir(root, base=None):
    host = urlparse(base).hostname if base else current_host(root)
    base = os.path.join(root, "User Files")
    for name in (host, "https-" + host, "http-" + host):
        p = os.path.join(base, name)
        if os.path.isdir(p) and _inside(root, p) and not _has_reparse_in_path(p):
            return os.path.realpath(p)
    return None


def _base_users_for_origin(root, origin):
    p = os.path.join(root, "User Files", "base.json")
    if not os.path.isfile(p) or not _inside(root, p) or _has_reparse_in_path(p):
        return []
    try:
        d = _read_json_file(p) or {}
    except Exception:
        return []
    users = []
    for dom in d.get("domains") or []:
        if not isinstance(dom, dict):
            continue
        url = dom.get("url")
        if not isinstance(url, str):
            continue
        try:
            if urlparse(normalize_base(url)).netloc != origin:
                continue
        except SystemExit:
            continue
        for user in dom.get("users") or []:
            if isinstance(user, dict):
                users.append(user)
    return users


def client_identity(root, base=None):
    """Return (access_token, user_id, display_name) for the single user of the recorded origin."""
    origin = urlparse(base or trusted_base(root)).netloc
    users = [u for u in _base_users_for_origin(root, origin)
             if isinstance(u.get("access_token"), str) and u["access_token"].strip()]
    if len(users) != 1:
        return None, None, None
    uid = users[0].get("base_user_id")
    uid = str(uid) if uid is not None else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", uid):
        return None, None, None
    name = users[0].get("base_user_name")
    if isinstance(name, str):
        name = name.strip()
        if not (1 <= len(name) <= 40) or any(ord(c) < 32 for c in name):
            name = None
    else:
        name = None
    return users[0]["access_token"].strip(), uid, name


def current_user_dir(root, base=None):
    host_dir = local_host_dir(root, base)
    _, uid, _ = client_identity(root, base)
    if not host_dir or not uid:
        return None
    p = os.path.join(host_dir, uid)
    if os.path.isdir(p) and _inside(host_dir, p) and not _has_reparse_in_path(p):
        return os.path.realpath(p)
    return None


def current_user_dir(root, base=None):
    host_dir = local_host_dir(root, base)
    _, uid, _ = client_identity(root, base)
    if not host_dir or not uid:
        return None
    p = os.path.join(host_dir, uid)
    if os.path.isdir(p) and _inside(host_dir, p) and not _has_reparse_in_path(p):
        return os.path.realpath(p)
    return None


# ----------------------------------------------------------------------------
# Local JSON decryption (AES-256-CTR, IV = first 16 ASCII chars)
# ----------------------------------------------------------------------------
def em_decrypt(hex_text):
    text = (hex_text or "").strip()
    if len(text) < 17:
        raise ValueError("ciphertext too short")
    iv = text[:16].encode("ascii")
    data = bytes.fromhex(text[16:])
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    dec = Cipher(algorithms.AES(CRYPTO_KEY), modes.CTR(iv)).decryptor()
    return (dec.update(data) + dec.finalize()).decode("utf-8", "replace")


def redact(obj, enabled=True):
    if not enabled:
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if SECRET_KEY_RE.search(str(k)):
                out[k] = "<redacted>"
            else:
                out[k] = redact(v, True)
        return out
    if isinstance(obj, list):
        return [redact(x, True) for x in obj]
    if isinstance(obj, str):
        s = obj.strip()
        if s[:1] in ("{", "["):
            try:
                parsed = json.loads(s)
            except Exception:
                return obj
            if isinstance(parsed, (dict, list)):
                cleaned = redact(parsed, True)
                if cleaned != parsed:
                    return json.dumps(cleaned, ensure_ascii=False)
            return obj
        if len(s) >= 32 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", s):
            return "<redacted>"
    return obj


def _read_json_file(path):
    raw = Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    if not raw:
        return None
    return json.loads(em_decrypt(raw))


GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
LOCAL_PATH_RE = re.compile(r"^[A-Za-z]:\\[^\r\n?*<>|\"]{1,240}$")


def _project_system(obj):
    out = {}
    if not isinstance(obj, dict):
        return out
    ws = obj.get("winSize")
    if isinstance(ws, list) and len(ws) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in ws):
        out["winSize"] = ws
    for key in ("isLogout", "logoutTime", "notifiSwitch", "fileDownloadPathSwitch"):
        if isinstance(obj.get(key), bool):
            out[key] = obj[key]
    cd = obj.get("contactDraggable")
    if isinstance(cd, int) and not isinstance(cd, bool):
        out["contactDraggable"] = cd
    fs = obj.get("fontSize")
    if isinstance(fs, str) and re.fullmatch(r"\d{1,2}", fs):
        out["fontSize"] = fs
    fc = obj.get("fontColor")
    if isinstance(fc, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", fc):
        out["fontColor"] = fc
    return out


def _project_files(obj):
    out = {}
    if not isinstance(obj, dict):
        return out
    addr = obj.get("address")
    if not isinstance(addr, dict):
        return out
    clean = {}
    for key, value in addr.items():
        if not GUID_RE.match(str(key)):
            continue
        if not isinstance(value, str):
            continue
        if value.startswith("\\\\") or "://" in value or any(ch in value for ch in "?#%"):
            continue
        if not LOCAL_PATH_RE.match(value):
            continue
        clean[key] = value
    if clean:
        out["address"] = clean
    return out


LOCAL_PROJECTIONS = {"system.json": _project_system, "files.json": _project_files}


def read_local_json(root, base=None):
    user_dir = current_user_dir(root, base)
    if not user_dir:
        raise SystemExit("cannot determine the current user data directory")
    out = {}
    for name, project in LOCAL_PROJECTIONS.items():
        p = os.path.join(user_dir, name)
        if not os.path.isfile(p) or not _inside(user_dir, p) or _is_reparse(p):
            continue
        try:
            obj = _read_json_file(p)
        except Exception:
            out[name] = "<decrypt failed>"
            continue
        projected = project(obj)
        if projected:
            out[name] = projected
    return out


def client_access_token(root, base=None):
    return client_identity(root, base)[0]


def _is_reparse(path):
    try:
        st = os.lstat(str(path))
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _has_reparse_in_path(target):
    text = str(Path(target))
    anchor = Path(text).anchor
    cur = anchor
    for part in Path(text).parts[1:]:
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except OSError:
            return False
        if getattr(st, "st_file_attributes", 0) & 0x400:
            return True
    return False


def validate_out_path(path, root=None):
    if not path:
        return None
    text = str(path)
    if os.name == "nt":
        if text.startswith("\\\\"):
            raise SystemExit("--out must not be a UNC path")
        drive, rest = os.path.splitdrive(text)
        if not drive or not re.fullmatch(r"[A-Za-z]:", drive) or not text.startswith(drive + "\\"):
            raise SystemExit("--out must be an absolute drive path")
        if ":" in rest:
            raise SystemExit("--out must not use an alternate data stream")
        import ctypes

        kind = ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")
        if kind not in (2, 3):
            raise SystemExit("--out must be on a local fixed or removable drive")
        if _has_reparse_in_path(text):
            raise SystemExit("--out must not traverse a link or junction")
    target = Path(text).resolve()
    skill = _SKILL_DIR.resolve()
    if target == skill or skill in target.parents:
        raise SystemExit("--out must not point inside the skill directory")
    if root and _inside(root, target):
        raise SystemExit("--out must not point inside the client data directory")
    if not target.parent.is_dir():
        raise SystemExit("--out parent directory does not exist")
    return target


def write_out(path, data, root=None):
    target = validate_out_path(path, root)
    try:
        with target.open("x", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    except FileExistsError:
        raise SystemExit("--out already exists; choose a new file name")
    except OSError:
        raise SystemExit("cannot write --out file")
    return target


def emit_json(data, args, count_text, root=None):
    if args.out:
        write_out(args.out, data, root)
        print("written: " + count_text)
        return
    if getattr(args, "print_content", False):
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return
    print(count_text + " (use --out to write a file, or --print for an explicit display)")


def cmd_local(args):
    root = resolve_root(args.root)
    base = trusted_base(root, args.base)
    data = read_local_json(root, base)
    emit_json(data, args, "local files: %d" % len(data), root)


def cmd_creds(args):
    root = resolve_root(args.root)
    base = trusted_base(root, args.base)
    token, uid, name = client_identity(root, base)
    print("base host:", urlparse(base).hostname or "")
    print("account :", name or "unavailable")
    print("password material: not inspected (no stable account identifier in the client record)")


# ----------------------------------------------------------------------------
# HTTP API (no redirects, TLS verified)
# ----------------------------------------------------------------------------
class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_open(req, timeout=15):
    opener = build_opener(_NoRedirect())
    try:
        return opener.open(req, timeout=timeout)
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise ProtocolError("server attempted a redirect; refusing to forward credentials")
        raise


def _errcode_ok(d):
    code = d.get("errcode")
    if isinstance(code, bool) or not isinstance(code, int):
        raise ProtocolError("server response has no valid errcode")
    if code == 42001:
        raise AuthExpired("access token expired or was replaced by another login")
    if code != 0:
        raise ProtocolError("server returned errcode %d" % code)


class EmHTTP:
    def __init__(self, access_token, base):
        self.base = base
        self.token = access_token

    def _request(self, path, body=None, timeout=15):
        req = Request(self.base + path)
        req.add_header("access_token", self.token)
        req.add_header("emaccesstk", self.token)
        req.add_header("User-Agent", "Mozilla/5.0 E-Mobile/7.2.13")
        if body is not None:
            req.data = json.dumps(body).encode("utf-8")
            req.add_header("Content-Type", "application/json")
        with http_open(req, timeout) as resp:
            raw = resp.read().decode("utf-8")
        try:
            d = json.loads(raw)
        except Exception:
            raise ProtocolError("server returned an unreadable response")
        if not isinstance(d, dict):
            raise ProtocolError("server response is not an object")
        return d

    def gettoken(self):
        q = urlencode({"clienttype": "pc", "version": "7.2.13"})
        d = self._request("/api/msg/gettoken?" + q)
        _errcode_ok(d)
        for key in ("msg_token", "msg_udid", "msg_user_id", "pc_api_ip", "pc_port", "pc_encrypt"):
            if key not in d:
                raise ProtocolError("server response is missing %s" % key)
        return d

    def msg_get(self, msgids):
        requested = [str(x) for x in msgids]
        d = self._request("/api/msg/get", body={"msgids": msgids})
        _errcode_ok(d)
        payload = None
        for key in ("msgList", "messages", "msgs", "data"):
            if key in d:
                payload = d[key]
                break
        if not isinstance(payload, (list, dict)):
            raise ProtocolError("message response has no message payload")
        cleaned = sanitize_message_payload(payload, requested)
        if isinstance(payload, dict) and not cleaned:
            raise ProtocolError("message response has no usable message payload")
        if isinstance(payload, list) and payload and not cleaned:
            raise ProtocolError("message records failed validation")
        return cleaned if cleaned is not None else []


# ----------------------------------------------------------------------------
# XMPP over WebSocket (SCRAM-SHA-1 with ServerSignature check)
# ----------------------------------------------------------------------------
ENTERPRISE_NETS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _is_special_ip(host):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified


def _is_enterprise_private(host):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in net for net in ENTERPRISE_NETS)


def validate_im_target(cfg, api_host):
    host = str(cfg.get("pc_api_ip") or "").strip()
    if not host or not HOST_RE.match(host):
        raise ProtocolError("IM endpoint host is invalid")
    if str(cfg.get("pc_encrypt")) != "1":
        raise ProtocolError("IM endpoint is not encrypted; refusing to continue")
    try:
        port = int(cfg.get("pc_port"))
    except Exception:
        raise ProtocolError("IM endpoint port is invalid")
    if not 0 < port < 65536:
        raise ProtocolError("IM endpoint port is invalid")
    if _is_special_ip(host):
        raise ProtocolError("IM endpoint is a special-purpose address")
    if host != api_host and not _is_enterprise_private(host):
        raise ProtocolError("IM endpoint is not the login server and is not an enterprise-private address")
    return "wss://%s:%d/ws/" % (host, port)


def check_bind_response(xml_text, jid_node, domain, resource):
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        raise ProtocolError("IM binding response is malformed")
    if root.tag not in ("iq", "{jabber:client}iq") or (root.get("id") or "") != "bind_1"             or (root.get("type") or "").lower() != "result":
        raise ProtocolError("IM resource binding failed")
    bind_el = next((c for c in list(root)
                    if c.tag == "{urn:ietf:params:xml:ns:xmpp-bind}bind"), None)
    jid_el = None
    if bind_el is not None:
        jid_el = next((c for c in list(bind_el)
                       if c.tag == "{urn:ietf:params:xml:ns:xmpp-bind}jid"), None)
    expected = "%s@%s/%s" % (jid_node, domain, resource)
    if jid_el is None or (jid_el.text or "").strip() != expected:
        raise ProtocolError("IM resource binding returned an unexpected JID")
    return True


class EmXMPP:
    RESOURCE = "pc"
    DOMAIN = "weaver"

    def __init__(self, cfg, api_host):
        self.token = cfg["msg_token"]
        self.udid = str(cfg["msg_udid"]).lower()
        self.uid = str(cfg["msg_user_id"])
        self.domain = cfg.get("msg_domain") or self.DOMAIN
        self.ws_url = validate_im_target(cfg, api_host)
        self.jid_node = "%s|%s" % (self.uid, self.udid)
        self.ws = None

    def _scram(self, cfbare, server_first, password):
        attrs = dict(a.split("=", 1) for a in server_first.split(",") if "=" in a)
        if not all(k in attrs for k in ("r", "s", "i")):
            raise ProtocolError("SCRAM challenge is missing fields")
        cnonce = cfbare.split("r=", 1)[1]
        snonce = attrs["r"]
        if not snonce.startswith(cnonce) or len(snonce) <= len(cnonce):
            raise ProtocolError("SCRAM server nonce does not extend the client nonce")
        try:
            salt = base64.b64decode(attrs["s"], validate=True)
            iters = int(attrs["i"])
        except Exception:
            raise ProtocolError("SCRAM challenge values are invalid")
        if not salt or not 0 < iters <= 1000000:
            raise ProtocolError("SCRAM challenge values are out of range")
        salted = hmac_iter(password.encode(), salt + b"\x00\x00\x00\x01", iters)
        ck = hmac_mod.new(salted, b"Client Key", hashlib.sha1).digest()
        st = hashlib.sha1(ck).digest()
        auth_msg = ",".join([cfbare, server_first, "c=biws,r=" + snonce]).encode()
        client_sig = hmac_mod.new(st, auth_msg, hashlib.sha1).digest()
        proof = base64.b64encode(bytes(a ^ b for a, b in zip(ck, client_sig))).decode()
        server_key = hmac_mod.new(salted, b"Server Key", hashlib.sha1).digest()
        server_sig = base64.b64encode(hmac_mod.new(server_key, auth_msg, hashlib.sha1).digest()).decode()
        return proof, server_sig, snonce

    def connect(self, verbose=False):
        import websocket

        try:
            self.ws = websocket.WebSocket()
            self.ws.connect(self.ws_url, timeout=15, subprotocols=["xmpp"], redirect_limit=0,
                            http_proxy_host=None, http_proxy_port=None)
            status = getattr(getattr(self.ws, "handshake_response", None), "status", None)
            if status != 101 or not getattr(self.ws, "connected", False):
                raise ProtocolError("IM WebSocket handshake was not 101")
            self.inq = queue.Queue()
            threading.Thread(target=self._pump, daemon=True).start()

            self.ws.send('<open xmlns="urn:ietf:params:xml:ns:xmpp-framing" to="%s" version="1.0"/>' % self.domain)
            self._recv(lambda x: "features" in x)
            cnonce = base64.b64encode(os.urandom(12)).decode().rstrip("=")
            cfbare = "n=%s,r=%s" % (self.jid_node, cnonce)
            self.ws.send(
                '<auth xmlns="urn:ietf:params:xml:ns:xmpp-sasl" mechanism="SCRAM-SHA-1">'
                + base64.b64encode(("n,," + cfbare).encode()).decode()
                + "</auth>"
            )
            chal = self._recv(lambda x: "challenge" in x or "failure" in x)
            if not chal or "challenge" not in chal:
                raise ProtocolError("IM authentication was rejected")
            m = re.search(r">([^<]+)<", chal)
            if not m:
                raise ProtocolError("IM challenge is malformed")
            payload = base64.b64decode(m.group(1)).decode()
            proof, server_sig, snonce = self._scram(cfbare, payload, self.token)
            final = base64.b64encode(("c=biws,r=%s,p=%s" % (snonce, proof)).encode()).decode()
            self.ws.send('<response xmlns="urn:ietf:params:xml:ns:xmpp-sasl">%s</response>' % final)
            ok = self._recv(lambda x: "success" in x or "failure" in x)
            if not ok or "failure" in ok:
                raise ProtocolError("IM authentication failed")
            m = re.search(r">([^<]*)<", ok)
            v = ""
            if m and m.group(1).strip():
                try:
                    parts = dict(a.split("=", 1) for a in base64.b64decode(m.group(1)).decode().split(",") if "=" in a)
                    v = parts.get("v", "")
                except Exception:
                    raise ProtocolError("IM server signature is malformed")
            if not v or not hmac_mod.compare_digest(v, server_sig):
                raise ProtocolError("IM server signature did not verify")
            self.ws.send('<open xmlns="urn:ietf:params:xml:ns:xmpp-framing" to="%s" version="1.0"/>' % self.domain)
            self._recv(lambda x: "features" in x)
            self.ws.send(
                '<iq type="set" id="bind_1"><bind xmlns="urn:ietf:params:xml:ns:xmpp-bind">'
                "<resource>%s</resource></bind></iq>" % self.RESOURCE
            )
            bind = self._recv(lambda x: 'id="bind_1"' in x or "id='bind_1'" in x or "failure" in x)
            check_bind_response(bind, self.jid_node, self.domain, self.RESOURCE)
            self.ws.send("<presence xmlns='jabber:client'><device>pc</device><priority>1</priority></presence>")
            if verbose:
                print("[xmpp] ready")
        except Exception:
            self.close()
            raise

    def _pump(self):
        while True:
            try:
                d = self.ws.recv()
                if d is None:
                    break
                self.inq.put(d)
            except Exception:
                break

    def _recv(self, pred, timeout=15):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d = self.inq.get(timeout=1)
            except Exception:
                continue
            if pred(d):
                return d
        raise ProtocolError("IM response timed out")

    def iq(self, xmlns, query_json, timeout=15):
        iqid = "emg_" + uuid.uuid4().hex[:12]
        payload = html.escape(json.dumps(query_json, ensure_ascii=False, separators=(",", ":")), quote=False)
        self.ws.send(
            '<iq id="%s" to="%s" type="get" xmlns="%s"><query>%s</query></iq>'
            % (iqid, self.domain, xmlns, payload)
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d = self.inq.get(timeout=1)
            except Exception:
                continue
            if ('id="%s"' % iqid) not in d and ("id='%s'" % iqid) not in d:
                continue
            try:
                root = ET.fromstring(d)
            except Exception:
                raise ProtocolError("server sent malformed XML")
            if root.tag not in ("iq", "{%s}iq" % xmlns) or (root.get("id") or "") != iqid:
                raise ProtocolError("server response is not the requested IQ")
            rtype = (root.get("type") or "").lower()
            if rtype == "error":
                raise ProtocolError("server rejected the query")
            if rtype != "result":
                raise ProtocolError("server response is not a result")
            query = None
            for child in list(root):
                if child.tag not in ("query", "{%s}query" % xmlns):
                    continue
                query = child
                break
            if query is None:
                raise ProtocolError("server response has no query payload")
            try:
                return json.loads(query.text or "")
            except Exception:
                raise ProtocolError("server response payload is not valid JSON")
        raise ProtocolError("query timed out")

    def conversations(self, page_size=100, lasttime=""):
        data = self.iq("http://weaver.com.cn/getConversation",
                       {"pageSize": page_size, "lasttime": lasttime, "groupTop": 1})
        if not isinstance(data, dict) or not isinstance(data.get("conversations"), list):
            raise ProtocolError("conversation response is missing conversations")
        raw = data["conversations"]
        cleaned = [x for x in (sanitize_conversation(c) for c in raw) if x]
        if raw and not cleaned:
            raise ProtocolError("conversation records failed validation")
        return {"conversations": cleaned}

    def history(self, target_id, target_type=1, page=1, page_size=20, keyword="",
                sender_id="", last_time=None):
        data = self.iq("http://weaver.com.cn/history/search", {
            "targetId": str(target_id),
            "targetType": target_type,
            "fromUserId": self.uid,
            "lastTime": last_time if last_time is not None else int(time.time() * 1000),
            "pageSize": page_size,
            "pageNumber": page,
            "keyword": keyword,
            "msgType": "",
            "senderId": sender_id,
            "startTime": None,
            "endTime": None,
        })
        if not isinstance(data, dict) or not isinstance(data.get("searchedHistory"), list):
            raise ProtocolError("history response is missing searchedHistory")
        raw = data["searchedHistory"]
        cleaned = [x for x in (sanitize_message(m) for m in raw) if x]
        if raw and not cleaned:
            raise ProtocolError("history records failed validation")
        return {"searchedHistory": cleaned,
                "totalCount": sanitize_total(data.get("totalCount"))}

    def global_search(self, keyword, page=1, page_size=20):
        data = self.iq("http://weaver.com.cn/chat/search", {
            "searchType": "",
            "keyword": keyword,
            "fromUserId": self.uid,
            "pageSize": page_size,
            "pageNumber": page,
            "startTime": None,
            "endTime": None,
        })
        if not isinstance(data, dict) or not isinstance(data.get("searchedHistory"), list):
            raise ProtocolError("search response is missing searchedHistory")
        raw = data["searchedHistory"]
        cleaned = [x for x in (sanitize_message(m) for m in raw) if x]
        if raw and not cleaned:
            raise ProtocolError("search records failed validation")
        return {"searchedHistory": cleaned, "totalCount": sanitize_total(data.get("totalCount"))}

    def close(self):
        try:
            if self.ws is not None:
                try:
                    self.ws.send('<close xmlns="urn:ietf:params:xml:ns:xmpp-framing"/>')
                    time.sleep(0.2)
                except Exception:
                    pass
                self.ws.close()
        except Exception:
            pass


def hmac_iter(password, salt, iterations):
    u = hmac_mod.new(password, salt, hashlib.sha1).digest()
    out = u
    for _ in range(iterations - 1):
        u = hmac_mod.new(password, u, hashlib.sha1).digest()
        out = bytes(a ^ b for a, b in zip(out, u))
    return out


# ----------------------------------------------------------------------------
# access_token via CDP (explicit, loopback only, same origin and port)
# ----------------------------------------------------------------------------
def _cdp_json(port, timeout=4):
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    req = Request("http://127.0.0.1:%d/json" % port)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise ProtocolError("CDP endpoint attempted a redirect")
        raise ProtocolError("CDP endpoint is not reachable")
    except Exception:
        raise ProtocolError("CDP endpoint is not reachable")


def _expected_origin(host, port):
    return "https://%s" % (host if port in (None, 443) else "%s:%d" % (host, port))


def token_via_cdp(port, expected_host, expected_port):
    import websocket

    if not 0 < int(port) < 65536:
        raise ProtocolError("invalid CDP port")
    targets = _cdp_json(int(port))
    if not isinstance(targets, list):
        raise ProtocolError("CDP target list is malformed")
    origin = _expected_origin(expected_host, expected_port)
    for t in targets:
        if not isinstance(t, dict) or t.get("type") != "page":
            continue
        page = urlparse(t.get("url", ""))
        if page.scheme != "https" or page.hostname != expected_host:
            continue
        if (page.port or 443) != (expected_port or 443):
            continue
        ws_url = t.get("webSocketDebuggerUrl", "")
        ws_parts = urlparse(ws_url)
        if ws_parts.scheme != "ws" or ws_parts.hostname != "127.0.0.1":
            continue
        if ws_parts.port != int(port):
            continue
        ws = websocket.create_connection(
            ws_url, timeout=8, redirect_limit=0, http_proxy_host=None, http_proxy_port=None,
            http_no_proxy=["127.0.0.1"])
        try:
            status = getattr(getattr(ws, "handshake_response", None), "status", None)
            if status != 101 or not getattr(ws, "connected", False):
                raise ProtocolError("CDP WebSocket handshake was not 101")
            expr = ('(function(){var o=location.origin;'
                    'if(o!==%s)return JSON.stringify({ok:false,origin:o});'
                    'return JSON.stringify({ok:true,origin:o,info:localStorage.getItem("nc-current-info")});})()'
                    % json.dumps(origin))
            ws.send(json.dumps({"id": 10, "method": "Runtime.evaluate",
                                "params": {"expression": expr, "returnByValue": True}}))
            deadline = time.time() + 8
            value = None
            while time.time() < deadline:
                msg = json.loads(ws.recv())
                if msg.get("id") == 10:
                    value = msg.get("result", {}).get("result", {}).get("value")
                    break
            if not value:
                raise ProtocolError("CDP evaluation timed out")
            try:
                payload = json.loads(value)
            except Exception:
                raise ProtocolError("CDP evaluation returned malformed data")
            if payload.get("ok") is not True or payload.get("origin") != origin:
                raise ProtocolError("CDP page origin does not match the login server")
            raw = payload.get("info")
            if not raw:
                raise ProtocolError("the client is not logged in")
            data = json.loads(raw)
            token = (data.get("currentUser") or {}).get("access_token")
            if not isinstance(token, str) or not token:
                raise ProtocolError("the client did not expose an access token")
            return token
        finally:
            ws.close()
    raise ProtocolError("no matching client page on this CDP port")


def get_token(args, root, base, expected_host, expected_port):
    if args.token_file:
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    elif args.cdp:
        token = token_via_cdp(args.cdp, expected_host, expected_port)
    else:
        raise SystemExit("no access token: pass --cdp <port> (client started with "
                         "--remote-debugging-port=<port>) or --token-file")
    local = client_access_token(root, base)
    if not local:
        raise SystemExit("cannot verify the current client login; start/log in the client once")
    if not hmac_mod.compare_digest(str(token), str(local)):
        raise SystemExit("the supplied token does not belong to the current client login")
    return token


# ----------------------------------------------------------------------------
# Rendering and helpers
# ----------------------------------------------------------------------------
def msg_time(m):
    body = m.get("opBody") if isinstance(m.get("opBody"), dict) else {}
    for src in (m, body):
        try:
            v = int(src.get("sendTime") or 0)
        except Exception:
            v = 0
        if v:
            return v
    return 0


def msg_key(m):
    body = m.get("opBody") if isinstance(m.get("opBody"), dict) else {}
    for src in (m, body):
        for k in ("msgId", "msgid", "id"):
            if src.get(k):
                return str(src[k])
    return None


MSG_ID_KEYS = ("msgId", "msgid", "id")
EXTRA_KEYS = {"senderid", "senderId", "sendername", "senderName"}
BODY_KEYS = {"content", "msgType", "sendTime", "extra"}
CONV_KEYS = {"targetid", "targetId", "targetname", "targettype", "targetType",
             "groupName", "msgcontent", "lastTime", "top", "disturb", "unread"}
MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _id_value(v):
    return v if isinstance(v, (str, int)) and not isinstance(v, bool) else None


def _int_value(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _str_value(v):
    return v if isinstance(v, str) else None


def _extra_value(v):
    if isinstance(v, str):
        try:
            parsed = json.loads(v)
        except Exception:
            return None
        if not isinstance(parsed, dict):
            return None
        v = parsed
    if not isinstance(v, dict):
        return None
    out = {k: val for k, val in v.items()
           if k in EXTRA_KEYS and isinstance(val, (str, int)) and not isinstance(val, bool)}
    return out or None


def sanitize_body(body):
    out = {}
    if isinstance(body.get("content"), str):
        out["content"] = body["content"]
    if _int_value(body.get("sendTime")) is not None:
        out["sendTime"] = body["sendTime"]
    for key in ("msgType",):
        if isinstance(body.get(key), (str, int)) and not isinstance(body.get(key), bool):
            out[key] = body[key]
    # opBody ids are not confirmed aliases of the message id; never export them.
    if "extra" in body:
        extra = _extra_value(body["extra"])
        if extra:
            out["extra"] = extra
    return out


def sanitize_message(m):
    if not isinstance(m, dict):
        return None
    out = {}
    rid = record_id(m)
    if rid is not None:
        out["msgId"] = rid
    if _int_value(m.get("sendTime")) is not None:
        out["sendTime"] = m["sendTime"]
    for key in ("fromUserId", "senderId", "senderid"):
        if isinstance(m.get(key), (str, int)) and not isinstance(m.get(key), bool):
            out[key] = m[key]
    for key in ("content", "msgcontent", "targetname"):
        if isinstance(m.get(key), str):
            out[key] = m[key]
    for key in ("msgType", "targetType", "targettype"):
        if isinstance(m.get(key), (str, int)) and not isinstance(m.get(key), bool):
            out[key] = m[key]
    body = m.get("opBody")
    if isinstance(body, dict):
        cleaned = sanitize_body(body)
        if cleaned:
            out["opBody"] = cleaned
    if "extra" in m:
        extra = _extra_value(m["extra"])
        if extra:
            out["extra"] = extra
    return out or None


def sanitize_conversation(c):
    if not isinstance(c, dict):
        return None
    out = {}
    for key in ("targetid", "targetId"):
        if _id_value(c.get(key)) is not None:
            out[key] = c[key]
    for key in ("targetname", "groupName", "msgcontent"):
        if isinstance(c.get(key), str):
            out[key] = c[key]
    for key in ("targettype", "targetType"):
        if isinstance(c.get(key), (str, int)) and not isinstance(c.get(key), bool):
            out[key] = c[key]
    for key in ("lasttime", "lastTime", "unread"):
        if _int_value(c.get(key)) is not None:
            out[key] = c[key]
    for key in ("top", "disturb"):
        if isinstance(c.get(key), (bool, int)):
            out[key] = c[key]
    return out or None


def record_id(m):
    if not isinstance(m, dict):
        return None
    values = set()
    for key in MSG_ID_KEYS:
        if _id_value(m.get(key)) is not None:
            values.add(str(m[key]))
    if len(values) > 1:
        raise ProtocolError("message record has conflicting id fields")
    return next(iter(values)) if values else None


def sanitize_message_payload(payload, requested):
    requested = set(str(x) for x in requested)
    if isinstance(payload, list):
        out = []
        for raw in payload:
            rid = record_id(raw)
            if rid is None or rid not in requested:
                raise ProtocolError("message response contains an unrequested record")
            cleaned = sanitize_message(raw)
            if not cleaned:
                raise ProtocolError("message record failed validation")
            out.append(cleaned)
        return out
    if isinstance(payload, dict):
        if any(k in payload for k in ("msgId", "msgid", "id", "opBody", "content", "sendTime")):
            rid = record_id(payload)
            if rid is None or rid not in requested:
                raise ProtocolError("message response contains an unrequested record")
            return sanitize_message(payload)
        out = {}
        for key, value in payload.items():
            if not isinstance(key, str) or key not in requested or not MESSAGE_ID_RE.match(key):
                raise ProtocolError("message response contains an unexpected mapping key")
            if not isinstance(value, dict):
                raise ProtocolError("message mapping value is not a record")
            rid = record_id(value)
            if rid is None or rid != key:
                raise ProtocolError("message mapping key does not match the record id")
            cleaned = sanitize_message(value)
            if not cleaned:
                raise ProtocolError("message mapping record failed validation")
            out[key] = cleaned
        return out
    return None


def sanitize_total(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def fmt_msg(item):
    body = item.get("opBody") if isinstance(item.get("opBody"), dict) else item
    ts = msg_time(item)
    tstr = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts / 1000)) if ts else ""
    sender = item.get("fromUserId") or ""
    if not sender:
        extra = body.get("extra") if isinstance(body.get("extra"), (dict, str)) else item.get("extra")
        if isinstance(extra, dict):
            sender = extra.get("senderid") or extra.get("senderId") or "?"
        elif isinstance(extra, str):
            try:
                sender = json.loads(extra).get("senderid", "?")
            except Exception:
                sender = "?"
        else:
            sender = "?"
    content = (body.get("content") or "").replace("\n", "\\n")
    mtype = body.get("msgType")
    tag = {2: "[图]", 4: "[语音]", 6: "[文件]", 10: "[公告]"}.get(
        mtype, "[%s]" % mtype if mtype not in (1, "1", None) else "")
    return "[%s] %s: %s%s" % (tstr, sender, tag, content)


def parse_day(value, end=False):
    try:
        d = datetime.strptime(value, "%Y-%m-%d").date()
    except Exception:
        raise SystemExit("date must be YYYY-MM-DD")
    dt = datetime.combine(d + timedelta(days=1) if end else d, dtime.min)
    return int(time.mktime(dt.timetuple()) * 1000)


def main():
    ap = argparse.ArgumentParser(description="em-grep - e-mobile 7 reader (read-only)")
    ap.add_argument("cmd", choices=["local", "convs", "history", "search", "msgget", "creds"])
    ap.add_argument("--root", default=None, help="client data directory (must be under %%APPDATA%%)")
    ap.add_argument("--base", default=None, help="same HTTPS host and port as the client login record")
    ap.add_argument("--token-file", default=None)
    ap.add_argument("--cdp", type=int, default=None, help="explicit CDP port on 127.0.0.1")
    ap.add_argument("--out", default=None, help="write JSON to this new file")
    ap.add_argument("--print", dest="print_content", action="store_true",
                    help="print content to stdout (otherwise only counts are shown)")
    ap.add_argument("--json", action="store_true", help="raw JSON when printing")
    ap.add_argument("target", nargs="?", default=None)
    ap.add_argument("--group", action="store_true", help="target is a group (targetType=2)")
    ap.add_argument("--keyword", default="")
    ap.add_argument("--sender", default="")
    ap.add_argument("--start", default=None, help="start date YYYY-MM-DD (inclusive)")
    ap.add_argument("--end", default=None, help="end date YYYY-MM-DD (inclusive)")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--page-size", type=int, default=20)
    ap.add_argument("--all", action="store_true", help="page through results")
    ap.add_argument("--max", type=int, default=500, help="cap for --all (must be > 0)")
    args = ap.parse_args()

    if args.max <= 0 or args.page < 1 or args.page_size < 1:
        raise SystemExit("--max and --page-size must be > 0, --page >= 1")
    if args.cmd == "local":
        cmd_local(args)
        return
    if args.cmd == "creds":
        cmd_creds(args)
        return

    # Validate command arguments before any network / IM connection.
    keyword = args.keyword or args.target or ""
    if args.cmd == "history" and not args.target:
        raise SystemExit("history needs a target id (from convs; add --group for groups)")
    if args.cmd == "search":
        if args.start or args.end:
            raise SystemExit("search does not support date filters; use history for a conversation")
        if not keyword.strip():
            raise SystemExit("search needs a keyword")
    if args.cmd == "msgget":
        ids = [x.strip() for x in (args.target or "").split(",") if x.strip()]
        if not ids:
            raise SystemExit("msgget needs one or more ids: msgget <id1>,<id2>")
    st_ts = parse_day(args.start) if args.start else None
    et_ts = parse_day(args.end, end=True) if args.end else None
    if st_ts is not None and et_ts is not None and st_ts >= et_ts:
        raise SystemExit("--start must be earlier than --end")

    root = resolve_root(args.root)
    validate_out_path(args.out, root)
    base = trusted_base(root, args.base)
    api_host = urlparse(base).hostname
    api_port = urlparse(base).port or 443
    token = get_token(args, root, base, api_host, api_port)
    http = EmHTTP(token, base)

    if args.cmd == "msgget":
        data = http.msg_get(ids)
        emit_json(data, args, "messages requested: %d" % len(ids), root)
        return

    cfg = http.gettoken()
    xmpp = EmXMPP(cfg, api_host)
    xmpp.connect(verbose=False)
    try:
        if args.cmd == "convs":
            data = xmpp.conversations()
            convs = data["conversations"]
            if args.out:
                write_out(args.out, convs, root)
                print("written: conversations: %d" % len(convs))
            elif args.print_content:
                if args.json:
                    print(json.dumps(convs, ensure_ascii=False, indent=1))
                else:
                    for c in convs:
                        name = c.get("targetname") or c.get("groupName")
                        tid = c.get("targetid") or ""
                        tt = "group" if str(c.get("targettype")) == "1" else "user"
                        last = (c.get("msgcontent") or "").replace("\n", " ")[:40]
                        print("%-5s %s %s | %s" % (tt, tid, name, last))
            else:
                print("conversations: %d (use --out or --print)" % len(convs))
        elif args.cmd == "history":
            target_id = args.target.split(",")[0]
            tt = 2 if args.group else 1
            rows = []
            seen = set()
            cursor = None
            pages_fetched = 0
            stop_reason = "not_started"
            while True:
                # The desktop client pages with lastTime only; keep pageNumber at 1
                # for cursor-based pages so the two offsets cannot skip records.
                req_page = args.page if pages_fetched == 0 else 1
                pages_fetched += 1
                data = xmpp.history(target_id, target_type=tt, page=req_page,
                                    page_size=args.page_size, keyword=args.keyword,
                                    sender_id=args.sender, last_time=cursor)
                msgs = data["searchedHistory"]
                for m in msgs:
                    k = msg_key(m)
                    if k is None:
                        rows.append(m)
                    elif k not in seen:
                        seen.add(k)
                        rows.append(m)
                if not args.all:
                    stop_reason = "single_page"
                    break
                if not msgs:
                    stop_reason = "empty"
                    break
                times = [msg_time(m) for m in msgs if msg_time(m)]
                nxt = min(times) if times else None
                if nxt is None or (cursor is not None and nxt >= cursor):
                    stop_reason = "cursor_stall"
                    break
                cursor = nxt
                if pages_fetched >= 100:
                    stop_reason = "page_limit"
                    break
                if len(rows) >= args.max:
                    stop_reason = "max"
                    break
                total = data.get("totalCount")
                if isinstance(total, int) and total > 0 and len(rows) >= total:
                    stop_reason = "total_reached_unverified"
                    break
            partial = True if stop_reason != "complete" else (args.page > 1)
            if st_ts is not None or et_ts is not None:
                rows = [m for m in rows if (st_ts is None or msg_time(m) >= st_ts)
                        and (et_ts is None or msg_time(m) < et_ts)]
            rows.sort(key=lambda m: -msg_time(m))
            if len(rows) > args.max:
                rows = rows[:args.max]
                partial = True
            if args.out:
                payload = {
                    "messages": rows,
                    "meta": {
                        "count": len(rows),
                        "partial": bool(partial),
                        "start": args.start,
                        "end": args.end,
                        "coverage": "newest-first fetch filtered locally" if (st_ts is not None or et_ts is not None) else "no date filter",
                        "max": args.max,
                        "page_start": args.page,
                        "pages_fetched": pages_fetched,
                        "stop_reason": stop_reason,
                    },
                }
                write_out(args.out, payload, root)
                print("written: messages: %d" % len(rows))
            elif args.print_content:
                if args.json:
                    print(json.dumps(rows, ensure_ascii=False, indent=1))
                else:
                    for m in rows:
                        print(fmt_msg(m))
            else:
                print("messages: %d (use --out or --print)" % len(rows))
            if partial:
                print("partial: true (stop=%s, pages=%d; result may be incomplete)" % (stop_reason, pages_fetched))
            if st_ts is not None or et_ts is not None:
                print("coverage: requested date range filtered locally; fetch is newest-first")
        elif args.cmd == "search":
            data = xmpp.global_search(keyword, page=args.page, page_size=args.page_size)
            emit_json(data, args, "search result", root)
    finally:
        xmpp.close()


if __name__ == "__main__":
    try:
        main()
    except AuthExpired as exc:
        print("credential expired: %s" % exc)
        sys.exit(3)
    except ProtocolError as exc:
        print("protocol error: %s" % exc)
        sys.exit(4)
    except SystemExit:
        raise
    except Exception as exc:
        print("error: %s" % exc.__class__.__name__)
        sys.exit(5)