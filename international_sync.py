"""International full-article syndication. No reference drafts.
All sources are catalogued; only proven publication permissions and valid feeds
are enabled. No paid translation API or API key is required.
"""
import os,re,sys,logging,copy
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from functools import lru_cache
from urllib.parse import urlsplit,urljoin
from collections import Counter
import feedparser
from bs4 import BeautifulSoup
import licensed_sync as L
from public_transport import public_get
from urllib.robotparser import RobotFileParser

CATALOG={
 "globalvoices":("Global Voices","https://pt.globalvoices.org/feed/","https://globalvoices.org/about/global-voices-attribution-policy/","pt"),
 "mongabay":("Mongabay","https://brasil.mongabay.com/feed/","https://brasil.mongabay.com/republicacoes/","pt"),
 "onunews":("ONU News","https://news.un.org/feed/subscribe/pt/news/all/rss.xml","https://www.un.org/en/node/133488","pt"),
 "europarl":("Parlamento Europeu","https://www.europarl.europa.eu/rss/doc/press-releases/pt.xml","https://www.europarl.europa.eu/guide/disclaimer/default_en.htm","pt"),
 "pressenza":("Pressenza","https://www.pressenza.com/pt-pt/feed/","https://www.pressenza.com/pt-pt/sobre-nos/","pt"),
 "voa":("VOA Português","https://www.voaportugues.com/api/zjjuvl-vomx-tpeb_jt","https://www.voanews.com/p/5338.html","pt"),
 "horizon":("Horizon Magazine","https://projects.research-and-innovation.ec.europa.eu/horizon-magazine/articles.xml","https://projects.research-and-innovation.ec.europa.eu/en/horizon-magazine/republish-our-stories","en"),
 "nasa":("NASA","https://www.nasa.gov/news-release/feed/","https://www.nasa.gov/nasa-brand-center/images-and-media/","en"),
 "cepr":("CEPR","https://cepr.net/feed/","https://cepr.net/terms-of-use/","en"),
}
# Publisher confirmed republication authorization for all nine sources (2026-12-09).
# An HTTP denial is still respected; authorization does not imply server access.
HOLD={}
L.SOURCES={k:v[:3] for k,v in CATALOG.items()}
L.AUTHORIZED_IMAGES.update(CATALOG)
DOMAINS={"globalvoices":("globalvoices.org",),"mongabay":("mongabay.com",),
 "onunews":("un.org",),"europarl":("europarl.europa.eu",),
 "pressenza":("pressenza.com","cdn77.pressenza.com"),
 "voa":("voaportugues.com","voanews.com","rferl.org"),
 "horizon":("ec.europa.eu",),"nasa":("nasa.gov",),"cepr":("cepr.net",)}
L.core.AUDIO_HOSTS.update({v[0]:DOMAINS[k] for k,v in CATALOG.items()})
UA="O Estopim editorial reader/1.0 (https://www.oestopim.com.br)"
@lru_cache(maxsize=32)
def robots(origin):
    r=public_get(origin+"/robots.txt",timeout=(6,10),headers={"User-Agent":UA})
    if r.status_code==404:return None
    r.raise_for_status()
    p=RobotFileParser();p.parse(r.text.splitlines());return p
def get(u,host):
    for _ in range(3):
        p=urlsplit(u)
        if p.scheme!="https" or (p.hostname!=host and not any(p.hostname==d or (p.hostname or '').endswith('.'+d) for d in (host if isinstance(host,tuple) else (host,)))) or p.username:raise L.Skip("Endereço fora da fonte")
        rules=robots(p.scheme+"://"+p.netloc)
        if rules and not rules.can_fetch(UA,u):raise L.Skip("Acesso automatizado não autorizado")
        with public_get(u,headers={"User-Agent":UA},timeout=(6,15),stream=True,allow_redirects=False) as r:
            if r.is_redirect:u=urljoin(u,r.headers["Location"]);continue
            r.raise_for_status()
            b=bytearray()
            for chunk in r.iter_content(65536):
                b.extend(chunk)
                if len(b)>5_000_000:raise L.Skip("Documento excede limite")
            return bytes(b)
    raise L.Skip("Redirecionamento não confirmado")
