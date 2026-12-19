# Agent Orchestration System

## 1. Objetivo do projeto

Construir um **sistema multiagente** com um agente supervisor que delega tarefas a agentes especializados, usa *tool calling*, mantém **memória persistente** e **escala para um humano** quando não deve decidir sozinho. O projeto serve para praticar e mostrar no portfólio o tipo de sistema autônomo que times de engenharia estão colocando em produção hoje, indo além das demos de agente único.

Três capacidades são o centro do projeto:

- **Delegação:** um supervisor decide qual agente trabalha em cada parte do pedido.
- **Memória real:** estado das execuções em PostgreSQL e memória semântica de longo prazo em ChromaDB.
- **Escalonamento humano (human-in-the-loop):** o sistema pausa, pergunta a uma pessoa e retoma a execução do ponto onde parou.

**Prioridade:** tudo rodando localmente, com Docker Compose, sem custo. O LLM roda no Ollama, em CPU, com modelos pequenos. Nada de API paga e nada instalado no host (Python, Node etc. rodam só em containers).

**Não é objetivo:** competir com modelos grandes em qualidade de resposta. O valor está na arquitetura, nos limites claros entre os componentes e na confiabilidade do fluxo (pausar, retomar, não perder estado).

## 2. Restrições do ambiente

- PC sem GPU dedicada (Intel iGPU), 14 GB de RAM, cerca de 5 GB livres. Inferência só em CPU.
- Portanto: modelos de 1 a 4 bilhões de parâmetros quantizados, um modelo carregado por vez, respostas lentas (segundos por passo, não milissegundos).
- Modelo inicial (decisão do dono): **`qwen3:4b-instruct-2507-q4_K_M`** (cerca de 2,6 GB) para todos os agentes. Ele tem suporte a tool calling no Ollama. Se a memória ou a velocidade não permitirem, o dono decide se desce para `qwen3:1.7b`; a troca nunca é feita em silêncio.
- O modelo de **cada agente fica em configuração** (`config/agents.yaml`), nunca no código. Trocar por outro modelo do Ollama, Claude ou OpenAI deve exigir só mudar a configuração e fornecer a chave, sem alterar código.
- Consequência de projeto: poucos agentes, poucas ferramentas, prompts curtos, limite de passos por execução e *timeouts* generosos.

## 3. Caso de uso da demonstração

Opções avaliadas (todas funcionam com dados fictícios, sem serviços externos):

| Opção | Descrição | Prós | Contras |
|---|---|---|---|
| A. Central de suporte ao cliente | Chegam tickets ("meu pedido não chegou", "quero reembolso"). O supervisor delega a agentes que consultam pedidos, buscam na base de conhecimento e redigem a resposta. | Escalonamento humano natural; dados simples | Tema comum |
| B. Assistente de pesquisa e relatório | Um pedido de pesquisa é dividido entre pesquisador, redator e revisor. | Mostra bem a delegação em cadeia | Precisa de fontes; escalonamento artificial |
| **C. Triagem de incidentes (DevOps)** | Um alerta chega; agentes leem logs fictícios e runbooks e propõem uma ação. Ações perigosas exigem aprovação humana. | Combina com perfil de backend/infra; aprovação humana é muito realista | Exige simular logs e sistemas; mais trabalho para montar os dados |

**Decisão do dono: opção C, triagem de incidentes (DevOps).** A opção A (central de suporte) foi descartada.

Como funciona o demo: chega um alerta fictício (por exemplo, "checkout-api: taxa de erros 5xx acima de 5%"). O supervisor delega a agentes que consultam logs fictícios, buscam o runbook do serviço e propõem uma ação (reiniciar o serviço, reverter um deploy etc.). Ações com risco, como reiniciar ou reverter um serviço crítico em produção, nunca são executadas sozinhas: viram uma **proposta** que um humano aprova ou rejeita. Nada toca sistemas reais; logs, runbooks, alertas e serviços são todos inventados.

**Idioma do demo (decisão do dono): inglês.** Alertas, logs, runbooks, prompts e respostas dos agentes são em inglês. Só este arquivo (`docs/plano.md`) fica em português.

