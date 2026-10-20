# Plano — Login com contas (modelo do GC Digital Care em FastAPI + SQLite)

Branch `feat/login-contas`. Este documento é o **contrato**: cada bloco de
implementação (seção 14) é feito só com ele, em paralelo, sem esperar os outros.
Quando um bloco precisa de algo de outro, programa contra a assinatura daqui —
não abre o arquivo do outro bloco para "conferir como ficou", e **não edita
arquivo fora da própria lista**.

Referência de comportamento (só leitura): `~/Projects/gc/gc-digital-care-fix` —
`backend/security.py`, `totp.py`, `convites.py`, `email_resend.py`,
`email_modelos.py`, `audit.py`, `cripto.py`, `api/auth.py`, `cli.py`,
`sql/008,009,014,036`, `SEGURANCA.md`, `web/src/pages/Login.jsx`,
`RecuperarSenha.jsx`, `Seguranca.jsx`, `Admin.jsx`. Portar o **modelo e os
porquês** (os comentários longos do GC explicam bugs reais que já aconteceram);
não portar Flask/Postgres.

## 0. Linha de base (antes de qualquer mudança)

```
cd ~/Projects/pessoal/whisper-transcritor-login
~/Projects/pessoal/whisper-transcritor/venv/bin/python -m pytest -q
→ 1613 passed, 1 warning in 135s   (nenhuma falha; o warning é o mark "slow" não registrado)
```

Meta ao final: as 1613 continuam passando (com as adaptações da seção 13.2) **mais**
os testes novos da seção 13.1. Python 3.12.14, SQLite 3.53.1 (tem `RETURNING` e
índice parcial), FastAPI 0.136, Starlette 1.6, `cryptography` 50 já instalados.
`segno` **não** está no venv (ver 6.3).

## 1. Decisões fechadas (do usuário)

- Portar o MODELO do GC para FastAPI + SQLite; não migrar stack.
- Contas por e-mail + senha (scrypt, formato werkzeug `scrypt:32768:8:1$salt$hex`).
  Sem cadastro público: admin cria/convida; a primeira conta admin nasce no terminal.
- Sessão no servidor; o banco guarda só `sha256(token)`. CSRF por cookie + cabeçalho.
- Trava por tentativas (por e-mail, janela deslizante), auditoria.
- 2FA TOTP: QR, códigos de recuperação, anti-reuso da janela, desafio com teto.
- Convite e recuperação de senha por e-mail via Resend (`RESEND_API_KEY`,
  `EMAIL_FROM`, `PUBLIC_URL`); sem e-mail, admin gera link pela CLI.
- Permissão por módulo (abas).
- A senha compartilhada é **substituída**. O papel `public` vira "usuário não-admin
  que vê só itens públicos". `request.state.role` continua existindo com os
  valores `"admin"`/`"public"` para não quebrar o resto do app.
- Chaves de API Bearer continuam funcionando exatamente como hoje.
- Sem dependência nova além de `segno` (opcional, só o QR).

## 2. Decisões de arquitetura (tomadas aqui — mudar só com o usuário)

| Tema | Decisão | Porquê |
|---|---|---|
| Dono dos dados | `owner` de carrosséis, vídeos salvos, coleções e jobs continua sendo o **papel** (`"admin"`/`"public"`). Todos os não-admin compartilham o acervo "public". | É o comportamento de hoje (todos usam a mesma senha de equipe). Dono por usuário mexeria em 4 bancos/arquivos e é outra mudança. |
| Sessão | 30 dias, absoluta (`WHISPER_SESSAO_DIAS`). | Hoje é 30 dias: a equipe abre no celular. O GC usa 12 h. |
| Sessão presa ao IP | **Não.** | A premissa original ("atrás do Funnel todo request chega como 127.0.0.1") não vale: o uvicorn roda com `proxy_headers=True` e `forwarded_allow_ips=127.0.0.1` (padrão), então `request.client.host` é o X-Forwarded-For de toda conexão do loopback. Atrás do Funnel, o tailscaled grava ali o IP de origem (lido no código do Tailscale, não medido); um processo local ou túnel SSH direto em 127.0.0.1:7860 forja o valor. Por isso o IP é só registro. **Pendente (decisão do dono):** chave equivalente ao `TRUST_PROXY` do GC e, com IP confiável, portar as defesas por IP (limite no login/2FA/redefinir, faixa de IP na sessão, IP no desafio). |
| Limite por IP | **Não.** Trava por e-mail + serialização do hash + teto global silencioso no "esqueci". | Mesmo motivo: o IP visto é forjável por cliente local (ver a linha acima). |
| Trava por e-mail | Igual ao GC: 8 falhas em 15 min trancam **inclusive a senha certa**; a tentativa barrada não conta. | É o modelo do GC. Trade-off: quem sabe o e-mail de alguém consegue trancá-lo por 15 min (a CLI destranca indiretamente via `link-recuperacao`). A regra antiga "senha certa sempre entra" era para a trava GLOBAL, que deixa de existir. |
| Senha | Mínimo 10, máximo 256; **sem `strip()`** em lugar nenhum. | GC. O `strip` do auth.py antigo existia por causa da senha por variável de ambiente, que deixa de existir. |
| 2FA obrigatório | Só para as rotas de **Admin > Usuários** (`/api/contas/admin/*`): admin sem 2FA recebe 409 `precisa_2fa`. Liga/desliga em `WHISPER_2FA_ADMIN` (padrão ligado). O resto do app não exige. | GC exige 2FA para telas de administração; aplicar a TODO `_require_admin` do app (60+ rotas) quebraria o uso diário e a suíte. |
| Chave de cifra | Segredo TOTP cifrado com a **mesma chave mestra Fernet** do `carousel/secretbox.py` (`.whisper_data/.carousel_secret`). | Pedido do usuário. Consequência (igual ao GC): apagar esse arquivo invalida os 2FA — cada pessoa refaz o cadastro (ou admin desliga pela CLI). |
| CSRF | Token por sessão, **guardado como hash** na tabela de sessões (synchronizer token); o cookie `wt_csrf` só leva o valor ao JS. A checagem de Origin/Referer que já existe continua valendo para tudo. | Mais forte que o double-submit puro do GC (não depende de ninguém conseguir plantar cookie). |
| Arquivos antigos | `auth.json` e `sessions.json` ficam no disco, **ignorados**. Nada é apagado nem renomeado. O cookie antigo `wt_session` é apagado no logout/login. | Nada de remoção automática de dado do usuário; os tokens antigos simplesmente deixam de valer. |
| Módulos | Catálogo no código (`contas/modulos.py`), concessão no banco (`usuario_modulos`). Só as 5 abas que a equipe já acessa são concedíveis; as abas admin-only continuam só do admin. | As APIs admin-only já têm `_require_admin` em 60+ lugares; abrir aba de admin para não-admin é outra mudança. |
| Limitação conhecida | O módulo `transcricoes` restringe **página e menu**, mas não as APIs de transcrição (`/api/history`, `/api/transcribe`…), porque elas são compartilhadas pelo botão "Transcrever" do topo e por outras abas. Registrar isso no README. | Honestidade: GC chama isso de "decoração". Os outros 4 módulos têm prefixo de API próprio e são barrados de verdade. |

## 3. Estrutura de arquivos

Pacote novo na raiz do repo (importável como `contas`, igual a `videos`, `carousel`):

```
contas/
  __init__.py       constantes, config(), ContaErro
  db.py             SQLite (padrão de videos/db.py: stdlib sqlite3, WAL, PRAGMA user_version)
  senhas.py         hash scrypt formato werkzeug, validação de tamanho
  usuarios.py       CRUD de contas, proteção do último admin
  sessoes.py        sessões no servidor + CSRF
  tentativas.py     trava por tentativas (por e-mail)
  auditoria.py      registro somente-inserção
  cripto.py         cifra do segredo TOTP (chave mestra do secretbox)
  modulos.py        catálogo de módulos/abas e checagem de rota
  acesso.py         autenticar() e conferir_senha_atual()
  totp.py           RFC 6238 (porta direta de gc backend/totp.py)
  qr.py             QR em SVG data-URI (segno opcional)
  dois_fatores.py   cadastro TOTP, códigos de recuperação, desafio do 2º passo
  tokens.py         tokens de uso único (recuperação e convite)
  email_resend.py   envio via API do Resend (porta de gc)
  email_modelos.py  e-mails de recuperação/convite/teste (porta de gc, marca "Transcritor")
  convites.py       convite por e-mail + recuperação em segundo plano
  rotas.py          APIRouter FastAPI: /login, /api/auth/*, /api/conta/*, /api/contas/admin/*
  cli.py            python -m contas.cli ...
templates/contas/   login.html, recuperar.html, redefinir.html   (páginas sem sessão, HTML puro)
static/contas/      auth.js, auth.css (telas sem sessão), conta.css (telas logadas)
templates/pages/    conta.html, usuarios.html                       (telas logadas, extends layout)
static/js/pages/    conta.js, usuarios.js
```

Banco: `.whisper_data/contas/contas.db` (pasta 0700, arquivo 0600).

## 4. `contas/__init__.py` — constantes e configuração

```python
COOKIE_SESSAO = "wt_sessao"      # HttpOnly
COOKIE_CSRF   = "wt_csrf"        # legível pelo JS
CSRF_HEADER   = "X-WT-CSRF"
COOKIE_LEGADO = "wt_session"     # cookie do auth.py antigo: só é apagado
PAPEL_ADMIN   = "admin"
PAPEL_PUBLICO = "public"
SENHA_MIN = 10
SENHA_MAX = 256
EMAIL_MAX = 254
NOME_MAX  = 120

@dataclass(frozen=True)
class Config:
    sessao_dias: int = 30               # WHISPER_SESSAO_DIAS
    login_max_tentativas: int = 8       # WHISPER_LOGIN_MAX_TENTATIVAS
    trava_minutos: int = 15             # WHISPER_LOGIN_TRAVA_MIN
    reset_minutos: int = 30             # WHISPER_RESET_MIN
    convite_horas: int = 72             # WHISPER_CONVITE_HORAS
    desafio_minutos: int = 5            # WHISPER_2FA_DESAFIO_MIN
    desafio_tentativas: int = 5         # WHISPER_2FA_DESAFIO_TENTATIVAS
    dois_fatores_admin: bool = True     # WHISPER_2FA_ADMIN ("0"/"false"/"nao" desliga)
    resend_api_key: str = ""            # RESEND_API_KEY
    email_from: str = ""                # EMAIL_FROM  ("Nome <endereco>" ou "endereco")
    email_reply_to: str = ""            # EMAIL_REPLY_TO
    public_url: str = ""                # PUBLIC_URL (sem barra final; ex. https://mac.tailnet.ts.net)
    resend_timeout_s: float = 10.0      # RESEND_TIMEOUT_S
    emissor_totp: str = "Transcritor"   # WHISPER_TOTP_EMISSOR

def config() -> Config
    """Lê os.environ A CADA chamada (testes usam monkeypatch.setenv). Valor inválido → padrão.
    public_url sai sem barra final."""

class ContaErro(Exception):
    def __init__(self, mensagem: str, status: int = 400, **extra): ...
    # atributos: .mensagem (str, em português, pronta para a tela), .status (int), .extra (dict)
    # As rotas convertem em JSONResponse({"detail": mensagem, **extra}, status_code=status).
```

