import os, re, hashlib, time, unicodedata, logging
from functools import lru_cache
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from email.utils import parsedate_to_datetime
import requests, feedparser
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
KEY=os.environ.get("WIX_API_KEY","")
if not KEY: raise SystemExit("WIX_API_KEY ausente")
w=requests.Session()
w.headers.update({"Authorization":KEY,"wix-site-id":SITE,"Content-Type":"application/json"})
def api(method,path,body=None):
    r=w.request(method,"https://www.wixapis.com/"+path,json=body,timeout=40)
    if not r.ok: raise RuntimeError(f"Wix {method} {path.split('?')[0]}: HTTP {r.status_code}")
    return r.json()
def pages(path,key):
    offset=0
    while True:
        d=api("POST",path,{"query":{"paging":{"limit":100,"offset":offset}}})
        rows=d.get(key,[])
        yield from rows
        offset+=len(rows)
        if not rows or offset>=int(d.get("pagingMetadata",{}).get("total",offset)): break
def norm(s):
    return re.sub(r"\W+"," ",unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().lower()).strip()
def para(s,url=None):
    return {"type":"PARAGRAPH","nodes":[{"type":"TEXT","textData":{"text":s,"decorations":[{"type":"LINK","linkData":{"link":{"url":url}}}] if url else []}}],"paragraphData":{}}
def download(url):
    for attempt in range(3):
        try:
            r=requests.get(url,timeout=20,headers={"User-Agent":"O Estopim editorial RSS reader/1.0","Accept":"*/*"})
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt==2: raise
            time.sleep(2**attempt)
@lru_cache(maxsize=256)
def media(url,kind):
    name=urlsplit(url).path.split("/")[-1] or "original"
    if kind=="AUDIO": name=name.rsplit(".",1)[0]+".mp3"
    payload={"url":url,"mediaType":kind,"displayName":name,"private":False}
    if kind=="AUDIO": payload["mimeType"]="audio/mpeg"
    d=api("POST","site-media/v1/files/import",payload)["file"]
    for _ in range(12):
        if d.get("operationStatus")=="READY" and d.get("media") and int(d.get("sizeInBytes") or 0)>0: return d
        if d.get("operationStatus")=="FAILED": break
        time.sleep(3)
        f=api("POST","site-media/v1/files/get-files",{"fileIds":[d["id"]]})
        rows=f.get("files",[])
        if rows: d=rows[0]
    raise ValueError("Mídia não confirmada READY")
def date_of(e):
    v=e.get("published_parsed") or e.get("updated_parsed")
    if not v: raise ValueError("Data original ausente")
    return datetime(*v[:6],tzinfo=timezone.utc).isoformat()
def text_of(node):
    return node.get_text(" ",strip=True) if node else ""
