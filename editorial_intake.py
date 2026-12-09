"""Independent editorial intake. Never publishes or republishes unverified material."""
import concurrent.futures as cf
import hashlib, json, os, re, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode, unquote
from urllib.robotparser import RobotFileParser
from functools import lru_cache
import requests, feedparser
from bs4 import BeautifulSoup
UA="O Estopim editorial RSS reader/1.0"
ROOT=Path(__file__).parent
SOURCES=json.loads((ROOT/"editorial_sources.json").read_text())
NOW=datetime.now(timezone.utc)
@lru_cache(maxsize=64)
def robots(origin):
    r=requests.get(origin+"/robots.txt",timeout=8,headers={"User-Agent":UA})
    if r.status_code==404:return None
    r.raise_for_status()
    p=RobotFileParser();p.parse(r.text.splitlines());return p
def host(u):return (urlsplit(u).hostname or "").lower().removeprefix("www.")
def allowed(u,src):
    h=host(u)
    return urlsplit(u).scheme=="https" and not urlsplit(u).username and (h==host(src["page"]) or (src["id"]=="stj" and h in ("res.stj.jus.br","stj.jus.br")))
def fetch(url,src):
    for _ in range(4):
        if not allowed(url,src):raise ValueError("outside source")
        u=urlsplit(url)
        rules=robots(u.scheme+"://"+u.netloc)
        if rules and not rules.can_fetch(UA,url):raise ValueError("robots restricted")
        r=requests.get(url,timeout=(6,12),headers={"User-Agent":UA,"Accept":"application/json, application/rss+xml, application/atom+xml, application/xml, text/html;q=0.8"},allow_redirects=False,stream=True)
        if r.is_redirect:
            url=urljoin(url,r.headers["Location"]);r.close();continue
        with r:
            r.raise_for_status()
            b=bytearray()
            for chunk in r.iter_content(65536):
                b.extend(chunk)
                if len(b)>4_000_000:raise ValueError("response too large")
            return bytes(b),url
    raise ValueError("redirect limit")
def clean(t):return " ".join(BeautifulSoup(str(t or ""),"html.parser").get_text(" ",strip=True).split())
def canonical(url):
    p=urlsplit(url)
    q=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.lower().startswith(("utm_","_com_liferay_")) and k.lower() not in ("fbclid","gclid","redirect","p_p_id","p_p_lifecycle","p_p_state","p_p_mode","p_r_p_assetentryid")]
    return urlunsplit(("https",p.netloc.lower(),p.path.rstrip("/") or "/",urlencode(sorted(q)),""))
def rss_items(data,src,url):
    f=feedparser.parse(data)
    if not f.version or not f.entries:return []
    out=[]
    for e in f.entries[:30]:
        title=clean(e.get("title"));link=urljoin(url,e.get("link",""))
        if not allowed(link,src) or len(title)<20:continue
        parsed=e.get("published_parsed")
        if not parsed:continue
        date=datetime(*parsed[:6],tzinfo=timezone.utc)
        if not NOW-timedelta(days=3)<=date<=NOW+timedelta(minutes=10):continue
        out.append({"title":title[:240],"url":canonical(link),"date":date.isoformat(),"author":clean(e.get("author"))[:180],"kind":"rss"})
    return out
REGIONAL_IDS={"alepe","tcepe","mppe","tjpe","trepe","pe","fundaj","ufpe","ufrpe","sudene","bnb"}
MONTHS={v:i+1 for i,v in enumerate(("janeiro","fevereiro","março","abril","maio","junho","julho","agosto","setembro","outubro","novembro","dezembro"))}
def publication_date(value):
    v=str(value or "").strip()
    try:
        dt=datetime.fromisoformat(v.replace("Z","+00:00"))
        if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone(timedelta(hours=-3)))
        return dt.astimezone(timezone.utc)
    except ValueError:pass
    m=re.search(r"\b(\d{2})[/-](\d{2})[/-](\d{4}|\d{2})\b",v)
    if m:
        try:return datetime(int(m[3])+(2000 if len(m[3])==2 else 0),int(m[2]),int(m[1]),tzinfo=timezone.utc)
        except ValueError:pass
    m=re.search(r"\b(\d{1,2})\s+de\s+([a-zç]+)\s+de\s+(\d{4})\b",v.lower())
    if m and m[2] in MONTHS:
        try:return datetime(int(m[3]),MONTHS[m[2]],int(m[1]),tzinfo=timezone.utc)
        except ValueError:pass
    return None