Nenhum módulo lê `os.environ` no import (o `.env` é carregado por `whisper-app.py`
e pela CLI antes do primeiro uso).

## 5. Modelo de dados (SQLite) — `contas/db.py`

Mesmo padrão de `videos/db.py`: uma conexão por operação, `RLock` de escrita no
processo, `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=10000`,
migrações em `MIGRATIONS[i]` (versão i → i+1) dentro de `BEGIN IMMEDIATE`,
comando a comando (`_split` por `;` — o esquema não tem `;` em string, e os
triggers abaixo foram escritos para caber nessa regra: ver nota).

```python
DB_NAME = "contas.db"
def set_base_dir(path) -> None          # None = padrão <repo>/.whisper_data/contas
def base_dir() -> str                   # cria a pasta (0700)
def db_path() -> str
MIGRATIONS: list[str]; SCHEMA_VERSION = len(MIGRATIONS)   # = 1 nesta entrega
@contextmanager def read()  -> sqlite3.Connection        # row_factory = sqlite3.Row
@contextmanager def write() -> sqlite3.Connection        # BEGIN IMMEDIATE … COMMIT/ROLLBACK
def schema_version() -> int
def agora() -> float                    # time.time(); ponto único que os testes trocam
```

**Regra de transação (vale para todos os módulos):** nenhuma função pública abre
`db.write()` dentro de outra `db.write()` (duas conexões com BEGIN IMMEDIATE
travam até o busy_timeout). Quem precisa de atomicidade entre tabelas escreve o
SQL dentro de um único `with db.write() as c:`. Contadores (tentativas do
desafio, janela TOTP, teto de convites) são decididos por `UPDATE … WHERE …
RETURNING` dentro da transação — o equivalente do GC às instruções únicas.

`whisper-app.py` **não** chama `contas.db.set_base_dir` no import (o padrão já é
`.whisper_data/contas`), para que o isolamento do `conftest.py` não seja desfeito
por um teste que recarrega o app.

### Migração 1

```sql
CREATE TABLE usuarios (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    email                TEXT    NOT NULL COLLATE NOCASE UNIQUE,   -- sempre gravado normalizado (strip+lower)
    nome                 TEXT    NOT NULL DEFAULT '',
    senha_hash           TEXT,                                     -- NULL = convidado sem senha ainda
    is_admin             INTEGER NOT NULL DEFAULT 0,
    ativo                INTEGER NOT NULL DEFAULT 1,
    criado_em            REAL    NOT NULL,
    criado_por           INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    atualizado_em        REAL    NOT NULL,
    ultimo_login_em      REAL,
    senha_trocada_em     REAL,
    totp_segredo         TEXT,       -- cifrado (contas.cripto); vale só com totp_confirmado_em
    totp_pendente        TEXT,       -- cifrado; cadastro em andamento (não mexe no que vale)
    totp_confirmado_em   REAL,
    totp_ultimo_contador INTEGER     -- última janela aceita (anti-reuso)
);

CREATE TABLE sessoes (
    token_hash        TEXT    PRIMARY KEY,                 -- sha256(token) em hex
    usuario_id        INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    csrf_hash         TEXT    NOT NULL,                    -- sha256(csrf) em hex
    criado_em         REAL    NOT NULL,
    expira_em         REAL    NOT NULL,
    visto_em          REAL    NOT NULL,
    revogado_em       REAL,
    motivo_revogacao  TEXT,                                -- logout | senha | 2fa | admin | desativado | manual
    ip                TEXT,
    user_agent        TEXT                                 -- cortado em 300
);
CREATE INDEX idx_sessoes_usuario ON sessoes(usuario_id) WHERE revogado_em IS NULL;

CREATE TABLE codigos_recuperacao (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    codigo_hash  TEXT    NOT NULL,                         -- sha256 do código normalizado (8 alfanum. maiúsc.)
    criado_em    REAL    NOT NULL,
    usado_em     REAL,                                     -- marca, não apaga (histórico)
    UNIQUE (usuario_id, codigo_hash)
);

CREATE TABLE desafios_2fa (
    token_hash   TEXT    PRIMARY KEY,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    criado_em    REAL    NOT NULL,
    expira_em    REAL    NOT NULL,
    usado_em     REAL,
    tentativas   INTEGER NOT NULL DEFAULT 0,
    ip           TEXT,
    user_agent   TEXT
);
CREATE UNIQUE INDEX idx_desafio_um_por_usuario ON desafios_2fa(usuario_id) WHERE usado_em IS NULL;

CREATE TABLE tokens_senha (                               -- recuperação E convite: um mecanismo só (GC)
    token_hash   TEXT    PRIMARY KEY,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    tipo         TEXT    NOT NULL CHECK (tipo IN ('recuperacao', 'convite')),
    criado_em    REAL    NOT NULL,
    expira_em    REAL    NOT NULL,
    usado_em     REAL
);
CREATE INDEX idx_tokens_usuario ON tokens_senha(usuario_id) WHERE usado_em IS NULL;

CREATE TABLE convites (
    usuario_id     INTEGER PRIMARY KEY REFERENCES usuarios(id) ON DELETE CASCADE,
    enviado_em     REAL,                  -- último envio que SAIU
    tentativas     INTEGER NOT NULL DEFAULT 0,
    ultimo_erro    TEXT,                  -- motivo do último envio que falhou; NULL se saiu
    enviado_por    TEXT,                  -- id de quem pediu (texto) ou 'terminal'
    aceito_em      REAL,                  -- definiu a senha pelo link (só a 1ª vez)
    envios         TEXT    NOT NULL DEFAULT '[]',   -- JSON: timestamps dos envios (teto por hora)
    atualizado_em  REAL    NOT NULL
);

CREATE TABLE usuario_modulos (
    usuario_id     INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    modulo         TEXT    NOT NULL,      -- chave de contas.modulos.CATALOGO
    concedido_em   REAL    NOT NULL,
    concedido_por  INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    PRIMARY KEY (usuario_id, modulo)
);

CREATE TABLE tentativas_login (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    email   TEXT    NOT NULL,             -- normalizado e cortado em 120 caracteres (+ sufixo)
    em      REAL    NOT NULL,
    conta   INTEGER NOT NULL DEFAULT 1    -- 0 = tentativa que a trava já barrou (não conta)
);
CREATE INDEX idx_tentativas_email_em ON tentativas_login(email, em);

CREATE TABLE auditoria (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    em          REAL    NOT NULL,
    tipo        TEXT    NOT NULL CHECK (tipo IN ('Acesso', 'Conta', 'Admin')),
    texto       TEXT    NOT NULL,         -- nunca token, link, segredo, senha nem código
    ator_id     INTEGER,                  -- sem FK: a linha sobrevive à remoção da conta
    ator_nome   TEXT,                     -- congelado (nome ou e-mail no momento)
    alvo_id     INTEGER,
    ip          TEXT,
    user_agent  TEXT
);
CREATE INDEX idx_auditoria_em ON auditoria(em DESC);
CREATE TRIGGER auditoria_sem_update BEFORE UPDATE ON auditoria
    BEGIN SELECT RAISE(ABORT, 'auditoria e somente insercao'); END;
CREATE TRIGGER auditoria_sem_delete_recente BEFORE DELETE ON auditoria
    WHEN old.em > (strftime('%s','now') - 7776000)
    BEGIN SELECT RAISE(ABORT, 'auditoria com menos de 90 dias nao se apaga'); END
```

Nota do `_split`: o corpo do trigger tem `;` interno. `contas/db.py` NÃO usa o
`_split` ingênuo de `videos/db.py`: separa por `;` **fora** de blocos
`BEGIN … END` (ou usa `sqlite3.complete_statement` acumulando linhas). O teste
`test_contas_db.py` confere que os dois triggers existem.

## 6. Módulos de backend — assinaturas exatas

Tipos usados abaixo: `Usuario` (6.2), `Sessao` (6.4). Toda mensagem de
`ContaErro` é em português, pronta para a tela. Datas são epoch em segundos (`float`).

### 6.1 `contas/senhas.py`

```python
SCRYPT_N = 32768; SCRYPT_R = 8; SCRYPT_P = 1; SALT_LEN = 16
SALT_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

def gerar_hash(senha: str) -> str
    # "scrypt:{N}:{R}:{P}${salt}${hex}" — salt = 16 de SALT_CHARS via secrets;
    # hashlib.scrypt(senha.encode(), salt=salt.encode(), n, r, p, maxmem=132*n*r*p).hex()  (dklen 64)
    # Idêntico a werkzeug.generate_password_hash: um hash daqui confere no werkzeug e vice-versa.
def confere(hash_gravado: str | None, senha: str) -> bool
    # Lê n:r:p do próprio hash (troca de custo no futuro não invalida senhas antigas).
    # Aceita também "pbkdf2:sha256:<iter>$salt$hex" (werkzeug). Formato inválido/None → False,
    # gastando o custo de um hash real (gastar_custo) — tempo uniforme. compare_digest.
def gastar_custo(senha: str = "") -> None
    # Confere contra um hash fictício pré-calculado no import (custo igual ao real).
def valida(senha: str) -> None
    # ContaErro 400 "A senha precisa ter pelo menos 10 caracteres."
    # ContaErro 400 "A senha passou do limite: N caracteres, o máximo é 256."
```

### 6.2 `contas/usuarios.py`

