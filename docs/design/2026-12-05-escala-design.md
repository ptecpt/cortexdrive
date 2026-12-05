# Memória grande e rigor: desenho (ponto 19)

Escrito em 2026-12-05, antes de implementar. Aprovado no mesmo dia (abordagem 1). Os critérios abaixo ficam fixados antes de medir a implementação.

## Objetivo

Responder sobre uma base de 1M a 10M de tokens sem inventar, sem chamadas a mais ao modelo, sem memória a mais e sem nada específico de uma língua. Fora deste ponto: ingestão e interface (20), as listas de palavras da via de avaliação (`reasoning.py` não se edita).

## A proposta contra o código

| Proposta | No código hoje |
| --- | --- |
| Só diz "não encontrado" quando a pesquisa não devolve nada | Verdade em `ask`. `ask_routed` (opcional) já se abstém quando o modelo diz `found: false` |
| Separar modo de avaliação e modo de produção | Já existe: `production.py` contra `reasoning.combined`. Falta só decidir o que `ask` usa |
| Extração multilingue com `found`, datas ISO e `min`/`max` | Feito no ponto 16 |
| Decomposição em micro-passos | Feito: `production._hops`, uma relação por passo, até 4 |
| Contas em código | `production.compute`: datas, durações, igualdade, diferença, soma |
| Entidades e números da resposta têm de constar nos excertos | Não se aplica a contas nem a sim ou não, e não apanharia as 3 invenções dos casos inventados |
| Filtro de relevância (BM25, termos raros) | Não medido. A invenção que sobra (entidade presente, facto ausente) coincide na entidade, por isso um filtro de relevância não a apanharia |
| Citação obrigatória | A resposta já traz os excertos (`sources`). A citação por ficheiro e página é do ponto 20 |
| Teste de stress com 50 % sem resposta | É o conjunto `scale_cases` abaixo |

## O que se mediu antes

`qwen3.5:4b`, `num_ctx` 6144. Bases feitas de cópias dos parágrafos do MuSiQue e do 2Wiki (36M de caracteres, cerca de 9M de tokens, 77 847 parágrafos) mais os factos inventados de `cases40.jsonl`. Só perguntas já usadas.

### Pesquisa

| Base | Disco | Mediana | p95 | Factos certos nos 5 primeiros |
| --- | --- | --- | --- | --- |
| cerca de 1M tokens | 7 MB | 0,37 ms | 3,4 ms | 49 / 52 |
| cerca de 9M tokens | 61 MB | 0,87 ms | 24 ms | 49 / 52 |
| 9M, `max_df=2000` | 61 MB | 0,74 ms | 2,1 ms | 48 / 52 |

O armazenamento e a pesquisa não são o problema. O maior pedido visto em 32 perguntas de vários passos teve 2592 tokens: não se viu nenhum corte.

### Invenções, pela via com router

- Perguntas inventadas na base grande: 8 de 9 respondíveis certas; abstenção certa em 5 de 8.
- 16 perguntas multi-salto usadas com os parágrafos certos **escondidos**: absteve-se em 13; 1 das 3 respostas estava certa por outra via; **2 invenções**, as duas comparações a que faltava um valor.
- As mesmas 16 com os parágrafos presentes: absteve-se em 5. A abstenção a mais já é grande hoje.

### Defeito encontrado: o ruído desliga as contas

Com 5 a 13 parágrafos na extração, o modelo escreve a data ou o número no campo de texto e deixa `date` ou `number` a `null`. A conta em código não corre e o modelo compara sozinho, às vezes mal.

Protótipo: ordem `label, number, value, date, end_date` no esquema, e `date`/`end_date` sempre objetos (com partes a `null`).

| 16 casos usados de datas e contas | Só os factos certos | Com ruído |
| --- | --- | --- |
| Hoje: calculadas e certas / erradas | 10 / 0 | 4 / 1 |
| Protótipo: calculadas e certas / erradas | 13 / 0 | 13 / 0 |

12 comparações usadas do 2Wiki na base de 9M, duas corridas. O protótipo abstém-se quando uma conta tem um valor em falta.

