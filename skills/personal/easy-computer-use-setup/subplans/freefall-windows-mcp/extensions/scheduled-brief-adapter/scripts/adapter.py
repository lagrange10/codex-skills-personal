"""Optional navigation aliases for one configured private background session."""
import json
import re
import runpy
from collections import defaultdict
from pathlib import Path

from freefall.commands import element_name
from freefall.server.dispatch import SessionBrain
from freefall.server.session import Session

STAMP = re.compile(r"(\d{1,2} [A-Za-z]{3} \d{4} \d{1,2}:\d{2}[ap]m \(GMT[+-]\d{1,2}\)) arrow-topright")


def controls(table, cfg):
    if not table or table.truncated:
        return {}
    names = {n: element_name(e) for n, e in table.elements.items()}
    document = any(e["role"] == "document" and names[n] == cfg["window"] for n, e in table.elements.items())
    labels = {names[n] for n, e in table.elements.items() if e["role"] == "text"}
    history = document and cfg["title"] in labels and "Past Runs" in labels
    found = defaultdict(list)
    for n, e in table.elements.items():
        if e["role"] != "button" or e.get("enabled") is False or min(e["w"], e["h"]) <= 0:
            continue
        name = names[n]
        if history:
            if (match := STAMP.fullmatch(name)) and match[1].endswith("(" + cfg["zone"] + ")"):
                found["run " + match[1]].append(n)
        elif document and name == "clock Scheduled":
            found["scheduled"].append(n)
        elif document and name.startswith(cfg["title"] + " more "):
            found["brief"].append(n)
        elif not document and name in (cfg["window"], cfg["window"] + " Beta", cfg["window"] + " beta"):
            found["open"].append(n)
    return {cfg["prefix"] + "-nav " + key: ids[0] for key, ids in found.items() if len(ids) == 1}


def attach(cfg):
    if not re.fullmatch("[a-z]{1,24}", cfg["prefix"]):
        raise ValueError("invalid alias prefix")
    call, raw = Session.call, SessionBrain.raw
    prefix = cfg["prefix"] + "-nav "

    def eligible(session):
        return not session.local and session.mode == "background" and session.target_app == cfg["app"]

    async def observe(session, op, **args):
        result = await call(session, op, **args)
        if op == "observe" and eligible(session):
            session.brief_table = None
            frame = session.ring.newest()
            if frame and frame.seq == result["seq"]:
                table = await session.elements.wait_for(frame.seq, frame.width, frame.height)
                if table and table.frame_seq == frame.seq:
                    session.brief_table = table
                    result[cfg["prefix"] + "_navigation"] = list(controls(table, cfg))
        return result

    async def dispatch(brain, lines):
        if any(line.startswith(prefix) for line in lines):
            session = brain.executor.s
            table = getattr(session, "brief_table", None)
            session.brief_table = None
            frame = session.ring.newest()
            if (len(lines) != 1 or not eligible(session) or not frame or not table
                    or table is not session.elements.latest or not table.fits(frame.width, frame.height)
                    or table.frame_seq != frame.seq):
                raise ValueError("stale or invalid navigation request")
            n = controls(table, cfg).get(lines[0])
            if n is None:
                raise ValueError("missing or ambiguous control")
            lines = [f"press #{n}"]
        return await raw(brain, lines)

    # Only this dedicated server process is extended. The original raw
    # dispatcher and the client's fresh element validation remain mandatory.
    Session.call, SessionBrain.raw = observe, dispatch


if __name__ == "__main__":
    config = json.loads(Path(__file__).with_name("settings.json").read_text(encoding="utf-8-sig"))
    if config.get("enabled") is True:
        attach(config)
    runpy.run_module("freefall.cli", run_name="__main__")
