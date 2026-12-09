"""Public audience snapshot: actual Wix metrics plus verifiable article views.
No visit simulation. Never write to Wix post counters. Private publisher reports require explicit read and publication authorization.
Only explicit article-bound publisher counters are collected (schema.org and verified CNJ markup).
Coverage includes sources with no published posts and inaccessible source URLs.
"""
import json, re, sys, logging, hashlib
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin, urlunsplit
from urllib.robotparser import RobotFileParser
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
from bs4 import BeautifulSoup
from public_transport import public_get
from audience_provider import Provider, REPORT_EVIDENCE, GA4_EVIDENCE, self_test as provider_self_test

FILE=Path(__file__).with_name("audience-public.json")
UA="O Estopim audience reader/1.0 (https://www.oestopim.com.br)"
DOMAINS={
 "brasil":("agenciabrasil.ebc.com.br",), "radio":("agenciabrasil.ebc.com.br",),
 "camara":("camara.leg.br",), "senado":("senado.leg.br",), "gov":("agenciagov.ebc.com.br",),
 "tcu":("tcu.gov.br",), "usp":("usp.br",), "ibge":("ibge.gov.br",),
 "cnj":("cnj.jus.br",), "publica":("apublica.org",), "pesquisa":("revistapesquisa.fapesp.br",),
 "globalvoices":("globalvoices.org",), "mongabay":("mongabay.com",), "onunews":("un.org",),
 "europarl":("europarl.europa.eu",), "pressenza":("pressenza.com",), "voa":("voaportugues.com","voanews.com"),
 "horizon":("ec.europa.eu",), "nasa":("nasa.gov",), "cepr":("cepr.net",),
 "fundaj":("gov.br",), "sudene":("gov.br",), "hcufpe":("gov.br",),
 "stf":("noticias.stf.jus.br",), "pesquisafapesp":("revistapesquisa.fapesp.br",)
}
ARTICLE_TYPES={"Article","NewsArticle","ReportageNewsArticle","AnalysisNewsArticle","OpinionNewsArticle","BlogPosting","Report"}
MAX_SAFE=9007199254740991

def now():
    return datetime.now(timezone.utc).isoformat()

def count(value):
    if isinstance(value,str) and re.fullmatch(r"[0-9]+",value):value=int(value)
    return value if type(value) is int and 0<=value<=MAX_SAFE else None

def kind(value):
    return value.rsplit("/",1)[-1].rsplit("#",1)[-1] if isinstance(value,str) else ""

def kinds(value):
    return {kind(v) for v in (value if isinstance(value,list) else [value])}

def canonical(url):
    try:
        p=urlsplit(url)
        if p.scheme!="https" or not p.hostname or p.username or p.password or p.port not in (None,443):return ""
        return urlunsplit(("https",p.hostname.lower(),p.path.rstrip("/") or "/",p.query,""))
    except (ValueError,TypeError,AttributeError):return ""

def allowed(url,prefix):
    p=urlsplit(canonical(url))
    if not p.hostname:return False
    if not any(p.hostname==d or p.hostname.endswith("."+d) for d in DOMAINS[prefix]):return False
    regional={"fundaj":"/fundaj/","sudene":"/sudene/","hcufpe":"/hubrasil/pt-br/hospitais-universitarios/regiao-nordeste/hc-ufpe/"}
    return prefix not in regional or p.path.startswith(regional[prefix])

def credited_original(nodes, prefix, digest):
    """Match only the explicit original-publication credit and importer hash."""
    matches=set()
    for node in objects(nodes):
        if node.get("type")!="TEXT":continue
        data=node.get("textData",{})
        label=data.get("text","")
        if not isinstance(label,str) or not re.match(r"^Fonte e (?:matéria|publicação) original:",label):continue
        for decoration in data.get("decorations",[]):
            if decoration.get("type")!="LINK":continue
            u=decoration.get("linkData",{}).get("link",{}).get("url")
            if isinstance(u,str) and allowed(u,prefix) and hashlib.sha256(u.split("#")[0].encode()).hexdigest()[:14]==digest:
                matches.add(u.split("#")[0])
    return next(iter(matches)) if len(matches)==1 else None

