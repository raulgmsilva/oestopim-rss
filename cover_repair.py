"""Repair exact duplicated cover IDs without changing editorial body or URL.
Leave every failed or non-pertinent candidate in review. Never replace a
manually edited unpublished draft. ALEPE articles are revised via their own queue.
"""
import json,re,time,os
from pathlib import Path
import sync as C
from cover_guard import archive
BROKEN="9999c9_4f3e14a17f214a8c8bf31ad12d77cad9~mv2.avif"
BROKEN_POST="757fb388-65f1-4cc6-be49-8983600e5c24"
def repair(p):
    pid=p["id"]
    if p.get("hasUnpublishedChanges") is not False:raise ValueError("unpublished editorial changes")
    old=C.cover_id(p)
    d=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
    if C.cover_id(d)!=old:raise ValueError("draft cover changed")
    if pid==BROKEN_POST and old==BROKEN:
        u,credit,_=C.commons_image("Bloodbags.jpg","Bolsas de sangue coletado em doação; fotografia ilustrativa, não retrata a pessoa mencionada na notícia")
    else:u,credit,_=C.search_commons(p["title"])
    new=C.media(u,"IMAGE")
    if new["id"]==old:raise ValueError("same original cover")
    rich=d["richContent"];nodes=list(rich["nodes"])
    idx=next((i for i,n in enumerate(nodes) if C.plain_node(n).startswith(("Imagem de capa:","Crédito da imagem:"))),None)
    if idx is not None:nodes[idx]=C.para("Imagem de capa: "+credit)
    else:
        if not any(C.plain_node(n)==C.CREDITS_HEADING for n in nodes):nodes.append(C.para(C.CREDITS_HEADING))
        nodes.append(C.para("Imagem de capa: "+credit))
    # Rebuild archive for each successful replacement because previous cover
    # references may have been removed, including the inaccessible AVIF.
    C._cover_guard=None
    C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"memberId":d["memberId"],"richContent":{**rich,"nodes":nodes},"media":{"wixMedia":{"image":{"id":new["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLISH"})
    saved=C.verify_body(pid,nodes)
    if C.cover_id(saved)!=new["id"] or saved.get("slug")!=p.get("slug"):raise RuntimeError("cover repair mismatch")
    return {"id":pid,"slug":p.get("slug"),"old":old,"new":new["id"]}
def main():
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publishing disabled")
    allposts=list(C.pages("blog/v3/posts/query","posts"))
    groups={}
    for p in allposts:
        mid=C.cover_id(p)
        if mid:groups.setdefault(mid,[]).append(p)
    queue=[]
    for mid,ps in groups.items():
        ps.sort(key=lambda p:str(p.get("firstPublishedDate") or ""))
        if mid==BROKEN:queue.extend(ps)
        elif len(ps)>1:queue.extend(ps[1:])
    queue.sort(key=lambda p:(p["id"]!=BROKEN_POST,not str(p.get("slug","")).startswith("alepe-api-"),str(p.get("firstPublishedDate",""))))
    ok=[];pending=[];start=time.monotonic()
    for p in queue:
        if len(ok)>=12 or time.monotonic()-start>420:break
        # The ALEPE editorial queue will replace both text and cover in place.
        if str(p.get("slug","")).startswith("alepe-api-"):
            pending.append({"id":p["id"],"reason":"pending full legislative rewrite"});continue
        try:
            result=repair(p);ok.append(result);print("UNIQUE COVER REPAIRED",json.dumps(result),flush=True)
        except Exception as e:
            pending.append({"id":p["id"],"reason":str(e)[:160]});print("UNIQUE COVER DEFERRED",p["id"],str(e)[:160],flush=True)
            if p["id"]==BROKEN_POST or isinstance(e,RuntimeError) or "Auditoria de capas" in str(e):break
    print("COVER REPAIR SUMMARY",json.dumps({"initialCandidates":len(queue),"repaired":len(ok),"pending":len(queue)-len(ok)}),flush=True)
    Path("cover-repair-report.json").write_text(json.dumps({"repaired":ok,"pending":pending},ensure_ascii=False,indent=2))
if __name__=="__main__":main()
