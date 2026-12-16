"""Selo de situação do estudo: dados do BCB do último dia útil fechado e testes passando.

Verde:    CDI e dólar do último pregão (ou dia útil anterior, no caso do CDI) e testes ok.
          Se a API do BCB falhar só nesta rodada, valem as datas da rodada anterior:
          enquanto elas ainda forem as do último dia útil, o selo segue verde.
Amarelo:  dado do BCB defasado em relação ao último dia útil fechado.
Vermelho: testes falharam, ou nunca houve dado do BCB para avaliar.

Uso:
    python -m indices.selo          # usa TESTES_OK=1|0 do ambiente (workflow)
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
RAIZ = Path(__file__).resolve().parents[2]


def _dia_util(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def ultimo_fechamento(agora: datetime) -> date:
    """Último dia útil já encerrado em Brasília (o dia corrente conta depois das 18h)."""
    agora = agora.astimezone(BRT)
    d = agora.date() if agora.hour >= 18 else agora.date() - timedelta(days=1)
    return _dia_util(d)


def dia_util_antes(d: date) -> date:
    return _dia_util(d - timedelta(days=1))


def avaliar(dolar_ultimo: date | None, cdi_ultimo: date | None, esperado: date, testes_ok: bool,
            agora: datetime | None = None, api_ok: bool = True) -> dict:
    agora = (agora or datetime.now(BRT)).astimezone(BRT)
    if not testes_ok:
        cor, motivo = "vermelho", "testes falharam"
    elif dolar_ultimo is None or cdi_ultimo is None:
        cor, motivo = "vermelho", "API do BCB indisponível e sem dados anteriores"
    elif dolar_ultimo < esperado or cdi_ultimo < dia_util_antes(esperado):
        cor = "amarelo"
        motivo = (f"dólar até {dolar_ultimo:%d/%m}, CDI até {cdi_ultimo:%d/%m}; "
                  f"esperado {esperado:%d/%m}" + ("" if api_ok else " (API do BCB fora nesta rodada)"))
    elif api_ok:
        cor, motivo = "verde", "dados do BCB do último dia útil e testes passando"
    else:
        cor = "verde"
        motivo = "dados do BCB do último dia útil e testes passando (API instável nesta rodada; vale a rodada anterior)"
    return {
        "cor": cor,
        "motivo": motivo,
        "pregao_esperado": esperado.isoformat(),
        "dolar_ate": dolar_ultimo.isoformat() if dolar_ultimo else None,
        "cdi_ate": cdi_ultimo.isoformat() if cdi_ultimo else None,
        "testes": "ok" if testes_ok else "falha",
        "api_bcb": "ok" if api_ok else "instável nesta rodada",
        "atualizado_em": agora.strftime("%Y-%m-%d %H:%M"),
    }


def _ultima_data(serie) -> date | None:
    return serie.index.max().date() if len(serie) else None


def datas_anteriores(caminho: Path) -> tuple[date | None, date | None]:
    """Datas de dólar e CDI que a última rodada registrou (ou None)."""
    try:
        ant = json.loads(caminho.read_text(encoding="utf-8"))
        return (date.fromisoformat(ant["dolar_ate"]) if ant.get("dolar_ate") else None,
                date.fromisoformat(ant["cdi_ate"]) if ant.get("cdi_ate") else None)
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def main() -> None:
    from .coleta import sgs

    agora = datetime.now(BRT)
    esperado = ultimo_fechamento(agora)
    ini = esperado - timedelta(days=20)
    docs = RAIZ / "docs"
    api_ok = True
    try:
        dolar_ultimo = _ultima_data(sgs(1, ini, agora.date()))
        cdi_ultimo = _ultima_data(sgs(12, ini, agora.date()))
    except Exception as erro:  # rede, API fora do ar ou resposta inesperada
        print(f"BCB indisponível: {erro}")
        api_ok = False
        dolar_ultimo, cdi_ultimo = datas_anteriores(docs / "status.json")

    info = avaliar(dolar_ultimo, cdi_ultimo, esperado, os.environ.get("TESTES_OK", "0") == "1", agora, api_ok)
    docs.mkdir(exist_ok=True)
    (docs / "status.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Selo:", info["cor"], "-", info["motivo"])


if __name__ == "__main__":
    main()
