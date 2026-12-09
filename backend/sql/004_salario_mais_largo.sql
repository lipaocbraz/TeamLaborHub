-- O layout do CAGED declara salario como <999999999,99>, ou seja ate
-- R$ 999.999.999,99. A coluna estava numeric(10,2), que para em
-- R$ 99.999.999,99, e a carga de 202605 estourou com
-- "numeric field overflow" num registro de R$ 2.200.000.000.
--
-- Duas coisas, entao: a coluna acompanha o formato da fonte, e a ingestao
-- descarta o que e absurdo mesmo para a fonte (ver transformar.TETO_SALARIO).
-- So alargar nao bastaria: um salario de R$ 4 milhoes nao estoura mais, mas
-- envenena o p75 de qualquer celula com pouca gente.

ALTER TABLE fato_mercado_mensal
  ALTER COLUMN salario_p25     TYPE numeric(12, 2),
  ALTER COLUMN salario_mediano TYPE numeric(12, 2),
  ALTER COLUMN salario_p75     TYPE numeric(12, 2);

ALTER TABLE fato_faixa_nivel
  ALTER COLUMN salario_min     TYPE numeric(12, 2),
  ALTER COLUMN salario_mediano TYPE numeric(12, 2),
  ALTER COLUMN salario_max     TYPE numeric(12, 2);
