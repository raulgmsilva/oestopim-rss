"""Editorial hyperlinks for Wix Ricos: deterministic, no per-post link quota.

Match explicit institutions and companies, archive entities with contextual evidence,
and confirmed titles of works. Never rewrite prose, credits, existing links or media.
"""
import copy, re, unicodedata, logging
from collections import defaultdict, Counter
from urllib.parse import urlsplit, quote
from functools import lru_cache

SITE="https://www.oestopim.com.br"
RED="#d20000"
# Unambiguous names and official institutional destinations. Ambiguous acronyms
# are case-sensitive; link them only as complete words.
GROUPS=[
("https://www.camara.leg.br/",["Câmara dos Deputados","Agência Câmara"]),
("https://www12.senado.leg.br/",["Senado Federal","Agência Senado"]),
("https://www.congressonacional.leg.br/",["Congresso Nacional"]),
("https://portal.stf.jus.br/",["Supremo Tribunal Federal","STF"]),
("https://www.stj.jus.br/",["Superior Tribunal de Justiça","STJ"]),
("https://www.tse.jus.br/",["Tribunal Superior Eleitoral","TSE"]),
("https://www.cnj.jus.br/",["Conselho Nacional de Justiça","CNJ"]),
("https://portal.tcu.gov.br/",["Tribunal de Contas da União","TCU"]),
("https://www.gov.br/pf/pt-br",["Polícia Federal"]),
("https://www.gov.br/prf/pt-br",["Polícia Rodoviária Federal","PRF"]),
("https://www.mpf.mp.br/",["Ministério Público Federal","MPF"]),
("https://www.gov.br/planalto/pt-br",["Presidência da República","Palácio do Planalto"]),
("https://www.gov.br/fazenda/pt-br",["Ministério da Fazenda"]),
("https://www.gov.br/mec/pt-br",["Ministério da Educação","MEC"]),
("https://www.gov.br/saude/pt-br",["Ministério da Saúde"]),
("https://www.gov.br/mulheres/pt-br",["Ministério das Mulheres"]),
("https://www.gov.br/mj/pt-br",["Ministério da Justiça e Segurança Pública"]),
("https://www.gov.br/receitafederal/pt-br",["Receita Federal"]),
("https://www.gov.br/cgu/pt-br",["Controladoria-Geral da União","CGU"]),
("https://www.bcb.gov.br/",["Banco Central do Brasil","Banco Central"]),
("https://www.ibge.gov.br/",["Instituto Brasileiro de Geografia e Estatística","IBGE"]),
("https://www.inep.gov.br/",["Instituto Nacional de Estudos e Pesquisas Educacionais Anísio Teixeira","Inep","INEP"]),
("https://www.gov.br/anvisa/pt-br",["Agência Nacional de Vigilância Sanitária","Anvisa","ANVISA"]),
("https://www.inca.gov.br/",["Instituto Nacional de Câncer","INCA","Inca"]),
("https://www.gov.br/ans/pt-br",["Agência Nacional de Saúde Suplementar","ANS"]),
("https://www.gov.br/anatel/pt-br",["Agência Nacional de Telecomunicações","Anatel","ANATEL"]),
("https://www.gov.br/aneel/pt-br",["Agência Nacional de Energia Elétrica","Aneel","ANEEL"]),
("https://www.gov.br/trabalho-e-emprego/pt-br",["Ministério do Trabalho e Emprego","MTE"]),
("https://www.gov.br/mdic/pt-br",["Ministério do Desenvolvimento, Indústria, Comércio e Serviços","MDIC"]),
("https://www.gov.br/mcti/pt-br",["Ministério da Ciência, Tecnologia e Inovação","MCTI"]),
("https://www.gov.br/capes/pt-br",["Coordenação de Aperfeiçoamento de Pessoal de Nível Superior","Capes","CAPES"]),
("https://www.gov.br/cnpq/pt-br",["Conselho Nacional de Desenvolvimento Científico e Tecnológico","CNPq"]),
("https://www.inmet.gov.br/",["Instituto Nacional de Meteorologia","Inmet","INMET"]),
("https://www.senai.br/",["Serviço Nacional de Aprendizagem Industrial","SENAI","Senai"]),
("https://www.sesc.com.br/",["Serviço Social do Comércio","SESC","Sesc"]),
("https://www.senac.br/",["Serviço Nacional de Aprendizagem Comercial","Senac","SENAC"]),
("https://www.fundaj.gov.br/",["Fundação Joaquim Nabuco","Fundaj"]),
("https://www.gov.br/sudene/pt-br",["Superintendência do Desenvolvimento do Nordeste","Sudene","SUDENE"]),
("https://www.ifpe.edu.br/",["Instituto Federal de Pernambuco","IFPE"]),
("https://www.ufrpe.br/",["Universidade Federal Rural de Pernambuco","UFRPE"]),
("https://www.univasf.edu.br/",["Universidade Federal do Vale do São Francisco","Univasf","UNIVASF"]),
("https://www.fapesp.br/",["Fundação de Amparo à Pesquisa do Estado de São Paulo","FAPESP","Fapesp"]),
("https://www.arcoverde.pe.gov.br/",["Prefeitura de Arcoverde"]),
("https://www.nato.int/",["Organização do Tratado do Atlântico Norte","OTAN"]),
("https://www.mercosur.int/pt-br/",["Mercosul","MERCOSUL"]),
("https://www.oas.org/pt/",["Organização dos Estados Americanos","OEA"]),
("https://www.gov.br/inss/pt-br",["Instituto Nacional do Seguro Social","INSS"]),
("https://www.gov.br/ibama/pt-br",["Instituto Brasileiro do Meio Ambiente e dos Recursos Naturais Renováveis","Ibama","IBAMA"]),
("https://www.gov.br/icmbio/pt-br",["Instituto Chico Mendes de Conservação da Biodiversidade","ICMBio"]),
("https://www.pe.gov.br/",["Governo de Pernambuco","Governo do Estado de Pernambuco"]),
("https://www.alepe.pe.gov.br/",["Assembleia Legislativa de Pernambuco","Alepe","ALEPE"]),
("https://www.tcepe.tc.br/",["Tribunal de Contas de Pernambuco","TCE-PE"]),
("https://www.mppe.mp.br/",["Ministério Público de Pernambuco","MPPE"]),
("https://www.tjpe.jus.br/",["Tribunal de Justiça de Pernambuco","TJPE"]),
("https://www.apac.pe.gov.br/",["Agência Pernambucana de Águas e Clima","Apac","APAC"]),
("https://www.ufpe.br/",["Universidade Federal de Pernambuco","UFPE"]),
("https://www.upe.br/",["Universidade de Pernambuco","UPE"]),
("https://www.usp.br/",["Universidade de São Paulo","USP"]),
("https://www.un.org/pt/",["Organização das Nações Unidas","Nações Unidas","ONU"]),
("https://www.who.int/",["Organização Mundial da Saúde","OMS"]),
("https://www.paho.org/pt",["Organização Pan-Americana da Saúde","OPAS"]),
("https://www.unicef.org/brazil/",["Fundo das Nações Unidas para a Infância","Unicef","UNICEF"]),
("https://www.unesco.org/",["Organização das Nações Unidas para a Educação, a Ciência e a Cultura","Unesco","UNESCO"]),
("https://www.nasa.gov/",["NASA"]),
("https://www.europarl.europa.eu/",["Parlamento Europeu"]),
("https://european-union.europa.eu/",["União Europeia"]),
("https://www.imf.org/",["Fundo Monetário Internacional","FMI"]),
("https://www.worldbank.org/",["Banco Mundial"]),
("https://www.petrobras.com.br/",["Petrobras"]),
("https://www.bb.com.br/",["Banco do Brasil"]),
("https://www.caixa.gov.br/",["Caixa Econômica Federal"]),
("https://www.bndes.gov.br/",["Banco Nacional de Desenvolvimento Econômico e Social","BNDES"]),
("https://www.santander.com.br/",["Santander","Banco Santander"]),
("https://www.google.com/",["Google"]),
("https://www.microsoft.com/",["Microsoft"]),
("https://www.apple.com/",["Apple"]),
("https://www.amazon.com.br/",["Amazon"]),
("https://www.netflix.com/",["Netflix"]),
("https://www.meta.com/",["Meta Platforms"]),
("https://www.whatsapp.com/",["WhatsApp"]),
("https://www.instagram.com/",["Instagram"]),
("https://www.youtube.com/",["YouTube"]),
("https://www.tiktok.com/",["TikTok"]),
("https://openai.com/",["OpenAI","ChatGPT"]),
("https://www.nvidia.com/",["NVIDIA","Nvidia"]),
("https://www.cbf.com.br/",["Confederação Brasileira de Futebol","CBF"]),
("https://www.fifa.com/",["FIFA"]),
("https://www.sebrae.com.br/",["Sebrae","SEBRAE"]),
("https://www.fiocruz.br/",["Fundação Oswaldo Cruz","Fiocruz"]),
("https://www.ebc.com.br/",["Empresa Brasil de Comunicação","EBC"]),
("https://agenciabrasil.ebc.com.br/",["Agência Brasil"]),
("https://agenciagov.ebc.com.br/",["Agência Gov"]),
("https://www.pressenza.com/pt-pt/",["Pressenza"]),
("https://brasil.mongabay.com/",["Mongabay"]),
("https://pt.globalvoices.org/",["Global Voices"]),
("https://news.un.org/pt/",["ONU News"]),
("https://jornal.usp.br/",["Jornal da USP"]),
]
OFFICIAL={name:url for url,names in GROUPS for name in names}
OFFICIAL.update({
 "Sistema Único de Saúde":"https://www.gov.br/saude/pt-br/composicao/sus","SUS":"https://www.gov.br/saude/pt-br/composicao/sus",
 "Claudio Cajado":"https://www.camara.leg.br/deputados/74537","Cláudio Cajado":"https://www.camara.leg.br/deputados/74537",
 "Rodrigo Rollemberg":"https://www.camara.leg.br/deputados/141533",
 "Beto Preto":"https://www.camara.leg.br/deputados/220698",
 "Jandira Feghali":"https://www2.camara.leg.br/a-camara/estruturaadm/secretarias/secretaria-da-mulher/bancada-feminina/jandira-feghali",
 "Laura Carneiro":"https://www2.camara.leg.br/a-camara/estruturaadm/secretarias/secretaria-da-mulher/bancada-feminina/laura-carneiro",
 "Otoni de Paula":"https://www.camara.leg.br/deputados/204441",
 "Hildo Rocha":"https://www.camara.leg.br/deputados/178884/biografia"
})
@lru_cache(maxsize=1)
def parliament_profiles():
    # The official open-data directory supplies public parliamentary names and IDs.
    # No guessed IDs and no arbitrary private-person lookup.
    from public_transport import public_get
    result={}
    try:
        page=1
        while True:
            r=public_get("https://dadosabertos.camara.leg.br/api/v2/deputados",params={"itens":100,"pagina":page,"ordem":"ASC","ordenarPor":"nome"},headers={"Accept":"application/json","User-Agent":"O Estopim editorial reader/1.0"},timeout=(5,10))
            r.raise_for_status();payload=r.json()
            rows=payload.get("dados",[])
            for row in rows:
                name=row.get("nome","");pid=row.get("id")
                if isinstance(pid,int) and len(name.split())>=2:
                    result[name]="https://www.camara.leg.br/deputados/"+str(pid)
            if not rows or not any(x.get("rel")=="next" for x in payload.get("links",[])):break
            page+=1
    except Exception as ex:logging.warning("Diretório parlamentar indisponível: %s",type(ex).__name__)
    return result

