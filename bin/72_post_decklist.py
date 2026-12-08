#!/usr/bin/env python3
"""Stage 7.2: post the original English decklist as a comment, then pin it.

Usage: python bin/72_post_decklist.py <video_id>

Reads data/jobs/<id>/meta.json for the decklist block and upload_result.json
for aid. Writes decklist_comment.json with the rpid, then pins the comment so
people asking "求卡表" see it first.
"""
import asyncio, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import job_dir, log, ROOT
from bilibili_api import Credential
from bilibili_api.comment import Comment, send_comment, CommentResourceType

COOKIE = ROOT / "config" / "bili_cookies.json"


def cred():
    c = json.loads(COOKIE.read_text(encoding="utf-8"))
    return Credential(
        sessdata=c.get("SESSDATA") or c.get("sessdata"),
        bili_jct=c.get("bili_jct", ""),
        buvid3=c.get("buvid3", ""),
        buvid4=c.get("buvid4", ""),
        dedeuserid=c.get("DedeUserID") or c.get("dedeuserid", ""),
        ac_time_value=c.get("ac_time_value", ""),
    )


def decklist_text(video_id):
    d = job_dir(video_id)
    # 1) explicit decklist.txt wins (for videos whose description has no list)
    p = d / "decklist.txt"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    m = re.search(r"(Pok[eé]mon:.*?Total Cards:\s*\d+)", meta.get("description") or "", re.S)
    return m.group(1).strip() if m else None


async def main(video_id):
    d = job_dir(video_id)
    up = json.loads((d / "upload_result.json").read_text(encoding="utf-8"))
    aid = int(up["aid"])
    body = decklist_text(video_id)
    if not body:
        raise SystemExit("没有卡表：meta.json 里没有牌表块，也没有 decklist.txt")

    text = "原视频简介的卡表，可直接复制到 PTCG Live 导入：\n\n" + body
    c = cred()

    cache = d / "decklist_comment.json"
    if cache.exists():
        rpid = json.loads(cache.read_text(encoding="utf-8"))["rpid"]
        log(f"[decklist] 复用已有评论 rpid={rpid}")
    else:
        r = await send_comment(text=text, oid=aid, type_=CommentResourceType.VIDEO, credential=c)
        rpid = int(r["rpid"])
        cache.write_text(json.dumps({"rpid": rpid, "aid": aid}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
        log(f"[decklist] 评论已发 rpid={rpid}")

    try:
        obj = Comment(oid=aid, type_=CommentResourceType.VIDEO, rpid=rpid, credential=c)
        await obj.pin(True)
        log(f"[decklist] 已置顶 rpid={rpid}")
    except Exception as e:
        log(f"[decklist] 置顶失败（评论仍在）: {e}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
