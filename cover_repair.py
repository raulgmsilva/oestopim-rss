"""Repair exact duplicated cover IDs without changing editorial body or URL.
Leave every failed or non-pertinent candidate in review. Never replace a
manually edited unpublished draft. ALEPE articles are revised via their own queue.
"""
import json,re,time,os
from pathlib import Path
import sync as C
from cover_guard import archive,load,similar,alepe_cover,assert_ready,CoverPending
BROKEN="9999c9_4f3e14a17f214a8c8bf31ad12d77cad9~mv2.avif"
BROKEN_POST="757fb388-65f1-4cc6-be49-8983600e5c24"
from functools import lru_cache
from urllib.parse import urlsplit, urlencode
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup
UA="O Estopim editorial reader/1.0 (https://www.oestopim.com.br)"
@lru_cache(maxsize=32)
def allowed(origin):
    r=C.public_get(origin+"/robots.txt",headers={"User-Agent":UA},timeout=10)
    if r.status_code==404:return None
    r.raise_for_status()
    p=RobotFileParser();p.parse(r.text.splitlines());return p
def licensed_flickr(page,expected):
    p=urlsplit(page)
    if p.scheme!="https" or p.hostname not in ("www.flickr.com","flickr.com") or not re.fullmatch(r"/photos/[^/]+/\d+/?",p.path):return None
    rules=allowed(p.scheme+"://"+p.netloc)
    if rules and not rules.can_fetch(UA,page):return None
    r=C.public_get(page,headers={"User-Agent":UA},timeout=12);r.raise_for_status()
    soup=BeautifulSoup(r.text,"html.parser")
    # Require the item's actual license, not a generic site footer.
    lic=None
    for a in soup.select('a[href*="creativecommons.org/licenses/"],a[href*="creativecommons.org/publicdomain/"]'):
        if not (a.get("rel") and "license" in a.get("rel",[]) or re.search(r"some rights reserved|creative commons|public domain",a.get_text(" ",strip=True),re.I) or "license" in str(a.get("class",[])).lower()):continue
        u=a.get("href","")
        m=re.match(r"^https?://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)(?:/|$)",u)
        if m:lic="https://creativecommons.org/"+m.group(1)+"/";break
    if not lic or lic.rstrip("/")!=expected.rstrip("/"):return None
    og=soup.select_one('meta[property="og:image"]')
    if not og:return None
    u=og.get("content","")
    if urlsplit(u).scheme!="https" or urlsplit(u).hostname not in ("live.staticflickr.com","farm1.staticflickr.com","farm2.staticflickr.com","farm3.staticflickr.com","farm4.staticflickr.com","farm5.staticflickr.com","farm6.staticflickr.com","farm8.staticflickr.com","farm9.staticflickr.com"):return None
    # The photo identifier must match the source landing page.
    if p.path.strip("/").split("/")[-1] not in urlsplit(u).path:return None
    return u,lic
@lru_cache(maxsize=128)
def openverse(q):
    params={"q":q,"license_type":"commercial","category":"photograph","source":"flickr","page_size":20}
    endpoint="https://api.openverse.org/v1/images/"
    rules=allowed("https://api.openverse.org")
    if rules and not rules.can_fetch(UA,endpoint+"?"+urlencode(params)):return []
    r=C.public_get(endpoint,params=params,headers={"User-Agent":UA},timeout=15)
    r.raise_for_status()
    return r.json().get("results",[])
