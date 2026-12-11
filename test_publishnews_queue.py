import os,unittest
os.environ.setdefault("WIX_API_KEY","offline-test")
import publishnews_queue as Q
URL="https://www.publishnews.com.br/materias/2026/12/07/cepe"
class QueueTests(unittest.TestCase):
    def package(self):
        return {"source":URL,"reviewed":True,"title":"Editora abre cinco categorias de prêmios literários","excerpt":"Inscrições para os prêmios literários continuam abertas no próximo mês.","paragraphs":[str(i)+" Texto original de exemplo para validação estrutural. "*5 for i in range(5)],"sources":[{"kind":"primary","label":"Editora","url":"https://cepe.com.br/premio-cepe"}],"cover":{"url":"https://upload.wikimedia.org/example.jpg","credit":"Fotógrafo — arquivo","creditUrl":"https://commons.wikimedia.org/wiki/File:Example.jpg","license":"CC BY 4.0","licenseUrl":"https://creativecommons.org/licenses/by/4.0/"},"categories":["Literatura"]}
    def test_valid(self):
        self.assertEqual(Q.validate(self.package(),{"url":URL})["source"],URL)
    def test_unreviewed(self):
        p=self.package();p["reviewed"]=False
        with self.assertRaises(ValueError):Q.validate(p,{"url":URL})
    def test_incomplete(self):
        p=self.package();p["paragraphs"]=p["paragraphs"][:2]
        with self.assertRaises(ValueError):Q.validate(p,{"url":URL})
    def test_source_and_license_required(self):
        p=self.package();p["sources"]=[]
        with self.assertRaises(ValueError):Q.validate(p,{"url":URL})
        p=self.package();p["cover"]["license"]="unknown"
        with self.assertRaises(ValueError):Q.validate(p,{"url":URL})
    def test_stable_slug(self):
        self.assertEqual(Q.slug_for(URL),Q.slug_for(URL+"/"))
    def test_scheduled_and_published_reconciliation(self):
        p={"id":"abc","title":"Test","status":"SCHEDULED","scheduledPublishDate":"2026-12-11T21:00:00Z","richContent":{"nodes":[Q.C.para("Fonte e matéria original: PublishNews",URL)]}}
        self.assertEqual(Q.post_index([], [p])[0][URL]["state"],"scheduled")
        self.assertEqual(Q.post_index([p], [p])[0][URL]["state"],"published")
if __name__=="__main__":unittest.main()
