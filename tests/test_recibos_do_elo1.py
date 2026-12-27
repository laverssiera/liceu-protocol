"""O elo 1 tem dois recibos: o de laboratorio, historico, e o de CI ao lado.

O recibo de 2026-11-29 nao se reescreve: o que o de CI acrescenta e run, job e
linha literal. Que o run exista se confere na API, fora daqui.
"""
import re
import unittest

from liceu_protocol import liceu_registry_check as rc
from tests.test_verificador_da_cadeia import Base

ELO1 = "archimedes.planning.state.authoritative"


class RecibosDoElo1(Base):
    def setUp(self):
        super().setUp()
        self.recibos = self.ev["events"][ELO1]["conformance_tests"]
        self.lab, self.ci = self.recibos

    def erros(self):
        return [m for m, _ in self.itens("R0I", rc.ERRO)]

    def test_o_de_laboratorio_fica_como_estava(self):
        self.assertEqual({k: self.lab[k] for k in ("forma", "passed_at", "producer_sha", "recibo_commit", "recibo_sha256")}, {
            "forma": "LABORATORIO", "passed_at": "2026-11-29",
            "producer_sha": "854e08271e69150bca4db7a818fffaf5170d2baf",
            "recibo_commit": "4eb07a711a8476bc434aac9b6394966bb07ab2fc",
            "recibo_sha256": "2f1c3dde213f243558ba9ca7b2ee257ee8d906e5070928138342bd8cce339526"})
        self.assertIn("nao a execucao verificavel por terceiro", self.lab["limite"])

    def test_o_de_ci_diz_o_run_a_linha_e_o_escopo(self):
        self.assertEqual((self.ci["forma"], self.ci["run_id"], self.ci["job_id"]), ("CI", "51983881548", "160726490944"))
        for trecho in ("conformance 6 de 6", "elos 3 de 4", "atributos lidos 4 de 4"):
            self.assertIn(trecho, self.ci["linha_literal"])
            self.assertIn(trecho, self.ci["escopo"])
        self.assertTrue(re.fullmatch(r"[0-9a-f]{40}", self.ci["run_head"]))

    def test_o_de_ci_nao_se_diz_substantivo(self):
        self.assertIn("nao conta como elo substantivo", self.ci["limite"])
        self.assertIn("INDETERMINADO", self.ci["limite"])

    def test_sonda_os_dois_passam_na_R0I_e_sem_o_job_o_de_ci_cai(self):
        self.assertEqual(self.erros(), [])
        del self.ci["job_id"]
        self.assertEqual(self.erros(), [f"{ELO1}: conformance_tests[1] (CI) sem ['job_id']"])


if __name__ == "__main__":
    unittest.main()