def photo(img,source):
    parent=img.find_parent("figure") or img.find_parent(class_="foto-com-creditos") or img.find_parent(class_="image-container")
    credit=(parent.select_one(".credito-foto, .midia-creditos, .credito, figcaption") if parent else None)
    caption=text_of(credit) or img.get("credito","") or img.get("title","")
    raw=img.get("data-echo") or img.get("data-src") or img.get("src")
    if not raw or not caption: raise ValueError("Imagem sem URL ou crédito original")
    owners={"Agência Brasil":["agencia brasil","ebc"],"Radioagência Nacional":["agencia brasil","ebc","radioagencia nacional"],"Agência Senado":["agencia senado","senado federal"],"Agência Câmara":["camara dos deputados","agencia camara"],"Agência Gov":["agencia gov","ebc","ministerio da saude","ministerio da educacao","policia federal","agencia brasil","cgu","icmbio","ricardo stuckert pr","carol lando ms","inep"]}
    institutional=any(re.search(r"\b"+re.escape(x)+r"\b",norm(caption)) for x in owners.get(source,[]))
    # Specific image licenses take precedence over a generic institutional credit.
    # A name alone is not proof of third-party ownership or restriction.
    scope=parent or img
    lic=scope.select_one('a[rel~="license"], a[href*="creativecommons.org/licenses/"], a[href*="creativecommons.org/publicdomain/"]')
    license_url=lic.get("href","") if lic else ""
    if not license_url:
        license_url=img.get("data-license","")
    match=re.fullmatch(r"https?://creativecommons\.org/(licenses/(by|by-sa|by-nd)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)/?",license_url)
    explicit=bool(match)
    if any(x in norm(caption) for x in ["proibida reproducao","direitos reservados","direitos rerservados","uso exclusivo","reproducao proibida"]): raise ValueError("Restrição expressa da fotografia: "+caption[:100])
    private=any(re.search(r"\b"+re.escape(x)+r"\b",norm(caption)) for x in ["reuters","afp","getty","ap photo","freepik","freepick","shutterstock","fifa","arquivo pessoal","associated press","adobe stock","depositphotos","agencia efe"])
    if private and not explicit: raise ValueError("Fotografia de terceiro sem licença de republicação confirmada: "+caption[:100])
    # Senado's published policy expressly permits its photographs with author credit.
    # Named individual credits in institutional Senate/Camara image repositories
    # are accepted without requiring the agency's name to appear twice.
    host=urlsplit(raw).hostname or ""
    if source=="Agência Senado" and (host.endswith(".senado.leg.br") or raw.startswith("/noticias/")): institutional=True
    if source=="Agência Câmara" and (host.endswith(".camara.leg.br") or raw.startswith("/noticias/")): institutional=True
    if not institutional and not explicit: raise ValueError("Origem ou licença da imagem ainda não confirmada: "+caption[:100])
    attribution=caption+" | Fonte: "+source
    if explicit: attribution+=" | Licença: "+license_url
    return raw,attribution,img.get("alt","")
# Curated alternatives: each file was inspected on its individual Wikimedia Commons
# page. Confirm the current license and creator again before downloading.
@lru_cache(maxsize=32)
def commons_image(filename,description):
    r=requests.get("https://commons.wikimedia.org/w/api.php",params={"action":"query","titles":"File:"+filename,"prop":"imageinfo","iiprop":"url|mime|size|extmetadata","format":"json","formatversion":2},headers={"User-Agent":"O Estopim RSS editorial importer (https://www.oestopim.com.br)"},timeout=20)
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
def search_commons(title):
    # Search only openly licensed repositories; match substantive terms, not arbitrary results.
    stop=set("para com sem sobre entre depois contra pelo pela pelos pelas brasil agencia governo federal nacional nesta neste nesta novo nova novas novos mais sera foram hoje noticia pernambuco estado estados abre abertura credito creditos suplementar suplementares milhao milhoes bilhao bilhoes reais secretaria ministerio recurso recursos valor valores publica publicacao anunciou anuncia divulga divulgou medida medidas programa projeto publica aprovado aprova aprovada".split())
    terms=[t for t in norm(title).split() if len(t)>3 and t not in stop and not t.isdigit()]
    if len(set(terms))<2: raise ValueError("Tema sem termos de busca específicos suficientes; usar ilustração editorial")
    queries=[" ".join(terms[:6])," ".join(terms[:3])," ".join(terms[:2])," ".join(terms[:2])+" Brazil"]
    for q in dict.fromkeys(queries):
        try:
            r=requests.get("https://commons.wikimedia.org/w/api.php",params={"action":"query","generator":"search","gsrsearch":q+" filetype:bitmap","gsrnamespace":6,"gsrlimit":24,"prop":"imageinfo","iiprop":"url|mime|size|extmetadata","format":"json","formatversion":2},headers={"User-Agent":"O Estopim RSS editorial importer (https://www.oestopim.com.br)"},timeout=12)
            r.raise_for_status()
            for item in r.json().get("query",{}).get("pages",[]):
                info=(item.get("imageinfo") or [{}])[0]
                meta=info.get("extmetadata",{})
                val=lambda k: BeautifulSoup(meta.get(k,{}).get("value",""),"html.parser").get_text(" ",strip=True)
                name=val("LicenseShortName"); license_url=val("LicenseUrl"); author=val("Artist")
                if not re.fullmatch(r"https://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero|mark)/1\.0)/?",license_url): continue
                if not author or not name or info.get("mime") not in ("image/jpeg","image/png","image/webp") or info.get("width",0)<800 or info.get("height",0)<450: continue
                file_url=info.get("url",""); page_url=info.get("descriptionurl","")
                if urlsplit(file_url).hostname!="upload.wikimedia.org" or urlsplit(page_url).hostname!="commons.wikimedia.org": continue
                if any(x in norm(val("Restrictions")+" "+val("Permission")) for x in ["non commercial","no derivatives","all rights reserved","copyrighted"]): continue
                description=item.get("title","").removeprefix("File:")
                match=set(terms)&set(norm(description+" "+val("ImageDescription")).split())
                if len(match)<2 or not (match&set(terms[:3])): continue
                caption=f"Imagem ilustrativa/de arquivo, não registra necessariamente o fato noticiado. Autor: {author}. Fonte: {page_url}. Licença: {name} ({license_url})."
                return file_url,caption,description
        except Exception as ex:
            logging.warning("Busca Commons indisponível: %s",type(ex).__name__)
    raise ValueError("Nenhuma fotografia licenciada com pertinência confirmada")
