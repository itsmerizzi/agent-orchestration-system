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
- Primeiro modelo: família **Qwen3** com suporte a tool calling no Ollama. Começar com `qwen3:1.7b` (cerca de 1,4 GB) e testar `qwen3:4b` (cerca de 2,6 GB) se a memória permitir.
- O modelo de **cada agente fica em configuração** (arquivo YAML ou variáveis de ambiente), nunca no código. Trocar por outro modelo do Ollama, Claude ou OpenAI deve exigir só mudar a configuração e fornecer a chave, sem alterar código.
- Consequência de projeto: poucos agentes, poucas ferramentas, prompts curtos, limite de passos por execução e *timeouts* generosos.

## 3. Caso de uso da demonstração

Opções avaliadas (todas funcionam com dados fictícios, sem serviços externos):

| Opção | Descrição | Prós | Contras |
|---|---|---|---|
| **A. Central de suporte ao cliente** | Chegam tickets ("meu pedido não chegou", "quero reembolso"). O supervisor delega a agentes que consultam pedidos, buscam na base de conhecimento e redigem a resposta. Reembolsos grandes ou casos ambíguos vão para um humano. | Escalonamento humano é natural e fácil de explicar; dados fictícios simples; fácil de demonstrar em 2 minutos | Tema comum, então o diferencial precisa vir da execução |
| **B. Assistente de pesquisa e relatório** | Um pedido de pesquisa é dividido entre agente pesquisador, redator e revisor. O humano aprova o rascunho final. | Mostra bem a delegação em cadeia | Precisa de fontes de dados; modelos pequenos escrevem mal; escalonamento fica artificial |
| **C. Triagem de incidentes (DevOps)** | Um alerta chega; agentes leem logs fictícios e runbooks e propõem uma ação. Ações perigosas exigem aprovação humana. | Combina com perfil de backend/infra; aprovação humana é muito realista | Exige simular logs e sistemas; mais trabalho para montar os dados |

**Recomendação: opção A, central de suporte ao cliente.** Os dados são fáceis de fabricar (pedidos, clientes, artigos de FAQ), as ferramentas são simples (consultar, buscar, calcular, redigir), e o escalonamento humano acontece por regras de negócio claras (valor do reembolso, cliente reincidente, baixa confiança). Isso permite um *demo* convincente mesmo com um modelo pequeno.

## 4. Arquitetura

