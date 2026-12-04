# Parte C: resultados nas 300 perguntas guardadas (2026-12-03)

`qwen3.5:4b` local sobre SQLite FTS5. Cada configuração correu uma vez em 300 perguntas por conjunto, nunca usadas para afinar, com o código congelado. Desenho: [2026-12-03-parte-c-raciocinio-design.md](superpowers/specs/2026-12-03-parte-c-raciocinio-design.md). Afinação: [parte-c-resultados-afinacao.md](parte-c-resultados-afinacao.md).

## Resposta curta

- **2WikiMultihopQA:** `combined` leva o certo exato de 36,3% (`base`) para **52,7%**, a 6,7 s por pergunta em vez de 0,7 s.
- **MuSiQue:** **nenhuma técnica demonstrou ganho** sobre a `base` (14,0%). `steps` ficou em 19,0%, dentro do que o acaso explica (p=0,077).
- **O maior travão é a pesquisa.** Com os parágrafos certos (`oracle`), a `base` passa de 14,0 para 55,3% e de 36,3 para 63,0%.
- **Mesmo com os parágrafos certos o 4B falha 37 a 45% das respostas** (certo exato). Este trabalho não mostra raciocínio ao nível de um modelo grande.

## MuSiQue (21 100 parágrafos, perguntas de 2 a 4 saltos)

| Configuração | Certo exato % | F1 % | Parágrafos certos % | Desistiu | s/pergunta (mediana / p95) | vs `base` (p) | vs `steps` (p) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| base | 14,0 | 19,7 | 44,9 | 82 | 0,8 / 1,2 | | +24/−39 (0,077) |
| closed (sem texto) | 2,3 | 7,4 | | 6 | 0,2 / 0,3 | +5/−40 (<0,001) | +4/−54 (<0,001) |
| oracle (teto) | 55,3 | 67,1 | 100 | 10 | 0,5 / 1,0 | +125/−1 (<0,001) | +121/−12 (<0,001) |
| base_k10 (controlo) | 15,7 | 22,8 | 50,8 | 59 | 1,7 / 2,5 | +11/−6 (0,332) | +26/−36 (0,253) |
| steps | 19,0 | 24,9 | 57,4 | 51 | 2,7 / 4,3 | +39/−24 (0,077) | |
| tools | 14,3 | 21,3 | 44,9 | 38 | 2,0 / 3,0 | +11/−10 (1,000) | +26/−40 (0,109) |
| combined | 17,0 | 24,3 | 57,4 | 76 | 6,8 / 10,5 | +30/−21 (0,262) | +12/−18 (0,362) |

Cortadas: `tools` 3, `combined` 1.

## 2WikiMultihopQA (56 687 parágrafos, comparações e relações)

| Configuração | Certo exato % | F1 % | Parágrafos certos % | Desistiu | s/pergunta (mediana / p95) | vs `base` (p) | vs `steps` (p) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| base | 36,3 | 40,6 | 61,4 | 76 | 0,7 / 1,4 | | +35/−61 (0,010) |
| closed (sem texto) | 29,0 | 33,0 | | 3 | 0,2 / 0,3 | +21/−43 (0,008) | +29/−77 (<0,001) |
| oracle (teto) | 63,0 | 73,1 | 100 | 11 | 0,5 / 1,2 | +87/−7 (<0,001) | +67/−13 (<0,001) |
| steps | 45,0 | 54,3 | 86,6 | 29 | 2,9 / 5,9 | +61/−35 (0,010) | |
| tools | 32,7 | 37,1 | 61,4 | 56 | 2,0 / 2,8 | +18/−29 (0,144) | +34/−71 (<0,001) |
| **combined** | **52,7** | **60,9** | 86,6 | 24 | 6,7 / 11,7 | +60/−11 (<0,001) | +47/−24 (0,009) |
| graph (não comparável) | 38,0 | 38,3 | | 180 | 1,0 / 1,6 | +90/−85 (0,762) | +72/−93 (0,119) |

Cortadas: `tools` 1. `graph` usa os triplos anotados do próprio conjunto: é um majorante otimista.

**Várias comparações em simultâneo** (11 por conjunto). Com correção de Holm, no 2Wiki `combined` vs `base` mantém-se claro (p<0,001); `steps` vs `base` e `combined` vs `steps` ficam em p=0,049, mesmo no limite: são indícios. No 2Wiki, `tools` pior que `steps` também resiste (p=0,003). No MuSiQue só `oracle` e `closed` resistem.

