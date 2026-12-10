import unittest
from unittest.mock import patch
import editorial_links as E
def para(s,decorations=None):
    return {"type":"PARAGRAPH","nodes":[{"type":"TEXT","textData":{"text":s,"decorations":decorations or []}}],"paragraphData":{}}
class EditorialLinksTest(unittest.TestCase):
    def test_unlimited_and_preservation(self):
        names=["Anvisa","Google","Petrobras","Universidade Federal de Pernambuco","Banco Central","Sistema Único de Saúde","Câmara dos Deputados","ONU","Microsoft","NASA","Anvisa"]
        p=para(" ".join(names))
        old=para("Agência Câmara",[{"type":"LINK","linkData":{"link":{"url":"https://www.camara.leg.br/noticias/1"}}}])
        media={"type":"IMAGE","nodes":[],"imageData":{"image":{"src":{"id":"fixture"}}}}
        credit=para("Imagem de capa: Agência Câmara, Google")
        nodes=[p,old,media,para("CRÉDITOS E FONTES ORIGINAIS"),credit]
        with patch.object(E,"parliament_profiles",return_value={}):
            result,n=E.enrich(nodes,"Notícia",{})
            self.assertEqual(n,len(names))
            self.assertEqual([E.text(x) for x in result],[E.text(x) for x in nodes])
            self.assertEqual(result[1:],nodes[1:])
            self.assertEqual(sum(E.editorial_links(result).values()),n)
            again,m=E.enrich(result,"Notícia",{})
            self.assertEqual(m,0);self.assertEqual(again,result)
    def test_search_destination_and_migration(self):
        old=para("Anvisa",[{"type":"LINK","linkData":{"link":{"url":"https://www.gov.br/anvisa/pt-br","target":"BLANK"}}},{"type":"BOLD","fontWeightValue":700},{"type":"COLOR","colorData":{"foreground":"#d20000"}},{"type":"UNDERLINE"}])
        nodes=[old,para("Petrobras e Google")]
        result,count=E.enrich(nodes,"Notícia",{})
        self.assertEqual(count,3)
        self.assertEqual(set(E.editorial_links(result)),{(x,E.search_url(x)) for x in ("Anvisa","Petrobras","Google")})
        self.assertEqual(E.enrich(result,"Notícia",{})[1],0)
    def test_context_and_no_self(self):
        idx=E.archive_index([{"title":"Marina Silva debate proteção ambiental da Amazônia","slug":"contexto-amazonia"}])
        result,n=E.enrich([para("Marina Silva debate a proteção ambiental da Amazônia.")],"Debate ambiental",idx)
        self.assertEqual(n,1)
        result,n=E.enrich([para("Marina Silva debate a proteção ambiental da Amazônia.")],"Debate ambiental",idx,"contexto-amazonia")
        self.assertEqual(n,1) # Search is valid even without a separate archive article.
if __name__=="__main__":unittest.main()
