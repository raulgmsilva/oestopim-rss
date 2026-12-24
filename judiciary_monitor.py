"""Official public judicial news and transparency discovery; never publishes cases.
DataJud excluded pending clarification of CNJ Portaria 374/2026.
Only metadata of official news and public institutional datasets is retained.
"""
import datetime as dt
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser
from functools import lru_cache
import requests
import feedparser
from bs4 import BeautifulSoup
UA="O Estopim editorial reader/1.0 (https://www.oestopim.com.br)"
NOW=dt.datetime.now(dt.timezone.utc)
FEEDS={
"stj_noticias":"https://res.stj.jus.br/hrestp-c-portalp/RSS.xml",
"stj_pesquisa_pronta":"https://scon.stj.jus.br/SCON/PesquisaProntaFeed",
"stj_teses":"https://scon.stj.jus.br/SCON/JurisprudenciaEmTesesFeed",
"stj_informativo":"https://processo.stj.jus.br/jurisprudencia/externo/InformativoFeed",
"trf5_rss":"https://www4.trf5.jus.br/comunicacao-social/rss",
"tse_rss":"https://www.tse.jus.br/noticias-em-rss"}
CATALOGS={
"stj_dados":"https://dadosabertos.web.stj.jus.br/api/3/action/package_list",
"tse_dados":"https://dadosabertos.tse.jus.br/api/3/action/package_list",
"mppe_dados":"https://dados.mppe.mp.br/api/3/action/package_list"}
TRT6=("compras","licitacoes","dispensa-e-inexigibilidade","convenios-e-congeneres",
"atas-de-registro-de-preco","adesoes-atas-registro-precos","obras","empresas-apenadas","ajuda-de-custo","beneficios",
"demonstracoes-contabeis","diarias-e-passagens","compras-publicas",
"despesas-repasses-e-receitas","acompanhamento-da-execucao-orcamentaria")
PAGES={
"stf":("https://noticias.stf.jus.br/",r"/postsnoticias/[^/]+/?$"),
"stf_informativo":("https://portal.stf.jus.br/textos/verTexto.asp?pagina=Calendario_publicacoes_Informativo&servico=informativoSTF",r"informativo.*(?:\.pdf|\.htm|\.html)(?:$|\?)"),
"stj_portal":("https://www.stj.jus.br/sites/portalp/Comunicacao/Ultimas-noticias",r"/(?:Paginas/)?Comunicacao/Noticias/"),
"tst":("https://www.tst.jus.br/noticias",r"/-/[^/]+"),
"cnj":("https://www.cnj.jus.br/agencia-cnj/",None),
"tse":("https://www.tse.jus.br/administracao/sala-de-imprensa",r"/comunicacao/noticias/20\d\d/"),
"tjpe":("https://portal.tjpe.jus.br/web/portal/comunicacao/ultimas-noticias",r"/-/[^/]+"),
"trf5":("https://www.trf5.jus.br/index.php/noticias",r"leitura-de-noticias|[?&]id="),
"trt6":("https://www.trt6.jus.br/portal/noticias",r"/portal/noticias/"),
"tre_pe":("https://www.tre-pe.jus.br/comunicacao",r"/comunicacao/noticias/20\d\d/"),
"jfpe":("https://www.jfpe.jus.br/",r"leitura-de-noticias"),
"mppe":("https://portal.mppe.mp.br/noticias",r"/w/[^/?]+|/-/[^/]+|/noticias/[^/]+"),
"mppe_home":("https://portal.mppe.mp.br/",r"/w/[^/?]+"),
"mppe_transparencia":("https://transparencia.mppe.mp.br/lista-noticias",r"/-/[^/]+|/noticias/[^/]+"),
"mpf_pe":("https://www.mpf.mp.br/comunicacao/noticias?unidade=prpe",r"/comunicacao/noticias/[^/]+"),
"mpf_pe_colecao":("https://www.mpf.mp.br/o-mpf/unidades/pr-pe/noticias/noticias",r"/noticias/[^/]+"),
}
def official(url):
    p=urlsplit(url)
    return p.scheme=="https" and not p.username and p.port in (None,443) and any((p.hostname or "")==h or (p.hostname or "").endswith("."+h) for h in ("jus.br","mp.br"))
def raw(url,accept):
    if not official(url):raise ValueError("unapproved source")
    with requests.get(url,headers={"User-Agent":UA,"Accept":accept},timeout=(7,15),stream=True,allow_redirects=False) as r:
        if r.is_redirect:return None,urljoin(url,r.headers.get("Location",""))
        if r.status_code!=200:raise ValueError("HTTP "+str(r.status_code)+"; denied or unavailable")
        data=bytearray()
        for b in r.iter_content(65536):
            data.extend(b)
            if len(data)>4_000_000:raise ValueError("response exceeds limit")
        return bytes(data),None
