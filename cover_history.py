"""Conservative historical cover recovery; no random search, no article rewrites."""
import hashlib, logging, os, re, time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin
from bs4 import BeautifulSoup
import sync as C
import licensed_sync as L

LICENSED=dict(L.SOURCES)
licensed_photo=L.source_photo
import international_sync as I
L.SOURCES.update(LICENSED)
NATIONAL={p:(s, u, selector) for p,s,u,selector in C.FEEDS}
SOURCES={**{p:(s,urlsplit(u).hostname) for p,(s,u,_) in NATIONAL.items()},
         **{p:(s,urlsplit(u).hostname) for p,(s,u,_) in LICENSED.items()},
         **{p:(v[0],urlsplit(v[1]).hostname) for p,v in I.CATALOG.items()}}
FALLBACK=re.compile(r"ilustrativ|imagem de arquivo|foto de arquivo|indispon.vel|sem fotografia|arte editorial|commons\.wikimedia",re.I)
BAD_IMAGE=re.compile(r"logo|placeholder|avatar|favicon|sprite|default[-_]?image|sem[-_]?foto|no[-_]?image|banner|/themes/",re.I)
RESTRICTED=re.compile(r"reuters|shutterstock|getty|istock|freepik|magnific|associated press|\bafp\b|reprodu[cç][aã]o proibida|direitos reservados|all rights reserved",re.I)
def credit_node(nodes):
    return next((n for n in nodes if re.match(r"^(Imagem de capa|Crédito da imagem):\s*\S",C.plain_node(n))),None)
def original_candidates(prefix,source,url,title):
    host=SOURCES[prefix][1]
    hosts=I.DOMAINS[prefix] if prefix in I.CATALOG else (host,)
    doc=BeautifulSoup(I.get(url,hosts),"html.parser")
    canonical=doc.select_one('link[rel="canonical"]')
    if canonical:
        v=urlsplit(urljoin(url,canonical.get("href","")))
        if v.hostname not in hosts and not any((v.hostname or "").endswith("."+d) for d in hosts):raise ValueError("Origem canônica divergente")
        if v.path.rstrip("/")!=urlsplit(url).path.rstrip("/"):raise ValueError("Artigo canônico divergente")
    if prefix in NATIONAL:
        body=doc.select_one(NATIONAL[prefix][2])
        for raw,credit in C.original_photo_candidates(doc,body,source,url):
            if credit and not RESTRICTED.search(credit) and not BAD_IMAGE.search(urlsplit(raw).path):
                yield raw,credit
    # Prefer the exact current article's hero, with its individual caption.
    meta=doc.select_one('meta[property="og:image:secure_url"],meta[property="og:image"]')
    hero=urljoin(url,meta.get("content","")) if meta and meta.get("content") else ""
    if not hero or BAD_IMAGE.search(urlsplit(hero).path):hero=""
    body=doc.select_one('article [itemprop="articleBody"],article .entry-content,article .post-content,.entry-content[itemprop="text"],.field--name-body,.article--body')
    candidates=[]
    def photo_key(u):
        from urllib.parse import unquote
        return re.sub(r"-\d+x\d+(?=\.[^.]+$)","",unquote(urlsplit(u).path)).lower()
    for im in doc.select("article img,main img,.entry-content img"):
        raw=L.photo_url(im,url)
        if not raw or BAD_IMAGE.search(urlsplit(raw).path):continue
        matched=hero and photo_key(raw)==photo_key(hero)
        if not matched and (not body or body not in im.parents):continue
        if im.find_parent(class_=re.compile("related|recommend|sidebar|advert|banner|promo|avatar|author-card",re.I)):continue
        fig=im.find_parent("figure") or im.find_parent(class_=re.compile("wp-caption|photo-credit|image-caption|featured-image|post-image|foto-com-creditos",re.I))
        credit=C.text_of(fig.select_one("figcaption,.wp-caption-text,.photo-credit,.image-credit,.credit,.credito-foto,.media-credits,.hds-credits") if fig else None)
        if not credit and matched:
            credit_meta=doc.select_one('meta[property="og:image:credit"],meta[name="image-credit"],meta[name="photo-credit"]')
            credit=credit_meta.get("content","").strip() if credit_meta else ""
        if not credit or RESTRICTED.search(credit):continue
        # The source credit is not an invented photographer; keep the full original caption.
        full=credit+" | Fonte: "+source
        if prefix in I.CATALOG:photo=I.photo(prefix,raw,full,fig)
        elif prefix in LICENSED:photo=licensed_photo(prefix,raw,full,fig)
        else:
            h=urlsplit(raw).hostname
            allowed={host,"imagens.ebc.com.br","www.senado.leg.br","www12.senado.leg.br","www.camara.leg.br"}
            photo=(raw,full) if h in allowed and urlsplit(raw).scheme=="https" else None
        if photo:candidates.append((not bool(matched),raw,full))
    for _,raw,credit in sorted(candidates,key=lambda x:x[0]):
        yield raw,credit

