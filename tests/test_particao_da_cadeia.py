"""A particao do Event Registry REAL fecha, e o falsificador reprova.

O kit nao tinha um unico arquivo de teste: tudo o que ele prova sobre si sai dos
--self-test dos modulos, e o unico codigo de fora que le o formato do registro
(o gerador do genoma) usa protocolo sintetico, de proposito. Este arquivo le o
liceu_event_registry.yaml de verdade, o mesmo que o pacote instala.

Cada evento cai em EXATAMENTE uma de tres classes:
  POSICAO     posicao_na_cadeia inteira >= 1 (os elos da cadeia causal)
  ANTECEDENTE sem posicao, com precede_elo (o pedido do HUB, a etapa interna do elo 1)
  FORA        sem posicao e sem precede_elo (paralelo, transversal, auditoria)
e as posicoes sao 1..N, unicas e contiguas, com N igual ao comprimento da
cadeia minima da Constituicao.
"""
import copy
import unittest
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parents[1] / "liceu_protocol"


def carregar(nome):
    with open(KIT / nome, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def particao(event_reg: dict, n_cadeia: int, *, checar_repeticao: bool = True) -> tuple[dict, list]:
    """(classes, falhas). Nao conserta nada: so diz o que nao fecha."""
    classes = {"POSICAO": [], "ANTECEDENTE": [], "FORA": []}
    falhas, posicoes = [], {}
    for ev, e in (event_reg.get("events") or {}).items():
        p, pre = e.get("posicao_na_cadeia"), e.get("precede_elo")
        tem_p = p is not None
        if tem_p and (not isinstance(p, int) or isinstance(p, bool) or p < 1):
            falhas.append(f"{ev}: posicao_na_cadeia {p!r} nao e inteiro >= 1")
            continue
        if tem_p and pre is not None:
            falhas.append(f"{ev}: tem posicao {p} E precede_elo {pre}: duas classes")
            continue
        if tem_p:
            classes["POSICAO"].append(ev)
            posicoes.setdefault(p, []).append(ev)
        elif pre is not None:
            classes["ANTECEDENTE"].append(ev)
        else:
            classes["FORA"].append(ev)
    for p, evs in sorted(posicoes.items()):
        if checar_repeticao and len(evs) > 1:
            falhas.append(f"posicao {p} repetida: {sorted(evs)}")
    if sorted(posicoes) != list(range(1, n_cadeia + 1)):
        falhas.append(f"posicoes {sorted(posicoes)} != 1..{n_cadeia} da cadeia minima")
    return classes, falhas


def particao_do_kit(event_reg: dict, constituicao: dict, **kw) -> tuple[dict, list]:
    """O UNICO ponto em que o denominador nasce: o comprimento da cadeia minima da
    Constituicao recebida. Todo teste passa por aqui, e trocar esta derivacao por uma
    constante derruba ODenominadorVemDaConstituicao."""
    n = len(constituicao["minimum_federated_causal_thread"]["cadeia"])
    return particao(event_reg, n, **kw)


class AParticaoRealFecha(unittest.TestCase):
    def setUp(self):
        self.ev = carregar("liceu_event_registry.yaml")
        self.const = carregar("liceu_constitution.yaml")

    def test_fecha_sem_falha(self):
        classes, falhas = particao_do_kit(self.ev, self.const)
        self.assertEqual(falhas, [])
        print(f"\n  particao: {len(classes['POSICAO'])} posicoes + {len(classes['ANTECEDENTE'])} "
              f"antecedentes + {len(classes['FORA'])} fora = {len(self.ev['events'])}")

    def test_os_numeros_de_hoje(self):
        """Fotografia de 2026-12-20: 5 + 2 + 6 = 13. Mudar o registro muda este numero,
        e isso deve ser escrito aqui, nao descoberto."""
        classes, _ = particao_do_kit(self.ev, self.const)
        self.assertEqual((len(classes["POSICAO"]), len(classes["ANTECEDENTE"]), len(classes["FORA"])), (5, 2, 6))
        self.assertEqual(len(self.const["minimum_federated_causal_thread"]["cadeia"]), 5)

    def test_antecedentes_precedem_o_elo_1(self):
        classes, _ = particao_do_kit(self.ev, self.const)
        for ev in classes["ANTECEDENTE"]:
            self.assertEqual(self.ev["events"][ev]["precede_elo"], 1, ev)


class OFalsificadorReprova(unittest.TestCase):
    """Uma particao que devolve a mesma resposta com e sem defeito nao mede."""

    def setUp(self):
        self.ev = carregar("liceu_event_registry.yaml")
        self.const = carregar("liceu_constitution.yaml")
        self.pos = {e["posicao_na_cadeia"]: k for k, e in self.ev["events"].items()
                    if e.get("posicao_na_cadeia") is not None}

    def test_posicao_duplicada_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[3]]["posicao_na_cadeia"] = 2
        _, falhas = particao_do_kit(m, self.const)
        self.assertTrue(any("posicao 2 repetida" in f for f in falhas), falhas)

    def test_posicao_faltando_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[5]]["posicao_na_cadeia"] = None
        _, falhas = particao_do_kit(m, self.const)
        self.assertTrue(any("!= 1..5" in f for f in falhas), falhas)

    def test_evento_em_duas_classes_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[1]]["precede_elo"] = 1
        _, falhas = particao_do_kit(m, self.const)
        self.assertTrue(any("duas classes" in f for f in falhas), falhas)

    def test_posicao_nao_inteira_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[4]]["posicao_na_cadeia"] = "4"
        _, falhas = particao_do_kit(m, self.const)
        self.assertTrue(any("nao e inteiro" in f for f in falhas), falhas)

    def test_sem_a_regra_a_duplicada_passa(self):
        """A metade negativa: um SEXTO evento na posicao 3, com 1..5 completos.
        Com a regra, reprova; sem ela, passa -- so a checagem de repeticao o pega."""
        m = copy.deepcopy(self.ev)
        m["events"]["evento.inventado"] = {"posicao_na_cadeia": 3}
        _, com = particao_do_kit(m, self.const)
        _, sem = particao_do_kit(m, self.const, checar_repeticao=False)
        self.assertTrue(any("posicao 3 repetida" in f for f in com), com)
        self.assertEqual(sem, [])


