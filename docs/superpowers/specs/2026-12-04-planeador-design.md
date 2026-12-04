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

## Verificação com resposta final (fixada antes de correr, aprovada em 2026-12-04)

- `combined` contra `combined_guard` (o mesmo com `guard=True`) nas 100 de afinação do MuSiQue e do 2Wiki, mesmo código, mesma sessão. 1 s entre perguntas, 3 minutos antes de cada bloco.
- Resultados em `data/results/guard/`, sem tocar nos ficheiros anteriores. Script: `analysis/planner_answers.py`.
- **Barras, em cada conjunto:** respostas certas (exatas) não abaixo do `combined`; número de perguntas de 2 parágrafos com todos encontrados não abaixo do `combined` (as perdas pergunta a pergunta são também reportadas); nenhuma resposta cortada; maior prompt até 4500 tokens.
- É uma verificação de segurança, não uma confirmação: parte destas perguntas serviu para desenhar o travão.

### Resultado com resposta final (acrescentado depois)

**Barras não cumpridas:** falhou "nenhuma resposta cortada" no 2Wiki. As outras sete passaram. Versão `6d52f8b45f`.

| 100 de afinação | 2Wiki atual | 2Wiki travão | MuSiQue atual | MuSiQue travão |
| --- | --- | --- | --- | --- |
| Respostas certas (EM) | 53 | 55 | 15 | 21 |
| F1 | 58,8 | 62,5 | 25,3 | 34,7 |
| Recuperação média | 88,5% | 91,8% | 59,7% | 66,8% |
| 2 parágrafos, todos encontrados | 61/78 | 68/78 | 30/52 | 34/52 |
| 3 parágrafos, todos encontrados | - | - | 4/31 | 9/31 |
| 4 parágrafos, todos encontrados | 15/22 | 14/22 | 2/17 | 1/17 |
| Chamadas ao modelo | 7,1 | 8,0 | 6,6 | 8,9 |
| Segundos (mediana) | 6,7 | 7,6 | 6,7 | 8,5 |
| Maior prompt (tokens) | 3161 | 3161 | 2460 | 3283 |
| Respostas cortadas | 0 | 1 | 0 | 0 |

Emparelhado (ganhos/perdas): EM +3/-1 (p = 0,625) no 2Wiki e +10/-4 (p = 0,180) no MuSiQue. Todos os parágrafos +8/-2 (p = 0,109) e +12/-4 (p = 0,077). Perguntas de 2 parágrafos +7/-0 (p = 0,016) e +6/-2 (p = 0,289).

A resposta cortada (`2e612b41089c11ebbd78ac1f6bf848b6`): o corte foi na extração dos valores (`_extract`, comum às duas variantes, limite de 400 tokens). Faltava uma data de morte e o modelo escreveu o raciocínio no campo `value` até ao limite. A resposta de recurso estava certa, mas o harness conta zero quando há corte. O travão em código não atuou nessa pergunta; as sub-perguntas só mudaram ligeiramente de redação e as sub-respostas foram iguais, por isso não se pode atribuir o corte ao texto de `_PLAN_GUARDED`. O `combined` falhou a mesma pergunta. Cortes anteriores do `combined`: 1 em 800 respostas registadas.

O travão continua desligado no motor. O ganho de EM não é significativo em nenhum dos conjuntos.

## Correção do corte na extração (2026-12-04)

- Causa: a extração usa JSON com esquema sem limites e o pedido não dizia o que fazer quando um valor falta. As 8 respostas cortadas nas corridas registadas de `tools`, `combined` e `combined_guard` foram todas cortadas neste passo.
- Pedido: escrever `UNKNOWN` quando o valor não consta do texto. O modelo nem sempre usa a palavra, por isso `exact()` trata também "not stated/mentioned/provided/..." como em falta e não calcula nada (cai na resposta direta).
- Esquema: `label` e `value` até 80 caracteres, `end` até 30, `answer` até 60, no máximo 6 itens. O `num_predict` deste passo sobe de 400 para 1400, acima do maior JSON que o esquema permite (medido: 462 tokens em prosa, 766 em nomes e datas, 1253 só em algarismos). Baixá-lo só anteciparia o corte; quem trava a divagação são os limites do esquema.
- Nas 2592 extrações registadas, cortar os campos a 60-100 caracteres e os itens a 4-8 não mudava nenhum dos 376 resultados calculados em código (aproximação: a geração condicionada também muda o que vem a seguir).
- Erro anterior corrigido de passagem: 4 resultados registados foram calculados com um valor em falta (3 "no" e 1 `earliest`). Um dos 4 estava certo e deixa de ser calculado.
- Limites: uma comparação com mais de 6 opções é calculada só sobre 6. A pergunta que cortava foi repetida com o modelo e já não corta; o efeito nas respostas certas está por medir.

## Validação em perguntas não usadas (fixada antes de correr, aprovada em 2026-12-04 com 600 no MuSiQue)

- **Amostra:** as primeiras perguntas depois da posição 700 da ordem estratificada que não aparecem em nenhum ficheiro de resultados anterior: 600 no MuSiQue, 400 no 2Wiki. IDs gravados em `data/results/validation/{conjunto}_ids.json` antes de correr. `test` e as 100 de afinação ficam de fora.
- **Braços:** `combined` e `combined_guard`, ambos com a extração nova; extração antiga (`fe2b3c0`) repetida sobre as pesquisas do `combined`.
- **Execução:** blocos de 100, 1 s entre perguntas, 3 minutos antes de cada bloco, retoma pelo mesmo comando. Sem olhar para resultados parciais para decidir parar. Script: `analysis/planner_validation.py`.
- **Intervalo:** diferença emparelhada de EM, aproximação normal, 95%.

