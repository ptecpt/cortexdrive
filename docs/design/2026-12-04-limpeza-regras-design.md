# Limpeza de regras hardcoded: desenho (ponto 16)

Escrito em 2026-12-04, antes de implementar. Os critérios abaixo ficam fixados antes de medir.

## Objetivo

No caminho de produção, o modelo interpreta a linguagem e o código só valida contratos estruturados e faz contas exatas. Fora deste ponto: o router (ponto 17), o idioma e o estilo das respostas, e a pesquisa (`cortex/fts.py`, `STOPWORDS`).

## Abordagens

- **A (escolhida): caminho de produção num módulo novo.** `combined` e `combined_guard` ficam intactos para comparação. Custa alguma duplicação.
- **B: alterar o `combined`.** Menos código, perde a comparabilidade.
- **C: trocar só as duas regras mais fracas.** Barato, mas não cumpre "zero regexes linguísticas".

## O que se mediu antes (sem prova: perguntas já usadas)

Repetição das 1000 execuções de `combined_guard` da validação, sem modelo, com os mesmos parágrafos em todas.

| | MuSiQue (600) | 2Wiki (400) |
| --- | --- | --- |
| Insistências: resposta fora do texto / sim-não a pergunta aberta / nota vazia | 177 / 124 / 110 | 52 / 21 / 35 |
| `direction()` mudou o resultado calculado (dois braços) | 0 | 30 (certo 29 vezes com ela, 1 sem ela) |
| `_MISSING` impediu um cálculo | 21 | 34 |
| Recuperação das subperguntas, com / sem `STOPWORDS` | 66,9% / 67,3% | 89,0% / 88,8% |

Ensaios curtos com o `qwen3.5:4b` (poucas chamadas, não são medições):

- O Ollama impõe os tipos do esquema JSON (`integer`, `null`), mas não o `pattern` de uma string.
- `{year, month, day}` saiu certo em 7 frases PT e EN, incluindo um erro ortográfico e uma data a.C. (ano negativo).
- Números: `1,5 km` deu `1.5`, mas `1.500 metros` (milhar em português) também deu `1.500`, ou seja 1,5.
- "Portugal faz fronteira com França?" não foi reconhecida como pergunta de sim ou não por um esquema simples.

## Desenho

Módulo novo `cortex/production.py`, com uma função que recebe a pergunta, o `Context` e `abstain: bool`. Reutiliza `LLM`, `Context` e os ajudantes de `reasoning.py`. Não mudam `reasoning.py`, `fts.py`, `text.py` nem `engine.py`.

**Subperguntas.** Resposta em JSON `{found: bool, answer: string}`, com `maxLength`. Com `found=false` a nota do planeador diz `not found`. Nos dois braços o pedido das subperguntas permite `found=false` (não é o `_GROUNDED`, que proíbe dizer que a informação falta e mataria a regra da nota vazia).

**Travão.** Um `FINAL` é recusado se a última subpergunta deu `found=false`, ou se o texto do `FINAL` não está nos parágrafos (procura literal). Continua o máximo de 2 insistências e a recusa de subperguntas repetidas. **Não há classificador de sim/não nem lista de palavras:** um `FINAL` "yes"/"no" normalmente não está no texto e é recusado como qualquer outro. Como o `combined` deita fora o texto do `FINAL`, uma recusa custa chamadas, não a resposta. Nos registos: das 145 recusas de hoje por "sim/não a pergunta aberta", 131 continuam e 14 passam a ser aceites (a palavra "no" está no texto); 31 perguntas de sim ou não que hoje não insistem passam a insistir. A exceção volta quando o router do ponto 17 classificar a pergunta.

**Extração.** Cada item: `label`; `value` (string ou `null`); `date` e `end_date` (`{year, month, day}`, cada parte `integer` ou `null`, ou `null`); `number` (número ou `null`). `null` é "o texto não diz". Mantêm-se `maxItems` e `maxLength`.