def institution(url):
    p=urlsplit(url)
    return ".".join((p.hostname or "").split(".")[-3:])
@lru_cache(maxsize=64)
def robots(origin):
    try:
        u=origin+"/robots.txt"
        for _ in range(3):
            b,target=raw(u,"text/plain")
            if not target:break
            if not official(target) or institution(target)!=institution(u):raise ValueError("unverified robots redirect")
            u=target
        else:raise ValueError("robots redirect limit")
        p=RobotFileParser();p.parse(b.decode("utf-8",errors="replace").splitlines());return p,None
    except Exception as e:
        if str(e).startswith("HTTP 404;"):return None,None
        # Cache transport errors as well as successful policies to avoid repeated
        # requests to an unavailable host within this run.
        return None,str(e)[:200]
def get(url,accept):
    start=url
    for _ in range(4):
        if not official(url) or institution(start)!=institution(url):raise ValueError("unapproved redirect")
        p=urlsplit(url);rules,error=robots(p.scheme+"://"+p.netloc)
        if error:raise ValueError("robots unavailable: "+error)
        if rules and not rules.can_fetch(UA,url):raise PermissionError("robots restricted")
        data,target=raw(url,accept)
        if not target:return data
        url=target
    raise ValueError("redirect limit")
def clean(s):return " ".join(str(s or "").split())[:220]
def feed(url):
    f=feedparser.parse(get(url,"application/rss+xml, application/xml, text/xml"))
    if not f.entries:raise ValueError("no recognized feed entries")
    rows=[]
    for e in f.entries[:15]:
        u=e.get("link","")
        if not official(u):continue
        date=e.get("published_parsed") or e.get("updated_parsed")
        rows.append({"title":clean(e.get("title")),"url":u,"publishedAt":dt.datetime(*date[:6],tzinfo=dt.timezone.utc).isoformat() if date else None})
    if not rows:raise ValueError("no official links")
    return {"count":len(f.entries),"leads":rows,"scope":"feed metadata; verify article and date"}
def wp_news(url):
    x=json.loads(get(url,"application/json"))
    if not isinstance(x,list):raise ValueError("unexpected official WordPress response")
    rows=[]
    for p in x:
        u=p.get("link","")
        if not official(u):continue
        title=clean(BeautifulSoup(p.get("title",{}).get("rendered",""),"html.parser").get_text(" ",strip=True))
        if not title:continue
        stamp=p.get("date_gmt")
        try:stamp=dt.datetime.fromisoformat(stamp).replace(tzinfo=dt.timezone.utc).isoformat()
        except (ValueError,TypeError):stamp=None
        rows.append({"title":title,"url":u,"publishedAt":stamp})
    if not rows:raise ValueError("no validated institutional headlines")
    return {"count":len(rows),"leads":rows,"scope":"official CNJ news API, headlines and original dates"}
def mppe_news(url):
    x=json.loads(get(url,"application/json"))
    if not isinstance(x.get("items"),list):raise ValueError("MPPE response missing items")
    rows=[]
    for p in x["items"]:
        slug=p.get("friendlyUrlPath","");title=clean(p.get("title",""))
        if p.get("contentStructureId")!=126357 or not re.fullmatch(r"[A-Za-z0-9_%.-]+",slug) or not title:continue
        rows.append({"title":title,"url":"https://portal.mppe.mp.br/w/"+slug,"publishedAt":p.get("datePublished")})
    if not rows:raise ValueError("MPPE no verified public headlines")
    return {"count":len(rows),"leads":rows,"scope":"official Liferay public news structure; first page"}
def mpf_news(url):
    # This is the public, read-only search used by the institution's news page.
    # No authentication, session tokens or private records.
    p=urlsplit(url);rules,error=robots(p.scheme+"://"+p.netloc)
    if error:raise ValueError("robots unavailable: "+error)
    if rules and not rules.can_fetch(UA,url):raise PermissionError("robots restricted")
    query={"query":[{"i":"portal_type","o":"plone.app.querystring.operation.selection.any","v":["News","News Item","Noticia"]},{"i":"review_state","o":"plone.app.querystring.operation.selection.any","v":["published"]},{"i":"unidadesPublicacao","o":"plone.app.querystring.operation.selection.any","v":"prpe"}],"b_size":10,"b_start":0,"sort_on":"effective","sort_order":"descending"}
    with requests.post(url,json=query,headers={"User-Agent":UA,"Accept":"application/json"},timeout=(7,20),allow_redirects=False,stream=True) as r:
        if r.status_code!=200:raise ValueError("HTTP "+str(r.status_code))
        data=bytearray()
        for b in r.iter_content(65536):
            data.extend(b)
            if len(data)>4_000_000:raise ValueError("response too large")
    x=json.loads(data);rows=[]
    for p in x.get("items",[]):
        u=p.get("@id","")
        if not official(u) or p.get("review_state")!="published" or not p.get("title"):continue
        # The filter targets Pernambuco; verify the origin path separately.
        if "/unidades/pr-pe/noticias/" not in urlsplit(u).path:continue
        rows.append({"title":clean(p["title"]),"url":u,"publishedAt":p.get("effective")})
    if not rows:raise ValueError("no published Pernambuco news")
    return {"count":len(rows),"leads":rows,"scope":"official Plone public news search for PRPE; first page"}
