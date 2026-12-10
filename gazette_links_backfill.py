"""Scan the entire published archive once; update only gazette mentions."""
import concurrent.futures,collections,os,json
import sync as C
import gazette_links as G
from legal_links_backfill import marked_spans

def get(pid,draft=False):
    key="draftPost" if draft else "post"
    return C.api("GET","blog/v3/"+("draft-posts/" if draft else "posts/")+pid+"?fieldsets=RICH_CONTENT")[key]

def repair(p):
    pid=p["id"]
    try:
        live=get(pid)
        old=live.get("richContent",{}).get("nodes",[])
        if live.get("hasUnpublishedChanges") is not False:return {"id":pid,"status":"preservado","links":0}
        new,n=G.enrich(old,live.get("title",""),live.get("slug",""),live.get("firstPublishedDate",""))
        if not n:return {"id":pid,"status":"sem alteração","links":0}
        d=get(pid,True);rich=d.get("richContent",{})
        if d.get("status")!="PUBLISHED" or d.get("hasUnpublishedChanges") is not False or rich.get("nodes")!=old:
            return {"id":pid,"status":"preservado","links":0}
        if os.environ.get("ENABLE_PUBLISH")!="true":return {"id":pid,"status":"teste","links":n}
        C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"richContent":{**rich,"nodes":new}},"action":"UPDATE_PUBLICATION"})
        after=get(pid);saved=after.get("richContent",{}).get("nodes",[])
        if [G.text(x) for x in saved]!=[G.text(x) for x in old]:raise ValueError("Texto divergente")
        if any(after.get(k)!=live.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds","media")):raise ValueError("Metadados divergentes")
        if C.audio_links(saved)!=C.audio_links(old):raise ValueError("Áudio divergente")
        def media(ns):return [n for n in ns if n.get("type") in ("IMAGE","GALLERY","VIDEO","AUDIO")]
        if media(saved)!=media(old):raise ValueError("Mídia divergente")
        if marked_spans(new)-marked_spans(saved):raise ValueError("Marcações não confirmadas")
        urls=set()
        def visit(n):
            u=G.link(n.get("textData",{}).get("decorations",[]))
            if G.official_gazette_url(u):urls.add(u)
            for c in n.get("nodes",[]):visit(c)
        for x in saved:visit(x)
        return {"id":pid,"title":after["title"],"status":"corrigido","links":n,"urls":sorted(urls)}
    except Exception as e:return {"id":pid,"status":"erro","links":0,"error":str(e)[:200]}

def main():
    seen=set();candidates=[];offset=0
    while True:
        rows=C.api("GET","blog/v3/posts?paging.limit=100&paging.offset="+str(offset)+"&fieldsets=RICH_CONTENT").get("posts",[])
        fresh=[p for p in rows if p.get("id") not in seen]
        for p in fresh:
            seen.add(p["id"]);whole="\n".join(G.text(n) for n in p.get("richContent",{}).get("nodes",[]))
            if G.FULL.search(whole) or G.ACR.search(whole):candidates.append({"id":p["id"]})
        if len(rows)<100 or not fresh:break
        offset+=len(rows)
    print("DIARIO_ACERVO | examinados=%d candidatos=%d"%(len(seen),len(candidates)),flush=True)
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(repair,candidates):
            results.append(r);print("DIARIO_POST | "+json.dumps(r,ensure_ascii=False),flush=True)
    st=collections.Counter(r["status"] for r in results)
    print("DIARIO_FIM | examinados=%d candidatos=%d corrigidos=%d links=%d sem_alteracao=%d preservados=%d erros=%d"%(len(seen),len(candidates),st["corrigido"],sum(r["links"] for r in results if r["status"]=="corrigido"),st["sem alteração"],st["preservado"],st["erro"]),flush=True)
if __name__=="__main__":main()