# Case-sensitive proper-name phrases, plus specific subject phrases from titles.
# Do not link isolated common words, generic institutions or private individuals.
PARTICLE=r"(?:de|da|do|das|dos|e|del|d[’'])"
CAP=r"[A-ZÁÀÂÃÉÊÍÓÔÕÚÜÇ][a-záàâãéêíóôõúüç]+(?:[-’'][A-Za-zÀ-ÿ]+)?"
NAME_RE=re.compile(r"(?<![\w-])"+CAP+r"(?:\s+(?:"+PARTICLE+r"\s+)?"+CAP+r"){1,7}(?![\w-])")
ACRONYM=re.compile(r"(?<![\w-])[A-Z][A-Z0-9]{2,9}(?:-[A-Z]{2,3})?(?![\w-])")
STOP=set("para com sem por que uma um dos das pelo pela pelos pelas sobre entre contra apos depois durante antes novo nova hoje ontem brasil governo projeto proposta aprova aprovado avanca lei noticia noticias ministro presidente deputada deputado senador senadora comissão comissao plenário plenario".split())
BAD_START=set("veja saiba conheca entenda confira acompanhe audio video analise opiniao entrevista leia assista segundo nesta neste nesta nesta governo presidente ministro ministra deputado deputada senador senadora".split())
CREDIT=re.compile(r"^(?:créditos e fontes originais|créditos e fontes|autoria original:|agência de origem:|curadoria:|publicação original:|imagem de capa:|crédito da imagem:|imagem interna:|fonte e matéria original:|fonte complementar:|licença de|observação editorial:|observação sobre a imagem:|áudio original|foto da autoria:|documento original:|revisão editorial)",re.I)
def norm(s):
    return " ".join(re.findall(r"[a-z0-9]+",unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().lower()))
