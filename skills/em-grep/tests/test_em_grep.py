"""Unit tests for em-grep helpers (no client, no network, no real data).

Run with: python -m pytest tests -q
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))

import em_grep  # noqa: E402


def test_decrypt_known_vector():
    # AES-256-CTR, key=sha256("weaveremobilepc"), IV bytes = b"0123456789abcdef"
    hex_text = "0123456789abcdef96bc4598b561d575435347a4bfdf6f1c8f55c699babf9983"
    assert em_grep.em_decrypt(hex_text) == '{"hello":"世界","n":1}'


def test_redact_masks_secret_like_keys():
    data = {
        "password": "p",
        "access_token": "t",
        "cookieValue": "c",
        "name": "keep",
        "tokenCount": 3,
        "tokenList": ["a", "b"],
        "nested": [{"secret": "s", "ok": "v"}],
    }
    out = em_grep.redact(data)
    assert out["password"] == "<redacted>"
    assert out["access_token"] == "<redacted>"
    assert out["cookieValue"] == "<redacted>"
    assert out["tokenCount"] == "<redacted>"
    assert out["tokenList"] == "<redacted>"
    assert out["name"] == "keep"
    assert out["nested"][0]["secret"] == "<redacted>"
    assert out["nested"][0]["ok"] == "v"


def test_redact_masks_nested_json_strings():
    inner = json.dumps({"account": "a", "password": "p", "keep": "k"}, ensure_ascii=False)
    out = em_grep.redact({"blob": inner})
    parsed = json.loads(out["blob"])
    assert parsed["password"] == "<redacted>"
    assert parsed["keep"] == "k"
    out2 = em_grep.redact({"cn-login-remembered": inner})
    assert out2["cn-login-remembered"] == "<redacted>"


def test_normalize_base_accepts_common_forms():
    assert em_grep.normalize_base("https://em.example.test") == "https://em.example.test/emp"
    assert em_grep.normalize_base("https://em.example.test/emweb") == "https://em.example.test/emp"
    assert em_grep.normalize_base("https://em.example.test/emp/") == "https://em.example.test/emp"


def _make_client(root: Path, server="https://em.example.test"):
    (root / "sqlite3").mkdir(parents=True)
    con = sqlite3.connect(root / "sqlite3" / "em7.db")
    con.execute("create table urls(url text, lastLoginTime integer)")
    con.execute("insert into urls values(?, 2)", (server,))
    con.commit()
    con.close()
    uf = root / "User Files"
    uf.mkdir()
    base = {"domains": [{"url": server, "users": [
        {"base_user_id": "12680", "base_user_name": "tester", "access_token": "tok"}]}]}
    (uf / "base.json").write_text(_encrypt(json.dumps(base)), encoding="utf-8")


def test_root_discovery_and_base_binding():
    with tempfile.TemporaryDirectory() as td:
        os.environ["APPDATA"] = td
        root = Path(td) / "SomeClient"
        _make_client(root)

        assert em_grep.discover_roots(td) == [str(root)]
        assert em_grep.resolve_root(str(root)) == os.path.realpath(str(root))
        assert em_grep.trusted_base(str(root)) == "https://em.example.test/emp"
        # Same host is accepted, another host or plain HTTP is refused.
        assert em_grep.trusted_base(str(root), "https://em.example.test/emweb") == "https://em.example.test/emp"
        for bad in ("https://evil.example.test", "http://em.example.test"):
            try:
                em_grep.trusted_base(str(root), bad)
            except SystemExit:
                pass
            else:
                raise AssertionError("expected SystemExit for " + bad)


def test_explicit_root_limited_to_appdata():
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as outside:
        os.environ["APPDATA"] = td
        _make_client(Path(outside) / "Client")
        try:
            em_grep.resolve_root(str(Path(outside) / "Client"))
        except SystemExit:
            pass
        else:
            raise AssertionError("root outside APPDATA must be refused")


def test_local_reads_only_current_server_and_skips_login():
    with tempfile.TemporaryDirectory() as td:
        os.environ["APPDATA"] = td
        root = Path(td) / "Client"
        _make_client(root)
        current = root / "User Files" / "https-em.example.test" / "12680"
        current.mkdir(parents=True)
        (root / "User Files" / "https-em.example.test" / "login.json").write_text(
            _encrypt('{"password":"p"}'), encoding="utf-8")
        (root / "User Files" / "https-em.example.test" / "99999").mkdir()
        (root / "User Files" / "https-em.example.test" / "99999" / "system.json").write_text(
            _encrypt('{"name":"other user"}'), encoding="utf-8")
        (current / "system.json").write_text(_encrypt('{"fontSize":"2","secret_note":"x"}'), encoding="utf-8")

        out = Path(td) / "out.json"
        em_grep.cmd_local(argparse.Namespace(root=str(root), base=None, out=str(out)))
        data = json.loads(out.read_text(encoding="utf-8"))
        assert list(data.keys()) == ["system.json"]
        assert data["system.json"]["fontSize"] == "2"
        assert "secret_note" not in data["system.json"]


def test_fmt_msg_marks_media_and_keeps_text():
    msg = {"fromUserId": "u1", "sendTime": 1700000000000, "opBody": {"content": "hi", "msgType": 1}}
    assert em_grep.fmt_msg(msg).endswith("u1: hi")
    msg2 = {"fromUserId": "u2", "sendTime": 1700000000000, "opBody": {"content": "f.bin", "msgType": 6}}
    assert "[文件]" in em_grep.fmt_msg(msg2)


def test_bind_response_requires_exact_jid_and_iq():
    jid = "u|d"
    good = ('<iq type="result" id="bind_1"><bind xmlns="urn:ietf:params:xml:ns:xmpp-bind">'
            "<jid>u|d@weaver/pc</jid></bind></iq>")
    assert em_grep.check_bind_response(good, jid, "weaver", "pc")
    bads = [
        good.replace("<iq", "<notiq").replace("</iq>", "</notiq>"),
        good.replace("weaver", "evil"),
        good.replace("/pc", "/other"),
        good.replace('id="bind_1"', 'id="bind_2"'),
        good.replace('type="result"', 'type="get"'),
        good.replace("urn:ietf:params:xml:ns:xmpp-bind", "urn:evil"),
        '<iq type="result" id="bind_1"><bind><jid>u|d@weaver/pc</jid></bind></iq>',
        '<message type="result" id="bind_1"><jid>u|d@weaver/pc</jid></message>',
    ]
    for bad in bads:
        try:
            em_grep.check_bind_response(bad, jid, "weaver", "pc")
        except em_grep.ProtocolError:
            pass
        else:
            raise AssertionError("bad bind response accepted: " + bad)


def test_validate_im_target_requires_encryption_and_private_host():
    base = {"pc_encrypt": "1", "pc_port": "5222", "msg_token": "t", "msg_udid": "u", "msg_user_id": "1"}
    cfg = dict(base, pc_api_ip="10.0.0.5")
    assert em_grep.validate_im_target(cfg, "em.example.test") == "wss://10.0.0.5:5222/ws/"
    cfg = dict(base, pc_api_ip="em.example.test")
    assert em_grep.validate_im_target(cfg, "em.example.test").startswith("wss://em.example.test:")
    for bad in (dict(base, pc_api_ip="10.0.0.5", pc_encrypt="0"),
                dict(base, pc_api_ip="8.8.8.8"),
                dict(base, pc_api_ip="10.0.0.5", pc_port="0"),
                dict(base, pc_api_ip="bad host")):
        try:
            em_grep.validate_im_target(bad, "em.example.test")
        except em_grep.ProtocolError:
            pass
        else:
            raise AssertionError("expected ProtocolError")


def test_write_out_refuses_overwrite_and_skill_dir():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "a.json"
        em_grep.write_out(str(p), {"x": 1})
        try:
            em_grep.write_out(str(p), {"x": 2})
        except SystemExit:
            pass
        else:
            raise AssertionError("overwrite must be refused without --force")
        try:
            em_grep.write_out(str(Path(em_grep.__file__).resolve().parent / "x.json"), {})
        except SystemExit:
            pass
        else:
            raise AssertionError("writing inside the skill directory must be refused")


def test_out_path_rejects_alternate_data_stream():
    with tempfile.TemporaryDirectory() as td:
        try:
            em_grep.validate_out_path(os.path.join(td, "file.txt:stream"), td)
        except SystemExit as exc:
            assert "alternate data stream" in str(exc)
        else:
            raise AssertionError("ADS path must be refused")


def test_msgget_rejects_credential_only_response():
    client = em_grep.EmHTTP("t", "https://em.example.test/emp")
    client._request = lambda *a, **k: {"errcode": 0, "access_token": "secret"}
    try:
        client.msg_get(["1"])
    except em_grep.ProtocolError:
        pass
    else:
        raise AssertionError("credential-only response must be refused")
    client._request = lambda *a, **k: {"errcode": 0, "msgList": [{"msgId": "1"}]}
    assert client.msg_get(["1"]) == [{"msgId": "1"}]


def test_sanitize_message_drops_credentials():
    m = {"msgId": "1", "content": "hi", "access_token": "secret",
         "opBody": {"content": "hi", "msgType": 1, "access_token": "secret"}}
    out = em_grep.sanitize_message(m)
    assert out["msgId"] == "1" and out["content"] == "hi"
    assert "access_token" not in out
    assert "access_token" not in out["opBody"]
    assert em_grep.sanitize_total(-1) is None
    assert em_grep.sanitize_total(3) == 3


def test_sanitize_message_type_and_extra_rules():
    out = em_grep.sanitize_message({"msgId": "1", "content": {"x": 1},
                                    "extra": {"access_token": "x", "senderid": "u"}})
    assert out["msgId"] == "1"
    assert "content" not in out
    assert out["extra"] == {"senderid": "u"}
    logo = em_grep.sanitize_conversation({"targetid": "u1", "targetname": {"x": 1}})
    assert logo == {"targetid": "u1"}


def test_msgget_credential_mapping_and_empty_list():
    client = em_grep.EmHTTP("t", "https://em.example.test/emp")
    client._request = lambda *a, **k: {"errcode": 0, "data": {"access_token": "x", "password": "y"}}
    try:
        client.msg_get(["1"])
    except em_grep.ProtocolError:
        pass
    else:
        raise AssertionError("credential-only data mapping must be refused")
    client._request = lambda *a, **k: {"errcode": 0, "msgList": []}
    assert client.msg_get(["1"]) == []
    client._request = lambda *a, **k: {"errcode": 0, "msgList": [{"msgId": "2", "content": "x"}]}
    try:
        client.msg_get(["1"])
    except em_grep.ProtocolError:
        pass
    else:
        raise AssertionError("unrequested message id must be refused")
    client._request = lambda *a, **k: {"errcode": 0, "data": {"1": {"msgId": "2", "content": "x"}}}
    try:
        client.msg_get(["1"])
    except em_grep.ProtocolError:
        pass
    else:
        raise AssertionError("mapping key/id mismatch must be refused")


def test_msgget_rejects_conflicting_id_aliases():
    client = em_grep.EmHTTP("t", "https://em.example.test/emp")
    cases = [
        {"errcode": 0, "msgList": [{"msgId": "1", "msgid": "2", "content": "x"}]},
        {"errcode": 0, "data": {"1": {"msgId": "1", "id": "2", "content": "x"}}},
        {"errcode": 0, "data": {"msgId": "1", "id": "2", "content": "x"}},
    ]
    for payload in cases:
        client._request = lambda *a, **k: payload
        try:
            client.msg_get(["1"])
        except em_grep.ProtocolError:
            pass
        else:
            raise AssertionError("conflicting id aliases must be refused: " + str(payload))
    client._request = lambda *a, **k: {"errcode": 0, "data": {"id": "1", "content": "x"}}
    out = client.msg_get(["1"])
    assert out["msgId"] == "1" and "id" not in out


def test_nested_body_id_is_not_exported():
    out = em_grep.sanitize_message({"msgId": "1", "opBody": {"id": "2", "msgId": "3", "content": "x"}})
    assert out["msgId"] == "1"
    assert out["opBody"] == {"content": "x"}
    client = em_grep.EmHTTP("t", "https://em.example.test/emp")
    client._request = lambda *a, **k: {"errcode": 0, "msgList": [
        {"msgId": "1", "opBody": {"id": "2", "content": "x"}}]}
    out = client.msg_get(["1"])
    assert out[0]["msgId"] == "1" and "msgId" not in out[0]["opBody"]


def test_extra_does_not_carry_message_ids():
    out = em_grep.sanitize_message({"msgId": "1", "extra": {"msgId": "2", "senderid": "u"}})
    assert out["extra"] == {"senderid": "u"}
    out = em_grep.sanitize_message({"msgId": "1", "opBody": {
        "content": "x", "extra": '{"msgid":"2","senderid":"u"}'}})
    assert out["opBody"]["extra"] == {"senderid": "u"}
    client = em_grep.EmHTTP("t", "https://em.example.test/emp")
    client._request = lambda *a, **k: {"errcode": 0, "msgList": [
        {"msgId": "1", "extra": {"msgId": "2", "senderid": "u"}}]}
    out = client.msg_get(["1"])
    assert out[0]["extra"] == {"senderid": "u"}


def test_fmt_msg_uses_sanitized_extra_dict():
    m = {"sendTime": 1700000000000, "opBody": {"content": "hi", "extra": {"senderid": "u9"}}}
    assert "u9:" in em_grep.fmt_msg(m)


def test_out_path_rejects_unc_before_filesystem():
    try:
        em_grep.validate_out_path(r"\\server\share\x.json")
    except SystemExit as exc:
        assert "UNC" in str(exc)
    else:
        raise AssertionError("UNC must be refused")


def test_time_and_dedupe_helpers():
    m = {"opBody": {"sendTime": 1700000000000}}
    assert em_grep.msg_time(m) == 1700000000000
    assert em_grep.msg_key({"msgId": "1"}) == "1"
    assert em_grep.msg_key({"content": "no id"}) is None
    assert em_grep.parse_day("2026-11-01") < em_grep.parse_day("2026-11-01", end=True)


def _encrypt(plain: str, iv: bytes = b"0123456789abcdef") -> str:
    import hashlib

    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = hashlib.sha256(b"weaveremobilepc").digest()
    enc = Cipher(algorithms.AES(key), modes.CTR(iv)).encryptor()
    ct = enc.update(plain.encode("utf-8")) + enc.finalize()
    return iv.decode("ascii") + ct.hex()