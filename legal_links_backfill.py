"""Retroactive legal-only review in batches of at most 1,000 distinct publications.
Never rewrite original prose or metadata. Skip pending editorial edits.
"""
import json,logging,os,collections,concurrent.futures,sys
from pathlib import Path
import sync as C
import legal_links as L
from editorial_links_repair import list_posts

def marked_spans(nodes):
    # Compare contiguous runs because the Wix editor can merge adjacent equal-format TEXT leaves.
    out=[]
    def walk(n):
        children=n.get("nodes",[])
        if children and all(c.get("type")=="TEXT" for c in children):
            pos=0;last=None
            for c in children:
                v=L.text(c);ds=c.get("textData",{}).get("decorations",[])
                url=L.link_of(ds)
                if L.document(url) and L.editorial(ds):
                    target=next((d.get("linkData",{}).get("link",{}).get("target") for d in ds if d.get("type")=="LINK"),None)
                    if last and last[1]==pos and last[2:]==(url,target):last=(last[0],pos+len(v),url,target);out[-1]=last
                    else:last=(pos,pos+len(v),url,target);out.append(last)
                else:last=None
                pos+=len(v)
        else:
            for c in children:walk(c)
    for n in nodes:walk(n)
    return collections.Counter(out)

def repair(p):
    pid=p["id"]
    try:
        live=C.api("GET","blog/v3/posts/"+pid+"?fieldsets=RICH_CONTENT")["post"]
        if live.get("hasUnpublishedChanges") is not False:return {"id":pid,"status":"preservado","links":0,"pendencias":0}
        old=live.get("richContent",{}).get("nodes",[])
        if not old:return {"id":pid,"status":"sem conteúdo","links":0,"pendencias":0}
        from gazette_links import enrich as gazette_enrich
        gazetted,gazette_count=gazette_enrich(old,live.get("title",""),live.get("slug",""),live.get("firstPublishedDate",""))
        updated,count,unresolved=L.enrich_legal(gazetted,live.get("title",""),live.get("slug",""))
        count+=gazette_count
        if not count:return {"id":pid,"status":"sem alterações","links":0,"pendencias":unresolved}
        draft=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
        rich=draft.get("richContent") or {}
        if draft.get("status")!="PUBLISHED" or draft.get("hasUnpublishedChanges") is not False or rich.get("nodes")!=old:
            return {"id":pid,"status":"preservado","links":0,"pendencias":unresolved}
        if os.environ.get("ENABLE_PUBLISH")!="true":return {"id":pid,"status":"teste","links":count,"pendencias":unresolved}
        C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"richContent":{**rich,"nodes":updated}},"action":"UPDATE_PUBLISH"})
        after=C.api("GET","blog/v3/posts/"+pid+"?fieldsets=RICH_CONTENT")["post"]
        saved=after.get("richContent",{}).get("nodes",[])
        if [L.text(n) for n in saved]!=[L.text(n) for n in old]:raise RuntimeError("Texto editorial divergente")
        if C.audio_links(saved)!=C.audio_links(old):raise RuntimeError("Áudio divergente")
        def images(ns):return [n.get("imageData",{}) for n in ns if n.get("type")=="IMAGE"]
        if images(saved)!=images(old):raise RuntimeError("Fotografias divergentes")
        if any(after.get(k)!=live.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds","media")):raise RuntimeError("Metadados divergentes")
        expected=marked_spans(updated);actual=marked_spans(saved)
        if expected-actual:raise RuntimeError("Marcações jurídicas não confirmadas")
        return {"id":pid,"status":"corrigido","links":count,"pendencias":unresolved,"documentos":sum(actual.values())}
    except Exception as e:
        return {"id":pid,"status":"erro","links":0,"pendencias":0,"erro":str(e)[:200]}

def main():
    posts=list_posts()
    posts.sort(key=lambda p:(p.get("firstPublishedDate",""),p["id"]),reverse=True)
    # Snapshot all IDs once to avoid offsets shifting when new posts arrive.
    snapshot=[{"id":p["id"],"firstPublishedDate":p.get("firstPublishedDate","")} for p in posts]
    base=Path(os.environ.get("RUNNER_TEMP","."))/"legal-batches";base.mkdir(parents=True,exist_ok=True)
    (base/"snapshot.json").write_text(json.dumps(snapshot,ensure_ascii=False),encoding="utf-8")
    print("JURIDICO_ACERVO |",len(snapshot),flush=True)
    for start in range(0,len(snapshot),1000):
        batch=snapshot[start:start+1000];number=start//1000+1
        print("JURIDICO_LOTE_INICIO | lote=%d registros=%d"%(number,len(batch)),flush=True)
        results=[]
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            futures={pool.submit(repair,p):p["id"] for p in batch}
            for f in concurrent.futures.as_completed(futures):
                r=f.result();results.append(r)
                if r["status"] in ("corrigido","erro"):print("JURIDICO_POST | "+json.dumps(r,ensure_ascii=False),flush=True)
                if len(results)%100==0:print("JURIDICO_PROGRESSO | lote=%d lidos=%d"%(number,len(results)),flush=True)
        (base/("lote-%02d.json"%number)).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
        status=collections.Counter(r["status"] for r in results)
        print("JURIDICO_LOTE_FIM | lote=%d examinados=%d corrigidos=%d links=%d pendencias=%d erros=%d preservados=%d"%(number,len(results),status["corrigido"],sum(r["links"] for r in results),sum(r["pendencias"] for r in results),status["erro"],status["preservado"]),flush=True)
if __name__=="__main__":main()
