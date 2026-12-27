"""A R0R pelo verificar() de PRODUCAO: o tipo da causa tem forma e diz quem falta.

Quem recusa a causa errada e o CORE. Aqui se prova que o registro nao consegue
publicar uma declaracao que o CORE leria como "qualquer causa serve", e que os
pares declarados sao os que a ADR-004 decide.
"""
import unittest

from liceu_protocol import liceu_registry_check as rc
from tests.test_verificador_da_cadeia import Base

PROPOSTA = "archimedes.planning.proposal.published"
ESTADO = "archimedes.planning.state.authoritative"
EVIDENCIA = "cefeida.evidence.published"
RECOMENDACAO = "john.recommendation.generated"
CHAVE = "causation_must_resolve_to"


class TipoDaCausa(Base):
    def erros(self):
        return [m for m, _ in self.itens("R0R", rc.ERRO)]

    def so_um(self, trecho):
        e = self.erros()
        self.assertEqual(len(e), 1, e)
        self.assertIn(trecho, e[0])

    def pares(self, ev):
        return [(p["event_type"], p["producer"]) for p in self.contrato(ev).get(CHAVE) or []]

    def test_sonda_real_passa_e_nomeia_quem_nao_diz_o_tipo(self):
        self.assertEqual(self.erros(), [])
        ok = [m for m, _ in self.itens("R0R", "OK")]
        self.assertEqual(len(ok), 1)
        self.assertIn("bem formado em 7 versoes", ok[0])
        self.assertIn("liceu.legal.admissibility@1.0.0", ok[0])
        self.assertNotIn("liceu.anchor.authorization@", ok[0])
        self.assertNotIn("liceu.opera.execution@", ok[0])
        self.assertNotIn("liceu.john.recommendation@2.1.0", ok[0])
        self.assertNotIn("liceu.cefeida.evidence@", ok[0])
        self.assertNotIn("RETIRED", ok[0])
        self.assertNotIn("liceu.john.recommendation@2.0.0", ok[0])

    def test_os_pares_sao_os_da_adr_004(self):
        self.assertEqual(self.pares(PROPOSTA), [("hub.planning.requested", "liceu.hub")])
        self.assertEqual(self.pares(ESTADO), [(PROPOSTA, "liceu.archimedes")])
        self.assertEqual(self.pares(EVIDENCIA), [(PROPOSTA, "liceu.archimedes")])

    def test_a_recomendacao_nasce_do_estado_e_cita_a_evidencia(self):
        # Decisao do titular de 2026-12-25: a causa e o ESTADO. A evidencia nao e
        # causa, e continua a ser referencia do payload que o boundary resolve.
        self.assertEqual(self.pares(RECOMENDACAO), [(ESTADO, "liceu.archimedes")])
        refs = self.contrato(RECOMENDACAO)["resolvable_refs"]
        self.assertEqual([(r["path"], r["must_resolve_to"]) for r in refs],
                         [("evidence_refs", [{"event_type": EVIDENCIA, "producer": "liceu.cefeida"}])])

    def test_apagar_a_chave_aparece_na_lista_de_quem_falta(self):
        del self.contrato(EVIDENCIA)[CHAVE]
        ok = [m for m, _ in self.itens("R0R", "OK")]
        self.assertIn("bem formado em 6 versoes", ok[0])
        self.assertIn("liceu.cefeida.evidence@2.0.0", ok[0])

    def test_vazio_nunca_e_qualquer_causa(self):
        for vazio in ([], None, {}, "", 0, {"event_type": PROPOSTA}):
            with self.subTest(vazio=vazio):
                self.contrato(EVIDENCIA)[CHAVE] = vazio
                self.so_um("vazio ou nao e lista")

    def test_tipo_da_causa_sem_exigir_a_causa(self):
        self.contrato(EVIDENCIA)["required_envelope_fields"].remove("causation_id")
        self.so_um("omitir a causa escaparia da regra")

    def test_alvo_que_o_registro_nao_conhece(self):
        for alvo in ({"event_type": "archimedes.planning.proposta", "producer": "liceu.archimedes"},
                     {"producer": "liceu.archimedes"}, PROPOSTA, None):
            with self.subTest(alvo=alvo):
                self.contrato(EVIDENCIA)[CHAVE] = [alvo]
                self.so_um("nao esta no Event Registry")

    def test_produtor_que_nao_pode_produzir_a_causa(self):
        for pr in ("liceu.hub", None):
            with self.subTest(pr=pr):
                self.contrato(EVIDENCIA)[CHAVE][0]["producer"] = pr
                self.so_um(f"nao pode produzir {PROPOSTA}")

    def test_o_segundo_alvo_tambem_e_conferido(self):
        self.contrato(EVIDENCIA)[CHAVE].append({"event_type": "nao.existe", "producer": "liceu.hub"})
        self.so_um("causation_must_resolve_to[1]")


if __name__ == "__main__":
    unittest.main()
