import os, re, hashlib, time, unicodedata, logging
import json, shutil, subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from functools import lru_cache
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit
from email.utils import parsedate_to_datetime
import requests, feedparser
from public_transport import public_get
from bs4 import BeautifulSoup
logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
SITE="2aaa41fb-6b96-40bb-a341-e8d13a677342"
AUTHOR="351389f5-32e2-4af9-8d8d-1f59c58a24c3"
FEEDS=[
("brasil","Agência Brasil","https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml",".conteudo-noticia"),
("radio","Radioagência Nacional","https://agenciabrasil.ebc.com.br/radioagencia-nacional/rss/ultimasnoticias/feed.xml",".conteudo-noticia"),
("camara","Agência Câmara","https://www.camara.leg.br/noticias/rss/ultimas-noticias",".materia__corpo, .g-noticia__texto, .noticia__texto, .article-content"),
("senado","Agência Senado","https://www12.senado.leg.br/noticias/RSS","#content-core, .texto-noticia, #parent-fieldname-text, .documentText, .noticia-texto, .noticia-conteudo, .article-body"),
("gov","Agência Gov","https://agenciagov.ebc.com.br/RSS",".texto-conteudo"),
]
EDITORIAL_HOSTS={source:urlsplit(url).hostname for _,source,url,_ in FEEDS}
AUDIO_HOSTS={
    "Agência Brasil": ("audios.ebc.com.br",),
    "Radioagência Nacional": ("audios.ebc.com.br",),
    "Agência Câmara": ("camara.leg.br",),
    "Agência Senado": ("senado.leg.br", "senado.gov.br"),
    "Agência Gov": ("audios.ebc.com.br", "agenciagov.ebc.com.br"),
}
AUDIO_MIME={"mp3":"audio/mpeg","m4a":"audio/mp4","wav":"audio/wav","aac":"audio/aac"}
AUDIO_LABEL="Áudio original da "
AUDIO_CREDIT="Áudio original:"
AUDIO_PENDING="REVISÃO EDITORIAL — aguardando a gravação original integral."
COVER_PENDING="REVISÃO EDITORIAL — aguardando fotografia de capa."
CREDITS_HEADING="CRÉDITOS E FONTES ORIGINAIS"

class AudioPending(ValueError):
    pass

KEY=os.environ.get("WIX_API_KEY","")
if not KEY: raise SystemExit("WIX_API_KEY ausente")
w=requests.Session()
w.headers.update({"Authorization":KEY,"wix-site-id":SITE,"Content-Type":"application/json"})
_editorial_index=None
_cover_guard=None
def require_unique_cover(post, *, reserve=True):
    global _cover_guard
    import sys
    from cover_guard import Guard
    if _cover_guard is None:
        _cover_guard=Guard(sys.modules[__name__])
    _cover_guard.check(post, reserve=reserve)

def api(method,path,body=None):
    global _editorial_index
    if method in ("POST","PATCH") and path.startswith("blog/v3/") and isinstance(body,dict):
        from credits_format import normalize as normalize_credits
        posts=[body["draftPost"]] if isinstance(body.get("draftPost"),dict) else []
        posts += [row.get("draftPost",row) for row in body.get("draftPosts",[]) if isinstance(row,dict)]
        for post in posts:
            rich=post.get("richContent")
            if isinstance(rich,dict) and isinstance(rich.get("nodes"),list):
                # Callers retain this list for post-publication verification.
                rich["nodes"][:]=normalize_credits(rich["nodes"])
    if method=="POST" and re.fullmatch(r"blog/v3/draft-posts/[^/]+/publish",path.rstrip("/")):
        pid=path.rstrip("/").split("/")[-2]
        draft=api("GET","blog/v3/draft-posts/"+pid)["draftPost"]
        require_unique_cover(draft)
    if isinstance(body,dict) and method=="PATCH" and path.startswith("blog/v3/draft-posts/") and body.get("action") in ("UPDATE_PUBLISH","UPDATE_SCHEDULE") and "media" not in body.get("draftPost",{}):
        # A newly published draft must not bypass the image gate. Text-only
        # updates to an already published post leave the historical cover intact.
        pid=path.rstrip("/").split("/")[-1]
        try:api("GET","blog/v3/posts/"+pid)
        except RuntimeError as e:
            if "HTTP 404" not in str(e):raise
            draft=api("GET","blog/v3/draft-posts/"+pid)["draftPost"]
            require_unique_cover(draft)
    if isinstance(body,dict) and ((method=="POST" and path.rstrip("/")=="blog/v3/draft-posts" and body.get("publish") is True) or (method=="PATCH" and path.startswith("blog/v3/draft-posts/") and body.get("action") in ("UPDATE_PUBLISH","UPDATE_SCHEDULE") and "media" in body.get("draftPost",{}))):
        require_unique_cover(body["draftPost"])
    # All importers share this publication gateway, including DOE originals.
    if method=="POST" and path.rstrip("/")=="blog/v3/draft-posts" and isinstance(body,dict) and body.get("publish") is True:
        import editorial_links as EL
        post=body.get("draftPost",{})
        rich=post.get("richContent",{})
        nodes=rich.get("nodes")
        if isinstance(nodes,list):
            if _editorial_index is None:
                try:_editorial_index=EL.load_archive(api)
                except Exception as ex:
                    logging.warning("Índice editorial indisponível; usar destinos oficiais confirmados: %s",type(ex).__name__)
                    _editorial_index={}
            linked,count=EL.enrich(nodes,post.get("title",""),_editorial_index,post.get("seoSlug",""),post.get("firstPublishedDate",""))
            nodes[:]=linked
            logging.info("HIPERLINKS pré-publicação | %d novos | %s",count,post.get("title",""))
    r=w.request(method,"https://www.wixapis.com/"+path,json=body,timeout=40)
    if not r.ok: raise RuntimeError(f"Wix {method} {path.split('?')[0]}: HTTP {r.status_code}")
    return r.json()
def pages(path,key,fieldsets=()):
    offset=0
    while True:
        query={"query":{"paging":{"limit":100,"offset":offset}}}
        if fieldsets: query["fieldsets"]=list(fieldsets)
        d=api("POST",path,query)
        rows=d.get(key,[])
        yield from rows
        offset+=len(rows)
        if not rows or offset>=int(d.get("pagingMetadata",{}).get("total",offset)): break
def norm(s):
    return re.sub(r"\W+"," ",unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().lower()).strip()
def senate_chrome(text):
    """Recognize only non-editorial blocks from the Senado page template."""
    t=" ".join(text.split())
    if not t:return False
    if re.fullmatch(r"(?:Compartilhe este conteúdo no (?:WhatsApp|Facebook|X|Telegram|LinkedIn)\s*)+",t,re.I):return True
    if re.fullmatch(r"Da Agência Senado\s*\|\s*\d{2}/\d{2}/\d{4},?\s*\d{1,2}h\d{2}",t,re.I):return True
    return bool(re.fullmatch(r"IMPRIMIR|Opções:\s*Download",t,re.I) or re.match(r"^MAIS NOTÍCIAS SOBRE:",t,re.I))
def senate_excerpt(title, paragraphs, preferred=""):
    """Keep the original subtitle, or use a short verbatim lead; never page chrome."""
    def clean(t):return " ".join((t or "").split())
    candidate=clean(preferred)
    if not candidate or senate_chrome(candidate) or re.search(r"Compartilhe este conteúdo no",candidate,re.I):
        candidate=next((clean(t) for t in paragraphs if len(clean(t))>=35 and norm(clean(t))!=norm(title)
                        and not senate_chrome(t) and not re.match(r"^(Áudio original|Assistir ao vídeo original|Conteúdo audiovisual original|CRÉDITOS E FONTES|REVISÃO EDITORIAL|Fonte e matéria original)",clean(t),re.I)),"")
    if len(candidate)>250:
        ends=[m.end() for m in re.finditer(r"[.!?](?=\s|$)",candidate[:250]) if m.end()>=70]
        if ends: candidate=candidate[:ends[-1]]
        else: candidate=candidate[:247].rsplit(" ",1)[0].rstrip(" ,;:")+"…"
    return candidate
def para(s,url=None):
    return {"type":"PARAGRAPH","nodes":[{"type":"TEXT","textData":{"text":s,"decorations":[{"type":"LINK","linkData":{"link":{"url":url}}}] if url else []}}],"paragraphData":{}}
def download(url):
    for attempt in range(3):
        try:
            r=public_get(url,timeout=20,headers={"User-Agent":"O Estopim editorial RSS reader/1.0","Accept":"*/*"})
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt==2: raise
            time.sleep(2**attempt)
@lru_cache(maxsize=256)
def import_remote_media(url,kind,audio_format=None):
    name=urlsplit(url).path.split("/")[-1] or "original"
    payload={"url":url,"mediaType":kind,"displayName":name,"private":False}
    if audio_format:
        payload["displayName"]=name.rsplit(".",1)[0]+"."+audio_format
        payload["mimeType"]=AUDIO_MIME[audio_format]
    d=api("POST","site-media/v1/files/import",payload)["file"]
    for _ in range(12):
        if d.get("operationStatus")=="READY" and d.get("media") and int(d.get("sizeInBytes") or 0)>0: return d
        if d.get("operationStatus")=="FAILED": break
        time.sleep(3)
        f=api("POST","site-media/v1/files/get-files",{"fileIds":[d["id"]]})
        rows=f.get("files",[])
        if rows: d=rows[0]
    raise ValueError("Mídia não confirmada READY")
def validate_image_file(f):
    info=f.get("media",{}).get("image",{})
    info=info.get("image",info)
    if f.get("operationStatus")!="READY" or not f.get("id") or not int(f.get("sizeInBytes") or 0) or not int(info.get("width") or 0) or not int(info.get("height") or 0):
        raise ValueError("Imagem sem arquivo ou dimensões válidas")
    url="https://static.wixstatic.com/media/"+f["id"]
    with public_get(url,timeout=15,stream=True,headers={"Range":"bytes=0-2047"}) as r:
        r.raise_for_status()
        if not r.headers.get("Content-Type","").lower().startswith("image/") or not next(r.iter_content(2048),b""):
            raise ValueError("Imagem indisponível no CDN Wix")
    return f

def upload_original_image(url):
    from PIL import Image,ImageOps
    from io import BytesIO
    # Public original URL only; preserve original bytes when compatible.
    with public_get(url,timeout=(8,25),stream=True,headers={"User-Agent":"Mozilla/5.0 (compatible; O Estopim editorial reader/1.0)","Accept":"image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8"}) as r:
        r.raise_for_status()
        if urlsplit(r.url).scheme!="https":raise ValueError("Redirecionamento de imagem inseguro")
        data=bytearray()
        for chunk in r.iter_content(65536):
            data.extend(chunk)
            if len(data)>30*1024*1024:raise ValueError("Imagem excede 30 MB")
    im=Image.open(BytesIO(data))
    if min(im.size)<100:raise ValueError("Imagem de origem é miniatura ou rastreador")
    fmt=im.format
    im.verify()
    mime={"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp","GIF":"image/gif"}.get(fmt)
    if not mime:
        im=ImageOps.exif_transpose(Image.open(BytesIO(data))).convert("RGB")
        buf=BytesIO();im.save(buf,format="JPEG",quality=95);data=buf.getvalue();mime="image/jpeg"
    ext={"image/jpeg":"jpg","image/png":"png","image/webp":"webp","image/gif":"gif"}[mime]
    name="estopim-original-"+hashlib.sha256(bytes(data)).hexdigest()[:20]+"."+ext
    signed=api("POST","site-media/v1/files/generate-upload-url",{"mimeType":mime,"fileName":name,"sizeInBytes":str(len(data)),"private":False})["uploadUrl"]
    r=requests.put(signed,data=bytes(data),headers={"Content-Type":mime},timeout=40)
    r.raise_for_status()
    f=r.json()["file"]
    for _ in range(12):
        if f.get("operationStatus")=="READY":return validate_image_file(f)
        if f.get("operationStatus")=="FAILED":break
        time.sleep(2)
        rows=api("POST","site-media/v1/files/get-files",{"fileIds":[f["id"]]}).get("files",[])
        if rows:f=rows[0]
    raise ValueError("Upload direto da fotografia não confirmado")
 
@lru_cache(maxsize=256)
def verified_image(url):
    if urlsplit(url).scheme!="https" or not urlsplit(url).hostname:raise ValueError("URL original de imagem inválida")
    try:
        return validate_image_file(import_remote_media(url,"IMAGE"))
    except Exception as ex:
        logging.warning("Importação remota da imagem falhou; tentando upload binário: %s",type(ex).__name__)
        return upload_original_image(url)

def media(url,kind,audio_format=None):
    if kind=="IMAGE":return verified_image(url)
    return import_remote_media(url,kind,audio_format)

def date_of(e):
    v=e.get("published_parsed") or e.get("updated_parsed")
    if not v: raise ValueError("Data original ausente")
    return datetime(*v[:6],tzinfo=timezone.utc).isoformat()
def text_of(node):
    return node.get_text(" ",strip=True) if node else ""
