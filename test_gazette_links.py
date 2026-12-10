import unittest
from unittest.mock import patch
import gazette_links as G
import editorial_links as E
from legal_links import document
def para(s):return {"type":"PARAGRAPH","nodes":[{"type":"TEXT","textData":{"text":s,"decorations":[]}}]}
class GazetteTests(unittest.TestCase):
    def test_false_positive(self):
        self.assertEqual(G.enrich([para("Doe o valor do seu prato. Dou o que precisam.")])[1],0)
    @patch.object(G,"verified_pdf",return_value="https://www.alepe.pe.gov.br/Flip/pubs/diario-oficial-2026-12-10/Flip.pdf")
    def test_alepe(self,_):
        p=para("Publicado no Diário Oficial da Alepe em 10 de dezembro de 2026.")
        out,n=E.enrich([p],"Notícia",{})
        self.assertEqual(G.text(out[0]),G.text(p))
        self.assertIn(("Diário Oficial da Alepe",_.return_value),E.editorial_links(out))
        self.assertTrue(document(_.return_value))
        self.assertEqual(E.enrich(out,"Notícia",{})[1],0)
    def test_dou(self):
        out,n=E.enrich([para("Lei publicada no Diário Oficial da União (DOU) nesta quinta-feira (10).")],"Notícia",{},"agencia-camara-x","2026-12-10")
        self.assertIn(("Diário Oficial da União",G.DOU+"?data=10-12-2026&secao=dou1"),E.editorial_links(out))
    @patch.object(G,"verified_pdf",return_value="")
    def test_pe_portal(self,_):
        out,n=E.enrich([para("A publicação será feita no Diário Oficial de Pernambuco.")],"Notícia",{})
        self.assertIn(("Diário Oficial de Pernambuco",G.PE),E.editorial_links(out))
        self.assertTrue(document(G.PE))
    def test_uncertain(self):
        out,n=G.enrich([para("Não consta em nenhum diário oficial.")],"Notícia")
        self.assertEqual(G.link(out[0]["nodes"][1]["textData"]["decorations"]),G.DIRECTORY)
if __name__=="__main__":unittest.main()