## 4. Arquitetura

```mermaid
flowchart LR
    UI[React UI] -->|REST + SSE| API[FastAPI]
    API -->|enfileira run| REDIS[(Redis)]
    REDIS --> CELERY[Celery worker]
    CELERY --> GRAPH[Grafo LangGraph]

    subgraph GRAPH_BOX[Grafo LangGraph]
        SUP[Supervisor] --> LOGS[Agente de logs]
        SUP --> RUN[Agente de runbooks]
        SUP --> REP[Agente de relatório]
        SUP --> HUM{{Escalonamento humano}}
    end

    GRAPH --- GRAPH_BOX
    GRAPH_BOX -->|LLM por agente via config| OLL[Ollama]
    GRAPH_BOX -->|checkpoints e histórico| PG[(PostgreSQL)]
    GRAPH_BOX -->|memória semântica| CH[(ChromaDB)]
    HUM -.->|interrupt: run pausada| API
    UI -.->|resposta do humano| API
```

### Componentes

| Componente | Responsabilidade |
|---|---|
| React UI | Iniciar runs, acompanhar progresso e responder escalonamentos |
| API (FastAPI) | Criar runs, expor estado e eventos, receber a decisão humana |
| Redis | Broker da fila do Celery e canal de eventos de progresso |
| Celery worker | Executar o grafo em segundo plano; retomar runs pausadas |
| LangGraph | Define o supervisor, os agentes, as ferramentas e os pontos de pausa |
| Ollama | Serve os modelos locais; um modelo configurável por agente |
| PostgreSQL | Checkpoints do LangGraph, histórico de runs, alertas, serviços e logs fictícios |
| ChromaDB | Memória de longo prazo: runbooks e incidentes resolvidos anteriormente |

### Fluxo principal

1. O usuário envia um alerta ou pergunta de incidente na UI (ou por CLI nos primeiros estágios).
2. A API grava a run como `QUEUED` e enfileira um job no Celery via Redis.
3. O worker carrega o grafo e executa. O supervisor lê o alerta e as memórias relevantes (incidentes parecidos).
4. O supervisor delega a um agente; o agente chama ferramentas (tool calling) e devolve o resultado ao supervisor.
5. O supervisor repete até ter o necessário, ou decide escalar para um humano.
6. No escalonamento, o grafo chama `interrupt()`, o checkpoint é salvo no PostgreSQL e a run vira `WAITING_HUMAN`. O worker fica livre.
7. O humano responde na UI; a API enfileira um job que retoma o grafo com `Command(resume=...)` a partir do checkpoint.
8. O relatório final do incidente é gravado, a run vira `DONE`, e o incidente resolvido é salvo na memória de longo prazo.

## 5. Agentes e ferramentas

Todos usam o mesmo modelo (`qwen3:4b-instruct-2507-q4_K_M`) no início, mas cada um lê o seu próprio modelo da configuração.

| Agente | Papel | Ferramentas |
|---|---|---|
| **Supervisor** | Entende o alerta, escolhe o próximo agente, decide quando terminar ou escalar. Não executa ferramentas de negócio. | Nenhuma de negócio; só "delegar para X", "finalizar" e "escalar" |
| **Agente de logs** | Investiga o que aconteceu: estado do alerta, do serviço e logs recentes | `get_alert(alert_id)`, `get_service_status(service)`, `search_logs(service, query)` |
| **Agente de runbooks** | Responde com base nos runbooks e em incidentes parecidos já resolvidos | `search_runbooks(query)` (ChromaDB), `recall_similar_incidents(query)` (ChromaDB) |
| **Agente de relatório** | Escreve o resumo do incidente (causa provável, evidências, ação recomendada) | `save_incident(summary)` (grava na memória de longo prazo) |

Decisões de simplicidade:

