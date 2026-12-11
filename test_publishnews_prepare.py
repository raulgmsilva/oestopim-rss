import unittest
import publishnews_prepare as P
class PreparationTests(unittest.TestCase):
    def test_skip_published_packaged_and_sensitive(self):
        leads=[{"title":"Uma pauta editorial inédita","url":"https://example.com/a"},{"title":"Morre escritor","url":"https://example.com/b"},{"title":"Outra pauta editorial","url":"https://example.com/c"},{"title":"Já agendado","url":"https://example.com/d"}]
        self.assertEqual(P.pending(leads,[{"url":leads[3]["url"],"state":"scheduled"}],[{"source":leads[2]["url"]}],[]),leads[:1])
    def test_bad_evidence_never_approved(self):
        self.assertFalse(P.candidate_valid({"status":"insufficient_evidence"},1))
        self.assertFalse(P.candidate_valid({"status":"candidate","title":"x","excerpt":"y","paragraphs":[]},1))
    def test_claim_indexes_checked(self):
        c={"status":"candidate","title":"Uma reportagem editorial original de exemplo","excerpt":"Subtítulo para um teste de validação de estrutura.","paragraphs":[str(i)+" Um texto de teste para estruturar os dados de uma reportagem editorial. "*4 for i in range(5)],"claims":[{"claim":"Fato","sourceIndexes":[0]}]}
        self.assertTrue(P.candidate_valid(c,1))
        c["claims"][0]["sourceIndexes"]=[4]
        self.assertFalse(P.candidate_valid(c,1))
if __name__=="__main__":unittest.main()