```python
@dataclass(frozen=True)
class Usuario:
    id: int; email: str; nome: str; is_admin: bool; ativo: bool; tem_senha: bool
    totp_ativo: bool          # totp_segredo E totp_confirmado_em
    totp_pendente: bool       # totp_pendente não nulo
    totp_confirmado_em: float | None
    criado_em: float; ultimo_login_em: float | None
    @property
    def papel(self) -> str            # "admin" se is_admin, senão "public"
    @property
    def iniciais(self) -> str         # 2 letras do nome; sem nome, 2 do e-mail; maiúsculas
    def publico(self) -> dict
        # {"id","email","nome","iniciais","is_admin","ativo","tem_senha","totp_ativo",
        #  "criado_em","ultimo_login_em"}  — NUNCA hash, segredo ou token.

def normaliza_email(email: str) -> str                 # str(email or "").strip().lower()
def email_valido(email: str) -> bool                   # tem "@", sem espaço, 3..254 chars
def de_linha(linha) -> Usuario                         # sqlite3.Row → Usuario
def obter(usuario_id: int) -> Usuario | None
def por_email(email: str) -> Usuario | None
def linha_por_email(email: str) -> sqlite3.Row | None  # inclui senha_hash (uso de acesso.py)
def listar() -> list[Usuario]                          # admins primeiro, depois nome/e-mail
def contar_admins(ativos: bool = True) -> int
def criar(email: str, nome: str = "", *, is_admin: bool = False, senha: str | None = None,
          modulos: "Iterable[str] | None" = None, por: int | None = None) -> Usuario
    # 400 "Informe um e-mail válido." | 400 nome > 120 | 409 "Já existe uma conta com este e-mail."
    # senha (se dada) passa por senhas.valida. Não-admin sem `modulos` → modulos.PADRAO_NOVO_USUARIO.
    # Grava usuario_modulos na MESMA transação. Audita ("Admin", "Criou a conta de <email>").
def atualizar(usuario_id: int, *, nome: str | None = None, is_admin: bool | None = None,
              ativo: bool | None = None, por: int | None = None) -> Usuario
    # 404 "Conta não encontrada."
    # 400 "Não é possível remover o único administrador ativo." (rebaixar/desativar o último)
    # 400 "Você não pode tirar o seu próprio acesso de administrador." (por == usuario_id e
    #      is_admin=False ou ativo=False)
    # Desativar revoga todas as sessões (motivo 'desativado') e gasta os links de
    #      convite/recuperação pendentes (tokens.redefinir_com_token também recusa conta
    #      inativa). Audita.
def definir_senha(usuario_id: int, senha: str) -> None
    # senhas.valida; grava hash e senha_trocada_em. NÃO revoga sessões (quem chama decide).
def remover(usuario_id: int, *, por: int | None = None) -> None
    # DELETE (CASCADE leva sessões, módulos, tokens, códigos). 404 | último admin 400 |
    # por == usuario_id → 400 "Você não pode remover a sua própria conta." Audita antes de apagar.
    # Conta de administrador → 400 "Não é possível remover uma conta de administrador. Remova o
    #      acesso de administrador antes." (como o GC; o DELETE não tem volta, rebaixar tem).
def marcar_login(usuario_id: int) -> None              # ultimo_login_em = agora
```

### 6.3 `contas/cripto.py` e `contas/qr.py`

```python
# cripto.py
def set_key_path(path) -> None
    # None (padrão) = delega a carousel.secretbox (mesma chave mestra do app).
    # Com caminho = Fernet próprio lendo/criando aquele arquivo (0600). Só para testes (conftest).
def cifrar(texto: str) -> str
def decifrar(token: str | None) -> str | None          # ilegível → None (cadastro a refazer), nunca levanta

# qr.py
def svg_data_uri(texto: str) -> str | None
    # segno.make(texto, error="m").svg_data_uri(scale=6, border=2, dark="#101014", light="#ffffff")
    # Sem segno instalado → None. A tela mostra então o segredo para digitar no aplicativo.
```

`segno` entra em `requirements.txt` (bloco de integração), mas o código e os
testes funcionam sem ele. Ninguém roda `pip install` no venv do repositório
principal — instalar é ação do usuário.

### 6.4 `contas/sessoes.py`

```python
@dataclass(frozen=True)
class Sessao:
    token_hash: str; usuario: Usuario; csrf_hash: str
    criado_em: float; expira_em: float; visto_em: float
    @property
    def id(self) -> str               # token_hash[:16] — identifica a sessão na tela sem expor nada útil

def sha(valor: str) -> str            # sha256 hex de valor.encode("utf-8")
def abrir(usuario_id: int, *, ip: str | None = None, user_agent: str | None = None) -> tuple[str, str]
    # (token, csrf): token_urlsafe(32) e token_urlsafe(24). Grava só os hashes. expira = agora + sessao_dias.
def validar(token: str | None) -> Sessao | None
    # Token vazio ou > 200 chars → None SEM abrir o banco.
    # Válida = não revogada, não expirada, usuário existe e ativo.
    # Atualiza visto_em no máximo 1x por minuto (evita escrita por request).
def csrf_confere(sessao: Sessao, enviado: str | None) -> bool
    # vazio → False; hmac.compare_digest(sha(enviado).encode(), sessao.csrf_hash.encode())
    # (sha antes de comparar: cabeçalho não-ASCII não estoura TypeError → 500).
def renovar_csrf(token_hash: str) -> str             # gera csrf novo, grava hash, devolve em claro
def encerrar(token: str | None, motivo: str = "logout") -> None
def encerrar_por_id(usuario_id: int, sessao_id: str, motivo: str = "manual") -> bool
def encerrar_todas(usuario_id: int, *, exceto_token_hash: str | None = None,
                   motivo: str = "manual") -> int     # quantas caíram
def listar(usuario_id: int) -> list[dict]
    # ativas, mais recente primeiro: {"id","criado_em","visto_em","expira_em","ip","user_agent"}
def contar_ativas(usuario_id: int | None = None) -> int
def purgar() -> int                    # revogadas/expiradas há mais de 7 dias
```

### 6.5 `contas/tentativas.py`

```python
EMAIL_NO_REGISTRO = 120
def chave_email(email: str) -> str     # normaliza; > 120 → corta + "… (+N caracteres)" (GC: não enche disco)
def registrar_falha(email: str) -> None          # conta = 1
def registrar_barrada(email: str) -> None        # conta = 0 (não empurra a soltura — lição do GC)
def travado(email: str) -> bool                  # >= login_max_tentativas falhas em trava_minutos
def minutos_restantes(email: str) -> int
    # janela deslizante: solta quando a N-ésima falha MAIS NOVA sai da janela; teto para cima, piso 1; 0 = livre
def segundos_restantes(email: str) -> int        # para o cabeçalho Retry-After
def frase_espera(email: str) -> str              # "Aguarde N minuto(s): ..." ou ""
def purgar() -> int                              # linhas com mais de 1 dia
```

### 6.6 `contas/auditoria.py`

```python
TIPOS = ("Acesso", "Conta", "Admin")
def registrar(tipo: str, texto: str, *, ator: "Usuario | None" = None, alvo_id: int | None = None,
              ip: str | None = None, user_agent: str | None = None) -> None
    # tipo fora de TIPOS → ValueError (erro de programação). Falha de banco → loga só o NOME
    # da exceção e segue (auditoria nunca derruba o fluxo). texto cortado em 500.
def listar(limite: int = 100, antes_de: int | None = None) -> list[dict]
    # {"id","em","tipo","texto","ator_id","ator_nome","alvo_id","ip"} — mais novas primeiro; limite ≤ 500
def purgar(dias: int = 90) -> int
```

Textos padronizados (para os testes acharem): `"Entrou no sistema"`, `"Saiu do sistema"`,
`"Tentativa de login inválida"`, `"Passou pela senha, aguardando o código"`,
`"Código de verificação incorreto"`, `"Entrou com código de recuperação (N restantes)"`,
`"Trocou a própria senha"`, `"Redefiniu a senha pelo link"`, `"Ativou a verificação em duas etapas"`,
`"Desativou a verificação em duas etapas"`, `"Gerou novos códigos de recuperação"`,
`"Pediu link de recuperação de senha"`, `"Criou a conta de <email>"`,
`"Enviou convite para <email>"`, `"Convite para <email> não saiu: <motivo>"`.

### 6.7 `contas/modulos.py`

