"""Independent, permission-aware collection for newly licensed publishers.
Only licensed articles with complete text and a verified cover are published.
The original five-feed importer is intentionally left untouched.
"""
import os,sys,re,hashlib,time,logging
from datetime import datetime,timezone,timedelta
from urllib.parse import urljoin,urlsplit,parse_qs
from collections import Counter
from public_transport import public_get
import requests,feedparser
from bs4 import BeautifulSoup,NavigableString,Comment,Tag
CHECK="--check" in sys.argv
if CHECK:os.environ.setdefault("WIX_API_KEY","read-only-local-test")
import sync as core

SOURCES={
 "tcu":("Tribunal de Contas da União","https://portal.tcu.gov.br/rss.xml","https://portal.tcu.gov.br/sobre-o-portal/termos-de-uso"),
 "usp":("Jornal da USP","https://jornal.usp.br/feed/","https://jornal.usp.br/icone_politica_de_uso_jornal_da_uspbr/"),
 "ibge":("Agência de Notícias IBGE","https://agenciadenoticias.ibge.gov.br/agencia-rss","https://agenciadenoticias.ibge.gov.br/agencia-sala-de-imprensa/2080-agencia-de-noticias/an-artigos-diversos/9277-licenca.html"),
 "cnj":("Agência CNJ de Notícias","https://www.cnj.jus.br/wp-json/wp/v2/posts?categories=1419&per_page=10&_embed=wp:featuredmedia","https://www.cnj.jus.br/agencia-cnj/"),
 "publica":("Agência Pública","https://apublica.org/feed/","https://apublica.org/republique/"),
 "pesquisa":("Pesquisa FAPESP","https://revistapesquisa.fapesp.br/feed/","https://revistapesquisa.fapesp.br/republicacao/"),
}
SEAL="https://apublica.org/wp-content/uploads/2019/08/selonovo.png"
# The portal owner confirmed that image republication rights have been obtained
# for these three pending publishers (2026-12-09). Keep source attribution,
# explicit third-party exclusions and article-level publishing requirements.
AUTHORIZED_IMAGES={"tcu","publica","pesquisa"}
UA={"User-Agent":"O Estopim editorial reader/1.0 (https://www.oestopim.com.br)","Accept":"*/*"}
core.AUDIO_HOSTS.update({"Tribunal de Contas da União":("tcu.gov.br",),"Jornal da USP":("usp.br",),"Agência de Notícias IBGE":("ibge.gov.br",),"Agência CNJ de Notícias":("cnj.jus.br",),"Agência Pública":("apublica.org",),"Pesquisa FAPESP":("revistapesquisa.fapesp.br",)})
class Skip(ValueError):pass

def text(n):return n.get_text(" ",strip=True) if n else ""
def clean(s):return " ".join(str(s or "").split())
def norm(s):return core.norm(s)
def get(url,host):
    p=urlsplit(url)
    if p.scheme!="https" or p.hostname!=host or p.username:raise Skip("Endereço oficial não confirmado")
    r=public_get(url,headers=UA,timeout=(6,15));r.raise_for_status()
    if urlsplit(r.url).hostname!=host:raise Skip("Redirecionamento fora da fonte")
    return r
def entries(prefix):
    _,url,_=SOURCES[prefix]
    r=get(url,urlsplit(url).hostname)
    if prefix=="cnj":
        rows=r.json()
        return [feedparser.FeedParserDict(title=text(BeautifulSoup(x["title"]["rendered"],"html.parser")),link=x["link"],published_parsed=datetime.fromisoformat(x["date_gmt"]).timetuple(),official_html=x["content"]["rendered"],featured=x.get("_embedded",{}).get("wp:featuredmedia",[]),tags=[{"term":"justiça"}]) for x in rows if x.get("status")=="publish" and 1419 in x.get("categories",[]) and not x.get("content",{}).get("protected")]
    f=feedparser.parse(r.content)
    if not f.entries:raise Skip("Feed vazio ou não reconhecido")
    if prefix=="tcu":
        for e in f.entries:e.title=text(BeautifulSoup(e.title,"html.parser"))
    return f.entries
