# Pesquisa híbrida: desenho curto (medição de recuperação)

Escrito em 2026-12-04, antes de haver resultados.

## Intenção

No MuSiQue a pesquisa é um travão ([parte C](../../parte-c-resultados.md)). Saber se juntar embeddings locais ao FTS5 faz o motor encontrar mais vezes **todos** os parágrafos certos. Nas 100 perguntas de afinação, 83 dos 120 parágrafos em falta são encontrados pelo FTS5 quando recebe a subpergunta certa: o ganho possível dos embeddings é limitado, e o planeador é o passo seguinte seja qual for o resultado.

## Fora do âmbito

Alterar `cortex/` ou o `main`, correr o `qwen3.5:4b`, usar as perguntas de teste ou `fresh`.

## Abordagens

1. Só lexical (`porter` + título com peso 3): sem modelo novo, ganho quase nulo nas subperguntas do modelo. Fica como controlo.
2. **FTS5 + vetores com RRF (escolhida):** um modelo pequeno no Ollama, sem bibliotecas novas.
3. Reordenador (*cross-encoder*): mais pesado e exige dependências novas. Posta de lado.

## Medição (`analysis/hybrid_retrieval.py`)

- Modelo: `nomic-embed-text`, com os prefixos `search_document:` e `search_query:`. Cosseno exato em `numpy`.
- Fusão: top 50 lexical + top 50 vetorial, RRF `1/(60+posição)`, devolve 5.
- Variantes principais: **A** FTS5 atual; **B** `porter` + título ×3; **C** B + vetores.
- Exploratórias (não decidem nada): só vetores; A + vetores.
- Consultas:
  - **principal:** as subperguntas que o `combined` já fez (linhas `SEARCH:` guardadas, versão `4a3d890a53`);
  - piso: a pergunta inteira;
  - teto (só MuSiQue): as subperguntas anotadas, com as respostas intermédias certas.
- Dados lidos de `C:/cortexdrive/data` sem escrever na base; índices lexicais em memória.
- Autoverificação: A, com as subperguntas guardadas, tem de reproduzir pergunta a pergunta os parágrafos da corrida original.

## Critério para avançar para o modelo

Nas subperguntas guardadas, top 5, MuSiQue:

- C com pelo menos **8 perguntas a mais** com todos os parágrafos do que o melhor de A e B;
- McNemar exato emparelhado contra esse controlo com **p < 0,05**;
- no 2Wiki, C não fica abaixo desse mesmo tipo de controlo.

## Limite

Repetir subperguntas guardadas é um primeiro filtro: com outros resultados, o modelo faria outras perguntas.

## Se avançar (não faz parte desta medição)

Vetores `float32` numa tabela da mesma base, preenchida por `build` e `add`; `FtsArchive.search` faz a fusão; `steps`/`combined` não mudam; a verificação "not found" de `ask` continua só lexical. Mudar `fts.py` muda o `code_version()`, por isso as comparações com resultados antigos têm de fixar a versão.

## Resultado (acrescentado depois da medição)

**O critério não foi cumprido: a híbrida não avança.** Perguntas com todos os parágrafos certos, em 100 de afinação, subperguntas guardadas, top 5:

| Variante | MuSiQue | 2Wiki |
| --- | --- | --- |
| A: FTS5 atual | 36 | 76 |
| B: `porter` + título | 34 | 78 |
| C: B + vetores (RRF) | 34 | 84 |
| só vetores (exploratória) | 26 | 84 |
| A + vetores (exploratória) | 32 | 82 |

- MuSiQue, C contra A: +4/-6, p=0,754. Eram precisas pelo menos 44 perguntas.
- 2Wiki, C contra B: +7/-1, p=0,070; contra A: +9/-1, p=0,021. Não decide, o critério era no MuSiQue.
- MuSiQue com a pergunta inteira, top 5: A 12, B 15, C 19. Subperguntas anotadas: A 75, B 76, C 79. Top 10 nas subperguntas guardadas: A 40, C 42. São leituras descritivas, sem teste.
- Custos medidos: modelo 0,31 GiB de VRAM; indexação 273 s (MuSiQue, lotes de 64) e 734 s (2Wiki, lotes de 256), sem contar pausas; vetores 65 e 174 MB; por consulta 12 ms de embedding mais 2 a 6 ms de cosseno. Um parágrafo do 2Wiki excedeu a janela do modelo e foi cortado. A coexistência com o `qwen3.5:4b` carregado não foi medida.

Resultados pergunta a pergunta: `data/results/hybrid_tune.jsonl`. Passo seguinte: o planeador (`_PLAN` e `_hops`).