def photo(img,source):
    parent=img.find_parent("figure") or img.find_parent(class_="foto-com-creditos") or img.find_parent(class_="image-container") or img.find_parent(class_="materia__midia")
    credit=(parent.select_one(".materia__creditos-imagem, .credito-foto, .midia-creditos, .credito, figcaption") if parent else None)
    caption=text_of(credit) or img.get("credito","")
    # Native Senate special reports attach credits to a gallery anchor or a
    # short caption directly beside the image, rather than a figure.
    if source=="Agência Senado" and img.find_parent(class_="container-infomateria"):
        if "overlayImg" in img.get("class",[]):
            anchor=img.find_parent("a")
            description=(anchor.get("title","") or anchor.get("alt","")) if anchor else ""
            if re.search(r"\b(?:Foto|Imagem|Crédito)\s*:",description,re.I):
                caption=caption or description
            if not caption:
                section=img.find_parent("section")
                if section:
                    group=text_of(section)
                    if "Agência Brasil" in group or "Agência Senado" in group or "Divulgação/" in group:
                        caption="Créditos coletivos da galeria original: "+group
        elif "image-richtext" in img.get("class",[]):
            detail=text_of(img.parent)
            if re.match(r"^(?:Foto|Imagem|Crédito)\s*:",detail,re.I) and len(detail)<240:
                caption=caption or detail
        elif img.find_parent("figure"):
            special=img.find_parent(class_="container-infomateria")
            outer=special.find_parent("body") if special else None
            if outer:
                info=next((text_of(x) for x in outer.select(".Arrange--middle .text-center.l-mb-l span") if re.match(r"^Infografia\s*:",text_of(x),re.I)),"")
                if info and "/arte-" in (img.get("src","")):
                    caption=caption or info
    caption=caption or img.get("title","")
    raw=next((x for x in (img.get("data-original"),img.get("data-echo"),img.get("data-lazy-src"),img.get("data-src"),img.get("src")) if x and not x.startswith(("data:","blob:")) and not re.search(r"(?:placeholder|spacer|blank\.gif|transparent\.gif)",x,re.I)),None)
    candidates=[]
    for srcset in (img.get("data-srcset"),img.get("srcset")):
        for item in (srcset or "").split(","):
            parts=item.strip().split()
            if parts and not parts[0].startswith(("data:","blob:")):
                rank=float(parts[-1][:-1]) if len(parts)>1 and re.fullmatch(r"\d+(?:\.\d+)?[wx]",parts[-1]) else 0
                candidates.append((rank,parts[0]))
    if candidates:raw=max(candidates)[1]
    if not raw: raise ValueError("Imagem original sem URL")
    # Republicação fotográfica autorizada pela direção editorial; preservar a
    # atribuição publicada pela agência, inclusive quando o crédito é de terceiro.
    scope=parent or img
    lic=scope.select_one('a[rel~="license"], a[href*="creativecommons.org/licenses/"], a[href*="creativecommons.org/publicdomain/"]')
    license_url=(lic.get("href","") if lic else "") or img.get("data-license","")
    # The publisher has confirmed authorization for the agency-supplied photos.
    # A third-party photographer credit alone is not an explicit prohibition.
    # Keep explicit prohibitions subject to individual permission verification.
    if re.search(r"\b(proibida reproducao|reproducao proibida|reproducao nao autorizada|todos os direitos reservados|all rights reserved)\b",norm(caption)) and not re.search(r"^https://creativecommons\.org/(licenses/(by|by-sa)/|publicdomain/)",license_url):
        raise ValueError("Fotografia de terceiro sem licença de republicação confirmada")
    attribution=(caption or "Crédito individual não informado na fonte; conferir manualmente")+" | Fonte: "+source
    if license_url: attribution+=" | Licença informada: "+license_url
    return raw,attribution,img.get("alt","")
# Curated alternatives: each file was inspected on its individual Wikimedia Commons
# page. Confirm the current license and creator again before downloading.
@lru_cache(maxsize=32)
def commons_image(filename,description):
    r=public_get("https://commons.wikimedia.org/w/api.php",params={"action":"query","titles":"File:"+filename,"prop":"imageinfo","iiprop":"url|mime|size|extmetadata","format":"json","formatversion":2},headers={"User-Agent":"O Estopim RSS editorial importer (https://www.oestopim.com.br)"},timeout=20)
    r.raise_for_status()
    info=r.json()["query"]["pages"][0]["imageinfo"][0]
    meta=info["extmetadata"]
    license_name=meta.get("LicenseShortName",{}).get("value","")
    license_url=meta.get("LicenseUrl",{}).get("value","")
    author=BeautifulSoup(meta.get("Artist",{}).get("value",""),"html.parser").get_text(" ",strip=True)
    if not re.fullmatch(r"CC BY(?:-SA)? (?:2\.[05]|3\.0|4\.0)(?: [A-Za-z]+)?",license_name) or not license_url.startswith("https://creativecommons.org/licenses/") or not author:
        raise ValueError("Licença da alternativa não confirmada")
    if info.get("mime") not in ("image/jpeg","image/png") or not info.get("width") or info["width"]<500: raise ValueError("Alternativa sem resolução adequada")
    if urlsplit(info["url"]).hostname!="upload.wikimedia.org": raise ValueError("URL Wikimedia inválida")
    caption=f"Imagem de arquivo/ilustrativa — {description}. Autor: {author}. Licença: {license_name} ({license_url}). Fonte: {info['descriptionurl']}."
    return info["url"],caption,description
@lru_cache(maxsize=128)
def search_commons_candidates(title):
    # Search only openly licensed repositories; match substantive terms, not arbitrary results.
    stop=set("para com sem sobre entre depois contra pelo pela pelos pelas brasil agencia governo federal nacional nesta neste nesta novo nova novas novos mais sera foram hoje noticia pernambuco estado estados abre abertura credito creditos suplementar suplementares milhao milhoes bilhao bilhoes reais secretaria ministerio recurso recursos valor valores publica publicacao anunciou anuncia divulga divulgou medida medidas programa projeto publica aprovado aprova aprovada".split())
    terms=[t for t in norm(title).split() if len(t)>3 and t not in stop and not t.isdigit()]
    if len(set(terms))<3: raise ValueError("Tema sem termos específicos suficientes para validar uma capa alternativa")
    queries=[" ".join(terms[:8])," ".join(terms[:5])," ".join(terms[:3])]
    candidates=[]
    seen=set()
    for q in dict.fromkeys(queries):
        try:
            r=public_get("https://commons.wikimedia.org/w/api.php",params={"action":"query","generator":"search","gsrsearch":q+" filetype:bitmap","gsrnamespace":6,"gsrlimit":24,"prop":"imageinfo","iiprop":"url|mime|size|extmetadata","format":"json","formatversion":2},headers={"User-Agent":"O Estopim RSS editorial importer (https://www.oestopim.com.br)"},timeout=12)
            r.raise_for_status()
            for item in r.json().get("query",{}).get("pages",[]):
                info=(item.get("imageinfo") or [{}])[0]
                meta=info.get("extmetadata",{})
                def val(k):
                    value=meta.get(k,{}).get("value","") or ""
                    return BeautifulSoup(value,"html.parser").get_text(" ",strip=True) if "<" in value else value.strip()
                name=val("LicenseShortName"); license_url=val("LicenseUrl"); author=val("Artist")
                if not re.fullmatch(r"https://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)/?",license_url): continue
                if not author or not name or info.get("mime") not in ("image/jpeg","image/png","image/webp") or info.get("width",0)<800 or info.get("height",0)<450: continue
                file_url=info.get("url",""); page_url=info.get("descriptionurl","")
                if urlsplit(file_url).hostname!="upload.wikimedia.org" or urlsplit(page_url).hostname!="commons.wikimedia.org": continue
                if any(x in norm(val("Restrictions")+" "+val("Permission")) for x in ["non commercial","no derivatives","all rights reserved","copyrighted"]): continue
                description=item.get("title","").removeprefix("File:")
                metadata=norm(description+" "+val("ImageDescription"))
                words=set(metadata.split())
                match=set(terms)&words
                # Conservative subject match: three specific words and a consecutive pair from the headline.
                if len(match)<max(3,(len(set(terms[:8]))+1)//2):continue
                if not any(re.search(r"\b"+re.escape(a+" "+b)+r"\b",metadata) for a,b in zip(terms[:8],terms[1:8])):continue
                caption=f"Imagem ilustrativa/de arquivo, não registra necessariamente o fato noticiado. Autor: {author}. Fonte: {page_url}. Licença: {name} ({license_url})."
                if file_url not in seen:
                    seen.add(file_url)
                    candidates.append((file_url,caption,description))
                if len(candidates)>=12:return tuple(candidates)
        except requests.HTTPError as ex:
            if ex.response is not None and ex.response.status_code in (403,429):raise
            logging.warning("Busca Commons indisponível: %s",type(ex).__name__)
        except Exception as ex:
            logging.warning("Busca Commons indisponível: %s",type(ex).__name__)
    if candidates:return tuple(candidates)
    raise ValueError("Nenhuma fotografia licenciada com pertinência confirmada")
def search_commons(title):
    return search_commons_candidates(title)[0]
def curated_cover(e,source):
    headline=norm(e.title)
    if re.search(r"\b(criosfera|geleiras|recuo das areas congeladas|derretimento do gelo)\b",headline):
        return commons_image("20210125 The Cryosphere - Floating and grounded ice - imbalance - climate change.png","Ilustração científica de arquivo sobre a criosfera e o desequilíbrio das massas de gelo")
    if source=="Agência CNJ de Notícias" and re.search(r"\b(cnj|judiciario|justica|tribunais)\b",headline):
        return commons_image("Sede cnj premium.jpg","Sede do Conselho Nacional de Justiça em fotografia de arquivo; não representa o evento noticiado")
    if source=="Tribunal de Contas da União":
        return commons_image("130 anos de atividade do Tribunal de Contas da União (TCU) (52691015693).jpg","Solenidade dos 130 anos do TCU, imagem de arquivo; não representa o evento atual")
    if source=="Jornal da USP" and re.search(r"\b(usp|universidade de sao paulo)\b",headline):
        return commons_image("University of Sao Paulo campus 2016 008.jpg","Campus da Universidade de São Paulo em fotografia de arquivo de 2016; não representa a pesquisa ou o evento atual")
    if re.search(r"\b(violencia contra (as )?mulheres|violencia contra a mulher|laco branco|feminicidio)\b",headline):
        return commons_image("Violência Contra Mulher (52732425094).jpg","Imagem ilustrativa sobre violência contra a mulher")
    if re.search(r"\b(lula|presidente lula)\b",headline):
        return commons_image("Lula da Silva 01.01.2023.jpg","Luiz Inácio Lula da Silva em imagem de arquivo de 2023")
    if re.search(r"\b(copa do brasil|copa do mundo feminina|futebol|gremio|palmeiras)\b",headline):
        return commons_image("Football pitch.jpg","Campo de futebol; não é imagem do jogo ou evento noticiado")
    if re.search(r"\b(queimadas|incendios florestais|incendios na regiao norte)\b",headline):
        return commons_image("Forest landscape after wildfire.jpg","Paisagem florestal após incêndio, Botucatu (SP), foto de arquivo")
    if re.search(r"\b(tv brasil|televisao|programacao infantil)\b",headline):
        return commons_image("Câmera - RBS TV Pelotas 2.jpg","Câmera de televisão em imagem de arquivo; não representa o estúdio da TV Brasil")
    if source=="Agência Senado" and any(x in e.link for x in ("/audios/","/materias/","/infomaterias/","/especiais/","/videos/")):
        return commons_image("Plenário do Senado (54471612026).jpg","Plenário do Senado Federal em foto de arquivo; não representa a sessão atual")
    raise ValueError("Não há capa alternativa licenciada e pertinente")
def alternate_cover(e,source):
    # Never choose an image solely by publisher, category or broad keyword.
    return search_commons(e.title)
def upload_illustration(title,labels):
    # Original graphic, not a synthetic news photograph. No paid AI calls.
    from PIL import Image,ImageDraw,ImageFont
    from io import BytesIO
    import textwrap
    topic=next((x for x in sorted(labels) if x not in ("Brasil","Notícias")),"Notícias")
    palette={"Saúde":(20,88,102),"Economia":(36,80,56),"Educação":(60,73,118),"Clima e Meio Ambiente":(41,95,65),"Esportes":(53,91,58),"Cultura":(89,52,84),"Tecnologia":(41,60,106),"Judiciário":(78,66,54),"Política":(64,65,68)}
    bg=palette.get(topic,(40,45,51))
    im=Image.new("RGB",(1200,675),bg); d=ImageDraw.Draw(im)
    font="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    small="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    d.rectangle((0,0,17,675),fill="#d20000")
    for x in range(780,1450,85): d.line((x,0,x-500,675),fill=tuple(min(v+12,255) for v in bg),width=2)
    d.text((72,60),"O ESTOPIM  /  "+topic.upper(),font=ImageFont.truetype(font,28),fill="#ffffff")
    d.line((72,112,1128,112),fill="#ffffff",width=2)
    d.text((72,160),"ILUSTRAÇÃO",font=ImageFont.truetype(font,76),fill="#ffffff")
    d.text((72,250),"EDITORIAL",font=ImageFont.truetype(font,76),fill="#ffffff")
    d.rectangle((72,380,1128,565),fill=(255,255,255))
    clean=" ".join(title.split())
    font_size=32
    while font_size>=20:
        ft=ImageFont.truetype(font,font_size)
        lines=textwrap.wrap(clean,width=max(22,int(980/(font_size*.57))))
        if len(lines)<=4 and all(d.textlength(x,font=ft)<=980 for x in lines): break
        font_size-=2
    for i,line in enumerate(lines[:4]): d.text((96,402+i*(font_size+7)),line,font=ft,fill="#111111")
    d.text((72,611),"ARTE GRÁFICA AUTOMÁTICA · NÃO É REGISTRO FOTOGRÁFICO",font=ImageFont.truetype(small,22),fill="#ffffff")
    buf=BytesIO();im.save(buf,format="JPEG",quality=90);data=buf.getvalue()
    name="estopim-ilustracao-"+hashlib.sha256(title.encode()).hexdigest()[:16]+".jpg"
    signed=api("POST","site-media/v1/files/generate-upload-url",{"mimeType":"image/jpeg","fileName":name,"sizeInBytes":str(len(data)),"private":False})["uploadUrl"]
    r=requests.put(signed,data=data,headers={"Content-Type":"image/jpeg"},timeout=40)
    if not r.ok: raise RuntimeError("Upload da arte editorial: HTTP "+str(r.status_code))
    f=r.json()["file"]
    for _ in range(12):
        if f.get("operationStatus")=="READY" and f.get("media") and int(f.get("sizeInBytes") or 0)>0:
            return f,"Ilustração editorial gráfica criada automaticamente pelo O Estopim. Não é fotografia nem registro documental do fato. Sem IA generativa."
        if f.get("operationStatus")=="FAILED": break
        time.sleep(3)
        rows=api("POST","site-media/v1/files/get-files",{"fileIds":[f["id"]]}).get("files",[])
        if rows:f=rows[0]
    raise RuntimeError("Arte editorial não confirmada READY")
def resolve_cover(e,source,cover,caption,labels):
    if cover:
        try:return media(cover,"IMAGE"),caption
        except Exception as ex:logging.warning("Capa original não importada: %s",str(ex))
    if e is not None and source in EDITORIAL_HOSTS:
        try:
            selector=next(f[3] for f in FEEDS if f[1]==source)
            u,credit=original_cover_for_history(e.link,source,selector,e.title)
            return media(u,"IMAGE"),credit
        except Exception as ex:logging.warning("Alternativas de origem indisponíveis: %s",str(ex))
    if e is not None:
        try:
            u,credit,_=alternate_cover(e,source)
            return media(u,"IMAGE"),credit
        except Exception as ex:logging.warning("Fotografia alternativa pertinente não confirmada: %s",type(ex).__name__)
    # Never generate the public warning card. Missing cover is a recoverable draft.
    return None,"Fotografia original indisponível; recuperação automática pendente."

# Exact, reviewed companion reports and licensed archive files. Never select
# unrelated news or change historical covers; the same uniqueness gate applies.
RELATED_COVER_RULES = (
    ("Agência Senado", r"\bizalci\b.*\bauditores independentes\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/10/izalci-exalta-trabalha-dos-auditores-independentes-em-sessao-especial",)),
    ("Agência Senado", r"\bcancer de prostata\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/09/cas-aprova-campanhas-sobre-cancer-de-prostata-em-locais-de-grande-circulacao",)),
    ("Agência Senado", r"\bcdh\b.*\bpornografia\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/11/participantes-de-audiencia-alertam-para-efeitos-do-consumo-de-pornografia",)),
    ("Agência Senado", r"\bstreaming\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/09/senado-aprova-regulacao-do-streaming-que-vai-a-sancao",)),
    ("Agência Senado", r"\bbancos e presidios\b.*\bcangaco\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/09/avancam-regras-para-planos-de-defesa-contra-roubo-a-banco-e-ataque-a-presidio",)),
    ("Agência Senado", r"\baliquota da cbs\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/09/senado-fixa-em-10-5-a-aliquota-de-referencia-da-cbs-novo-tributo-para-2027","https://www12.senado.leg.br/noticias/materias/2026/12/09/comissao-do-senado-aprova-contribuicao-sobre-bens-e-servicos-de-10-5-para-2027")),
    ("Agência Senado", r"\bcredito rural\b.*\businas solares\b", ("https://www12.senado.leg.br/noticias/materias/2026/12/10/comissao-aprova-uso-de-credito-rural-para-pequenas-usinas-de-energia-solar",)),
    ("Agência Câmara", r"\bpec do ajuste fiscal\b", ("https://www.camara.leg.br/noticias/1328732-camara-aprova-pec-do-ajuste-fiscal-em-dois-turnos-proposta-foi-promulgada-nesta-sexta-feira","https://www.camara.leg.br/noticias/1328515-pec-do-ajuste-fiscal-motta-anuncia-acordo-para-retirar-limite-a-repasses-aos-estados","https://www.camara.leg.br/noticias/1328416-deputados-analisam-pec-do-ajuste-fiscal-vinda-do-senado-acompanhe","https://www.camara.leg.br/noticias/1328507-camara-aprova-em-1o-turno-o-texto-base-da-pec-do-ajuste-fiscal-acompanhe")),
    ("Radioagência Nacional", r"\bqueimadas no para\b.*\bintoxicacao\b", ("https://agenciabrasil.ebc.com.br/meio-ambiente/noticia/2026-12/povos-indigenas-cobram-medidas-contra-queimadas-em-santarem","https://agenciabrasil.ebc.com.br/justica/noticia/2026-12/governo-libera-rs-1-milhao-para-ajuda-no-combate-a-queimadas-no-para","https://agenciabrasil.ebc.com.br/saude/noticia/2026-12/pessoa-intoxicada-por-fumaca-das-queimadas-morre-em-santarem-no-para")),
)
ARCHIVE_COVER_RULES = (
    (r"\bmega sena\b", (("Loteria Mega-Sena (2011).jpg","Loteria Mega-Sena em fotografia de arquivo de 2011; não representa o sorteio atual"),)),
    (r"\bpec do ajuste fiscal\b", (
        ("Plenário do Congresso - 55285040444.jpg","Plenário da Câmara em sessão legislativa de arquivo; não é a votação da PEC atual"),
        ("Plenário do Congresso - 55284858383.jpg","Plenário da Câmara em deliberação de arquivo; não é a votação atual"),
        ("Plenário do Congresso - 55284943729.jpg","Sessão legislativa anterior na Câmara; não é a votação atual"),
        ("Plenário do Congresso - 55284711316.jpg","Plenário da Câmara em sessão anterior; não é a votação atual"),
        ("Plenário do Congresso - 55284808151.jpg","Deliberação legislativa anterior; não é a votação atual"),
    )),
    (r"\bcancer de prostata\b", (("Novembro Azul.jpg","Campanha de prevenção ao câncer de próstata em foto de arquivo"),("Caminhão da Braspress com campanha de conscientização da luta contra o câncer de próstata.jpg","Campanha de conscientização sobre câncer de próstata em foto de arquivo"))),
    (r"\bstreaming\b", (("Netflix button remote (40062279010).jpg","Controle remoto com botão de serviço de streaming; fotografia ilustrativa de arquivo"),("Netflix button on Sharp Aquos remote 20131106.jpg","Controle remoto de televisão com acesso a streaming; fotografia de arquivo"))),
)
@lru_cache(maxsize=64)
def related_cover_candidates(source, url):
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname != EDITORIAL_HOSTS.get(source):
        raise ValueError("Origem da reportagem relacionada não confirmada")
    response=download(url)
    if urlsplit(response.url).scheme != "https" or urlsplit(response.url).hostname != EDITORIAL_HOSTS.get(source):
        raise ValueError("Redirecionamento da reportagem relacionada não confirmado")
    soup=BeautifulSoup(response.content,"html.parser")
    if re.search(r"\b(reproducao proibida|reproducao nao autorizada)\b",norm(soup.get_text(" ",strip=True))):
        raise ValueError("Restrição expressa de reprodução na reportagem relacionada")
    selector=next(f[3] for f in FEEDS if f[1]==source)
    return tuple((u,credit+" | Fotografia de reportagem relacionada ao mesmo assunto: "+response.url)
                 for u,credit in original_photo_candidates(soup,soup.select_one(selector),source,response.url)
                 if "credito individual nao informado" not in norm(credit))