def photo_url(img,base):
    raw=next((x for x in (img.get("data-original"),img.get("data-src"),img.get("data-lazy-src"),img.get("src")) if isinstance(x,str) and not x.startswith(("data:","blob:"))),"")
    for attr in ("srcset","data-srcset"):
        choices=[]
        for item in (img.get(attr) or "").split(","):
            a=item.strip().split()
            if a and not a[0].startswith(("data:","blob:")):choices.append((float(a[-1][:-1]) if len(a)>1 and re.fullmatch(r"\d+(?:\.\d+)?[wx]",a[-1]) else 0,a[0]))
        if choices:raw=max(choices)[1]
    url=urljoin(base,raw) if raw else ""
    p=urlsplit(url)
    if p.hostname=="portal.tcu.gov.br" and p.path=="/_next/image":
        original=parse_qs(p.query).get("url",[""])[0]
        v=urlsplit(original)
        if v.scheme=="https" and v.hostname=="portal.tcu.gov.br" and v.path.startswith("/uploads/noticias/") and not v.username:
            return original
    return url
def source_photo(prefix,url,credit,scope=None):
    """Apply the reported authorization only to the three identified publishers."""
    p=urlsplit(url); host=p.hostname or ""
    if p.scheme!="https" or p.username or re.search(r"logo|placeholder|avatar|favicon|sprite|blank\.gif|tracking|/themes/",p.path,re.I):return None
    own={"usp":host=="jornal.usp.br" or host.endswith(".usp.br"),"cnj":host=="www.cnj.jus.br","ibge":host=="agenciadenoticias.ibge.gov.br","publica":host=="apublica.org" or (host in ("i0.wp.com","i1.wp.com","i2.wp.com") and p.path.startswith("/apublica.org/wp-content/")),"pesquisa":host=="revistapesquisa.fapesp.br" and p.path.startswith("/wp-content/uploads/"),"tcu":host=="portal.tcu.gov.br" and p.path.startswith("/uploads/noticias/")}[prefix]
    if not own:return None
    c=clean(credit);n=norm(c)
    if any(w in n for w in ("shutterstock","getty","istock","freepik","magnific","rawpixel","reuters","afp","associated press","linkedin","arquivo pessoal","facebook","instagram","reproducao proibida","reproducao nao autorizada","direitos reservados","imagem gerada por ia")):return None
    if prefix=="ibge" and "/images/agenciadenoticias/releases/" in p.path and not c:
        return (url,"Arte institucional do release estatístico — Agência de Notícias IBGE")
    if prefix=="tcu" and prefix in AUTHORIZED_IMAGES and not c:
        return (url,"Imagem institucional da publicação original — TCU. Crédito individual não informado na origem.")
    if not c or len(c)<5:return None
    if prefix=="tcu" and prefix not in AUTHORIZED_IMAGES and not re.search(r"\b(?:tcu|tribunal de contas da uniao|secom tcu)\b",n):return None
    if prefix=="cnj" and not re.search(r"\b(?:cnj|conselho nacional de justica)\b",n):return None
    if prefix=="usp" and not re.search(r"\b(?:usp|jornal da usp)\b",n):return None
    if prefix=="ibge" and not re.search(r"\b(?:ibge|agencia de noticias ibge)\b",n):return None
    if prefix=="publica" and prefix not in AUTHORIZED_IMAGES and not re.search(r"(?:foto|imagem|credito|fotografia|publica|/|©)",c,re.I):return None
    return (url,c+" | Fonte: "+SOURCES[prefix][0])
def portrait_candidate(prefix,doc,author,base):
    # Only explicit attribution in the original author card; never a story cover.
    if not doc or prefix not in ("usp","publica"):return None
    for card in doc.select('.authors-at-top .d-flex.justify-content-start,[itemprop="author"]'):
        nm=card.select_one('.h4 a,[itemprop="name"]')
        img=card.select_one('img[src]')
        if not img or not nm or norm(text(nm))!=norm(author):continue
        # The source author card itself identifies the portrait. Require official host.
        url=photo_url(img,base);p=urlsplit(url)
        if p.scheme=="https" and ((prefix=="usp" and (p.hostname or "").endswith(".usp.br")) or (prefix=="publica" and (p.hostname=="apublica.org" or (p.hostname in ("i0.wp.com","i1.wp.com","i2.wp.com") and p.path.startswith("/apublica.org/wp-content/"))))):
            return url
    return None

