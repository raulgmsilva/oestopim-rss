"""Verify official ALEPE news leads for independent reporting, separately from its API."""
import concurrent.futures as cf
import hashlib,json,re
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import editorial_intake as E
import legislative_portal as L

SOURCE={"id":"alepe","page":L.BASE+"noticias/","feeds":[],"pattern":r"/20\d\d/\d\d/\d\d/[^/]+"}
OUTPUT=Path("alepe-news-leads.json")

def article_metadata(lead,raw,final,now=None):
    now=now or datetime.now(timezone.utc)
    url=E.canonical(final)
    if not E.allowed(url,SOURCE) or E.canonical(lead["url"])!=url:
        raise ValueError("article identity differs from discovered lead")
    doc=BeautifulSoup(raw,"html.parser")
    article=doc.select_one("article.article")
    if not article:raise ValueError("official article container missing")
    title=E.clean(article.select_one("h1.news-title"))
    if not 20<=len(title)<=280:raise ValueError("article headline not verified")
    stamp=article.select_one("header .date")
    match=re.fullmatch(r"Em\s+(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}:\d{2})",E.clean(stamp))
    if not match:raise ValueError("article publication timestamp not verified")
    published=datetime.strptime(match[1]+" "+match[2],"%d/%m/%Y %H:%M").replace(tzinfo=ZoneInfo("America/Recife"))
    path_date=re.match(r"/(20\d\d)/(\d\d)/(\d\d)/",urlsplit(url).path)
    if not path_date or published.date().isoformat()!="-".join(path_date.groups()) or lead["dataPublicacao"]!=published.date().isoformat():
        raise ValueError("listing, article and URL publication dates disagree")
    if published>now+timedelta(minutes=10):raise ValueError("future article publication date")
    if published<now-timedelta(days=7):return None
    body=article.select_one(".news-content.article-content")
    if not body or len(E.clean(body))<200:raise ValueError("article body unavailable for verification")
    preview=doc.select_one('meta[property="og:url"]')
    if preview and E.canonical(preview.get("content",""))!=url:
        raise ValueError("article metadata identity mismatch")
    references=[];seen=set()
    for a in body.select("a[href]"):
        target=urljoin(final,a["href"]);parsed=urlsplit(target)
        if parsed.scheme!="https" or parsed.username or not E.clean(a):continue
        if not (".pdf" in parsed.path.lower() or re.search(r"proposic|legis\.alepe|dadosabertos\.alepe|gov\.br",target,re.I)):continue
        target=E.canonical(target)
        if target not in seen:
            seen.add(target);references.append({"label":E.clean(a)[:180],"url":target})
    return {"title":title,"url":url,"publishedAt":published.astimezone(timezone.utc).isoformat(),
            "verifiedAt":now.isoformat(),"source":"Alepe — comunicação institucional",
            "bodyAvailable":True,"bodyFingerprint":hashlib.sha256(E.clean(body).encode()).hexdigest(),
            "documentsToVerify":references[:20],"state":"awaiting_independent_reporting"}

def main():
    now=datetime.now(timezone.utc);leads=[];errors=[];discovered=[];broadcasts=[]
    try:
        raw,final=E.fetch(SOURCE["page"],SOURCE)
        discovered=L.news(BeautifulSoup(raw,"html.parser"))[:20]
        broadcasts=[{**item,"state":"audiovisual_reference_requires_review"} for item in discovered
                    if re.match(r"^Assista (?:na íntegra|ao vivo)",item["titulo"],re.I)]
        news=[item for item in discovered if item["url"] not in {x["url"] for x in broadcasts}]
        def collect(lead):
            try:
                raw,final=E.fetch(lead["url"],SOURCE)
                return article_metadata(lead,raw,final,now),None
            except Exception as ex:return None,{"url":lead["url"],"error":str(ex)[:200]}
        with cf.ThreadPoolExecutor(max_workers=3) as pool:
            for lead,error in pool.map(collect,news):
                if lead:leads.append(lead)
                if error:errors.append(error)
    except Exception as ex:errors.append({"url":SOURCE["page"],"error":str(ex)[:200]})
    status="error" if errors and not leads else "partial" if errors else "ok"
    if status=="error" and OUTPUT.exists():
        try:
            old=json.loads(OUTPUT.read_text())
            leads=[{**lead,"state":"stale_requires_reverification"} for lead in old.get("leads",[])]
        except (OSError,ValueError):pass
    report={"checkedAt":now.isoformat(),"source":"Alepe — notícias oficiais","sourceUrl":SOURCE["page"],
            "status":status,"mode":"original_reporting","leads":sorted(leads,key=lambda r:r["publishedAt"],reverse=True),
            "errors":errors,"audiovisualReferences":broadcasts,"apiCollectorUnchanged":True,
            "publicationPolicy":"Verify facts, allegations and legislative stage independently; write original reporting; deduplicate against Wix; credit official sources in final table; use editorial_ready.py and cover_guard.py for new news drafts only. Proposition analysis remains in alepe_individual.py."}
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("ALEPE NEWS LEADS",json.dumps({"status":status,"discovered":len(discovered),"verified":sum(x["state"]=="awaiting_independent_reporting" for x in leads),"audiovisualReferences":len(broadcasts),"errors":len(errors),"published":0}),flush=True)
    if status=="error":raise SystemExit(1)

if __name__=="__main__":main()
