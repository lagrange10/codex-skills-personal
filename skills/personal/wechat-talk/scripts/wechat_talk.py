"""On-demand, read-only WeChat chat export. Run --help for CLI usage."""
from __future__ import annotations

import argparse
from contextlib import closing
import ctypes
import ctypes.wintypes as wt
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

from wx_crypto import ReaderError, dpapi, snapshot, verify_key, open_readonly

SUPPORTED_OFFSETS = {"3.9.12.51": 94556448}
MAX_MESSAGE_BYTES = 8 * 1024 * 1024


def fail(code, message, details=None):
    raise ReaderError(code, message, details)


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def progress(message):
    print(message, file=sys.stderr, flush=True)


def dependencies():
    return {name: importlib.util.find_spec(name) is not None for name in ("psutil", "Crypto")}


def known_folder(number):
    buf = ctypes.create_unicode_buffer(32768)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    if shell.SHGetFolderPathW(None, number, None, 0, buf) != 0:
        fail("DATA_NOT_FOUND", "Windows could not resolve the user data directory")
    return Path(buf.value)


def file_version(path):
    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wt.DWORD
    unused = wt.DWORD()
    size = version.GetFileVersionInfoSizeW(str(path), ctypes.byref(unused))
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    version.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT)]
    if not version.GetFileVersionInfoW(str(path), 0, size, buf):
        return None
    pointer, length = ctypes.c_void_p(), wt.UINT()
    if not version.VerQueryValueW(buf, "\\", ctypes.byref(pointer), ctypes.byref(length)) or length.value < 52:
        return None
    values = struct.unpack("<13I", ctypes.string_at(pointer, 52))
    if values[0] != 0xFEEF04BD:
        return None
    high, low = values[2], values[3]
    return f"{high >> 16}.{high & 65535}.{low >> 16}.{low & 65535}"


def processes():
    import psutil
    result = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            if (proc.info["name"] or "").lower() in ("wechat.exe", "weixin.exe"):
                result.append({"pid": proc.pid, "name": proc.info["name"], "exe": proc.info["exe"],
                               "version": file_version(proc.info["exe"]) if proc.info["exe"] else None})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return result


def data_roots(explicit=None):
    if explicit:
        roots = [Path(explicit).expanduser().resolve()]
    else:
        import winreg
        roots = [known_folder(5) / "WeChat Files"]
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Tencent\WeChat") as key:
                location = winreg.QueryValueEx(key, "FileSavePath")[0]
                if location and location != "MyDocument:":
                    folder = Path(os.path.expandvars(location))
                    roots.append(folder if folder.name == "WeChat Files" else folder / "WeChat Files")
        except OSError:
            pass
        # This small file is WeChat's data-location setting, not a chat database.
        config = Path(os.environ.get("APPDATA", "")) / "Tencent/WeChat/All Users/config/3ebffe94.ini"
        if config.is_file() and config.stat().st_size < 4096:
            raw = config.read_bytes()
            for encoding in ("utf-8-sig", "utf-16", "gb18030"):
                try:
                    location = raw.decode(encoding).strip("\0\r\n ")
                    if location and location != "MyDocument:" and ":" in location:
                        folder = Path(os.path.expandvars(location))
                        roots.append(folder if folder.name == "WeChat Files" else folder / "WeChat Files")
                    break
                except UnicodeError:
                    continue
    return sorted({p.resolve() for p in roots if p.is_dir()}, key=str)


def account_dirs(args):
    if getattr(args, "account_dir", None):
        choices = [Path(args.account_dir).expanduser().resolve()]
    else:
        choices = [p for root in data_roots(getattr(args, "data_root", None)) for p in root.iterdir() if p.is_dir()]
    return [p for p in choices if (p / "Msg/MicroMsg.db").is_file()]