def curated_cover(e,source):
    headline=norm(e.title)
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
    if source=="Agência Senado" and any(x in e.link for x in ("/audios/","/materias/","/infomaterias/","/especiais/")):
        return commons_image("Plenário do Senado (54471612026).jpg","Plenário do Senado Federal em foto de arquivo; não representa a sessão atual")
    raise ValueError("Não há capa alternativa licenciada e pertinente")
def alternate_cover(e,source):
    try:
        return curated_cover(e,source)
    except Exception:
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
        except Exception as ex: logging.warning("Capa não importada: %s",str(ex))
    for fn in (lambda:search_commons(e.title),lambda:curated_cover(e,source)):
        try:
            u,credit,_=fn()
            return media(u,"IMAGE"),credit
        except Exception as ex: logging.info("Alternativa de capa indisponível: %s",str(ex))
    return upload_illustration(e.title,labels)
def extract(e,source,selector):
    url=e.link
    if urlsplit(url).scheme!="https": raise ValueError("URL não HTTPS")
    page_response=download(url)
    allowed={"Agência Brasil":"agenciabrasil.ebc.com.br","Radioagência Nacional":"agenciabrasil.ebc.com.br","Agência Câmara":"www.camara.leg.br","Agência Senado":"www12.senado.leg.br","Agência Gov":"agenciagov.ebc.com.br"}
    if urlsplit(page_response.url).hostname!=allowed.get(source):raise ValueError("Origem editorial não confirmada")
    s=BeautifulSoup(page_response.content,"html.parser")
    # Audiovisual releases are their own format, not incomplete textual articles.
    if (source=="Agência Senado" and "/videos/" in url) or (source=="Agência Gov" and "/distribuicao/" in url):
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
        return blocks,("TV Senado" if source=="Agência Senado" else "Agência Gov"),"","",summary,[]
    body=s.select_one(selector)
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
        frame=s.select_one("iframe.JanelaEmbed[src]")
        if frame:
            story_url=urljoin(url,frame["src"])
            if urlsplit(story_url).scheme=="https" and urlsplit(story_url).hostname=="webstories.senado.leg.br":
                story=BeautifulSoup(download(story_url).content,"html.parser")
                original=story.select_one("amp-story")
                if original and original.get("publisher")=="Agência Senado":
                    body=s.new_tag("div")
                    for page in original.select("amp-story-page"):
                        for t in page.select("h1,h2,h3,p"):
                            if text_of(t) and norm(text_of(t))!=norm(e.title):body.append(BeautifulSoup(str(t),"html.parser").find(t.name))
                    # Original story remains available in its designed format, including images.
                    p=s.new_tag("p");link=s.new_tag("a",href=story_url);link.string="Veja a reportagem visual original da Agência Senado.";p.append(link);body.append(p)
                    special_credit="Agência Senado (reportagem visual; créditos individuais no conteúdo original)"
    if source=="Agência Senado" and "/audios/" in url:
        body=s.select_one("#audio")
        if body:
            # The original synopsis is the text of an audio item, not a news article transcript.
            summary=s.select_one('meta[property="og:description"]')
            if summary and summary.get("content"):
                body=BeautifulSoup("<div></div>","html.parser").div
                p=s.new_tag("p");p.string=summary["content"];body.append(p)
    if not body and source=="Agência Senado":
        body=s.select_one("#texto, #materia, .texto-materia, .conteudo-materia, [itemprop=articleBody], .materia-conteudo")
        if not body and any(x in url for x in ("/videos/","/audios/")):
            summary=s.select_one('meta[property="og:description"]')
            if summary and summary.get("content"):
                body=BeautifulSoup("<div></div>","html.parser").div
                p=s.new_tag("p");p.string=summary["content"];body.append(p)
    if not body: raise ValueError("Corpo editorial não localizado com segurança")
    page=norm(s.get_text(" ",strip=True))
    official_text={"Agência Brasil":"agenciabrasil.ebc.com.br","Radioagência Nacional":"agenciabrasil.ebc.com.br","Agência Senado":"www12.senado.leg.br","Agência Câmara":"www.camara.leg.br"}
    permitted=official_text.get(source)==urlsplit(url).hostname
    if not permitted and not any(x in page for x in ["reproducao e gratuita desde que citada a fonte","reproducao autorizada","reproducao permitida desde que citada a fonte","reproducao das noticias e autorizada"]):
        raise ValueError("Autorização integral não confirmada")
    by=s.select_one(".materia__creditos, .autor-noticia, .assinatura-noticia-conteudo, .autor, [rel=author], .author, .documentByLine")
    author=special_credit or text_of(by) or e.get("author","")
    if source=="Agência Câmara": author=re.sub(r"\s*[-–]\s*\d{2}/\d{2}/\d{4}.*$","",author).strip()
    if not author and source=="Agência Senado" and "/audios/" in url: author="Rádio Senado"
    if not author and source=="Agência Senado" and "/videos/" in url: author="TV Senado"
    if not author: raise ValueError("Autoria não localizada")
    if any(x in norm(author) for x in ["reuters","agence france presse","associated press","agencia efe","sputnik","afp","lusa","rtp","agencia lupa"]): raise ValueError("Texto de parceiro externo")
    if any(x in page for x in ["reproducao proibida","reproducao nao autorizada"]): raise ValueError("Restrição expressa de reprodução")
    for x in body.select("script, style, nav, aside, noscript, .related, .noticias-relacionadas"): x.decompose()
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
    # Select the actual article cover, not the site's header or related articles.
    fig=s.select_one(".foto-com-creditos") if source=="Agência Gov" else (body.select_one("figure.materia__midia") if source=="Agência Câmara" else body.find_previous("figure"))
    if source=="Agência Senado":
        im=s.select_one("img.fonteslide, #linha1 img[credito]")
    elif fig:
        im=fig.select_one("img")
    else:
        im=None
    try:
        if not im: raise ValueError("Capa editorial original não localizada")
        cover,caption,alt=photo(im,source)
    except ValueError as ex:
        logging.info("Capa original indisponível: %s",str(ex))
        try:
            cover,caption,alt=alternate_cover(e,source)
        except Exception as fallback_error:
            logging.warning("Sem capa autorizada; publicar texto: %s",str(fallback_error))
            cover,caption,alt="","Sem fotografia autorizada disponível na publicação.",""
    if cover and urlsplit(urljoin(url,cover)).scheme!="https": cover=""; caption="Sem fotografia autorizada disponível na publicação."
    # Prepare in-order blocks and preserve the original hyperlinks and embedded photos.
    blocks=[]
    for tag in body.select("p,h2,h3,h4,blockquote,li,img"):
        if tag.name=="img":
            try:
                raw,cred,alt_text=photo(tag,source)
                blocks.append(("image",urljoin(url,raw),cred,alt_text))
            except ValueError:
                # An unavailable inline image is disclosed, never silently replaced as documentary evidence.
                blocks.append(("omitted","Imagem interna da fonte não reproduzida: licença não confirmada.",None))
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
    if sum(len(t) for t in extracted)<120: raise ValueError("Texto original possivelmente incompleto")
    audio=[]
    sel=".noticia-play-btns a.btn-download-audio, .noticia-play-btns button[data-source]" if source=="Radioagência Nacional" else "audio[src], audio source[src]"
    audio_root=s if source=="Radioagência Nacional" else (s.select_one("#audio") or body)
    for a in audio_root.select(sel):
        u=a.get("data-source") or a.get("href") or a.get("src")
        if u: audio.append(urljoin(url,u).split("?")[0])
    audio+= [x.href for x in e.get("enclosures",[]) if x.get("type","").startswith("audio/")]
    audio=list(dict.fromkeys(audio))
    if source=="Radioagência Nacional" and not audio: logging.warning("Áudio original não localizado; referência à fonte preservada")
    audio=[u for u in audio if (source=="Radioagência Nacional" and urlsplit(u).hostname=="audios.ebc.com.br") or (source=="Agência Senado" and urlsplit(u).hostname=="www12.senado.leg.br")]
    sub=s.select_one(".materia__subtitulo, .linha-fina-noticia, .resumo-noticia-conteudo, .subtitulo, .subtitle")
    return blocks,author,urljoin(url,cover) if cover else "",caption,text_of(sub),audio
