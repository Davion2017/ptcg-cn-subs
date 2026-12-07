#!/usr/bin/env python3
"""Invariants for the 繁中 Mega-era index and its 简中 fallback.

Run: .venv/bin/python tests/test_mega_tw.py
No pytest dependency — plain asserts so it runs anywhere the venv does.
"""
import json, sys, importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import chs
import build_mega_tw_index as builder

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def main():
    print("index file")
    index = json.loads((ROOT / "data/chs/mega_tw_index.json").read_text(encoding="utf-8"))
    cards = index["cards"]
    check("300 cards", len(cards) == 300, f"got {len(cards)}")

    per_set = {}
    for k, v in cards.items():
        per_set[v["set"]] = per_set.get(v["set"], 0) + 1
    check("M1L 92", per_set.get("M1L") == 92, str(per_set))
    check("M1S 92", per_set.get("M1S") == 92, str(per_set))
    check("M2 116", per_set.get("M2") == 116, str(per_set))

    check("every card has a TW name",
          all(v.get("tw") for v in cards.values()))
    check("every card has a chs guess",
          all(v.get("chs") for v in cards.values()))
    check("no chs guess marked official",
          all(v.get("chs_official") is False for v in cards.values()))
    check("collector numbers unique per set",
          len({(v["set"], v["number"]) for v in cards.values()}) == len(cards))

    print("traditional -> simplified")
    samples = {
        "超級妙蛙花ex": "超级妙蛙花ex",
        "超級噴火龍Xex": "超级喷火龙Xex",
        "莉莉艾的決意": "莉莉艾的决意",
        "馬志士的交易": "马志士的交易",
        "冒險包包": "冒险包包",
    }
    for tw, want in samples.items():
        got = builder.to_chs(tw)
        check(f"{tw} -> {want}", got == want, f"got {got}")
    check("no traditional 超級 left in the index",
          not any("超級" in v["chs"] for v in cards.values()))

    print("pipeline integration")
    idx = chs.load()
    check("mega_en loaded", len(idx.get("mega_en") or {}) > 0)

    # A Mega-era card resolves through the fallback...
    got = chs.official_name("Mega Venusaur ex", "MEG", "3", idx)
    check("Mega card resolves in MEG", got == "超级妙蛙花ex", f"got {got!r}")

    # ...but an existing 简中 printing beats it even when the English name is
    # shared with a Mega card. This was a real regression: Buddy-Buddy Poffin
    # (TEF 144) was being answered with the M1S wording.
    got = chs.official_name("Buddy-Buddy Poffin", "TEF", "144", idx)
    check("TEF Poffin keeps official name", got != "好友宝芬", f"got {got!r}")

    # A card that 简中 already prints under its own name must not be answered
    # with the Mega-era 繁中 wording just because it also got a MEG reprint.
    got = chs.official_name("Lillie's Determination", "MEG", "119", idx)
    check("MEG Lillie keeps 简中 official name", got == "莉莉艾的决心", f"got {got!r}")

    # Multi-variant species: the dex entry lists 厄诡椪 水井面具 / 础石面具 ...
    # and the "ex" printing of every variant but one used to be dropped.
    got = chs.official_name("Cornerstone Mask Ogerpon ex", "TWM", "112", idx)
    check("mask Ogerpon keeps its ex suffix",
          got == "厄诡椪 础石面具ex", f"got {got!r}")

    print("fallback switch")
    settings_p = ROOT / "config/settings.json"
    original = settings_p.read_text(encoding="utf-8")
    try:
        s = json.loads(original)
        s["chs"] = {"use_mega_fallback": False}
        settings_p.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        chs._cache.clear()
        off = chs.load()
        check("fallback off empties mega_en", len(off.get("mega_en") or {}) == 0)
        check("fallback off leaves Mega card unresolved",
              chs.official_name("Mega Venusaur ex", "MEG", "3", off) is None)
    finally:
        settings_p.write_text(original, encoding="utf-8")
        chs._cache.clear()

    print("overrides")
    ov_p = ROOT / "config/mega_tw_overrides.json"
    check("overrides file exists and parses", isinstance(
        json.loads(ov_p.read_text(encoding="utf-8")), dict))
    original = ov_p.read_text(encoding="utf-8")
    try:
        ov_p.write_text(json.dumps({"Mega Venusaur ex": "超级妙蛙花ex"}, ensure_ascii=False),
                        encoding="utf-8")
        chs._cache.clear()
        idx2 = chs.load()
        rec = (idx2.get("mega_en") or {}).get("mega venusaur ex") or {}
        check("override wins", rec.get("chs") == "超级妙蛙花ex", str(rec))
        check("override marked official", rec.get("official") is True)
    finally:
        ov_p.write_text(original, encoding="utf-8")
        chs._cache.clear()

    print()
    if failures:
        print(f"{len(failures)} FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
