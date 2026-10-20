# Pendências do login por contas — briefing para continuar

> **Atualização 2026-10-19 (sessão de integração).** Feito nesta branch:
> - **Seção 2 (merge com a main): concluída.** Roteiros por pessoa e como módulo; Configurações
>   e Integrações só admin; nomes novos dos módulos; `test_roteiros` com contas reais.
> - **Decisões da seção 3:** D1 (revogar chaves de API de quem deixa de ser admin, com aviso),
>   D2 (`WHISPER_TRUST_PROXY`, desligada), D3 (mantido), D4 (mantido), D5 (regra "qualquer um"),
>   D6 (CSP fechada em `default-src 'self'`, medida em 22 telas), D9 (contas de teste apagadas).
> - **Revisão volta 1 (12 aspectos):** 27 achados; corrigidos com teste os que não dependiam de
>   decisão. Decisões novas do usuário, aplicadas: 2FA pede código para trocar de aparelho e
>   desligar; senha do admin para criar/rebaixar/promover/desativar admin; "esqueci" invalida
>   os links anteriores; roteiros antigos da equipe seguem visíveis para a equipe; tentativa
>   barrada vira 1 linha de auditoria por janela; alerta por e-mail de código errado depois da
>   senha certa; teto global do "esqueci" por contas diferentes + auditoria; token do link sai
>   da URL (cookie HttpOnly só da rota de troca de senha). Migração 2 (`admin_removido_em`).
> - **Seção 4:** guarda do conftest ignora o `-shm` (feito). **5.3** `segno` e **5.6** werkzeug
>   conferidos com os pacotes instalados FORA do venv (pasta à parte no PYTHONPATH do servidor de
>   teste): o QR saiu na tela e o hash confere nos dois sentidos. O venv de produção ainda NÃO tem
>   o `segno` — rodar `pip install -r requirements.txt` antes de subir; o werkzeug não é
>   dependência (o teste de compatibilidade é pulado sem ele).
> - **Voltas 2 a 6** da revisão: commits `322daf4`, `3604e0a`, `cb44766`, `8b3bdd1` e o da volta 6
>   (ZIP da Biblioteca sem repetidos e com teto; visibilidade em lote com os catálogos lidos uma
>   vez; a suíte isola Roteiros, jobs da API v1 e webhooks do boot). Volta 7: limites de tarefas
>   e catálogos lidos fora do laço de eventos, testes das regras em lote. Suíte (2026-10-19, sem
>   `test_carousel_render.py`, que depende do Ego Browser exportar slides): 2399 passando,
>   2 pulados (os dois do werkzeug, que não é dependência). Voltas 8 e 9: pool próprio para
>   trabalho de rede (8 vagas, 2 só do admin, 2 por pessoa), teto e trava por arquivo reservados
>   sem janela. Com o app no ar na mesma cópia (processo do app escutando numa porta), contas,
>   uploads, results e os JSON que ele grava ficam sem conferência; o resto continua. Teste de ponta
>   a ponta contra o servidor rodando (HTTP: 2FA, convite, recuperação, módulos, trava, logout) e
>   no navegador (menus por módulo, telas novas, link nas duas abas) feito.
> - **Atualização 2026-10-20.** `origin/main` integrada de novo (PRs #6 a #11: ações em lote e
>   rótulos na Biblioteca de conhecimento, mídia do post certo), sem conflito; rotas novas
>   conferidas (dono, módulo, CSRF, admin). Voltas 13 a 18 (commits `872dfb7` a `6070f11`):
>   disparos por link e despachante da Biblioteca fora do laço de eventos, módulos da sessão no
>   pool do porteiro, fila da Biblioteca conferida e gravada sob uma trava numa thread,
>   "Tentar de novo" duplo sem processar duas vezes, DNS do webhook da API v1 em thread, barra
>   de lote (Nova categoria só admin, blocos de 1000, erro no meio), testes que faltavam (ZIP de
>   transcrições da equipe). Segurança limpa nas voltas 13 a 17; a 18 achou a regressão do
>   retry duplo. Suíte: 2437 passando, 2 pulados. **Ainda não houve duas voltas seguidas sem
>   achado.**
> - **Bloqueios no laço de eventos — FEITO (rodada 19, `cf1f8d1`):** 122 rotas sem `await`
>   viraram `def`; as async restantes passam o trabalho síncrono para threads; travas novas onde
>   conferir→gravar deixaria de ser atômico. `tests/test_sem_bloqueio_no_laco.py` barra a volta
>   do padrão. Fica para uma rodada própria: `api_delete`/`api_delete_media` conferem "em uso" e
>   apagam sem trava (corrida antiga, anterior à branch).
> - **Tela da Biblioteca travando — FEITO na main (PR #12, `3e3e14e`, em produção 2026-10-20)**
>   e integrado aqui. Suíte: 2445 passando, 2 pulados.
> - Ver o `git log` da branch para o detalhe; o que segue abaixo é o briefing original.


Documento para outra sessão do Claude terminar o trabalho. Leia inteiro antes de mexer.

## 1. Onde está o trabalho

- **Repositório:** `grupodigitalizei/whisper-transcritor` (conta pessoal, privado).
- **Worktree de trabalho:** `~/Projects/pessoal/whisper-transcritor-login`, branch `feat/login-contas`. Ela saiu de `origin/main` no commit `414f1f0`.
- **Não mexa** em `~/Projects/pessoal/whisper-transcritor`: é o `main` do usuário. Use só o venv de lá: `~/Projects/pessoal/whisper-transcritor/venv/bin/python`.
- **Commits locais** (nada foi enviado ao GitHub):
  - `215fc77`: implementação inicial;
  - `4fb4eac`: correções das revisões;
  - mais um commit com as voltas 4 a 6 e este arquivo (ver `git log`).
- **Contrato da implementação:** `docs/PLANO-login-contas.md`. As decisões tomadas estão registradas lá.
- **Referência do modelo:** GC Digital Care em `~/Projects/gc/gc-digital-care-fix`, só para leitura: `backend/security.py`, `totp.py`, `convites.py`, `email_resend.py`, `api/auth.py`, `cli.py`, `SEGURANCA.md`, `ARQUITETURA.md`.

### O que já foi entregue

O login do GC foi portado para o FastAPI com SQLite, no pacote `contas/`, em `templates/contas/`, `static/contas/` e nas telas `/conta` e `/admin/usuarios`:

- contas por e-mail com senha em scrypt, no formato do werkzeug;
- sessões no servidor (token guardado como sha256);
- CSRF por cookie e cabeçalho `X-WT-CSRF`, com conferência de Origin;
- trava por tentativas e auditoria;
- 2FA TOTP com códigos de recuperação e anti-reuso;
- convite e recuperação de senha por e-mail via Resend, com CLI quando não há e-mail;
- permissão por módulo (aba).

A senha compartilhada saiu. Chaves de API Bearer continuam funcionando. A CLI é `python -m contas.cli`, com os comandos `criar-admin`, `convite`, `link-recuperacao`, `definir-senha`, `desligar-2fa` e `listar`.

### Como a revisão foi feita

Doze revisores, um por aspecto. Cada achado foi checado por 3 agentes e só valeu com maioria; um corretor aplicou os confirmados. Foram 4 voltas completas, com 26 a 42 achados confirmados por volta, todos corrigidos com teste. Exceção: os itens marcados como "decisão" abaixo.

**As voltas 5 e 6 NÃO rodaram de verdade.** Todos os revisores caíram por limite de uso da conta. Por isso não existe prova de que a revisão "secou". O teste de ponta a ponta no navegador e o crítico de completude também não rodaram.

### Testes

- Comando: `cd ~/Projects/pessoal/whisper-transcritor-login && ~/Projects/pessoal/whisper-transcritor/venv/bin/python -m pytest -q`.
- Antes da mudança: 1613 testes passando.
- Antes do merge (2026-10-19, sem `test_carousel_render.py`): 2236 passaram, 1 pulado. Números atuais no topo.
- `tests/test_carousel_render.py` falha **também no main** (4 falhas e 42 erros). Ele depende do Ego Browser exportar slides; não é problema do login. Ignore esse arquivo ou conserte à parte.
- Credenciais do admin de teste estão em `.env.test-login`, fora do git, com permissão 0600. Nunca imprima a senha.

---

## 2. ~~BLOQUEADOR~~ — integrar com `origin/main` — **FEITO** (ver o topo)

A branch está **7 commits atrás de `origin/main`**, e o merge tem conflito em pelo menos 5 arquivos. Commits que entraram na main depois:

```
aa5407d feat: Infinite Model como provedor da IA de texto (Carrosséis, Biblioteca de conhecimento)
f7b3c08 feat: Configurações e Integrações numa página com abas e chave compartilhada entre módulos
2a0c4bb fix(roteiros): endereço oficial da Anthropic fixo no provedor
6154189 feat(menu): Repositório de Mídia, Biblioteca de conhecimento e Comprimir em Meu acervo
74fe89b feat(roteiros): provedor extra Infinite Model
4ce8d31 feat(roteiros): perguntas do método, seções que abrem e fecham e chave do Claude
ee98aad feat(roteiros): módulo Roteiros com o método Mestre Viral e a API do Claude
```

O que a integração precisa fazer:

1. Rodar `git merge origin/main` na branch e resolver os conflitos, a maioria em `whisper-app.py`, `templates/layout.html`, `static/js/common.js` e nos testes.
2. Pôr no catálogo `contas/modulos.py` os módulos novos da main: `roteiros`, `configuracoes`, `config-roteiros`, Repositório de Mídia e Biblioteca de conhecimento. Para cada um, informar as rotas de página e os prefixos de API. Sem isso, **`/api/roteiros` fica aberto a qualquer pessoa da equipe** e a aba some do menu.
3. Manter `/api/roteiros` em `_BEARER_FORBIDDEN_PREFIXES` ao resolver o conflito.
4. Adaptar `tests/test_roteiros.py` da main. Ele usa `auth.COOKIE_NAME` e `auth.create_session`, que não existem mais; use os atalhos de `tests/_contas.py`, como `sessao_de`.
5. Conferir que a "chave compartilhada entre módulos" (`f7b3c08`) só é lida e gravada por admin.
6. **Decisão do usuário antes do passo 2:** as conversas de Roteiros são de cada pessoa (`usuario_id`) ou compartilhadas pela equipe? E Roteiros vira módulo que o admin dá e tira? Recomendação: por pessoa, e sim, como módulo.

---

## 3. Decisões do usuário — **TODAS DECIDIDAS** (o que ficou valendo está no topo)

Registro original das opções; a coluna "Recomendado" era a sugestão, não a escolha (D3 ficou "manter").

| # | Assunto | Opções | Recomendado |
|---|---|---|---|
| D1 | Chave de API criada por quem deixa de ser admin (é desativado ou removido) continua vendo itens privados | (a) guardar quem criou cada chave e revogar as dela ao rebaixar, desativar ou remover a conta; (b) só mostrar o criador em Integrações e avisar em Usuários | (a), com o aviso de (b) antes de confirmar o rebaixamento |
| D2 | IP de origem: o uvicorn aceita `X-Forwarded-For` de qualquer conexão local, então o IP da auditoria pode ser forjado | (a) chave `WHISPER_TRUST_PROXY`, desligada por padrão, como no GC; (b) ligada atrás do Tailscale Funnel e portar as defesas por IP do GC | (a) agora |
| D3 | Desligar o 2FA de outra pessoa pela tela (hoje só para não-admin; admin só pela CLI) | remover a rota de vez, como no GC; ou manter assim | remover, como no GC |
| D4 | Excluir em lote na Biblioteca (hoje escondido para a equipe) | deixar assim; ou liberar para quem tem o módulo, conferindo acesso item a item | deixar assim |
| D5 | Rotas compartilhadas entre Biblioteca e Transcrições (`/api/download-media/`, `/api/media-extra/`, `/api/yt-download-only`) continuam fora do bloqueio por módulo | manter; ou criar a regra "qualquer um destes módulos" em `contas_modulos.bloqueio` | regra "qualquer um" |
| D6 | CSP global ainda deixa `img-src` e navegação livres | medir tela por tela no navegador e fechar `default-src`/`img-src`; ou ficar só com o comentário corrigido | medir e fechar, depois do merge |
| D9 | Contas de teste que vazaram para o banco local do worktree (`.whisper_data/contas/contas.db`, ids 2 a 68, `*@teste.local`, e 53 sessões "pytest") | apagar; ou manter | apagar, porque é só o banco de teste do worktree, mas pergunte antes |

Já aplicados, conferidos no código: admin não pode ser removido direto (`contas/usuarios.py`, `remover`); criar chave de API e webhook exige 2FA (`_exigir_2fa_integracao` em `whisper-app.py`); desligar o 2FA pelo painel solta a trava (`contas/rotas.py`).

---

## 4. Itens corrigidos só em parte — CSP (D6) e `-shm` feitos; login sob enxurrada segue dependente de D2 (proxy desligado)

- **Login sob enxurrada:** a fila do login (`acesso._FILA_MAX = 9`, 429 com `Retry-After: 5`) evita travar o servidor, mas sem separar por IP um login legítimo também recebe 429 durante o ataque. Depende de D2.
- **CSP:** já existe CSP global básica (`connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'`). `/conta` e `/admin/usuarios` têm `no-store`. Falta o que está em D6.
- **(FEITO)** **Guarda do conftest:** ela comparava o horário de `contas.db-shm`. Abrir o banco só para leitura durante a suíte muda esse arquivo e gera alarme falso. Ajuste para não olhar o `-shm`.

---

## 5. O que nunca foi verificado — situação: 1 em andamento (voltas de revisão), 2/3/5/6 feitos (ver o topo), 4 depende das chaves do usuário, 7 documentado no README

1. **Rodar de novo a revisão completa** depois do merge (seção 2), porque as voltas 5 e 6 não rodaram. Aspectos a cobrir:
   - sessões e cookies;
   - CSRF e Origin em toda rota mutável;
   - login, trava e enumeração de contas;
   - 2FA;
   - convite, reset e e-mail;
   - permissão por módulo, rota a rota;
   - itens públicos e privados em todas as rotas;
   - Bearer e webhooks;
   - migração e primeira execução;
   - paridade com o GC;
   - front (XSS, foco, acessibilidade);
   - qualidade dos testes, incluindo mutação.

   Repetir até duas voltas seguidas sem achado novo.
2. **Teste de ponta a ponta no navegador com Ego Browser:**
   - login do admin;
   - cadastrar o 2FA, gerando o TOTP com o segredo da tela via stdlib, e entrar de novo com o código;
   - convidar um não-admin (link pela CLI), aceitar o convite e definir a senha;
   - entrar como esse não-admin e conferir que só aparecem as abas liberadas e que a API de uma aba não liberada dá 403;
   - recuperar a senha por `link-recuperacao`;
   - logout.

   Nenhuma credencial é digitada pelo agente: a regra global proíbe. Use a sessão criada por cookie ou peça ao usuário para autenticar com `task.handOff()`.
3. **QR do 2FA com `segno`:** conferido na tela com o pacote fora do venv. O venv de produção ainda NÃO tem o `segno`: `pip install -r requirements.txt` antes de subir.
4. **Envio real pelo Resend:** precisa de `RESEND_API_KEY`, `EMAIL_FROM` e `PUBLIC_URL` do usuário.
5. **Trava 429 contra o servidor rodando:** até agora só foi testada na suíte.
6. **Compatibilidade do hash com o werkzeug:** só foi conferida contra `hashlib.scrypt` à mão. O teste que compara com o werkzeug é pulado porque ele não está no venv.
7. **Implantação:**
   - `PUBLIC_URL` com https (Tailscale ou proxy);
   - cookie `Secure` atrás do proxy;
   - migração dos funcionários que hoje usam a senha compartilhada: cada um precisa receber convite;
   - `install.sh`, `publicar.sh`, README e `.env.example` coerentes com o modelo novo.

---

## 6. Antes de subir (regras do usuário)

- **CI local:** o repositório não tem `.github/workflows/`. Rode a suíte inteira, menos `test_carousel_render.py` se o Ego Browser continuar falhando, e `node --check` nos JS alterados.
- **Push e PR:** a branch `feat/login-contas` pode ir com PR aberto para `main` sem aprovação.
- **Merge e produção:** nada de merge na `main` nem de deploy sem o "pode subir" explícito do usuário naquela conversa.
- **Resposta final ao usuário:** curta, com as seções "O que foi feito", "Ação sua" e "Preciso da sua decisão".