def main():
    if os.environ.get("ENABLE_PUBLISH")!="true":raise SystemExit("Publicação não habilitada")
    allposts={};start=time.monotonic()
    for offset in range(0,2000,100):
        rows=C.api("GET","blog/v3/posts?paging.limit=100&paging.offset="+str(offset)+"&fieldsets=RICH_CONTENT").get("posts",[])
        for p in rows:allposts[p["id"]]=p
        if len(rows)<100:break
    candidates=[]
    for p in allposts.values():
        m=re.match(r"agencia-([a-z]+)-([0-9a-f]{14})-",p.get("slug",""))
        if not m or m[1] not in SOURCES or p.get("hasUnpublishedChanges") is not False:continue
        nodes=p.get("richContent",{}).get("nodes",[])
        old=credit_node(nodes)
        if not old or not FALLBACK.search(C.plain_node(old)):continue
        url=C.original_source(nodes)
        if not url or urlsplit(url).scheme!="https" or hashlib.sha256(url.encode()).hexdigest()[:14]!=m[2]:continue
        # Wrong-person and unrelated-photo cases first; then rotate fairly.
        priority=0 if re.search(r"penkridge|beatriz_preciado|amadeo_souza|pal.cio_das_necessidades|coronav.rus|francisca_santos|ministro_recebe_deputadas|senado_federal_do_brasil_fotos",C.plain_node(old),re.I) else 1
        rotation=hashlib.sha256((datetime.now(timezone.utc).strftime("%Y-%m-%d-%H")+p["id"]).encode()).hexdigest()
        candidates.append((priority,rotation,p,m[1],url,C.plain_node(old)))
    candidates.sort(key=lambda x:x[:2])
    repaired=attempted=pending=0
    for _,__,p,prefix,url,old in candidates:
        if attempted>=45 or time.monotonic()-start>420:break
        attempted+=1;pid=p["id"]
        try:
            source=SOURCES[prefix][0];chosen=None
            for raw,credit in original_candidates(prefix,source,url,p["title"]):
                try:
                    m=C.media(raw,"IMAGE")
                    if m["id"]!=C.cover_id(p):chosen=(m,credit);break
                except Exception as e:logging.info("Capa de origem não importada | %s | %s",pid,type(e).__name__)
            if not chosen:raise ValueError("Imagem original específica e creditada indisponível")
            m,credit=chosen
            live=C.api("GET","blog/v3/posts/"+pid+"?fieldsets=RICH_CONTENT")["post"]
            draft=C.api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
            rich=draft.get("richContent") or {};nodes=rich.get("nodes") or []
            prev=credit_node(nodes)
            if live.get("hasUnpublishedChanges") is not False or draft.get("hasUnpublishedChanges") is not False or draft.get("status")!="PUBLISHED" or nodes!=live.get("richContent",{}).get("nodes",[]) or C.cover_id(live)!=C.cover_id(p) or not prev or C.plain_node(prev)!=old or C.original_source(nodes)!=url:
                raise ValueError("Post alterado desde a auditoria")
            updated=[C.para("Imagem de capa: "+credit) if n is prev else n for n in nodes]
            C.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"richContent":{**rich,"nodes":updated},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLICATION"})
            after=C.verify_body(pid,updated)
            if C.cover_id(after)!=m["id"] or any(after.get(k)!=live.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds")):raise RuntimeError("Verificação da publicação divergente")
            repaired+=1;logging.info("CAPA_RECUPERADA | %s | %s",pid,p["title"])
        except Exception as ex:
            pending+=1;logging.warning("CAPA_PENDENTE | %s | %s | %s",pid,p["title"],str(ex)[:200])
    logging.info("CAPAS_HISTORICAS | posts=%d candidatos=%d avaliados=%d corrigidos=%d pendentes=%d",len(allposts),len(candidates),attempted,repaired,pending)
if __name__=="__main__":main()
