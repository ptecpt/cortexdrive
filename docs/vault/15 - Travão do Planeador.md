---
title: CortexDrive — Travão do Planeador
tags:
  - cortexdrive
  - raciocinio
  - resultados
created: 2026-12-04
status: ligado no motor
local_repo: C:\cortexdrive
model: qwen3.5:4b
---

# Travão do Planeador

> **Resultado:** validado em 1000 perguntas nunca usadas, os seis critérios fixados antes de correr foram cumpridos. No MuSiQue as respostas certas subiram de 109 para 138 em 600; no 2Wiki ficaram iguais. Ligado no motor a 2026-12-04.

## O que é

O planeador do `qwen3.5:4b` respondia `FINAL` cedo demais. O travão (`guard=True`) é código que recusa esse `FINAL` (resposta que não está nos parágrafos, sim/não a uma pergunta que não o é, última sub-resposta vazia) ou uma sub-pergunta repetida, e volta a pedir uma pesquisa, no máximo 2 vezes. Vem com um texto de planeador mais restrito; o ganho medido é o dos dois juntos.

Na mesma altura corrigiu-se a extração de valores, que às vezes divagava até cortar a resposta: campos limitados no esquema e `UNKNOWN` quando o valor falta.

## Validação (600 MuSiQue + 400 2Wiki, `num_ctx` 8192, versão `51a54a59c6`)

| | MuSiQue sem travão | MuSiQue com travão | 2Wiki sem travão | 2Wiki com travão |
| --- | --- | --- | --- | --- |
| Respostas certas (exatas) | 109 / 600 | **138** / 600 | 221 / 400 | 221 / 400 |
| Recuperação média | 59,2% | 66,9% | 86,5% | 89,0% |
| 2 parágrafos, todos encontrados | 185/359 | 223/359 | 248/312 | 259/312 |
| 3 parágrafos, todos encontrados | 8/125 | 28/125 | - | - |
| 4 parágrafos, todos encontrados | 2/116 | 10/116 | 46/88 | 46/88 |
| Chamadas ao modelo | 6,6 | 9,0 | 7,0 | 8,0 |
| Segundos (mediana) | 6,7 | 8,8 | 6,5 | 7,2 |
| Maior prompt (tokens) | 3167 | 3584 | 4443 | 4443 |
| Respostas cortadas | 0 | 0 | 0 | 0 |

- **MuSiQue (critério principal):** +45 / -16 perguntas, +4,8 pontos (limite inferior a 95%: +2,3), McNemar p = 0,0003.
- **2Wiki:** +7 / -7. Encontra mais parágrafos sem responder melhor; passou só por não piorar (limite inferior -1,8).
- **Correção da extração** (contra a antiga, sobre as mesmas pesquisas): MuSiQue +1 / -1, 2Wiki +5 / -1. A antiga teve 1 resposta cortada, a nova nenhuma.

## No motor

- `cortex/engine.py` chama `combined(..., guard=True)`. Na avaliação, `combined` continua sem travão (`combined_guard` é o braço com ele), mas já com a extração corrigida; para a anterior, commit `fe2b3c0`.
- Depois da validação, o travão passou a reconhecer português (sim/não e "não encontrado"). Nas 1000 execuções gravadas em inglês, o código antigo e o novo fazem o mesmo.
- Integrado no `main` local (`483fe69`), sem `push`.

## Limites

- **Português não medido.** Só um ensaio de 5 perguntas sobre 5 factos: as de resposta direta ou sim/não não ganharam chamadas, as de vários passos ganharam 3.
- Uma pergunta de sim ou não começada por um nome ou por outro verbo não é reconhecida (custa pesquisas a mais).
- "Mais novo" / "mais velho" lido da pergunta e valor em falta na extração continuam só em inglês.
- O motor usa `num_ctx` 6144 e a validação 8192; o maior caso medido (4443 + 1400) cabe, com parágrafos curtos.

Detalhe: `docs/superpowers/specs/2026-12-04-planeador-design.md`. Antes: [[13 - Resultados C (Raciocínio)]], [[14 - Pesquisa Híbrida]]. Índice: [[00 - Índice]].
