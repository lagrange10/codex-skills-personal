"""Authenticated WeChat 3.x snapshots. No network or source-file writes."""
from __future__ import annotations

import hashlib
from contextlib import closing
import hmac
import os
from pathlib import Path
import sqlite3
import struct
import time

PAGE_SIZE = 4096
HEADER = b"SQLite format 3\0"


class ReaderError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def derive_keys(key, salt):
    aes = hashlib.pbkdf2_hmac("sha1", key, salt, 64000, 32)
    mac = hashlib.pbkdf2_hmac("sha1", aes, bytes(x ^ 58 for x in salt), 2, 32)
    return aes, mac


def verify_key(key, db):
    with Path(db).open("rb") as stream:
        first = stream.read(PAGE_SIZE)
    if len(first) != PAGE_SIZE or len(key) != 32:
        return False
    _, mac = derive_keys(key, first[:16])
    actual = hmac.new(mac, first[16:4064] + b"\x01\0\0\0", hashlib.sha1).digest()
    return hmac.compare_digest(actual, first[4064:4084])


def decrypt_page(page, number, aes_key, mac_key):
    from Crypto.Cipher import AES
    if len(page) != PAGE_SIZE or number < 1:
        raise ReaderError("PAGE_AUTH_FAILED", "Invalid encrypted page geometry")
    if not any(page):
        if number == 1:
            raise ReaderError("PAGE_AUTH_FAILED", "Database first page is empty")
        return page
    body = page[16:] if number == 1 else page
    actual = hmac.new(mac_key, body[:-32] + number.to_bytes(4, "little"), hashlib.sha1).digest()
    if not hmac.compare_digest(actual, body[-32:-12]):
        raise ReaderError("PAGE_AUTH_FAILED", "Encrypted page authentication failed", {"page": number})
    plain = AES.new(aes_key, AES.MODE_CBC, body[-48:-32]).decrypt(body[:-48]) + body[-48:]
    return HEADER + plain if number == 1 else plain


