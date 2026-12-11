"""Publish only explicitly reviewed authorial Wix drafts, with unique covers."""
import os,json
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from cover_guard import assert_ready
import sync as C
from credits_format import normalize as normalize_credits
MARK="Apuração editorial: pronto para publicação"
# Agenda editorial explicitamente solicitada para 11/12/2026, horários UTC.
SCHEDULED_BATCH={
    "e9fb2421-4506-4c45-bb2d-bbb965c511ab": "2026-12-11T21:15:00Z",
    "2273093e-d486-420f-b9c5-effbbf801c1e": "2026-12-11T22:30:00Z",
    "f362e6d8-69a6-4523-b81b-0870a89323ec": "2026-12-12T00:00:00Z",
}
AUTHOR="9999c9e1-00bd-440a-9ea3-c16a425cce31"
def instant(value):
    return datetime.fromisoformat(value.replace("Z","+00:00"))

def next_publishnews_slot(now,occupied):
    """Choose a free half-hour slot in the Recife editorial day."""
    local=now.astimezone(ZoneInfo("America/Recife"))
    candidate=(local+timedelta(minutes=30)).replace(second=0,microsecond=0)
    candidate+=timedelta(minutes=(-candidate.minute)%30)
    for _ in range(336):
        if 7<=candidate.hour<22 and all(abs(candidate-instant(t))>=timedelta(minutes=30) for t in occupied):
            return candidate.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
        candidate+=timedelta(minutes=30)
    raise ValueError("no free editorial slot in next seven days")

def credit_blocks(nodes):
    """Read both the existing paragraph credits and the site's credit tables."""
    for node in nodes:
        if node.get("type")=="TABLE":
            yield from node.get("nodes",[])
        else:
            yield node

def reviewed_nodes(draft,live_ids,*,scheduled_approval=False):
    # A reviewed queue may publish new drafts only. Never publish a live post's
    # unrelated pending changes or republish old material because of a marker.
    if draft["id"] in live_ids or draft.get("status")=="SCHEDULED":return None
    if str(draft.get("slug") or draft.get("seoSlug") or "").startswith("alepe-api-"):return None
    nodes=draft.get("richContent",{}).get("nodes",[])
    if not scheduled_approval and not any(C.plain_node(n)==MARK for n in nodes):return None
    nodes=normalize_credits(nodes)
    blocks=list(credit_blocks(nodes))
    text=[C.plain_node(n) for n in blocks]
    if (C.CREDITS_HEADING not in text or not C.original_source(blocks)
            or not any(t.startswith("Imagem de capa: ") for t in text)
            or not C.cover_id(draft)):
        raise ValueError("missing credits/source/cover")
    # The review marker controls the queue; it is not article content.
    return [n for n in nodes if C.plain_node(n)!=MARK]

def main(only_publishnews=False):
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publication disabled")
    live={p["id"]:p for p in C.pages("blog/v3/posts/query","posts",("RICH_CONTENT",))}
    drafts=list(C.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    occupied=[d["scheduledPublishDate"] for d in drafts if d.get("status")=="SCHEDULED" and d.get("scheduledPublishDate")]
    occupied.extend(t for t in SCHEDULED_BATCH.values() if instant(t)>datetime.now(timezone.utc))
    published=0;scheduled=0
    for d in drafts:
        if published+scheduled>=20:break
        if only_publishnews and not str(d.get("slug") or d.get("seoSlug") or "").startswith("publishnews-autoral-"):continue
        pid=d["id"]
        try:
            date=SCHEDULED_BATCH.get(pid)
            if date and (pid in live or d.get("status")=="SCHEDULED"):
                continue
            if date and (instant(date)<=datetime.now(timezone.utc) or d.get("memberId")!=AUTHOR or d.get("status")!="UNPUBLISHED"):
                print("EDITORIAL SCHEDULE DEFERRED",pid,"date/author/status mismatch",flush=True);continue
            nodes=reviewed_nodes(d,live,scheduled_approval=bool(date))
            if nodes is None:continue
            slug=str(d.get("slug") or d.get("seoSlug") or "")
            if not date and slug.startswith("publishnews-autoral-"):
                if d.get("memberId")!=AUTHOR or d.get("status")!="UNPUBLISHED":
                    print("EDITORIAL SCHEDULE DEFERRED",pid,"author/status mismatch",flush=True);continue
                date=next_publishnews_slot(datetime.now(timezone.utc),occupied)
            payload={"id":pid,"memberId":d["memberId"],"richContent":{**d["richContent"],"nodes":nodes},"media":d["media"]}
            if date:
                assert_ready(C,C.cover_id(d))
                C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":payload,"action":"UPDATE_SCHEDULE","scheduledPublishDate":date})
                p=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
                if p.get("status")!="SCHEDULED" or instant(p.get("scheduledPublishDate",""))!=instant(date) or C.cover_id(p)!=C.cover_id(d) or any(p.get(k)!=d.get(k) for k in ("title","memberId","categoryIds")):
                    raise RuntimeError("schedule metadata mismatch")
                if [C.plain_node(n) for n in p.get("richContent",{}).get("nodes",[])]!=[C.plain_node(n) for n in nodes]:
                    raise RuntimeError("scheduled body mismatch")
                occupied.append(date)
                scheduled+=1;print("EDITORIAL SCHEDULE VERIFIED",pid,date,flush=True)
                continue
            C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            p=C.verify_body(pid,nodes)
            if C.cover_id(p)!=C.cover_id(d):raise RuntimeError("cover mismatch")
            if any(p.get(k)!=d.get(k) for k in ("title","memberId","categoryIds")):
                raise RuntimeError("publication metadata mismatch")
            published+=1;print("EDITORIAL READY VERIFIED",pid,p.get("slug"),flush=True)
        except Exception as e:
            print("EDITORIAL READY DEFERRED",pid,str(e)[:160],flush=True)
            if isinstance(e,RuntimeError):raise
            if "Auditoria de capas" in str(e):break
    print("EDITORIAL READY SUMMARY",published,flush=True)
    print("EDITORIAL SCHEDULE SUMMARY",scheduled,flush=True)
if __name__=="__main__":main()
