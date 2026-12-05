# Tunings finais e validação pesada: plano (ponto 21)

Escrito em 2026-12-05, antes de medir os tunings. **Por aprovar.** Os critérios ficam fixados na aprovação.

## Objetivo

Fechar o sistema com a RAM estável e o máximo de velocidade sem perder qualidade, e validá-lo uma única vez, a pesado, antes de decidir o modo por omissão, a integração e a publicação.

Ordem: RAM, velocidade, correções pequenas, congelar, validação pesada. Mostram-se resultados antes de cada passo seguinte.

## O que já se viu (leitura de registos e código, sem corridas novas)

| O quê | Facto |
| --- | --- |
| Crescimento da RAM (4,6 para 12 GB) | O `llama-server` guarda uma cache de prompts até **8192 MiB** (valor por omissão de `--cache-ram`); os registos chegam a 8191 MiB, com cerca de 100 a 120 MiB por prompt. **Causa provável, por confirmar** |
| `OLLAMA_NUM_PARALLEL=1` | O servidor já corre com `-np 1`: sem efeito esperado |
| `OLLAMA_FLASH_ATTENTION=1` | Já corre com `--flash-attn auto` |
| `OLLAMA_MAX_LOADED_MODELS=1` | Só há um modelo em uso: sem efeito esperado |
| `OLLAMA_KV_CACHE_TYPE=q8_0` | A cache KV são 192 MiB: poupa cerca de 96 MiB |
| Onde está o tempo das perguntas factuais | `combined_guard` anterior: cerca de 5300 tokens lidos e 147 escritos por pergunta. A 811 e 66 tokens/s (registos, com outros pedidos à mistura) são cerca de 6,5 s a ler e 2 s a escrever. Gerar mais depressa só toca em cerca de um quarto |
| `IQ4_XS` | 2,48 GB contra 2,74 GB do `Q4_K_M` da mesma fonte: cerca de 10 % menos. Ganho esperado pequeno (da ordem de 3 % numa pergunta factual) |
| *Speculative decoding* | O `llama-server` incluído tem variantes sem modelo rascunho (`ngram-*`). "Mesma qualidade" não se presume: mede-se. O modelo é híbrido/recorrente e o servidor usa *checkpoints*, que custam RAM |

## Abordagens

**RAM:** (1) limitar a cache de prompts e os *checkpoints* por variável de ambiente, mantendo o Ollama (**recomendada**); (2) trocar o Ollama por um `llama-server` próprio (backend novo, só se a 1 falhar); (3) reiniciar o modelo de vez em quando (remendo, último recurso).

**Velocidade:** (1) `ngram-*`, sem descargas nem VRAM (**recomendada, primeiro**); (2) quantização `IQ4_XS` (descarga de 2,48 GB para um ganho estimado pequeno); (3) rascunho `qwen3.5:0.8b-q8_0` (1,0 GB, mais VRAM e RAM, provavelmente um backend novo). As 2 e 3 só se a 1 não chegar e com OK à descarga.

## Passo 1: RAM

Instância temporária do Ollama noutra porta, com as variáveis só nesse processo (as definições do sistema não mudam). Primeiro confirmar no registo que `LLAMA_ARG_CACHE_RAM` chega ao `llama-server`; se não chegar, medir com o `llama-server` à mão. Condições, cada uma com o modelo acabado de carregar e a mesma sequência de pelo menos 150 chamadas (com e sem `format=schema`): por omissão; cache 0; cache 512 MiB; a melhor das duas com menos *checkpoints*. Bytes privados e conjunto de trabalho amostrados a cada chamada. Modelo `qwen3.5:4b-text`.

| # | Passa com |
| --- | --- |
| R1 | Bytes privados do `llama-server` até 5 GB depois das 150 chamadas |
| R2 | Crescimento entre a chamada 50 e a 150 até 300 MB |
| R3 | Tempo mediano por pergunta não pior em mais de 5 % que por omissão |
| R4 | Respostas iguais às de por omissão, à mesma sequência, a temperatura 0 |

Adotar exige depois uma variável de ambiente do utilizador e reiniciar o Ollama: **pergunta à parte**, com os resultados.

