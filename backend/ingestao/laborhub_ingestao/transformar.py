"""Transforma os microdados brutos em agregados por municipio x ocupacao x mes.

Esta camada nao baixa nada e nao grava em banco. So recebe caminho de .txt e
devolve DataFrame. Isso deixa tudo aqui testavel sem rede e sem Postgres.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from . import config

log = logging.getLogger(__name__)

# Colunas que importam. Ler so estas em vez das 28 corta memoria e tempo.
COLUNAS = [
    "competênciamov",
    "município",
    "cbo2002ocupação",
    "seção",
    "saldomovimentação",
    "salário",
]

# saldomovimentação vale +1 para admissao e -1 para desligamento.
ADMISSAO = 1
DESLIGAMENTO = -1

# Teto de plausibilidade do salario mensal declarado.
#
# O layout do CAGED declara a coluna como <999999999,99>, mas o dado real
# passa disso: em 202605 aparece um registro de R$ 2.200.000.000 num total de
# 4.341.646 linhas. Isso estourava a carga com "numeric field overflow".
#
# Alargar a coluna resolveu o estouro (ver sql/004), mas nao o problema: um
# salario de R$ 4 milhoes nao quebra mais nada e ainda envenena o p75 de
# qualquer celula com pouca gente. Por isso ha tambem este teto.
#
# R$ 1 milhao por mes e generoso de proposito: nao exclui executivo nenhum
# de verdade e pega so o que e claramente lixo de digitacao. Em 202605 sao
# 69 linhas de 4,3 milhoes, ou 0,0016%.
#
# A linha NAO e descartada: ela continua contando a movimentacao, porque a
# contratacao aconteceu. So o valor do salario e ignorado, do mesmo jeito que
# ja se faz com salario zero. Quantas vezes isso acontece fica registrado no
# log da ingestao.
TETO_SALARIO = 1_000_000


def _br(valor: float) -> str:
    """Formata no padrao brasileiro: 2.200.000.000,00.

    Trocar "," por "." direto num f-string de milhar nao funciona: o ponto
    decimal tambem vira ponto de milhar e sai "2.200.000.000.00". Aqui os
    dois separadores sao trocados de uma vez, por isso o marcador temporario.
    """
    return f"{valor:,.2f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def ibge_para_caged(cod_ibge: int | str) -> int:
    """Converte codigo IBGE (7 digitos) para o do CAGED (6 digitos).

    ARMADILHA QUE CUSTA UM DIA: o CAGED corta o digito verificador. Cruzar os
    dois sem converter retorna ZERO linhas, sem erro nenhum, e parece que o
    municipio nao tem dado.

    >>> ibge_para_caged(2611606)   # Recife
    261160
    >>> ibge_para_caged(261160)    # ja esta no formato do CAGED
    261160
    """
    s = str(cod_ibge)
    return int(s[:6]) if len(s) == 7 else int(s)


def caged_para_ibge(cod_caged: int, municipios: pd.DataFrame) -> int | None:
    """Volta do codigo do CAGED para o do IBGE, usando a tabela de municipios.

    Nao da para calcular: o digito verificador tem de ser consultado.
    """
    achado = municipios.loc[municipios["cod_caged"] == int(cod_caged), "cod_ibge"]
    return int(achado.iloc[0]) if len(achado) else None


def ler_arquivo(caminho: Path, sinal: int = 1) -> pd.DataFrame:
    """Le um .txt do CAGED em lotes e devolve as colunas que interessam.

    sinal = +1 para MOV e FOR (somam) e -1 para EXC (subtrai).
    Ver a explicacao de MOV + FOR - EXC em config.ARQUIVOS_CAGED.
    """
    lotes = []
    total = 0

    leitor = pd.read_csv(
        caminho,
        sep=config.SEP_CAGED,
        encoding=config.ENCODING_CAGED,
        decimal=config.DECIMAL_CAGED,
        usecols=COLUNAS,
        chunksize=config.TAMANHO_LOTE,
        dtype={
            "competênciamov": str,
            "município": "int32",
            "cbo2002ocupação": "int32",
            "seção": str,
            "saldomovimentação": "int8",
        },
        # salário fica como float: tem NA e valor com virgula decimal
    )

    for lote in leitor:
        total += len(lote)
        lote = lote.rename(
            columns={
                "competênciamov": "competencia",
                "município": "cod_caged",
                "cbo2002ocupação": "cod_cbo",
                "seção": "cod_secao",
                "saldomovimentação": "mov",
                "salário": "salario",
            }
        )
        lote["peso"] = lote["mov"] * sinal
        lotes.append(lote)

    log.info("%s: %d linhas", caminho.name, total)
    return pd.concat(lotes, ignore_index=True) if lotes else pd.DataFrame()


def agregar(bruto: pd.DataFrame) -> pd.DataFrame:
    """Agrega por competencia x municipio x ocupacao.

    Uma linha por combinacao, com contagem, saldo e percentis de salario.

    Tudo aqui e vetorizado de proposito. A versao com groupby.apply e lambda
    levava minutos em 4,3 milhoes de linhas; esta leva segundos.
    """
    if bruto.empty:
        return pd.DataFrame()

    df = bruto.copy()

    # Salario zero ou negativo nao e salario: e registro sem informacao.
    # Mantemos a linha para contar a movimentacao, mas o valor nao entra na
    # mediana, senao a mediana desaba.
    #
    # O teto trata o outro extremo, pelo mesmo motivo e do mesmo jeito: ver
    # TETO_SALARIO. Os dois juntos sao "o valor nao serve, a movimentacao sim".
    plausivel = (df["salario"] > 0) & (df["salario"] <= TETO_SALARIO)
    absurdos = int((df["salario"] > TETO_SALARIO).sum())
    if absurdos:
        log.warning(
            "%d salarios acima de R$ %s ignorados (o maior: R$ %s); "
            "a movimentacao continua contando",
            absurdos, _br(TETO_SALARIO), _br(df["salario"].max()),
        )
    salario_valido = df["salario"].where(plausivel)

    # So admissoes entram no calculo de salario. O salario de um desligamento
    # e o que a pessoa ganhava ao sair, que e outra coisa: misturar os dois na
    # mesma mediana nao responde "quanto pagam para entrar nessa carreira".
    eh_admissao = df["mov"] == ADMISSAO
    df["salario_admissao"] = salario_valido.where(eh_admissao)

    # Colunas pre-calculadas em vez de lambda dentro do groupby.
    df["adm_peso"] = df["peso"].where(eh_admissao, 0)
    df["desl_peso"] = (-df["peso"]).where(df["mov"] == DESLIGAMENTO, 0)

    chaves = ["competencia", "cod_caged", "cod_cbo"]
    g = df.groupby(chaves, observed=True, sort=False)

    out = g.agg(
        admissoes=("adm_peso", "sum"),
        desligamentos=("desl_peso", "sum"),
        saldo=("peso", "sum"),
        amostra=("salario_admissao", "count"),
    )

    # Os tres percentis de uma vez, depois abre em colunas.
    q = (
        g["salario_admissao"]
        .quantile([0.25, 0.50, 0.75])
        .unstack()
        .rename(columns={0.25: "salario_p25", 0.50: "salario_mediano",
                         0.75: "salario_p75"})
    )
    out = out.join(q).reset_index()

    # A secao CNAE predominante da combinacao. Uma ocupacao aparece em varios
    # setores (um analista de sistemas trabalha em banco e em industria), por
    # isso guardamos a mais frequente, nao a unica.
    # Conta e pega a maior, sem mode() dentro de apply.
    secao = (
        df.groupby(chaves + ["cod_secao"], observed=True, sort=False)
        .size()
        .reset_index(name="n")
        .sort_values("n")
        .drop_duplicates(subset=chaves, keep="last")[chaves + ["cod_secao"]]
    )
    out = out.merge(secao, on=chaves, how="left")

    for c in ("salario_mediano", "salario_p25", "salario_p75"):
        out[c] = out[c].round(2)

    colunas = chaves + ["cod_secao", "admissoes", "desligamentos", "saldo",
                        "salario_mediano", "salario_p25", "salario_p75",
                        "amostra"]
    return out[colunas]

def processar_competencia(
    arquivos: dict[str, Path], competencia: str | None = None
) -> pd.DataFrame:
    """Le MOV, FOR e EXC de uma competencia e devolve o agregado correto.

    arquivos e {tipo: caminho}, como fontes.caged.baixar_competencia devolve.
    EXC entra com sinal negativo.

    SOBRE O FILTRO DE COMPETENCIA, que e uma decisao de projeto:

    O arquivo FOR traz declaracoes feitas fora do prazo, e o campo
    `competenciamov` delas aponta para o mes em que a movimentacao REALMENTE
    aconteceu, que pode ser anos antes. Medido no arquivo de 202609: aparecem
    **73 competencias diferentes**, a mais antiga de marco de 2020.

    Sem filtro, o agregado de "setembro de 2026" grava linha em 72 outros
    meses, cada um contendo SO os atrasados daquele mes. Isso e pior que nao
    ter dado: 202508 ficaria com 65 linhas e saldo negativo, parecendo que o
    mes inteiro foi de demissao.

    Por isso guardamos apenas a competencia pedida. O custo e conhecido: os
    atrasados de meses anteriores sao descartados, entao os meses passados
    ficam levemente subestimados.

    Para corrigir um mes depois, reprocesse um intervalo: os arquivos FOR das
    competencias seguintes trazem os atrasados dele. Fica para a issue #11.
    """
    partes = []
    for tipo, caminho in sorted(arquivos.items()):
        sinal = -1 if tipo == "EXC" else 1
        partes.append(ler_arquivo(caminho, sinal=sinal))

    if not partes:
        return pd.DataFrame()

    bruto = pd.concat(partes, ignore_index=True)

    if competencia:
        antes = len(bruto)
        outras = bruto.competencia.nunique()
        bruto = bruto[bruto.competencia == competencia]
        if antes - len(bruto):
            log.info(
                "%s: %d de %d linhas descartadas, eram atrasados de %d outras "
                "competencias (a mais antiga: %s)",
                competencia, antes - len(bruto), antes, outras - 1,
                "n/d" if outras <= 1 else "ver docstring",
            )

    return agregar(bruto)