## Raciocínio separado da pesquisa

`steps` e `combined` fizeram **exatamente as mesmas pesquisas** nas 600 perguntas; mudam o que a síntese vê e a forma de responder (ver a ressalva). Nas perguntas em que acharam todos os parágrafos certos (análise feita depois de ver os resultados, com p sem correção):

| Conjunto | Perguntas | `steps` certas | `combined` certas | p |
| --- | --- | --- | --- | --- |
| MuSiQue | 87 | 47 | 41 | 0,263 |
| 2Wiki | 222 | 121 | 139 | 0,018 |

Ressalva: `steps` pesquisa 5 parágrafos por salto (é isso que a coluna "parágrafos certos" conta) mas na síntese só vê 2 de cada, além das notas; `combined` vê os 5. A diferença mistura mais contexto com outra síntese.

A coluna "all found" do `report` (perguntas em que **todas** as configurações acharam tudo, incluindo a `base`) fica com só 22 perguntas no MuSiQue e 82 no 2Wiki, as mais fáceis. Com tão poucas perguntas nenhuma diferença para a `base` é significativa, exceto `graph`, que fica muito abaixo (30,5 contra 78,0%).

## Por tipo de pergunta (certo exato %)

MuSiQue (n por tipo: 154, 71, 24, 31, 8, 12):

| Configuração | 2hop | 3hop1 | 3hop2 | 4hop1 | 4hop2 | 4hop3 |
| --- | --- | --- | --- | --- | --- | --- |
| base | 16 | 17 | 0 | 16 | 0 | 0 |
| oracle | 59 | 62 | 38 | 52 | 25 | 33 |
| steps | 33 | 6 | 4 | 0 | 12 | 0 |
| tools | 16 | 18 | 4 | 10 | 12 | 0 |
| combined | 29 | 4 | 8 | 0 | 0 | 8 |

O ganho de `steps` no MuSiQue está todo nas perguntas de 2 saltos (16 → 33%); nas `3hop1` e `4hop1` fica **pior** que a `base`. Exemplo visto: acha o pintor, a pesquisa seguinte não traz o local da morte e o ciclo termina com "Not enough information".

2Wiki (n: 65, 73, 125, 37):

| Configuração | bridge_comparison | comparison | compositional | inference |
| --- | --- | --- | --- | --- |
| base | 57 | 82 | 9 | 3 |
| closed | 54 | 64 | 4 | 0 |
| oracle | 88 | 92 | 38 | 49 |
| steps | 63 | 63 | 32 | 22 |
| tools | 31 | 85 | 12 | 3 |
| combined | 74 | 92 | 32 | 8 |
| graph | 9 | 21 | 71 | 11 |

## Cálculo por código

Quando o código chega a comparar os valores, acerta quase sempre nas comparações do 2Wiki:

| | `tools` | `combined` |
| --- | --- | --- |
| comparison: código | 51 de 53 | 59 de 61 |
| bridge_comparison: código | 7 de 10 | 35 de 41 |
| bridge_comparison: resposta do modelo | 13 de 55 | 13 de 24 |

No MuSiQue quase não há nada para comparar: o código só atuou em 4 respostas de `tools` e 6 de `combined`, e **errou as 10**.