# Reviewed companions for the 17 December feed backlog; exact canonical URLs only.
# Existing credit/license and unique-cover checks still apply to every candidate.
REVIEWED_RELATED_BY_URL = {
    "https://www12.senado.leg.br/noticias/audios/2026/12/vai-a-camara-projeto-de-reducao-da-fracao-minima-de-parcelamento-de-imoveis-rurais": [
        "https://www12.senado.leg.br/noticias/materias/2026/12/16/senado-aprova-reducao-da-area-minima-para-parcelamento-de-imoveis-rurais",
        "https://www12.senado.leg.br/noticias/materias/2026/12/10/cra-aprova-reducao-da-fracao-minima-de-parcelamento-de-imoveis-rurais"
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/prioridade-no-minha-casa-a-familias-que-tenham-criancas-com-cancer-vai-a-sancao": [
        "https://www12.senado.leg.br/noticias/materias/2026/12/16/familias-de-jovens-com-cancer-terao-prioridade-no-minha-casa-minha-vida"
    ],
    "https://www12.senado.leg.br/noticias/videos/2026/12/projeto-da-poderes-ao-cade-para-fiscalizar-plataformas-digitais": [
        "https://www12.senado.leg.br/noticias/materias/2026/12/16/regulamentacao-dos-mercados-digitais-vai-a-sancao"
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/senado-aprova-incentivos-para-compra-de-reciclados-de-cooperativas-de-catadores": [
        "https://www12.senado.leg.br/noticias/materias/2026/12/16/senado-estende-incentivo-tributario-a-reciclagem-copa-2027-e-outros-setores"
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/senadores-autorizam-circulacao-de-tratores-em-acostamentos": [
        "https://www12.senado.leg.br/noticias/materias/2026/12/16/volta-a-camara-permissao-para-trator-circular-em-acostamento-de-rodovia"
    ],
    "https://www.camara.leg.br/noticias/1330807-camara-aprova-projeto-que-permite-circulacao-de-tratores-em-acostamento-texto-segue-para-sancao": [
        "https://www.camara.leg.br/noticias/1325734-camara-analisa-incentivos-a-copa-do-mundo-feminina-de-futebol-copia-copia-copia-copia-copia",
        "https://www.camara.leg.br/noticias/1234844-comissao-aprova-permissao-para-trafego-de-trator-em-acostamento-de-rodovia/"
    ],
    "https://agenciabrasil.ebc.com.br/radioagencia-nacional/inovacao/audio/2026-12/acervo-da-biblioteca-nacional-sera-usado-para-desenvolver-ia": [
        "https://agenciabrasil.ebc.com.br/economia/noticia/2026-12/acervo-da-biblioteca-nacional-sera-usado-para-criar-ia-brasileira"
    ]
}
REVIEWED_ARCHIVE_BY_URL = {
    "https://agenciabrasil.ebc.com.br/radioagencia-nacional/inovacao/audio/2026-12/acervo-da-biblioteca-nacional-sera-usado-para-desenvolver-ia": [
        [
            "Interior, Biblioteca Nacional do RJ.jpg",
            "Interior da Biblioteca Nacional no Rio de Janeiro, foto de arquivo; não representa a assinatura do protocolo"
        ]
    ],
    "https://agenciabrasil.ebc.com.br/radioagencia-nacional/geral/audio/2026-12/corpo-do-cacique-raoni-e-enterrado-apos-dois-dias-de-cerimonias": [
        [
            "Cacique Raoni.jpeg",
            "Cacique Raoni Metuktire em retrato de arquivo; não registra as cerimônias fúnebres"
        ],
        [
            "Raoni.jpg",
            "Cacique Raoni Metuktire em retrato de 2007; não registra o funeral"
        ]
    ],
    "https://agenciabrasil.ebc.com.br/radioagencia-nacional/saude/audio/2026-12/sao-paulo-confirma-segunda-morte-no-estado-por-mpox-em-2026": [
        [
            "Mpox Virus Particles.jpg",
            "Micrografia eletrônica colorizada de partículas do vírus mpox, imagem científica de arquivo; não é amostra do paciente"
        ],
        [
            "Mpox Virus Particle.jpg",
            "Micrografia eletrônica colorizada de partícula do vírus mpox; imagem científica de arquivo"
        ],
        [
            "Mpox Virus (52862091457).jpg",
            "Micrografia eletrônica de partículas do vírus mpox, imagem científica ilustrativa"
        ]
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/aprovada-regulamentacao-de-corretoras-de-ativos-virtuais": [
        [
            "Casascius coin.jpg",
            "Representação física de bitcoin, fotografia ilustrativa sobre ativos virtuais"
        ],
        [
            "Physical bitcoin statistic coin.JPG",
            "Representação física de bitcoin, fotografia ilustrativa sobre ativos virtuais"
        ]
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/politica-nacional-de-diagnostico-laboratorial-no-sus-vai-a-sancao": [
        [
            "Lab worker with blood samples.jpg",
            "Profissional organizando amostras de sangue em laboratório; imagem ilustrativa de arquivo, não representa unidade do SUS"
        ]
    ],
    "https://www.camara.leg.br/noticias/1330737-camara-aprova-regras-sobre-cobranca-por-custos-de-armazenamento-de-energia-em-baterias": [
        [
            "Commercial-main-battery-Polaron-Solar.jpg",
            "Sistema comercial de armazenamento de energia em baterias; imagem ilustrativa, não representa o empreendimento noticiado"
        ]
    ],
    "https://www12.senado.leg.br/noticias/audios/2026/12/senadores-autorizam-circulacao-de-tratores-em-acostamentos": [
        [
            "Tractors on a Highway.jpg",
            "Tratores em rodovia em Uganda, fotografia de arquivo ilustrativa; não representa rodovia brasileira"
        ]
    ],
    "https://www.camara.leg.br/noticias/1330807-camara-aprova-projeto-que-permite-circulacao-de-tratores-em-acostamento-texto-segue-para-sancao": [
        [
            "Tractor on the road.jpg",
            "Trator em trânsito na Tanzânia, fotografia de arquivo ilustrativa; não representa rodovia brasileira"
        ]
    ]
}
REVIEWED_ARCHIVE_BY_URL.update({
    "https://agenciabrasil.ebc.com.br/meio-ambiente/noticia/2026-12/chuva-e-ventos-fortes-provocam-transtornos-em-municipios-do-rio": [
        [
            "Tempestade no Rio de Janeiro visto do Pão de Açúcar.jpg",
            "Tempestade no Rio de Janeiro vista do Pão de Açúcar em 2014; fotografia de arquivo, não representa o temporal noticiado"
        ]
    ],
    "https://www.camara.leg.br/noticias/1330857-camara-aprova-aumento-de-pena-para-quem-praticar-roubo-usando-capacete-ou-mascara": [
        [
            "Full-Face Helmet 9274.jpg",
            "Capacete integral de motociclista em imagem ilustrativa; não é objeto apreendido nem registro de crime"
        ],
        [
            "Motorcycle helmet.jpg",
            "Capacete de motociclista em imagem ilustrativa; não representa objeto apreendido"
        ]
    ],
    "https://www12.senado.leg.br/noticias/materias/2026/12/17/senado-aprova-reajuste-para-servidores-da-camara-texto-vai-a-sancao": [
        [
            "Camaradeputados2006.jpg",
            "Plenário da Câmara dos Deputados em julho de 2006; foto de arquivo, não representa a votação atual"
        ],
        [
            "Plenário do Congresso - 49649052613.jpg",
            "Plenário da Câmara durante sessão conjunta do Congresso em 2020; foto de arquivo, não representa a votação atual"
        ]
    ],
    "https://agenciagov.ebc.com.br/noticias/202612/camara-dos-deputados-aprova-pl-de-regulamentacao-da-negociacao-das-relacoes-de-trabalho-no-servico-publico": [
        [
            "Brazilprotesters.jpg",
            "Servidores federais da área ambiental manifestam-se por reestruturação da carreira em Brasília, em 2010; foto de arquivo, não representa a deliberação atual"
        ],
        [
            "Trade union demonstration in Brasilia.jpg",
            "Manifestação sindical em Brasília, imagem de arquivo; não representa a votação atual"
        ]
    ],
    "https://agenciagov.ebc.com.br/noticias/202612/codefat-ratifica-duas-parcelas-adicionais-do-seguro-desemprego-em-tupancireta-rs": [
        [
            "Carteiradetrabalho.jpg",
            "Distribuição de carteiras de trabalho em Brasília em 2007; imagem de arquivo ilustrativa sobre direitos trabalhistas, não representa a calamidade em Tupanciretã"
        ]
    ]
})

