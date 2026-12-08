"""Offline integrity/scope regression tests. Never accesses live WeChat."""
import argparse
from contextlib import closing
import hashlib
import hmac
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

from Crypto.Cipher import AES
import wx_crypto as crypto
import wechat_talk as reader


def varint(n):
    out = bytearray()
    while n > 127:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def field(number, value):
    return varint(number << 3 | 2) + varint(len(value)) + value


def extra(uid):
    return field(3, field(2, uid.encode()))


def encrypted_page(plain, number, salt, key):
    aes, mac = crypto.derive_keys(key, salt)
    iv = bytes(range(16))
    body = plain[16:-48] if number == 1 else plain[:-48]
    encrypted = AES.new(aes, AES.MODE_CBC, iv).encrypt(body)
    signature = hmac.new(mac, encrypted + iv + number.to_bytes(4, "little"), hashlib.sha1).digest()
    return (salt if number == 1 else b"") + encrypted + iv + signature + bytes(12)


class IntegrityTests(unittest.TestCase):
    def test_authenticated_pages_and_corruption(self):
        salt, key = b"s" * 16, b"k" * 32
        aes, mac = crypto.derive_keys(key, salt)
        for number in (1, 2, 257):
            payload = crypto.HEADER if number == 1 else b"p" * 16
            plain = payload + b"x" * (4096 - 16 - 48) + bytes(48)
            encoded = encrypted_page(plain, number, salt, key)
            decoded = crypto.decrypt_page(encoded, number, aes, mac)
            self.assertEqual(decoded[:-48], plain[:-48])
            corrupted = bytearray(encoded)
            corrupted[123] ^= 1
            with self.assertRaises(crypto.ReaderError) as caught:
                crypto.decrypt_page(bytes(corrupted), number, aes, mac)
            self.assertEqual(caught.exception.code, "PAGE_AUTH_FAILED")
        self.assertEqual(crypto.decrypt_page(bytes(4096), 2, aes, mac), bytes(4096))
        with self.assertRaises(crypto.ReaderError):
            crypto.decrypt_page(bytes(4096), 1, aes, mac)

    def test_wal_commits_tail_and_checksum(self):
        for endian, magic in (("<", 0x377F0682), (">", 0x377F0683)):
            header = struct.pack(">6I", magic, 3007000, 4096, 0, 22, 33)
            state = crypto.wal_checksum(header, (0, 0), endian)
            wal = header + struct.pack(">II", *state)
            for page_number, size in ((1, 0), (2, 2), (3, 0)):
                page = bytes([page_number]) * 4096
                head = struct.pack(">4I", page_number, size, 22, 33)
                state = crypto.wal_checksum(head[:8] + page, state, endian)
                wal += head + struct.pack(">II", *state) + page
            frames, size, info = crypto.committed_wal_frames(wal)
            self.assertEqual([x[0] for x in frames], [1, 2])
            self.assertEqual(size, 2)
            self.assertEqual(info["uncommitted_frames"], 1)
            broken = bytearray(wal)
            broken[100] ^= 1
            with self.assertRaises(crypto.ReaderError) as caught:
                crypto.committed_wal_frames(bytes(broken))
            self.assertEqual(caught.exception.code, "WAL_CHECKSUM_FAILED")

    def test_busy_capture_never_returns_unverified_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.db"
            path.write_bytes(bytes(4096))
            with patch.object(crypto, "_stamp", side_effect=range(100)), patch.object(crypto.time, "sleep"):
                with self.assertRaises(crypto.ReaderError) as caught:
                    crypto.capture_pair(path, attempts=2)
                self.assertEqual(caught.exception.code, "SOURCE_BUSY")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_roundtrip(self):
        key = os.urandom(32)
        encrypted = crypto.dpapi(key, True)
        self.assertNotIn(key, encrypted)
        self.assertEqual(crypto.dpapi(encrypted, False), key)


