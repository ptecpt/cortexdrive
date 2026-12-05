# Eficiência em hardware fraco e estilo: desenho (ponto 18)

Escrito em 2026-12-05, antes de implementar, e aprovado no mesmo dia (com a opção de variante, a variante só de texto e a descarga do modelo 2B). A opção de variante falhou o critério 8 e **foi retirada do código**. Os critérios abaixo ficam fixados antes de medir.

## Objetivo

Escrita sem erros gramaticais nem palavras inventadas, em qualquer língua, com o máximo de tokens/s e o mínimo de RAM e VRAM. Nada específico de uma língua no código nem no prompt. Fora deste ponto: sandbox e escala (19), ingestão e interface (20), as vias factuais.

## O que se mediu antes

`qwen3.5:4b` (Q4_K_M), Ollama 0.40.19, RX 6650 XT, `num_ctx` 6144. Ensaios curtos.

### Amostragem da via criativa

A via criativa não usa as `OPTIONS` de `reasoning.py`, mas o modelo traz `presence_penalty 1.5`, `temperature 1`, `top_k 20`, `top_p 0.95` no Modelfile, e corria com isso. O fabricante recomenda, sem pensamento, `temperature 0.7`, `top_p 0.8`, `top_k 20` e mantém `presence_penalty 1.5`.

10 pedidos (4 PT, 4 EN, 1 ES, 1 FR), 2 sementes, protocolo e regra de decisão escritos antes. Erros contados só pelo assistente, sobre saídas sem etiqueta mas **não de facto às cegas** (o número de cada saída permitia deduzir a condição): palavra inexistente, concordância ou gramática, palavra de outra língua.

| Condição | temperature / top_p | presence_penalty | Erros / palavras | Por 100 palavras |
| --- | --- | --- | --- | --- |
| A (hoje) | 1 / 0,95 | 1,5 | 14 / 1565 | 0,89 |
| B | 1 / 0,95 | 0 | 17 / 1770 | 0,96 |
| C (fabricante) | 0,7 / 0,8 | 1,5 | 16 / 1615 | 0,99 |
| D | 0,7 / 0,8 | 0 | 5 / 1597 | 0,31 |

- O `presence_penalty` **sozinho não é a causa** (B não melhora), nem a temperatura sozinha (C). Só a combinação D baixou os erros: em português de 1,83 para 0,58 por 100 palavras.
- Nenhuma saída na língua errada, em repetição ou cortada. As quadras pedidas saíram com 4 versos nas quatro condições.
- Limite: são poucos erros, com um só avaliador. É um indício, que o critério 2 volta a testar em pedidos novos.

### Prompt criativo

Com D, o prompt genérico `Do what the user asks, and nothing more. Always write in the same language and regional variant as the user's request.` passou a regra escrita antes (0 língua errada e até 0,61 erros por 100 palavras): 7 erros em 1433 palavras, 0,49. Em detalhe:

- 0 saídas na língua errada; inglês, espanhol e francês sem erros;
- desapareceram os preâmbulos e as referências a Portugal não pedidas que o prompt atual provoca (um mercado em inglês com preços gritados em português, um comboio em espanhol por Portugal);
- o português **deriva para o Brasil** ("você", "umidade", "ozônio") e teve mais erros (7 em 597 palavras, 1,17 por 100, contra 0,58). Um pedido curto não diz ao modelo qual é a variante.

Esta passagem foi pontuada sem etiquetas escondidas, ao contrário da primeira, por isso a comparação 0,58 contra 1,17 é só indicativa. "Poema curto" continua a dar 12 a 16 versos.

### Velocidade e memória

| O quê | Valor |
| --- | --- |
| Geração | 70 a 74 tokens/s, igual com qualquer amostragem |
| Mudar a amostragem entre pedidos | não recarrega o modelo |
| VRAM dedicada do processo, modelo carregado | 3,9 GB (`ollama ps` diz 3,3 GB) |
| Pesos de texto: GPU / CPU | 2515 / 497 MiB |
| Cache KV (f16, 6144) e estado recorrente | 192 e 50 MiB |
| Codificador de imagem, que o CortexDrive não usa | 644 MiB de pesos e 223 MiB de cálculo na GPU |
| RAM do processo | conjunto de trabalho 6,7 GB, bytes privados 12 GB (máquina de 16 GB); não decompostos |
| Prompt de sistema de 224 tokens, com um pedido diferente de cada vez | 265 a 273 ms de leitura sempre; só um pedido igual ao anterior baixa para 58 ms |