def words(s):return set(norm(s).split())-STOP
def text(n):return n.get("textData",{}).get("text") or "".join(text(x) for x in n.get("nodes",[]))
def body_nodes(nodes):
    for n in nodes:
        v=text(n).strip()
        if re.match(r"^créditos e fontes(?: originais)?\s*$",v,re.I):break
        if not CREDIT.match(v):yield n
def public_url(p):
    u=p.get("url") or {};url=(u.get("base","")+u.get("path","")) if isinstance(u,dict) else str(u)
    if not url and p.get("slug"):url=SITE+"/blog-1/post/"+quote(p["slug"],safe="-")
    v=urlsplit(url)
    return url if v.scheme=="https" and v.hostname in ("www.oestopim.com.br","oestopim.com.br") and "/post/" in v.path else ""
def proper_names(s):
    for m in NAME_RE.finditer(s):
        name=m.group();parts=name.split()
        while len(parts)>2 and norm(parts[0]) in BAD_START:parts.pop(0)
        name=" ".join(parts)
        if norm(parts[0]) not in BAD_START and len(words(name))>=2:yield name
def archive_index(posts):
    idx=defaultdict(list)
    for p in posts:
        title=p.get("title","");url=public_url(p)
        if not title or not url:continue
        for name in set(proper_names(title)):
            idx[norm(name)].append((name,url,words(title)-words(name)))
        # Exact title of a work or named concept in quotation marks.
        for name in re.findall(r'[“"]([^”"\n]{4,150})[”"]',title):
            if len(words(name))>=2:idx[norm(name)].append((name,url,words(title)-words(name)))
    return idx