class ProcessReader:
    def __init__(self, pid):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        k = self.kernel
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.POINTER(ctypes.c_size_t)]
        k.ReadProcessMemory.restype = wt.BOOL
        k.K32EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p), wt.DWORD,
                                            ctypes.POINTER(wt.DWORD), wt.DWORD]
        k.K32EnumProcessModulesEx.restype = wt.BOOL
        k.K32GetModuleFileNameExW.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.LPWSTR, wt.DWORD]
        self.handle = k.OpenProcess(0x0400 | 0x0010, False, pid)
        if not self.handle:
            fail("ACCESS_DENIED", "Cannot open the selected WeChat process for read-only access")

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def read(self, address, length):
        buf, got = ctypes.create_string_buffer(length), ctypes.c_size_t()
        if not self.kernel.ReadProcessMemory(self.handle, address, buf, length, ctypes.byref(got)) or got.value != length:
            fail("KEY_UNAVAILABLE", "Cannot read the supported database-key location; login or version may have changed")
        return buf.raw

    def module(self):
        modules, needed = (ctypes.c_void_p * 2048)(), wt.DWORD()
        if not self.kernel.K32EnumProcessModulesEx(self.handle, modules, ctypes.sizeof(modules), ctypes.byref(needed), 3):
            fail("ACCESS_DENIED", "Cannot inspect the selected WeChat modules")
        if needed.value > ctypes.sizeof(modules):
            fail("UNSUPPORTED_VERSION", "Unexpected module enumeration size")
        for base in list(modules)[:needed.value // ctypes.sizeof(ctypes.c_void_p)]:
            path = ctypes.create_unicode_buffer(32768)
            self.kernel.K32GetModuleFileNameExW(self.handle, base, path, len(path))
            if Path(path.value).name.lower() == "wechatwin.dll":
                return base, Path(path.value)
        fail("NOT_LOGGED_IN", "The legacy WeChat data module is unavailable")


def acquire_key(proc):
    with closing(ProcessReader(proc["pid"])) as reader:
        base, module = reader.module()
        version = file_version(module)
        if version not in SUPPORTED_OFFSETS:
            fail("UNSUPPORTED_VERSION", "This WeChat module version needs a separate verified adapter", {"version": version})
        with module.open("rb") as stream:
            stream.seek(60)
            pe = int.from_bytes(stream.read(4), "little")
            stream.seek(pe + 4)
            machine = int.from_bytes(stream.read(2), "little")
        if machine not in (0x8664, 0x14C):
            fail("UNSUPPORTED_VERSION", "Unsupported executable architecture")
        pointer_size = 8 if machine == 0x8664 else 4
        address = int.from_bytes(reader.read(base + SUPPORTED_OFFSETS[version], pointer_size), "little")
        if not address:
            fail("NOT_LOGGED_IN", "No database key is available; ensure the account is logged in")
        return reader.read(address, 32), version


def state_root(args):
    root = Path(getattr(args, "state_dir", None) or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "wechat-talk"))
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def choose_account(args, proc):
    choices = account_dirs(args)
    if not choices:
        fail("DATA_NOT_FOUND", "No legacy account database was found; provide --data-root or --account-dir")
    # Read the current process key before choosing the account: cached credentials
    # must never make a different currently logged-in account silently selectable.
    key, version = acquire_key(proc)
    matches = [p for p in choices if verify_key(key, p / "Msg/MicroMsg.db")]
    if len(matches) != 1:
        fail("ACCOUNT_NOT_UNIQUE" if matches else "KEY_VALIDATION_FAILED",
             "Current process key did not select exactly one account; specify --account-dir",
             {"verified_accounts": len(matches)})
    account = matches[0]
    token = hashlib.sha256(str(account).casefold().encode()).hexdigest()[:20]
    cache = state_root(args) / "accounts" / token
    cache.mkdir(parents=True, exist_ok=True)
    encrypted = dpapi(key, True)
    temp = cache / ("key-" + os.urandom(6).hex() + ".tmp")
    try:
        temp.write_bytes(encrypted)
        os.replace(temp, cache / "key.dpapi")
    finally:
        temp.unlink(missing_ok=True)
    return account, key, version


