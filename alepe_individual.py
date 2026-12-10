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
TYPES={"projetos":"Projeto"}
def is_bill(r):
    return clean(r.get("tipo")).upper().startswith("PROJETO DE LEI ")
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
def analysis(k,subtype,ementa,restricted,authors):
    if restricted:
        raise ValueError("sensitive proposition requires individually researched editorial article")
    topic=core.norm(subtype+" "+ementa)
    # Conditional implications, not unsupported claims about actual effects,
    # approval, popularity, reactions, political motives or opinion polls.
    if re.search(r"\b(credito suplementar|credito especial|orcamento|dotacao|repasse de recursos)\b",topic):
        impacts="A questão central é a autorização orçamentária: é necessário distinguir a dotação prevista, os recursos efetivamente empenhados, liquidados e pagos. A abertura de crédito, por si só, não comprova aumento da despesa executada nem entrega de serviços."
        oversight="A análise depende da origem dos recursos, da ação orçamentária beneficiada e da comparação com a dotação anterior. Esses elementos permitem avaliar eventual remanejamento de prioridades, capacidade de execução e mecanismos de controle."
        politics="Para o Executivo e a Alepe, a transparência da justificativa fiscal e do processo deliberativo é um critério relevante de prestação de contas. Eventuais críticas ou manifestações de apoio precisam ser atribuídas a fontes identificadas."
    elif re.search(r"\b(pedido de informacoes|informacoes|esclarecimentos|fiscalizacao)\b",topic) and k=="requerimentos":
        impacts="O pedido de informações é um instrumento de controle parlamentar. Seu alcance depende do conteúdo solicitado, do órgão destinatário e da resposta efetivamente apresentada; a existência do pedido não comprova irregularidade."
        oversight="O acompanhamento deve verificar o prazo aplicável, a existência de resposta oficial e a suficiência dos documentos apresentados. Uma eventual divergência pode ser esclarecida por nova manifestação do órgão responsável."
        politics="A relação entre a Alepe e o Executivo pode ser examinada pela publicidade do pedido e da resposta. Sem manifestações documentadas, não é possível atribuir ao requerimento uma disputa política específica nem medir efeitos sobre a imagem das instituições."
    elif re.search(r"\b(voto de aplauso|congratulacoes|pesar|homenagem|medalha|titulo honorifico)\b",topic):
        impacts="A proposição possui dimensão institucional e simbólica: o reconhecimento ou a homenagem não equivale, por si, à criação de política pública, benefício financeiro ou obrigação administrativa."
        oversight="Para avaliar a relevância pública do ato, cabe verificar o fundamento da homenagem, os critérios de reconhecimento e a deliberação registrada. Caso haja despesas associadas, elas devem ser identificadas separadamente."
        politics="A escolha das homenagens integra a agenda de representação parlamentar. O significado político deve ser avaliado pelo contexto documentado e pelas manifestações públicas dos envolvidos, sem presumir apoio ou rejeição popular."
    elif re.search(r"\b(reuniao extraordinaria|dispensa de intersticio|regime de urgencia|retirada de proposicao|reuniao solene)\b",topic):
        impacts="O requerimento trata do procedimento legislativo. A convocação, a alteração de prazos ou a organização de uma sessão pode afetar o calendário de debate, mas o efeito depende da deliberação e das regras regimentais aplicáveis."
        oversight="É necessário distinguir a solicitação, a decisão sobre o requerimento e a votação das matérias envolvidas. A pauta, as atas e os registros de votação permitem verificar o que efetivamente aconteceu."
        politics="A publicidade das etapas e o tempo disponível para exame das proposições são aspectos relevantes da relação entre governo, parlamentares e sociedade. A ementa isolada não demonstra se houve conflito entre bancadas ou reação da opinião pública."
    elif re.search(r"\b(ipva|tribut|imposto|taxa|ibs|isencao|arrecadacao)\b",topic):
        impacts="O efeito tributário depende das regras de incidência, dos contribuintes alcançados, das exceções e da data de vigência. Alterações na arrecadação podem repercutir no financiamento de serviços, mas exigem estimativas oficiais para quantificação."
        oversight="A análise deve comparar a legislação vigente com o texto proposto, verificar justificativas e estudos de impacto fiscal e identificar os grupos afetados. A ementa não permite calcular a consequência financeira individual."
        politics="No debate entre Executivo e Legislativo, a distribuição de encargos e benefícios e a transparência das estimativas são elementos de avaliação pública. Não há base nesta listagem para atribuir aprovação ou rejeição à população."
    elif re.search(r"\b(saude|hospital|sus|sassepe|tratamento|medicamento|educacao|escola|professor|ensino)\b",topic):
        impacts="A eventual repercussão sobre os serviços públicos depende do público atendido, da capacidade instalada, das responsabilidades atribuídas aos órgãos e dos recursos disponíveis. Uma previsão legal não assegura, por si só, implementação."
        oversight="O acompanhamento precisa considerar metas, prazos, fonte de financiamento, critérios de acesso e indicadores de atendimento. Se a proposição alterar uma norma existente, é necessário comparar as redações e os efeitos concretos."
        politics="A execução e a prestação de contas permitem avaliar as responsabilidades do governo e do Legislativo. Críticas de usuários, trabalhadores ou entidades só podem ser apresentadas como reações quando documentadas."
    elif re.search(r"\b(vegetacao|preservacao permanente|meio ambiente|supressao|ambiental)\b",topic):
        impacts="Eventuais intervenções ambientais exigem verificar a área afetada, a finalidade, os estudos e as condições de licenciamento aplicáveis. A autorização legislativa não equivale automaticamente à licença ambiental ou à execução da obra."
        oversight="O exame deve considerar alternativas, medidas de mitigação e compensação, fiscalização e participação dos grupos atingidos, quando previstas. A ementa não permite estimar a magnitude do impacto."
        politics="A responsabilidade institucional envolve compatibilizar a justificativa de interesse público com as exigências ambientais e a transparência decisória. Reações de comunidades ou organizações exigem apuração própria."
    else:
        impacts="O alcance concreto do ato depende do texto integral, das competências dos órgãos envolvidos e da fase de tramitação. Uma proposição registrada não produz automaticamente os efeitos pretendidos."
        oversight="A avaliação exige identificar quem será alcançado, quais obrigações ou procedimentos mudariam, os custos quando aplicáveis e os mecanismos de fiscalização. Esses pontos devem ser comparados com a legislação e os atos posteriores."
        politics="A relevância institucional está na responsabilidade pela proposição, na deliberação e na possibilidade de fiscalização pública. A listagem não fornece elementos para medir a repercussão na imagem do governo ou da Assembleia."
    # This is a minimum institutional reading only; publication of in-depth
    # political analysis is performed by researched editorial workflow.
    return [core.para("Impactos e consequências em análise"),core.para(impacts),core.para(oversight),core.para("Contexto político e fiscalização"),core.para(politics)]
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
    lead=f"A Assembleia Legislativa de Pernambuco (Alepe) registra o {label.lower()} nº {n}/{y}."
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
    nodes.extend(analysis(k,subtype,ementa,restricted,authors))
    return slug,title,lead,nodes,url,restricted