**Contas.** Versão própria do `exact()`, sem ler texto livre:

- Qualquer opção sem o valor de que a operação precisa: não calcula, responde o modelo.
- Datas sem ano, ou com mês ou dia fora do intervalo, contam como em falta.
- `difference` e `sum` usam o número JSON, o que corrige o `1,5` lido como 15 no caminho de produção. `reasoning._number` fica como está, porque mudá-lo alterava o `combined` e a versão do código. O caminho JSON tem uma falha própria: `1.500` em português pode ser lido como 1,5. O pedido manda escrever sem separador de milhares, e o caso entra nos 40 casos com o modelo.
- `same` continua a devolver `yes`/`no`.

**Anterior ou posterior.** Só quando a operação é `earliest` ou `latest` e há duas datas: uma chamada curta, com resposta `earlier` ou `later`, que substitui `direction()`. Tem uma verificação antes da corrida longa (ver Execução).

**Abstenção, dois braços.** Só diferem na resposta final.

- **A1 (só para medir a limpeza):** resposta final com `_GROUNDED` (proíbe abster-se) e `clean_answer`, como hoje.
- **A2 (candidato a produção):** resposta final em JSON `{found, answer}`, o pedido permite e pede a abstenção, `found=false` dá "não encontrado". Sem `_GROUNDED` nem `clean_answer` (cuja regex de prefixo `answer:` é inglesa).

Os critérios 3 e 4 medem o A1; o A2 é medido nos critérios 2 e 7. O critério 1 aplica-se ao A2.

**O que fica em código no caminho de produção:** o protocolo `SEARCH:` / `FINAL:` que o próprio pedido define, a normalização e a procura literal, o tokenizador do FTS5 e as `STOPWORDS` (exceção conhecida: sem elas a pesquisa fica 4 a 7 vezes mais lenta e o "não encontrado" do motor quase não dispara).

## Critérios, fixados antes de medir

| # | Para passar |
| --- | --- |
| 1 | Nenhuma regex ou lista de palavras linguística no caminho de produção, fora das exceções acima |
| 2 | 40 casos inventados (20 PT-PT, 20 EN; 8 com erros ortográficos, 8 com títulos enganadores, 8 sem resposta), escritos antes do código e não usados para afinar pedidos: A2 acerta pelo menos 34, não menos que o motor atual, e abstém-se em pelo menos 6 dos 8 |
| 3 | MuSiQue, 300 perguntas novas: A1 acima do `combined`, McNemar exato p < 0,05 |
| 4 | 2Wiki, 600 novas: A1 contra `combined_guard`, limite inferior a 95% acima de -3 pontos. MuSiQue, 300: diferença observada não abaixo de -3 pontos (o intervalo é reportado) |
| 5 | Nenhuma resposta cortada; maior prompt até 4744 tokens (6144 do motor menos 1400 de resposta) |
| 6 | Segundos medianos de A1 até 20% acima do `combined_guard` |
| 7 | A2, 300 por conjunto: abstém-se em pelo menos 60% com os parágrafos certos retirados da pesquisa, e em no máximo 10% quando foram todos encontrados |

**Força dos critérios no MuSiQue.** Com 300 perguntas (ficam 724 por usar), se o ganho se mantiver igual ao da última validação, o critério 3 passa em cerca de 70% das vezes: pode falhar só por azar. A não inferioridade a -3 pontos não é demonstrável com 300, por isso o critério 4 no MuSiQue é mais fraco do que no 2Wiki. No 2Wiki também é exigente: com 600 e cerca de 10% de perguntas discordantes, o A1 tem de ficar a menos de cerca de 0,5 pontos do `combined_guard`.

**Tamanho no MuSiQue.** Escolheu-se 300 agora, em vez de juntar a validação ao ponto 17, para testar um ponto de cada vez.

