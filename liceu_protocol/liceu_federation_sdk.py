#!/usr/bin/env python3
"""
LICEU 6.0 — Federation SDK
===========================
Fase P2.3B · versao 0.1.0

A UNICA forma normal de um monolito publicar um fato canonico.

    identidade do produtor
            v
    resolucao do contrato
            v
    construcao do envelope canonico
            v
    conformidade local G1-G5   (falha ANTES da rede)
            v
    payload_hash + envelope_fingerprint
            v
    publish HTTP autenticado -> Event Store canonico do CORE
            v
    propagacao JetStream do MESMO fato

=============================================================================
O QUE O SDK NAO E  (§14 — restricao fundamental)
=============================================================================

O SDK NAO pode virar um CORE embutido.

    SDK      valida, constroi, autentica, publica
    CORE     persiste a verdade canonica, resolve contratos,
             detem a autoridade de identidade

Concretamente, este SDK NUNCA:

  - acessa banco de dados diretamente        (antipadrao 1 da Constituicao)
  - faz fallback silencioso                  (antipadrao 3)
  - assina JWT localmente                    (JWT_SECRET_KEY nunca sai do CORE)
  - mantem registry de contratos proprio como AUTORIDADE
  - cria uma segunda identidade de evento para o NATS

O registry local existe apenas como cache de PRE-VOO: permite falhar rapido,
offline, antes de gastar rede. A autoridade continua sendo o CORE. Em modo
`strict`, o SDK exige que o CORE confirme o contrato antes de publicar.

=============================================================================
INVARIANTES EXTRAIDOS DE IMPLEMENTACOES INTERNAS  (§15)
=============================================================================

  fail-closed        <- liceu.suppliers
                        configuracao federativa ausente -> erro explicito,
                        nunca default para localhost
  envelope canonico  <- liceu.john
                        contract_id + contract_version + artifact_id sempre;
                        fingerprint deterministico

O invariante foi extraido. O codigo de origem nao foi copiado, nem a divida
incidental dos repositorios de origem.

=============================================================================
IDENTIDADE DO FATO  (ADR-002, decidido 2026-09-21 — SDK 0.5.0)
=============================================================================

O mesmo ato publicado duas vezes e UM fato. Ate 0.4.0 o SDK gerava
`event_id = uuid4()` a cada publish e o boundary deduplicava por `event_id`:
dois pedidos identicos viravam dois fatos (CORE #47, visto no primeiro fato
real do ecossistema).

A partir de 0.5.0 o `event_id` e DERIVADO DA IDENTIDADE do fato:

    event_id = uuid5(FACT_IDENTITY_NAMESPACE,
                     producer_id | contract_id | contract_version | artifact_id)

E a tupla que a Constituicao ja declara como invariante do envelope canonico
(`envelope_canonico.invariante`). Identidade, NAO conteudo: derivar de
`payload_hash` faria dois payloads diferentes com o mesmo `artifact_id`
virarem dois fatos — o oposto do invariante.

Ha UMA definicao de identidade, e ela vive aqui. O CORE nao deriva: aplica —
chave igual + `payload_hash` igual -> replay (200, `idempotent: true`);
chave igual + `payload_hash` diferente -> 409 (`CollisionError`). Sem essa
guarda no CORE, um `event_id` deterministico DESCARTARIA ato novo em
silencio; por isso a guarda entra antes desta versao ser consumida.

`artifact_id` e o que o produtor declara como identidade do ato. Se o ato
tem versao (ARCHIMEDES: `<state_id>:<state_version>`), a versao faz parte.
`artifact_id` vazio nao e "sem deduplicacao": e erro.

=============================================================================
A EPOCA DA DECISAO  (opcao A, fase 1 — registry 2.16.0, SDK 0.6.0)
=============================================================================

Ate 0.5.0 nenhum produtor de dominio enviava epoca: o CORE carimbava a
vigente no aceite, e o fato decidido sob uma Mae ja despromovida atravessava
com a autoridade nova (genoma PRF-0323, PRF-0334). O invariante EPOCA foi
emendado pelo titular em 2026-10-28:

    d = cliente.decisao()             # le a epoca vigente NO INICIO da decisao
    ...decide...
    cliente.publish(..., decisao=d)   # o fato carrega a epoca sob a qual decidiu

Se a epoca avancou entre os dois, o CORE recusa e o SDK levanta
`EpocaRevogadaError` -- nao `CollisionError`, como fazia com todo 409. O
produtor REDECIDE: ato novo, artefato novo, nunca o mesmo fato recarimbado.

FASE 1: `decisao` e opcional, e o CORE ainda aceita fato sem epoca. A fase 2
conta os fatos sem epoca por produtor; a fase 3 recusa quando a contagem
chegar a zero.

O TOKEN DA DECISAO (SDK 0.7.0). Um inteiro qualquer um escreve: quem le a
epoca vigente pode envia-la sem ter decidido nada. Por isso `decisao()` nao le
mais a epoca, ABRE a decisao em POST /authority/decisions/open, e o CORE emite
um token. O CORE confere a emissao: token que ele nao emitiu e recusado com o
numero de epoca certo. Um token vale para um fato, de uma instancia, e fica
para tras quando uma decisao mais nova e aceita no mesmo recurso, mesmo na
mesma epoca.

    d = cliente.decisao(recurso="estado-42")   # sem recurso, o recurso e o produtor

O token vai so no corpo do POST: fora do envelope, do fingerprint e do JetStream.
Identifica uma decisao aberta, nao o conteudo do fato.

=============================================================================
AS REFERENCIAS RESOLVEM NA ORIGEM  (condicao 4 do portao S9 — SDK 0.9.0)
=============================================================================

O contrato declara para onde cada referencia aponta (`causation_must_resolve_to`
e `resolvable_refs`). Ate 0.8.0 o SDK nao lia nenhuma das duas, e o produtor so
sabia do erro pelo 422 do CORE. Agora publish() e consumir() buscam cada fato
citado NO CORE e conferem tipo e produtor; a escala da causa e a do fato LIDO,
e o fato nao pode subir acima dela (validar_descida, do Conformance Kit):

    ausente onde o contrato exige  -> ConformanceError
    ausente onde e opcional        -> passa, e sai em `origens.descobertas` (UNCOVERED)
    citada e inexistente           -> ReferenciaError (nao_encontrada)
    outro tipo ou outro produtor   -> ReferenciaError (divergente)
    escala acima da causa          -> ConformanceError (G6)
    o CORE nao respondeu           -> ReadError: nao saber nao e "nao existe"

Nada disso vem do contexto do pedido: atributo que a origem nao traz sai None.
O CORE segue sendo a autoridade e confere de novo no publish. O SDK NAO confere
se a autorizacao concede (GRANTED), se venceu ou se foi revogada.

=============================================================================
UM FATO, DOIS CAMINHOS
=============================================================================

HTTP e JetStream nao produzem dois eventos. Produzem o MESMO fato por dois
caminhos. O SDK garante que `event_id`, `envelope_fingerprint` e o lineage
sao identicos nos dois, calculando o envelope UMA vez.

USO
    python3 liceu_federation_sdk.py --self-test
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.parse
import uuid
import datetime
from dataclasses import dataclass, field
from typing import Any, Callable

SDK_VERSION = "0.9.1"

# Variaveis canonicas. Aliases sao PROIBIDOS: ARCHIMEDES aceitava
# FEDERATION_API_URL / CANONICAL_SERVICE_SECRET, que nenhum outro monolito
# reconhece. Um nome por coisa.
ENV_URL = "CANONICAL_EVENT_STORE_API_URL"
ENV_SECRET = "CANONICAL_EVENT_STORE_API_SECRET"


class FederationError(Exception):
    """Base. Toda falha do SDK e explicita — nunca degradacao silenciosa."""


class ConfigError(FederationError):
    """Configuracao federativa ausente ou incompleta (fail-closed)."""


class ContractError(FederationError):
    """Contrato nao resolve, ou produtor sem autoridade sobre o evento."""


class CollisionError(FederationError):
    """409 do CORE: event_id colidiu com semantica divergente.

    NAO e falha transitoria. Significa que o event_id ja pertence a um fato
    diferente — possivelmente de OUTRO produtor. A correcao e humana.

    O SDK NUNCA resolve isso sozinho. Ver PROIBICOES em publish().
    """

    def __init__(self, mensagem: str, *, event_id: str = "",
                 diverging_fields: list | None = None,
                 conflict_token: str = "", mode: str = "FOREIGN"):
        super().__init__(mensagem)
        self.event_id = event_id
        self.diverging_fields = list(diverging_fields or [])
        self.conflict_token = conflict_token
        self.mode = mode

    def relatorio(self) -> str:
        """Linha unica para log. NAO inclui valor algum do fato alheio."""
        return (f"COLLISION event_id={self.event_id} mode={self.mode} "
                f"diverging={','.join(self.diverging_fields) or '-'} "
                f"token={self.conflict_token or '-'}")


class EpocaRevogadaError(FederationError):
    """409 do CORE por EPOCA: a decisao foi tomada sob uma autoridade que nao e
    mais a vigente (authority_epoch_stale), ou sob uma que ainda nao existe
    (authority_epoch_ahead).

    NAO e colisao, e ate a 0.5.0 era lida como uma: todo 409 virava
    CollisionError, e o produtor nunca sabia que tinha sido revogado. Saber e
    o ponto da opcao A (registry 2.16.0, invariante EPOCA): o produtor recebe
    a recusa e pode REDECIDIR sob a epoca nova.

    REDECIDIR e um ATO NOVO: decisao() de novo, e um artefato novo (a versao
    seguinte do estado, por exemplo). NUNCA reenviar o mesmo fato com a epoca
    nova copiada: isso e recarimbar trabalho de epoca obsoleta, que a lei
    proibe -- e, como o event_id deriva de artifact_id, o mesmo artefato voltaria
    como replay do fato antigo.
    """

    def __init__(self, mensagem: str, *, regra: str, epoca_da_decisao: int | None,
                 epoca_vigente: int | None):
        super().__init__(mensagem)
        self.regra = regra
        self.epoca_da_decisao = epoca_da_decisao
        self.epoca_vigente = epoca_vigente


class TokenDeDecisaoError(FederationError):
    """409 do CORE pelo token: nao emitido, ja ligado a outro fato, ou ausente
    quando exigido. Nao e revogacao: nao ha epoca nova a adotar, ha uma decisao
    a abrir de novo. Token velho ou superado sobe como EpocaRevogadaError."""

    def __init__(self, mensagem: str, *, regra: str):
        super().__init__(mensagem)
        self.regra = regra


class ReadError(FederationError):
    """Leitura canonica falhou. Fail-closed: nunca degrada para banco local.

    `http_status` separa "o CORE disse que nao existe" (404) de "o CORE nao
    respondeu": so o primeiro autoriza dizer que o fato nao existe."""

    def __init__(self, mensagem: str, *, http_status: int | None = None):
        super().__init__(mensagem)
        self.http_status = http_status


