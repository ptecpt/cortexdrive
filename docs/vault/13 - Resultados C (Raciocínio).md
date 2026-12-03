---
title: Resultados C (Raciocínio)
tags:
  - cortexdrive
  - benchmarks
  - resultados
created: 2026-12-03
---

← Voltar ao [[00 - Índice]]

# 13 — Resultados do ponto C do [[11 - Plano de Escala]]: raciocínio do 4B

`qwen3.5:4b` local sobre SQLite FTS5, 300 perguntas reais por conjunto, nunca usadas para afinar, com o código congelado.

Código: branch `claude/mystifying-mcclintock-e6ec0f` (código `ea24f62`, relatório a partir de `ef84891`, sem push). Não está no `main`. Relatório completo: `docs/parte-c-resultados.md` nessa branch.

## Resultado

Certo exato (resposta igual à esperada):

| Configuração | O que faz | MuSiQue | 2Wiki | s/pergunta (mediana) |
| --- | --- | --- | --- | --- |
| base | pesquisa 1 vez, 5 parágrafos | 14,0% | 36,3% | 0,8 / 0,7 |
| closed | sem texto | 2,3% | 29,0% | 0,2 |
| oracle | parágrafos certos dados (teto) | 55,3% | 63,0% | 0,5 |
| steps | pesquisa em etapas | 19,0% | 45,0% | 2,7 / 2,9 |
| tools | código compara datas e faz contas | 14,3% | 32,7% | 2,0 |
| combined | etapas para pesquisar + código ou resposta direta | 17,0% | **52,7%** | 6,8 / 6,7 |

- **2Wiki:** `combined` é claramente melhor que `base` (p<0,001).
- **MuSiQue:** nenhuma técnica demonstrou ganho (`steps` 19 contra 14%, p=0,077). O que parecia ganho na afinação (p=0,003) não se confirmou.
- **A pesquisa é o maior travão:** com os parágrafos certos, 14 → 55% e 36 → 63%.
- **O 4B continua a falhar 37 a 45% mesmo com os parágrafos certos.** Não está ao nível de um modelo grande.
- **Cálculo por código:** nas comparações do 2Wiki, quando atua, acerta 59 de 61 (`combined`). No MuSiQue atuou 10 vezes e errou as 10.
- **`tools` piora nas comparações entre realizadores** (31 contra 57%): falha conhecida, não corrigida porque o código estava congelado.
- **Pensamento:** só amostras de 20; muito caro e sem sinal de ganho. Não medido nas 300.

A reprodução não é exata ao bit: repetindo o `oracle` em 100 perguntas, 3 respostas mudaram.

## Referências publicadas (não comparáveis)

GPT-4o com BM25, 20 passagens, outro corpus e outra amostra ([HopRAG, tabela 2](https://arxiv.org/html/2502.12442v2)): MuSiQue 13,80%, 2Wiki 40,30%. Com o método HopRAG: 42,20% e 61,10%. **Não comparável** com a tabela acima; números parecidos não significam paridade.

## Dados

MuSiQue-Ans dev (CC BY 4.0) e 2WikiMultihopQA dev (Apache-2.0), em `data/` fora do git. Os resultados pergunta a pergunta estão em `data/results/`, só na worktree.

## Falta

- Fase 2: levar `combined` para o motor sobre `cortex/fts.py` e retirar o armazenamento antigo.
- Melhorar a pesquisa (no MuSiQue só 87 de 300 perguntas ficam com todos os parágrafos certos). Se a pesquisa semântica ajuda é uma hipótese por testar.
