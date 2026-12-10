"""Publish original data journalism from official ALEPE listings, never copied news.
One bulletin per newest source publication date; no claim about legislative status."""
import datetime as dt, json, os, re, hashlib, html
from pathlib import Path
from collections import Counter
import sync as core
from bs4 import BeautifulSoup
NOW=dt.datetime.now(dt.timezone.utc)
LOCAL=NOW.astimezone(dt.timezone(dt.timedelta(hours=-3)))
KEYS={"projetos":"projetos de lei"}
def parse_date(s):
    try:return dt.datetime.strptime(s,"%d/%m/%Y").date()
    except (ValueError,TypeError):return None
def day(s):return s.strftime("%d/%m/%Y")
def main():
    data=json.loads(Path("legislative-state.json").read_text(encoding="utf-8"))
    datasets=data["datasets"]
    rows={}
    for k in KEYS:
        d=datasets[k]
        if d["status"]!="ok" or len(d["rows"])!=d["sourceCount"]:raise ValueError("unverified or partial ALEPE listing "+k)
        age=NOW-dt.datetime.fromisoformat(d["observedAt"])
        if age>dt.timedelta(hours=8) or age<dt.timedelta(minutes=-10):raise ValueError("snapshot not fresh")
        records={}
        for r in d["rows"]:
            if not str(r.get("tipo","")).strip().upper().startswith("PROJETO DE LEI "):continue
            date=parse_date(r.get("datapublicacao"))
            if not date or not LOCAL.date()-dt.timedelta(days=9)<=date<=LOCAL.date():continue
            if not str(r.get("docid","")).isdigit() or not str(r.get("numero","")).isdigit() or not str(r.get("ano","")).isdigit():raise ValueError("invalid proposition identifier")
            records[r["docid"]]=(date,r)
        rows[k]=list(records.values())
    all_dates=[date for v in rows.values() for date,r in v]
    if not all_dates:print("ALEPE PUBLISH no recent dated propositions");return
    first,last=min(all_dates),max(all_dates)
    total=len(all_dates)
    if total<3:print("ALEPE PUBLISH insufficient records for bulletin");return
    slug="dados-alepe-api-"+last.isoformat()
    title=f"Dados da Alepe: {total} proposições registradas entre {first.strftime('%d/%m')} e {last.strftime('%d/%m')}"
    live=list(core.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    drafts=list(core.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    for p in live+drafts:
        if (p.get("slug") or p.get("seoSlug"))==slug or core.norm(p.get("title",""))==core.norm(title):
            print("ALEPE PUBLISH already exists",slug,p.get("id"));return
    # Avoid a second report on substantially the same set when only the calendar window moves.
    for p in live+drafts:
        if not (p.get("slug") or p.get("seoSlug") or "").startswith("dados-alepe-api-"):continue
        try:previous=dt.date.fromisoformat((p.get("slug") or p.get("seoSlug"))[-10:])
        except ValueError:continue
        if previous>=last:print("ALEPE PUBLISH no newer source date");return
    cats=core.api("GET","blog/v3/categories?paging.limit=100")["categories"]
    ids=[c["id"] for c in cats if c.get("language")=="pt" and c.get("label") in ("Política","Pernambuco","Notícias")]
    if not ids:raise ValueError("destination categories unavailable")
    counts=", ".join(f"{len(rows[k])} {KEYS[k]}" for k in KEYS)
    lead=f"Levantamento automático do O Estopim na API oficial da Assembleia Legislativa de Pernambuco identificou {counts} com data de publicação entre {day(first)} e {day(last)}. Os números correspondem às listagens consultadas, não a votações concluídas."
    nodes=[core.para(lead),core.para("O recorte considera os registros únicos identificados na base de projetos de lei, dentro dos dez dias corridos anteriores à consulta. A data mais recente encontrada nas listagens foi "+day(last)+". A data de coleta não deve ser confundida com a data de publicação da proposição.")]
    for k,v in rows.items():
        by=Counter(date for date,r in v)
        if not v:continue
        days="; ".join(f"{day(date)}: {n}" for date,n in sorted(by.items()))
        nodes.append(core.para(f"{KEYS[k].capitalize()} — {len(v)} registros. Distribuição por data de publicação: {days}.",datasets[k]["source"]))
        if k=="indicacoes":
            subjects=Counter(BeautifulSoup(html.unescape(str(r.get("subtipo",""))),"html.parser").get_text(" ",strip=True) for _,r in v if r.get("subtipo"))
            if subjects:
                nodes.append(core.para("Entre os assuntos classificados pela própria Assembleia, os mais frequentes foram "+ "; ".join(f"{s} ({n})" for s,n in subjects.most_common(5))+"."))
    nodes.append(core.para("A presença de um projeto de lei no cadastro não permite concluir que a matéria tenha sido aprovada, sancionada ou executada. Para acompanhar a tramitação individual, é necessário consultar os atos e documentos oficiais correspondentes."))
    nodes.append(core.para("O leitor pode pesquisar as listagens no Monitor Legislativo da editoria Política do O Estopim. O boletim é gerado a partir dos dados oficiais, sem reproduzir matérias da assessoria de imprensa."))
    choices=[("Assembleia Legislativa de Pernambuco, Recife, Brasil.jpg","Palácio Joaquim Nabuco, sede histórica da Assembleia Legislativa de Pernambuco"),("Assembleia Legislativa de Pernambuco02.jpg","Edifício da Assembleia Legislativa de Pernambuco em fotografia de arquivo")]
    from cover_guard import Guard,assert_ready
    if core._cover_guard is None:core._cover_guard=Guard(core)
    cover=None
    for filename,desc in choices:
        try:
            u,credit,_=core.commons_image(filename,desc)
            image=core.media(u,"IMAGE")
            core._cover_guard.check({"seoSlug":slug,"media":{"wixMedia":{"image":{"id":image["id"]}}}},reserve=False,strict=True)
            cover=image;break
        except Exception as e:print("ALEPE COVER",type(e).__name__,str(e)[:100])
    if not cover:raise ValueError("pending_unique_cover: no licensed relevant unique READY archive photo")
    nodes.append(core.para(core.CREDITS_HEADING))
    nodes.extend([core.para("Produção: O Estopim — boletim automatizado de dados públicos"),core.para("Fonte: API oficial de Dados Abertos da Alepe","https://dadosabertos.alepe.pe.gov.br/"),core.para("Consulta: "+data["checkedAt"]),core.para("Imagem de capa: "+credit)])
    for k in KEYS:nodes.append(core.para("Base consultada: "+KEYS[k],datasets[k]["source"]))
    nodes.append(core.para("Fonte e matéria original: dados oficiais da Alepe","https://dadosabertos.alepe.pe.gov.br/"))
    post={"title":title,"memberId":core.AUTHOR,"seoSlug":slug,"language":"pt","firstPublishedDate":NOW.isoformat(),"excerpt":"Boletim automatizado da API oficial, com recorte por data de publicação e classificação das proposições.","categoryIds":ids,"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":cover["id"]}},"displayed":True,"custom":True}}
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publishing disabled")
    d=core.api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
    after=core.verify_body(d["id"],nodes)
    if after.get("slug")!=slug or core.cover_id(after)!=cover["id"] or not set(ids).issubset(after.get("categoryIds",[])):raise RuntimeError("Wix verification mismatch")
    assert_ready(core,core.cover_id(after))
    print("ALEPE API PUBLISHED VERIFIED",d["id"],slug,total,flush=True)
if __name__=="__main__":main()
