"""Dated literary leads for independent reporting; never copy or publish articles."""
import concurrent.futures as cf
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
import editorial_intake as E

SOURCE=next(s for s in E.SOURCES if s["id"]=="publishnews")
OUTPUT=Path("publishnews-leads.json")

def article_metadata(lead):
    raw,final=E.fetch(lead["url"],SOURCE)
    doc=BeautifulSoup(raw,"html.parser")
    canonical=doc.select_one('link[rel="canonical"][href]')
    url=E.canonical(urljoin(final,canonical["href"])) if canonical else E.canonical(final)
    if not E.allowed(url,SOURCE) or E.canonical(lead["url"])!=url:
        raise ValueError("article identity differs from discovered lead")
    date=E.structured_date(doc)
    if date is None:raise ValueError("article publication date not verified")
    now=datetime.now(timezone.utc)
    if not now-timedelta(days=7)<=date<=now+timedelta(minutes=10):return None
    headline=doc.select_one("h1")
    title=E.clean(headline.get_text(" ",strip=True)) if headline else ""
    if not 20<=len(title)<=240:raise ValueError("article headline not verified")
    author=doc.select_one('meta[name="author"]')
    author=E.clean(author.get("content")) if author else ""
    if not author:
        for script in doc.select('script[type="application/ld+json"]'):
            try:
                data=json.loads(script.string or script.get_text())
                rows=data if isinstance(data,list) else data.get("@graph",[data])
                people={row.get("@id"):row.get("name") for row in rows if isinstance(row,dict) and row.get("name")}
                for row in rows:
                    if isinstance(row,dict) and "NewsArticle" in str(row.get("@type")):
                        value=row.get("author",{})
                        if isinstance(value,list):value=value[0] if value else {}
                        if isinstance(value,dict):author=E.clean(value.get("name") or people.get(value.get("@id"),""))
            except (ValueError,TypeError,AttributeError):continue
    # These are investigation leads, not automatically trusted primary sources.
    outbound=[];seen=set()
    body=doc.select_one("article") or doc.select_one("main")
    for a in (body.select("a[href]") if body else []):
        target=urljoin(final,a["href"]);parsed=urlsplit(target)
        text=E.clean(a.get_text(" ",strip=True))
        if (not text or parsed.scheme!="https" or parsed.username
                or E.host(target)==E.host(SOURCE["page"])
                or any(E.host(target)==h or E.host(target).endswith("."+h) for h in ("facebook.com","linkedin.com","twitter.com","x.com","instagram.com","wa.me"))):continue
        target=E.canonical(target)
        if target not in seen:
            seen.add(target);outbound.append({"label":text[:180],"url":target})
    return {"title":title,"url":url,"publishedAt":date.isoformat(),"sourceAuthor":author,
            "outboundLinksToVerify":outbound[:12],"state":"awaiting_independent_reporting"}

def main():
    # Discover every recent dated article link in the public HTML, including
    # cards outside main/article and links containing only a photograph.
    # Do not rely on the generic intake's eight-item limit.
    try:
        raw,final=E.fetch(SOURCE["page"],SOURCE)
        doc=BeautifulSoup(raw,"html.parser")
        found={}
        listing_errors=[]
        visited=set()
        pages=[(final,doc)]
        queued=set()
        # Follow only public, same-origin listing links actually advertised by the site.
        for listing, page in pages:
            visited.add(E.canonical(listing))
            for link in page.select("a[href]"):
                target=urljoin(listing,link["href"])
                if target.startswith("http://") and E.host(target)==E.host(SOURCE["page"]):
                    target="https://"+target[7:]
                if not E.allowed(target,SOURCE):continue
                path=urlsplit(target).path
                match=re.fullmatch(r"/materias/(20\d\d)/(\d\d)/(\d\d)/[^/]+/?",path)
                if match:
                    try:day=datetime(*map(int,match.groups()),tzinfo=timezone.utc)
                    except ValueError:continue
                    now=datetime.now(timezone.utc)
                    if now-timedelta(days=8)<=day<=now+timedelta(days=1):
                        url=E.canonical(target)
                        found[url]={"url":url,"title":E.clean(link.get_text(" ",strip=True))}
                    continue
                label=E.clean(link.get_text(" ",strip=True)).lower()
                rel=link.get("rel",[])
                is_listing=bool(re.fullmatch(r"/(?:materias|noticias|categorias|editorias|categoria|editoria)(?:/[^/]+){0,2}/?",path))
                is_next="next" in rel or label in ("próxima","próximo","mais notícias","todas as notícias","ver todas","ver mais")
                if not (is_listing or is_next):continue
                key=E.canonical(target)
                if key in visited or key in queued or len(pages)>=8:continue
                queued.add(key)
                try:
                    payload, endpoint=E.fetch(target,SOURCE)
                    pages.append((endpoint,BeautifulSoup(payload,"html.parser")))
                except Exception as ex:
                    listing_errors.append({"url":target,"error":str(ex)[:180]})
        print("PUBLISHNEWS LISTINGS",len(pages),"DISCOVERED",len(found),flush=True)
        items=sorted(found.values(),key=lambda x:urlsplit(x["url"]).path[:20],reverse=True)[:120]
        result={"state":"listing" if items else "no_items","items":items,"errors":listing_errors}
        if not items:raise ValueError("no dated article links found in public HTML")
    except Exception as ex:
        result=E.collect(SOURCE)
        result["errors"].insert(0,"Direct HTML discovery: "+str(ex)[:180])
    print("PUBLISHNEWS HTML DISCOVERY",len(result["items"]),flush=True)
    leads=[];errors=[]
    def collect(lead):
        try:return article_metadata(lead),None
        except Exception as ex:return None,{"url":lead["url"],"error":str(ex)[:200]}
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        for lead,error in pool.map(collect,result["items"]):
            if lead:leads.append(lead)
            if error:errors.append(error)
    leads.sort(key=lambda x:(x["publishedAt"],x["url"]),reverse=True)
    report={"checkedAt":datetime.now(timezone.utc).isoformat(),"source":"PublishNews",
            "mode":"original_reporting","sourceUrl":SOURCE["page"],
            "leads":leads,"errors":result["errors"]+errors,
            "publicationPolicy":"Verify primary sources; write original reporting; credit and link PublishNews in the final source table; publish through editorial_ready.py and cover_guard.py only."}
    if result["state"]=="unavailable" or not leads and report["errors"]:
        print("PUBLISHNEWS COLLECTION FAILED; previous snapshot retained",flush=True)
        raise SystemExit(1)
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("PUBLISHNEWS LEADS",json.dumps({"verifiedDates":len(leads),"errors":len(report["errors"]),"published":0}),flush=True)
    if result["state"]=="unavailable" or result["items"] and not leads and errors:raise SystemExit(1)

if __name__=="__main__":main()