```mermaid
flowchart LR
    UI[React UI] -->|REST + SSE| API[FastAPI]
    API -->|enfileira run| REDIS[(Redis)]
    REDIS --> CELERY[Celery worker]
    CELERY --> GRAPH[Grafo LangGraph]

    subgraph GRAPH_BOX[Grafo LangGraph]
        SUP[Supervisor] --> TRI[Agente de pedidos]
        SUP --> KB[Agente de conhecimento]
        SUP --> RES[Agente de resposta]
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
| PostgreSQL | Checkpoints do LangGraph, histórico de runs, tickets e dados fictícios |
| ChromaDB | Memória de longo prazo: base de conhecimento e casos resolvidos anteriores |

### Fluxo principal

1. O usuário cria um ticket na UI (ou por CLI nos primeiros estágios).
2. A API grava a run como `QUEUED` e enfileira um job no Celery via Redis.
3. O worker carrega o grafo e executa. O supervisor lê o ticket e as memórias relevantes.
4. O supervisor delega a um agente; o agente chama ferramentas (tool calling) e devolve o resultado ao supervisor.
5. O supervisor repete até ter o necessário, ou decide escalar para um humano.
6. No escalonamento, o grafo chama `interrupt()`, o checkpoint é salvo no PostgreSQL e a run vira `WAITING_HUMAN`. O worker fica livre.
7. O humano responde na UI; a API enfileira um job que retoma o grafo com `Command(resume=...)` a partir do checkpoint.
8. A resposta final é gravada, a run vira `DONE`, e o caso resolvido é salvo na memória de longo prazo.

## 5. Agentes e ferramentas

Todos usam o mesmo modelo no início, mas cada um lê o seu próprio modelo da configuração.

| Agente | Papel | Ferramentas |
|---|---|---|
| **Supervisor** | Entende o ticket, escolhe o próximo agente, decide quando terminar ou escalar. Não executa ferramentas de negócio. | Nenhuma de negócio; só "delegar para X", "finalizar" e "escalar" |
| **Agente de pedidos** | Responde sobre pedidos, entregas e reembolsos | `get_order(order_id)`, `get_customer(customer_id)`, `calc_refund(order_id)` |
| **Agente de conhecimento** | Responde com base em políticas e FAQ | `search_knowledge(query)` (ChromaDB), `recall_similar_cases(query)` (ChromaDB) |
| **Agente de resposta** | Redige a resposta final ao cliente com o que foi apurado | `save_case(summary)` (grava na memória de longo prazo) |

Decisões de simplicidade:

- Supervisor e delegação implementados com LangGraph explícito (nós e arestas condicionais) em vez de abstrações prontas, para entender e mostrar o fluxo. A saída do supervisor é estruturada e curta (nome do próximo agente), o que ajuda modelos pequenos.
- Ferramentas são funções Python simples com esquema tipado. Dados fictícios ficam no PostgreSQL.
- Ferramentas de escrita sensíveis (por exemplo `issue_refund`) só existem como **proposta**; quem aprova é um humano.

## 6. Memória

| Tipo | Onde | O que guarda |
|---|---|---|
| Estado da execução (curto prazo) | PostgreSQL via checkpointer do LangGraph | Mensagens, passo atual, ponto de pausa; permite retomar após pausa ou queda |
| Histórico | PostgreSQL | Runs, eventos, decisões humanas, auditoria |
| Longo prazo (semântica) | ChromaDB | Artigos da base de conhecimento e casos resolvidos, recuperados por similaridade |

O ciclo de aprendizado é simples: casos resolvidos (incluindo a decisão do humano) são gravados no ChromaDB e recuperados em tickets futuros semelhantes. Isso mostra memória que realmente muda o comportamento do sistema.

## 7. Escalonamento para um humano

O escalonamento é uma **pausa de verdade**, não uma mensagem no log: o grafo para, o estado é persistido e a execução retoma de onde parou depois da resposta.

### Quando escalar

Regras determinísticas, avaliadas no código (não só pelo modelo):

1. Reembolso acima de um limite configurável (exemplo: R$ 200).
2. Cliente com muitos reembolsos recentes (suspeita de abuso).
3. Pedido ou cliente não encontrado depois de tentar as ferramentas.
4. Limite de passos ou de tentativas do supervisor atingido (o agente está em loop).

Além disso, o supervisor pode pedir escalonamento por conta própria (por exemplo, o ticket é ambíguo). Como modelos pequenos erram, as regras do código são a rede de segurança.

### Como funciona

1. O nó de escalonamento chama `interrupt()` com um *payload*: resumo, motivo, ação proposta e opções (aprovar, rejeitar, editar).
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
| LLM | Ollama (local, CPU), modelo Qwen3 pequeno, configurável por agente |
| API | FastAPI |
| Fila | Redis + Celery |
| Banco e checkpoints | PostgreSQL |
| Memória semântica | ChromaDB |
| Frontend | React (Vite) |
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
├── data/                  # dados fictícios e base de conhecimento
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

Adicionar PostgreSQL com dados fictícios (clientes, pedidos), o agente de pedidos com `get_order`, `get_customer` e `calc_refund`, e o supervisor escolhendo entre dois agentes.

**Pronto quando:** a pergunta "onde está o pedido 123?" faz o supervisor delegar ao agente de pedidos, a ferramenta é chamada e a resposta traz os dados reais do banco; as chamadas de ferramenta aparecem no log.

### Estágio 3: persistência do estado

Checkpointer do LangGraph no PostgreSQL e identificador de conversa (`thread_id`).

**Pronto quando:** é possível encerrar o container no meio de uma conversa, subir de novo e continuar a mesma conversa pelo `thread_id`, com o histórico preservado.

### Estágio 4: escalonamento humano por CLI

Nó de escalonamento com `interrupt()`, regras determinísticas (limite de reembolso) e comando de CLI para listar pendências e responder.

**Pronto quando:** um pedido de reembolso acima do limite pausa a run; o processo pode ser encerrado; depois, um comando de CLI aprova ou rejeita e a run retoma de onde parou, com a decisão refletida na resposta final.

### Estágio 5: memória de longo prazo (ChromaDB)

Agente de conhecimento com `search_knowledge`, base de FAQ fictícia indexada, e `save_case` / `recall_similar_cases`.

**Pronto quando:** uma pergunta sobre política é respondida com base nos artigos do ChromaDB; um caso resolvido com decisão humana é gravado e, em um ticket parecido depois, é recuperado e citado no contexto do supervisor.

### Estágio 6: execução em segundo plano (Redis + Celery)

API FastAPI com `POST /runs` e `GET /runs/{id}`; o job roda no worker Celery; a retomada após escalonamento também é um job.

**Pronto quando:** `POST /runs` retorna imediatamente com o id, a run avança por `QUEUED`, `RUNNING` e `DONE` (consultável por `GET`), e uma run pausada é retomada por `POST /runs/{id}/resume` sem prender nenhum worker enquanto espera.

### Estágio 7: progresso em tempo real e robustez

Eventos de progresso (agente atual, ferramenta chamada, estado) publicados no Redis e expostos por SSE; limite de passos, *timeouts*, retentativas do job e prazo de expiração do escalonamento.

**Pronto quando:** `curl` em `/runs/{id}/events` mostra os passos chegando em tempo real; um modelo que entra em loop é interrompido pelo limite de passos e escalado; uma run sem resposta humana vira `EXPIRED`.

### Estágio 8: frontend, parte 1 (iniciar e acompanhar)

React (Vite, em container): formulário de novo ticket, lista de runs e tela de detalhe com a linha do tempo de progresso.

**Pronto quando:** pelo navegador é possível criar um ticket e ver, ao vivo, qual agente está trabalhando e quais ferramentas foram chamadas, até a resposta final.

### Estágio 9: frontend, parte 2 (escalonamento)

Fila de escalonamentos pendentes, tela de decisão (aprovar, rejeitar, editar com observação) e atualização imediata da run.

**Pronto quando:** o fluxo completo funciona só pelo navegador: ticket de reembolso alto, run pausada, humano decide na UI, run retoma e termina; a decisão fica registrada no histórico.

### Estágio 10: qualidade e avaliação

Testes automatizados com LLM falso (fluxo do grafo, regras de escalonamento, pausa e retomada), um pequeno conjunto de casos de avaliação com o modelo real (ex.: 10 tickets e o resultado esperado) e logs estruturados com `run_id`.

**Pronto quando:** `docker compose run tests` passa sem precisar do Ollama, e um comando de avaliação imprime a taxa de acerto de delegação e de escalonamento com o modelo real.

### Estágio 11: acabamento para o portfólio

README com diagrama, passo a passo de execução, GIF ou capturas do demo, ADRs principais (por que supervisor explícito, por que pausar em vez de bloquear worker, por que modelo configurável) e teste de troca de modelo (segundo modelo do Ollama; opcional: Claude ou OpenAI por configuração).

**Pronto quando:** uma pessoa de fora clona o repositório, roda `docker compose up` e consegue repetir o demo seguindo só o README; trocar o modelo de um agente é feito apenas pela configuração.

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

## 14. Perguntas em aberto para o dono

1. **Caso de uso:** confirma a opção A (central de suporte)? Ou prefere B ou C?
2. **Modelo inicial:** começar com `qwen3:1.7b` (mais leve) e subir para `qwen3:4b` se couber na memória? Qual limite de RAM o Ollama pode usar?
3. **Idioma do demo:** tickets e respostas em português ou em inglês? (O código e a documentação do repositório ficam em inglês.) Modelos pequenos costumam ir melhor em inglês.
4. **Dados e ferramentas:** quer que a base fictícia tenha tamanho pequeno (algumas dezenas de pedidos e artigos) mesmo? Isso basta para o demo.
5. **Embeddings do ChromaDB:** usar um modelo de embeddings pequeno do próprio Ollama (por exemplo `nomic-embed-text`) ou o modelo padrão do ChromaDB? O primeiro exige um segundo modelo carregado.
6. **Frontend:** TypeScript ou JavaScript puro no React? Alguma biblioteca de UI preferida (ou CSS simples)?
7. **Progresso em tempo real:** SSE (recomendado, mais simples) ou WebSocket?
8. **Troca de provedor:** o estágio 11 deve incluir um teste real com Claude ou OpenAI, ou basta provar a troca entre dois modelos do Ollama?
9. **Autenticação:** sem login na primeira versão (uso local), certo?
10. **Licença e nome do repositório público:** qual licença (por exemplo MIT) e qual nome no GitHub?

---

**Resumo:** o projeto será um sistema multiagente local e conteinerizado: um supervisor LangGraph delega a agentes de pedidos, conhecimento e resposta, que usam ferramentas; o estado fica no PostgreSQL, a memória semântica no ChromaDB, as runs rodam em segundo plano com Redis e Celery, e uma interface React permite iniciar runs, acompanhar o progresso e responder escalonamentos humanos. O modelo de cada agente é configurável, começando com um Qwen3 pequeno no Ollama, sem nenhum custo.