def date_parse(value):
    if not value:return None
    try:d=datetime.fromisoformat(value.replace("Z","+00:00"))
    except ValueError:
        try:d=parsedate_to_datetime(value)
        except (ValueError,TypeError):return None
    if not d or d.tzinfo is None:return None
    return d.astimezone(timezone.utc).utctimetuple()
@lru_cache(maxsize=32)
def article_html(prefix,url):
    return get(url,DOMAINS[prefix])
def metadata_date(prefix,e):
    if e.get("published_parsed") or e.get("updated_parsed"):return
    doc=BeautifulSoup(article_html(prefix,e.link),"html.parser")
    for n in doc.select('meta[property="article:published_time"],meta[itemprop="datePublished"],meta[name="datePublished"],time[itemprop="datePublished"][datetime],time.published[datetime]'):
        value=date_parse(n.get("content") or n.get("datetime"))
        if value:e["published_parsed"]=value;return
def recent(e):
    v=e.get("published_parsed") or e.get("updated_parsed")
    return bool(v and datetime(*v[:6],tzinfo=timezone.utc)>=datetime.now(timezone.utc)-timedelta(days=5))
def entries(prefix):
    _,url,_,_=CATALOG[prefix]
    f=feedparser.parse(get(url,DOMAINS[prefix]))
    es=list(f.entries)
    if prefix=="onunews":
        for e in es:
            u=e.get("link","");p=urlsplit(u)
            if p.hostname=="news.un.org" and re.fullmatch(r"/feed/view/pt/story/\d{4}/\d{2}/\d+/?",p.path):
                e.link="https://news.un.org"+p.path.removeprefix("/feed/view")
    # Use only official public feed directory links, never proxies.
    if prefix in ("voa","cepr") and not any(recent(e) for e in es):
        index={"voa":"https://www.voaportugues.com/rssfeeds","cepr":"https://cepr.net/publications/rss-feeds/"}[prefix]
        doc=BeautifulSoup(get(index,DOMAINS[prefix]),"html.parser")
        links=[]
        for a in doc.select("a[href],link[rel=alternate][href]"):
            u=urljoin(index,a["href"]);p=urlsplit(u)
            if p.scheme!="https" or p.username or not any(p.hostname==d or (p.hostname or "").endswith("."+d) for d in DOMAINS[prefix]):continue
            if u!=url and (p.path.startswith("/api/") or re.search(r"/feed/?$|rss\.xml$|/rss/",p.path)) and u not in links:links.append(u)
        for u in links[:4]:
            alt=feedparser.parse(get(u,DOMAINS[prefix]))
            es.extend(alt.entries)
            if any(recent(e) for e in es):break
    unique={}
    for e in es:
        if e.get("link") and e.get("title"):unique.setdefault(e.link,e)
    es=list(unique.values())
    # Prefer newest dated items from alternate feeds, not stale initial entries.
    es.sort(key=lambda e:tuple(e.get("published_parsed") or e.get("updated_parsed") or (0,)*9),reverse=True)
    if not es:raise L.Skip("RSS sem notícias nos endpoints oficiais")
    for e in es[:10]:
        if not e.get("published_parsed") and not e.get("updated_parsed"):
            try:metadata_date(prefix,e)
            except Exception as ex:logging.warning("Data original indisponível | %s | %s",prefix,str(ex)[:120])
    es.sort(key=lambda e:tuple(e.get("published_parsed") or e.get("updated_parsed") or (0,)*9),reverse=True)
    dates=[e.get("published_parsed") or e.get("updated_parsed") for e in es]
    logging.info("INTERNATIONAL FEED | %s | entries=%d | recent=%d | undated=%d | newest=%s",prefix,len(es),sum(recent(e) for e in es),sum(not d for d in dates),max((tuple(d[:6]) for d in dates if d),default=None))
    return es
