"""Condicao 4 do portao S9: o SDK LE o atributo no fato de origem.

O diferencial: mesmo pedido, so a origem muda, e a saida muda. O inverso: o que
o contexto do pedido diz nao substitui o que a origem diz, nem o que ela cala.
O CORE aqui e falso; o de verdade e exercitado no repositorio do CORE.
"""
import copy
import sys
import unittest

import yaml

from liceu_protocol import KIT_DIR

sys.path.insert(0, str(KIT_DIR))
import liceu_conformance as conf  # noqa: E402
import liceu_federation_sdk as sdk  # noqa: E402

REGISTRO = yaml.safe_load((KIT_DIR / "liceu_contract_registry.yaml").read_text(encoding="utf-8"))
CFG = sdk.FederationConfig("https://core", "s", "liceu.john", "liceu.john#t", "continental",
                           strict_contract_resolution=False)
H = "a" * 64
PROPOSTA = ("archimedes.planning.proposal.published", "liceu.archimedes")
ESTADO = ("archimedes.planning.state.authoritative", "liceu.archimedes")
EVIDENCIA = ("cefeida.evidence.published", "liceu.cefeida")
RECOMENDACAO = ("john.recommendation.generated", "liceu.john")
AUTORIZACAO = ("anchor.authorization.granted", "liceu.anchor")
PARECER = ("legal.admissibility.assessed", "liceu.legal")