REVIEWED_ARCHIVE_BY_URL["https://agenciabrasil.ebc.com.br/radioagencia-nacional/internacional/audio/2026-12/diminuem-chances-de-encontrar-sobreviventes-em-explosao-na-india"] = [["Coal mine in West bengal.jpg","Mina de carvão em Bengala Ocidental, Índia, fotografia de arquivo de 2017; não representa o local nem o resgate do acidente noticiado"]]


def reviewed_cover_candidates(e,source):
    canonical=e.link.split("#")[0].rstrip("/")
    for url in REVIEWED_RELATED_BY_URL.get(canonical,()):
        try:
            yield from related_cover_candidates(source,url)
        except Exception as ex:
            logging.warning("Fotografia de reportagem relacionada indisponível: %s | %s",str(ex),url)
    for filename,description in REVIEWED_ARCHIVE_BY_URL.get(canonical,()):
        try:
            u,credit,_=commons_image(filename,description)
            yield u,credit
        except Exception as ex:
            logging.warning("Fotografia de arquivo indisponível: %s | %s",str(ex),filename)
    headline=norm(e.title)
    for agency,pattern,urls in RELATED_COVER_RULES:
        if source!=agency or not re.search(pattern,headline):continue
        for url in urls:
            if url==e.link:continue
            try:
                yield from related_cover_candidates(source,url)
            except Exception as ex:
                logging.warning("Fotografia de reportagem relacionada indisponível: %s | %s",str(ex),url)
    for pattern,files in ARCHIVE_COVER_RULES:
        if not re.search(pattern,headline):continue
        for filename,description in files:
            try:
                u,credit,_=commons_image(filename,description)
                yield u,credit
            except Exception as ex:
                logging.warning("Fotografia de arquivo indisponível: %s | %s",str(ex),filename)

def infomateria_inline_body(soup,title):
    """Recognize only a bounded, titled long-form report with its own credits."""
    # The native long-form template separates its byline and credits from the
    # actual .container-infomateria. Confirm both exact title and credit block.
    native=soup.select_one(".container-infomateria")
    if native and not native.find(["nav","footer"]):
        headings=native.select("h1,h2,h3")
        paragraphs=[p for p in native.select("p") if len(text_of(p))>=60]
        credits=soup.select(".Arrange--middle .text-center.l-mb-l span")
        byline=next((text_of(x) for x in credits if re.match(r"^Reportagem\s*:",text_of(x),re.I)),"")
        if any(norm(text_of(h))==norm(title) for h in headings) and len(paragraphs)>=3 and byline:
            return native,re.sub(r"^Reportagem\s*:\s*","",byline,flags=re.I)
    for heading in soup.find_all(["h1","h2","h3"]):
        if norm(heading.get_text(" ",strip=True))!=norm(title):continue
        for root in heading.parents:
            if root.name in ("html","body","[document]"):break
            paragraphs=[p for p in root.find_all("p") if len(p.get_text(" ",strip=True))>=60]
            if len(paragraphs)<3:continue
            credit=next((x for x in root.find_all(["p","div","span","li"]) if re.match(r"^Reportagem\s*:",x.get_text(" ",strip=True),re.I) and len(x.get_text(" ",strip=True))<240),None)
            if not credit:continue
            # Exclude an ancestor containing unrelated article headings or page navigation.
            if root.find(["nav","footer"]):continue
            author=re.sub(r"^Reportagem\s*:\s*","",credit.get_text(" ",strip=True),flags=re.I)
            if not author:continue
            # Return the original DOM, preserving text, citations, illustrations and credits.
            return root,author
    return None,""

def resolve_new_cover(e,source,cover,caption,labels):
    """Select a licensed, unique cover before publication; do not reserve rejected candidates."""
    seen=set()
    def try_candidate(url,credit):
        if not url or url in seen:return None
        seen.add(url)
        try:
            m=media(url,"IMAGE")
            require_unique_cover({"media":{"wixMedia":{"image":{"id":m["id"]}}}},reserve=False)
            return m,credit
        except Exception as ex:
            logging.warning("Candidata de capa rejeitada: %s | %s",str(ex),url)
            return None
    result=try_candidate(cover,caption)
    if result:return result
    try:
        response=download(e.link)
        if urlsplit(response.url).hostname!=EDITORIAL_HOSTS.get(source):raise ValueError("Origem editorial não confirmada")
        soup=BeautifulSoup(response.content,"html.parser")
        selector=next(f[3] for f in FEEDS if f[1]==source)
        for url,credit in original_photo_candidates(soup,soup.select_one(selector),source,response.url)[:12]:
            result=try_candidate(url,credit)
            if result:return result
    except Exception as ex:logging.warning("Alternativas de origem indisponíveis: %s",str(ex))
    for url,credit in reviewed_cover_candidates(e,source):
        result=try_candidate(url,credit)
        if result:return result
    try:
        for url,credit,_ in search_commons_candidates(e.title):
            result=try_candidate(url,credit)
            if result:return result
    except Exception as ex:logging.warning("Fotografia alternativa pertinente não confirmada: %s",str(ex))
    return None,"Fotografia original indisponível; recuperação automática pendente."

def audio_url(raw,base,hosts):
    if not isinstance(raw,str) or not raw.strip(): return ""
    u=urlsplit(urljoin(base,raw.strip()))
    host=u.hostname or ""
    if u.scheme not in ("http","https") or u.username or not any(host==h or host.endswith("."+h) for h in hosts):
        return ""
    query=u.query
    if host=="audios.ebc.com.br":
        # The newsroom links to the same file for play and download.
        query="&".join(part for part in query.split("&") if part.split("=",1)[0] not in ("download","filename"))
    return urlunsplit(("https",u.netloc,u.path,query,""))

def audio_enclosures(e):
    return [u for x in e.get("enclosures",[]) if (u:=x.get("href"))
            and (x.get("type","").lower().startswith("audio/") or urlsplit(u).path.rsplit(".",1)[-1].lower() in AUDIO_MIME)]

def audio_article(e,source):
    path=urlsplit(e.link).path.strip("/").split("/")
    return (source=="Radioagência Nacional" or bool(audio_enclosures(e))
            or any(part in ("audio","audios","radio") for part in path))

def discover_audio(e,source,s,body,url):
    hosts=AUDIO_HOSTS[source]
    roots=[node for node in (body,s.select_one("#audio, .conteudo-noticia")) if node is not None]
    players=[player for root in roots for player in root.select("audio, amp-audio")]
    controls=s.select(".noticia-play-btns [data-source], .noticia-play-btns a.btn-download-audio[href], "
                     ".noticia-play-btns a[download], "
                     "#audio a[download], #audio [data-audio], .materia__audio [data-audio]")
    candidates=audio_enclosures(e)
    required=audio_article(e,source) or bool(players or controls)
    for player in players:
        alternatives=[player.get("src"),player.get("data-src")]
        alternatives.extend(n.get("src") or n.get("data-src") for n in player.select("source"))
        playable=next((u for raw in alternatives if (u:=audio_url(raw,url,hosts))),None)
        if playable: candidates.append(playable)
    for control in controls:
        raw=control.get("data-source") or control.get("data-audio") or control.get("href")
        if raw and raw!="#": candidates.append(raw)
    for root in roots:
        for anchor in root.select("a[href]"):
            raw=anchor["href"]
            if re.search(r"/@@audio/|\.(mp3|m4a|wav|aac)(?:[?#]|$)",raw,re.I):
                candidates.append(raw)
    originals=list(dict.fromkeys(u for raw in candidates if (u:=audio_url(raw,url,hosts))))
    if originals: return originals,True

    for meta in s.select('meta[property="og:audio:secure_url"], meta[property="og:audio:url"], meta[property="og:audio"], [itemprop="audio"] [itemprop="contentUrl"]'):
        u=audio_url(meta.get("content") or meta.get("href"),url,hosts)
        if u: return [u],True
    # Some audio pages place the single recording in player configuration.
    if required and source in ("Agência Brasil","Radioagência Nacional","Agência Gov"):
        raw_markup=str(s).replace(r"\/","/")
        files=list(dict.fromkeys(re.findall(r'https?://audios\.ebc\.com\.br/[^\s"<>]+?\.(?:mp3|m4a|wav|aac)(?:\?[^\s"<>]*)?',raw_markup,re.I)))
        if len(files)==1:
            return [audio_url(files[0],url,hosts)],True
    return [],required

def audio_format(header):
    if header.startswith(b"ID3"): return "mp3"
    if len(header)>=2 and header[0]==255 and header[1]&224==224:
        return "mp3" if header[1]&6 else "aac"
    if header[4:8]==b"ftyp": return "m4a"
    if header[:4]==b"RIFF" and header[8:12]==b"WAVE": return "wav"
    raise ValueError("Arquivo de áudio original em formato não reconhecido")

def upload_verified_audio(original,digest,size,kind):
    """Upload already downloaded original bytes, if remote Wix import fails."""
    mime=AUDIO_MIME[kind]
    name="estopim-audio-"+digest.hex()[:24]+"."+kind
    signed=api("POST","site-media/v1/files/generate-upload-url",{"mimeType":mime,"fileName":name,"sizeInBytes":str(size),"private":False})["uploadUrl"]
    with original.open("rb") as stream:
        r=requests.put(signed,data=stream,headers={"Content-Type":mime,"Content-Length":str(size)},timeout=(10,90))
    r.raise_for_status()
    f=r.json()["file"]
    for _ in range(12):
        if f.get("operationStatus")=="READY" and f.get("media") and int(f.get("sizeInBytes") or 0)>0:return f
        if f.get("operationStatus")=="FAILED":break
        time.sleep(2)
        rows=api("POST","site-media/v1/files/get-files",{"fileIds":[f["id"]]}).get("files",[])
        if rows:f=rows[0]
    raise ValueError("Upload integral do áudio não confirmado")

def download_recording(url,hosts,filename):
    digest=hashlib.sha256()
    size=0
    with public_get(url,stream=True,timeout=30,headers={"Accept-Encoding":"identity","User-Agent":"O Estopim editorial reader/1.0 (https://www.oestopim.com.br)","Accept":"audio/*,*/*;q=0.8"}) as response:
        response.raise_for_status()
        if response.status_code!=200 or not audio_url(response.url,url,hosts):
            raise ValueError("Download integral em endereço autorizado não confirmado")
        chunks=response.iter_content(256*1024)
        first=next(chunks,b"")
        kind=audio_format(first)
        with filename.open("wb") as f:
            f.write(first)
            digest.update(first)
            size=len(first)
            for chunk in chunks:
                f.write(chunk)
                digest.update(chunk)
                size+=len(chunk)
        expected=response.headers.get("Content-Length")
        if expected and size!=int(expected):
            raise ValueError("Download de áudio interrompido")
    return digest.digest(),size,kind

def recording_duration(path):
    result=subprocess.run(
        ["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=duration:format=duration","-of","json",str(path)],
        check=True,capture_output=True,text=True,timeout=30,
    )
    data=json.loads(result.stdout)
    stream=data.get("streams",[])
    if not stream: raise ValueError("Arquivo sem faixa de áudio")
    return float(stream[0].get("duration") or data.get("format",{}).get("duration") or 0)

@lru_cache(maxsize=128)
def verified_recording(url,source):
    with TemporaryDirectory(prefix="estopim-audio-") as temp:
        original=Path(temp)/"original"
        hosted=Path(temp)/"wix"
        digest,size,kind=download_recording(url,AUDIO_HOSTS[source],original)
        try:
            file=media(url,"AUDIO",kind)
        except (ValueError,RuntimeError,requests.RequestException) as ex:
            logging.warning("Transferência remota do áudio falhou; upload do original validado | %s",type(ex).__name__)
            file=upload_verified_audio(original,digest,size,kind)
        wix_url=audio_url(file.get("url"),"https://music.wixstatic.com",("wixstatic.com",))
        if urlsplit(wix_url).path.rsplit(".",1)[-1].lower() not in AUDIO_MIME:
            wix_url=audio_url("https://music.wixstatic.com/mp3/"+file["id"],"https://music.wixstatic.com",("wixstatic.com",))
        if urlsplit(wix_url).path.rsplit(".",1)[-1].lower() not in AUDIO_MIME:
            raise ValueError("URL do áudio importado não confirmada")
        wix_digest,wix_size,_=download_recording(wix_url,("wixstatic.com",),hosted)
        if digest!=wix_digest:
            # Wix may change the encoding or tags. In that case check both real durations.
            if not shutil.which("ffprobe"):
                raise ValueError("A cópia Wix difere do original e não pôde ser validada")
            duration=recording_duration(original)
            wix_duration=recording_duration(hosted)
            if duration<=0 or wix_duration<=0 or abs(duration-wix_duration)>0.25:
                raise ValueError("Duração da cópia Wix diverge da gravação original")
        else:
            info=file.get("media",{}).get("audio",{})
            duration=float(info.get("audio",info).get("duration") or 0)/1000
            if not duration and shutil.which("ffprobe"): duration=recording_duration(original)
            if duration<=0: raise ValueError("Duração da gravação original não confirmada")
        logging.info("Áudio integral confirmado | %s | original=%d bytes | Wix=%d bytes | %.2f s",url,size,wix_size,duration)
        return wix_url,round(duration),digest.hex()

