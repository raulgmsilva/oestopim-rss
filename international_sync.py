"""International full-article syndication. No reference drafts.
All sources are catalogued; only proven publication permissions and valid feeds
are enabled. No paid translation API or API key is required.
"""
import os,re,sys,logging,copy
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
# Do not create reference-only entries or call blocked endpoints on a schedule.
# UN News: publisher confirmed compliance with republication requirements on 2026-12-09.
# Pressenza does not identify CC subtype in its policy;
# VOA's current news feed is empty; CEPR feed is obsolete.
HOLD={"pressenza":"Modalidade comercial da licença CC 4.0 ainda não especificada",
      "voa":"RSS oficial vazio no teste",
      "cepr":"RSS desatualizado; índice oficial retornou HTTP 429",
      "europarl":"RSS disponível, mas artigos retornaram HTTP 403"}
L.SOURCES={k:v[:3] for k,v in CATALOG.items() if k not in HOLD}
L.core.AUDIO_HOSTS.update({v[0]:(urlsplit(v[1]).hostname,) for k,v in CATALOG.items() if k not in HOLD})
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
        if p.scheme!="https" or p.hostname!=host or p.username:raise L.Skip("Endereço fora da fonte")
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
def entries(prefix):
    _,url,_,_=CATALOG[prefix]
    f=feedparser.parse(get(url,urlsplit(url).hostname))
    if not f.entries:raise L.Skip("RSS sem notícias")
    return f.entries
def text(n):return L.text(n)
def norm(s):return L.norm(s)
def photo(prefix,url,credit,scope=None):
    p=urlsplit(url); c=L.clean(credit);n=norm(c)
    if p.scheme!="https" or p.username or not c or len(c)<5:return None
    if re.search(r"logo|placeholder|avatar|favicon|sprite|tracking",p.path,re.I):return None
    if re.search(r"shutterstock|getty|istock|reuters|associated press|\bafp\b|all rights reserved|todos os direitos reservados|noncommercial|nao comercial|cc by nc|used with permission|usada sob permissao|cedida|reproducao",n):return None
    # Images require a separate explicit license or institutional ownership.
    explicit=bool(re.search(r"\bcc by(?: sa)? (?:2 0|2 5|3 0|4 0)\b|\bcc0\b|dominio publico|public domain",n))
    host=p.hostname or ""
    if prefix=="nasa" and host.endswith(".nasa.gov") and re.search(r"\bnasa\b",n):explicit=True
    if prefix=="europarl" and host.endswith(".europarl.europa.eu") and ("european parliament" in n or "parlamento europeu" in n) and ("©" in c or "copyright" in n):explicit=True
    if prefix=="mongabay" and host.endswith(".mongabay.com") and "mongabay" in n and ("foto" in n or "imagem" in n):explicit=True
    if not explicit:return None
    # No arbitrary remote URLs from article text; only known official hosts or Commons.
    official=urlsplit(CATALOG[prefix][1]).hostname
    domains={"globalvoices":("globalvoices.org",),"mongabay":("mongabay.com",),"europarl":("europarl.europa.eu",),"horizon":("ec.europa.eu",),"nasa":("nasa.gov",),"onunews":("un.org",)}[prefix]
    if not any(host==d or host.endswith("."+d) for d in domains) and host!="upload.wikimedia.org":return None
    return (url,c+" | Fonte: "+CATALOG[prefix][0])
def obtain(prefix,e):
    source,_,policy,lang=CATALOG[prefix]
    base=e.link;host=urlsplit(CATALOG[prefix][1]).hostname
    doc=BeautifulSoup(get(base,host),"html.parser")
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
        if not doc.select_one('a[href*="creativecommons.org/licenses/by/3.0"]'):raise L.Skip("Licença individual não confirmada")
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
        if not 35<=len(headline)<=150 or norm(headline)==norm(e.title):raise L.Skip("Título alternativo fiel não localizado")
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
        for selector in (".field--name-body",".field-name-body",".news-story-body",".story-body"):
            matches=[n for n in doc.select(selector) if n.select_one("p")]
            if len(matches)==1:
                body=matches[0];break
        if not body:raise L.Skip("Corpo integral da ONU News não identificado")
        author=author or source
        attribution="ONU News — conteúdo republicado com atribuição à fonte original."
    elif prefix=="europarl":
        body=doc.select_one(".ep-a_text")
        author=source
        if len(doc.select(".ep-a_text"))!=1:raise L.Skip("Comunicado com múltiplos blocos")
        if "/news/pt/press-room/" not in urlsplit(base).path:raise L.Skip("Não é comunicado em português")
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
    if body.select_one("iframe,video,object,embed,.wp-block-embed"):raise L.Skip("Multimídia não representável integralmente")
    # NASA cover is separate from editorial content and retains photographer credit.
    if prefix=="nasa":
        fig=doc.select_one("article figure")
        if fig:
            im=fig.select_one("img");credit=fig.select_one(".hds-credits")
            if im and credit:featured.append({"source_url":L.photo_url(im,base),"caption":{"rendered":text(credit)}})
    audio,required=L.core.discover_audio(e,source,doc,body,base)
    if prefix=="onunews" and (audio or required or body.select_one("audio,amp-audio")):
        raise L.Skip("Áudio ONU News: licença multimídia individual ainda não registrada")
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
    # Keep licensed text and only separately licensed imagery; no unrelated cover.
    if prefix=="onunews" and record["omitted"]:raise L.Skip("Fotografias ONU News sem licença individual confirmada")
    if prefix=="mongabay" and record["omitted"]:raise L.Skip("Imagens da Mongabay sem licença individual confirmada")
    if prefix=="globalvoices" and record["omitted"]:raise L.Skip("Imagens de terceiros sem autorização individual")
    if CATALOG[prefix][3]=="en":
        original_title=e.title
        e.title=translate(e.title)
        if norm(e.title)==norm(original_title):raise L.Skip("Título não traduzido")
        record["subtitle"]=translate(record["subtitle"])
        record["blocks"]=[("node",translate_node(b[1])) if b[0]=="node" else b for b in record["blocks"]]
        record["attribution"]=(record["attribution"]+" | " if record["attribution"] else "")+"Tradução automática do inglês para português brasileiro (Argos Translate); original: "+original_title
    return record
def labels(prefix,e,pt):
    cat={"mongabay":"Clima e Meio Ambiente","horizon":"Tecnologia","nasa":"Ciência","cepr":"Economia"}.get(prefix,"Mundo")
    out={x for x in ("Mundo",cat) if x in pt}
    if not out and "Notícias" in pt:out.add("Notícias")
    return out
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