## Passo 2: velocidade

Primeiro medir, por chamada, quanto é leitura e quanto é geração, em cada via (factual e criativa). Depois `ngram-simple` e `ngram-mod`.

| # | Passa com |
| --- | --- |
| V1 | Tempo total mediano pelo menos 10 % melhor numa via, e a outra não pior em mais de 3 % |
| V2 | Saídas iguais token a token a temperatura 0 em 40 pedidos fixos, com esquema incluído. Se diferirem: nos 40 casos não menos certas, e as mesmas vias nos 47 casos do router |
| V3 | Memória privada e VRAM não mais que 300 MB acima do passo 1 |
| V4 | Se exigir um backend fora do Ollama: pelo menos 25 % numa via, senão fica de fora |

## Passo 3: o que está em aberto

| Assunto | Proposta antes de congelar |
| --- | --- |
| `ask_routed` não repete a pesquisa com a própria pergunta | **Corrigir** em `engine.py`, como no `ask` |
| Linhas longas de `--load` e `/learn` cortadas em silêncio | **Corrigir**: avisar ao carregar (não muda o que se guarda) |
| Emoji e escritas raras contra a estimativa de tokens | **Medir já**; corrigir `ingest.py` só se passar 4744 |
| "Wen is ... delivered?" lido como sim/não | Só medir (corrigir mexe em `reasoning.py`) |
| Router manda consultas simples para a via profunda | Só medir (custa tempo, não respostas) |
| Efeito do recurso do `ask` no MuSiQue e 2Wiki | Só medir: contar quantas vezes dispara |
| Invenções com excertos sem a resposta; entidade presente, facto ausente | Só medir |
| Abstenção a mais em multi-salto que não é comparação | Só medir |
| Repetição degenerada, preâmbulos, quadras longas, erros criativos | Só medir |

Correções: testes unitários todos, 40 casos com pelo menos 38 certas e abstenção em 7 de 8 (hoje 39 e 7).

Depois disto o código, o modelo e as definições ficam **congelados**.

## Passo 4: validação pesada, uma vez

`num_ctx` 6144, medida pelo motor (`ask`, o de hoje, contra `ask_routed`, o candidato), sobre cópias temporárias das bases. `eval_reasoning.run` não serve: usa 8192. 1 s entre perguntas, 3 min entre blocos de 100, resultados retomáveis. Nada se afina depois de ver resultados; o que falhar é reportado como falhado.

**Perguntas inéditas:** posições depois da 700 da ordem fixa que nenhum ficheiro de resultados menciona. A divisão `test` não se toca. Há 1024 de MuSiQue e 11 476 de 2Wiki. Proposta: **600 MuSiQue e 400 2Wiki** (como na validação do travão), IDs escritos uma vez e com sha256. Os casos inventados novos são escritos antes de correr.

| # | O quê | Passa com |
| --- | --- | --- |
| P1 | Precisão (EM), `ask_routed` contra `ask`, em cada conjunto | limite inferior a 95 % da diferença acima de −3 pontos |
| P2 | Tamanho dos pedidos | maior até 4744 tokens; 0 respostas cortadas |
| P3 | Latência mediana, `ask_routed` | não pior que `ask` em mais de 10 % |
| P4 | Abstenção, base de cerca de 9M tokens, 100 perguntas, parágrafos certos **escondidos** (`ask_routed`) | abstém-se em pelo menos 70 % |
| P5 | As mesmas 100 com os parágrafos **presentes** | abstém-se em no máximo 40 % |
| P6 | RAM ao longo de toda a corrida | dentro de R1 e R2 |
| P7 | 40 consultas simples novas, várias línguas | no máximo 25 % para a via profunda; no máximo 2 abertas marcadas como sim/não |
| P8 | 30 casos novos de entidade presente e facto ausente | só reportado (limite conhecido) |
| P9 | 30 pedidos criativos novos, 2 sementes | 0 em língua errada e 0 repetições degeneradas; preâmbulos, forma e erros por 100 palavras só reportados |
| P10 | PDF e DOCX reais do utilizador (pelo menos 5 e 3), 15 perguntas | excerto certo entre os lidos em pelo menos 12; 0 falhas do programa; o que não se lê é anunciado |
| P11 | Cliente compatível com a API OpenAI (SDK `openai`, já instalado) | listar, com e sem streaming |
| P12 | Instalação limpa (clone local, ambiente novo, indexar, CLI e página) | menos de 5 min, sem contar descargas do modelo. É uma simulação, não um utilizador externo |

