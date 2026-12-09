"""Regional public-sector news under verified CC BY-ND 3.0.
No source requiring prior authorization is copied. Uses isolated scheduler.
"""
import re,sys,json,logging,concurrent.futures as cf
from datetime import datetime,timezone,timedelta
from urllib.parse import urljoin,urlsplit
from urllib.robotparser import RobotFileParser
from functools import lru_cache
from public_transport import public_get
import requests,feedparser
from bs4 import BeautifulSoup
import licensed_sync as L

LICENSE="https://creativecommons.org/licenses/by-nd/3.0/deed.pt-br"
ROOTS={
 "fundaj":("Fundação Joaquim Nabuco","https://www.gov.br/fundaj/pt-br","/fundaj/pt-br/centrais-de-conteudo/noticias-1/","Cultura"),
 "sudene":("Sudene","https://www.gov.br/sudene/pt-br/","/sudene/pt-br/assuntos/noticias/","Economia"),
 "hcufpe":("Hospital das Clínicas da UFPE","https://www.gov.br/hubrasil/pt-br/hospitais-universitarios/regiao-nordeste/hc-ufpe","/hubrasil/pt-br/hospitais-universitarios/regiao-nordeste/hc-ufpe/comunicacao/noticias/","Saúde"),
}
L.SOURCES={k:(name,home,LICENSE) for k,(name,home,_,_) in ROOTS.items()}
L.core.AUDIO_HOSTS.update({r[0]:("gov.br",) for r in ROOTS.values()})
UA="O Estopim editorial reader/1.0"
def txt(n):return n.get_text(" ",strip=True) if n else ""
def licensed(doc):return bool(doc.select_one('a[href*="creativecommons.org/licenses/by-nd/3.0"]'))
@lru_cache(maxsize=1)
def robots():
    r=public_get("https://www.gov.br/robots.txt",timeout=10,headers={"User-Agent":UA})
    if r.status_code==404:return None
    r.raise_for_status()
    p=RobotFileParser();p.parse(r.text.splitlines());return p
def fetch(u):
    for _ in range(3):
        p=urlsplit(u)
        if p.scheme!="https" or p.hostname!="www.gov.br" or p.username:raise L.Skip("Endereço oficial não confirmado")
        rules=robots()
        if rules and not rules.can_fetch(UA,u):raise L.Skip("Acesso automatizado não permitido")
        with public_get(u,headers={"User-Agent":UA,"Accept":"text/html"},timeout=(8,18),allow_redirects=False,stream=True) as r:
            if r.is_redirect:u=urljoin(u,r.headers["Location"]);continue
            r.raise_for_status();buf=bytearray()
            for chunk in r.iter_content(65536):
                buf.extend(chunk)
                if len(buf)>4_000_000:raise L.Skip("Documento excede limite")
            return BeautifulSoup(bytes(buf),"html.parser"),u
    raise L.Skip("Redirecionamento não confirmado")
