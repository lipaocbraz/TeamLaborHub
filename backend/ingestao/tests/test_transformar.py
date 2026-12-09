"""Testes da agregacao, com dado sintetico.

De proposito nao dependem dos 450 MB do CAGED: rodam em milissegundos no CI.
"""
from __future__ import annotations

import pandas as pd
import pytest

from laborhub_ingestao.transformar import (
    ADMISSAO,
    DESLIGAMENTO,
    agregar,
    ibge_para_caged,
)


# ---------------------------------------------------------------------------
# A armadilha dos codigos de municipio
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "ibge, caged",
    [
        (2611606, 261160),  # Recife
        (3550308, 355030),  # Sao Paulo
        (4205407, 420540),  # Florianopolis
        (261160, 261160),   # ja convertido, idempotente
    ],
)
def test_ibge_para_caged(ibge, caged):
    assert ibge_para_caged(ibge) == caged


def test_ibge_para_caged_aceita_string():
    assert ibge_para_caged("2611606") == 261160


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _linhas(registros):
    """Monta o DataFrame no formato que ler_arquivo() devolve."""
    df = pd.DataFrame(
        registros,
        columns=["competencia", "cod_caged", "cod_cbo", "cod_secao", "mov",
                 "salario", "peso"],
    )
    return df


# ---------------------------------------------------------------------------
# Saldo: MOV + FOR - EXC
# ---------------------------------------------------------------------------

def test_saldo_soma_admissoes_e_desligamentos():
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),
        ("202609", 261160, 317210, "J", ADMISSAO, 5000.0, 1),
        ("202609", 261160, 317210, "J", DESLIGAMENTO, 4500.0, -1),
    ])
    r = agregar(df).iloc[0]
    assert r.admissoes == 2
    assert r.desligamentos == 1
    assert r.saldo == 1


def test_exclusao_reduz_o_saldo():
    """Uma admissao excluida tem peso -1 e precisa derrubar o saldo.

    Citando o Leia-me oficial: "a exclusao de uma admissao causa uma reducao
    no saldo e a exclusao de um desligamento causa uma elevacao do saldo".
    """
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),   # MOV
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),   # MOV
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, -1),  # EXC
    ])
    r = agregar(df).iloc[0]
    assert r.saldo == 1, "a exclusao da admissao tem de baixar o saldo"


def test_exclusao_de_desligamento_eleva_o_saldo():
    df = _linhas([
        ("202609", 261160, 317210, "J", DESLIGAMENTO, 4000.0, -1),  # MOV
        ("202609", 261160, 317210, "J", DESLIGAMENTO, 4000.0, 1),   # EXC
    ])
    r = agregar(df).iloc[0]
    assert r.saldo == 0


# ---------------------------------------------------------------------------
# Salario
# ---------------------------------------------------------------------------

def test_salario_zero_nao_entra_na_mediana():
    """Salario 0 e registro sem informacao, nao um salario de zero real.

    Se entrasse, a mediana desabaria.
    """
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 0.0, 1),
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),
        ("202609", 261160, 317210, "J", ADMISSAO, 6000.0, 1),
    ])
    r = agregar(df).iloc[0]
    assert r.salario_mediano == 5000.0
    assert r.amostra == 2, "amostra conta so salario valido"
    assert r.admissoes == 3, "mas a admissao continua contando"


def test_salario_de_desligamento_nao_entra_na_mediana():
    """O salario de um desligamento e o que a pessoa ganhava ao SAIR.

    Misturar com o de admissao nao responde "quanto pagam para entrar".
    """
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 3000.0, 1),
        ("202609", 261160, 317210, "J", DESLIGAMENTO, 9000.0, -1),
    ])
    r = agregar(df).iloc[0]
    assert r.salario_mediano == 3000.0
    assert r.amostra == 1


def test_percentis():
    salarios = [1000.0, 2000.0, 3000.0, 4000.0, 5000.0]
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, s, 1) for s in salarios
    ])
    r = agregar(df).iloc[0]
    assert r.salario_p25 == 2000.0
    assert r.salario_mediano == 3000.0
    assert r.salario_p75 == 4000.0


def test_piso_salarial_gera_faixa_de_valor_unico():
    """Caso real: Servente de Obras em Recife, 1.704 admissoes, todas a
    R$ 1.810,60 (piso de convencao coletiva).

    A tela mostra "faixa salarial", mas para 11% das ocupacoes a faixa e um
    unico valor. O Design precisa saber disso. Ver issue #20.
    """
    df = _linhas([
        ("202609", 261160, 717020, "F", ADMISSAO, 1810.60, 1) for _ in range(10)
    ])
    r = agregar(df).iloc[0]
    assert r.salario_p25 == r.salario_p75 == r.salario_mediano == 1810.60


# ---------------------------------------------------------------------------
# Agrupamento
# ---------------------------------------------------------------------------

def test_separa_por_municipio_e_ocupacao():
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),
        ("202609", 261160, 411010, "J", ADMISSAO, 2000.0, 1),
        ("202609", 355030, 317210, "J", ADMISSAO, 7000.0, 1),
    ])
    out = agregar(df)
    assert len(out) == 3


def test_secao_predominante():
    """Uma ocupacao aparece em varios setores. Guardamos a mais frequente."""
    df = _linhas([
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),
        ("202609", 261160, 317210, "J", ADMISSAO, 4000.0, 1),
        ("202609", 261160, 317210, "C", ADMISSAO, 4000.0, 1),
    ])
    assert agregar(df).iloc[0].cod_secao == "J"


def test_dataframe_vazio_nao_quebra():
    assert agregar(pd.DataFrame()).empty