def objects(node):
    if isinstance(node,dict):
        yield node
        for v in node.values():yield from objects(v)
    elif isinstance(node,list):
        for v in node:yield from objects(v)

def identities(node,base):
    out=set()
    for key in ("url","@id","mainEntityOfPage"):
        values=node.get(key,[])
        for v in values if isinstance(values,list) else [values]:
            if isinstance(v,dict):v=v.get("@id") or v.get("url")
            if isinstance(v,str) and not v.startswith("#"):
                c=canonical(urljoin(base,v))
                if c:out.add(c)
    return out

def verified_views(html,url):
    """Require publisher's explicit view counter bound to the exact article URL."""
    doc=BeautifulSoup(html,"html.parser")
    target=canonical(url)
    if not target:return None
    tags=doc.select('link[rel="canonical"][href]')
    if tags and any(canonical(urljoin(url,t["href"]))!=target for t in tags):return None
    found=set()
    for tag in doc.select('script[type="application/ld+json"]'):
        try:root=json.loads(tag.string or tag.get_text())
        except (ValueError,TypeError):continue
        for obj in objects(root):
            if not (kinds(obj.get("@type"))&ARTICLE_TYPES) or target not in identities(obj,url):continue
            counters=obj.get("interactionStatistic",[])
            for stat in counters if isinstance(counters,list) else [counters]:
                if not isinstance(stat,dict) or "InteractionCounter" not in kinds(stat.get("@type")):continue
                action=stat.get("interactionType")
                if isinstance(action,dict):action=action.get("@type") or action.get("@id")
                # A social/video platform's counter is not an article page view.
                if kinds(action)!={"ViewAction"} or stat.get("interactionService"):continue
                n=count(stat.get("userInteractionCount"))
                if n is not None:found.add(n)
    return next(iter(found)) if len(found)==1 else None

CNJ_EVIDENCE="CNJ post-views-counter"
USP_EVIDENCE="USP WordPress Popular Posts all-time"
EVIDENCE_TYPES={"schema.org ViewAction",CNJ_EVIDENCE,USP_EVIDENCE,REPORT_EVIDENCE,GA4_EVIDENCE}

def cnj_views(html,url):
    """Read the CNJ's explicit per-article public counter, not other page metrics."""
    if urlsplit(canonical(url)).hostname!="www.cnj.jus.br":return None
    doc=BeautifulSoup(html,"html.parser")
    tags=doc.select('link[rel="canonical"][href]')
    if len(tags)!=1 or canonical(urljoin(url,tags[0]["href"]))!=canonical(url):return None
    body=doc.select_one("body.single-post")
    if body is None:return None
    ids=[m.group(1) for c in body.get("class",[]) if (m:=re.fullmatch(r"postid-([0-9]+)",c))]
    if len(ids)!=1:return None
    article=body.select_one("article#post-"+ids[0])
    if article is None:return None
    counters=article.select("div.post-views.content-post.post-"+ids[0]+".entry-meta")
    if len(counters)!=1:return None
    labels=counters[0].select("span.post-views-label")
    values=counters[0].select("span.post-views-count")
    if len(labels)!=1 or len(values)!=1 or " ".join(labels[0].stripped_strings)!="Número de visualizações:":return None
    raw=" ".join(values[0].stripped_strings)
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)",raw):return None
    return count(raw.replace(".",""))

@lru_cache(maxsize=64)
def robot_rules(origin):
    with public_get(origin+"/robots.txt",timeout=(5,8),headers={"User-Agent":UA},allow_redirects=False) as r:
        if r.status_code==404:return None
        r.raise_for_status()
        if r.is_redirect or len(r.content)>500000:raise ValueError("robots não confirmado")
        rules=RobotFileParser();rules.parse(r.text.splitlines());return rules