def text(n):return L.text(n)
def norm(s):return L.norm(s)
def photo(prefix,url,credit,scope=None):
    p=urlsplit(url); c=L.clean(credit);n=norm(c)
    if p.scheme!="https" or p.username or not c or len(c)<5:return None
    if re.search(r"logo|placeholder|avatar|favicon|sprite|tracking",p.path,re.I):return None
    if re.search(r"shutterstock|getty|istock|reuters|associated press|\bafp\b|all rights reserved|todos os direitos reservados|noncommercial|nao comercial|cc by nc|used with permission|usada sob permissao|cedida|reproducao",n):return None
    # Publisher confirms image reuse; preserve individual credits and reject explicit third-party restrictions.
    host=p.hostname or ""
    if not any(host==d or host.endswith("."+d) for d in DOMAINS[prefix]) and host!="upload.wikimedia.org":return None
    return (url,c+" | Fonte: "+CATALOG[prefix][0])
def obtain(prefix,e):
    source,_,policy,lang=CATALOG[prefix]
    base=e.link;host=urlsplit(CATALOG[prefix][1]).hostname
    doc=BeautifulSoup(article_html(prefix,base),"html.parser")
    html_lang=(doc.html.get("lang","") if doc.html else "").lower()
    if not html_lang.startswith(lang):raise L.Skip("Idioma da notícia não confirmado")
    author=L.clean(e.get("author"));featured=[];subtitle="";attribution=""
    title=doc.select_one("h1")
    if not title:raise L.Skip("Título ausente")
    # Use the actual editorial region, never the description or a truncated feed excerpt.
    if prefix=="globalvoices":
        body=doc.select_one(".entry-container > .entry")
        meta=doc.select_one('meta[name="author"]')
        if not meta or not meta.get("content"):raise L.Skip("Autoria Global Voices ausente")
        original=L.clean(meta["content"])
        author=original+(" | Tradução da edição portuguesa: "+author if author and norm(author)!=norm(original) else "")
        # Publisher confirmed republication permission beyond the default license.
        if body and re.search(r"publicad[oa] originalmente|publicad[oa] em parceria|reproduzid[oa] de|originalmente publicad[oa]|originally published|republished from|parceria de republicacao",norm(text(body))):raise L.Skip("Conteúdo de parceiro; autorização independente necessária")
        # Required top attribution will be handled in the agency byline. No reuse
        # of third-party photographs that are merely hosted on Global Voices.
    elif prefix=="mongabay":
        body=doc.select_one("article.type-post")
        if not body:raise L.Skip("Corpo Mongabay ausente")
        # A distinct factual headline derived from the publisher's own key-point lead,
        # as required by Mongabay. Never truncate or invent a new claim.
        lead=body.select_one(".bulletpoints li")
        headline=text(lead).rstrip(".")
        if not 35<=len(headline)<=150 or norm(headline)==norm(e.title):
            # Select another complete publisher-authored key point rather than truncate.
            headline=next((text(x).rstrip(".") for x in body.select(".bulletpoints li") if 35<=len(text(x).rstrip("."))<=150 and norm(text(x).rstrip("."))!=norm(e.title)),"")
        if not headline:raise L.Skip("Título alternativo fiel não localizado")
        e.title=headline
        # The site gives the original author via the article byline taxonomy.
        cl=next((x for x in body.get("class",[]) if x.startswith("byline-")),"")
        if not cl:raise L.Skip("Autoria Mongabay ausente")
        for a in doc.select("a[href*='/byline/'],a[href*='/author/']"):
            if norm(text(a))==norm(cl[7:].replace("-"," ")) or norm(a.get("href","").rstrip("/").split("/")[-1].replace("-"," "))==norm(cl[7:].replace("-"," ")):
                author=text(a);break
        if not author or author=="Mongabay Editor":raise L.Skip("Nome individual do autor não confirmado")
        for tag in body.select(".bulletpoints-wrapper,.meta-author-circle,.author-avatar,.related-posts,.post-footer"):
            tag.decompose()
        # Keep the entire prose; if the residual layout includes unknown text, integrity check rejects.
        attribution="Título adaptado a partir do resumo factual da publicação original, conforme diretrizes da Mongabay."
    elif prefix=="onunews":
        if not re.match(r"^/pt/story/\d{4}/\d{2}/\d+/?$",urlsplit(base).path):
            raise L.Skip("Não é notícia da edição portuguesa da ONU")
        # Use the dedicated Drupal editorial body, never the whole page or a feed summary.
        body=None
        # The production diagnostic confirmed this exact Drupal block. The
        # page-level layout may have sidebar-related classes, so constrain
        # to main and the dedicated body rather than reject all ancestors.
        official=doc.select("main .block-views-block-content-fields-block-body .field--name-field-text-column.field--type-text-long")
        if len(official)==1 and len(official[0].select("p"))>=3 and len(text(official[0]))>=450:
            body=official[0]
        # Drupal deployments expose different semantic field names. Reject
        # ambiguous matches, summaries, navigation and short excerpts.
        for selector in (() if body is not None else (".block-views-block-content-fields-block-body .field--name-field-text-column.field--type-text-long","main .view-display-id-block_body .field--name-field-text-column",'[itemprop="articleBody"]',".field--name-field-news-story-body",".field--name-field-story-body",".field--name-field-body",".field--name-body",".field-name-body",".field-name-field-news-story-body",".news-story-body",".story-body","article .article-body","article .node__content .field--type-text-long")):
            matches=[n for n in doc.select(selector) if len(n.select("p"))>=3 and len(text(n))>=450 and not n.find_parent(class_=re.compile("related|sidebar|summary|teaser|recommend",re.I))]
            if len(matches)==1:
                body=matches[0];break
        if not body:
            structures=[(n.name," ".join(n.get("class",[]))[:140],len(n.select("p")),len(text(n))) for n in doc.select("article,main,[itemprop=articleBody],div[class*=body],div[class*=text-long]") if len(n.select("p"))>=2]
            logging.info("ONU structural diagnostic | %s | %s",base,str(structures[:12])[:900])
            raise L.Skip("Corpo integral da ONU News não identificado")
        author=author or source
        attribution="ONU News — conteúdo republicado com atribuição à fonte original."
    elif prefix=="europarl":
        body=doc.select_one(".ep-a_text")
        author=source
        if len(doc.select(".ep-a_text"))!=1:raise L.Skip("Comunicado com múltiplos blocos")
        if "/news/pt/press-room/" not in urlsplit(base).path:raise L.Skip("Não é comunicado em português")
    elif prefix=="pressenza":
        body=doc.select_one("article .entry-content, .single-post .entry-content, .post-content")
        by=doc.select_one('meta[name="author"],meta[property="article:author"]')
        if by and by.get("content") and not by["content"].startswith("http"):author=L.clean(by["content"])
        author=author or text(doc.select_one(".author-name,.byline .author,.author.vcard"))
    elif prefix=="voa":
        if not re.match(r"^/a/",urlsplit(base).path):raise L.Skip("Não é notícia da VOA")
        body=doc.select_one(".wsw, #article-content .content-floated")
        author=author or text(doc.select_one(".author-name,.author .name")) or source
    elif prefix=="cepr":
        body=doc.select_one('[itemprop="articleBody"],article .entry-content,article .article-content,.post-content')
        author=author or text(doc.select_one(".article-author,.author-name,.byline .author"))
    elif prefix=="horizon":
        body=doc.select_one(".article--body")
        by=doc.select_one(".article--author")
        if by:author=re.sub(r"^By\s+","",text(by),flags=re.I)
        attribution="This article was originally published in Horizon, the EU Research and Innovation magazine."
    elif prefix=="nasa":
        body=doc.select_one("article .entry-content")
        by=doc.select_one(".article-author-name")
        if by:author=text(by)
        # NASA-owned content only. Third-party rights remain excluded.
        if not author:raise L.Skip("Autoria NASA não confirmada")
    else:raise L.Skip("Fonte não habilitada")
    if not body or not author:raise L.Skip("Corpo ou autoria não confirmados")
    body=BeautifulSoup(str(body),"html.parser")
    for tag in body.select("script,style,noscript"):tag.decompose()
    if re.search(r"\b(republicacao proibida|reproducao proibida|all rights reserved|noncommercial|nao comercial|originalmente publicado em|republicado de|republished from)\b",norm(text(body))):raise L.Skip("Material com restrição ou origem de parceiro")
    # Preserve the original body. Only supported audio is extracted below;
    # embedded video remains pending rather than silently dropping content.
    if body.select_one("iframe,video,object,embed,.wp-block-embed"):raise L.Skip("Multimídia não representável integralmente")
    # Original article figures with explicit publisher-supplied captions/credits.
    # Only current story photos: explicitly associated hero metadata or article body.
    # Avoid figures from recommendations, unrelated stories, navigation and banners.
    hero=doc.select_one('meta[property="og:image"]')
    hero_url=urljoin(base,hero.get("content","")) if hero and hero.get("content") else ""
    figures=list(body.select("figure,.field--name-field-image,.article--image"))
    for fig in doc.select("article figure,main figure,.field--name-field-image,.article--image"):
        im=fig.select_one("img")
        if im and hero_url and urlsplit(L.photo_url(im,base)).path==urlsplit(hero_url).path:
            figures.insert(0,fig)
    for fig in figures[:4]:
        if fig.find_parent(class_=re.compile("related|recommend|sidebar|advert|banner|promo",re.I)):continue
        im=fig.select_one("img");credit=fig.select_one(".hds-credits,.image-credit,.photo-credit,.credit,.caption-credit,figcaption")
        if im and credit:featured.append({"source_url":L.photo_url(im,base),"caption":{"rendered":text(credit)}})
    # Some sources expose the original cover in metadata with its individual credit.
    im=doc.select_one('meta[property="og:image"]')
    credit=doc.select_one('meta[property="og:image:credit"],meta[name="image-credit"],meta[name="photo-credit"]')
    if im and credit and credit.get("content"):
        featured.insert(0,{"source_url":urljoin(base,im.get("content","")),"caption":{"rendered":credit["content"]}})
    audio,required=L.core.discover_audio(e,source,doc,body,base)
    if body.select_one("audio,amp-audio"):required=True
    if required and not audio:raise L.Skip("Áudio integral não localizado")
    for tag in body.select("audio,amp-audio"):tag.decompose()
    return body,author,subtitle,featured,doc,audio,required,attribution

