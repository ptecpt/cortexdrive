---
title: Pesquisa Híbrida (testada e descartada)
tags:
  - cortexdrive
  - benchmarks
  - resultados
created: 2026-12-04
---

← Voltar ao [[00 - Índice]]

# 14 — Pesquisa híbrida: testada e descartada

Testada em 2026-12-04, só na recuperação (sem o `qwen3.5:4b`): FTS5 com `porter` e título, mais vetores do `nomic-embed-text`, juntos por RRF. **Descartada: não melhorou o MuSiQue**, que decidia o critério. O motor não mudou.

Perguntas com todos os parágrafos certos, em 100 de afinação, com as subperguntas já feitas pelo modelo, top 5:

| Variante | MuSiQue | 2Wiki |
| --- | --- | --- |
| FTS5 atual | 36 | 76 |
| híbrida | 34 | 84 |

No 2Wiki houve subida, mas em perguntas de afinação e com p=0,070 contra o melhor controlo lexical: fica como hipótese.

Detalhe: `docs/superpowers/specs/2026-12-04-pesquisa-hibrida-design.md` e `analysis/hybrid_retrieval.py`, na branch `claude/cortexdrive-hybrid-search-c4e827` (sem push, não está no `main`).

Passo seguinte: o planeador (`_PLAN` e `_hops`).