def select_unique_cover(d,slug):
    """Check all published and draft covers before selecting a licensed photo."""
    from cover_guard import Guard,CoverPending
    from cover_repair import candidates
    if core._cover_guard is None:core._cover_guard=Guard(core)
    guard=core._cover_guard
    target={**d,"seoSlug":slug,"slug":slug}
    try:
        guard.check(target,reserve=False,strict=True)
        return d["media"],d["richContent"]
    except CoverPending as e:
        if "Auditoria de capas" in str(e):raise
    # Candidate discovery does not modify the original draft. Reuse the
    # licensed photographic search and the global fingerprint gate.
    failures=[]
    seen=set()
    for url,credit in candidates(target,d):
        if url in seen:continue
        seen.add(url)
        if len(seen)>12:break
        try:
            image=core.media(url,"IMAGE")
            media={"wixMedia":{"image":{"id":image["id"]}},"displayed":True,"custom":True}
            guard.check({**target,"media":media},reserve=False,strict=True)
            nodes=list(d["richContent"]["nodes"])
            idx=next((i for i,n in enumerate(nodes) if core.plain_node(n).startswith(("Imagem de capa:","Crédito da imagem:"))),None)
            if idx is None:raise CoverPending("Crédito de capa ausente no rascunho")
            nodes[idx]=core.para("Imagem de capa: "+credit)
            return media,{**d["richContent"],"nodes":nodes}
        except Exception as e:
            failures.append(str(e)[:100])
            if "429" in str(e) or "Auditoria de capas" in str(e):raise
    raise CoverPending("Nenhuma fotografia licenciada inédita e pronta: "+("; ".join(failures[-2:]) or "sem candidatos"))

