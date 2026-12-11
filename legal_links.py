"""Link identifiable public legal documents; never substitute unrelated search results."""
import copy,re,logging,unicodedata
from functools import lru_cache
from urllib.parse import urlsplit,urljoin
from bs4 import BeautifulSoup
from public_transport import public_get

RED="#d20000"
def norm(s):return unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().casefold()
def digits(s):return re.sub(r"\D","",s or "")
def official(u):
    try:
        p=urlsplit(u);h=p.hostname or ""
        return p.scheme=="https" and not p.username and not p.password and (h.endswith((".gov.br",".leg.br",".jus.br",".mp.br")) or h in ("gov.br","leg.br","jus.br","mp.br"))
    except ValueError:return False
def document(u):
    from gazette_links import official_gazette_url
    if official_gazette_url(u):return True
    if not official(u):return False
    p=urlsplit(u);path=p.path.lower()
    if p.hostname=="dadosabertos.alepe.pe.gov.br" and path=="/api/v1/proposicoes/projetos/":return bool(re.search(r"(?:^|&)numero=\\d+(?:&|$)",p.query) and re.search(r"(?:^|&)ano=\\d{4}(?:&|$)",p.query))
    if p.hostname in ("www.alepe.pe.gov.br","alepe.pe.gov.br") and path=="/servicos/download.php" and "diario-oficial-" in p.query.lower():return True
    return bool(re.search(r"\.pdf$|/legin/|/norma/\d+|/ccivil_03/|/proposicoesweb/(?:fichadetramitacao|prop_mostrarintegra)|/sdleg-getter/documento|/materia/\d+|/processo[s]?/|/jurisprudencia/|/documento[s]?/|/urn/|/atos-normativos/|/legislacao/",path))
