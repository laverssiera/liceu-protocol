#!/usr/bin/env python3
"""
LICEU 6.0 — Registry Consistency Checker
=========================================
Fase P2.2B

Prova a INTEGRIDADE INTERNA do protocolo, antes de qualquer runtime.

Os quatro artifacts referenciam uns aos outros. Sem um verificador, um
`allowed_producers` apontando para um producer_id que nao existe, ou um
`contract_version` fora de SemVer, so seria descoberto quando o SDK falhasse
em producao — ou pior, quando nao falhasse.

VERIFICACOES

  R01  os 15 producer_id SOBERANOS existem exatamente uma vez
  R01B classe de autoridade sem estado de dominio; 3 papeis declarados
  R0H  a fonte da publicacao permitida da Testemunha tem forma conferida:
       as tres proibicoes presentes, prefixos nao vazios e terminados em
       ponto, fail_closed declarado, e o voto no log repetindo as tres
  R02  producer_id segue o padrao canonico e nao carrega geografia
  R03  todo `owner` de evento resolve no Producer Registry
  R04  todo `allowed_producers` resolve no Producer Registry
  R05  todo contract_id do Event Registry resolve no Contract Registry
  R06  contract_version bate entre Event Registry e Contract Registry
  R07  event_type <-> contrato consistente nos dois sentidos
  R08  toda contract_version e SemVer estrito
  R09  toda referencia de payload_schema resolve
  R10  a cadeia de lineage nao tem conflito (exigido e proibido ao mesmo tempo)
  R0P  owner e allowed_producers do evento sao os do contrato e os da
       Constituicao: dono errado que existe no registro tambem e recusado
  R0Q  resolvable_refs tem forma que o boundary consegue aplicar: lista nao
       vazia, caminho que existe no payload_schema, alvo que o Event Registry
       conhece. Fonte vazia ou com caminho errado e ERRO, nunca "nada a resolver"
  R0R  causation_must_resolve_to tem forma que o boundary consegue aplicar:
       lista nao vazia, alvo que o Event Registry conhece, produtor que pode
       produzi-lo, e causation_id obrigatorio no envelope do mesmo contrato
  R0S  toda posicao da cadeia minima, menos a primeira, declara o vinculo com a
       anterior (causation_must_resolve_to ou resolvable_refs). Ausencia e ERRO
  R11  a cadeia causal minima esta completa e ordenada nos DOIS registries; campo exigido a
       montante e proibido a jusante so passa se estiver em
       lineage_chain.colisoes_sancionadas, com motivo e decisao (CC-54)
  R12  capacidades declaradas coerentes com o plano de autoridade
  R0I  IMPLEMENTED so com recibo de conformance contra produtor real
  R0J  toda versao ACTIVE de contrato declara implementation_status, e ele
       e IGUAL ao do evento que aponta para ela; a contagem de implementados
       e a posicao de cada elo da cadeia sao DERIVADAS daqui (CC-41)
  R0K  todo evento nao IMPLEMENTED diz o que falta: qual teste, o que falta,
       medido em qual commit. O repositorio e derivado do Producer Registry
  R0L  artefato governado cujo CONTEUDO mudou e cuja VERSAO declarada nao
       mudou e ERRO: o par versao -> sha256 de cada um mora em
       liceu_versoes_governadas.yaml e e conferido offline, sem git (CC-52)
  R0M  evento IMPLEMENTED exige, no Reconciliation Ledger, o bloco `promocao`:
       produtor medido, consumidor medido, runtime_verified e cada item de
       evidence_required ATENDIDO (com referencia) ou PENDENTE (com motivo).
       O ledger governa a montante (titular, 2026-11-30, CC-53 caminho A)
  R0N  a cadeia carrega UMA escala (CC-08): `scale` e obrigatorio no
       envelope_baseline; escala_canonica do Contract Registry == niveis de
       federation_scale da Constituicao, na mesma ordem; todo campo `scale`
       de payload usa essa escada; todo valor de territorial_scope tem
       entrada na traducao (null = pendente do titular, sai como AVISO)
  R0O  o teto de cada produtor e computado, nao prosa (CC-08):
       teto_externo <= teto_interno <= scale_max, com NENHUM = degrau zero
       e so nos tetos
  R00  integridade do pacote: todo artifact governado presente
  R0E  nenhum artifact governado tem chave duplicada: o YAML fica com a
       ULTIMA e descarta a primeira, SEM ERRO, e a regra perdida nao volta
  R0C  autoconsistencia da Constituicao: meta.versao == milestone.
       current_constitution_version (M1.baseline_constitution_version e
       historico e pode divergir de proposito)
  R13A todo artifact governado declara constitution_version
  R13B todo artifact governado declara constitution_sha256
  R13C todo hash declarado == constituicao fornecida
  R13D toda versao declarada == constituicao fornecida, OU ha declaracao
       explicita de compatibilidade

USO
    python3 liceu_registry_check.py
    python3 liceu_registry_check.py --json registry-consistency.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import datetime

import yaml

CHECKER_VERSION = "1.18.0"

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
PRODUCER_ID = re.compile(r"^liceu\.[a-z][a-z0-9-]*$")
# Geografia NUNCA entra no producer_id — vive em federation_id / node_id / scope
GEOGRAFIA = re.compile(r"\b(earth|terra|mars|marte|luna|moon|orbital|"
                       r"southamerica|europe|asia)\b", re.I)

ERRO, AVISO = "ERRO", "AVISO"


# ─────────────────────────────────────────── R0E: chave duplicada e regra perdida
# O YAML aceita a mesma chave duas vezes no mesmo mapa e fica com a ULTIMA, sem
# erro nenhum. Aconteceu de verdade em 2026-09-23: um segundo `allOf:` foi
# escrito no payload_schema de liceu.archimedes.planning-proposal, o primeiro —
# com a regra do study_basis — foi descartado em silencio, e nada acusou. So
# apareceu porque alguem foi MEDIR o resultado em vez de confiar no diff.
#
# Um artifact governado que perde uma regra sem avisar e a falha mais cara que
# este pacote pode ter: o contrato continua "valido", o boundary continua
# passando, e a regra simplesmente nao existe mais.
class ChaveDuplicada(Exception):
    """Carrega onde: (arquivo, linha, coluna, chave)."""

    def __init__(self, chave, marca):
        self.chave, self.marca = chave, marca
        super().__init__(f"chave duplicada {chave!r} na linha {marca.line + 1}, "
                         f"coluna {marca.column + 1}")


class LoaderEstrito(yaml.SafeLoader):
    """SafeLoader que RECUSA mapa com chave repetida, em qualquer profundidade."""


def _mapa_estrito(loader, node, deep=False):
    vistas = set()
    for chave_node, _ in node.value:
        # `<<: *ancora` e FUSAO, nao chave: aparece uma vez por ancora fundida e
        # e legitimo. Quem substitui a chave herdada depois esta usando o
        # mecanismo, nao duplicando. O SafeLoader resolve isso no
        # flatten_mapping, e por isso a conferencia acontece ANTES dele, sobre
        # as chaves que o autor de fato escreveu. Sem esta linha o loader
        # quebrava em todo YAML com ancora — achado ao liga-lo no genoma.
        if chave_node.tag == "tag:yaml.org,2002:merge":
            continue
        chave = loader.construct_object(chave_node, deep=deep)
        try:
            repetida = chave in vistas
        except TypeError:                       # chave nao hashavel: o YAML ja recusa
            repetida = False
        if repetida:
            raise ChaveDuplicada(chave, chave_node.start_mark)
        vistas.add(chave)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


LoaderEstrito.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapa_estrito)


def carregar_estrito(texto_ou_bytes):
    """`yaml.safe_load`, mas chave duplicada levanta ChaveDuplicada."""
    return yaml.load(texto_ou_bytes, LoaderEstrito)


class Resultado:
    def __init__(self):
        self.itens: list[tuple[str, str, str, str]] = []

    def add(self, regra, nivel, msg, detalhe=""):
        self.itens.append((regra, nivel, msg, detalhe))

    def ok(self, regra, msg):
        self.itens.append((regra, "OK", msg, ""))

    @property
    def erros(self):
        return [i for i in self.itens if i[1] == ERRO]

    @property
    def avisos(self):
        return [i for i in self.itens if i[1] == AVISO]


# P2.2E — artifacts que o protocolo EXIGE. Ausencia e erro, nunca omissao.
ARTIFACTS_GOVERNADOS = {
    "liceu_constitution.yaml": "lei",
    "liceu_producer_registry.yaml": "identidade",
    "liceu_contract_registry.yaml": "contratos e schemas",
    "liceu_event_registry.yaml": "eventos canonicos",
    "liceu_event_reconciliation_ledger.yaml": "migracao e historia",
}
FERRAMENTAL = {
    "liceu_registry_check.py": "consistencia dos registries",
    "liceu_conformance.py": "G1-G5",
    "liceu_federation_sdk.py": "publicacao canonica",
    "liceu_boundary_check.py": "conformidade estatica de fronteira",
    # Entrou no MANIFEST a mao na 0.17.0, e o gerador nao o conhecia: a
    # primeira regeneracao apagaria a linha em silencio, e o arquivo que
    # gera os vetores de contrato deixaria de ter identidade por byte.
    "liceu_contract_vectors.py": "vetores derivados do payload_schema",
    # CC-52: o par versao -> sha256 de cada artefato governado. Nao e
    # governado ele mesmo (nao declara constituicao): e o registro que a R0L le.
    "liceu_versoes_governadas.yaml": "par versao -> sha256 dos governados (R0L)",
}


def verificar_pacote(diretorio: str) -> Resultado:
    """R00 — roda ANTES de tudo. Um pacote incompleto nao e um pacote."""
    import os
    r = Resultado()
    faltando = [(f, p) for f, p in ARTIFACTS_GOVERNADOS.items()
                if not os.path.exists(os.path.join(diretorio, f))]
    for f, papel in faltando:
        r.add("R00", ERRO, f"artifact governado ausente: {f}", f"papel: {papel}")
    if not faltando:
        r.ok("R00", f"{len(ARTIFACTS_GOVERNADOS)} artifacts governados presentes")
    sem_ferr = [f for f in FERRAMENTAL
                if not os.path.exists(os.path.join(diretorio, f))]
    if sem_ferr:
        r.add("R00", AVISO, f"ferramental ausente: {sem_ferr}",
              "os gates correspondentes nao podem ser reproduzidos")
    return r


# R0L -- UMA VERSAO, UM CONTEUDO (CC-52).
#
# Entre 00:52 e 15:44 (UTC) de 30/11 o main carregou um Event Registry com um
# evento IMPLEMENTED declarando `versao: 1.10.0` -- a mesma string das tags
# v0.31.0 e v0.32.0, ambas com zero implementados. Quem fixasse "registro de
# eventos 1.10.0" nao tinha como saber qual conteudo tinha, e dois relatorios
# independentes contaram errado naquele dia. Medido no historico do main: a
# mesma string de versao nomeou mais de um conteudo CINCO vezes, em quatro dos
# cinco artefatos governados.
#
# A guarda e sobre CONTEUDO, nao sobre historia: o par versao -> sha256 fica
# registrado num arquivo do pacote, e quem recebe o pacote instalado, sem git,
# repete a conferencia com os arquivos na mao.
ARQ_VERSOES = "liceu_versoes_governadas.yaml"
CAMPO_DE_VERSAO = {
    "liceu_constitution.yaml": "versao",
    "liceu_producer_registry.yaml": "registry_version",
    "liceu_contract_registry.yaml": "registry_version",
    "liceu_event_registry.yaml": "versao",
    "liceu_event_reconciliation_ledger.yaml": "versao",
}


def _linha_de_versao(nome: str, b: bytes):
    """O match da PRIMEIRA linha `  <campo>: valor` (o meta vem primeiro)."""
    campo = CAMPO_DE_VERSAO[nome].encode()
    return re.search(rb"^  " + campo + rb":[ \t]*'?([^'\r\n]+?)'?[ \t]*$", b, re.M)


def versao_declarada(nome: str, b: bytes):
    m = _linha_de_versao(nome, b)
    return m.group(1).decode("utf-8") if m else None


def sha256_sem_versao(nome: str, b: bytes) -> str:
    """O conteudo com o VALOR da versao apagado: iguala dois arquivos que so
    diferem na propria versao, para que o bump vazio seja visivel."""
    m = _linha_de_versao(nome, b)
    if m:
        b = b[:m.start(1)] + b"<versao>" + b[m.end(1):]
    return hashlib.sha256(b).hexdigest()


def _rl(mapa: dict, conteudos: dict) -> tuple:
    """(erros, avisos, oks) da R0L. `conteudos`: nome -> bytes do arquivo."""
    erros, avisos, oks = [], [], []
    pares = (mapa or {}).get("pares") or {}
    for nome in CAMPO_DE_VERSAO:
        b = conteudos.get(nome)
        if b is None:
            continue                       # ausencia e da R00
        v = versao_declarada(nome, b)
        if v is None:
            erros.append(f"{nome}: nao declara {CAMPO_DE_VERSAO[nome]} no meta")
            continue
        par = (pares.get(nome) or {}).get(v)
        sha = hashlib.sha256(b).hexdigest()
        if not isinstance(par, dict):
            erros.append(f"{nome}: versao {v} sem par registrado em {ARQ_VERSOES} -- "
                         f"registre com --registrar-versoes")
            continue
        if par.get("sha256") != sha:
            erros.append(f"{nome}: o conteudo mudou e a versao declarada ({v}) nao -- "
                         f"registrado {str(par.get('sha256'))[:12]}, arquivo {sha[:12]}. Suba a versao")
            continue
        iguais = sorted(ov for ov, op in (pares.get(nome) or {}).items()
                        if ov != v and isinstance(op, dict)
                        and op.get("sha256_sem_versao") == sha256_sem_versao(nome, b))
        if iguais:
            avisos.append(f"{nome}: versao {v} so difere de {iguais} na propria versao (bump vazio: "
                          f"permitido, e dito -- ver meta.decisao_bump_vazio)")
        oks.append(f"{nome} {v}")
    return erros, avisos, oks


def registrar_versoes(diretorio: str) -> list:
    """Acrescenta o par da versao corrente de cada governado. NUNCA reescreve um
    par existente: versao ja registrada com outro conteudo e recusa."""
    import os
    cam = os.path.join(diretorio, ARQ_VERSOES)
    with open(cam, "rb") as fh:
        mapa = yaml.safe_load(fh.read().decode("utf-8"))
    feitos, recusas = [], []
    for nome in CAMPO_DE_VERSAO:
        with open(os.path.join(diretorio, nome), "rb") as fh:
            b = fh.read()
        v = versao_declarada(nome, b)
        par = {"sha256": hashlib.sha256(b).hexdigest(), "sha256_sem_versao": sha256_sem_versao(nome, b)}
        atual = mapa["pares"].setdefault(nome, {}).get(v)
        if atual is None:
            mapa["pares"][nome][v] = par
            feitos.append(f"{nome} {v}")
        elif atual["sha256"] != par["sha256"]:
            recusas.append(f"{nome} {v}: ja registrada com outro conteudo -- suba a versao")
    if recusas:
        raise SystemExit("RECUSA: " + "; ".join(recusas))
    with open(cam, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(CABECALHO_VERSOES)
        yaml.safe_dump(mapa, fh, allow_unicode=True, sort_keys=False, width=100)
    return feitos


CABECALHO_VERSOES = ("# LICEU 6.0 -- par versao -> sha256 de cada artefato governado (R0L, CC-52).\n"
                     "# Acrescente com: python liceu_registry_check.py --registrar-versoes\n"
                     "# Nunca edite um par existente: versao registrada nao muda de conteudo.\n")


def gerar_manifest(diretorio: str) -> dict:
    """MANIFEST com sha256 de cada peca. Torna o pacote autoverificavel."""
    import os
    m = {}
    for f in list(ARTIFACTS_GOVERNADOS) + list(FERRAMENTAL):
        cam = os.path.join(diretorio, f)
        if os.path.exists(cam):
            with open(cam, "rb") as fh:
                m[f] = hashlib.sha256(fh.read()).hexdigest()
    return m


def _folhas_da_lei(no, caminho=""):
    """(caminho, valor) de cada folha. Usado pela R0G para varrer portoes sem
    depender de onde eles moram na arvore — o par `depende_de`/`estado` do
    core_dna e o `P1_07B` do no core estao a 90 linhas de distancia um do outro,
    e procurar por caminho fixo foi como a varredura anterior os perdeu."""
    if isinstance(no, dict):
        for k, v in no.items():
            yield from _folhas_da_lei(v, f"{caminho}.{k}" if caminho else str(k))
    elif isinstance(no, list):
        for i, v in enumerate(no):
            yield from _folhas_da_lei(v, f"{caminho}[{i}]")
    else:
        yield caminho, no


def _r0h_falhas(inst) -> list:
    """R0H — a forma da FONTE da publicacao permitida da Testemunha.

    Devolve a lista de falhas, vazia quando a fonte esta bem formada. Vive
    separada de ``verificar`` para ser exercitada contra fontes defeituosas sem
    precisar de uma Constituicao sintetica: regra escrita ao lado do dado que a
    satisfaz esta sempre verde e nao prova nada.

    O que ela NAO faz: julgar se um prefixo "autoriza". Isso e semantica, nao
    forma, e uma regra que finge decidir semantica seria a proxima declaracao
    que ninguem le.
    """
    falhas = []
    TRES = ("nunca autoriza", "nunca estabelece teto", "nunca assume o papel da ativa")
    proib = inst.get("PROIBICOES") or []
    for exigida in TRES:
        if exigida not in proib:
            falhas.append(f"a proibicao {exigida!r} desapareceu de PROIBICOES")
    bloco = inst.get("PUBLICACAO_PERMITIDA")
    if not isinstance(bloco, dict):
        falhas.append(
            "PUBLICACAO_PERMITIDA ausente: sem ela o consumidor nao tem fonte e "
            "recusa TODA publicacao da Testemunha (fail-closed), e a proibicao "
            "volta a ser texto que ninguem le")
    else:
        pref = bloco.get("prefixos")
        if not isinstance(pref, list) or not pref:
            falhas.append("PUBLICACAO_PERMITIDA.prefixos ausente ou vazia")
        else:
            for x in pref:
                if not isinstance(x, str) or not x.strip():
                    falhas.append(
                        f"prefixo vazio ou nao-texto ({x!r}): casaria com QUALQUER "
                        f"event_type e revogaria a proibicao PARECENDO cumpri-la")
                elif not x.endswith("."):
                    falhas.append(
                        f"prefixo {x!r} nao termina em ponto: a intencao aqui e "
                        f"namespace, e event_type completo fecha a lista a um evento")
        if not str(bloco.get("fail_closed") or "").strip():
            falhas.append(
                "PUBLICACAO_PERMITIDA nao declara fail_closed: o que acontece na "
                "AUSENCIA da lista e parte da norma, nao detalhe de implementacao")
    voto = inst.get("VOTO_NO_LOG_DE_CONSENSO")
    if isinstance(voto, dict):
        nao_decide = voto.get("o_que_o_voto_NAO_decide") or []
        for exigida in TRES:
            if exigida not in nao_decide:
                falhas.append(
                    f"VOTO_NO_LOG_DE_CONSENSO permite votar mas nao diz que o voto "
                    f"NAO decide {exigida!r}: a permissao tem de repetir as tres "
                    f"proibicoes, senao as afrouxa por omissao")
        if voto.get("permitido") not in (True, False):
            falhas.append(
                "VOTO_NO_LOG_DE_CONSENSO.permitido nao e booleano: permissao "
                "ambigua nao e permissao")
    return falhas


# R0I — IMPLEMENTED SO COM CONFORMANCE TEST CONTRA PRODUTOR REAL (CC-41/CC-50).
#
# A regra do proprio Contract Registry (meta.regra) diz que "a promocao para
# implementado exige conformance test passando contra produtor real". Ate
# 2026-11-29 nada a lia: o campo implementation_status aceitava IMPLEMENTED
# com conformance_tests: [] -- a regra era prosa num campo de texto. Esta
# guarda confere a FORMA do recibo, que e o que um verificador offline pode
# conferir: quem rodou (repo e sha do produtor), onde (run e job da CI), o
# que (o teste) e contra o que (PRODUTOR_REAL, nunca fixture nem duble). Que o
# run EXISTA e tenha passado se confere fora daqui, contra a API -- e isso e
# declarado em vez de fingido.
STATUS_DE_IMPLEMENTACAO = {
    "DECLARED_BUT_NOT_IMPLEMENTED", "IMPLEMENTED", "DECLARED_WRONG_OWNER",
    "NAO_INICIADA", "EMITIDO_COMO_AUDITORIA_NAO_COMO_FATO",
}
RECIBO_DE_CONFORMANCE = ("forma", "repo", "producer_sha", "test", "passed_at", "contra")
# Duas formas de recibo, e a forma e campo OBRIGATORIO para que ninguem leia
# uma pela outra. CI: run e job do GitHub Actions, verificaveis pela API.
# LABORATORIO (decisao do titular, 2026-11-29): o recibo e um arquivo gravado
# num repositorio, identificado por repo + commit completo + caminho + sha256
# do arquivo -- ele prova DE ONDE veio e que nao mudou, nao que a execucao
# aconteceu como diz. E a forma mais fraca, e o veredito diz isso.
FORMAS_DE_RECIBO = {
    "CI": ("run_id", "job_id"),
    "LABORATORIO": ("recibo_repo", "recibo_commit", "recibo_path", "recibo_sha256"),
}


def _rimpl_falhas(ev: str, e: dict) -> list:
    """O que falta para o evento sustentar o implementation_status que declara."""
    st = e.get("implementation_status")
    if st not in STATUS_DE_IMPLEMENTACAO:
        return [f"{ev}: implementation_status {st!r} fora do vocabulario {sorted(STATUS_DE_IMPLEMENTACAO)}"]
    if st != "IMPLEMENTED":
        return []
    testes = e.get("conformance_tests")
    if not isinstance(testes, list) or not testes:
        return [f"{ev}: IMPLEMENTED sem conformance_tests -- a promocao exige conformance test "
                f"passando contra produtor real (meta.regra do Contract Registry)"]
    falhas = []
    for i, t in enumerate(testes):
        if not isinstance(t, dict):
            falhas.append(f"{ev}: conformance_tests[{i}] nao e um recibo")
            continue
        faltam = [k for k in RECIBO_DE_CONFORMANCE if not str(t.get(k) or "").strip()]
        if faltam:
            falhas.append(f"{ev}: conformance_tests[{i}] sem {faltam}")
            continue
        if t["contra"] != "PRODUTOR_REAL":
            falhas.append(f"{ev}: conformance_tests[{i}] contra {t['contra']!r} -- so PRODUTOR_REAL promove")
        if not re.fullmatch(r"[0-9a-f]{40}", str(t["producer_sha"])):
            falhas.append(f"{ev}: conformance_tests[{i}].producer_sha nao e sha completo de 40 hex")
        forma = t["forma"]
        if forma not in FORMAS_DE_RECIBO:
            falhas.append(f"{ev}: conformance_tests[{i}].forma {forma!r} fora de {sorted(FORMAS_DE_RECIBO)}")
            continue
        faltam = [k for k in FORMAS_DE_RECIBO[forma] if not str(t.get(k) or "").strip()]
        if faltam:
            falhas.append(f"{ev}: conformance_tests[{i}] ({forma}) sem {faltam}")
            continue
        if forma == "CI":
            for k in ("run_id", "job_id"):
                if not re.fullmatch(r"[0-9]+", str(t[k])):
                    falhas.append(f"{ev}: conformance_tests[{i}].{k} nao e id numerico de execucao")
        else:
            if not re.fullmatch(r"[0-9a-f]{40}", str(t["recibo_commit"])):
                falhas.append(f"{ev}: conformance_tests[{i}].recibo_commit nao e sha completo de 40 hex")
            if not re.fullmatch(r"[0-9a-f]{64}", str(t["recibo_sha256"])):
                falhas.append(f"{ev}: conformance_tests[{i}].recibo_sha256 nao e sha256 de 64 hex")
    return falhas


# R0J -- O ESTADO DE IMPLEMENTACAO POR CONTRATO, LIDO POR MAQUINA (CC-41).
#
# Ate a 2.16.0 o Contract Registry declarava o proprio estado em PROSA, em
# meta.status ("0/7 implementados"), e nada o cruzava com o implementation_status
# por evento nem com o contador da cadeia. Agora cada versao ACTIVE carrega o
# campo, no MESMO vocabulario do Event Registry. Como o mesmo valor vive em dois
# artefatos, a igualdade e CONFERIDA (ADR-002: duas fontes divergem mesmo
# escritas iguais). Contrato sem evento no registry (os 2 do CEA) nao pode ser
# IMPLEMENTED: o recibo de conformance mora no evento, e sem evento nao ha recibo.
def _rj_falhas(contract_reg: dict, event_reg: dict) -> list:
    falhas = []
    eventos = event_reg.get("events") or {}
    for cid, vs in (contract_reg.get("contracts") or {}).items():
        for v, d in vs.items():
            if d.get("status") != "ACTIVE":
                continue
            st = d.get("implementation_status")
            if st is None:
                falhas.append(f"{cid}@{v}: versao ACTIVE sem implementation_status -- estado de "
                              f"implementacao em prosa nao e lido por ninguem")
                continue
            if st not in STATUS_DE_IMPLEMENTACAO:
                falhas.append(f"{cid}@{v}: implementation_status {st!r} fora do vocabulario")
                continue
            ev = d.get("event_type")
            e = eventos.get(ev)
            if e is None:
                if st == "IMPLEMENTED":
                    falhas.append(f"{cid}@{v}: IMPLEMENTED sem evento no Event Registry -- o recibo "
                                  f"de conformance mora no evento, e sem evento nao ha recibo")
                continue
            if e.get("contract_id") == cid and str(e.get("contract_version")) == str(v) \
                    and e.get("implementation_status") != st:
                falhas.append(f"{cid}@{v}: implementation_status {st!r} diverge do evento {ev} "
                              f"({e.get('implementation_status')!r})")
    return falhas


def contagem_derivada(contract_reg: dict, event_reg: dict) -> dict:
    """Quantos contratos ativos estao IMPLEMENTED, e o estado de cada posicao 1..5."""
    ativos = [(cid, v, d) for cid, vs in (contract_reg.get("contracts") or {}).items()
              for v, d in vs.items() if d.get("status") == "ACTIVE"]
    impl = sorted(f"{cid}@{v}" for cid, v, d in ativos if d.get("implementation_status") == "IMPLEMENTED")
    posicoes = {}
    for ev, e in (event_reg.get("events") or {}).items():
        p = e.get("posicao_na_cadeia")
        if isinstance(p, int) and p >= 1:
            posicoes[p] = (ev, e.get("implementation_status"))
    return {"ativos": len(ativos), "implementados": impl, "posicoes": dict(sorted(posicoes.items()))}


# R0K -- O QUE FALTA PARA IMPLEMENTED, POR EVENTO (CC-41).
#
# Evento nao IMPLEMENTED diz qual teste, o que falta e em qual commit isso foi
# medido. Sem a data e o commit, "falta X" e opiniao sem idade. O repositorio NAO
# se escreve: deriva do owner pelo Producer Registry. Evento IMPLEMENTED nao
# carrega o bloco: o que faltava deixou de faltar, e o bloco envelheceria calado.
def _rk_falhas(event_reg: dict) -> list:
    falhas = []
    for ev, e in (event_reg.get("events") or {}).items():
        p = e.get("para_implemented")
        if e.get("implementation_status") == "IMPLEMENTED":
            if p is not None:
                falhas.append(f"{ev}: IMPLEMENTED ainda carrega para_implemented -- o que faltava "
                              f"deixou de faltar, e o bloco envelheceria calado")
            continue
        if not isinstance(p, dict):
            falhas.append(f"{ev}: {e.get('implementation_status')} sem para_implemented -- "
                          f"o que falta para IMPLEMENTED nao esta escrito em lugar nenhum")
            continue
        falta = p.get("falta")
        med = p.get("medido_em") or {}
        if not str(p.get("teste") or "").strip():
            falhas.append(f"{ev}: para_implemented sem teste")
        if not isinstance(falta, list) or not falta or not all(str(x).strip() for x in falta):
            falhas.append(f"{ev}: para_implemented sem a lista do que falta")
        if not re.fullmatch(r"[0-9a-f]{40}", str(med.get("commit") or "")):
            falhas.append(f"{ev}: para_implemented.medido_em.commit nao e sha completo de 40 hex")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(med.get("data") or "")):
            falhas.append(f"{ev}: para_implemented.medido_em.data nao e AAAA-MM-DD")
    return falhas


def repositorio_do(owner: str, prod_reg: dict):
    p = (prod_reg.get("producers") or {}).get(owner) or {}
    if p.get("repository"):
        return p["repository"]
    h = p.get("hosted_in")
    return ((prod_reg.get("producers") or {}).get(h) or {}).get("repository") if h else None


def o_que_falta(event_reg: dict, prod_reg: dict) -> list:
    linhas = []
    for ev, e in (event_reg.get("events") or {}).items():
        p = e.get("para_implemented") or {}
        linhas.append({"evento": ev, "posicao": e.get("posicao_na_cadeia"),
                       "status": e.get("implementation_status"), "produtor": e.get("owner"),
                       "repositorio": repositorio_do(e.get("owner"), prod_reg),
                       "teste": p.get("teste"), "falta": p.get("falta") or [],
                       "medido_em": (p.get("medido_em") or {}).get("commit")})
    return linhas


# R0M -- A PROMOCAO PASSA PELO LEDGER (CC-53, caminho A, decisao do titular).
#
# O `cadeia_auditavel` do ledger declara a ordem RECONCILIATION LEDGER -> EVENT
# REGISTRY, e as PRs #52, #53 e #54 promoveram o elo 1 no registry sem tocar no
# ledger: ele era o unico lugar do ecossistema onde o elo 1 nao tinha acontecido.
# Um artefato que se diz a montante e e ignorado e a classe 8. Os campos de
# discovery NAO sao exigidos aqui: sao o snapshot gerado em 2026-08-29, e o
# gerador nao existe mais para os reexecutar. O que se exige e o bloco
# `promocao`, que e medicao com recibo.
ESTADOS_DE_EVIDENCIA = {"ATENDIDO": "referencia", "PENDENTE": "motivo"}


def _entrada_no_ledger(ledger: dict, ev: str):
    for k, bloco in (ledger or {}).items():
        if k != "meta" and isinstance(bloco, dict) and isinstance(bloco.get(ev), dict):
            return bloco[ev]
    return None


def _rm_falhas(event_reg: dict, ledger: dict) -> list:
    falhas = []
    for ev, e in (event_reg.get("events") or {}).items():
        if e.get("implementation_status") != "IMPLEMENTED":
            continue
        ent = _entrada_no_ledger(ledger, ev)
        if ent is None:
            falhas.append(f"{ev}: IMPLEMENTED sem entrada no Reconciliation Ledger, que governa a montante")
            continue
        p = ent.get("promocao")
        if not isinstance(p, dict):
            falhas.append(f"{ev}: IMPLEMENTED e o ledger nao registra a promocao "
                          f"(discovery_status {ent.get('discovery_status')!r}) -- o ledger e a montante")
            continue
        prods = p.get("produtor_medido")
        if not isinstance(prods, list) or not prods or not all(
                isinstance(x, dict) and re.fullmatch(r"[0-9a-f]{40}", str(x.get("producer_sha") or ""))
                for x in prods):
            falhas.append(f"{ev}: promocao sem produtor_medido com producer_sha completo")
        if not isinstance(p.get("consumidor_medido"), list):
            falhas.append(f"{ev}: promocao sem consumidor_medido (lista; vazia se nenhum foi medido)")
        if not isinstance(p.get("runtime_verified"), bool):
            falhas.append(f"{ev}: promocao sem runtime_verified booleano")
        itens = p.get("evidence_required")
        pedidos = [str(x) for x in (ent.get("evidence_required") or [])]
        if not isinstance(itens, list):
            falhas.append(f"{ev}: promocao sem evidence_required")
            continue
        vistos = set()
        for i, it in enumerate(itens):
            est = it.get("estado") if isinstance(it, dict) else None
            if est not in ESTADOS_DE_EVIDENCIA:
                falhas.append(f"{ev}: evidence_required[{i}] sem estado ATENDIDO|PENDENTE")
                continue
            if not str(it.get(ESTADOS_DE_EVIDENCIA[est]) or "").strip():
                falhas.append(f"{ev}: evidence_required[{i}] {est} sem {ESTADOS_DE_EVIDENCIA[est]}")
            vistos.add(str(it.get("item")))
        faltam = [x for x in pedidos if x not in vistos]
        if faltam:
            falhas.append(f"{ev}: a promocao nao responde a {faltam}, que o ledger exige")
        pend = [str(it.get("item")) for it in itens if isinstance(it, dict) and it.get("estado") == "PENDENTE"]
        if p.get("runtime_verified") is True and pend:
            falhas.append(f"{ev}: runtime_verified true com evidencia PENDENTE {pend}")
    return falhas


# R11, a parte das colisoes (CC-54). O aviso antigo trazia a propria
# justificativa ("esperado quando o campo pertence a etapa anterior") e
# imprimia a MESMA frase se a proibicao fosse indevida: comportamento observado
# escrito como principio, a classe 7 dentro do verificador. Agora a colisao
# legitima e uma decisao registrada, e a proxima, que ninguem examinou, e ERRO.
CAMPOS_DA_SANCAO = ("elo", "evento", "campo", "motivo", "decidida_em", "decidida_por")


# ---------------------------------------------------------------------------
# R0N / R0O -- ESCALA (CC-08, decisoes do titular de 2026-12-20: escada
# canonica `scale`, no ENVELOPE, NENHUM como degrau zero dos tetos).
# ---------------------------------------------------------------------------

def _rn_falhas(const: dict, contract_reg: dict) -> tuple:
    """(erros, avisos) da R0N."""
    erros, avisos = [], []
    ec = contract_reg.get("escala_canonica")
    if not isinstance(ec, dict) or not ec.get("degraus"):
        return ["Contract Registry sem escala_canonica.degraus: a cadeia nao declara qual escada carrega"], []
    degraus = list(ec["degraus"])
    base = (contract_reg.get("envelope_baseline") or {}).get("sempre_obrigatorios") or []
    if "scale" not in base:
        erros.append("envelope_baseline.sempre_obrigatorios nao exige `scale`: "
                     "os elos 2 a 5 nao tem onde carregar a escala")
    niveis = (((const.get("global") or {}).get("federation_scale") or {}).get("niveis") or [])
    da_lei = [n.get("valor") for n in sorted(niveis, key=lambda n: n.get("ordem", 0))]
    if degraus != da_lei:
        erros.append(f"escala_canonica.degraus {degraus} != federation_scale da Constituicao {da_lei}")
    for cid, versoes in (contract_reg.get("contracts") or {}).items():
        for v, d in (versoes or {}).items():
            props = ((d or {}).get("payload_schema") or {}).get("properties") or {}
            enum = (props.get("scale") or {}).get("enum")
            if enum is not None and list(enum) != degraus:
                erros.append(f"{cid}@{v}: payload.scale usa {list(enum)}, nao a escada canonica")
    trad = ec.get("traducao_territorial_scope") or {}
    vistos = set()
    for cid, versoes in (contract_reg.get("contracts") or {}).items():
        for v, d in (versoes or {}).items():
            props = ((d or {}).get("payload_schema") or {}).get("properties") or {}
            for p in (props.get("territorial_scope"),
                      ((props.get("requested_scope") or {}).get("properties") or {}).get("territorial_scope")):
                for val in ((p or {}).get("enum") or []):
                    vistos.add(val)
    for val in sorted(vistos):
        if val not in trad:
            erros.append(f"territorial_scope {val} sem entrada em traducao_territorial_scope")
        elif trad[val] is None:
            avisos.append(f"territorial_scope {val} sem traducao decidida (pendente do titular): "
                          f"fato com {val} e recusado pela conformidade")
        elif trad[val] not in degraus:
            erros.append(f"territorial_scope {val} traduz para {trad[val]!r}, fora da escada")
    agreg = ((ec.get("regra_de_descida") or {}).get("contratos_de_agregacao") or [])
    for cid in agreg:
        if cid not in (contract_reg.get("contracts") or {}):
            erros.append(f"contrato de agregacao {cid} nao existe no Contract Registry")
    return erros, avisos


def _ro_falhas(prod_reg: dict, contract_reg: dict) -> list:
    """Erros da R0O: o invariante dos tetos, computado."""
    ec = contract_reg.get("escala_canonica") or {}
    degraus = list(ec.get("degraus") or [])
    zero = (ec.get("degrau_zero") or {}).get("valor")
    if not degraus:
        return ["sem escala_canonica: o invariante dos tetos nao e computavel"]

    def ordem(v, pode_zero):
        if pode_zero and zero is not None and v == zero:
            return 0
        return degraus.index(v) + 1 if v in degraus else None

    out = []
    for pid, pv in sorted((prod_reg.get("producers") or {}).items()):
        t = (pv or {}).get("teto")
        if not isinstance(t, dict):
            out.append(f"{pid}: sem bloco teto")
            continue
        o_ext = ordem(t.get("teto_externo"), True)
        o_int = ordem(t.get("teto_interno"), True)
        o_max = ordem(t.get("scale_max"), False)
        for nome, o in (("teto_externo", o_ext), ("teto_interno", o_int), ("scale_max", o_max)):
            if o is None:
                out.append(f"{pid}: {nome} {t.get(nome)!r} fora da escada"
                           + (" (NENHUM so vale nos tetos)" if nome == "scale_max" else ""))
        if None in (o_ext, o_int, o_max):
            continue
        if not (o_ext <= o_int <= o_max):
            out.append(f"{pid}: teto_externo {t['teto_externo']} <= teto_interno {t['teto_interno']} "
                       f"<= scale_max {t['scale_max']} nao vale")
    return out


# R11 -- A PARTICAO DA CADEIA. Uma implementacao so: o R11 e os testes chamam
# esta funcao. Ate 2026-12-23 ela morava dentro do arquivo de teste, e o R11
# tinha outra: a campanha de mutacao matava a copia e deixava o leitor vivo.
def particao(event_reg: dict, constituicao: dict, *, checar_repeticao: bool = True) -> tuple:
    """(classes, falhas). Nao conserta nada: so diz o que nao fecha.

    Cada evento cai em exatamente uma classe: POSICAO (posicao_na_cadeia inteira
    >= 1), ANTECEDENTE (precede_elo) ou FORA. As posicoes sao 1..N, com N igual ao
    comprimento da cadeia minima, e cada elo ocupa a posicao em que a cadeia o lista."""
    cadeia = constituicao["minimum_federated_causal_thread"]["cadeia"]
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
    if sorted(posicoes) != list(range(1, len(cadeia) + 1)):
        falhas.append(f"posicoes {sorted(posicoes)} != 1..{len(cadeia)} da cadeia minima")
    for n, ev in enumerate(cadeia, 1):
        fora = [p for p, evs in posicoes.items() if ev in evs and p != n]
        if fora:
            falhas.append(f"{ev}: elo {n} da cadeia minima declarado na posicao {fora[0]}")
    return classes, falhas


# R0P -- QUEM PODE PRODUZIR, DITO IGUAL NOS TRES LUGARES.
#
# Medido em 2026-12-23: declarar liceu.opera como dono do evento do JOHN passava
# sem erro. R03/R04 so perguntam se o producer_id EXISTE, e o do OPERA existe.
def _rp_falhas(const: dict, contract_reg: dict, event_reg: dict) -> tuple:
    """(erros, avisos): Event Registry x contrato apontado x Constituicao."""
    erros, avisos = [], []
    contratos = contract_reg.get("contracts") or {}
    lei = (const.get("global") or {}).get("event_ownership") or {}
    for ev, e in (event_reg.get("events") or {}).items():
        dono, prods = e.get("owner"), e.get("allowed_producers")
        fontes = []
        c = (contratos.get(e.get("contract_id")) or {}).get(str(e.get("contract_version")))
        if c is not None:
            fontes.append(("Contract Registry", c.get("owner"), c.get("allowed_producers")))
        o = lei.get(ev)
        if isinstance(o, dict) and "authoritative_owner" in o:
            fontes.append(("Constituicao", o["authoritative_owner"], o.get("allowed_producers")))
        if prods is None:
            avisos.append(f"{ev}: o Event Registry nao declara allowed_producers")
        for nome, f_dono, f_prods in fontes:
            if dono != f_dono:
                erros.append(f"{ev}: owner {dono!r} no Event Registry, {f_dono!r} em: {nome}")
            if prods is not None and sorted(prods) != sorted(f_prods or []):
                erros.append(f"{ev}: allowed_producers {prods} no Event Registry, {f_prods} em: {nome}")
    return erros, avisos


# R0Q -- A FORMA DE resolvable_refs.
#
# Quem RESOLVE a referencia e o boundary do CORE (payload_refs.py, ADR-004). Ele
# le esta lista, e medido em 2026-12-24 ele le `[]` e um caminho que nao existe no
# payload como "nada a resolver": a exigencia some e o fato entra. A guarda mora
# aqui, na fonte, para nenhum kit publicar uma lista que revoga a si mesma.
def _folha_do_schema(schema: dict, path: str):
    """Schema do valor sob `path` (`a`, `a.b`, `a[].b`), ou None se nao existe."""
    for seg in path.split("."):
        itera = seg.endswith("[]")
        props = schema.get("properties") if isinstance(schema, dict) else None
        schema = (props or {}).get(seg[:-2] if itera else seg)
        if itera and isinstance(schema, dict):
            schema = schema.get("items")
        if not isinstance(schema, dict):
            return None
    return schema


def _e_identificador(folha: dict) -> bool:
    """string, ou lista de strings: o que o boundary sabe procurar no CORE."""
    def texto(x):
        tipo = (x or {}).get("type")
        return "string" in (tipo if isinstance(tipo, list) else [tipo])
    return texto(folha) or (folha.get("type") == "array" and texto(folha.get("items")))


def _rq_falhas(contract_reg: dict, event_reg: dict) -> tuple:
    """(erros, contratos_que_declaram). Todas as versoes; nada e consertado."""
    erros, declaram, nomes = [], set(), set()
    eventos = event_reg.get("events") or {}
    versoes = [(f"{cid}@{v}", cid, str(v), c) for cid, vs in (contract_reg.get("contracts") or {}).items()
               for v, c in vs.items() if isinstance(c, dict)]
    for nome, cid, v, c in versoes:
        if "resolvable_refs" not in c:
            continue
        lista = c["resolvable_refs"]
        if not isinstance(lista, list) or not lista:
            erros.append(f"{nome}: resolvable_refs vazio ou nao e lista ({lista!r}): "
                         f"seria lido como 'nada a resolver'")
            continue
        for i, item in enumerate(lista):
            onde = f"{nome}: resolvable_refs[{i}]"
            path = item.get("path") if isinstance(item, dict) else None
            alvos = item.get("must_resolve_to") if isinstance(item, dict) else None
            if not isinstance(path, str) or not path:
                erros.append(f"{onde} sem path")
                continue
            folha = _folha_do_schema(c.get("payload_schema") or {}, path)
            if folha is None:
                erros.append(f"{onde}: o caminho {path!r} nao existe no payload_schema")
            elif not _e_identificador(folha):
                erros.append(f"{onde}: {path!r} nao e string nem lista de strings")
            if not isinstance(alvos, list) or not alvos:
                erros.append(f"{onde} sem must_resolve_to")
                continue
            for alvo in alvos:
                et, pr = ((alvo.get("event_type"), alvo.get("producer"))
                          if isinstance(alvo, dict) else (None, None))
                if et not in eventos:
                    erros.append(f"{onde}: event_type {et!r} nao esta no Event Registry")
                elif pr not in (eventos[et].get("allowed_producers") or [eventos[et].get("owner")]):
                    erros.append(f"{onde}: {pr!r} nao pode produzir {et}")
            declaram.add((cid, v))
            nomes.add(path.split(".")[-1])
    # O campo que um contrato resolve nao pode ficar solto em outro ACTIVE.
    for nome, cid, v, c in versoes:
        if c.get("status") != "ACTIVE" or (cid, v) in declaram or "resolvable_refs" in c:
            continue
        for campo in sorted(nomes):
            folha = _folha_do_schema(c.get("payload_schema") or {}, campo)
            if folha is not None and _e_identificador(folha):
                erros.append(f"{nome}: {campo} e referencia resolvida em outro contrato e aqui "
                             f"nao tem resolvable_refs")
    return erros, declaram


# R0R -- O TIPO DA CAUSA.
#
# O boundary do CORE resolvia causation_id so pela EXISTENCIA: evidencia causada
# pelo pedido do HUB entrava, e a ADR-004 pede a proposta. A chave diz o par; esta
# guarda impede publicar uma declaracao que o boundary leria como "tudo serve".
def _rr_falhas(contract_reg: dict, event_reg: dict) -> tuple:
    """(erros, contratos_que_declaram, ACTIVE_que_exigem_causa_sem_dizer_o_tipo)."""
    erros, declaram, sem_tipo = [], set(), []
    eventos = event_reg.get("events") or {}
    for cid, vs in (contract_reg.get("contracts") or {}).items():
        for v, c in vs.items():
            if not isinstance(c, dict):
                continue
            nome = f"{cid}@{v}"
            exige = "causation_id" in (c.get("required_envelope_fields") or [])
            if "causation_must_resolve_to" not in c:
                if exige and c.get("status") == "ACTIVE":
                    sem_tipo.append(nome)
                continue
            alvos = c["causation_must_resolve_to"]
            if not isinstance(alvos, list) or not alvos:
                erros.append(f"{nome}: causation_must_resolve_to vazio ou nao e lista ({alvos!r}): "
                             f"seria lido como 'qualquer causa serve'")
                continue
            if not exige:
                erros.append(f"{nome}: declara o tipo da causa e nao exige causation_id no envelope: "
                             f"omitir a causa escaparia da regra")
            for i, alvo in enumerate(alvos):
                et, pr = ((alvo.get("event_type"), alvo.get("producer"))
                          if isinstance(alvo, dict) else (None, None))
                onde = f"{nome}: causation_must_resolve_to[{i}]"
                if et not in eventos:
                    erros.append(f"{onde}: event_type {et!r} nao esta no Event Registry")
                elif pr not in (eventos[et].get("allowed_producers") or [eventos[et].get("owner")]):
                    erros.append(f"{onde}: {pr!r} nao pode produzir {et}")
            declaram.add((cid, str(v)))
    return erros, declaram, sorted(sem_tipo)


# R0S -- O VINCULO COM A POSICAO ANTERIOR (titular, 2026-12-27).
#
# R0Q e R0R conferem a FORMA do que foi declarado, e R11 a ordem das posicoes.
# Nada perguntava se a posicao n+1 declara de onde vem: ate o registry 3.4.0 os
# elos 4 e 5 so o diziam em prosa, que o boundary nao aplica.
#
# A posicao anterior e o fato dela, ou o antecedente dela (precede_elo) do MESMO
# dono: a ADR-004 manda a evidencia nascer da PROPOSTA do ARCHIMEDES, e nao do
# estado nem do pedido do HUB, que tambem antecede o elo 1.
def _caminho_obrigatorio(schema: dict, path: str) -> bool:
    """O valor sob `path` sempre existe num payload valido? Referencia opcional
    so resolve quando presente, e vinculo que se pode omitir nao e vinculo."""
    for seg in path.split("."):
        nome, itera = (seg[:-2], True) if seg.endswith("[]") else (seg, False)
        if nome not in (schema.get("required") or []):
            return False
        schema = (schema.get("properties") or {}).get(nome) or {}
        if schema.get("type") == "array" and not schema.get("minItems"):
            return False
        schema = (schema.get("items") or {}) if itera else schema
    return True


def _rs_falhas(const: dict, contract_reg: dict, event_reg: dict) -> tuple:
    """(erros, {posicao: por_onde}). So acusa; nenhum vinculo e deduzido da prosa."""
    erros, por_onde = [], {}
    eventos = event_reg.get("events") or {}
    cadeia = const["minimum_federated_causal_thread"]["cadeia"]
    for n, ev in enumerate(cadeia[1:], 2):
        anterior = cadeia[n - 2]
        dono = eventos.get(anterior, {}).get("owner")
        servem = {anterior} | {x for x, e in eventos.items()
                               if e.get("precede_elo") == n - 1 and e.get("owner") == dono}
        # Toda versao que ainda publica: a DEPRECATED sem vinculo seria o desvio.
        versoes = (contract_reg.get("contracts") or {}).get(eventos.get(ev, {}).get("contract_id")) or {}
        for v, c in versoes.items():
            if not isinstance(c, dict) or c.get("status") == "RETIRED":
                continue
            vias = [("causation_id", c.get("causation_must_resolve_to"))]
            vias += [(i.get("path"), i.get("must_resolve_to")) for i in c.get("resolvable_refs") or []
                     if isinstance(i, dict) and isinstance(i.get("path"), str)
                     and _caminho_obrigatorio(c.get("payload_schema") or {}, i["path"])]
            # Uma lista de alvos e "qualquer destes": so amarra se TODOS servem.
            tipos = {campo: {a.get("event_type") for a in alvos if isinstance(a, dict)}
                     for campo, alvos in vias if isinstance(alvos, list)}
            boas = [campo for campo, ts in tipos.items() if ts and ts <= servem]
            if boas:
                por_onde.setdefault(n, boas)
                continue
            ditos = sorted({str(x) for ts in tipos.values() for x in ts})
            erros.append(f"posicao {n} ({ev}, contrato {v}) nao declara vinculo com a posicao {n - 1} "
                         f"({' ou '.join(sorted(servem))}); declara: {', '.join(ditos) or 'nada'}")
    return erros, por_onde


def _r11_colisoes(cadeia, eventos, versoes_por_id, sancionadas) -> list:
    """[(nivel, msg)] das colisoes exigido-a-montante x proibido-a-jusante."""
    validas, out = {}, []
    for s in sancionadas or []:
        faltam = [k for k in CAMPOS_DA_SANCAO if not str((s or {}).get(k) or "").strip()]
        if faltam:
            out.append((ERRO, f"colisao sancionada sem {faltam}: sancao sem motivo e decisao nao e sancao"))
            continue
        validas[(int(s["elo"]), s["evento"], s["campo"])] = s
    acumulado: set = set()
    vistas = set()
    for i, e in enumerate(cadeia, 1):
        _vs = versoes_por_id.get(eventos[e].get("contract_id")) or {}
        ct = _vs.get(str(eventos[e].get("contract_version")))
        if ct is None:
            continue
        forb = set((ct.get("forbidden_envelope_fields") or {}).keys())
        req = set(ct.get("required_envelope_fields") or [])
        for campo in sorted(acumulado & forb) if i > 1 else []:
            s = validas.get((i, e, campo))
            vistas.add((i, e, campo))
            if s:
                out.append(("OK", f"elo {i} ({e}) proibe {campo}, exigido a montante -- colisao sancionada "
                                  f"por {s['decidida_por']} em {s['decidida_em']}: {s['motivo']}"))
            else:
                out.append((ERRO, f"elo {i} ({e}) proibe campo ja exigido a montante: {campo} -- e NAO esta "
                                  f"em lineage_chain.colisoes_sancionadas"))
        acumulado |= req
    for chave in sorted(set(validas) - vistas):
        out.append((AVISO, f"colisao sancionada que nao ocorre mais na cadeia: elo {chave[0]} "
                           f"{chave[1]} {chave[2]}"))
    return out


def verificar(const, prod_reg, contract_reg, event_reg, ledger, hashes) -> Resultado:
    r = Resultado()

    # R0C — a Constituicao precisa concordar consigo mesma. R13 compara a
    # Constituicao com os OUTROS artifacts e nao pegava divergencia interna:
    # meta.versao 1.4.1 convivia com milestone.current_constitution_version 1.3.0.
    mv = str(const["meta"]["versao"])
    ms = const.get("milestone", {})
    cur = ms.get("current_constitution_version")
    if cur is None:
        r.add("R0C", AVISO, "milestone.current_constitution_version ausente")
    elif str(cur) != mv:
        r.add("R0C", ERRO,
              f"Constituicao inconsistente consigo mesma: meta.versao={mv} "
              f"mas milestone.current_constitution_version={cur}")
    else:
        base = ms.get("M1_CONSTITUTION_DEFINITION", {}).get(
            "baseline_constitution_version")
        r.ok("R0C", f"Constituicao autoconsistente (corrente {mv}; "
                    f"baseline historico M1 {base})")

    # R0F — a versao do PACOTE tem de concordar com a do KIT.
    #
    # O caso real que fixou esta regra, de 2026-10-14: a tag v0.27.0 foi
    # publicada com VERSION dizendo conformance_kit=0.27.0 e pyproject.toml
    # dizendo 0.26.0. O wheel instalou como 0.26.0 CONTENDO a lei 0.27.0, e nada
    # acusou — nem o MANIFEST, que confere o conteudo de liceu_protocol/ e nao
    # alcanca o pyproject, nem o R13, que compara os artefatos entre si. Quem
    # leu `pip list` ou `importlib.metadata.version` recebeu 0.26.0.
    #
    # Duas declaracoes da mesma versao, a mao, em dois arquivos: e a classe da
    # UNK-0018 dentro do proprio empacotamento do kit. E o pyproject acompanhou
    # a v0.24.0, a v0.25.0 e a v0.26.0 — quebrou na primeira vez que alguem
    # moveu uma e nao a outra.
    #
    # NAO SE APLICA quando o kit roda INSTALADO: o pyproject nao e empacotado.
    # Nesse caso sai AVISO nomeando a razao, nunca OK em silencio — "N itens, N
    # respostas": regra que nao pode rodar diz que nao rodou.
    import os  # local, como nas outras regras deste modulo

    aqui_kit = os.path.dirname(os.path.abspath(__file__))
    pyproj = os.path.join(os.path.dirname(aqui_kit), "pyproject.toml")
    arq_versao = os.path.join(aqui_kit, "VERSION")
    kit_ver = None
    if os.path.exists(arq_versao):
        with open(arq_versao, encoding="utf-8") as fh:
            for linha in fh:
                if linha.startswith("conformance_kit="):
                    kit_ver = linha.split("=", 1)[1].strip()
    if not os.path.exists(pyproj):
        r.add("R0F", AVISO,
              "pyproject.toml fora de alcance: o kit esta rodando INSTALADO e o "
              "pyproject nao e empacotado. A regra NAO RODOU, e dizer isso e o "
              "ponto — OK em silencio aqui esconderia a divergencia")
    elif kit_ver is None:
        r.add("R0F", ERRO, "VERSION nao declara conformance_kit")
    else:
        with open(pyproj, encoding="utf-8") as fh:
            achado = re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), re.M)
        pv = achado.group(1) if achado else None
        if pv is None:
            r.add("R0F", ERRO, "pyproject.toml nao declara version")
        elif pv != kit_ver:
            r.add("R0F", ERRO,
                  f"versao do pacote divergente da versao do kit: "
                  f"pyproject.toml={pv} mas VERSION conformance_kit={kit_ver}. O "
                  f"wheel instalaria como {pv} contendo o kit {kit_ver}, e quem "
                  f"lesse pip list ou importlib.metadata receberia {pv}")
        else:
            r.ok("R0F", f"versao do pacote concorda com a do kit ({pv})")

    # R0G — PORTAO FANTASMA: portao que exige uma ADR JA DECIDIDA.
    #
    # O caso que fixou esta regra, medido em 2026-10-14: o
    # `P1_07B_extracao_fisica` esta escrito como "ADR_REQUIRED — nao executar
    # antes da ADR", e a ADR que ele exige e a ADR-001, que foi DECIDIDA em
    # 2026-09-18 e EXECUTADA — o kit vive em repositorio proprio e os oito
    # consumidores o instalam por tag. Vinte e seis dias de portao fechado
    # pedindo o que ja existe.
    #
    # O VINCULO NAO ESTA NO ADR, ESTA NA LEI: nenhum dos seis documentos de ADR
    # menciona `P1_07B`, `fronteira_fisica` ou "extracao fisica". Quem aponta e o
    # bloco `adrs_pendentes` da Constituicao, pelo campo `referencia`. Procurar o
    # vinculo no lado errado foi o primeiro erro desta varredura.
    #
    # POR QUE E REGRA E NAO CONSERTO PONTUAL: um portao que pede o que ja existe
    # treina quem o le a ignorar portoes, e enquanto houver um, todo
    # ADR_REQUIRED fica menos crivel. A regra existe para que o SEGUNDO nao
    # sobreviva vinte e seis dias.
    #
    # NAO SE APLICA quando o kit roda INSTALADO: `docs/` nao e empacotado, igual
    # ao `pyproject` da R0F. Nesse caso sai AVISO dizendo que NAO RODOU — nunca
    # OK em silencio, senao esconderia exatamente o portao que ela procura.
    docs = os.path.join(os.path.dirname(aqui_kit), "docs")
    if not os.path.isdir(docs):
        r.add("R0G", AVISO,
              "docs/ fora de alcance: o kit esta rodando INSTALADO e as ADRs nao "
              "sao empacotadas. A varredura de portao fantasma NAO RODOU")
    else:
        decididas, sem_estado = {}, []
        for nome_arq in sorted(os.listdir(docs)):
            m_adr = re.match(r"^(ADR-\d+)[-.]", nome_arq)
            if not m_adr:
                continue
            with open(os.path.join(docs, nome_arq), encoding="utf-8") as fh:
                texto = fh.read()
            m_est = re.search(r"\*\*(?:Estado|Status):\*\*\s*([^\n]+)", texto)
            if m_est and re.search(r"decidid[ao]|DECIDID[AO]", m_est.group(1)):
                m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", m_est.group(1))
                decididas[m_adr.group(1)] = m_dt.group(1) if m_dt else "sem data"
            elif not m_est:
                sem_estado.append(m_adr.group(1))

        fantasmas = []
        # (a) a propria lista de ADRs abertas, citando uma ja decidida
        for entrada in (const.get("adrs_pendentes") or []):
            aid = str(entrada.get("id", ""))
            if aid in decididas:
                fantasmas.append(
                    f"adrs_pendentes lista {aid} como aberta, e ela foi decidida em "
                    f"{decididas[aid]}; a entrada aponta para {entrada.get('referencia')}")
        # (b-bis) O PORTAO QUE NAO NOMEIA A ADR, e foi o que esta regra perdeu na
        # primeira versao: `P1_07B_extracao_fisica` diz "ADR_REQUIRED — nao
        # executar antes da ADR", sem dizer QUAL. O unico vinculo e o campo
        # `referencia` de `adrs_pendentes`, que aponta para o caminho do portao.
        # Procurar o nome da ADR dentro do texto do portao nao o acha — e um
        # portao que exige "a ADR" no indefinido e o mais dificil de fechar,
        # porque nada nele diz quando ja foi satisfeito.
        folhas = dict(_folhas_da_lei(const))
        for entrada in (const.get("adrs_pendentes") or []):
            aid, ref = str(entrada.get("id", "")), str(entrada.get("referencia", ""))
            if aid not in decididas or not ref:
                continue
            alvo = folhas.get(ref)
            if alvo is None:
                r.add("R0G", AVISO,
                      f"adrs_pendentes.{aid}.referencia aponta para {ref}, que nao "
                      f"existe mais na Constituicao: a referencia envelheceu com o "
                      f"campo e nao se pode decidir sobre o portao")
            elif re.search(r"ADR_REQUIRED|\bABERTA?\b|\bPENDENTE\b|nao executar",
                           str(alvo)):
                fantasmas.append(
                    f"{ref} = {str(alvo)[:60]!r} e o portao NAO nomeia a ADR; quem "
                    f"aponta e adrs_pendentes.{aid}, decidida em {decididas[aid]}")

        # (b) portoes que dependem de uma ADR decidida e seguem escritos como abertos
        #
        # CHAVES QUE REGISTRAM O PASSADO FICAM FORA, e a razao e um falso positivo
        # que esta propria regra produziu: o `changelog_1_18_0` escrito para
        # FECHAR este portao cita a ADR-001 e repete a frase "nao executar antes
        # da ADR" ao descrever o que o portao dizia — e foi acusado como portao.
        # Changelog nao e portao: registra o passado por definicao, e um portao
        # fechado tem de poder ser DESCRITO sem reabrir.
        historicas = ("changelog", "nota", "corrige", "regressao", "historico")
        for caminho, valor in _folhas_da_lei(const):
            folha_b = caminho.rsplit(".", 1)[-1].lower()
            if folha_b.startswith(historicas):
                continue
            txt = str(valor)
            for aid, quando in decididas.items():
                if aid not in txt:
                    continue
                if re.search(r"ADR_REQUIRED|\bABERTA?\b|\bPENDENTE\b|nao executar", txt):
                    fantasmas.append(
                        f"{caminho} nomeia {aid} (decidida em {quando}) e segue escrito "
                        f"como bloqueio: {txt[:80]!r}")
        # (c) o par depende_de/estado, que mora em chaves irmas
        for caminho, dep in _folhas_da_lei(const):
            if not caminho.endswith(".depende_de") or str(dep) not in decididas:
                continue
            irmao = caminho[: -len(".depende_de")] + ".estado"
            for c2, v2 in _folhas_da_lei(const):
                if c2 == irmao and re.search(r"\bABERTA?\b|\bPENDENTE\b", str(v2)):
                    fantasmas.append(
                        f"{irmao} = {str(v2)!r} enquanto {caminho} = {dep} foi decidida "
                        f"em {decididas[str(dep)]}")

        if sem_estado:
            r.add("R0G", AVISO,
                  f"{len(sem_estado)} ADR(s) sem campo Estado legivel "
                  f"({', '.join(sem_estado)}): a varredura nao pode decidir sobre "
                  f"portao que as nomeie, e dizer isso e o ponto")
        if fantasmas:
            for f in fantasmas:
                r.add("R0G", ERRO, f"portao fantasma: {f}")
        else:
            r.ok("R0G", f"nenhum portao fantasma: {len(decididas)} ADR(s) decidida(s) "
                        f"e nenhum portao aberto as nomeia")

    produtores = prod_reg["producers"]
    # Registry 2.0.0: contract_id -> contract_version -> definicao.
    # `contratos` achatado como (cid, versao) -> definicao para as regras que
    # operam sobre definicoes; `versoes_por_id` para as que operam sobre identidade.
    _raw = contract_reg["contracts"]
    versoes_por_id = {cid: dict(vs) for cid, vs in _raw.items()}
    contratos = {cid: vs[max(vs, key=lambda v: [int(x) for x in v.split(".")])]
                 for cid, vs in _raw.items()}
    todas_versoes = [(cid, v, d) for cid, vs in _raw.items() for v, d in vs.items()]
    eventos = event_reg["events"]
    ownership = {k: v for k, v in const["global"]["event_ownership"].items()
                 if isinstance(v, dict) and "authoritative_owner" in v}

    # R01 — 15 producers SOBERANOS, exatamente um por monolito.
    #
    # liceu.authority nao e monolito: e CLASSE de autoridade do control plane
    # (producer_kind=AUTHORITY_CONTROL_PLANE). Ela produz fatos de autoridade e
    # governanca, e nao possui estado de dominio. Conta-la como monolito
    # significaria dar a ela soberania de dominio, que a Constituicao nega.
    monos = const["monolitos"]
    soberanos = {k: v for k, v in produtores.items()
                 if v.get("producer_kind") != "AUTHORITY_CONTROL_PLANE"}
    classes = {k: v for k, v in produtores.items()
               if v.get("producer_kind") == "AUTHORITY_CONTROL_PLANE"}
    if len(soberanos) != len(monos):
        r.add("R01", ERRO,
              f"{len(soberanos)} producers soberanos para {len(monos)} monolitos")
    else:
        r.ok("R01", f"{len(soberanos)} producer_id soberanos, um por monolito"
                    + (f" + {len(classes)} classe(s) de autoridade" if classes else ""))

    # R01B — a classe de autoridade nao pode ter estado de dominio
    for cid, cv in classes.items():
        caps = cv.get("capabilities") or {}
        if caps.get("may_decide") or caps.get("may_execute"):
            r.add("R01B", ERRO,
                  f"{cid}: classe de autoridade nao pode ter may_decide nem "
                  f"may_execute — isso seria estado de dominio")
        papeis = [i.get("authority_role") for i in (cv.get("instances") or [])]
        if "WITNESS" in papeis and "ACTIVE" in papeis and "SUCCESSOR" in papeis:
            r.ok("R01B", f"{cid}: ACTIVE, SUCCESSOR e WITNESS declarados")
        else:
            r.add("R01B", ERRO,
                  f"{cid}: instancias devem declarar ACTIVE, SUCCESSOR e WITNESS; "
                  f"encontrado {papeis}")
    chaves = [v.get("canonical_key") for v in produtores.values()]
    dup = {k for k in chaves if chaves.count(k) > 1}
    if dup:
        r.add("R01", ERRO, f"canonical_key duplicada: {sorted(dup)}")

    # R0H — A FONTE DA PUBLICACAO PERMITIDA DA TESTEMUNHA.
    #
    # Medido em 2026-10-15 (PRF-0178): a chave PROIBICOES era lida por NADA. A
    # proibicao "nunca autoriza" era aplicada por uma constante Python no
    # consumidor — WITNESS_ALLOWED_PREFIXES, em authority_control_plane.py:55 —
    # e o registry a DESCREVIA sem ser a fonte dela. Os dois concordavam por
    # coincidencia de autoria: se divergissem, nada perceberia.
    #
    # Em 2026-10-15 o titular decidiu aplicar o contrato COM O LEITOR: a lista
    # passa a viver aqui e o consumidor a DERIVA. Esta regra guarda a FORMA da
    # fonte, porque fonte que vira "tudo permitido" em silencio e pior que fonte
    # nenhuma — ela revoga a proibicao parecendo cumpri-la. As mutacoes estao no
    # --self-test, contra o auxiliar _r0h_falhas.
    witness = None
    for cid, cv in produtores.items():
        for i in (cv.get("instances") or []):
            if i.get("authority_role") == "WITNESS":
                witness = (cid, i)
    if witness is None:
        r.add("R0H", AVISO,
              "nenhuma instancia WITNESS no Producer Registry: a R0H NAO RODOU. "
              "A R01B ja cobra os tres papeis; dizer que esta nao rodou e o ponto, "
              "porque OK em silencio afirmaria uma fonte que nao existe")
    else:
        cid, inst = witness
        falhas0h = _r0h_falhas(inst)
        for m in falhas0h:
            r.add("R0H", ERRO, f"{cid} WITNESS: {m}")
        if not falhas0h:
            pref = inst["PUBLICACAO_PERMITIDA"]["prefixos"]
            tem_voto = isinstance(inst.get("VOTO_NO_LOG_DE_CONSENSO"), dict)
            r.ok("R0H",
                 f"{cid} WITNESS: 3 proibicoes presentes, {len(pref)} prefixo(s) "
                 f"de publicacao com fail_closed declarado"
                 + (", e o voto no log repete as tres proibicoes" if tem_voto else ""))

    # R02 — formato canonico, sem geografia
    ruins = [p for p in produtores if not PRODUCER_ID.match(p)]
    geo = [p for p in produtores if GEOGRAFIA.search(p)]
    if ruins:
        r.add("R02", ERRO, f"producer_id fora do padrao: {ruins}")
    elif geo:
        r.add("R02", ERRO,
              f"producer_id carrega geografia: {geo}",
              "localizacao pertence a federation_id/node_id/scope, nao a identidade")
    else:
        r.ok("R02", "producer_id canonico e independente de geografia")

    # R03/R04 — owner e allowed_producers resolvem
    faltando = set()
    for ev, decl in ownership.items():
        if decl["authoritative_owner"] not in produtores:
            faltando.add((ev, decl["authoritative_owner"], "owner"))
        for ap in decl.get("allowed_producers", []):
            if ap not in produtores:
                faltando.add((ev, ap, "allowed_producer"))
    for cid, v, d in todas_versoes:
        if d["owner"] not in produtores:
            faltando.add((f"{cid}@{v}", d["owner"], "owner"))
        for ap in d.get("allowed_producers", []):
            if ap not in produtores:
                faltando.add((f"{cid}@{v}", ap, "allowed_producer"))
    if faltando:
        for o, p, t in sorted(faltando):
            r.add("R03/R04", ERRO, f"{t} nao resolve: {p}", f"em {o}")
    else:
        r.ok("R03/R04", "todo owner e allowed_producer resolve no Producer Registry")

    # R0P — owner e allowed_producers iguais nos tres registros
    erros_p, avisos_p = _rp_falhas(const, contract_reg, event_reg)
    for f in erros_p:
        r.add("R0P", ERRO, f)
    for f in avisos_p:
        r.add("R0P", AVISO, f)
    if not erros_p:
        r.ok("R0P", f"{len(eventos)} eventos: nenhum owner ou allowed_producers diverge "
                    f"do contrato nem da Constituicao")

    # R05/R06 — contract_id resolve e version bate
    prob = []
    for ev, e in eventos.items():
        cid, cv = e.get("contract_id"), e.get("contract_version")
        if cid is None:
            prob.append((ev, "contract_id nulo"))
            continue
        if cid not in contratos:
            prob.append((ev, f"contract_id nao resolve: {cid}"))
            continue
        if str(cv) not in versoes_por_id[cid]:
            prob.append((ev, f"version {cv} nao existe para {cid}; "
                             f"conhecidas: {sorted(versoes_por_id[cid])}"))
        elif versoes_por_id[cid][str(cv)].get("status") == "RETIRED":
            prob.append((ev, f"{cid}@{cv} esta RETIRED e nao aceita publicacao nova"))
    for ev, m in prob:
        r.add("R05/R06", ERRO, m, f"evento {ev}")
    if not prob:
        r.ok("R05/R06", f"{len(eventos)} eventos com contract_id e version resolvidos")

    # R0I — IMPLEMENTED so com conformance test contra produtor real
    falhas_impl = [f for ev, e in eventos.items() for f in _rimpl_falhas(ev, e)]
    for f in falhas_impl:
        r.add("R0I", ERRO, f)
    if not falhas_impl:
        impl = [ev for ev, e in eventos.items() if e.get("implementation_status") == "IMPLEMENTED"]
        if impl:
            formas = sorted({t.get("forma") for ev in impl for t in eventos[ev]["conformance_tests"]})
            r.ok("R0I", f"{len(impl)} de {len(eventos)} eventos IMPLEMENTED, todos com recibo de "
                        f"conformance contra produtor real, forma(s) {formas} (so a FORMA do recibo e "
                        f"conferida aqui; run e arquivo nao sao consultados)")
            if "LABORATORIO" in formas:
                r.add("R0I", AVISO, "ha recibo de LABORATORIO: prova a origem e a integridade do "
                                    "arquivo, nao a execucao em ambiente verificavel por terceiro")
        else:
            r.ok("R0I", f"0 de {len(eventos)} eventos IMPLEMENTED: nenhum recibo a conferir "
                        f"(vocabulario de implementation_status conferido nos {len(eventos)})")

    # R0J — implementation_status por contrato; contagem e posicoes DERIVADAS
    falhas_j = _rj_falhas(contract_reg, event_reg)
    for f in falhas_j:
        r.add("R0J", ERRO, f)
    if not falhas_j:
        cd = contagem_derivada(contract_reg, event_reg)
        r.ok("R0J", f"{len(cd['implementados'])} de {cd['ativos']} versoes ACTIVE de contrato "
                    f"IMPLEMENTED (DERIVADO de implementation_status, igual ao do evento): "
                    f"{cd['implementados'] or 'nenhuma'}")
        pos = cd["posicoes"]
        r.ok("R0J", f"cadeia: {sum(1 for _, s in pos.values() if s == 'IMPLEMENTED')}/{len(pos)} "
                    f"posicoes com evento IMPLEMENTED -- o TETO do contador substantivo; "
                    + ", ".join(f"{p}={s}" for p, (_, s) in pos.items()))

    # R0K — o que falta para IMPLEMENTED, por evento
    falhas_k = _rk_falhas(event_reg)
    for f in falhas_k:
        r.add("R0K", ERRO, f)
    if not falhas_k:
        n = sum(1 for e in eventos.values() if e.get("implementation_status") != "IMPLEMENTED")
        r.ok("R0K", f"{n} eventos nao IMPLEMENTED, todos com teste, o que falta e commit medido "
                    f"(--o-que-falta imprime a lista, com o repositorio derivado)")

    # R0M — a promocao passa pelo ledger (CC-53)
    falhas_m = _rm_falhas(event_reg, ledger)
    for f in falhas_m:
        r.add("R0M", ERRO, f)
    if not falhas_m:
        impl = [ev for ev, e in eventos.items() if e.get("implementation_status") == "IMPLEMENTED"]
        pend = sorted({str(it.get("item")) for ev in impl
                       for it in (_entrada_no_ledger(ledger, ev) or {}).get("promocao", {}).get("evidence_required", [])
                       if isinstance(it, dict) and it.get("estado") == "PENDENTE"})
        r.ok("R0M", f"{len(impl)} evento(s) IMPLEMENTED com a promocao registrada no ledger"
                    + (f"; evidencia ainda PENDENTE: {pend}" if pend else ""))

    # R0Q — a forma de resolvable_refs, a lista que o boundary aplica
    erros_q, declaram_q = _rq_falhas(contract_reg, event_reg)
    for f in erros_q:
        r.add("R0Q", ERRO, f)
    if not erros_q:
        cadeia_q = const["minimum_federated_causal_thread"]["cadeia"]
        com = [i for i, ev in enumerate(cadeia_q, 1)
               if (eventos.get(ev, {}).get("contract_id"),
                   str(eventos.get(ev, {}).get("contract_version"))) in declaram_q]
        r.ok("R0Q", f"resolvable_refs bem formado; {len(com)} de {len(cadeia_q)} elos declaram "
                    f"referencia de payload a resolver (elos {com})")

    # R0R — o tipo da causa, que o boundary aplica
    erros_r, declaram_r, sem_tipo = _rr_falhas(contract_reg, event_reg)
    for f in erros_r:
        r.add("R0R", ERRO, f)
    if not erros_r:
        r.ok("R0R", f"tipo da causa bem formado em {len(declaram_r)} versoes; exigem causation_id e "
                    f"nao dizem o tipo: {sem_tipo or 'nenhuma'}")

    # R0S — o vinculo de cada posicao com a anterior
    erros_s, por_onde = _rs_falhas(const, contract_reg, event_reg)
    for f in erros_s:
        r.add("R0S", ERRO, f)
    if not erros_s:
        r.ok("R0S", f"{len(por_onde)} de {len(const['minimum_federated_causal_thread']['cadeia']) - 1} "
                    f"posicoes com anterior declaram o vinculo: "
                    + "; ".join(f"{n} por {', '.join(c)}" for n, c in por_onde.items()))

    # R0N — uma escala na cadeia (CC-08)
    erros_n, avisos_n = _rn_falhas(const, contract_reg)
    for f in erros_n:
        r.add("R0N", ERRO, f)
    for f in avisos_n:
        r.add("R0N", AVISO, f)
    if not erros_n:
        r.ok("R0N", f"scale obrigatorio no envelope; escada canonica == Constituicao "
                    f"({len((contract_reg.get('escala_canonica') or {}).get('degraus') or [])} degraus)")

    # R0O — o teto de cada produtor, computado (CC-08)
    falhas_o = _ro_falhas(prod_reg, contract_reg)
    for f in falhas_o:
        r.add("R0O", ERRO, f)
    if not falhas_o:
        n = len(prod_reg.get("producers") or {})
        nenhum = sum(1 for pv in (prod_reg.get("producers") or {}).values()
                     if (pv.get("teto") or {}).get("teto_externo") == "NENHUM")
        r.ok("R0O", f"{n} de {n} produtores com teto_externo <= teto_interno <= scale_max "
                    f"(NENHUM como degrau zero em {nenhum})")

    # R07 — event_type <-> contrato nos dois sentidos
    ida = {ev: eventos[ev].get("contract_id") for ev in eventos}
    volta = {ct["event_type"]: cid for cid, ct in contratos.items()}
    incoerente = [ev for ev, cid in ida.items() if volta.get(ev) != cid]
    orfaos_ct = [cid for cid, ct in contratos.items() if ct["event_type"] not in eventos]
    if incoerente:
        r.add("R07", ERRO, f"mapeamento inconsistente: {incoerente}")
    if orfaos_ct:
        r.add("R07", AVISO, f"contrato sem evento no registry: {orfaos_ct}")
    if not incoerente and not orfaos_ct:
        r.ok("R07", "event_type <-> contract_id consistente nos dois sentidos")

    # R08 — SemVer estrito
    mal = [f"{cid}@{v}" for cid, v, d in todas_versoes
           if not SEMVER.match(str(v)) or str(d.get("contract_version")) != str(v)]
    if mal:
        r.add("R08", ERRO, f"contract_version fora de SemVer: {mal}",
              "invalidos por politica: v1, 1.0, latest, vazio")
    else:
        r.ok("R08", f"{len(todas_versoes)} versoes em SemVer estrito e chave == campo")

    # R09 — payload_schema resolve
    sem = [f"{cid}@{v}" for cid, v, d in todas_versoes
           if not isinstance(d.get("payload_schema"), dict)]
    refs_ruins = []
    for ev, e in eventos.items():
        ref = e.get("payload_schema")
        if isinstance(ref, str) and "#/contracts/" in ref:
            alvo = ref.split("#/contracts/")[1].split("/")[0]
            if alvo not in contratos:
                refs_ruins.append((ev, ref))
    if sem:
        r.add("R09", ERRO, f"contrato sem payload_schema: {sem}")
    for ev, ref in refs_ruins:
        r.add("R09", ERRO, f"payload_schema nao resolve: {ref}", f"evento {ev}")
    if not sem and not refs_ruins:
        r.ok("R09", "todo payload_schema resolve")

    # R10 — lineage sem conflito
    conflitos = []
    for cid, v, d in todas_versoes:
        req = set(d.get("required_envelope_fields") or [])
        forb = set((d.get("forbidden_envelope_fields") or {}).keys())
        both = req & forb
        if both:
            conflitos.append((f"{cid}@{v}", sorted(both)))
    for cid, campos in conflitos:
        r.add("R10", ERRO, f"campo exigido E proibido em {cid}: {campos}")
    if not conflitos:
        r.ok("R10", "nenhum campo simultaneamente exigido e proibido")

    # R11 — cadeia causal minima completa e ordenada
    cadeia = const["minimum_federated_causal_thread"]["cadeia"]
    faltam = [e for e in cadeia if e not in eventos]
    # R11 depende de R05/R06: sem contract_id resolvido nao ha o que ordenar.
    # Degradar com mensagem, nunca explodir.
    nao_resolve = [e for e in cadeia if e in eventos and
                   str(eventos[e].get("contract_version"))
                   not in (versoes_por_id.get(eventos[e].get("contract_id")) or {})]
    if faltam:
        r.add("R11", ERRO, f"elo da cadeia minima fora do Event Registry: {faltam}")
    elif nao_resolve:
        r.add("R11", ERRO,
              f"elo com contract_id irresolvivel: {nao_resolve}",
              "corrigir R05/R06 antes de avaliar a ordem da cadeia")
    else:
        # As posicoes moram em DOIS registries. Ate 2026-12-23 so as do contrato
        # eram lidas, e a do Event Registry (que o R0J e o genoma leem) nao.
        dos_contratos = {"events": {
            ev: {"posicao_na_cadeia": ((versoes_por_id.get(e.get("contract_id")) or {})
                                       .get(str(e.get("contract_version"))) or {})
                 .get("posicao_na_cadeia")}
            for ev, e in eventos.items()}}
        falhas_11 = [(fonte, f) for fonte, reg in (("Event Registry", event_reg),
                                                  ("Contract Registry", dos_contratos))
                     for f in particao(reg, const)[1]]
        for fonte, f in falhas_11:
            r.add("R11", ERRO, f"posicao_na_cadeia inconsistente: {f}", f"em {fonte}")
        if not falhas_11:
            r.ok("R11", f"cadeia causal minima completa e ordenada ({len(cadeia)} elos)")

        # a separacao de autoridade deve ser monotonica ao longo da cadeia:
        # cada elo pode emitir o que o anterior nao podia, nunca o contrario.
        # Colisao so passa se for decisao registrada (CC-54).
        sanc = (contract_reg.get("lineage_chain") or {}).get("colisoes_sancionadas")
        for nivel, msg in _r11_colisoes(cadeia, eventos, versoes_por_id, sanc):
            if nivel == "OK":
                r.ok("R11", msg)
            else:
                r.add("R11", nivel, msg)

    # R12 — capacidades coerentes com o plano
    incoer = []
    for k, m in monos.items():
        pid = produtores.get(
            const["global"]["canonical_producer_ids"]["registro"][k]["producer_id"], {})
        cap = pid.get("capabilities", {})
        plano = pid.get("authority_class", "")
        if "Authority Plane" in plano and not cap.get("may_authorize"):
            incoer.append(f"{k}: Authority Plane sem may_authorize")
        if "Authority Plane" in plano and cap.get("may_execute"):
            incoer.append(f"{k}: Authority Plane com may_execute (autoridade + execucao)")
        if "Cognition Plane" in plano and cap.get("may_authorize"):
            incoer.append(f"{k}: Cognition Plane com may_authorize (recomenda != autoriza)")
    for m in incoer:
        r.add("R12", ERRO, m)
    if not incoer:
        r.ok("R12", "capacidades coerentes com o plano de autoridade")

    # R13A-D — lineage constitucional de TODO artifact governado.
    # Antes so comparava quem declarava hash; quem nao declarava passava
    # em silencio, que e o pior comportamento possivel num verificador.
    ref_sha = hashes["constitution_sha256"]
    ref_ver = str(const["meta"]["versao"])
    falhas13 = []
    for nome, meta in hashes["governados"].items():
        ver = meta.get("constitution_version")
        sha = meta.get("constitution_sha256")
        compat = meta.get("constitution_compatibility")
        if ver is None:
            falhas13.append(("R13A", nome, "nao declara constitution_version"))
        if sha is None:
            falhas13.append(("R13B", nome, "nao declara constitution_sha256"))
        if sha and sha != ref_sha:
            falhas13.append(("R13C", nome,
                             f"hash {sha[:16]}... != {ref_sha[:16]}... fornecido"))
        if ver and str(ver) != ref_ver and not compat:
            falhas13.append(("R13D", nome,
                             f"versao {ver} != {ref_ver} sem declaracao "
                             f"explicita de compatibilidade"))
    for regra, nome, msg in falhas13:
        r.add(regra, ERRO, f"{nome}: {msg}")
    if not falhas13:
        r.ok("R13A-D", f"{len(hashes['governados'])} artifacts governados "
                       f"com lineage constitucional completo")

    return r


def _self_test() -> int:
    """R0E — o caso real de 2026-09-23, fixado como teste.

    Um verificador que nunca acusou pode estar passando porque nao olha. Aqui
    a chave duplicada e escrita de proposito, e o loader TEM de recusar.
    """
    ok = True

    def diz(cond, msg):
        nonlocal ok
        print(f"  [{'OK  ' if cond else 'FALHA'}] {msg}")
        ok = ok and cond

    def recusa(texto):
        try:
            carregar_estrito(texto)
            return None
        except ChaveDuplicada as e:
            return e

    # O CASO REAL: dois `allOf` no mesmo payload_schema. O yaml.safe_load fica
    # com o ultimo e a regra do primeiro some sem erro nenhum.
    caso_real = """