- Supervisor e delegação implementados com LangGraph explícito (nós e arestas condicionais) em vez de abstrações prontas, para entender e mostrar o fluxo. A saída do supervisor é estruturada e curta (nome do próximo agente), o que ajuda modelos pequenos.
- Ferramentas são funções Python simples com esquema tipado. Alertas, serviços e logs fictícios ficam no PostgreSQL; runbooks fictícios ficam no ChromaDB.
- Ferramentas de ação sensíveis (por exemplo `restart_service`, `rollback_deploy`) só existem como **proposta**; quem aprova é um humano. Mesmo aprovadas, nada é executado de verdade: o demo apenas registra a decisão.

## 6. Memória

| Tipo | Onde | O que guarda |
|---|---|---|
| Estado da execução (curto prazo) | PostgreSQL via checkpointer do LangGraph | Mensagens, passo atual, ponto de pausa; permite retomar após pausa ou queda |
| Histórico | PostgreSQL | Runs, eventos, decisões humanas, auditoria |
| Longo prazo (semântica) | ChromaDB | Runbooks e incidentes resolvidos, recuperados por similaridade |

O ciclo de aprendizado é simples: incidentes resolvidos (incluindo a decisão do humano) são gravados no ChromaDB e recuperados em alertas futuros semelhantes. Isso mostra memória que realmente muda o comportamento do sistema.

## 7. Escalonamento para um humano

O escalonamento é uma **pausa de verdade**, não uma mensagem no log: o grafo para, o estado é persistido e a execução retoma de onde parou depois da resposta.

### Quando escalar

Regras determinísticas, avaliadas no código (não só pelo modelo):

1. Ação proposta é destrutiva ou com impacto (reiniciar, reverter deploy, reduzir réplicas) em serviço de produção marcado como crítico (lista configurável, por exemplo `payments-api`).
2. Incidente recorrente: o mesmo serviço teve muitos incidentes recentes (suspeita de problema de fundo, não de um reinício simples).
3. Alerta ou serviço não encontrado depois de tentar as ferramentas.
4. Limite de passos ou de tentativas do supervisor atingido (o agente está em loop).

Além disso, o supervisor pode pedir escalonamento por conta própria (por exemplo, o alerta é ambíguo ou os logs se contradizem). Como modelos pequenos erram, as regras do código são a rede de segurança.

### Como funciona

1. O nó de escalonamento chama `interrupt()` com um *payload*: resumo do incidente, motivo, ação proposta e opções (aprovar ou rejeitar; editar a ação foi descartado).
2. O checkpoint fica no PostgreSQL; a run vira `WAITING_HUMAN`; o worker é liberado.
3. A UI lista os escalonamentos pendentes. O humano escolhe uma opção e, se quiser, escreve uma observação.
4. A API grava a decisão e enfileira o job de retomada.
5. O grafo retoma com `Command(resume=decisão)`; o supervisor continua com a decisão no contexto.
6. Se ninguém responder dentro de um prazo configurável, a run vira `EXPIRED` (com resposta padrão segura: não executar a ação).

### Estados de uma run

| Estado | Significado |
|---|---|
| `QUEUED` | Criada e esperando um worker |
| `RUNNING` | Em execução |
| `WAITING_HUMAN` | Pausada, aguardando decisão |
| `DONE` | Concluída com resposta |
| `FAILED` | Falha técnica definitiva |
| `EXPIRED` | Nenhum humano respondeu no prazo |

## 8. Tecnologias

| Área | Tecnologia |
|---|---|
| Orquestração | Python + LangGraph |
| LLM | Ollama (local, CPU), `qwen3:4b-instruct-2507-q4_K_M`, configurável por agente |
| API | FastAPI |
| Fila | Redis + Celery |
| Banco e checkpoints | PostgreSQL |
| Memória semântica | ChromaDB |
| Frontend | React + TypeScript, Vite e Tailwind CSS (sem outra biblioteca de UI); testes com Vitest e Testing Library |
| Execução | Docker e Docker Compose, sem instalar nada no host |
| Testes | pytest, com um LLM falso (determinístico) nos testes automatizados |

## 9. Estrutura inicial sugerida