class ODenominadorVemDaConstituicao(unittest.TestCase):
    """Com a cadeia real de 5 elos, um 5 escrito a mao da a mesma resposta que o
    comprimento lido da Constituicao: a mutacao sobrevivia. So uma Constituicao de
    OUTRO comprimento separa os dois. As copias vivem em memoria; o arquivo da
    Constituicao nao e tocado."""

    def setUp(self):
        self.ev = carregar("liceu_event_registry.yaml")
        self.const = carregar("liceu_constitution.yaml")
        self.cadeia = self.const["minimum_federated_causal_thread"]["cadeia"]

    def com_cadeia(self, cadeia):
        c = copy.deepcopy(self.const)
        c["minimum_federated_causal_thread"]["cadeia"] = list(cadeia)
        return c

    def test_um_elo_a_mais_na_constituicao_reprova_o_registro_de_hoje(self):
        n = len(self.cadeia) + 1
        _, falhas = particao_do_kit(self.ev, self.com_cadeia(self.cadeia + ["elo.inventado"]))
        self.assertTrue(any(f"!= 1..{n} " in f for f in falhas), falhas)

    def test_um_elo_a_menos_na_constituicao_reprova_o_registro_de_hoje(self):
        n = len(self.cadeia) - 1
        _, falhas = particao_do_kit(self.ev, self.com_cadeia(self.cadeia[:-1]))
        self.assertTrue(any(f"!= 1..{n} " in f for f in falhas), falhas)

    def test_registro_e_constituicao_que_crescem_juntos_fecham(self):
        """A outra metade: o que reprova e a DIVERGENCIA, e nao o numero 6."""
        m = copy.deepcopy(self.ev)
        m["events"]["elo.inventado"] = {"posicao_na_cadeia": len(self.cadeia) + 1}
        _, falhas = particao_do_kit(m, self.com_cadeia(self.cadeia + ["elo.inventado"]))
        self.assertEqual(falhas, [])


if __name__ == "__main__":
    unittest.main()