**Falha do `tools` nestas 300** (corrigida depois, ver [Correção do `tools`](#correção-do-tools-300-perguntas-novas)): nas `bridge_comparison` fica em 31% contra 57% da `base`. Em quatro casos inspecionados, o modelo extraiu nomes de realizadores em vez de datas, ou o ano do filme em vez do nascimento do realizador; sem datas, o código devolve a resposta do modelo ou o último valor extraído, que pode ser um nome de realizador. `combined` sofre menos porque pesquisa os realizadores e, sem cálculo possível, faz uma resposta direta normal.

## Pensamento (`think`)

Não foi medido nas 300 (decisão do utilizador). Só há amostras pequenas de afinação:

- Com 4096 tokens, `think` ficou cortado em 13 de 20 perguntas.
- Em 20 perguntas, `think` e `oracle_think` nunca ficaram acima das versões sem pensamento (MuSiQue `think` 10% contra `base` 10%, `oracle_think` 20% contra `oracle` 20%; 2Wiki 30 contra 40% e 70 contra 70%), a cerca de 46 a 57 s por pergunta no MuSiQue.
- Com orçamento de 1500 tokens, em 10 perguntas: orçamento esgotado em 9, desistência em cerca de 4, certo em 3, cerca de 26 s por pergunta.

Não prova que o pensamento não ajude; mostra que, nesta configuração, é muito caro e não houve sinal de ganho.

## Custo

| s de modelo por 300 perguntas | base | closed | oracle | base_k10 | steps | tools | combined | graph |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| MuSiQue | 247 | 65 | 172 | 496 | 832 | 644 | 2056 | |
| 2Wiki | 239 | 67 | 179 | | 1001 | 616 | 2122 | 330 |

Total: 2,5 h de modelo; cerca de 4 h 20 de relógio com as pausas de proteção da gráfica (1 s entre perguntas, 180 s antes de cada bloco). Chamadas ao modelo por pergunta: `steps` 4,9 a 5,7; `combined` 6,7 a 7,1; as outras 1. Maior pedido: 2981 tokens (janela de 8192).

## O que não se confirmou da afinação

- **MuSiQue, `steps`:** nas 100 de afinação parecia claro (4 → 18%, p=0,003); nas 300 é 14 → 19%, p=0,077.
- **2Wiki, `combined` vs `steps`:** na afinação eram iguais (53 vs 51%); nas 300, `combined` ficou à frente (52,7 vs 45,0%).
- **MuSiQue, abstenções do `combined`:** na afinação não desistia claramente mais que `steps` (18 vs 15), e por isso não se juntou um recurso para esses casos. Nas 300 desiste mais (76 vs 51).
- **MuSiQue, nível geral:** `base` deu 4% nas 100 de afinação e 14% nas 300; `oracle` 37% e 55%. O código destas duas não mudou. Repetidas depois, com o código congelado, nas mesmas 100: `base` deu 4% com as 100 respostas iguais; `oracle` deu 34% (antes 37%) com 97 respostas iguais. As 100 de afinação calharam mais difíceis. (Essas linhas novas ficaram em `data/results/musique_tune.jsonl`.)

## Limites

- Certo exato é severo: no `oracle`, 47 das 134 falhas do MuSiQue e 40 das 111 do 2Wiki têm F1 ≥ 0,5 (quase certas ou mais longas).
- Corpus pequeno e fechado (os parágrafos das perguntas de cada ficheiro de validação), pesquisa só lexical (BM25), sem embeddings.
- Um só modelo, uma semente, um computador.
- Mesmo com `temperature 0` e semente fixa a reprodução não é exata (ver também a correção do `tools`): 3 de 100 respostas do `oracle` mudaram entre corridas.

## Referências publicadas (não comparáveis)

HopRAG, [tabela 2](https://arxiv.org/html/2502.12442v2): GPT-4o, 20 passagens, 1000 perguntas de validação por conjunto, outro corpus. **Não comparável** com os números acima.

| | MuSiQue EM / F1 | 2Wiki EM / F1 |
| --- | --- | --- |
| GPT-4o com BM25 | 13,80 / 21,50 | 40,30 / 44,83 |
| GPT-4o com HopRAG | 42,20 / 54,90 | 61,10 / 68,26 |

A proximidade entre alguns destes números e os nossos **não indica paridade**: corpus, número de passagens e amostra são diferentes.

## Fase 2 (feita depois destas medições)

O motor passou a usar `combined` sobre `cortex/fts.py` e o armazenamento antigo foi removido ([desenho](superpowers/specs/2026-12-03-motor-fts5-design.md)). Continua por tratar a pesquisa (no MuSiQue só 87 de 300 perguntas têm todos os parágrafos certos mesmo em várias etapas); que a pesquisa semântica resolva isso é uma hipótese por testar.

## Correção do `tools` (300 perguntas novas)

Sem nada que o código consiga calcular, o `tools` passou a fazer uma resposta direta com os mesmos parágrafos, em vez de devolver a resposta ou o último valor da extração. Medido nas posições 401 a 700 de cada conjunto, nunca usadas, com o commit `241a8ed` (versão `e9456cf13d`). O `tools` antigo foi reconstruído a partir da resposta em bruto da primeira chamada, igual nas duas versões; a reconstrução coincide em 300 de 300 respostas das medições anteriores, em cada conjunto.

| Certo exato % | n | `base` | `tools` antigo | `tools` novo | novo vs antigo (p) | novo vs `base` (p) |
| --- | --- | --- | --- | --- | --- | --- |
| 2Wiki, comparações entre realizadores | 66 | 68,2 | 45,5 | **65,2** | +15/−2 (0,002) | +3/−5 (0,727) |
| 2Wiki, total | 300 | 37,0 | 32,7 | **37,3** | +22/−8 (0,016) | +8/−7 (1,000) |
| 2Wiki, comparações simples | 72 | 75,0 | 83,3 | 79,2 | +3/−6 (0,508) | +4/−1 (0,375) |
| 2Wiki, encadeadas | 125 | 5,6 | 5,6 | 6,4 | +1/−0 | +1/−0 |
| 2Wiki, inferência | 37 | 13,5 | 2,7 | 10,8 | +3/−0 | +0/−1 |
| MuSiQue, total | 300 | 12,7 | 12,7 | 13,0 | +14/−13 (1,000) | +1/−0 (1,000) |

- **O erro está corrigido:** as comparações entre realizadores voltam ao nível da `base`, não acima. Era o esperado.
- **`tools` continua sem ganho demonstrado sobre a `base`.** Onde o código calcula (59 perguntas no 2Wiki), acerta 50 contra 46 da `base` (p=0,344). No MuSiQue só calculou em 5.
- **Contra o esperado:** a descida prevista nas encadeadas não apareceu; nas comparações simples o novo ficou abaixo do antigo (diferença dentro do acaso).
- **Custo:** mediana de 2,7 a 3,0 s por pergunta (antes 2,0, noutra amostra), pela segunda chamada.
- **Reprodução:** quando o código não calcula, o pedido é igual ao da `base`, mas a resposta difere em 18 de 295 (MuSiQue) e 15 de 241 (2Wiki). A causa não foi investigada.

Estes números reproduzem-se no commit `241a8ed`.

```
python -X utf8 eval_reasoning.py run --split fresh --dataset musique 2wiki --configs base tools
python -X utf8 -P analysis/tools_fix.py
```

O `combined` não mudou de comportamento (já fazia este recurso).

## Reprodução

Os números desta página reproduzem-se no commit `ea24f62` (o código mudou depois); versão do código (hash de `cortex/reasoning.py` e `cortex/fts.py`) `4a3d890a53`. `qwen3.5:4b` (`d8b0f5e9760c`), Ollama 0.40.19, Python 3.13.1, Ryzen 7 5700X, 16 GB, RX 6650 XT 8 GB. `temperature 0`, `seed 1`, `presence_penalty 1.5`, `num_ctx 8192`. Divisão com semente 20261203, estratificada por tipo (100 afinação, 300 guardadas). `max_df` desligado.

| Ficheiro | Origem | SHA-256 |
| --- | --- | --- |
| `data/musique/musique_ans_v1.0_dev.jsonl` | `https://huggingface.co/datasets/dgslibisey/MuSiQue` (CC BY 4.0) | `15fa63794d18a94ce12411aca6e2327e65b6e83b0b1490efab3f1962e48abf3b` |
| `data/2wiki/dev.parquet` | `https://huggingface.co/datasets/xanhho/2WikiMultihopQA` (Apache-2.0) | `c0d8b60b9026b728fb07ad74c5252a0f188f6942e8ba5c02df4dfa369502ea8d` |

```
python -X utf8 eval_reasoning.py run --split test --dataset musique --configs base closed oracle base_k10 steps tools combined
python -X utf8 eval_reasoning.py run --split test --dataset 2wiki --configs base closed oracle steps tools combined graph
python -X utf8 eval_reasoning.py report --split test
```

Os resultados pergunta a pergunta, com as respostas em bruto, estão em `data/results/` (fora do git, só na worktree onde se correu). As análises por tipo, por caminho do cálculo, a comparação com pesquisa idêntica e a correção de Holm não vêm do `report`; saem destes scripts, corridos na raiz do repositório:

```
python -X utf8 -P analysis/by_type.py
python -X utf8 -P analysis/code_path.py
python -X utf8 -P analysis/paired_holm.py
python -X utf8 -P analysis/tune_validation.py   # tabela de validação da afinação
```