P4 e P5 foram fixados conhecendo o ensaio de 16 perguntas do ponto 19 (13 e 5 de 16).

Também se reporta, sem limiar: acerto quando responde, quantas vezes o recurso do `ask` dispara e quantas abstenções vêm de uma conta com valor em falta.

Tempo estimado de modelo: cerca de 7 h para P1 a P6, 1 h para o resto. Em duas noites.

## Fecho

Apresentar, sem executar: modo por omissão; `qwen3.5:4b-text` por omissão (acrescenta um passo à instalação); integração no `main`; `README.md`; push e repositório público.

## Resultados dos passos 1 a 3 (2026-12-05, plano aprovado)

Ollama 0.40.21, `qwen3.5:4b-text`, RX 6650 XT. `analysis/tuning_check.py`: instância temporária do Ollama noutra porta, 229 chamadas por condição (65 com esquema): 24 perguntas já usadas (metade `ask`, metade `ask_routed`) e 6 pedidos criativos. Uma corrida por condição, 3 min de arrefecimento entre elas.

### RAM

| Condição | Privados (MB): chamada 50 / 150 / fim | Conjunto de trabalho, pico | Mediana factual | Igual à origem |
| --- | --- | --- | --- | --- |
| Por omissão | 7242 / 11735 / 11894 | 8512 | 9,69 s | |
| `LLAMA_ARG_CACHE_RAM=0` | 3703 / 3660 / 3660 | 2888 | 9,21 s | 229 de 229 |
| `LLAMA_ARG_CACHE_RAM=512` | 4224 / 4090 / 4182 | 3576 | 9,35 s | 229 de 229 |
| Cache 0 e `LLAMA_ARG_CTX_CHECKPOINTS=4` | 3701 / 3658 / 3659 | 2889 | 9,12 s | 229 de 229 |

- **Causa confirmada:** a cache de prompts. R1 a R4 passam nas três condições. VRAM igual (cerca de 3070 MB).
- A variável chega ao `llama-server` através do Ollama. Limitar os *checkpoints* não acrescenta nada.
- **Adotado** (decisão do utilizador): `LLAMA_ARG_CACHE_RAM=0` como variável do utilizador, Ollama reiniciado e confirmado no registo ("prompt cache is disabled"). Documentado no `README.md`.

### Velocidade

Tempo de modelo, com a cache a 0: factual, 145 s a ler (61 %) e 90 s a escrever; criativa, 0,7 s a ler e 11,8 s a escrever.

| Condição | Factual (total / a escrever) | Criativa (a escrever) | Privados | Igual |
| --- | --- | --- | --- | --- |
| Sem *speculative* | 239,2 / 89,8 s | 11,8 s | 3660 MB | |
| `ngram-simple` | 241,7 / 91,9 s | 11,9 s | 3766 MB | 229 de 229 |
| `ngram-mod` | 247,4 / 97,7 s | 11,8 s | 3801 MB | 229 de 229 |

**V1 falha nas duas: não se adota.** O `ngram-simple` chegou a ter 54 % dos rascunhos aceites sem ganhar tempo; a explicação provável (não medida) é o custo de repor o estado num modelo recorrente. Pela mesma razão e pelo ganho estimado, `IQ4_XS` e o rascunho de 0,8B não foram descarregados nem medidos.

### Correções

- `ask_routed` passa a pesquisar com a própria pergunta quando uma sub-pesquisa não encontra nada (a mesma função do `ask`).
- A linha de comandos avisa quando uma linha de `--load` ou `/learn` passa o tamanho de um bloco.
- Testes unitários: 6 de 6. `cases40` pela via com router, com o `qwen3.5:4b` (não o só de texto das medições acima) e cache 0: 39 certas, abstenção em 7 de 8. **Passa.** `reasoning.py` e `fts.py` sem alterações (versão `fc4596beb5`).

