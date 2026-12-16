"""Coleta dos índices.

Duas fontes:
1. **Base mensal** (``data/raw/indices_mensal_base.csv``): retornos mensais de
   10 índices compilados de relatório de mercado (Mais Retorno e IBGE). Fica no repositório como
   ponto de partida reproduzível.
2. **API SGS do Banco Central** (pública, sem cadastro): CDI, IPCA e dólar
   são baixados direto da fonte oficial e substituem a base quando a API
   responde. As divergências são registradas, não escondidas.

Séries SGS usadas (códigos conferidos na documentação):
- 12  : CDI diário, % ao dia  -> encadeado para % no mês
- 433 : IPCA, % no mês
- 7478: IPCA-15, % no mês (prévia do IPCA; usada enquanto o IPCA do mês não sai)
- 1   : dólar comercial (venda), R$ por US$, diário -> variação do último
        valor de cada mês
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests

RAIZ = Path(__file__).resolve().parents[2]
BASE = RAIZ / "data" / "raw" / "indices_mensal_base.csv"
URL_SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados"
PROCESSADO = RAIZ / "data" / "processed" / "indices_mensal.csv"
# A API do SGS às vezes responde 503 ou uma página vazia por alguns segundos:
# tentamos de novo antes de desistir (esperas em segundos entre as tentativas).
ESPERAS = (5, 20, 60)
CABECALHOS = {"Accept": "application/json", "User-Agent": "indices-mercado-2026 (github.com/mlsantos92)"}

CLASSES = {
    "IBOV": "Ações Brasil", "S&P 500": "Ações EUA", "IMA-B": "RF Inflação",
    "CDI": "RF Pós", "IFIX": "Imobiliário", "IRF-M": "RF Pré",
    "IPCA": "Inflação", "IHFA": "Multimercado", "Dólar": "Dólar", "BTC": "Bitcoin",
}
# O S&P 500 da base é o índice em DÓLAR (price return), sem efeito do câmbio.
# A versão em reais é derivada: (1 + S&P 500) x (1 + dólar) - 1.
SP_DOLAR, SP_REAIS = "S&P 500 (US$)", "S&P 500 (R$)"


def ler_base(caminho: Path = BASE) -> pd.DataFrame:
    """Lê a base no formato longo: uma linha por mês e índice."""
    df = pd.read_csv(caminho)
    df["mes"] = pd.PeriodIndex(df["mes"], freq="M")
    df["previa"] = df["previa"].astype(bool)
    df["fonte"] = "base"
    return df


# ------------------------------------------------------------------ API SGS
def sgs(codigo: int, inicio: date, fim: date, timeout: int = 30, esperas=ESPERAS) -> pd.Series:
    """Baixa uma série do SGS entre duas datas (a API exige dataFinal).

    Falhas passageiras (503, timeout, resposta que não é JSON) são tentadas de
    novo após as ``esperas``; só a última falha é repassada como RequestException.
    """
    params = {"formato": "json", "dataInicial": inicio.strftime("%d/%m/%Y"),
              "dataFinal": fim.strftime("%d/%m/%Y")}
    for i, espera in enumerate((0, *esperas)):
        if espera:
            time.sleep(espera)
        try:
            r = requests.get(URL_SGS.format(codigo=codigo), params=params, timeout=timeout, headers=CABECALHOS)
            r.raise_for_status()
            dados = r.json()
            if not isinstance(dados, list):
                raise ValueError("resposta inesperada do SGS")
            break
        except (requests.RequestException, ValueError) as erro:
            if i == len(esperas):
                raise requests.RequestException(f"SGS {codigo}: {erro}") from erro
    d = pd.DataFrame(dados)
    d["data"] = pd.to_datetime(d["data"], dayfirst=True)
    return d.set_index("data")["valor"].astype(float)


def cdi_mensal(diario: pd.Series) -> pd.Series:
    """Encadeia as taxas diárias: (1+d1)(1+d2)... - 1, em %."""
    fator = (1 + diario / 100).groupby(diario.index.to_period("M")).prod()
    return (fator - 1) * 100


def variacao_mensal_fim_de_mes(diario: pd.Series) -> pd.Series:
    """Variação % entre o último valor de cada mês e o do mês anterior."""
    ultimo = diario.groupby(diario.index.to_period("M")).last()
    return ultimo.pct_change() * 100


def baixar_bcb(inicio: date, fim: date) -> pd.DataFrame:
    """CDI, IPCA e dólar mensais a partir das séries oficiais.

    O IPCA-15 (série 7478) entra como prévia (``previa=True``) nos meses em
    que o IBGE ainda não divulgou o IPCA cheio; quando o IPCA sai, ele substitui.
    """
    # um mês a mais no começo para calcular a primeira variação do dólar
    antes = (pd.Timestamp(inicio) - pd.offsets.MonthBegin(1)).date()
    series = {
        "CDI": cdi_mensal(sgs(12, inicio, fim)),
        "IPCA": sgs(433, inicio, fim).pipe(lambda s: s.set_axis(s.index.to_period("M"))),
        "Dólar": variacao_mensal_fim_de_mes(sgs(1, antes, fim)),
    }
    try:
        ipca15 = sgs(7478, inicio, fim)
        ipca15 = ipca15.set_axis(ipca15.index.to_period("M"))
    except (requests.RequestException, ValueError, KeyError):
        ipca15 = pd.Series(dtype=float)
    linhas = []
    for mes, v in ipca15.dropna().items():
        if mes >= pd.Period(inicio, "M") and mes not in series["IPCA"].index:
            linhas.append({"mes": mes, "classe": CLASSES["IPCA"], "indice": "IPCA",
                           "retorno_pct": round(float(v), 2), "previa": True,
                           "fonte": "BCB/SGS (IPCA-15)"})
    for indice, s in series.items():
        for mes, v in s.dropna().items():
            if mes >= pd.Period(inicio, "M"):
                linhas.append({"mes": mes, "classe": CLASSES[indice], "indice": indice,
                               "retorno_pct": round(float(v), 2), "previa": False,
                               "fonte": "BCB/SGS"})
    return pd.DataFrame(linhas)


def montar(usar_api: bool = True, verbose: bool = True) -> pd.DataFrame:
    """Base + dados oficiais do BCB por cima (quando disponíveis).

    Meses que existem na base e ainda não saíram no BCB (ex.: IPCA de um mês
    com só a prévia IPCA-15) continuam vindo da base, marcados como prévia.
    """
    base = ler_base()
    if not usar_api:
        return base
    try:
        oficial = baixar_bcb(base["mes"].min().start_time.date(), date.today())
    except requests.RequestException as erro:
        oficial = _oficial_da_rodada_anterior()
        if verbose:
            print(f"API do BCB indisponível ({erro}); "
                  + ("usando os dados do BCB da rodada anterior." if len(oficial) else "usando só a base."))
        if not len(oficial):
            return base

    chave = ["mes", "indice"]
    comp = base.merge(oficial, on=chave, suffixes=("_base", "_bcb"))
    comp["diferenca"] = (comp["retorno_pct_bcb"] - comp["retorno_pct_base"]).round(2)
    divergentes = comp[comp["diferenca"].abs() > 0.05]
    if verbose and not divergentes.empty:
        print("Diferenças base x BCB acima de 0,05 p.p. (vale o BCB):")
        print(divergentes[chave + ["retorno_pct_base", "retorno_pct_bcb"]].to_string(index=False))

    fica = base.merge(oficial[chave], on=chave, how="left", indicator=True)
    fica = fica[fica["_merge"] == "left_only"].drop(columns="_merge")
    oficial = oficial[oficial["mes"] <= base["mes"].max()]
    return pd.concat([fica, oficial], ignore_index=True).sort_values(chave).reset_index(drop=True)


def _oficial_da_rodada_anterior(caminho: Path | None = None) -> pd.DataFrame:
    """Linhas do BCB gravadas na última rodada que deu certo (cache)."""
    caminho = caminho or PROCESSADO
    if not caminho.exists():
        return pd.DataFrame()
    d = pd.read_csv(caminho)
    d = d[d["fonte"].astype(str).str.startswith("BCB")].copy()
    d["mes"] = pd.PeriodIndex(d["mes"], freq="M")
    d["previa"] = d["previa"].astype(str).str.lower().isin(["true", "1"])
    return d


def em_reais(em_dolar: pd.Series, dolar: pd.Series) -> pd.Series:
    """Retorno (%) de um ativo em dólar para quem investe em reais."""
    return ((1 + em_dolar / 100) * (1 + dolar / 100) - 1) * 100


def em_colunas(longo: pd.DataFrame, sp_reais: bool = True) -> pd.DataFrame:
    """Formato largo: períodos nas linhas, índices nas colunas (retorno em %).

    O S&P 500 aparece como ``S&P 500 (US$)`` e, com ``sp_reais``, também
    como ``S&P 500 (R$)``, logo ao lado.
    """
    chave = "mes" if "mes" in longo.columns else "ano"
    largo = longo.pivot(index=chave, columns="indice", values="retorno_pct")
    largo = largo[[c for c in CLASSES if c in largo.columns]].astype(float)
    if "S&P 500" in largo.columns:
        sp = largo.pop("S&P 500")
        pos = list(CLASSES).index("S&P 500")
        largo.insert(min(pos, len(largo.columns)), SP_DOLAR, sp)
        if sp_reais and "Dólar" in largo.columns:
            largo.insert(min(pos, len(largo.columns)) + 1, SP_REAIS, em_reais(sp, largo["Dólar"]))
    return largo
