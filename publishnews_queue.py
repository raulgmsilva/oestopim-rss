"""Persistent PublishNews editorial queue. Only independently reviewed packages are imported."""
import json, os, re, hashlib
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit
import sync as C
import editorial_ready as R

LEADS=Path("publishnews-leads.json")
PACKAGES=Path("publishnews-packages")
REPORT=Path("publishnews-production-state.json")
PREFIX="publishnews-autoral-"
LIMIT=20
def now():return datetime.now(timezone.utc).isoformat()
def canonical(url):
    p=urlsplit(str(url or ""))
    return "https://"+(p.hostname or "").lower()+p.path.rstrip("/")
def source_url(url):
    p=urlsplit(str(url or ""))
    return p.scheme=="https" and p.hostname=="www.publishnews.com.br" and bool(re.fullmatch(r"/materias/20\d\d/\d\d/\d\d/[^/]+/?",p.path)) and not p.username
def https(url):
    p=urlsplit(str(url or ""))
    return p.scheme=="https" and bool(p.hostname) and not p.username and not p.password
def validate(p,lead):
    if p.get("reviewed") is not True or not source_url(p.get("source")) or canonical(p["source"])!=canonical(lead["url"]):
        raise ValueError("package not independently reviewed or identity mismatch")
    if not 25<=len(p.get("title",""))<=180 or not 30<=len(p.get("excerpt",""))<=500:
        raise ValueError("missing title or subtitle")
    body=p.get("paragraphs",[])
    if not isinstance(body,list) or len(body)<5 or any(not isinstance(x,str) or len(x.strip())<70 for x in body) or sum(map(len,body))<1000:
        raise ValueError("incomplete original reporting")
    if len(set(body))!=len(body):raise ValueError("repeated paragraphs")
    refs=p.get("sources",[])
    if not refs or not any(r.get("kind")=="primary" and https(r.get("url")) and urlsplit(r["url"]).hostname!="www.publishnews.com.br" and r.get("label") for r in refs):
        raise ValueError("independent primary source missing")
    if any(not https(r.get("url")) or not r.get("label") for r in refs):raise ValueError("invalid source")
    photo=p.get("cover",{})
    if photo.get("license") not in {"CC BY 2.0","CC BY 3.0","CC BY 4.0","CC BY-SA 2.0","CC BY-SA 3.0","CC BY-SA 4.0","CC0","Public domain"} or not all(https(photo.get(k)) for k in ("url","creditUrl","licenseUrl")) or not photo.get("credit"):
        raise ValueError("photographic authorization not documented")
    if not p.get("categories") or any(not isinstance(x,str) for x in p["categories"]):raise ValueError("missing categories")
    return p
def slug_for(url):return PREFIX+hashlib.sha256(canonical(url).encode()).hexdigest()[:20]
def post_index(posts,drafts):
    by_source={};slugs=set();titles=set()
    for rows,state in ((drafts,"draft"),(posts,"published")):
        for p in rows:
            slug=p.get("slug") or p.get("seoSlug") or ""
            slugs.add(slug);titles.add(C.norm(p.get("title","")))
            url=C.original_source(p.get("richContent",{}).get("nodes",[]))
            if source_url(url):
                by_source[canonical(url)]={"id":p["id"],"state":state if state=="published" else ("scheduled" if p.get("status")=="SCHEDULED" else "draft"),"title":p.get("title"),"scheduledAt":p.get("scheduledPublishDate")}
    return by_source,slugs,titles
