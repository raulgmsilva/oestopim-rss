"""Repair exact duplicated cover IDs without changing editorial body or URL.
Leave every failed or non-pertinent candidate in review. Never replace a
manually edited unpublished draft. ALEPE articles are revised via their own queue.
"""
import json,re,time,os
from pathlib import Path
import sync as C
from cover_guard import archive,load,similar
BROKEN="9999c9_4f3e14a17f214a8c8bf31ad12d77cad9~mv2.avif"
BROKEN_POST="757fb388-65f1-4cc6-be49-8983600e5c24"
def repair(p):
    pid=p["id"]
    if p.get("hasUnpublishedChanges") is not False:raise ValueError("unpublished editorial changes")
    old=C.cover_id(p)
    d=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
    if C.cover_id(d)!=old:raise ValueError("draft cover changed")
    if pid==BROKEN_POST and old==BROKEN:
        u="https://d34w7g4gy10iej.cloudfront.net/photos/2306/7890038.jpg"
        credit="Fotografia de arquivo de coleta de sangue na Alemanha, em 17/05/2023; não retrata a pessoa ou campanha de Arcoverde. Foto: Sgt. Alanna Yeutter/Exército dos EUA, domínio público. Fonte: https://www.dvidshub.net/image/7890038."
    else:
        # Prefer the source's actual photo when provenance and authorization
        # are confirmed. Fall back only to a relevant licensed archive photo.
        u=credit=None
        m=re.match(r"agencia-([a-z]+)-([0-9a-f]{14})-",p.get("slug",""))
        if m:
            import hashlib
            from cover_history import SOURCES,original_candidates
            source=C.original_source(d["richContent"]["nodes"])
            if m[1] in SOURCES and source and hashlib.sha256(source.encode()).hexdigest()[:14]==m[2]:
                try:
                    for raw,attribution in original_candidates(m[1],SOURCES[m[1]][0],source,p["title"]):
                        if raw and attribution:u,credit=raw,attribution;break
                except Exception:pass
        if not u:
            # For legislative notes, search the actual proposition subject,
            # not the repetitive institutional title or document number.
            title=p["title"]
            if p.get("slug","").startswith("alepe-api-"):
                lead=[C.plain_node(n) for n in d["richContent"]["nodes"]]
                if "Objeto da proposição, conforme a ementa oficial:" in lead:
                    i=lead.index("Objeto da proposição, conforme a ementa oficial:")
                    if i+1<len(lead):title=lead[i+1][:400]
            u,credit,_=C.search_commons(title)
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
    # Detect matching/near-matching images imported with different Wix IDs.
    idx=load();already={p["id"] for p in queue}
    kept=[]
    for p in sorted(allposts,key=lambda p:str(p.get("firstPublishedDate") or "")):
        mid=C.cover_id(p)
        if not mid or mid not in idx or p["id"] in already:continue
        if any(other!=mid and similar(idx[mid],idx[other]) for other in kept):
            queue.append(p);already.add(p["id"])
        else:kept.append(mid)
    queue.sort(key=lambda p:(p["id"]!=BROKEN_POST,not str(p.get("slug","")).startswith("alepe-api-"),str(p.get("firstPublishedDate",""))))
    ok=[];pending=[];start=time.monotonic()
    for p in queue:
        if len(ok)>=12 or time.monotonic()-start>420:break
        # Repair existing covers immediately; keep independently edited drafts untouched.
        try:
            result=repair(p);ok.append(result);print("UNIQUE COVER REPAIRED",json.dumps(result),flush=True)
        except Exception as e:
            pending.append({"id":p["id"],"reason":str(e)[:160]});print("UNIQUE COVER DEFERRED",p["id"],str(e)[:160],flush=True)
            if isinstance(e,RuntimeError) or "Auditoria de capas" in str(e):break
            if "429" in str(e):break
    print("COVER REPAIR SUMMARY",json.dumps({"initialCandidates":len(queue),"repaired":len(ok),"pending":len(queue)-len(ok)}),flush=True)
    Path("cover-repair-report.json").write_text(json.dumps({"repaired":ok,"pending":pending},ensure_ascii=False,indent=2))
if __name__=="__main__":main()
