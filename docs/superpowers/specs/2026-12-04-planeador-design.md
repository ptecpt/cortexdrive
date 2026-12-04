# Planeador: desenho curto (aprovado em 2026-12-04)

Escrito em 2026-12-04, antes de correr o modelo.

## Problema, medido nos registos da afinação (MuSiQue)

3 saltos, 31 perguntas: 4 com todos os parágrafos. Das 27 falhadas, 23 acabam porque um `FINAL` foi aceite (quase sempre ao fim de 1 ou 2 pesquisas) e 4 porque a subpergunta se repetiu. Nos 4 saltos, 9 de 15 falhas acabam em repetição.

O `FINAL` vem muitas vezes de uma nota vazia ("None", "No information"), de um "Yes/No" a uma pergunta que não é de sim ou não, ou de um nome que não está em nenhum parágrafo.

Pesquisar mais, sem mudar o planeador, rende pouco: 4/31 hoje, 6/31 juntando a pergunta inteira, 6/31 com k=10, 7/31 com k=20.

## Abordagens

1. Só mudar o texto de `_PLAN`: o mais barato, mas o modelo já ignora o "only when the notes are enough".
2. **Travão em código ao `FINAL`, mais três regras no `_PLAN` (escolhida).**
3. Decompor a pergunta toda numa primeira chamada e seguir o plano: não depende de decidir quando parar, mas é um ciclo novo. Fica para depois se a 2 falhar.

## Alteração

`_hops(..., guard=False)`. Com `guard=False` nada muda. O `combined` deita fora o texto do `FINAL`, por isso rejeitá-lo não perde resposta nenhuma ali; o `steps` usa-o e não é ligado nesta fase.

Com `guard=True`, um `FINAL` é rejeitado se:

- a pergunta não começa por um verbo auxiliar (não é de sim ou não) e a última nota está vazia ou é uma recusa ("none", "no", "nowhere", "not mentioned", "no information"...);
- é "yes"/"no" numa pergunta que não é de sim ou não;
- não é "yes"/"no" e não aparece nos parágrafos já vistos (`supported`, que já existe).

Depois de um `FINAL` rejeitado ou de uma subpergunta repetida, o planeador é chamado outra vez com um aviso, no máximo 2 vezes por pergunta:

> That did not complete the question. Ask a different SEARCH: about one relation of an entity named in the notes or in the question.

`max_hops` continua 4 e conta só pesquisas feitas, por isso o contexto final não passa o máximo de hoje.

O planeador com travão acrescenta a `_PLAN`:

> Each sub-question asks for exactly one relation of one entity. Use the exact name found in the notes. Never ask a yes/no sub-question. Do not reply FINAL while any part of the question has not been looked up.

A resposta às subperguntas (`_GROUNDED`) não muda: uma coisa de cada vez.

## O que o replay diz (sem modelo)

`FINAL` aceites que o travão teria rejeitado:

| Parágrafos | Falhadas | Já certas |
| --- | --- | --- |
| 2 | 15 de 18 | 7 de 29 |
| 3 | 17 de 23 | 2 de 3 |
| 4 | 5 de 6 | 0 de 2 |

Rejeitar numa pergunta já certa não lhe tira parágrafos (a recuperação é a união das pesquisas), mas custa chamadas e dá mais texto à resposta final, que pode piorar. O replay não diz se a pesquisa seguinte acerta.

## Validação: as 31 perguntas de 3 saltos, só recuperação

- Duas variantes na mesma sessão, com o mesmo código: planeador atual e com travão. O atual volta a correr porque cerca de 6% das respostas mudam entre corridas iguais.
- Corre `_hops` (planeador e respostas às subperguntas); salta a extração e a resposta final. Estimativa: cerca de 10 minutos.
- Pausa de 1 s entre perguntas. Resultados em `data/results/planner_tune3.jsonl`, sem tocar em `musique_tune.jsonl`.
- Reporta: perguntas com todos os parágrafos, pesquisas e parágrafos em média, chamadas, maior prompt do planeador.

