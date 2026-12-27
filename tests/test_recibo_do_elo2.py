"""O elo 2 tem recibo de laboratorio e NAO foi promovido.

A R0I so confere recibo de evento IMPLEMENTED. Aqui a forma deste e conferida
do mesmo jeito, para que ele nao fique no registro sem ninguem olhar.
"""
import unittest

from liceu_protocol import liceu_registry_check as rc
from tests.test_verificador_da_cadeia import Base

ELO2 = "cefeida.evidence.published"


class ReciboDoElo2(Base):
    def setUp(self):
        super().setUp()
        self.evento = self.ev["events"][ELO2]
        (self.recibo,) = self.evento["conformance_tests"]

    def test_nao_promove(self):
        self.assertEqual(self.evento["implementation_status"], "DECLARED_BUT_NOT_IMPLEMENTED")
        self.assertTrue(self.evento["para_implemented"]["falta"])

    def test_a_forma_passaria_na_R0I(self):
        promovido = {**self.evento, "implementation_status": "IMPLEMENTED"}
        self.assertEqual(rc._rimpl_falhas(ELO2, promovido), [])
        sem_sha = {**promovido, "conformance_tests": [{**self.recibo, "recibo_sha256": ""}]}
        self.assertEqual(len(rc._rimpl_falhas(ELO2, sem_sha)), 1)

    def test_a_publicacao_e_de_laboratorio_e_o_run_so_reconfere(self):
        self.assertEqual(self.recibo["forma"], "LABORATORIO")
        self.assertNotIn("run_id", self.recibo)
        self.assertEqual(self.recibo["reconferido_em_ci"]["run_id"], "52153453209")
        self.assertIn(self.recibo["fato"]["event_id"], self.recibo["reconferido_em_ci"]["linha_literal"])

    def test_diz_que_e_sintetico(self):
        for texto in (self.recibo["limite"], self.recibo["reconferido_em_ci"]["linha_literal"]):
            self.assertIn("SINTETICO", texto)
        self.assertIn("nao conta como elo substantivo", self.recibo["limite"])


if __name__ == "__main__":
    unittest.main()
