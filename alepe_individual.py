"""Individual legislative news briefs from official ALEPE API records.
No claim of approval or implementation. Stable deduplication and bounded batches.
Historical records are labeled by their original publication dates.
"""
import datetime as dt, html, json, os, re, time
from pathlib import Path
from urllib.parse import urlencode
from bs4 import BeautifulSoup
import sync as core
NOW=dt.datetime.now(dt.timezone.utc)
TODAY=NOW.astimezone(dt.timezone(dt.timedelta(hours=-3))).date()
BASE="https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/"
COVER_POST="4a6ae1d4-23a1-4dea-b14a-a52a9d8f8205"
TYPES={"projetos":"Projeto","requerimentos":"Requerimento"}
def clean(v):
    return " ".join(BeautifulSoup(html.unescape(str(v or "")),"html.parser").get_text(" ",strip=True).split())
def date(v):
    try:return dt.datetime.strptime(v,"%d/%m/%Y").date()
    except (ValueError,TypeError):return None
def record_id(k,r):
    n,y,i=(str(r.get(x,"")) for x in ("numero","ano","docid"))
    if not all(re.fullmatch(r"[0-9]+",s) for s in (n,y,i)):raise ValueError("invalid identity")
    return f"alepe-api-{k}-{y}-{n}-{i}",n,y
def sensitive(s):
    # Keep private contact details, victim identities and individual sensitive
    # circumstances out of unattended publication. Source remains available.
    return bool(re.search(r"\b(?:CPF|RG|telefone|whatsapp|e-mail|endereço residencial|prontuário|diagnóstico de|vítima de estupro|menor de idade|abuso sexual|violência sexual|suicídio|acusad[oa] de|suspeit[oa] de)\b|\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",s,re.I))
def cut(s,maxlen):
    if len(s)<=maxlen:return s
    return s[:maxlen+1].rsplit(" ",1)[0].rstrip(" ,;:") + "…"
def render(k,r,observed):
    slug,n,y=record_id(k,r)
    typ=clean(r.get("tipo")) if k=="projetos" else "Requerimento"
    label=typ.capitalize() if typ else TYPES[k]
    subtype=clean(r.get("subtipo"))
    ementa=clean(r.get("ementa"))
    d=date(r.get("datapublicacao"))
    if (d and d>TODAY) or (not d and r.get("datapublicacao")) or not ementa or len(ementa)<12:raise ValueError("insufficient or invalid source record")
    authors=[clean(x) for x in r.get("autores",[]) if clean(x)] if isinstance(r.get("autores"),list) else []
    # Public legislative ementas are official acts. Do not copy news articles.
    # Preserve the official wording as an attributed extract, not a quotation
    # from a third-party news story. Sensitive records get a metadata brief.
    restricted=sensitive(ementa)
    context=subtype if subtype else label
    if k=="projetos" and not restricted:
        # Keep the number visible even when the subject is long.
        topic=ementa.rstrip(".")
        title=f"Alepe: {label} {n}/{y} — {cut(topic,92)}"
    else:
        title=f"Alepe: {label} {n}/{y} — {cut(context,100)}" if context.lower()!=label.lower() else f"Alepe: {label} {n}/{y} registrado na base legislativa"
    url=BASE+k+"/?"+urlencode({"numero":n,"ano":y,"formato":"xml"})
    lead=f"A base oficial de dados abertos da Assembleia Legislativa de Pernambuco (Alepe) registra o {label.lower()} nº {n}/{y}."
    lead+=f" A data de publicação informada é {d.strftime('%d/%m/%Y')}." if d else " A data de publicação original não consta na listagem consultada."
    if authors:lead+=" A autoria registrada é de "+", ".join(authors)+"."
    else:lead+=" A listagem consultada não informa a autoria."
    nodes=[core.para(lead)]
    if subtype:nodes.append(core.para("Classificação registrada pela Assembleia: "+subtype+"."))
    if restricted:
        nodes.append(core.para("A ementa contém informações que exigem conferência editorial antes de serem reproduzidas. A identificação do ato e sua consulta oficial estão disponíveis nesta nota.",url))
    else:
        nodes.append(core.para("Objeto da proposição, conforme a ementa oficial:"))
        # Long procedural requests contain extensive enumerations. Do not
        # pretend the summary is the complete act; direct access is retained.
        if len(ementa)>1800:
            nodes.append(core.para(cut(ementa,1800)))
            nodes.append(core.para("A ementa acima é um trecho da listagem; consulte o documento integral.",url))
        else:nodes.append(core.para(ementa))
    if k=="requerimentos":
        nodes.append(core.para("O conteúdo da ementa expressa o pedido e os fundamentos de seus autores; eventuais alegações não constituem, por si sós, fatos comprovados."))
        nodes.append(core.para("O registro de um requerimento não comprova que o pedido tenha sido deferido ou executado. A deliberação e os encaminhamentos devem ser conferidos nos atos da Assembleia."))
    else:
        nodes.append(core.para("A presença do projeto na base de proposições não comprova sua aprovação, sanção ou vigência. A consulta individual permite verificar o texto do ato; a fase atual deve ser confirmada nos registros de tramitação."))
    nodes.append(core.para("Consultar a proposição nº "+n+"/"+y+" na API oficial da Alepe",url))
    return slug,title,lead,nodes,url,restricted