def render_audio(originals,required,source,author):
    if required and not originals:
        raise AudioPending("Gravação original não localizada na fonte")
    nodes=[]
    credits=[]
    label="Rádio Senado" if source=="Agência Senado" else source
    seen_recordings=set()
    seen_wix_urls=set()
    for url in originals:
        try:
            wix_url,duration,digest=verified_recording(url,source)
        except (ValueError,RuntimeError,requests.RequestException,subprocess.SubprocessError) as ex:
            raise AudioPending(str(ex)) from ex
        # Different play/download links may point to exactly the same recording.
        if digest in seen_recordings or wix_url in seen_wix_urls:
            logging.info("Áudio duplicado omitido | %s",url)
            continue
        seen_recordings.add(digest)
        seen_wix_urls.add(wix_url)
        nodes.append(para(AUDIO_LABEL+source,wix_url))
        credit=label if norm(label)==norm(author) else label+" | "+author
        if duration: credit+=" | Duração: "+str(duration)+" s"
        credits.append((AUDIO_CREDIT[:-1],credit,url))
    return nodes,credits

def author_portrait(s,author,source,base):
    """Only portraits explicitly attached to a matching author by the source."""
    def person_name(value):
        return norm(re.sub(r"^\s*(por|reportagem\s*:|de)\s+","",str(value or ""),flags=re.I).split(" - ")[0].strip())
    target=person_name(author)
    if not target or target==person_name(source) or re.match(r"^(da |agencia |radio |tv |redacao )",target):return ""
    candidates=[]
    def visit(value):
        if isinstance(value,list):
            for item in value:visit(item)
        elif isinstance(value,dict):
            types=value.get("@type",[])
            if isinstance(types,str):types=[types]
            if any(str(t).rsplit("/",1)[-1]=="Person" for t in types) and person_name(value.get("name"))==target:
                image=value.get("image")
                if isinstance(image,dict):image=image.get("url") or image.get("contentUrl")
                if isinstance(image,str):candidates.append(image)
            for item in value.values():
                if isinstance(item,(dict,list)):visit(item)
    for script in s.select('script[type="application/ld+json"]'):
        try:visit(json.loads(script.string or script.get_text()))
        except (ValueError,TypeError,RecursionError):pass
    for card in s.select('[itemprop="author"], [rel="author"], .autor-noticia, .autor, .author, .documentByLine, .materia__creditos'):
        name=card.select_one('[itemprop="name"]')
        actual=person_name(text_of(name) if name else text_of(card))
        for img in card.select('img[src], img[data-src], [itemprop="image"][content]'):
            alt=person_name(img.get("alt"))
            if (actual==target and img.get("itemprop")=="image") or alt==target:
                candidates.append(img.get("content") or img.get("data-src") or img.get("src"))
    host=urlsplit(base).hostname or ""
    allowed=(host,"ebc.com.br","senado.leg.br","senado.gov.br","camara.leg.br","wixstatic.com")
    for raw in candidates:
        if not isinstance(raw,str):continue
        url=urljoin(base,raw);parts=urlsplit(url)
        if parts.scheme!="https" or parts.username or not any(parts.hostname==h or (parts.hostname or "").endswith("."+h) for h in allowed if h):continue
        try:
            file=verified_image(url)
            if file.get("id"):
                return "https://static.wixstatic.com/media/"+file["id"]
        except Exception as ex:
            logging.warning("Retrato autoral não confirmado | %s | %s",source,type(ex).__name__)
    return ""

def extract(e,source,selector,include_cover=True):
    url=e.link
    if urlsplit(url).scheme!="https": raise ValueError("URL não HTTPS")
    page_response=download(url)
    if urlsplit(page_response.url).hostname!=EDITORIAL_HOSTS.get(source):raise ValueError("Origem editorial não confirmada")
    s=BeautifulSoup(page_response.content,"html.parser")
    body=s.select_one(selector)
    audio,needs_audio=discover_audio(e,source,s,body,page_response.url)
    audio_first=audio_article(e,source) or (needs_audio and source=="Agência Gov" and "/distribuicao/" in url)
    # Audiovisual releases are their own format, not incomplete textual articles.
    if not needs_audio and ((source=="Agência Senado" and "/videos/" in url) or (source=="Agência Gov" and "/distribuicao/" in url)):
        root=s.select_one("#video" if source=="Agência Senado" else ".conteudo-noticia")
        if not root:raise ValueError("Material audiovisual original não localizado")
        video=root.select_one("iframe[src]" if source=="Agência Senado" else "video source[src], video[src]")
        if not video:raise ValueError("Vídeo original não localizado")
        target=urljoin(url,video["src"])
        u=urlsplit(target)
        if u.scheme!="https" or u.hostname not in ("www.youtube.com","youtube.com","videos.ebc.com.br"):raise ValueError("Origem audiovisual não confirmada")
        title=text_of(root.select_one("h1")) or e.title
        summary=text_of(root.select_one(".resumo-noticia-conteudo, .descricao-video, .video-description"))
        blocks=[("text",title,None)]
        if summary and norm(summary)!=norm(title):blocks.append(("text",summary,None))
        blocks.append(("rich",[("Assistir ao vídeo original — "+source,target)],"p"))
        candidates=original_photo_candidates(s,root,source,page_response.url) if include_cover else []
        cover,caption=candidates[0] if candidates else ("","")
        return blocks,("TV Senado" if source=="Agência Senado" else "Agência Gov"),cover,caption,summary,[],False,""
    special_credit=""
    # Senate's special long-form reports use a separate template.
    if source=="Agência Senado" and "/especiais/" in url:
        special=s.select_one(".container-infomateria")
        if special:
            for tag in special.select("p"):
                if re.match(r"^\s*Reportagem\s*:",text_of(tag),re.I):
                    special_credit=text_of(tag);break
            for tag in special.select("nav, .navbar-sticky--sociais, .navbarx, .modal, .header-paralax, .suspen-menu-info--social, script, style, button"):
                if tag.parent:tag.decompose()
            # Preserve the report's text and embedded material in original order.
            body=special
    # Infomaterias are linked AMP stories; the outer page is just a wrapper.
    if source=="Agência Senado" and "/infomaterias/" in url:
        inline,inline_author=infomateria_inline_body(s,e.title)
        if inline is not None:
            body=inline;special_credit=inline_author
            # The post title is already rendered by Wix. Drop responsive
            # duplicate title banners, not the editorial paragraphs.
            for tag in list(body.select(".header-paralax, .titulo-responsive")):
                if tag.parent and not tag.select_one("p,img,figure"):tag.decompose()
        frame=s.select_one("iframe.JanelaEmbed[src], iframe[src*='webstories.senado.leg.br']") if inline is None else None
        if frame:
            story_url=urljoin(url,frame["src"])
            if urlsplit(story_url).scheme=="https" and urlsplit(story_url).hostname=="webstories.senado.leg.br":
                story_response=download(story_url)
                if urlsplit(story_response.url).scheme!="https" or urlsplit(story_response.url).hostname!="webstories.senado.leg.br":raise ValueError("Origem da reportagem visual não confirmada")
                story=BeautifulSoup(story_response.content,"html.parser")
                original=story.select_one("amp-story")
                inline,inline_author=infomateria_inline_body(story,e.title)
                if inline is not None:
                    body=inline;special_credit=inline_author
                    for node in body.select("[href], [src], [data-src]"):
                        for attr in ("href","src","data-src"):
                            if node.get(attr):node[attr]=urljoin(story_response.url,node[attr])
                if inline is None and original and original.get("publisher")=="Agência Senado":
                    body=s.new_tag("div")
                    for page in original.select("amp-story-page"):
                        for t in page.select("h1,h2,h3,p"):
                            if text_of(t) and norm(text_of(t))!=norm(e.title):body.append(BeautifulSoup(str(t),"html.parser").find(t.name))
                    # Original story remains available in its designed format, including images.
                    p=s.new_tag("p");link=s.new_tag("a",href=story_url);link.string="Veja a reportagem visual original da Agência Senado.";p.append(link);body.append(p)
                    special_credit="Agência Senado (reportagem visual; créditos individuais no conteúdo original)"
    if source=="Agência Senado" and "/audios/" in url:
        body=s.select_one("#audio [itemprop=articleBody], #audio .texto-noticia, #audio .descricao-audio, #audio .audio-description, #texto, #parent-fieldname-text, [itemprop=articleBody]") or s.select_one("#audio")
    if not body and source=="Agência Senado":
        body=s.select_one("#texto, #materia, .texto-materia, .conteudo-materia, [itemprop=articleBody], .materia-conteudo")
    if audio_first and not (body and body.select_one("p,h2,h3,h4,blockquote,li")):
        body=s.new_tag("div")
        summary=s.select_one('meta[property="og:description"]')
        if summary and summary.get("content"):
            p=s.new_tag("p");p.string=summary["content"];body.append(p)
    if not body: raise ValueError("Corpo editorial não localizado com segurança")
    page=norm(s.get_text(" ",strip=True))
    official_text={"Agência Brasil":"agenciabrasil.ebc.com.br","Radioagência Nacional":"agenciabrasil.ebc.com.br","Agência Senado":"www12.senado.leg.br","Agência Câmara":"www.camara.leg.br","Agência Gov":"agenciagov.ebc.com.br"}
    permitted=official_text.get(source)==urlsplit(url).hostname
    if not permitted and not any(x in page for x in ["reproducao e gratuita desde que citada a fonte","reproducao autorizada","reproducao permitida desde que citada a fonte","reproducao das noticias e autorizada"]):
        raise ValueError("Autorização integral não confirmada")
    by=s.select_one(".materia__creditos, .autor-noticia, .assinatura-noticia-conteudo, .autor, [rel=author], .author, .documentByLine")
    author=special_credit or text_of(by) or e.get("author","")
    if source=="Agência Câmara": author=re.sub(r"\s*[-–]\s*\d{2}/\d{2}/\d{4}.*$","",author).strip()
    if not author and needs_audio: author="Rádio Senado" if source=="Agência Senado" else source
    if not author and source=="Agência Senado" and "/videos/" in url: author="TV Senado"
    # Publisher confirmed republication rights for official Agência Gov material.
    # Do not invent a person's byline when the official page is unsigned.
    if not author and source=="Agência Gov" and urlsplit(url).hostname==EDITORIAL_HOSTS.get(source):
        author="Agência Gov (fonte institucional; autoria individual não informada)"
    if not author: raise ValueError("Autoria não localizada")
    if any(x in norm(author) for x in ["reuters","agence france presse","associated press","agencia efe","sputnik","afp","lusa","rtp","agencia lupa"]): raise ValueError("Texto de parceiro externo")
    if any(x in page for x in ["reproducao proibida","reproducao nao autorizada"]): raise ValueError("Restrição expressa de reprodução")
    for x in body.select("script, style, nav, aside, noscript, .related, .noticias-relacionadas, audio, amp-audio, .noticia-play-btns"): x.decompose()
    if source=="Agência Senado":
        # Remove the template's own controls before extracting or checking blocks.
        for tag in list(body.select("p,h2,h3,h4,li")):
            if tag.parent and senate_chrome(text_of(tag)):tag.decompose()
    for x in body.select("img"):
        raw=x.get("src","")
        if re.search(r"/ebc\.(png|gif)(\?|$)",raw) or (x.get("width")=="1" and x.get("height")=="1") or re.search(r"width\s*:\s*1px",x.get("style","")): x.decompose()
    for tbl in body.select("table"):
        # Preserve every row and every cell; never summarize or truncate the data.
        replacement=s.new_tag("div")
        for tr in tbl.select("tr"):
            cells=tr.find_all(["th","td"],recursive=False)
            if not cells: continue
            p=s.new_tag("p")
            for i,cell in enumerate(cells):
                if i:p.append(" | ")
                for child in list(cell.contents):p.append(child)
            replacement.append(p)
        tbl.replace_with(replacement)
    for obj in body.select("iframe, video"):
        replacement=s.new_tag("p");a=s.new_tag("a",href=url)
        a.string="Conteúdo audiovisual original — acessar na fonte."
        replacement.append(a);obj.replace_with(replacement)
    cover=caption=""
    if include_cover:
        candidates=original_photo_candidates(s,body,source,page_response.url)
        if candidates:cover,caption=candidates[0]
    # Prepare in-order blocks and preserve the original hyperlinks and embedded photos.
    blocks=[]
    for tag in body.select("p,h2,h3,h4,blockquote,li,img"):
        if tag.name=="img":
            try:
                raw,cred,alt_text=photo(tag,source)
                image_url=urljoin(url,raw)
                if urlsplit(image_url).scheme!="https": raise ValueError("URL da imagem original não HTTPS")
                blocks.append(("image",image_url,cred,alt_text))
            except ValueError:
                blocks.append(("omitted","Imagem interna original indisponível para importação; inserção manual pendente.",None))
            continue
        if tag.find_parent(["p","blockquote","li"]): continue
        if not text_of(tag): continue
        if tag.name=="blockquote":
            blocks.append(("text",text_of(tag),None));continue
        from bs4 import NavigableString
        spans=[]
        for t in tag.descendants:
            if not isinstance(t,NavigableString): continue
            if not str(t).strip(): 
                if spans: spans.append((" ",None))
                continue
            a=t.find_parent("a")
            link=urljoin(url,a.get("href","")) if a and a.get("href") else None
            if link and urlsplit(link).scheme!="https": link=None
            spans.append((str(t),link))
        if spans: blocks.append(("rich",spans,tag.name))
    # Ensure no ordinary editorial block was silently lost during extraction.
    def squash(t):return " ".join(t.split())
    extracted=[squash("".join(t for t,_ in b[1]) if b[0]=="rich" else b[1]) for b in blocks if b[0] in ("rich","text")]
    from collections import Counter
    expected=Counter(squash(t.get_text()) for t in body.select("p,h2,h3,h4,blockquote,li") if not t.find_parent(["p","blockquote","li"]) and t.get_text().strip() and t.name!="blockquote")
    actual=Counter(extracted)
    if expected-actual:raise ValueError("Extração incompleta: bloco editorial original não preservado")
    if not audio_first and sum(len(t) for t in extracted)<120: raise ValueError("Texto original possivelmente incompleto")
    sub=s.select_one(".materia__subtitulo, .linha-fina-noticia, .resumo-noticia-conteudo, .subtitulo, .subtitle")
    subtitle=text_of(sub)
    if source=="Agência Senado" and (senate_chrome(subtitle) or re.search(r"Compartilhe este conteúdo no",subtitle,re.I)):
        subtitle=""
    if source=="Agência Senado" and "/infomaterias/" in url and body.get("class") and "container-infomateria" in body.get("class",[]):
        for tag in s.select(".Arrange--middle .text-center.l-mb-l span"):
            credit=text_of(tag)
            if ":" in credit and len(credit)<300:
                key,value=credit.split(":",1)
                if norm(key) in ("edicao","pesquisa e edicao de fotos","edicao de imagens e multimidia","infografia","foto de capa"):
                    blocks.append(("credit",key.strip()+" (original)",value.strip()))
        blocks.append(("rich",[("Acesse também a reportagem visual original, com as galerias e a diagramação da Agência Senado.",url)],"p"))
    portrait=author_portrait(s,author,source,page_response.url)
    return blocks,author,urljoin(url,cover) if cover else "",caption,subtitle,audio,needs_audio,portrait