### Dois problemas novos, por decidir antes de congelar

**1. Um pedido que não cabe faz falhar a pergunta.** Este Ollama responde com erro 400 a um prompt maior que `num_ctx` (os desenhos anteriores diziam que cortava em silêncio). Com 5 linhas de `--load` muito longas, `ask` e `ask_routed` levantam a exceção, e a linha de comandos termina. O servidor devolve 502 e liberta a fila (lido no código, não exercitado). Proposta: o motor apanhar o erro e responder que o texto não cabe (`engine.py`, sem mudar a versão da avaliação). Em qualquer caso, o script da validação pesada tem de apanhar o erro em cada pergunta e contá-lo como falha de P2, para uma pergunta não parar a corrida.

**Ainda por decidir antes de congelar:**

- **Modelo da validação:** `qwen3.5:4b-text` (RAM medida aqui) ou `qwen3.5:4b` (o dos 40 casos).
- **Versão do Ollama:** registar `ollama --version` no início e no fim de cada bloco, e não atualizar a meio.
- **Cache de prompts na corrida:** variável permanente, ou o script arranca a sua instância (como `tuning_check.py`). Num caso e noutro, o Ollama do sistema sem modelo carregado.
- **Velocidade, opções 2 e 3:** `IQ4_XS` (2,48 GB): cerca de 3 % esperados no factual; na via criativa, quase toda a escrever, cerca de 10 % menos bytes pode aproximar-se do limiar V1. Rascunho de 0,8B (1,0 GB): ganho improvável, pelo que se viu com `ngram`. Em ambos, repetir os 40 casos e os 47 do router.

**2. A estimativa de tokens falha em algumas escritas.** Pior pedido de 20 blocos (extrapolado de 4; `docs_check.py prompt` confirma os três regimes). Acima de **6144** a pergunta falha (emoji, etíope); entre **4744 e 6144** a resposta da extração pode sair cortada (símbolos matemáticos, tibetano):

| Texto | Hoje | Com cada byte não ASCII a valer meio token |
| --- | --- | --- |
| PT / EN | 3328 / 2518 | 3018 / 2518 |
| Chinês | 2648 | 1908 |
| Tabela de números | 4293 | 4188 |
| Tailandês / birmanês | 1128 / 2628 | 768 / 1848 |
| Tibetano | **4948** | 3428 |
| Etíope | **6508** | 4528 |
| Símbolos matemáticos | **5988** | 4433 |
| Emoji | **7918** | **4908** |

A regra nova (não adotada) corrige quase tudo, mas encurta os blocos em chinês, tailandês e birmanês em cerca de um terço, e os de português em cerca de 10 %. Os textos de ensaio são repetitivos e artificiais.

## Decisões e correção do erro de contexto (2026-12-05)

**Decisões do utilizador:** corrigir o motor; `LLAMA_ARG_CACHE_RAM=0` permanente; validar com `qwen3.5:4b-text`; manter a estimativa de tokens como limite conhecido; não descarregar `IQ4_XS` nem o rascunho de 0,8B.

**O `qwen3.5:4b-text` não recusava: cortava em silêncio.** Com 7000 e 14000 palavras ficaram 3074 tokens (metade da janela), sem erro, e o início do pedido perdia-se. O `qwen3.5:4b` recusava. O problema 1 acima só existia, portanto, no segundo; no primeiro era pior.

- O motor pede ao Ollama que recuse (`truncate: false`) em todos os pedidos de conversa. O cliente Python não tem essa opção: é acrescentada num método privado do cliente (`ollama` 0.6.3), e `test_engine_unit.py` falha se uma versão nova o mudar.
- O motor responde "The text is too long for the model: nothing was answered." quando o Ollama recusa; os outros erros continuam a subir.
- Verificado com o `qwen3.5:4b-text` real: `ask`, `ask_routed` (pergunta enorme incluída), servidor (com e sem streaming) e linha de comandos.
- As medições de RAM e velocidade não são afetadas: o maior pedido teve 2653 tokens.
- A avaliação (`eval_reasoning.py`) não passa pelo motor: com um modelo só de texto continua a cortar em silêncio.