Correções à proposta da nota 18:

- Flash attention já está em `auto`.
- Os "cerca de 0 ms depois da primeira chamada" das âncoras de estilo não se verificam com o `qwen3.5`: o prompt é lido de novo quando o pedido muda (cerca de 0,2 s por cada 220 tokens).
- A cache KV são 192 MiB porque só 8 camadas a usam: `q8_0` pouparia cerca de 96 MiB (menos de 3 %). Não compensa mexer nas definições do sistema.
- O ganho grande de VRAM está no codificador de imagem (cerca de 870 MiB, estimado pelos registos, por confirmar).

## Abordagens para a qualidade

1. **Só amostragem e prompt genérico** (recomendada): poucas linhas, zero latência, zero memória.
2. **Tabela de estilo no SQLite por (idioma, estilo):** exigiria saber o idioma e o estilo do pedido. Sem listas de palavras, é mais uma chamada ao modelo (cerca de 200 ms) ou mudar o router, mais a leitura das âncoras em cada pedido, mais exemplos a escrever e manter por língua. Não se faz enquanto a abordagem 1 não for medida e dada por insuficiente.
3. **Segunda passagem de revisão:** duplica o tempo. Posta de parte.

## Desenho

- `router.creative` passa `temperature 0.7`, `top_p 0.8`, `top_k 20`, `presence_penalty 0.0`.
- `_CREATIVE` passa a ser um prompt genérico, sem nomear línguas. O texto final é o da secção "Correção antes do commit".
- **Variante regional:** aprovada como opção livre, falhou o critério 8 e foi retirada (ver Resultados). Sem ela, a variante pede-se no próprio pedido; isto não foi medido.
- `CREATIVE_TOKENS` fica em 800: um limite menor cortaria texto a meio.
- `analysis/efficiency_check.py` (novo): corre os pedidos criativos e imprime tempo até ao primeiro texto, total, tokens/s e as saídas.
- `reasoning.py`, `fts.py`, `num_ctx` e `ask` não mudam. As vias factuais continuam com a amostragem de hoje.

Fora: backend `llama-server` com *speculative decoding* (obriga a reescrever `LLM` em `reasoning.py`).

## Pedem autorização à parte

| O quê | Custo | Ganho esperado |
| --- | --- | --- |
| Variante do modelo só de texto (`ollama create` local, sem descarga) | alguns minutos; o modelo original fica | cerca de 870 MiB de VRAM |
| Perfil Ultra-Leve: descarregar `qwen3.5:2b-q4_K_M` | 1,9 GB | por medir |
| Perfil Ultra-Leve: descarregar `qwen3.5:0.8b-q8_0` | 1,0 GB | por medir |

A variante só de texto tem de repetir `TEMPLATE`, `RENDERER qwen3.5`, `PARSER qwen3.5` e os parâmetros do modelo atual; se o Ollama não o aceitar a partir do ficheiro de pesos, `think=False` e o formato de conversa podem mudar.

Os modelos `qwen3.5` são a mesma família do atual; a nota 18 sugeria outras, mais antigas. Nada passa a ser usado por omissão sem decisão do utilizador.

## Critérios de passagem

`examples/creative_cases.jsonl`: 12 pedidos novos (PT-PT, EN e outras línguas, alguns com gralhas), escritos antes de correr; não se afina neles. Hoje contra o novo, 2 sementes. "Novo" é a amostragem D com o prompt genérico e sem variante. Cada saída leva um código aleatório, com a chave num ficheiro à parte que só se abre depois de pontuar.