```python
@dataclass(frozen=True)
class Modulo:
    chave: str; rotulo: str
    paginas: tuple[str, ...]          # ids de _PAGES de whisper-app
    rotas_pagina: tuple[str, ...]     # casa se path == r ou path.startswith(r + "/"); r terminando em "/" casa por prefixo
    prefixos_api: tuple[str, ...]     # casa por path.startswith(p) (mesma regra de _BEARER_FORBIDDEN_PREFIXES)
    so_admin: bool

CATALOGO: tuple[Modulo, ...] = (
  # concedíveis (a equipe já acessa hoje)
  Modulo("transcricoes",  "Transcrições",        ("transcricoes",),  ("/transcricoes",), (), False),
  Modulo("videos-salvos", "Vídeos salvos",       ("videos-salvos",), ("/videos-salvos",), ("/api/videos-salvos",), False),
  Modulo("biblioteca",    "Biblioteca de Mídia", ("biblioteca",),    ("/biblioteca",), ("/api/media-history",), False),
  Modulo("download",      "Download Avançado",   ("download",),      ("/download",), ("/api/download-advanced", "/api/resolve-playlist"), False),
  Modulo("carrosseis",    "Carrosséis",          ("carrosseis",),    ("/carrosseis", "/c/"), ("/api/carousel",), False),
  # só administrador (aparecem na tela de Usuários como informativo, não marcáveis)
  Modulo("enviar", "Enviar", ("enviar",), ("/enviar",), (), True),
  Modulo("publicas", "Transcrições Públicas", ("publicas",), ("/publicas",), (), True),
  Modulo("assinaturas", "Assinaturas", ("assinaturas",), ("/assinaturas",), (), True),
  Modulo("redes-sociais", "Redes Sociais", ("redes-sociais",), ("/redes-sociais",), (), True),
  Modulo("armazenamento", "Armazenamento", ("armazenamento",), ("/armazenamento",), (), True),
  Modulo("comprimir", "Comprimir Vídeo", ("comprimir",), ("/comprimir",), (), True),
  Modulo("integracoes", "API e Integrações", ("integracoes",), ("/integracoes",), (), True),
  Modulo("admin-ia", "Configurações de IA", ("admin-ia",), ("/admin/ia",), (), True),
  Modulo("usuarios", "Usuários", ("usuarios",), ("/admin/usuarios",), ("/api/contas/admin",), True),
)
CONCEDIVEIS: tuple[str, ...]           # chaves com so_admin=False, na ordem do catálogo
PADRAO_NOVO_USUARIO: tuple[str, ...]   # = CONCEDIVEIS (reproduz o acesso da equipe de hoje)
PAGINAS_SEMPRE: frozenset[str] = frozenset({"conta"})   # Minha conta: todo usuário logado

def chaves() -> list[str]
def obter(chave: str) -> Modulo | None
def catalogo_publico() -> list[dict]            # [{"chave","rotulo","so_admin"}]
def do_usuario(usuario_id: int, is_admin: bool) -> frozenset[str]
    # admin → todas as chaves; senão as concedidas ∩ CONCEDIVEIS
def definir(usuario_id: int, chaves: "Iterable[str]", *, por: int | None = None) -> frozenset[str]
    # chave desconhecida ou só-admin → ContaErro 400 "Módulo inválido: <chave>". Substitui o conjunto. Audita.
def modulo_da_pagina(page_id: str) -> str | None
def paginas_permitidas(modulos: frozenset[str], is_admin: bool) -> frozenset[str]
    # ids de página liberados (inclui PAGINAS_SEMPRE). Admin: todas as páginas do catálogo + PAGINAS_SEMPRE.
def bloqueio(path: str, modulos: frozenset[str], is_admin: bool) -> str | None
    # chave do módulo que barra este path para este usuário, ou None. Admin → sempre None.
    # Não-admin: módulo concedível que ele não tem OU módulo só-admin → devolve a chave.
    # Path que não pertence a módulo nenhum → None (as checagens antigas de admin continuam valendo).
def pagina_inicial(modulos: frozenset[str], is_admin: bool) -> str
    # rota da primeira página permitida na ordem: /transcricoes, /videos-salvos, /biblioteca,
    # /download, /carrosseis; nenhuma → "/conta". Admin → "/transcricoes".
```

As rotas de página ficam em `contas/modulos.py` como texto, sem importar
`whisper-app` (evita import circular). `test_contas_modulos.py` confere que toda
página do catálogo existe em `wa._PAGES` com a mesma rota.

### 6.8 `contas/acesso.py`

```python
def autenticar(email: str, senha: str) -> Usuario
    # Mensagem e custo UNIFORMES (GC security.authenticate):
    #  - senha > SENHA_MAX → gastar_custo + 401 genérico
    #  - travado(email) → registrar_barrada + ContaErro 429
    #      "Muitas tentativas. Aguarde N minutos ou procure o administrador." (extra: retry_after=segundos)
    #  - e-mail inexistente / sem senha / inativo / senha errada → gastar_custo quando preciso,
    #      registrar_falha(email) e, SÓ se a conta existe, auditoria "Tentativa de login
    #      inválida" (sem a senha!) na mesma transação; ContaErro 401 "E-mail ou senha incorretos."
    #      Cada falha chama tentativas.purgar_se_preciso() (no máximo a cada 10 min).
    # Serializado por um threading.Lock do módulo (lição do auth.py antigo: verificações em
    # paralelo multiplicam a velocidade de força bruta), com fila de tamanho fixo: fila cheia
    #      → 429 imediato "Muitas tentativas de entrada agora…", sem gravar nada. Não abre sessão.
def conferir_senha_atual(usuario: Usuario, senha: str) -> None
    # Para operações que decidem o acesso (ligar/desligar 2FA, códigos novos, trocar senha,
    # admin desligar 2FA de outro). Vazio → 400 "Digite sua senha para confirmar.";
    # errada → conta na MESMA trava (GC) e 403 "Senha incorreta."; travado → 429.
```

### 6.9 `contas/totp.py` (porta direta de `gc backend/totp.py`)

```python
TAMANHO_SEGREDO = 20; DIGITOS = 6; JANELA_S = 30; TOLERANCIA = 1
def gerar_segredo() -> str
def codigo_atual(segredo: str, em: float | None = None) -> str
def contador_de(segredo: str, codigo: str, em: float | None = None) -> int | None
    # aceita espaços ("123 456"); qualquer outro caractere invalida; só dígitos ASCII
    # (fullwidth "０８１８０４" → None, não 500); segredo inválido → None
def confere(segredo: str, codigo: str, em: float | None = None) -> bool
def uri_para_aplicativo(segredo: str, email: str, emissor: str = "Transcritor") -> str
```

### 6.10 `contas/dois_fatores.py`

```python
QTD_CODIGOS = 8
def iniciar(usuario_id: int) -> str
    # segredo NOVO em claro; grava cifrado em totp_pendente (não mexe no que vale)
def cancelar(usuario_id: int) -> None
def confirmar(usuario_id: int, codigo: str) -> bool
    # promove pendente → totp_segredo, totp_confirmado_em = agora,
    # totp_ultimo_contador = janela usada (o código da confirmação não serve para entrar depois);
    # na MESMA transação queima os códigos de recuperação do cadastro anterior
def desligar(usuario_id: int) -> None
    # zera os 4 campos TOTP e marca usado_em em todos os códigos de recuperação
def confere(usuario_id: int, codigo: str) -> bool
    # confere E queima a janela: UPDATE ... SET totp_ultimo_contador=? WHERE id=? AND
    # (totp_ultimo_contador IS NULL OR totp_ultimo_contador < ?) RETURNING id
def gerar_codigos(usuario_id: int) -> list[str]
    # invalida os anteriores; 8 códigos "ABCD-1234" (token_hex(4).upper()); grava só sha256 do normalizado
def usar_codigo(usuario_id: int, codigo: str) -> bool  # normaliza (sem hífen/espaço, maiúsc.), uso único
def codigos_restantes(usuario_id: int) -> int
def exige_2fa(usuario: Usuario) -> bool              # is_admin and config().dois_fatores_admin and not totp_ativo
def estado(usuario: Usuario) -> dict
    # {"totp_ativo","totp_pendente","totp_confirmado_em","codigos_restantes","exigido": exige_2fa(usuario),
    #  "admin_exige": config().dois_fatores_admin}  (as telas não prometem perda de acesso com WHISPER_2FA_ADMIN=0)
def desafio_criar(usuario_id: int, *, ip: str | None = None, user_agent: str | None = None) -> str
    # mata desafios pendentes do usuário e cria um novo NA MESMA transação (índice único parcial
    # garante um por usuário); expira em desafio_minutos; devolve o token em claro.
    # O desafio vivo SEM código tentado que ele mata conta 1 falha na trava do e-mail
    # (teto para quem tem a senha e repete o login derrubando o desafio da dona)
def desafio_resolver(token: str, codigo: str, *, ip: str | None = None,
                     user_agent: str | None = None) -> tuple[Usuario, bool]
    # (usuario, por_recuperacao). Mensagem única ContaErro 401 "Código inválido ou expirado."
    # para inexistente/expirado/usado/errado. E-mail trancado (tentativas.travado) → barrada,
    # desafio morto e 429 com frase_espera, antes de olhar o código. Teto: UPDATE tentativas = tentativas+1
    # WHERE token_hash=? AND tentativas < desafio_tentativas RETURNING — sem linha → marca usado e
    # ContaErro 429 "Muitas tentativas. Entre novamente com e-mail e senha." (ou com frase_espera).
    # Código errado → tentativas.registrar_falha(email) (achado D-2 do GC: sem isso, login+5 chutes
    # repetido dá chutes infinitos) + auditoria "Código de verificação incorreto" com o dono, na
    # mesma transação. Desafio inválido não audita (rota anônima; auditoria não se apaga). Aceita TOTP ou código de recuperação. Sucesso → marca usado.
def desafios_purgar() -> int
```

### 6.11 `contas/tokens.py`

```python
TIPOS = ("recuperacao", "convite")
def criar(usuario_id: int, tipo: str = "recuperacao", minutos: int | None = None) -> str
    # minutos None → reset_minutos (recuperação) ou convite_horas*60 (convite).
    # Invalida TODOS os tokens não usados do usuário (qualquer tipo) — dois links válidos dobram a exposição.
def redefinir_com_token(token: str, senha: str) -> int | None
    # senhas.valida(senha) ANTES (senha curta não queima o link — lição do GC);
    # depois, numa única db.write(): consome (UPDATE ... WHERE usado_em IS NULL AND expira_em > agora
    # RETURNING usuario_id, tipo), grava senha_hash/senha_trocada_em, revoga todas as sessões
    # (motivo 'senha'), marca convites.aceito_em se NULL. Audita "Redefiniu a senha pelo link".
    # Devolve usuario_id ou None (inválido/expirado/usado).
def link(token: str, convite: bool = False) -> str
    # f"{public_url}/redefinir-senha?token={token}" (+ "&convite=1"); sem public_url → caminho relativo.
    # O link é um passe para a conta: nunca vai para log, auditoria nem resposta HTTP.
def purgar() -> int                     # usados/expirados há mais de 7 dias
```

### 6.12 `contas/email_resend.py` (porta de `gc backend/email_resend.py`)

```python
URL = "https://api.resend.com/emails"
USER_AGENT = "transcritor/1.0"
PAUSA_ENTRE_TENTATIVAS_S = 1.0
NAO_CONFIGURADO = "E-mail não configurado neste servidor."
@dataclass(frozen=True)
class Resultado: ok: bool; id: str | None = None; motivo: str | None = None
def _pausa(segundos: float) -> None                 # testes trocam por no-op
def configurado() -> bool                           # chave E remetente E public_url http(s)
def nome_remetente_seguro(nome: str) -> str
def remetente() -> str
def mascarar(email: str) -> str                     # "j***@dominio"
def enviar(para: str, assunto: str, html: str, texto: str, *,
           chave_idempotencia: str | None = None, tags: list | None = None) -> Resultado
    # NUNCA levanta. requests.post(URL, ...). Até 2 tentativas com a MESMA Idempotency-Key
    # (só timeout/conexão/429 de ritmo/5xx). Log sem corpo, sem link, sem chave; destino mascarado.
```

### 6.13 `contas/email_modelos.py` (porta de `gc backend/email_modelos.py`)