# ---------------------------------------------------------------------------
# O filtro de competencia (bug real, encontrado com dado de producao)
# ---------------------------------------------------------------------------

def test_processar_competencia_descarta_atrasados_de_outros_meses(tmp_path):
    """O arquivo FOR traz movimentacao de meses ANTERIORES.

    Medido no arquivo real de 202609: 73 competencias diferentes, a mais
    antiga de marco de 2020. Sem filtro, processar "setembro de 2026" gravava
    linha em 72 outros meses, cada um com SO os atrasados. 202508 ficava com
    65 linhas e saldo negativo, parecendo um mes inteiro de demissao.
    """
    from laborhub_ingestao.transformar import processar_competencia

    def escrever(nome, linhas):
        p = tmp_path / nome
        p.write_text(
            "competênciamov;município;cbo2002ocupação;seção;"
            "saldomovimentação;salário\n" + "\n".join(linhas) + "\n",
            encoding="utf-8",
        )
        return p

    mov = escrever("CAGEDMOV.txt", [
        "202609;261160;212405;J;1;4000,00",
        "202609;261160;212405;J;1;6000,00",
    ])
    # declaracoes fora do prazo: duas de 202609 e uma de 2020
    por = escrever("CAGEDFOR.txt", [
        "202609;261160;212405;J;1;5000,00",
        "202003;261160;212405;J;1;1500,00",
    ])

    out = processar_competencia({"MOV": mov, "FOR": por}, competencia="202609")

    assert list(out.competencia.unique()) == ["202609"], \
        "nao pode sobrar competencia de outro mes"
    assert out.iloc[0].admissoes == 3, "as 3 admissoes de 202609 contam"
    assert out.iloc[0].salario_mediano == 5000.0, \
        "o atrasado de 2020 nao pode entrar na mediana de 202609"


def test_processar_competencia_sem_filtro_mantem_tudo(tmp_path):
    """Sem competencia, devolve todas: util para reprocessar um intervalo."""
    from laborhub_ingestao.transformar import processar_competencia

    p = tmp_path / "CAGEDMOV.txt"
    p.write_text(
        "competênciamov;município;cbo2002ocupação;seção;"
        "saldomovimentação;salário\n"
        "202609;261160;212405;J;1;4000,00\n"
        "202608;261160;212405;J;1;3000,00\n",
        encoding="utf-8",
    )
    out = processar_competencia({"MOV": p})
    assert set(out.competencia) == {"202608", "202609"}


# ---------------------------------------------------------------------------
# Apelidos de ocupacao
# ---------------------------------------------------------------------------

def test_apelidos_apontam_para_cbo_valido_e_ativo():
    """Erro facil de cometer: a tabela e escrita a mao.

    Na primeira versao desta tabela, 7 dos 15 codigos estavam errados. Um
    deles mandava "Analista de Seguranca da Informacao" para "Gerente
    Comercial". O teste existe para isso nunca mais passar.
    """
    from laborhub_ingestao.dicionarios import apelidos

    df = apelidos()  # levanta se algum codigo for invalido ou desativado
    assert len(df) > 40
    assert df.nome_oficial.notna().all()


def test_apelidos_conhecidos():
    from laborhub_ingestao.dicionarios import apelidos

    d = apelidos().set_index("apelido")

    # exatos: mesma profissao, outro nome
    assert d.loc["Dev"].cod_cbo == 212405
    assert d.loc["Dev"].exato
    assert d.loc["Social Media"].cod_cbo == 253405
    assert d.loc["Social Media"].exato

    # aproximados: o mais perto que existe, e a tela tem de avisar
    assert not d.loc["UX Designer"].exato
    assert not d.loc["Cientista de Dados"].exato
    assert not d.loc["DevOps"].exato


def test_salario_absurdo_nao_entra_na_mediana_mas_conta_a_admissao():
    """Um salario de R$ 2,2 bilhao nao pode envenenar a mediana.

    Esse valor e real: aparece na competencia 202605 do CAGED, num total de
    4.341.646 linhas. Alem de estourar numeric(10,2) na carga, ele destruiria
    o p75 de qualquer celula com pouca gente.

    O tratamento e o mesmo do salario zero: a movimentacao conta, o valor nao.
    """
    df = _linhas([
        ("202605", 260720, 212405, "J", ADMISSAO, 3000.0, 1),
        ("202605", 260720, 212405, "J", ADMISSAO, 4000.0, 1),
        ("202605", 260720, 212405, "J", ADMISSAO, 5000.0, 1),
        ("202605", 260720, 212405, "J", ADMISSAO, 2_200_000_000.0, 1),
    ])
    r = agregar(df).iloc[0]

    # as quatro admissoes contam: a contratacao aconteceu
    assert r.admissoes == 4
    # mas a mediana e das tres plausiveis
    assert r.salario_mediano == 4000.0
    # e o p75 nao foi para o espaco
    assert r.salario_p75 <= 5000.0
    # a amostra de salario exclui o absurdo
    assert r.amostra == 3


def test_teto_de_salario_nao_corta_salario_alto_de_verdade():
    """R$ 120 mil por mes e alto, mas e plausivel, e tem de entrar."""
    df = _linhas([
        ("202605", 260720, 212405, "J", ADMISSAO, 40_000.0, 1),
        ("202605", 260720, 212405, "J", ADMISSAO, 80_000.0, 1),
        ("202605", 260720, 212405, "J", ADMISSAO, 120_000.0, 1),
    ])
    r = agregar(df).iloc[0]
    assert r.amostra == 3
    assert r.salario_mediano == 80_000.0
