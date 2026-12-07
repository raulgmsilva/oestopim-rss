import os, re, hashlib, time, unicodedata, logging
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
("camara","Agência Câmara","https://www.camara.leg.br/noticias/rss/ultimas-noticias",".g-noticia__texto, .noticia__texto, .article-content"),
("senado","Agência Senado","https://www12.senado.leg.br/noticias/RSS","#content-core, .texto-noticia, #parent-fieldname-text, .documentText, .noticia-texto, .noticia-conteudo, .article-body"),
("stf","STF","https://noticias.stf.jus.br/feed/?post_type=postsnoticias",".noticia-conteudo.conteudo-iframe"),
("gov","Agência Gov","https://agenciagov.ebc.com.br/RSS","#content-core, .documentText"),
("ibge","Agência de Notícias IBGE","https://agenciadenoticias.ibge.gov.br/agencia-rss",".item-page, .article-body")]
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
def media(url,kind):
    name=urlsplit(url).path.split("/")[-1] or "original"
    if kind=="AUDIO": name=name.rsplit(".",1)[0]+".mp3"
    d=api("POST","site-media/v1/files/import",{"url":url,"mediaType":kind,"displayName":name})["file"]
    for _ in range(12):
        if d.get("operationStatus")=="READY": return d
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
def extract(e,source,selector):
    url=e.link
    if urlsplit(url).scheme!="https": raise ValueError("URL não HTTPS")
    s=BeautifulSoup(download(url).content,"html.parser")
    body=s.select_one(selector)
    if not body: raise ValueError("Corpo editorial não localizado")
    # Require explicit per-page republication statement; never assume third-party media rights.
    page=norm(s.get_text(" ",strip=True))
    official_text = {"Agência Brasil": "agenciabrasil.ebc.com.br", "Radioagência Nacional": "agenciabrasil.ebc.com.br", "Agência Senado": "www12.senado.leg.br", "Agência de Notícias IBGE": "agenciadenoticias.ibge.gov.br"}
    permitted = official_text.get(source)==urlsplit(url).hostname
    if not permitted and not any(x in page for x in ["reproducao e gratuita desde que citada a fonte","reproducao autorizada","reproducao permitida desde que citada a fonte","reproducao das noticias e autorizada"]):
        raise ValueError("Autorização integral não confirmada automaticamente")
    for x in body.select("script, style, nav, aside, .related, .noticias-relacionadas"): x.decompose()
    if body.select("iframe, video, table"): raise ValueError("Tabela ou vídeo exige preservação integral")
    pars=[x.get_text(" ",strip=True) for x in body.select("p,h2,h3,blockquote,li") if x.get_text(" ",strip=True) and not x.find_parent(["p","blockquote","li"])]
    if sum(map(len,pars))<400: raise ValueError("Texto possivelmente incompleto")
    by=s.select_one(".autor-noticia, .autor, [rel=author], .author")
    author=by.get_text(" ",strip=True) if by else e.get("author","")
    if not author: raise ValueError("Autoria não localizada")
    if any(x in norm(author) for x in ["reuters","agence france presse","associated press","agencia efe","sputnik","afp","lusa","rtp","agencia lupa"]): raise ValueError("Texto de parceiro externo: direitos não confirmados")
    if any(x in page for x in ["reproducao proibida","reproducao nao autorizada"]): raise ValueError("Restrição expressa de reprodução")
    # Explicit media credit must establish agency ownership. Ambiguous assets are held.
    fig=s.select_one(".container-imagem figure, .noticia-imagem, .image-container, .conteudo-noticia figure, article figure, figure")
    if not fig: raise ValueError("Capa não localizada")
    img=fig.select_one("img")
    credit=fig.select_one(".credito-foto, .midia-creditos, .credito, figcaption, span") or s.select_one(".credito-foto, .midia-creditos")
    caption=credit.get_text(" ",strip=True) if credit else ""
    if img and not caption: caption=img.get("credito","")
    owners={"Agência Brasil":["agencia brasil","ebc"],"Radioagência Nacional":["agencia brasil","ebc","radioagencia nacional"],"Agência Senado":["agencia senado","senado federal"],"Agência Câmara":["camara dos deputados","agencia camara"],"STF":["stf","supremo tribunal federal"],"Agência de Notícias IBGE":["ibge"],"Agência Gov":["agencia gov","ebc"]}
    if not img or not caption or not any(x in norm(caption) for x in owners.get(source,[])): raise ValueError("Titularidade da capa não confirmada")
    if any(x in norm(caption) for x in ["reuters","afp","getty","ap photo","divulgacao"]): raise ValueError("Crédito de terceiro")
    src=img.get("data-echo") or img.get("data-src") or img.get("src")
    if not src: raise ValueError("URL da capa ausente")
    if any(x is not img for x in body.select("img")): raise ValueError("Imagens internas exigem tratamento integral")
    audio=[]
    for a in s.select(".noticia-play-btns a.btn-download-audio, .noticia-play-btns button[data-source], audio[src], audio source[src]"):
        u=a.get("data-source") or a.get("href") or a.get("src")
        if u: audio.append(urljoin(url,u))
    audio+= [x.href for x in e.get("enclosures",[]) if x.get("type","").startswith("audio/")]
    if audio or source=="Radioagência Nacional": raise ValueError("Áudio original exige validação de direitos e importação integral")
    sub=s.select_one(".linha-fina-noticia, .subtitulo, .subtitle")
    return pars,author,urljoin(url,src),caption,sub.get_text(" ",strip=True) if sub else ""