# Verified official legislative catalog pages, not inferred file names.
SEEDS={
 "lei:15211:2025":"https://www2.camara.leg.br/legin/fed/lei/2025/lei-15211-17-setembro-2025-797997-normaatualizada-pl.pdf",
 "lei:11340:2006":"https://www2.camara.leg.br/legin/fed/lei/2006/lei-11340-7-agosto-2006-545133-norma-pl.html",
 "lei:13709:2018":"https://www2.camara.leg.br/legin/fed/lei/2018/lei-13709-14-agosto-2018-787077-norma-pl.html",
 "lei:8069:1990":"https://www2.camara.leg.br/legin/fed/lei/1990/lei-8069-13-julho-1990-372211-norma-pl.html",
 "lei:9394:1996":"https://www2.camara.leg.br/legin/fed/lei/1996/lei-9394-20-dezembro-1996-362578-norma-pl.html",
 "lei:12965:2014":"https://www2.camara.leg.br/legin/fed/lei/2014/lei-12965-23-abril-2014-778630-norma-pl.html",
 "lei:8078:1990":"https://www2.camara.leg.br/legin/fed/lei/1990/lei-8078-11-setembro-1990-365086-norma-pl.html",
 "lei:13869:2019":"https://www2.camara.leg.br/legin/fed/lei/2019/lei-13869-5-setembro-2019-789094-norma-pl.html",
 "constituicao":"https://legis.senado.leg.br/norma/579494/publicacao/16434817",
 "decreto-lei:5452:1943":"https://legis.senado.leg.br/norma/530547",
 "ec:132:2023":"https://legis.senado.leg.br/norma/37959796",
 "lc:214:2025":"https://legis.senado.leg.br/norma/40180341",
}
ALIASES={
 "ECA Digital":"lei:15211:2025","Estatuto Digital da Criança e do Adolescente":"lei:15211:2025","Estatuto da Criança e do Adolescente Digital":"lei:15211:2025",
 "Lei de Acesso à Informação":"lei:12527:2011","Lei da Ficha Limpa":"lc:135:2010","Lei de Responsabilidade Fiscal":"lc:101:2000","Lei de Execução Penal":"lei:7210:1984","Código Penal":"decreto-lei:2848:1940","Código de Processo Penal":"decreto-lei:3689:1941","Código Civil":"lei:10406:2002","Código de Processo Civil":"lei:13105:2015","Código Eleitoral":"lei:4737:1965","Código Florestal":"lei:12651:2012","Estatuto do Idoso":"lei:10741:2003","Estatuto da Pessoa Idosa":"lei:10741:2003","Estatuto da Igualdade Racial":"lei:12288:2010","Lei Brasileira de Inclusão":"lei:13146:2015","Estatuto da Pessoa com Deficiência":"lei:13146:2015","Lei de Improbidade Administrativa":"lei:8429:1992","Lei de Licitações e Contratos Administrativos":"lei:14133:2021","Lei de Drogas":"lei:11343:2006","Lei de Anistia":"lei:6683:1979","Lei de Crimes Ambientais":"lei:9605:1998","Lei de Saneamento Básico":"lei:11445:2007","Lei de Biossegurança":"lei:11105:2005","Lei de Cotas":"lei:12711:2012","Lei do Feminicídio":"lei:13104:2015",
 "Consolidação das Leis do Trabalho":"decreto-lei:5452:1943","CLT":"decreto-lei:5452:1943","Lei Maria da Penha":"lei:11340:2006","Lei Geral de Proteção de Dados Pessoais":"lei:13709:2018","Lei Geral de Proteção de Dados":"lei:13709:2018","LGPD":"lei:13709:2018",
 "Estatuto da Criança e do Adolescente":"lei:8069:1990","ECA":"lei:8069:1990",
 "Lei de Diretrizes e Bases da Educação Nacional":"lei:9394:1996","Lei de Diretrizes e Bases":"lei:9394:1996","LDB":"lei:9394:1996",
 "Marco Civil da Internet":"lei:12965:2014","Código de Defesa do Consumidor":"lei:8078:1990","Lei de Abuso de Autoridade":"lei:13869:2019","Constituição Federal de 1988":"constituicao","Constituição Federal":"constituicao","Constituição da República Federativa do Brasil":"constituicao","Constituição de 1988":"constituicao",
}
KIND={"lei complementar":"lc","lc":"lc","decreto lei":"decreto-lei","decreto-lei":"decreto-lei","decreto legislativo":"decreto legislativo","emenda constitucional":"ec","ec":"ec","medida provisoria":"mpv","mpv":"mpv","mp":"mpv","projeto de lei complementar":"plp","plp":"plp","projeto de lei":"pl","projeto de lei ordinaria":"pl","projeto de lei orcamentaria anual":"pl","projeto de lei de diretrizes orcamentarias":"pl","pl":"pl","proposta de emenda a constituicao":"pec","pec":"pec","projeto de decreto legislativo":"pdl","pdl":"pdl","projeto de resolucao":"prs","prs":"prs","plc":"plc","pls":"pls","plv":"plv","lei ordinaria":"lei","lei federal":"lei","lei":"lei","decreto":"decreto","resolucao":"resolucao","portaria":"portaria","instrucao normativa":"instrucao normativa","nota tecnica":"nota tecnica","nota oficial":"nota oficial","relatorio":"relatorio","parecer":"parecer","processo":"processo","inquerito":"inquerito","acao penal":"ap","ap":"ap","adi":"adi","adpf":"adpf","adc":"adc","ado":"ado","recurso extraordinario":"re","re":"re","habeas corpus":"hc","hc":"hc","sumula vinculante":"sv","sumula":"sumula"}
TYPE=r"Projeto de Lei Complementar|Projeto de Decreto Legislativo|Projeto de Lei Ordinária|Projeto de Lei Orçamentária Anual|Projeto de Lei de Diretrizes Orçamentárias|Projeto de Lei|Projeto de Resolução|Proposta de Emenda à Constituição|Lei Complementar|Lei Ordinária|Lei Federal|Decreto[- ]Lei|Decreto Legislativo|Emenda Constitucional|Medida Provisória|Instrução Normativa|Nota Técnica|Nota Oficial|Ação Penal|Recurso Extraordinário|Habeas Corpus|Súmula Vinculante|Lei|Decreto|Resolução|Portaria|Relatório|Parecer|Processo|Inquérito|Súmula|PLP|PLV|PLC|PLS|PEC|PDL|PRS|MPV|PL|LC|EC|MP|ADI|ADPF|ADC|ADO|AP|RE|HC"
NUM=r"(?:\d{1,3}(?:\.\d{3})+|\d{1,8})"
PAT=re.compile(r"(?<![\w-])(?P<kind>"+TYPE+r")\s*(?:n(?:[º°o.]|úmero|úm\.)?\s*\.?\s*)?(?P<num>"+NUM+r")(?![\d.])(?:\s*(?:/|,\s*de\s+|de\s+)(?:(?:\d{1,2}\s+de\s+[a-zç]+\s+de\s+)?(?P<year>18\d{2}|19\d{2}|20\d{2}|\d{2})(?!\d)))?(?![\w-])",re.I)
ALIAS=re.compile(r"(?<![\w-])(?:"+"|".join(re.escape(x) for x in sorted(ALIASES,key=len,reverse=True))+r")(?![\w-])",re.I)
CASE=re.compile(r"(?<!\d)\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}(?!\d)")
DESCRIPTIVE=re.compile(r"(?i)\b(?:relat[oó]rio (?:final )?(?:da Pol[ií]cia Federal|da PF|do Minist[eé]rio P[uú]blico(?: Federal)?|do MPF?|da PGR)|nota (?:t[eé]cnica|oficial|p[uú]blica)|den[uú]ncia (?:da PGR|do MPF?|do Minist[eé]rio P[uú]blico)|parecer|ac[oó]rd[aã]o|decis[aã]o judicial)\b")
aliasmap={norm(k):v for k,v in ALIASES.items()}
def text(n):return n.get("textData",{}).get("text") or "".join(text(c) for c in n.get("nodes",[]))
def editorial(ds):
    types={d.get("type") for d in ds}
    return {"LINK","COLOR","BOLD","UNDERLINE"}.issubset(types) and any(d.get("type")=="COLOR" and d.get("colorData",{}).get("foreground","").lower()==RED for d in ds)