def html_items(data,src,url):
    s=BeautifulSoup(data,"html.parser")
    out=[];seen=set()
    # Article-level links only. Regional sources may expose dated article cards without RSS.
    selectors="a[href]" if src["id"] in REGIONAL_IDS else "main a[href], article a[href], #content a[href], #main-content a[href], .portlet-content a[href], h2 a[href], h3 a[href], h4 a[href]"
    for a in s.select(selectors):
        target=urljoin(url,a["href"])
        if target.startswith("http://") and host(target)==host(src["page"]):target="https://"+target[7:]
        if not allowed(target,src):continue
        path=urlsplit(target).path
        if not re.search(src["pattern"],path,re.I) or target.rstrip("/")==src["page"].rstrip("/"):continue
        if re.search(r"/(feed|rss|tag|category|categoria|author|autor|page|pagina|busca|search|arquivo|contato|sobre|eventos|agenda|politica-de-privacidade)(/|$)",path,re.I):continue
        # Prefer actual headline, not a card's concatenated category and description.
        h=a.select_one("h2,h3,h4,.title,.ufpe-card__title")
        title=clean(h.get_text(" ",strip=True) if h else a.get("aria-label") or a.get_text(" ",strip=True))
        title=re.sub(r"^\d{2}/\d{2}/\d{4}\s*[-–:]?\s*","",title)
        title=re.sub(r"^Saiba mais sobre\s+","",title,flags=re.I)
        title=re.sub(r"\s+\d{2}/\d{2}/\d{4}$","",title)
        if len(title)<20 or len(title)>240:continue
        key=canonical(target)
        if key in seen:continue
        seen.add(key)
        dt=None
        if src["id"] in REGIONAL_IDS:
            # Explicit publication date only. No date invented from retrieval time.
            for c in a.select("time[datetime],.data-nova,.documentPublished"):
                dt=publication_date(c.get("datetime") or c.get_text(" ",strip=True))
                if dt:break
            card=a.find_parent(class_=re.compile(r"^(?:nspArt|ufpe-card|asset-abstract)(?:\s|$)"))
            if not dt and card:
                for c in card.select("time,.nspInfo1,.metadata-date,.asset-date,.metadata-author"):
                    dt=publication_date(c.get("datetime") or c.get_text(" ",strip=True))
                    if dt:break
            if not dt and src["id"] in {"alepe","bnb"}:dt=publication_date(a.get_text(" ",strip=True))
            if not dt and src["id"]=="alepe":
                m=re.search(r"/(20\d\d)/(\d\d)/(\d\d)/",path)
                if m:dt=publication_date("-".join(m.groups()))
            # Article-level date and exact title when the listing lacks a date.
            if not dt and len(out)<5:
                try:
                    raw,final=fetch(target,src);doc=BeautifulSoup(raw,"html.parser")
                    for c in doc.select('meta[property="article:published_time"],meta[itemprop="datePublished"],time[itemprop="datePublished"],.documentPublished,time[datetime],.data-publicacao,.dataPublicacao,.noticia-data,.date-publication,.data-hora'):
                        dt=publication_date(c.get("content") or c.get("datetime") or c.get_text(" ",strip=True))
                        if dt:break
                    if not dt:dt=structured_date(doc)
                    titlemeta=doc.select_one('meta[property="og:title"]')
                    if dt and titlemeta and 20<=len(clean(titlemeta.get("content")))<=240:title=clean(titlemeta["content"])
                except Exception:pass
            if dt and not NOW-timedelta(days=5)<=dt<=NOW+timedelta(minutes=10):continue
        out.append({"title":title,"url":key,"date":dt.isoformat() if dt else None,"author":"","kind":"listing_dated" if dt else "listing_unverified"})
        if len(out)>=8:break
    return out