def obtain(prefix,e):
    source,_,policy=SOURCES[prefix];base=e.link
    if urlsplit(base).scheme!="https" or urlsplit(base).hostname!=urlsplit(SOURCES[prefix][1]).hostname:raise Skip("Link fora do domínio oficial")
    doc=None;subtitle="";author=clean(e.get("author"));featured=[];text_license=""
    if prefix=="ibge":
        tags={norm(t.get("term","")) for t in e.get("tags",[])}
        if "an releases" not in tags:raise Skip("RSS não identifica release integral")
        raw=e.get("summary","")
        if len(raw)<800:raise Skip("Descrição sem conteúdo integral")
        body=BeautifulSoup(raw,"html.parser")
        # Joomla exports its full data release (not the abbreviated News API introduction).
        if len(text(body))<350 or text(body).endswith(("…","...")):raise Skip("Possível trecho incompleto")
        a=re.fullmatch(r"[^()\s]+@[^()\s]+\s*\(([^()]+)\)",author)
        author=clean(a.group(1) if a else author)
        if "@" in author:raise Skip("Autoria individual não confirmada")
    elif prefix=="cnj":
        if not e.get("official_html"):
            raise Skip("Texto não obtido da API oficial")
        body=BeautifulSoup(e.official_html,"html.parser")
        full=text(body)
        if "agencia cnj de noticias" not in norm(full):raise Skip("Origem CNJ não expressa no texto")
        for p in body.select("p"):
            v=text(p)
            a=re.search(r"(?:^|\b)Texto:\s*(.+?)(?=\s+(?:Edição|Revisão|Agência CNJ de Notícias|Fonte):?\s*|$)",v,re.I)
            if a:author=clean(a.group(1));break
        if not author:author=source
        featured=e.get("featured",[])
    else:
        doc=BeautifulSoup(get(base,urlsplit(base).hostname).content,"html.parser")
        canonical=doc.select_one('link[rel="canonical"]')
        if canonical and urlsplit(canonical.get("href","")).hostname!=urlsplit(base).hostname:raise Skip("Origem canônica divergente")
        if prefix=="tcu":
            # Official institutional text under the TCU terms of use; do not copy
            # external photos or third-party materials without their own authorization.
            policy_doc=BeautifulSoup(get(policy,urlsplit(policy).hostname).content,"html.parser")
            if "a republicacao e divulgacao de conteudos publicos sao permitidas" not in norm(text(policy_doc)):raise Skip("Política de republicação TCU não confirmada")
            article=doc.select_one("article")
            heading=article.select_one("header h1") if article else None
            if not heading or norm(text(heading))!=norm(text(BeautifulSoup(e.title,"html.parser"))):raise Skip("Título original TCU divergente")
            body=article.select_one(":scope > div.overflow-visible")
            by=article.select_one("header p.font-semibold")
            author=clean(re.sub(r"^Por\s+","",text(by),flags=re.I))
            if not author:raise Skip("Autoria TCU não identificada")
            if author.lower()=="secom":author="Secom do TCU"
            e.title=text(heading)
        elif prefix=="usp":
            if not "a reproducao de materias e fotografias e livre" in norm(text(doc)):raise Skip("Política de republicação não confirmada na página")
            if any(norm(t.get("term",""))=="colunistas" for t in e.get("tags",[])):raise Skip("Coluna, não reportagem noticiosa")
            body=doc.select_one('.entry-content[itemprop="text"]')
            by=doc.select_one('span.autor')
            if by:author=clean(re.sub(r"^Por\s+","",text(by),flags=re.I))
        elif prefix=="publica":
            kinds=doc.select('a.post-type.d-inline-block')
            if not kinds or any(urlsplit(a.get("href","")).path.rstrip("/")!="/tipo/reportagem" for a in kinds):raise Skip("Somente reportagens: colunas e newsletters não permitidas")
            if any(norm(t.get("term",""))=="newsletter" for t in e.get("tags",[])):raise Skip("Newsletter")
            body=doc.select_one('#entry-content-wrap')
            names=[text(a) for a in doc.select('.authors-at-top .h4 a') if text(a)]
            if names:author=", ".join(dict.fromkeys(names))
        else:
            # Individual, expressly licensed text-only mode; do not copy all site content.
            box=doc.select_one('textarea.republish-code.text')
            if not doc.select_one('a.cc-republish') or not box or base.rstrip("/") not in text(box) or "creative commons cc by nc 4 0" not in norm(text(box)):raise Skip("Sem opção individual de republicação em texto")
            text_license=text(box)
            article=doc.select_one('article.type-post')
            parts=article.select(':scope > .post-content') if article else []
            if not parts:raise Skip("Corpo completo da reportagem não localizado")
            body=BeautifulSoup("<div>"+"".join(str(p) for p in parts)+"</div>","html.parser")
            by=article.select_one('aside.credits a[href*="/autor/"]') if article else None
            if by:author=text(by)
            if prefix in AUTHORIZED_IMAGES and article:
                # Separately authorized original cover; the body continues to use
                # the publisher-supplied text republication option.
                header=article.select_one(".cabecalho-interna")
                img=header.select_one("img") if header else None
                credit=header.select_one(".media-credits,.media-credits-inline") if header else None
                if img and credit:featured.append({"source_url":photo_url(img,base),"caption":{"rendered":text(credit)}})
        if doc:
            sub=doc.select_one('.post-subtitle,.subtitle,.linha-fina,.subtitulo,h2.post-subtitle')
            subtitle=text(sub)
    if not body or not author:raise Skip("Corpo ou autoria original não confirmados")
    if re.search(r"reuters|agence france presse|associated press|ag[eê]ncia efe|sputnik",author,re.I):raise Skip("Autor de parceiro não licenciado nesta política")
    if re.search(r"\b(reproducao proibida|reproducao nao autorizada|republicacao proibida)\b",norm(text(body))):raise Skip("Restrição expressa")
    body=BeautifulSoup(str(body),"html.parser")
    for tag in body.select("script,style,noscript"):tag.decompose()
    if prefix=="usp":
        # Original byline is displayed separately, not omitted.
        for tag in body.select("span.autor"):
            if norm(text(tag)).removeprefix("por ")==norm(author):tag.decompose()
    if prefix=="pesquisa":
        # Remove only the publisher UI, while retaining all editorial sections and boxes.
        for tag in body.select("#cc-republish,a.cc-republish,.post-icons,.post-tags,.tags,.republish-code"):
            if tag.parent:tag.decompose()
        # Text-only means no publisher photos, infographics, embeds or tracking code.
        for tag in body.select("figure,video,audio,iframe,svg,object,embed,.media-credits,.media-credits-inline"):
            if tag.parent:tag.decompose()
        for tag in body.select("img"):
            if tag.parent:tag.decompose()
    # Do not silently drop interactive reports or original audiovisual recordings.
    if body.select_one("iframe,video,object,embed,.wp-block-embed,.wp-block-jetpack-slideshow"):raise Skip("Formato multimídia não representável integralmente")
    audio,required=core.discover_audio(e,source,doc or body,body,base)
    if body.select_one("audio,amp-audio"):required=True
    if required and not audio:raise Skip("Áudio integral não localizado")
    for t in body.select("audio,amp-audio"):t.decompose()
    return body,author,subtitle,featured,doc,audio,required,text_license

