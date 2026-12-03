# Parte C: raciocínio do 4B sobre SQLite FTS5

Aprovado pelo utilizador em 2026-12-03.

## Objetivo

Saber, com dados reais e perguntas não usadas para afinar, **que técnica melhora o raciocínio do `qwen3.5:4b` e quanto custa em tempo**. Tudo local.

**Fora do âmbito:** problemas abertos, textos longos (ponto 11), embeddings para sinónimos, modelo maior que a memória (ponto 14).

**Seria um falhanço:** afinar nas perguntas guardadas; confundir falha de pesquisa com falha de raciocínio; apresentar como ganho uma diferença que é ruído.

## Dados (em `data/`, fora do git)

| Conjunto | Origem | Licença | SHA-256 |
| --- | --- | --- | --- |
| MuSiQue-Ans dev, 2417 perguntas de 2 a 4 saltos | `hf.co/dgslibisey/MuSiQue` | CC BY 4.0 | `15fa6379…abf3b` |
| 2WikiMultihopQA dev, 12 576 perguntas (comparação, datas, relações) | `hf.co/xanhho/2WikiMultihopQA` | Apache-2.0 (indicada na página) | `c0d8b60b…a8d` |

- Um índice FTS5 por conjunto, com os parágrafos de **todas** as perguntas do ficheiro (título + texto).
- Por conjunto: **100 de afinação** e **300 guardadas**, sorteadas com semente fixa e estratificadas por tipo. Cada configuração corre uma só vez nas guardadas, depois de congelada.
- Antes disso: **20 perguntas de afinação** (10 por conjunto) para medir o tempo real.

## Configurações

| Nome | O que muda em relação à base |
| --- | --- |
| `base` | FTS5, 5 parágrafos, sem pensamento, uma chamada |
| `closed` | sem parágrafos (o que o modelo sabe de cor) |
| `oracle`, `oracle_think` | parágrafos certos (teto do 4B, sem e com pensamento) |
| `base_k10` | 10 parágrafos (controlo: ver mais texto já ajuda?) |
| `think` | pensamento ligado |
| `steps` | ciclo: pesquisa → resposta parcial → próxima pesquisa (até 4 saltos) |
| `tools` | o modelo extrai valores, o código compara datas e faz contas |
| `graph` | só 2Wiki: o modelo indica entidade e relações, o código percorre os triplos |
| `verify` | 3 tentativas; o código só aceita respostas presentes nos parágrafos e escolhe a mais votada |

`graph` usa triplos anotados do próprio conjunto: é um **majorante otimista** (como se a extração de relações fosse perfeita), não é comparável com as outras.

No fim: a combinação das técnicas que ganharem na afinação.

## Parâmetros fixos

`temperature 0`, `seed 1`, `presence_penalty 1.5` (o do modelo), `num_ctx 8192`; `num_predict` 200 sem pensamento, 1500 com pensamento (400 nas respostas em JSON). A resposta pedida é curta, para poder ser comparada.

### Alterações feitas na afinação (antes das perguntas guardadas)

Depois da primeira medição em 20 perguntas de afinação:

- **Pensamento com a amostragem do modelo** (`temperature 1`, `top_k 20`, `top_p 0.95`, semente 1): recomendada para o modo de pensamento. Não resolveu os cortes (ver abaixo).
- **Sem a saída "unknown"** nos pedidos: todas as perguntas têm resposta, e o modelo desistia mesmo com os parágrafos certos. A verificação fica a cargo do `verify`.
- **`graph`:** os nomes também se encontram sem iniciais ("Roberto F. Civita").
- **Relatório:** coluna de acertos só nas perguntas em que a pesquisa encontrou todos os parágrafos certos.
- **Orçamento de pensamento: 1500 tokens** (em vez de 4096). O `think` foi cortado em 13 de 20 perguntas; três inspecionadas não estavam em ciclo (1 a 3% de sequências repetidas), apenas hesitavam sem parar. Quando o orçamento acaba, uma segunda chamada sem pensamento recebe o raciocínio feito e responde. A coluna `budget` conta essas perguntas.
- **`tools`:** o pedido explica que a etiqueta é a opção comparada (o filme, não o realizador).
- **Pedido comum:** todas as perguntas têm resposta, pode combinar parágrafos e inferir, e deve parar de deliberar quando tiver uma resposta provável (2 de 3 respostas forçadas eram desistências).
- **`verify`:** sem nenhuma resposta presente nos parágrafos, fica a mais votada em vez de "unknown".
- **`graph`:** três exemplos no pedido (repetia a relação "director" e confundia nacionalidade com país de origem).
- **Coluna `abstain`:** conta também "not mentioned", "does not state", etc.
- **Pausa de 1 s entre perguntas:** o PC desligou-se durante uma corrida longa.

### Decisões antes das 300 perguntas (utilizador, 2026-12-03)

- **Pensamento:** não é medido nas 300; fica o que se mediu nas amostras de 20 (opção C).
- **`combined`:** pesquisa em etapas (até 4 saltos, todos os parágrafos devolvidos), contexto limpo, comparação por código quando há o que comparar e, senão, resposta direta. A coluna de parágrafos certos conta só o que a síntese vê.
- **`tools`:** a direção (mais novo, primeiro…) é decidida por código a partir da pergunta, porque só o pedido não chegou; intervalos como "1959-2004" separados por código.
- **Nas 300:** `base`, `closed`, `oracle`, `steps`, `tools`, `combined` nos dois conjuntos; `base_k10` só no MuSiQue; `graph` só no 2Wiki; sem `verify`, `think` e `oracle_think`.
- **Registos:** cada linha guarda os parágrafos encontrados e as respostas em bruto.
- **Relatório:** acertos nas perguntas em que **todas** as configurações com pesquisa encontraram tudo; comparação também com `steps`.
- **Proteção da gráfica:** 1 s entre perguntas e 180 s antes de cada bloco de configuração.

## Medidas

- Certo exato (EM) e F1 por palavras, com as respostas alternativas aceites.
- Fração dos parágrafos certos encontrados (separa pesquisa de raciocínio).
- Tempo por pergunta (mediana, p95), tokens, respostas cortadas (contam como erro).
- Comparação com a `base` pergunta a pergunta: teste de McNemar exato.
- Resultados em `data/results/*.jsonl`, uma linha por (configuração, pergunta): o que já está feito não se repete.

"Nível de um modelo gigante": o teto local, e ao lado resultados publicados de modelos grandes, marcados como não comparáveis diretamente (outra pesquisa, outras amostras).

## Código

- `cortex/fts.py`: arquivo FTS5 (construir, pesquisar, saltar termos frequentes).
- `cortex/reasoning.py`: as configurações.
- `eval_reasoning.py`: dados, divisões, métricas, execução e relatório.
- `test_reasoning_unit.py`: testes sem modelo.

**Fase 2, só depois dos resultados:** levar as técnicas vencedoras para `engine.py`/`intelligence.py` sobre o `cortex/fts.py` e retirar o armazenamento antigo.