def run():
    cats=api("GET","blog/v3/categories?paging.limit=100")["categories"]
    pt={c["label"]:c["id"] for c in cats if c.get("language")=="pt"}
    en={c["label"]:c["id"] for c in cats if c.get("language")=="en"}
    if not pt: raise RuntimeError("Categorias pt não encontradas")
    existing=list(pages("blog/v3/posts/query","posts"))+list(pages("blog/v3/draft-posts/query","draftPosts"))
    titles={norm(p.get("title","")) for p in existing}
    slugs={p.get("slug","") for p in existing}
    failures=published=0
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
            for e in entries:
                count+=1
                try:
                    title=e.title.strip()
                    canonical=e.link.split("#")[0]
                    slug="agencia-"+prefix+"-"+hashlib.sha256(canonical.encode()).hexdigest()[:14]+"-"+norm(title).replace(" ","-")[:60].strip("-")
                    if norm(title) in titles or slug in slugs: dups+=1; continue
                    # Only use explicit feed editorial labels, not guessed keyword classification.
                    mapping={"politica":"Política","economia":"Economia","educacao":"Educação","saude":"Saúde","cultura":"Cultura","esportes":"Esportes","tecnologia":"Tecnologia","justica":"Judiciário","meio ambiente":"Clima e Meio Ambiente","internacional":"Mundo","direitos humanos":"Sociedade","geral":"Notícias"}
                    labels={mapping[norm(t.get("term",""))] for t in e.get("tags",[]) if norm(t.get("term","")) in mapping}
                    labels.discard("Notícias")
                    if not labels:
                        section=norm(urlsplit(canonical).path.split("/")[1])
                        if section in mapping and mapping[section]!="Notícias": labels.add(mapping[section])
                    if not labels and prefix in ("camara","senado"): labels.add("Política")
                    if not labels and prefix=="gov":
                        # Consult official article metadata rather than guessing from headline.
                        doc=BeautifulSoup(download(canonical).content,"html.parser")
                        for tag in doc.select("meta[property=\"article:section\"], meta[name=\"keywords\"], .breadcrumb a, .subject a"):
                            for term in (tag.get("content") or tag.get_text(" ",strip=True)).split(","):
                                if norm(term) in mapping and mapping[norm(term)]!="Notícias": labels.add(mapping[norm(term)])
                    if not labels and prefix=="stf": labels.add("Judiciário")
                    if not labels: raise ValueError("Categoria temática não confirmada")
                    if prefix in ("camara","senado","stf","gov","ibge") and "Mundo" not in labels: labels.add("Brasil")
                    if not all(l in pt for l in labels): raise ValueError("Categoria pt inexistente")
                    ids=[pt[l] for l in sorted(labels)]; ids+=( [en[l] for l in sorted(labels) if l in en and en[l] not in ids])[:10-len(ids)]
                    pars,author,cover,caption,sub=extract(e,source,selector)
                    date=date_of(e)
                    m=media(cover,"IMAGE")
                    nodes=[para(f"{author} | {source} | {date}")]
                    if sub: nodes.append(para(sub))
                    nodes+= [para("Crédito da imagem: "+caption)]+[para(p) for p in pars]+[para("Fonte e matéria original: "+source,canonical)]
                    post={"title":title,"memberId":AUTHOR,"slug":slug,"language":"pt","firstPublishedDate":date,"categoryIds":ids,"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":m["id"]}},"displayed":True,"custom":True}}
                    if sub: post["excerpt"]=sub[:500]
                    if os.environ.get("ENABLE_PUBLISH")!="true": logging.info("%s: elegível em teste, sem publicação",source); continue
                    d=api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
                    p=api("GET","blog/v3/posts/"+d["id"])["post"]
                    if not set(ids).issubset(p.get("categoryIds",[])): raise RuntimeError("Categorias não verificadas")
                    titles.add(norm(title));slugs.add(slug);published+=1
                    logging.info("%s: publicação verificada %s",source,p["id"])
                except Exception as ex:
                    failures+=1;logging.warning("%s: pendência %s | %s",source,str(ex),e.get("link",""))
            logging.info("%s: lidos=%d duplicados=%d",source,count,dups)
        except Exception as ex: failures+=1;logging.error("%s: %s",source,str(ex))
    logging.info("Publicados e verificados=%d; pendências=%d",published,failures)
    if failures: raise SystemExit(1)
if __name__=="__main__": run()