```text
agent-orchestration-system/
├── backend/
│   ├── app/
│   │   ├── agents/        # supervisor e agentes
│   │   ├── tools/         # ferramentas
│   │   ├── memory/        # checkpointer e ChromaDB
│   │   ├── api/           # FastAPI
│   │   ├── tasks/         # jobs do Celery
│   │   └── config.py      # modelo por agente, limites, prazos
│   ├── tests/
│   └── Dockerfile
├── frontend/
├── config/
│   └── agents.yaml        # modelo e parâmetros de cada agente
├── data/                  # alertas, logs e runbooks fictícios
├── docs/
│   ├── plano.md
│   └── decisions/
├── docker-compose.yml
├── AGENTS.md
└── README.md
```

A estrutura é uma proposta inicial e pode mudar durante a implementação.

## 10. Estágios

Cada estágio cabe em aproximadamente **7 horas** (uma semana) e termina com algo que roda.

### Estágio 1: fatia mínima de ponta a ponta

Docker Compose com Ollama, e um container Python com um supervisor e um agente trabalhador respondendo por CLI. Ainda sem ferramentas, sem banco e sem fila.

**Pronto quando:** `docker compose run` com uma pergunta na linha de comando faz o supervisor delegar ao agente e a resposta aparece no terminal, usando o modelo definido em `config/agents.yaml`. Trocar o nome do modelo no arquivo muda o modelo usado, sem mexer no código.

### Estágio 2: tool calling e segundo agente

Adicionar PostgreSQL com dados fictícios (serviços, alertas, logs), o agente de logs com `get_alert`, `get_service_status` e `search_logs`, e o supervisor escolhendo entre dois agentes.

**Pronto quando:** a pergunta "what is wrong with alert 123?" faz o supervisor delegar ao agente de logs, a ferramenta é chamada e a resposta traz os dados reais do banco; as chamadas de ferramenta aparecem no log.

### Estágio 3: persistência do estado

Checkpointer do LangGraph no PostgreSQL e identificador de conversa (`thread_id`).

**Pronto quando:** é possível encerrar o container no meio de uma investigação, subir de novo e continuar a mesma conversa pelo `thread_id`, com o histórico preservado.

### Estágio 4: escalonamento humano por CLI

Nó de escalonamento com `interrupt()`, regras determinísticas (ação destrutiva em serviço crítico) e comando de CLI para listar pendências e responder.

**Pronto quando:** um incidente em que a ação proposta é reiniciar ou reverter um serviço crítico pausa a run; o processo pode ser encerrado; depois, um comando de CLI aprova ou rejeita e a run retoma de onde parou, com a decisão refletida no relatório final.

**Como ficou (nota de implementação):** a ação proposta não é uma ferramenta; depois do agente de logs, um nó `propose` pede ao modelo uma linha `<ação> <serviço>` (`restart`, `rollback`, `scale_up` ou `none`) e o código faz o *parse*. O nó `escalate` aplica a regra no código (`restart` ou `rollback` em serviço com tier `critical` no banco) e só então chama `interrupt()`; o nó `report` escreve a decisão no relatório sem passar pelo modelo. CLI: `--pending`, `--approve THREAD` e `--reject THREAD` (com `--note`). Neste estágio só a regra 1 da seção 7 existe; o supervisor ainda não pede escalonamento por conta própria e a opção "editar" fica para depois. O relatório final ainda não passa por um agente de relatório (estágio 5 em diante).

### Estágio 5: memória de longo prazo (ChromaDB)

Agente de runbooks com `search_runbooks`, runbooks fictícios indexados, e `save_incident` / `recall_similar_incidents`.

Decisões da implementação: embeddings com a função padrão do Chroma (MiniLM em ONNX, roda no container do app, sem modelo de embedding no Ollama); runbooks em `data/runbooks/*.md`, indexados a cada início por *upsert* (idempotente); o incidente é gravado no nó de relatório quando há decisão humana (aprovada ou rejeitada), e a recuperação acontece no supervisor a cada pergunta nova.

**Pronto quando:** um alerta é respondido com base nos runbooks do ChromaDB; um incidente resolvido com decisão humana é gravado e, em um alerta parecido depois, é recuperado e citado no contexto do supervisor.