**Critério fixado agora:** com travão, pelo menos **10/31** e McNemar exato emparelhado com p < 0,05 contra o atual da mesma sessão (6 ganhos sem perdas, 8 com 1, 10 com 2). Se passar, corre-se nas 100 de afinação (com resposta final), para ver os saltos 2 e 4 e a exatidão.

## Limites

- As regras saíram da leitura destas mesmas perguntas: o resultado é otimista. A confirmação tem de ser em `test` ou `fresh`.
- 23/31 (subperguntas anotadas) não é alcançável só com isto: há falhas do FTS5 no primeiro salto e respostas intermédias erradas ("Italy" em vez de "Venice"), que o travão não apanha quando o texto as apoia.
- Mudar `reasoning.py` muda o `code_version()`: os resultados antigos ficam fixados pela versão `4a3d890a53`.
- Verbos auxiliares e frases de recusa são só em inglês, como os dados de avaliação; o motor em português não ganha com o travão.

## Resultado (acrescentado depois da validação)

**Critério não cumprido: 9/31 (eram precisos 10) e p = 0,125 (era preciso < 0,05).** Não se avança para as 100 sem nova decisão. Versão do código `77caf41601`, 283 s para as duas variantes.

| 31 perguntas de 3 saltos | Atual | Com travão |
| --- | --- | --- |
| Todos os parágrafos | 4 | 9 |
| Recuperação média | 50,5% | 58,1% |
| Pesquisas por pergunta | 1,8 | 2,9 |
| Parágrafos por pergunta | 8,5 | 11,7 |
| Chamadas ao modelo | 4,6 | 7,5 |
| Segundos por pergunta | 2,8 | 4,3 |
| Maior prompt (tokens) | 1433 | 1432 |

- Emparelhado: +6 / -1.
- Com travão, as 22 falhadas acabam em: `FINAL` aceite 12, repetição 5, 4 pesquisas 5. O primeiro salto nunca recuperado é o 1.º em 6, o 2.º em 12 e o 3.º em 4.
- Com `guard=False`, o novo `_hops` reproduz a recuperação registada nas 100 perguntas de afinação.
- Exploratório, não decide: o texto do `FINAL` do planeador coincide com a resposta certa em 2 perguntas (atual) e 6 (travão); metade das 6 sem todos os parágrafos, por isso "todos os parágrafos" é uma medida exigente. O `combined` não usa este texto.

Resultados pergunta a pergunta: `data/results/planner_tune3.jsonl`.

## Segunda validação: 93 perguntas novas (fixada antes de correr, aprovada em 2026-12-04)

- Amostra: as primeiras 93 perguntas de 3 parágrafos depois da posição 700 da ordem estratificada, fora de `tune`, `test` e `fresh`.
- O travão e o `_PLAN` não mudam (versão `77caf41601`). Mesmas duas variantes, na mesma sessão, só recuperação, 1 s de pausa. Resultados em `data/results/planner_new3.jsonl`.
- **Critério:** com travão, mais perguntas com todos os parágrafos do que o atual e McNemar exato emparelhado com p < 0,05.

### Resultado das 93 (acrescentado depois)

**Critério cumprido.** Versão `77caf41601`, 804 s para as duas variantes.

| 93 perguntas novas de 3 saltos | Atual | Com travão |
| --- | --- | --- |
| Todos os parágrafos | 7 | 23 |
| Recuperação média | 48,0% | 60,6% |
| Pesquisas por pergunta | 1,8 | 2,8 |
| Parágrafos por pergunta | 8,3 | 11,6 |
| Chamadas ao modelo | 4,6 | 7,5 |
| Segundos por pergunta | 2,7 | 4,0 |
| Maior prompt (tokens) | 1432 | 1483 |

Emparelhado: +19 / -3, McNemar p = 0,001. Só mede recuperação: a resposta final, os saltos 2 e 4 e o 2Wiki continuam por medir. O ganho junta o texto novo do `_PLAN` e o travão em código, sem separar os dois.