def link_of(ds):return next((d.get("linkData",{}).get("link",{}).get("url","") for d in ds if d.get("type")=="LINK"),"")
def get(url,**kwargs):
    if not official(url):raise ValueError("Origem não oficial")
    r=public_get(url,timeout=(4,9),headers={"User-Agent":"O Estopim editorial reader/1.0","Accept":"application/json,text/html,application/pdf"},**kwargs)
    r.raise_for_status()
    if not official(r.url):r.close();raise ValueError("Redirecionamento externo")
    return r
@lru_cache(maxsize=2048)
def pdf_or_page(url):
    if not document(url):return None
    try:
        with get(url,stream=True) as r:
            mime=r.headers.get("Content-Type","").lower()
            if "pdf" in mime:return r.url
            if "html" not in mime:return r.url if ".pdf" in urlsplit(r.url).path.lower() else None
            b=bytearray()
            for chunk in r.iter_content(65536):
                b.extend(chunk)
                if len(b)>2500000:return r.url
            doc=BeautifulSoup(bytes(b),"html.parser")
            # Only the official document's explicitly labeled PDF, not related norms.
            for a in doc.select("a[href]"):
                label=norm(a.get_text(" ",strip=True))
                if label not in ("formato pdf","(formato pdf)","texto atualizado (pdf)","pdf","inteiro teor","texto integral (pdf)"):continue
                u=urljoin(r.url,a["href"])
                if not document(u):continue
                try:
                    with get(u,stream=True) as p:
                        if "pdf" in p.headers.get("Content-Type","").lower() or next(p.iter_content(8),b"").startswith(b"%PDF-"):return p.url
                except Exception:continue
            return r.url
    except Exception as ex:
        logging.info("JURIDICO_ACESSO | %s | %s",url,type(ex).__name__)
        return url if url in SEEDS.values() else None