| | Hoje | Protótipo |
| --- | --- | --- |
| Presentes: certas | 9 | 10 e 11 (ganha 2 ou 3, perde 1) |
| Presentes: calculadas em código | 5 | 12 |
| Presentes: abstenções | 0 | 0 |
| Escondidas: respostas certas / erradas | 4 / 2 | 4 / 0 |
| Escondidas: abstenções | 6 | 8 |

É um indício, não uma vitória medida: poucos casos, e o protótipo foi feito a olhar para eles.

- A pergunta que se perde nas presentes passa de certa a **erro calculado com confiança**: a conta está bem feita sobre datas que não são as pedidas.
- Com os parágrafos escondidos, as 2 respostas certas que passam a "não encontrado" dependiam de datas que já não estavam na base: é o comportamento pretendido.
- Das 4 "certas" do protótipo com os parágrafos escondidos, várias não têm fundamento: anos dos filmes em vez das datas dos realizadores, e um empate (1973 e 1973) decidido pela ordem alfabética dos nomes.

Um filtro "o ano tem de estar escrito nos excertos" foi experimentado e **retirado**: não mudou nenhum resultado nas 24 execuções.

### Verificação por uma segunda chamada: não serve

Perguntar ao modelo se os excertos afirmam a resposta, sobre 25 respostas: rejeitou várias respostas certas e aceitou 2 das 3 invenções dos casos inventados. Custa 0,5 a 2,8 s.

## Abordagens

1. **Corrigir a extração e abster-se quando falta um valor** (recomendada): só `production.py`, zero chamadas e zero memória a mais.
2. **1 mais verificação por segunda chamada** (camada 3 da proposta): medida acima, posta de parte.
3. **1 mais executor Python/SQL:** a base é texto livre, não há tabelas para agregar; correr código escrito pelo modelo é uma superfície de ataque num repositório público. Se faltarem médias ou contagens, entram como operações em `compute`, não como executor. Não medido.

## Desenho (abordagem 1)

Só `cortex/production.py`:

1. **Esquema da extração:** ordem `label, number, value, date, end_date`; `date` e `end_date` sempre objetos.
2. **Empate não se decide:** em `compute`, se as opções do extremo têm a mesma data, não há resultado.
3. **Falta um valor, não se adivinha:** numa operação de código com pelo menos duas opções que `compute` não consegue calcular, a resposta é "não encontrado", sem a chamada final. Com `abstain=False` (só para medir) a abstenção não se aplica.

Testes novos em `test_production_unit.py`: valor em falta dá `None` sem chamada final; `abstain=False` mantém a chamada final; empate; ordem dos campos e datas sempre objetos.

Medição: `examples/scale_cases.jsonl` (novo, factos inventados, escrito antes do código; sha256 `f11ab48d30ef`) e `analysis/scale_check.py` (novo). O script recebe `--data` (por omissão `eval_reasoning.DATA`), abre as bases em só leitura e monta a base grande numa pasta temporária.

Não muda: `reasoning.py`, `fts.py`, `ask`, `num_ctx`, `max_df`, o router.

## Limites conhecidos

- **Entidade presente, facto ausente** ("onde nasceu X?" quando só se diz onde X trabalha) continua a poder dar uma resposta próxima. Nenhuma das medidas acima a apanha.
- A abstenção nova só atua nas comparações e contas da via profunda.
- Se o modelo extrair a data errada, a conta sai errada, e com mais contas a correr em código isso vê-se mais.
- Os parágrafos do 2Wiki chegam a 9780 caracteres (cerca de 2400 tokens): vários seguidos passariam os 6144 tokens e o Ollama cortaria o pedido sem avisar. Não se viu, não está protegido.
- Pesquisa p95 de 24 ms a 9M, acima dos 5 ms pretendidos. `max_df` resolve, com o custo de carregar o vocabulário em memória; não se faz, porque o modelo demora segundos.

## Critérios de passagem

`examples/scale_cases.jsonl`, 24 casos PT-PT e EN com gralhas, escritos antes do código e não usados para afinar: 12 respondíveis (8 de comparação ou conta, 4 de consulta); 12 sem resposta com a entidade presente (6 com um valor em falta numa comparação ou conta, 6 sem a relação pedida). Base de 9M. Hoje contra novo, pela via com router.

