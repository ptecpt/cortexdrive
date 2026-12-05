# Produto público: desenho (ponto 20)

Escrito em 2026-12-05, antes de implementar. Os critérios abaixo ficam fixados antes de medir a implementação.

## Objetivo

Quem chega ao repositório indexa uma pasta de documentos e pergunta pela linha de comandos, pelo browser ou por um cliente da API da OpenAI, e vê de que ficheiro e secção ou página veio o que foi lido. Sem VRAM a mais, sem chamadas a mais ao modelo e sem nada específico de uma língua.

**Fora deste ponto:** publicar ou enviar o repositório, OCR, autenticação, CORS, carregar ficheiros pelo browser, tokens por segundo na página, vigiar a pasta em contínuo, histórico de conversa.

**O que seria um fracasso:** apagar factos ou documentos por engano; uma página web aberta no browser conseguir ler os documentos; citações apresentadas como prova da resposta.

## O que se mediu antes

`qwen3.5:4b`, `num_ctx` 6144. Ensaio curto, com um corpus inventado de 24 blocos em PT e EN.

| O quê | Resultado |
| --- | --- |
| Bloco certo em 1.º na pesquisa, com e sem o título da secção no texto | 24 de 24 contra 3 de 24 (o corpo não repetia o nome: favorece o título) |
| Excertos lidos por pergunta | 5 a 8 |
| Excerto que contém a resposta à letra | falha quando o modelo reescreve uma data: não serve para filtrar citações |
| Caracteres por token em prosa EN e PT do repositório | 3,9 e 3,2 |
| Memória privada do Python com o motor | 42 MB; com `fastapi` e `uvicorn` 50 MB; `http.server` não acrescenta |
| Memória privada ao importar `pypdf` | 512 MB; com `OPENBLAS_NUM_THREADS=1`, 31 MB |
| PDF de 300 páginas gerado para o ensaio | 0,7 s, acentos certos |

## Abordagens

| | Escolha | Posto de parte |
| --- | --- | --- |
| Metadados | Módulo novo com tabelas próprias na mesma base | Colunas novas em `fts.py`: muda a versão do código da avaliação |
| Servidor | `http.server` | FastAPI e uvicorn: duas dependências para dois caminhos |
| DOCX | `zipfile` e `xml.etree` | `python-docx` |
| PDF | `pypdf` (BSD) | `pymupdf` (AGPL, num repositório Apache) |
| Interface | Um ficheiro HTML servido pela API (pedido do utilizador) | Só clientes externos |

## Desenho

### 1. Ingestão (`cortex/ingest.py`, novo)

`python cli.py --index <pasta>` indexa `.md`, `.txt`, `.docx` e `.pdf`, com subpastas.

- Tabelas novas: ficheiro (caminho relativo, SHA-256), bloco (ID no arquivo, ficheiro, local) e a pasta indexada. `fts.py` não se edita.
- Só se reindexa o ficheiro cujo conteúdo mudou; o que foi apagado sai; os factos de `--load` e `/learn` ficam.
- Cada ficheiro é uma transação. Um ficheiro que não se consegue ler, ou um PDF sem texto, é anunciado e a versão anterior fica.
- Proteções: uma base só serve uma pasta; se a pasta não existir ou aparecer vazia, nada é apagado; pastas e ficheiros começados por ponto e ligações para fora da pasta são ignorados; ficheiros com mais de 20 MB (também depois de descomprimidos, no DOCX) são ignorados e anunciados.
- O bloco no arquivo e a sua linha de metadados entram e saem na mesma transação, para um facto novo de `/learn` (que reaproveita IDs) nunca herdar uma citação antiga.
- `build_knowledge` (e `--load --replace`) apaga estas tabelas antes de reconstruir o arquivo.

**Blocos.** Primeira linha de contexto (`nome do ficheiro > título > subtítulo`), depois o texto. Parágrafos juntos até ao limite; um parágrafo maior é cortado no fim de frase, num espaço ou, sem espaços, à força.

Limite: **190 tokens estimados** por bloco, contexto incluído (no máximo 50). A estimativa não chama o modelo nem depende da língua: letras e espaços contam os bytes UTF-8 a dividir por 3, e cada algarismo ou sinal conta 1. A razão: a via profunda junta até 20 blocos, e a extração precisa de 1400 tokens de resposta dentro dos 6144, por isso o pedido não pode passar de **4744**. Medido com o pedido de extração real e 20 blocos no limite:

| Texto | Tokens do pedido | Bytes por bloco |
| --- | --- | --- |
| Prosa PT | 3167 | 464 |
| Prosa EN | 2740 | 457 |
| Chinês | 2777 | 570 |
| Tabela de números | 4370 | 242 |

Contar só bytes não chegava: com a tabela de números o pedido passava o limite.

- Markdown: títulos `#` fora de blocos de código; o cabeçalho YAML não é indexado.
- DOCX: parágrafos e tabelas (células juntas com ` | `); o nível do título vem do estilo, pelo nome interno, que não depende da língua do Word.
- PDF: por página; `pypdf` só é importado aqui, com um fio de cálculo.
- TXT e Markdown em UTF-8.