payload_schema:
  type: object
  allOf:
  - if: {properties: {study_basis: {const: METHOD}}}
    then: {required: [study_method_version]}
  allOf:
  - if: {properties: {candidates: {contains: {required: [where]}}}}
    then: {required: [crs]}
"""
    import yaml as _y
    frouxo = _y.safe_load(caso_real)
    diz(len(frouxo["payload_schema"]["allOf"]) == 1
        and "crs" in str(frouxo["payload_schema"]["allOf"]),
        "o safe_load PERDE o primeiro allOf em silencio — o defeito que R0E fecha")
    e = recusa(caso_real)
    diz(e is not None and e.chave == "allOf", "o loader estrito recusa o allOf duplicado")
    diz(e is not None and e.marca.line + 1 == 7,
        "e aponta a LINHA da segunda ocorrencia, para nao procurar no escuro")

    diz(recusa("a: 1\nb: 2\na: 3\n") is not None, "chave duplicada na raiz e recusada")
    diz(recusa("x:\n  y:\n    z: 1\n    z: 2\n") is not None,
        "chave duplicada em mapa ANINHADO tambem e recusada")
    diz(recusa("lista:\n- k: 1\n  k: 2\n") is not None,
        "chave duplicada dentro de item de lista tambem e recusada")

    # ANCORA DE FUSAO. O `<<` e chave repetida aos olhos do parser, e a primeira
    # versao deste loader quebrava em TODO yaml com ancora — so apareceu ao
    # liga-lo no genoma, que usa fusao no grafo. O consumidor achou o defeito
    # que o pacote nao tinha como achar sozinho.
    fusao = "base: &b\n  a: 1\n  b: 2\n"
    diz(carregar_estrito(fusao + "filho:\n  <<: *b\n  c: 3\n")["filho"] == {"a": 1, "b": 2, "c": 3},
        "ancora de fusao carrega — `<<` nao e chave duplicada")
    diz(carregar_estrito(fusao + "filho:\n  <<: *b\n  a: 9\n")["filho"] == {"a": 9, "b": 2},
        "substituir chave HERDADA e o mecanismo funcionando, e nao duplicata")
    diz(recusa(fusao + "filho:\n  <<: *b\n  c: 3\n  c: 4\n") is not None,
        "e a duplicata de verdade AO LADO da fusao continua sendo pega")

    diz(recusa("a: 1\nb: 2\n") is None, "yaml sem duplicata passa — controle positivo")
    diz(carregar_estrito("a: 1\nb: [1, 2]\n") == {"a": 1, "b": [1, 2]},
        "e o valor lido continua o mesmo do safe_load")

    # ------------------------------------------------------------------
    # R0H — as mutacoes da fonte da publicacao permitida da Testemunha.
    #
    # A regra nasceu junto com a emenda que ela guarda, e por isso tem de ser
    # exercitada contra fontes DEFEITUOSAS aqui: uma regra escrita ao lado do
    # dado que a satisfaz esta sempre verde e nao prova nada. A mutacao que mais
    # importa e o prefixo vazio — ele revoga a proibicao PARECENDO cumpri-la.
    r0h = _r0h_falhas

    boa = {
        "instance_id": "liceu.authority#mother-witness",
        "authority_role": "WITNESS",
        "PROIBICOES": ["nunca autoriza", "nunca estabelece teto",
                       "nunca assume o papel da ativa"],
        "PUBLICACAO_PERMITIDA": {
            "prefixos": ["authority.witness."],
            "fail_closed": "ausencia recusa TODA publicacao",
        },
    }
    diz(not r0h(boa), "R0H aceita uma fonte bem formada")

    import copy as _c
    m = _c.deepcopy(boa); m["PUBLICACAO_PERMITIDA"]["prefixos"] = ["", "authority.witness."]
    diz(bool(r0h(m)), "R0H recusa PREFIXO VAZIO — ele casaria com qualquer event_type")
    m = _c.deepcopy(boa); m["PUBLICACAO_PERMITIDA"]["prefixos"] = []
    diz(bool(r0h(m)), "R0H recusa lista de prefixos VAZIA")
    m = _c.deepcopy(boa); del m["PUBLICACAO_PERMITIDA"]
    diz(bool(r0h(m)), "R0H recusa a AUSENCIA do bloco: sem fonte nao ha derivacao")
    m = _c.deepcopy(boa); m["PUBLICACAO_PERMITIDA"]["prefixos"] = ["authority.witness.attested"]
    diz(bool(r0h(m)), "R0H recusa prefixo que e event_type COMPLETO (sem ponto final)")
    m = _c.deepcopy(boa); del m["PUBLICACAO_PERMITIDA"]["fail_closed"]
    diz(bool(r0h(m)), "R0H recusa fonte que nao diz o que acontece na AUSENCIA dela")
    m = _c.deepcopy(boa); m["PROIBICOES"] = ["nunca autoriza", "nunca estabelece teto"]
    diz(bool(r0h(m)), "R0H recusa quando uma das TRES proibicoes desaparece")
    m = _c.deepcopy(boa)
    m["VOTO_NO_LOG_DE_CONSENSO"] = {"permitido": True,
                                    "o_que_o_voto_NAO_decide": ["nunca autoriza"]}
    diz(bool(r0h(m)),
        "R0H recusa permissao de voto que NAO repete as tres proibicoes — "
        "afrouxar por omissao e o modo de falha desta emenda")
    m = _c.deepcopy(boa)
    m["VOTO_NO_LOG_DE_CONSENSO"] = {
        "permitido": "sim",
        "o_que_o_voto_NAO_decide": ["nunca autoriza", "nunca estabelece teto",
                                    "nunca assume o papel da ativa"]}
    diz(bool(r0h(m)), "R0H recusa `permitido` nao-booleano: permissao ambigua nao e permissao")

    # E a fonte REAL do pacote passa pela regra que a guarda.
    import os as _os
    import yaml as _yy
    _reg = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "liceu_producer_registry.yaml")
    if _os.path.exists(_reg):
        with open(_reg, "rb") as _fh:
            _d = _yy.safe_load(_fh.read().decode("utf-8"))
        _w = None
        for _cid, _cv in (_d.get("producers") or {}).items():
            for _i in (_cv.get("instances") or []):
                if _i.get("authority_role") == "WITNESS":
                    _w = _i
        diz(_w is not None and not r0h(_w),
            "a fonte REAL deste pacote passa pela R0H")

    # R0I — IMPLEMENTED exige recibo de conformance contra produtor real
    _ok_recibo = {"forma": "CI", "repo": "Archimedes-ImobTech-LICEU-6.0-", "producer_sha": "a" * 40,
                  "run_id": "1", "job_id": "2", "test": "t", "passed_at": "2026-11-29",
                  "contra": "PRODUTOR_REAL"}
    _ok_lab = {"forma": "LABORATORIO", "repo": "Archimedes-ImobTech-LICEU-6.0-", "producer_sha": "a" * 40,
               "test": "t", "passed_at": "2026-11-29", "contra": "PRODUTOR_REAL",
               "recibo_repo": "LICEU_6.0_CONSTRUTORA_VIRTUAL", "recibo_commit": "b" * 40,
               "recibo_path": "infra/laboratorio/x.json", "recibo_sha256": "c" * 64}
    diz(not _rimpl_falhas("x", {"implementation_status": "IMPLEMENTED", "conformance_tests": [_ok_lab]}),
        "R0I aceita recibo de LABORATORIO completo")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED",
                                 "conformance_tests": [dict(_ok_lab, recibo_sha256="")]})),
        "R0I recusa recibo de LABORATORIO sem o sha256 do arquivo")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED",
                                 "conformance_tests": [{k: v for k, v in _ok_recibo.items() if k != "forma"}]})),
        "R0I recusa recibo sem forma: CI e laboratorio nao se leem um pelo outro")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED",
                                 "conformance_tests": [dict(_ok_lab, forma="CI")]})),
        "R0I recusa recibo de laboratorio rotulado CI (sem run_id e job_id)")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED", "conformance_tests": []})),
        "R0I recusa IMPLEMENTED com conformance_tests vazio")
    diz(not _rimpl_falhas("x", {"implementation_status": "IMPLEMENTED", "conformance_tests": [_ok_recibo]}),
        "R0I aceita IMPLEMENTED com recibo completo")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED",
                                 "conformance_tests": [dict(_ok_recibo, contra="FIXTURE")]})),
        "R0I recusa recibo contra fixture: so PRODUTOR_REAL promove")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTED",
                                 "conformance_tests": [dict(_ok_recibo, producer_sha="abc123")]})),
        "R0I recusa sha abreviado do produtor")
    diz(bool(_rimpl_falhas("x", {"implementation_status": "IMPLEMENTADO"})),
        "R0I recusa status fora do vocabulario")
    # A OUTRA METADE: sem a regra, a marcacao passa. Roda a verificacao inteira
    # sobre os registries REAIS com um evento promovido sem recibo, com a regra
    # e sem ela (a mutacao), e exige que o veredito mude.
    try:
        import copy as _cp
        _aqui = _os.path.dirname(_os.path.abspath(__file__))
        def _ler(n):
            with open(_os.path.join(_aqui, n), "rb") as fh:
                _b = fh.read()
            return _yy.safe_load(_b.decode("utf-8")), hashlib.sha256(_b).hexdigest()
        (_const, _csha), (_prod, _), (_ctr, _ctsha), (_evr, _), (_led, _) = (
            _ler(n) for n in ("liceu_constitution.yaml", "liceu_producer_registry.yaml",
                              "liceu_contract_registry.yaml", "liceu_event_registry.yaml",
                              "liceu_event_reconciliation_ledger.yaml"))
        _evr = _cp.deepcopy(_evr)
        _evr["events"]["archimedes.planning.state.authoritative"]["implementation_status"] = "IMPLEMENTED"
        # SEM recibo, explicitamente: quando o evento real ganhar recibo, a
        # mutacao continua testando a promocao sem ele (e nao a promocao certa)
        _evr["events"]["archimedes.planning.state.authoritative"]["conformance_tests"] = []
        _hashes = {"constitution_sha256": _csha, "contract_registry_sha256": _ctsha,
                   "governados": {"producer_registry": _prod.get("meta", {}),
                                  "contract_registry": _ctr.get("meta", {}),
                                  "event_registry": _evr.get("meta", {}),
                                  "reconciliation_ledger": _led.get("meta", {})}}
        _args = (_const, _prod, _ctr, _evr, _led, _hashes)
        _com = [i for i in verificar(*_args).erros if i[0] == "R0I"]
        _orig = globals()["_rimpl_falhas"]
        globals()["_rimpl_falhas"] = lambda ev, e: []
        try:
            _sem = [i for i in verificar(*_args).erros if i[0] == "R0I"]
        finally:
            globals()["_rimpl_falhas"] = _orig
        diz(bool(_com) and not _sem,
            "MUTACAO: com a R0I a promocao sem recibo e ERRO; sem ela, passa em silencio")
    except Exception as exc:  # pragma: no cover
        diz(False, f"a mutacao da R0I nao rodou: {exc!r}")

    # R0J / R0K — o campo por contrato e o que falta por evento (CC-41).
    # Uma metade: o checker recusa. A outra (a mutacao): sem a regra, passa.
    try:
        import copy as _cp2
        _aqui2 = _os.path.dirname(_os.path.abspath(__file__))

        def _ler2(n):
            with open(_os.path.join(_aqui2, n), "rb") as fh:
                _b = fh.read()
            return _yy.safe_load(_b.decode("utf-8")), hashlib.sha256(_b).hexdigest()
        (_c2, _cs2), (_p2, _), (_t2, _ts2), (_e2, _), (_l2, _) = (
            _ler2(n) for n in ("liceu_constitution.yaml", "liceu_producer_registry.yaml",
                               "liceu_contract_registry.yaml", "liceu_event_registry.yaml",
                               "liceu_event_reconciliation_ledger.yaml"))

        def _roda(ctr, evr, regra):
            hs = {"constitution_sha256": _cs2, "contract_registry_sha256": _ts2,
                  "governados": {"producer_registry": _p2.get("meta", {}),
                                 "contract_registry": ctr.get("meta", {}),
                                 "event_registry": evr.get("meta", {}),
                                 "reconciliation_ledger": _l2.get("meta", {})}}
            return [i for i in verificar(_c2, _p2, ctr, evr, _l2, hs).erros if i[0] == regra]

        def _com_e_sem(ctr, evr, regra, func):
            com = _roda(ctr, evr, regra)
            orig = globals()[func]
            globals()[func] = lambda *a, **k: []
            try:
                sem = _roda(ctr, evr, regra)
            finally:
                globals()[func] = orig
            return com, sem

        diz(not _roda(_t2, _e2, "R0J") and not _roda(_t2, _e2, "R0K"),
            "R0J/R0K: os registries REAIS passam")

        # contrato ACTIVE sem o campo
        _t = _cp2.deepcopy(_t2)
        del _t["contracts"]["liceu.opera.execution"]["1.0.0"]["implementation_status"]
        com, sem = _com_e_sem(_t, _e2, "R0J", "_rj_falhas")
        diz(bool(com) and not sem,
            "MUTACAO R0J: contrato ACTIVE sem implementation_status e ERRO; sem a regra, passa")

        # ITEM 4 do cartao: contrato marcado IMPLEMENTED sem conformance passando
        _t = _cp2.deepcopy(_t2)
        _t["contracts"]["liceu.opera.execution"]["1.0.0"]["implementation_status"] = "IMPLEMENTED"
        com, sem = _com_e_sem(_t, _e2, "R0J", "_rj_falhas")
        diz(bool(com) and not sem,
            "MUTACAO R0J: contrato IMPLEMENTED cujo evento nao tem recibo e ERRO; sem a regra, passa")

        # contrato sem evento (CEA) marcado IMPLEMENTED: nao ha onde morar recibo
        _t = _cp2.deepcopy(_t2)
        _t["contracts"]["liceu.cea.financial-exposure"]["1.0.0"]["implementation_status"] = "IMPLEMENTED"
        diz(bool(_roda(_t, _e2, "R0J")),
            "R0J recusa IMPLEMENTED em contrato sem evento no registry (os 2 do CEA)")

        # a contagem e DERIVADA: promover no par contrato+evento muda o numero
        _cd0 = contagem_derivada(_t2, _e2)
        _t = _cp2.deepcopy(_t2)
        _t["contracts"]["liceu.opera.execution"]["1.0.0"]["implementation_status"] = "IMPLEMENTED"
        diz(len(contagem_derivada(_t, _e2)["implementados"]) == len(_cd0["implementados"]) + 1,
            "a contagem de implementados e derivada do campo, nao escrita")

        # evento nao IMPLEMENTED sem o que falta
        _e = _cp2.deepcopy(_e2)
        del _e["events"]["opera.execution.created"]["para_implemented"]
        com, sem = _com_e_sem(_t2, _e, "R0K", "_rk_falhas")
        diz(bool(com) and not sem,
            "MUTACAO R0K: evento nao IMPLEMENTED sem para_implemented e ERRO; sem a regra, passa")

        _e = _cp2.deepcopy(_e2)
        _e["events"]["opera.execution.created"]["para_implemented"]["medido_em"]["commit"] = "5d002ab"
        diz(bool(_roda(_t2, _e, "R0K")), "R0K recusa commit abreviado em medido_em")

        _e = _cp2.deepcopy(_e2)
        _e["events"]["archimedes.planning.state.authoritative"]["para_implemented"] = {"teste": "x"}
        diz(bool(_roda(_t2, _e, "R0K")), "R0K recusa evento IMPLEMENTED que ainda diz o que falta")

        diz(all(l["repositorio"] for l in o_que_falta(_e2, _p2)),
            "o repositorio de cada evento deriva do Producer Registry (authority via hosted_in)")
    except Exception as exc:  # pragma: no cover
        diz(False, f"as mutacoes da R0J/R0K nao rodaram: {exc!r}")

    # R11 — colisoes sancionadas (CC-54), sobre os registries REAIS
    try:
        import copy as _cp5
        _aqui5 = _os.path.dirname(_os.path.abspath(__file__))

        def _ler5(n):
            with open(_os.path.join(_aqui5, n), "rb") as fh:
                return _yy.safe_load(fh.read().decode("utf-8"))
        _c5, _t5, _e5 = (_ler5(n) for n in ("liceu_constitution.yaml", "liceu_contract_registry.yaml",
                                              "liceu_event_registry.yaml"))
        _cad = _c5["minimum_federated_causal_thread"]["cadeia"]
        _vpi = {cid: dict(vs) for cid, vs in _t5["contracts"].items()}
        _sanc = _t5["lineage_chain"]["colisoes_sancionadas"]

        def _niveis(vpi, sanc):
            return [n for n, _ in _r11_colisoes(_cad, _e5["events"], vpi, sanc)]
        diz(_niveis(_vpi, _sanc) == ["OK"], "R11: com a lista como esta, a colisao do elo 5 passa citando a decisao")

        # 1. colisao nova, inventada, fora da lista
        _v2 = _cp5.deepcopy(_vpi)
        _anchor = _e5["events"]["anchor.authorization.granted"]
        _ct = _v2[_anchor["contract_id"]][str(_anchor["contract_version"])]
        _ct.setdefault("forbidden_envelope_fields", {})["causation_id"] = "colisao inventada pelo teste"
        _n = _niveis(_v2, _sanc)
        diz(ERRO in _n, "R11: colisao nova fora da lista e ERRO")

        # 2. decision_id tirado da lista
        diz(_niveis(_vpi, []) == [ERRO], "R11: sem a sancao, a colisao do elo 5 que era aviso vira ERRO")

        # sancao sem motivo nao e sancao
        _s3 = [dict(_sanc[0], motivo="")]
        diz(ERRO in _niveis(_vpi, _s3), "R11: sancao sem motivo e ERRO")

        # MUTACAO: sem a regra (toda colisao lida como sancionada), a inventada passa
        _orig11 = globals()["_r11_colisoes"]
        globals()["_r11_colisoes"] = lambda *a: [("OK", "x")]
        try:
            diz(ERRO not in [n for n, _ in globals()["_r11_colisoes"](_cad, _e5["events"], _v2, _sanc)],
                "MUTACAO R11: sem a regra, a colisao inventada passa sem acusacao")
        finally:
            globals()["_r11_colisoes"] = _orig11
    except Exception as exc:  # pragma: no cover
        diz(False, f"as mutacoes da R11 nao rodaram: {exc!r}")

    # R0M — a promocao passa pelo ledger (CC-53, caminho A)
    try:
        import copy as _cp4
        _aqui4 = _os.path.dirname(_os.path.abspath(__file__))

        def _ler4(n):
            with open(_os.path.join(_aqui4, n), "rb") as fh:
                return _yy.safe_load(fh.read().decode("utf-8"))
        _evr4, _led4 = _ler4("liceu_event_registry.yaml"), _ler4("liceu_event_reconciliation_ledger.yaml")
        _alvo = "archimedes.planning.state.authoritative"
        diz(not _rm_falhas(_evr4, _led4), "R0M: o registry e o ledger REAIS concordam sobre a promocao")

        # o caso de 29/11: IMPLEMENTED no registry, ledger em NOT_DISCOVERED sem promocao
        _sem = _cp4.deepcopy(_led4)
        del _sem["P2_5A_minimum_causal_thread"][_alvo]["promocao"]
        diz(bool(_rm_falhas(_evr4, _sem)), "R0M: IMPLEMENTED com o ledger em NOT_DISCOVERED e ERRO")
        _orig_rm = globals()["_rm_falhas"]
        globals()["_rm_falhas"] = lambda e, l: []
        try:
            diz(not globals()["_rm_falhas"](_evr4, _sem),
                "MUTACAO R0M: sem a regra, o ledger ignorado passa em silencio")
        finally:
            globals()["_rm_falhas"] = _orig_rm

        # evento de teste promovido sem entrada nenhuma no ledger
        _ev5 = _cp4.deepcopy(_evr4)
        _ev5["events"]["cefeida.evidence.published"]["implementation_status"] = "IMPLEMENTED"
        diz(any("cefeida" in f for f in _rm_falhas(_ev5, _led4)),
            "R0M: evento de teste IMPLEMENTED cujo ledger esta NOT_DISCOVERED e recusado")

        # item do ledger sem resposta, e PENDENTE sem motivo
        _m = _cp4.deepcopy(_led4)
        _m["P2_5A_minimum_causal_thread"][_alvo]["promocao"]["evidence_required"].pop()
        diz(bool(_rm_falhas(_evr4, _m)), "R0M: item de evidence_required sem resposta e ERRO")
        _m = _cp4.deepcopy(_led4)
        _m["P2_5A_minimum_causal_thread"][_alvo]["promocao"]["evidence_required"][-1]["motivo"] = ""
        diz(bool(_rm_falhas(_evr4, _m)), "R0M: PENDENTE sem motivo e ERRO")

        # runtime_verified true com evidencia pendente: contradicao
        _m = _cp4.deepcopy(_led4)
        _m["P2_5A_minimum_causal_thread"][_alvo]["promocao"]["runtime_verified"] = True
        diz(bool(_rm_falhas(_evr4, _m)), "R0M: runtime_verified true com evidencia PENDENTE e ERRO")
    except Exception as exc:  # pragma: no cover
        diz(False, f"as mutacoes da R0M nao rodaram: {exc!r}")

    # R0L — uma versao, um conteudo (CC-52), sobre os bytes REAIS do pacote
    try:
        _aqui3 = _os.path.dirname(_os.path.abspath(__file__))
        with open(_os.path.join(_aqui3, ARQ_VERSOES), "rb") as fh:
            _mapa = _yy.safe_load(fh.read().decode("utf-8"))
        _cont = {}
        for _n in CAMPO_DE_VERSAO:
            with open(_os.path.join(_aqui3, _n), "rb") as fh:
                _cont[_n] = fh.read()
        _ev = "liceu_event_registry.yaml"
        diz(not _rl(_mapa, _cont)[0], "R0L: os cinco governados REAIS conferem com o par registrado")

        # 1. um byte muda, a versao nao
        _mut = dict(_cont, **{_ev: _cont[_ev] + b"# um byte a mais\n"})
        diz(bool(_rl(_mapa, _mut)[0]), "R0L: conteudo alterado sem subir a versao e ERRO")

        # a outra metade: sem a regra, o mesmo byte passa em silencio
        _orig_rl = globals()["_rl"]
        globals()["_rl"] = lambda mapa, conteudos: ([], [], [])
        try:
            diz(not globals()["_rl"](_mapa, _mut)[0],
                "MUTACAO R0L: sem a regra, o conteudo alterado com a mesma versao passa")
        finally:
            globals()["_rl"] = _orig_rl

        # 2. o byte muda E a versao sobe, com o par novo registrado
        _v = versao_declarada(_ev, _cont[_ev])
        _novo = _cont[_ev].replace(f"versao: {_v}".encode(), b"versao: 99.0.0", 1) + b"# mudou\n"
        _m2 = {"pares": {k: dict(v) for k, v in _mapa["pares"].items()}}
        _m2["pares"][_ev]["99.0.0"] = {"sha256": hashlib.sha256(_novo).hexdigest(),
                                       "sha256_sem_versao": sha256_sem_versao(_ev, _novo)}
        diz(not _rl(_m2, dict(_cont, **{_ev: _novo}))[0],
            "R0L: conteudo alterado COM versao nova registrada passa")

        # 3. bump vazio: so a versao muda -- permitido, e dito (AVISO, nunca silencio)
        _vazio = _cont[_ev].replace(f"versao: {_v}".encode(), b"versao: 99.0.1", 1)
        _m3 = {"pares": {k: dict(v) for k, v in _mapa["pares"].items()}}
        _m3["pares"][_ev]["99.0.1"] = {"sha256": hashlib.sha256(_vazio).hexdigest(),
                                       "sha256_sem_versao": sha256_sem_versao(_ev, _vazio)}
        _e3, _a3, _ = _rl(_m3, dict(_cont, **{_ev: _vazio}))
        diz(not _e3 and any("bump vazio" in x for x in _a3),
            "R0L: bump vazio nao e ERRO e sai como AVISO (decisao escrita no arquivo de pares)")

        # versao que nao tem par: ERRO, nunca "nada a comparar"
        _sem = dict(_cont, **{_ev: _cont[_ev].replace(f"versao: {_v}".encode(), b"versao: 0.0.1", 1)})
        diz(bool(_rl(_mapa, _sem)[0]), "R0L: versao declarada sem par registrado e ERRO")

        # o caso real de 30/11: 1.10.0 com o evento promovido
        _caso = _cont[_ev].replace(f"versao: {_v}".encode(), b"versao: 1.10.0", 1)
        _m4 = {"pares": {_ev: {"1.10.0": {"sha256": "f" * 64, "sha256_sem_versao": "f" * 64}}}}
        diz(bool(_rl(_m4, {_ev: _caso})[0]),
            "R0L: o caso de 30/11 (1.10.0 com conteudo diferente do registrado) e ERRO")
    except Exception as exc:  # pragma: no cover
        diz(False, f"as mutacoes da R0L nao rodaram: {exc!r}")

    # R0N / R0O — escala (CC-08), sobre os artifacts REAIS e com as metades negativas
    try:
        import copy as _cp5
        _aqui5 = _os.path.dirname(_os.path.abspath(__file__))

        def _ler5(n):
            with open(_os.path.join(_aqui5, n), "rb") as fh:
                return _yy.safe_load(fh.read().decode("utf-8"))
        _c5, _cr5, _pr5 = (_ler5("liceu_constitution.yaml"), _ler5("liceu_contract_registry.yaml"),
                           _ler5("liceu_producer_registry.yaml"))
        diz(not _rn_falhas(_c5, _cr5)[0], "R0N: o registry REAL carrega uma escala, a da Constituicao")
        diz(not _ro_falhas(_pr5, _cr5), "R0O: os tetos REAIS dos dezesseis produtores fecham o invariante")

        _m = _cp5.deepcopy(_cr5)
        _m["envelope_baseline"]["sempre_obrigatorios"].remove("scale")
        diz(bool(_rn_falhas(_c5, _m)[0]), "R0N: envelope sem `scale` obrigatorio e ERRO")
        _orig_rn = globals()["_rn_falhas"]
        globals()["_rn_falhas"] = lambda c, cr: ([], [])
        try:
            diz(not globals()["_rn_falhas"](_c5, _m)[0],
                "MUTACAO R0N: sem a regra, o envelope sem escala passa em silencio")
        finally:
            globals()["_rn_falhas"] = _orig_rn
        _m = _cp5.deepcopy(_cr5)
        _m["escala_canonica"]["degraus"] = ["SITE", "REGION", "TERRITORY", "CONTINENTAL", "PLANETARY"]
        diz(bool(_rn_falhas(_c5, _m)[0]), "R0N: a outra escada como canonica diverge da Constituicao e e ERRO")
        _m = _cp5.deepcopy(_cr5)
        del _m["escala_canonica"]["traducao_territorial_scope"]["REGION"]
        diz(bool(_rn_falhas(_c5, _m)[0]), "R0N: territorial_scope sem entrada na traducao e ERRO")
        diz(not _rn_falhas(_c5, _cr5)[1], "R0N: toda traducao de territorial_scope esta decidida")
        _m = _cp5.deepcopy(_cr5)
        _m["escala_canonica"]["traducao_territorial_scope"]["TERRITORY"] = None
        diz(any("TERRITORY" in a for a in _rn_falhas(_c5, _m)[1]),
            "R0N: traducao pendente (null) sai como AVISO, nunca em silencio")

        # o caso do cartao: o JURIDICOTECH (liceu.legal, scale_max REGIONAL) com teto CONTINENTAL
        _m = _cp5.deepcopy(_pr5)
        _m["producers"]["liceu.legal"]["teto"]["teto_interno"] = "CONTINENTAL"
        diz(any("liceu.legal" in f for f in _ro_falhas(_m, _cr5)),
            "R0O: liceu.legal com teto_interno CONTINENTAL acima do scale_max REGIONAL e ERRO")
        _orig_ro = globals()["_ro_falhas"]
        globals()["_ro_falhas"] = lambda p, cr: []
        try:
            diz(not globals()["_ro_falhas"](_m, _cr5),
                "MUTACAO R0O: sem a regra, o teto acima do mandato passa em silencio")
        finally:
            globals()["_ro_falhas"] = _orig_ro
        _m = _cp5.deepcopy(_pr5)
        _m["producers"]["liceu.legal"]["teto"]["scale_max"] = "NENHUM"
        diz(bool(_ro_falhas(_m, _cr5)), "R0O: NENHUM como scale_max e ERRO (degrau zero so nos tetos)")
        _m = _cp5.deepcopy(_pr5)
        _m["producers"]["liceu.opera"]["teto"]["teto_externo"] = "REGIONAL"
        diz(bool(_ro_falhas(_m, _cr5)), "R0O: teto_externo acima do teto_interno e ERRO")
    except Exception as exc:  # pragma: no cover
        diz(False, f"as mutacoes da R0N/R0O nao rodaram: {exc!r}")

    # os artifacts REAIS do pacote carregam limpos
    import os
    aqui = os.path.dirname(os.path.abspath(__file__))
    limpos = True
    for nome in ARTIFACTS_GOVERNADOS:
        caminho = os.path.join(aqui, nome)
        if not os.path.exists(caminho):
            continue
        try:
            with open(caminho, "rb") as f:
                carregar_estrito(f.read())
        except ChaveDuplicada as exc:
            limpos = False
            print(f"        {nome}: {exc}")
    diz(limpos, "os artifacts governados deste pacote nao tem chave duplicada")

    print(f"\n{'TODOS OS CASOS CORRETOS' if ok else 'HOUVE FALHA'}")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--constitution", default="liceu_constitution.yaml")
    ap.add_argument("--producers", default="liceu_producer_registry.yaml")
    ap.add_argument("--contracts", default="liceu_contract_registry.yaml")
    ap.add_argument("--events", default="liceu_event_registry.yaml")
    ap.add_argument("--ledger", default="liceu_event_reconciliation_ledger.yaml")
    ap.add_argument("--json")
    ap.add_argument("--package-dir", default=".",
                    help="diretorio do pacote a verificar (R00)")
    ap.add_argument("--write-manifest", metavar="ARQ",
                    help="gera MANIFEST com sha256 de cada peca")
    ap.add_argument("--self-test", action="store_true",
                    help="R0E: prova que a chave duplicada e recusada")
    ap.add_argument("--o-que-falta", action="store_true",
                    help="R0K: para cada evento, o que falta para IMPLEMENTED")
    ap.add_argument("--registrar-versoes", action="store_true",
                    help="R0L: registra o par versao -> sha256 da versao corrente de cada governado")
    a = ap.parse_args()

    if a.registrar_versoes:
        feitos = registrar_versoes(a.package_dir)
        print("pares registrados: " + (", ".join(feitos) if feitos else "nenhum (todos ja estavam)"))
        return 0

    if a.self_test:
        return _self_test()

    # --package-dir precisa resolver TAMBEM os caminhos dos artifacts, nao so
    # o R00. Sem isto, rodar de um cwd diferente do pacote (o caso do CI, que
    # executa da raiz do repo com o pacote em .liceu/) quebra com
    # FileNotFoundError. Achado pelo teste de shell do workflow.
    import os as _os
    if a.package_dir and a.package_dir != ".":
        for campo in ("constitution", "producers", "contracts", "events", "ledger"):
            v = getattr(a, campo)
            if not _os.path.isabs(v) and not _os.path.exists(v):
                setattr(a, campo, _os.path.join(a.package_dir, v))

    # R0E — carga ESTRITA. Chave duplicada nao vira aviso nem TODO: derruba a
    # verificacao antes de qualquer regra, porque um artifact que perdeu uma
    # regra em silencio nao e um artifact sobre o qual valha a pena opinar.
    duplicadas = []

    def carregar(p):
        with open(p, "rb") as f:
            b = f.read()
        try:
            return carregar_estrito(b), hashlib.sha256(b).hexdigest()
        except ChaveDuplicada as e:
            duplicadas.append((p, e))
            return yaml.safe_load(b), hashlib.sha256(b).hexdigest()

    const, csha = carregar(a.constitution)
    prod, _ = carregar(a.producers)
    ctr, ctsha = carregar(a.contracts)
    evr, _ = carregar(a.events)
    try:
        led, _ = carregar(a.ledger)
    except OSError:
        led = {"meta": {}}

    if duplicadas:
        print("CHAVE DUPLICADA EM ARTIFACT GOVERNADO\n")
        for caminho, e in duplicadas:
            print(f"  x {caminho}: {e}")
        print("\nO YAML fica com a ULTIMA ocorrencia e descarta a primeira, SEM ERRO.")
        print("A regra que estava na primeira deixou de existir e nada acusaria.")
        print("Corrija o arquivo: uma chave por mapa, e ramos de `allOf` na MESMA lista.")
        return 1

    hashes = {
        "constitution_sha256": csha,
        "contract_registry_sha256": ctsha,
        # TODO artifact governado entra aqui. Ausencia de lineage e ERRO,
        # nunca omissao silenciosa.
        "governados": {
            "producer_registry": prod.get("meta", {}),
            "contract_registry": ctr.get("meta", {}),
            "event_registry": evr.get("meta", {}),
            "reconciliation_ledger": led.get("meta", {}),
        },
    }

    if a.write_manifest:
        man = gerar_manifest(a.package_dir)
        with open(a.write_manifest, "w", encoding="utf-8") as f:
            f.write("# LICEU 6.0 — MANIFEST do pacote de protocolo\n")
            f.write("# Verifique com: sha256sum -c MANIFEST\n")
            for nome, h in sorted(man.items()):
                f.write(f"{h}  {nome}\n")
        print(f"MANIFEST gravado: {a.write_manifest} ({len(man)} pecas)")

    if a.o_que_falta:
        print("O QUE FALTA PARA IMPLEMENTED, POR EVENTO (repositorio derivado do Producer Registry)\n")
        for l in sorted(o_que_falta(evr, prod), key=lambda l: (l["posicao"] is None, l["posicao"] or 0, l["evento"])):
            pos = "-" if l["posicao"] is None else l["posicao"]
            print(f"[{pos}] {l['evento']}  {l['status']}")
            print(f"    produtor {l['produtor']}  repositorio {l['repositorio']}"
                  + (f"  medido em {l['medido_em'][:7]}" if l["medido_em"] else ""))
            if l["teste"]:
                print(f"    teste: {l['teste']}")
            for f in l["falta"]:
                print(f"    - {f}")
            print()
        return 0

    print(f"Registry Consistency Checker v{CHECKER_VERSION}")
    print(f"constituicao v{const['meta']['versao']} ({csha[:16]})\n")

    # R00 primeiro: nao adianta verificar coerencia de um pacote incompleto
    r0 = verificar_pacote(a.package_dir)
    r = verificar(const, prod, ctr, evr, led, hashes)
    r.itens = r0.itens + r.itens

    # R0L — uma versao, um conteudo. Le os BYTES de cada governado no pacote.
    rl = Resultado()
    try:
        with open(_os.path.join(a.package_dir, ARQ_VERSOES), "rb") as fh:
            mapa_v = yaml.safe_load(fh.read().decode("utf-8"))
    except OSError:
        mapa_v = None
        rl.add("R0L", ERRO, f"{ARQ_VERSOES} ausente: nenhuma versao tem conteudo registrado")
    if mapa_v is not None:
        conteudos = {}
        for nome, cam in (("liceu_constitution.yaml", a.constitution),
                          ("liceu_producer_registry.yaml", a.producers),
                          ("liceu_contract_registry.yaml", a.contracts),
                          ("liceu_event_registry.yaml", a.events),
                          ("liceu_event_reconciliation_ledger.yaml", a.ledger)):
            try:
                with open(cam, "rb") as fh:
                    conteudos[nome] = fh.read()
            except OSError:
                pass
        e_l, av_l, ok_l = _rl(mapa_v, conteudos)
        for m in e_l:
            rl.add("R0L", ERRO, m)
        for m in av_l:
            rl.add("R0L", AVISO, m)
        if not e_l:
            rl.ok("R0L", f"{len(ok_l)} governados: o conteudo e o registrado para a versao que cada "
                         f"um declara ({', '.join(ok_l)})")
    r.itens = r.itens + rl.itens

    for regra, nivel, msg, det in r.itens:
        marca = {"OK": "OK   ", ERRO: "ERRO ", AVISO: "AVISO"}[nivel]
        print(f"  [{marca}] {regra:9} {msg}")
        if det:
            print(f"                     {det}")

    print(f"\n{len(r.erros)} erro(s), {len(r.avisos)} aviso(s)")

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({
                "artifact_type": "REGISTRY_CONSISTENCY",
                "lineage": {
                    "constitution_version": const["meta"]["versao"],
                    "constitution_sha256": csha,
                    "contract_registry_sha256": ctsha,
                    "registry_checker_version": CHECKER_VERSION,
                    "timestamp": datetime.datetime.now(
                        datetime.timezone.utc).isoformat(),
                },
                "erros": len(r.erros),
                "avisos": len(r.avisos),
                "itens": [{"regra": a_, "nivel": b_, "mensagem": c_, "detalhe": d_}
                          for a_, b_, c_, d_ in r.itens],
            }, f, ensure_ascii=False, indent=2)
        print(f"Artifact: {a.json}")

    return 1 if r.erros else 0


if __name__ == "__main__":
    sys.exit(main())
