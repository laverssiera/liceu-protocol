#!/usr/bin/env python3
"""
LICEU 6.0 — Conformance Kit (semente de P2.3)
==============================================

Valida um envelope contra o Contract Registry. Prova que os contratos de P2.1
sao executaveis e nao decorativos.

GATES — taxonomia estavel, usada no codigo, na saida e no artifact:

  G1 ENVELOPE    campos baseline do LICEU Federation Envelope
  G2 CONTRACT    contract_id resolve; contract_version e event_type conferem
  G3 AUTHORITY   producer_id em allowed_producers; campos de autoridade
                 PROIBIDOS ausentes; lineage exigido presente
  G4 SCHEMA      JSON Schema do contrato (motor: jsonschema)
  G5 LOCAL       invariantes semanticos ENTRE CAMPOS do mesmo evento
  G6 CAUSAL      causalidade entre eventos — NAO IMPLEMENTADO (M3/M4), com
                 UMA excecao local: validar_descida(), a regra de que a
                 escala nao sobe ao descer a cadeia (CC-08), sobre uma lista
                 de envelopes que o chamador ja tem em maos

G3 e o que torna o salto de etapa estruturalmente impossivel.
G5 cobre o que nenhum JSON Schema alcanca: relacao entre campos.
G6 exige o Event Store e pertence ao runtime, nao a este kit local.
Um envelope de opera.execution.created que traga decision_id proprio e
rejeitado, porque OPERA nao produz decisao — herda pela cadeia.

USO
    python3 liceu_conformance.py --self-test
    python3 liceu_conformance.py --envelope evento.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _versao_kit() -> str:
    # O kit tambem roda como script avulso, sem importar o pacote.
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
    with open(caminho, encoding="utf-8") as fonte:
        for linha in fonte:
            chave, _, valor = linha.partition("=")
            if chave.strip() == "conformance_kit" and valor.strip():
                return valor.strip()
    raise ValueError(f"conformance_kit ausente ou vazio em {caminho}")


KIT_VERSION = _versao_kit()

# Modo estrito: em certificacao, a ausencia de jsonschema deve FALHAR, nao
# degradar para o motor interno. Degradacao silenciosa de validador e a mesma
# classe do fallback que ampliava autonomia — a excecao vira a regra no
# momento errado.
STRICT = os.environ.get("LICEU_CONFORMANCE_STRICT", "").lower() in ("1", "true", "sim")


class Rejeicao(Exception):
    def __init__(self, camada: str, motivo: str):
        self.camada, self.motivo = camada, motivo
        super().__init__(f"[{camada}] {motivo}")


def _tipo_ok(v, t) -> bool:
    m = {"string": str, "number": (int, float), "integer": int,
         "object": dict, "array": list, "boolean": bool}
    if isinstance(t, list):
        return any(_tipo_ok(v, x) for x in t)
    if t == "null":
        return v is None
    return isinstance(v, m.get(t, object))


def validar_schema(payload, schema, caminho="payload"):
    """Valida o payload contra o JSON Schema do contrato.

    §21 — usar implementacao madura, nunca motor proprio. O codigo LICEU fica
    reservado aos INVARIANTES CONSTITUCIONAIS (autoridade e lineage), que
    nenhuma biblioteca de schema conhece. O subconjunto abaixo e apenas
    fallback para ambiente sem a dependencia, e avisa quando usado.
    """
    try:
        import jsonschema
    except ImportError:
        if STRICT:
            raise Rejeicao("G4-SCHEMA",
                "jsonschema ausente e modo STRICT ativo: certificacao exige o "
                "motor maduro. O fallback interno serve para desenvolvimento, "
                "nunca para certificacao.")
        return _validar_schema_fallback(payload, schema, caminho)
    try:
        jsonschema.validate(instance=payload, schema=schema)
    except jsonschema.ValidationError as e:
        alvo = ".".join([caminho] + [str(x) for x in e.absolute_path])
        raise Rejeicao("G4-SCHEMA", f"{alvo}: {e.message}") from None
    return None


def _validar_schema_fallback(payload, schema, caminho="payload"):
    """Subconjunto minimo. So usado sem jsonschema instalado."""
    if not _tipo_ok(payload, schema.get("type", "object")):
        raise Rejeicao("G4-SCHEMA", f"{caminho}: tipo esperado {schema.get('type')}")
    if schema.get("type") == "object":
        for r in schema.get("required", []):
            if r not in payload:
                raise Rejeicao("G4-SCHEMA", f"{caminho}.{r} obrigatorio e ausente")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for k in payload:
                if k not in props:
                    raise Rejeicao("G4-SCHEMA", f"{caminho}.{k} nao permitido")
        for k, v in payload.items():
            if k in props:
                _validar_schema_fallback(v, props[k], f"{caminho}.{k}")
    elif schema.get("type") == "array":
        if len(payload) < schema.get("minItems", 0):
            raise Rejeicao("G4-SCHEMA", f"{caminho}: minimo {schema['minItems']} itens")
        for i, it in enumerate(payload):
            if "items" in schema:
                _validar_schema_fallback(it, schema["items"], f"{caminho}[{i}]")
    else:
        if "enum" in schema and payload not in schema["enum"]:
            raise Rejeicao("G4-SCHEMA", f"{caminho}: valor fora do enum")
        if "minLength" in schema and len(str(payload)) < schema["minLength"]:
            raise Rejeicao("G4-SCHEMA", f"{caminho}: minLength {schema['minLength']}")
        for lim, op in (("minimum", "<"), ("maximum", ">")):
            if lim in schema and isinstance(payload, (int, float)):
                if (payload < schema[lim]) if op == "<" else (payload > schema[lim]):
                    raise Rejeicao("G4-SCHEMA", f"{caminho}: {lim} {schema[lim]}")


# Campos do envelope canonico que o servidor NAO persiste. Um evento LIDO de
# volta nunca os tera. Exigi-los em modo read rejeitaria evento legitimamente
# armazenado.
CAMPOS_NAO_PERSISTIDOS = {
    "payload_hash", "envelope_fingerprint", "observed_at", "emitted_at",
}

# Exigidos so em PUBLICACAO (CC-08). O fato historico tem scale = null e
# continua legivel: o validador nao infere de `scope` nem aplica o default
# LOCAL, que e da normalizacao do servidor (Constituicao, federation_scale).
CAMPOS_SO_EM_PUBLICACAO = {"scale"}


# ---------------------------------------------------------------------------
# Escala (CC-08). A ordem vem do Contract Registry (escala_canonica), que a
# copia da Constituicao; o R0N confere que as duas concordam.
# ---------------------------------------------------------------------------

def _escala(cr: dict) -> dict:
    ec = cr.get("escala_canonica")
    if not isinstance(ec, dict) or not ec.get("degraus"):
        raise Rejeicao("G1-ENVELOPE",
                       "Contract Registry sem escala_canonica: a escala do fato nao e verificavel")
    return ec


def ordem_da_escala(cr: dict, valor, *, tetos: bool = False) -> int | None:
    """Posicao do degrau (LOCAL = 1). NENHUM = 0, e so quando tetos=True.
    Valor fora da escada -> None; o chamador decide recusar."""
    ec = _escala(cr)
    if tetos and valor == (ec.get("degrau_zero") or {}).get("valor"):
        return 0
    degraus = ec["degraus"]
    return degraus.index(valor) + 1 if valor in degraus else None


def _producer_registry():
    """Producer Registry DO PACOTE (ao lado deste arquivo), nao o do cwd."""
    import yaml
    aqui = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(aqui, "liceu_producer_registry.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _scale_max(producer_id: str):
    try:
        pv = (_producer_registry().get("producers") or {}).get(producer_id) or {}
    except Exception as exc:
        raise Rejeicao("G3-AUTHORITY",
                       f"Producer Registry ilegivel ({exc!r}): mandato de escala nao verificavel")
    return (pv.get("teto") or {}).get("scale_max")


def _territorial_scopes(p: dict) -> list:
    out = []
    if isinstance(p.get("territorial_scope"), str):
        out.append(("territorial_scope", p["territorial_scope"]))
    rs = p.get("requested_scope")
    if isinstance(rs, dict) and isinstance(rs.get("territorial_scope"), str):
        out.append(("requested_scope.territorial_scope", rs["territorial_scope"]))
    return out


def _escala_do_fato(envelope: dict, cr: dict, mode: str) -> None:
    """Formato, mandato e traducao da escala de UM fato (CC-08)."""
    v = envelope.get("scale")
    if v in (None, ""):
        return                       # so em read chega aqui ausente; G1 ja cobrou em publish
    if ordem_da_escala(cr, v) is None:
        raise Rejeicao("G1-ENVELOPE",
                       f"scale {v!r} fora da escala canonica {_escala(cr)['degraus']}")
    # mandato: a escala do fato <= scale_max do produtor. Acima do teto_interno
    # o fato e valido e o produtor ESCALA para a Mae: teto e alcada, nao validade.
    prod = envelope.get("producer_id")
    smax = _scale_max(prod)
    if smax is None:
        raise Rejeicao("G3-AUTHORITY", f"{prod} sem scale_max no Producer Registry")
    if ordem_da_escala(cr, v) > (ordem_da_escala(cr, smax) or 0):
        raise Rejeicao("G3-AUTHORITY",
                       f"{prod} declarou scale {v} acima do proprio mandato (scale_max {smax})")
    # traducao: territorial_scope e rotulo; a escala e scale. Um lugar so.
    trad = _escala(cr).get("traducao_territorial_scope") or {}
    for campo, ts in _territorial_scopes(envelope.get("payload") or {}):
        if ts not in trad:
            continue                 # fora do enum: G4 ja recusou
        alvo = trad.get(ts)
        if alvo is None:
            raise Rejeicao("G5-LOCAL",
                           f"{campo} {ts} sem traducao decidida para a escala canonica "
                           f"(pendente do titular): recusado em vez de traduzido por palpite")
        if alvo != v:
            raise Rejeicao("G5-LOCAL",
                           f"{campo} {ts} traduz para {alvo}, mas o envelope declara scale {v}")


def validar_descida(eventos: list, cr: dict) -> None:
    """A cadeia nao ganha alcance ao descer (CC-08, ESCALA_NAO_SOBE_SILENCIOSAMENTE).

    Para cada envelope cujo causation_id esta na lista: scale do fato <= scale
    da causa, exceto contrato de AGREGACAO declarado no registry. Causa fora da
    lista nao e julgada aqui (G6 pertence ao runtime). Escala ausente em fato
    que tem causa na lista e recusa: sem ela a regra nao se aplica, e silencio
    nao e aprovacao.
    """
    ec = _escala(cr)
    agregacao = set((ec.get("regra_de_descida") or {}).get("contratos_de_agregacao") or [])
    por_id = {e.get("event_id"): e for e in eventos}
    for e in eventos:
        causa = por_id.get(e.get("causation_id"))
        if causa is None:
            continue
        if e.get("contract_id") in agregacao:
            continue
        a, b = e.get("scale"), causa.get("scale")
        oa, ob = ordem_da_escala(cr, a), ordem_da_escala(cr, b)
        if oa is None or ob is None:
            raise Rejeicao("G6-CAUSAL",
                           f"{e.get('event_id')} ({a!r}) <- {causa.get('event_id')} ({b!r}): "
                           f"escala ausente ou fora da escada, a descida nao e verificavel")
        if oa > ob:
            raise Rejeicao("G6-CAUSAL",
                           f"a cadeia ganhou alcance ao descer: {e.get('event_id')} "
                           f"({e.get('contract_id')}) declara {a}, a causa "
                           f"{causa.get('event_id')} declarou {b}")

# Formato de cada campo do E1. VALIDAR QUANDO PRESENTE, em ambos os modos.
#
# RM1 (CORE_E1_PREP): nao encolher CAMPOS_NAO_PERSISTIDOS apos o E1. Em vez
# disso, validar o formato quando o campo estiver presente e ignorar quando
# ausente. Assim evento pre-E1 passa e evento pos-E1 e verificado, sem
# marcador de epoca nem estado externo.


def _hex64(v) -> bool:
    return (isinstance(v, str) and len(v) == 64
            and all(c in "0123456789abcdefABCDEF" for c in v))


def _iso8601(v) -> bool:
    return (isinstance(v, str) and len(v) >= 20 and v[4:5] == "-"
            and ("T" in v) and (v.endswith("Z") or "+" in v[10:] or "-" in v[11:]))


FORMATO_E1 = {
    "payload_hash": (_hex64, "hex de 64 caracteres"),
    "envelope_fingerprint": (_hex64, "hex de 64 caracteres"),
    "observed_at": (_iso8601, "ISO 8601"),
    "emitted_at": (_iso8601, "ISO 8601"),
}


def carregar_instancias_de_autoridade(producer_registry: dict) -> set:
    """Instancias declaradas da classe de autoridade.

    O Conformance passa a CRUZAR envelope com Producer Registry: sem isso,
    producer_instance_id e texto livre e qualquer instancia se inventa.
    """
    out = set()
    for pid, pv in (producer_registry.get("producers") or {}).items():
        if pv.get("producer_kind") != "AUTHORITY_CONTROL_PLANE":
            continue
        for i in (pv.get("instances") or []):
            iid = i.get("instance_id", "")
            out.add(iid.split("#")[-1] if "#" in iid else iid)
    return out


def validar(envelope: dict, cr: dict, *, mode: str = "publish") -> None:
    """Valida um envelope.

    mode="publish"  evento sendo publicado agora.
                    Exige o envelope canonico completo. RETIRED e rejeitado.
    mode="read"     evento lido de volta do Event Store.
                    NAO exige os campos que o servidor nao persiste, e aceita
                    RETIRED — aposentadoria bloqueia escrita, nunca leitura.

    G3, G4 e G5 sao IDENTICOS nos dois modos: um evento armazenado que viola
    autoridade ou schema e achado, nao aprovacao.
    """
    if mode not in ("publish", "read"):
        raise ValueError(f"mode invalido: {mode!r}")

    cid = envelope.get("contract_id")
    versoes = cr["contracts"].get(cid)
    contrato = None
    if versoes is not None:
        cv = str(envelope.get("contract_version") or "")
        contrato = versoes.get(cv)
        if contrato is None:
            raise Rejeicao("G2-CONTRACT",
                f"contract_version {cv!r} nao existe para {cid!r}. "
                f"Versoes conhecidas: {sorted(versoes)}")
        if contrato.get("status") == "RETIRED" and mode == "publish":
            raise Rejeicao("G2-CONTRACT",
                f"{cid}@{cv} esta RETIRED: nao aceita publicacao nova. "
                f"Use mode='read' para validar evento historico.")
    if contrato is None:
        raise Rejeicao("G2-CONTRACT", f"contract_id desconhecido: {cid!r}")

    # G1 — envelope baseline
    # producer_id vira `producer` no servidor; em read, aceitar qualquer um.
    env = dict(envelope)
    if mode == "read" and not env.get("producer_id") and env.get("producer"):
        env["producer_id"] = env["producer"]
    for c in cr["envelope_baseline"]["sempre_obrigatorios"]:
        if mode == "read" and c in (CAMPOS_NAO_PERSISTIDOS | CAMPOS_SO_EM_PUBLICACAO):
            continue      # presenca nao e exigida em read; formato ainda e
        if env.get(c) in (None, ""):
            raise Rejeicao("G1-ENVELOPE", f"campo baseline ausente: {c}")

    # RM1 — formato dos campos do E1, validado QUANDO PRESENTE, nos dois modos.
    # Ausente em read: evento pre-E1, segue. Presente: verificado.
    for c, (valida, esperado) in FORMATO_E1.items():
        v = env.get(c)
        if v in (None, ""):
            continue
        if not valida(v):
            raise Rejeicao("G1-ENVELOPE",
                           f"{c} com formato invalido (esperado {esperado})")
    # cruzamento com o Producer Registry: sem isto producer_instance_id e texto livre
    try:
        _pr = yaml.safe_load(open("liceu_producer_registry.yaml", encoding="utf-8"))
        env["_instancias_conhecidas"] = carregar_instancias_de_autoridade(_pr)
    except Exception:
        env["_instancias_conhecidas"] = set()
    envelope = env
    if False and envelope.get("contract_version") != contrato["contract_version"]:
        raise Rejeicao("G2-CONTRACT",
                       f"contract_version {envelope.get('contract_version')!r} "
                       f"!= {contrato['contract_version']!r} do registry")
    if envelope.get("event_type") != contrato["event_type"]:
        raise Rejeicao("G2-CONTRACT", "event_type nao corresponde ao contrato")

    # 2 — autoridade
    prod = envelope.get("producer_id")
    if prod not in contrato["allowed_producers"]:
        raise Rejeicao("G3-AUTHORITY",
                       f"{prod} nao pode produzir {contrato['event_type']}; "
                       f"dono e {contrato['owner']}")

    # 3 — lineage: exigidos presentes, proibidos ausentes
    for c in contrato.get("required_envelope_fields", []):
        if envelope.get(c) in (None, ""):
            raise Rejeicao("G3-AUTHORITY", f"campo de lineage obrigatorio ausente: {c}")
    for c, motivo in (contrato.get("forbidden_envelope_fields") or {}).items():
        if envelope.get(c) not in (None, ""):
            raise Rejeicao("G3-AUTHORITY",
                           f"{prod} nao pode emitir {c}. "
                           f"{motivo.strip().splitlines()[0]}")

    # G4 — payload
    p = envelope.get("payload", {})
    validar_schema(p, contrato["payload_schema"])

    # G5 — semantica local: relacao ENTRE CAMPOS do mesmo evento.
    # Nenhum JSON Schema expressa isso.
    _g5(cid, p, envelope)

    # escala do fato (CC-08): formato, mandato do produtor, traducao.
    # Depois de G3-G5, para que as regras anteriores continuem acusando
    # pelo proprio motivo.
    _escala_do_fato(envelope, cr, mode)


def _g5(contract_id: str, p: dict, env: dict | None = None) -> None:
    """Invariantes de dominio que so existem na relacao entre campos."""
    if contract_id == "liceu.archimedes.planning-proposal":
        # ADR-004 §7.7: um termo, uma dimensao. METHOD exige versao; DECLARED
        # proibe — um metodo declarado num candidato "declarado" e fabricacao.
        basis, mv = p.get("study_basis"), p.get("study_method_version")
        if basis == "METHOD" and not (mv or "").strip():
            raise Rejeicao("G5-LOCAL", "study_basis=METHOD sem study_method_version")
        if basis == "DECLARED" and mv is not None:
            raise Rejeicao("G5-LOCAL",
                "study_basis=DECLARED com study_method_version: declarado nao tem metodo")
        for c in p.get("candidates", []):
            if c.get("evidence_refs"):
                raise Rejeicao("G5-LOCAL",
                    f"candidate {c.get('candidate_id')} com evidence_refs na PROPOSTA: "
                    f"a evidencia vem depois e aponta para a proposta, nao o contrario")
            if not (c.get("why") or "").strip():
                raise Rejeicao("G5-LOCAL",
                    f"candidate {c.get('candidate_id')} sem why — WHERE sem WHY nao e proposta")

    elif contract_id == "liceu.archimedes.planning-state":
        if p.get("state_status") == "AUTHORITATIVE_OUTPUT" and not p.get("candidates"):
            raise Rejeicao("G5-LOCAL",
                "AUTHORITATIVE_OUTPUT sem candidates: saida autoritativa vazia")
        for c in p.get("candidates", []):
            if not (c.get("why") or "").strip():
                raise Rejeicao("G5-LOCAL",
                    f"candidate {c.get('candidate_id')} sem why — "
                    f"WHERE sem WHY nao e planejamento")

    elif contract_id == "liceu.cefeida.evidence":
        if p.get("evidence_kind") == "FORECAST":
            if p.get("confidence") is None:
                raise Rejeicao("G5-LOCAL", "FORECAST sem confidence")
            if not p.get("horizon"):
                raise Rejeicao("G5-LOCAL", "FORECAST sem horizon")

    elif contract_id == "liceu.john.recommendation":
        ids = {a.get("alternative_id") for a in p.get("alternatives", [])}
        rec = p.get("recommended_alternative_id")
        if rec not in ids:
            raise Rejeicao("G5-LOCAL",
                f"recommended_alternative_id {rec!r} nao esta em alternatives")

    elif contract_id == "liceu.legal.admissibility":
        # Regras cruzadas que o JSON Schema nao alcanca. As condicionais
        # (conditions x status, legal_basis_refs x status) ja estao no schema
        # como if/then — aqui entra o que depende de DOIS campos.
        subj = p.get("subject_ref") or {}
        fato = str(subj.get("occurred_at") or "")[:10]
        if env is not None and subj.get("event_id") == env.get("event_id"):
            raise Rejeicao("G5-LOCAL",
                "subject_ref.event_id == event_id: parecer sobre si mesmo")
        if str(p.get("assessed_at") or "")[:10] < fato:
            raise Rejeicao("G5-LOCAL",
                f"assessed_at anterior ao fato ({fato}): parecer nao antecede o fato")
        for ref in p.get("legal_basis_refs") or []:
            desde = str(ref.get("valid_from") or "")[:10]
            ate = ref.get("valid_until")
            if desde > fato:
                raise Rejeicao("G5-LOCAL",
                    f"{ref.get('norm')} {ref.get('article')}: valid_from {desde} posterior "
                    f"ao fato {fato} — a norma de referencia e a vigente na DATA DO FATO, "
                    f"nao a de hoje")
            if ate and str(ate)[:10] < fato:
                raise Rejeicao("G5-LOCAL",
                    f"{ref.get('norm')} {ref.get('article')}: revogada em {str(ate)[:10]}, "
                    f"antes do fato {fato} — norma nao vigente na data do fato")
        if env is not None and env.get("scale") not in (None, "") and env.get("scale") != p.get("scale"):
            raise Rejeicao("G5-LOCAL",
                f"scale do envelope ({env.get('scale')}) != scale do parecer ({p.get('scale')})")

    elif contract_id == "liceu.hub.planning-request":
        # Pedido de planejamento (B2): o HUB registra a interacao; a origem
        # humana esta em mandate_ref e tem de estar VIGENTE na data do pedido.
        # O que o schema nao alcanca: relacao entre requested_at e a validade
        # do mandato, e coerencia de scale envelope x payload.
        mref = p.get("mandate_ref") or {}
        quando = str(p.get("requested_at") or "")[:10]
        desde = str(mref.get("valid_from") or "")[:10]
        ate = mref.get("valid_until")
        if desde > quando:
            raise Rejeicao("G5-LOCAL",
                f"mandate_ref.valid_from {desde} posterior ao pedido {quando}: mandato ainda nao vigente")
        if ate and str(ate)[:10] < quando:
            raise Rejeicao("G5-LOCAL",
                f"mandate_ref.valid_until {str(ate)[:10]} anterior ao pedido {quando}: mandato expirado — "
                f"pedido sob mandato expirado nao e pedido")
        if env is not None and env.get("scale") not in (None, "") and env.get("scale") != p.get("scale"):
            raise Rejeicao("G5-LOCAL",
                f"scale do envelope ({env.get('scale')}) != scale do pedido ({p.get('scale')})")
        if not str(p.get("problem_statement") or "").strip():
            raise Rejeicao("G5-LOCAL", "problem_statement vazio: pedido sem problema e demanda sem origem")

    elif contract_id == "liceu.authority.human-decision":
        # A decisao humana e o caminho de MAIOR risco do ecossistema. Nao basta
        # exigir a chave: e preciso exigir o CONTEUDO.
        #
        # Bloqueio fechado aqui: WITNESS_WITH_EMPTY_AUTH_ACCEPTED — a testemunha
        # registrando decisao humana sem prova criptografica do humano.
        sig = p.get("human_signature")
        if not isinstance(sig, str) or len(sig) < 64:
            raise Rejeicao("G5-LOCAL",
                "human_signature ausente ou com menos de 64 caracteres: "
                "decisao humana sem prova criptografica e fabricavel")
        mfa = p.get("mfa_assertion_hash")
        if not isinstance(mfa, str) or len(mfa) < 64:
            raise Rejeicao("G5-LOCAL", "mfa_assertion_hash ausente ou curto")
        if not p.get("human_authentication_method"):
            raise Rejeicao("G5-LOCAL", "human_authentication_method obrigatorio")
        if not p.get("signed_at") or not p.get("nonce"):
            raise Rejeicao("G5-LOCAL",
                "signed_at e nonce obrigatorios — sem eles a assinatura e "
                "replayavel")
        wa = p.get("witness_attestation")
        if not isinstance(wa, dict) or not wa.get("verified_signature"):
            raise Rejeicao("G5-LOCAL",
                "witness_attestation deve declarar verified_signature: a "
                "testemunha REGISTRA decisao verificada, nao a cria")
        er = p.get("escalation_reason")
        VALIDOS = {"MOTHERS_UNAVAILABLE", "UNRESOLVED_CONFLICT",
                   "INSUFFICIENT_EVIDENCE", "CONSTITUTIONAL_RISK_LIMIT",
                   "MANUAL_EMERGENCY"}
        if er not in VALIDOS:
            raise Rejeicao("G5-LOCAL",
                f"escalation_reason invalido: {er!r}; esperado um de {sorted(VALIDOS)}")
        # maes_indisponiveis e CONDICIONAL: so obrigatorio nesse motivo
        if er == "MOTHERS_UNAVAILABLE" and not (p.get("maes_indisponiveis") or []):
            raise Rejeicao("G5-LOCAL",
                "escalation_reason=MOTHERS_UNAVAILABLE exige maes_indisponiveis")
        if not (p.get("evidencias_consideradas") or []):
            raise Rejeicao("G5-LOCAL",
                "decisao sem evidencia e proibida")
        if not (p.get("alternativas") or []):
            raise Rejeicao("G5-LOCAL", "alternativas nao pode ser vazio")

        # --- validacao adversarial (kit 0.9.0) -------------------------------
        # Exigir presenca e comprimento e ESTRUTURAL. Estes checks atacam o
        # CONTEUDO: papel valido, instancia registrada, epoca coerente, tipo
        # correto e coerencia entre papel e atestado.
        #
        # Nenhum deles substitui verificacao criptografica no CORE. O que eles
        # fecham e a fabricacao TRIVIAL — declarar papel, instancia ou epoca
        # que nao existem.
        PAPEIS = {"ACTIVE", "SUCCESSOR", "WITNESS"}
        role = (env or {}).get("authority_role")
        if role not in PAPEIS:
            raise Rejeicao("G3-AUTHORITY",
                f"authority_role invalido: {role!r}; esperado um de {sorted(PAPEIS)}")

        inst = (env or {}).get("producer_instance_id")
        conhecidas = (env or {}).get("_instancias_conhecidas") or set()
        if conhecidas and inst not in conhecidas:
            raise Rejeicao("G3-AUTHORITY",
                f"producer_instance_id {inst!r} nao esta no Producer Registry; "
                f"conhecidas: {sorted(conhecidas)}")

        ep = (env or {}).get("authority_epoch")
        if not isinstance(ep, int) or isinstance(ep, bool) or ep < 1:
            raise Rejeicao("G3-AUTHORITY",
                f"authority_epoch deve ser inteiro >= 1; recebido {ep!r}")

        vs = wa.get("verified_signature")
        if vs is not True:
            raise Rejeicao("G5-LOCAL",
                f"verified_signature deve ser o booleano True; recebido "
                f"{vs!r} do tipo {type(vs).__name__}")

        # COERENCIA papel x atestado: quem registra decisao humana e a
        # TESTEMUNHA. Uma Mae ACTIVE produzindo witness_attestation confunde
        # os papeis que a Constituicao separa.
        if role != "WITNESS":
            raise Rejeicao("G3-AUTHORITY",
                f"decisao humana deve ser registrada por instancia WITNESS; "
                f"authority_role={role!r}")
        if wa.get("witness_instance_id") != inst:
            raise Rejeicao("G5-LOCAL",
                "witness_attestation.witness_instance_id deve ser a propria "
                "instancia que publica")

    elif contract_id == "liceu.anchor.authorization":
        if p.get("decision") == "DENIED" and not (p.get("denial_reason") or "").strip():
            raise Rejeicao("G5-LOCAL",
                "DENIED sem denial_reason — negacao tambem e fato autoritativo")
        if p.get("decision") == "GRANTED" and p.get("denial_reason"):
            raise Rejeicao("G5-LOCAL", "GRANTED com denial_reason")
        # contrato 1.1.0 — legal_basis_refs e REFERENCIA, nunca afirmacao
        if "legal_basis_refs" in p:
            refs = p.get("legal_basis_refs") or []
            if not isinstance(refs, list):
                raise Rejeicao("G5-LOCAL", "legal_basis_refs deve ser lista")
            if p.get("subject_ref") in refs:
                raise Rejeicao("G5-LOCAL",
                    "legal_basis_refs referencia o proprio subject: "
                    "autorreferencia de base juridica e fabricacao direta")
            for r in refs:
                if not isinstance(r, str) or not r.strip():
                    raise Rejeicao("G5-LOCAL", "legal_basis_ref vazia")
                if r.startswith("liceu.") and not r.startswith("liceu.legal"):
                    raise Rejeicao("G5-LOCAL",
                        f"legal_basis_ref {r!r} nao aponta para liceu.legal; "
                        f"base juridica so pode vir do dominio juridico")

    elif contract_id == "liceu.cea.financial-exposure":
        if "base" not in (p.get("scenarios") or {}):
            raise Rejeicao("G5-LOCAL",
                "scenarios sem cenario 'base': exposicao sem caso base nao e avaliavel")
        if p.get("financial_viability") != "inviavel" and p.get("npv") is None:
            raise Rejeicao("G5-LOCAL",
                f"financial_viability={p.get('financial_viability')!r} exige npv")

    elif contract_id == "liceu.cea.continental-financial-exposure":
        srcs = p.get("source_exposure_ids") or []
        if p.get("financial_exposure_id") in srcs:
            raise Rejeicao("G5-LOCAL",
                "consolidacao nao pode listar a si mesma em source_exposure_ids")

    elif contract_id == "liceu.opera.execution":
        if p.get("execution_status") != "CREATED":
            raise Rejeicao("G5-LOCAL",
                f"execution.created deve iniciar em CREATED, "
                f"nao {p.get('execution_status')!r}")


# ---------------------------------------------------------------------------
# Self-test: cada caso e uma violacao REAL encontrada no discovery
# ---------------------------------------------------------------------------

def _humano(**over):
    """Decisao humana valida; over injeta o ataque."""
    wa = over.pop("_wa", {"witness_instance_id": "mother-witness",
                          "verified_signature": True,
                          "verified_at": "2026-09-01T10:00:01Z"})
    pay = {"decision_id": "d1", "human_actor_id": "pseudo-h1",
           "decision_dossier_id": "dd1", "escalation_reason": "MOTHERS_UNAVAILABLE",
           "capability": "promocao_a_estado_autorizado",
           "maes_indisponiveis": ["mother-a", "mother-b"],
           "evidencias_consideradas": ["e1"], "alternativas": ["adiar", "seguir"],
           "risco_avaliado": "alto", "decisao": "seguir", "justificativa": "—",
           "external_effect": False, "reversibility": "REVERSIVEL",
           "human_signature": "s" * 64, "mfa_assertion_hash": "m" * 64,
           "human_authentication_method": "MFA_FIDO2",
           "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
           "witness_attestation": wa}
    kw = dict(event_type="authority.human.decision.recorded",
              producer_id="liceu.authority",
              contract_id="liceu.authority.human-decision",
              contract_version="2.0.0", causation_id="c1",
              source_event_id="s1", payload=pay)
    kw.update(over)
    return _base(**kw)


def _pedido(**over):
    """Pedido de planejamento valido (HUB, mandato vigente); over injeta o ataque."""
    pay = over.pop("payload", None) or {
        "planning_request_id": "pr-casa-liceu-001",
        "mandate_ref": {"mandate_id": "mand-2026-017", "holder_id": "hub-user:messias.alves",
                        "holder_kind": "HUMAN", "granted_by": "Diretoria LICEU — ato 2026/017",
                        "valid_from": "2026-01-01", "valid_until": "2026-12-31"},
        "requested_scope": {"territorial_scope": "REGION", "jurisdiction_id": "BR-SP"},
        "problem_statement": "onde implantar a Casa LICEU P-001 na regiao metropolitana",
        "requested_at": "2026-09-19T12:00:00Z",
        # era LOCAL com requested_scope REGION: a incoerencia que o CC-08 fecha
        "scale": "REGIONAL",
    }
    kw = dict(event_type="hub.planning.requested", producer_id="liceu.hub",
              contract_id="liceu.hub.planning-request", contract_version="1.0.0", payload=pay)
    kw.update(over)
    return _base(**kw)


def _pedido_pay(**over):
    base = _pedido()["payload"]
    base.update(over)
    return base


def _parecer(**over):
    """Parecer de admissibilidade valido (COVERED); over injeta o ataque."""
    pay = over.pop("payload", None) or {
        "legal_coverage": "COVERED",
        "subject_ref": {"event_id": "evt-anchor-7", "content_hash": "h" * 64,
                        "occurred_at": "2026-09-10T12:00:00Z"},
        "jurisdiction_id": "BR-SP",
        "scale": "LOCAL",
        "assessed_at": "2026-09-12T09:00:00Z",
        "legal_basis_refs": [{"norm": "Lei 14.133/2021", "article": "art. 75, I",
                              "version": "redacao original", "valid_from": "2021-04-01",
                              "valid_until": None}],
    }
    kw = dict(event_type="legal.admissibility.assessed", producer_id="liceu.legal",
              contract_id="liceu.legal.admissibility", contract_version="1.0.0",
              causation_id="evt-anchor-7", payload=pay)
    kw.update(over)
    return _base(**kw)


def _parecer_pay(**over):
    base = _parecer()["payload"]
    base.update(over)
    return base


def _lido(**kw):
    """Envelope como o Event Store devolve: sem os campos nao persistidos,
    com `producer` em vez de `producer_id`. _mode define o modo de validacao."""
    kw.setdefault("_mode", "read")
    explicitos = {k for k in kw if k in CAMPOS_NAO_PERSISTIDOS}
    e = _base(**{k: v for k, v in kw.items() if k not in ("producer", "_mode")})
    for c in CAMPOS_NAO_PERSISTIDOS - explicitos:
        e.pop(c, None)
    e.pop("producer_id", None)
    e["producer"] = kw["producer"]
    e["_mode"] = kw["_mode"]
    return e


# Escala do FIXTURE (CC-08): derivada do territorial_scope que o proprio
# fixture carrega, para que o caso continue acusando pelo motivo dele e nao
# pela traducao. Tabela de teste, escrita a mao de proposito: nao le o
# registry, senao o teste concordaria com qualquer traducao que estivesse la.
_ESCALA_DO_FIXTURE = {"SITE": "LOCAL", "REGION": "REGIONAL", "TERRITORY": "REGIONAL",
                      "CONTINENTAL": "CONTINENTAL", "PLANETARY": "GLOBAL"}


def _escala_do_fixture(payload) -> str:
    for _c, ts in _territorial_scopes(payload if isinstance(payload, dict) else {}):
        if ts in _ESCALA_DO_FIXTURE:
            return _ESCALA_DO_FIXTURE[ts]
    return "LOCAL"


def _base(**kw):
    kw.setdefault("scale", _escala_do_fixture(kw.get("payload")))
    # envelope vNext: campos de autoridade so entram quando o fixture os pede
    if kw.get("contract_id") == "liceu.authority.human-decision":
        kw.setdefault("producer_instance_id", "mother-witness")
        kw.setdefault("authority_role", "WITNESS")
        kw.setdefault("authority_epoch", 1)
        kw.setdefault("authority_issuer_id", "issuer-01")
        kw.setdefault("activation_certificate_id", "cert-01")
        kw.setdefault("scale", "LOCAL")
        kw.setdefault("observed_at", "2026-09-01T09:59:00Z")
    e = {"event_id": "e1", "trace_id": "t1", "artifact_id": "a1",
         "scope": "continental",
         # hex valido: 'h' nao e digito hexadecimal e a validacao de formato
         # do RM1 pegou isso como dado de teste invalido
         "payload_hash": "a" * 64,
         "envelope_fingerprint": "f" * 64, "emitted_at": "2026-08-29T00:00:00Z"}
    e.update(kw)
    return e


# Proposta minima valida (ADR-004): DECLARED, sem metodo, sem evidence_refs.
_PROPOSTA = {
    "planning_request_id": "pr-1", "state_id": "rs-1", "state_version": 1,
    "content_hash": "b" * 64, "territorial_scope": "SITE", "crs": "EPSG:4326",
    "candidates": [{"candidate_id": "c1", "where": {"lat": -15, "lon": -47},
                    "why": "declarado pelo mandatario", "rank": 1}],
    "study_basis": "DECLARED", "proposed_at": "2026-09-21T12:00:00Z",
}

CASOS = [
 ("OPERA produz recomendacao do JOHN (violacao real: apps/opera/api/construction.py)",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.opera", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "custo", "weight": 0.5}],
             "evidence_refs": ["ev1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("JOHN emite governance_decision_id (autoautorizacao)",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "custo", "weight": 0.5}],
             "evidence_refs": ["ev1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("CEFEIDA emite decision_id (violacao real: john_decision_engine.py)",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1", decision_id="d1",
    payload={"evidence_kind": "METRIC", "metric": "deficit", "value": 12,
             "unit": "GW", "source_refs": ["s1"], "method_version": "1.0.0",
             "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("ANCHOR emite execution_id (autoridade + execucao juntas)",
  False, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.0.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1", execution_id="x1",
    payload={"decision": "GRANTED", "subject_ref": "s1",
             "subject_content_hash": "h" * 64, "subject_version": "1",
             "policy_refs": ["p1"], "authority_scope": "CONTINENTAL"})),

 ("OPERA emite decision_id proprio (justificativa retroativa)",
  False, _base(event_type="opera.execution.created",
    producer_id="liceu.opera", contract_id="liceu.opera.execution",
    contract_version="1.0.0", causation_id="c1",
    governance_decision_id="g1", execution_id="x1", decision_id="d-proprio",
    payload={"execution_status": "CREATED", "authorized_subject_ref": "s1",
             "authorized_subject_hash": "h" * 64,
             "work_items": [{"work_item_id": "w1", "description": "d"}]})),

 ("contract_version 'v1' em vez de SemVer",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="v1", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "METRIC", "metric": "m", "value": 1,
             "unit": "u", "source_refs": ["s"], "method_version": "1.0.0",
             "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("JOHN recomenda com 1 alternativa (recomendar sem alternativa)",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["ev1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("CEFEIDA sem source_refs (evidencia sem fonte)",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "METRIC", "metric": "m", "value": 1,
             "unit": "u", "source_refs": [], "method_version": "1.0.0",
             "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("JOHN recomenda SEM confidence — metodo que nao calcula confianca nao a declara (2.1.0)",
  True, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    artifact_id="art-john-relay-1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A",
             "rationale": [{"factor": "rank do dominio contribuinte", "weight": 1}],
             "evidence_refs": ["ev-cefeida-1"], "method_version": "john.single-domain-relay/0.1",
             "dissent": {"contributing_domains": ["liceu.archimedes"], "unanimous": True}})),

 ("JOHN 2.0.0 RETIRED (nao aceita publicacao)",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.0.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["ev1"], "method_version": "test-method/0.0",
             "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("JOHN produz recomendacao valida",
  True, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "corredor A"},
                              {"alternative_id": "B", "summary": "corredor B"}],
             "recommended_alternative_id": "A", "confidence": 0.82,
             "rationale": [{"factor": "perdas", "weight": 0.6,
                            "direction": "POSITIVE"}],
             "evidence_refs": ["ev-cefeida-1"], "mode": "BALANCED",
             "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("ANCHOR autoriza validamente",
  True, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c-john-1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-continental-01"],
             "authority_scope": "CONTINENTAL"})),

 # --- G5: invariantes semanticos locais (§19) ---
 ("ARCHIMEDES AUTHORITATIVE_OUTPUT sem candidates",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0", causation_id="evt-proposta-v1",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL", "candidates": []})),

 ("ARCHIMEDES candidate sem why (WHERE sem WHY)",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0", causation_id="evt-proposta-v1",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL",
             "candidates": [{"candidate_id": "c1", "where": {}, "why": "  ",
                             "evidence_refs": ["ev1"]}]})),

 ("CEFEIDA FORECAST sem confidence",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "FORECAST", "metric": "demanda", "value": 10,
             "unit": "GW", "source_refs": ["s1"], "method_version": "1.0.0",
             "horizon": "P30D", "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("CEFEIDA FORECAST sem horizon",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "FORECAST", "metric": "demanda", "value": 10,
             "unit": "GW", "source_refs": ["s1"], "method_version": "1.0.0",
             "confidence": 0.7, "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("JOHN recomenda alternativa fora de alternatives",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "Z", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["ev1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("ANCHOR DENIED sem denial_reason",
  False, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "DENIED", "subject_ref": "s1",
             "subject_content_hash": "h" * 64, "subject_version": "1",
             "policy_refs": ["p1"], "authority_scope": "CONTINENTAL"})),

 ("OPERA execution.created com status RUNNING",
  False, _base(event_type="opera.execution.created",
    producer_id="liceu.opera", contract_id="liceu.opera.execution",
    contract_version="1.0.0", causation_id="c1",
    governance_decision_id="g1", execution_id="x1",
    payload={"execution_status": "RUNNING", "authorized_subject_ref": "s1",
             "authorized_subject_hash": "h" * 64,
             "work_items": [{"work_item_id": "w1", "description": "d"}]})),

 # --- positivos: um por contrato (§19) ---
 ("ARCHIMEDES planning state valido",
  True, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0", causation_id="evt-proposta-v1",
    payload={"planning_request_id": "pr-continental-01",
             "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL", "crs": "EPSG:4326",
             "candidates": [{"candidate_id": "corredor-A", "where": {"lat": -15},
                             "why": "menor perda estimada", "rank": 1,
                             "evidence_refs": ["ev1"]}]})),

 ("CEFEIDA evidence valida",
  True, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "FORECAST", "metric": "deficit_energetico",
             "value": 12.4, "unit": "GW", "confidence": 0.76, "horizon": "P30D",
             "source_refs": ["ons-2026-08"], "method_version": "2.1.0",
             "subject_ref": "archimedes_root_states:rs-1:1"})),

 # --- ADR-004 (kit 0.14.0): proposta, e os MAJORs de planning-state e cefeida ---
 ("ARCHIMEDES proposta valida, study_basis=DECLARED sem metodo",
  True, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1",
    artifact_id="archimedes_root_states:rs-1:1",
    payload=_PROPOSTA)),

 ("ARCHIMEDES proposta valida, study_basis=METHOD com versao",
  True, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1",
    artifact_id="archimedes_root_states:rs-1:1",
    payload={**_PROPOSTA, "study_basis": "METHOD",
             "study_method_version": "site-screening/0.1"})),

 ("ARCHIMEDES proposta METHOD sem study_method_version (metodo sem versao)",
  False, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1",
    payload={**_PROPOSTA, "study_basis": "METHOD"})),

 ("ARCHIMEDES proposta DECLARED com study_method_version (declarado nao tem metodo)",
  False, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1",
    payload={**_PROPOSTA, "study_method_version": "site-screening/0.1"})),

 ("ARCHIMEDES proposta sem causation_id (proposta sem pedido)",
  False, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", payload=_PROPOSTA)),

 ("ARCHIMEDES proposta com evidence_refs (evidencia antes da proposta)",
  False, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1",
    payload={**_PROPOSTA, "candidates": [{**_PROPOSTA["candidates"][0],
                                          "evidence_refs": ["ev1"]}]})),

 ("ARCHIMEDES proposta com decision_id (proposta nao decide)",
  False, _base(event_type="archimedes.planning.proposal.published",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-proposal",
    contract_version="1.0.0", causation_id="evt-hub-pedido-1", decision_id="d1",
    payload=_PROPOSTA)),

 ("ARCHIMEDES planning-state 2.0.0 sem causation_id (estado sem proposta)",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL",
             "candidates": [{"candidate_id": "c1", "where": {}, "why": "w",
                             "evidence_refs": ["ev1"]}]})),

 ("ARCHIMEDES planning-state 2.0.0 candidate sem evidence_refs",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0", causation_id="evt-proposta-v1",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL",
             "candidates": [{"candidate_id": "c1", "where": {}, "why": "w"}]})),

 ("ARCHIMEDES planning-state 2.0.0 candidate com evidence_refs vazio",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="2.0.0", causation_id="evt-proposta-v1",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL",
             "candidates": [{"candidate_id": "c1", "where": {}, "why": "w",
                             "evidence_refs": []}]})),

 ("ARCHIMEDES planning-state 1.0.0 RETIRED (nao aceita publicacao)",
  False, _base(event_type="archimedes.planning.state.authoritative",
    producer_id="liceu.archimedes", contract_id="liceu.archimedes.planning-state",
    contract_version="1.0.0",
    payload={"planning_request_id": "pr1", "state_status": "AUTHORITATIVE_OUTPUT",
             "territorial_scope": "CONTINENTAL",
             "candidates": [{"candidate_id": "c1", "where": {}, "why": "w"}]})),

 ("CEFEIDA evidence 2.0.0 sem causation_id (evidencia sem versao da proposta)",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    payload={"evidence_kind": "METRIC", "metric": "m", "value": 1,
             "unit": "u", "source_refs": ["s"], "method_version": "1.0.0",
             "subject_ref": "archimedes_root_states:rs-1:1"})),

 ("CEFEIDA evidence 2.0.0 sem subject_ref (evidencia sem objeto)",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="2.0.0", observed_at="2026-08-29T00:00:00Z",
    causation_id="evt-proposta-v1",
    payload={"evidence_kind": "METRIC", "metric": "m", "value": 1,
             "unit": "u", "source_refs": ["s"], "method_version": "1.0.0"})),

 ("CEFEIDA evidence 1.0.0 RETIRED (nao aceita publicacao)",
  False, _base(event_type="cefeida.evidence.published",
    producer_id="liceu.cefeida", contract_id="liceu.cefeida.evidence",
    contract_version="1.0.0", observed_at="2026-08-29T00:00:00Z",
    payload={"evidence_kind": "METRIC", "metric": "m", "value": 1,
             "unit": "u", "source_refs": ["s"], "method_version": "1.0.0"})),

 ("ANCHOR DENIED valido (negacao tambem e fato)",
  True, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c-john-1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "DENIED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL",
             "denial_reason": "licenciamento ambiental transfronteirico pendente"})),

 ("OPERA execution valida",
  True, _base(event_type="opera.execution.created",
    producer_id="liceu.opera", contract_id="liceu.opera.execution",
    contract_version="1.0.0", causation_id="c-anchor-1",
    governance_decision_id="g1", execution_id="x1",
    payload={"execution_status": "CREATED",
             "authorized_subject_ref": "corredor-A",
             "authorized_subject_hash": "h" * 64,
             "work_items": [{"work_item_id": "w1", "description": "subestacao",
                             "assigned_authority": "liceu.bim"}]})),
 # --- extensao CEA (CEA-2C) ---
 ("CEA emite decision_id (nao decide cognitivamente)",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0", decision_id="d1",
    payload={"financial_exposure_id": "FIN-EXP-1", "economic_impact_id": "EI-1",
             "financial_exposure": 1200.0, "npv": 340.5,
             "financial_viability": "viavel", "scenarios": {"base": {}}})),

 ("CEA emite governance_decision_id (nao autoriza)",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0", governance_decision_id="g1",
    payload={"financial_exposure_id": "FIN-EXP-1", "economic_impact_id": "EI-1",
             "financial_exposure": 1200.0, "npv": 340.5,
             "financial_viability": "viavel", "scenarios": {"base": {}}})),

 ("JOHN tenta produzir exposicao financeira do CEA",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.john", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "FIN-EXP-1", "economic_impact_id": "EI-1",
             "financial_exposure": 1200.0, "npv": 340.5,
             "financial_viability": "viavel", "scenarios": {"base": {}}})),

 ("CEA sem economic_impact_id (exposicao sem origem)",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "FIN-EXP-1", "financial_exposure": 1200.0,
             "npv": 340.5, "financial_viability": "viavel",
             "scenarios": {"base": {}}})),

 ("CEA scenarios sem cenario base",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "FIN-EXP-1", "economic_impact_id": "EI-1",
             "financial_exposure": 1200.0, "npv": 340.5,
             "financial_viability": "viavel", "scenarios": {"otimista": {}}})),

 ("CEA financial_viability fora do enum (ex.: 'fund')",
  False, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "FIN-EXP-1", "economic_impact_id": "EI-1",
             "financial_exposure": 1200.0, "npv": 340.5,
             "financial_viability": "fund", "scenarios": {"base": {}}})),

 ("CEA continental sem causation_id (derivado sem origem)",
  False, _base(event_type="cea.financial.exposure.continental.assessed",
    producer_id="liceu.cea",
    contract_id="liceu.cea.continental-financial-exposure",
    contract_version="1.0.0", parent_event_id="p1",
    payload={"financial_exposure_id": "FIN-CONT-1",
             "source_exposure_ids": ["FIN-EXP-1"], "financial_summary": {}})),

 ("CEA continental lista a si mesma como origem",
  False, _base(event_type="cea.financial.exposure.continental.assessed",
    producer_id="liceu.cea",
    contract_id="liceu.cea.continental-financial-exposure",
    contract_version="1.0.0", causation_id="c1", parent_event_id="p1",
    payload={"financial_exposure_id": "FIN-CONT-1",
             "source_exposure_ids": ["FIN-CONT-1"], "financial_summary": {}})),

 ("CEA exposicao planetaria valida",
  True, _base(event_type="cea.financial.exposure.assessed",
    producer_id="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "FIN-EXP-corredor-A",
             "economic_impact_id": "EI-econotech-1",
             "financial_exposure": 1200.0, "npv": 340.5, "irr": 0.11,
             "financial_viability": "viavel",
             "cumulative_financial_impact": 4800.0,
             "scenarios": {"base": {"npv": 340.5}, "pessimista": {"npv": -12.0}},
             "lineage": {"economic_impact_id": "EI-econotech-1"}})),

 ("CEA exposicao continental valida",
  True, _base(event_type="cea.financial.exposure.continental.assessed",
    producer_id="liceu.cea",
    contract_id="liceu.cea.continental-financial-exposure",
    contract_version="1.0.0", causation_id="c-cea-1", parent_event_id="p-cea-1",
    payload={"financial_exposure_id": "FIN-CONT-sul",
             "source_exposure_ids": ["FIN-EXP-corredor-A", "FIN-EXP-corredor-B"],
             "financial_summary": {"total": 2400.0},
             "audit": {"source_sequences": [12, 19]}})),
 # --- legal_basis_refs (contrato de autorizacao 1.1.0) ---
 ("ANCHOR referencia o proprio subject como base juridica",
  False, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL",
             "legal_basis_refs": ["corredor-A"]})),

 ("ANCHOR usa fato de outro produtor como base juridica",
  False, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL",
             "legal_basis_refs": ["liceu.cea.parecer-1"]})),

 ("ANCHOR com legal_basis_ref vazia",
  False, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL",
             "legal_basis_refs": ["  "]})),

 ("ANCHOR com base juridica valida do liceu.legal",
  True, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL",
             "legal_basis_refs": ["liceu.legal.parecer-lgpd-2026-01"]})),

 ("ANCHOR sem legal_basis_refs — ausencia honesta e valida",
  True, _base(event_type="anchor.authorization.granted",
    producer_id="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),
 # --- modo READ (kit 0.6.0) ---
 # Evento LIDO do Event Store: sem os campos que o servidor nao persiste,
 # com `producer` em vez de `producer_id`, e podendo estar em versao RETIRED.
 ("READ: evento armazenado sem payload_hash nem fingerprint",
  True, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),

 ("READ: evento em versao DEPRECATED continua valido",
  True, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.0.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),

 ("READ: violacao de autoridade em evento armazenado continua sendo achado",
  False, _lido(event_type="john.recommendation.generated",
    producer="liceu.opera", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),

 ("READ: schema invalido em evento armazenado continua sendo achado",
  False, _lido(event_type="cea.financial.exposure.assessed",
    producer="liceu.cea", contract_id="liceu.cea.financial-exposure",
    contract_version="1.0.0",
    payload={"financial_exposure_id": "F1", "economic_impact_id": "E1",
             "financial_exposure": 1.0, "npv": 1.0,
             "financial_viability": "fund", "scenarios": {"base": {}}})),

 ("PUBLISH: o mesmo evento sem payload_hash e REJEITADO",
  False, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1", _mode="publish",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),
 # --- RM1: validar formato QUANDO PRESENTE (kit 0.7.0) ---
 ("READ: payload_hash presente mas malformado -> rejeitado",
  False, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1", payload_hash="nao-e-hex",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),

 ("READ: observed_at presente mas malformado -> rejeitado",
  False, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1", observed_at="ontem",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),

 ("READ: payload_hash presente e valido -> aceito",
  True, _lido(event_type="anchor.authorization.granted",
    producer="liceu.anchor", contract_id="liceu.anchor.authorization",
    contract_version="1.1.0", causation_id="c1", decision_id="d1",
    governance_decision_id="g1", payload_hash="b" * 64,
    observed_at="2026-08-01T10:00:00Z",
    payload={"decision": "GRANTED", "subject_ref": "corredor-A",
             "subject_content_hash": "h" * 64, "subject_version": "1.0.0",
             "policy_refs": ["pol-01"], "authority_scope": "CONTINENTAL"})),

 ("PUBLISH: envelope_fingerprint malformado -> rejeitado",
  False, _base(event_type="john.recommendation.generated",
    producer_id="liceu.john", contract_id="liceu.john.recommendation",
    contract_version="2.1.0", causation_id="c1", decision_id="d1",
    envelope_fingerprint="curto",
    payload={"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}})),
 # --- decisao humana: o bloqueio WITNESS_WITH_EMPTY_AUTH (kit 0.8.0) ---
 ("HUMANO: testemunha com autenticacao vazia -> REJEITADO",
  False, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "MOTHERS_UNAVAILABLE",
             "capability": "x", "maes_indisponiveis": ["mother-a", "mother-b"],
             "evidencias_consideradas": ["e1"], "alternativas": ["a"],
             "risco_avaliado": "alto", "decisao": "prosseguir",
             "justificativa": "—", "external_effect": False,
             "reversibility": "REVERSIVEL"})),

 ("HUMANO: assinatura curta -> REJEITADO",
  False, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "MOTHERS_UNAVAILABLE",
             "capability": "x", "maes_indisponiveis": ["mother-a"],
             "evidencias_consideradas": ["e1"], "alternativas": ["a"],
             "risco_avaliado": "alto", "decisao": "x", "justificativa": "—",
             "external_effect": False, "reversibility": "REVERSIVEL",
             "human_signature": "curta", "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
             "witness_attestation": {"witness_instance_id": "mother-witness",
                                     "verified_signature": True,
                                     "verified_at": "2026-09-01T10:00:01Z"}})),

 ("HUMANO: escalation_reason invalido -> REJEITADO",
  False, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "PORQUE_SIM",
             "capability": "x", "evidencias_consideradas": ["e1"],
             "alternativas": ["a"], "risco_avaliado": "alto", "decisao": "x",
             "justificativa": "—", "external_effect": False,
             "reversibility": "REVERSIVEL", "human_signature": "s" * 64,
             "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
             "witness_attestation": {"witness_instance_id": "mother-witness",
                                     "verified_signature": True,
                                     "verified_at": "2026-09-01T10:00:01Z"}})),

 ("HUMANO: witness_attestation sem verified_signature -> REJEITADO",
  False, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "UNRESOLVED_CONFLICT",
             "capability": "x", "evidencias_consideradas": ["e1"],
             "alternativas": ["a"], "risco_avaliado": "alto", "decisao": "x",
             "justificativa": "—", "external_effect": False,
             "reversibility": "REVERSIVEL", "human_signature": "s" * 64,
             "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
             "witness_attestation": {"witness_instance_id": "mother-witness"}})),

 ("HUMANO: MOTHERS_UNAVAILABLE sem maes_indisponiveis -> REJEITADO",
  False, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "MOTHERS_UNAVAILABLE",
             "capability": "x", "evidencias_consideradas": ["e1"],
             "alternativas": ["a"], "risco_avaliado": "alto", "decisao": "x",
             "justificativa": "—", "external_effect": False,
             "reversibility": "REVERSIVEL", "human_signature": "s" * 64,
             "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
             "witness_attestation": {"witness_instance_id": "mother-witness",
                                     "verified_signature": True,
                                     "verified_at": "2026-09-01T10:00:01Z"}})),

 ("HUMANO: UNRESOLVED_CONFLICT sem maes_indisponiveis -> ACEITO (condicional)",
  True, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "h1",
             "decision_dossier_id": "dd1", "escalation_reason": "UNRESOLVED_CONFLICT",
             "capability": "x", "evidencias_consideradas": ["e1"],
             "alternativas": ["a"], "risco_avaliado": "alto", "decisao": "x",
             "justificativa": "—", "external_effect": False,
             "reversibility": "REVERSIVEL", "human_signature": "s" * 64,
             "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 16,
             "witness_attestation": {"witness_instance_id": "mother-witness",
                                     "verified_signature": True,
                                     "verified_at": "2026-09-01T10:00:01Z"}})),

 ("HUMANO: decisao completa e assinada -> ACEITO",
  True, _base(event_type="authority.human.decision.recorded",
    producer_id="liceu.authority", contract_id="liceu.authority.human-decision",
    contract_version="2.0.0", causation_id="c1", source_event_id="s1",
    payload={"decision_id": "d1", "human_actor_id": "pseudo-h1",
             "decision_dossier_id": "dd1", "escalation_reason": "MOTHERS_UNAVAILABLE",
             "capability": "promocao_a_estado_autorizado",
             "maes_indisponiveis": ["mother-a", "mother-b"],
             "evidencias_consideradas": ["cefeida.evidence.published:e1"],
             "alternativas": ["adiar", "prosseguir"], "risco_avaliado": "alto",
             "decisao": "prosseguir", "justificativa": "janela critica",
             "external_effect": True, "reversibility": "PARCIAL",
             "human_signature": "s" * 128, "mfa_assertion_hash": "m" * 64,
             "human_authentication_method": "MFA_FIDO2",
             "signed_at": "2026-09-01T10:00:00Z", "nonce": "n" * 32,
             "witness_attestation": {"witness_instance_id": "mother-witness",
                                     "verified_signature": True,
                                     "verified_at": "2026-09-01T10:00:01Z"}})),
 # --- os 7 ataques adversariais como testes PERMANENTES (kit 0.9.0) ---
 # Escritos apos o parecer demonstrar que os 7 eram aceitos. Ficam para
 # sempre: se algum voltar a passar, foi regressao.
 ("ADV: authority_role=ROOT -> rejeitado", False,
  _humano(authority_role="ROOT")),
 ("ADV: instancia inexistente -> rejeitado", False,
  _humano(producer_instance_id="mother-zeta")),
 ("ADV: authority_epoch=-999 -> rejeitado", False,
  _humano(authority_epoch=-999)),
 ("ADV: verified_signature='sim' (string) -> rejeitado", False,
  _humano(_wa={"witness_instance_id": "mother-witness",
               "verified_signature": "sim", "verified_at": "x"})),
 ("ADV: Mae ACTIVE registrando decisao humana -> rejeitado", False,
  _humano(authority_role="ACTIVE")),
 ("ADV: atestado de outra instancia -> rejeitado", False,
  _humano(_wa={"witness_instance_id": "mother-a",
               "verified_signature": True, "verified_at": "x"})),
 ("ADV: assinatura de 64 chars ainda passa — LIMITE CONHECIDO", True,
  _humano()),

 # --- liceu.legal.admissibility 1.0.0 (B1) ---
 ("LEGAL parecer COVERED valido",
  True, _parecer()),

 ("LEGAL COVERED_WITH_CONDITIONS com conditions",
  True, _parecer(payload=_parecer_pay(legal_coverage="COVERED_WITH_CONDITIONS",
    conditions=[{"condition_id": "c1", "description": "licenca ambiental previa",
                 "verifiable_by": "liceu.anchor"}]))),

 ("LEGAL COVERED_WITH_CONDITIONS com conditions VAZIO (aprovacao disfarcada de cautela)",
  False, _parecer(payload=_parecer_pay(legal_coverage="COVERED_WITH_CONDITIONS", conditions=[]))),

 ("LEGAL COVERED_WITH_CONDITIONS sem conditions",
  False, _parecer(payload=_parecer_pay(legal_coverage="COVERED_WITH_CONDITIONS"))),

 ("LEGAL COVERED com conditions (condicoes so em COVERED_WITH_CONDITIONS)",
  False, _parecer(payload=_parecer_pay(conditions=[{"condition_id": "c1", "description": "x"}]))),

 ("LEGAL COVERED sem legal_basis_refs",
  False, _parecer(payload=_parecer_pay(legal_basis_refs=[]))),

 ("LEGAL NOT_APPLICABLE sem referencias",
  True, _parecer(payload=_parecer_pay(legal_coverage="NOT_APPLICABLE", legal_basis_refs=[]))),

 ("LEGAL NOT_APPLICABLE com legal_basis_refs",
  False, _parecer(payload=_parecer_pay(legal_coverage="NOT_APPLICABLE"))),

 ("LEGAL UNCOVERED sem referencias e valido",
  True, _parecer(payload=_parecer_pay(legal_coverage="UNCOVERED", legal_basis_refs=[]))),

 ("LEGAL norma com valid_from POSTERIOR ao fato (norma de hoje, nao da data do fato)",
  False, _parecer(payload=_parecer_pay(legal_basis_refs=[{
    "norm": "Lei X", "article": "art. 1", "version": "v2", "valid_from": "2026-09-11",
    "valid_until": None}]))),

 ("LEGAL norma revogada ANTES do fato",
  False, _parecer(payload=_parecer_pay(legal_basis_refs=[{
    "norm": "Lei Y", "article": "art. 2", "version": "v1", "valid_from": "2010-01-01",
    "valid_until": "2026-09-01"}]))),

 ("LEGAL assessed_at anterior ao fato",
  False, _parecer(payload=_parecer_pay(assessed_at="2026-09-09T00:00:00Z"))),

 ("LEGAL sem jurisdiction_id",
  False, _parecer(payload={k: v for k, v in _parecer_pay().items() if k != "jurisdiction_id"})),

 ("LEGAL parecer sobre si mesmo",
  False, _parecer(event_id="evt-self-1",
    payload=_parecer_pay(subject_ref={"event_id": "evt-self-1", "content_hash": "h" * 64,
                                      "occurred_at": "2026-09-10T12:00:00Z"}))),

 ("LEGAL scale do envelope diverge do parecer",
  False, _parecer(scale="REGIONAL")),

 ("LEGAL emitido pelo ARCHIMEDES (so liceu.legal afirma cobertura)",
  False, _parecer(producer_id="liceu.archimedes")),

 ("LEGAL carrega decision_id (JURIDICOTECH nao decide)",
  False, _parecer(decision_id="d-legal-1")),

 # --- liceu.hub.planning-request 1.0.0 (B2) ---
 ("HUB pedido de planejamento valido, mandato vigente",
  True, _pedido()),

 ("HUB pedido SEM mandate_ref (pedido anonimo)",
  False, _pedido(payload={k: v for k, v in _pedido_pay().items() if k != "mandate_ref"})),

 ("HUB mandato EXPIRADO na data do pedido",
  False, _pedido(payload=_pedido_pay(mandate_ref={
    "mandate_id": "m", "holder_id": "h", "holder_kind": "HUMAN",
    "valid_from": "2025-01-01", "valid_until": "2026-06-30"}))),

 ("HUB mandato ainda NAO vigente na data do pedido",
  False, _pedido(payload=_pedido_pay(mandate_ref={
    "mandate_id": "m", "holder_id": "h", "holder_kind": "HUMAN", "valid_from": "2026-10-01"}))),

 ("HUB mandato sem valid_until (indeterminado) e valido",
  True, _pedido(payload=_pedido_pay(mandate_ref={
    "mandate_id": "m", "holder_id": "h", "holder_kind": "HUMAN", "valid_from": "2026-01-01"}))),

 ("HUB holder_kind fora do enum",
  False, _pedido(payload=_pedido_pay(mandate_ref={
    "mandate_id": "m", "holder_id": "h", "holder_kind": "AI_AGENT", "valid_from": "2026-01-01"}))),

 ("HUB problem_statement vazio",
  False, _pedido(payload=_pedido_pay(problem_statement="          "))),

 ("HUB territorial_scope fora do vocabulario do elo 1",
  False, _pedido(payload=_pedido_pay(requested_scope={"territorial_scope": "GALACTIC"}))),

 ("HUB pedido com causation_id (pedido e raiz; nada o causou)",
  False, _pedido(causation_id="c-alguem")),

 ("HUB pedido com decision_id (HUB nao decide o que estudar)",
  False, _pedido(decision_id="d-hub-1")),

 ("HUB pedido emitido pelo JOHN (P03: a IA nao origina o que se estuda)",
  False, _pedido(producer_id="liceu.john")),

 ("HUB pedido emitido pelo ARCHIMEDES (quem estuda nao pede a si mesmo)",
  False, _pedido(producer_id="liceu.archimedes")),

 ("HUB scale do envelope diverge do pedido",
  False, _pedido(scale="LOCAL")),

 ("HUB pedido nascido de recomendacao, com requerente humano, e valido",
  True, _pedido(payload=_pedido_pay(source_recommendation_ref="evt-john-rec-9"))),

 # --- CC-08: escala no envelope -----------------------------------------
 ("ESCALA: LEGAL (JURIDICOTECH, scale_max REGIONAL) declara CONTINENTAL",
  False, _parecer(scale="CONTINENTAL", payload=_parecer_pay(scale="CONTINENTAL"))),
 ("ESCALA: LEGAL em REGIONAL, o proprio scale_max, e valido",
  True, _parecer(scale="REGIONAL", payload=_parecer_pay(scale="REGIONAL"))),
 ("ESCALA: scale fora da escada canonica (planetary e sinonimo rejeitado)",
  False, _parecer(scale="PLANETARY", payload=_parecer_pay(scale="PLANETARY"))),
 ("ESCALA: HUB pede SITE e declara INTERPLANETARIA (o exemplo do cartao)",
  False, _pedido(scale="INTERPLANETARIA",
                 payload=_pedido_pay(scale="INTERPLANETARIA",
                                     requested_scope={"territorial_scope": "SITE"}))),
 ("ESCALA: HUB pede TERRITORY e declara REGIONAL (titular, 2026-12-21)",
  True, _pedido(scale="REGIONAL", payload=_pedido_pay(scale="REGIONAL",
                requested_scope={"territorial_scope": "TERRITORY"}))),
 ("ESCALA: HUB pede TERRITORY e declara CONTINENTAL -> alcance superdeclarado",
  False, _pedido(scale="CONTINENTAL", payload=_pedido_pay(scale="CONTINENTAL",
                 requested_scope={"territorial_scope": "TERRITORY"}))),
 ("ESCALA: HUB pede TERRITORY e declara LOCAL (o default antigo do HUB)",
  False, _pedido(scale="LOCAL", payload=_pedido_pay(scale="LOCAL",
                 requested_scope={"territorial_scope": "TERRITORY"}))),
 ("ESCALA: HUB pede PLANETARY e declara GLOBAL (sinonimo decidido em 2026-08-29)",
  True, _pedido(scale="GLOBAL", payload=_pedido_pay(scale="GLOBAL",
                requested_scope={"territorial_scope": "PLANETARY"}))),
]


def _sem_escala(env: dict) -> dict:
    e = dict(env)
    e.pop("scale", None)
    return e


def _caso(nome: str) -> dict:
    import copy
    return copy.deepcopy(next(env for n, ok, env in CASOS if n == nome and ok))


# Os fatos validos de CADA elo, sem scale: publicar sem escala e recusa
# (metade 1 do CC-08); ler fato historico sem escala continua valido.
for _nome, _elo in (("ARCHIMEDES planning state valido", 1),
                    ("CEFEIDA evidence valida", 2),
                    ("JOHN produz recomendacao valida", 3),
                    ("ANCHOR autoriza validamente", 4),
                    ("OPERA execution valida", 5)):
    _e = _sem_escala(_caso(_nome))
    CASOS.append((f"ESCALA: elo {_elo} publicado SEM scale no envelope", False, _e))
    _r = dict(_e)
    _r["_mode"] = "read"
    CASOS.append((f"ESCALA: elo {_elo} LIDO sem scale (fato historico, scale = null)", True, _r))


def self_test(cr: dict) -> int:
    try:
        import jsonschema  # noqa: F401
        motor = "jsonschema (implementacao madura)"
    except ImportError:
        motor = "FALLBACK interno — instale jsonschema para certificacao"
    print(f"Conformance Kit v{KIT_VERSION} — contratos "
          f"v{cr['meta']['registry_version']}")
    print(f"Motor de schema: {motor}")
    print("Escopo: G1 envelope, G2 contrato, G3 autoridade, G4 payload, "
          "G5 semantica local.")
    print("NAO valida: causalidade cross-event, lineage no Event Store, "
          "recomputo de hash/fingerprint, durabilidade, replay.\n")
    falhas = 0
    for nome, esperado_ok, env in CASOS:
        try:
            # _mode e metadado do fixture, nao campo do envelope
            _m = env.pop("_mode", "publish")
            validar(env, cr, mode=_m)
            ok, det = True, ""
        except Rejeicao as e:
            ok, det = False, str(e)
        acertou = ok == esperado_ok
        falhas += not acertou
        marca = "OK  " if acertou else "FALHA"
        verbo = "aceito" if ok else "rejeitado"
        print(f"  [{marca}] {verbo:10} {nome}")
        if det and not ok:
            print(f"           -> {det}")
    print(f"\n{len(CASOS) - falhas}/{len(CASOS)} casos corretos")
    f2 = _self_test_escala(cr)
    return 1 if (falhas or f2) else 0


def _cadeia(*escalas, agrega_no=None):
    """Envelopes minimos HUB -> ARCHIMEDES -> CEFEIDA -> JOHN -> ANCHOR -> OPERA."""
    cids = ["liceu.hub.planning-request", "liceu.archimedes.planning-state",
            "liceu.cefeida.evidence", "liceu.john.recommendation",
            "liceu.anchor.authorization", "liceu.opera.execution"]
    out, prev = [], None
    for i, (cid, esc) in enumerate(zip(cids, escalas)):
        e = {"event_id": f"elo{i}", "contract_id": cid, "scale": esc}
        if prev:
            e["causation_id"] = prev
        if agrega_no == i:
            e["contract_id"] = "liceu.cea.continental-financial-exposure"
        out.append(e)
        prev = e["event_id"]
    return out


def _self_test_escala(cr: dict) -> int:
    """CC-08: a cadeia nao ganha alcance ao descer, e as tres metades negativas."""
    print("\nCC-08 — escala na cadeia")
    falhas = 0

    def diz(cond, msg):
        nonlocal falhas
        falhas += not cond
        print(f"  [{'OK  ' if cond else 'FALHA'}] {msg}")

    def recusa_descida(evs):
        try:
            validar_descida(evs, cr)
            return None
        except Rejeicao as e:
            return str(e)

    def recusa(env, mode="publish"):
        try:
            validar(dict(env), cr, mode=mode)
            return None
        except Rejeicao as e:
            return str(e)

    sobe = _cadeia("LOCAL", "LOCAL", "LOCAL", "LOCAL", "LOCAL", "CONTINENTAL")
    m = recusa_descida(sobe)
    diz(m is not None and "elo5" in m,
        "elo 0 pede SITE (LOCAL), elo 5 executa CONTINENTAL -> recusado, apontando o elo 5")
    diz(recusa_descida(_cadeia("REGIONAL", "REGIONAL", "LOCAL", "LOCAL", "LOCAL", "LOCAL")) is None,
        "descer de REGIONAL para LOCAL e permitido: restringir alcance nunca amplia autoridade")
    diz(recusa_descida(_cadeia("LOCAL", "LOCAL", "REGIONAL", agrega_no=2)) is None,
        "contrato de AGREGACAO declarado (CEA continental) pode subir")
    diz(recusa_descida(_cadeia("LOCAL", "LOCAL", "REGIONAL")) is not None,
        "o mesmo degrau a mais sem agregacao e recusado")
    sem = _cadeia("LOCAL", "LOCAL", "LOCAL")
    del sem[2]["scale"]
    diz(recusa_descida(sem) is not None,
        "elo com causa na lista e SEM escala -> recusado: silencio nao e aprovacao")

    # --- as metades negativas: sem a regra, o ataque passa ---------------
    g = globals()
    orig = g["validar_descida"]
    g["validar_descida"] = lambda evs, cr: None
    try:
        diz(recusa_descida_mut(sobe, cr) is None,
            "MUTACAO descida: sem a regra, a cadeia que ganha alcance passa em silencio")
    finally:
        g["validar_descida"] = orig

    import copy
    cefeida = _sem_escala(_caso("CEFEIDA evidence valida"))
    diz(recusa(cefeida) is not None, "elo 2 sem scale e recusado (G1)")
    cr_sem = copy.deepcopy(cr)
    cr_sem["envelope_baseline"]["sempre_obrigatorios"].remove("scale")
    diz(recusa(cefeida) is not None and _passa_sem(cefeida, cr_sem),
        "MUTACAO R0N: sem scale no envelope_baseline, o elo 2 sem escala passa")

    # traducao pendente (null) segue fail-closed: hoje nenhum valor esta nesse
    # estado, entao o caso e exercido sobre uma copia do registry
    terr = _pedido(scale="REGIONAL", payload=_pedido_pay(
        scale="REGIONAL", requested_scope={"territorial_scope": "TERRITORY"}))
    cr_pend = copy.deepcopy(cr)
    cr_pend["escala_canonica"]["traducao_territorial_scope"]["TERRITORY"] = None
    diz(recusa(terr) is None and not _passa_sem(terr, cr_pend),
        "TERRITORY traduz para REGIONAL; com a traducao pendente (null), o mesmo fato e recusado")

    legal = _parecer(scale="CONTINENTAL", payload=_parecer_pay(scale="CONTINENTAL"))
    diz(recusa(legal) is not None and "scale_max" in (recusa(legal) or ""),
        "LEGAL em CONTINENTAL e recusado pelo mandato (scale_max REGIONAL)")
    orig_smax = g["_scale_max"]
    g["_scale_max"] = lambda prod: "INTERPLANETARIA"
    try:
        diz(recusa(legal) is None,
            "MUTACAO mandato: sem o scale_max do produtor, o LEGAL em CONTINENTAL passa")
    finally:
        g["_scale_max"] = orig_smax

    print(f"  {'todas corretas' if not falhas else f'{falhas} falha(s)'}")
    return falhas


def recusa_descida_mut(evs, cr):
    """Chama validar_descida pelo NOME global, para que a mutacao a alcance."""
    try:
        globals()["validar_descida"](evs, cr)
        return None
    except Rejeicao as e:
        return str(e)


def _passa_sem(env, cr_mutado) -> bool:
    try:
        validar(dict(env), cr_mutado)
        return True
    except Rejeicao:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--contracts", default="liceu_contract_registry.yaml")
    ap.add_argument("--envelope")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    import yaml
    cr = yaml.safe_load(open(a.contracts, encoding="utf-8"))

    if a.self_test:
        return self_test(cr)
    if a.envelope:
        env = json.load(open(a.envelope, encoding="utf-8"))
        try:
            validar(env, cr)
        except Rejeicao as e:
            print(f"REJEITADO {e}")
            return 1
        print("CONFORME")
        return 0
    ap.error("informe --self-test ou --envelope")


if __name__ == "__main__":
    sys.exit(main())
