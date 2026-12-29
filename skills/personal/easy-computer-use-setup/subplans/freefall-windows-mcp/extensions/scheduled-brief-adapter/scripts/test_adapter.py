"""Offline regression checks with the bundled Python interpreter."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest import TestCase, main
from unittest.mock import AsyncMock, Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from adapter import Session, SessionBrain, attach, controls
from freefall.elements import ElementTable
from install import launcher

CFG = json.loads((HERE.parent / "assets/example.json").read_text())
DOC = ("document", CFG["window"])
CARD = ("button", CFG["title"] + " more details")
TITLE = ("text", CFG["title"])
PAST = ("text", "Past Runs")
DATE = "10 Feb 2025 8:12am (GMT+0)"
RUN = ("button", DATE + " arrow-topright")
SCHEDULE = ("button", "clock Scheduled")

LAUNCHER_FIXTURE = """
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLIENT = ROOT / "build-w64" / "release" / "freefall-windows.exe"
NO_WINDOW = subprocess.CREATE_NO_WINDOW

async def start_brain():
    return ["-m", "freefall.cli", "serve"]

async def select_app(app):
    await disconnect()
    await start_brain()
    client = subprocess.Popen(
        [str(CLIENT), "--mode", "background", "--private", app, "--listen"],
    )
    if client.poll() is None:
        if await attached():
            target = app
            return {"target": target, "mode": "background", "scope": "selected application only"}
"""


def table(*items):
    rows = {i: dict(role=role, title=name, x=0, y=0, w=10, h=10)
            for i, (role, name) in enumerate(items, 1)}
    return ElementTable("t1", 1, 100, 100, rows)


class AdapterChecks(TestCase):
    def test_actions(self):
        self.assertEqual(controls(table(DOC, SCHEDULE, CARD), CFG),
                         {"brief-nav scheduled": 2, "brief-nav brief": 3})
        self.assertEqual(controls(table(DOC, TITLE, PAST, RUN), CFG), {"brief-nav run " + DATE: 4})

    def test_fail_closed(self):
        for args in [(DOC, CARD, CARD), (CARD,), (DOC, PAST, RUN), (DOC, TITLE, RUN),
                     (DOC, TITLE, PAST, RUN, RUN), (DOC, ("button", CFG["title"] + " other more details")),
                     (DOC, TITLE, PAST, ("button", RUN[1].replace("+0", "+2")))]:
            with self.subTest(args=args):
                self.assertFalse(controls(table(*args), CFG))
        t = table(DOC, CARD)
        t.truncated = True
        self.assertFalse(controls(t, CFG))
        t.truncated = False
        t.elements[2]["enabled"] = False
        self.assertFalse(controls(t, CFG))

    def test_unknown_launcher(self):
        with self.assertRaises(ValueError):
            launcher("unknown")

    def test_generated_launcher_opt_out_and_other_app(self):
        root = HERE.parent
        script = launcher(LAUNCHER_FIXTURE)
        scope = {"__file__": str(root / "example-mcp.py")}
        exec(compile(script, scope["__file__"], "exec"), scope)
        cases = [(False, True, CFG["app"], "build-w64/release/freefall-windows.exe"),
                 (True, False, CFG["app"], "brief-adapter/freefall-windows.exe"),
                 (True, True, "other.exe", "build-w64/release/freefall-windows.exe")]
        for enabled, readiness, app, expected in cases:
            config = dict(CFG, window_readiness={"enabled": readiness})
            scope.update(ENABLED=enabled, CONFIG=config, attached=AsyncMock(return_value=True),
                         start_brain=AsyncMock(), disconnect=AsyncMock())
            child = Mock()
            child.poll.return_value = None
            with self.subTest(enabled=enabled, readiness=readiness, app=app), \
                    patch("subprocess.Popen", return_value=child) as spawn:
                result = asyncio.run(scope["select_app"](app))
                self.assertEqual(result, {"target": app, "mode": "background", "scope": "selected application only"})
                spawn.assert_called_once()
                self.assertEqual(Path(spawn.call_args.args[0][0]).relative_to(root).as_posix(), expected)
                self.assertIn("--private", spawn.call_args.args[0])

    def test_session(self):
        asyncio.run(self.check_session())

    async def check_session(self):
        frame = Obj(width=100, height=100, seq=1)
        t = table(DOC, SCHEDULE)
        s = Obj(local=False, mode="background", target_app=CFG["app"],
                ring=Obj(newest=lambda: frame), elements=Obj(latest=t, wait_for=AsyncMock(return_value=t)))
        b = Obj(executor=Obj(s=s))
        alias = ["brief-nav scheduled"]
        with patch.object(Session, "call", AsyncMock(return_value={"seq": 1})), \
                patch.object(SessionBrain, "raw", AsyncMock()) as raw:
            attach(CFG)
            result = await Session.call(s, "observe")
            self.assertEqual(result["brief_navigation"], alias)
            await SessionBrain.raw(b, alias)
            raw.assert_awaited_once_with(b, ["press #2"])
            with self.assertRaises(ValueError):
                await SessionBrain.raw(b, alias)
            for field, value in [("mode", "drive"), ("target_app", "other.exe"), ("local", True),
                                 ("brief_table", table(DOC, SCHEDULE))]:
                s.brief_table = t
                with patch.object(s, field, value), self.assertRaises(ValueError):
                    await SessionBrain.raw(b, alias)
            for lines in [alias * 2, ["brief-nav unknown"]]:
                s.brief_table = t
                with self.assertRaises(ValueError):
                    await SessionBrain.raw(b, lines)
            self.assertEqual(raw.await_count, 1)
            s.brief_table = t
            refusal = ["press #2 (off_target_window)"]
            raw.return_value = refusal
            self.assertIs(await SessionBrain.raw(b, alias), refusal)
            with self.assertRaisesRegex(ValueError, "stale or invalid"):
                await SessionBrain.raw(b, alias)
            self.assertEqual(raw.await_count, 2)


if __name__ == "__main__":
    main()