```python
SISTEMA = "Transcritor"
def recuperacao_de_senha(nome: str, link: str, minutos: int) -> tuple[str, str, str]   # (assunto, html, texto)
def convite(nome: str, quem_convidou: str, link: str, horas: int, *, exige_2fa: bool = False) -> tuple[str, str, str]
def teste_de_configuracao() -> tuple[str, str, str]
```
Mesmo molde do GC (tabelas, estilo inline, sem imagem, preheader, modo escuro),
com as cores do Transcritor (`--blue` de `static/style.css`). Todo dado de pessoa
entra com `html.escape`; nome colapsado em uma linha.

### 6.14 `contas/convites.py`

```python
LIMITE_POR_HORA = 3
NAO_CONFIGURADO = ("O e-mail não está configurado neste servidor. Gere o link pelo terminal: "
                   "python -m contas.cli convite <e-mail>")
TETO = "Já foram enviados {n} convites para esta pessoa na última hora. Espere um pouco antes de enviar de novo."
@dataclass(frozen=True)
class Envio: ok: bool; mensagem: str; barrado: bool = False; id: str | None = None
def configurado() -> bool                           # = email_resend.configurado()
def estado(usuario_id: int) -> dict
    # {"estado": "nenhum"|"enviado"|"expirado"|"falhou"|"aceito", "enviado_em", "tentativas", "ultimo_erro"}
    # "aceito" vence; calculado na leitura (sem varredor)
def estados(ids: "Iterable[int]") -> dict[int, dict]
def reservar(usuario_id: int, por: str | None) -> bool
    # teto de 3/h numa transação; pedido barrado NÃO conta; envio que falha conta
def enviar(usuario: Usuario, *, por: str | None = None, por_nome: str | None = None) -> Envio
    # NUNCA levanta. Ordem do GC: configurado? → reservar → tokens.criar(tipo="convite") →
    # email_modelos.convite → email_resend.enviar → grava enviado_em/ultimo_erro → audita.
def enviar_recuperacao(usuario: Usuario) -> None
    # roda fora da requisição; cria token de recuperação, manda e-mail, audita; nunca levanta
def disparar(tarefa: "Callable[[], None]") -> None  # thread daemon; testes trocam por chamada direta
```

### 6.15 `contas/rotas.py` — ver seção 7. Exporta:

```python
router: APIRouter
CAMINHOS_ABERTOS: frozenset[str]   # = {"/login", "/recuperar-senha", "/redefinir-senha",
                                   #    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
                                   #    "/api/auth/redefinir"}
CSRF_ISENTOS: frozenset[str]       # = {"/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
                                   #    "/api/auth/redefinir"}  (sem sessão ainda; Origin continua valendo)
PREFIXOS_SO_ADMIN: tuple[str, ...] # = ("/api/contas/admin",)
TEMPLATES_DIR: str                 # <repo>/templates/contas
def cookie_seguro(request) -> bool # mesma lógica de whisper-app._cookie_is_secure (X-Forwarded-Proto; não-local = https)
def definir_cookies(resp, token: str, csrf: str, request) -> None
def apagar_cookies(resp) -> None   # wt_sessao, wt_csrf e o legado wt_session
def ip_de(request) -> str | None   # request.client.host se houver (só para registro; não é controle)
```

### 6.16 `contas/cli.py` — ver seção 10.

## 7. Rotas HTTP

Corpo e resposta em JSON (`Content-Type: application/json`). Erro sempre
`{"detail": "<frase>", ...extra}` com o status indicado. Handlers são `def`
síncronos (o FastAPI roda no threadpool — o scrypt não trava o servidor).
Modelos pydantic com todos os campos `str = ""`/opcionais (validação de tipo
vira 422 padrão; regras de negócio viram 400 com `detail`).
Respostas de `/api/auth/*`, `/api/conta*` e `/api/contas/*` levam
`Cache-Control: no-store`.

### 7.1 Páginas sem sessão (servidas por `contas/rotas.py`, HTML puro de `templates/contas/`)

| Método | Caminho | Resposta |
|---|---|---|
| GET | `/login` | `login.html`. Já logado (`request.state.usuario`) → 303 para `pagina_inicial`. |
| GET | `/recuperar-senha` | `recuperar.html` |
| GET | `/redefinir-senha` | `redefinir.html` (o JS lê `?token=` e `?convite=1`). Cabeçalho `Referrer-Policy: no-referrer`. |

Todas com `Cache-Control: no-store`. O arquivo é lido a cada request (sem cache em memória).

### 7.2 API sem sessão (CSRF isento; Origin/Referer continua valendo)

| Método | Caminho | Corpo | 200 | Erros |
|---|---|---|---|---|
| POST | `/api/auth/login` | `{email, senha}` | sem 2FA: `{ok:true, usuario:{publico}, pagina_inicial}` + cookies; com 2FA: `{precisa_2fa:true, desafio:"<token>", minutos:<validade do desafio>}` sem cookies e sem nada sobre a pessoa | 400 "Informe um e-mail válido." / "Digite sua senha para entrar."; 401 "E-mail ou senha incorretos."; 429 + `Retry-After` |
| POST | `/api/auth/2fa` | `{desafio, codigo}` | `{ok:true, usuario, pagina_inicial}` + cookies; por código de recuperação acrescenta `usou_recuperacao:true, codigos_restantes:N` | 401 "Código inválido ou expirado."; 429 |
| POST | `/api/auth/esqueci` | `{email}` | **sempre** `{ok:true, minutos:<reset_minutos>}` (existente, inexistente, limitado) | 400 "Informe um e-mail válido." |
| POST | `/api/auth/redefinir` | `{token, senha}` | `{ok:true}` (não loga sozinho; revoga as sessões) | 400 senha curta/longa (link continua valendo); 400 "Link inválido ou expirado. Peça um novo." |

`esqueci`: com e-mail configurado, `convites.disparar(lambda: convites.enviar_recuperacao(u))`
(resposta não espera o envio: tempo de resposta não pode virar oráculo); sem e-mail,
nenhum token é criado e o log do servidor diz para gerar com
`python -m contas.cli link-recuperacao <e-mail>` (sem link no log). Limites em
memória, silenciosos (não mudam a resposta): 6 pedidos/h por e-mail e 30/h no total.

Login com sucesso (fim das duas etapas): `sessoes.abrir`, `usuarios.marcar_login`,
auditoria "Entrou no sistema", `sessoes.purgar()`, `dois_fatores.desafios_purgar()`,
`tentativas.purgar()`, cookies (7.5).

### 7.3 API com sessão (CSRF obrigatório em POST/PUT/PATCH/DELETE)

| Método | Caminho | Corpo | 200 | Erros |
|---|---|---|---|---|
| POST | `/api/auth/logout` | — | `{ok:true}`; encerra a sessão e apaga os 3 cookies | 401 |
| GET | `/api/auth/csrf` | — | `{ok:true}` + novo cookie `wt_csrf` (renova o hash na sessão); só com `Sec-Fetch-Site` ausente ou `same-origin` | 401; 403 (pedido de outra origem) |
| GET | `/api/conta` | — | `{usuario, seguranca:{estado 6.10}, sessoes:[{id,criado_em,visto_em,expira_em,ip,user_agent,atual}]}` | 401 |
| POST | `/api/conta/nome` | `{nome}` | `{ok:true, usuario}` | 400 (> 120) |
| POST | `/api/conta/senha` | `{senha_atual, senha_nova}` | `{ok:true}` + cookies NOVOS; derruba todas as sessões (inclusive o token atual) e abre outra para quem pediu (`sessoes.girar`); mata links de senha e desafios de 2FA pendentes | 400 validação; 403 "Senha incorreta." (auditado); 429 |
| POST | `/api/conta/sessoes/encerrar` | `{id}` ou `{todas:true}` (todas menos a atual) | `{ok:true, encerradas:N}` | 404 "Sessão não encontrada." |
| POST | `/api/conta/2fa/iniciar` | `{senha}` | `{segredo, uri, qr: "<data:image/svg+xml...>" \| null}` | 400/403/429 de `conferir_senha_atual` |
| POST | `/api/conta/2fa/confirmar` | `{codigo}` | `{ok:true, codigos_recuperacao:[8], seguranca}` + cookies NOVOS; derruba todas as sessões, inclusive o token atual (motivo '2fa'), e abre outra | 400 "Código inválido. Confira o horário do telefone e tente o próximo código." (conta na trava por e-mail e é auditado); 429 trava |
| POST | `/api/conta/2fa/cancelar` | — | `{ok:true, seguranca}` (sem senha, de propósito) | — |
| POST | `/api/conta/2fa/desligar` | `{senha}` | `{ok:true, seguranca}` | 400/403/429 |
| POST | `/api/conta/2fa/recuperacao` | `{senha}` | `{ok:true, codigos_recuperacao:[8], seguranca}` | 400 "Ative a verificação em duas etapas antes de gerar códigos de recuperação."; 403/429 |

Nenhum `segredo`, `uri`, código ou token entra em log/auditoria.

### 7.4 API de administração (`/api/contas/admin/*`)

Exige sessão de admin (senão 403 "Apenas o administrador pode fazer isso.").
Admin sem 2FA com `dois_fatores_admin` ligado → **409**
`{"detail":"Ative a verificação em duas etapas em Minha conta para administrar usuários — o acesso volta na mesma sessão.","precisa_2fa":true}`.
Chave de API Bearer nunca entra (prefixo `/api/conta` está em `_BEARER_FORBIDDEN_PREFIXES`).

