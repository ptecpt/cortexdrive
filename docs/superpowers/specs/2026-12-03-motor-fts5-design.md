# Motor sobre SQLite FTS5 (fase 2 da Parte C)

Aprovado pelo utilizador em 2026-12-03.

## Intenção

O motor passa a usar o que foi medido na [Parte C](../../parte-c-resultados.md): arquivo `cortex/fts.py` e o modo `combined`. O armazenamento próprio sai. Corrige-se o `tools` nas comparações entre realizadores (31% contra 57% da `base`).

**Não é objetivo:** esquecimento, sono, pesquisa semântica, respostas noutras línguas, afinar pedidos.
**Seria um falhanço:** o motor responder de forma diferente do que foi medido; apresentar a correção como ganho com base nas perguntas que a revelaram.

## Abordagens

1. **Substituir o motor e apagar o antigo** (escolhida). Um só caminho; perde-se sono e esquecimento.
2. Portar o esquecimento para o FTS5. Mais trabalho; heurística que pode apagar factos válidos.
3. Manter os dois armazenamentos. Menos risco; não limpa nada.

## Desenho

- `CortexEngine(path, model)`: `build_knowledge(textos)` (substitui tudo), `learn(texto)` (grava logo), `ask(pergunta)` devolve resposta, fontes, tempo e número de chamadas. `ask` substitui `ask` e `ask_iterative`.
- `ask` chama `reasoning.combined`. Arquivo vazio ou pesquisa sem nada para a pergunta: "not found", sem chamar o modelo. Fora disso os pedidos ficam iguais aos medidos, e por isso **o motor pode inventar** quando o facto não existe (o README avisa).
- `tools`: sem nada que o código consiga calcular, faz uma resposta direta com os mesmos parágrafos (o que o `combined` já faz).
- Saem: `storage.py`, `intelligence.py`, `MathCompass` (ficam `normalize_text` e `STOPWORDS`), `benchmark.py`, `eval_part_a.py`, `eval_scale.py` e os testes do armazenamento antigo. Dependências `numpy` e `xxhash` saem. Ficam no histórico do git.
- `cli.py`: perguntar e `/learn`; opção para carregar um ficheiro de factos, um por linha.
- Não se apaga nenhuma base de dados existente em disco.

## Medição da correção

`tools` e `base` nas posições 401 a 700 de cada conjunto (nunca usadas), com o código congelado. As 300 anteriores já serviram para encontrar o erro.

## Por conta de quem implementa

Nomes internos, formato da CLI, organização dos testes.