def structured_date(doc):
    for script in doc.select('script[type="application/ld+json"]'):
        try:
            v=json.loads(script.string or script.get_text())
            rows=v if isinstance(v,list) else v.get("@graph",[v])
            for row in rows:
                if isinstance(row,dict) and row.get("datePublished") and any(t in str(row.get("@type","")) for t in ("NewsArticle","Article","BlogPosting")):
                    dt=publication_date(row["datePublished"])
                    if dt:return dt
        except (ValueError,TypeError,AttributeError):continue
    return None

PUBLIC_APIS={
    "mppe":"https://portal.mppe.mp.br/o/headless-delivery/v1.0/content-structures/126357/structured-contents?pageSize=10&sort=datePublished:desc",
    "pe":"https://www.pe.gov.br/api/xvia-cms-backend/items/posts?filter[status][_eq]=published&sort=-published_at&limit=10",
}
def api_items(src):
    raw,endpoint=fetch(PUBLIC_APIS[src["id"]],src)
    data=json.loads(raw)
    rows=data.get("items" if src["id"]=="mppe" else "data")
    if not isinstance(rows,list):raise ValueError("unexpected public news API schema")
    out=[]
    for row in rows:
        if not isinstance(row,dict):continue
        if src["id"]=="mppe":
            if row.get("contentStructureId")!=126357 or row.get("siteId")!=20121:continue
            slug=row.get("friendlyUrlPath","");date=row.get("datePublished")
            base="https://portal.mppe.mp.br/w/"
        else:
            if row.get("status")!="published":continue
            slug=row.get("slug","");date=row.get("published_at")
            base="https://www.pe.gov.br/app/catalog/noticias/"
        if not isinstance(slug,str) or not re.fullmatch(r"[\w%.-]{8,350}",slug) or "/" in unquote(slug):continue
        title=clean(row.get("title"));dt=publication_date(date);url=base+slug
        if not dt or not NOW-timedelta(days=5)<=dt<=NOW+timedelta(minutes=10) or not allowed(url,src) or len(title)<20:continue
        out.append({"title":title[:240],"url":canonical(url),"date":dt.isoformat(),"author":"","kind":"api_dated"})
    return out,endpoint

def collect(src):
    errors=[];valid_feed=False
    if src["id"] in PUBLIC_APIS:
        try:
            items,endpoint=api_items(src)
            return {"id":src["id"],"name":src["name"],"state":"api","endpoint":endpoint,"items":items,"errors":errors}
        except Exception as ex:errors.append(str(ex)[:180])
    for url in src["feeds"]:
        try:
            data,final=fetch(url,src)
            f=feedparser.parse(data)
            if f.version and f.entries:
                return {"id":src["id"],"name":src["name"],"state":"rss","endpoint":final,"items":rss_items(data,src,final),"errors":errors}
            errors.append("RSS not recognized")
        except Exception as ex:errors.append(str(ex)[:180])
    try:
        data,final=fetch(src["page"],src)
        s=BeautifulSoup(data,"html.parser")
        for a in s.select('link[rel="alternate"][href]'):
            if not any(t in a.get("type","") for t in ("rss","atom")):continue
            u=urljoin(final,a["href"])
            if not allowed(u,src):continue
            try:
                payload,endpoint=fetch(u,src);f=feedparser.parse(payload)
                if f.version and f.entries:return {"id":src["id"],"name":src["name"],"state":"rss","endpoint":endpoint,"items":rss_items(payload,src,endpoint),"errors":errors}
            except Exception as ex:errors.append(str(ex)[:180])
        items=html_items(data,src,final)
        return {"id":src["id"],"name":src["name"],"state":"listing" if items else "no_items","endpoint":final,"items":items,"errors":errors}
    except Exception as ex:errors.append(str(ex)[:180])
    return {"id":src["id"],"name":src["name"],"state":"unavailable","endpoint":src["page"],"items":[],"errors":errors}