class ReferenciaError(FederationError):
    """Uma referencia que o contrato declara nao resolveu no CORE. O texto usa o
    vocabulario do 422 do boundary."""

    def __init__(self, path: str, ref: Any, codigo: str, *, achado: str = "", esperado: str = ""):
        self.path, self.ref, self.codigo = path, ref, codigo
        self.achado, self.esperado = achado, esperado
        super().__init__(
            f"lineage_reference_not_found:{path}:{ref}" if codigo == "nao_encontrada" else
            f"lineage_reference_mismatch:{path}:{ref}:found={achado}:expected={esperado}")


@dataclass(frozen=True)
class FatoDeOrigem:
    """O que o CORE devolveu para uma referencia. Todo campo e LIDO dele."""

    event_id: str
    event_type: str | None
    producer: str | None
    scale: str | None
    observed_at: str | None


@dataclass(frozen=True)
class Origens:
    """`resolvidas`: caminho concreto (`candidates[0].evidence_refs[1]`) -> fato.
    `descobertas`: caminhos opcionais sem referencia nenhuma, isto e, UNCOVERED."""

    resolvidas: dict = field(default_factory=dict)
    descobertas: tuple = ()


@dataclass(frozen=True)
class Decisao:
    """A autoridade sob a qual uma decisao COMECOU: a epoca vigente lida do CORE
    no inicio do ato, nao no momento de publicar (registry 2.16.0, EPOCA (1)).

    Ler no publish() deixaria o produtor zumbi passar: ele decidiu sob a epoca
    velha e publicaria com a nova. E nao e a epoca carimbada na CAUSA: essa e o
    proxy que o titular recusou (opcao B) -- causa antiga com decisao iniciada
    sob a epoca nova e legitima.
    """

    authority_epoch: int
    observada_em: str
    # repr=False: o token nao vai para log por acidente.
    decision_token: str | None = field(default=None, repr=False)
    token_seq: int | None = None
    recurso: str | None = None


class ConformanceError(FederationError):
    """Envelope reprovado em G1-G5 antes de sair para a rede."""


# ---------------------------------------------------------------------------
# Configuracao — fail-closed, invariante do liceu.suppliers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FederationConfig:
    api_url: str
    api_secret: str
    producer_id: str
    instance_id: str
    scope: str
    strict_contract_resolution: bool = True

    @staticmethod
    def from_env(producer_id: str, scope: str,
                 instance_id: str | None = None) -> "FederationConfig":
        """Le do ambiente. Falha FECHADO: sem default, sem localhost.

        Este metodo e a razao de o SDK existir. Nove dos quinze monolitos
        faziam `os.getenv(X, "http://localhost:...")` — e um deles publicava
        com sucesso aparente contra um endereco que nao era o Event Store.
        """
        faltando = [v for v in (ENV_URL, ENV_SECRET) if not os.getenv(v)]
        if faltando:
            raise ConfigError(
                f"configuracao federativa ausente: {', '.join(faltando)}. "
                f"O SDK falha fechado por decisao constitucional: nao existe "
                f"default para localhost nem credencial embutida."
            )
        for alias in ("FEDERATION_API_URL", "CANONICAL_SERVICE_SECRET"):
            if os.getenv(alias):
                raise ConfigError(
                    f"{alias} e alias proibido. Use {ENV_URL} / {ENV_SECRET}. "
                    f"Aliases criam configuracao que funciona em um monolito "
                    f"e falha em todos os outros."
                )
        if not producer_id.startswith("liceu."):
            raise ConfigError(f"producer_id fora do padrao canonico: {producer_id}")
        return FederationConfig(
            api_url=os.environ[ENV_URL].rstrip("/"),
            api_secret=os.environ[ENV_SECRET],
            producer_id=producer_id,
            # producer_id != instance_id. A localizacao vive aqui, nunca
            # na identidade da autoridade.
            instance_id=instance_id or f"{producer_id}#local",
            scope=scope,
        )


