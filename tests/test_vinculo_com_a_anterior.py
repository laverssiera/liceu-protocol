"""A R0S pelo verificar() de PRODUCAO: cada posicao declara a anterior.

Quem recusa a causa errada na publicacao e o CORE. Aqui se prova que o registro
nao consegue publicar uma cadeia com um elo solto. Sonda: a cadeia real passa.
"""
import unittest

from liceu_protocol import liceu_registry_check as rc
from tests.test_verificador_da_cadeia import Base

PEDIDO = ("hub.planning.requested", "liceu.hub")
PROPOSTA = ("archimedes.planning.proposal.published", "liceu.archimedes")
ESTADO = ("archimedes.planning.state.authoritative", "liceu.archimedes")
EVIDENCIA = ("cefeida.evidence.published", "liceu.cefeida")
RECOMENDACAO = ("john.recommendation.generated", "liceu.john")
AUTORIZACAO = ("anchor.authorization.granted", "liceu.anchor")
EXECUCAO = ("opera.execution.created", "liceu.opera")
CAUSA, REFS = "causation_must_resolve_to", "resolvable_refs"
ELOS = {2: EVIDENCIA, 3: RECOMENDACAO, 4: AUTORIZACAO, 5: EXECUCAO}


def alvo(par):
    return {"event_type": par[0], "producer": par[1]}


class VinculoComAAnterior(Base):
    def erros(self):
        return [m for m, _ in self.itens("R0S", rc.ERRO)]

    def do_elo(self, n):
        return self.contrato(ELOS[n][0])

    def solto(self, n, *declara):
        """So um erro, na posicao n, dizendo o que ela declara."""
        e = self.erros()
        self.assertEqual(len(e), 1, e)
        self.assertTrue(e[0].startswith(f"posicao {n} ({ELOS[n][0]}, "), e[0])
        self.assertTrue(e[0].endswith(f"declara: {', '.join(sorted(x[0] for x in declara)) or 'nada'}"), e[0])

    def test_sonda_a_cadeia_real_passa_e_diz_por_onde(self):
        self.assertEqual(self.erros(), [])
        self.assertEqual([m for m, _ in self.itens("R0S", "OK")],
                         ["4 de 4 posicoes com anterior declaram o vinculo: 2 por causation_id; "
                          "3 por evidence_refs; 4 por causation_id; 5 por causation_id"])

    def test_1_remover_a_declaracao_de_uma_posicao(self):
        for n in ELOS:
            with self.subTest(n=n):
                self.setUp()
                c = self.do_elo(n)
                c.pop(REFS, None)
                resta = [ESTADO] if n == 3 else []
                if n != 3:
                    del c[CAUSA]
                self.solto(n, *resta)

    def test_2_declarar_o_elo_errado(self):
        for n, errado in ((5, RECOMENDACAO), (4, EVIDENCIA), (4, AUTORIZACAO), (2, EVIDENCIA)):
            with self.subTest(n=n, errado=errado):
                self.setUp()
                self.do_elo(n)[CAUSA] = [alvo(errado)]
                self.do_elo(n).pop(REFS, None)
                self.solto(n, errado)

    def test_3_declarar_evento_fora_da_cadeia(self):
        for fora in (("legal.admissibility.assessed", "liceu.legal"), ("nao.existe", "liceu.john")):
            with self.subTest(fora=fora):
                self.do_elo(5)[CAUSA] = [alvo(fora)]
                self.solto(5, fora, RECOMENDACAO)

    def test_lista_de_alvos_vazia_nao_e_vinculo(self):
        for vazio in ([], None):
            with self.subTest(vazio=vazio):
                self.do_elo(5)[CAUSA] = vazio
                self.solto(5, RECOMENDACAO)  # o sujeito autorizado nao e vinculo com a autorizacao

    def test_4_a_primeira_posicao_nao_tem_anterior(self):
        c = self.contrato(ESTADO[0])
        c.pop(CAUSA, None)
        c.pop(REFS, None)
        self.assertEqual(self.erros(), [])

    def test_a_evidencia_nasce_da_proposta_e_nao_do_pedido_do_HUB(self):
        # Os dois antecedem o elo 1; so a proposta e do dono da posicao 1.
        self.assertEqual(self.ev["events"][PEDIDO[0]]["precede_elo"], 1)
        self.do_elo(2)[CAUSA] = [alvo(PEDIDO)]
        self.solto(2, PEDIDO)

    def test_antecedente_de_outra_posicao_nao_serve(self):
        self.ev["events"][PROPOSTA[0]]["precede_elo"] = 2
        self.solto(2, PROPOSTA)

    def test_alvo_alternativo_solta_o_vinculo(self):
        # A lista e "qualquer destes": com um segundo alvo, a anterior vira opcao.
        self.do_elo(5)[CAUSA].append(alvo(RECOMENDACAO))
        self.solto(5, AUTORIZACAO, RECOMENDACAO)

    def test_referencia_opcional_ou_vazia_nao_e_vinculo(self):
        # legal_basis_refs, opcional, nao amarra o elo 4 mesmo com o alvo certo.
        c = self.do_elo(4)
        del c[CAUSA]
        c[REFS][0]["must_resolve_to"] = [alvo(RECOMENDACAO)]
        self.solto(4)
        c["payload_schema"]["required"].append("legal_basis_refs")
        c["payload_schema"]["properties"]["legal_basis_refs"].pop("minItems", None)
        self.solto(4)
        c["payload_schema"]["properties"]["legal_basis_refs"]["minItems"] = 1
        self.assertEqual(self.erros(), [])

    def test_caminho_aninhado_e_obrigatorio_em_cada_nivel(self):
        def esquema(raiz, item, minimo=1):
            return {"required": raiz, "properties": {"a": {"type": "array", "minItems": minimo, "items": {
                "required": item, "properties": {"b": {"type": "string"}}}}}}
        for e, certo in ((esquema(["a"], ["b"]), True), (esquema([], ["b"]), False),
                         (esquema(["a"], []), False), (esquema(["a"], ["b"], 0), False)):
            with self.subTest(e=e):
                self.assertIs(rc._caminho_obrigatorio(e, "a[].b"), certo)

    def test_versao_que_ainda_publica_tambem_declara(self):
        velha = self.ctr["contracts"]["liceu.anchor.authorization"]["1.0.0"]
        self.assertEqual(velha["status"], "DEPRECATED")
        del velha[CAUSA]
        self.solto(4)
        self.assertIn("contrato 1.0.0", self.erros()[0])
        velha["status"] = "RETIRED"
        self.assertEqual(self.erros(), [])

    def test_os_pares_declarados_sao_os_da_prosa_do_contrato(self):
        for n, causa in ((4, RECOMENDACAO), (5, AUTORIZACAO)):
            self.assertEqual(self.do_elo(n)[CAUSA], [alvo(causa)])
            self.assertTrue(any("causation_id DEVE apontar para" in x and causa[0] in x
                                for x in self.do_elo(n)["authority_invariants"]))


if __name__ == "__main__":
    unittest.main()
