"""IPCA-15 como prévia: entra quando o IPCA do mês não saiu e sai quando o IPCA chega."""

from datetime import date

import pandas as pd

from indices import coleta


def _serie(valores: dict) -> pd.Series:
    idx = pd.to_datetime(list(valores), format="%Y-%m-%d")
    return pd.Series(list(valores.values()), index=idx, dtype=float)


def _falso_sgs(ipca: dict, ipca15: dict):
    def sgs(codigo, inicio, fim, timeout=30):
        if codigo == 433:
            return _serie(ipca)
        if codigo == 7478:
            return _serie(ipca15)
        if codigo == 12:  # CDI diário
            return _serie({"2026-10-01": 0.05, "2026-11-03": 0.05})
        return _serie({"2026-09-30": 5.0, "2026-10-30": 5.1, "2026-11-28": 5.2})  # dólar
    return sgs


def test_ipca15_entra_como_previa_quando_ipca_nao_saiu(monkeypatch):
    monkeypatch.setattr(coleta, "sgs", _falso_sgs({"2026-10-01": 0.14}, {"2026-10-01": 0.32, "2026-11-01": 0.22}))
    d = coleta.baixar_bcb(date(2026, 10, 1), date(2026, 11, 30))
    ipca = d[d["indice"] == "IPCA"].set_index("mes")
    assert ipca.loc[pd.Period("2026-10", "M"), "retorno_pct"] == 0.14
    assert not ipca.loc[pd.Period("2026-10", "M"), "previa"]
    assert ipca.loc[pd.Period("2026-11", "M"), "retorno_pct"] == 0.22
    assert ipca.loc[pd.Period("2026-11", "M"), "previa"]


def test_ipca_cheio_substitui_a_previa(monkeypatch):
    monkeypatch.setattr(coleta, "sgs", _falso_sgs({"2026-10-01": 0.14, "2026-11-01": 0.36}, {"2026-11-01": 0.22}))
    d = coleta.baixar_bcb(date(2026, 10, 1), date(2026, 11, 30))
    ipca = d[d["indice"] == "IPCA"].set_index("mes")
    assert len(ipca) == 2 and not ipca["previa"].any()
    assert ipca.loc[pd.Period("2026-11", "M"), "retorno_pct"] == 0.36
