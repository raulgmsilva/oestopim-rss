import unittest
from unittest.mock import patch
import legal_links as L
import editorial_links as E

def para(*parts):
    return {"type":"PARAGRAPH","nodes":[{"type":"TEXT","textData":{"text":s,"decorations":ds}} for s,ds in parts]}
class LegalLinksTest(unittest.TestCase):
    @patch.object(L,"pdf_or_page",side_effect=lambda u:u)
    def test_exact_document_across_fragments(self,_):
        p=para(("Segundo a ",[]),("Lei",E.style(E.search_url("Lei"),[])),(" nº 11.340/2006, a norma protege.",[]))
        out,n,pending=L.enrich_legal([p],"Lei federal")
        self.assertGreater(n,0);self.assertEqual(pending,0)
        self.assertEqual(L.text(out[0]),L.text(p))
        self.assertTrue(all(d["linkData"]["link"]["target"]=="BLANK" for c in out[0]["nodes"] for d in c["textData"]["decorations"] if d.get("type")=="LINK"))
        self.assertEqual(L.enrich_legal(out,"Lei federal")[1],0)
    @patch.object(L,"pdf_or_page",side_effect=lambda u:u)
    def test_legal_vs_ai(self,_):
        p=para(("Lei Maria da Penha e Google.",[]))
        out,n=E.enrich([p],"Notícia",{})
        links=E.editorial_links(out)
        self.assertIn(("Lei Maria da Penha",L.SEEDS["lei:11340:2006"]),links)
        self.assertIn(("Google",E.search_url("Google")),links)
    def test_ambiguous_no_wrong_link(self):
        p=para(("Lei municipal 11340/2006",[]))
        out,n,pending=L.enrich_legal([p],"Lei municipal")
        self.assertEqual(n,0)
        self.assertEqual(L.text(out[0]),L.text(p))
    @patch.object(L,"pdf_or_page",side_effect=lambda u:u)
    def test_original_public_report(self,_):
        url="https://www.gov.br/pf/pt-br/documentos/relatorio.pdf"
        p=para(("Relatório da Polícia Federal",[{"type":"LINK","linkData":{"link":{"url":url}}}]))
        out,n,pending=L.enrich_legal([p],"Relatório")
        self.assertGreater(n,0)
        self.assertEqual(L.link_of(out[0]["nodes"][0]["textData"]["decorations"]),url)
    @patch.object(L,"alepe_catalog",return_value=[{"docid":"17118","numero":"4396","ano":"2026","tipo":"PROJETO DE LEI ORDINÁRIA","datapublicacao":"02/12/2026"}])
    @patch("gazette_links.verified_pdf",return_value="https://www.alepe.pe.gov.br/Flip/pubs/diario-oficial-2026-12-02/Flip.pdf")
    def test_alepe_exact_identity(self,pdf,catalog):
        p=para(("Projeto de Lei Ordinária nº 4396/2026",[]))
        out,n,pending=L.enrich_legal([p],"Alepe","alepe-api-projetos-2026-4396-17118")
        self.assertGreater(n,0)
        self.assertEqual(L.link_of(out[0]["nodes"][0]["textData"]["decorations"]),pdf.return_value)
        self.assertEqual(pending,0)
    def test_credits(self):
        p=para(("Créditos e fontes originais",[]));q=para(("Lei Maria da Penha",[]))
        self.assertEqual(L.enrich_legal([p,q])[0],[p,q])
if __name__=="__main__":unittest.main()