def protobuf_fields(data):
    pos = 0
    def varint():
        nonlocal pos
        value, shift = 0, 0
        while pos < len(data) and shift < 70:
            byte = data[pos]
            pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
            shift += 7
        raise ValueError("Invalid protobuf varint")
    while pos < len(data):
        tag = varint()
        number, wire = tag >> 3, tag & 7
        if not number:
            raise ValueError("Invalid protobuf field")
        if wire == 0:
            value = varint()
        elif wire in (1, 2, 5):
            size = varint() if wire == 2 else 8 if wire == 1 else 4
            if size > len(data) - pos:
                raise ValueError("Truncated protobuf field")
            value = data[pos:pos + size]
            pos += size
        else:
            raise ValueError("Unsupported protobuf wire type")
        yield number, wire, value


def sender_id(extra):
    try:
        for number, wire, value in protobuf_fields(extra or b""):
            if number == 3 and wire == 2:
                for n, w, v in protobuf_fields(value):
                    if n == 2 and w == 2:
                        return v.decode("utf-8")
    except (ValueError, UnicodeError):
        pass
    return None


def split_members(text):
    return (text or "").split("^G" if "^G" in (text or "") else "\x07")


def metadata(con):
    contacts = {}
    for uid, nick, remark, alias in con.execute("SELECT UserName,NickName,Remark,Alias FROM Contact"):
        contacts[uid] = {"id": uid, "nickname": nick or "", "remark": remark or "", "alias": alias or "",
                         "kind": "group" if uid.endswith("@chatroom") else "person"}
    rooms = {}
    for uid, users, display, room_data in con.execute("SELECT ChatRoomName,UserNameList,DisplayNameList,RoomData FROM ChatRoom"):
        ids, names = split_members(users), split_members(display)
        room = {i: {"id": i, "group_name": names[n] if n < len(names) else "",
                    **{k: contacts.get(i, {}).get(k, "") for k in ("nickname", "remark", "alias")}}
                for n, i in enumerate(ids) if i}
        # RoomData contains repeated member messages, with user id / display name.
        try:
            for _, wire, body in protobuf_fields(room_data or b""):
                if wire != 2:
                    continue
                strings = {n: v.decode("utf-8") for n, w, v in protobuf_fields(body) if w == 2 and n in (1, 2)}
                if strings.get(1) in room and strings.get(2):
                    room[strings[1]]["group_name"] = strings[2]
        except (ValueError, UnicodeError):
            pass
        rooms[uid] = room
        contacts.setdefault(uid, {"id": uid, "nickname": "", "remark": "", "alias": "", "kind": "group"})
    return contacts, rooms


def labels(item):
    return [str(item.get(key) or "") for key in ("id", "nickname", "remark", "alias", "group_name")]


def candidates(items, search, kind="any", exact=False):
    term = (search or "").casefold()
    return [v for v in items if (kind == "any" or v.get("kind") == kind)
            and (not term or any((term == x.casefold()) if exact else (term in x.casefold()) for x in labels(v)))]


def resolve_chat(contacts, search, kind):
    found = candidates(contacts.values(), search, kind, exact=True)
    if len(found) != 1:
        fail("AMBIGUOUS_CHAT" if found else "CHAT_NOT_FOUND", "Select one exact conversation name or id",
             {"candidates": found or candidates(contacts.values(), search, kind)[:30]})
    return found[0]


def resolve_sender(chat, rooms, contacts, args):
    explicit, name = getattr(args, "sender_id", None), getattr(args, "sender", None)
    if explicit:
        if explicit == "self":
            return "self"
        # Explicit ids also support historical members no longer in the room.
        return explicit
    if not name:
        return None
    scope = list(rooms.get(chat["id"], {}).values()) if chat["kind"] == "group" else [chat]
    found = candidates(scope, name, exact=True)
    if len(found) != 1:
        fail("AMBIGUOUS_SENDER" if found else "SENDER_NOT_FOUND", "Select one sender or provide --sender-id",
             {"candidates": found or candidates(scope, name)[:30]})
    return found[0]["id"]


def time_zone(name):
    if name == "Asia/Shanghai":
        return timezone(timedelta(hours=8), name)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except (ValueError, ImportError, KeyError):
        fail("INVALID_TIMEZONE", "IANA timezone data unavailable", {"timezone": name})


