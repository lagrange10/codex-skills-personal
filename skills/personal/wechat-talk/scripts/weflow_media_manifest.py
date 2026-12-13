"""Summarize image messages and decrypted local files from WeFlow JSON exports.

Standard-library only helper for scoped WeChat 4.x image inspection.
Never reads WeFlow configs or keys; only inspects user-specified export JSONs
and their sibling media files.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any

IMAGE_TYPE_STRINGS = {"image", "img", "picture", "photo"}
MEDIA_PATH_KEYS = (
    "mediaPath",
    "media_path",
    "localPath",
    "local_path",
    "imagePath",
    "image_path",
    "filePath",
    "file_path",
    "src",
    "path",
)
NESTED_MEDIA_KEYS = ("media", "image", "attachment", "file")
TEXT_KEYS = ("parsedContent", "text", "content", "displayContent", "summary")
SENDER_KEYS = (
    "senderDisplayName",
    "senderName",
    "displayName",
    "senderNickname",
    "sender",
    "fromUser",
    "talker",
)
TIME_KEYS = ("createTime", "timestamp", "time", "formattedTime", "dateTime", "date")


def parse_tz(offset_hours: float) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def detect_image_format(path: Path) -> str | None:
    """Return image format string by magic bytes, or None if unreadable/invalid."""
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM"):
        return "bmp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "heif"
    return None


def extract_messages(payload: Any) -> tuple[list[dict[str, Any]], str]:
    """Extract message list and optional session label from a WeFlow export JSON."""
    session_label = ""
    if isinstance(payload, list):
        return [m for m in payload if isinstance(m, dict)], session_label
    if not isinstance(payload, dict):
        return [], session_label

    session = payload.get("session") or payload.get("chat") or payload.get("meta")
    if isinstance(session, dict):
        for key in ("displayName", "remark", "nickname", "name", "title", "talker", "id"):
            val = session.get(key)
            if isinstance(val, str) and val.strip():
                session_label = val.strip()
                break
    elif isinstance(session, str) and session.strip():
        session_label = session.strip()

    for key in ("messages", "records", "items", "list"):
        val = payload.get(key)
        if isinstance(val, list):
            return [m for m in val if isinstance(m, dict)], session_label

    data = payload.get("data")
    if isinstance(data, list):
        return [m for m in data if isinstance(m, dict)], session_label
    if isinstance(data, dict):
        for key in ("messages", "records", "items", "list"):
            val = data.get(key)
            if isinstance(val, list):
                return [m for m in val if isinstance(m, dict)], session_label
    return [], session_label


def is_image_message(msg: dict[str, Any]) -> bool:
    for key in ("localType", "type", "msgType", "messageType", "kind"):
        val = msg.get(key)
        if isinstance(val, int) and val == 3:
            return True
        if isinstance(val, str):
            norm = val.strip().lower()
            if norm in IMAGE_TYPE_STRINGS or norm == "3" or norm == "图片":
                return True
    if any(msg.get(k) for k in ("imageMd5", "imageDatName", "imagePath", "image_path")):
        return True
    return False


def extract_text(msg: dict[str, Any]) -> str:
    for key in TEXT_KEYS:
        val = msg.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def extract_sender(msg: dict[str, Any]) -> str:
    for key in SENDER_KEYS:
        val = msg.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    if msg.get("isSend") in (1, True) or msg.get("isSelf") is True:
        return "self"
    return "unknown"


def extract_time(msg: dict[str, Any], tz: timezone) -> tuple[int | None, str]:
    raw_ts: int | None = None
    formatted = ""
    for key in ("createTime", "timestamp", "time"):
        val = msg.get(key)
        if isinstance(val, (int, float)) and val > 0:
            raw_ts = int(val // 1000) if val > 10_000_000_000 else int(val)
            break
        if isinstance(val, str) and val.strip():
            if val.strip().isdigit():
                num = int(val.strip())
                raw_ts = num // 1000 if num > 10_000_000_000 else num
                break
            if not formatted:
                formatted = val.strip()
    if not formatted:
        for key in ("formattedTime", "dateTime", "date", "timeStr"):
            val = msg.get(key)
            if isinstance(val, str) and val.strip():
                formatted = val.strip()
                break
    if raw_ts is not None:
        dt = datetime.fromtimestamp(raw_ts, tz=tz)
        return raw_ts, dt.strftime("%Y-%m-%d %H:%M:%S")
    return None, formatted


def extract_media_path(msg: dict[str, Any], base_dir: Path) -> Path | None:
    candidates: list[str] = []
    for key in MEDIA_PATH_KEYS:
        val = msg.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
    for nested_key in NESTED_MEDIA_KEYS:
        nested = msg.get(nested_key)
        if isinstance(nested, dict):
            for key in MEDIA_PATH_KEYS:
                val = nested.get(key)
                if isinstance(val, str) and val.strip():
                    candidates.append(val.strip())
        elif isinstance(nested, str) and nested.strip():
            candidates.append(nested.strip())

    # Some exports place a relative media path inside content
    content = msg.get("content")
    if isinstance(content, str):
        stripped = content.strip()
        if stripped.startswith(("media/", "media\\", "./media/", ".\\media\\")):
            candidates.append(stripped)

    for raw in candidates:
        cleaned = raw.replace("\\", "/")
        p = Path(raw)
        if not p.is_absolute():
            p = (base_dir / cleaned).resolve()
        if p.exists():
            return p

    if candidates:
        raw = candidates[0]
        p = Path(raw)
        return p if p.is_absolute() else (base_dir / raw.replace("\\", "/")).resolve()
    return None


def short_context_entry(msg: dict[str, Any], tz: timezone, max_chars: int = 120) -> dict[str, str]:
    _, time_local = extract_time(msg, tz)
    text = extract_text(msg).replace("\r", " ").replace("\n", " ")
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return {
        "time": time_local,
        "sender": extract_sender(msg),
        "text": text,
    }


def analyze_export_file(
    json_path: Path,
    *,
    tz: timezone,
    context_window: int = 2,
) -> dict[str, Any]:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    messages, session_label = extract_messages(payload)
    base_dir = json_path.parent

    images: list[dict[str, Any]] = []
    counts = {
        "image_total": 0,
        "decrypted_readable": 0,
        "missing_or_undownloaded": 0,
        "unreadable_or_corrupt": 0,
    }

    for idx, msg in enumerate(messages):
        if not is_image_message(msg):
            continue
        counts["image_total"] += 1
        raw_ts, time_local = extract_time(msg, tz)
        media_path = extract_media_path(msg, base_dir)
        fmt: str | None = None
        size_bytes = 0

        if media_path is not None and media_path.is_file():
            size_bytes = media_path.stat().st_size
            fmt = detect_image_format(media_path)
            if fmt is not None:
                status = "decrypted_readable"
                counts["decrypted_readable"] += 1
            else:
                status = "unreadable_or_corrupt"
                counts["unreadable_or_corrupt"] += 1
        else:
            status = "missing_or_undownloaded"
            counts["missing_or_undownloaded"] += 1

        before: list[dict[str, str]] = []
        after: list[dict[str, str]] = []
        if context_window > 0:
            j = idx - 1
            while j >= 0 and len(before) < context_window:
                if not is_image_message(messages[j]) and extract_text(messages[j]):
                    before.append(short_context_entry(messages[j], tz))
                j -= 1
            before.reverse()

            j = idx + 1
            while j < len(messages) and len(after) < context_window:
                if not is_image_message(messages[j]) and extract_text(messages[j]):
                    after.append(short_context_entry(messages[j], tz))
                j += 1

        images.append(
            {
                "index": idx,
                "timestamp": raw_ts,
                "time_local": time_local,
                "sender": extract_sender(msg),
                "status": status,
                "format": fmt,
                "file_path": str(media_path) if media_path is not None else None,
                "size_bytes": size_bytes,
                "context_before": before,
                "context_after": after,
            }
        )

    return {
        "source_json": str(json_path.resolve()),
        "session_label": session_label or json_path.stem,
        "total_messages": len(messages),
        **counts,
        "images": images,
    }


def summarize_exports(
    paths: list[Path],
    *,
    tz_offset_hours: float = 8.0,
    context_window: int = 2,
) -> dict[str, Any]:
    tz = parse_tz(tz_offset_hours)
    file_reports = [
        analyze_export_file(path, tz=tz, context_window=context_window)
        for path in paths
    ]
    totals = {
        "total_messages": sum(r["total_messages"] for r in file_reports),
        "image_total": sum(r["image_total"] for r in file_reports),
        "decrypted_readable": sum(r["decrypted_readable"] for r in file_reports),
        "missing_or_undownloaded": sum(r["missing_or_undownloaded"] for r in file_reports),
        "unreadable_or_corrupt": sum(r["unreadable_or_corrupt"] for r in file_reports),
    }
    return {"totals": totals, "files": file_reports}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build an image manifest from WeFlow JSON exports (--format json --media image)."
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        type=Path,
        help="One or more WeFlow exported JSON files.",
    )
    parser.add_argument(
        "--tz-offset",
        type=float,
        default=8.0,
        help="Local timezone UTC offset in hours (default: 8.0 for Asia/Shanghai).",
    )
    parser.add_argument(
        "--context-window",
        type=int,
        default=2,
        help="Number of nearby text messages before/after each image (default: 2).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional path to write the JSON manifest instead of stdout.",
    )
    args = parser.parse_args(argv)

    missing_inputs = [str(p) for p in args.inputs if not p.is_file()]
    if missing_inputs:
        print(f"Input JSON not found: {', '.join(missing_inputs)}", file=sys.stderr)
        return 2

    report = summarize_exports(
        args.inputs,
        tz_offset_hours=args.tz_offset,
        context_window=max(0, args.context_window),
    )
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(serialized, encoding="utf-8")
    else:
        print(serialized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
