#!/usr/bin/env python3
"""LICEU 6.0 — estado da referencia: INDETERMINADA nao vira regra habilitada (GX-07).

Uma referencia de conhecimento (regra normativa, perfil de zona, metodologia)
carrega o seu ESTADO em campo de primeira classe, lido por maquina:

    estado: HABILITADA | INDETERMINADA | REVOGADA | EM_REVISAO

So HABILITADA sustenta veredito conclusivo. Qualquer outro estado -- e a
AUSENCIA do campo, que vale INDETERMINADA -- faz o veredito sair
INDETERMINADO com o motivo nomeado, nunca "conforme" nem "nao conforme". E a
regra do `exit 0` ambiguo do CC-39 aplicada ao acervo: quem nao declarou que a
regra vige nao a habilitou, e prosa em negrito ("Estado: vigencia
INDETERMINADA") nao e campo.

Valor fora da lista fechada (`"habilitada"`, `True`, `1`, `"VIGENTE"`) nao e
tolerado nem coagido: a referencia e RECUSADA (ValueError). Quem habilita e o
titular, com data; o kit nao promove estado.

Primeiro consumidor: o motor `conformidade_urbanistica` do JURIDICO-TECH (#33),
que tem a sua propria guarda com a mesma regra. Este modulo e a forma comum
para o proximo consumidor -- CEFEIDA, JOHN e ACADEMIA nao leem referencia
normativa hoje (medido em 2026-12-01), e a regra fica pronta para quando lerem.

Uso:
    from liceu_referencia import veredito_com_referencias
    v = veredito_com_referencias("NAO_CONFORME", [perfil], indeterminado="INDETERMINADO")
    v["veredito"]   # "INDETERMINADO" se alguma referencia nao esta HABILITADA

    python3 liceu_referencia.py --self-test
"""
from __future__ import annotations

import sys

REFERENCIA_VERSION = "1.0.0"

HABILITADA = "HABILITADA"
INDETERMINADA = "INDETERMINADA"
REVOGADA = "REVOGADA"
EM_REVISAO = "EM_REVISAO"
ESTADOS = (HABILITADA, INDETERMINADA, REVOGADA, EM_REVISAO)


def estado_da_referencia(ref: dict) -> str:
    """O estado declarado; ausente vale INDETERMINADA; fora da lista recusa."""
    if not isinstance(ref, dict):
        raise ValueError(f"referencia nao e um mapeamento: {type(ref).__name__}")
    if "estado" not in ref:
        return INDETERMINADA
    estado = ref["estado"]
    # identidade com a lista fechada: nada de .upper(), bool() ou str()
    if not isinstance(estado, str) or estado not in ESTADOS:
        raise ValueError(f"estado da referencia {estado!r} fora de {', '.join(ESTADOS)}")
    return estado


def sustenta_veredito(ref: dict) -> bool:
    """So a referencia HABILITADA sustenta veredito conclusivo."""
    return estado_da_referencia(ref) == HABILITADA


def _nome(ref: dict, i: int) -> str:
    for k in ("id", "perfil_id", "referencia_id"):
        if isinstance(ref.get(k), str) and ref[k]:
            return ref[k]
    return f"referencia[{i}]"


def veredito_com_referencias(veredito: str, referencias: list[dict], *,
                             indeterminado: str = "INDETERMINADA") -> dict:
    """Aplica o portao: o veredito calculado so sai se TODA referencia sustenta.

    Lista vazia nao sustenta nada: veredito sem referencia nenhuma e palpite.
    O veredito calculado vai no resultado (`veredito_calculado`), para que a
    aritmetica nao suma -- so deixa de ser veredito.
    """
    if not isinstance(referencias, (list, tuple)):
        raise ValueError("referencias tem de ser lista")
    if not referencias:
        return {"veredito": indeterminado, "veredito_calculado": veredito,
                "motivo": "nenhuma referencia: veredito sem regra nao e veredito",
                "nao_habilitadas": []}
    nao = [(_nome(r, i), estado_da_referencia(r)) for i, r in enumerate(referencias)
           if not sustenta_veredito(r)]
    if not nao:
        return {"veredito": veredito, "veredito_calculado": veredito, "motivo": None,
                "nao_habilitadas": []}
    lista = ", ".join(f"{n} esta {e}" for n, e in nao)
    return {"veredito": indeterminado, "veredito_calculado": veredito,
            "motivo": (f"{lista}: so referencia HABILITADA sustenta veredito conclusivo "
                       f"(o calculado seria {veredito}). Quem habilita e o titular, com data."),
            "nao_habilitadas": [n for n, _ in nao]}