def time_bound(value, tz, now, is_end=False):
    if value == "now":
        return now.timestamp()
    if value == "today":
        moment = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return (moment + timedelta(days=1) if is_end else moment).timestamp()
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=tz)
        if is_end and date_only:
            moment += timedelta(days=1)
        return moment.timestamp()
    except ValueError:
        fail("INVALID_TIME_RANGE", "Use today/now or an ISO date/time")


def lz4_raw(data):
    if len(data) > MAX_MESSAGE_BYTES:
        raise ValueError("Compressed message is too large")
    output, pos = bytearray(), 0
    def length(value):
        nonlocal pos
        if value == 15:
            while True:
                if pos >= len(data):
                    raise ValueError("Truncated LZ4 length")
                byte = data[pos]
                pos += 1
                value += byte
                if value > MAX_MESSAGE_BYTES:
                    raise ValueError("LZ4 output limit")
                if byte != 255:
                    break
        return value
    while pos < len(data):
        token = data[pos]
        pos += 1
        count = length(token >> 4)
        if pos + count > len(data) or len(output) + count > MAX_MESSAGE_BYTES:
            raise ValueError("Invalid LZ4 literals")
        output.extend(data[pos:pos + count])
        pos += count
        if pos == len(data):
            break
        if pos + 2 > len(data):
            raise ValueError("Truncated LZ4 offset")
        distance = int.from_bytes(data[pos:pos + 2], "little")
        pos += 2
        count = length(token & 15) + 4
        if distance < 1 or distance > len(output) or len(output) + count > MAX_MESSAGE_BYTES:
            raise ValueError("Invalid LZ4 match")
        for _ in range(count):
            output.append(output[-distance])
    return bytes(output)


def safe_quote(text, depth=0):
    if not text or not text.lstrip().startswith("<"):
        return text or ""
    if depth > 2 or len(text) > MAX_MESSAGE_BYTES:
        return "[引用媒体或复杂消息，未提取内容]"
    try:
        root = ET.fromstring(text)
        app = root if root.tag == "appmsg" else root.find("appmsg")
        if app is not None:
            return safe_quote(app.findtext("title") or "", depth + 1)
    except ET.ParseError:
        return "[引用消息解析失败]"
    return "[引用媒体消息，未提取内容]"


MEDIA = {3: "图片", 34: "语音（未转写）", 43: "视频", 47: "表情", 48: "位置", 50: "通话"}


def parse_content(typ, subtype, text, compressed):
    if typ == 1:
        return {"text": text or "", "parse_status": "text", "message_type": "文本"}
    if typ == 49:
        try:
            if compressed:
                raw = lz4_raw(compressed).replace(b"\0", b"")
            else:
                raw = (text or "").encode("utf-8")
            if len(raw) > MAX_MESSAGE_BYTES:
                raise ValueError("XML too large")
            root = ET.fromstring(raw)
            app = root if root.tag == "appmsg" else root.find("appmsg")
            if app is None:
                raise ValueError("Missing appmsg")
            result = {"text": app.findtext("title") or "", "parse_status": "parsed_appmsg",
                      "message_type": "引用" if subtype == 57 else "分享/文件"}
            link = app.findtext("url")
            if link:
                result["url"] = link
            quote = app.find("refermsg")
            if quote is not None:
                result["quoted"] = {"sender": quote.findtext("displayname") or "",
                                    "text": safe_quote(quote.findtext("content")),
                                    "create_time": quote.findtext("createtime") or ""}
            return result
        except (ValueError, IndexError, UnicodeError, ET.ParseError):
            return {"text": "[分享/引用消息未解析]", "parse_status": "unparsed_appmsg", "message_type": "分享/引用"}
    return {"text": "[" + MEDIA.get(typ, "非文本消息") + "，内容未分析]",
            "parse_status": "media_not_analyzed", "message_type": MEDIA.get(typ, "非文本消息")}