def main():
    """Publish only independently researched editorial drafts, not templates."""
    report=json.loads(Path("legislative-state.json").read_text(encoding="utf-8"))
    ds=report["datasets"];source={}
    for k in TYPES:
        d=ds[k]
        if d["status"]!="ok" or len(d["rows"])!=d["sourceCount"]:raise ValueError("snapshot incomplete "+k)
        for r in d["rows"]:
            if not is_bill(r):continue
            try:slug,n,y=record_id(k,r)
            except ValueError:continue
            source[slug]={"kind":k,"number":n,"year":y,"date":r.get("datapublicacao"),"docid":r.get("docid"),
                "url":BASE+k+"/?"+urlencode({"numero":n,"ano":y,"formato":"xml"})}
    live=list(core.pages("blog/v3/posts/query","posts",("RICH_CONTENT",)))
    drafts=list(core.pages("blog/v3/draft-posts/query","draftPosts",("RICH_CONTENT",)))
    live_by={p.get("slug") or p.get("seoSlug"):p for p in live}
    draft_by={p.get("slug") or p.get("seoSlug"):p for p in drafts}
    marker="Apuração editorial: análise legislativa documentada"
    def reviewed(p):
        return p and any(core.plain_node(n)==marker for n in p.get("richContent",{}).get("nodes",[]))
    queue=[];results=[];bad=[]
    for slug,rec in source.items():
        p=live_by.get(slug);d=draft_by.get(slug)
        if reviewed(p):continue
        queue.append({"slug":slug,**rec,"existingPostId":p.get("id") if p else None,"draftId":d.get("id") if d else None,"state":"ready_draft" if reviewed(d) else "research_required"})
    queue.sort(key=lambda x:(x["state"]!="ready_draft",-(date(x["date"]) or dt.date.min).toordinal(),-int(x["number"])))
    limit=min(30,max(1,int(os.environ.get("ALEPE_BATCH_SIZE","30"))))
    if os.environ.get("ENABLE_PUBLISH")!="true":raise ValueError("publishing disabled")
    for item in queue:
        if len(results)>=limit:break
        if item["state"]!="ready_draft":continue
        slug=item["slug"];d=draft_by[slug];nodes=d.get("richContent",{}).get("nodes",[]);pid=d["id"]
        try:
            if not d.get("title"):raise ValueError("reviewed draft missing title")
            text=[core.plain_node(n) for n in nodes]
            head=text.index(core.CREDITS_HEADING)
            body=[x for x in text[:head] if len(x)>=80]
            if len(body)<5 or sum(map(len,body))<1000:raise ValueError("analysis insufficient")
            if core.original_source(nodes)!=item["url"]:raise ValueError("official proposition identity missing")
            if not any(x.startswith("Imagem de capa: ") and len(x)>40 for x in text[head:]):raise ValueError("cover attribution missing")
            links={u for n in nodes for u in core.node_links(n)}
            if len({u for u in links if u.startswith("https://") and "oestopim.com.br" not in u})<2:raise ValueError("independent supporting source missing")
            p=live_by.get(slug)
            if p and p.get("id")!=pid:raise ValueError("draft would duplicate existing post")
            # Strict preflight checks READY and all archive fingerprints.
            # The shared gateway independently reserves the selected image.
            item["state"]="pending_unique_cover"
            media,rich=select_unique_cover(d,slug)
            nodes=rich["nodes"]
            payload={"id":pid,"memberId":d["memberId"],"title":d["title"],"excerpt":d.get("excerpt",""),"richContent":rich,"media":media,"categoryIds":d.get("categoryIds",[])}
            core.api("PATCH","blog/v3/draft-posts/"+pid,{"draftPost":payload,"action":"UPDATE_PUBLISH"})
            saved=core.verify_body(pid,nodes)
            if saved.get("slug")!=slug or core.cover_id(saved)!=core.cover_id(payload):raise RuntimeError("published identity/cover mismatch")
            from cover_guard import assert_ready
            assert_ready(core,core.cover_id(saved))
            results.append({"id":pid,"slug":slug,"updated":bool(p)})
            print("ALEPE ANALYSIS VERIFIED",pid,slug,flush=True)
        except Exception as e:
            bad.append({"id":pid,"slug":slug,"reason":str(e)[:200]})
            print("ALEPE ANALYSIS DEFERRED",slug,str(e)[:200],flush=True)
            if "Auditoria de capas" in str(e) or isinstance(e,RuntimeError):break
    done={x["slug"] for x in results}
    remaining=[x for x in queue if x["slug"] not in done]
    summary={"checkedAt":NOW.isoformat(),"sourceRecords":len(source),"reviewedPublished":len(source)-len(queue)+len(results),"published":results,"pending":len(remaining),"issues":bad,"queue":remaining}
    Path("alepe-individual-report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print("ALEPE ANALYSIS SUMMARY",json.dumps({k:v for k,v in summary.items() if k not in ("published","issues","queue")}|{"publishedCount":len(results),"issuesCount":len(bad)}),flush=True)
if __name__=="__main__":main()
