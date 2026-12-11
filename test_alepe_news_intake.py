"""News identity/date regressions: never use the site's logo as an article title."""
import unittest
from datetime import datetime,timezone
from alepe_news_intake import article_metadata

URL="https://www.alepe.pe.gov.br/2026/12/10/debate-sobre-servicos-publicos/"
LEAD={"url":URL,"dataPublicacao":"2026-12-10"}
NOW=datetime(2026,12,11,10,tzinfo=timezone.utc)
HTML='''<h1 id="logo">Logotipo da Alepe</h1>
<meta property="og:url" content="'''+URL+'''">
<article class="article"><header><h1 class="news-title">Audiência debate prestação de serviços públicos</h1>
<small class="date">Em 10/12/2026 - 19:44</small></header>
<div class="news-content article-content"><p>'''+("Conteúdo institucional que deve ser verificado e atribuído à fonte. "*6)+'''</p></div></article>'''

class AlepeNewsTests(unittest.TestCase):
    def test_real_article_heading_and_recife_timestamp(self):
        r=article_metadata(LEAD,HTML,URL,NOW)
        self.assertEqual(r["title"],"Audiência debate prestação de serviços públicos")
        self.assertEqual(r["publishedAt"],"2026-12-10T22:44:00+00:00")
        self.assertTrue(r["bodyAvailable"])

    def test_url_date_cannot_substitute_missing_article_timestamp(self):
        with self.assertRaisesRegex(ValueError,"timestamp"):
            article_metadata(LEAD,HTML.replace('Em 10/12/2026 - 19:44',''),URL,NOW)

    def test_date_or_identity_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError,"dates disagree"):
            article_metadata(LEAD,HTML.replace('Em 10/12/2026','Em 09/12/2026'),URL,NOW)
        with self.assertRaisesRegex(ValueError,"identity"):
            article_metadata(LEAD,HTML,URL.replace('debate-sobre-servicos-publicos','outro-artigo'),NOW)

    def test_stale_article_is_not_an_eligible_current_lead(self):
        self.assertIsNone(article_metadata(LEAD,HTML,URL,datetime(2026,12,20,tzinfo=timezone.utc)))

if __name__=="__main__":unittest.main()
