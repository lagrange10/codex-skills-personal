"""Offline regression checks with the bundled Python interpreter."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest import TestCase, main
from unittest.mock import AsyncMock, patch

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


if __name__ == "__main__":
    main()