def render_blocks(blocks,credits):
    nodes=[]
    for b in blocks:
        if b[0]=="image":
            try:
                f=media(b[1],"IMAGE")
            except Exception:
                credits.append(("Imagem interna","Arquivo original indisponível para importação.",None))
                continue
            info=f.get("media",{}).get("image",{})
            info=info.get("image",info)
            width=info.get("width"); height=info.get("height")
            if not width or not height:
                credits.append(("Imagem interna","Dimensões do arquivo original não confirmadas.",None));continue
            nodes.append({"type":"IMAGE","nodes":[],"imageData":{"containerData":{"width":{"size":"CONTENT"},"alignment":"CENTER"},"image":{"src":{"id":f["id"]},"width":width,"height":height},"altText":b[3]}})
            credits.append(("Imagem interna",b[2],None))
        elif b[0]=="omitted":
            credits.append(("Imagem interna",b[1],None))
        elif b[0]=="rich":
            parts=[para(t,u)["nodes"][0] for t,u in b[1]]
            if b[2] in ("h2","h3","h4"): nodes.append({"type":"HEADING","nodes":parts,"headingData":{"level":int(b[2][1])}})
            else: nodes.append({"type":"PARAGRAPH","nodes":parts,"paragraphData":{}})
        else: nodes.append(para(b[1]))
    return nodes