def display_name(uid, chat, contacts, rooms):
    if uid == "self":
        return "我"
    item = rooms.get(chat["id"], {}).get(uid) or contacts.get(uid) or {}
    return item.get("remark") or item.get("nickname") or item.get("group_name") or uid or "未知作者"


def message_databases(account):
    folder = account / "Msg/Multi"
    return sorted((p for p in folder.glob("MSG*.db") if re.fullmatch(r"MSG\d+\.db", p.name)),
                  key=lambda p: int(re.search(r"\d+", p.name).group()))


def collect_messages(account, key, work, chat, sender, contacts, rooms, args):
    tz = time_zone(args.timezone)
    now = datetime.now(tz)
    start = time_bound(args.start, tz, now)
    end = time_bound(args.end, tz, now, is_end=True)
    if start >= end:
        fail("INVALID_TIME_RANGE", "Start must be earlier than end")
    sources = message_databases(account)
    if not sources:
        fail("DATA_NOT_FOUND", "No MSG message shards found")
    records, seen, validations, coverage = [], set(), [], []
    unknown, parse_failures, duplicates = 0, 0, 0
    for index, source in enumerate(sources):
        progress(f"Verifying message shard {index + 1}/{len(sources)}: {source.name}")
        destination = work / source.name
        validations.append(snapshot(source, destination, key))
        with closing(open_readonly(destination)) as con:
            count, first, last = con.execute("SELECT COUNT(*),MIN(CreateTime),MAX(CreateTime) FROM MSG WHERE StrTalker=? AND CreateTime>=? AND CreateTime<?", (chat["id"], start, end)).fetchone()
            coverage.append({"shard": source.name, "conversation_messages_in_range": count,
                             "first": datetime.fromtimestamp(first, tz).isoformat() if first else None,
                             "last": datetime.fromtimestamp(last, tz).isoformat() if last else None})
            query = "SELECT localId,MsgSvrID,CreateTime,Type,SubType,IsSender,StrContent,BytesExtra,CompressContent FROM MSG WHERE StrTalker=? AND CreateTime>=? AND CreateTime<? ORDER BY CreateTime,localId"
            for local_id, server_id, created, typ, subtype, is_self, text, extra, compressed in con.execute(query, (chat["id"], start, end)):
                identity = ("server", str(server_id)) if server_id else (source.name, local_id)
                if identity in seen:
                    duplicates += 1
                    continue
                seen.add(identity)
                author = "self" if is_self else sender_id(extra) if chat["kind"] == "group" else chat["id"]
                if author is None and typ not in (10000, 10002):
                    unknown += 1
                if sender is not None and author != sender:
                    continue
                content = parse_content(typ, subtype, text, compressed)
                if content["parse_status"] == "unparsed_appmsg":
                    parse_failures += 1
                if args.keyword and args.keyword.casefold() not in (content["text"] + json.dumps(content.get("quoted", {}), ensure_ascii=False)).casefold():
                    continue
                records.append({"id": str(server_id or ""), "local_id": local_id, "source_shard": source.name,
                                "timestamp": created, "time": datetime.fromtimestamp(created, tz).isoformat(),
                                "sender_id": author, "sender": display_name(author, chat, contacts, rooms),
                                "is_self": bool(is_self), "type": typ, "subtype": subtype, **content})
        destination.unlink()
    records.sort(key=lambda r: (r["timestamp"], r["local_id"], r["source_shard"]))
    matched = len(records)
    truncated = bool(args.limit and matched > args.limit)
    if truncated:
        records = records[-args.limit:]
    warnings = []
    if unknown:
        warnings.append(f"{unknown} non-system group messages have unknown authors; sender-filtered results may omit them")
    if parse_failures:
        warnings.append(f"{parse_failures} matching app messages could not be parsed")
    if truncated:
        warnings.append(f"Only the last {args.limit} of {matched} matching records were exported")
    if any(v["uncommitted_frames"] or v["trailing_bytes"] for v in validations):
        warnings.append("Uncommitted/incomplete WAL tails were excluded from snapshots")
    times = [s["last"] for s in coverage if s["last"]]
    return {"schema_version": 1, "generated_at": now.isoformat(), "backend": "windows-wechat-3.9-readonly",
            "chat": chat, "sender_filter": sender, "timezone": args.timezone,
            "range": {"start_inclusive": datetime.fromtimestamp(start, tz).isoformat(),
                      "end_exclusive": datetime.fromtimestamp(end, tz).isoformat()},
            "matched_count": matched, "message_count": len(records), "truncated": truncated,
            "media_content_analyzed": False, "unknown_author_count": unknown, "app_parse_failure_count": parse_failures,
            "duplicate_records_removed": duplicates,
            "coverage": {"shards": coverage, "latest_conversation_message_in_requested_range": max(times) if times else None,
                         "first_exported_message": records[0]["time"] if records else None,
                         "last_exported_message": records[-1]["time"] if records else None},
            "validation": {"source_read_only": True, "all_snapshots_checked": True, "shards": validations},
            "warnings": warnings, "records": records}