### Estágio 6: execução em segundo plano (Redis + Celery)

API FastAPI com `POST /runs` e `GET /runs/{id}`; o job roda no worker Celery; a retomada após escalonamento também é um job.

**Pronto quando:** `POST /runs` retorna imediatamente com o id, a run avança por `QUEUED`, `RUNNING` e `DONE` (consultável por `GET`), e uma run pausada é retomada por `POST /runs/{id}/resume` sem prender nenhum worker enquanto espera.

**Como ficou (nota de implementação):** `POST /runs` grava a run (tabela `runs` no PostgreSQL, com o mesmo id do `thread_id`) como `QUEUED` e enfileira a task `start_run`; o worker marca `RUNNING`, executa o grafo com `stream` (o campo `step` guarda o último nó concluído) e termina em `DONE`, `WAITING_HUMAN` (a task acaba, o worker fica livre) ou `FAILED`. `POST /runs/{id}/resume` (`approve` ou `reject`, com `note` opcional) troca `WAITING_HUMAN` por `QUEUED` numa única atualização atômica (segunda chamada dá 409) e enfileira `resume_run`, que usa `Command(resume=...)`. Worker com concorrência 1. A CLI continua funcionando, mas não cria linhas em `runs`.

### Estágio 7: progresso em tempo real e robustez

Eventos de progresso (agente atual, ferramenta chamada, estado) publicados no Redis e expostos por SSE; limite de passos, *timeouts*, retentativas do job e prazo de expiração do escalonamento.

**Pronto quando:** `curl` em `/runs/{id}/events` mostra os passos chegando em tempo real; um modelo que entra em loop é interrompido pelo limite de passos e escalado; uma run sem resposta humana vira `EXPIRED`.

**Como ficou (nota de implementação):** o *task* Celery publica eventos (`status`, `agent`, `tool`, com horário) num *stream* do Redis por run; `GET /runs/{id}/events` (SSE) manda primeiro o estado atual e depois os eventos novos, e encerra em `DONE`, `FAILED`, `EXPIRED` ou `WAITING_HUMAN`. O limite de passos (`MAX_STEPS`, padrão 5 chamadas ao modelo por agente com ferramentas) leva a um nó `limit` com `interrupt()`: a run vira `WAITING_HUMAN` em vez de falhar. *Timeout* de chamada ao modelo (`MODEL_TIMEOUT_SECONDS`). Erros transitórios (Ollama inacessível, *timeout*, conexão com o banco) voltam a run para `QUEUED` e o Celery tenta de novo até 3 vezes com espera crescente; erros de lógica vão direto para `FAILED`. Ao pausar, a run recebe um prazo (`ESCALATION_TTL_SECONDS`, padrão 3600); a API varre a cada segundo e marca `EXPIRED` (decisão `expired`, a ação não é executada), e `resume` passa a dar 409.

### Estágio 8: frontend, parte 1 (iniciar e acompanhar)

React + TypeScript (Vite, Tailwind, em container): formulário de novo alerta, lista de runs (novo `GET /runs`, mais recentes primeiro) e tela de detalhe com a linha do tempo de progresso (SSE). O navegador fala só com o servidor do Vite, que encaminha `/api` para a API (sem CORS). Escalonamentos aparecem como aviso somente leitura; responder é o estágio 9.

**Pronto quando:** pelo navegador é possível enviar um alerta e ver, ao vivo, qual agente está trabalhando e quais ferramentas foram chamadas, até o relatório final.

### Estágio 9: frontend, parte 2 (escalonamento)

Fila de escalonamentos pendentes, tela de decisão (aprovar ou rejeitar, cada um com observação opcional; a opção "editar a ação proposta" foi retirada por decisão do dono) e atualização imediata da run.

**Pronto quando:** o fluxo completo funciona só pelo navegador: alerta em serviço crítico, run pausada, humano decide na UI, run retoma e termina; a decisão fica registrada no histórico.