| # | Critério | Passa com |
| --- | --- | --- |
| 1 | Testes unitários, os existentes e os novos | todos |
| 2 | Erros por 100 palavras nos 12 pedidos novos | pelo menos 30 % abaixo de hoje; português não pior |
| 3 | Língua errada, repetição degenerada, corte nos 800 tokens | 0 |
| 4 | Preâmbulos a comentar a língua ou o pedido | 0 |
| 5 | Quadras pedidas com 4 versos | todas menos uma, no máximo |
| 6 | Quadra com o router incluído, medianas | primeiro texto até 0,5 s; total até 3 s; pelo menos 65 tokens/s |
| 7 | `ask` sem router | igual ao de hoje |
| 8 | Se a variante for aprovada: pedidos em português com `pt-PT`, e em inglês com a opção ligada | pelo menos 5 de 6 pedidos em português sem formas brasileiras claras; todos os pedidos em inglês saem em inglês; 0 saídas que tragam sem pedir o país ou a língua da variante |
| 9 | Se o modelo só de texto for aprovado | VRAM pelo menos 600 MiB abaixo; conjunto de trabalho e bytes privados medidos antes e depois; `think=False` continua sem pensamento e as respostas a temperatura 0 em 5 pedidos são iguais; mesmas respostas do router no conjunto à parte; 40 casos com pelo menos 36 certas; tokens/s não pior em mais de 5 % |
| 10 | Se os modelos pequenos forem aprovados | números de RAM, VRAM e tokens/s documentados; um perfil só é recomendado com router certo em 17 de 20, 40 casos com 32 certas e 0 língua errada |

Ensaio de cerca de 5 minutos, 1 s entre perguntas.

**Ficam para a validação pesada no fim:** qualidade da escrita com avaliador humano e mais pedidos; precisão multi-salto de modelos mais pequenos em MuSiQue e 2Wiki.

## Limites conhecidos

- A amostragem reduz os erros, não os elimina: um modelo de 4B continua a errar em poesia.
- Os pedidos de comprimento vago ("curto") não são respeitados com rigor.
- Os erros são contados só pelo assistente (um modelo) e não substituem a leitura do utilizador.

## Resultados (validação leve)

Os 12 pedidos de `examples/creative_cases.jsonl` foram escritos antes de correr e o prompt e a amostragem não mudaram depois. Hoje e novo foram pontuados com códigos aleatórios e a chave fechada, só pelo assistente.

| # | Critério | Resultado | |
| --- | --- | --- | --- |
| 1 | Testes unitários | 4 de 4 ficheiros | passa |
| 2 | Erros por 100 palavras | de 1,03 (28 / 2725) para 0,37 (9 / 2441); português de 1,54 para 0,45; inglês 0 e 0 | passa |
| 3 | Língua errada, repetição, corte | 1 de 24: um pedido em inglês saiu em polaco; 0 cortes | **falha** |
| 4 | Preâmbulos | 2 de 24 (hoje eram 5) | **falha** |
| 5 | Quadras com 4 versos | 4 de 6; as 2 do mesmo pedido saíram com 13 e 16 versos (hoje 9 e 18) | **falha** |
| 6 | Quadra com router: primeiro texto / total / tokens por segundo | 0,40 s / 0,96 s / 74 | passa |
| 7 | `ask` sem router | igual (testes) | passa |
| 8 | `--variant pt-PT` | os 4 pedidos em inglês saíram em português, nas 2 sementes; uma história pôs Lisboa sem ser pedido | **falha** |
| 9 | Modelo só de texto | ver abaixo | passa |
| 10 | Modelo 2B | números abaixo; **não é recomendado** | medido |

- **Critério 3:** "writ a paragraf about a rainy morning in a small town" saiu em polaco numa das duas sementes ("paragraf" é uma palavra polaca). É uma **regressão** deste ponto: o prompt do ponto 17 dizia "an English request gets English" para evitar isto, e o prompt genérico retirou a frase. A troca a decidir na validação pesada: menos erros (0,37 contra 1,03) contra 1 língua errada em 24.
- **Critério 8:** qualquer menção a `pt-PT` no prompt puxa a resposta para português. Experimentadas depois, em pedidos já usados, três outras formulações (todas falharam igual) e uma chamada extra para detetar a língua (cerca de 150 ms, 8 a 15 erros em 34): nenhuma serve. A opção foi retirada do código.