## Como correr a validação pesada

`analysis/final_validation.py`, retomável (o mesmo comando continua). Perguntas inéditas escritas uma vez em `results/final/`; casos novos em `examples/final_*.jsonl`, escritos antes de qualquer corrida (sha256 `ece9a0df251f`, `9e65b19ca29c`, `e8e3db6cf0b9`).

```
python -X utf8 analysis/final_validation.py run --data <pasta data> --docs <pasta dos documentos> --questions <perguntas.jsonl>
python -X utf8 analysis/final_validation.py report --data <pasta data>
```

- Perguntas sobre os documentos, uma por linha: `{"question": "...", "file": "pasta/nome.pdf", "contains": "texto que o excerto tem de ter"}`. `file` é o caminho dentro da pasta de `--docs`, com `/`; `contains` é opcional.
- `--install` junta o P12 (clone e ambiente novos; descarrega os pacotes outra vez). **Não é o caminho do `README.md`:** usa o `qwen3.5:4b-text`, que o `README` não ensina a criar. Instala a versão mais recente do `ollama` para Python, e o passo "engine test" é a verificação dessa versão.
- Antes de correr: Ollama com a cache a 0 e sem outro modelo carregado, mais nada a usar o Ollama, código em commit. O script impede a suspensão do computador enquanto corre.
- "Wen is ... delivered?": o P7 mede só a marca de sim/não do router; a resposta do `ask` a essa forma não é medida de novo numa amostra maior.
- Desligar a atualização automática do Ollama entre as duas noites (definição do utilizador); o relatório assinala versões misturadas.
- O P3 está em risco: no ensaio, em 4 perguntas já usadas, `ask_routed` levou 9,7 contra 7,4 s e 11,2 contra 5,3 s (indicativo).
- Controlo antes de congelar, com `qwen3.5:4b-text` e o código final: 40 casos pela via com router, 39 certas e abstenção em 7 de 8. **Passa.** Um pedido de 5812 tokens com resposta de até 1400 é aceite com `truncate: false`: a opção só recusa pelo tamanho do pedido.
- Ensaiado com `--smoke` (perguntas já usadas) em todos os blocos menos o `install`, que **não foi exercitado**. O ensaio apanhou e corrigiu um erro do próprio script.

## Resultados da validação pesada (2026-12-05)

Commit `e8c7d86`, Ollama 0.40.21, `qwen3.5:4b-text`, `num_ctx` 6144, das 17:05 às 21:26. `ask` é o de hoje, `ask_routed` o candidato.

### Desvios ao plano

- **Sem pausas** entre perguntas nem arrefecimento entre blocos (decisão do utilizador; um invólucro não versionado pôs `PAUSE_S` e `COOLDOWN_S` a 0).
- **Blocos por outra ordem:** os curtos primeiro, depois a base de cerca de 9M tokens, o principal no fim.
- **O 2Wiki do bloco principal não correu** (400 perguntas). O utilizador decidiu parar no fim do MuSiQue **depois de ver os resultados parciais** às 18:34 (107 perguntas; P3 e P7 já falhavam).
- A corrida foi reiniciada duas vezes (para tirar a hora de paragem e para parar no fim do MuSiQue), retomando as linhas guardadas: 1200 linhas no bloco principal, sem repetidas.
- **P10 com documentos inventados** (12 gerados para este ensaio e 8 pequenos que já existiam), não documentos reais; paginação simples, sem colunas nem digitalizações.
- Uma só noite, não duas. O P12 correu à parte, depois.

### O que passou e o que falhou

