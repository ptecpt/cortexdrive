# Parte C: resultados de afinação, fase 1 (2026-12-03)

**Não são a prova final.** São 100 perguntas de afinação por conjunto, usadas para ajustar pedidos e código. As 300 guardadas não foram corridas. Desenho e alterações: [2026-12-03-parte-c-raciocinio-design.md](superpowers/specs/2026-12-03-parte-c-raciocinio-design.md).

## Reprodução

Commit `d53c865`, versão do código (hash de `cortex/reasoning.py` e `cortex/fts.py`) `2a65927eb3`. `qwen3.5:4b` (`d8b0f5e9760c`), Ollama 0.40.19, RX 6650 XT, `max_df` desligado.

Dados (SHA-256, verificados pelo `eval_reasoning.py`):
- MuSiQue-Ans dev: `15fa63794d18a94ce12411aca6e2327e65b6e83b0b1490efab3f1962e48abf3b`
- 2WikiMultihopQA dev: `c0d8b60b9026b728fb07ad74c5252a0f188f6942e8ba5c02df4dfa369502ea8d`

```
python eval_reasoning.py run --dataset musique 2wiki --split tune --configs base closed oracle base_k10 steps tools graph verify
python eval_reasoning.py report --split tune
```

## MuSiQue (21 100 parágrafos)

| Configuração | Certo exato % | F1 % | Parágrafos certos % | Nas mesmas perguntas com tudo achado: configuração / `base` (n) | Desistiu | s/pergunta (mediana) | vs `base` | p |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base | 4 | 12,6 | 46,9 | 16,7 / 16,7 (12) | 23 | 0,8 | | |
| closed | 0 | 4,8 | | | 0 | 0,2 | +0/−4 | 0,125 |
| oracle (teto) | 37 | 53,0 | 100 | 33,3 / 16,7 (12) | 5 | 0,6 | +34/−1 | <0,001 |
| base_k10 | 10 | 21,3 | 53,4 | 16,7 / 16,7 (12) | 19 | 1,6 | +7/−1 | 0,070 |
| **steps** | **18** | 26,1 | 59,7 | 50,0 / 25,0 (8) | 15 | 2,7 | +17/−3 | 0,003 |
| tools | 8 | 15,9 | 46,9 | 25,0 / 16,7 (12) | 10 | 2,0 | +6/−2 | 0,289 |
| verify | 6 | 10,9 | 46,9 | 25,0 / 16,7 (12) | 8 | 1,1 | +2/−0 | 0,500 |

## 2WikiMultihopQA (56 687 parágrafos)

| Configuração | Certo exato % | F1 % | Parágrafos certos % | Nas mesmas perguntas com tudo achado: configuração / `base` (n) | Desistiu | s/pergunta (mediana) | vs `base` | p |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base | 36 | 41,0 | 63,0 | 71,4 / 71,4 (28) | 24 | 0,7 | | |
| closed | 27 | 32,6 | | | 2 | 0,2 | +9/−18 | 0,122 |
| oracle (teto) | 65 | 74,4 | 100 | 85,7 / 71,4 (28) | 2 | 0,5 | +29/−0 | <0,001 |
| base_k10 | 36 | 41,3 | 65,8 | 75,0 / 71,4 (28) | 25 | 1,4 | +2/−2 | 1,000 |
| **steps** | **51** | 56,1 | 88,5 | 61,5 / 73,1 (26) | 9 | 3,0 | +26/−11 | 0,020 |
| tools | 29 | 31,9 | 63,0 | 60,7 / 71,4 (28) | 19 | 2,0 | +8/−15 | 0,210 |
| graph (não comparável) | 42 | 42,0 | | | 56 | 1,0 | +35/−29 | 0,532 |
| verify | 36 | 40,4 | 63,0 | 78,6 / 71,4 (28) | 18 | 0,9 | +2/−2 | 1,000 |

Respostas cortadas: `verify` 2 (MuSiQue), `graph` 3 (2Wiki), as outras 0.

## O que se vê

- **`steps` é a única técnica que ganha à `base` nos dois conjuntos.** No 2Wiki o ganho vem de encontrar mais parágrafos (63 → 88,5%): nas mesmas perguntas em que ambas acharam tudo, `steps` faz pior (61,5 contra 73,1%, n=26). No MuSiQue faz melhor (50 contra 25%), mas são só 8 perguntas.
- Contra a `base_k10` (ver mais texto), `steps` ganha no 2Wiki (+26/−11, p=0,020); no MuSiQue a diferença pode ser ruído (+15/−7, p=0,134).
- **A pesquisa num passo é o maior travão:** no MuSiQue, de 4% para 37% com os parágrafos certos.
- **O teto também é baixo** (37% e 65%). Parte é a medida: 20 das 63 falhas do `oracle` no MuSiQue têm F1 ≥ 0,5 (respostas quase certas ou mais longas).
- **`tools` piora no 2Wiki** (36 → 29%). Falhas vistas: escolhe a data mais antiga para "mais novo"; não lê intervalos ("1959-2004"); devolve nomes de realizadores como valores em vez de datas. As duas primeiras são corrigíveis; ainda não foram corrigidas.
- **`graph`:** 67% nas perguntas encadeadas (a `base` faz 5%), mas fraco nas comparações e desiste muito. Usa os triplos anotados.
- **`verify` não muda nada** relevante.
- Há várias comparações em simultâneo: um p perto de 0,02 é indício, não prova.

## Pensamento (ainda não medido nas 100)

Orçamento de 1500 tokens e depois resposta forçada. Em 10 perguntas: orçamento esgotado em 9, desistência em 4, certo em 3. Cerca de 26 s por pergunta.

Antes do orçamento, com 4096 tokens, o `think` ficou cortado em 13 de 20 perguntas, e nas 20 perguntas `think` e `oracle_think` nunca ficaram acima das versões sem pensamento. São amostras pequenas.

## Falta

1. Todas as alterações de código **antes** de voltar a medir (qualquer uma anula os resultados em cache): corrigir o `tools`, implementar a combinação (`steps` mais cálculo por código nas comparações) e guardar as respostas em bruto do modelo.
2. Repetir a fase 1 (cerca de 1 h) e, conforme a decisão sobre o pensamento, `think`/`oracle_think` nas 100, tudo na mesma versão.
3. Congelar o código.
4. Correr as 300 guardadas: cerca de 3 h sem pensamento, mais cerca de 9 h com `think` e `oracle_think`.
5. Resultados finais aqui e numa nota 13 no vault; depois, fase 2 (levar o que ganhar para o motor).

Os resultados pergunta a pergunta estão em `data/results/` (fora do git, só nesta worktree).