@lru_cache(maxsize=2048)
def bill(kind,num,year):
    if kind not in {"pl","plp","pec","pdl","prs","plc","pls","plv","mpv"} or not year:return None
    try:
        r=get("https://dadosabertos.camara.leg.br/api/v2/proposicoes",params={"siglaTipo":kind.upper(),"numero":num,"ano":year,"itens":50})
        rows=[x for x in r.json().get("dados",[]) if x.get("siglaTipo")==kind.upper() and str(x.get("numero"))==num and str(x.get("ano"))==year]
        if len(rows)!=1:return None
        row=rows[0];pid=int(row["id"])
        detail=get("https://dadosabertos.camara.leg.br/api/v2/proposicoes/"+str(pid)).json().get("dados",{})
        url=detail.get("urlInteiroTeor","")
        if document(url):return pdf_or_page(url) or "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao="+str(pid)
        return "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao="+str(pid)
    except Exception as ex:logging.info("JURIDICO_PROPOSICAO | %s %s/%s | %s",kind,num,year,type(ex).__name__);return None
@lru_cache(maxsize=2048)
def senate_norm(kind,num,year):
    kinds={"lei":{"LEI-n","LEI"},"lc":{"LCP"},"decreto":{"DEC-n","DEC"},"decreto-lei":{"DEL"},"ec":{"EMC-n","EMC"},"decreto legislativo":{"DLG"}}
    if kind not in kinds or not year:return None
    try:
        r=get("https://legis.senado.leg.br/dadosabertos/legislacao/lista.json",params={"numero":num,"ano":year})
        rows=r.json().get("ListaDocumento",{}).get("documentos",{}).get("documento",[])
        if isinstance(rows,dict):rows=[rows]
        ids={str(x.get("id")) for x in rows if x.get("tipo") in kinds[kind] and digits(str(x.get("numero","")))==num and str(x.get("anoassinatura"))==year and str(x.get("id","")).isdigit()}
        if len(ids)!=1:return None
        page="https://legis.senado.leg.br/norma/"+next(iter(ids))
        return pdf_or_page(page) or page
    except Exception as e:logging.info("JURIDICO_SENADO | %s %s/%s | %s",kind,num,year,type(e).__name__);return None
@lru_cache(maxsize=2048)
def senate_bill(kind,num,year):
    if not year:return None
    try:
        r=get("https://legis.senado.leg.br/dadosabertos/materia/pesquisa/lista.json",params={"sigla":kind.upper(),"numero":num,"ano":year})
        rows=r.json().get("PesquisaBasicaMateria",{}).get("Materias",{}).get("Materia",[])
        if isinstance(rows,dict):rows=[rows]
        ids={str(x.get("Codigo")) for x in rows if x.get("Sigla")==kind.upper() and digits(str(x.get("Numero",""))).lstrip("0")==num.lstrip("0") and str(x.get("Ano"))==year and str(x.get("Codigo","")).isdigit()}
        if len(ids)!=1:return None
        page="https://www25.senado.leg.br/web/atividade/materias/-/materia/"+next(iter(ids))
        return pdf_or_page(page) or page
    except Exception:return None
@lru_cache(maxsize=2048)
def stf_case(kind,num):
    from urllib.parse import urlencode
    url="https://portal.stf.jus.br/processos/listarProcessos.asp?"+urlencode({"classe":kind.upper(),"numeroProcesso":num})
    try:
        r=get(url);doc=BeautifulSoup(r.content,"html.parser")
        found=[]
        for a in doc.select("a[href]"):
            label=norm(a.get_text(" ",strip=True))
            if re.fullmatch(re.escape(kind)+r"\s*"+re.escape(num),label.replace(".","")):
                dest=urljoin(r.url,a["href"])
                if official(dest) and "/processos/detalhe.asp" in dest:found.append(dest)
        if len(set(found))==1:return found[0]
        if re.search(r"\b"+re.escape(kind)+r"\s+"+re.escape(num)+r"\b",norm(doc.get_text(" ",strip=True)).replace(".","")):return url
    except Exception:return None
    return None