@lru_cache(maxsize=1)
def translator():
    import argostranslate.package as pkg
    import argostranslate.translate as tr
    langs=tr.get_installed_languages()
    en=next((x for x in langs if x.code=="en"),None)
    pb=next((x for x in langs if x.code=="pb"),None)
    if not en or not pb:
        pkg.update_package_index()
        pair=next((x for x in pkg.get_available_packages() if x.from_code=="en" and x.to_code=="pb" and x.package_version=="1.9"),None)
        if not pair:raise L.Skip("Modelo local en→pt-BR não disponível")
        pkg.install_from_path(pair.download())
        langs=tr.get_installed_languages()
        en=next(x for x in langs if x.code=="en")
        pb=next(x for x in langs if x.code=="pb")
    return en.get_translation(pb)
def translate(s):
    if not s.strip():return s
    if not re.search(r"[A-Za-z]",s):return s
    logging.getLogger("argostranslate").setLevel(logging.WARNING)
    logging.getLogger("argostranslate.utils").setLevel(logging.WARNING)
    out=translator().translate(s.strip()).strip()
    if not out or len(out)<len(s.strip())*.40:raise L.Skip("Tradução incompleta")
    # Fail closed on obvious numeric loss or addition; allow decimal separators.
    if Counter(re.findall(r"\d+",s))!=Counter(re.findall(r"\d+",out)):raise L.Skip("Divergência numérica na tradução")
    return (" " if s[:1].isspace() else "")+out+(" " if s[-1:].isspace() else "")