def public_list(url):
    x=json.loads(get(url,"application/json"))
    if isinstance(x,dict) and x.get("status")=="OK" and x.get("codigo")==200:
        x=x.get("resultado")
    elif isinstance(x,dict):
        arrays=[x[k] for k in ("data","items","content","resultado") if isinstance(x.get(k),list)]
        if len(arrays)!=1:raise ValueError("unrecognized official response envelope")
        x=arrays[0]
    if not isinstance(x,list):raise ValueError("expected public list")
    if not x or not all(isinstance(r,dict) for r in x):raise ValueError("no verified public records")
    return {"count":len(x),"scope":"official administrative dataset; records not redistributed; consult original endpoint"}
def catalog(url):
    x=json.loads(get(url,"application/json"))
    if x.get("success") is not True or not isinstance(x.get("result"),list):raise ValueError("invalid CKAN response")
    return {"count":len(x["result"]),"scope":"catalog only; inspect individual dataset terms"}
def transparency(url):
    b=get(url,"application/json")
    try:
        x=json.loads(b)
        if isinstance(x,dict):
            lists=[v for v in x.values() if isinstance(v,list)]
            if len(lists)==1:x=lists[0]
        if not isinstance(x,list) or not all(isinstance(r,dict) for r in x):raise ValueError("unexpected TRT6 JSON structure")
        return {"count":len(x),"format":"json","fields":sorted({str(k) for r in x for k in r})[:45],"scope":"first page, counts and field names only; verify original records manually"}
    except (ValueError,UnicodeError):
        # The official documentation specifies XML as the default response.
        # Only parse XML when the public request actually returned it, never
        # retry a denied request with another header.
        import xml.etree.ElementTree as ET
        if b"<!DOCTYPE" in b.upper() or b"<!ENTITY" in b.upper():raise ValueError("DTD excluded")
        root=ET.fromstring(b)
        rows=[n for n in list(root) if len(n)>0]
        if not rows:raise ValueError("unrecognized TRT6 XML structure")
        return {"count":len(rows),"format":"xml","fields":sorted({c.tag.rsplit("}",1)[-1] for n in rows for c in n})[:45],"scope":"first page, counts and field names only; verify original records manually"}
def page(url,pattern):
    soup=BeautifulSoup(get(url,"text/html"),"html.parser")
    result={"scope":"portal discovery only; dates require verification"}
    # Discover declared official feeds, do not infer unsupported routes.
    feeds=[]
    for a in soup.select('link[rel=alternate][href],a[href]'):
        u=urljoin(url,a["href"]);typ=str(a.get("type","")).lower()
        if official(u) and ("rss" in typ or "atom" in typ or re.search(r"/rss(?:[./?]|$)|/feed/?$",u,re.I)) and u not in feeds:feeds.append(u)
    result["discoveredFeeds"]=feeds[:8]
    if not pattern:return dict(result,count=None,scope="portal accessible; article selector not yet validated")
    seen=set();rows=[]
    for a in soup.select("a[href]"):
        u=urljoin(url,a["href"]);t=clean(a.get_text(" ",strip=True))
        if not official(u) or u in seen or not re.search(pattern,u,re.I) or len(t)<25:continue
        if t.lower().startswith(("leia mais","saiba mais","acesse")):continue
        seen.add(u);rows.append({"title":t,"url":u,"publishedAt":None})
    if not rows:raise ValueError("portal responded but article links not recognized")
    return dict(result,count=len(rows),leads=rows[:15])
def probe(spec):
    name,url,kind,arg=spec
    try:
        if kind=="page":out=page(url,arg)
        else:out={"feed":feed,"catalog":catalog,"transparency":transparency,"wp":wp_news,"mppe":mppe_news,"mpf":mpf_news,"public_list":public_list}[kind](url)
        return dict(source=name,url=url,status="ok",**out)
    except Exception as e:return dict(source=name,url=url,status="error",error=str(e)[:200])