# ─────────────────────────────────────────────────────────────── self-test
def _casos():
    H = {"id": "R-H", "estado": HABILITADA}
    I = {"id": "R-I", "estado": INDETERMINADA}
    casos = []

    def caso(nome, fn):
        casos.append((nome, fn))

    caso("ausente vale INDETERMINADA", lambda: estado_da_referencia({"id": "x"}) == INDETERMINADA)
    for e in ESTADOS:
        caso(f"{e} e aceito como esta", lambda e=e: estado_da_referencia({"estado": e}) == e)
    for v in ("habilitada", "Habilitada", "", "VIGENTE", True, 1, None, 1.0, [HABILITADA]):
        def recusa(v=v):
            try:
                estado_da_referencia({"estado": v})
            except ValueError:
                return True
            return False
        caso(f"estado {v!r} e recusado, sem coercao", recusa)
    caso("so HABILITADA sustenta", lambda: [sustenta_veredito({"estado": e}) for e in ESTADOS]
         == [True, False, False, False])
    caso("(a) INDETERMINADA alimentando parecer recusa o conclusivo",
         lambda: veredito_com_referencias("NAO_CONFORME", [H, I])["veredito"] == "INDETERMINADA")
    caso("(a) o calculado fica no resultado e no motivo",
         lambda: (lambda v: v["veredito_calculado"] == "NAO_CONFORME"
                  and "seria NAO_CONFORME" in v["motivo"] and v["nao_habilitadas"] == ["R-I"])(
             veredito_com_referencias("NAO_CONFORME", [H, I])))
    caso("REVOGADA e EM_REVISAO tambem nao sustentam",
         lambda: all(veredito_com_referencias("CONFORME", [{"estado": e}])["veredito"] == "INDETERMINADA"
                     for e in (REVOGADA, EM_REVISAO)))
    caso("referencia sem estado nao sustenta",
         lambda: veredito_com_referencias("CONFORME", [{"id": "sem"}])["veredito"] == "INDETERMINADA")
    caso("todas HABILITADA: o veredito sai",
         lambda: veredito_com_referencias("CONFORME", [H, dict(H, id="R-H2")])["veredito"] == "CONFORME")
    caso("lista vazia nao sustenta nada",
         lambda: veredito_com_referencias("CONFORME", [])["veredito"] == "INDETERMINADA")
    caso("o token de indeterminado e do consumidor",
         lambda: veredito_com_referencias("ATENDE", [I], indeterminado="INDETERMINADO")["veredito"]
         == "INDETERMINADO")

    def mutacao_b():
        # (b) com a guarda removida, o mesmo parecer sai conclusivo. Sem esta
        # metade a guarda estaria escrita e nao demonstrada.
        global sustenta_veredito
        original = sustenta_veredito
        try:
            sustenta_veredito = lambda ref: True  # noqa: E731
            sem_guarda = veredito_com_referencias("NAO_CONFORME", [H, I])["veredito"]
        finally:
            sustenta_veredito = original
        com_guarda = veredito_com_referencias("NAO_CONFORME", [H, I])["veredito"]
        return sem_guarda == "NAO_CONFORME" and com_guarda == "INDETERMINADA"
    caso("(b) MUTACAO: sem a guarda o parecer sai conclusivo", mutacao_b)
    return casos


def _self_test() -> int:
    casos = _casos()
    falhas = 0
    for nome, fn in casos:
        try:
            ok = bool(fn())
        except Exception as exc:  # um caso que explode e um caso errado
            ok = False
            nome = f"{nome} ({type(exc).__name__}: {exc})"
        falhas += not ok
        print(f"  {'ok  ' if ok else 'FALHA'} {nome}")
    print(f"\nliceu_referencia v{REFERENCIA_VERSION}: {len(casos) - falhas}/{len(casos)} casos corretos")
    return 1 if falhas else 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(_self_test())
    print(__doc__)
