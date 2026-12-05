# Router cognitivo e via rápida: desenho (ponto 17)

Escrito em 2026-12-04, antes de implementar. Os critérios abaixo ficam fixados antes de medir.

## Objetivo

Responder a pedidos criativos e a perguntas simples sem passar pelo ciclo multi-salto, sem listas de palavras: o modelo já carregado escolhe a via. A pergunta de sim ou não é classificada na mesma chamada. Fora deste ponto: âncoras de estilo e perfis de hardware (ponto 18), sandbox e escala (ponto 19), ingestão e interface (ponto 20), pesquisa (`cortex/fts.py`).

## O que se mediu antes

Ensaios curtos com o `qwen3.5:4b` no Ollama 0.40.19 (RX 6650 XT), poucas chamadas cada.

| O quê | Resultado |
| --- | --- |
| Mudar `num_ctx` entre pedidos, em qualquer sentido | cerca de 6 s de recarga; com o mesmo valor, 70 ms |
| Router de 1 letra (cerca de 110 tokens de entrada) | 165 ms; 215 ms depois de outro prompt |
| Router em JSON `{route, yes_no}` | cerca de 550 ms |
| Resposta criativa com streaming | primeiro token 0,12 s; 74 a 179 tokens em 1,2 a 2,7 s |
| Pergunta simples, base de 6 factos: via rápida / `production` / `combined_guard` | 0,54 s e 1 chamada / 3,3 a 4,5 s e 5 a 7 / 2,5 a 3,5 s e 5 a 8 |
| Via rápida em 20 perguntas multi-salto já usadas | MuSiQue: respondeu a 9 sem escalar, 1 certa; 2Wiki: 12, 7 certas |
| Router em perguntas já usadas, conforme o prompt | mandou 0 a 7 de 20 do MuSiQue para a via criativa |

Consequências:

- `num_ctx` fica em 6144 (`engine.NUM_CTX`) em todas as chamadas, incluindo o router e a via criativa.
- A escalada da via rápida não protege contra um erro do router. O que protege é a precisão do router, por isso tem critérios próprios.
- O atalho "base vazia ou pesquisa sem resultados vai para a via criativa", da proposta, não se faz: uma pergunta factual seria respondida de memória. O router corre sempre.

## Abordagens

Escolhidas pelo utilizador:

1. **Via profunda: `production.answer`** (e não `combined_guard`). O sim ou não do router entra no travão sem editar `reasoning.py`. Custo conhecido: nos 40 casos, 36 certas contra 35, mas abstenção correta em 6 de 8 contra 8 de 8.
2. **Com via rápida** (e não só criativa e profunda): menos segundos nas perguntas simples, com o risco medido acima.
3. **Router opcional** (e não ligado por omissão): o motor não muda até à validação pesada.

O router responde com uma letra de texto livre. O esquema JSON foi posto de parte pelo custo (550 ms contra 165 ms).

## Desenho

### Router (`cortex/router.py`, novo)

Uma chamada, `num_predict=1`, `think=False`, `temperature=0`, sem `presence_penalty`:

| Letra | Via | Sim ou não |
| --- | --- | --- |
| C | criativa ou direta | não |
| F | factual rápida | não |
| Y | factual rápida | sim |
| P | profunda | não |
| S | profunda | sim |

Qualquer outra saída vale P sem sim ou não: a via mais cautelosa.

### Via criativa (C)

Sem pesquisa. Uma chamada com streaming, que responde na língua do pedido (em português, na variante europeia), com a amostragem do próprio modelo e `num_predict` limitado. Cada pedaço de texto é entregue a quem chamou assim que chega.

### Via rápida (F, Y)

Uma pesquisa com a pergunta e uma chamada com o prompt final de `production` (resposta e `found`). Escala para a via profunda quando `found` é falso ou quando, numa pergunta que não é de sim ou não, a resposta não está escrita nos parágrafos (`production.written`).

### Via profunda (P, S)

`production.answer`, com um parâmetro novo `yes_no`. Quando é verdadeiro, o travão aceita o `FINAL` sem exigir que o texto esteja nos parágrafos: o texto do `FINAL` só serve para parar, e a resposta é calculada depois. Não precisa de lista de palavras.

### Abstenção

Nas vias F e P, base vazia ou pesquisa sem resultados dão `NOT_FOUND` sem mais chamadas, como hoje. Quando o modelo diz que não encontrou, a resposta é `NOT_FOUND`.

### Motor e CLI

- Método novo `CortexEngine.ask_routed(pergunta, on_text=None)`. `ask` não muda.
- `CortexResponse` ganha `route`, vazio em `ask`.
- `cli.py --router` usa o método novo e mostra o texto criativo à medida que chega, e a via no rodapé.
- `reasoning.py` e `fts.py` não se editam.

