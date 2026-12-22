# TicketRush
 
Trabalho Prático de Infraestruturas de Computação na Nuvem (2026/27) · Mariana Lourenço · 120750
 
## Índice
 
1. [Resumo](#1-resumo)
2. [Decisões de desenho da Fase 1](#2-decisões-de-desenho-da-fase-1)
3. [Arquitetura](#3-arquitetura)
4. [Como executar](#4-como-executar)
5. [Demonstração](#5-demonstração)
6. [Como funciona](#6-como-funciona)
7. [Requisitos](#7-requisitos)
8. [Testes e resultados](#8-testes-e-resultados)
9. [Observabilidade e segurança](#9-observabilidade-e-segurança)
10. [Limitações](#10-limitações)
11. [Estrutura do repositório](#11-estrutura-do-repositório)
 
## 1. Resumo
 
O TicketRush é uma plataforma de venda de bilhetes montada em Docker Compose. A API reserva o lugar no Redis, com decremento atómico do stock, e responde logo com 202. Um worker grava depois a encomenda no PostgreSQL. Assim a base de dados fica fora do caminho crítico no pico de abertura de vendas.
 
A infraestrutura inclui:
 
- API em 3 réplicas e 2 workers, atrás de um Nginx com round-robin, TLS e limitação de pedidos;
- redes isoladas, healthchecks, limites de CPU e memória e segredos fora do Git;
- persistência em volumes e backup do PostgreSQL de 5 em 5 minutos;
- métricas (Prometheus, cAdvisor e Grafana), alertas (Alertmanager) e logs centralizados (Loki e Promtail).
 
Das seis extensões propostas na Fase 1, estão feitas a E1 (TLS e limitação de pedidos), a E2 (métricas) e a E6 (logs). Ficaram por fazer a E3 (Redis com Sentinel), a E4 (réplica de leitura do PostgreSQL), a E5 (backup remoto) e a escala automática. Com isso, só a API tem redundância N+1: o Nginx, o Redis e o PostgreSQL continuam a ser pontos únicos de falha. O estado de cada requisito está na [secção 7](#7-requisitos) e as limitações na [secção 10](#10-limitações).
 
## 2. Decisões de desenho da Fase 1
 
**Três operações críticas.**
 
| Operação | Caminho |
|---|---|
| `GET /events` | Cliente → Nginx → API → Redis (stock) e base de dados (catálogo) |
| `POST /tickets/reserve` | Cliente → Nginx → API → Redis: decremento atómico do stock e entrada na fila, com resposta imediata |
| Worker | Fila do Redis → worker → inserção no PostgreSQL |
 
**Decisões.**
 
- Reserva assíncrona: o stock decresce no Redis e a base de dados fica fora do caminho crítico (ESC-04).
- Os componentes sem estado (Nginx, API, workers) escalam por réplicas. Os que têm estado (Redis, PostgreSQL) escalam por recursos (ESC-02).
- Quatro zonas de rede, com a rede de dados interna (RNF-06).
- Alvo de disponibilidade de 99,9 %, cerca de 43,8 minutos de paragem por mês (RNF-01).
- Dimensionamento: cerca de 50 pedidos/s por instância da API, com 3 de base (ESC-09). Carga normal de 20 pedidos/s e pico de 200.
 
**Pontos únicos de falha.** O que se previu na Fase 1 e o que ficou feito:
 
| Componente | Se falhar | Plano da Fase 1 | Na Fase 2 | Estado |
|---|---|---|---|---|
| Nginx | os clientes perdem o acesso | reencaminhar o pedido se uma API falha | instância única | Parcial |
| API | sem reservas nem consultas | 3 réplicas, healthcheck e reinício | 3 réplicas ativas | Feito |
| Worker | as reservas esperam na fila | 2 réplicas; a fila retém os pedidos | testado (TF-02) | Feito |
| Redis | perdem-se o stock e a fila | AOF e volume; réplica com Sentinel (E3) | AOF feito; E3 não | Parcial |
| PostgreSQL | perde-se o registo de vendas | volume e `pg_dump` de 5 em 5 min; réplica (E4) | dump feito; E4 não | Parcial |
| Backup | só compromete o RPO | cópia remota (E5) | só local; E5 não | Parcial |
 
**Extensões.**
 
| Extensão | Para quê | Estado | Evidência |
|---|---|---|---|
| E1 · TLS e limitação de pedidos | proteger a borda | Feito | HTTPS, redirecionamento 301 e respostas 429 |
| E2 · Prometheus e Grafana | métricas e SLIs | Feito | dashboard e alertas testados |
| E3 · Redis com Sentinel | failover do stock e da fila | Não feito | só AOF e volume |
| E4 · Réplica de leitura do PostgreSQL | aliviar leituras | Não feito | base de dados única |
| E5 · Backup remoto | salvaguarda fora do anfitrião | Não feito | dump só local |
| E6 · Loki e Promtail | logs num só sítio | Feito | erros da API e dos workers |
 
As extensões E3, E4 e E5 e a escala automática foram desenhadas na Fase 1 e não foram implementadas por limitações de tempo.
 
## 3. Arquitetura
 
```
        Internet / cliente
                |
     :8080 -> 301 -> :8443 (TLS)
                |
          +-----------+
          |   Nginx   |   rede edge + app
          +-----------+
                | round-robin (DNS do Docker, 3 IPs)
      +---------+---------+
      |         |         |
   api (x3)   api       api        rede app + data
                |
                | reserva atómica (script Lua)
                v
            +-------+   BLMOVE   +--------------+
            | Redis | ---------> | worker (x2)  |   rede data
            +-------+            +--------------+
                                        | INSERT
                                        v
            +------------+        +----------+
            | PostgreSQL | <----- |  backup  |
            +------------+        +----------+
```
 
Há quatro redes. A `edge` é a única exposta e só tem o Nginx. A `app` e a `data` são `internal`, ou seja, sem saída para a Internet; o Redis, o PostgreSQL, os workers e o serviço de backup só existem na `data`. A `monitoring` junta o Prometheus, o Grafana, o Loki e o resto das ferramentas de observação. O Prometheus está também na `app` para conseguir ir buscar as métricas às réplicas da API.
 
| Serviço | Imagem | Réplicas | Limites |
|---|---|---|---|
| api | build local (Flask + Gunicorn) | 3 | 0,5 CPU / 256 MB |
| worker | build local | 2 | 0,25 CPU / 128 MB |
| web | nginx:1-alpine | 1 | 0,5 CPU / 128 MB |
| redis | redis:8-alpine | 1 | 0,5 CPU / 256 MB |
| db | postgres:17-alpine | 1 | 1 CPU / 512 MB |
| backup | postgres:17-alpine | 1 | 0,25 CPU / 128 MB |
| prometheus, alertmanager, grafana, loki, promtail, cadvisor, webhook | várias | 1 | entre 64 e 512 MB |
 
Os dados do Redis, do PostgreSQL, dos backups, do Prometheus, do Grafana e do Loki ficam em volumes nomeados e sobrevivem ao reinício dos contentores.
 
## 4. Como executar
 
Desenvolvido e testado em macOS com Docker Desktop. É preciso Docker com Compose v2 e `openssl`. O cAdvisor monta caminhos do anfitrião (`/sys`, `/var/lib/docker`), por isso, no Docker Desktop, as métricas por contentor podem vir incompletas em relação a Linux.
 
**1. Segredos.** O `.env` não vai para o Git. Copia o exemplo e preenche as três passwords:
 
```bash
cp .env.example .env
# editar: POSTGRES_PASSWORD, REDIS_PASSWORD, GRAFANA_PASSWORD
```
 
**2. Certificado.** O TLS usa um certificado autoassinado, que também não vai para o Git (`nginx/certs/` está no `.gitignore`):
 
```bash
mkdir -p nginx/certs
openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
  -keyout nginx/certs/server.key -out nginx/certs/server.crt \
  -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
```
 
**3. Arrancar.**
 
```bash
docker compose up -d --build
docker compose ps        # esperar que tudo fique "healthy"
```
 
| O quê | Onde |
|---|---|
| Aplicação | https://localhost:8443 (o browser avisa do certificado, é esperado) |
| Porta 80 do Nginx | http://localhost:8080 redireciona para o 8443 |
| Grafana | http://localhost:3000 (utilizador `admin`, password do `.env`) |
| Prometheus | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |
 
O Prometheus, o Alertmanager e o Grafana só estão ligados a `127.0.0.1`, por isso não ficam acessíveis a partir de outras máquinas.
 
**Experimentar a API à mão:**
 
```bash
curl -k https://localhost:8443/events
curl -k -X POST https://localhost:8443/tickets/reserve \
  -H 'Content-Type: application/json' \
  -d '{"event_id": 1, "customer": "teste"}'
curl -k https://localhost:8443/orders/<order_id>
```
 
O dashboard do Grafana está em `monitoring/grafana/` e é para importar à mão (Dashboards > Import). Só os datasources são provisionados automaticamente.
 
**Parar e apagar.**
 
```bash
docker compose stop      # pára, mantém os dados
docker compose down      # remove os contentores e as redes, mantém os volumes
docker compose down -v   # CUIDADO: apaga também os volumes (base de dados, Redis e backups)
```
 
## 5. Demonstração
 
Roteiro de cerca de 2 minutos, pela ordem em que foi pensado para a apresentação. Parte de uma stack acabada de arrancar e saudável, e usa sempre `https://localhost:8443` com `-k`, porque a porta 8080 só redireciona.
 
**Preparação.** Docker Desktop aberto, `docker compose up -d` feito e o dashboard do Grafana aberto em http://localhost:3000. Num macOS, convém correr `caffeinate -dims` noutro terminal, para o computador não adormecer (um Mac a dormir congela o Docker).
 
```bash
docker compose ps
curl -sk -o /dev/null -w "%{http_code}\n" https://localhost:8443/events    # deve dar 200
```
 
**1. Estado inicial.** Mostrar que está tudo saudável e o dashboard do Grafana.
 
```bash
docker compose ps
```
 
Esperado: todos os serviços em `healthy`, com 3 réplicas da API e 2 workers.
 
**2. Matar uma réplica com carga a correr.** Num terminal, um ciclo de pedidos. No segundo terminal, matar a `api-1` enquanto o ciclo corre.
 
```bash
# terminal 1
for i in $(seq 1 300); do curl -sk -o /dev/null -w "%{http_code}\n" https://localhost:8443/events; done | sort | uniq -c
 
# terminal 2, logo a seguir
docker kill ticketrush-api-1
```
 
Esperado: `300 200`. O Nginx repete noutra réplica os pedidos que falham (`proxy_next_upstream`), por isso o cliente não vê erro.
 
**3. Escalar a API.**
 
```bash
docker compose up -d --scale api=5
docker compose ps
for i in $(seq 1 30); do curl -sk https://localhost:8443/events; done | grep -o '"instance":"[^"]*"' | sort | uniq -c
```
 
Esperado: 5 instâncias `healthy` e os 30 pedidos repartidos por elas (no teste feito, 5/6/5/5/9). É o round-robin a funcionar. A escala é manual.
 
**4. Voltar ao normal.**
 
```bash
docker compose up -d --scale api=3
docker compose ps
```
 
Esperado: 3 instâncias da API, incluindo a `api-1` que tinha sido morta.
 
**5. HTTPS e redirecionamento.**
 
```bash
curl -kI https://localhost:8443/events    # 200 sobre TLS
curl -I http://localhost:8080/events      # 301 para https://localhost:8443/events
```
 
**No fim**, `docker compose stop` (nunca `-v`, que apagaria os dados) e Ctrl+C no terminal do `caffeinate`.
 
**Plano B.** Se a demonstração falhar, os resultados que ela reproduz estão na [secção 8](#8-testes-e-resultados).
 
## 6. Como funciona
 
**Reservar sem esmagar a base de dados.** Numa abertura de vendas, centenas de pedidos por segundo disputam os mesmos bilhetes. Se cada um fizesse uma transação no PostgreSQL com bloqueio de linha, a base de dados era o gargalo. Em vez disso, o stock vive no Redis e a reserva é um script Lua (`app/app.py`) que lê o stock, decrementa, põe a encomenda na fila e marca-a como pendente, tudo de uma vez. O Redis executa o script sem interrupções, por isso o stock não passa de zero mesmo com pedidos simultâneos vindos de réplicas diferentes. A API responde 202 (aceite), 409 (esgotado) ou 404 (evento inexistente).
 
**Gravar de forma assíncrona.** O worker tira a mensagem da fila com `BLMOVE` para uma lista `queue:processing` e só a remove de lá depois de o `INSERT` ter funcionado. Se o PostgreSQL falhar, a mensagem volta à fila. Se o worker morrer a meio, ao arrancar devolve à fila o que ficou em processamento. O `INSERT` usa `ON CONFLICT DO NOTHING`, por isso reprocessar a mesma mensagem não duplica encomendas. A entrega é "pelo menos uma vez" com gravação idempotente.
 
**Estado de uma encomenda.** `GET /orders/<id>` devolve `confirmed` se já está na base de dados, `pending` se ainda só existe a chave no Redis (expira em 1 hora) e 404 caso contrário.
 
**Stock inicial.** Ao arrancar, a API cria no Redis o stock de cada evento com `SETNX`, só se a chave ainda não existir. Reiniciar uma réplica não repõe o stock.
 
**Balanceamento.** O Nginx resolve `api` através do DNS do Docker (`resolver 127.0.0.11`, validade de 5 s), que devolve os IPs das réplicas. Com `proxy_next_upstream`, um pedido que falhe numa réplica é repetido noutra. O cabeçalho `X-Upstream` na resposta mostra qual atendeu.
 
**Limitação de pedidos.** 300 pedidos/s por IP com rajada de 150; acima disso o Nginx responde 429 sem chegar à API. O limite está acima do pico de 200 pedidos/s porque o teste de carga sai de um só IP. Num caso real seria bem mais baixo, na ordem de 10 a 20 pedidos/s por IP.
 
**Backups.** O serviço `backup` corre `pg_dump` em formato custom a cada 300 s e guarda os 12 mais recentes (cerca de uma hora de histórico). Escreve primeiro para um ficheiro `.tmp` e só o renomeia se o dump tiver corrido bem, para nunca ficar um backup truncado com ar de válido. Ambos os valores mudam com `BACKUP_INTERVAL_SECONDS` e `BACKUP_KEEP`. Os dumps ficam no volume `backups`, montado em `/backups`. Para restaurar:
 
```bash
docker compose exec backup ls /backups
docker compose cp backup:/backups/<ficheiro>.dump .
docker compose exec -T db pg_restore -U ticketrush -d ticketrush --clean --if-exists < <ficheiro>.dump
```
 
O restauro foi testado: o último dump foi restaurado para uma base temporária em menos de 1 segundo, com 123 937 encomendas, igual ao original.
 
**Healthchecks.** A API verifica `/api/health` (que faz PING ao Redis); o worker atualiza um ficheiro `/tmp/alive` a cada ciclo e o healthcheck falha se ficar mais de um minuto parado; o backup só está saudável se existir um dump recente. Os serviços usam `depends_on` com `service_healthy`, por isso a ordem de arranque é respeitada. O Promtail é o único serviço sem healthcheck, além do cAdvisor.
 
## 7. Requisitos
 
Estado dos requisitos do enunciado. "Parcial" quer dizer que está feito em parte e a parte que falta está dita na evidência.
 
### Requisitos não funcionais
 
| ID | Decisão da Fase 1 | Estado | Evidência na Fase 2 |
|---|---|---|---|
| RNF-01 | Disponibilidade de 99,9 % | Parcial | 100 % nos testes k6; se o Nginx, o Redis ou a base de dados falham, o serviço pára |
| RNF-02 | N+1: API com 3 instâncias (n=2) | Parcial | API e workers com N+1; Nginx, Redis e base de dados sem |
| RNF-03 | API em réplicas, round-robin | Cumprido | TF-01; 30 pedidos repartidos por 5 instâncias |
| RNF-04 | Redis com AOF e volume; base de dados com volume | Cumprido | dados mantidos após parar e iniciar a base de dados (TF-02) |
| RNF-05 | RPO < 5 min, RTO < 3 min | Parcial | `pg_dump` a cada 5 min, só local; restauro testado em menos de 1 s |
| RNF-06 | Redes edge, app, data e monitoring | Cumprido | app e data internas; só o Nginx publica portas |
| RNF-07 | Limites de CPU e memória por serviço | Cumprido | limites no Compose, por exemplo API 0,5 CPU e 256 MB |
| RNF-08 | Segredos em `.env`, fora do Git | Cumprido | `.env` e chave TLS no `.gitignore`; nunca estiveram no histórico |
| RNF-09 | Healthchecks e arranque por dependência | Cumprido | tudo healthy; o Promtail e o cAdvisor não têm healthcheck |
| RNF-10 | Métricas com Prometheus e cAdvisor | Cumprido | API e contentores recolhidos, dashboard no Grafana |
| RNF-11 | SLI de sucesso e p95 da reserva < 150 ms | Cumprido | disponibilidade 100 %; p95 entre 6,7 e 104,9 ms |
| RNF-12 | Logs no stdout, centralizados no Loki | Cumprido | consulta única aos erros da API e dos workers |
| RNF-13 | Alertas de saúde e de recursos | Parcial | há `ReplicaApiEmFalta` e `TaxaDeErrosAlta`; faltam alertas da base de dados e do CPU |
 
### Escalabilidade
 
| ID | Decisão da Fase 1 | Estado | Evidência na Fase 2 |
|---|---|---|---|
| ESC-01 | Normal 20 pedidos/s; pico 200 pedidos/s | Cumprido | patamares de 20, 100 e 200 pedidos/s no k6 |
| ESC-02 | API por réplicas; Redis e base de dados por recursos | Parcial | réplicas dos dados (E3, E4) não feitas |
| ESC-03 | API entre 3 e 10 instâncias | Cumprido, manual | `--scale api=5` testado e depois `api=3` |
| ESC-04 | Gargalo: escrita na base de dados, aliviado pela fila | Cumprido | base de dados parada: 20 reservas aceites e na fila (TF-02) |
| ESC-05 | Escalar se CPU > 75 % durante 90 s | Não feito | CPU máxima de cerca de 35 %; o limiar nunca foi atingido |
| ESC-06 | Reduzir após 10 min abaixo de 30 % | Não feito | redução manual com `--scale api=3` |
| ESC-07 | Réplicas herdam rede, limites e healthcheck | Cumprido | 5 instâncias healthy com a mesma definição |
| ESC-08 | k6 a 1×, 5× e 10×, erros < 0,1 % | Cumprido | 0,00 % de falhas em cerca de 38 400 pedidos |
| ESC-09 | Cerca de 50 pedidos/s por instância, 3 de base | Cumprido | 200 pedidos/s com CPU máxima de cerca de 35 % |
 
### Testes de falha
 
| ID | Teste | Estado | Evidência |
|---|---|---|---|
| TF-01 | `docker kill` de uma réplica da API com carga | Cumprido | 300 pedidos, 300 respostas 200 |
| TF-02 | `docker stop` da base de dados | Cumprido | fila retida, 0 duplicados ao recuperar |
| TF-03 | k6 progressivo até 10× a carga normal | Cumprido | 0,00 % de falhas; p95 da reserva < 150 ms |
 
Resumo: dos 13 requisitos não funcionais, 9 estão cumpridos e 4 parciais (RNF-01, 02, 05 e 13). Dos 9 de escalabilidade, 6 estão cumpridos, 1 parcial (ESC-02) e 2 não feitos (ESC-05 e ESC-06). Os 3 testes de falha passaram.
 
## 8. Testes e resultados
 
### Carga com k6
 
Os testes de carga estão em `tests/` e usam o k6. Como o Nginx redireciona o HTTP para o HTTPS e o certificado é autoassinado, é preciso apontar para o 8443 e desligar a verificação do certificado.
 
**`k6-load.js`.** Mistura 80 % de reservas com 20 % de consultas ao evento de teste (10 milhões de lugares, para não esgotar). Sobe em três patamares de 2 minutos: 20, 100 e 200 pedidos por segundo. Os limiares são menos de 0,1 % de falhas e p95 abaixo de 150 ms nas reservas.
 
```bash
# teste rápido, 20 s
k6 run -e SMOKE=1 -e BASE_URL=https://localhost:8443 --insecure-skip-tls-verify tests/k6-load.js
 
# teste completo, 6 min
k6 run -e BASE_URL=https://localhost:8443 --insecure-skip-tls-verify tests/k6-load.js
```
 
O teste completo foi repetido em condições diferentes. Em todas as execuções houve 0,00 % de falhas, com cerca de 38 400 pedidos (38 402 na primeira) e uma utilização máxima de CPU de cerca de 35 %.
 
| Execução | p95 da reserva | Limiar (< 150 ms) |
|---|---|---|
| HTTP, sem limitação de pedidos | 6,71 ms | cumprido |
| HTTP, com limitação de pedidos | 8,1 ms | cumprido |
| HTTPS | 8,62 ms | cumprido |
| HTTPS, com o Grafana aberto | 104,88 ms | cumprido |
 
A variação entre execuções, em especial o valor de 104,88 ms, não foi investigada, por isso não lhe atribuo uma causa.
 
### Limitação de pedidos
 
**`k6-429.js`.** Envia 600 pedidos/s durante 10 s a partir de um só IP e conta quantas respostas são 200 e quantas são 429. O alvo por omissão é `host.docker.internal:8080`, que hoje só devolve 301; por isso passa-se sempre o endereço HTTPS:
 
```bash
k6 run -e URL=https://localhost:8443/events --insecure-skip-tls-verify tests/k6-429.js
```
 
Resultado: entre 177 e 1512 respostas 429 conforme a execução. Isto prova que o mecanismo funciona. Não prova que o sistema aguenta 600 pedidos/s: neste portátil a API saturou perto de 175 pedidos/s, por isso não afirmo essa capacidade.
 
### Escala manual
 
Com `docker compose up -d --scale api=5`, 30 pedidos repartiram-se por 5 instâncias na proporção 5/6/5/5/9, o que mostra o round-robin. Voltou-se a 3 com `--scale api=3`. A escala é manual.
 
### Testes de falha
 
**TF-01 · cair uma réplica da API.** Durante 300 pedidos, `docker kill ticketrush-api-1`: as 300 respostas foram 200, porque o Nginx repetiu os pedidos noutra réplica. Separadamente, um `kill 1` dentro da `api-2` (falha de processo) fez-na reiniciar sozinha e ficar `healthy` em cerca de 20 s. O reinício automático foi provado para a falha de processo (`kill 1`); com o `docker kill` repôs-se a réplica com `docker compose up -d`.
 
**TF-02 · cair a base de dados.** Com a base de dados parada (`docker compose stop db`), 20 reservas devolveram 202 e ficaram na fila do Redis. Ao reiniciar, ficaram 43 encomendas, 0 duplicados, a fila a 0, e tudo `healthy` em cerca de 40 s.
 
**TF-03 · carga até 10×.** É o teste de carga de 6 minutos acima: 0,00 % de falhas e p95 da reserva sempre abaixo de 150 ms.
 
### Restauro de backup
 
Restaurou-se o último dump para uma base temporária, em menos de 1 s, com 123 937 encomendas, igual à contagem do original (não tinham entrado encomendas desde o último dump). Foi apagada a base temporária no fim. Durante este teste descobriu-se que o volume `backups` estava montado em `/backup` quando o script grava em `/backups`, pelo que os dumps ficavam na camada do contentor e perdiam-se ao recriá-lo. Foi corrigido no `docker-compose.yml`.
 
## 9. Observabilidade e segurança
 
**Métricas.** A API expõe `/metrics` com contadores e histogramas de latência por endpoint. Como o Gunicorn tem vários processos por réplica, usa-se o modo multiprocesso do `prometheus_client`, com limpeza no arranque e no fim de cada processo (`app/gunicorn_conf.py`). O Prometheus descobre as réplicas por DNS (`dns_sd_configs`), por isso não precisa de configuração quando o número de réplicas muda. O cAdvisor dá o consumo por contentor.
 
**SLIs.** Dois indicadores no dashboard do Grafana: a disponibilidade (pedidos que não são 5xx a dividir pelo total) e o p95 de `/tickets/reserve` abaixo de 150 ms.
 
**Alertas.** Duas regras em `monitoring/alerts.yml`:
 
- `ReplicaApiEmFalta`: menos de 3 réplicas da API ativas durante 30 s;
- `TaxaDeErrosAlta`: mais de 0,1 % de respostas 5xx durante 1 minuto.
 
O Alertmanager entrega-os a um pequeno serviço (webhook) que apenas os escreve nos logs: `docker compose logs -f webhook`. Não há email nem Slack. Ambos foram testados, com a sequência Pending, Firing e Inactive no Prometheus, e o webhook a registar `FIRING` e depois `RESOLVED`.
 
**Logs.** O Promtail lê os logs de todos os contentores através do socket do Docker e envia-os para o Loki, com as etiquetas `container` e `service`. A retenção é de 7 dias. No Grafana, em Explore, escolhe-se o Loki e filtra-se por `{service="worker"}`, por exemplo.
 
**Segurança.** O que está feito:
 
- só o Nginx está exposto em todas as interfaces, e só nas portas 8080 e 8443;
- as bases de dados estão numa rede sem saída para a Internet;
- as passwords vêm do `.env`, que não está no Git, e o Redis exige autenticação;
- o TLS está limitado a 1.2 e 1.3, e a porta 80 redireciona para HTTPS;
- a chave privada do certificado fica fora do Git;
- os ficheiros de configuração são montados só de leitura;
- os serviços de monitorização só escutam em `127.0.0.1`.
 
O que fica a descoberto está na secção seguinte.
 
## 10. Limitações
 
- **E3, E4 e E5 e a escala automática não foram feitas.** O número de réplicas é fixo no `docker-compose.yml` e a escala é manual.
- **Só a API tem redundância N+1.** O Nginx, o Redis e o PostgreSQL são pontos únicos de falha. Se qualquer um cair, o serviço fica parado ou degradado até o Compose o reiniciar. Não há replicação nem failover. O alvo de 99,9 % mede-se em testes e não está garantido contra a falha destes três.
- **Perda possível no Redis.** Com `appendfsync everysec`, uma falha abrupta pode perder até cerca de um segundo de reservas já aceites.
- **O stock não é devolvido** se uma reserva ficar pendente e nunca for gravada. Também não há pagamento nem expiração de reservas.
- **Os backups ficam no mesmo anfitrião** que a base de dados, num volume Docker. Protegem contra erros de dados, não contra a perda da máquina. O RPO depende, por isso, de um backup local.
- **Alertas incompletos.** Só há alertas da API; faltam os da base de dados e do CPU (RNF-13). E só aparecem nos logs: o recetor é uma demonstração local e não notifica ninguém.
- **Reinício automático** provado para falha de processo, não para `docker kill`.
- **O certificado é autoassinado**, por isso os browsers avisam e o `curl` precisa de `-k`.
- **O limite por IP** assume clientes com IPs diferentes. Atrás de um NAT ou de um proxy, muitos utilizadores partilham o mesmo limite.
- **O teste de abuso** prova o mecanismo do 429, não uma capacidade de 600 pedidos/s.
- **Observabilidade.** O cAdvisor corre em modo privilegiado e o Promtail tem acesso ao socket do Docker, que na prática é acesso de root ao anfitrião. O Promtail está também a ser substituído pelo Grafana Alloy, e não tem healthcheck.
- **A página `web/index.html`** é só uma demonstração, sem autenticação nem identificação real do cliente (o nome é fixo).
 
## 11. Estrutura do repositório
 
```
.
├── docker-compose.yml   definição de todos os serviços, redes e volumes
├── .env.example         modelo das variáveis secretas
├── app/                 API Flask (app.py), worker, config do Gunicorn, Dockerfile
├── db/init.sql          tabelas e eventos iniciais
├── backup/backup.sh     ciclo de pg_dump
├── nginx/nginx.conf     gateway: TLS, balanceamento, limitação de pedidos
├── web/index.html       página de demonstração
├── monitoring/          Prometheus, alertas, Alertmanager, Loki, Promtail,
│                        webhook e dashboard do Grafana
└── tests/               cenários k6 (carga e limitação de pedidos)
```
 