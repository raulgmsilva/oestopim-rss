"""Google News sitemap: published original editorial news only, trailing 48 hours."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, quote
from xml.etree import ElementTree as ET
import logging
from sync import api, norm

ROOT="https://www.oestopim.com.br"
SM="http://www.sitemaps.org/schemas/sitemap/0.9"
NEWS="http://www.google.com/schemas/sitemap-news/0.9"
ET.register_namespace("",SM)
ET.register_namespace("news",NEWS)
def node(parent,ns,name,text=None):
    e=ET.SubElement(parent,"{"+ns+"}"+name)
    if text is not None:e.text=str(text)
    return e
def run():
    now=datetime.now(timezone.utc)
    cutoff=now-timedelta(hours=48)
    categories=api("GET","blog/v3/categories?paging.limit=100")["categories"]
    excluded={x["id"] for x in categories if norm(x["label"]) in {"opiniao","editorial","resenhas de livros","diarios de leitura","analises de tecnologia"}}
    root=ET.Element("{"+SM+"}urlset")
    offset=0;seen=set();count=0
    while count<1000:
        q=api("POST","blog/v3/posts/query",{"query":{"paging":{"limit":100,"offset":offset},"sort":[{"fieldName":"firstPublishedDate","order":"DESC"}]}})
        rows=q.get("posts",[])
        if not rows:break
        old=False
        for p in rows:
            date=p.get("firstPublishedDate")
            if not date:continue
            dt=datetime.fromisoformat(date.replace("Z","+00:00"))
            if dt<cutoff:old=True;continue
            if dt>now or p.get("language") not in ("pt","pt-BR"):continue
            slug=p.get("slug","");title=p.get("title","").strip()
            # Syndicated reports remain in Wix's normal sitemap. Prioritize original journalism in News.
            if not slug or slug.startswith("agencia-") or len(title)<10 or excluded.intersection(p.get("categoryIds",[])):continue
            if norm(title).startswith(("opiniao ","editorial ","resenha ")):continue
            s=api("GET","promote/seo/v1/item-seo-tags/BLOG_POST/"+p["id"])["itemSeoTags"]
            tags=[x["tag"] for x in s.get("resolvedTags",[]) if not x["tag"].get("disabled")]
            if any("noindex" in t.get("props",{}).get("content","").lower() for t in tags if t.get("props",{}).get("name","").lower() in ("robots","googlebot","googlebot-news")):continue
            canonical=next((t.get("props",{}).get("href","") for t in tags if t.get("props",{}).get("rel")=="canonical"),"")
            u=urlsplit(canonical)
            if u.scheme!="https" or u.hostname!="www.oestopim.com.br" or u.query or u.fragment or not u.path.startswith("/blog-1/post/"):continue
            if canonical in seen:continue
            seen.add(canonical)
            entry=node(root,SM,"url")
            node(entry,SM,"loc",quote(canonical,safe=":/%"))
            n=node(entry,NEWS,"news")
            pub=node(n,NEWS,"publication")
            node(pub,NEWS,"name","O Estopim")
            node(pub,NEWS,"language","pt")
            node(n,NEWS,"publication_date",dt.isoformat())
            node(n,NEWS,"title",title)
            count+=1
            if count>=1000:break
        offset+=len(rows)
        if old or offset>=int(q.get("pagingMetadata",{}).get("total",offset)):break
    ET.indent(root,space="  ")
    ET.ElementTree(root).write("news-sitemap.xml",encoding="utf-8",xml_declaration=True)
    logging.info("Sitemap Google Notícias: %d matérias originais das últimas 48 horas",count)
if __name__=="__main__":run()