**Como ficou (nota de implementação):** a home ganhou a fila "Waiting for a human" (`GET /runs?status=WAITING_HUMAN`, com serviço, ação proposta, motivo, resumo e contagem regressiva até `expires_at`, agora presente na resposta da run pausada). Na página da run há os botões Aprovar e Rejeitar com campo de observação, que chamam `POST /runs/{id}/resume`; depois da decisão a página reconecta ao SSE e mostra `QUEUED`, `RUNNING` e `DONE` com o relatório final. Um 409 (já decidida ou expirada) mostra uma mensagem clara e recarrega a run; `EXPIRED` aparece como run fechada. A decisão (status, observação e `decided_at`) fica em `runs.decision`, vira o evento `decision` na linha do tempo e aparece na página da run. Não há autenticação, então a decisão não registra *quem* decidiu. O limite do estágio 8 foi corrigido: o SSE agora reenvia o histórico inteiro da run (todas as pausas e retomadas) a partir do início do *stream* do Redis e manda o evento `end` quando termina, então abrir uma run já concluída mostra a linha do tempo (o *stream* expira no Redis 24 h depois do último evento). `runs.create` agora também publica o evento `QUEUED`.

### Estágio 10: qualidade e avaliação

Testes automatizados com LLM falso (fluxo do grafo, regras de escalonamento, pausa e retomada), um pequeno conjunto de casos de avaliação com o modelo real (ex.: 10 alertas e o resultado esperado) e logs estruturados com `run_id`.

**Pronto quando:** `docker compose run tests` passa sem precisar do Ollama, e um comando de avaliação imprime a taxa de acerto de delegação e de escalonamento com o modelo real.

**Como ficou (nota de implementação):** os testes com LLM falso já cobriam o fluxo, as regras e a pausa/retomada; foram acrescentados só os buracos (resposta desconhecida do supervisor cai no worker, serviço desconhecido ou ação sem serviço não escalam, a pausa sobrevive a uma nova conexão e some do `--pending` depois da retomada, uma segunda decisão não altera o relatório). Os casos de avaliação ficam em `data/eval_cases.yaml` (11 casos: agente esperado e se deve escalar); `docker compose run --rm eval` roda cada caso numa thread própria (`eval-<caso>-<sufixo>`), sem API nem UI e sem a memória de incidentes (para não depender de execuções anteriores), apaga os *checkpoints* da thread ao final (nada fica pausado no `--pending`) e imprime a tabela por caso, a taxa de acerto de delegação e de escalonamento e o tempo total. Logs estruturados: `app/logs.py` (biblioteca padrão) escreve uma linha JSON por evento com `run_id` (id da thread), `event`, `node` e `duration_ms`, na CLI, no worker (Celery) e na API. O resultado da avaliação mais recente está no README.

### Estágio 11: acabamento para o portfólio

README com diagrama, passo a passo de execução, GIF ou capturas do demo, ADRs principais (por que supervisor explícito, por que pausar em vez de bloquear worker, por que modelo configurável) e teste de troca de modelo (segundo modelo do Ollama; opcional: Claude ou OpenAI por configuração).

**Pronto quando:** uma pessoa de fora clona o repositório, roda `docker compose up` e consegue repetir o demo seguindo só o README; trocar o modelo de um agente é feito apenas pela configuração.

**Concluído.** **Como ficou (nota de implementação):** README reescrito para quem visita o portfólio (o que é, diagramas Mermaid da arquitetura e do fluxo dos agentes, regra de escalonamento, stack, passo a passo a partir de um clone novo, uso da UI, testes, avaliação, troca de modelo e limitações); seis ADRs curtos em `docs/decisions/` (supervisor com grafo explícito, `interrupt()` com checkpoint, regras determinísticas de escalonamento, modelo por agente em configuração, PostgreSQL e ChromaDB, só Ollama local); licença MIT (`LICENSE`, titular `itsmerizzi`, 2026). O modelo de cada agente já era lido por agente em `config/agents.yaml`; o teste `test_model_config.py` prova que cada agente recebe o modelo da sua própria entrada. A troca foi medida com `llama3.2:3b` no agente `worker` (sem ferramentas e sem papel no escalonamento): delegação 11/11 e escalonamento 10/11, iguais ao baseline com tudo em `qwen3:4b-instruct-2507-q4_K_M`, mas 819 s contra 316 s, porque o Ollama mantém um modelo carregado e recarrega a cada troca. O padrão continua tudo em qwen. Os serviços `app`, `eval` e `tests` ganharam o perfil `tools`, para que `docker compose up` suba só o sistema e não rode a avaliação e os testes. O passo a passo do README foi seguido literalmente: build, download do modelo, um alerta até a pausa e uma rejeição até o relatório final.