def rich_leaf(tag,base,kind):
    nodes=[]
    for t in tag.descendants:
        if isinstance(t,Tag) and t.name=="br":
            nodes.append({"type":"TEXT","textData":{"text":"\n","decorations":[]}});continue
        if not isinstance(t,NavigableString) or isinstance(t,Comment):continue
        raw=str(t)
        if not raw.strip():raw=" "
        deco=[]
        a=t.find_parent("a")
        if a and a.get("href"):
            u=urljoin(base,a["href"])
            if urlsplit(u).scheme in ("https","http"):deco.append({"type":"LINK","linkData":{"link":{"url":u}}})
        if t.find_parent(["b","strong"]):deco.append({"type":"BOLD"})
        if t.find_parent(["em","i"]):deco.append({"type":"ITALIC"})
        nodes.append({"type":"TEXT","textData":{"text":raw,"decorations":deco}})
    if kind=="HEADING":
        return {"type":kind,"nodes":nodes,"headingData":{"level":max(2,min(6,int(tag.name[1])))}} 
    if kind=="BLOCKQUOTE":
        return {"type":kind,"nodes":[{"type":"PARAGRAPH","nodes":nodes,"paragraphData":{}}],"blockquoteData":{}}
    return {"type":"PARAGRAPH","nodes":nodes,"paragraphData":{}}