def write_export(report, prefix):
    prefix = Path(prefix).expanduser().resolve()
    json_path, text_path = Path(str(prefix) + ".json"), Path(str(prefix) + ".txt")
    if json_path.exists() or text_path.exists():
        fail("OUTPUT_EXISTS", "Choose a new output prefix; existing exports are never overwritten")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    lines = ["微信聊天记录只读导出", "会话：" + display_name(report["chat"]["id"], report["chat"], {report["chat"]["id"]: report["chat"]}, {}),
             "时区：" + report["timezone"], "范围：" + json.dumps(report["range"], ensure_ascii=False),
             f"记录数：{report['message_count']}；匹配总数：{report['matched_count']}；截断：{report['truncated']}",
             "媒体内容未分析。", ""]
    for item in report["records"]:
        lines.extend([f"{item['time']}  {item['sender']}  [{item['message_type']}]", item["text"]])
        if item.get("quoted"):
            lines.append("引用 " + item["quoted"]["sender"] + "：" + item["quoted"]["text"])
        if item.get("url"):
            lines.append("链接：" + item["url"])
        lines.append("")
    created_json = False
    try:
        with json_path.open("x", encoding="utf-8") as stream:
            created_json = True
            json.dump(report, stream, ensure_ascii=False, indent=2)
        with text_path.open("x", encoding="utf-8") as stream:
            stream.write("\n".join(lines))
    except Exception:
        if created_json:
            json_path.unlink(missing_ok=True)
        raise
    # Reopen both outputs; verify target scope and that the exact record count survived.
    checked = json.loads(json_path.read_text("utf-8"))
    if len(checked["records"]) != report["message_count"] or not text_path.read_text("utf-8").startswith("微信"):
        fail("EXPORT_CHECK_FAILED", "Export read-back failed")
    return {"json_path": str(json_path), "text_path": str(text_path)}


def build_parser():
    parser = argparse.ArgumentParser(description="Background read-only export of a locally logged-in WeChat account")
    common = argparse.ArgumentParser(add_help=False)
    for name in ("pid", "data-root", "account-dir", "state-dir"):
        common.add_argument("--" + name, type=int if name == "pid" else str, default=argparse.SUPPRESS)
    for action in common._actions:
        if action.option_strings:
            parser._add_action(action)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", parents=[common])
    search = sub.add_parser("conversations", parents=[common])
    search.add_argument("--search", default="")
    search.add_argument("--kind", choices=["any", "group", "person"], default="any")
    members = sub.add_parser("members", parents=[common])
    members.add_argument("--chat", required=True)
    members.add_argument("--search", default="")
    export = sub.add_parser("export", parents=[common])
    export.add_argument("--chat", required=True)
    export.add_argument("--kind", choices=["any", "group", "person"], default="any")
    senders = export.add_mutually_exclusive_group()
    senders.add_argument("--sender")
    senders.add_argument("--sender-id")
    export.add_argument("--start", default="today")
    export.add_argument("--end", default="now")
    export.add_argument("--timezone", default="Asia/Shanghai")
    export.add_argument("--keyword")
    export.add_argument("--limit", type=int, default=0)
    export.add_argument("--out-prefix", required=True)
    return parser


