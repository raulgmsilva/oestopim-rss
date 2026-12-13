"""Read-only diagnostics for Senate special formats. No Wix writes."""
import os
import json
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
os.environ["WIX_API_KEY"]="read-only-probe-no-real-token"
import sync
from types import SimpleNamespace
def deny(*args,**kwargs):
    raise AssertionError("Wix access disabled in source probe")
sync.api=deny
SRC="Agência Senado"
ROOT="https://www12.senado.leg.br/noticias/"
SELECTOR=next(f[3] for f in sync.FEEDS if f[1]==SRC)
PAGES=[
("infomaterias/2026/12/o-brasil-esta-pronto-para-o-super-el-nino","O Brasil está pronto para o \"Super El Niño\"?"),
("audios/2026/12/sessao-especial-requerida-por-izalci-homenageia-auditores-independentes","Sessão especial, requerida por Izalci, homenageia auditores independentes"),
("audios/2026/12/debatedores-na-cdh-consumo-de-pornografia-e-problema-de-saude-publica","Debatedores na CDH: consumo de pornografia é problema de saúde pública"),
("audios/2026/12/bancos-e-presidios-podem-ter-de-manter-planos-contra-o-novo-cangaco","Bancos e presídios podem ter de manter planos contra o novo cangaço"),
("infomaterias/2026/12/senado-define-aliquota-da-cbs","Senado define alíquota da CBS"),
("audios/2026/12/projeto-libera-credito-rural-para-usinas-solares-de-cooperativas","Projeto libera crédito rural para usinas solares de cooperativas"),
]
def probe(item):
    path,title=item
    url=ROOT+path
    response=sync.download(url)
    if urlsplit(response.url).hostname!="www12.senado.leg.br":raise ValueError("Unexpected source")
    soup=BeautifulSoup(response.content,"html.parser")
    result={"url":url,"headings":[],"credits":[],"images":[],"related":[]}
    def tag_info(t):
        return {"tag":t.name,"id":t.get("id"),"class":t.get("class"),"p":len(t.select("p")),"nav":bool(t.find(["nav","footer"]))}
    for h in soup.select("h1,h2,h3"):
        if sync.norm(h.get_text(" ",strip=True))==sync.norm(title):
            result["headings"].append([tag_info(x) for x in [h,*list(h.parents)[:6]]])
    for t in soup.select("p,div,span,li"):
        val=t.get_text(" ",strip=True)
        if val.lower().startswith(("reportagem:","foto de capa:")) and len(val)<200:
            result["credits"].append({"text":val,"ancestors":[tag_info(x) for x in [t,*list(t.parents)[:6]]]})
    for img in soup.select("img"):
        raw=img.get("src") or img.get("data-src") or ""
        if not raw or any(x in raw.lower() for x in ("logo","placeholder","sprite","favicon")):continue
        parent=img.parent
        result["images"].append({"src":urljoin(url,raw),"class":img.get("class"),"credito":img.get("credito"),"parent":tag_info(parent),"parent_credit":parent.get("credito")})
    result["images"]=result["images"][:25]
    try:
        body,author=sync.infomateria_inline_body(soup,title)
        result["inline"]={"found":body is not None,"author":author,"paragraphs":len(body.select("p")) if body else 0}
        result["original"]=sync.original_photo_candidates(soup,body or soup.select_one(SELECTOR),SRC,response.url)
        e=SimpleNamespace(title=title,link=url,get=lambda key,default=None:default)
        try:
            blocks,author,cover,caption,sub,audio,required,portrait=sync.extract(e,SRC,SELECTOR)
            result["extract"]={"ok":True,"blocks":len(blocks),"author":author,"cover":cover,"credit":caption,"audio_count":len(audio),"image_blocks":sum(1 for b in blocks if b[0]=="image"),"credits": [b[1:] for b in blocks if b[0]=="credit"]}
        except Exception as ex:
            result["extract"]={"ok":False,"error":str(ex)}
        for agency,pattern,urls in sync.RELATED_COVER_RULES:
            if agency!=SRC or not sync.re.search(pattern,sync.norm(title)):continue
            for related in urls:
                try:
                    candidates=sync.related_cover_candidates(SRC,related)
                    result["related"].append({"url":related,"candidates":candidates})
                except Exception as ex:
                    result["related"].append({"url":related,"error":str(ex)})
    except Exception as ex:
        result["error"]=str(ex)
    print("SOURCE PROBE "+json.dumps(result,ensure_ascii=False),flush=True)
if __name__=="__main__":
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(probe,item) for item in PAGES]:
            try:future.result()
            except Exception as ex:print("SOURCE PROBE ERROR "+str(ex),flush=True)
