import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from bs4 import BeautifulSoup
os.environ.setdefault("WIX_API_KEY","test-only")
import sync

class RSSRecoveryTests(unittest.TestCase):
    def test_inline_infomateria_requires_credits_and_preserves_body(self):
        title="O Brasil está pronto para o Super El Niño?"
        paragraphs="".join("<p>"+("Texto original extenso sobre o clima e as medidas preventivas. "*3)+"</p>" for _ in range(3))
        html="<main><article><h2>"+title+"</h2>"+paragraphs+"<p>Reportagem: Autora Teste</p><p>Foto de capa: Crédito original</p></article><nav>menu</nav></main>"
        body,author=sync.infomateria_inline_body(BeautifulSoup(html,"html.parser"),title)
        self.assertEqual(author,"Autora Teste")
        self.assertEqual(len(body.find_all("p")),5)
        self.assertIsNone(sync.infomateria_inline_body(BeautifulSoup(html.replace("Reportagem:","Menu:"),"html.parser"),title)[0])
    def test_related_cover_source_and_subject(self):
        e=SimpleNamespace(title="Projeto libera crédito rural para usinas solares de cooperativas",link="https://www12.senado.leg.br/noticias/audios/test")
        with patch.object(sync,"related_cover_candidates",return_value=(("https://example.test/solar.jpg","Crédito original"),)) as candidate:
            self.assertEqual(list(sync.reviewed_cover_candidates(e,"Agência Senado")),[("https://example.test/solar.jpg","Crédito original")])
            self.assertIn("energia-solar",candidate.call_args.args[1])
            self.assertEqual(list(sync.reviewed_cover_candidates(e,"Agência Gov")),[])
    def test_cover_rejection_falls_through(self):
        e=SimpleNamespace(title="Senado aprova regras para serviços de streaming",link="https://www12.senado.leg.br/noticias/videos/test")
        with patch.object(sync,"media",side_effect=[{"id":"duplicate"},{"id":"unique"}]), patch.object(sync,"require_unique_cover",side_effect=[ValueError("repetida"),None]) as guard, patch.object(sync,"download",side_effect=ValueError("sem outra foto")), patch.object(sync,"reviewed_cover_candidates",return_value=iter([("https://example.test/other.jpg","Autor")])):
            self.assertEqual(sync.resolve_new_cover(e,"Agência Senado","https://example.test/first.jpg","Autor",set()),({"id":"unique"},"Autor"))
            self.assertEqual(guard.call_count,2)
            self.assertFalse(guard.call_args.kwargs["reserve"])

if __name__=="__main__":
    unittest.main()