def main():
    specs=[(k,v,"feed",None) for k,v in FEEDS.items()]+[(k,v,"catalog",None) for k,v in CATALOGS.items()]
    specs += [("trt6_"+k,"https://www.trt6.jus.br/portal/rest/transparencia/"+k+"?page=0","transparency",None) for k in TRT6]
    specs += [(k,v[0],"page",v[1]) for k,v in PAGES.items()]
    specs += [("cnj_news_api","https://www.cnj.jus.br/wp-json/wp/v2/posts?categories=1419&per_page=10","wp",None),("mppe_news_api","https://portal.mppe.mp.br/o/headless-delivery/v1.0/content-structures/126357/structured-contents?pageSize=5&sort=datePublished%3Adesc","mppe",None),("mpf_news_api","https://www.mpf.mp.br/++api++/@querystring-search","mpf",None),("trf5_transparencia","https://api-transparencia.trf5.jus.br/api/v1/documento/tipo","public_list",None),("tre_pe_zonas","https://apps.tre-pe.jus.br/locaisAtendimento/zonas","public_list",None),("tre_pe_centrais","https://apps.tre-pe.jus.br/locaisAtendimento/centrais","public_list",None),("tre_pe_locais","https://apps.tre-pe.jus.br/locaisVotacao/locais","public_list",None)]
    # 2026-12-24: retain only sources with consistently successful, usable metadata.
    # Inoperative endpoints remain documented above for manual reactivation.
    active={"stj_pesquisa_pronta","stj_teses","tjpe","cnj_news_api","mppe_news_api","mpf_news_api"}
    specs=[s for s in specs if s[0] in active]
    # Keep TRT6 sequential; parallelize only independent institutions.
    import sys
    if "--public-list-only" in sys.argv:specs=[s for s in specs if s[2]=="public_list"]
    elif "--trt6-only" in sys.argv:specs=[s for s in specs if s[2]=="transparency" or s[0]=="trt6"]
    elif "--exclude-trt6" in sys.argv:specs=[s for s in specs if s[2]!="transparency" and s[0]!="trt6"]
    trt=[s for s in specs if s[2]=="transparency"]
    other=[s for s in specs if s[2]!="transparency"]
    def trt_batch():return [probe(s) for s in trt]
    with ThreadPoolExecutor(max_workers=5) as p:
        t=p.submit(trt_batch)
        results=list(p.map(probe,other))+t.result()
    report={"checkedAt":NOW.isoformat(),"sources":results,"datajud":"not queried: use restrictions, Portaria CNJ 374/2026","purpose":"editorial leads; not ready-to-publish news"}
    Path("judiciary-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    # Separate snapshots to avoid races between the two runners. Preserve last
    # successful headlines on transient failures, explicitly marked as stale.
    output=Path("judiciary-admin-public.json" if "--public-list-only" in sys.argv else "judiciary-trt6-public.json" if "--trt6-only" in sys.argv else "judiciary-public.json")
    try:previous=json.loads(output.read_text(encoding="utf-8")).get("sources",{})
    except (OSError,ValueError):previous={}
    snapshot={}
    for x in results:
        k=x["source"];rows=[]
        for r in x.get("leads",[]):
            if official(r.get("url","")) and r.get("title"):
                rows.append({j:r.get(j) for j in ("title","url","publishedAt")})
        if x["status"]!="ok" and previous.get(k,{}).get("rows"):
            snapshot[k]=dict(previous[k],status="stale",lastAttempt=NOW.isoformat(),error=x.get("error"))
        else:
            snapshot[k]={"status":x["status"],"url":x["url"],"count":x.get("count"),"scope":x.get("scope"),"observedAt":NOW.isoformat() if x["status"]=="ok" else None,"rows":rows,"error":x.get("error")}
    # Reuse the already configured widget institution slots. The actual
    # endpoint and scope remain visible; this does not relabel an API as a portal.
    for original,alternative in (("cnj","cnj_news_api"),("mppe","mppe_news_api"),("mpf_pe","mpf_news_api"),("stf","stf_informativo")):
        d=snapshot.get(alternative)
        if d and d.get("status")=="ok" and d.get("rows") and snapshot.get(original,{}).get("status")!="ok":
            snapshot[original]=dict(d)
    output.write_text(json.dumps({"version":1,"checkedAt":NOW.isoformat(),"sources":snapshot},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    for x in results:
        print("JUDICIAL",json.dumps({k:v for k,v in x.items() if k!="leads"},ensure_ascii=False),flush=True)
        for row in x.get("leads",[])[:4]:print("LEAD",x["source"],json.dumps(row,ensure_ascii=False),flush=True)
    if any(x["status"]!="ok" for x in results):raise SystemExit(1)
if __name__=="__main__":main()