def main():
    report=json.loads(Path("legislative-state.json").read_text(encoding="utf-8"))
    ds=report["datasets"];items=[];bad=[]
    for k in TYPES:
        d=ds[k]
        if d["status"]!="ok" or len(d["rows"])!=d["sourceCount"]:raise ValueError("snapshot incomplete "+k)
        age=NOW-dt.datetime.fromisoformat(d["observedAt"])
        if age>dt.timedelta(days=2) or age<dt.timedelta(minutes=-10):raise ValueError("snapshot stale "+k)
        for r in d["rows"]:
            try:
                entry=render(k,r,d["observedAt"])
                items.append((date(r.get("datapublicacao")),k,r,entry,d["observedAt"]))
            except Exception as e:bad.append({"kind":k,"docid":r.get("docid"),"reason":str(e)[:150]})
    items.sort(key=lambda i:(i[0] or dt.date.min,int(i[2]["numero"])),reverse=True)
    cats=core.api("GET","blog/v3/categories?paging.limit=100")["categories"]
    ids=[c["id"] for c in cats if c.get("language")=="pt" and c.get("label") in ("Política","Pernambuco","Notícias")]
    if not ids:raise ValueError("category unavailable")
    live=list(core.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    drafts=list(core.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    known={p.get("slug") or p.get("seoSlug") for p in live+drafts}
    # A previous standalone story may already be linked to this specific
    # proposition. Do not duplicate its direct source identity.
    linked=set()
    for p in live+drafts:
        u=core.original_source(p.get("richContent",{}).get("nodes",[]))
        if u.startswith(BASE) and "numero=" in u and "ano=" in u:
            from urllib.parse import urlsplit,parse_qs
            x=urlsplit(u);q=parse_qs(x.query)
            linked.add((x.path.strip("/").split("/")[-1],q.get("numero",[""])[0],q.get("ano",[""])[0]))
    anchor=core.api("GET","blog/v3/posts/"+COVER_POST+"?fieldsets=RICH_CONTENT")["post"]
    cover=core.cover_id(anchor)
    credits=[core.plain_node(n) for n in anchor["richContent"]["nodes"] if core.plain_node(n).startswith("Imagem de capa:")]
    if not cover or len(credits)!=1 or "CC BY-SA 4.0" not in credits[0]:raise ValueError("licensed archive cover not verified")
    limit=min(50,max(1,int(os.environ.get("ALEPE_BATCH_SIZE","30"))))
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publishing disabled")
    results=[];skipped=0;started=time.monotonic()
    for d,k,r,entry,observed in items:
        slug,title,lead,nodes,url,restricted=entry
        if slug in known or (k,str(r["numero"]),str(r["ano"])) in linked:skipped+=1;continue
        if len(results)>=limit or time.monotonic()-started>540:break
        nodes.extend([core.para(core.CREDITS_HEADING),core.para("Produção: O Estopim — nota legislativa automatizada a partir de dados oficiais"),core.para("Data original do registro: "+(d.strftime("%d/%m/%Y") if d else "não informada na listagem oficial")),core.para("Consulta à listagem: "+observed),core.para(credits[0]),core.para("Fonte e matéria original: proposição oficial da Alepe",url)])
        post={"title":title,"memberId":core.AUTHOR,"seoSlug":slug,"language":"pt","firstPublishedDate":dt.datetime.now(dt.timezone.utc).isoformat(),"excerpt":cut(lead,450),"categoryIds":ids,"richContent":{"nodes":nodes},"media":{"wixMedia":{"image":{"id":cover}},"displayed":True,"custom":True}}
        try:
            created=core.api("POST","blog/v3/draft-posts",{"draftPost":post,"publish":True})["draftPost"]
            saved=core.verify_body(created["id"],nodes)
            if saved.get("slug")!=slug or core.cover_id(saved)!=cover or not set(ids).issubset(saved.get("categoryIds",[])):raise RuntimeError("verification mismatch")
            known.add(slug)
            results.append({"id":created["id"],"slug":slug,"kind":k,"number":r["numero"],"year":r["ano"],"metadataOnly":restricted})
            print("ALEPE INDIVIDUAL VERIFIED",created["id"],slug,flush=True)
        except Exception as e:
            bad.append({"kind":k,"docid":r["docid"],"reason":str(e)[:160]})
            # Stop after an ambiguous publication failure; next run reconciles
            # Wix slugs before retrying instead of creating duplicates.
            print("ALEPE INDIVIDUAL ERROR",str(e)[:180],flush=True);break
    covered=sum(1 for _,k,r,e,_ in items if e[0] in known or (k,str(r["numero"]),str(r["ano"])) in linked)
    summary={"checkedAt":NOW.isoformat(),"sourceRecords":sum(len(ds[k]["rows"]) for k in TYPES),"eligible":len(items),"covered":covered,"published":results,"pending":len(items)-covered,"issues":bad}
    Path("alepe-individual-report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print("ALEPE INDIVIDUAL SUMMARY",json.dumps({k:v for k,v in summary.items() if k not in ("published","issues")}|{"publishedCount":len(results),"issuesCount":len(bad)}),flush=True)
if __name__=="__main__":main()