def translate_node(n):
    n=copy.deepcopy(n)
    if n.get("type")=="TEXT":
        td=n["textData"];td["text"]=translate(td["text"])
    else:n["nodes"]=[translate_node(x) for x in n.get("nodes",[])]
    return n
extract0=L.extract
def extract(prefix,e):
    record=extract0(prefix,e)
    record["portal_date"]=datetime.now(timezone.utc).isoformat()
    # Keep licensed text and only separately licensed imagery; no unrelated cover.
    if prefix=="mongabay" and record["omitted"]:raise L.Skip("Imagens da Mongabay sem licença individual confirmada")
    if prefix=="globalvoices" and record["omitted"]:raise L.Skip("Imagens de terceiros sem autorização individual")
    if CATALOG[prefix][3]=="en":
        original_title=e.title
        translated_title=translate(e.title)
        if norm(translated_title)==norm(original_title) or re.search(r"\b(awards|announces|invites|opens|launches|upgrades|toward|with|for the|through life|researchers|scientists|tests reveal)\b",translated_title,re.I):raise L.Skip("Título com tradução incompleta; revisão editorial necessária")
        e.title=translated_title
        record["subtitle"]=translate(record["subtitle"])
        record["blocks"]=[("node",translate_node(b[1])) if b[0]=="node" else b for b in record["blocks"]]
        record["attribution"]=(record["attribution"]+" | " if record["attribution"] else "")+"Tradução automática do inglês para português brasileiro (Argos Translate); original: "+original_title
    return record