# ---------------------------------------------------------------------------
# Determinismo — invariante do liceu.john
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> bytes:
    """Serializacao deterministica. Duas execucoes, mesmo byte, mesmo hash."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def envelope_fingerprint(envelope: dict) -> str:
    """Fingerprint sobre o envelope SEM o proprio campo, para ser estavel."""
    base = {k: v for k, v in envelope.items() if k != "envelope_fingerprint"}
    return hashlib.sha256(canonical_json(base)).hexdigest()


# Namespace fixo da identidade do fato (ADR-002). Trocar isto muda o event_id
# de TODO fato do ecossistema: e emenda de protocolo, nunca ajuste.
FACT_IDENTITY_NAMESPACE = uuid.UUID("c12e8bee-0673-5acb-bcc3-c01a431c838f")


def fact_identity(producer_id: str, contract_id: str, contract_version: str,
                  artifact_id: str) -> str:
    """A tupla constitucional do envelope canonico, em uma linha.

    E a UNICA definicao de "mesmo fato" no ecossistema. O CORE nao a
    recalcula; verifica consistencia de conteudo sob a chave que recebe.
    """
    for nome, valor in (("producer_id", producer_id), ("contract_id", contract_id),
                        ("contract_version", contract_version), ("artifact_id", artifact_id)):
        if not isinstance(valor, str) or not valor.strip():
            raise ConformanceError(
                f"{nome} vazio: sem identidade nao ha fato (ADR-002)")
    return f"{producer_id}|{contract_id}|{contract_version}|{artifact_id}"


def derive_event_id(producer_id: str, contract_id: str, contract_version: str,
                    artifact_id: str) -> str:
    """event_id deterministico: o mesmo ato produz o mesmo id, sempre."""
    return str(uuid.uuid5(FACT_IDENTITY_NAMESPACE,
                          fact_identity(producer_id, contract_id,
                                        contract_version, artifact_id)))


# ---------------------------------------------------------------------------
# Resolucao de contrato — cache de pre-voo, NUNCA autoridade
# ---------------------------------------------------------------------------

class ContractResolver:
    """Resolve contratos. A autoridade e o CORE; o registry local so
    antecipa a falha para nao gastar rede com envelope invalido."""

    def __init__(self, contract_registry: dict, http: Callable | None = None):
        self._local = contract_registry.get("contracts", {})
        self._http = http
        self._confirmado: set[str] = set()

    def resolve(self, contract_id: str, cfg: FederationConfig,
                contract_version: str | None = None) -> dict:
        """Resolve (contract_id, contract_version).

        Registry 2.0.0 e indexado por contract_id -> versao -> definicao.
        Sem versao pedida, usa a maior ACTIVE — nunca uma RETIRED.
        """
        versoes = self._local.get(contract_id)
        if versoes is None:
            raise ContractError(f"contract_id nao resolve localmente: {contract_id}")
        if contract_version is not None:
            ct = versoes.get(str(contract_version))
            if ct is None:
                raise ContractError(
                    f"contract_version {contract_version!r} nao existe para "
                    f"{contract_id}; conhecidas: {sorted(versoes)}")
        else:
            ativas = {v: d for v, d in versoes.items() if d.get("status") == "ACTIVE"}
            if not ativas:
                raise ContractError(
                    f"{contract_id} nao tem versao ACTIVE; publicacao nova bloqueada")
            ct = ativas[max(ativas, key=lambda v: [int(x) for x in v.split(".")])]
        if ct.get("status") == "RETIRED":
            raise ContractError(
                f"{contract_id}@{ct['contract_version']} esta RETIRED: "
                f"nao aceita publicacao nova")
        if cfg.strict_contract_resolution and contract_id not in self._confirmado:
            self._confirmar_no_core(contract_id, ct, cfg)
        return ct

    def _confirmar_no_core(self, contract_id: str, ct: dict,
                           cfg: FederationConfig) -> None:
        """Pergunta ao CORE se o contrato existe e bate. O registry local
        jamais substitui essa autoridade."""
        if self._http is None:
            raise ContractError(
                f"strict_contract_resolution exige transporte para confirmar "
                f"{contract_id} no CORE. O registry local e cache, nao autoridade."
            )
        v = ct["contract_version"]
        r = self._http("GET",
                       f"{cfg.api_url}/core-dna/contracts/{contract_id}/{v}",
                       None, cfg)
        if r.get("status") != 200:
            raise ContractError(
                f"CORE nao confirmou {contract_id}@{v} (HTTP {r.get('status')})")
        self._confirmado.add(contract_id)


# ---------------------------------------------------------------------------
# Referencias declaradas pelo contrato
# ---------------------------------------------------------------------------

def _pares(alvos: Any, onde: str) -> tuple:
    """[(event_type, producer)] declarados. Declaracao malformada e erro: lida
    como "nada a conferir", revogaria a exigencia parecendo cumpri-la."""
    if not isinstance(alvos, list) or not alvos:
        raise ContractError(f"{onde}: vazio ou nao e lista")
    pares = tuple((a.get("event_type"), a.get("producer")) if isinstance(a, dict) else (None, None)
                  for a in alvos)
    if not all(isinstance(x, str) and x for par in pares for x in par):
        raise ContractError(f"{onde}: exige event_type E producer")
    return pares


def _referencias(no: Any, segmentos: list, aqui: str = "") -> tuple[list, list]:
    """([(caminho concreto, valor)], [caminhos sem valor]) sob um `path` como
    `candidates[].evidence_refs`."""
    if no is None or no == []:
        return [], [".".join([aqui, *segmentos])]
    if isinstance(no, list):
        partes = [_referencias(x, segmentos, f"{aqui}[{i}]") for i, x in enumerate(no)]
        return [a for p in partes for a in p[0]], [v for p in partes for v in p[1]]
    if not segmentos:
        return [(aqui, no)], []
    chave = segmentos[0].removesuffix("[]")
    return _referencias(no.get(chave) if isinstance(no, dict) else None, segmentos[1:],
                        f"{aqui}.{chave}" if aqui else chave)


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------

@dataclass
class PublishResult:
    event_id: str
    envelope_fingerprint: str
    http_status: int
    jetstream_subject: str | None
    jetstream_ack: bool
    envelope: dict = field(repr=False, default_factory=dict)
    # kit #6 (0.5.0): o corpo da resposta do CORE deixa de ser descartado.
    # `idempotent` e None quando o servidor nao o informou — o produtor NAO
    # deve ler None como "fato novo".
    idempotent: bool | None = None
    violations: list = field(default_factory=list)
    conformance: dict = field(repr=False, default_factory=dict)
    # Os fatos que as referencias deste envelope citam, LIDOS do CORE (0.9.0).
    origens: Origens | None = None

    @property
    def outcome(self) -> str:
        """PUBLISHED | REPLAYED | UNKNOWN — pelo corpo, nunca pelo status HTTP
        (o CORE devolve 200 nos dois casos; ARCHIMEDES #26, HUB #9)."""
        if self.idempotent is None:
            return "UNKNOWN"
        return "REPLAYED" if self.idempotent else "PUBLISHED"


@dataclass
class TypeQueryResult:
    """Resultado de consulta por event_type pelo boundary oficial."""
    event_type: str
    items: list
    total: int
    returned: int
    # O servidor varre 5000 eventos ANTES de filtrar; `total` e pos-filtro,
    # entao a resposta nao revela se houve truncamento a montante.
    truncamento_indetectavel: bool = True


@dataclass
class VerificationResult:
    """Resultado deterministico de verify_persistence.

    NAO compara payload byte a byte: o servidor normaliza campos e descarta os
    que nao estao em FederationEventPublishRequest. Compara identidade e
    contrato, e RECOMPUTA o hash a partir do payload devolvido.
    """
    event_id: str
    persisted: bool
    campos_conferidos: dict = field(default_factory=dict)
    campos_nao_verificaveis: dict = field(default_factory=dict)
    motivo: str = ""


# Campos do LICEU Federation Envelope que o servidor canonico NAO aceita hoje
# (FederationEventPublishRequest). Enviados, sao descartados em silencio —
# mesma classe do campo `contract` do ARCHIMEDES.
CAMPOS_NAO_ACEITOS_PELO_SERVIDOR = {
    "producer_id": "servidor usa `producer`; o SDK mapeia no boundary",
    "payload_hash": "nao persistido; deve ser RECOMPUTADO do payload devolvido",
    "envelope_fingerprint": "nao persistido; nao verificavel server-side",
    "observed_at": "nao persistido",
    "emitted_at": "nao persistido",
}


class FederationClient:
    def __init__(self, cfg: FederationConfig, resolver: ContractResolver,
                 conformance, contract_registry: dict,
                 http: Callable | None = None, jetstream: Callable | None = None):
        self.cfg = cfg
        self.resolver = resolver
        self._conf = conformance          # modulo liceu_conformance
        self._cr = contract_registry
        self._http = http
        self._js = jetstream

    # -- construcao ---------------------------------------------------------
    def build_envelope(self, contract_id: str, payload: dict,
                       artifact_id: str, *, trace_id: str | None = None,
                       lineage: dict | None = None,
                       observed_at: str | None = None,
                       event_id: str | None = None,
                       decisao: "Decisao | None" = None,
                       scale: str | None = None) -> dict:
        cfg = self.cfg
        ct = self.resolver.resolve(contract_id, cfg)

        # Identidade ANTES de qualquer outra coisa (ADR-002): sem artifact_id
        # nao ha fato. `event_id=` e o gancho para quem deriva por regra
        # propria (era a subclasse DeterministicFederationClient do
        # ARCHIMEDES); o default e a regra do protocolo.
        fact_event_id = event_id or derive_event_id(
            cfg.producer_id, contract_id, ct["contract_version"], artifact_id)

        # Autoridade verificada ANTES de construir. G3 tambem revalida, mas
        # falhar aqui produz erro mais claro para quem chama.
        if cfg.producer_id not in ct["allowed_producers"]:
            raise ContractError(
                f"{cfg.producer_id} nao pode produzir {ct['event_type']}; "
                f"dono constitucional e {ct['owner']}")

        agora = datetime.datetime.now(datetime.timezone.utc).isoformat()
        env: dict[str, Any] = {
            "event_id": fact_event_id,
            "event_type": ct["event_type"],
            "producer_id": cfg.producer_id,
            "contract_id": contract_id,
            "contract_version": ct["contract_version"],
            "trace_id": trace_id or str(uuid.uuid4()),
            "artifact_id": artifact_id,
            "scope": cfg.scope,
            "payload": payload,
            "payload_hash": payload_hash(payload),
            "emitted_at": agora,
        }
        if observed_at:
            env["observed_at"] = observed_at

        # Lineage: apenas os campos que ESTE produtor pode emitir. O SDK nao
        # deixa o chamador contrabandear um campo de outra etapa.
        proibidos = set((ct.get("forbidden_envelope_fields") or {}).keys())
        for k, v in (lineage or {}).items():
            if k in proibidos:
                raise ConformanceError(
                    f"{cfg.producer_id} nao pode emitir {k} em "
                    f"{ct['event_type']}: "
                    f"{ct['forbidden_envelope_fields'][k].strip().splitlines()[0]}")
            env[k] = v

        # A ESCALA do fato (CC-08, contract registry 3.0.0). Vem do argumento
        # `scale=` ou, pela rota que o HUB ja usa, de lineage["scale"]. Os dois
        # e diferentes e erro: o SDK nao escolhe entre duas escalas. Nenhuma e
        # erro ANTES da rede -- o SDK nao aplica default, porque LOCAL inventado
        # e subdeclaracao silenciosa e o default pertence a normalizacao do CORE.
        via_lin = (lineage or {}).get("scale")
        if scale is not None and via_lin is not None and scale != via_lin:
            raise ConformanceError(
                f"scale={scale!r} e lineage['scale']={via_lin!r} divergem: "
                f"um fato, uma escala")
        escala = scale if scale is not None else via_lin
        if escala in (None, ""):
            raise ConformanceError(
                f"{cfg.producer_id} publicou {ct['event_type']} sem scale: desde o "
                f"contract registry 3.0.0 o fato declara a propria escala (CC-08)")
        env["scale"] = escala

        # A epoca da DECISAO entra antes do fingerprint, que cobre o envelope
        # inteiro: colada depois, o fingerprint mentiria sobre o que saiu.
        if decisao is not None:
            env["authority_epoch"] = decisao.authority_epoch

        env["envelope_fingerprint"] = envelope_fingerprint(env)
        return env

    # -- a autoridade sob a qual se decide ------------------------------------
    def decisao(self, recurso: str | None = None) -> Decisao:
        """Abre a decisao no CORE AGORA: ele emite o token, com a epoca vigente.
        Fail-closed.

        Chame ANTES de decidir, e passe o resultado ao publish(decisao=...). Uma
        decisao, um fato. Se a epoca avancar entre este instante e a publicacao, o
        CORE recusa (EpocaRevogadaError) e o produtor redecide -- e o que a opcao
        A compra.
        """
        if self._http is None:
            raise ReadError("transporte HTTP ausente: sem abrir a decisao no CORE nao ha decisao "
                            "com autoridade declarada, e o SDK nao inventa uma")
        pedido = {"resource": recurso} if recurso else {}
        r = self._http("POST", f"{self.cfg.api_url}/authority/decisions/open", pedido, self.cfg)
        if r.get("status") != 200:
            raise ReadError(f"abertura da decisao falhou: HTTP {r.get('status')}")
        corpo = r.get("body") if isinstance(r.get("body"), dict) else {}
        ep = corpo.get("authority_epoch")
        if not isinstance(ep, int) or isinstance(ep, bool) or ep < 1:
            raise ReadError(f"o CORE respondeu sem authority_epoch inteiro >= 1: {ep!r}")
        token, seq = corpo.get("decision_token"), corpo.get("token_seq")
        if not isinstance(token, str) or not token or not isinstance(seq, int) or isinstance(seq, bool):
            raise ReadError("o CORE abriu a decisao sem token emitido: sem ele o fato seria um inteiro")
        return Decisao(authority_epoch=ep,
                       observada_em=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       decision_token=token, token_seq=seq, recurso=corpo.get("resource"))

    # -- conformidade local -------------------------------------------------
    def validate(self, envelope: dict) -> None:
        """G1-G5 locais. Reutiliza o Conformance Kit: o SDK NAO reimplementa
        validacao — duas implementacoes divergiriam em algum momento."""
        try:
            self._conf.validar(envelope, self._cr)
        except self._conf.Rejeicao as e:
            raise ConformanceError(str(e)) from None

    # -- leitura canonica ---------------------------------------------------
    def get_event(self, event_id: str) -> dict:
        """Le um fato pelo boundary oficial. Fail-closed.

        NUNCA le banco. NUNCA cai para caminho alternativo. Se o boundary nao
        responde, o resultado e BLOCKED, nao um otimismo.

        O endpoint devolve {"status": "ok", "item": {...}}. Ler o envelope
        inteiro em vez do `item` foi o defeito real do get_event_by_id do
        ECONOTECH, que por isso sempre caia em varredura de 2000 eventos.
        """
        if self._http is None:
            raise ReadError(
                "transporte HTTP ausente. O SDK nao le banco nem usa caminho "
                "alternativo para verificar persistencia."
            )
        r = self._http("GET",
                       f"{self.cfg.api_url}/federation/events/{urllib.parse.quote(event_id, safe='')}",
                       None, self.cfg)
        if r.get("status") != 200:
            raise ReadError(
                f"leitura canonica falhou para {event_id}: HTTP {r.get('status')}",
                http_status=r.get("status"),
            )
        corpo = r.get("body") or {}
        item = corpo.get("item")
        if not isinstance(item, dict):
            raise ReadError(
                f"resposta sem `item` para {event_id}. NAO interpretar o envelope "
                f"da resposta como o evento."
            )
        return item

    # -- referencias: resolvidas na origem -----------------------------------
    def _origem(self, path: str, ref: Any, pares: tuple | None) -> FatoDeOrigem:
        """O fato citado, lido do CORE. `pares` None: o contrato nao diz o tipo,
        e so a existencia e conferida, como no boundary."""
        if not isinstance(ref, str) or not ref.strip():
            raise ReferenciaError(path, repr(ref), "nao_encontrada")
        try:
            item = self.get_event(ref)
        except ReadError as e:
            if e.http_status == 404:
                raise ReferenciaError(path, ref, "nao_encontrada") from None
            raise
        # So o event_id e identidade. O CORE acha a linha tambem pela chave dela
        # (`id`), e aceitar essa chave citaria um fato e gravaria outro na linhagem.
        if ref != item.get("event_id"):
            raise ReadError(f"o CORE devolveu {item.get('event_id')!r} para a referencia {ref!r}")
        fato = FatoDeOrigem(event_id=item["event_id"], event_type=item.get("event_type"),
                            producer=item.get("producer"), scale=item.get("scale"),
                            observed_at=item.get("observed_at"))
        if pares is not None and (fato.event_type, fato.producer) not in pares:
            raise ReferenciaError(path, ref, "divergente", achado=f"{fato.event_type}@{fato.producer}",
                                  esperado="|".join(f"{t}@{p}" for t, p in pares))
        return fato

    def resolver_referencias(self, envelope: dict) -> Origens:
        """Aplica ao envelope o que a versao do contrato declara sobre a causa e
        sobre as referencias do payload. Ver AS REFERENCIAS RESOLVEM NA ORIGEM."""
        cid, versao = envelope.get("contract_id"), envelope.get("contract_version")
        ct = ((self._cr.get("contracts") or {}).get(cid) or {}).get(versao)
        if not isinstance(ct, dict):
            raise ContractError(f"{cid}@{versao} nao existe no registry: sem ele nao ha o que resolver")
        # G4 primeiro: o que ainda faltar depois dele, o contrato deixou opcional.
        try:
            self._conf.validar_schema(envelope.get("payload"), ct["payload_schema"])
        except self._conf.Rejeicao as e:
            raise ConformanceError(str(e)) from None

        resolvidas, descobertas = {}, []
        causa_id = envelope.get("causation_id")
        chave = "causation_must_resolve_to"
        pares = _pares(ct[chave], f"{cid}@{versao}: {chave}") if chave in ct else None
        if causa_id is not None:
            causa = resolvidas["causation_id"] = self._origem("causation_id", causa_id, pares)
            try:
                self._conf.validar_descida(
                    [envelope, {"event_id": causa_id, "scale": causa.scale}], self._cr)
            except self._conf.Rejeicao as e:
                raise ConformanceError(str(e)) from None
        elif pares is not None:
            raise ConformanceError(f"{cid}@{versao}: causation_id ausente, e o contrato declara a causa")

        chave = "resolvable_refs"
        specs = ct.get(chave, [])
        if chave in ct and (not isinstance(specs, list) or not specs):
            raise ContractError(f"{cid}@{versao}: {chave} vazio ou nao e lista")
        for i, spec in enumerate(specs):
            onde = f"{cid}@{versao}: {chave}[{i}]"
            path = spec.get("path") if isinstance(spec, dict) else None
            if not isinstance(path, str) or not path:
                raise ContractError(f"{onde}: sem path")
            pares = _pares(spec.get("must_resolve_to"), onde)
            achadas, ausentes = _referencias(envelope["payload"], path.split("."))
            descobertas += ausentes
            for concreto, ref in achadas:
                resolvidas[concreto] = self._origem(concreto, ref, pares)
        return Origens(resolvidas, tuple(descobertas))

    def consumir(self, event_id: str) -> tuple[dict, Origens]:
        """Le um fato e resolve as referencias DELE: (envelope gravado, origens)."""
        gravado = self.get_event(event_id).get("payload")
        if not isinstance(gravado, dict) or "contract_id" not in gravado:
            raise ReadError(f"{event_id}: o item nao traz o envelope gravado em `payload`")
        return gravado, self.resolver_referencias(gravado)

    def get_events_by_type(self, event_type: str, *, limit: int = 1,
                           offset: int = 0) -> "TypeQueryResult":
        """Lista fatos por event_type, do mais recente para o mais antigo.

        Substitui `SELECT ... FROM public.events WHERE event_type = %s
        ORDER BY created_at DESC LIMIT n` sem tocar banco.

        O servidor ordena por created_at DESC em _recent_serialized_events e
        depois filtra, entao items[0] equivale ao LIMIT 1 da query direta.

        LIMITE CONHECIDO DO SERVIDOR: ele varre no maximo 5000 eventos recentes
        ANTES de filtrar por tipo. Se o ecossistema passar de 5000 eventos, um
        fato antigo do tipo pedido fica invisivel — e a resposta NAO permite
        detectar isso, porque `total` ja e o total pos-filtro. E a mesma classe
        do teto de 2000 do ECONOTECH. Por isso TypeQueryResult carrega
        `truncamento_indetectavel=True`: quem consome precisa saber que
        ausencia aqui nao prova inexistencia.
        """
        if self._http is None:
            raise ReadError(
                "transporte HTTP ausente. O SDK nao le banco nem usa caminho "
                "alternativo para consultar por tipo."
            )
        if limit < 1 or limit > 2000:
            raise ReadError(f"limit fora do aceito pelo servidor (1..2000): {limit}")

        url = (f"{self.cfg.api_url}/federation/events/by-type/{event_type}"
               f"?limit={limit}&offset={offset}")
        r = self._http("GET", url, None, self.cfg)
        if r.get("status") != 200:
            raise ReadError(
                f"consulta por tipo falhou para {event_type!r}: HTTP {r.get('status')}")
        corpo = r.get("body") or {}
        itens = corpo.get("items")
        if not isinstance(itens, list):
            raise ReadError(
                f"resposta sem `items` para {event_type!r}. NAO interpretar o "
                f"envelope da resposta como a lista.")
        return TypeQueryResult(
            event_type=event_type, items=itens,
            total=corpo.get("total", len(itens)),
            returned=corpo.get("returned", len(itens)))

    def get_latest_by_type(self, event_type: str) -> dict:
        """O fato mais recente do tipo. Fail-closed se nao houver nenhum.

        Ausencia NAO e sucesso com resultado vazio: e ReadError. Quem precisar
        tratar ausencia como caso valido usa get_events_by_type e inspeciona.
        """
        res = self.get_events_by_type(event_type, limit=1)
        if not res.items:
            raise ReadError(
                f"nenhum fato do tipo {event_type!r} no boundary canonico. "
                f"Ausencia nao prova inexistencia: o servidor varre no maximo "
                f"5000 eventos recentes antes de filtrar.")
        return res.items[0]

    def verify_persistence(self, resultado: "PublishResult") -> VerificationResult:
        """Prova que o fato esta durável no Event Store canonico.

        Substitui a leitura direta de banco. Compara IDENTIDADE e CONTRATO, e
        recomputa o hash do payload devolvido. Nao compara payload byte a byte.
        """
        env = resultado.envelope
        try:
            item = self.get_event(resultado.event_id)
        except ReadError as e:
            return VerificationResult(
                event_id=resultado.event_id, persisted=False,
                motivo=f"BLOCKED: {e}")

        conferidos, divergentes = {}, []
        for campo, esperado in (
            ("event_id", env.get("event_id")),
            ("contract_id", env.get("contract_id")),
            ("contract_version", env.get("contract_version")),
            ("event_type", env.get("event_type")),
            ("artifact_id", env.get("artifact_id")),
        ):
            obtido = item.get(campo)
            ok = obtido == esperado
            conferidos[campo] = ok
            if not ok:
                divergentes.append(f"{campo}: esperado {esperado!r}, obtido {obtido!r}")

        # producer_id do envelope <-> producer do servidor
        obtido_prod = item.get("producer") or item.get("producer_id")
        ok_prod = obtido_prod == env.get("producer_id")
        conferidos["producer"] = ok_prod
        if not ok_prod:
            divergentes.append(
                f"producer: esperado {env.get('producer_id')!r}, obtido {obtido_prod!r}")

        # hash RECOMPUTADO do payload devolvido, nao lido de campo armazenado
        ok_hash = payload_hash(item.get("payload", {})) == env.get("payload_hash")
        conferidos["payload_hash_recomputado"] = ok_hash
        if not ok_hash:
            divergentes.append("payload_hash recomputado nao confere")

        return VerificationResult(
            event_id=resultado.event_id,
            persisted=all(conferidos.values()),
            campos_conferidos=conferidos,
            campos_nao_verificaveis=dict(CAMPOS_NAO_ACEITOS_PELO_SERVIDOR),
            motivo="" if all(conferidos.values()) else "; ".join(divergentes))

    # -- publicacao ---------------------------------------------------------
    def publish(self, contract_id: str, payload: dict, artifact_id: str,
                **kw) -> PublishResult:
        env = self.build_envelope(contract_id, payload, artifact_id, **kw)
        self.validate(env)                       # falha ANTES da rede

        if self._http is None:
            raise ConfigError("transporte HTTP ausente — o SDK nao publica "
                              "por caminho alternativo nem grava localmente")
        origens = self.resolver_referencias(env)  # idem: nada sai com origem errada

        # O servidor usa `producer`; o envelope canonico usa `producer_id`.
        # Mapear no boundary evita que o campo seja descartado em silencio.
        corpo = dict(env)
        corpo["producer"] = corpo.get("producer_id")
        decisao = kw.get("decisao")
        if decisao is not None and decisao.decision_token:
            corpo["decision_token"] = decisao.decision_token
        r = self._http("POST", f"{self.cfg.api_url}/federation/events/publish",
                       corpo, self.cfg)

        # 409 — colisao de event_id com semantica divergente.
        #
        # PROIBIDO, e o SDK nao faz nada disso:
        #   - reenviar com event_id novo: esconderia o conflito e criaria dois
        #     fatos onde o produtor via um
        #   - retry com backoff: 409 nao e transitorio
        #   - alterar producer_id para obter mais detalhe: e exatamente o ataque
        #     que o modo SELF do CORE precisa impedir
        #   - gravar localmente: P04, BLOCKED e a resposta correta
        if r.get("status") == 409:
            corpo_erro = r.get("body") or {}
            # 409 de EPOCA nao e colisao: o detail do CORE nomeia a regra. Lido
            # antes da colisao, que e o 409 sem regra de epoca.
            detalhe = corpo_erro.get("detail") if isinstance(corpo_erro, dict) else None
            regra = detalhe.get("code") if isinstance(detalhe, dict) else None
            if regra in ("decision_token_stale", "decision_token_superseded"):
                raise EpocaRevogadaError(
                    f"o CORE recusou {env['event_id']} pelo token ({regra}): {detalhe.get('message')}. "
                    f"Redecida: ato novo, nunca o mesmo fato recarimbado.",
                    regra=regra, epoca_da_decisao=detalhe.get("token_epoch"),
                    epoca_vigente=detalhe.get("current_epoch"))
            if isinstance(regra, str) and regra.startswith("decision_token_"):
                raise TokenDeDecisaoError(
                    f"o CORE recusou {env['event_id']} pelo token ({regra}): {detalhe.get('message')}",
                    regra=regra)
            if regra in ("authority_epoch_stale", "authority_epoch_ahead"):
                raise EpocaRevogadaError(
                    f"o CORE recusou {env['event_id']} por epoca ({regra}): decidido sob "
                    f"{detalhe.get('received_epoch')!r}, vigente {detalhe.get('current_epoch')!r}. "
                    f"Redecida sob a epoca vigente -- ato novo, nunca o mesmo fato recarimbado.",
                    regra=regra, epoca_da_decisao=detalhe.get("received_epoch"),
                    epoca_vigente=detalhe.get("current_epoch"))
            raise CollisionError(
                f"event_id {env['event_id']} colidiu com fato de semantica "
                f"divergente. BLOCKED: a correcao e humana.",
                event_id=corpo_erro.get("event_id") or env["event_id"],
                diverging_fields=corpo_erro.get("diverging_fields"),
                conflict_token=corpo_erro.get("conflict_token", ""),
                mode=("SELF" if "diverging_values" in corpo_erro else "FOREIGN"))

        if r.get("status") not in (200, 201):
            raise FederationError(
                f"publicacao canonica falhou: HTTP {r.get('status')} "
                f"{r.get('body', '')}")

        # kit #6: o corpo diz se foi fato novo ou replay, e o que o
        # conformance do CORE viu. Ate 0.4.0 isto era descartado e o produtor
        # rotulava pelo status HTTP — errado, porque o CORE devolve 200 nos
        # dois casos.
        corpo_resp = r.get("body") if isinstance(r.get("body"), dict) else {}
        idempotent = corpo_resp.get("idempotent")
        conformance = corpo_resp.get("conformance") if isinstance(corpo_resp.get("conformance"), dict) else {}
        violations = list(conformance.get("violations") or [])

        # MESMO fato pelo segundo caminho. Nao ha novo event_id, nao ha novo
        # fingerprint, nao ha nova identidade.
        subject, ack = None, False
        if self._js is not None:
            subject = f"{env['event_type']}"
            ack = bool(self._js(subject, env))

        return PublishResult(
            event_id=env["event_id"],
            envelope_fingerprint=env["envelope_fingerprint"],
            http_status=r["status"],
            jetstream_subject=subject,
            jetstream_ack=ack,
            envelope=env,
            idempotent=bool(idempotent) if idempotent is not None else None,
            violations=violations,
            conformance=conformance,
            origens=origens,
        )


# ---------------------------------------------------------------------------
# Self-test — sem rede, com transportes falsos, mas com o mesmo caminho de codigo
# ---------------------------------------------------------------------------

def _self_test() -> int:
    import yaml
    import liceu_conformance as conf

    cr = yaml.safe_load(open("liceu_contract_registry.yaml", encoding="utf-8"))

    # Os fatos que as recomendacoes abaixo citam, na forma do CORE.
    origens = {i: {"event_id": i, "event_type": t, "producer": p, "scale": "REGIONAL"}
               for i, t, p in (
                   ("c1", "archimedes.planning.state.authoritative", "liceu.archimedes"),
                   ("c-estado-1", "archimedes.planning.state.authoritative", "liceu.archimedes"),
                   ("e1", "cefeida.evidence.published", "liceu.cefeida"),
                   ("ev-cefeida-1", "cefeida.evidence.published", "liceu.cefeida"))}

    def origem(metodo, url):
        fato = origens.get(url.rsplit("/federation/events/", 1)[-1])
        return {"status": 200, "body": {"item": fato}} if metodo == "GET" and fato else None

    enviados: list[dict] = []
    propagados: list[tuple[str, dict]] = []

    def http(metodo, url, body, cfg):
        if not url.startswith(cfg.api_url):
            return {"status": 400}
        # Autenticacao pelo secret do Event Store. JWT NUNCA e assinado aqui.
        assert cfg.api_secret, "secret ausente"
        if "/core-dna/contracts/" in url:
            return {"status": 200}
        if metodo == "GET":
            return origem(metodo, url) or {"status": 404}
        enviados.append(body)
        return {"status": 201}

    def jetstream(subject, env):
        propagados.append((subject, env))
        return True

    resultados: list[tuple[str, bool]] = []

    def caso(nome, esperado_ok, fn):
        try:
            fn()
            ok = True
            det = ""
        except FederationError as e:
            ok, det = False, f"{type(e).__name__}: {e}"
        acertou = ok == esperado_ok
        resultados.append((nome, acertou))
        print(f"  [{'OK  ' if acertou else 'FALHA'}] "
              f"{'aceito' if ok else 'rejeitado':10} {nome}")
        if det and not ok:
            print(f"           -> {det.splitlines()[0][:110]}")

    print(f"Federation SDK v{SDK_VERSION}\n")

    # -- fail-closed --------------------------------------------------------
    for v in (ENV_URL, ENV_SECRET, "FEDERATION_API_URL", "CANONICAL_SERVICE_SECRET"):
        os.environ.pop(v, None)
    caso("configuracao ausente -> falha fechado", False,
         lambda: FederationConfig.from_env("liceu.john", "continental"))

    os.environ[ENV_URL] = "https://core.liceu.local"
    os.environ[ENV_SECRET] = "s3cr3t"
    os.environ["FEDERATION_API_URL"] = "https://outro"
    caso("alias proibido presente -> rejeita", False,
         lambda: FederationConfig.from_env("liceu.john", "continental"))
    os.environ.pop("FEDERATION_API_URL")

    cfg = FederationConfig.from_env("liceu.john", "continental",
                                    instance_id="liceu.john#earth-01")
    resolver = ContractResolver(cr, http)
    cli = FederationClient(cfg, resolver, conf, cr, http, jetstream)

    # -- autoridade ---------------------------------------------------------
    cfg_opera = FederationConfig.from_env("liceu.opera", "continental")
    cli_opera = FederationClient(cfg_opera, ContractResolver(cr, http),
                                 conf, cr, http, jetstream)
    caso("OPERA publica recomendacao do JOHN -> rejeita", False,
         lambda: cli_opera.publish("liceu.john.recommendation",
             {"alternatives": [{"alternative_id": "A", "summary": "x"},
                               {"alternative_id": "B", "summary": "y"}],
              "recommended_alternative_id": "A", "confidence": 0.8,
              "rationale": [{"factor": "c", "weight": 1}],
              "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
             "art-1", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}))

    # -- lineage proibido ---------------------------------------------------
    caso("JOHN tenta emitir governance_decision_id -> rejeita", False,
         lambda: cli.publish("liceu.john.recommendation",
             {"alternatives": [{"alternative_id": "A", "summary": "x"},
                               {"alternative_id": "B", "summary": "y"}],
              "recommended_alternative_id": "A", "confidence": 0.8,
              "rationale": [{"factor": "c", "weight": 1}],
              "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
             "art-2", lineage={"causation_id": "c1", "decision_id": "d1",
                               "governance_decision_id": "g1"}))

    # -- G5 ------------------------------------------------------------------
    caso("JOHN recomenda alternativa inexistente -> rejeita", False,
         lambda: cli.publish("liceu.john.recommendation",
             {"alternatives": [{"alternative_id": "A", "summary": "x"},
                               {"alternative_id": "B", "summary": "y"}],
              "recommended_alternative_id": "Z", "confidence": 0.8,
              "rationale": [{"factor": "c", "weight": 1}],
              "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
             "art-3", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}))

    # -- escala do fato (CC-08) ------------------------------------------------
    _rec_ok = {"alternatives": [{"alternative_id": "A", "summary": "x"},
                                {"alternative_id": "B", "summary": "y"}],
               "recommended_alternative_id": "A", "confidence": 0.8,
               "rationale": [{"factor": "c", "weight": 1}],
               "evidence_refs": ["e1"], "method_version": "test-method/0.0",
               "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}}
    caso("ESCALA: JOHN publica sem scale -> rejeita ANTES da rede, sem default LOCAL", False,
         lambda: cli.publish("liceu.john.recommendation", _rec_ok, "art-esc-1",
                             lineage={"causation_id": "c1", "decision_id": "d1"}))
    caso("ESCALA: scale= e lineage['scale'] divergem -> rejeita", False,
         lambda: cli.build_envelope("liceu.john.recommendation", _rec_ok, "art-esc-2",
                                    lineage={"causation_id": "c1", "decision_id": "d1",
                                             "scale": "LOCAL"}, scale="REGIONAL"))
    _env_esc = cli.build_envelope("liceu.john.recommendation", _rec_ok, "art-esc-3",
                                  lineage={"causation_id": "c1", "decision_id": "d1"},
                                  scale="REGIONAL")
    caso("ESCALA: scale= chega ao envelope e entra no fingerprint", True,
         lambda: None if (_env_esc.get("scale") == "REGIONAL"
                          and _env_esc["envelope_fingerprint"] == envelope_fingerprint(
                              {k: v for k, v in _env_esc.items() if k != "envelope_fingerprint"}))
         else (_ for _ in ()).throw(ConformanceError("scale fora do envelope ou do fingerprint")))

    # -- referencias resolvidas na origem (SDK 0.9.0) -------------------------
    def _ref(artefato, causa="c1", evidencia="e1", escala="REGIONAL"):
        return cli.publish("liceu.john.recommendation", {**_rec_ok, "evidence_refs": [evidencia]}, artefato,
                           lineage={"causation_id": causa, "decision_id": "d1"}, scale=escala)
    caso("REFERENCIA: causa e evidencia existem e sao do tipo declarado", True, lambda: _ref("art-ref-1"))
    antes_ref = len(enviados)
    caso("REFERENCIA: evidencia que o CORE nao tem -> rejeita", False,
         lambda: _ref("art-ref-2", evidencia="nao-existe"))
    caso("REFERENCIA: a causa e uma evidencia, e o contrato pede o estado -> rejeita", False,
         lambda: _ref("art-ref-3", causa="e1"))
    origens["c1"]["scale"] = "LOCAL"
    caso("REFERENCIA: mesmo pedido, origem agora LOCAL -> a escala e lida do fato, rejeita", False,
         lambda: _ref("art-ref-1"))
    origens["c1"]["scale"] = "REGIONAL"
    ok_rede = len(enviados) == antes_ref
    resultados.append(("referencia recusada nao chega ao POST", ok_rede))
    print(f"  [{'OK  ' if ok_rede else 'FALHA'}] referencia   nenhuma das recusas chegou ao POST")

    # -- caminho feliz -------------------------------------------------------
    resultado: dict = {}

    def feliz():
        r = cli.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": "corredor A"},
                              {"alternative_id": "B", "summary": "corredor B"}],
             "recommended_alternative_id": "A", "confidence": 0.82,
             "rationale": [{"factor": "perdas", "weight": 0.6}],
             "evidence_refs": ["ev-cefeida-1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            "art-ok", lineage={"causation_id": "c-estado-1", "decision_id": "d1", "scale": "LOCAL"})
        resultado["r"] = r

    caso("JOHN publica recomendacao valida", True, feliz)

    # -- um fato, dois caminhos ---------------------------------------------
    r = resultado.get("r")
    if r:
        env_http = enviados[-1]
        subj, env_js = propagados[-1]
        mesmo = (env_http["event_id"] == env_js["event_id"] ==
                 r.event_id and
                 env_http["envelope_fingerprint"] ==
                 env_js["envelope_fingerprint"] == r.envelope_fingerprint)
        resultados.append(("HTTP e JetStream carregam o MESMO fato", mesmo))
        print(f"  [{'OK  ' if mesmo else 'FALHA'}] identidade   "
              f"HTTP e JetStream carregam o MESMO fato")
        print(f"           event_id={r.event_id[:8]}  "
              f"fingerprint={r.envelope_fingerprint[:16]}  subject={subj}")

        # Determinismo do fingerprint sobre o ENVELOPE CANONICO.
        # INVARIANTE: o mapeamento de boundary (producer_id -> producer) e
        # representacao de transporte e NAO pode alterar o fingerprint. Por isso
        # se recomputa sobre r.envelope, nunca sobre o corpo enviado no fio.
        det = envelope_fingerprint(r.envelope) == r.envelope_fingerprint
        wire_nao_altera = (env_js["envelope_fingerprint"] == r.envelope_fingerprint
                           and env_http.get("producer") == r.envelope["producer_id"])
        resultados.append(("fingerprint deterministico sobre o envelope canonico", det))
        resultados.append(("mapeamento de boundary nao altera o fingerprint", wire_nao_altera))
        print(f"  [{'OK  ' if det else 'FALHA'}] determinismo "
              f"fingerprint recomputavel sobre o envelope canonico")
        print(f"  [{'OK  ' if wire_nao_altera else 'FALHA'}] boundary     "
              f"mapeamento producer_id->producer nao altera o fingerprint")

    # -- o SDK nao publica por caminho alternativo ---------------------------
    cli_sem = FederationClient(cfg, ContractResolver(cr, http), conf, cr,
                               None, jetstream)
    caso("sem transporte HTTP -> nao grava por caminho alternativo", False,
         lambda: cli_sem.publish("liceu.john.recommendation",
             {"alternatives": [{"alternative_id": "A", "summary": "x"},
                               {"alternative_id": "B", "summary": "y"}],
              "recommended_alternative_id": "A", "confidence": 0.8,
              "rationale": [{"factor": "c", "weight": 1}],
              "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
             "art-4", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}))

    # -- registry local nao e autoridade -------------------------------------
    cli_off = FederationClient(cfg, ContractResolver(cr, None), conf, cr,
                               http, jetstream)
    caso("strict sem canal para o CORE -> registry local nao vira autoridade",
         False,
         lambda: cli_off.publish("liceu.john.recommendation",
             {"alternatives": [{"alternative_id": "A", "summary": "x"},
                               {"alternative_id": "B", "summary": "y"}],
              "recommended_alternative_id": "A", "confidence": 0.8,
              "rationale": [{"factor": "c", "weight": 1}],
              "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
             "art-5", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}))


    # -- leitura canonica (SDK 0.2.0) ---------------------------------------
    armazenado: dict = {}

    def http_com_leitura(metodo, url, body, cfg):
        if not url.startswith(cfg.api_url):
            return {"status": 400}
        assert cfg.api_secret, "secret ausente"
        if "/core-dna/contracts/" in url:
            return {"status": 200}
        if metodo == "POST" and "/federation/events/publish" in url:
            # o servidor guarda SO os campos que aceita, e usa `producer`
            aceitos = {"event_type", "payload", "event_id", "trace_id",
                       "artifact_id", "scope", "producer", "contract_id",
                       "contract_version", "causation_id", "decision_id"}
            armazenado[body["event_id"]] = {k: v for k, v in body.items()
                                            if k in aceitos}
            enviados.append(body)
            return {"status": 201}
        if metodo == "GET" and "/federation/events/by-type/" in url:
            tipo = url.split("/by-type/")[1].split("?")[0]
            lim = int(url.split("limit=")[1].split("&")[0]) if "limit=" in url else 200
            # o servidor ordena por created_at DESC antes de filtrar
            achados = [e for e in reversed(list(armazenado.values()))
                       if e.get("event_type") == tipo]
            fatia = achados[:lim]
            return {"status": 200, "body": {"status": "ok", "event_type": tipo,
                                            "total": len(achados),
                                            "returned": len(fatia),
                                            "items": fatia}}
        if metodo == "GET" and "/federation/events/" in url:
            eid = url.rsplit("/", 1)[-1]
            if eid in origens:
                return origem(metodo, url)
            if eid not in armazenado:
                return {"status": 404}
            return {"status": 200, "body": {"status": "ok",
                                            "item": armazenado[eid]}}
        return {"status": 400}

    cli_r = FederationClient(cfg, ContractResolver(cr, http_com_leitura), conf, cr,
                             http_com_leitura, jetstream)

    def publicar_e_verificar():
        res = cli_r.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            "art-read", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})
        v = cli_r.verify_persistence(res)
        if not v.persisted:
            raise ReadError(v.motivo)
        return v

    ver: dict = {}
    caso("publish + verify_persistence pelo boundary oficial", True,
         lambda: ver.update(v=publicar_e_verificar()))

    v = ver.get("v")
    if v:
        print(f"           campos conferidos: "
              f"{sum(v.campos_conferidos.values())}/{len(v.campos_conferidos)}"
              f"  | nao verificaveis server-side: "
              f"{len(v.campos_nao_verificaveis)}")

    # evento inexistente -> BLOCKED, nunca otimismo
    class _R:
        event_id = "nao-existe"; envelope_fingerprint = ""; envelope = {}
    v2 = cli_r.verify_persistence(_R())
    ok2 = (not v2.persisted) and v2.motivo.startswith("BLOCKED")
    resultados.append(("evento inexistente -> BLOCKED, nao otimismo", ok2))
    print(f"  [{'OK  ' if ok2 else 'FALHA'}] fail-closed  "
          f"leitura de evento inexistente resulta em BLOCKED")

    # sem transporte -> nao le banco, nao cai para caminho alternativo
    cli_nr = FederationClient(cfg, ContractResolver(cr, http), conf, cr, None, jetstream)
    try:
        cli_nr.get_event("qualquer"); ok3 = False
    except ReadError:
        ok3 = True
    resultados.append(("sem transporte -> get_event nao le banco", ok3))
    print(f"  [{'OK  ' if ok3 else 'FALHA'}] fail-closed  "
          f"get_event sem transporte nao degrada para banco local")

    # o servidor DESCARTA campos que nao aceita — provar que sabemos disso
    if v:
        desc = set(CAMPOS_NAO_ACEITOS_PELO_SERVIDOR)
        guardado = set(armazenado[v.event_id])
        ok4 = not (desc & guardado)
        resultados.append(("campos nao aceitos nao voltam do servidor", ok4))
        print(f"  [{'OK  ' if ok4 else 'FALHA'}] realidade    "
              f"payload_hash/fingerprint/emitted_at nao persistem no servidor")


    # -- consulta por tipo (SDK 0.3.0) --------------------------------------
    # Substitui a query direta do gate W89-A do BIM:
    #   SELECT ... WHERE event_type = %s ORDER BY created_at DESC LIMIT 1
    def _pub(tipo_evento, artifact):
        return cli_r.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            artifact, lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})

    r1 = _pub(None, "art-t1")
    r2 = _pub(None, "art-t2")

    q = cli_r.get_events_by_type("john.recommendation.generated", limit=1)
    ordem_ok = bool(q.items) and q.items[0]["event_id"] == r2.event_id
    resultados.append(("get_events_by_type devolve o mais recente primeiro", ordem_ok))
    print(f"  [{'OK  ' if ordem_ok else 'FALHA'}] ordenacao   "
          f"items[0] == ultimo publicado (equivale a ORDER BY created_at DESC LIMIT 1)")
    print(f"           total={q.total} returned={q.returned} "
          f"truncamento_indetectavel={q.truncamento_indetectavel}")

    latest = cli_r.get_latest_by_type("john.recommendation.generated")
    ok_latest = latest["event_id"] == r2.event_id
    resultados.append(("get_latest_by_type equivale a LIMIT 1", ok_latest))
    print(f"  [{'OK  ' if ok_latest else 'FALHA'}] equivalencia "
          f"get_latest_by_type reproduz a semantica da query do gate do BIM")

    caso("tipo inexistente -> ReadError, nao lista vazia silenciosa", False,
         lambda: cli_r.get_latest_by_type("tipo.que.nao.existe"))

    caso("limit acima do aceito pelo servidor -> rejeita", False,
         lambda: cli_r.get_events_by_type("john.recommendation.generated", limit=5000))

    cli_sq = FederationClient(cfg, ContractResolver(cr, http), conf, cr, None, jetstream)
    caso("sem transporte -> consulta por tipo nao le banco", False,
         lambda: cli_sq.get_events_by_type("john.recommendation.generated"))


    # -- colisao 409 (SDK 0.4.0) --------------------------------------------
    colidir = {"ativo": False}

    def http_com_colisao(metodo, url, body, cfg):
        if metodo == "POST" and "/federation/events/publish" in url and colidir["ativo"]:
            return {"status": 409, "body": {
                "detail": "event_id_collision_divergent_semantics",
                "event_id": body["event_id"],
                "diverging_fields": ["producer", "contract_version"],
                "conflict_token": "a1b2c3d4e5f6a7b8",
                "hint": "event_id e unico por produtor."}}
        return http_com_leitura(metodo, url, body, cfg)

    cli_c = FederationClient(cfg, ContractResolver(cr, http_com_colisao), conf, cr,
                             http_com_colisao, jetstream)

    def _pub_c():
        return cli_c.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": "x"},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            "art-col", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})

    colidir["ativo"] = True
    caso("409 do CORE -> CollisionError, nao sucesso", False, _pub_c)

    # o erro carrega os campos estruturados, sem vazar valor alheio
    try:
        _pub_c(); col = None
    except CollisionError as e:
        col = e
    ok_campos = bool(col) and col.diverging_fields == ["producer", "contract_version"] \
        and col.conflict_token == "a1b2c3d4e5f6a7b8" and col.mode == "FOREIGN"
    resultados.append(("CollisionError carrega diverging_fields e conflict_token", ok_campos))
    print(f"  [{'OK  ' if ok_campos else 'FALHA'}] estrutura   "
          f"CollisionError expoe campos do 409 sem valores alheios")
    if col:
        print(f"           {col.relatorio()}")

    # o relatorio nao pode conter valor de campo algum
    rel = col.relatorio() if col else ""
    sem_valor = "liceu.opera" not in rel and "1.0.0" not in rel
    resultados.append(("relatorio nao vaza valor de fato alheio", sem_valor))
    print(f"  [{'OK  ' if sem_valor else 'FALHA'}] privacidade "
          f"relatorio traz so nomes de campo e token opaco")

    # PROIBIDO: o SDK nao reenvia com event_id novo nem altera producer_id
    antes = len(enviados)
    try:
        _pub_c()
    except CollisionError:
        pass
    ok_sem_retry = len(enviados) == antes
    resultados.append(("SDK nao reenvia apos 409", ok_sem_retry))
    print(f"  [{'OK  ' if ok_sem_retry else 'FALHA'}] fail-closed "
          f"nenhuma republicacao automatica apos colisao")

    colidir["ativo"] = False
    caso("apos a colisao cessar, publicacao volta a funcionar", True, _pub_c)

    # -- identidade do fato (ADR-002, SDK 0.5.0) -----------------------------
    def _rec(artifact, resumo="x", **kw):
        return cli_r.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": resumo},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            artifact, lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}, **kw)

    ra = _rec("art-id-1")
    rb = _rec("art-id-1")
    rc = _rec("art-id-2")
    esperado = derive_event_id(cfg.producer_id, "liceu.john.recommendation",
                               ra.envelope["contract_version"], "art-id-1")
    ok_det = ra.event_id == rb.event_id == esperado and rc.event_id != ra.event_id
    resultados.append(("mesmo ato -> mesmo event_id; ato diferente -> outro", ok_det))
    print(f"  [{'OK  ' if ok_det else 'FALHA'}] identidade   "
          f"event_id derivado de producer|contract|version|artifact_id")
    print(f"           {ra.event_id[:8]} == {rb.event_id[:8]} != {rc.event_id[:8]}")

    # identidade e sobre o ATO, nao sobre o conteudo: conteudo diferente com o
    # mesmo artifact_id produz o MESMO event_id (e e o CORE quem recusa, 409)
    rd_env = cli_r.build_envelope("liceu.john.recommendation",
        {"alternatives": [{"alternative_id": "A", "summary": "OUTRO"},
                          {"alternative_id": "B", "summary": "y"}],
         "recommended_alternative_id": "A", "confidence": 0.8,
         "rationale": [{"factor": "c", "weight": 1}],
         "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
        "art-id-1", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})
    ok_conteudo = rd_env["event_id"] == ra.event_id and rd_env["payload_hash"] != ra.envelope["payload_hash"]
    resultados.append(("identidade nao depende do conteudo", ok_conteudo))
    print(f"  [{'OK  ' if ok_conteudo else 'FALHA'}] identidade   "
          f"payload diferente, mesmo artifact_id -> mesmo event_id (o 409 e do CORE)")

    rx = _rec("art-id-3", event_id="11111111-2222-5333-8444-555555555555")
    ok_gancho = rx.event_id == "11111111-2222-5333-8444-555555555555" \
        and envelope_fingerprint(rx.envelope) == rx.envelope_fingerprint
    resultados.append(("event_id= explicito prevalece e o fingerprint o cobre", ok_gancho))
    print(f"  [{'OK  ' if ok_gancho else 'FALHA'}] gancho       "
          f"event_id explicito substitui a derivacao (sem subclasse)")

    caso("artifact_id vazio -> sem identidade, sem fato", False,
         lambda: _rec(""))

    # -- corpo da resposta (kit #6) ----------------------------------------
    # Servidor que se comporta como o CORE com a guarda do ADR-002:
    # chave = event_id; mesmo hash -> replay; hash diferente -> 409.
    guardado: dict = {}

    def http_core_guarda(metodo, url, body, cfg):
        if metodo == "POST" and "/federation/events/publish" in url:
            ph = payload_hash(body["payload"])
            antigo = guardado.get(body["event_id"])
            if antigo is not None and antigo != ph:
                return {"status": 409, "body": {
                    "detail": "event_id_collision_divergent_semantics",
                    "event_id": body["event_id"],
                    "diverging_fields": ["payload_hash"],
                    "conflict_token": hashlib.sha256((antigo + ph).encode()).hexdigest()[:16],
                    "hint": "mesma identidade, conteudo diferente"}}
            replay = antigo is not None
            guardado[body["event_id"]] = ph
            return {"status": 200, "body": {
                "status": "published", "idempotent": replay,
                "conformance": {"mode": "ALERT", "valid": True, "violations": []}}}
        return http_com_leitura(metodo, url, body, cfg)

    cli_g = FederationClient(cfg, ContractResolver(cr, http_core_guarda), conf, cr,
                             http_core_guarda, jetstream)

    def _g(artifact, resumo="x"):
        return cli_g.publish("liceu.john.recommendation",
            {"alternatives": [{"alternative_id": "A", "summary": resumo},
                              {"alternative_id": "B", "summary": "y"}],
             "recommended_alternative_id": "A", "confidence": 0.8,
             "rationale": [{"factor": "c", "weight": 1}],
             "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
            artifact, lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})

    g1 = _g("art-g")
    g2 = _g("art-g")
    ok_corpo = (g1.idempotent is False and g1.outcome == "PUBLISHED"
                and g2.idempotent is True and g2.outcome == "REPLAYED"
                and g1.event_id == g2.event_id and g2.violations == []
                and g1.http_status == g2.http_status == 200)
    resultados.append(("PublishResult le idempotent/violations do corpo", ok_corpo))
    print(f"  [{'OK  ' if ok_corpo else 'FALHA'}] corpo        "
          f"1o publish PUBLISHED, 2o REPLAYED — mesmo HTTP 200, mesmo event_id")

    try:
        _g("art-g", resumo="conteudo NOVO"); col2 = None
    except CollisionError as e:
        col2 = e
    ok_409 = bool(col2) and col2.diverging_fields == ["payload_hash"] \
        and col2.event_id == g1.event_id
    resultados.append(("mesma identidade, conteudo diferente -> 409 -> CollisionError", ok_409))
    print(f"  [{'OK  ' if ok_409 else 'FALHA'}] guarda       "
          f"ato diferente sob a mesma identidade e recusado, nao silenciado")

    # servidor antigo (sem corpo): idempotent e None, outcome UNKNOWN — nunca
    # "PUBLISHED" por otimismo
    r_old = cli.publish("liceu.john.recommendation",
        {"alternatives": [{"alternative_id": "A", "summary": "x"},
                          {"alternative_id": "B", "summary": "y"}],
         "recommended_alternative_id": "A", "confidence": 0.8,
         "rationale": [{"factor": "c", "weight": 1}],
         "evidence_refs": ["e1"], "method_version": "test-method/0.0", "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}},
        "art-old", lineage={"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"})
    ok_unknown = r_old.idempotent is None and r_old.outcome == "UNKNOWN"
    resultados.append(("servidor sem corpo -> outcome UNKNOWN, nao PUBLISHED", ok_unknown))
    print(f"  [{'OK  ' if ok_unknown else 'FALHA'}] fail-closed  "
          f"sem `idempotent` na resposta o SDK nao afirma fato novo")

    # -- a decisao carrega a epoca (opcao A fase 1, registry 2.16.0, SDK 0.6.0) --
    estado = {"vigente": 1, "corpo_estado": None}
    enviados_a: list[dict] = []

    def http_epoca(metodo, url, body, cfg):
        if "/core-dna/contracts/" in url:
            return {"status": 200}
        if url.endswith("/authority/decisions/open"):
            estado["seq"] = estado.get("seq", 0) + 1
            corpo = estado["corpo_estado"] if estado["corpo_estado"] is not None else {
                "status": "ok", "authority_epoch": estado["vigente"], "token_seq": estado["seq"],
                "decision_token": f"emitido-{estado['seq']}", "resource": body.get("resource") or cfg.producer_id}
            return {"status": estado.get("status_abrir", 200), "body": corpo}
        if metodo == "GET":
            return origem(metodo, url) or {"status": 404}
        enviados_a.append(body)
        if estado.get("recusa_token"):
            return {"status": 409, "body": {"detail": dict(estado["recusa_token"])}}
        ep = body.get("authority_epoch")
        if ep is not None and ep != estado["vigente"]:
            regra = "authority_epoch_stale" if ep < estado["vigente"] else "authority_epoch_ahead"
            return {"status": 409, "body": {"detail": {"code": regra, "received_epoch": ep,
                                                       "current_epoch": estado["vigente"]}}}
        return {"status": 200, "body": {"idempotent": False}}

    cli_a = FederationClient(cfg, ContractResolver(cr, http_epoca), conf, cr, http_epoca, None)
    rec = {"alternatives": [{"alternative_id": "A", "summary": "x"},
                            {"alternative_id": "B", "summary": "y"}],
           "recommended_alternative_id": "A",
           "rationale": [{"factor": "c", "weight": 1}],
           "evidence_refs": ["e1"], "method_version": "test-method/0.0",
           "dissent": {"contributing_domains": ["cefeida"], "unanimous": True}}
    lin = {"causation_id": "c1", "decision_id": "d1", "scale": "LOCAL"}

    d1 = cli_a.decisao()
    env_d = cli_a.build_envelope("liceu.john.recommendation", rec, "art-epoca", lineage=lin, decisao=d1)
    ok_env = (env_d.get("authority_epoch") == 1
              and env_d["envelope_fingerprint"] == envelope_fingerprint(env_d))
    resultados.append(("a epoca da decisao entra no envelope ANTES do fingerprint", ok_env))
    print(f"  [{'OK  ' if ok_env else 'FALHA'}] decisao  authority_epoch no envelope, fingerprint coerente")

    caso("decidido sob a epoca vigente -> aceito", True,
         lambda: cli_a.publish("liceu.john.recommendation", rec, "art-epoca-1", lineage=lin, decisao=d1))

    estado["vigente"] = 2   # a Mae foi promovida DEPOIS de a decisao comecar
    try:
        cli_a.publish("liceu.john.recommendation", rec, "art-epoca-2", lineage=lin, decisao=d1)
        ok_rev = False
    except EpocaRevogadaError as e:
        ok_rev = (e.regra == "authority_epoch_stale" and e.epoca_da_decisao == 1 and e.epoca_vigente == 2)
    except FederationError:
        ok_rev = False   # CollisionError aqui era o defeito: o produtor nao saberia que foi revogado
    resultados.append(("decisao comecada sob epoca revogada -> EpocaRevogadaError, nao colisao", ok_rev))
    print(f"  [{'OK  ' if ok_rev else 'FALHA'}] rejeitado  decisao sob epoca revogada vira "
          f"EpocaRevogadaError (o produtor sabe e redecide)")

    caso("REDECIDIDO sob a epoca nova -> aceito", True,
         lambda: cli_a.publish("liceu.john.recommendation", rec, "art-epoca-3", lineage=lin,
                               decisao=cli_a.decisao()))

    env_sem = cli_a.build_envelope("liceu.john.recommendation", rec, "art-sem", lineage=lin)
    ok_sem = "authority_epoch" not in env_sem
    resultados.append(("sem decisao o envelope sai sem epoca (FASE 1: o CORE aceita com e sem)", ok_sem))
    print(f"  [{'OK  ' if ok_sem else 'FALHA'}] fase 1   sem decisao, sem authority_epoch (o CORE carimba)")

    estado["corpo_estado"] = {"status": "ok"}
    caso("o CORE responde sem authority_epoch -> decisao() falha fechado", False, cli_a.decisao)
    estado["corpo_estado"] = {"status": "ok", "authority_epoch": 2, "token_seq": 9}
    caso("o CORE abre a decisao sem token -> decisao() falha fechado", False, cli_a.decisao)
    estado["corpo_estado"] = None

    estado["status_abrir"] = 404   # CORE sem a rota: o SDK nao cai para ler a epoca
    caso("o CORE nao abre a decisao -> decisao() falha fechado", False, cli_a.decisao)
    estado["status_abrir"] = 200

    # -- o token da decisao (SDK 0.7.0) --
    d_tok = cli_a.decisao(recurso="estado-1")
    r_tok = cli_a.publish("liceu.john.recommendation", rec, "art-token-1", lineage=lin, decisao=d_tok)
    ok_post = enviados_a[-1].get("decision_token") == d_tok.decision_token and d_tok.recurso == "estado-1"
    resultados.append(("o token vai no corpo do POST", ok_post))
    print(f"  [{'OK  ' if ok_post else 'FALHA'}] token    vai no corpo do POST, com o recurso")
    ok_fora = ("decision_token" not in r_tok.envelope and d_tok.decision_token not in repr(d_tok)
               and r_tok.envelope_fingerprint == envelope_fingerprint(r_tok.envelope))
    resultados.append(("o token fica fora do envelope, do fingerprint e do repr", ok_fora))
    print(f"  [{'OK  ' if ok_fora else 'FALHA'}] token    fora do envelope, do fingerprint e do repr")

    for regra_t, classe, nome in (("decision_token_superseded", EpocaRevogadaError, "superado"),
                                  ("decision_token_stale", EpocaRevogadaError, "velho"),
                                  ("decision_token_unknown", TokenDeDecisaoError, "sem emissao"),
                                  ("decision_token_reused", TokenDeDecisaoError, "ja ligado"),
                                  ("decision_token_required", TokenDeDecisaoError, "ausente")):
        estado["recusa_token"] = {"code": regra_t, "message": "x", "token_epoch": 2, "current_epoch": 2}
        try:
            cli_a.publish("liceu.john.recommendation", rec, f"art-{regra_t}", lineage=lin, decisao=cli_a.decisao())
            ok_t = False
        except classe as e:
            ok_t = e.regra == regra_t
        except FederationError:
            ok_t = False
        estado["recusa_token"] = None
        resultados.append((f"token {nome} -> {classe.__name__}", ok_t))
        print(f"  [{'OK  ' if ok_t else 'FALHA'}] token    {nome} vira {classe.__name__}, nao colisao")

    def colisao_continua_colisao():
        def http_col(metodo, url, body, cfg):
            if "/core-dna/contracts/" in url:
                return {"status": 200}
            if metodo == "GET":
                return origem(metodo, url) or {"status": 404}
            return {"status": 409, "body": {"event_id": body.get("event_id"), "diverging_fields": ["payload_hash"]}}
        FederationClient(cfg, ContractResolver(cr, http_col), conf, cr, http_col, None).publish(
            "liceu.john.recommendation", rec, "art-col", lineage=lin)
    try:
        colisao_continua_colisao()
        ok_col = False
    except CollisionError:
        ok_col = True
    except FederationError:
        ok_col = False
    resultados.append(("409 sem regra de epoca continua CollisionError", ok_col))
    print(f"  [{'OK  ' if ok_col else 'FALHA'}] rejeitado  409 sem regra de epoca continua colisao")

    acertos = sum(1 for _, ok in resultados if ok)
    print(f"\n{acertos}/{len(resultados)} casos corretos")
    return 0 if acertos == len(resultados) else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(_self_test())
    print(__doc__)