def extract(prefix,e):
    body,author,subtitle,featured,doc,audio,required,attribution=obtain(prefix,e)
    base=e.link; blocks=[];photos=[];omitted=[]
    # Preserve complete prose and table rows in reading order. Never truncate.
    selected="p,h1,h2,h3,h4,h5,h6,blockquote,li,figcaption,table,img,.box-lateral"
    for tag in body.select(selected):
        if tag.find_parent("table") or tag.find_parent(class_="box-lateral"):continue
        if tag.name=="img":
            fig=tag.find_parent("figure")
            caption=text(fig.select_one("figcaption")) if fig else ""
            if not caption:
                parent=tag.find_parent(class_=re.compile("caption|image|foto|midia",re.I))
                if parent:
                    c=parent.select_one("figcaption,.wp-caption-text,.credito-foto,.credito,.caption")
                    caption=text(c)
            raw=photo_url(tag,base)
            if prefix=="publica" and doc:
                image_id=next((v.removeprefix("wp-image-") for v in tag.get("class",[]) if re.fullmatch(r"wp-image-\d+",v)),"")
                credit=doc.select_one("#image-credits .image-credit[data-id=\""+image_id+"\"]") if image_id else None
                if not credit:raise Skip("Crédito individual da imagem não localizado")
                individual=text(credit)
                # The policy grants republication of source photographs with the report. Do not infer permission for independent suppliers.
                if prefix not in AUTHORIZED_IMAGES and "agencia publica" not in norm(individual):raise Skip("Fotografia de terceiro: autorização não confirmada")
                caption=clean(caption+" | "+individual) if caption else individual
            if prefix=="tcu" and not caption:
                # Alt text is a description, not a photographer credit.
                caption=clean(tag.get("title",""))
            p=source_photo(prefix,raw,caption,fig)
            if p:blocks.append(("image",p[0],p[1],tag.get("alt","")));photos.append(p)
            elif prefix=="publica":raise Skip("Fotografia da reportagem sem crédito/licença verificável")
            elif raw:omitted.append(caption or "Imagem sem crédito individual confirmado")
            continue
        if tag.find_parent(["p","blockquote","li","figcaption"]):continue
        if tag.name=="table":
            for tr in tag.select("tr"):
                cells=tr.find_all(["th","td"],recursive=False)
                if cells:blocks.append(("node",core.para(" | ".join(text(c) for c in cells))))
            continue
        if not text(tag):continue
        kind="HEADING" if re.fullmatch("h[1-6]",tag.name) else "BLOCKQUOTE" if tag.name=="blockquote" else "PARAGRAPH"
        blocks.append(("node",rich_leaf(tag,base,kind)))
    # Full normalized text comparison detects missing text in unexpected HTML layouts.
    expected=re.sub(r"\s+","",norm(text(body)))
    actual=re.sub(r"\s+","",norm(" ".join(core.plain_node(b[1]) for b in blocks if b[0]=="node")))
    if expected!=actual:raise Skip("Estrutura de texto não preservada integralmente")
    if len(actual)<120:raise Skip("Texto curto ou incompleto")
    for f in featured:
        cap=text(BeautifulSoup(f.get("caption",{}).get("rendered",""),"html.parser"))
        p=source_photo(prefix,f.get("source_url",""),cap)
        if p:photos.insert(0,p)
    if prefix=="publica" and not photos:raise Skip("Reportagem sem fotografia autorizada confirmada")
    # Require explicit source identity, original link and license attribution.
    portrait=portrait_candidate(prefix,doc,author,base)
    return dict(blocks=blocks,author=author,subtitle=subtitle,photos=photos,omitted=omitted,audio=audio,required=required,attribution=attribution,portrait=portrait)

