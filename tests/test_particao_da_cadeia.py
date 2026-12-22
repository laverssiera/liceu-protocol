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


def particao(event_reg: dict, constituicao: dict, *, checar_repeticao: bool = True) -> tuple[dict, list]:
    """(classes, falhas). Nao conserta nada: so diz o que nao fecha."""
    n_cadeia = len(constituicao["minimum_federated_causal_thread"]["cadeia"])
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


class AParticaoRealFecha(unittest.TestCase):
    def setUp(self):
        self.ev = carregar("liceu_event_registry.yaml")
        self.constituicao = carregar("liceu_constitution.yaml")

    def test_fecha_sem_falha(self):
        classes, falhas = particao(self.ev, self.constituicao)
        self.assertEqual(falhas, [])
        print(f"\n  particao: {len(classes['POSICAO'])} posicoes + {len(classes['ANTECEDENTE'])} "
              f"antecedentes + {len(classes['FORA'])} fora = {len(self.ev['events'])}")

    def test_os_numeros_de_hoje(self):
        """Fotografia de 2026-12-20: 5 + 2 + 6 = 13. Mudar o registro muda este numero,
        e isso deve ser escrito aqui, nao descoberto."""
        classes, _ = particao(self.ev, self.constituicao)
        self.assertEqual((len(classes["POSICAO"]), len(classes["ANTECEDENTE"]), len(classes["FORA"])), (5, 2, 6))
        self.assertEqual(len(self.constituicao["minimum_federated_causal_thread"]["cadeia"]), 5)

    def test_antecedentes_precedem_o_elo_1(self):
        classes, _ = particao(self.ev, self.constituicao)
        for ev in classes["ANTECEDENTE"]:
            self.assertEqual(self.ev["events"][ev]["precede_elo"], 1, ev)


class OFalsificadorReprova(unittest.TestCase):
    """Uma particao que devolve a mesma resposta com e sem defeito nao mede."""

    def setUp(self):
        self.ev = carregar("liceu_event_registry.yaml")
        self.constituicao = carregar("liceu_constitution.yaml")
        self.pos = {e["posicao_na_cadeia"]: k for k, e in self.ev["events"].items()
                    if e.get("posicao_na_cadeia") is not None}

    def test_denominador_acompanha_a_constituicao(self):
        """O mesmo registro de cinco posicoes deve sobrar ou faltar um elo."""
        for n in (4, 6):
            with self.subTest(elos=n):
                constituicao = copy.deepcopy(self.constituicao)
                cadeia = constituicao["minimum_federated_causal_thread"]["cadeia"]
                registro = copy.deepcopy(self.ev)
                if n == 4:
                    cadeia.pop()
                    del registro["events"][self.pos[5]]
                else:
                    cadeia.append("evento.sexto")
                    registro["events"]["evento.sexto"] = {"posicao_na_cadeia": 6}

                _, falhas = particao(self.ev, constituicao)
                self.assertEqual(falhas, [f"posicoes [1, 2, 3, 4, 5] != 1..{n} da cadeia minima"])
                _, falhas = particao(registro, constituicao)
                self.assertEqual(falhas, [])

    def test_posicao_duplicada_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[3]]["posicao_na_cadeia"] = 2
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("posicao 2 repetida" in f for f in falhas), falhas)

    def test_posicao_faltando_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[5]]["posicao_na_cadeia"] = None
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("!= 1..5" in f for f in falhas), falhas)

    def test_evento_em_duas_classes_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[1]]["precede_elo"] = 1
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("duas classes" in f for f in falhas), falhas)

    def test_posicao_nao_inteira_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[4]]["posicao_na_cadeia"] = "4"
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("nao e inteiro" in f for f in falhas), falhas)

    def test_posicao_exige_inteiro_positivo(self):
        # True e 1.0 comparam iguais a 1 em Python.
        evento = self.pos[1]
        for valor in (True, 1.0, 0, -1):
            with self.subTest(valor=valor):
                m = copy.deepcopy(self.ev)
                m["events"][evento]["posicao_na_cadeia"] = valor
                classes, falhas = particao(m, self.constituicao)
                self.assertIn(f"{evento}: posicao_na_cadeia {valor!r} nao e inteiro >= 1", falhas)
                self.assertNotIn(evento, classes["POSICAO"])

    def test_lacuna_com_mesma_quantidade_de_posicoes_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[3]]["posicao_na_cadeia"] = max(self.pos) + 1
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("!= 1.." in f for f in falhas), falhas)

    def test_precede_elo_zero_conta_como_presente(self):
        # A particao verifica a presenca do campo, sem validar o elo indicado.
        m = copy.deepcopy(self.ev)
        m["events"]["evento.inventado"] = {"precede_elo": 0}
        classes, falhas = particao(m, self.constituicao)
        self.assertEqual(falhas, [])
        self.assertIn("evento.inventado", classes["ANTECEDENTE"])
        self.assertNotIn("evento.inventado", classes["FORA"])

    def test_precede_elo_zero_com_posicao_reprova(self):
        m = copy.deepcopy(self.ev)
        m["events"][self.pos[1]]["precede_elo"] = 0
        _, falhas = particao(m, self.constituicao)
        self.assertTrue(any("duas classes" in f for f in falhas), falhas)

    def test_sem_a_regra_a_duplicada_passa(self):
        """A metade negativa: um SEXTO evento na posicao 3, com 1..5 completos.
        Com a regra, reprova; sem ela, passa -- so a checagem de repeticao o pega."""
        m = copy.deepcopy(self.ev)
        m["events"]["evento.inventado"] = {"posicao_na_cadeia": 3}
        _, com = particao(m, self.constituicao)
        _, sem = particao(m, self.constituicao, checar_repeticao=False)
        self.assertTrue(any("posicao 3 repetida" in f for f in com), com)
        self.assertEqual(sem, [])

if __name__ == "__main__":
    unittest.main()