| Método | Caminho | Corpo | Resposta | Erros |
|---|---|---|---|---|
| GET | `/api/contas/admin/usuarios` | — | `{usuarios:[{...publico, modulos:[..], convite:{estado}, sessoes_ativas:N}], modulos: catalogo_publico(), email_configurado: bool, admin_exige_2fa: bool, eu: <id>}` | — |
| POST | `/api/contas/admin/usuarios` | `{email, nome?, is_admin?:false, modulos?:[..], enviar_convite?:true}` | **201** `{usuario, convite: {ok, mensagem, barrado} \| null}` (convite null se `enviar_convite` falso; sem e-mail configurado → `{ok:false, mensagem: NAO_CONFIGURADO}`, a conta é criada mesmo assim) | 400; 409 duplicado |
| PATCH | `/api/contas/admin/usuarios/{id}` | `{nome?, is_admin?, ativo?}` | `{usuario}` | 400 último admin/si mesmo; 404 |
| PUT | `/api/contas/admin/usuarios/{id}/modulos` | `{modulos:[..]}` | `{modulos:[..]}` | 400 módulo inválido; 404 |
| POST | `/api/contas/admin/usuarios/{id}/convite` | — | `{ok, mensagem, barrado}` (200 mesmo com ok:false — a tela mostra a mensagem) | 404; 400 "Esta pessoa já tem senha. Use a recuperação de senha." |
| POST | `/api/contas/admin/usuarios/{id}/sessoes/encerrar` | — | `{ok:true, encerradas:N}` | 404 |
| POST | `/api/contas/admin/usuarios/{id}/2fa/desligar` | `{senha}` (a senha DO ADMIN) | `{ok:true}`; solta a trava do e-mail do alvo | 403/429; 404; 400 se o alvo é admin (GC: ninguém mexe no 2FA de outro admin; resgate de admin só pela CLI) |
| DELETE | `/api/contas/admin/usuarios/{id}` | — | `{ok:true}` | 400 si mesmo/último admin; 404 |
| GET | `/api/contas/admin/auditoria?limite=100&antes_de=<id>` | — | `{itens:[...], proximo: <id> \| null}` | — |

Não existe rota que devolva link de convite/recuperação: link sem e-mail só pela CLI.

### 7.5 Cookies

| Nome | Conteúdo | Atributos |
|---|---|---|
| `wt_sessao` | token de sessão (o banco tem só o sha256) | `HttpOnly; SameSite=Lax; Path=/; Max-Age=sessao_dias*86400; Secure` quando `cookie_seguro(request)` |
| `wt_csrf` | token CSRF (o banco tem só o sha256) | igual, **sem** HttpOnly (o JS lê para copiar no cabeçalho) |
| `wt_session` | (legado) | só é apagado (login, logout) |

## 8. Contrato CSRF

1. Vale para requisições autenticadas por **cookie de sessão** em `POST`, `PUT`,
   `PATCH`, `DELETE`. Bearer (chave de API) continua dispensado — o navegador não
   manda `Authorization` cross-site sem preflight e o app não tem CORS.
2. O cabeçalho `X-WT-CSRF` tem que bater com o `csrf_hash` da sessão
   (`contas.sessoes.csrf_confere`). Falta ou diverge → **403**
   `{"detail":"Requisição inválida (CSRF). Recarregue a página."}`.
3. Isentos: `contas.rotas.CSRF_ISENTOS` (rotas que ainda não têm sessão). A
   checagem de Origin/Referer contra o Host, que já existe no middleware, continua
   valendo para TODAS as rotas, inclusive as isentas (cobre o CSRF de login).
4. Front: `static/js/common.js` instala, no topo, um embrulho de `window.fetch`
   que lê `wt_csrf` de `document.cookie` e põe `X-WT-CSRF` em todo método que não
   seja GET/HEAD/OPTIONS para a mesma origem (string relativa, URL do mesmo
   `location.origin`, ou `Request`). Se a resposta for 403 com "CSRF" no `detail`,
   chama `GET /api/auth/csrf` uma vez e repete a requisição uma vez (só quando o
   corpo é reenviável: string, FormData, URLSearchParams, Blob ou ausente).
   Todas as páginas logadas carregam `common.js` antes dos scripts da página
   (`defer` preserva a ordem), então carrosséis, vídeos salvos etc. ficam cobertos
   sem mudança. `static/contas/auth.js` (telas sem sessão) não precisa.
5. Testes: `tests/_asgi.chamar(..., csrf=True)` copia sozinho o cookie `wt_csrf`
   para o cabeçalho quando o método muda estado e o teste não mandou o cabeçalho;
   `csrf=False` desliga (para testar a recusa).

## 9. Middleware de `whisper-app.py` (como passa a autenticar)

`_auth_and_csrf_guard` mantém a ordem e tudo o que já faz (Host permitido →
chave na query → **Bearer** idêntico ao de hoje → Origin/Referer). O ramo do
cookie muda para:

```python
# helpers de módulo (os testes antigos trocam estes por monkeypatch)
def _sessao_do_request(request) -> "contas_sessoes.Sessao | None":
    return contas_sessoes.validar(request.cookies.get(contas.COOKIE_SESSAO))

def _csrf_valido(request, sessao) -> bool:
    return contas_sessoes.csrf_confere(sessao, request.headers.get(contas.CSRF_HEADER))

def _modulos_da_sessao(sessao) -> frozenset:
    return contas_modulos.do_usuario(sessao.usuario.id, sessao.usuario.is_admin)
```

Fluxo do cookie, nesta ordem:

1. Origin/Referer (como hoje).
2. `sessao = _sessao_do_request(request)`; preenche `request.state`:
   - `usuario` = `sessao.usuario` ou `None`
   - `sessao` = `sessao` ou `None`
   - `role` = `"admin"` se `usuario.is_admin`, `"public"` se não-admin, `None` sem sessão
   - `modulos` = `_modulos_da_sessao(sessao)` ou `frozenset()`
3. Sessão + método que muda estado + `path not in contas_rotas.CSRF_ISENTOS` +
   `not _csrf_valido(request, sessao)` → 403 CSRF (via `_guard_error`).
4. Sem sessão e caminho não aberto → 401 (`/api/*`) ou 303 `/login` (como hoje).
   Abertos = `contas_rotas.CAMINHOS_ABERTOS ∪ {"/favicon.ico"}` + `/static/*`
   (substitui `_OPEN_PATHS`; `/api/auth/state` deixa de existir).
5. Bloqueios antigos de não-admin (redes sociais, `/api/admin/ia`,
   `_COOKIE_ADMIN_ONLY_PREFIXES`) — com `"/api/contas/admin"` acrescentado a
   `_COOKIE_ADMIN_ONLY_PREFIXES`.
6. **Módulos** (só não-admin): `mod = contas_modulos.bloqueio(path, modulos, False)`;
   se houver: `/api/*` → 403 `{"detail": "Você não tem acesso ao módulo <rótulo>."}`;
   página → 303 para `contas_modulos.pagina_inicial(modulos, False)`.
7. `_page_redirect_for` (como hoje) e o 413 antecipado da v1.
   (Por fora do porteiro, `_TetoDeCorpo` recusa com 413 corpo acima de 64 KiB em `/api/auth/*`, `/api/conta*`, `/api/contas/*` e nas telas abertas.)

Bearer: `request.state.role = "admin"`, `usuario = None`, `sessao = None`,
`modulos = frozenset(contas_modulos.chaves())`. `_BEARER_FORBIDDEN_PREFIXES`
ganha `"/api/conta"` (cobre `/api/conta/*` e `/api/contas/*`).

Outras mudanças em `whisper-app.py`:

- `import contas` + `from contas import sessoes as contas_sessoes, modulos as contas_modulos,
  rotas as contas_rotas, usuarios as contas_usuarios, dois_fatores as contas_2fa,
  convites as contas_convites`; `app.include_router(contas_rotas.router)` no lugar das rotas de login.
- **Saem**: `serve_login` (`/login`), `/api/auth/state`, `/api/auth/login`, `/api/auth/logout`,
  `/api/auth/password`, `/api/auth/revoke-public`, `LOGIN_FILE`, `_anunciar_senhas_iniciais`
  e a chamada `auth.ensure_initialized()` no lifespan.
- **Lifespan** chama `_contas_no_boot()`: garante o banco (`contas.db.schema_version()`) e, se
  `contas_usuarios.contar_admins() == 0`, imprime uma vez:
  `Nenhuma conta de administrador. Crie a sua: python -m contas.cli criar-admin seu@email`.
  Exceção ali nunca impede o app de subir (mesmo padrão dos outros blocos do lifespan).
- `_role_of`, `_is_admin`, `_require_admin` ficam como estão (leem `request.state.role`).
  `auth.ROLE_ADMIN`/`auth.ROLE_PUBLIC` continuam usados no arquivo (o shim mantém).
- **`/api/me`** passa a devolver:
  ```json
  {"role": "admin|public", "is_admin": bool,
   "usuario": {publico} | null,            // null para Bearer
   "modulos": ["..."], "pagina_inicial": "/transcricoes",
   "precisa_2fa": bool,                    // dois_fatores.exige_2fa(usuario)
   "email_configurado": bool | null}       // só para admin
  ```
  (o campo `sessions` sai).
- `_PAGES` ganha `"conta": ("/conta", "Minha conta", False, "conta")` e
  `"usuarios": ("/admin/usuarios", "Usuários", True, "usuarios")`.
  `_TAB_TO_PAGE` ganha `"account": "conta"`, `"users": "usuarios"`; `_NAV_ICONS`
  ganha `account` (ícone de pessoa) e `users` (ícone de pessoas); `_NAV` ganha o grupo
  `{"label": "Conta", "empty_for_public": False, "items": [_nav_item("account", "Minha conta", "card-conta"),
  _nav_item("users", "Usuários", "card-usuarios", True)]}`. `PAGE_URLS` do common.js é do bloco de front.
- `_render_page(page_id: str, role: str, *, usuario=None, modulos=None) -> HTMLResponse`
  (chamadas antigas `_render_page(pid, role)` continuam valendo). Variáveis novas no template:
  `usuario` (dict `publico()` ou `None`) e `paginas_permitidas` (`frozenset` de ids de página, ou
  `None` = todas — é o caso dos testes e do Bearer). `_registrar_pagina` e as rotas de carrossel
  passam `usuario=request.state.usuario, modulos=request.state.modulos` via `getattr` com padrão.
- Rotas que leem `request.state` usam `getattr(request.state, "usuario", None)` — vários testes
  chamam rotas direto com um `Request` falso que só tem `state.role`.
- `_cookie_is_secure` pode passar a chamar `contas_rotas.cookie_seguro` (mesma lógica).

### 9.1 `auth.py` vira shim

Fica só o que outros módulos usam: `SCRIPT_DIR`, `DATA_DIR`, `ROLE_ADMIN`,
`ROLE_PUBLIC`, `ROLES`, `_atomic_write_json`, `_read_json` (usados por
`apikeys.py` e `webhooks.py`, que **não mudam**). Sai todo o resto (senhas,
sessões, freio). Docstring explicando que a autenticação mora em `contas/` e por
que o arquivo continua existindo.

## 10. CLI — `python -m contas.cli <comando>`