### Limites conhecidos

- Um pedido de texto sobre factos da base ("escreve um resumo sobre X") pode ir para a via criativa e inventar.
- Uma pergunta aberta classificada como sim ou não perde o travão e faz menos pesquisas.
- Uma pergunta multi-salto enviada para a via rápida pode dar uma entidade intermédia como resposta.
- O Ollama corta em silêncio um pedido maior que `num_ctx`.

## Critérios de passagem

Prompt do router afinado num conjunto à parte, de 20 casos, e em perguntas já usadas. `examples/router_cases.jsonl` (47 casos PT-PT e EN, com erros ortográficos) foi escrito antes de experimentar qualquer prompt: mede-se uma vez, com o prompt fechado, e não se afina nele.

| # | Critério | Passa com |
| --- | --- | --- |
| 1 | Testes unitários, os existentes e os novos | todos |
| 2 | Via certa (C, F ou P) nos 47 casos | pelo menos 42 |
| 3 | Sim ou não certo nos 47 casos | pelo menos 43 |
| 4 | Perguntas factuais (34) enviadas para a via criativa | 0 |
| 5 | Perguntas multi-salto (18) enviadas para a via rápida | no máximo 2 |
| 6 | Latência mediana do router | até 250 ms |
| 7 | Quadra em PT-PT e EN (3 + 3), medianas com o router incluído | primeiro texto antes de 0,5 s; total até 3 s |
| 8 | Os 40 casos de `examples/cases40.jsonl` pelo caminho com router | pelo menos 36 certas e abstenção correta em 6 de 8 |
| 9 | 20 perguntas já usadas de cada conjunto multi-salto, só o router | 0 para a via criativa; no máximo 4 de 40 para a rápida |
| 10 | `ask` sem router | igual ao de hoje |

Os limiares dos critérios 5, 6, 7 e 9 foram escolhidos já conhecendo os ensaios acima. O ensaio em perguntas já usadas fica em cerca de 5 minutos, com 1 s de pausa entre perguntas. Um critério que falhe é reportado como falhado.

**Ficam para a validação pesada no fim:** regressão do caminho com router no MuSiQue e 2Wiki; precisão do router em perguntas inéditas, em particular perguntas abertas marcadas como sim ou não (o sentido arriscado); precisão da via rápida em perguntas simples sobre uma base grande. A qualidade do PT-PT criativo mede-se no ponto 18.

## Resultados (validação leve)

Medido depois de fechar o prompt do router no conjunto à parte (via certa 19/20, sim ou não 18/20). Os 47 casos correram uma única vez.

O prompt foi afinado só no conjunto à parte e nas perguntas multi-salto usadas. Duas das 47 frases ("Quem escreveu o poema Os Lusíadas?" e "Portugal faz fronteira com França?") já tinham passado pelo ensaio inicial de latência, com um prompt anterior. Os 47 e os 40 casos correram antes da correção do prompt criativo, que não os altera: os 47 só chamam o router e nenhum dos 40 foi para a via criativa.

| # | Critério | Resultado | |
| --- | --- | --- | --- |
| 1 | Testes unitários | 4 de 4 ficheiros | passa |
| 2 | Via certa nos 47 | 45 (mínimo 42) | passa |
| 3 | Sim ou não nos 47 | 40 (mínimo 43) | **falha** |
| 4 | Factuais para a criativa | 0 de 34 | passa |
| 5 | Multi-salto para a rápida | 1 de 18 (máximo 2) | passa |
| 6 | Latência mediana do router | 214 ms | passa |
| 7 | Quadra: primeiro texto / total, medianas | 0,42 s / 1,09 s | passa |
| 8 | 40 casos pelo caminho com router | 37 certas, abstenção 6 de 8 | passa |
| 9 | 40 perguntas multi-salto usadas | 0 para a criativa, 0 para a rápida | passa |
| 10 | `ask` sem router | igual (testes) | passa |

- **Critério 3:** dos 7 erros, 6 são perguntas profundas de sim ou não marcadas como abertas (uma delas também foi para a via rápida): o travão fica ligado e custa pesquisas a mais. O sétimo é o contrário, uma pergunta de hora marcada como sim ou não, na via rápida: aí a resposta deixa de ter de estar escrita nos excertos. O prompt não foi ajustado depois de ver os 47.
- **Defeito encontrado no critério 7 e corrigido:** o primeiro prompt criativo respondia em português a pedidos em inglês. Depois da correção, os 3 pedidos em inglês e os 3 em português saíram na língua certa, e o critério 7 foi medido de novo.
- **Fora dos critérios:** o português criativo é fraco (erros de concordância, palavras inventadas) e um pedido de quadra deu um poema longo (3,2 s). Fica para o ponto 18.
