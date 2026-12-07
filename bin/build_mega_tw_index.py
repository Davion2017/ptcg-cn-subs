#!/usr/bin/env python3
"""Build a 繁中 → 英文 → 简中(推测) index for the Mega-era TW sets M1L / M1S / M2.

Why: the Simplified-Chinese official dataset stops at the pre-Mega sets, so the
pipeline cannot name any Mega-era card. The TW site has the cards, just not in
Simplified Chinese. This script scrapes them, pairs each with its English
printing, and derives a *speculative* Simplified name from the official
Traditional one via OpenCC plus a small term table.

Nothing in the chs fields is an official name. Until 简中 prints these sets,
those values are guesses derived from 繁中 and must not be presented as official.

Sources
  https://asia.pokemon-card.com/tw/card-search/list/?expansionCodes=<set>
  https://asia.pokemon-card.com/tw/card-search/detail/<id>/
  https://api.tcgdex.net/v2/ja/sets|cards/<set>   (same collector numbers as TW)
  https://api.tcgdex.net/v2/en/sets|cards/<set>   (English names)

Matching TW -> EN
  TW and JP share collector numbers, but English sets merge two JP sets into one
  (me01 = M1L + M1S) and append alternate-art prints, so position is useless.
    * Pokémon: (dexId, hp, types) is unique per printing -> exact match.
    * Trainer/Energy: card art is identical across languages, so compare a
      16x16 average hash of the illustration window.
    * Repeated TW wording inherits the name resolved for its first printing.

Outputs
  data/chs/mega_tw_index.json
  outputs/mega-卡表繁中对照.md
"""
import json, re, time, hashlib, tempfile, io, urllib.request, html as H
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT_JSON = DATA / "chs" / "mega_tw_index.json"
OUT_MD = ROOT / "outputs" / "mega-卡表繁中对照.md"
CACHE = Path(tempfile.gettempdir()) / "mega_tw_cache"

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

SETS = {
    "M1L": {"en": ["me01"], "product": "擴充包「超級勇氣」"},
    "M1S": {"en": ["me01"], "product": "擴充包「超級交響樂」"},
    "M2": {"en": ["me02"], "product": "擴充包「烈獄狂火X」"},
}
EN_POOL = ["me01", "me02", "me03", "me04", "me05", "me06", "mee", "mep"]

TTYPE = {"物品卡": "Item", "支援者卡": "Supporter", "競技場卡": "Stadium",
         "寶可夢道具": "Tool", "特殊能量卡": "Special"}

# Wording OpenCC alone gets wrong for PTCG. Applied after t2s.
TERMS = [("寶可夢", "宝可梦"), ("超級", "超级"), ("進化", "进化"),
         ("競技場", "竞技场")]
CHARACTERS = {"滿充": "满充"}


def log(msg):
    print(msg, flush=True)


def get(url, timeout=40, retries=3, binary=False):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA,
                              "Accept-Language": "zh-TW,zh;q=0.9"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read() if binary else json.load(r)
        except Exception as e:
            last = e
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def cached(url, kind):
    d = CACHE / kind
    d.mkdir(parents=True, exist_ok=True)
    p = d / hashlib.sha1(url.encode()).hexdigest()
    if p.exists():
        raw = p.read_bytes()
    else:
        raw = get(url, binary=True)
        p.write_bytes(raw)
    return raw if kind != "json" else json.loads(raw)