def read_public(url,prefix):
    for _ in range(3):
        if not allowed(url,prefix):raise ValueError("origem não autorizada")
        p=urlsplit(url);rules=robot_rules(p.scheme+"://"+p.netloc)
        if rules and not rules.can_fetch(UA,url):raise ValueError("robots restringe")
        with public_get(url,timeout=(6,12),headers={"User-Agent":UA,"Accept":"text/html"},allow_redirects=False,stream=True) as r:
            if r.is_redirect:
                url=urljoin(url,r.headers["Location"]);continue
            r.raise_for_status()
            if "html" not in r.headers.get("Content-Type","").lower():raise ValueError("não é artigo HTML")
            data=bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>4000000:raise ValueError("documento excede limite")
            return bytes(data),url
    raise ValueError("redirecionamento não confirmado")

def usp_post_id(html,url):
    """Match the site's published canonical URL and WordPress article identity."""
    if urlsplit(canonical(url)).hostname!="jornal.usp.br":return None
    doc=BeautifulSoup(html,"html.parser")
    tags=doc.select('link[rel="canonical"][href]')
    if len(tags)!=1 or canonical(urljoin(url,tags[0]["href"]))!=canonical(url):return None
    body=doc.select_one("body.single-post")
    if body is None:return None
    ids=[m.group(1) for c in body.get("class",[]) if (m:=re.fullmatch(r"postid-([1-9][0-9]*)",c))]
    scripts=doc.select("script#wpp-js")
    if len(ids)!=1 or len(scripts)!=1:return None
    script=scripts[0]
    if script.get("data-post")!=ids[0] or script.get("data-api-url","").rstrip("/")!="https://jornal.usp.br/wp-json/wordpress-popular-posts":return None
    if script.get("data-sampling")=="1" and script.get("data-sampling-rate")!="100":return None
    return ids[0]

def usp_count(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get("text"),str):return None
    return count(payload["text"])

def usp_json(url):
    origin="https://jornal.usp.br"
    if urlsplit(url).netloc!="jornal.usp.br" or not url.startswith(origin+"/wp-json/"):raise ValueError("Endpoint USP inválido")
    rules=robot_rules(origin)
    if rules and not rules.can_fetch(UA,url):raise ValueError("robots restringe")
    with public_get(url,timeout=(6,12),headers={"User-Agent":UA,"Accept":"application/json"},allow_redirects=False) as r:
        if r.is_redirect:raise ValueError("Redirecionamento USP inesperado")
        r.raise_for_status()
        if "json" not in r.headers.get("Content-Type","").lower() or len(r.content)>1000000:raise ValueError("Resposta USP inválida")
        return r.json()

def usp_views(html,url):
    pid=usp_post_id(html,url)
    if not pid:return None
    identity=usp_json("https://jornal.usp.br/wp-json/wp/v2/posts/"+pid+"?_fields=id,link,slug")
    if not isinstance(identity,dict) or str(identity.get("id"))!=pid or canonical(identity.get("link"))!=canonical(url):return None
    # GET only. POST would increment views and is deliberately never used.
    return usp_count(usp_json("https://jornal.usp.br/wp-json/wordpress-popular-posts/v2/views/"+pid+"?range=all&include_views_text=0"))