JOHN = {"alternatives": [{"alternative_id": "A", "summary": "x"}, {"alternative_id": "B", "summary": "y"}],
        "recommended_alternative_id": "A", "rationale": [{"factor": "c", "weight": 1}],
        "evidence_refs": ["evid"], "method_version": "t/0",
        "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}}

# (contrato, versao, tipo da causa) das posicoes 2 a 5 e da 1, que tambem tem causa
CAUSAS = [("liceu.archimedes.planning-state", "2.0.0", PROPOSTA),
          ("liceu.cefeida.evidence", "2.0.0", PROPOSTA),
          ("liceu.john.recommendation", "2.1.0", ESTADO),
          ("liceu.anchor.authorization", None, RECOMENDACAO),
          ("liceu.opera.execution", "1.0.0", AUTORIZACAO)]


def ativa(contrato):
    versoes = REGISTRO["contracts"][contrato]
    return max((v for v, d in versoes.items() if d["status"] == "ACTIVE"),
               key=lambda v: [int(x) for x in v.split(".")])


class Base(unittest.TestCase):
    def setUp(self):
        self.registro = copy.deepcopy(REGISTRO)
        self.fatos, self.posts, self.gets, self.status_get = {}, [], [], 200
        self.fato("estado", ESTADO)
        self.fato("evid", EVIDENCIA)
        self.cli = sdk.FederationClient(CFG, sdk.ContractResolver(self.registro), conf, self.registro, self.http)

    def fato(self, i, par, scale="REGIONAL", linha=None, **extra):
        """`linha` e a chave de linha do CORE, distinta do event_id por padrao, como la.
        Iguais, o teste nao distingue qual das duas o SDK aceitou."""
        self.fatos[i] = {"id": linha or f"linha-{i}", "event_id": i, "event_type": par[0], "producer": par[1], "scale": scale, **extra}

    def http(self, metodo, url, body, cfg):
        if metodo == "POST":
            self.posts.append(body)
            return {"status": 200, "body": {"idempotent": False}}
        ref = url.rsplit("/federation/events/", 1)[1]
        self.gets.append(ref)
        if self.status_get != 200:
            return {"status": self.status_get}
        # Acha pelas DUAS chaves, como _resolve_event_identifier no CORE.
        item = self.fatos.get(ref) or next((f for f in self.fatos.values() if f["id"] == ref), None)
        return {"status": 200, "body": {"item": item}} if item else {"status": 404}

    def publica(self, scale="REGIONAL", causa="estado", **payload):
        return self.cli.publish("liceu.john.recommendation", {**JOHN, **payload}, "art",
                                lineage={"causation_id": causa, "decision_id": "d"}, scale=scale)

    def recusa(self, classe, trecho, fn, *a, **kw):
        try:
            fn(*a, **kw)
        except Exception as e:  # erro cru tambem reprova, pelo tipo
            self.assertIs(type(e), classe, str(e))
            self.assertIn(trecho, str(e))
        else:
            self.fail(f"passou, e devia recusar com {trecho}")
        self.assertEqual(self.posts, [], "a recusa tem de vir ANTES da rede")


class AoPublicar(Base):
    def test_sonda_com_tudo_certo_passa_e_devolve_o_que_leu(self):
        o = self.publica().origens
        self.assertIsInstance(o, sdk.Origens)
        self.assertEqual(o.resolvidas["causation_id"].event_type, ESTADO[0])
        self.assertEqual(o.resolvidas["evidence_refs[0]"].producer, EVIDENCIA[1])
        self.assertEqual((len(o.resolvidas), o.descobertas, len(self.posts)), (2, (), 1))

    def test_1_ausente_onde_o_contrato_exige(self):
        self.recusa(sdk.ConformanceError, "causation_id", self.publica, causa=None)
        self.recusa(sdk.ConformanceError, "evidence_refs", self.publica, evidence_refs=[])

    def test_2_tipo_errado(self):
        self.fato("evid", (PROPOSTA[0], EVIDENCIA[1]))
        self.recusa(sdk.ReferenciaError, "lineage_reference_mismatch:evidence_refs[0]:evid:"
                    "found=archimedes.planning.proposal.published@liceu.cefeida:"
                    "expected=cefeida.evidence.published@liceu.cefeida", self.publica)

    def test_3_produtor_errado(self):
        self.fato("evid", (EVIDENCIA[0], "liceu.john"))
        self.recusa(sdk.ReferenciaError, "lineage_reference_mismatch:evidence_refs[0]", self.publica)

    def test_4_inexistente_e_cada_posicao_da_lista_e_conferida(self):
        self.recusa(sdk.ReferenciaError, "lineage_reference_not_found:evidence_refs[1]:nada",
                    self.publica, evidence_refs=["evid", "nada"])
        self.recusa(sdk.ReferenciaError, "lineage_reference_not_found:causation_id:nada", self.publica, causa="nada")

    def test_4b_referencia_em_branco_nao_resolve(self):
        self.recusa(sdk.ReferenciaError, "lineage_reference_not_found:causation_id", self.publica, causa=" ")
        self.assertEqual(self.gets, [], "em branco nao se pergunta ao CORE")

    def test_core_que_nao_responde_nao_vira_inexistente(self):
        self.status_get = 503
        self.recusa(sdk.ReadError, "503", self.publica)

    def test_core_que_devolve_outro_fato_e_recusado(self):
        self.fatos["evid"]["event_id"] = self.fatos["evid"]["id"] = "outro"
        self.recusa(sdk.ReadError, "outro", self.publica)

    def test_a_referencia_nao_muda_a_rota(self):
        self.recusa(sdk.ReferenciaError, "not_found", self.publica, evidence_refs=["by-type/x?limit=1"])
        self.assertEqual(self.gets[-1], "by-type%2Fx%3Flimit%3D1")


class Diferencial(Base):
    """So a origem muda; o pedido e o mesmo."""

    def test_7_a_escala_da_origem_muda_a_saida(self):
        self.assertEqual(self.publica().origens.resolvidas["causation_id"].scale, "REGIONAL")
        self.posts.clear()
        self.fato("estado", ESTADO, scale="LOCAL")
        self.recusa(sdk.ConformanceError, "ganhou alcance", self.publica)

    def test_7_os_outros_atributos_seguem_a_origem(self):
        antes = self.publica().origens.resolvidas["evidence_refs[0]"]
        self.fato("evid", EVIDENCIA, scale="LOCAL", observed_at="2026-01-02T00:00:00Z")
        depois = self.publica().origens.resolvidas["evidence_refs[0]"]
        self.assertEqual((antes.scale, antes.observed_at), ("REGIONAL", None))
        self.assertEqual((depois.scale, depois.observed_at), ("LOCAL", "2026-01-02T00:00:00Z"))

    def test_8_o_inverso_o_pedido_nao_preenche_o_que_a_origem_cala(self):
        self.fato("estado", ESTADO, scale=None)
        self.recusa(sdk.ConformanceError, "escala ausente", self.publica)
        self.fato("estado", ESTADO)
        self.fato("evid", EVIDENCIA, scale=None)
        self.assertIsNone(self.publica().origens.resolvidas["evidence_refs[0]"].scale)


class NosCincoElos(Base):
    def setUp(self):
        super().setUp()
        # O payload de cada contrato tem teste proprio (G4); aqui so a causa interessa.
        for cid, _, _ in CAUSAS:
            for d in self.registro["contracts"][cid].values():
                d["payload_schema"] = {"type": "object"}

    def test_a_causa_declarada_e_aplicada(self):
        for cid, versao, certo in CAUSAS:
            for par, passa in ((certo, True), (PARECER, False)):
                with self.subTest(contrato=cid, causa=par[0]):
                    self.fato("causa", par)
                    env = {"contract_id": cid, "contract_version": versao or ativa(cid), "event_id": "e",
                           "causation_id": "causa", "scale": "LOCAL", "payload": {}}
                    if passa:
                        self.assertEqual(self.cli.resolver_referencias(env).resolvidas["causation_id"].producer, par[1])
                    else:
                        self.recusa(sdk.ReferenciaError, "mismatch:causation_id", self.cli.resolver_referencias, env)

    def anchor(self, **payload):
        self.fato("rec", RECOMENDACAO)
        return self.cli.resolver_referencias({
            "contract_id": "liceu.anchor.authorization", "contract_version": ativa("liceu.anchor.authorization"),
            "event_id": "e", "causation_id": "rec", "scale": "LOCAL", "payload": payload})

    def test_5_opcional_ausente_passa_e_sai_descoberta(self):
        for payload in ({}, {"legal_basis_refs": None}, {"legal_basis_refs": []}):
            with self.subTest(payload=payload):
                self.assertEqual(self.anchor(**payload).descobertas, ("legal_basis_refs",))

    def test_5b_opcional_presente_tem_de_resolver(self):
        self.recusa(sdk.ReferenciaError, "not_found:legal_basis_refs[0]:p", self.anchor, legal_basis_refs=["p"])
        self.fato("p", PARECER)
        self.assertEqual(self.anchor(legal_basis_refs=["p"]).descobertas, ())

    def test_elo1_cada_candidato_e_conferido_e_o_que_cala_aparece(self):
        self.fato("prop", PROPOSTA)
        env = {"contract_id": "liceu.archimedes.planning-state", "contract_version": "2.0.0", "event_id": "e",
               "causation_id": "prop", "scale": "LOCAL",
               "payload": {"candidates": [{"evidence_refs": ["evid"]}, {}]}}
        o = self.cli.resolver_referencias(env)
        self.assertIn("candidates[0].evidence_refs[0]", o.resolvidas)
        self.assertEqual(o.descobertas, ("candidates[1].evidence_refs",))
        env["payload"]["candidates"][1]["evidence_refs"] = ["nada"]
        self.recusa(sdk.ReferenciaError, "not_found:candidates[1].evidence_refs[0]:nada",
                    self.cli.resolver_referencias, env)


class SujeitoAutorizado(Base):
    """Elo 5: a execucao cita o SUJEITO autorizado, a recomendacao, e nao a autorizacao."""

    def setUp(self):
        super().setUp()
        self.fato("aut", AUTORIZACAO)
        self.fato("rec", RECOMENDACAO)

    def executa(self, ref="rec"):
        return self.cli.resolver_referencias({
            "contract_id": "liceu.opera.execution", "contract_version": ativa("liceu.opera.execution"),
            "event_id": "e", "causation_id": "aut", "scale": "LOCAL",
            "payload": {"execution_status": "CREATED", "authorized_subject_ref": ref, "authorized_subject_hash": H,
                        "work_items": [{"work_item_id": "w", "description": "d"}]}})

    def test_a_recomendacao_resolve(self):
        o = self.executa()
        self.assertEqual(o.resolvidas["authorized_subject_ref"].producer, "liceu.john")
        self.assertEqual((sorted(o.resolvidas), o.descobertas), (["authorized_subject_ref", "causation_id"], ()))

    def test_sujeito_inexistente_com_autorizacao_valida(self):
        self.recusa(sdk.ReferenciaError, "lineage_reference_not_found:authorized_subject_ref:nada", self.executa, "nada")

    def test_a_autorizacao_nao_e_o_sujeito(self):
        self.recusa(sdk.ReferenciaError, "lineage_reference_mismatch:authorized_subject_ref:aut:"
                    "found=anchor.authorization.granted@liceu.anchor:"
                    "expected=john.recommendation.generated@liceu.john", self.executa, "aut")

    def test_produtor_errado(self):
        self.fato("rec", (RECOMENDACAO[0], "liceu.cefeida"))
        self.recusa(sdk.ReferenciaError, "lineage_reference_mismatch:authorized_subject_ref:rec", self.executa)

    def test_chave_de_linha_nao_e_referencia(self):
        """O CORE devolve o fato certo, e mesmo assim a chave de linha nao o identifica."""
        self.recusa(sdk.ReadError, "devolveu 'rec' para a referencia 'linha-rec'", self.executa, "linha-rec")

    def test_produtor_errado_recusa_pelas_duas_chaves(self):
        self.fato("rec", (RECOMENDACAO[0], "liceu.cefeida"))
        self.recusa(sdk.ReferenciaError, "lineage_reference_mismatch:authorized_subject_ref:rec", self.executa)
        self.recusa(sdk.ReadError, "linha-rec", self.executa, "linha-rec")

    def test_fato_sem_event_id_nao_ganha_a_referencia_como_identidade(self):
        for ref in ("rec", "linha-rec"):
            for vazio in (None, ""):
                with self.subTest(ref=ref, event_id=vazio):
                    self.fatos["rec"]["event_id"] = vazio
                    self.recusa(sdk.ReadError, f"para a referencia '{ref}'", self.executa, ref)

    def test_event_id_resolve_tambem_quando_e_igual_a_chave_de_linha(self):
        self.fato("rec", RECOMENDACAO, linha="rec")
        self.assertEqual(self.executa().resolvidas["authorized_subject_ref"].event_id, "rec")


class ChaveDeLinha(Base):
    """A regra e do resolvedor: vale para a causa e para a evidencia, nao so para o elo 5."""

    def test_na_causa_e_na_evidencia(self):
        self.recusa(sdk.ReadError, "linha-estado", self.publica, causa="linha-estado")
        self.recusa(sdk.ReadError, "linha-evid", self.publica, evidence_refs=["linha-evid"])


class Declaracao(Base):
    """6: declaracao malformada e ERRO, nunca "nada a conferir"."""

    def test_6_malformada(self):
        ct = self.registro["contracts"]["liceu.john.recommendation"][ativa("liceu.john.recommendation")]
        bom = copy.deepcopy(ct)
        alvo = [{"event_type": "x", "producer": "y"}]
        for chave, ruins in (
                ("causation_must_resolve_to", ([], None, {}, ["x"], [{"event_type": "x"}], [{"event_type": "", "producer": "y"}])),
                ("resolvable_refs", ([], None, {}, ["x"], [{"must_resolve_to": alvo}], [{"path": "", "must_resolve_to": alvo}],
                                     [{"path": "evidence_refs"}], [{"path": "evidence_refs", "must_resolve_to": []}]))):
            for ruim in ruins:
                with self.subTest(chave=chave, ruim=ruim):
                    ct.clear()
                    ct.update(copy.deepcopy(bom), **{chave: ruim})
                    self.recusa(sdk.ContractError, chave, self.publica)

    def test_sem_declaracao_a_causa_ainda_tem_de_existir(self):
        ct = self.registro["contracts"]["liceu.john.recommendation"][ativa("liceu.john.recommendation")]
        del ct["causation_must_resolve_to"]
        self.assertIn("causation_id", self.publica(causa="evid").origens.resolvidas)
        self.posts.clear()
        self.recusa(sdk.ReferenciaError, "not_found:causation_id", self.publica, causa="nada")

    def test_contrato_desconhecido(self):
        self.recusa(sdk.ContractError, "nao existe", self.cli.resolver_referencias,
                    {"contract_id": "x", "contract_version": "1", "payload": {}})


class AoConsumir(Base):
    def gravado(self, **over):
        env = {"event_id": "r", "contract_id": "liceu.john.recommendation",
               "contract_version": ativa("liceu.john.recommendation"), "causation_id": "estado",
               "scale": "REGIONAL", "payload": JOHN, **over}
        self.fato("r", RECOMENDACAO, payload=env)

    def test_le_o_fato_e_as_origens_dele(self):
        self.gravado()
        env, o = self.cli.consumir("r")
        self.assertEqual((env["event_id"], sorted(o.resolvidas)), ("r", ["causation_id", "evidence_refs[0]"]))

    def test_fato_cuja_causa_nao_resolve_nao_e_consumido(self):
        self.gravado(causation_id="nada")
        self.recusa(sdk.ReferenciaError, "not_found:causation_id:nada", self.cli.consumir, "r")

    def test_fato_sem_a_causa_que_o_contrato_declara(self):
        self.gravado(causation_id=None)
        self.recusa(sdk.ConformanceError, "causation_id ausente", self.cli.consumir, "r")

    def test_o_que_falta_no_fato_e_obrigatorio_ou_descoberto_pelo_contrato(self):
        self.gravado(payload={k: v for k, v in JOHN.items() if k != "evidence_refs"})
        self.recusa(sdk.ConformanceError, "evidence_refs", self.cli.consumir, "r")

    def test_item_sem_envelope_nao_e_lido_como_fato(self):
        for ruim in (None, {}, JOHN):
            with self.subTest(payload=ruim):
                self.fato("r", RECOMENDACAO, payload=ruim)
                self.recusa(sdk.ReadError, "envelope gravado", self.cli.consumir, "r")


if __name__ == "__main__":
    unittest.main()