def img_node(f,alt="",caption=""):
    info=f.get("media",{}).get("image",{});info=info.get("image",info)
    if not info.get("width") or not info.get("height"):raise Skip("Imagem sem dimensões confirmadas")
    return {"type":"IMAGE","nodes":[],"imageData":{"containerData":{"width":{"size":"CONTENT"},"alignment":"CENTER"},"image":{"src":{"id":f["id"]},"width":info["width"],"height":info["height"]},"altText":alt,"caption":caption}}

def labels_for(prefix,e,pt):
    tags={norm(x.get("term","")) for x in e.get("tags",[])}
    candidates={"politica":"Política","economia":"Economia","educacao":"Educação","saude":"Saúde","cultura":"Cultura","esportes":"Esportes","tecnologia":"Tecnologia","justica":"Judiciário","meio ambiente":"Clima e Meio Ambiente","ambiente":"Clima e Meio Ambiente","direitos humanos":"Sociedade","internacional":"Mundo","ciencias ambientais":"Clima e Meio Ambiente","ciencias da saude":"Saúde","ciencia e inovacao":"Tecnologia","inteligencia artificial":"Tecnologia","ciencias":"Ciência","ciencia":"Ciência","universidade":"Educação","campus ribeirao preto":"Educação","desigualdade social":"Sociedade"}
    labels={v for k,v in candidates.items() if k in tags and v in pt}
    if prefix in ("cnj","tcu") and "Judiciário" in pt:labels.add("Judiciário")
    if prefix=="tcu" and "Política" in pt:labels.add("Política")
    if prefix=="ibge" and "Economia" in pt:labels.add("Economia")
    if prefix=="pesquisa" and not labels:
        labels.add("Ciência" if "Ciência" in pt else "Tecnologia")
    if "Mundo" not in labels and "Brasil" in pt:labels.add("Brasil")
    if not labels and "Notícias" in pt:labels.add("Notícias")
    return labels