def repair_missing_covers(posts,categories):
    repaired=0
    for p in posts:
        slug=p.get("slug","")
        if not slug.startswith("agencia-"): continue
        if p.get("media",{}).get("wixMedia",{}).get("image",{}).get("id"): continue
        try:
            draft=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            if draft.get("hasUnpublishedChanges"): 
                logging.warning("Capa não alterada: rascunho editorial pendente %s",p["id"]);continue
            rich=draft.get("richContent") or {}
            nodes=rich.get("nodes") or []
            if not nodes: raise RuntimeError("Não foi possível preservar o conteúdo existente")
            label_by_id={v:k for k,v in categories.items()}
            labels={label_by_id[x] for x in p.get("categoryIds",[]) if x in label_by_id}
            def plain(n):return n.get("textData",{}).get("text") or "".join(plain(x) for x in n.get("nodes",[]))
            source_url=""
            for n in nodes:
                if plain(n).startswith(("Fonte e matéria original:","Agência de origem:")):
                    for child in n.get("nodes",[]):
                        for d in child.get("textData",{}).get("decorations",[]):
                            if d.get("type")=="LINK": source_url=d.get("linkData",{}).get("link",{}).get("url",source_url)
            e=feedparser.FeedParserDict(title=p["title"],link=source_url or "https://www.oestopim.com.br")
            source=next((x[1] for x in FEEDS if slug.startswith("agencia-"+x[0]+"-")),"Agência de notícias")
            m,credit=resolve_cover(e,source,"","",labels)
            replacement=para("Imagem de capa: "+credit)
            found=False
            for i,n in enumerate(nodes):
                if plain(n).startswith(("Imagem de capa: Sem fotografia autorizada","Crédito da imagem: Sem fotografia autorizada")):
                    nodes[i]=replacement;found=True;break
            if not found:
                if not any(plain(n)=="CRÉDITOS E FONTES ORIGINAIS" for n in nodes):nodes.append(para("CRÉDITOS E FONTES ORIGINAIS"))
                nodes.append(replacement)
            if os.environ.get("ENABLE_PUBLISH")!="true": continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":{"id":p["id"],"memberId":p["memberId"],"richContent":{**rich,"nodes":nodes},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}},"action":"UPDATE_PUBLISH"})
            live=api("GET","blog/v3/posts/"+p["id"])["post"]
            if not live.get("media",{}).get("wixMedia",{}).get("image",{}).get("id"):raise RuntimeError("Capa recuperada não confirmada")
            repaired+=1;logging.info("Capa histórica recuperada e verificada %s",p["id"])
        except Exception as ex:
            logging.error("Falha na recuperação da capa %s: %s",p["id"],str(ex))
    logging.info("Capas históricas recuperadas=%d",repaired)
