"""对比两次 net_check.py --json-out 导出的诊断报告，直观展示优化前后的变化。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def load_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对比两次网络诊断 JSON 报告（修改前 vs 修改后）")
    parser.add_argument("before", type=Path, help="修改前的 JSON 报告路径")
    parser.add_argument("after", type=Path, help="修改后的 JSON 报告路径")
    args = parser.parse_args(argv)

    b = load_report(args.before)
    a = load_report(args.after)

    print("=" * 72)
    print(f"诊断报告对比")
    print(f"  修改前: {args.before.name} ({b.get('timestamp')}, 耗时 {b.get('duration_seconds')}s)")
    print(f"  修改后: {args.after.name} ({a.get('timestamp')}, 耗时 {a.get('duration_seconds')}s)")
    print("=" * 72)

    b_map = {r["category"]: r for r in b.get("results", [])}
    a_map = {r["category"]: r for r in a.get("results", [])}
    all_cats = list(dict.fromkeys(list(b_map.keys()) + list(a_map.keys())))

    for cat in all_cats:
        rb = b_map.get(cat, {})
        ra = a_map.get(cat, {})
        sb = rb.get("status", "-")
        sa = ra.get("status", "-")
        arrow = "==" if sb == sa else "->"
        print(f"  [{sb:<4} {arrow} {sa:<4}] {cat}")
        if rb.get("summary") != ra.get("summary"):
            print(f"      前: {rb.get('summary', '-')}")
            print(f"      后: {ra.get('summary', '-')}")
        else:
            print(f"      结论不变: {ra.get('summary', '-')}")

    print("-" * 72)
    b_recs = b.get("recommendations", [])
    a_recs = a.get("recommendations", [])
    print(f"待整改建议数: {len(b_recs)} 条 -> {len(a_recs)} 条")
    if a_recs:
        for i, rec in enumerate(a_recs, 1):
            print(f"  [仍需处理 {i}] {rec}")
    else:
        print("  所有已检出问题均已解决！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
