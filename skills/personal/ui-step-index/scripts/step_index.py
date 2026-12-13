#!/usr/bin/env python3
"""UI 操作步骤索引管理工具（纯 Python 标准库）。

支持手机（ADB）、桌面与浏览器多步操作步骤卡的初始化、检索、按分辨率换算展示、
入库更新、验证状态维护以及隐私扫描脱敏导出。
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_STORE_DIRNAME = ".ui-step-index"
STORE_ENV_VAR = "UI_STEP_INDEX_STORE"

CARD_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ALLOWED_RISKS = ("safe_nav", "input", "confirm_required")
ALLOWED_STATUSES = ("verified", "stale")
NO_BLIND_CLICK_TAG = "[NO_BLIND_CLICK]"

# 使用分段拼接构造高危密钥检测正则，避免工具源码自身命中仓库安全扫描规则
SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "cn_mobile",
        re.compile(r"(?<!\d)1[3-9]\d(?:[\s-]?\d{4}){2}(?!\d)"),
    ),
    (
        "cn_id_card",
        re.compile(
            r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
        ),
    ),
    (
        "github_token",
        re.compile(r"\bgh" + r"[pousr]_[A-Za-z0-9]{20,}\b"),
    ),
    (
        "openai_or_api_key",
        re.compile(r"\bsk" + r"-[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "tailscale_key",
        re.compile(r"\bts" + r"key-[A-Za-z0-9_-]{8,}\b", re.IGNORECASE),
    ),
    (
        "aws_access_key",
        re.compile(r"\bAK" + r"IA[0-9A-Z]{16}\b"),
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?" + r"PRIVATE KEY-----",
            re.IGNORECASE,
        ),
    ),
    (
        "bearer_or_secret_kv",
        re.compile(
            r"(?i)\b(?:bearer\s+[A-Za-z0-9._~+/-]{16,}|(?:api[_-]?key|access[_-]?token|secret[_-]?key|password|passwd)\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{12,}['\"]?)"
        ),
    ),
    (
        "bank_card",
        re.compile(r"(?<!\d)[456]\d{15,18}(?!\d)"),
    ),
]

PRIVATE_EXPORT_KEYS = {
    "device_serial",
    "device_id",
    "local_path",
    "local_notes",
    "verify_note",
    "machine_id",
}


class StepIndexError(ValueError):
    """步骤索引校验或操作异常。"""


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def resolve_store(store_arg: str | Path | None = None) -> Path:
    if store_arg:
        raw = str(store_arg)
    else:
        raw = os.environ.get(STORE_ENV_VAR, "").strip()
    if raw:
        expanded = os.path.expandvars(raw.replace("%USERPROFILE%", str(Path.home())))
        return Path(expanded).expanduser().resolve()
    return (Path.home() / DEFAULT_STORE_DIRNAME).resolve()


def index_file_path(store: Path) -> Path:
    return store / "index.json"


def cards_dir_path(store: Path) -> Path:
    return store / "cards"


def card_file_path(store: Path, card_id: str) -> Path:
    validate_card_id(card_id)
    return cards_dir_path(store) / f"{card_id}.json"


def validate_card_id(card_id: Any) -> str:
    if not isinstance(card_id, str) or not CARD_ID_RE.fullmatch(card_id):
        raise StepIndexError(
            f"非法卡片 id：{card_id!r}（仅允许小写字母、数字和连字符，如 wechat-recent-miniprogram）"
        )
    return card_id


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def load_json_file(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise StepIndexError(f"无法读取文件 {path}：{exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StepIndexError(f"JSON 解析失败 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise StepIndexError(f"JSON 根节点必须是对象：{path}")
    return data


def init_store(store: Path) -> dict[str, Any]:
    store.mkdir(parents=True, exist_ok=True)
    cards_dir_path(store).mkdir(parents=True, exist_ok=True)
    idx_path = index_file_path(store)
    created = False
    if not idx_path.exists():
        payload = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": now_iso(),
            "cards": [],
        }
        atomic_write_json(idx_path, payload)
        created = True
    return {
        "status": "ok",
        "store": str(store),
        "index_path": str(idx_path),
        "cards_dir": str(cards_dir_path(store)),
        "created": created,
    }


def load_index(store: Path) -> dict[str, Any]:
    idx_path = index_file_path(store)
    if not idx_path.is_file():
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": "",
            "cards": [],
        }
    data = load_json_file(idx_path)
    cards = data.get("cards")
    if not isinstance(cards, list):
        raise StepIndexError(f"索引文件 cards 字段格式错误：{idx_path}")
    return data


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _normalize_str_list(val: Any, field_name: str) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
        raise StepIndexError(f"字段 {field_name} 必须是字符串数组")
    cleaned = []
    seen = set()
    for item in val:
        s = item.strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    return cleaned


def _normalize_resolution(raw: Any) -> dict[str, int] | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        w = raw.get("width")
        h = raw.get("height")
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        w, h = raw
    else:
        raise StepIndexError("base_resolution 必须是 {\"width\": W, \"height\": H} 或 [W, H]")
    if (
        not isinstance(w, int)
        or isinstance(w, bool)
        or not isinstance(h, int)
        or isinstance(h, bool)
        or w <= 0
        or h <= 0
    ):
        raise StepIndexError(f"base_resolution 宽高必须是正整数：{raw!r}")
    return {"width": w, "height": h}


def _normalize_xy(raw: Any, base_res: dict[str, int] | None, step_no: int) -> list[int | float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise StepIndexError(f"第 {step_no} 步 xy 必须是长度为 2 的数组 [x, y]")
    x, y = raw
    if not _is_number(x) or not _is_number(y):
        raise StepIndexError(f"第 {step_no} 步 xy 坐标必须是数字：{raw!r}")
    if x < 0 or y < 0:
        raise StepIndexError(f"第 {step_no} 步 xy 坐标不能为负数：{raw!r}")
    if base_res is not None:
        if x > base_res["width"] or y > base_res["height"]:
            raise StepIndexError(
                f"第 {step_no} 步 xy={raw!r} 超出 base_resolution={base_res['width']}x{base_res['height']}"
            )
    return [int(x) if float(x).is_integer() else float(x), int(y) if float(y).is_integer() else float(y)]


def _normalize_rel_xy(raw: Any, step_no: int) -> list[float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise StepIndexError(f"第 {step_no} 步 rel_xy 必须是长度为 2 的数组 [rx, ry]")
    rx, ry = raw
    if not _is_number(rx) or not _is_number(ry):
        raise StepIndexError(f"第 {step_no} 步 rel_xy 必须是数字：{raw!r}")
    if not (0.0 <= float(rx) <= 1.0 and 0.0 <= float(ry) <= 1.0):
        raise StepIndexError(f"第 {step_no} 步 rel_xy 超出 [0.0, 1.0] 范围：{raw!r}")
    return [round(float(rx), 6), round(float(ry), 6)]


def validate_and_normalize_card(card: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise StepIndexError("步骤卡必须是 JSON 对象")

    normalized = dict(card)
    card_id = validate_card_id(card.get("id"))
    normalized["id"] = card_id

    for req_field in ("title", "platform", "app"):
        val = card.get(req_field)
        if not isinstance(val, str) or not val.strip():
            raise StepIndexError(f"必填字段 {req_field} 不能为空")
        normalized[req_field] = val.strip()

    normalized["aliases"] = _normalize_str_list(card.get("aliases"), "aliases")
    normalized["tags"] = _normalize_str_list(card.get("tags"), "tags")

    base_res = _normalize_resolution(card.get("base_resolution"))
    if base_res is not None:
        normalized["base_resolution"] = base_res
    elif "base_resolution" in normalized:
        del normalized["base_resolution"]

    status = card.get("status", "verified")
    if status not in ALLOWED_STATUSES:
        raise StepIndexError(f"非法 status：{status!r}（允许：{', '.join(ALLOWED_STATUSES)}）")
    normalized["status"] = status

    steps_raw = card.get("steps")
    if not isinstance(steps_raw, list) or len(steps_raw) == 0:
        raise StepIndexError("steps 必须是非空数组")

    normalized_steps: list[dict[str, Any]] = []
    for idx, raw_step in enumerate(steps_raw, start=1):
        if not isinstance(raw_step, dict):
            raise StepIndexError(f"第 {idx} 步必须是对象")
        step = dict(raw_step)
        step_no = step.get("step", idx)
        if not isinstance(step_no, int) or isinstance(step_no, bool) or step_no <= 0:
            raise StepIndexError(f"第 {idx} 步的 step 必须是正整数：{step_no!r}")
        step["step"] = step_no

        for req_step_field in ("action", "target"):
            sval = step.get(req_step_field)
            if not isinstance(sval, str) or not sval.strip():
                raise StepIndexError(f"第 {step_no} 步缺少必填字段 {req_step_field}")
            step[req_step_field] = sval.strip()

        risk = step.get("risk")
        if risk not in ALLOWED_RISKS:
            raise StepIndexError(
                f"第 {step_no} 步的 risk 非法：{risk!r}（允许：{', '.join(ALLOWED_RISKS)}）"
            )

        if "anchor" in step and step["anchor"] is not None:
            anchor = step["anchor"]
            if isinstance(anchor, str):
                step["anchor"] = anchor.strip()
            elif isinstance(anchor, list) and all(isinstance(a, str) for a in anchor):
                step["anchor"] = [a.strip() for a in anchor if a.strip()]
            else:
                raise StepIndexError(f"第 {step_no} 步的 anchor 必须是字符串或字符串数组")

        if "xy" in step and step["xy"] is not None:
            step["xy"] = _normalize_xy(step["xy"], base_res, step_no)

        if "rel_xy" in step and step["rel_xy"] is not None:
            step["rel_xy"] = _normalize_rel_xy(step["rel_xy"], step_no)
        elif "xy" in step and step["xy"] is not None and base_res is not None:
            x, y = step["xy"]
            step["rel_xy"] = [
                round(float(x) / base_res["width"], 6),
                round(float(y) / base_res["height"], 6),
            ]

        if "wait_ms" in step and step["wait_ms"] is not None:
            w_ms = step["wait_ms"]
            if not isinstance(w_ms, int) or isinstance(w_ms, bool) or w_ms < 0:
                raise StepIndexError(f"第 {step_no} 步的 wait_ms 必须是非负整数")

        normalized_steps.append(step)

    normalized["steps"] = normalized_steps
    ts = now_iso()
    if not normalized.get("last_verified"):
        normalized["last_verified"] = ts
    normalized["updated_at"] = ts
    return normalized


def build_index_entry(card: dict[str, Any]) -> dict[str, Any]:
    steps = card.get("steps", [])
    step_keywords: list[str] = []
    for st in steps:
        for key in ("target", "anchor"):
            val = st.get(key)
            if isinstance(val, str) and val.strip():
                step_keywords.append(val.strip())
            elif isinstance(val, list):
                step_keywords.extend(str(item).strip() for item in val if str(item).strip())
    entry: dict[str, Any] = {
        "id": card["id"],
        "title": card["title"],
        "aliases": card.get("aliases", []),
        "platform": card["platform"],
        "app": card["app"],
        "tags": card.get("tags", []),
        "step_count": len(steps),
        "has_confirm_required": any(s.get("risk") == "confirm_required" for s in steps),
        "status": card.get("status", "verified"),
        "last_verified": card.get("last_verified", ""),
        "updated_at": card.get("updated_at", ""),
        "step_keywords": step_keywords,
    }
    if card.get("base_resolution"):
        entry["base_resolution"] = card["base_resolution"]
    return entry


def sync_index_with_card(store: Path, card: dict[str, Any]) -> dict[str, Any]:
    idx = load_index(store)
    entries = [c for c in idx.get("cards", []) if isinstance(c, dict) and c.get("id") != card["id"]]
    entries.append(build_index_entry(card))
    entries.sort(key=lambda item: str(item.get("id", "")))
    new_idx = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": now_iso(),
        "cards": entries,
    }
    atomic_write_json(index_file_path(store), new_idx)
    return new_idx


def upsert_card(store: Path, card_data: dict[str, Any]) -> dict[str, Any]:
    init_store(store)
    card = validate_and_normalize_card(card_data)
    c_path = card_file_path(store, card["id"])
    atomic_write_json(c_path, card)
    sync_index_with_card(store, card)
    return {
        "status": "ok",
        "id": card["id"],
        "card_path": str(c_path),
        "index_path": str(index_file_path(store)),
        "step_count": len(card["steps"]),
        "last_verified": card["last_verified"],
    }


def _score_entry(entry: dict[str, Any], query: str) -> int:
    q = query.strip().lower()
    if not q:
        return 1

    id_text = str(entry.get("id", "")).lower()
    title_text = str(entry.get("title", "")).lower()
    app_text = str(entry.get("app", "")).lower()
    platform_text = str(entry.get("platform", "")).lower()
    aliases = [str(a).lower() for a in entry.get("aliases", [])]
    tags = [str(t).lower() for t in entry.get("tags", [])]
    step_kw = [str(k).lower() for k in entry.get("step_keywords", [])]

    score = 0
    if q == id_text:
        score += 100
    elif q in id_text:
        score += 50

    if q in title_text:
        score += 60
    if any(q in a for a in aliases):
        score += 55
    if q in app_text:
        score += 40
    if q in platform_text:
        score += 25
    if any(q in t for t in tags):
        score += 30
    if any(q in k for k in step_kw):
        score += 20

    tokens = [tok for tok in re.split(r"[\s,，、/|+]+", q) if tok]
    if len(tokens) > 1:
        searchable = " ".join([id_text, title_text, app_text, platform_text, *aliases, *tags, *step_kw])
        matched_tokens = sum(1 for tok in tokens if tok in searchable)
        if matched_tokens == len(tokens):
            score += 40 + matched_tokens * 5
        elif matched_tokens > 0:
            score += matched_tokens * 8

    return score


def lookup_cards(
    store: Path,
    *,
    query: str = "",
    platform: str | None = None,
    app: str | None = None,
) -> list[dict[str, Any]]:
    idx = load_index(store)
    p_filter = platform.strip().lower() if platform else None
    a_filter = app.strip().lower() if app else None

    scored: list[tuple[int, dict[str, Any]]] = []
    for entry in idx.get("cards", []):
        if not isinstance(entry, dict):
            continue
        if p_filter and str(entry.get("platform", "")).lower() != p_filter:
            continue
        if a_filter and a_filter not in str(entry.get("app", "")).lower():
            continue
        sc = _score_entry(entry, query)
        if sc > 0:
            item = dict(entry)
            item["score"] = sc
            scored.append((sc, item))

    scored.sort(
        key=lambda pair: (
            -pair[0],
            0 if pair[1].get("status") == "verified" else 1,
            str(pair[1].get("id", "")),
        )
    )
    return [item for _, item in scored]


def compute_scaled_xy(
    step: dict[str, Any],
    base_res: dict[str, int] | None,
    target_width: int | None,
    target_height: int | None,
) -> tuple[int, int] | None:
    if target_width is None or target_height is None:
        return None

    xy = step.get("xy")
    rel_xy = step.get("rel_xy")

    if (
        xy is not None
        and base_res is not None
        and base_res.get("width") == target_width
        and base_res.get("height") == target_height
    ):
        return (int(round(float(xy[0]))), int(round(float(xy[1]))))

    if rel_xy is not None:
        return (
            int(round(float(rel_xy[0]) * target_width)),
            int(round(float(rel_xy[1]) * target_height)),
        )

    if xy is not None and base_res is not None:
        bw = base_res["width"]
        bh = base_res["height"]
        return (
            int(round(float(xy[0]) * target_width / bw)),
            int(round(float(xy[1]) * target_height / bh)),
        )

    return None


def show_card(
    store: Path,
    card_id: str,
    *,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    if (width is None) != (height is None):
        raise StepIndexError("--width 和 --height 必须同时提供")
    if width is not None and height is not None and (width <= 0 or height <= 0):
        raise StepIndexError("--width 和 --height 必须是正整数")

    c_path = card_file_path(store, card_id)
    if not c_path.is_file():
        raise StepIndexError(f"未找到步骤卡：{card_id}（路径：{c_path}）")

    card = load_json_file(c_path)
    base_res = card.get("base_resolution")

    rendered_steps: list[dict[str, Any]] = []
    for raw_step in card.get("steps", []):
        st = dict(raw_step)
        scaled = compute_scaled_xy(st, base_res, width, height)
        if scaled is not None:
            st["scaled_x"] = scaled[0]
            st["scaled_y"] = scaled[1]
            st["scaled_xy"] = [scaled[0], scaled[1]]
        if st.get("risk") == "confirm_required":
            st["no_blind_click"] = True
            st["warning"] = (
                f"{NO_BLIND_CLICK_TAG} 高危确认步骤：严禁凭历史坐标盲点，"
                "必须实时读取屏幕内容核对关键信息并按权限停在确认前"
            )
        else:
            st["no_blind_click"] = False
        rendered_steps.append(st)

    result = dict(card)
    result["steps"] = rendered_steps
    if width is not None and height is not None:
        result["target_resolution"] = {"width": width, "height": height}
    return result


def verify_card(
    store: Path,
    card_id: str,
    *,
    status: str = "verified",
    note: str | None = None,
) -> dict[str, Any]:
    if status not in ALLOWED_STATUSES:
        raise StepIndexError(f"非法 status：{status!r}（允许：{', '.join(ALLOWED_STATUSES)}）")

    c_path = card_file_path(store, card_id)
    if not c_path.is_file():
        raise StepIndexError(f"未找到步骤卡：{card_id}")

    card = load_json_file(c_path)
    ts = now_iso()
    card["status"] = status
    card["updated_at"] = ts
    if status == "verified":
        card["last_verified"] = ts
    if note is not None:
        card["verify_note"] = note.strip()

    atomic_write_json(c_path, card)
    sync_index_with_card(store, card)
    return {
        "status": "ok",
        "id": card_id,
        "card_status": card["status"],
        "last_verified": card.get("last_verified", ""),
        "verify_note": card.get("verify_note", ""),
    }


def _mask_match(raw: str) -> str:
    if len(raw) <= 6:
        return "***"
    return f"{raw[:3]}***{raw[-2:]}"


def scan_sensitive_data(obj: Any, path: str = "$") -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            findings.extend(scan_sensitive_data(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            findings.extend(scan_sensitive_data(item, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        for rule_name, pattern in SENSITIVE_PATTERNS:
            for match in pattern.finditer(obj):
                findings.append(
                    {
                        "path": path,
                        "rule": rule_name,
                        "sample": _mask_match(match.group(0)),
                    }
                )
    return findings


def _strip_private_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_private_keys(v)
            for k, v in obj.items()
            if k not in PRIVATE_EXPORT_KEYS
        }
    if isinstance(obj, list):
        return [_strip_private_keys(item) for item in obj]
    return obj


def export_sanitized_card(store: Path, card_id: str, out_path: Path) -> dict[str, Any]:
    c_path = card_file_path(store, card_id)
    if not c_path.is_file():
        raise StepIndexError(f"未找到步骤卡：{card_id}")

    card = load_json_file(c_path)
    sanitized = _strip_private_keys(card)

    findings = scan_sensitive_data(sanitized)
    if findings:
        details = "; ".join(
            f"{item['rule']}@{item['path']}({item['sample']})" for item in findings[:8]
        )
        raise StepIndexError(f"检测到疑似敏感信息，已拒绝导出：{details}")

    sanitized["sanitized_exported_at"] = now_iso()
    out_resolved = out_path.expanduser().resolve()
    atomic_write_json(out_resolved, sanitized)
    return {
        "status": "ok",
        "id": card_id,
        "out": str(out_resolved),
        "findings": [],
    }


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _format_lookup_text(results: list[dict[str, Any]], store: Path) -> str:
    if not results:
        return f"未命中任何步骤卡（索引库：{store}）。"
    lines = [f"命中 {len(results)} 张步骤卡（索引库：{store}）："]
    for item in results:
        res_info = ""
        if item.get("base_resolution"):
            br = item["base_resolution"]
            res_info = f" | 基准 {br['width']}x{br['height']}"
        warn_flag = " | 含高危确认步" if item.get("has_confirm_required") else ""
        lines.append(
            f"- [{item['id']}] {item['title']} "
            f"({item['platform']} / {item['app']}, {item['step_count']}步, "
            f"状态={item['status']}{res_info}{warn_flag})"
        )
    return "\n".join(lines)


def _format_show_text(card: dict[str, Any]) -> str:
    lines = [
        f"步骤卡：{card['title']} ({card['id']})",
        f"平台/应用：{card['platform']} / {card['app']} | 状态：{card.get('status', 'verified')} | 最近验证：{card.get('last_verified', '-')}",
    ]
    if card.get("base_resolution"):
        br = card["base_resolution"]
        lines.append(f"基准分辨率：{br['width']}x{br['height']}")
    if card.get("target_resolution"):
        tr = card["target_resolution"]
        lines.append(f"目标换算分辨率：{tr['width']}x{tr['height']}")
    if card.get("notes"):
        lines.append(f"备注：{card['notes']}")
    lines.append("步骤列表：")
    for st in card.get("steps", []):
        coord_parts = []
        if "scaled_x" in st and "scaled_y" in st:
            coord_parts.append(f"换算坐标=({st['scaled_x']}, {st['scaled_y']})")
        if st.get("xy") is not None:
            coord_parts.append(f"基准xy=({st['xy'][0]}, {st['xy'][1]})")
        if st.get("rel_xy") is not None:
            coord_parts.append(f"rel=({st['rel_xy'][0]}, {st['rel_xy'][1]})")
        coord_str = f" | {' / '.join(coord_parts)}" if coord_parts else ""
        anchor = st.get("anchor")
        anchor_str = ""
        if isinstance(anchor, list) and anchor:
            anchor_str = f" | 锚点={' / '.join(anchor)}"
        elif isinstance(anchor, str) and anchor:
            anchor_str = f" | 锚点={anchor}"
        warn_prefix = f"{NO_BLIND_CLICK_TAG} " if st.get("no_blind_click") else ""
        lines.append(
            f"  {st['step']}. {warn_prefix}[{st['risk']}] {st['action']} -> {st['target']}{anchor_str}{coord_str}"
        )
        if st.get("warning"):
            lines.append(f"     ! {st['warning']}")
        if st.get("note"):
            lines.append(f"     说明：{st['note']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="step_index.py",
        description="UI 操作步骤索引沉淀与跨分辨率坐标换算工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="初始化本机私有索引库目录与 index.json")
    p_init.add_argument("--store", default=None, help="覆盖索引库目录（默认 %%USERPROFILE%%\\.ui-step-index）")
    p_init.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_lookup = sub.add_parser("lookup", help="按标题、别名、应用、平台检索步骤卡")
    p_lookup.add_argument("--query", default="", help="检索关键词")
    p_lookup.add_argument("--platform", default=None, help="按平台精确过滤")
    p_lookup.add_argument("--app", default=None, help="按应用名过滤（不区分大小写子串）")
    p_lookup.add_argument("--store", default=None, help="覆盖索引库目录")
    p_lookup.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_show = sub.add_parser("show", help="查看完整步骤并按目标分辨率换算坐标")
    p_show.add_argument("--id", required=True, dest="card_id", help="步骤卡 id")
    p_show.add_argument("--width", type=int, default=None, help="当前屏幕/窗口宽度")
    p_show.add_argument("--height", type=int, default=None, help="当前屏幕/窗口高度")
    p_show.add_argument("--store", default=None, help="覆盖索引库目录")
    p_show.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_upsert = sub.add_parser("upsert", help="校验并写入/更新步骤卡与索引")
    p_upsert.add_argument("--file", required=True, type=Path, help="步骤卡 JSON 文件路径")
    p_upsert.add_argument("--store", default=None, help="覆盖索引库目录")
    p_upsert.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_verify = sub.add_parser("verify", help="更新步骤卡验证状态与时间")
    p_verify.add_argument("--id", required=True, dest="card_id", help="步骤卡 id")
    p_verify.add_argument(
        "--status",
        choices=ALLOWED_STATUSES,
        default="verified",
        help="验证状态（默认 verified）",
    )
    p_verify.add_argument("--note", default=None, help="验证说明")
    p_verify.add_argument("--store", default=None, help="覆盖索引库目录")
    p_verify.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_export = sub.add_parser("export-sanitized", help="隐私扫描并导出脱敏共享步骤卡")
    p_export.add_argument("--id", required=True, dest="card_id", help="步骤卡 id")
    p_export.add_argument("--out", required=True, type=Path, help="导出文件路径")
    p_export.add_argument("--store", default=None, help="覆盖索引库目录")
    p_export.add_argument("--json", action="store_true", help="输出 JSON 格式")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = resolve_store(args.store)

    try:
        if args.command == "init":
            res = init_store(store)
            if args.json:
                _print_json(res)
            else:
                state = "已新建" if res["created"] else "已存在（保持不变）"
                print(f"索引库初始化完成（{state}）：{res['store']}")
            return 0

        if args.command == "lookup":
            results = lookup_cards(
                store,
                query=args.query,
                platform=args.platform,
                app=args.app,
            )
            if args.json:
                _print_json({"store": str(store), "count": len(results), "results": results})
            else:
                print(_format_lookup_text(results, store))
            return 0

        if args.command == "show":
            card = show_card(store, args.card_id, width=args.width, height=args.height)
            if args.json:
                _print_json(card)
            else:
                print(_format_show_text(card))
            return 0

        if args.command == "upsert":
            raw = load_json_file(args.file)
            res = upsert_card(store, raw)
            if args.json:
                _print_json(res)
            else:
                print(f"已入库步骤卡 {res['id']}（共 {res['step_count']} 步）：{res['card_path']}")
            return 0

        if args.command == "verify":
            res = verify_card(store, args.card_id, status=args.status, note=args.note)
            if args.json:
                _print_json(res)
            else:
                print(
                    f"已更新步骤卡 {res['id']} 状态为 {res['card_status']}（last_verified={res['last_verified']}）"
                )
            return 0

        if args.command == "export-sanitized":
            res = export_sanitized_card(store, args.card_id, args.out)
            if args.json:
                _print_json(res)
            else:
                print(f"隐私扫描通过，已导出脱敏步骤卡至：{res['out']}")
            return 0

        raise StepIndexError(f"未知命令：{args.command}")
    except StepIndexError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