def archive_target(rows,context,self_slug):
    candidates=[]
    for name,url,topic in rows:
        if self_slug and urlsplit(url).path.rsplit("/",1)[-1]==self_slug:continue
        score=len(topic & context)
        if score>=2:candidates.append((score,url))
    if not candidates:return None
    candidates.sort(reverse=True)
    # No link solely because a person's or company's name occurs in an unrelated story.
    return candidates[0][1]
@lru_cache(maxsize=1)
def video_aliases():
    import json
    from pathlib import Path
    try:
        data=json.loads(Path(__file__).with_name("video_catalog.json").read_text(encoding="utf-8"))
        if data.get("channelId")!="UCNd8D7uhLcr9nKzujZHg8Ow":return ()
        return tuple(sorted({name for row in data.get("videos",[]) if re.fullmatch(r"[A-Za-z0-9_-]{11}",row.get("id","")) for name in row.get("aliases",[]) if isinstance(name,str) and 3<=len(name)<=120}))
    except (OSError,ValueError,TypeError):return ()
def terms_for(nodes,title,index,slug):
    prose=" ".join(text(n) for n in body_nodes(nodes));context=words(title+" "+prose)
    terms=dict(OFFICIAL)
    # Exact literary work titles and author aliases from the verified channel.
    for name in video_aliases():
        if name=="1984" and not re.search(r"Orwell|distopia|romance|literatura|livro",prose,re.I):continue
        terms.setdefault(name,search_url(name))
    if re.search(r"\b(deputad[oa]s?|Câmara dos Deputados)\b",prose,re.I):
        terms.update(parliament_profiles())
    for key,rows in index.items():
        name=rows[0][0]
        if len(key)<5 or not re.search(r"(?<!\w)"+re.escape(name)+r"(?!\w)",prose,re.I):continue
        url=archive_target(rows,context,slug)
        if url:terms[name]=url
    # Search links do not assert identity or point to another publisher; named entities
    # can be searched directly even if no archive article is indexed yet.
    known={name.casefold() for name in terms}
    for block in body_nodes(nodes):
        value=text(block)
        for name in proper_names(value):
            # Don't swallow consecutive recognized entities into one search phrase.
            if name.casefold() in known:continue
            if any(re.search(r"(?<!\w)"+re.escape(k)+r"(?!\w)",name.casefold()) for k in known if k in name.casefold()):continue
            terms.setdefault(name,search_url(name))
        for m in ACRONYM.finditer(value):
            name=m.group()
            if name not in ("HTTP","HTTPS","URL","PDF","HTML","RSS","PIX"):terms.setdefault(name,search_url(name))
    # Institution or company exact alias discovered in original source hyperlinks.
    def walk(n):
        if n.get("type")=="TEXT":
            name=text(n).strip()
            if 2<len(name)<130 and (name in OFFICIAL or list(proper_names(name))==[name] or ACRONYM.fullmatch(name)):
                for d in n.get("textData",{}).get("decorations",[]):
                    if d.get("type")=="LINK":
                        url=d.get("linkData",{}).get("link",{}).get("url","")
                        p=urlsplit(url)
                        if p.scheme=="https" and p.hostname and not p.username and name not in terms:
                            terms[name]=url
        for x in n.get("nodes",[]):walk(x)
    for n in body_nodes(nodes):walk(n)
    return terms