| # | Resultado | Valores |
| --- | --- | --- |
| P1 | **Falha** (MuSiQue); 2Wiki não corrido | certas (EM) em 600: `ask` 165, `ask_routed` 121; +14/−58, −7,3 pontos, limite inferior −10,0, McNemar p < 0,0001 |
| P2 | **Falha** | maior pedido 3670 tokens, 0 «texto demasiado longo», 0 erros; uma resposta do modelo bateu no limite de tokens de saída (não é o pedido que não cabe) em 1 pergunta de 600 no `ask` e em 2 no `ask_routed` |
| P3 | **Falha** | mediana 8,3 s no `ask`, 11,8 s no `ask_routed` (+42 %) |
| P4 | Passa, à justa | parágrafos escondidos: abstém-se em 71 de 100 (mínimo 70) |
| P5 | Passa | parágrafos presentes: abstém-se em 25 de 100 (máximo 40); 35 certas |
| P6 | Passa (só com o bloco do MuSiQue) | privados do `llama-server`, o mesmo processo toda a corrida (registo do Ollama): pico 3831 MB; últimas 50 menos primeiras 50, +105 MB |
| P7 | **Falha** | 12 de 40 consultas simples para a via profunda (máximo 10); 0 abertas marcadas como sim/não |
| P8 | Só reportado | facto ausente: abstém-se `ask` em 11 de 30, `ask_routed` em 30 de 30 |
| P9 | Passa (aceite pelo utilizador) | 60 textos: 0 em língua errada, 0 repetições degeneradas ou cortes. Casos duvidosos, aceites pelo utilizador: `w27 1` repete «panini caldi» três vezes numa lista (o caso mais perto de repetição) e `w02 2` responde a uma quadra com sete estrofes |
| P10 | Passa (com o desvio acima) | excerto certo entre os lidos em 14 de 15, nos dois modos; 0 erros |
| P11 | Passa | listar, com e sem streaming, nos dois modelos |
| P12 | Passa (corrido depois, ver abaixo) | 41,4 s, 0 passos falhados |

Sem limiar, no MuSiQue: `ask` respondeu a 504 e acertou 32,7 % dessas; `ask_routed` respondeu a 361 e acertou 33,5 %. O `ask_routed` mandou 585 de 600 pela via profunda e absteve-se 58 vezes por uma conta com um valor em falta. O recurso de pesquisa disparou uma vez em cada.

**P9, só reportado:** quadras com os 4 versos pedidos em 12 de 14 (as duas falhas são o mesmo pedido, «para o aniversario da minha avó»); preâmbulos em 7 textos; os pedidos em português saem muitas vezes em português do Brasil. Os erros por 100 palavras **não foram contados**. Exemplos vistos: palavras que não existem (polaco, francês), um erro de ortografia em inglês («eightth»), construção errada em neerlandês, e uma história inventada apresentada como conhecida (juros compostos).

### Leitura

- **O `ask_routed` não passa a modo por omissão.** Falha P1, P3 e P7: a abster-se mais, não acertou mais quando responde (diferença de 0,8 pontos, não testada) e perdeu respostas certas. Fica experimental (`--router`), como o `README.md` já diz.
- A vantagem dele é a abstenção quando o facto falta (P8).
- O P2 também falha no `ask`, o modo atual: 1 pergunta em 600 com uma resposta cortada. Fica como limite conhecido: nada se afina depois de ver resultados.

### Decisões de fecho (utilizador)

- `ask` e `qwen3.5:4b` continuam por omissão; `--router` fica experimental.
- P9 aceite como passado.
- `README.md` diz que a validação correu em `qwen3.5:4b-text`.
- Integrar no `main`, sem push. Antes de tornar público, ensaiar a instalação limpa (P12).

### P12 (depois do fecho)

Clone local do commit `2613e16`, ambiente novo, pacotes descarregados sem cache, com o `qwen3.5:4b` (o que o `README.md` manda instalar, e não o `-text` do resto da validação), já presente. Clone, ambiente, instalação, indexar e perguntar pela linha de comandos (resposta certa), página web e `test_engine_unit.py`: todos bem, 41,4 s até à página.

À parte, num ambiente novo com o pacote `ollama` 0.6.5: `test_engine_unit.py` passa e, com o `qwen3.5:4b` real, `ask` e `ask_routed` respondem «text is too long» a um pedido demasiado grande. O `git clone` a partir do GitHub não foi ensaiado.

## Limites conhecidos

- P1 com 600 e 400 perguntas distingue diferenças de cerca de 3 pontos, não menores.
- Os erros criativos contados por um modelo não substituem a leitura do utilizador.
- MuSiQue e 2Wiki são em inglês: as outras línguas só são medidas nos casos inventados.
