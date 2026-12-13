#!/usr/bin/env python3
"""ui-step-index 单元测试（全程使用临时目录隔离，不污染用户目录）。"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import step_index  # noqa: E402


def make_sample_card(card_id: str = "wechat-recent-miniprogram") -> dict:
    return {
        "id": card_id,
        "title": "微信下拉打开最近使用小程序",
        "platform": "android-adb",
        "app": "wechat",
        "aliases": ["最近小程序", "下拉小程序"],
        "tags": ["wechat", "miniprogram"],
        "base_resolution": {"width": 1080, "height": 2400},
        "status": "verified",
        "device_serial": "LOCAL_ONLY_SERIAL_XYZ",
        "notes": "需停留在微信首页",
        "steps": [
            {
                "step": 1,
                "action": "swipe",
                "target": "首页下拉呼出小程序抽屉",
                "risk": "safe_nav",
                "anchor": "微信",
                "xy": [540, 600],
            },
            {
                "step": 2,
                "action": "tap",
                "target": "点击第一个最近小程序",
                "risk": "safe_nav",
                "anchor": "最近使用",
                "xy": [270, 720],
            },
            {
                "step": 3,
                "action": "input",
                "target": "点击搜索框输入服务词",
                "risk": "input",
                "anchor": "服务首页",
                "rel_xy": [0.5, 0.25],
            },
            {
                "step": 4,
                "action": "tap",
                "target": "提交最终取消确认",
                "risk": "confirm_required",
                "anchor": "确认取消",
                "xy": [540, 2160],
                "note": "严禁盲点，必须核对订单详情",
            },
        ],
    }


class TestStepIndex(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = self.root / "store"
        self.work = self.root / "work"
        self.work.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            code = step_index.main([*args, "--store", str(self.store)])
        return code, stdout_buf.getvalue(), stderr_buf.getvalue()

    def write_json(self, filename: str, data: dict) -> Path:
        path = self.work / filename
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_init_creates_structure_and_is_idempotent(self) -> None:
        code, out, err = self.run_cli("init", "--json")
        self.assertEqual(code, 0, err)
        first = json.loads(out)
        self.assertTrue(first["created"])
        self.assertTrue((self.store / "index.json").is_file())
        self.assertTrue((self.store / "cards").is_dir())

        code2, out2, err2 = self.run_cli("init", "--json")
        self.assertEqual(code2, 0, err2)
        second = json.loads(out2)
        self.assertFalse(second["created"])

    def test_upsert_normalizes_rel_xy_and_updates_index(self) -> None:
        card_file = self.write_json("card.json", make_sample_card())
        code, out, err = self.run_cli("upsert", "--file", str(card_file), "--json")
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(res["id"], "wechat-recent-miniprogram")
        self.assertEqual(res["step_count"], 4)

        stored = json.loads((self.store / "cards" / "wechat-recent-miniprogram.json").read_text(encoding="utf-8"))
        # 540/1080=0.5, 600/2400=0.25
        self.assertEqual(stored["steps"][0]["rel_xy"], [0.5, 0.25])
        # 270/1080=0.25, 720/2400=0.3
        self.assertEqual(stored["steps"][1]["rel_xy"], [0.25, 0.3])
        # 仅提供 rel_xy 的步骤保持原样
        self.assertEqual(stored["steps"][2]["rel_xy"], [0.5, 0.25])
        # 540/1080=0.5, 2160/2400=0.9
        self.assertEqual(stored["steps"][3]["rel_xy"], [0.5, 0.9])

        idx = json.loads((self.store / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(idx["cards"]), 1)
        self.assertTrue(idx["cards"][0]["has_confirm_required"])

    def test_upsert_rejects_invalid_schema(self) -> None:
        # 1. 非法 id
        bad_id = make_sample_card("Bad_ID_Uppercase")
        p1 = self.write_json("bad_id.json", bad_id)
        code, _, err = self.run_cli("upsert", "--file", str(p1))
        self.assertNotEqual(code, 0)
        self.assertIn("非法卡片 id", err)

        # 2. 空 steps
        bad_steps = make_sample_card("empty-steps")
        bad_steps["steps"] = []
        p2 = self.write_json("bad_steps.json", bad_steps)
        code, _, err = self.run_cli("upsert", "--file", str(p2))
        self.assertNotEqual(code, 0)
        self.assertIn("steps", err)

        # 3. 非法 risk 枚举
        bad_risk = make_sample_card("bad-risk")
        bad_risk["steps"][0]["risk"] = "blind_yolo"
        p3 = self.write_json("bad_risk.json", bad_risk)
        code, _, err = self.run_cli("upsert", "--file", str(p3))
        self.assertNotEqual(code, 0)
        self.assertIn("risk", err)

        # 4. 坐标超出基准分辨率
        bad_xy = make_sample_card("bad-xy")
        bad_xy["steps"][0]["xy"] = [2000, 600]
        p4 = self.write_json("bad_xy.json", bad_xy)
        code, _, err = self.run_cli("upsert", "--file", str(p4))
        self.assertNotEqual(code, 0)
        self.assertIn("超出 base_resolution", err)

        # 5. rel_xy 超出 [0, 1]
        bad_rel = make_sample_card("bad-rel")
        bad_rel["steps"][2]["rel_xy"] = [1.2, 0.5]
        p5 = self.write_json("bad_rel.json", bad_rel)
        code, _, err = self.run_cli("upsert", "--file", str(p5))
        self.assertNotEqual(code, 0)
        self.assertIn("rel_xy", err)

    def test_lookup_by_title_alias_platform_and_app(self) -> None:
        # 空库检索不应报错
        code0, out0, err0 = self.run_cli("lookup", "--query", "微信", "--json")
        self.assertEqual(code0, 0, err0)
        self.assertEqual(json.loads(out0)["count"], 0)

        card1 = make_sample_card("wechat-recent-miniprogram")
        card2 = {
            "id": "browser-cloud-console-logs",
            "title": "浏览器打开云控制台日志页",
            "platform": "browser",
            "app": "chrome",
            "aliases": ["查看日志", "控制台日志"],
            "base_resolution": {"width": 1920, "height": 1080},
            "steps": [
                {
                    "action": "click",
                    "target": "点击左侧日志菜单",
                    "risk": "safe_nav",
                    "anchor": "控制台首页",
                    "xy": [120, 300],
                }
            ],
        }
        self.run_cli("upsert", "--file", str(self.write_json("c1.json", card1)))
        self.run_cli("upsert", "--file", str(self.write_json("c2.json", card2)))

        # 按别名命中
        code, out, err = self.run_cli("lookup", "--query", "下拉小程序", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["id"], "wechat-recent-miniprogram")

        # 按平台过滤
        code, out, err = self.run_cli("lookup", "--query", "日志", "--platform", "browser", "--app", "chrome", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["id"], "browser-cloud-console-logs")

        # 平台不匹配返回空
        code, out, err = self.run_cli("lookup", "--query", "日志", "--platform", "android-adb", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["count"], 0)

    def test_show_same_and_cross_resolution_scaling_and_no_blind_click(self) -> None:
        self.run_cli("upsert", "--file", str(self.write_json("c1.json", make_sample_card())))

        # 1. 同分辨率精确输出
        code, out, err = self.run_cli(
            "show",
            "--id",
            "wechat-recent-miniprogram",
            "--width",
            "1080",
            "--height",
            "2400",
            "--json",
        )
        self.assertEqual(code, 0, err)
        same_res = json.loads(out)
        self.assertEqual(same_res["steps"][0]["scaled_xy"], [540, 600])
        self.assertEqual(same_res["steps"][1]["scaled_xy"], [270, 720])
        self.assertEqual(same_res["steps"][2]["scaled_xy"], [540, 600])
        self.assertEqual(same_res["steps"][3]["scaled_xy"], [540, 2160])

        # 高危步骤警示标记校验
        self.assertFalse(same_res["steps"][0]["no_blind_click"])
        self.assertTrue(same_res["steps"][3]["no_blind_click"])
        self.assertIn("[NO_BLIND_CLICK]", same_res["steps"][3]["warning"])

        # 2. 跨分辨率缩放（例如 1440x3200 与 720x1600）
        code2, out2, err2 = self.run_cli(
            "show",
            "--id",
            "wechat-recent-miniprogram",
            "--width",
            "1440",
            "--height",
            "3200",
            "--json",
        )
        self.assertEqual(code2, 0, err2)
        scaled = json.loads(out2)
        self.assertEqual((scaled["steps"][0]["scaled_x"], scaled["steps"][0]["scaled_y"]), (720, 800))
        self.assertEqual((scaled["steps"][1]["scaled_x"], scaled["steps"][1]["scaled_y"]), (360, 960))
        self.assertEqual((scaled["steps"][2]["scaled_x"], scaled["steps"][2]["scaled_y"]), (720, 800))
        self.assertEqual((scaled["steps"][3]["scaled_x"], scaled["steps"][3]["scaled_y"]), (720, 2880))

        # 3. 人类可读文本模式包含 [NO_BLIND_CLICK] 和换算坐标
        code3, text_out, err3 = self.run_cli(
            "show",
            "--id",
            "wechat-recent-miniprogram",
            "--width",
            "720",
            "--height",
            "1600",
        )
        self.assertEqual(code3, 0, err3)
        self.assertIn("[NO_BLIND_CLICK]", text_out)
        self.assertIn("换算坐标=(360, 400)", text_out)
        self.assertIn("换算坐标=(360, 1440)", text_out)

        # 4. 只提供 width 不提供 height 应报错
        code4, _, err4 = self.run_cli("show", "--id", "wechat-recent-miniprogram", "--width", "1080")
        self.assertNotEqual(code4, 0)
        self.assertIn("--width", err4)

    def test_verify_updates_status_note_and_index(self) -> None:
        self.run_cli("upsert", "--file", str(self.write_json("c1.json", make_sample_card())))

        code, out, err = self.run_cli(
            "verify",
            "--id",
            "wechat-recent-miniprogram",
            "--status",
            "stale",
            "--note",
            "新版弹窗遮挡第一步",
            "--json",
        )
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(res["card_status"], "stale")
        self.assertEqual(res["verify_note"], "新版弹窗遮挡第一步")

        idx = json.loads((self.store / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx["cards"][0]["status"], "stale")

        code2, out2, err2 = self.run_cli(
            "verify",
            "--id",
            "wechat-recent-miniprogram",
            "--status",
            "verified",
            "--note",
            "已修复并通过",
            "--json",
        )
        self.assertEqual(code2, 0, err2)
        res2 = json.loads(out2)
        self.assertEqual(res2["card_status"], "verified")
        self.assertTrue(bool(res2["last_verified"]))

    def test_export_sanitized_succeeds_and_strips_private_keys(self) -> None:
        self.run_cli("upsert", "--file", str(self.write_json("c1.json", make_sample_card())))
        out_file = self.work / "clean-export.json"
        code, out, err = self.run_cli(
            "export-sanitized",
            "--id",
            "wechat-recent-miniprogram",
            "--out",
            str(out_file),
            "--json",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(out_file.is_file())
        exported = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertNotIn("device_serial", exported)
        self.assertIn("sanitized_exported_at", exported)
        self.assertEqual(json.loads(out)["findings"], [])

    def test_export_sanitized_blocks_mobile_id_card_and_secrets(self) -> None:
        cases = [
            ("mobile-plain", "联系人手机号 13800138000 用于核对", "cn_mobile"),
            ("mobile-dashed", "联系电话 139-1234-5678", "cn_mobile"),
            ("id-card", "证件号 11010519900307123X 禁止外泄", "cn_id_card"),
            ("gh-token", "测试凭据 " + "ghp_" + "A1B2C3D4E5F6G7H8I9J0KL", "github_token"),
            ("api-key", "密钥 " + "sk-" + "1234567890abcdefghijklmno", "openai_or_api_key"),
            ("private-key", "-----BEGIN RSA " + "PRIVATE KEY-----", "private_key"),
        ]
        for suffix, leak_text, expected_rule in cases:
            with self.subTest(case=suffix):
                card_id = f"leak-case-{suffix}"
                card = make_sample_card(card_id)
                card["steps"][0]["note"] = leak_text
                self.run_cli("upsert", "--file", str(self.write_json(f"{card_id}.json", card)))

                out_file = self.work / f"{card_id}-export.json"
                code, _, err = self.run_cli(
                    "export-sanitized",
                    "--id",
                    card_id,
                    "--out",
                    str(out_file),
                )
                self.assertNotEqual(code, 0, f"应拦截 {suffix}")
                self.assertIn(expected_rule, err)
                self.assertFalse(out_file.exists(), f"拦截后不应写出文件：{out_file}")


if __name__ == "__main__":
    unittest.main()