def render_blocks(blocks,credits):
    nodes=[]
    for b in blocks:
        if b[0]=="image":
            try:
                f=media(b[1],"IMAGE")
            except Exception:
                credits.append(("Imagem interna","Arquivo original indisponível para importação; inserção manual pendente. "+b[2],None))
                continue
            info=f.get("media",{}).get("image",{})
            info=info.get("image",info)
            width=info.get("width"); height=info.get("height")
            if not width or not height:
                credits.append(("Imagem interna","Dimensões do arquivo original não confirmadas; inserção manual pendente. "+b[2],None));continue
            nodes.append({"type":"IMAGE","nodes":[],"imageData":{"containerData":{"width":{"size":"CONTENT"},"alignment":"CENTER"},"image":{"src":{"id":f["id"]},"width":width,"height":height},"altText":b[3]}})
            credits.append(("Imagem interna",b[2],None))
        elif b[0]=="omitted":
            credits.append(("Imagem interna",b[1],None))
        elif b[0]=="credit":
            credits.append((b[1],b[2],None))
        elif b[0]=="rich":
            parts=[para(t,u)["nodes"][0] for t,u in b[1]]
            if b[2] in ("h2","h3","h4"): nodes.append({"type":"HEADING","nodes":parts,"headingData":{"level":int(b[2][1])}})
            else: nodes.append({"type":"PARAGRAPH","nodes":parts,"paragraphData":{}})
        else: nodes.append(para(b[1]))
    return nodes
def original_photo_candidates(s,body,source,url):
    # Only the actual article's own picture or its editorial social preview.
    # Do not use related stories, navigation, default sharing images or logos.
    selectors={
        "Agência Brasil":".container-imagem-noticia img, .imagem-noticia img, figure .img-materia, figure img",
        "Radioagência Nacional":".container-imagem-noticia img, .imagem-noticia img, figure img",
        "Agência Câmara":"figure.materia__midia img, .materia__midia img",
        "Agência Senado":"img.fonteslide, #linha1 img[credito], .noticia-imagem img, figure img",
        "Agência Gov":".foto-com-creditos img",
    }
    trusted={"agenciabrasil.ebc.com.br","imagens.ebc.com.br","agenciagov.ebc.com.br","www.camara.leg.br","www12.senado.leg.br","www.senado.leg.br","img.youtube.com","i.ytimg.com"}
    def usable(raw):
        target=urljoin(url,raw or "")
        u=urlsplit(target)
        if u.scheme!="https" or u.hostname not in trusted:return ""
        if re.search(r"(?:logo|placeholder|default[-_]?image|sem[-_]?foto|no[-_]?image|favicon|sprite|imagem[-_]?padrao|/themes/|/\\+\\+plone\\+\\+)",u.path,re.I):return ""
        return target
    found=[]
    def add(raw,credit):
        target=usable(raw)
        if target and target not in {x[0] for x in found}:found.append((target,credit))
    # For EBC, twitter:image:alt carries the actual photographer even when the
    # cover is outside the article-body element or the layout uses lazy pictures.
    meta_alt=s.select_one('meta[name="twitter:image:alt"], meta[property="og:image:alt"]')
    alt=meta_alt.get("content","").strip() if meta_alt else ""
    alt_credit=re.search(r"(?:Foto|Imagem|Crédito)\s*:\s*(.+)$",alt,re.I)
    # Metadata explicitly tied to the current article, not arbitrary pictures.
    meta=[m.get("content","") for m in s.select('meta[property="og:image:secure_url"],meta[property="og:image"],meta[name="twitter:image"]')]
    def basename(raw):
        from urllib.parse import unquote
        return unquote(urlsplit(raw or "").path).rsplit("/",1)[-1].lower()
    def prohibited(credit):
        return bool(re.search(r"\b(proibida reproducao|reproducao proibida|reproducao nao autorizada|todos os direitos reservados|all rights reserved)\b",norm(credit)))
    if source in ("Agência Brasil","Radioagência Nacional") and alt_credit and not prohibited(alt):
        for u in meta:add(u,alt_credit.group(1).strip()+" | Fonte: "+source)
    if source=="Agência Senado" and "/materias/" in url:
        # The verified article carousel sits beside the editorial text; its
        # image URL ends in /mural/imagem_materia, whereas og:image ends in
        # the filename. A basename comparison alone misses these photographs.
        article_path=urlsplit(url).path.rstrip("/")+"/"
        for im in s.select("#materia #carrosselFotos img.fonteslide[credito]"):
            try:
                raw,credit,_=photo(im,source)
                target=urljoin(url,raw)
                if urlsplit(target).path.startswith(article_path) and not prohibited(credit):
                    add(target,credit)
            except ValueError:continue
    if source=="Agência Senado" and "/infomaterias/" in url:
        native=s.select_one(".container-infomateria")
        if native:
            # Prefer original, credited climate/reportage photographs rather
            # than a generic institutional cover or an uncredited infographic.
            for im in native.select("img.overlayImg, img.image-richtext"):
                try:
                    raw,credit,_=photo(im,source)
                    if not prohibited(credit) and "credito individual nao informado" not in norm(credit):
                        if "overlayImg" in im.get("class",[]):
                            anchor=im.find_parent("a")
                            if not anchor or not re.search(r"\b(?:Foto|Imagem|Crédito)\s*:",anchor.get("title","") or anchor.get("alt",""),re.I):continue
                        add(raw,credit)
                except ValueError:continue
    if source=="Agência Senado" and "/videos/" in url:
        for raw in meta:
            m=re.fullmatch(r"https://(?:img\.youtube\.com|i\.ytimg\.com)/vi/([A-Za-z0-9_-]{11})/[^/?#]+(?:\?.*)?",raw)
            if m:
                credit="Miniatura oficial do vídeo da TV Senado, fornecida na publicação original | Fonte: Agência Senado / TV Senado"
                for variant in ("maxresdefault.jpg","hqdefault.jpg","mqdefault.jpg"):add("https://img.youtube.com/vi/"+m.group(1)+"/"+variant,credit)
    images=[]
    if source in ("Agência Brasil","Radioagência Nacional"):
        # Match the article's metadata to its figure rather than grabbing unrelated images.
        images=[im for im in s.select("figure img") if any(basename(v) and basename(v)==basename(m) for v in (im.get("src"),im.get("data-src"),im.get("data-echo"),im.get("data-original")) for m in meta)]
        if body:
            fig=body.find_previous("figure")
            if fig:images+=fig.select("img")
            images+=body.select("figure img")
    else:
        images=(body.select(selectors.get(source,"figure img")) if body else [])
        # Outside the editorial body accept only figures explicitly matching the article preview.
        images += [im for im in s.select(selectors.get(source,"figure img")) if any(basename(v) and basename(v)==basename(m) for v in (im.get("src"),im.get("data-src"),im.get("data-original")) for m in meta)]
    for im in images[:12]:
        try:
            raw,credit,_=photo(im,source)
            add(raw,credit)
        except ValueError:continue
    # Use the Gov download and preview of the same official image with actual credit.
    if source=="Agência Gov":
        credit=text_of(s.select_one(".foto-com-creditos .credito-foto"))
        if credit and not prohibited(credit):
            for raw in meta:add(raw,credit+" | Fonte: "+source)
    return found

def original_cover_for_history(url,source,selector,title):
    if urlsplit(url).scheme!="https" or urlsplit(url).hostname!=EDITORIAL_HOSTS.get(source):
        raise ValueError("Origem editorial não confirmada")
    response=download(url)
    if urlsplit(response.url).hostname!=EDITORIAL_HOSTS.get(source):
        raise ValueError("Redirecionamento fora da agência")
    soup=BeautifulSoup(response.content,"html.parser")
    candidates=original_photo_candidates(soup,soup.select_one(selector),source,response.url)
    if not candidates:raise ValueError("Fotografia editorial original não localizada")
    last=None
    for target,credit in candidates[:6]:
        try:
            media(target,"IMAGE")
            return target,credit
        except Exception as ex:last=ex
    raise ValueError("Fotografia original indisponível após alternativas oficiais: "+str(last))

def cover_id(post):
    return post.get("media",{}).get("wixMedia",{}).get("image",{}).get("id") or ""

def generated_cover_credit(nodes):
    return next((plain_node(n) for n in nodes if plain_node(n).startswith(("Imagem de capa:","Crédito da imagem:")) and any(t in plain_node(n) for t in ("Ilustração editorial gráfica criada automaticamente pelo O Estopim","Imagem ilustrativa/de arquivo","Imagem de arquivo/ilustrativa"))),"")

def restricted_cover(nodes):
    return next((plain_node(n) for n in nodes if plain_node(n).startswith(("Imagem de capa:","Crédito da imagem:")) and re.search(r"\b(proibida reproducao|reproducao proibida|reproducao nao autorizada)\b",norm(plain_node(n)))),"")

def confirmed_automatic_cover(post,credit):
    mid=cover_id(post)
    if not mid:return True
    if post.get("_image_unavailable"):return True
    if not credit:return False
    files=api("POST","site-media/v1/files/get-files",{"fileIds":[mid]}).get("files",[])
    f=next((x for x in files if x.get("id")==mid),{})
    if "Ilustração editorial gráfica criada automaticamente pelo O Estopim" in credit:
        # The file name must identify our automatically generated artwork for this title.
        expected="estopim-ilustracao-"+hashlib.sha256(post["title"].encode()).hexdigest()[:16]+".jpg"
        # Earlier imports also used PNG and generic names, with no external source.
        # The explicit generated-cover credit identifies the authorized recovery queue.
        return f.get("displayName")==expected or (not f.get("sourceUrl") and f.get("displayName","").lower() in ("image.png","image.jpg","image.jpeg"))
    # An old credit alone is insufficient: preserve manually replaced files.
    from urllib.parse import unquote
    src=urlsplit(f.get("sourceUrl",""))
    match=re.search(r"https://commons\.wikimedia\.org/wiki/File:([^\s]+)",credit)
    if src.hostname!="upload.wikimedia.org" or not match:return False
    filename=unquote(match.group(1).rstrip(".")).replace(" ","_")
    return unquote(src.path.rsplit("/",1)[-1]).replace(" ","_")==filename