def create(p,lead,categories):
    cover=C.media(p["cover"]["url"],"IMAGE")
    nodes=[C.para(t) for t in p["paragraphs"]]
    nodes += [C.para(C.CREDITS_HEADING),C.para("Autoria original: Raul Silva — O estopim"),C.para("Fonte e matéria original: PublishNews — "+lead["publishedAt"][:10],p["source"])]
    nodes += [C.para(("Fonte primária: " if r.get("kind")=="primary" else "Fonte complementar: ")+r["label"],r["url"]) for r in p["sources"]]
    photo=p["cover"]
    nodes += [C.para("Imagem de capa: "+photo["credit"],photo["creditUrl"]),C.para("Licença da imagem: "+photo["license"],photo["licenseUrl"]),C.para(R.MARK)]
    post={"title":p["title"],"excerpt":p["excerpt"],"memberId":R.AUTHOR,"seoSlug":slug_for(p["source"]),"language":"pt","categoryIds":[categories[x] for x in p["categories"] if x in categories],"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":cover["id"]}},"displayed":True,"custom":True}}
    if not post["categoryIds"]:raise ValueError("no valid Portuguese category")
    C.require_unique_cover(post)
    d=C.api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":False})["draftPost"]
    saved=C.api("GET","blog/v3/draft-posts/"+d["id"]+"?fieldsets=RICH_CONTENT")["draftPost"]
    C.verify_content(saved,nodes)
    if C.cover_id(saved)!=cover["id"] or saved.get("memberId")!=R.AUTHOR:raise RuntimeError("draft metadata mismatch")
    return saved
def write(rows,errors):
    data={"checkedAt":now(),"total":len(rows),"counts":{},"items":list(rows.values()),"errors":errors}
    for v in rows.values():data["counts"][v["state"]]=data["counts"].get(v["state"],0)+1
    REPORT.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    print("PUBLISHNEWS PRODUCTION STATE",json.dumps(data["counts"]),flush=True)
def main():
    if os.environ.get("ENABLE_PUBLISH")!="true":raise RuntimeError("disabled")
    snapshot=json.loads(LEADS.read_text())
    old={}
    if REPORT.exists():
        for r in json.loads(REPORT.read_text()).get("items",[]):old[canonical(r["url"])]=r
    rows={**old}
    for lead in snapshot["leads"]:
        if source_url(lead["url"]):
            key=canonical(lead["url"])
            rows[key]={**rows.get(key,{}),"url":key,"sourceTitle":lead["title"],"publishedAt":lead["publishedAt"],"state":"awaiting_reporting"}
    packages={}
    errors=[]
    for f in sorted(PACKAGES.glob("*.json")):
        try:
            p=json.loads(f.read_text());key=canonical(p.get("source"))
            if key not in rows:raise ValueError("not in verified collection")
            packages[key]=validate(p,rows[key])
        except Exception as e:errors.append({"file":f.name,"error":str(e)[:250]})
    posts=list(C.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    drafts=list(C.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    index,slugs,titles=post_index(posts,drafts)
    for k,row in rows.items():
        row["state"]="awaiting_reporting"
        for field in ("id","title","scheduledAt","error"):row.pop(field,None)
        if k in index:row.update(index[k])
        elif k in packages:row["state"]="reviewed"
    cats={}
    for offset in range(0,1000,100):
        batch=C.api("GET","blog/v3/categories?paging.limit=100&paging.offset="+str(offset))["categories"]
        cats.update({c["label"]:c["id"] for c in batch if c.get("language")=="pt"})
        if len(batch)<100:break
    write(rows,errors)
    created=0
    for k,p in sorted(packages.items(),key=lambda x:rows[x[0]]["publishedAt"],reverse=True):
        if created>=LIMIT:break
        row=rows[k]
        if row["state"]!="reviewed":continue
        if slug_for(k) in slugs or C.norm(p["title"]) in titles:
            row.update(state="duplicate_review",error="slug or title already exists; no second post created");continue
        try:
            d=create(p,row,cats)
            row.update(state="draft",id=d["id"],title=d["title"])
            created+=1;slugs.add(slug_for(k));titles.add(C.norm(p["title"]))
            print("PUBLISHNEWS DRAFT VERIFIED",d["id"],k,flush=True)
        except Exception as e:
            row.update(state="blocked",error=str(e)[:250]);errors.append({"url":k,"error":str(e)[:250]})
            print("PUBLISHNEWS BLOCKED",k,str(e)[:250],flush=True)
        write(rows,errors)
    try:
        # Keep the existing unique-cover and native schedule gateway, restricted to this source.
        # Rebuild ownership from Wix now that temporary slug reservations
        # have become real draft IDs. Keep all duplicate checks enabled.
        C._cover_guard=None
        R.main(only_publishnews=True)
    finally:
        posts=list(C.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
        drafts=list(C.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
        index,_,_=post_index(posts,drafts)
        for k,row in rows.items():
            if k in index:row.update(index[k])
        write(rows,errors)
if __name__=="__main__":main()