### Modelo só de texto (`qwen3.5:4b` sem o codificador de imagem)

Criado localmente, a partir do mesmo ficheiro de pesos, com um Modelfile de `FROM`, `TEMPLATE {{ .Prompt }}`, `RENDERER qwen3.5`, `PARSER qwen3.5` e os quatro parâmetros do original.

| | `qwen3.5:4b` | só texto |
| --- | --- | --- |
| VRAM, acabado de carregar | 3852 MB | 2980 MB (872 a menos) |
| Conjunto de trabalho | 2813 MB | 2809 MB |
| Bytes privados | 4601 MB | 3537 MB (1064 a menos) |
| Tokens/s | 75 | 76 |
| Router no conjunto à parte: via / sim ou não | 19 / 18 de 20 | iguais, letra a letra |
| 5 pedidos a temperatura 0 | | respostas idênticas, sem pensamento |
| 40 casos pelo caminho com router | 37 (ponto 17) | 37, abstenção 6 de 8 |

**Em aberto: a RAM.** Os bytes privados passaram de 4,6 GB, acabado de carregar, para 12 GB depois de muitos pedidos, numa máquina de 16 GB. A causa não foi medida. Hipótese a verificar: os *context checkpoints* do servidor (cerca de 50 MiB cada, até 32, vistos nos registos). Mexer nisso passa por definições do Ollama.

Para recriar a variante só de texto: guardar a saída de `ollama show qwen3.5:4b --modelfile`, apagar a segunda linha `FROM` (o codificador de imagem) e correr `ollama create qwen3.5:4b-text -f <ficheiro>`.

### `qwen3.5:2b-q4_K_M` (perfil Ultra-Leve)

| VRAM | Conjunto de trabalho | Privados | Tokens/s | Router (20) | 40 casos |
| --- | --- | --- | --- | --- | --- |
| 2334 MB | 1431 MB | 2940 MB | 146 | via certa em 5 | 4, abstenção 0 de 8 |

É duas vezes mais rápido, mas com este prompt o router manda quase tudo para a via criativa, e as perguntas sobre a base são respondidas de memória, com factos inventados. Nos pedidos criativos, uma quadra chegou a 62 versos e houve 1 corte. Não há perfil Ultra-Leve a recomendar. O router não foi afinado para o 2B, e o 0.8B não foi descarregado.

### Perfil Equilibrado

`qwen3.5:4b` só de texto, `num_ctx` 6144: cerca de 3,0 GB de VRAM e 75 tokens/s. Não é usado por omissão; usa-se com `cli.py --model`.

**Ficam para a validação pesada no fim:** língua errada em pedidos com gralhas; preâmbulos; respeito pela forma pedida; qualidade com avaliador humano; precisão multi-salto do modelo só de texto em MuSiQue e 2Wiki.

### Correção antes do commit (língua errada)

A pedido do utilizador, para fechar a regressão do critério 3. A parte "and regional variant" do prompt medido acima era a causa. O prompt final é a frase genérica do ponto 17, sem o exemplo em inglês nem a variante europeia:

`Do what the user asks, and nothing more. Always write in the same language as the user's request.`

Uma primeira tentativa (acrescentar "even when it has spelling mistakes") piorou: respostas em neerlandês, alemão e espanhol a pedidos em inglês.

Com o prompt final, nos mesmos pedidos (já não são novos): o caso do polaco saiu em inglês nas sementes 1 a 6, e os 12 pedidos saíram na língua certa nas 2 sementes (24 de 24); 76 tokens/s, primeiro texto 0,13 s.

**Mas apareceu uma repetição degenerada**: 1 de 24 ("faz me uma quadra sobre o meu gato dorminhoco") acabou em "não, não, não..." até ao corte nos 800 tokens. O critério 3 continua a **falhar**, agora por repetição. Preâmbulos: 3 de 24. Quadras com 4 versos: 4 de 6. A contagem de erros por 100 palavras (critério 2) **não foi refeita** com este prompt.