def wal_checksum(data, state, endian):
    if len(data) % 8:
        raise ReaderError("WAL_CHECKSUM_FAILED", "Invalid WAL checksum input")
    a, b = state
    words = struct.unpack(endian + str(len(data) // 4) + "I", data)
    for i in range(0, len(words), 2):
        a = (a + words[i] + b) & 0xFFFFFFFF
        b = (b + words[i + 1] + a) & 0xFFFFFFFF
    return a, b


def committed_wal_frames(data):
    if not data:
        return [], None, {"committed_frames": 0, "uncommitted_frames": 0, "stale_frames": False, "trailing_bytes": 0}
    if len(data) < 32:
        raise ReaderError("WAL_CHECKSUM_FAILED", "Truncated WAL header")
    magic, version, page_size = struct.unpack(">III", data[:12])
    if magic not in (0x377F0682, 0x377F0683) or page_size != PAGE_SIZE or version != 3007000:
        raise ReaderError("WAL_CHECKSUM_FAILED", "Unsupported WAL header")
    endian = "<" if magic == 0x377F0682 else ">"
    state = wal_checksum(data[:24], (0, 0), endian)
    if state != struct.unpack(">II", data[24:32]):
        raise ReaderError("WAL_CHECKSUM_FAILED", "WAL header checksum mismatch")
    frames, committed, size, stale = [], 0, None, False
    frame_size = PAGE_SIZE + 24
    for offset in range(32, len(data) - frame_size + 1, frame_size):
        header = data[offset:offset + 24]
        page = data[offset + 24:offset + frame_size]
        # A reused WAL may contain frames from the previous salt after its live end.
        if header[8:16] != data[16:24]:
            stale = True
            break
        current = wal_checksum(header[:8] + page, state, endian)
        if current != struct.unpack(">II", header[16:24]):
            raise ReaderError("WAL_CHECKSUM_FAILED", "WAL frame checksum mismatch", {"frame": len(frames) + 1})
        state = current
        page_number, db_size = struct.unpack(">II", header[:8])
        if not 0 < page_number <= 0x7FFFFFFF or db_size > 0x7FFFFFFF:
            raise ReaderError("WAL_CHECKSUM_FAILED", "Invalid WAL page number")
        frames.append((page_number, page))
        if db_size:
            committed, size = len(frames), db_size
    return frames[:committed], size, {
        "committed_frames": committed,
        "uncommitted_frames": len(frames) - committed,
        "stale_frames": stale,
        "trailing_bytes": (len(data) - 32) % frame_size,
    }


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_size, stat.st_mtime_ns, stat.st_ino
    except FileNotFoundError:
        return None


def capture_pair(source, attempts=4):
    source = Path(source)
    wal = Path(str(source) + "-wal")
    for attempt in range(attempts):
        before = (_stamp(source), _stamp(wal))
        try:
            base = source.read_bytes()
            log = wal.read_bytes() if before[1] is not None else b""
        except FileNotFoundError:
            continue
        after = (_stamp(source), _stamp(wal))
        if before == after and before[0] is not None:
            return base, log
        time.sleep(0.05 * (attempt + 1))
    raise ReaderError("SOURCE_BUSY", "Database changed during all snapshot attempts", {"file": source.name})


def snapshot(source, destination, key):
    source, destination = Path(source), Path(destination)
    base, log = capture_pair(source)
    if len(base) < PAGE_SIZE or len(base) % PAGE_SIZE:
        raise ReaderError("PAGE_AUTH_FAILED", "Invalid encrypted database length", {"file": source.name})
    if base[:16] == HEADER:
        raise ReaderError("UNSUPPORTED_DATABASE", "Expected an encrypted WeChat 3.x database")
    aes_key, mac_key = derive_keys(key, base[:16])
    frames, committed_size, wal_info = committed_wal_frames(log)
    authenticated, empty = 0, 0
    try:
        with destination.open("xb") as out:
            for offset in range(0, len(base), PAGE_SIZE):
                page = base[offset:offset + PAGE_SIZE]
                plain = decrypt_page(page, offset // PAGE_SIZE + 1, aes_key, mac_key)
                authenticated += bool(any(page))
                empty += not any(page)
                out.write(plain)
            for number, page in frames:
                # An empty committed WAL page is not a valid encrypted page.
                if not any(page):
                    raise ReaderError("PAGE_AUTH_FAILED", "Empty committed WAL page")
                out.seek((number - 1) * PAGE_SIZE)
                out.write(decrypt_page(page, number, aes_key, mac_key))
            if committed_size is not None:
                out.truncate(committed_size * PAGE_SIZE)
        with closing(open_readonly(destination)) as con:
            checks = con.execute("PRAGMA quick_check").fetchall()
            if checks != [("ok",)]:
                raise ReaderError("DATABASE_CHECK_FAILED", "Snapshot SQLite integrity check failed", {"file": source.name})
        return {"file": source.name, "source_bytes": len(base), "authenticated_base_pages": authenticated,
                "preallocated_zero_pages": empty, "wal_present": bool(log),
                "wal_checksum_verified": True if log else None,
                "quick_check": "ok", **wal_info}
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def open_readonly(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def dpapi(data, protect):
    if os.name != "nt":
        raise ReaderError("UNSUPPORTED_PLATFORM", "Windows DPAPI is required")
    import ctypes
    import ctypes.wintypes as wt
    class Blob(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]
    raw = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src, dst = Blob(len(data), raw), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    method = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    second_type = wt.LPCWSTR if protect else ctypes.c_void_p
    method.argtypes = [ctypes.POINTER(Blob), second_type, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, wt.DWORD, ctypes.POINTER(Blob)]
    method.restype = wt.BOOL
    label = "wechat-talk database key" if protect else None
    if not method(ctypes.byref(src), label, None, None, None, 1, ctypes.byref(dst)):
        raise ReaderError("KEY_CACHE_FAILED", "Windows user-bound key protection failed")
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree(dst.data)