def self_test():
    url="https://agenciabrasil.ebc.com.br/teste"
    obj={"@type":"NewsArticle","url":url,"interactionStatistic":{"@type":"InteractionCounter","interactionType":{"@type":"ViewAction"},"userInteractionCount":42}}
    def page(data):return '<script type="application/ld+json">'+json.dumps(data)+"</script>"
    assert verified_views(page(obj),url)==42
    assert verified_views(page(obj),url+"/outro") is None
    assert verified_views(page({**obj,"interactionStatistic":{**obj["interactionStatistic"],"interactionType":"LikeAction"}}),url) is None
    assert verified_views(page({**obj,"interactionStatistic":{**obj["interactionStatistic"],"interactionService":"YouTube"}}),url) is None
    assert verified_views(page({**obj,"interactionStatistic":[obj["interactionStatistic"],{**obj["interactionStatistic"],"userInteractionCount":55}]}),url) is None
    assert verified_views(page({**obj,"interactionStatistic":{**obj["interactionStatistic"],"userInteractionCount":0}}),url)==0
    assert not allowed("https://agenciabrasil.ebc.com.br.evil.example/teste","brasil")
    assert count(True) is None
    stf_url="https://noticias.stf.jus.br/postsnoticias/exemplo/"
    stf_nodes=[{"type":"TEXT","textData":{"text":"Fonte e publicação original: STF","decorations":[{"type":"LINK","linkData":{"link":{"url":stf_url}}}]}}]
    digest=hashlib.sha256(stf_url.encode()).hexdigest()[:14]
    assert credited_original(stf_nodes,"stf",digest)==stf_url
    assert credited_original(stf_nodes,"stf","0"*14) is None
    assert credited_original(stf_nodes,"cnj",digest) is None
    cnj_url="https://www.cnj.jus.br/materia/"
    cnj_html='<link rel="canonical" href="'+cnj_url+'"><body class="single-post postid-123"><article id="post-123"><div class="post-views content-post post-123 entry-meta"><span class="post-views-label">Número de visualizações:</span><span class="post-views-count">1.234</span></div></article></body>'
    assert cnj_views(cnj_html,cnj_url)==1234
    assert cnj_views(cnj_html,cnj_url+"outro/") is None
    assert cnj_views(cnj_html.replace("postid-123","postid-456"),cnj_url) is None
    assert cnj_views(cnj_html.replace("1.234","1,5 mil"),cnj_url) is None
    assert cnj_views(cnj_html.replace("Número de visualizações:","Curtidas:"),cnj_url) is None
    usp_url="https://jornal.usp.br/radio-usp/exemplo/"
    usp_html='<link rel="canonical" href="'+usp_url+'"><body class="single-post postid-123"><script id="wpp-js" data-post="123" data-api-url="https://jornal.usp.br/wp-json/wordpress-popular-posts" data-sampling="1" data-sampling-rate="100"></script></body>'
    assert usp_post_id(usp_html,usp_url)=="123"
    assert usp_post_id(usp_html,usp_url+"outro/") is None
    assert usp_post_id(usp_html.replace('data-post="123"','data-post="456"'),usp_url) is None
    assert usp_post_id(usp_html.replace('data-sampling-rate="100"','data-sampling-rate="10"'),usp_url) is None
    assert usp_count({"text":"200"})==200
    assert usp_count({"text":"200 views"}) is None
    assert usp_count({"text":True}) is None
    history_post={"id":"p","slug":"original","title":"Notícia","metrics":{"views":2}}
    history_item={"id":"p","data":{"slug":"original","title":"Notícia","views":1246,"snapshot":"2026-12-05"}}
    assert historical_rows([history_item],[history_post])["p"]["views"]==1246
    assert historical_rows([history_item],[{**history_post,"slug":"other"}])=={}
    assert historical_rows([{**history_item,"data":{**history_item["data"],"snapshot":"2026-12-06"}}],[history_post])=={}
    assert historical_rows([history_item],[{**history_post,"title":"other"}])=={}
    provider_self_test(allowed,canonical)
    print("Testes de identificação, contagem, origem, histórico e relatórios autorizados OK")

def load_posts(api):
    def page(offset):
        return api("POST","blog/v3/posts/query",{"fieldsets":["METRICS"],"query":{"paging":{"limit":100,"offset":offset}}})
    first=page(0);total=int(first["pagingMetadata"]["total"]);rows=list(first["posts"])
    for offset in range(100,total,100):rows.extend(page(offset)["posts"])
    final=page(0)
    if int(final["pagingMetadata"]["total"])!=total or [x["id"] for x in final["posts"]]!=[x["id"] for x in first["posts"]] or len(rows)!=total or len({p["id"] for p in rows})!=total:
        raise RuntimeError("Acervo mudou durante a leitura; preservar último ranking")
    if any(count(p.get("metrics",{}).get("views")) is None for p in rows):
        raise RuntimeError("Métricas nativas incompletas; preservar último ranking")
    return rows