Rodar da raiz do repo. Carrega `.env` da raiz com `carousel.config.load_env_file`
antes de tudo. Erro → mensagem em português no stderr e saída ≠ 0
(`raise SystemExit("...")`). Senha: `getpass` duas vezes (tem que bater) ou
`--senha-stdin` (uma linha do stdin; para scripts e testes).

```python
def main(argv: list[str] | None = None) -> int
```

| Comando | O que faz |
|---|---|
| `criar-admin <email> [--nome N] [--senha-stdin]` | Cria conta admin com senha. Se o e-mail já existe: erro (para promover use `promover`). Imprime "Conta de administrador criada para <email>. Entre em <PUBLIC_URL ou http://127.0.0.1:7860>/login e ative a verificação em duas etapas em Minha conta." |
| `promover <email>` | Torna admin uma conta existente (caminho de resgate). |
| `definir-senha <email> [--senha-stdin]` | Troca a senha e derruba as sessões da pessoa. |
| `link-recuperacao <email> [--enviar]` | Sem `--enviar`: cria token de recuperação e **imprime** o link (`tokens.link`), avisa validade e que os links anteriores morreram. Com `--enviar`: manda pelo Resend e imprime só "enviado (id …) para j***@…" (exige e-mail configurado; sem ele, nenhum token nasce). Audita sem o token. Conta sem senha (convidado) → erro que manda usar `convite` (o link de recuperação mataria o convite e a tela seguiria "Enviado"). |
| `convite <email> [--nome N] [--admin] [--enviar]` | Cria a conta se não existir (sem senha). Sem `--enviar`: imprime o link de convite (`tipo="convite"`, `convite_horas`). Com `--enviar`: `convites.enviar(..., por="terminal")`. Conta que já tem senha → erro "Esta pessoa já tem senha; use link-recuperacao." |
| `listar` | Tabela: id, e-mail, nome, admin, ativo, 2FA, último login, módulos. |
| `desligar-2fa <email>` | Resgate de quem perdeu telefone e códigos. |
| `desativar <email>` / `ativar <email>` | Liga/desliga a conta (respeita o último admin). |
| `email-teste <destino>` | Manda o e-mail de teste do Resend. |

A CLI é o único lugar que imprime link de senha — quem roda já tem o terminal
do servidor (mesmo raciocínio de `gc backend/cli.py::link_recuperacao`).

## 11. Telas

Textos em português, mesmo tom das telas atuais. Acessibilidade: `<label>` em
todo campo, `aria-live="polite"` nas mensagens, foco no primeiro campo e no
erro, `autocomplete` correto (`username`, `current-password`, `new-password`,
`one-time-code`), botão de mostrar senha como no `login.html` atual. Reusar as
classes `login-*` de `static/style.css` (as telas sem sessão) e `card`, `btn`,
`btn-secondary`, `field`, `pub-input`, `pub-msg`, `pub-section` (as logadas). Tema
claro/escuro igual ao resto (script de tema no `<head>`).

### 11.1 Sem sessão (`templates/contas/*.html` + `static/contas/auth.js` + `static/contas/auth.css`)

HTML puro (não é Jinja), sem `common.js`, sem script inline com dado; um só
`auth.js` que lê `document.body.dataset.tela` (`login`, `recuperar`, `redefinir`).

