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


def test_sgs_tenta_de_novo_depois_de_falha_passageira(monkeypatch):
    import requests
    chamadas = {"n": 0}

    class Resp:
        def __init__(self, ok):
            self.ok = ok
        def raise_for_status(self):
            if not self.ok:
                raise requests.HTTPError("503 Server Error")
        def json(self):
            return [{"data": "01/11/2026", "valor": "0.36"}]

    def get(*a, **k):
        chamadas["n"] += 1
        return Resp(chamadas["n"] >= 3)

    monkeypatch.setattr(coleta.requests, "get", get)
    s = coleta.sgs(433, date(2026, 11, 1), date(2026, 11, 30), esperas=(0.01, 0.01, 0.01))
    assert chamadas["n"] == 3 and float(s.iloc[0]) == 0.36


def test_sgs_desiste_depois_das_tentativas(monkeypatch):
    import pytest
    import requests

    def get(*a, **k):
        raise requests.ConnectionError("fora do ar")

    monkeypatch.setattr(coleta.requests, "get", get)
    with pytest.raises(requests.RequestException):
        coleta.sgs(433, date(2026, 11, 1), date(2026, 11, 30), esperas=(0.01,))


def test_falha_da_api_usa_os_dados_do_bcb_da_rodada_anterior(monkeypatch, tmp_path):
    import requests
    cache = tmp_path / "proc.csv"
    cache.write_text("mes,classe,indice,retorno_pct,previa,fonte\n2026-11,Inflação,IPCA,0.36,False,BCB/SGS\n2026-11,RF Pós,CDI,0.97,False,base\n")
    monkeypatch.setattr(coleta, "PROCESSADO", cache)

    def falha(*a, **k):
        raise requests.RequestException("503")

    monkeypatch.setattr(coleta, "baixar_bcb", falha)
    d = coleta.montar(verbose=False)
    nov = d[(d["mes"] == pd.Period("2026-11", "M")) & (d["indice"] == "IPCA")]
    assert nov["fonte"].iloc[0] == "BCB/SGS"
