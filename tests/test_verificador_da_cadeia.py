"""O R11 e o R0P de PRODUCAO, pelo verificar() que a CI e os consumidores rodam.

Cada recusa tem a sonda ao lado: os registries reais passam na mesma chamada.
Um teste que reprova com e sem defeito nao mede.
"""
import copy
import unittest
from pathlib import Path

import yaml

from liceu_protocol import liceu_registry_check as rc

KIT = Path(rc.__file__).resolve().parent
ELO3 = "john.recommendation.generated"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def ler(nome):
            return yaml.safe_load((KIT / f"liceu_{nome}.yaml").read_text(encoding="utf-8"))
        cls.real = [ler(n) for n in ("constitution", "producer_registry", "contract_registry",
                                     "event_registry", "event_reconciliation_ledger")]

    def setUp(self):
        self.const, self.prod, self.ctr, self.ev, self.led = copy.deepcopy(self.real)
        self.cadeia = self.const["minimum_federated_causal_thread"]["cadeia"]

    def contrato(self, ev):
        e = self.ev["events"][ev]
        return self.ctr["contracts"][e["contract_id"]][str(e["contract_version"])]

    def itens(self, regra, nivel):
        hashes = {"constitution_sha256": "", "contract_registry_sha256": "",
                  "governados": {k: v.get("meta", {}) for k, v in (
                      ("producer_registry", self.prod), ("contract_registry", self.ctr),
                      ("event_registry", self.ev), ("reconciliation_ledger", self.led))}}
        r = rc.verificar(self.const, self.prod, self.ctr, self.ev, self.led, hashes)
        return [(m, d) for g, n, m, d in r.itens if g == regra and n == nivel]


class R11LeOsDoisRegistries(Base):
    def test_real_passa_e_diz_quantos_elos(self):
        self.assertEqual(self.itens("R11", rc.ERRO), [])
        self.assertIn("cadeia causal minima completa e ordenada (5 elos)",
                      [m for m, _ in self.itens("R11", "OK")])

    def test_numero_de_elos_vem_da_constituicao(self):
        """Quatro elos coerentes passam e a mensagem diz 4: nenhum 5 cravado."""
        ultimo = self.cadeia.pop()
        self.contrato(ultimo)["posicao_na_cadeia"] = None
        self.ev["events"][ultimo]["posicao_na_cadeia"] = None
        self.assertEqual(self.itens("R11", rc.ERRO), [])
        self.assertIn("cadeia causal minima completa e ordenada (4 elos)",
                      [m for m, _ in self.itens("R11", "OK")])

    def mexer(self, fonte, ev, valor):
        alvo = self.ev["events"][ev] if fonte == "Event Registry" else self.contrato(ev)
        alvo["posicao_na_cadeia"] = valor

    def test_posicao_errada_reprova_em_cada_registry(self):
        casos = {"trocados": {1: 3, 2: 2}, "lacuna": {4: 6}, "repetida": {2: 2},
                 "faltando": {4: None}}
        esperado = {"trocados": "elo 2 da cadeia minima declarado na posicao 3",
                    "lacuna": "!= 1..5", "repetida": "posicao 2 repetida", "faltando": "!= 1..5"}
        for fonte in ("Event Registry", "Contract Registry"):
            for nome, mudancas in casos.items():
                with self.subTest(fonte=fonte, caso=nome):
                    self.setUp()
                    for i, valor in mudancas.items():
                        self.mexer(fonte, self.cadeia[i], valor)
                    erros = self.itens("R11", rc.ERRO)
                    self.assertTrue(any(esperado[nome] in m for m, _ in erros), erros)
                    self.assertEqual({d for _, d in erros}, {f"em {fonte}"})


class DonoErradoReprova(Base):
    def test_real_passa(self):
        self.assertEqual(self.ev["events"][ELO3]["owner"], "liceu.john")
        self.assertEqual(self.itens("R0P", rc.ERRO), [])

    def test_opera_como_dono_do_evento_do_john(self):
        """liceu.opera EXISTE no Producer Registry: R03/R04 passam, e so o R0P recusa."""
        for campo, valor in (("owner", "liceu.opera"), ("allowed_producers", ["liceu.opera"]),
                             ("allowed_producers", ["liceu.john", "liceu.opera"])):
            for onde in ("evento", "contrato", "constituicao"):
                with self.subTest(campo=campo, valor=valor, onde=onde):
                    self.setUp()
                    if onde == "evento":
                        self.ev["events"][ELO3][campo] = valor
                    elif onde == "contrato":
                        self.contrato(ELO3)[campo] = valor
                    else:
                        lei = self.const["global"]["event_ownership"][ELO3]
                        lei["authoritative_owner" if campo == "owner" else campo] = valor
                    erros = self.itens("R0P", rc.ERRO)
                    self.assertTrue(erros and all(m.startswith(ELO3) for m, _ in erros), erros)
                    self.assertEqual(self.itens("R03/R04", rc.ERRO), [])

    def test_sem_allowed_producers_avisa(self):
        antes = len(self.itens("R0P", rc.AVISO))
        del self.ev["events"][ELO3]["allowed_producers"]
        self.assertEqual(len(self.itens("R0P", rc.AVISO)), antes + 1)


if __name__ == "__main__":
    unittest.main()