def search_url(term):
    return SITE+"/search?ai=1&q="+quote(term.strip(),safe="")
def style(url,decorations):
    types={x.get("type") for x in decorations}
    out=[copy.deepcopy(d) for d in decorations if d.get("type") not in ("COLOR",)]
    out.append({"type":"LINK","linkData":{"link":{"url":url,"target":"SELF" if urlsplit(url).hostname in ("oestopim.com.br","www.oestopim.com.br") else "BLANK"}}})
    if "BOLD" not in types:out.append({"type":"BOLD","fontWeightValue":700})
    out.append({"type":"COLOR","colorData":{"foreground":RED}})
    if "UNDERLINE" not in types:out.append({"type":"UNDERLINE"})
    return out
def enrich(nodes,title,index,slug="",reference=""):
    from gazette_links import enrich as enrich_gazette
    from legal_links import enrich_legal, document, legal_mentions
    from gazette_links import mentions as gazette_mentions
    nodes,gazette_count=enrich_gazette(nodes,title,slug,reference)
    nodes,legal_count,unresolved=enrich_legal(nodes,title,slug)
    legal_count+=gazette_count
    terms=terms_for(nodes,title,index,slug)
    # Longest exact phrase wins; no number of links imposed. Existing links remain intact.
    pats=[]
    prose=" ".join(text(n) for n in body_nodes(nodes))
    terms={name:url for name,url in terms.items() if name.casefold() in prose.casefold()}
    for name in sorted(terms,key=len,reverse=True):
        expr=re.escape(name)
        pats.append(expr if name.isupper() else "(?i:"+expr+")")
    rx=re.compile(r"(?<![\w-])(?:"+"|".join(pats)+r")(?![\w-])") if pats else re.compile(r"(?!)")
    lookup={name.casefold():url for name,url in terms.items()}
    added=legal_count
    def split(n):
        nonlocal added
        if n.get("type")=="TEXT":
            td=n.get("textData",{});s=td.get("text","");dec=td.get("decorations",[])
            if any(d.get("type")=="LINK" for d in dec):
                # Rewrite our prior editorial marks only. Keep original citations intact.
                types={d.get("type") for d in dec}
                editorial={"LINK","BOLD","COLOR","UNDERLINE"}.issubset(types) and any(d.get("type")=="COLOR" and d.get("colorData",{}).get("foreground","").lower()==RED for d in dec)
                if editorial and s.strip():
                    if any(d.get("type")=="LINK" and d.get("linkData",{}).get("link",{}).get("target")=="BLANK" and document(d.get("linkData",{}).get("link",{}).get("url","")) for d in dec):return [copy.deepcopy(n)]
                    if legal_mentions(s) or gazette_mentions(s,s):
                        # Unresolved legal references must never be replaced with AI links.
                        q=copy.deepcopy(n)
                        q["textData"]["decorations"]=[d for d in dec if d.get("type")!="LINK"]
                        added+=1
                        return [q]
                    q=copy.deepcopy(n)
                    for d in q["textData"]["decorations"]:
                        if d.get("type")=="LINK":
                            link=d.setdefault("linkData",{}).setdefault("link",{})
                            target=search_url(s)
                            if link.get("url")!=target or link.get("target")!="SELF":
                                link.update(url=target,target="SELF");added+=1
                    return [q]
                return [copy.deepcopy(n)]
            protected=[(a,b) for a,b,*_ in legal_mentions(s)+gazette_mentions(s,s)]
            hits=[m for m in rx.finditer(s) if not any(a<m.end() and b>m.start() for a,b in protected)]
            if not hits:return [copy.deepcopy(n)]
            result=[];pos=0
            def chunk(value,decor):
                obj=copy.deepcopy(n);obj.pop("id",None);obj["textData"]={**td,"text":value,"decorations":decor};return obj
            for m in hits:
                url=lookup.get(m.group().casefold())
                if not url:continue
                if m.start()>pos:result.append(chunk(s[pos:m.start()],copy.deepcopy(dec)))
                result.append(chunk(m.group(),style(search_url(m.group()),dec)));added+=1;pos=m.end()
            if not result:return [copy.deepcopy(n)]
            if pos<len(s):result.append(chunk(s[pos:],copy.deepcopy(dec)))
            return result
        q=copy.deepcopy(n)
        if q.get("type") in ("PARAGRAPH","HEADING","BULLETED_LIST","ORDERED_LIST","LIST_ITEM","BLOCKQUOTE"):
            q["nodes"]=[part for child in n.get("nodes",[]) for part in split(child)]
        return [q]
    out=[];credits=False
    for n in nodes:
        value=text(n).strip()
        if re.match(r"^créditos e fontes(?: originais)?\s*$",value,re.I):credits=True
        out.extend([copy.deepcopy(n)] if credits or CREDIT.match(value) else split(n))
    if [text(n) for n in out]!=[text(n) for n in nodes]:raise ValueError("Texto editorial alterado pela hiperlinkagem")
    return out,added
def editorial_links(nodes):
    out=[]
    def visit(n):
        if n.get("type")=="TEXT":
            ds=n.get("textData",{}).get("decorations",[])
            if any(d.get("type")=="COLOR" and d.get("colorData",{}).get("foreground","").lower()==RED for d in ds):
                for d in ds:
                    if d.get("type")=="LINK":out.append((text(n),d.get("linkData",{}).get("link",{}).get("url","")))
        for c in n.get("nodes",[]):visit(c)
    for n in body_nodes(nodes):visit(n)
    return Counter(out)
def load_archive(api):
    rows={};offset=0
    while True:
        r=api("GET","blog/v3/posts?paging.limit=100&paging.offset="+str(offset)+"&fieldsets=URL")
        ps=r.get("posts",[])
        fresh=[p for p in ps if p.get("id") not in rows]
        for p in fresh:rows[p["id"]]=p
        if len(ps)<100 or not fresh:break
        offset+=len(ps)
    logging.info("HIPERLINKS: índice de %d matérias publicadas",len(rows))
    return archive_index(rows.values())