class ScopeTests(unittest.TestCase):
    def test_dates_and_timezone(self):
        tz = reader.time_zone("Asia/Shanghai")
        now = datetime(2026, 12, 8, 16, 0, tzinfo=tz)
        start = reader.time_bound("2026-12-08", tz, now)
        end = reader.time_bound("2026-12-08", tz, now, True)
        self.assertEqual(end - start, 86400)
        self.assertEqual(reader.time_bound("today", tz, now), start)
        self.assertEqual(reader.time_bound("2026-12-08T08:00:00Z", tz, now), now.timestamp())

    def test_ambiguous_names_and_exact_sender(self):
        contacts = {"a": {"id": "a", "nickname": "同名", "kind": "person"},
                    "b": {"id": "b", "nickname": "同名", "kind": "person"}}
        with self.assertRaises(crypto.ReaderError) as caught:
            reader.resolve_chat(contacts, "同名", "person")
        self.assertEqual(caught.exception.code, "AMBIGUOUS_CHAT")
        self.assertEqual(reader.resolve_chat(contacts, "a", "person")["id"], "a")
        self.assertEqual(reader.sender_id(extra("member-one")), "member-one")
        self.assertIsNone(reader.sender_id(b"\xff"))

    def test_reference_parsing_and_media_secret_exclusion(self):
        xml = b'<msg><appmsg><title>hello</title><refermsg><displayname>A</displayname><content>&lt;msg&gt;&lt;videomsg aeskey="secret"/&gt;&lt;/msg&gt;</content></refermsg></appmsg></msg>'
        literal_len = len(xml)
        lz = bytes([0xF0]) + bytes([literal_len - 15]) + xml
        parsed = reader.parse_content(49, 57, "", lz)
        self.assertEqual(parsed["text"], "hello")
        self.assertNotIn("secret", str(parsed))
        self.assertEqual(parsed["parse_status"], "parsed_appmsg")
        self.assertEqual(reader.parse_content(49, 57, "", b"\x00\x00\x00")["parse_status"], "unparsed_appmsg")
        with self.assertRaises(ValueError):
            reader.lz4_raw(b"\x00\x00\x00")

    def test_all_shards_filters_duplicate_ids_and_private_sides(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            multi, work = root / "account/Msg/Multi", root / "work"
            multi.mkdir(parents=True)
            work.mkdir()
            tz = reader.time_zone("Asia/Shanghai")
            start = int(datetime(2026, 12, 8, tzinfo=tz).timestamp())
            rows = [
                (1, 101, start, 1, 0, 0, "wanted", extra("author"), None, "room@chatroom"),
                (2, 102, start + 1, 1, 0, 0, "other-author", extra("other"), None, "room@chatroom"),
                (3, 103, start - 1, 1, 0, 0, "too-early", extra("author"), None, "room@chatroom"),
                (4, 104, start + 86400, 1, 0, 0, "next-day", extra("author"), None, "room@chatroom"),
                (5, 105, start + 2, 1, 0, 0, "other-room", extra("author"), None, "different@chatroom"),
                (6, 106, start + 3, 1, 0, 0, "incoming", None, None, "friend"),
                (7, 107, start + 4, 1, 0, 1, "outgoing", None, None, "friend"),
            ]
            for index, fixture_rows in enumerate((rows, [rows[0], (8, 108, start + 5, 1, 0, 0, "shard-two", extra("author"), None, "room@chatroom")])):
                with closing(sqlite3.connect(multi / f"MSG{index}.db")) as con:
                    con.execute("CREATE TABLE MSG(localId,MsgSvrID,CreateTime,Type,SubType,IsSender,StrContent,BytesExtra,CompressContent,StrTalker)")
                    con.executemany("INSERT INTO MSG VALUES(?,?,?,?,?,?,?,?,?,?)", fixture_rows)
                    con.commit()
            def snapshot(source, destination, key):
                shutil.copyfile(source, destination)
                return {"uncommitted_frames": 0, "trailing_bytes": 0, "quick_check": "ok"}
            args = argparse.Namespace(timezone="Asia/Shanghai", start="2026-12-08", end="2026-12-08", keyword=None, limit=0)
            chat = {"id": "room@chatroom", "kind": "group", "nickname": "room"}
            with patch.object(reader, "snapshot", snapshot):
                report = reader.collect_messages(root / "account", b"", work, chat, "author", {}, {}, args)
                self.assertEqual([r["text"] for r in report["records"]], ["wanted", "shard-two"])
                self.assertEqual(len(report["coverage"]["shards"]), 2)
                args.limit = 1
                report = reader.collect_messages(root / "account", b"", work, chat, "author", {}, {}, args)
                self.assertTrue(report["truncated"])
                self.assertEqual(report["matched_count"], 2)
                self.assertEqual(report["records"][0]["text"], "shard-two")
                args.limit = 0
                private = {"id": "friend", "kind": "person", "nickname": "friend"}
                report = reader.collect_messages(root / "account", b"", work, private, None, {}, {}, args)
                self.assertEqual([r["sender_id"] for r in report["records"]], ["friend", "self"])
                self.assertFalse(report["media_content_analyzed"])
            paths = reader.write_export(report, root / "result")
            self.assertTrue(Path(paths["json_path"]).is_file())
            with self.assertRaises(crypto.ReaderError) as caught:
                reader.write_export(report, root / "result")
            self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