@lru_cache(maxsize=2048)
def norm_federal(kind,num,year):
    # Planalto paths are candidates only; validate the exact epigraph before use.
    official_page=senate_norm(kind,num,year)
    if official_page:return official_page
    if kind not in ("lei","lc","decreto","decreto-lei","ec") or not year:return None
    n=int(year);root="https://www.planalto.gov.br/ccivil_03/"
    if kind=="lc":paths=["leis/lcp/lcp"+num+".htm"]
    elif kind=="ec":paths=["constituicao/emendas/emc/emc"+num+".htm"]
    elif kind=="decreto-lei":paths=["decreto-lei/del"+num+".htm"]
    elif n>=2004:
        start=2004 if n<=2006 else 2007+4*((n-2007)//4)
        folder="_ato%d-%d/%d/"%(start,2006 if n<=2006 else start+3,n)
        paths=[folder+("lei/l" if kind=="lei" else "decreto/d")+num+".htm"]
    else:paths=[("leis/l" if kind=="lei" else "decreto/d")+num+".htm"]
    wanted={"lei":"lei","lc":"lei complementar","decreto":"decreto","decreto-lei":"decreto-lei","ec":"emenda constitucional"}[kind]
    for path in paths:
        try:
            r=get(root+path);doc=BeautifulSoup(r.content,"html.parser")
            prefix=norm(doc.get_text(" ",strip=True)[:2500])
            epigraph=re.search(r"\b"+re.escape(wanted)+r"\s+(?:n[o°.]?\s*)?"+re.escape(num)+r"\b",prefix.replace(".",""))
            if not epigraph:
                # Official text often prints numbers with thousand separators.
                epigraph=re.search(r"\b"+re.escape(wanted)+r"\s+(?:n[o°.]?\s*)?"+re.escape(num)+r"\b",re.sub(r"(?<=\d)\.(?=\d)","",prefix))
            if not epigraph or year not in prefix[epigraph.start():epigraph.start()+240]:continue
            return pdf_or_page(r.url) or r.url
        except Exception:continue
    return None
def legal_mentions(s):
    out=[]
    for m in ALIAS.finditer(s):
        name=m.group();key=aliasmap[norm(name)]
        if len(name)<=4 and name!=name.upper():continue
        if name=="ECA" and not re.search(r"crian[cç]a|adolescente|estatuto|inf[aâ]ncia|conselho tutelar|lei",s,re.I):continue
        out.append((m.start(),m.end(),key))
    for m in PAT.finditer(s):
        typ=norm(m.group("kind"));kind=KIND.get(typ)
        if not kind:continue
        if typ in ("pl","plp","pec","mp","mpv","ec","lc","adi","adpf","adc","ado","ap","re","hc","pdl","prs","plc","pls","plv") and m.group("kind")!=m.group("kind").upper():continue
        num=digits(m.group("num"));year=m.group("year") or ""
        if len(year)==2:
            known=[k.rsplit(":",1)[1] for k in SEEDS if k.startswith(kind+":"+num+":") and k.endswith(year)]
            if len(known)!=1:continue
            year=known[0]
        out.append((m.start(),m.end(),kind+":"+num+":"+year))
    for m in CASE.finditer(s):out.append((m.start(),m.end(),"processo:"+m.group()))
    for m in DESCRIPTIVE.finditer(s):out.append((m.start(),m.end(),"publico:"+norm(m.group())))
    return sorted(out,key=lambda v:(v[0],-(v[1]-v[0])))
@lru_cache(maxsize=1)
def alepe_catalog():
    import json
    from pathlib import Path
    try:return json.loads(Path(__file__).with_name("legislative-state.json").read_text(encoding="utf-8"))["datasets"]["projetos"]["rows"]
    except (OSError,ValueError,KeyError):return []

def alepe_document(key,context,slug):
    from gazette_links import verified_pdf
    from urllib.parse import urlencode
    match=re.match(r"^alepe-api-projetos-(20\\d{2})-(\\d+)-(\\d+)$",slug)
    parts=key.split(":")
    if len(parts)!=3:return None
    kind,num,year=parts
    if kind not in {"pl","plp","prs","pec","pdl"}:return None
    if match:
        sy,sn,docid=match.groups()
        if num!=sn or (year and year!=sy):return None
        rows=[r for r in alepe_catalog() if str(r.get("docid"))==docid and str(r.get("numero"))==num and str(r.get("ano"))==sy]
        year=sy
    elif re.search(r"\\b(?:Alepe|Assembleia Legislativa de Pernambuco)\\b",context,re.I) and year:
        rows=[r for r in alepe_catalog() if str(r.get("numero"))==num and str(r.get("ano"))==year]
    else:return None
    if len(rows)!=1:return None
    r=rows[0];typ=norm(str(r.get("tipo","")))
    if not ((kind in ("pl","plp") and typ.startswith("projeto de lei")) or (kind=="prs" and "resolucao" in typ) or (kind=="pec" and "emenda" in typ) or (kind=="pdl" and "decreto legislativo" in typ)):return None
    from datetime import datetime
    try:day=datetime.strptime(r["datapublicacao"],"%d/%m/%Y").date().isoformat()
    except (KeyError,ValueError,TypeError):day=""
    pdf=verified_pdf("alepe",day)
    # The catalog identifies the original publication date; the XML is the exact
    # official individual proposition when the edition PDF is unavailable.
    return pdf or "https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/projetos/?"+urlencode({"numero":num,"ano":year,"formato":"xml"})

def resolve(key,context,slug=""):
    local=alepe_document(key,context,slug)
    if local:return local
    if key in SEEDS:
        if ":" in key and re.search(r"\b(?:municipal|estadual|distrital)\b",context,re.I) and not re.search(r"\bfederal\b",context,re.I):return None
        return pdf_or_page(SEEDS[key]) or SEEDS[key]
    parts=key.split(":")
    if len(parts)!=3:return None
    kind,num,year=parts
    if kind in {"adi","adpf","adc","ado","ap","re","hc"} and re.search(r"\b(?:STF|Supremo Tribunal Federal|Supremo)\b",context,re.I):return stf_case(kind,num)
    if key in ALIASES.values() and year:return norm_federal(kind,num,year)
    # No number-only guessing; jurisdiction must be compatible with the citation.
    if not year:
        known=[k for k in SEEDS if k.startswith(kind+":"+num+":")]
        if len(known)==1 and not re.search(r"\b(?:municipal|estadual|distrital)\b",context,re.I):return pdf_or_page(SEEDS[known[0]]) or SEEDS[known[0]]
        return None
    if re.search(r"\b(?:municipal|estadual|distrital)\b",context,re.I):return None
    if kind in {"pl","plp","pec","pdl","prs","plc","pls","plv","mpv"}:
        if re.search(r"\b(?:Assembleia Legislativa|Câmara Municipal|Alepe)\b",context,re.I):return None
        # A Senate-only proposal must not be matched to a same-number Chamber proposal.
        if slug.startswith("agencia-senado-") or re.search(r"\bSenado Federal\b",context,re.I) and not re.search(r"\bCâmara dos Deputados\b",context,re.I):return senate_bill(kind,num,year)
        if not (re.search(r"\bCâmara dos Deputados\b",context,re.I) or slug.startswith("agencia-camara-")):return None
        return bill(kind,num,year)
    # Federal laws/decrees only when the source or citation establishes the sphere.
    if re.search(r"\b(?:federal|Congresso Nacional|Câmara dos Deputados|Senado Federal|Planalto)\b",context,re.I) or slug.startswith(("agencia-camara-","agencia-senado-","agencia-gov-","agencia-brasil-","agencia-stf-")):
        return norm_federal(kind,num,year)
    return None
def decorate(ds,url):
    out=[copy.deepcopy(d) for d in ds if d.get("type") not in ("LINK","COLOR")]
    types={d.get("type") for d in out}
    out.append({"type":"LINK","linkData":{"link":{"url":url,"target":"BLANK"}}})
    if "BOLD" not in types:out.append({"type":"BOLD","fontWeightValue":700})
    out.append({"type":"COLOR","colorData":{"foreground":RED}})
    if "UNDERLINE" not in types:out.append({"type":"UNDERLINE"})
    return out
CREDIT=re.compile(r"^(?:créditos e fontes(?: originais)?|autoria original:|agência de origem:|curadoria:|publicação original:|imagem de capa:|crédito da imagem:|imagem interna:|fonte e matéria original:|fonte complementar:|documento original:|licença de|observação editorial:|observação sobre a imagem:|áudio original|assistir ao vídeo original|foto da autoria:)",re.I)
def enrich_legal(nodes,title="",slug=""):
    """Match across contiguous TEXT leaves, including previously split editorial links."""
    changed=unresolved=0
    def transform(n):
        nonlocal changed,unresolved
        q=copy.deepcopy(n);children=n.get("nodes",[])
        if n.get("type") not in ("PARAGRAPH","HEADING","LIST_ITEM","BULLETED_LIST","ORDERED_LIST","BLOCKQUOTE"):return q
        if children and all(c.get("type")=="TEXT" for c in children):
            value="".join(text(c) for c in children);spans=[];pos=0
            for c in children:
                v=text(c);spans.append((pos,pos+len(v),c));pos+=len(v)
            ranges=[];end=-1
            for a,b,key in legal_mentions(value):
                if a<end:continue
                overlaps=[(x,y,c) for x,y,c in spans if x<b and y>a]
                # Original explicit official-document links have priority, but don't
                # override unrelated original hyperlinks or private case records.
                candidates=[link_of(c.get("textData",{}).get("decorations",[])) for x,y,c in overlaps]
                direct=[u for u in candidates if document(u)]
                local=alepe_document(key,title+" "+value,slug)
                if local and all(not u or document(u) or editorial(c.get("textData",{}).get("decorations",[])) for u,(_,__,c) in zip(candidates,overlaps)):
                    dest=local
                elif direct and len(set(direct))==1 and all(not u or u in direct or editorial(c.get("textData",{}).get("decorations",[])) for u,(_,__,c) in zip(candidates,overlaps)):
                    dest=pdf_or_page(direct[0]) or direct[0]
                elif any(u and not editorial(c.get("textData",{}).get("decorations",[])) for u,(_,__,c) in zip(candidates,overlaps)):continue
                else:dest=resolve(key,title+" "+value,slug)
                if not dest:
                    unresolved+=1;logging.info("JURIDICO_PENDENTE | %s | %s",slug,value[a:b]);continue
                ranges.append((a,b,dest));end=b
            # Public reports/notes linked explicitly by the original publisher.
            for x,y,c in spans:
                v=text(c);ds=c.get("textData",{}).get("decorations",[]);url=link_of(ds)
                if url and document(url) and DESCRIPTIVE.search(v) and not any(a<y and b>x for a,b,_ in ranges):
                    ranges.append((x,y,pdf_or_page(url) or url))
            if not ranges:return q
            ranges.sort();out=[]
            for x,y,c in spans:
                original=c.get("textData",{});ds=original.get("decorations",[])
                bounds=sorted({x,y,*[max(x,min(y,i)) for a,b,_ in ranges for i in (a,b) if a<y and b>x]})
                for a,b in zip(bounds,bounds[1:]):
                    if a==b:continue
                    dest=next((u for l,r,u in ranges if l<=a and b<=r),None)
                    newds=decorate(ds,dest) if dest else copy.deepcopy(ds)
                    if dest and (link_of(ds)!=dest or not editorial(ds) or not any(d.get("linkData",{}).get("link",{}).get("target")=="BLANK" for d in ds if d.get("type")=="LINK")):changed+=1
                    part=copy.deepcopy(c)
                    if a!=x or b!=y:part.pop("id",None)
                    part["textData"]={**original,"text":value[a:b],"decorations":newds if dest else ds}
                    # Preserve existing marked leaf exactly if no change needed.
                    if dest and link_of(ds)==dest and editorial(ds) and any(d.get("linkData",{}).get("link",{}).get("target")=="BLANK" for d in ds if d.get("type")=="LINK"):part["textData"]["decorations"]=ds
                    out.append(part)
            q["nodes"]=out;return q
        if children:q["nodes"]=[transform(c) for c in children]
        return q
    out=[];credits=False
    for n in nodes:
        v=text(n).strip()
        if re.fullmatch(r"créditos e fontes(?: originais)?",v,re.I):credits=True
        out.append(copy.deepcopy(n) if credits or CREDIT.match(v) else transform(n))
    if [text(n) for n in out]!=[text(n) for n in nodes]:raise ValueError("Texto jurídico alterado")
    return out,changed,unresolved
