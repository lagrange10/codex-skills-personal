"""Offline unit tests for weflow_media_manifest.py. Never accesses live WeChat."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import weflow_media_manifest as manifest


class WeFlowMediaManifestTests(unittest.TestCase):
    def test_counts_readable_missing_and_corrupt_images_with_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media_dir = root / "media" / "sample_chat"
            media_dir.mkdir(parents=True)

            valid_png = media_dir / "img_ok.png"
            valid_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

            valid_jpg = media_dir / "img_ok.jpg"
            valid_jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)

            corrupt = media_dir / "img_bad.jpg"
            corrupt.write_bytes(b"NOT_AN_IMAGE_PAYLOAD")

            export_json = root / "sample_chat.json"
            payload = {
                "session": {"displayName": "DemoChat"},
                "messages": [
                    {
                        "createTime": 1765000000,
                        "localType": 1,
                        "senderName": "Alice",
                        "content": "Before message",
                    },
                    {
                        "createTime": 1765000010,
                        "localType": 3,
                        "senderName": "Alice",
                        "mediaPath": "media/sample_chat/img_ok.png",
                        "content": "[图片]",
                    },
                    {
                        "createTime": 1765000020,
                        "type": "image",
                        "senderName": "Bob",
                        "media": {"localPath": "media/sample_chat/img_ok.jpg"},
                    },
                    {
                        "createTime": 1765000030,
                        "localType": 3,
                        "senderName": "Bob",
                        "mediaPath": "media/sample_chat/img_missing.jpg",
                    },
                    {
                        "createTime": 1765000040,
                        "localType": 3,
                        "senderName": "Alice",
                        "mediaPath": "media/sample_chat/img_bad.jpg",
                    },
                    {
                        "createTime": 1765000050,
                        "localType": 1,
                        "senderName": "Bob",
                        "content": "After message",
                    },
                ],
            }
            export_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            report = manifest.summarize_exports([export_json], tz_offset_hours=8.0, context_window=1)
            self.assertEqual(report["totals"]["total_messages"], 6)
            self.assertEqual(report["totals"]["image_total"], 4)
            self.assertEqual(report["totals"]["decrypted_readable"], 2)
            self.assertEqual(report["totals"]["missing_or_undownloaded"], 1)
            self.assertEqual(report["totals"]["unreadable_or_corrupt"], 1)

            chat_report = report["files"][0]
            self.assertEqual(chat_report["session_label"], "DemoChat")
            statuses = [item["status"] for item in chat_report["images"]]
            self.assertEqual(
                statuses,
                [
                    "decrypted_readable",
                    "decrypted_readable",
                    "missing_or_undownloaded",
                    "unreadable_or_corrupt",
                ],
            )
            self.assertEqual(chat_report["images"][0]["format"], "png")
            self.assertEqual(chat_report["images"][0]["context_before"][0]["text"], "Before message")
            self.assertEqual(chat_report["images"][-1]["context_after"][0]["text"], "After message")

    def test_top_level_list_and_cli_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export_json = root / "flat.json"
            export_json.write_text(
                json.dumps(
                    [
                        {"createTime": 1765000100, "localType": 3, "content": "[图片]"},
                    ]
                ),
                encoding="utf-8",
            )
            out_json = root / "out" / "manifest.json"
            exit_code = manifest.main([str(export_json), "--out", str(out_json)])
            self.assertEqual(exit_code, 0)
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["totals"]["image_total"], 1)
            self.assertEqual(saved["totals"]["missing_or_undownloaded"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