### 2. Citações

`notas/a.md § Projeto > Orçamento`, `relatorio.pdf p. 12`. `CortexResponse` ganha `citations`, paralela a `sources` (vazia para factos sem ficheiro); `sources` não muda. Mostram-se todos os excertos lidos; os que contêm a resposta à letra vêm primeiro (cada excerto muda de posição junto com a sua citação). Na linha de comandos e na página chamam-se **excertos lidos**, não provas.

### 3. API (`server.py`, novo)

`python server.py [--db …] [--port 8710]`, só em `127.0.0.1`.

- `GET /v1/models`: `cortexdrive` (`ask`, como hoje) e `cortexdrive-router` (`ask_routed`).
- `POST /v1/chat/completions`, com e sem `stream`. Só a última mensagem do utilizador conta. `temperature` e afins são ignorados.
- Streaming real só na via criativa; as outras respostas vão num único pedaço.
- O texto da resposta termina com as citações, para qualquer cliente as mostrar. Um campo extra `cortex` leva resposta, via, segundos, chamadas e os excertos.
- Um pedido de cada vez ao motor (fila), com uma ligação à base por pedido; a leitura e a escrita no socket têm tempo limite, para um cliente parado não prender o motor.
- Segurança: recusa um `Host` que não seja o local, um `Origin` que não seja `http://127.0.0.1:<porta>` nem `http://localhost:<porta>`, um corpo que não seja `application/json` ou maior que 1 MB. Sem CORS.

**Limite conhecido:** clientes que correm dentro de uma página de outra origem (ou num contentor) são recusados.

### 4. Página (`cortex/web.html`, um ficheiro)

Servida em `/`. Sem bibliotecas e sem pedidos a outros servidores.

- Caixa de pergunta, escolha do modo (normal, por omissão; router), resposta, via, segundos, chamadas, e os excertos lidos que se abrem ao clicar.
- Texto dos documentos e das respostas só por `textContent`, nunca como HTML.
- Textos da interface em inglês (decisão do utilizador depois de ver a página; o desenho aprovado tinha inglês e português).
- Marca PTec: azul `#004aad` (escuro `#00357a`, claro `#5dade2`), fundo `#f6f6f6`, cartões brancos, rodapé escuro `#292727`, letra Oxanium SemiBold embutida na página (licença OFL: o texto completo vai com o repositório, com o aviso "Copyright 2019 The Oxanium Project Authors").
- Rodapé: "created with love by PTec".
- No topo, "CortexDrive" como marca principal e por baixo, em pequeno, "by" e o logótipo da PTec (SVG). O logótipo entrou por decisão do utilizador na aprovação (a proposta era deixá-lo de fora). O `NOTICE` diz que o nome e o logótipo são marca e não vão na licença Apache.

### 5. README e dependências

README com instalação em três passos, `--index`, servidor, exemplos em PT e EN e limitações. `requirements.txt` ganha `pypdf`. Os perfis de hardware e os números só entram se já estiverem medidos nos pontos anteriores.

## Limites conhecidos

- **Pode inventar**, com citações ao lado. No modo normal não se abstém.
- A pesquisa é por palavras: um nome mal escrito na pergunta não é encontrado.
- Linhas de `--load` e factos de `/learn` não são cortados: o corte silencioso do ponto 19 continua possível aí.
- Os blocos são curtos (cerca de 80 palavras em PT): um facto e o seu assunto podem ficar separados, e há menos contexto por excerto.
- A estimativa de tokens foi medida em quatro tipos de texto; outro (emoji, escritas raras) pode passar o limite.
- PDF digitalizados, colunas e tabelas de PDF saem mal ou vazios.

## Critérios de passagem

Corpus e perguntas inventados, escritos antes do código: `examples/docs_cases.jsonl`, gerado e medido por `analysis/docs_check.py` (pelo menos 25 ficheiros dos quatro formatos; 40 perguntas PT-PT e EN, com gralhas fora dos nomes). Cada caso lista à partida as formas aceites da resposta (data em ISO e por extenso, número com e sem unidade), e regista-se o sha256 do ficheiro.