HISTORY_DATE="2026-12-05"
def historical_rows(records,posts):
    """Fixed pre-migration snapshot, matched by ID, slug and title only."""
    matched={}
    seen=set()
    byid={p["id"]:p for p in posts}
    for item in records:
        pid=item.get("id")
        if not isinstance(pid,str) or pid in seen:raise RuntimeError("Histórico com identificador ausente ou repetido")
        seen.add(pid)
        d=item.get("data",{})
        p=byid.get(pid)
        v=count(d.get("views"))
        if p and d.get("snapshot")==HISTORY_DATE and v is not None and d.get("slug")==p.get("slug") and d.get("title")==p.get("title"):
            matched[pid]={"slug":p["slug"],"views":v,"snapshot":HISTORY_DATE}
    return matched

def load_history(api,posts):
    # Reconciled directly from the original Wix Blog on 2026-12-09.
    # Exact title/slug matches plus one verified migration ID suffix.
    # The former site is unpublished. Counts are not added to the earlier snapshot.
    data=json.loads(FILE.with_name("audience-history-2026-12-09.json").read_text())
    values=data.get("views",{})
    if data.get("snapshot")!="2026-12-09" or data.get("source")!="Wix Blog antigo" or len(values)!=1466 or data.get("verifiedCount")!=1466 or any(type(v) is not int or count(v) is None for v in values.values()) or sum(values.values())!=15676 or data.get("totalViews")!=15676 or data.get("originalPostCount")!=1468 or data.get("unmatchedViews")!=0:
        raise RuntimeError("Histórico reconciliado não confere com a extração verificada")
    matched={p["id"]:{"slug":p["slug"],"views":values[p["id"]],"snapshot":HISTORY_DATE} for p in posts if p["id"] in values and p.get("slug")}
    logging.info("Histórico pré-migração: %d registros vinculados; %d visualizações",len(matched),sum(v["views"] for v in matched.values()))
    return matched