**Risco conhecido de não classificar sim/não.** As insistências a mais nas perguntas de sim ou não trazem mais pesquisas e prompts finais maiores. Isso pode fazer falhar o critério 5 (o maior prompt anterior foi 4443, o limite é 4744) e o 6.

## Execução

Antes da corrida longa, por esta ordem:

1. Escrever os 40 casos e registar aqui o seu SHA-256, antes de qualquer código de produção.
2. Testes unitários sem modelo.
3. Ensaio em 2 perguntas de `tune` por conjunto.
4. Verificação da chamada anterior/posterior: perguntas do 2Wiki já usadas em que `direction()` reconheceu uma palavra e a extração gravada tem `earliest`/`latest` com duas datas. Passa com pelo menos 98% de acordo com `direction()`; os desacordos são comparados com a resposta certa e reportados. Se falhar, para-se e decide o utilizador.

Corrida:

| Braço | MuSiQue | 2Wiki |
| --- | --- | --- |
| `combined` | 300 | - |
| `combined_guard` | 300 | 600 |
| A1 | 300 | 600 |
| A2 | 300 | 300 |
| A2 sem os parágrafos certos (filtrados da pesquisa) | 300 | 300 |

- Amostras: as primeiras perguntas depois da posição 700 da ordem estratificada que não aparecem em nenhum ficheiro de resultados. IDs gravados antes de correr. `test` e `tune` ficam de fora. O A2 usa as primeiras 300 de cada amostra.
- Braços na mesma sessão, `num_ctx` 8192. A versão do código dos resultados inclui o módulo novo.
- 1 s entre perguntas, blocos de 100 com 3 minutos antes de cada um, retoma pelo mesmo comando.
- São cerca de 3300 execuções: 10 a 11 horas com as pausas. A corrida só começa com aprovação.
- Sem olhar para resultados parciais para decidir parar.

## Decisão

Os resultados são acrescentados aqui, incluindo os que falhem. O motor não muda e nada é integrado no `main` sem decisão do utilizador.

## Fica ao critério de quem implementa

Texto exato dos pedidos (afinado só em perguntas já usadas e em exemplos próprios), os limites de caracteres e o `num_predict` da extração (acima do maior JSON que o esquema permite, medido).

## Alteração de plano (decidida pelo utilizador depois de aprovar o desenho)

A validação pesada não se corre agora: faz-se uma única vez, no fim de todos os pontos da fase 2, sem gastar antes perguntas inéditas. Cada ponto valida-se com testes unitários, os casos próprios e um ensaio curto em perguntas já usadas. **Os critérios 3 a 7 ficam por medir.**

## Resultados da validação leve (acrescentados depois)

Os 40 casos (`examples/cases40.jsonl`, SHA-256 com fins de linha LF `df7479614d85507db0d9e8d28055b381a2ed993ffc25e4233e1179b4fe494255`) foram escritos antes do código. Foram corridos uma vez, com `analysis/cases40.py`, `num_ctx` 6144.

| | Motor atual | A2 |
| --- | --- | --- |
| Certos, em 40 | 35 | 36 |
| Abstenções certas, em 8 | 8 | 6 |
| Sem resposta ou errados | p06, p07, p11, e11, e14 | p18, e05, e11, e19 |

- O programa deu 33/40 ao motor: não reconheceu duas abstenções por palavras (p17, p20, "Não é possível responder..."). A tabela conta-as como certas, e o programa foi corrigido depois, sem repetir a corrida.
- **Critério 2: cumprido, à justa** (pelo menos 34; não menos que o motor; abstenção em 6 de 8). A diferença de 36 para 35 não distingue os dois, e o motor atual abstém-se melhor.
- p06 e p07: o motor atual lê `7,5` como 75 e `1.500` como 1,5; o A2 acerta os dois.
- e05 e e11, verificados repetindo os dois casos e vendo as saídas do modelo: no e05 a chamada anterior/posterior respondeu `earlier` a "younger". No e11 a falha é outra: a extração pôs o ano em `value` e deixou `date` a `null`, por isso não houve cálculo e a resposta direta errou.
- **Critério 1: cumprido** no A2, com as exceções listadas no desenho (verificado em `test_production_unit.py`).