def labels(prefix,e,pt):
    cat={"mongabay":"Clima e Meio Ambiente","horizon":"Tecnologia","nasa":"Ciência","cepr":"Economia"}.get(prefix,"Mundo")
    out={x for x in ("Notícias","Mundo",cat) if x in pt}
    if not out and "Notícias" in pt:out.add("Notícias")
    return out
# Verified topic-specific alternative photographs, never a generic warning card.
# The shared helper rechecks license, attribution and resolution at runtime.
original_alternate=L.core.alternate_cover
def alternate_cover(e,source):
    headline=norm(e.title)
    if source=="Horizon Magazine":
        if re.search(r"\b(apicultores|apicultura|abelhas)\b",headline):
            return L.core.commons_image("Beekeeper keeping bees.jpg","Apicultor trabalhando com colmeias; fotografia de arquivo, não registra a pesquisa citada")
        if "tuberculose" in headline:
            return L.core.commons_image("Tuberculosis testing kit.jpg","Material de teste de tuberculose em fotografia de arquivo; não representa necessariamente o método descrito na pesquisa")
    return original_alternate(e,source)
L.core.alternate_cover=alternate_cover
L.entries=entries
L.obtain=obtain
L.source_photo=photo
L.extract=extract
L.labels_for=labels
# Source attribution required at the top for GV; exact original source remains in final credits too.
# Existing publisher does not yet render new byline prefixes, so do not claim visual branding here.
if __name__=="__main__":
    for key,reason in HOLD.items():logging.info("Fonte internacional desativada | %s | %s",CATALOG[key][0],reason)
    L.main()