| Critério | Para passar |
| --- | --- |
| 1. MuSiQue, EM (principal) | travão acima do `combined` e McNemar exato p < 0,05 |
| 2. 2Wiki, EM, travão contra `combined` | limite inferior acima de -3 pontos |
| 3. Cada conjunto, EM, extração nova contra antiga | limite inferior acima de -3 pontos |
| 4. Cada conjunto, perguntas de 2 parágrafos com tudo encontrado | travão não abaixo do `combined` |
| 5. Respostas cortadas com a extração nova | nenhuma |
| 6. Maior prompt | até 4500 tokens |

- **Decisão:** tudo passa: travão ligado por omissão e integração no `main`. Falha 1, 2, 4 ou 6: travão desligado, só a correção da extração pode ir para o `main`. Falha 3: a correção não vai para o `main`. Falha 5: se o corte for na extração, conta como falha 3; se for noutro passo e só com o travão, conta como falha 1; se for noutro passo no `combined` (com ou sem o mesmo no travão), não vem destas alterações: é reportado e não bloqueia.
- O travão só reconhece inglês (sim/não e "não encontrei"); a validação também é só em inglês.

### Resultado da validação (acrescentado depois)

**Os seis critérios foram cumpridos.** Versão `51a54a59c6`, uma só corrida, sem retomas. Os EM e os McNemar foram recalculados à parte a partir dos ficheiros. A repetição das pesquisas para a extração antiga reproduziu as respostas na verificação (30/30 e 20/20) e deu os mesmos parágrafos em todas as perguntas.

| | MuSiQue atual | MuSiQue travão | 2Wiki atual | 2Wiki travão |
| --- | --- | --- | --- | --- |
| Perguntas | 600 | 600 | 400 | 400 |
| Respostas certas (EM) | 109 | 138 | 221 | 221 |
| Recuperação média | 59,2% | 66,9% | 86,5% | 89,0% |
| 2 parágrafos, todos encontrados | 185/359 | 223/359 | 248/312 | 259/312 |
| 3 parágrafos, todos encontrados | 8/125 | 28/125 | - | - |
| 4 parágrafos, todos encontrados | 2/116 | 10/116 | 46/88 | 46/88 |
| Chamadas ao modelo | 6,6 | 9,0 | 7,0 | 8,0 |
| Segundos (mediana) | 6,7 | 8,8 | 6,5 | 7,2 |
| Maior prompt (tokens) | 3167 | 3584 | 4443 | 4443 |
| Respostas cortadas | 0 | 0 | 0 | 0 |

| Critério | Resultado |
| --- | --- |
| 1. MuSiQue, EM | cumprido: +45/-16, +4,8 pontos (limite inferior +2,3), p = 0,0003 |
| 2. 2Wiki, EM, travão | cumprido (só não inferioridade): +7/-7, 0 pontos, limite inferior -1,8 |
| 3. Extração nova contra antiga | cumprido: MuSiQue +1/-1 (109 e 109, limite -0,5); 2Wiki +5/-1 (217 e 221, limite -0,2) |
| 4. 2 parágrafos | cumprido nos dois |
| 5. Cortes com a extração nova | cumprido: nenhum (a antiga cortou 1 no MuSiQue) |
| 6. Maior prompt | cumprido: 4443 de 4500, margem pequena, igual nos dois braços |

Pela regra fixada, o resultado é: travão ligado por omissão e integração no `main`, depois de o utilizador confirmar. A validação usou `num_ctx` 8192 (o motor usa 6144) e só perguntas em inglês.

## Travão ligado no motor (confirmado pelo utilizador, 2026-12-04)

- `cortex/engine.py` chama `combined(..., guard=True)`. O valor por omissão de `combined` em `reasoning.py` continua `False`: o braço `combined` da avaliação não tem travão. A correção da extração fica em `combined`; para o comportamento anterior a ela, usar `fe2b3c0`.
- O travão passa a reconhecer português: `sim`/`não`, perguntas de sim ou não (verbos como é/foi/tem/há, ou frase começada por artigo sem palavra interrogativa) e frases de "não encontrado" (`não encontrado`, `informação não encontrada`, `sem informação`, `desconhecido`, `não se sabe`, etc.).
- O inglês validado não muda: repetindo as 1000 execuções do travão na validação, o código antigo e o novo deram as mesmas pesquisas, notas e parágrafos. A versão do código muda (a validação é da `51a54a59c6`).
- Português não está medido. Ensaio com o modelo em 5 perguntas sobre 5 factos: as 3 de resposta direta ou sim/não não ganharam chamadas; as 2 de vários passos ganharam 3 cada (numa, a resposta passou de "Não se sabe" a certa). É um ensaio, não uma medição.
- Limites: uma pergunta de sim ou não começada por um nome ou por outro verbo não é reconhecida (custa pesquisas a mais, no máximo 2 insistências). `direction()` (mais novo / mais velho lido da pergunta) e `_MISSING` (valor em falta na extração) continuam só em inglês.