def article(prefix,url):
    name,_,path,_=ROOTS[prefix];doc,final=fetch(url)
    if not urlsplit(final).path.startswith(path) or not licensed(doc):raise L.Skip("Licença ou origem não confirmada no artigo")
    heading=doc.select_one("h1.documentFirstHeading")
    body=doc.select_one("#parent-fieldname-text")
    date=txt(doc.select_one(".documentPublished"))
    m=re.search(r"(\d{2}/\d{2}/\d{4})\s+(\d{2})h(\d{2})",date)
    dt=datetime.strptime(m[1]+" "+m[2]+":"+m[3],"%d/%m/%Y %H:%M").replace(tzinfo=timezone(timedelta(hours=-3))).astimezone(timezone.utc) if m else None
    cover_credit=""
    if not body and prefix=="sudene":
        wrapper=doc.select_one("#page-document.newsitem-view")
        if wrapper:
            # New GOV.BR news template. Separate only explicit heading, date and lead image
            # from article paragraphs. Reject unknown layout rather than dropping editorial text.
            for script in doc.select('script[type="application/ld+json"]'):
                try:
                    meta=json.loads(script.string or script.get_text())
                    if meta.get("@type")!="NewsArticle" or L.norm(meta.get("headline",""))!=L.norm(txt(heading)):continue
                    dt=datetime.fromisoformat(meta["datePublished"].replace("Z","+00:00")).astimezone(timezone.utc)
                    break
                except (ValueError,TypeError,KeyError,AttributeError):continue
            children=wrapper.find_all(recursive=False)
            first=next((i for i,t in enumerate(children) if t.name=="p" and txt(t) and not t.get("class")),None)
            if first is not None:
                # The leading figure is represented independently, with caption.
                fig=next((t for t in children[:first] if t.select_one("img")),None)
                if fig:cover_credit=txt(fig.select_one("figcaption,.image-caption,.photo-credit")) or txt(fig)
                body=BeautifulSoup("<div>"+"".join(str(t) for t in children[first:])+"</div>","html.parser")
    if not heading or not body or not dt:raise L.Skip("Título, texto ou data ausente")
    if dt<datetime.now(timezone.utc)-timedelta(days=5) or dt>datetime.now(timezone.utc)+timedelta(minutes=10):raise L.Skip("Fora da janela de notícias recentes")
    # Ignore page chrome, never rewrite the source's text or headline.
    author=txt(doc.select_one(".documentAuthor,.author-name,[itemprop=author]"))
    meta=doc.select_one('meta[name=author]')
    if not author and meta:author=meta.get("content","").strip()
    if not author and prefix=="sudene":
        for p in body.select("p"):
            ma=re.match(r"Reportagem:\s*([^,|]+)",txt(p),re.I)
            if ma:author=ma[1].strip();break
    if not author:author=name
    if re.search(r"\b(reuters|afp|associated press|direitos reservados|reproducao proibida|reproducao nao autorizada)\b",L.norm(author+" "+txt(body))):raise L.Skip("Conteúdo de terceiro ou restrito")
    if body.select_one("iframe,video,audio,object,embed,svg"):raise L.Skip("Multimídia integral não representável")
    # Credit and original license for an article's own image, not external photos.
    # Require source path and a real source-file URL. Do not copy external credits.
    photos=[]; image=doc.select_one('meta[property="og:image"]')
    if image:
        raw=image.get("content","");p=urlsplit(raw)
        if p.scheme=="https" and p.hostname=="www.gov.br" and p.path.startswith(urlsplit(final).path.rstrip("/")+"/") and "/@@images/" in p.path:
            caption=cover_credit or txt(doc.select_one(".newsImageCaption,.newsImageContainer figcaption,.photo-credit,.image-caption"))
            if not re.search(r"\b(reuters|afp|getty|shutterstock|arquivo pessoal|reproducao|terceiros|direitos reservados|facebook|instagram)\b",L.norm(caption)):
                photos.append((raw,(caption+" | " if caption else "")+"Imagem da publicação institucional — "+name+" | CC BY-ND 3.0; "+("crédito individual informado na fonte." if caption else "sem crédito individual indicado.")))
    return feedparser.FeedParserDict(title=txt(heading),link=final.split("#")[0],published_parsed=dt.utctimetuple(),author=author,official_body=str(body),subtitle=txt(doc.select_one(".documentDescription,.document-description")),photos=photos,tags=[{"term":txt(x)} for x in doc.select(".subject a,.tags a") if txt(x)])
def entries(prefix):
    _,home,path,_=ROOTS[prefix]
    doc,final=fetch(home)
    if not licensed(doc):raise L.Skip("Licença institucional não confirmada")
    links=[]
    for a in doc.select("a[href]"):
        u=urljoin(final,a["href"]);p=urlsplit(u)
        tail=p.path.removeprefix(path).strip("/")
        if p.hostname=="www.gov.br" and p.path.startswith(path) and tail and "/" not in tail and len(tail)>15:
            if u.split("#")[0] not in links:links.append(u.split("#")[0])
    if not links:raise L.Skip("Nenhum link de notícia oficial localizado")
    out=[]
    # Restrict load to a few actual article URLs per scheduled collection.
    def probe(u):
        try:return article(prefix,u)
        except Exception as ex:logging.info("Regional ignorado | %s | %s",prefix,str(ex)[:180])
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        out=[x for x in pool.map(probe,links[:5]) if x]
    if not out:raise L.Skip("Nenhum artigo recente com licença e conteúdo confirmados")
    return sorted(out,key=lambda e:e.published_parsed,reverse=True)
def obtain(prefix,e):
    body=BeautifulSoup(e.official_body,"html.parser")
    for tag in body.select("script,style,noscript"):tag.decompose()
    if not txt(body) or not e.author:raise L.Skip("Texto ou autoria ausente")
    return body,e.author,e.subtitle,[],None,[],False,""
def photo(prefix,url,credit,scope=None):
    # No inline third-party images are copied. Source cover handled separately.
    return None
extract0=L.extract
def extract(prefix,e):
    r=extract0(prefix,e)
    if r["omitted"]:raise L.Skip("Imagens internas não confirmadas; preservar matéria original")
    r["photos"]=e.photos
    r["attribution"]="Conteúdo institucional republicado sem alteração textual, sob licença Creative Commons Atribuição-SemDerivações 3.0. Consulte a publicação original e a licença nos créditos."
    return r
def labels(prefix,e,pt):
    _,_,_,default=ROOTS[prefix]
    out={default} if default in pt else set()
    if prefix in ("fundaj","hcufpe") or re.search(r"\b(pernambuco|recife|arcoverde|caruaru|petrolina|sert[aã]o)\b",e.title+" "+e.subtitle,re.I):out.add("Pernambuco")
    if prefix=="sudene" and "Nordeste" in pt:out.add("Nordeste")
    return {x for x in out if x in pt} or ({"Brasil"} if "Brasil" in pt else set())
L.entries=entries
L.obtain=obtain
L.source_photo=photo
L.extract=extract
L.labels_for=labels
if __name__=="__main__":L.main()