## 11. Estratégia de custo e desempenho

- Custo zero: nenhum serviço pago; Ollama local. Chaves de Claude ou OpenAI só serão usadas se o dono decidir, e apenas por configuração.
- Memória: carregar um modelo por vez no Ollama (`OLLAMA_MAX_LOADED_MODELS=1`); manter o contexto curto; evitar rodar o ambiente completo junto com muitos outros programas pesados.
- Lentidão esperada: a inferência em CPU é lenta. A interface deve mostrar progresso, e os testes automatizados não devem depender do modelo real.
- Imagens Docker: usar imagens enxutas e volumes nomeados para modelos do Ollama, dados do PostgreSQL e do ChromaDB.

## 12. Documentação de decisões

Registrar ADRs curtos em `docs/decisions/`, por exemplo:

- Por que um supervisor com grafo explícito em vez de um agente único com muitas ferramentas?
- Por que pausar com `interrupt()` e checkpoint em vez de manter um worker esperando?
- Por que regras determinísticas de escalonamento além do julgamento do modelo?
- Por que o modelo de cada agente fica em configuração?
- Por que PostgreSQL para estado e ChromaDB para memória semântica?

## 13. Rotina de estudo

Disponibilidade estimada: aproximadamente **7 horas por semana**, um estágio por semana (cerca de 11 semanas até o estágio 11). A prioridade é aprender construindo; cada estágio deve terminar com algo executável e um commit.

## 14. Decisões já tomadas e perguntas em aberto

### Respondidas pelo dono

1. **Caso de uso:** opção C, triagem de incidentes (DevOps).
2. **Modelo inicial:** `qwen3:4b-instruct-2507-q4_K_M` para todos os agentes. O `qwen3:4b` padrão do Ollama sempre "pensa" e levou 4 a 6 minutos por resposta em CPU, então foi trocado pela variante sem raciocínio.
3. **Idioma do demo:** inglês (alertas, logs, runbooks, prompts e respostas).
4. **Frontend:** React + TypeScript, Vite e Tailwind CSS, sem outra biblioteca de UI.
5. **Embeddings do ChromaDB:** modelo padrão do Chroma (MiniLM, roda no container do app), sem modelo de embeddings no Ollama.
6. **Progresso em tempo real:** SSE.
7. **Troca de provedor:** basta provar a troca entre dois modelos do Ollama (`llama3.2:3b` como segundo modelo); sem Claude nem OpenAI.
8. **Autenticação:** sem login (uso local).
9. **Licença e repositório:** MIT, titular `itsmerizzi`, 2026; repositório público `itsmerizzi/agent-orchestration-system`.

### Em aberto

1. **Limite de RAM do Ollama:** qual limite de RAM o container do Ollama pode usar? (Hoje: cerca de 5 GB livres; o README pede cerca de 8 GB livres no total.)
2. **Dados e ferramentas:** a base fictícia continua pequena (alguns serviços, três alertas e poucos runbooks), o que basta para o demo.

---

**Resumo:** o projeto será um sistema multiagente local e conteinerizado para triagem de incidentes: um supervisor LangGraph delega a agentes de logs, runbooks e relatório, que usam ferramentas sobre dados fictícios; o estado fica no PostgreSQL, a memória semântica no ChromaDB, as runs rodam em segundo plano com Redis e Celery, e uma interface React permite enviar alertas, acompanhar o progresso e aprovar ou rejeitar ações perigosas. O modelo de cada agente é configurável, começando com `qwen3:4b-instruct-2507-q4_K_M` no Ollama, sem nenhum custo.