- **Login** (`/login`): etapa 1 e-mail + senha → `POST /api/auth/login`. Se
  `precisa_2fa`, troca para a etapa 2 na mesma tela: um campo "Código do
  aplicativo ou código de recuperação" (`inputmode="text"`,
  `autocomplete="one-time-code"`), "Voltar" (volta para a etapa 1). Sucesso →
  `location.replace(pagina_inicial)`; se `usou_recuperacao`, guarda em
  `sessionStorage` um aviso para a próxima tela ("Você entrou com um código de
  recuperação; restam N"). 429 mostra a frase do servidor. Link "Esqueci minha
  senha" → `/recuperar-senha`. Rodapé: "Não tem acesso? Peça ao administrador."
  (sem cadastro público).
- **Recuperar** (`/recuperar-senha`): e-mail → `POST /api/auth/esqueci` → sempre a
  mesma mensagem: "Se houver uma conta com este e-mail, enviamos um link que vale
  por N minutos. Confira também o spam. Sem e-mail? Peça o link ao administrador."
- **Redefinir / aceitar convite** (`/redefinir-senha?token=…[&convite=1]`): o JS lê
  o token, remove-o da barra de endereço com `history.replaceState` e guarda só em
  memória. Título "Crie sua senha" (convite) ou "Crie uma nova senha". Dois campos
  (nova + repetir, conferidos no cliente, mínimo 10). `POST /api/auth/redefinir`;
  sucesso → "Senha criada. Entre com seu e-mail e a senha nova." + botão para
  `/login`. Sem token na URL → mensagem "Link incompleto. Peça um novo." e link
  para `/recuperar-senha`.

`login.html` da raiz é **apagado** (substituído por `templates/contas/login.html`).

### 11.2 Logadas (extends `layout.html`; aparecem no menu)

- **Minha conta / Segurança** (`/conta`, `templates/pages/conta.html`, card
  `id="card-conta"`, script `js/pages/conta.js`, css `contas/conta.css` via
  `{% block head %}`), dados de `GET /api/conta`:
  - Perfil: nome (editável), e-mail (só leitura), papel.
  - Senha: atual + nova + repetir → `/api/conta/senha`.
  - Verificação em duas etapas (porta do fluxo de `Seguranca.jsx`): estado; "Ativar"
    pede a senha → mostra QR (ou o segredo quando `qr` é null) + campo do código →
    confirmar → mostra os 8 códigos de recuperação UMA vez, com "Copiar" e "Baixar
    .txt", e aviso de que as outras sessões caíram. "Trocar de aparelho" = iniciar de
    novo (o antigo vale até confirmar). "Cancelar cadastro". "Desativar" (pede senha).
    "Gerar novos códigos" (pede senha; mostra os novos uma vez). Se
    `seguranca.exigido`, faixa: "Como administrador, ative a verificação em duas
    etapas para gerenciar usuários."
  - Sessões ativas: lista (aparelho pelo user agent, criada, último uso, "este
    aparelho"), "Encerrar" por linha, "Encerrar todas as outras".
- **Admin > Usuários** (`/admin/usuarios`, `templates/pages/usuarios.html`, card
  `id="card-usuarios"`, script `js/pages/usuarios.js`; modais no
  `{% block modals %}` — fora do `.app-shell`), dados de `GET /api/contas/admin/usuarios`:
  - Tabela: nome/e-mail, papel, ativo, 2FA, convite (estado), último login, sessões,
    ações (menu): editar módulos, tornar/remover admin, ativar/desativar, reenviar
    convite, encerrar sessões, desligar 2FA (pede a senha do admin), remover
    (confirmação com o e-mail digitado).
  - "Novo usuário" (modal): e-mail, nome, "administrador", checkboxes dos módulos
    concedíveis (os só-admin aparecem desmarcados e desabilitados com "só
    administrador"), "Enviar convite por e-mail" (desabilitado com explicação quando
    `email_configurado` é falso: "gere o link no terminal: python -m contas.cli convite <e-mail>").
  - Aba/aba secundária "Auditoria": `GET /api/contas/admin/auditoria`, paginação "Carregar mais".
  - 409 `precisa_2fa` → estado vazio com o texto do servidor e botão para `/conta`.
- **`layout.html`**: o loop do menu respeita `paginas_permitidas`
  (`{% if paginas_permitidas is none or it.page in paginas_permitidas %}`); a
  caixa de sessão mostra iniciais + nome (ou e-mail) e "Administrador"/"Equipe",
  e o nome vira link para `/conta`. No modal de Configurações, a seção "Área
  Pública (funcionários)" perde as senhas compartilhadas e o "Desconectar
  funcionários"; fica o "Link para os funcionários" (`pub-link` + `copyPublicLink`)
  e um botão "Gerenciar usuários e acessos" → `/admin/usuarios`.
- **`common.js`**: embrulho de `fetch` (seção 8); `loadSession()` usa o novo
  `/api/me` (`usuario.iniciais`, `usuario.nome || usuario.email`); `doLogout()` com
  texto "Você vai precisar entrar com e-mail e senha de novo."; saem
  `changePassword` e `revokePublicSessions`; `_refreshPublicPanel` deixa de usar
  `_me.sessions`; `PAGE_URLS` ganha `conta` e `usuarios`. Não declarar em
  `common.js` nome que exista em `pages/*.js` (o `tests/test_paginas.py` confere).

## 12. Migração do sistema antigo (o que acontece no dia)

1. Deploy do código: ninguém consegue entrar (cookie mudou de nome; `auth.json`
   é ignorado). O terminal mostra o aviso de "nenhuma conta de administrador".
2. O dono roda `python -m contas.cli criar-admin seu@email`, entra, ativa o 2FA.
3. Em Admin > Usuários cria/convida a equipe (com Resend) ou gera os links com
   `python -m contas.cli convite <email>` e entrega pelo canal de sempre.
4. Os arquivos `auth.json` e `sessions.json` ficam parados no disco; podem ser
   apagados à mão depois (ficam na lista "esperados" do `storage.py`, então não
   aparecem como sobra). `storage.py` ganha `"contas"` nos esperados.
5. `.env.example` e `README.md` documentam `RESEND_API_KEY`, `EMAIL_FROM`,
   `EMAIL_REPLY_TO`, `PUBLIC_URL`, `WHISPER_SESSAO_DIAS`, `WHISPER_2FA_ADMIN` e os
   comandos da CLI.

## 13. Testes esperados

Rodar sempre com:
`cd ~/Projects/pessoal/whisper-transcritor-login && ~/Projects/pessoal/whisper-transcritor/venv/bin/python -m pytest -q`

### 13.0 Infra comum (bloco testes-legados entrega; todos usam)

- `tests/conftest.py` — fixture **autouse** `_contas_isoladas(tmp_path_factory)`:
  `contas.db.set_base_dir(<tmp>/contas)` e `contas.cripto.set_key_path(<tmp>/.k)`
  antes de cada teste; volta a `None` depois. Insere a raiz do repo no `sys.path`.
  A guarda de sessão passa a conferir também que `.whisper_data/contas` não foi
  criado/alterado pela suíte.
- `tests/_asgi.py` — `chamar(app, method, path, headers=None, body=b"", cookies=None, csrf=True)`
  (ver 8.5); helper `json_corpo(dados) -> (bytes, headers)` para POST JSON.
- `tests/_contas.py` — helpers:
  ```python
  def criar_usuario(papel: str = "public", *, email: str | None = None, nome: str = "",
                    senha: str | None = None, modulos=None, totp: bool = False) -> "Usuario"
      # papel "admin" → is_admin. email None → único (f"{papel}-{n}@teste.local").
      # totp=True → liga 2FA com segredo conhecido (devolve-o em usuario_totp_segredo(u.id)).
  def sessao(papel: str = "public", **kw) -> dict
      # cria usuário (sem senha, para não pagar scrypt) e abre sessão;
      # devolve cookies {"wt_sessao": token, "wt_csrf": csrf}
  def sessao_de(usuario) -> dict
  def usuario_totp_segredo(usuario_id: int) -> str
  def codigo_totp(segredo: str, deslocamento: int = 0) -> str   # janela atual + deslocamento
  ```

### 13.1 Testes novos (bloco testes-novos)

| Arquivo | O que prova |
|---|---|
| `test_contas_senhas.py` | formato `scrypt:32768:8:1$<16>$<128 hex>`; hash de referência calculado com `hashlib.scrypt` à mão confere (compatível com werkzeug); salt aleatório; aceita `pbkdf2:sha256:`; senha > 256 recusada; mensagens de `valida`; `confere(None, x)` é False. |
| `test_contas_db.py` | migração cria todas as tabelas e índices, `user_version == 1`, arquivo 0600, pasta 0700; triggers bloqueiam UPDATE e DELETE recente na auditoria; DELETE de linha com mais de 90 dias passa; banco mais novo que o app → erro claro. |
| `test_contas_usuarios.py` | criar/duplicado (case-insensitive)/e-mail inválido; módulos padrão do não-admin; último admin não é rebaixado/desativado/removido; admin não tira o próprio acesso; desativar derruba sessões; `publico()` sem segredo. |
| `test_contas_sessoes.py` | banco guarda só sha256 (o token não aparece em nenhuma coluna); validar/expirar/revogar; usuário desativado invalida; `csrf_confere` (certo, errado, vazio, não-ASCII sem exceção); `encerrar_todas` poupa a atual; `visto_em` não grava a cada chamada. |
| `test_contas_tentativas.py` | trava após 8; janela deslizante (minutos restantes certos com `db.agora` trocado); barrada não conta; e-mail gigante cortado; senha certa durante a trava → 429. |
| `test_contas_totp.py` | vetores da RFC 6238 (SHA1, segredo "12345678901234567890"); tolerância ±1; espaço aceito; letra/fullwidth recusados sem exceção; URI `otpauth://` com emissor. |
| `test_contas_dois_fatores.py` | iniciar não liga; confirmar liga e queima a janela; mesmo código não entra duas vezes; trocar aparelho mantém o antigo até confirmar; desligar queima códigos; código de recuperação uso único e com/sem hífen; desafio: um por usuário, teto de 5, 429, erro conta na trava por e-mail, expira. |
| `test_contas_tokens.py` | uso único; expirado; senha curta não queima; novo token invalida o anterior; redefinir revoga sessões e marca convite aceito; `link()` com e sem PUBLIC_URL. |
| `test_contas_email.py` | `configurado()` exige os 3; `requests.post` trocado: sucesso, 4xx sem repetir, 5xx repete com a MESMA Idempotency-Key, timeout; logs (caplog) sem link/token/chave; modelos escapam nome e não quebram linha. |
| `test_contas_convites.py` | teto 3/h; barrado não conta; falha conta; estados (nenhum/enviado/expirado/falhou/aceito); sem configuração não cria token. |
| `test_contas_modulos.py` | catálogo bate com `wa._PAGES` (rota e id); `bloqueio` para cada módulo concedível (página e API) e None para admin; `pagina_inicial`; `definir` recusa só-admin e desconhecido. |
| `test_contas_http.py` | via `chamar`: login sem 2FA (cookies HttpOnly/SameSite=Lax/Path=/; `wt_csrf` sem HttpOnly; Secure só em https/X-Forwarded-Proto); login com 2FA (etapa 1 sem cookie; etapa 2 entra; código de recuperação devolve restantes); mensagens iguais para e-mail inexistente e senha errada; 429 com Retry-After; logout; CSRF: sem cabeçalho 403, errado 403, certo 200, rotas isentas passam, Origin evil continua 403; Bearer em `/api/conta` e `/api/contas/admin` → 403; `esqueci` responde igual com e sem conta e não cria token sem e-mail; `redefinir`; `/api/conta*` (nome, senha, sessões, 2FA completo); admin: 401/403/409 `precisa_2fa`/200, criar 201 e 409, PATCH/PUT/DELETE com as proteções; módulos: não-admin sem `carrosseis` → `/api/carousel` 403 e `/carrosseis` 303 para a página inicial, menu sem o item; `/api/me` no formato novo; `/login` logado → 303; nenhuma resposta contém token de recuperação. |
| `test_contas_cli.py` | `main([...])`: criar-admin com `--senha-stdin` (monkeypatch `sys.stdin`), duplicado sai ≠ 0, listar, link-recuperacao imprime link válido e mata o anterior, convite sem `--enviar` imprime link de convite, desligar-2fa, desativar respeita último admin. |
| `test_contas_front.py` | `/login`, `/recuperar-senha`, `/redefinir-senha` servem HTML com `no-store`, sem `common.js`, com `contas/auth.js`; `node --check static/contas/auth.js` (skip sem node); `conta` e `usuarios` renderizam com `card-conta`/`card-usuarios` e seus scripts; `common.js` contém o embrulho com `X-WT-CSRF`; `login.html` da raiz não existe mais; nenhum template referencia `/api/auth/password` ou `revoke-public`. |

### 13.2 Adaptação dos testes existentes (bloco testes-legados)

Trocar as fixtures que mexiam em `auth.AUTH_FILE`, `auth.SESSIONS_FILE`,
`auth._sessions`, `auth._failures`, `auth._locked_until`, `auth.set_password`,
`auth.create_session(role)` e `auth.COOKIE_NAME` por `tests/_contas.py`
(`sessao(role)` devolve o dict de cookies). Arquivos:
`test_api_auth.py`, `test_api_integracoes.py`, `test_api_v1.py`,
`test_car_v2_http.py`, `test_videos_salvos.py`, `test_auditoria_correcoes.py`,
`test_carousel_routes.py` (o `_guard` passa a trocar `app._sessao_do_request`,
`app._csrf_valido` e `app._modulos_da_sessao`; o teste do lifespan troca
`app._contas_no_boot` em vez de `app.auth.ensure_initialized`).
`test_auth_and_runner.py`: os testes de `auth.py` (hash, sessão, freio) saem —
estão cobertos por `test_contas_*`; os do runner ficam intactos.
`test_auditoria_correcoes.py`: `test_senha_certa_entra_mesmo_apos_muitas_erradas`,
`test_login_bem_sucedido_nao_zera_o_historico_de_falhas` e
`test_login_aceita_senha_com_espacos_nas_pontas` são reescritos para o modelo novo
(trava por e-mail; a barrada não empurra a soltura; senha não é aparada).
`app.auth.ROLE_ADMIN`/`ROLE_PUBLIC` continuam existindo (shim) — testes que só usam
isso (`test_paginas`, `test_kb_api`, `test_carousel_front`) não mudam.

## 14. Blocos de implementação (arquivos disjuntos)

| Bloco | Arquivos (só estes) |
|---|---|
| `nucleo` | `contas/__init__.py`, `contas/db.py`, `contas/senhas.py`, `contas/usuarios.py`, `contas/sessoes.py`, `contas/tentativas.py`, `contas/auditoria.py`, `contas/cripto.py`, `contas/modulos.py`, `contas/acesso.py` |
| `dois-fatores` | `contas/totp.py`, `contas/qr.py`, `contas/dois_fatores.py` |
| `email-tokens` | `contas/tokens.py`, `contas/email_resend.py`, `contas/email_modelos.py`, `contas/convites.py` |
| `rotas-cli` | `contas/rotas.py`, `contas/cli.py` |
| `integracao` | `whisper-app.py`, `auth.py`, `storage.py`, `requirements.txt`, `.env.example`, `README.md` |
| `front-publico` | `templates/contas/login.html`, `templates/contas/recuperar.html`, `templates/contas/redefinir.html`, `static/contas/auth.js`, `static/contas/auth.css`, `login.html` (apagar) |
| `front-logado` | `templates/layout.html`, `static/js/common.js`, `templates/pages/conta.html`, `templates/pages/usuarios.html`, `static/js/pages/conta.js`, `static/js/pages/usuarios.js`, `static/contas/conta.css` |
| `testes-legados` | `tests/conftest.py`, `tests/_asgi.py`, `tests/_contas.py`, `tests/test_api_auth.py`, `tests/test_auth_and_runner.py`, `tests/test_auditoria_correcoes.py`, `tests/test_api_integracoes.py`, `tests/test_api_v1.py`, `tests/test_car_v2_http.py`, `tests/test_videos_salvos.py`, `tests/test_carousel_routes.py` |
| `testes-novos` | `tests/test_contas_senhas.py`, `tests/test_contas_db.py`, `tests/test_contas_usuarios.py`, `tests/test_contas_sessoes.py`, `tests/test_contas_tentativas.py`, `tests/test_contas_totp.py`, `tests/test_contas_dois_fatores.py`, `tests/test_contas_tokens.py`, `tests/test_contas_email.py`, `tests/test_contas_convites.py`, `tests/test_contas_modulos.py`, `tests/test_contas_http.py`, `tests/test_contas_cli.py`, `tests/test_contas_front.py` |

Dependências só de contrato (ninguém espera ninguém): `dois-fatores`,
`email-tokens` e `rotas-cli` importam funções do `nucleo` pelas assinaturas da
seção 6; `integracao` importa `contas.*`; os dois blocos de front dependem só das
rotas e JSON da seção 7; os testes, de tudo. A suíte completa só fecha verde
depois que todos terminarem — cada bloco confere o próprio pedaço (`py_compile`,
`node --check`, import do módulo, testes que já dá para rodar) e diz o que não
pôde rodar.

Regras para todos os blocos: comentários e textos em português, no estilo do
código existente (o comentário explica o PORQUÊ); nada de dependência nova além
de `segno` opcional; nenhum token, link, senha, segredo ou código em log,
auditoria ou resposta que não seja a própria tela da pessoa; não fazer commit.