def run():
    from sync import api, original_source
    posts=load_posts(api)
    history=load_history(api,posts)
    byid={p["id"]:p for p in posts}
    previous=json.loads(FILE.read_text()) if FILE.exists() else {}
    provider=Provider(allowed,canonical)
    ext={pid:v for pid,v in previous.get("external",{}).items() if pid in byid and v.get("slug")==byid[pid].get("slug") and count(v.get("views")) is not None and v.get("evidence") in EVIDENCE_TYPES}
    # Remove partner-only observations if authorization/configuration is absent.
    for pid,v in list(ext.items()):
        if v.get("evidence") not in {REPORT_EVIDENCE,GA4_EVIDENCE}:continue
        prefix=v.get("slug","").split("-")[1] if v.get("slug","").startswith("agencia-") else ""
        if v.get("evidence")==REPORT_EVIDENCE and not provider.has_report(prefix,v.get("sourceUrl","")):ext.pop(pid,None)
        elif v.get("evidence")==GA4_EVIDENCE and not provider.enabled(prefix):ext.pop(pid,None)
    groups=defaultdict(list)
    unsupported=defaultdict(int)
    for p in posts:
        m=re.match(r"^agencia-([a-z]+)-([0-9a-f]{14})-",p.get("slug",""))
        if m:
            if m[1] in DOMAINS:groups[m[1]].append((p,m[2]))
            else:unsupported[m[1]]+=1
    slot=int(datetime.now(timezone.utc).timestamp()//1800)
    # Fetch two newest and a rotating historical article per source.
    # Keep a persistent cursor to avoid missing older posts after delayed runs.
    selections=[]
    previous_cursor=previous.get("sourceCursor",{})
    source_cursor={}
    for prefix,rows in groups.items():
        rows.sort(key=lambda t:(t[0].get("firstPublishedDate",""),t[0]["id"]),reverse=True)
        picked=rows[:2]
        if prefix in {"cnj","usp"}:
            picked=rows[:5]
            historical=rows[5:]
            if historical:
                start=int(previous_cursor.get(prefix,0))%len(historical)
                batch=min(5,len(historical))
                picked.extend(historical[(start+i)%len(historical)] for i in range(batch))
                source_cursor[prefix]=(start+batch)%len(historical)
        elif len(rows)>2:
            historical=rows[2:]
            start=int(previous_cursor.get(prefix,0))%len(historical)
            picked.append(historical[start])
            source_cursor[prefix]=(start+1)%len(historical)
        selections.append((prefix,picked))
    def probe(group):
        prefix,rows=group;results=[];stats={"checked":0,"verified":0,"noCount":0,"unavailable":0}
        for p,digest in rows:
            try:
                current=api("GET","blog/v3/posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["post"]
                nodes=current.get("richContent",{}).get("nodes",[])
                original=original_source(nodes) or credited_original(nodes,prefix,digest)
                if current.get("slug")!=p.get("slug") or not allowed(original,prefix) or hashlib.sha256(original.split("#")[0].encode()).hexdigest()[:14]!=digest:
                    raise ValueError("vínculo original não confirmado")
                partner=provider.read(prefix,original) if provider.enabled(prefix) else None
                if partner is not None:
                    n,observed,evidence=partner
                else:
                    data,final=read_public(original,prefix)
                    n=cnj_views(data,final) if prefix=="cnj" else None
                    evidence=CNJ_EVIDENCE if n is not None else "schema.org ViewAction"
                    if n is None and prefix=="usp":
                        n=usp_views(data,final)
                        if n is not None:evidence=USP_EVIDENCE
                    if n is None:n=verified_views(data,final)
                    observed=now()
                stats["checked"]+=1
                if n is None:stats["noCount"]+=1;continue
                stats["verified"]+=1
                results.append((p["id"],{"slug":p["slug"],"views":n,"sourceUrl":original,"observedAt":observed,"evidence":evidence}))
            except Exception as ex:
                stats["unavailable"]+=1
                logging.info("Audiência %s %s: %s",prefix,p["id"],type(ex).__name__)
        return prefix,results,stats
    # Wix requests use the existing shared session. Serialize probes to avoid
    # concurrent requests to the same agency and respect the importer.
    audit={prefix:{"checked":0,"verified":0,"noCount":0,"unavailable":0} for prefix in DOMAINS}
    for group in selections:
        prefix,results,stats=probe(group)
        audit[prefix]=stats;ext.update(results)
        logging.info("Audiência %s: %s",prefix,stats)
    ranked=[]
    for p in posts:
        if not p.get("slug"):continue
        views=count(p["metrics"]["views"])+history.get(p["id"],{}).get("views",0)+ext.get(p["id"],{}).get("views",0)
        if views>0 and views<=MAX_SAFE:ranked.append({"_id":p["id"],"title":p.get("title",""),"slug":p["slug"],"views":views})
    ranked.sort(key=lambda p:(-p["views"],p["_id"]))
    # Only public post identifiers and view totals; no visitor or member information.
    native={p["id"]:p["metrics"]["views"] for p in posts}
    native_total=sum(count(v) for v in native.values())
    historical_total=sum(v["views"] for v in history.values())
    own_total=native_total+historical_total
    external_total=sum(v["views"] for v in ext.values())
    if own_total+external_total>MAX_SAFE:raise RuntimeError("Total excede precisão segura")
    source_totals={}
    for prefix in DOMAINS:
        rows=groups.get(prefix,[])
        ids=[p["id"] for p,_ in rows]
        source_totals[prefix]={"posts":len(ids),"nativeViews":sum(count(native[i])+history.get(i,{}).get("views",0) for i in ids),"externalViews":sum(ext[i]["views"] for i in ids if i in ext),"externalCount":sum(i in ext for i in ids)}
    snapshot={"version":1,"observedAt":now(),"postCount":len(posts),"externalCount":len(ext),"ranking":ranked[:5],"external":ext,"sourceAudit":audit,"sourceCursor":source_cursor,"unmappedSources":dict(unsupported),"native":native,"history":history,"historicalCount":len(history),"totals":{"nativeViews":native_total,"historicalViews":historical_total,"ownViews":own_total,"externalViews":external_total,"totalViews":own_total+external_total},"sourceTotals":source_totals}
    temp=FILE.with_suffix(".tmp");temp.write_text(json.dumps(snapshot,ensure_ascii=False,separators=(",",":"))+"\n");temp.replace(FILE)
    logging.info("Ranking calculado: %d posts; %d métricas externas verificadas, %d fontes com posts",len(posts),len(ext),len(audit))

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    if "--self-test" in sys.argv:self_test()
    else:run()