def publish_one(prefix,e,record,pt,en):
    source,_,policy=SOURCES[prefix]
    canonical=e.link.split("#")[0];title=clean(e.title)
    slug="agencia-"+prefix+"-"+hashlib.sha256(canonical.encode()).hexdigest()[:14]+"-"+norm(title).replace(" ","-")[:60].strip("-")
    date=core.date_of(e); labels=labels_for(prefix,e,pt)
    if not labels:raise Skip("Categoria de destino indisponível")
    cover=None;cover_credit=""
    from cover_guard import Guard
    if core._cover_guard is None:core._cover_guard=Guard(core)
    def consider(url,credit):
        image=core.media(url,"IMAGE")
        core._cover_guard.check({"seoSlug":slug,"media":{"wixMedia":{"image":{"id":image["id"]}}}},reserve=False,strict=True)
        return image,credit
    attempted=set()
    for url,credit in record["photos"][:5]:
        if url in attempted:continue
        attempted.add(url)
        try:cover,cover_credit=consider(url,credit);break
        except Exception as ex:
            if "Auditoria de capas" in str(ex):raise
            logging.warning("%s: capa original indisponível ou repetida (%s)",source,str(ex)[:120])
    if not cover:
        try:
            url,credit,_=core.alternate_cover(e,source)
            if url not in attempted:
                attempted.add(url);cover,cover_credit=consider(url,credit)
        except Exception as ex:
            if "Auditoria de capas" in str(ex):raise
            logging.info("%s: capa alternativa inicial indisponível (%s)",source,str(ex)[:120])
    if not cover and prefix in ("globalvoices","mongabay","onunews","europarl","pressenza","voa","horizon","nasa","cepr"):
        from cover_repair import candidates
        try:
            for url,credit in candidates({"id":"candidate:"+slug,"slug":"","title":title},{}):
                if url in attempted:continue
                attempted.add(url)
                if len(attempted)>12:break
                try:cover,cover_credit=consider(url,credit);break
                except Exception as ex:
                    if "429" in str(ex) or "Auditoria de capas" in str(ex):raise
                    logging.info("%s: fotografia alternativa recusada (%s)",source,str(ex)[:100])
        except Exception as ex:
            if "Auditoria de capas" in str(ex):raise
            logging.warning("%s: busca alternativa pendente (%s)",source,str(ex)[:160])
    if not cover:raise Skip("Sem capa autorizada, pertinente, inédita e READY; não publicar")
    credits=[("Autoria original",record["author"],None),("Curadoria","Redação de O estopim",None),("Agência de origem",source,canonical),("Publicação original",date,None),("Licença de republicação","Política oficial de republicação",policy),("Imagem de capa",cover_credit,None)]
    if record["portrait"]:
        try:
            f=core.media(record["portrait"],"IMAGE")
            credits.append(("Foto da autoria",record["author"],"https://static.wixstatic.com/media/"+f["id"]))
        except Exception:pass
    if prefix in AUTHORIZED_IMAGES:credits.append(("Observação sobre a imagem","Créditos de origem preservados integralmente.",None))
    # Metadata is stored once in the final credits block. The custom reader
    # derives its header byline from that block, preserving original authorship.
    nodes=[]
    if prefix=="publica":
        seal=core.media(SEAL,"IMAGE")
        nodes.append(img_node(seal,"Selo de republicação Agência Pública"))
        credits.append(("Licença de republicação","Creative Commons CC BY-ND","https://creativecommons.org/licenses/by-nd/4.0/"))
    players,audio_credits=core.render_audio(record["audio"],record["required"],source,record["author"])
    nodes.extend(players);credits.extend(audio_credits)
    if prefix=="usp" and players:credits.append(("Áudio original","Rádio USP | "+record["author"],canonical))
    for b in record["blocks"]:
        if b[0]=="node":nodes.append(b[1]);continue
        try:
            f=core.media(b[1],"IMAGE")
            nodes.append(img_node(f,b[3]))
            credits.append(("Imagem interna",b[2],None))
        except Exception:
            if prefix=="publica":raise Skip("Imagem integral da reportagem indisponível")
            credits.append(("Observação editorial","Imagem original não reproduzida; consulte o original. "+b[2],None))
    for omitted in record["omitted"]:
        credits.append(("Observação editorial","Imagem não reproduzida por falta de autorização ou crédito confirmado. "+omitted,None))
    if record["attribution"]:credits.append(("Licença de republicação",record["attribution"],policy))
    nodes.append(core.para(core.CREDITS_HEADING))
    nodes.extend(core.para(k+": "+v,u) for k,v,u in credits)
    nodes.append(core.para("Fonte e matéria original: "+source,canonical))
    ids=[pt[l] for l in sorted(labels)];ids+=([en[l] for l in sorted(labels) if l in en and en[l] not in ids])[:10-len(ids)]
    post={"title":title,"memberId":core.AUTHOR,"seoSlug":slug,"language":"pt","firstPublishedDate":record.get("portal_date",date),"categoryIds":ids,"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":cover["id"]}},"displayed":True,"custom":True}}
    if record["subtitle"]:post["excerpt"]=record["subtitle"][:500]
    if os.environ.get("ENABLE_PUBLISH")!="true":raise Skip("Publicação não habilitada")
    d=core.api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
    after=core.verify_body(d["id"],nodes)
    if after.get("slug")!=slug or core.cover_id(after)!=cover["id"] or not set(ids).issubset(after.get("categoryIds",[])):raise RuntimeError("Verificação da publicação divergente")
    logging.info("Nova fonte publicada e verificada | %s | %s | %s",source,slug,d["id"])
    return slug

