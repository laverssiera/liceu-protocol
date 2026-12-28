"""A R0Q pelo verificar() de PRODUCAO: a lista que o boundary aplica tem forma.

Quem resolve a referencia e o CORE. Aqui se prova que o registro nao consegue
publicar uma lista que o CORE leria como "nada a resolver". Cada recusa tem a
sonda ao lado: os registries reais passam na mesma chamada.
"""
import unittest

from liceu_protocol import liceu_registry_check as rc
from tests.test_verificador_da_cadeia import Base

ELO1 = "archimedes.planning.state.authoritative"
ELO3 = "john.recommendation.generated"
ELO4 = "anchor.authorization.granted"
ELO5 = "opera.execution.created"


class FormaDeResolvableRefs(Base):
    def erros(self):
        return [m for m, _ in self.itens("R0Q", rc.ERRO)]

    def so_um(self, trecho):
        e = self.erros()
        self.assertEqual(len(e), 1, e)
        self.assertIn(trecho, e[0])

    def item(self, ev):
        return self.contrato(ev)["resolvable_refs"][0]

    def test_sonda_real_passa_e_diz_n_de_m(self):
        self.assertEqual(self.erros(), [])
        ok = [m for m, _ in self.itens("R0Q", "OK")]
        self.assertEqual(len(ok), 1)
        self.assertIn("4 de 5 elos", ok[0])
        self.assertIn("[1, 3, 4, 5]", ok[0])

    def test_o_sujeito_do_elo_5_e_o_que_o_elo_4_autoriza(self):
        # subject_ref do ANCHOR e a recomendacao, que e tambem a causa dele. O OPERA cita o mesmo.
        self.assertEqual(self.contrato(ELO5)["resolvable_refs"],
                         [{"path": "authorized_subject_ref",
                           "must_resolve_to": self.contrato(ELO4)["causation_must_resolve_to"]}])

    def test_vazio_nunca_e_tudo_permitido(self):
        for vazio in ([], None, {}, "", 0):
            with self.subTest(vazio=vazio):
                self.contrato(ELO1)["resolvable_refs"] = vazio
                self.so_um("vazio ou nao e lista")

    def test_dicionario_no_lugar_da_lista(self):
        self.contrato(ELO1)["resolvable_refs"] = {"path": "x"}
        self.so_um("vazio ou nao e lista")

    def test_caminho_que_nao_existe_no_payload(self):
        for path in ("candidatos[].evidence_refs", "candidates.evidence_refs", "candidates[].evidencias"):
            with self.subTest(path=path):
                self.item(ELO1)["path"] = path
                self.so_um("nao existe no payload_schema")

    def test_caminho_que_nao_e_identificador(self):
        self.item(ELO1)["path"] = "candidates"
        self.so_um("nao e string nem lista de strings")

    def test_sem_path(self):
        for path in (None, "", 3):
            with self.subTest(path=path):
                self.item(ELO1)["path"] = path
                self.so_um("sem path")

    def test_sem_alvo(self):
        for alvo in (None, [], "cefeida.evidence.published"):
            with self.subTest(alvo=alvo):
                self.item(ELO1)["must_resolve_to"] = alvo
                self.so_um("sem must_resolve_to")

    def test_alvo_que_o_registro_nao_conhece(self):
        self.item(ELO1)["must_resolve_to"][0]["event_type"] = "cefeida.evidence.publicada"
        self.so_um("nao esta no Event Registry")

    def test_alvo_malformado(self):
        self.item(ELO1)["must_resolve_to"] = ["cefeida.evidence.published"]
        self.so_um("nao esta no Event Registry")

    def test_produtor_que_nao_pode_produzir_o_alvo(self):
        for pr in ("liceu.opera", None):
            with self.subTest(pr=pr):
                self.item(ELO4)["must_resolve_to"][0]["producer"] = pr
                self.so_um("nao pode produzir legal.admissibility.assessed")

    def test_apagar_a_chave_de_campo_resolvido_em_outro_contrato(self):
        del self.contrato(ELO3)["resolvable_refs"]
        self.so_um("evidence_refs e referencia resolvida em outro contrato")


if __name__ == "__main__":
    unittest.main()