def clean(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    return re.sub(r"\s+", " ", H.unescape(s)).strip()


# ---------------------------------------------------------------- scraping
def list_ids(code):
    ids, page = [], 1
    while page <= 30:
        url = (f"https://asia.pokemon-card.com/tw/card-search/list/"
               f"?expansionCodes={code}&pageNo={page}")
        h = cached(url, "list").decode("utf-8", "replace")
        found = []
        for m in re.finditer(r'href="/tw/card-search/detail/(\d+)/"', h):
            if m.group(1) not in found:
                found.append(m.group(1))
        if not found:
            break
        ids += found
        page += 1
    return ids


def parse_detail(cid):
    h = cached(f"https://asia.pokemon-card.com/tw/card-search/detail/{cid}/",
               "detail").decode("utf-8", "replace")
    m = re.search(r"<title>(.*?)</title>", h, re.S)
    name = re.sub(r"\s*\|\s*訓練家網站\s*$", "", clean(m.group(1))) if m else ""
    m = re.search(r'class="collectorNumber">\s*([0-9A-Z]+)\s*/\s*(\d+)', h)
    num, total = (m.group(1), m.group(2)) if m else (None, None)
    m = re.search(r"mark/tw[a-z]*_([A-Z0-9]+)_exp", h)
    setcode = m.group(1) if m else None
    m = re.search(r'<span class="evolveMarker">\s*(.*?)\s*</span>', h, re.S)
    stage = clean(m.group(1)) if m else ""
    m = re.search(r"expansionLinkColumn.*?<h3>收錄商品</h3>\s*<a[^>]*>\s*(.*?)\s*</a>",
                  h, re.S)
    product = clean(m.group(1)) if m else ""
    m = re.search(r'<h3 class="commonHeader">\s*(.*?)\s*</h3>', h, re.S)
    header = clean(m.group(1)) if m else ""
    hp = re.search(r'class="hitPoint">HP</span>\s*<span class="number">\s*(\d+)', h)
    skills = []
    for sm in re.finditer(
            r'<p class="skillHeader">\s*<span class="skillName">(.*?)</span>\s*'
            r'<span class="skillCost">(.*?)</span>\s*'
            r'<span class="skillDamage">(.*?)</span>', h, re.S):
        nm = clean(sm.group(1))
        if not nm:
            continue
        kind = "move"
        if nm.startswith("[特性]"):
            kind, nm = "ability", nm[len("[特性]"):].strip()
        skills.append({"name": nm, "kind": kind,
                       "cost": re.findall(r"energy/(\w+)\.png", sm.group(2)),
                       "damage": clean(sm.group(3))})
    return {"id": cid, "set": setcode or "", "number": f"{num}/{total}" if num else None,
            "num": num, "total": total, "name_tw": name, "product": product,
            "stage": stage, "header": header,
            "hp": int(hp.group(1)) if hp else None, "skills": skills}


def scrape():
    rows = []
    for code in SETS:
        ids = list_ids(code)
        with ThreadPoolExecutor(max_workers=8) as ex:
            cards = list(ex.map(parse_detail, ids))
        for c in cards:
            c["listed_set"] = code
        rows += cards
        log(f"  {code}: {len(cards)} cards")
    return rows


# ---------------------------------------------------------------- api data
def api_cards(prefix):
    """{id: card} for every set id starting with one of `prefix`."""
    out = {}
    for sid in prefix:
        try:
            listing = cached(f"https://api.tcgdex.net/v2/{'ja' if sid in SETS else 'en'}"
                             f"/sets/{sid}", "json")
        except Exception as e:
            log(f"  set {sid} failed: {e}")
            continue
        for c in listing.get("cards") or []:
            cid = c.get("id")
            if not cid or cid in out:
                continue
            try:
                out[cid] = cached(f"https://api.tcgdex.net/v2/"
                                  f"{'ja' if sid in SETS else 'en'}/cards/{cid}", "json")
            except Exception:
                pass
    return out


# ---------------------------------------------------------------- art hash
try:
    from PIL import Image as _PILImage
except Exception:
    _PILImage = None


def art_hash(raw):
    if not raw or _PILImage is None:
        return None
    Image = _PILImage
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        g = (im.crop((int(w * .10), int(h * .10), int(w * .90), int(h * .55)))
             .convert("L").resize((16, 16), Image.LANCZOS))
        px = list(g.getdata())
        avg = sum(px) / len(px)
        return [1 if p > avg else 0 for p in px]
    except Exception:
        return None


def art_dist(a, b):
    return sum(1 for x, y in zip(a, b) if x != y)


def hashes(rows, en):
    tw, enh = {}, {}
    if _PILImage is None:
        log("  PIL unavailable -> art matching disabled")
        return tw, enh

    def tw_one(r):
        url = f"https://asia.pokemon-card.com/tw/card-img/tw{int(r['id']):08d}.png"
        try:
            return r["id"], art_hash(get(url, binary=True, timeout=30))
        except Exception:
            return r["id"], None

    def en_one(cid):
        sid, local = cid.split("-", 1)
        try:
            return cid, art_hash(get(f"https://assets.tcgdex.net/en/me/{sid}/{local}"
                                     f"/high.webp", binary=True, timeout=30))
        except Exception:
            return cid, None

    with ThreadPoolExecutor(max_workers=6) as ex:
        tw = {k: v for k, v in ex.map(tw_one, rows) if v}
    with ThreadPoolExecutor(max_workers=10) as ex:
        enh = {k: v for k, v in ex.map(en_one, list(en)) if v}
    log(f"  art hashes: {len(tw)} tw / {len(enh)} en")
    return tw, enh


# ---------------------------------------------------------------- matching
def sig(c):
    return (tuple(c.get("dexId") or []), c.get("hp"),
            tuple(sorted(c.get("types") or [])))


def match(rows, en, ja, tw_art, en_art):
    by_set = {}
    for cid, c in en.items():
        by_set.setdefault(cid.split("-", 1)[0], []).append(c)
    pidx = {}
    for sid, cards in by_set.items():
        idx = {}
        for c in cards:
            if c.get("category") == "Pokemon":
                idx.setdefault(sig(c), []).append(c)
        pidx[sid] = idx

    all_pokemon = [c for c in en.values() if c.get("category") == "Pokemon"]

    for r in rows:
        r["en_id"], r["match"] = None, ""
        parents = [s for s in SETS[r["listed_set"]]["en"] if s in by_set]
        pool = [c for s in parents for c in by_set[s]]

        if r["header"] == "招式" and r["hp"] is not None:
            jp = ja.get(f"{r['listed_set']}-{r['num']}")
            if not jp:
                r["match"] = "unmatched"
                continue
            cands = [c for s in parents for c in (pidx.get(s) or {}).get(sig(jp), [])]
            names = {c["name"] for c in cands}
            if len(names) == 1:
                r["en_id"], r["match"] = cands[0]["id"], "dex+hp"
                continue
            if len(names) > 1:
                r["match"] = "ambiguous"
                continue
            # Promos carry prints the main set dropped (Cottonee, Sneasel...),
            # and a few JP records have no dexId at all (Mega Abomasnow ex).
            fell = [c for c in all_pokemon if sig(c) == sig(jp)]
            names = {c["name"] for c in fell}
            if len(names) == 1:
                r["en_id"], r["match"] = fell[0]["id"], "dex+hp(promo)"
                continue
            if not jp.get("dexId"):
                # no dex to key on -> same hp + types + Mega/ex suffix is unique
                def loose_in(cards):
                    return [c for c in cards
                            if c.get("hp") == jp.get("hp")
                            and sorted(c.get("types") or []) == sorted(jp.get("types") or [])
                            and (c.get("suffix") or "").lower() == (jp.get("suffix") or "").lower()]
                # stay inside the parent sets first: the whole English pool has
                # same-hp/type coincidences from later sets (Mega Greninja ex).
                loose = loose_in(pool) or loose_in(all_pokemon)
                names = {c["name"] for c in loose}
                if len(names) == 1:
                    r["en_id"], r["match"] = loose[0]["id"], "hp+type"
                    continue
            r["match"] = "unmatched"
            continue

        # Trainer / Energy: identical art across languages
        if r["id"] in tw_art:
            ttype = TTYPE.get(r["header"])
            cands = [c for c in pool if c.get("category") != "Pokemon"
                     and (not ttype or c.get("trainerType") == ttype)]
            if not cands and r["header"] == "特殊能量卡":
                # a special energy may live in another English set (me02 holds
                # Ignition Energy only as a secret rare print)
                cands = [c for c in en.values() if c.get("category") == "Energy"]
            scored = sorted((art_dist(tw_art[r["id"]], en_art[c["id"]]), c["id"])
                            for c in cands if c["id"] in en_art)
            if scored:
                best = scored[0]
                second = scored[1][0] if len(scored) > 1 else 999
                if best[0] <= 45 or (best[0] <= 60 and best[0] + 20 <= second):
                    r["en_id"], r["match"] = best[1], f"art+{best[0]}"
                    continue
        r["match"] = "unmatched"

    # A TW wording seen on more than one printing must resolve consistently;
    # the repeats confirm each other rather than being separate guesses.
    tally = {}
    for r in rows:
        if r["en_id"] and r["en_id"] in en:
            tally.setdefault(r["name_tw"], []).append(en[r["en_id"]]["name"])
    agreed = {k: v[0] for k, v in tally.items() if len(set(v)) == 1}
    for r in rows:
        if not r["en_id"] and r["name_tw"] in agreed:
            r["en_id"] = next((cid for cid, c in en.items()
                               if c["name"] == agreed[r["name_tw"]]), None)
            r["match"] = "dup-name" if r["en_id"] else "unmatched"
        elif r["en_id"] and r["name_tw"] in agreed and en[r["en_id"]]["name"] != agreed[r["name_tw"]]:
            r["match"] += "/conflict"
    return rows


# ---------------------------------------------------------------- chinese
CHS_INDEX = DATA / "chs" / "chs_index.json"
# regional prefixes that the 繁中 name carries and the 简中 name keeps
FORMS = ["阿羅拉", "帕底亞", "伽勒爾", "洗翠", "合眾"]

# 简中 official names that the TW wording converts to differently. Only used
# where the species has no dex entry in the 简中 dataset at all.
EXTRA = {"偷兒狐": "狡小狐", "狐大盜": "猾大狐", "毒電嬰": "电音婴",
         "穿著熊": "穿着熊"}


def load_chs():
    """The 简中 index plus its flat official name pool."""
    try:
        idx = json.loads(CHS_INDEX.read_text(encoding="utf-8"))
    except Exception:
        return {}
    pool = set(idx.get("cn_cards") or []) | set(idx.get("cn_moves") or [])
    for names in (idx.get("set_cn") or {}).values():
        pool.update(names)
    idx["_pool"] = pool
    return idx


def official_species(chs, en_card, tw_name):
    """Official 简中 species name for this printing, when the dataset has one.

    The species itself is already official — the 简中 dataset prints these
    Pokémon — only the 超級 prefix is new. Prefer the dex entry; fall back to
    the flat name pool, which covers species whose dex row is missing.
    """
    pool = chs.get("_pool") or set()
    # stem of the TW name with the Mega prefix and the ex suffix stripped
    stem_tw = re.sub(r"^超級", "", tw_name)
    stem_tw = re.sub(r"ex$", "", stem_tw, flags=re.I)
    stem_cn = to_chs(stem_tw).strip()
    for cand in (stem_cn + "ex", stem_cn):
        if cand in pool:
            return re.sub(r"ex$", "", cand, flags=re.I)

    dex = (en_card.get("dexId") or []) if en_card else []
    if not dex:
        return None
    key = str(dex[0])
    base = (chs.get("dex") or {}).get(key, {}).get("zh")
    cands = (chs.get("dex_candidates") or {}).get(key) or []
    if not base and not cands:
        return None
    # regional form: 繁中 says 帕底亞 肯泰羅, so pick the candidate that keeps it
    form = next((f for f in FORMS if f in tw_name), None)
    pool = [c for c in cands if (form in c) == bool(form)] if form else list(cands)
    pool = [c for c in pool if c]
    if not pool:
        pool = [base] if base else []
    if not pool:
        return None
    plain = [p for p in pool if not re.search(r"\s+ex$|ex$", p)]
    name = (plain or pool)[0]
    return name


def to_chs(s):
    try:
        from opencc import OpenCC
        s = OpenCC("t2s").convert(s)
    except Exception:
        pass
    for tw, cn in TERMS:
        s = s.replace(tw, cn)
    for tw, cn in CHARACTERS.items():
        s = s.replace(tw, cn)
    return s


# ---------------------------------------------------------------- outputs
def build_index(rows, en):
    CHS = load_chs()
    cards, names_tw, moves_tw = {}, [], []
    for r in sorted(rows, key=lambda r: (r["listed_set"], r["num"] or "")):
        en_c = en.get(r["en_id"]) if r["en_id"] else None
        chs = to_chs(r["name_tw"])
        species = official_species(CHS, en_c, r["name_tw"]) if en_c else None
        chs_source = "t2s"
        if species:
            mega = r["name_tw"].startswith("超級")
            suffix = "ex" if re.search(r"ex$", r["name_tw"], re.I) else ""
            # keep the 繁中 form prefix that the 简中 dataset stores inside the
            # name itself (帕底亞 肯泰羅 -> 帕底亚 肯泰罗 has no extra prefix)
            sp = to_chs(species)
            chs = (("超级" if mega else "") + sp + suffix).strip()
            chs_source = "official-dex"
        elif r["header"] == "招式" and r["name_tw"] in EXTRA:
            chs = to_chs(EXTRA[r["name_tw"]])
            chs_source = "official-extra"
        entry = {
            "tw": r["name_tw"],
            "set": r["listed_set"],
            "number": r["number"],
            "en": en_c["name"] if en_c else None,
            "chs": chs,
            "chs_official": False,
            "chs_source": chs_source,
            "en_id": r["en_id"],
            "match": r["match"],
            "category": r["header"] or ("Pokémon" if r["hp"] else ""),
            "product": r["product"],
        }
        if r["hp"] is not None:
            entry["hp"] = r["hp"]
        if r["skills"]:
            entry["moves"] = [s["name"] for s in r["skills"]]
            entry["moves_chs"] = [to_chs(s["name"]) for s in r["skills"]]
        cards[f"{r['listed_set']}-{r['num']}"] = entry
        if r["name_tw"] and r["name_tw"] not in names_tw:
            names_tw.append(r["name_tw"])
        for s in r["skills"]:
            if s["name"] and s["name"] not in moves_tw:
                moves_tw.append(s["name"])
    return {
        "_note": ("繁中名稱取自 asia.pokemon-card.com（官方）；chs 欄位為由繁中推算的"
                  "简中推測名，简中正式發售前不可當官方名使用。"),
        "source": "https://asia.pokemon-card.com/tw/card-search/",
        "generated_by": "bin/build_mega_tw_index.py",
        "sets": {k: {"product": v["product"], "count": sum(1 for r in rows if r["listed_set"] == k)}
                 for k, v in SETS.items()},
        "cards": cards,
        "names_tw": names_tw,
        "moves_tw": moves_tw,
        "chs_speculative": True,
    }


def write_md(rows, en, idx):
    lines = [
        "# Mega 系列繁中卡表（M1L / M1S / M2）",
        "",
        "> **繁体中文卡名** 全部来自 [Pokémon 亞洲官方卡牌搜尋](https://asia.pokemon-card.com/tw/card-search/)，是官方内容。",
        "> **英文原名** 取自 [TCGdex](https://api.tcgdex.net/)（英文版印刷），对不上留空。",
        "> **「简中推测名」是机器推测，不是官方名。** 做法是繁转简（OpenCC）+ 术语映射；",
        "> 凡是简中数据集里已经有的宝可梦/道具，优先用官方简中写法做词干。",
        "> 简中正式发售、拿到官方卡表之前，这一列只能内部参考，不能当官方名写进字幕或文案。",
        "",
        "重新生成：`python bin/build_mega_tw_index.py`",
        "",
    ]

    stats = {}
    for code in SETS:
        rs = [r for r in rows if r["listed_set"] == code]
        ok = sum(1 for r in rs if r["en_id"])
        stats[code] = (len(rs), ok)
        lines += [f"## {code} — {SETS[code]['product']}",
                  "",
                  f"{len(rs)} 张，英文对上 {ok} 张。", "",
                  "| 卡号 | 繁中名 | 英文原名 | 简中推测名（非官方） |",
                  "| --- | --- | --- | --- |"]
        for r in sorted(rs, key=lambda r: r["num"] or ""):
            en_c = en.get(r["en_id"]) if r["en_id"] else None
            en_name = en_c["name"] if en_c else ""
            entry = idx["cards"].get(f"{code}-{r['num']}")
            guess = entry["chs"] if entry else to_chs(r["name_tw"])
            lines.append(f"| {r['number'] or ''} | {r['name_tw']} | {en_name} | {guess} |")
        lines.append("")

    total = sum(v[0] for v in stats.values())
    matched = sum(v[1] for v in stats.values())
    sources = {}
    for c in idx["cards"].values():
        sources[c["chs_source"]] = sources.get(c["chs_source"], 0) + 1
    lines += [
        "## 说明",
        "",
        f"- 共 {total} 张，英文对上 {matched} 张（{matched / total * 100:.1f}%）。",
        "- 简中推测名的来源分布："
        + "，".join(f"{k} {v} 张" for k, v in sorted(sources.items())),
        "  - `official-dex`：简中数据集已有该宝可梦，词干用官方写法，只把 `超級` 加在前面 —— 可信度最高。",
        "  - `t2s`：纯繁转简，没有官方词干可对照 —— 需要人工过一遍。",
        "- 英文对不上的卡（如果有）多半是英文数据集还没收录的印张；繁中名仍然准确。",
        "- **这一列全部标为推测（`chs_official: false`）。简中正式发售前不可当官方名使用。**",
        "- 人工确认过的映射填进 `config/mega_tw_overrides.json`，优先级高于本表。",
        "",
    ]
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    log(f"  wrote {OUT_MD.relative_to(ROOT)}")
    return stats


def main(offline=False):
    log("scraping TW card lists + details")
    rows = scrape()
    log(f"  {len(rows)} cards total")
    log("pulling ja/en card data from tcgdex")
    ja = api_cards(list(SETS))
    en = api_cards(EN_POOL)
    log(f"  {len(ja)} ja / {len(en)} en")
    tw_art, en_art = hashes(rows, en)
    log("matching TW -> EN")
    rows = match(rows, en, ja, tw_art, en_art)
    bad = [r for r in rows if not r["en_id"]]
    log(f"  matched {len(rows)-len(bad)}/{len(rows)}")
    for r in bad:
        log(f"   unmatched {r['listed_set']} {r['num']} {r['name_tw']}")
    idx = build_index(rows, en)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"  wrote {OUT_JSON.relative_to(ROOT)} ({len(idx['cards'])} cards)")
    write_md(rows, en, idx)
    return idx


if __name__ == "__main__":
    main()