| # | Critério | Passa com |
| --- | --- | --- |
| 1 | Testes unitários, os existentes e os novos | todos |
| 2 | Incremental: mudar 1 ficheiro, apagar 1, juntar 1 | só esses mexem; os outros mantêm os IDs; os factos de `/learn` ficam; repetir sem mudanças reindexa 0 |
| 3 | Pesquisa nas 40 perguntas | bloco certo nos 5 primeiros em pelo menos 36, todos com o ficheiro e a secção ou página certos |
| 4 | 20 dessas perguntas com o modelo, via `ask` | pelo menos 16 certas, com o excerto certo citado |
| 5 | Pior pedido: 20 blocos no limite (prosa PT e EN, chinês sem espaços, tabela de números), cortados pelo código final, no pedido de extração | no máximo 4744 tokens, contados pelo Ollama |
| 6 | 500 ficheiros Markdown | indexar em menos de 30 s; repetir em menos de 3 s; processo até 200 MB privados com um PDF incluído |
| 7 | API: testes próprios, e o cliente `openai` quando instalado | listar modelos, com e sem streaming; primeiro texto criativo em menos de 1 s; até 50 ms acima da chamada direta |
| 8 | Servidor depois de 10 pedidos | até 100 MB privados; `pypdf` não carregado |
| 9 | Segurança | `Host` e `Origin` alheios 403; corpo que não é JSON 415; corpo grande 413; ouve só em `127.0.0.1` |
| 10 | Página, no browser | perguntar, ver resposta, via, tempo e excertos; texto criativo a chegar aos poucos; `<script>` num documento aparece como texto; nenhum pedido externo; usável a 375 px; rodapé presente |
| 11 | Linha de comandos | `--index` e depois uma pergunta mostram a citação |
| 12 | Sem alterações | `reasoning.py`, `fts.py`, os pedidos ao modelo de `ask`, `num_ctx`; dependências: só `pypdf` |

Validação leve: uns 5 minutos de modelo, com 1 s entre perguntas.

**Ficam para a validação pesada no fim:** um utilizador externo instalar de raiz e indexar em menos de 5 minutos; PDF e DOCX reais; clientes reais (Open WebUI, Continue, Obsidian); outras línguas; invenções sobre documentos sem a resposta.

## Resultados (validação leve)

Corpus de 28 ficheiros (64 blocos) e 40 perguntas escritos antes do código (sha256 `5faf3e107fe4` e `7382bf71fc22`). O código não foi ajustado depois de ver as respostas; acrescentou-se só o aviso descrito abaixo.

| # | Critério | Resultado | |
| --- | --- | --- | --- |
| 1 | Testes unitários | 6 de 6 ficheiros, com o cliente `openai` | passa |
| 2 | Incremental | em `test_ingest_unit.py` | passa |
| 3 | Pesquisa (40) | 40, com a citação certa | passa |
| 4 | Com o modelo, `ask` (20) | 16 certas e citadas (mínimo 16); mediana 3,9 s | passa, no limite |
| 5 | Pior pedido | PT 3225, EN 2570, chinês 2677, tabela 4317 tokens | passa |
| 6 | 500 ficheiros e 1 PDF | 5,6 s; repetir 0,17 s; 62 MB privados | passa |
| 7 | API | mediana +1 ms, máximo +28 ms; primeiro texto criativo 0,38 a 0,41 s | passa |
| 8 | Servidor | 44 MB privados; nem `pypdf` nem `numpy` carregados | passa |
| 9 | Segurança | em `test_server_unit.py`; ouve só em `127.0.0.1` | passa |
| 10 | Página | ver abaixo | passa |
| 11 | Linha de comandos | citações com ficheiro e secção | passa |
| 12 | Sem alterações | `reasoning.py`, `fts.py`, `production.py`, `router.py` iguais | passa |

- **Critério 3:** o corpus é pequeno e inventado, e os nomes estão nas perguntas: não diz como se porta numa pasta grande.
- **Critério 10:** no browser, em PC e a 375 px: resposta, tempo e excertos; texto criativo em 82 atualizações a partir de 0,41 s; `<script>` e `<img>` de um documento aparecem como texto; nenhum pedido a outros servidores; rodapé presente.
- **Defeito de `ask`, anterior a este ponto, visível em português:** nas 4 falhas, 2 são "Wen is project X delivered?" (respondeu "No") e 2 são perguntas em português em que o planeador traduziu as pesquisas para inglês, não encontrou nada e **inventou uma resposta sem ter lido nenhum excerto** ("12" meses em vez de 18; "120.000" em vez de 812). As mesmas 20 pelo router: 17 certas, e as 3 que falham respondem "não encontrado" (informativo, não era critério).
- **Acrescentado por isso:** a linha de comandos, a página e a API avisam quando uma resposta não leu nenhum excerto. `ask` não mudou.

**Ficam para a validação pesada no fim:** o que está nos critérios, o defeito acima numa amostra maior, e a correção dele (pesquisar com a pergunta original ou abster-se sem excertos muda o que `ask` faz: decisão do utilizador).

## Correção depois da validação (decisão do utilizador)

O defeito acima foi corrigido em `ask`, o que revê o critério 12: uma sub-pesquisa que não encontra nada é substituída pela pesquisa da própria pergunta, e se nada for lido a resposta é "não encontrado". `reasoning.py` não mudou, por isso a avaliação continua comparável.

- As mesmas 20 perguntas: 18 certas e citadas (antes 16), as 2 em português incluídas. É indicativo: a correção foi feita a olhar para elas. Ficam as 2 "Wen …".
- 3 perguntas sem resposta nos documentos: o modelo disse, por palavras suas, que não há informação. Continua a poder inventar quando lê excertos.
- **Para a validação pesada:** o efeito do recurso no MuSiQue e 2Wiki através do motor, e invenções com excertos lidos sem a resposta.