def alternate_photos(q,required,exact):
    for x in openverse(q):
        name=str(x.get("title",""));author=str(x.get("creator") or "")
        page=x.get("foreign_landing_url","");lic=x.get("license_url","")
        if not name or not author or x.get("mature") or x.get("source")!="flickr":continue
        if not re.fullmatch(r"https://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)/?",lic):continue
        if x.get("width") and x["width"]<800 or x.get("height") and x["height"]<450:continue
        md=C.norm(name+" "+str(x.get("description") or ""))
        if exact:
            if not set(required).issubset(set(md.split())):continue
            if len(required)>1 and not re.search(r"\b"+re.escape(" ".join(required))+r"\b",md):continue
        elif len(set(required)&set(md.split()))<max(3,(len(required)+1)//2):continue
        if re.search(r"\b(logo|logotipo|brasao|flag|bandeira|mapa|screenshot|icon)\b",C.norm(name)):continue
        try:verified=licensed_flickr(page,lic)
        except Exception as e:
            if "429" in str(e) or "403" in str(e):raise
            continue
        if verified:
            u,license_url=verified
            yield u,f"Fotografia de arquivo — {name}. Não representa necessariamente o fato noticiado. Autor: {author}. Fonte: {page}. Licença: {license_url}."
COMMONS_COOLDOWN=False
CURATED={
    "alepe-api-requerimentos-2026-5657-15212":("https://live.staticflickr.com/65535/52486262879_ee469f39a3.jpg","Fotografia de arquivo da Assembleia Legislativa de Pernambuco, publicada em 2022; não retrata a reunião de dezembro de 2026. Foto: Assessoria de Comunicação do MPPE. Fonte: https://www.flickr.com/photos/mppe/52486262879. Licença: CC BY 2.0 (https://creativecommons.org/licenses/by/2.0/).")
}
def candidates(p,d):
    global COMMONS_COOLDOWN
    if p.get("slug") in CURATED:yield CURATED[p["slug"]]

    from urllib.parse import urlsplit
    from bs4 import BeautifulSoup
    import hashlib
    if p["id"]==BROKEN_POST and C.cover_id(p)==BROKEN:
        yield ("https://d34w7g4gy10iej.cloudfront.net/photos/2306/7890038.jpg","Fotografia de arquivo de coleta de sangue na Alemanha, em 17/05/2023; não retrata a pessoa ou campanha de Arcoverde. Foto: Sgt. Alanna Yeutter/Exército dos EUA, domínio público. Fonte: https://www.dvidshub.net/image/7890038.")
    m=re.match(r"agencia-([a-z]+)-([0-9a-f]{14})-",p.get("slug",""))
    if m:
        from cover_history import SOURCES,original_candidates
        source=C.original_source(d["richContent"]["nodes"])
        if m[1] in SOURCES and source and hashlib.sha256(source.encode()).hexdigest()[:14]==m[2]:
            try:
                yield from original_candidates(m[1],SOURCES[m[1]][0],source,p["title"])
            except Exception as e:
                if "429" in str(e):raise
    title=p["title"]
    legislative=p.get("slug","").startswith("alepe-api-")
    if legislative:
        lead=[C.plain_node(n) for n in d["richContent"]["nodes"]]
        if "Objeto da proposição, conforme a ementa oficial:" in lead:
            i=lead.index("Objeto da proposição, conforme a ementa oficial:")
            if i+1<len(lead):title=lead[i+1][:400]
    # Search for a clearly identified subject or institution, not random imagery.
    topic=C.norm(title)
    themes=[
        (r"\b(mp pe|mppe|ministerio publico de pernambuco|procuradoria geral de justica)\b","Ministério Público de Pernambuco"),
        (r"\b(tribunal de justica de pernambuco|tjpe)\b","Tribunal de Justiça de Pernambuco"),
        (r"\b(tribunal de contas de pernambuco|tce pe)\b","Tribunal de Contas de Pernambuco"),
        (r"\b(alepe|assembleia legislativa de pernambuco)\b","Assembleia Legislativa de Pernambuco"),
        (r"\b(raquel lyra)\b","Raquel Lyra"),
        (r"\b(luiz inacio lula da silva|presidente lula|lula)\b","Luiz Inácio Lula da Silva"),
        (r"\b(camara dos deputados)\b","Câmara dos Deputados Brasil"),
        (r"\b(senado federal)\b","Senado Federal Brasil"),
        (r"\b(supremo tribunal federal|stf)\b","Supremo Tribunal Federal"),
        (r"\b(arcoverde)\b","Arcoverde Pernambuco"),
        (r"\b(sao joao|festa junina)\b","Festa junina Pernambuco"),
        (r"\b(doacao de sangue|doadores de sangue|coleta de sangue)\b","blood donation"),
        (r"\b(vacinacao|vacina|imunizacao)\b","vaccination Brazil"),
        (r"\b(violencia contra (as )?mulheres|feminicidio)\b","violência contra mulher manifestação"),
        (r"\b(agricultura familiar)\b","agricultura familiar Brasil"),
        (r"\b(energia solar|painel solar)\b","solar panels Brazil"),
        (r"\b(energia eolica)\b","wind turbines Brazil"),
        (r"\b(enchente|inundacao)\b","inundação Brasil"),
        (r"\b(tuberculose)\b","tuberculosis laboratory"),
        (r"\b(dengue|aedes aegypti)\b","Aedes aegypti"),
        (r"\b(queimadas|incendio florestal)\b","forest fire Brazil"),
    ]
    stop=set("para com sem sobre entre depois contra pelo pela pelos pelas brasil agencia governo federal nacional nesta neste nesta novo nova novas novos mais sera foram hoje noticia pernambuco estado estados abre abertura credito creditos suplementar suplementares milhao milhoes bilhao bilhoes reais secretaria ministerio recurso recursos valor valores publica publicacao anunciou anuncia divulga divulgou medida medidas programa projeto publica aprovado aprova aprovada requerimento requerimentos voto aplauso autoriza dispoe institui estabelece determina altera artigo artigos".split())
    terms=list(dict.fromkeys(t for t in topic.split() if len(t)>3 and t not in stop and not t.isdigit()))
    queries=[]
    # Strict exact-subject query, or a separately identified institutional
    # photograph for procedural legislation (not represented as the event).
    if len(terms)>=3:queries.append((" ".join(terms[:6]),terms[:6],False))
    for pat,q in themes:
        if re.search(pat,topic):queries.append((q,C.norm(q).split(),True))
    if legislative and not any(q=="Assembleia Legislativa de Pernambuco" for q,_,_ in queries):
        queries.append(("Assembleia Legislativa de Pernambuco",["assembleia","legislativa","pernambuco"],True))
    for q,required,exact in list(dict.fromkeys((q,tuple(r),e) for q,r,e in queries))[:3]:
        # Independent image catalog and original Flickr license, not a proxy
        # for a Wikimedia download that returned a rate limit.
        try:
            yield from alternate_photos(q,required,exact)
        except Exception as e:
            if "429" in str(e):raise
            if "403" in str(e):pass
        if COMMONS_COOLDOWN:continue
        r=C.public_get("https://commons.wikimedia.org/w/api.php",params={"action":"query","generator":"search","gsrsearch":q+" filetype:bitmap","gsrnamespace":6,"gsrlimit":40,"prop":"imageinfo","iiprop":"url|mime|size|extmetadata","format":"json","formatversion":2},headers={"User-Agent":"O Estopim editorial reader/1.0 (https://www.oestopim.com.br)"},timeout=15)
        if r.status_code==429:
            COMMONS_COOLDOWN=True
            continue
        r.raise_for_status()
        for item in r.json().get("query",{}).get("pages",[]):
            info=(item.get("imageinfo") or [{}])[0];meta=info.get("extmetadata",{})
            val=lambda k:BeautifulSoup(meta.get(k,{}).get("value",""),"html.parser").get_text(" ",strip=True)
            name,lic,author=val("LicenseShortName"),val("LicenseUrl"),val("Artist")
            if not re.fullmatch(r"https://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)/?",lic):continue
            if not name or not author or info.get("mime") not in ("image/jpeg","image/png","image/webp") or info.get("width",0)<800 or info.get("height",0)<450:continue
            u,page=info.get("url",""),info.get("descriptionurl","")
            if urlsplit(u).hostname!="upload.wikimedia.org" or urlsplit(page).hostname!="commons.wikimedia.org":continue
            if any(x in C.norm(val("Restrictions")+" "+val("Permission")) for x in ["non commercial","no derivatives","all rights reserved","copyrighted"]):continue
            desc=item.get("title","").removeprefix("File:")
            md=C.norm(desc+" "+val("ImageDescription"))
            if re.search(r"\b(logo|logotipo|brasao|coat of arms|flag|bandeira|mapa|map|diagram|grafico|screenshot|captura de tela|icon)\b",C.norm(desc)):continue
            if exact:
                if not set(required).issubset(set(md.split())):continue
                if len(required)>1 and not re.search(r"\b"+re.escape(" ".join(required))+r"\b",md):continue
            else:
                if len(set(required)&set(md.split()))<max(3,(len(required)+1)//2):continue
                if not any(re.search(r"\b"+re.escape(a+" "+b)+r"\b",md) for a,b in zip(required,required[1:])):continue
            yield u,f"Fotografia de arquivo/ilustrativa — {desc}. Não representa necessariamente o fato noticiado. Autor: {author}. Fonte: {page}. Licença: {name} ({lic})."
def repair(p):
    global COMMONS_COOLDOWN
    raise ValueError("Published covers are editorially protected; audit only")
    pid=p["id"]
    if p.get("hasUnpublishedChanges") is not False:raise ValueError("unpublished editorial changes")
    old=C.cover_id(p)
    d=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
    if C.cover_id(d)!=old:raise ValueError("draft cover changed")
    # Keep one guard across the batch and check every candidate before changing
    # the article. The common API gate checks the chosen image again.
    from cover_guard import Guard
    if C._cover_guard is None:C._cover_guard=Guard(C)
    seen=set();new=None;credit=None;last=None
    for u,attribution in candidates(p,d):
        if u in seen:continue
        if COMMONS_COOLDOWN and urlsplit(u).hostname=="upload.wikimedia.org":continue
        seen.add(u)
        if len(seen)>8:break
        try:
            candidate=C.media(u,"IMAGE")
            if candidate["id"]==old:continue
            C._cover_guard.check({"id":pid,"media":{"wixMedia":{"image":{"id":candidate["id"]}}}})
            new,credit=candidate,attribution;break
        except Exception as e:
            last=e
            if "429" in str(e) and urlsplit(u).hostname=="upload.wikimedia.org":
                COMMONS_COOLDOWN=True
                continue
            if "429" in str(e) or "Auditoria de capas" in str(e):raise
            continue
    if not new:raise ValueError("Nenhuma fotografia licenciada inédita e pertinente: "+str(last or "sem candidatos")[:120])
    rich=d["richContent"];nodes=list(rich["nodes"])
    idx=next((i for i,n in enumerate(nodes) if C.plain_node(n).startswith(("Imagem de capa:","Crédito da imagem:"))),None)
    if idx is not None:nodes[idx]=C.para("Imagem de capa: "+credit)
    else:
        if not any(C.plain_node(n)==C.CREDITS_HEADING for n in nodes):nodes.append(C.para(C.CREDITS_HEADING))
        nodes.append(C.para("Imagem de capa: "+credit))
    # Rebuild archive for each successful replacement because previous cover
    # references may have been removed, including the inaccessible AVIF.
    C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"memberId":d["memberId"],"richContent":{**rich,"nodes":nodes},"media":{"wixMedia":{"image":{"id":new["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLISH"})
    saved=C.verify_body(pid,nodes)
    if C.cover_id(saved)!=new["id"] or saved.get("slug")!=p.get("slug"):raise RuntimeError("cover repair mismatch")
    if alepe_cover(p):assert_ready(C,new["id"])
    if old in C._cover_guard.owners:C._cover_guard.owners[old].discard(pid)
    return {"id":pid,"slug":p.get("slug"),"old":old,"new":new["id"]}
def main():
    print("Published covers protected; automatic repair disabled")
    return
    allposts=list(C.pages("blog/v3/posts/query","posts"))
    groups={}
    for p in allposts:
        mid=C.cover_id(p)
        if mid:groups.setdefault(mid,[]).append(p)
    queue=[]
    for mid,ps in groups.items():
        ps.sort(key=lambda p:(alepe_cover(p),str(p.get("firstPublishedDate") or "")))
        if mid==BROKEN:queue.extend(ps)
        elif len(ps)>1:queue.extend(ps[1:])
    # Detect matching/near-matching images imported with different Wix IDs.
    idx=load();already={p["id"] for p in queue}
    kept=[]
    alepe_mids={C.cover_id(p) for p in allposts if alepe_cover(p)}
    for p in sorted(allposts,key=lambda p:(alepe_cover(p),str(p.get("firstPublishedDate") or ""))):
        mid=C.cover_id(p)
        if not mid or mid not in idx or p["id"] in already:continue
        if any(other!=mid and similar(idx[mid],idx[other],6 if mid in alepe_mids or other in alepe_mids else 4) for other in kept):
            queue.append(p);already.add(p["id"])
        else:kept.append(mid)
    # A unique identifier does not guarantee a functioning image. Audit
    # every ALEPE cover before considering this publication healthy.
    for p in allposts:
        if not alepe_cover(p) or p["id"] in already:continue
        try:
            mid=C.cover_id(p)
            if not mid:raise CoverPending("Capa não confirmada")
            assert_ready(C,mid)
        except CoverPending:
            queue.append(p);already.add(p["id"])
        except Exception as e:
            print("ALEPE COVER STATUS UNVERIFIED",p["id"],str(e)[:160],flush=True)
    queue.sort(key=lambda p:(p.get("slug") not in CURATED,p["id"]!=BROKEN_POST,not str(p.get("slug","")).startswith("alepe-api-projetos-"),str(p.get("firstPublishedDate",""))))
    ok=[];pending=[];start=time.monotonic()
    for p in queue:
        if len(ok)>=30 or time.monotonic()-start>780:break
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
