"""Apply persistent editorial links to native/manual publications and historical posts.
Idempotent; keep editorial text, source links, media, credits and publication metadata.
"""
import os,logging,time,hashlib
from datetime import datetime,timezone
import sync as C
import editorial_links as E

def list_posts():
    by_id={};offset=0
    while True:
        rows=C.api("GET","blog/v3/posts?paging.limit=100&paging.offset="+str(offset)+"&fieldsets=URL").get("posts",[])
        fresh=[p for p in rows if p.get("id") and p["id"] not in by_id]
        by_id.update((p["id"],p) for p in fresh)
        if len(rows)<100 or not fresh:break
        offset+=len(rows)
    return list(by_id.values())

def repair(p,index):
    pid=p["id"]
    live=C.api("GET","blog/v3/posts/"+pid+"?fieldsets=RICH_CONTENT")["post"]
    if live.get("hasUnpublishedChanges") is not False:return "preservado",0
    old=live.get("richContent",{}).get("nodes",[])
    if not old:return "preservado",0
    updated,count=E.enrich(old,live.get("title",""),index,live.get("slug",""),live.get("firstPublishedDate",""))
    if not count:return "sem mudanças",0
    # Read the editable copy immediately before writing. Do not publish pending edits.
    draft=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
    rich=draft.get("richContent") or {}
    if draft.get("status")!="PUBLISHED" or draft.get("hasUnpublishedChanges") is not False or rich.get("nodes")!=old:
        return "preservado",0
    if not os.environ.get("ENABLE_PUBLISH")=="true":return "teste",count
    C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"richContent":{**rich,"nodes":updated}},"action":"UPDATE_PUBLICATION"})
    after=C.verify_body(pid,updated)
    if any(after.get(k)!=live.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds","media")):
        raise RuntimeError("Metadados divergentes; conferir publicação")
    if E.editorial_links(updated)-E.editorial_links(after.get("richContent",{}).get("nodes",[])):
        raise RuntimeError("Marcações não confirmadas")
    return "corrigido",count

def main():
    posts=list_posts();index=E.archive_index(posts);start=time.monotonic()
    # Recent native and imported articles first; rotate historical posts across
    # forty-eight time buckets. This bounds requests, not links per article.
    slot=int(datetime.now(timezone.utc).timestamp()//600)%48
    posts.sort(key=lambda p:p.get("firstPublishedDate",""),reverse=True)
    latest=posts[:30]
    history=[p for p in posts[30:] if int(hashlib.sha256(p["id"].encode()).hexdigest()[:8],16)%48==slot]
    done=links=errors=0
    for p in latest+history:
        if time.monotonic()-start>390:break
        try:
            status,count=repair(p,index)
            if status=="corrigido":
                done+=1;links+=count;logging.info("HIPERLINKS_HISTORICO | %d | %s | %s",count,p["id"],p["title"])
        except Exception as e:
            errors+=1;logging.warning("HIPERLINKS_PENDENTE | %s | %s",p["id"],str(e)[:160])
    logging.info("HIPERLINKS_REPARO | acervo=%d lote=%d posts=%d links=%d erros=%d",len(posts),len(latest)+len(history),done,links,errors)

if __name__=="__main__":main()