| # | Critério | Passa com |
| --- | --- | --- |
| 1 | Testes unitários, os existentes e os novos | todos |
| 2 | Respondíveis certas | pelo menos 10 de 12 e não menos que hoje |
| 3 | Comparações e contas respondíveis calculadas em código | pelo menos 7 de 8 |
| 4 | Valor em falta: abstenção | pelo menos 5 de 6 |
| 5 | Relação em falta: abstenção (limite conhecido) | não menos que hoje |
| 6 | `cases40` na base pequena, via com router | pelo menos 37 certas e abstenção em 6 de 8 |
| 7 | 12 comparações usadas do 2Wiki na base de 9M | certas não menos que hoje; pelo menos 10 calculadas |
| 8 | Chamadas ao modelo e tempo | nenhuma chamada a mais; tempo mediano não pior em mais de 10 % |
| 9 | Pesquisa a 1M e 9M | mediana até 5 ms; p95 e memória reportados |
| 10 | `ask`, `reasoning.py`, `fts.py` | sem alterações |

Os critérios 6 e 7 usam dados já vistos ao fazer o protótipo, por isso só os 24 casos novos são verificação independente. Os limiares foram escolhidos já conhecendo os ensaios acima.

**Ficam para a validação pesada no fim:** invenções e abstenção a mais no MuSiQue e 2Wiki com e sem os parágrafos certos; entidade presente com facto ausente em maior número; línguas além de PT e EN.

## Resultados (validação leve)

"Antes" é o `production.py` do ponto 18, "depois" o deste ponto, pela via com router. Os 24 casos novos foram escritos antes do código e o código não mudou depois de os ver.

| # | Critério | Resultado | |
| --- | --- | --- | --- |
| 1 | Testes unitários | 4 de 4 ficheiros | passa |
| 2 | Respondíveis certas (12) | 12, antes 12 | passa |
| 3 | Contas calculadas em código (8) | 8, antes 5 | passa |
| 4 | Valor em falta: abstenção (6) | 6, antes 2 | passa |
| 5 | Relação em falta: abstenção (6) | 4, antes 4 | passa |
| 6 | `cases40` na base pequena | 39 certas, abstenção 7 de 8 | passa |
| 7 | 12 comparações usadas do 2Wiki | 11 certas e 12 calculadas, antes 9 e 5 (igual em duas corridas) | passa |
| 8 | Chamadas e tempo | chamadas: 190 contra 199 nos 24 casos e 119 contra 119 nas comparações; tempo: ver abaixo | chamadas passa; **tempo falha (+20 %)** |
| 9 | Pesquisa | 1M: mediana 0,31 ms, p95 1,8 ms, 7 MB; 9M: 0,72 ms, p95 10 ms, 61 MB; processo da medição 151 MB | passa |
| 10 | `ask`, `reasoning.py`, `fts.py` | sem alterações | passa |

- **Critério 5:** as 2 falhas são o limite conhecido, iguais antes e depois, ambas na via rápida: "Onde nasceu a Graça Almoster?" responde onde ela trabalha, e a altura pedida de um viaduto responde com o comprimento.
- **Critério 7:** a pergunta que se perde ("I Want To Live!") passa a erro calculado com confiança, como no protótipo.
- **Critério 8, tempo:** nas 12 comparações o tempo mediano passou de 12,3 para 7,4 s numa corrida (a versão nova ia sempre em segundo e aproveitava a cache) e de 8,8 para 10,6 s noutra, com a ordem alternada. Medida só a parte que muda, depois das pesquisas e sobre os mesmos parágrafos: mediana de 3,4 para 4,1 s (+20 %), total de 43,0 para 47,9 s (+11 %), com 19 chamadas contra 24 mas 2377 tokens de saída contra 1656, porque as datas passam a ser sempre escritas por inteiro. São em média 0,4 s a mais por pergunta de comparação. O critério pedia no máximo 10 %: **falha**. O custo vem da própria correção (foram as datas obrigatórias que recuperaram as contas) e o utilizador aceitou-o como troca (cerca de 0,4 s por comparação). O critério continua registado como falhado.

**Não verificado:** nenhuma corrida com o código novo incluiu perguntas multi-salto que não sejam comparações nem contas (como as do MuSiQue). A abstenção nova atua sempre que a extração nomeia uma operação com duas ou mais opções, por isso pode abster-se a mais aí.

**Ficam para a validação pesada no fim:** o que está acima na secção dos critérios, o ponto não verificado e o tempo com mais perguntas.