def plain_node(n):
    return n.get("textData",{}).get("text") or "".join(plain_node(x) for x in n.get("nodes",[]))
def original_source(nodes):
    for n in nodes:
        if not plain_node(n).startswith("Fonte e matéria original:"):continue
        for child in n.get("nodes",[]):
            for d in child.get("textData",{}).get("decorations",[]):
                if d.get("type")=="LINK":return d.get("linkData",{}).get("link",{}).get("url","")
    return ""
def verify_body(id,expected):
    # Compare ordered text blocks, including repetition, punctuation, and accents.
    # Ricos may split TEXT nodes; the concatenated text must remain intact.
    p=api("GET","blog/v3/posts/"+id+"?fieldsets=RICH_CONTENT")["post"]
    def signature(nodes):
        return [" ".join(plain_node(n).split()) for n in nodes if plain_node(n).strip()]
    if signature(p.get("richContent",{}).get("nodes",[]))!=signature(expected):
        raise RuntimeError("Texto editorial não confirmado integralmente no Wix")
    return p
def repair_incomplete_posts(posts):
    repaired=0;pending=0
    for p in posts:
        slug=p.get("slug","")
        feed=next((x for x in FEEDS if slug.startswith("agencia-"+x[0]+"-")),None)
        if not feed:continue
        # Audit all agency posts through their actual saved rich text.
        try:
            live=api("GET","blog/v3/posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["post"]
            old=live.get("richContent",{}).get("nodes",[])
            marker=next((plain_node(n) for n in old if plain_node(n).startswith("Observação editorial: Nota de referência à fonte")),None)
            if not marker:continue
            if any(x in marker for x in ("Texto de parceiro externo","Autorização integral","Restrição expressa")):
                pending+=1;logging.warning("Revisão de direitos necessária: %s",p["id"]);continue
            canonical=original_source(old)
            if not canonical:raise ValueError("Fonte original ausente")
            d=api("GET","blog/v3/draft-posts/"+p["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
            if d.get("hasUnpublishedChanges"):
                pending+=1;logging.warning("Revisão manual preservada: %s",p["id"]);continue
            e=feedparser.FeedParserDict(title=p["title"],link=canonical)
            _,source,_,selector=feed
            blocks,author,_,_,sub,audio=extract(e,source,selector)
            oldcredits=[n for n in old if plain_node(n).startswith(("Publicação original:","Imagem de capa:"))]
            credits=[("Autoria original",author,None),("Agência de origem",source,canonical)]
            if audio:
                for u in audio:credits.append(("Áudio original","Arquivo original na fonte",u))
            body=([para(sub)] if sub else [])+render_blocks(blocks,credits)
            if not any(norm(plain_node(n)) for n in body):raise ValueError("Corpo recuperado vazio")
            nodes=body+[para("CRÉDITOS E FONTES ORIGINAIS")]+[para(k+": "+v,u) for k,v,u in credits]+oldcredits+[para("Fonte e matéria original: "+source,canonical)]
            payload={"id":p["id"],"memberId":p["memberId"],"richContent":{**d["richContent"],"nodes":nodes}}
            if sub:payload["excerpt"]=sub[:500]
            if os.environ.get("ENABLE_PUBLISH")!="true":continue
            api("PATCH","blog/v3/draft-posts/"+p["id"],{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            after=verify_body(p["id"],body)
            if after.get("slug")!=slug or after.get("firstPublishedDate")!=p.get("firstPublishedDate"):raise RuntimeError("Metadados de publicação divergentes")
            repaired+=1;logging.info("Texto original recuperado e verificado %s | %d caracteres",p["id"],sum(len(plain_node(n)) for n in body))
        except Exception as ex:
            pending+=1;logging.warning("Recuperação pendente %s: %s",p["id"],str(ex))
    logging.info("Recuperação de matérias: completas=%d pendentes=%d",repaired,pending)
def run():
    cats=api("GET","blog/v3/categories?paging.limit=100")["categories"]
    pt={c["label"]:c["id"] for c in cats if c.get("language")=="pt"}
    en={c["label"]:c["id"] for c in cats if c.get("language")=="en"}
    if not pt: raise RuntimeError("Categorias pt não encontradas")
    live_posts=list(pages("blog/v3/posts/query","posts"))
    repair_missing_covers(live_posts,pt)
    repair_incomplete_posts(live_posts)
    existing=live_posts+list(pages("blog/v3/draft-posts/query","draftPosts"))
    titles={norm(p.get("title","")) for p in existing}
    slugs={p.get("slug") or p.get("seoSlug") or "" for p in existing}
    hashes={m.group(0) for s in slugs if (m:=re.match(r"agencia-[a-z]+-[0-9a-f]{14}-",s))}
    failures=published=technical=feeds_ok=media_only=review_drafts=0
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
            for e in entries:
                count+=1
                try:
                    title=e.title.strip()
                    canonical=e.link.split("#")[0]
                    slug="agencia-"+prefix+"-"+hashlib.sha256(canonical.encode()).hexdigest()[:14]+"-"+norm(title).replace(" ","-")[:60].strip("-")
                    stable=slug.split("-",3)[0]+"-"+slug.split("-",3)[1]+"-"+slug.split("-",3)[2]+"-"
                    if norm(title) in titles or slug in slugs or stable in hashes: dups+=1; continue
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
                    if not all(l in pt for l in labels): raise ValueError("Categoria pt inexistente")
                    ids=[pt[l] for l in sorted(labels)]; ids+=( [en[l] for l in sorted(labels) if l in en and en[l] not in ids])[:10-len(ids)]
                    try:
                        blocks,author,cover,caption,sub,audio=extract(e,source,selector)
                    except ValueError as ex:
                        # Keep rights-pending items in the native editorial queue, never as
                        # publicly visible generic articles or unauthorized full-text copies.
                        if not any(term in str(ex) for term in ("Texto de parceiro externo","Autorização integral não confirmada","Restrição expressa de reprodução")):
                            raise
                        date=date_of(e)
                        original_author=e.get("author","") or "Consultar assinatura na fonte original"
                        m,caption=resolve_cover(e,source,"","",labels)
                        nodes=[para("REVISÃO EDITORIAL — confirmar direitos de reprodução antes de publicar."),
                               para("Consultar o texto integral na publicação original",canonical),
                               para("CRÉDITOS E FONTES ORIGINAIS"),
                               para("Autoria original: "+original_author),
                               para("Agência de origem: "+source,canonical),
                               para("Publicação original: "+date),
                               para("Imagem de capa: "+caption),
                               para("Observação editorial: "+str(ex)),
                               para("Fonte e matéria original: "+source,canonical)]
                        draft={"title":title,"memberId":AUTHOR,"seoSlug":slug,"language":"pt","categoryIds":ids,"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}}
                        if os.environ.get("ENABLE_PUBLISH")!="true":
                            logging.info("%s: pauta para revisão de direitos em teste",source)
                            continue
                        d=api("POST","blog/v3/draft-posts",{"draftPost":draft,"publish":False})["draftPost"]
                        saved=api("GET","blog/v3/draft-posts/"+d["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
                        if saved.get("seoSlug",saved.get("slug"))!=slug or not set(ids).issubset(saved.get("categoryIds",[])):
                            raise RuntimeError("Rascunho para revisão não verificado")
                        if original_source(saved.get("richContent",{}).get("nodes",[]))!=canonical:
                            raise RuntimeError("Fonte do rascunho não verificada")
                        titles.add(norm(title));slugs.add(slug);hashes.add(stable)
                        review_drafts+=1
                        logging.info("%s: rascunho editorial de direitos registrado %s | %s",source,d["id"],canonical)
                        continue
                    date=date_of(e)
                    m,caption=resolve_cover(e,source,cover,caption,labels)
                    credits=[("Autoria original",author,None),("Agência de origem",source,canonical),("Publicação original",date,None),("Imagem de capa",caption,None)]
                    nodes=[]
                    if sub: nodes.append(para(sub))
                    for u in audio:
                        try:
                            # Radioagência and Rádio Senado expressly permit reproduction with attribution.
                            check=requests.get(u,stream=True,timeout=20)
                            try:
                                check.raise_for_status()
                                if not check.headers.get("Content-Type","").lower().startswith("audio/"): raise ValueError("Formato de áudio não confirmado")
                                if not next(check.iter_content(4096),b""): raise ValueError("Áudio vazio")
                            finally: check.close()
                            a=media(u,"AUDIO")
                            audio_info=a.get("media",{}).get("audio",{})
                            if not audio_info.get("duration") or not a.get("sizeInBytes"): raise ValueError("Duração ou tamanho do áudio não confirmado")
                            audio_url=a.get("url") or "https://music.wixstatic.com/mp3/"+a["id"]
                            if urlsplit(audio_url).hostname!="music.wixstatic.com" or not urlsplit(audio_url).path.lower().endswith(".mp3"): raise ValueError("URL do áudio Wix não confirmada")
                            with requests.get(audio_url,stream=True,timeout=20) as ar:
                                ar.raise_for_status()
                                if not next(ar.iter_content(4096),b""): raise ValueError("Áudio Wix vazio")
                            label="Áudio original da "+source
                            nodes.append(para(label,audio_url))
                            credits.append(("Áudio original",("Rádio Senado" if source=="Agência Senado" else source)+" | "+author+" | Duração: "+str(round(audio_info["duration"]/1000))+" s",u))
                        except Exception as ex:
                            logging.warning("Áudio não importado: %s",str(ex))
                            credits.append(("Áudio original","Arquivo original disponível na fonte; reprodução local pendente.",u))
                    if not audio and source=="Radioagência Nacional": credits.append(("Áudio original","Consulte a reportagem original na fonte.",canonical))
                    nodes+=render_blocks(blocks,credits)
                    nodes.append(para("CRÉDITOS E FONTES ORIGINAIS"))
                    nodes.extend(para(k+": "+v,u) for k,v,u in credits)
                    nodes.append(para("Fonte e matéria original: "+source,canonical))
                    post={"title":title,"memberId":AUTHOR,"seoSlug":slug,"language":"pt","firstPublishedDate":date,"categoryIds":ids,"richContent":{"nodes":nodes}}
                    post["media"]={"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}
                    if sub: post["excerpt"]=sub[:500]
                    if os.environ.get("ENABLE_PUBLISH")!="true": logging.info("%s: elegível em teste, sem publicação",source); continue
                    d=api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
                    p=verify_body(d["id"],nodes)
                    if not set(ids).issubset(p.get("categoryIds",[])): raise RuntimeError("Categorias não verificadas")
                    if p.get("slug")!=slug: raise RuntimeError("Identificação da agência no slug não verificada")
                    if not p.get("media",{}).get("wixMedia",{}).get("image",{}).get("id"): raise RuntimeError("Capa publicada não confirmada")
                    titles.add(norm(title));slugs.add(slug);hashes.add(stable);published+=1
                    logging.info("%s: publicação verificada %s",source,p["id"])
                except Exception as ex:
                    failures+=1
                    if isinstance(ex,(RuntimeError,requests.RequestException)): technical+=1
                    logging.warning("%s: pendência %s | %s",source,str(ex),e.get("link",""))
            logging.info("%s: lidos=%d duplicados=%d",source,count,dups)
        except Exception as ex: failures+=1;logging.error("%s: %s",source,str(ex))
    logging.info("Publicados e verificados=%d; pendências=%d; materiais audiovisuais=%d; rascunhos para revisão de direitos=%d",published,failures,media_only,review_drafts)
    if technical or not feeds_ok: raise SystemExit(1)
if __name__=="__main__": run()