def run(args):
    if os.name != "nt":
        fail("UNSUPPORTED_PLATFORM", "The built-in live-account reader requires Windows")
    deps = dependencies()
    if not all(deps.values()):
        fail("DEPENDENCY_MISSING", "Use a Python interpreter with psutil and pycryptodome", deps)
    procs = processes()
    if args.command == "probe":
        return {"ok": True, "dependencies": deps,
                "processes": [{**p, "supported_exe_version": p["version"] in SUPPORTED_OFFSETS} for p in procs],
                "data_roots": [str(p) for p in data_roots(getattr(args, "data_root", None))],
                "account_directory_count": len(account_dirs(args)),
                "supported_module_versions": list(SUPPORTED_OFFSETS),
                "note": "Probe does not prove login or readable data; export validates module, key and snapshots"}
    selected = [p for p in procs if p["pid"] == args.pid] if getattr(args, "pid", None) else procs
    if not selected:
        fail("WECHAT_NOT_RUNNING", "Selected WeChat process is not running")
    if len(selected) != 1:
        fail("MULTIPLE_PROCESSES", "Select one logged-in process with --pid", {"processes": selected})
    if selected[0]["version"] not in SUPPORTED_OFFSETS:
        fail("UNSUPPORTED_VERSION", "This WeChat version needs a separate adapter", {"version": selected[0]["version"]})
    if args.command == "export":
        if args.limit < 0:
            fail("INVALID_ARGUMENT", "--limit must be non-negative")
        for suffix in (".json", ".txt"):
            if Path(str(Path(args.out_prefix).expanduser().resolve()) + suffix).exists():
                fail("OUTPUT_EXISTS", "Choose a new output prefix")
        # Reject invalid ranges before touching live message data.
        tz = time_zone(args.timezone)
        now = datetime.now(tz)
        if time_bound(args.start, tz, now) >= time_bound(args.end, tz, now, True):
            fail("INVALID_TIME_RANGE", "Start must be earlier than end")
    account, key, version = choose_account(args, selected[0])
    workspace = state_root(args) / "tmp"
    workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="snapshot-", dir=workspace) as temp:
        work = Path(temp).resolve()
        if work.parent != workspace.resolve():
            fail("UNSAFE_TEMP_PATH", "Unexpected temporary workspace")
        progress("Verifying conversation metadata snapshot")
        validation = snapshot(account / "Msg/MicroMsg.db", work / "MicroMsg.db", key)
        with closing(open_readonly(work / "MicroMsg.db")) as con:
            contacts, rooms = metadata(con)
        if args.command == "conversations":
            return {"ok": True, "version": version, "metadata_validation": validation,
                    "candidates": candidates(contacts.values(), args.search, args.kind)}
        chat = resolve_chat(contacts, args.chat, "group" if args.command == "members" else args.kind)
        if args.command == "members":
            return {"ok": True, "version": version, "chat": chat, "metadata_validation": validation,
                    "members": candidates(rooms.get(chat["id"], {}).values(), args.search)}
        sender = resolve_sender(chat, rooms, contacts, args)
        report = collect_messages(account, key, work, chat, sender, contacts, rooms, args)
        report["version"] = version
        report["validation"]["metadata"] = validation
        paths = write_export(report, args.out_prefix)
        return {"ok": True, **{k: v for k, v in report.items() if k != "records"}, **paths}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        emit(run(args))
        return 0
    except ReaderError as exc:
        emit({"ok": False, "error": {"code": exc.code, "message": exc.message, "details": exc.details}})
        return 2
    except PermissionError:
        emit({"ok": False, "error": {"code": "ACCESS_DENIED", "message": "Read or output permission was denied; do not disable security protection"}})
        return 3
    except OSError as exc:
        emit({"ok": False, "error": {"code": "IO_ERROR", "message": str(exc)}})
        return 4
    except sqlite3.Error:
        emit({"ok": False, "error": {"code": "DATABASE_SCHEMA_ERROR", "message": "The validated database schema could not be queried"}})
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