def main():
    if CHECK:
        for prefix,(source,_,_) in SOURCES.items():
            try:
                es=entries(prefix);ok=0
                for e in es:
                    try:
                        r=extract(prefix,e);ok+=1
                        print("CHECK_OK",prefix,len(r["blocks"]),"fotos",len(r["photos"]),"audio",len(r["audio"]),"autor",r["author"],e.title[:80])
                    except Exception as ex:print("CHECK_SKIP",prefix,str(ex)[:140],e.title[:65])
                print("CHECK_TOTAL",prefix,len(es),ok)
            except Exception as ex:print("CHECK_FAIL",prefix,str(ex)[:200])
        return
    cats=core.api("GET","blog/v3/categories?paging.limit=100")["categories"];pt={c["label"]:c["id"] for c in cats if c.get("language")=="pt"};en={c["label"]:c["id"] for c in cats if c.get("language")=="en"}
    live=list(core.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    drafts=list(core.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    # Old editorial references are not imported articles and must not suppress licensed originals.
    # Do not delete or publish these placeholders; retain any actual article draft as a duplicate guard.
    posts=live+[p for p in drafts if not ((p.get("slug") or p.get("seoSlug") or "").startswith("pauta-") and p.get("status")=="UNPUBLISHED")]
    seen={p.get("slug") or p.get("seoSlug") or "" for p in posts}
    titles={norm(p.get("title","")) for p in posts}
    urls={u.split("#")[0].rstrip("/") for p in posts if (u:=core.original_source(p.get("richContent",{}).get("nodes",[])))}
    stable={s.split("-",3)[0]+"-"+s.split("-",3)[1]+"-"+s.split("-",3)[2]+"-" for s in seen if re.match(r"agencia-[a-z]+-[0-9a-f]{14}-",s)}
    now=datetime.now(timezone.utc);start=time.monotonic();published=ok=failed=0
    for prefix,(source,_,_) in SOURCES.items():
        if time.monotonic()-start>420:logging.warning("Limite de tempo das novas fontes atingido");break
        try:es=entries(prefix);ok+=1;logging.info("Nova fonte consultada | %s | %d itens",source,len(es))
        except Exception as ex:failed+=1;logging.warning("Nova fonte indisponível | %s | %s",source,str(ex)[:200]);continue
        # Research FAPESP prohibits systematic republication of its entire output:
        # at most one independently licensed article per day, in text-only mode.
        if prefix=="pesquisa" and any((p.get("slug") or "").startswith("agencia-pesquisa-") and str(p.get("firstPublishedDate",""))[:10]==now.date().isoformat() for p in posts):continue
        candidates=[];source_start=time.monotonic()
        stats={"stale":0,"future":0,"duplicate":0,"eligible":0,"rejected":0,"technical":0}
        for e in es[:10]:
            if time.monotonic()-source_start>65 or time.monotonic()-start>420:break
            try:
                date=datetime.fromisoformat(core.date_of(e))
                if date<now-timedelta(days=5):stats["stale"]+=1;continue
                if date>now+timedelta(minutes=10):stats["future"]+=1;continue
                if prefix=="pesquisa" and date.date()!=now.date():continue
                key="agencia-"+prefix+"-"+hashlib.sha256(e.link.split("#")[0].encode()).hexdigest()[:14]+"-"
                if key in stable or norm(e.title) in titles or e.link.split("#")[0].rstrip("/") in urls:stats["duplicate"]+=1;continue
                record=extract(prefix,e)
                candidates.append((e,record,key));stats["eligible"]+=1
            except Skip as ex:
                stats["rejected"]+=1;logging.info("Nova fonte: item não elegível | %s | %s | %s",source,str(ex)[:180],e.title[:100])
            except Exception as ex:
                stats["technical"]+=1;logging.warning("Nova fonte: item pendente técnico | %s | %s",source,str(ex)[:200])
        logging.info("SOURCE ELIGIBILITY | %s | %s",source,stats)
        candidates.sort(key=lambda c:not bool(c[1]["photos"]))
        for e,record,key in candidates:
            if time.monotonic()-start>420:break
            if key in stable or norm(e.title) in titles or e.link.split("#")[0].rstrip("/") in urls:continue
            try:
                slug=publish_one(prefix,e,record,pt,en);stable.add(key);titles.add(norm(e.title));seen.add(slug);urls.add(e.link.split("#")[0].rstrip("/"));published+=1
                if prefix=="pesquisa":break
            except Skip as ex:logging.info("Nova fonte: item não elegível | %s | %s | %s",source,str(ex)[:180],e.title[:100])
            except Exception as ex:logging.warning("Nova fonte: item pendente técnico | %s | %s",source,str(ex)[:200])
    logging.info("Expansão editorial: fontes consultadas=%d/%d; novas publicações verificadas=%d; fontes indisponíveis=%d",ok,len(SOURCES),published,failed)
if __name__=="__main__":main()