def run():
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(collect,SOURCES))
    for r in results:print(r["id"],r["state"],len(r["items"]),r["endpoint"],flush=True)
    report={"at":NOW.isoformat(),"sources":results,"drafts":[],"errors":[]}
    def save():Path("editorial-intake-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    save()
    if os.environ.get("INTAKE_WRITE")!="true":return
    import sync
    # Keep these clearly identified editorial references out of the public blog.
    existing=list(sync.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))+list(sync.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    slugs={v for p in existing for v in (p.get("slug"),p.get("seoSlug")) if v}
    titles={sync.norm(p.get("title","")) for p in existing}
    def identity(u):
        p=urlsplit(canonical(u))
        return (host(u),unquote(p.path).rstrip("/"),p.query)
    urls={identity(u) for p in existing if (u:=sync.original_source(p.get("richContent",{}).get("nodes",[])))}
    cats={c["label"]:c["id"] for c in sync.api("GET","blog/v3/categories?paging.limit=100")["categories"] if c.get("language")=="pt"}
    catalog={s["id"]:s for s in SOURCES}
    # One new reference per source each run; no backfill of old news or automatic publication.
    for r in results:
        src=catalog[r["id"]]
        for item in sorted(r["items"],key=lambda i:i.get("date") or "",reverse=True):
            if item["kind"] not in ("rss","listing_dated","api_dated") or not item["date"]:continue
            slug="pauta-"+src["id"]+"-"+hashlib.sha256(repr(identity(item["url"])).encode()).hexdigest()[:20]
            if slug in slugs or identity(item["url"]) in urls or sync.norm(item["title"]) in titles:continue
            category=cats.get(src["category"]) or cats.get("Brasil")
            if not category:continue
            nodes=[sync.para("PAUTA INTERNA — referência para apuração. NÃO PUBLICAR sem concluir texto, licença, mídias e checagem."),
                   sync.para("Consultar publicação original",item["url"]),
                   sync.para("CRÉDITOS E FONTES ORIGINAIS"),
                   sync.para("Autoria original: "+(item["author"] or "Verificar na fonte")),
                   sync.para("Agência de origem: "+src["name"]),
                   sync.para("Publicação original: "+item["date"]),
                   sync.para("Curadoria: Redação de O estopim"),
                   sync.para("Observação editorial: "+src["policy"]),
                   sync.para("Fonte e matéria original: "+src["name"],item["url"])]
            if src["policy_url"]:nodes.insert(-1,sync.para("Política de republicação",src["policy_url"]))
            payload={"title":item["title"],"memberId":sync.AUTHOR,"seoSlug":slug,"language":"pt","categoryIds":[category],"richContent":{"nodes":nodes}}
            try:
                draft=sync.api("POST","blog/v3/draft-posts",{"draftPost":payload,"publish":False})["draftPost"]
                got=sync.api("GET","blog/v3/draft-posts/"+draft["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
                if got.get("status") not in ("DRAFT","UNPUBLISHED") or sync.original_source(got.get("richContent",{}).get("nodes",[]))!=item["url"]:
                    raise ValueError("draft verification")
                report["drafts"].append({"source":src["id"],"id":draft["id"],"title":item["title"]})
                slugs.add(slug);urls.add(identity(item["url"]));titles.add(sync.norm(item["title"]))
                print("RASCUNHO VERIFICADO",src["id"],draft["id"],flush=True)
            except Exception as ex:
                report["errors"].append({"source":src["id"],"error":str(ex)[:180]})
                print("PENDENTE",src["id"],str(ex)[:180],flush=True)
            save()
            break
    save()
if __name__=="__main__":run()