def repair_missing_covers(posts,categories):
    candidates=[]
    for p in posts:
        slug=p.get("slug","")
        feed=next((x for x in FEEDS if slug.startswith("agencia-"+x[0]+"-")),None)
        if not feed:continue
        nodes=p.get("richContent",{}).get("nodes",[])
        if not nodes or p.get("hasUnpublishedChanges") is not False:continue
        credit=restricted_cover(nodes) or generated_cover_credit(nodes)
        if not cover_id(p) or credit or p.get("_image_unavailable"):candidates.append((p,feed,credit))
    # Rotate bounded batches to avoid repeatedly blocking the queue on missing source photos.
    candidates.sort(key=lambda x:(not bool(generated_cover_credit(x[0].get("richContent",{}).get("nodes",[]))),hashlib.sha256((datetime.now(timezone.utc).strftime("%Y-%m-%d-%H")+x[0]["id"]).encode()).hexdigest()))
    repaired=attempted=preserved=unavailable=0
    started=time.monotonic()
    for p,feed,credit in candidates:
        if attempted>=35 or time.monotonic()-started>300:break
        attempted+=1
        prefix,source,_,selector=feed
        try:
            restricted=bool(restricted_cover(p.get("richContent",{}).get("nodes",[])))
            if not restricted and not confirmed_automatic_cover(p,credit):
                # Preserve a real source file; a stale warning credit may be corrected below.
                if "Ilustração editorial gráfica" not in credit:
                    preserved+=1;continue
                f=next(iter(api("POST","site-media/v1/files/get-files",{"fileIds":[cover_id(p)]}).get("files",[])),{})
                if urlsplit(f.get("sourceUrl","")).hostname not in (EDITORIAL_HOSTS.get(source),"imagens.ebc.com.br"):
                    preserved+=1;continue
            pid=p["id"]
            original=original_source(p["richContent"]["nodes"])
            if not original or not p["slug"].startswith("agencia-"+prefix+"-"+hashlib.sha256(original.encode()).hexdigest()[:14]+"-"):
                raise ValueError("Vínculo com a publicação original não confirmado")
            if restricted:
                target,attribution="",""
                e=feedparser.FeedParserDict(title=p["title"],link=original)
            else:
                target,attribution="",""
                e=feedparser.FeedParserDict(title=p["title"],link=original)
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            labels={label for label,cid in categories.items() if cid in p.get("categoryIds",[])}
            if restricted:
                # Explicit restriction: choose a different, licensed photo, not the old image.
                u,attribution,_=alternate_cover(e,source)
                m=media(u,"IMAGE")
            else:
                m,attribution=resolve_cover(e,source,target,attribution,labels)
            if not m:raise ValueError("Arquivo original indisponível")
            # Re-read both records immediately before writing. Never publish pending edits.
            live=api("GET","blog/v3/posts/"+pid+"?fieldsets=RICH_CONTENT")["post"]
            if live.get("hasUnpublishedChanges") is not False or cover_id(live)!=cover_id(p):
                preserved+=1;continue
            draft=api("GET","blog/v3/draft-posts/"+pid+"?fieldsets=RICH_CONTENT")["draftPost"]
            rich=draft.get("richContent") or {}
            nodes=rich.get("nodes") or []
            if draft.get("hasUnpublishedChanges") is True or draft.get("status")!="PUBLISHED" or cover_id(draft)!=cover_id(live) or not nodes or original_source(nodes)!=original:
                preserved+=1;continue
            if nodes!=live.get("richContent",{}).get("nodes",[]):
                preserved+=1;continue
            if credit and (restricted_cover(nodes) or generated_cover_credit(nodes))!=credit:
                preserved+=1;continue
            updated=list(nodes)
            # Replace only a duplicated inline cover when it is the same old media ID.
            if cover_id(live):
                for i,n in enumerate(updated):
                    if n.get("type")=="IMAGE" and n.get("imageData",{}).get("image",{}).get("src",{}).get("id")==cover_id(live):
                        import copy
                        replacement_node=copy.deepcopy(n)
                        info=m.get("media",{}).get("image",{});info=info.get("image",info)
                        replacement_node["imageData"]["image"]={"src":{"id":m["id"]},"width":info["width"],"height":info["height"]}
                        replacement_node["imageData"]["altText"]=p["title"]
                        updated[i]=replacement_node
            replacement=para("Imagem de capa: "+attribution)
            index=next((i for i,n in enumerate(nodes) if plain_node(n)==credit and credit or plain_node(n).startswith(("Imagem de capa: Sem fotografia autorizada","Crédito da imagem: Sem fotografia autorizada","Imagem de capa: Fotografia original"))),None)
            if index is None:
                if not any(plain_node(n)==CREDITS_HEADING for n in updated):updated.append(para(CREDITS_HEADING))
                updated.append(replacement)
            else:updated[index]=replacement
            api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":{"id":pid,"memberId":draft["memberId"],"richContent":{**rich,"nodes":updated},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLISH"})
            after=verify_body(pid,updated)
            if cover_id(after)!=m["id"] or any(after.get(k)!=live.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds")):
                raise RuntimeError("Capa ou metadados não confirmados")
            repaired+=1;logging.info("Fotografia histórica original recuperada e verificada %s | %s",pid,p["title"])
        except Exception as ex:
            unavailable+=1;logging.warning("Fotografia histórica pendente %s | %s",p["id"],str(ex))
    logging.info("Fotografias históricas: candidatos=%d avaliados=%d recuperados=%d preservados=%d pendentes=%d",len(candidates),attempted,repaired,preserved,unavailable)
def plain_node(n):
    return n.get("textData",{}).get("text") or "".join(plain_node(x) for x in n.get("nodes",[]))
def node_links(n):
    for d in n.get("textData",{}).get("decorations",[]):
        if d.get("type")=="LINK":
            yield d.get("linkData",{}).get("link",{}).get("url","")
    for child in n.get("nodes",[]):
        yield from node_links(child)
def original_source(nodes):
    for n in nodes:
        if not plain_node(n).startswith("Fonte e matéria original:"):continue
        return next(node_links(n),"")
    return ""
def audio_links(nodes):
    return [url for n in nodes if plain_node(n).startswith(AUDIO_LABEL) for url in node_links(n)]
def verify_content(post,expected):
    # Compare ordered text blocks, including repetition, punctuation, and accents.
    # Ricos may split TEXT nodes; the concatenated text must remain intact.
    def signature(nodes):
        return [" ".join(plain_node(n).split()) for n in nodes if plain_node(n).strip()]
    saved=post.get("richContent",{}).get("nodes",[])
    if signature(saved)!=signature(expected):
        raise RuntimeError("Texto editorial não confirmado integralmente no Wix")
    if audio_links(saved)!=audio_links(expected):
        raise RuntimeError("Gravações do player não confirmadas no Wix")
    def image_ids(nodes):
        return [n.get("imageData",{}).get("image",{}).get("src",{}).get("id") for n in nodes if n.get("type")=="IMAGE"]
    if image_ids(saved)!=image_ids(expected):
        raise RuntimeError("Fotografias internas não confirmadas no Wix")
    import editorial_links as EL
    if EL.editorial_links(expected)-EL.editorial_links(saved):
        raise RuntimeError("Hiperlinks editoriais não confirmados no Wix")
def verify_body(id,expected):
    p=api("GET","blog/v3/posts/"+id+"?fieldsets=RICH_CONTENT")["post"]
    verify_content(p,expected)
    return p

def insert_audio(old,players,credits):
    # Keep the submitted body and credits, replacing only the pending audio.
    nodes=[n for n in old if not plain_node(n).startswith((AUDIO_PENDING,AUDIO_LABEL,AUDIO_CREDIT))]
    index=next((i for i,n in enumerate(nodes) if plain_node(n).startswith("Fonte e matéria original:")),len(nodes))
    nodes[index:index]=[para(k+": "+v,u) for k,v,u in credits]
    return players+nodes

def repair_duplicate_audio(posts):
    """Remove only confirmed identical recordings from published agency articles."""
    repaired=preserved=failed=0
    for p in posts:
        if not p.get("slug","").startswith(("agencia-senado-","agencia-camara-")):continue
        old=p.get("richContent",{}).get("nodes",[])
        players=[(i,n) for i,n in enumerate(old) if plain_node(n).startswith(AUDIO_LABEL)]
        if len(players)<2:continue
        try:
            seen=set()
            remove=set()
            with TemporaryDirectory(prefix="estopim-dedup-") as temp:
                for i,n in players:
                    links=list(node_links(n))
                    if len(links)!=1:continue
                    url=audio_url(links[0],"https://music.wixstatic.com",("wixstatic.com",))
                    if not url:continue
                    digest,_,_=download_recording(url,("wixstatic.com",),Path(temp)/"recording")
                    if digest in seen:remove.add(i)
                    else:seen.add(digest)
            if not remove:continue
            updated=[n for i,n in enumerate(old) if i not in remove]
            d=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            live=api("GET","blog/v3/posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["post"]
            rich=d.get("richContent",{})
            if d.get("hasUnpublishedChanges") or d.get("status")!="PUBLISHED" or rich.get("nodes",[])!=old or live.get("richContent",{}).get("nodes",[])!=old:
                preserved+=1;continue
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":{"id":p["id"],"memberId":d["memberId"],"richContent":{**rich,"nodes":updated}},"action":"UPDATE_PUBLISH"})
            after=verify_body(p["id"],updated)
            if any(after.get(k)!=p.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds")):
                raise RuntimeError("Metadados de publicação divergentes")
            repaired+=1
            logging.info("Áudios duplicados removidos=%d | %s",len(remove),p["slug"])
        except Exception as ex:
            failed+=1
            logging.warning("Deduplicação de áudio pendente %s: %s",p["id"],str(ex))
    logging.info("Deduplicação histórica de áudio: corrigidas=%d rascunhos preservados=%d falhas=%d",repaired,preserved,failed)

def repair_senate_navigation(posts):
    """Idempotent historical cleanup: leave images, players and original credit rows intact."""
    repaired=preserved=failed=0
    for p in posts:
        if not p.get("slug","").startswith("agencia-senado-"):continue
        old=p.get("richContent",{}).get("nodes",[])
        def clean_nodes(nodes):
            out=[];credits=False
            for n in nodes:
                t=plain_node(n).strip()
                if t==CREDITS_HEADING:credits=True
                if not credits and n.get("type") in ("PARAGRAPH","HEADING") and senate_chrome(t):continue
                out.append(n)
            return out
        cleaned=clean_nodes(old)
        dirty_excerpt=bool(re.search(r"Compartilhe este conteúdo no",p.get("excerpt") or "",re.I))
        if cleaned==old and not dirty_excerpt:continue
        try:
            d=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            rich=d.get("richContent",{})
            if d.get("hasUnpublishedChanges") or d.get("status")=="SCHEDULED" or rich.get("nodes",[])!=old:
                preserved+=1;continue
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            payload={"id":p["id"],"memberId":d["memberId"],"richContent":{**rich,"nodes":cleaned}}
            if dirty_excerpt or not p.get("customExcerpt"):
                body=[]
                for n in cleaned:
                    if plain_node(n).strip()==CREDITS_HEADING:break
                    if n.get("type")=="PARAGRAPH":body.append(plain_node(n))
                excerpt=senate_excerpt(p["title"],body)
                if excerpt:payload["excerpt"]=excerpt
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            after=verify_body(p["id"],cleaned)
            if re.search(r"Compartilhe este conteúdo no",after.get("excerpt") or "",re.I):
                raise RuntimeError("Linha fina ainda contém navegação")
            if any(after.get(k)!=p.get(k) for k in ("title","slug","memberId","firstPublishedDate","categoryIds","tagIds")):
                raise RuntimeError("Metadados de publicação divergentes")
            repaired+=1
        except Exception as ex:
            failed+=1;logging.warning("Limpeza Agência Senado pendente %s: %s",p["id"],str(ex))
    logging.info("Limpeza Agência Senado: corrigidas=%d rascunhos preservados=%d falhas=%d",repaired,preserved,failed)

def repair_incomplete_posts(posts,entries,live_ids):
    text_repaired=audio_repaired=drafts_published=pending=0
    for p in posts:
        slug=p.get("seoSlug") or p.get("slug","")
        feed=next((x for x in FEEDS if slug.startswith("agencia-"+x[0]+"-")),None)
        if not feed:continue
        _,source,_,selector=feed
        old=p.get("richContent",{}).get("nodes",[])
        if not old:continue
        live=p["id"] in live_ids
        audio_draft=not live and plain_node(old[0])==AUDIO_PENDING
        if not live and not audio_draft:continue
        marker=next((plain_node(n) for n in old if plain_node(n).startswith("Observação editorial: Nota de referência à fonte")),None)
        canonical=original_source(old)
        if not canonical:continue
        e=entries.get(canonical) or feedparser.FeedParserDict(title=p["title"],link=canonical)
        audio_credits=[plain_node(n) for n in old if plain_node(n).startswith(AUDIO_CREDIT)]
        missing_audio=((audio_article(e,source) or audio_credits) and not audio_links(old)
                       or any("reprodução local pendente" in text for text in audio_credits))
        if not (marker or missing_audio or audio_draft):continue
        if marker and any(x in marker for x in ("Texto de parceiro externo","Autorização integral","Restrição expressa")):
            pending+=1;logging.warning("Revisão de direitos necessária: %s",p["id"]);continue
        try:
            d=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            if (live and d.get("hasUnpublishedChanges")) or d.get("status")=="SCHEDULED":
                pending+=1;logging.warning("Revisão manual preservada: %s",p["id"]);continue
            rich=d["richContent"]
            current=rich.get("nodes",[])
            if original_source(current)!=canonical or (audio_draft and (not current or plain_node(current[0])!=AUDIO_PENDING)):
                continue
            blocks,author,_,_,sub,audio,required,portrait=extract(e,source,selector,include_cover=False)
            players,credits=render_audio(audio,required or missing_audio or audio_draft,source,author)
            if marker:
                oldcredits=[n for n in current if plain_node(n).startswith(("Publicação original:","Imagem de capa:"))]
                credits[:0]=[("Autoria original",author,None),("Curadoria","Redação de O estopim",None),("Agência de origem",source,canonical)]
                if portrait:credits.append(("Foto da autoria",author,portrait))
                body=([para(sub)] if sub else [])+render_blocks(blocks,credits)
                if not body and not players:raise ValueError("Corpo recuperado vazio")
                nodes=players+body+[para(CREDITS_HEADING)]+[para(k+": "+v,u) for k,v,u in credits]+oldcredits+[para("Fonte e matéria original: "+source,canonical)]
            else:
                nodes=insert_audio(current,players,credits)
            payload={"id":p["id"],"memberId":d["memberId"],"richContent":{**rich,"nodes":nodes}}
            if marker and sub:payload["excerpt"]=sub[:500]
            if audio_draft and not cover_id(d):
                cover,caption=resolve_cover(e,source,"","",set())
                if not cover:raise ValueError("Capa ainda indisponível para o rascunho de áudio")
                nodes=[para("Imagem de capa: "+caption) if plain_node(n).startswith("Imagem de capa:") else n for n in nodes if plain_node(n)!=COVER_PENDING]
                payload["richContent"]={**rich,"nodes":nodes}
                payload["media"]={"wixMedia":{"image":{"id":cover["id"]}},"displayed":True,"custom":True}
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            after=verify_body(p["id"],nodes)
            if after.get("slug")!=slug or (live and after.get("firstPublishedDate")!=p.get("firstPublishedDate")):
                raise RuntimeError("Metadados de publicação divergentes")
            if marker:text_repaired+=1
            if players:audio_repaired+=1
            if audio_draft:drafts_published+=1
            logging.info("Matéria recuperada e verificada %s | %d gravações | %s",p["id"],len(players),slug)
        except Exception as ex:
            pending+=1;logging.warning("Recuperação pendente %s: %s",p["id"],str(ex))
    logging.info("Recuperação de matérias: textos=%d áudios=%d rascunhos publicados=%d pendentes=%d",text_repaired,audio_repaired,drafts_published,pending)
def audit_cover_files(posts):
    # Batch inspect all automated post covers, even when a nonempty ID is present.
    ids=list(dict.fromkeys(cover_id(p) for p in posts if cover_id(p) and p.get("slug","").startswith("agencia-")))
    ready={}
    for i in range(0,len(ids),50):
        for f in api("POST","site-media/v1/files/get-files",{"fileIds":ids[i:i+50]}).get("files",[]):
            info=f.get("media",{}).get("image",{})
            info=info.get("image",info)
            ready[f["id"]]=f.get("operationStatus")=="READY" and bool(int(f.get("sizeInBytes") or 0) and info.get("width") and info.get("height"))
    for p in posts:
        if p.get("slug","").startswith("agencia-") and cover_id(p) and not ready.get(cover_id(p)):p["_image_unavailable"]=True
    logging.info("Auditoria de capas: arquivos=%d inválidos=%d",len(ids),sum(not ready.get(i) for i in ids))

def repair_internal_images(posts,entries):
    # Restore missing photos by aligning the exact original neighboring paragraphs.
    for p in posts:
        old=p.get("richContent",{}).get("nodes",[])
        markers=[n for n in old if plain_node(n).startswith("Imagem interna:") and ("pendente" in plain_node(n) or "indisponível" in plain_node(n))]
        if not markers or p.get("hasUnpublishedChanges") is not False:continue
        feed=next((x for x in FEEDS if p.get("slug","").startswith("agencia-"+x[0]+"-")),None)
        if not feed:continue
        try:
            url=original_source(old)
            if not url or urlsplit(url).hostname!=EDITORIAL_HOSTS.get(feed[1]):raise ValueError("Fonte não confirmada")
            e=entries.get(url) or feedparser.FeedParserDict(title=p["title"],link=url)
            blocks,*_=extract(e,feed[1],feed[3])
            # Match all original internal image positions to unique adjacent saved text.
            text=lambda x:" ".join(x.split())
            texts=[text(plain_node(n)) for n in old]
            source_images=[(i,b) for i,b in enumerate(blocks) if b[0]=="image"]
            current=[n for n in old if n.get("type")=="IMAGE" and n.get("imageData",{}).get("image",{}).get("src",{}).get("id")!=cover_id(p)]
            if len(source_images)!=len(current)+len(markers):raise ValueError("Correspondência das imagens internas não confirmada")
            if current:raise ValueError("Preservada edição com imagens internas existentes; correspondência individual necessária")
            insert=[]
            for i,b in source_images:
                prev=next((x for x in reversed(blocks[:i]) if x[0] in ("text","rich")),None)
                nxt=next((x for x in blocks[i+1:] if x[0] in ("text","rich")),None)
                def blocktext(x):return text("".join(t for t,_ in x[1]) if x[0]=="rich" else x[1])
                pos=None
                if prev and texts.count(blocktext(prev))==1:pos=texts.index(blocktext(prev))+1
                elif nxt and texts.count(blocktext(nxt))==1:pos=texts.index(blocktext(nxt))
                if pos is None:raise ValueError("Posição original da fotografia não confirmada")
                credits=[];nodes=render_blocks([b],credits)
                if len(nodes)!=1 or nodes[0].get("type")!="IMAGE":raise ValueError("Imagem interna não recuperada")
                insert.append((pos,nodes[0],para("Imagem interna: "+b[2])))
            live=api("GET","blog/v3/posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["post"]
            draft=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            if live.get("hasUnpublishedChanges") is not False or draft.get("status")!="PUBLISHED" or draft.get("richContent",{}).get("nodes")!=old or live.get("richContent",{}).get("nodes")!=old:continue
            updated=list(old)
            for pos,n,credit in sorted(insert,key=lambda x:x[0],reverse=True):updated.insert(pos,n)
            for marker,(_,_,credit) in zip(markers,insert):updated[updated.index(marker)]=credit
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":{"id":p["id"],"memberId":draft["memberId"],"richContent":{**draft["richContent"],"nodes":updated}},"action":"UPDATE_PUBLISH"})
            verify_body(p["id"],updated)
            logging.info("Fotografia interna histórica recuperada e verificada %s",p["id"])
        except Exception as ex:logging.warning("Recuperação de fotografia interna pendente %s: %s",p["id"],str(ex))

def repair_cover_drafts(drafts,live_ids,categories):
    for p in drafts:
        if p["id"] in live_ids or p.get("status")=="SCHEDULED":continue
        old=p.get("richContent",{}).get("nodes",[])
        if not old or plain_node(old[0])!=COVER_PENDING:continue
        feed=next((x for x in FEEDS if (p.get("seoSlug") or p.get("slug") or "").startswith("agencia-"+x[0]+"-")),None)
        if not feed:continue
        try:
            original=original_source(old)
            if not original or urlsplit(original).hostname!=EDITORIAL_HOSTS.get(feed[1]):continue
            e=feedparser.FeedParserDict(title=p["title"],link=original)
            labels={label for label,cid in categories.items() if cid in p.get("categoryIds",[])}
            m,credit=resolve_cover(e,feed[1],"","",labels)
            if not m:continue
            d=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            rich=d.get("richContent",{})
            if rich.get("nodes")!=old or d.get("status")=="SCHEDULED" or cover_id(d):continue
            nodes=[para("Imagem de capa: "+credit) if plain_node(n).startswith("Imagem de capa:") else n for n in old[1:]]
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":{"id":p["id"],"memberId":d["memberId"],"richContent":{**rich,"nodes":nodes},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLISH"})
            after=verify_body(p["id"],nodes)
            if cover_id(after)!=m["id"]:raise RuntimeError("Capa do rascunho não confirmada")
            logging.info("Rascunho com fotografia recuperada publicado e verificado %s",p["id"])
        except Exception as ex:logging.warning("Rascunho aguardando fotografia %s: %s",p["id"],str(ex))

def run():
    cats=api("GET","blog/v3/categories?paging.limit=100")["categories"]
    pt={c["label"]:c["id"] for c in cats if c.get("language")=="pt"}
    en={c["label"]:c["id"] for c in cats if c.get("language")=="en"}
    if not pt: raise RuntimeError("Categorias pt não encontradas")
    live_posts=list(pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    # Recuperação histórica limitada às fotografias originais autorizadas.
    drafts=list(pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    live_ids={p["id"] for p in live_posts}
    existing=live_posts+[p for p in drafts if p["id"] not in live_ids]
    titles={norm(p.get("title","")) for p in existing}
    slugs={p.get("slug") or p.get("seoSlug") or "" for p in existing}
    hashes={m.group(0) for s in slugs if (m:=re.match(r"agencia-[a-z]+-[0-9a-f]{14}-",s))}
    failures=published=technical=feeds_ok=media_only=review_drafts=audio_drafts=audio_published=0
    entries_by_url={}
    for prefix,source,url,selector in FEEDS:
        count=dups=0
        try:
            try:
                f=feedparser.parse(download(url).content)
                entries=f.entries
            except requests.RequestException:
                if prefix!="stf": raise
                rows=download("https://noticias.stf.jus.br/wp-json/wp/v2/postsnoticias?per_page=20").json()
                entries=[feedparser.FeedParserDict(title=BeautifulSoup(x["title"]["rendered"],"html.parser").get_text(),link=x["link"],published_parsed=datetime.fromisoformat(x["date_gmt"]).timetuple()) for x in rows]
            if not entries: raise ValueError("RSS vazio ou inválido")
            feeds_ok+=1
            dated=[(e.get("published_parsed") or e.get("updated_parsed"),e.get("title","")) for e in entries]
            dated=[(d,t) for d,t in dated if d]
            if dated:
                latest,title_latest=max(dated,key=lambda x:x[0])
                logging.info("%s: item mais recente no RSS=%s | %s",source,datetime(*latest[:6],tzinfo=timezone.utc).isoformat(),title_latest)
            for e in entries:
                count+=1
                try:
                    title=e.title.strip()
                    canonical=e.link.split("#")[0]
                    entries_by_url[canonical]=e
                    slug="agencia-"+prefix+"-"+hashlib.sha256(canonical.encode()).hexdigest()[:14]+"-"+norm(title).replace(" ","-")[:60].strip("-")
                    stable=slug.split("-",3)[0]+"-"+slug.split("-",3)[1]+"-"+slug.split("-",3)[2]+"-"
                    if slug in slugs or stable in hashes or (norm(title) in titles and not audio_article(e,source)): dups+=1; continue
                    if prefix=="gov" and urlsplit(canonical).path.startswith("/distribuicao/"):
                        media_only+=1; logging.info("Agência Gov: material audiovisual original | %s",canonical)
                    # Only use explicit feed editorial labels, not guessed keyword classification.
                    mapping={"politica":"Política","economia":"Economia","educacao":"Educação","saude":"Saúde","cultura":"Cultura","esportes":"Esportes","tecnologia":"Tecnologia","justica":"Judiciário","meio ambiente":"Clima e Meio Ambiente","internacional":"Mundo","direitos humanos":"Sociedade","seguranca":"Segurança","seguranca publica":"Segurança","inovacao":"Tecnologia","esporte":"Esportes","trabalho e emprego":"Economia","relacoes exteriores":"Política","planalto":"Política","gestao":"Política","previdencia":"Sociedade","povos indigenas":"Sociedade","social e politicas publicas":"Sociedade","tecnologia e telecomunicacao":"Tecnologia","infraestrutura":"Infraestrutura","mulheres":"Mulher","geral":"Notícias"}
                    labels={mapping[norm(t.get("term",""))] for t in e.get("tags",[]) if norm(t.get("term","")) in mapping}
                    labels.discard("Notícias")
                    if not labels:
                        parts=urlsplit(canonical).path.strip("/").split("/")
                        section=norm(parts[1] if prefix=="radio" and len(parts)>1 else parts[0])
                        if section in mapping and mapping[section]!="Notícias": labels.add(mapping[section])
                    if not labels and prefix in ("camara","senado"): labels.add("Política")
                    if not labels and prefix=="gov":
                        # Consult official article metadata rather than guessing from headline.
                        doc=BeautifulSoup(download(canonical).content,"html.parser")
                        for tag in doc.select("meta[property=\"article:section\"], meta[name=\"keywords\"], .tema-noticia, .breadcrumb a, .subject a"):
                            for term in (tag.get("content") or tag.get_text(" ",strip=True)).split(","):
                                if norm(term) in mapping and mapping[norm(term)]!="Notícias": labels.add(mapping[norm(term)])
                    if not labels and prefix=="stf": labels.add("Judiciário")
                    if not labels: labels.add("Notícias")
                    if prefix in ("brasil","radio","camara","senado","gov") and "Mundo" not in labels: labels.add("Brasil")
                    missing_labels=labels-pt.keys()
                    if missing_labels:
                        logging.warning("%s: categorias indisponíveis %s",source,sorted(missing_labels))
                        labels=labels & pt.keys()
                    if not labels:
                        labels={"Notícias"} if "Notícias" in pt else {"Brasil"} if "Brasil" in pt else set()
                    if not labels:raise ValueError("Categoria pt inexistente")
                    ids=[pt[l] for l in sorted(labels)]; ids+=( [en[l] for l in sorted(labels) if l in en and en[l] not in ids])[:10-len(ids)]
                    try:
                        blocks,author,cover,caption,sub,audio,required,portrait=extract(e,source,selector)
                    except ValueError as ex:
                        # Keep incomplete or rights-pending items in logs, not in Wix Blog.
                        # They are retried on subsequent feed runs; do not mark as imported.
                        if not any(term in str(ex) for term in ("Texto de parceiro externo","Autorização integral não confirmada","Restrição expressa de reprodução")):
                            raise
                        logging.info("%s: não importado, autorização pendente | %s | %s",source,str(ex),canonical)
                        failures+=1
                        continue
                    date=date_of(e)
                    m,caption=resolve_new_cover(e,source,cover,caption,labels)
                    credits=[("Autoria original",author,None),("Curadoria","Redação de O estopim",None),("Agência de origem",source,canonical),("Publicação original",date,None),("Imagem de capa",caption,None)]
                    if portrait:credits.append(("Foto da autoria",author,portrait))
                    pending_cover=not bool(m)
                    pending_audio=False
                    try:
                        nodes,audio_credits=render_audio(audio,required,source,author)
                        credits.extend(audio_credits)
                    except AudioPending as ex:
                        pending_audio=True
                        nodes=[para(AUDIO_PENDING)]
                        logging.warning("%s: gravação integral pendente | %s | %s",source,str(ex),canonical)
                    if pending_cover:nodes.append(para(COVER_PENDING))
                    if sub: nodes.append(para(sub))
                    nodes+=render_blocks(blocks,credits)
                    nodes.append(para(CREDITS_HEADING))
                    nodes.extend(para(k+": "+v,u) for k,v,u in credits)
                    nodes.append(para("Fonte e matéria original: "+source,canonical))
                    post={"title":title,"memberId":AUTHOR,"seoSlug":slug,"language":"pt","categoryIds":ids,"richContent":{"nodes":nodes}}
                    if m: post["media"]={"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}
                    if source=="Agência Senado":
                        excerpt=senate_excerpt(title,["".join(t for t,_ in b[1]) if b[0]=="rich" else b[1] for b in blocks if b[0] in ("rich","text")],sub)
                        if excerpt:post["excerpt"]=excerpt
                    elif sub: post["excerpt"]=sub[:500]
                    if os.environ.get("ENABLE_PUBLISH")!="true": logging.info("%s: avaliado em teste, sem publicação",source); continue
                    if pending_audio or pending_cover:
                        logging.info("%s: importação adiada, matéria incompleta (%s) | %s",source,"áudio e capa" if pending_audio and pending_cover else "áudio" if pending_audio else "capa",canonical)
                        failures+=1
                        continue
                    d=api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
                    titles.add(norm(title));slugs.add(slug);hashes.add(stable)
                    p=verify_body(d["id"],nodes)
                    if not set(ids).issubset(p.get("categoryIds",[])): raise RuntimeError("Categorias não verificadas")
                    if p.get("slug")!=slug: raise RuntimeError("Identificação da agência no slug não verificada")
                    if m and p.get("media",{}).get("wixMedia",{}).get("image",{}).get("id")!=m["id"]: raise RuntimeError("Capa original publicada não confirmada")
                    published+=1
                    if audio: audio_published+=1
                    logging.info("%s: publicação verificada %s",source,p["id"])
                except Exception as ex:
                    failures+=1
                    if isinstance(ex,(RuntimeError,requests.RequestException)): technical+=1
                    logging.warning("%s: pendência %s | %s",source,str(ex),e.get("link",""))
            logging.info("%s: lidos=%d duplicados=%d",source,count,dups)
        except Exception as ex:
            failures+=1;technical+=1;logging.error("%s: %s",source,str(ex))
    # Keep historical recovery independent of the regular news collection.
    # Run it only on an explicit maintenance cycle.
    if os.environ.get("RSS_MAINTENANCE")=="true":
        repair_duplicate_audio(live_posts)
        repair_senate_navigation(live_posts)
        repair_incomplete_posts(existing,entries_by_url,live_ids)
        repair_cover_drafts(drafts,live_ids,pt)
        audit_cover_files(live_posts)
        repair_missing_covers(live_posts,pt)
        repair_internal_images(live_posts,entries_by_url)
    else:
        logging.info("Recuperação histórica reservada à rodada de manutenção")
    logging.info("Publicados e verificados=%d; com áudio=%d; rascunhos aguardando áudio=%d; pendências=%d; materiais audiovisuais=%d; rascunhos para revisão de direitos=%d",published,audio_published,audio_drafts,failures,media_only,review_drafts)
    logging.info("Saúde da coleta: feeds consultados=%d/%d; falhas técnicas=%d",feeds_ok,len(FEEDS),technical)
    if technical or feeds_ok!=len(FEEDS): raise SystemExit(1)
if __name__=="__main__": run()