**Verificação da chamada anterior/posterior: falhou.** 106 de 117 (90,6%; eram precisos 98%). Os 11 desacordos são todos "later" lido como "earlier" ("younger", "died later"). Comparados com a resposta certa (sem modelo, sobre as extrações gravadas): nos 11 desacordos, `direction()` acerta 10 e a chamada 1. Nada foi afinado depois. Se a chamada for afinada, tem de ser em perguntas fora destas 117 (e nunca em `test`), repetindo a verificação uma só vez: afinar e verificar nas mesmas retira-lhe o valor.

**Ensaio em 5 perguntas de `tune` por conjunto** (cerca de 6 minutos; não mede qualidade):

| | MuSiQue: certas / s / maior prompt | 2Wiki: certas / s / maior prompt |
| --- | --- | --- |
| `combined_guard` | 2 / 8,5 / 2123 | 3 / 6,9 / 1968 |
| A1 | 2 / 7,6 / 1653 | 2 / 8,4 / 1947 |
| A2 | 1 / 6,0 / 1653 (0 abstenções) | 3 / 6,6 / 1947 (2 abstenções) |

Sem respostas cortadas.

**Desvios do desenho, descobertos ao implementar:**

- O JSON é `{answer, found}`, por esta ordem. Com `found` primeiro, o modelo escrevia `false` e a resposta certa a seguir, e o A2 abstinha-se nas 10 perguntas do ensaio.
- `value` tem no máximo 30 caracteres, para o maior JSON permitido (cerca de 1345 tokens, só algarismos) caber nos 1400.

## Correção única da chamada anterior/posterior (pedida pelo utilizador)

- A chamada passou a responder `{asks, wanted}`: primeiro uma frase curta sobre o que a pergunta pede. O pedido de extração diz que, só com o ano, `date` leva o ano e `month` e `day` a `null`.
- Experimentada antes em perguntas de `tune` e `fresh` fora das 117: 118 de 134 de acordo com `direction()` (88%). Nos desacordos, o próprio `asks` troca "born later" por "born first".
- **Verificação nas 117, uma vez: falhou outra vez, 106 de 117 (90,6%).** Nos 11 desacordos, `direction()` acerta 11 e a chamada 0. Não houve mais afinação.
- Três frases próprias só com o ano saíram com `date` preenchida. O caso e11 continua errado.
- 40 casos, só o A2, repetidos: 37 certos (falham p18, e11, e19). **Não é uma medição limpa**: e05 e e11 já eram conhecidos quando se fez a correção. O número que vale para o critério 2 é o primeiro (36).
- Ensaio em perguntas de `tune`: o mesmo número de certas que antes, sem respostas cortadas.

Pela condição fixada (passar a verificação), não houve commit nem se avançou para o ponto 17.

## Última tentativa: sem `presence_penalty` (pedida pelo utilizador)

- Hipótese: a chamada herdava `presence_penalty: 1.5` das `OPTIONS` (confirmado), o que podia afastar o modelo de palavras já usadas na pergunta, como "later".
- Com `presence_penalty=0.0`, uma vez nas mesmas 117: **107 de 117 (91,5%), continua a falhar.** A hipótese não explica a falha. Nos 10 desacordos com cálculo possível, `direction()` acerta 9 e a chamada 1.
- A alteração fica (não piorou). O ensaio curto e os 40 casos não foram repetidos depois dela.
- **Decisão do utilizador: aceite como limite conhecido por agora.** Entra na validação final; no 2Wiki é um risco para o critério 4.
- As outras chamadas do caminho de produção continuam com `presence_penalty: 1.5`, como na avaliação; o efeito não foi medido.
