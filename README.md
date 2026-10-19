# 🎙️ Whisper Transcritor

Transcritor de áudio e vídeo **100% local** usando [OpenAI Whisper](https://github.com/openai/whisper). Nenhum dado sai do seu computador.

---

## ✨ Funcionalidades

- 📁 Upload de múltiplos arquivos em fila
- 🎤 Gravação direta do microfone
- 📊 Histórico persistente de todas as transcrições
- 🔄 Página atualiza automaticamente — sem precisar dar refresh
- ⬇️ Download em **TXT, SRT, Timestamps e JSON**
- 🌍 Suporte a múltiplos idiomas (PT, EN, ES, FR, DE, IT, JP, ZH)
- 🤖 Modelos: `tiny`, `base`, `small`, `medium`, `large-v3`, `turbo`
- 🔇 Filtro de vícios de linguagem ("né", "hmm", "ã...", etc.)
- 🔗 Download por URL (YouTube, Vimeo, TikTok…) e **Google Drive** — cole o link de um arquivo público (`Qualquer pessoa com o link`) para baixar ou transcrever
- 📱 **Aba Redes Sociais** — coleta reels/posts de perfis do Instagram via [ego lite](https://lite.ego.app) (sua sessão logada), mostra um mosaico 9:16 com métricas ricas (views, likes, comentários, **ER**), e deixa você selecionar o que **baixar** e **transcrever** em lote
- 📡 **Assinaturas** — acompanhe um canal do YouTube ou perfil de Instagram/TikTok/Facebook: quando sair conteúdo novo, o sistema baixa e transcreve sozinho
- 🗜️ **Compressão de vídeo/áudio** — reduz o tamanho dos arquivos do acervo mantendo o vídeo assistível (no Apple Silicon usa o chip de mídia: rápido e sem brigar com o Whisper pela CPU)
- 🔁 **Fallback de download** — se um jeito de baixar falha, o sistema tenta outros automaticamente (resolve a maior parte das quebras do YouTube)
- ⏸️ **Pausar e retomar** downloads longos, sem perder o que já baixou
- 🎛️ **Formatos de saída** — MP4/MKV/WebM para vídeo, MP3/M4A/WAV/Opus para áudio

---

## 📡 Assinaturas

Cadastre um canal/perfil na aba **Assinaturas** e o sistema passa a acompanhá-lo.

Duas travas evitam surpresa desagradável:

1. **A primeira checagem não baixa nada** por padrão. Assinar um canal com 800
   vídeos e ver 800 downloads entrarem na fila seria desastroso — o que já
   existe é apenas marcado como visto. Trazer os N mais recentes é uma escolha
   explícita no cadastro.
2. **Teto por checagem**: uma rajada de uploads não vira uma avalanche. O que
   passar do teto fica para a checagem seguinte (nada se perde).

O YouTube é consultado via yt-dlp (sem baixar nada, só a listagem); Instagram,
TikTok e Facebook usam o ego lite — que precisa estar aberto e logado.

---

## 🗜️ Compressão

Na **Biblioteca de Mídia**, selecione arquivos e clique em **Comprimir**. Três
níveis (leve/médio/forte); o diálogo mostra a estimativa real antes de confirmar.

- O original só é substituído **no fim**, e apenas se o resultado ficou menor.
- Se o arquivo **já está compacto**, o sistema recusa — recodificar pioraria a
  qualidade sem ganho de espaço.
- Requer **ffmpeg** (o `./install.sh` já instala).

---

## 🖥️ Requisitos

- macOS (testado) ou Linux
- Python 3.10+ (o `yt-dlp-ejs`, usado para baixar do YouTube, exige 3.10+) — `./install.sh` detecta e instala isso automaticamente
- SQLite **3.35+** ligado a esse Python (as contas usam `UPDATE … RETURNING`). O dos Pythons de python.org/Homebrew e o do Ubuntu 22.04/Debian 12 em diante servem; o do Ubuntu 20.04 (3.31) não. `./install.sh` confere e o app se recusa a abrir o banco de contas com um mais velho
- ffmpeg — `./install.sh` também cuida disso
- **[ego lite](https://lite.ego.app)** — opcional, necessário **apenas** para a aba **Redes Sociais** (Instagram). Instale e faça login no instagram.com uma vez.

---

## 🚀 Instalação

### 1. Clonar o repositório

```bash
git clone https://github.com/grupodigitalizei/whisper-transcritor.git
cd whisper-transcritor
```

### 2. Rodar o script de instalação

```bash
./install.sh
```

Esse script resolve sozinho as fricções mais comuns de instalar isso num
ambiente novo (servidor Linux limpo, outro Mac, etc.):

- detecta o Python disponível e **prefere a faixa 3.10–3.12** quando existir
  mais de uma versão instalada — Python muito recente (3.13+) costuma ficar
  meses sem build pronto (wheel) de torch/openai-whisper no PyPI, e o
  `pip install` trava tentando compilar do zero ou falha;
- instala o **ffmpeg** (via `apt`/`brew`, conforme o sistema) se não estiver presente;
- em Debian/Ubuntu, instala o pacote **`python3.X-venv`** — o módulo `venv` é
  separado do Python principal nessas distros, e sem ele `python3 -m venv`
  cria um ambiente quebrado, sem `pip` (erro "ensurepip is not available");
- cria o `venv/` (recriando se um anterior estiver quebrado) e instala tudo
  de `requirements.txt` lá dentro.

É seguro rodar mais de uma vez — pula o que já está instalado.

Se seu sistema tiver mais de um Python instalado e quiser forçar um específico:
```bash
PYTHON_BIN=python3.11 ./install.sh
```

<details>
<summary><strong>Instalação manual</strong> (se preferir não usar o script, ou estiver num sistema que ele não cobre)</summary>

**Ffmpeg:**
```bash
# macOS
brew install ffmpeg

# Linux (Ubuntu/Debian)
sudo apt update && sudo apt install ffmpeg
```

**Ambiente virtual e dependências:**
```bash
python3 -m venv venv
./venv/bin/python -m pip install -r requirements.txt
```

> **Nota:** Na primeira execução, o Whisper vai baixar o modelo escolhido automaticamente. O modelo `turbo` (~800 MB) é o recomendado.

</details>

> **Importante:** use sempre `./venv/bin/python`, nunca o `python3` do sistema. O
> `yt-dlp` (usado para baixar do YouTube) precisa de atualizações frequentes —
> rodando fora do venv, o botão "Atualizar agora" da tela inicial tenta
> atualizar o Python errado (o do sistema) e falha silenciosamente.
> Como rede de segurança, o app **se re-executa automaticamente** no Python do
> venv se for iniciado com o interpretador errado.

### 3. (Opcional) Miniaturas no Excel da aba Redes Sociais

A exportação para Excel funciona sem nada extra (`openpyxl` já está no
`requirements.txt`). Para incluir as **miniaturas dos posts** dentro do `.xlsx`,
instale o Pillow:

```bash
./venv/bin/python -m pip install Pillow
```

---

## ▶️ Executar

```bash
./venv/bin/python whisper-app.py
```

Abra o navegador em: **http://127.0.0.1:7860**

### Manter o yt-dlp atualizado

O YouTube muda seu player com frequência, e uma versão antiga do `yt-dlp`
costuma quebrar **todos** os downloads de uma vez. Para atualizar manualmente:

```bash
./venv/bin/python -m pip install -U yt-dlp yt-dlp-ejs
```

A tela inicial do app também avisa automaticamente quando há uma versão mais
nova disponível, com um botão de atualização — mas ele só funciona
corretamente se o app estiver rodando via `./venv/bin/python` (veja a nota
acima).

---

## 🔐 Acesso: contas, módulos e Área Pública

Cada pessoa entra com **o próprio e-mail e senha** (não existe mais senha
compartilhada). Não há cadastro público: o administrador cria ou convida as
contas. O modelo é o do GC Digital Care, portado para FastAPI + SQLite
(pacote `contas/`, banco `.whisper_data/contas/contas.db`).

| Conta | Quem usa | O que vê |
|-------|----------|----------|
| **Administrador** | você | **Tudo** — todo o acervo, privado e público, mais Configurações, Redes Sociais e *Conta → Usuários* |
| **Equipe** (não-admin) | funcionários | **Só o que você marcou como Público**, e só nas abas (módulos) liberadas na conta dela |

Todas as contas da equipe compartilham o **mesmo acervo público** — como era com
a senha única. O que muda é que cada pessoa tem login próprio, pode ser
desativada sozinha, e você escolhe quais abas ela vê.

**Segurança do login** (resumo; o porquê de cada item está nos comentários de `contas/`):

- senha com no mínimo 10 caracteres, guardada como hash **scrypt** (formato do
  werkzeug: `scrypt:32768:8:1$salt$hash`), nunca em texto;
- sessão no servidor: o cookie `wt_sessao` (HttpOnly) leva o token e o banco
  guarda só o sha256 dele; vale **30 dias** (`WHISPER_SESSAO_DIAS`);
- proteção CSRF: toda ação que muda algo precisa do cabeçalho `X-WT-CSRF`
  com o token da sessão (o `common.js` põe sozinho), além da checagem de Origin;
- **trava por e-mail**: 8 senhas erradas em 15 min trancam aquele e-mail por
  15 min — inclusive com a senha certa; o link de recuperação e os comandos de
  resgate `definir-senha` e `desligar-2fa` (e o "Desligar verificação em duas
  etapas" de Conta > Usuários) soltam a trava na hora;
- **verificação em duas etapas (TOTP)** em *Minha conta*: QR para o aplicativo
  autenticador (Google Authenticator, 1Password…), 8 códigos de recuperação de
  uso único; o administrador **precisa** dela para abrir *Conta → Usuários*
  (`WHISPER_2FA_ADMIN=0` desliga essa exigência). Com o 2FA ligado, **trocar de
  aparelho e desligar** pedem a senha **e** um código (do aplicativo ou de
  recuperação), e **gerar códigos novos** pede a senha e um código do aplicativo;
- **código errado depois da senha certa** manda um alerta por e-mail para a dona da
  conta (no máximo 1 por hora; só com o e-mail configurado) — sinal de senha vazada;
- **ações de administrador que mudam quem administra** — criar um admin, tornar ou
  tirar alguém de admin, desativar ou reativar um admin — pedem a **senha de quem
  faz**. O 2FA de outra pessoa sai pela tela só se ela não for admin (nem tiver
  deixado de ser há menos de 30 dias); o de um admin, só pelo terminal;
- **IP de origem** (auditoria e sessões): o `X-Forwarded-For` só é lido com
  `WHISPER_TRUST_PROXY=1` (desligado, todo acesso pelo túnel aparece como 127.0.0.1,
  mas ninguém forja o IP); ligue só atrás de um proxy que grava o cabeçalho;
- auditoria (entradas, falhas, trocas de senha, 2FA, ações de admin) em
  *Conta → Usuários → Auditoria* — somente inserção, nunca guarda senha, token
  nem link.

### Primeiro acesso (migração da senha compartilhada)

No dia da troca, ninguém consegue entrar até você criar a sua conta:

1. Atualize o código, reinstale as dependências (entrou o `segno`, do QR code
   do 2FA) e reinicie o app:
   ```bash
   ./venv/bin/python -m pip install -r requirements.txt
   ```
   O terminal mostra
   `Nenhuma conta de administrador. Crie a sua: cd <pasta do app> && <python do venv> -m contas.cli criar-admin seu@email`
   (com os caminhos reais desta máquina: o `python3` do sistema no macOS não tem
   `hashlib.scrypt` e não serve).
   A senha antiga e as sessões antigas deixam de valer (o cookie mudou de nome).
2. Da raiz do repositório, crie a sua conta (a senha é pedida no terminal, duas vezes):
   ```bash
   ./venv/bin/python -m contas.cli criar-admin seu@email --nome "Seu Nome"
   ```
3. Entre em `/login`, abra **Minha conta** e ative a **verificação em duas
   etapas** (guarde os códigos de recuperação).
4. Em **Conta → Usuários**, crie a conta de cada pessoa da equipe e marque os
   módulos dela. Com e-mail configurado (abaixo), ela recebe um convite para
   criar a senha; sem e-mail, gere o link no terminal e mande pelo canal de
   sempre:
   ```bash
   ./venv/bin/python -m contas.cli convite pessoa@email --nome "Nome"
   ```
5. `.whisper_data/auth.json` e `.whisper_data/sessions.json` (do login antigo)
   ficam parados no disco e são ignorados. Nada é apagado automaticamente —
   apague-os à mão quando quiser. Se existir `.whisper_data/senhas-iniciais.txt`
   (senhas geradas pela versão antiga), apague também. E apague **onde mais você
   tiver anotado as duas senhas compartilhadas antigas** (admin e equipe) — um
   `.env.senhas` ou outro arquivo `.env.*` na pasta do app (fica fora do git, então
   não aparece no `git status`), uma nota, o gerenciador de senhas. Elas não abrem
   mais o app, mas continuam valendo onde tiverem sido reaproveitadas.
   `WHISPER_ADMIN_PASSWORD` e `WHISPER_PUBLIC_PASSWORD` agora são **ignoradas**:
   tire as duas do `.env` e de qualquer script de inicialização (ficariam lá com a
   senha antiga em texto puro). Prefira apagar `sessions.json` **no dia da troca**:
   se um dia voltar para a versão antiga, ela aceitaria os cookies de até 30 dias.
6. **Chaves de API antigas.** As chaves criadas antes das contas não guardam quem as
   criou, então não são revogadas sozinhas quando alguém deixa de ser admin (as novas
   são). Revise a lista em *Configurações e Integrações → API e webhooks* e revogue as
   que não reconhece; recrie as que ainda usa.
7. **Roteiros da época da senha compartilhada:** os que a equipe fez continuam visíveis
   (e editáveis) para toda conta com o módulo Roteiros, marcados "Equipe (antes das
   contas)"; os do admin antigo só o administrador vê. Os roteiros novos são por pessoa.
8. **Não recrie o banco de contas do zero mantendo o resto:** o dono de cada roteiro é o número
   da conta (`u:<id>`); um `contas.db` novo reaproveitaria os números e entregaria roteiros
   antigos a contas novas. Para recomeçar as contas, apague também `.whisper_data/roteiros`.

> **Voltar para a versão antiga (rollback).** A versão antiga não conhece a pasta
> `.whisper_data/contas` e a mostra em *Armazenamento → Sobras* como apagável — **não
> apague**: ali estão todas as contas, o 2FA e a auditoria. A volta também reativa a
> senha compartilhada antiga (`auth.json`).

### E-mail (convite e "esqueci minha senha")

Os e-mails saem pela API do [Resend](https://resend.com). Preencha no `.env`
(ver `.env.example`) — só liga com os **três** primeiros preenchidos:

| Variável | O que é |
|----------|---------|
| `RESEND_API_KEY` | chave da API do Resend |
| `EMAIL_FROM` | remetente, `Transcritor <nao-responda@seudominio.com>` (domínio verificado no Resend) |
| `PUBLIC_URL` | endereço que a equipe abre, sem barra final (ex. `https://mac.tailnet.ts.net`) — vai nos links |
| `EMAIL_REPLY_TO` | opcional: para onde vão as respostas |

**Depois de mudar o `.env`, reinicie o app.** O servidor só lê o `.env` no
boot; a CLI lê a cada comando. Então o `contas.cli email-teste` pode passar
enquanto *Conta → Usuários* ainda diz "E-mail não configurado", até o restart.

O `PUBLIC_URL` precisa ser um endereço **https** que chegue ao app: o servidor
só escuta em `127.0.0.1:7860` e, fora de 127.0.0.1, o cookie de sessão sai
`Secure` (só grava em HTTPS). Então **não** serve o IP da rede local
(`http://192.168.0.10:7860`): nada atende nele, e mesmo atrás de um proxy em
http o login não fica de pé. Use o endereço do Tailscale (`*.ts.net`) ou um
proxy reverso com HTTPS que encaminhe para `127.0.0.1:7860`. Se o host não for
`*.ts.net` (domínio próprio atrás de outro proxy), ponha o mesmo host em
`WHISPER_ALLOWED_HOSTS` (lista separada por vírgula); sem isso o servidor recusa
o host com 421 "Host não permitido." e o link do e-mail não abre. O boot, o
`email-teste`, o `convite` e o `link-recuperacao` avisam nos dois casos.

Sem e-mail configurado o app funciona igual: o convite e o link de
recuperação saem **só pelo terminal** (o servidor nunca devolve link de senha
numa resposta HTTP). O link de recuperação vale 30 min (`WHISPER_RESET_MIN`) e o
de convite 72 h (`WHISPER_CONVITE_HORAS`). Gerar um link no terminal mata os
anteriores. O mandado por e-mail pelo admin (tela ou `--enviar`) só mata os
anteriores **se o e-mail sair**: com o Resend recusando, o link que a pessoa já
tinha continua valendo. O "esqueci minha senha" segue a mesma regra (como no GC):
quando o e-mail novo sai, os links anteriores morrem — pedir um novo é o jeito de
matar um link que vazou, e o mais novo, que está na caixa da pessoa, sempre vale.
Usar qualquer link, ou trocar a senha por qualquer caminho, mata todos os pendentes.

Ao abrir o link, o endereço com o token **não fica no navegador**: o servidor guarda
o token num cookie (HttpOnly, 30 min, só da rota que troca a senha) e mostra a página
sem ele. O cookie vale só para a página que abriu o link (o segredo dela fica só na
memória): reabrir o endereço pelo histórico, reabrir uma aba fechada ou recarregar pede
para abrir o link do e-mail de novo — ele continua valendo até a senha ser salva.

Quem foi convidado e ainda tem o convite na validade recebe pelo "esqueci" o
**próprio convite de novo** (e não um link de recuperação), até 3 vezes por
hora; cada convite que sai mata os anteriores. Esse reenvio tem teto próprio e
não gasta os 3 envios por hora do "Reenviar convite" do menu Ações.

Outras variáveis (todas opcionais, com o padrão): `WHISPER_SESSAO_DIAS=30`,
`WHISPER_2FA_ADMIN=1`, `WHISPER_LOGIN_MAX_TENTATIVAS=8`,
`WHISPER_LOGIN_TRAVA_MIN=15`, `WHISPER_2FA_DESAFIO_MIN=5`,
`WHISPER_2FA_DESAFIO_TENTATIVAS=5`, `WHISPER_TOTP_EMISSOR=Transcritor`,
`WHISPER_TRUST_PROXY=0` (IP de origem pelo `X-Forwarded-For`: ligue só atrás de um proxy),
`RESEND_TIMEOUT_S=10`.

O QR code do 2FA usa o pacote opcional `segno` (está no `requirements.txt`).
Sem ele, a tela mostra o segredo para digitar no aplicativo autenticador.

> **Backup: a chave mestra entra junto com o banco.** O segredo do 2FA e os
> códigos de recuperação dependem do arquivo `.whisper_data/.carousel_secret`
> (oculto, 0600). Sem ele, o app cria outra chave e **todas as contas com 2FA
> deixam de conseguir entrar** — nem pelo aplicativo, nem pelos códigos de papel.
> O boot avisa no terminal quando isso acontece, com a lista das contas; a saída
> é restaurar o arquivo do backup ou rodar `desligar-2fa` para cada uma.

### Linha de comando (`python -m contas.cli`)

Rode da raiz do repositório, com o Python do venv (`./venv/bin/python -m contas.cli …`).
A CLI lê o mesmo `.env` do app. É o caminho de resgate: quem tem o terminal do
servidor já tem acesso a tudo, por isso só ela imprime link de senha.

| Comando | O que faz |
|---------|-----------|
| `criar-admin <email> [--nome N] [--senha-stdin]` | Cria uma conta de administrador com senha |
| `promover <email>` | Torna administradora uma conta que já existe |
| `definir-senha <email> [--senha-stdin]` | Troca a senha da pessoa, derruba as sessões dela e solta a trava de login |
| `link-recuperacao <email> [--enviar]` | Imprime o link de redefinir senha (ou manda por e-mail com `--enviar`). Para quem ainda não criou a senha, recusa e manda usar `convite` |
| `convite <email> [--nome N] [--admin] [--enviar]` | Cria a conta (sem senha) se não existir e imprime o link de convite (ou manda por e-mail) |
| `listar` | Lista as contas: admin, ativa, senha (ou convite pendente), 2FA, último login, módulos |
| `desligar-2fa <email>` | Desliga a verificação em duas etapas de quem perdeu o telefone e os códigos (e solta a trava de login) |
| `desativar <email>` / `ativar <email>` | Bloqueia ou libera a conta (o último administrador ativo não pode ser desativado) |
| `email-teste <destino>` | Manda um e-mail de teste para conferir a configuração do Resend |
| `podar` | Aplica as retenções: auditoria com mais de 90 dias, links de senha usados/vencidos, sessões e desafios encerrados, tentativas antigas (o login já faz isso sozinho; o comando é para rodar à mão ou num cron) |

`--senha-stdin` lê a senha de uma linha da entrada padrão (para scripts); sem
ele, a senha é pedida duas vezes sem aparecer na tela.

### Módulos (abas por pessoa)

Em *Conta → Usuários* você escolhe, para cada conta da equipe, quais destes
módulos ela vê: **Transcrições**, **Biblioteca de conhecimento**, **Repositório de
Mídia**, **Download Avançado**, **Carrosséis** e **Roteiros** (conta nova já vem
com os seis — é o acesso que a equipe tinha). Em Roteiros cada pessoa vê só os
próprios roteiros; o administrador vê todos, com o nome de quem criou. As abas de
administração (Enviar, Transcrições Públicas, Assinaturas, Redes Sociais,
Armazenamento, Comprimir, Configurações e Integrações — Geral, IA, Roteiros, API e
webhooks —, Usuários) continuam só do administrador.
*Minha conta* (`/conta`) é de todo mundo.

Sem o módulo, a aba some do menu, a página leva para a primeira tela liberada
e a API do módulo responde `403`.

> **Limitação conhecida — módulo Transcrições.** Ele esconde a **página e o
> menu** de Transcrições, mas **não** barra as APIs de LEITURA e de transcrever
> (`/api/history`, `/api/transcribe`…): elas são usadas também pelo botão
> "Transcrever" do topo e por outras abas (Biblioteca, Download). Quem não tem o
> módulo ainda consegue, pela API, listar e transcrever itens públicos.
> As ações que **mudam o acervo** por essas rotas divididas são barradas
> (`403`): apagar (`DELETE /api/delete/…`, inclusive o original) e renomear
> exigem **Transcrições**; criar pasta, mover para pasta,
> cancelar/pausar/retomar transcrição e tentar de novo exigem **Transcrições ou
> Biblioteca** (as duas telas fazem isso). Renomear e apagar pasta são **só do
> administrador**, com ou sem módulo.
>
> **Repositório de Mídia e Download** barram as APIs que só a aba deles usa
> (Repositório: listar, apagar um item por vez, baixar com extras e baixar em ZIP —
> apagar em lote e "Excluir o post inteiro" são só do administrador; Download: o
> download avançado e a leitura de playlist).
>
> **Rotas divididas entre abas — basta ter UM dos módulos que as usam** (quem não
> tem nenhum recebe `403`): baixar o arquivo original (`/api/download-media/`), abrir
> os extras (`/api/media-extra/`) e o ZIP com o original
> (`/api/download-with-original/`) exigem **Transcrições ou Repositório de Mídia**;
> os downloads do botão do topo — o simples (`/api/yt-download-only`) e o **"Apenas
> baixar" em lote** (`POST /api/transcribe-batch` com `transcribe=false`, até 150
> links) — exigem **Repositório de Mídia, Transcrições ou Download Avançado**. Criar
> uma pasta nova pelo campo "pasta" das rotas de transcrever também exige
> Transcrições ou Repositório (pasta que já existe vale para todos). Biblioteca de
> conhecimento, Carrosséis e Roteiros têm API própria e são barrados por inteiro.
>
> **Chaves de API (D1):** cada chave guarda quem a criou. Quando essa conta deixa de
> ser administradora ou é desativada (pela tela ou pela CLI), as chaves dela são
> revogadas na hora — a tela avisa quantas antes de confirmar.

### Como um item vai para a Área Pública

Nada é compartilhado por acidente: **todo o acervo que já existia é privado**, e
qualquer item novo enviado por você também nasce privado.

- **Você publica manualmente**: selecione itens na aba *Transcrições* (ou na
  *Biblioteca de Mídia*) e clique em **Publicar** — ou use *Publicar na Área
  Pública* no menu de três pontinhos da linha.
- **O que o funcionário envia já nasce público**: é o acervo compartilhado dele.
- A aba **Transcrições Públicas** (só o admin vê) mostra exatamente o que está
  compartilhado, com as mesmas funções da aba normal.

Publicar uma transcrição publica junto o vídeo/áudio original — senão o
funcionário leria o texto sem conseguir abrir a mídia.

### Como isolamento funciona (e o que ele garante)

O filtro é no **servidor**, não na tela. Um funcionário que adivinhe a URL de um
item privado recebe `404`, não o arquivo. Concretamente, para o acesso da equipe:

- `/api/history`, `/api/media-history`, `/api/stats`, `/api/folders` só devolvem
  itens públicos — **inclusive os nomes das pastas** ficam escondidos;
- baixar, ler, renomear, mover, apagar ou retentar um item privado → `404`;
- Configurações, faxina de disco, atualização do yt-dlp, renomear/apagar pastas
  e publicar/despublicar → `403` (só admin);
- **a aba Redes Sociais não existe para a equipe**: todo o prefixo
  `/api/social/*` responde `403`. O bloqueio é por prefixo no middleware, então
  um endpoint social novo já nasce fechado. Ela usa a sua sessão logada do
  Instagram (via ego lite) — é ferramenta de administração, não de acervo.

As abas que a equipe **pode ter** (conforme os módulos da conta):
Transcrições, Biblioteca de conhecimento, Repositório de Mídia, Download Avançado,
Carrosséis e Roteiros, com todas as funções (enviar, transcrever, baixar em todos os
formatos, renomear, mover, excluir, tentar novamente).

### Revogar acesso

Para tirar alguém: *Conta → Usuários* → **Desativar** (derruba as sessões na
hora e bloqueia novos logins) ou **Remover**. Também dá para **encerrar as
sessões** de uma pessoa sem desativar a conta. Cada um vê e encerra as
próprias sessões em *Minha conta*. Trocar a senha (ou ativar o 2FA) derruba as
outras sessões da própria pessoa e troca o token da sessão atual (uma cópia do
cookie dela deixa de valer); a pessoa continua conectada no aparelho em que fez
a troca.

> **Chaves de API e quem as criou.** Uma chave criada em *Configurações e
> Integrações → API e webhooks* vale como administrador e guarda quem a criou. Quando
> essa conta é rebaixada ou desativada (pela tela ou pela CLI), as chaves dela são
> revogadas na hora; a tela avisa quantas antes de confirmar. Chaves criadas antes das
> contas não têm criador e continuam até você revogar à mão. Quem criou e quem revogou
> cada chave fica em *Usuários → Auditoria*.

---

## 🌐 Publicar na internet (Tailscale Funnel)

O app **precisa continuar rodando neste Mac** — o Whisper usa a CPU/GPU daqui, o
que hospedagem compartilhada (Hostgator e afins) não oferece. Para os
funcionários acessarem de fora, um túnel HTTPS aponta para o servidor local.

O Tailscale é usado em modo **userspace-networking**: o daemon roda como o seu
usuário, sem senha de administrador do Mac e sem extensão de kernel. Este Mac não
entra na sua rede Tailscale como um nó comum — ele só serve este túnel.

**Instalação (uma vez só):**

```bash
brew install tailscale
```

Depois é só rodar o script — ele sobe o daemon sozinho e, na primeira vez, mostra
o link para você entrar na sua conta Tailscale (crie uma grátis, se não tiver):

```bash
./publicar.sh
```

Se o Funnel ainda não estiver liberado na conta, o script avisa e mostra o link
do admin console para habilitar. Rode de novo depois de cada um desses passos.

O script confere que o app está no ar, sobe o túnel e imprime o endereço
`https://<nome>.<tailnet>.ts.net`. Ponha esse endereço em `PUBLIC_URL` no `.env`
(é o que vai nos links de convite e de senha), **reinicie o app** (ele só lê o
`.env` no boot) e convide a equipe em *Conta → Usuários*.

Comandos auxiliares:

```bash
./publicar.sh login    # mostra o link de login na conta Tailscale
```

```bash
./publicar.sh status   # ver se está no ar e qual o endereço
./publicar.sh parar    # derrubar o túnel (o app continua local)
```

### E a Hostgator?

**Nada precisa ser configurado nela para o app funcionar.** Hospedagem
compartilhada não roda este projeto: o Whisper exige PyTorch (~2,5 GB), ffmpeg e
vários GB de RAM com CPU saturada por minutos a cada arquivo — plano
compartilhado derruba processo longo e limita RAM/CPU por conta. E mesmo num VPS
barato o resultado seria **mais lento** que o Mac (Apple Silicon), com
mensalidade a mais.

O que a Hostgator faz bem aqui é ser o **endereço de entrada**, para a equipe não
precisar decorar uma URL `.ts.net`. No cPanel:

1. *Domínios → Subdomínios*: crie `transcricoes` no seu domínio.
2. *Domínios → Redirecionamentos*: origem = o subdomínio, destino = a URL
   `https://<nome>.<tailnet>.ts.net`, tipo **302 (temporário)**.

Ou, se preferir editar arquivo, um `.htaccess` na pasta do subdomínio:

```apache
RewriteEngine On
RewriteRule ^(.*)$ https://SEU-ENDERECO.ts.net/$1 [R=302,L]
```

Use **302 e não 301**: se um dia a URL do túnel mudar, o 301 fica gravado no
navegador de quem já acessou. E note que é redirect, não proxy — a barra de
endereços do funcionário vai mostrar o `.ts.net`, porque é de lá que vem o
certificado HTTPS. O domínio bonito é o atalho de entrada, não uma máscara.

**O que lembrar:** o link só funciona com este Mac ligado e o app rodando. O
túnel não sobrevive a um reboot — rode `./publicar.sh` de novo depois. Se você
tem domínio na Hostgator, aponte `transcricoes.seudominio.com` para esse
endereço com um redirect.

---

## 📱 Aba Redes Sociais (Instagram)

Coleta de conteúdo do Instagram usando a **sua sessão logada** via
[ego lite](https://lite.ego.app) — bem mais confiável que o download comum
(yt-dlp) para o Instagram, e com metadados que o yt-dlp não traz.

**Pré-requisito:** ter o **ego lite** instalado e logado no instagram.com. O
app detecta automaticamente se o `ego-browser` está disponível e mostra o
status ("ego lite conectado") no topo da aba.

**Como usar:**

1. Aba **Redes Sociais** → **Por perfil** (`@perfil` + período + máx. posts) ou
   **Por URLs** (cole links de reels/posts).
2. Clique em **Coletar**. Vira um **mosaico 9:16** com capa, preview no hover,
   e métricas (views, likes, comentários, reposts, **ER%**, duração).
3. **Selecione** os itens: clique no card, **Shift+clique** para intervalo,
   **⌘/Ctrl+clique** para vários. Ou use **Selecionar todos**.
4. Na barra flutuante: **Baixar mídia** (HD → Biblioteca de Mídia),
   **Baixar métricas** (CSV) ou **Transcrever** (baixa e emenda no Whisper).
   Cada card também tem ações individuais (baixar mídia, baixar métricas, abrir).
5. **Insights** (tendências) e **Exportar Excel** da coleta inteira.

> **Facebook** ainda não é suportado por este caminho — o coletor é específico
> do Instagram. Vídeos avulsos de Facebook podem ser baixados pela aba
> **Download Avançado** (yt-dlp).
>
> As coletas ficam em `.whisper_data/social/` e **não** vão para o repositório.
> URLs de mídia do CDN do Instagram expiram em poucos dias — baixe logo após coletar.

---

## 🔖 Vídeos salvos

Biblioteca de reels do **Instagram, TikTok e Facebook**: cole o link e o app
baixa o vídeo, transcreve (Whisper), captura 6 frames-chave e manda transcrição
+ frames para a IA de texto (Claude), que escreve título e resumo, lê o texto
da tela, extrai ferramentas e links, cria tags e escolhe a categoria pelas
descrições da página **Categorias**. Cada vídeo também vira um `.md` com
metadados no topo.

- **Página:** `/videos-salvos` (admin e equipe; cada papel vê os próprios
  vídeos e coleções, o admin vê todos). Seções: Biblioteca, Favoritos,
  Coleções, Categorias e Configurações (só admin).
- **IA:** usa as chaves e modelos de **Configurações de IA** (`/admin/ia`). O
  custo entra no relatório de uso como "Vídeos salvos — análise" e
  "Vídeos salvos — transcrição". Sem chave de texto, o vídeo é salvo com
  transcrição e frames, e o botão **Analisar de novo** roda a análise depois.
- **Banco:** SQLite em `.whisper_data/videos/videos.db` (criado e migrado no
  boot, `PRAGMA user_version`). Tabelas: `categories`, `videos`, `video_tags`,
  `video_tools`, `transcript_lines`, `video_frames`, `ocr_lines`,
  `video_links`, `collections`, `collection_items`, `settings`.
- **Arquivos:** vídeo e frames em `.whisper_data/videos/media/<id>/`; os `.md`
  em `.whisper_data/videos/markdown/` (ou na pasta escolhida em
  Configurações, com o padrão `{category}/{date}-{slug}.md`).
- **Código:** pacote `videos/` (`db.py`, `repo.py`, `pipeline.py`,
  `analyze.py`, `markdown.py`) e rotas `/api/videos-salvos/*` no
  `whisper-app.py`.

---

## ✍️ Roteiros (método Mestre Viral com o Claude)

Na página **Roteiros** (grupo Criar) você responde às perguntas do método Mestre Viral e o Claude escreve o roteiro na conversa.

1. **Formulário:**
   - a história, o desfecho e a dor;
   - a fonte: só o que você escreveu, texto colado, link, uma transcrição do próprio sistema ou "pesquisar na internet";
   - se o roteiro tem **palavra-semente** e qual é o **CTA final** (nenhum, comentar uma palavra ou seguir). Essas duas escolhas são sempre suas;
   - a duração e o tipo de entrega.
2. **Conversa:** o Claude confirma o que entendeu, você ajusta ou responde "pode fazer", e ele entrega o roteiro. O texto aparece enquanto é escrito.
3. **Ajustes:** no mesmo chat ("refaz o fecho", "versão 60 s"). Cada resposta pode ser copiada ou baixada em `.md`, com as fontes consultadas.

**O que o admin precisa fazer:**

- **Chave:** coloca a chave da Anthropic em **Configurações de IA** (bloco Texto, provedor Anthropic).
- **Método:** em **Roteiros → Configurações**, carrega os arquivos do método (V7 e INICIAR_AQUI). Pode importar da pasta `~/Projects/adin/mestre-viral-roteiros/metodo`, ou de outra definida em `ROTEIROS_METODO_DIR`, ou colar o conteúdo. O método não vem com o código.
- **Padrões:** escolhe o provedor, o modelo, o esforço e se a internet fica ligada. A equipe sempre usa esses padrões; só o admin troca modelo e esforço numa mensagem.
- **Provedores:** cada um tem a sua chave, cifrada, em Roteiros → Configurações.

  | Provedor | Modelos | Esforço | Internet |
  |---|---|---|---|
  | Anthropic oficial | Opus 5.5, Sonnet 5.5, Haiku 4.5 | baixo a máximo | sim |
  | Infinite Model (`api.infinitemodel.app`, compatível com a API da Anthropic) | Opus 5, Sonnet 5, Fable 5.1 (o Fable só no plano Max) | baixo, alto e máximo | não |

  Cuidados com o Infinite Model:
  - a chave dele fica presa a um IP (o deste computador), e outra rede exige "Editar IP" no painel dele;
  - o conteúdo dos roteiros passa por esse serviço;
  - a chave também pode vir da variável `INFINITEMODEL_API_KEY`.

**Como funciona por dentro:**

- O método vai em cache por 1 hora, então os ajustes custam pouco.
- O link colado e a pesquisa são abertos pela própria API da Anthropic (`web_fetch` e `web_search`); este servidor não busca nada.
- O custo de cada chamada aparece no relatório de uso das Configurações de IA ("Roteiros: criar" e "Roteiros: ajustar").
- A busca na web custa US$ 10 a cada mil buscas, além dos tokens.
- Dados em `.whisper_data/roteiros/`.
- `CARROSSEL_LLM=fake` liga o modo simulado, para testar sem chave.

## 📂 Estrutura do projeto

```
whisper-transcritor/
├── whisper-app.py   # Backend FastAPI (API + servidor)
├── auth.py          # Só os papéis admin/public e utilitários de JSON (o login mora em contas/)
├── contas/          # Login com contas: senhas, sessões, 2FA, convites, módulos, CLI
├── templates/       # Frontend: layout.html + pages/<tela>.html (Jinja2); contas/ = telas de login
├── publicar.sh      # Sobe/derruba o túnel público (Tailscale Funnel)
├── static/          # style.css, fontes, favicon; js/common.js + js/pages/<tela>.js
├── social/          # Aba Redes Sociais: coletor ego-lite + normalização + download + export
│   ├── collector.py     # Coleta Instagram (perfil/URLs) via ego-browser
│   ├── core.py          # Normalização, cálculo de ER e tendências
│   ├── downloader.py     # Download de mídia HD do CDN
│   ├── excel.py         # Exportação Excel/CSV
│   └── jobs.py          # Registro de jobs em background
├── requirements.txt
├── .gitignore
└── .whisper_data/   # Criado automaticamente — NÃO vai pro GitHub
    ├── contas/           # contas.db: usuários, sessões, 2FA, auditoria (0600) — NUNCA versionar
    ├── auth.json         # (login antigo, ignorado) pode ser apagado à mão
    ├── sessions.json     # (login antigo, ignorado) pode ser apagado à mão
    ├── history.json      # Histórico de transcrições (campo `visibility` por item)
    ├── results/          # Arquivos de resultado por transcrição
    ├── uploads/          # Uploads temporários (limpos após transcrição)
    └── social/           # Coletas do Instagram (datasets + cache + exports)
```

---

## 🧭 Páginas

Cada tela é uma página própria (HTML renderizado por `templates/`, JS em `static/js/`):

| Rota | Tela | Acesso |
|------|------|--------|
| `/transcricoes` | Transcrições | todos |
| `/publicas` | Transcrições Públicas | admin |
| `/biblioteca` | Biblioteca de Mídia | todos |
| `/download` | Download Avançado | todos |
| `/assinaturas` | Assinaturas | admin |
| `/redes-sociais` | Redes Sociais | admin |
| `/armazenamento` | Armazenamento | admin |
| `/comprimir` | Comprimir Vídeo | admin |
| `/integracoes` | API e Integrações | admin |
| `/conta` | Minha conta (perfil, senha, 2FA, sessões) | todos |
| `/admin/usuarios` | Usuários (contas, módulos, convites, auditoria) | admin |
| `/login`, `/recuperar-senha`, `/redefinir-senha` | Entrar, esqueci a senha, criar senha pelo link | sem sessão |

A equipe que abrir uma página de admin (ou de um módulo que não tem) cai na
primeira tela liberada para ela. `/` redireciona (303)
para `/transcricoes` mantendo os filtros da URL; links antigos `/?aba=<tab>` e
`/?vis=public` levam à rota correspondente.

---

## 🔌 API REST

> Todas as rotas exigem sessão (menos as de entrar, esqueci e redefinir a senha).
> O que cada uma devolve depende do acesso (admin vê tudo; equipe vê só o
> público, nos módulos dela) — ver *Acesso: contas, módulos e Área Pública*.

### Autenticação e Área Pública

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `POST` | `/api/auth/login` | Entra com `{email, senha}`; com 2FA devolve um desafio |
| `POST` | `/api/auth/2fa` | Segundo passo: `{desafio, codigo}` (código do aplicativo ou de recuperação) |
| `POST` | `/api/auth/esqueci` | Pede o link de redefinir senha (resposta sempre igual) |
| `POST` | `/api/auth/redefinir` | Cria a senha nova com o token do link |
| `POST` | `/api/auth/logout` | Encerra a sessão |
| `GET` | `/api/auth/csrf` | Renova o token CSRF da sessão |
| `GET` | `/api/me` | Papel, conta, módulos, página inicial, se precisa de 2FA |
| `GET`/`POST` | `/api/conta`, `/api/conta/*` | Minha conta: nome, senha, sessões, 2FA |
| `*` | `/api/contas/admin/*` | Conta → Usuários: contas, módulos, convites, auditoria (admin com 2FA) |
| `POST` | `/api/visibility` | Publica/despublica itens (admin) |

### Histórico e estatísticas

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `GET` | `/api/history` | Lista o histórico de transcrições (filtrado pelo papel) |
| `GET` | `/api/stats` | Total de arquivos e horas transcritas (filtrado pelo papel) |

### Transcrição

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `POST` | `/api/transcribe` | Envia arquivo para transcrição |
| `POST` | `/api/transcribe-url` | Baixa de URL (yt-dlp) e transcreve |
| `GET` | `/api/progress/{task_id}` | Progresso de uma tarefa |
| `GET` | `/api/active-tasks` | Tarefas ativas em memória |
| `POST` | `/api/reset-stale` | Marca tarefas órfãs após restart como erro |

### Resultados e downloads

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `GET` | `/api/result/{filename}` | Texto da transcrição (todos os formatos) |
| `GET` | `/api/download/{filename}/{fmt}` | Download de um formato (`txt`, `srt`, `timestamps`, `json`) |
| `GET` | `/api/download-all` | Download de tudo em `.zip` |
| `GET` | `/api/gaps/{filename}?min_gap=1.0` | Detecta silêncios/respiros entre segmentos |
| `DELETE` | `/api/delete/{filename}` | Remove transcrição (histórico + arquivos) |

### Biblioteca de mídia

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `GET` | `/api/media-history` | Lista mídias baixadas/enviadas |
| `POST` | `/api/yt-download-only` | Baixa apenas (sem transcrever) — `media_type=video|audio`, `quality=best|1080p|...` |
| `GET` | `/api/download-media/{filename}` | Baixa o arquivo original armazenado |
| `DELETE` | `/api/delete-media/{filename}` | Remove o arquivo físico do upload |

### Redes Sociais (Instagram via ego lite)

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `GET` | `/api/social/status` | Diz se o motor de coleta (ego lite) está disponível |
| `POST` | `/api/social/collect` | Coleta o feed de um perfil (`username`, `max_posts`, `since_days`) |
| `POST` | `/api/social/collect-urls` | Resolve URLs de posts/reels individuais |
| `GET` | `/api/social/job/{job_id}` | Progresso de uma coleta/download em background |
| `GET` | `/api/social/datasets` | Lista as coletas salvas |
| `GET` | `/api/social/dataset/{ds_id}` | Posts normalizados + perfil + tendências |
| `GET` | `/api/social/thumb?url=` | Proxy+cache de capa (só CDN do IG/FB) |
| `GET` | `/api/social/media?url=` | Proxy com Range p/ preview de vídeo (só CDN do IG/FB) |
| `POST` | `/api/social/fetch` | Baixa mídia dos selecionados e (opcional) transcreve |
| `POST` | `/api/social/export` | Gera Excel/CSV da coleta (+ aba de Tendências) |
| `GET` | `/api/social/export-file/{name}` | Baixa a planilha gerada |

> **Segurança:** todos os endpoints com `{filename}` validam o nome contra path traversal (`..`, `/`, `\`, etc.). Os proxies `/api/social/thumb` e `/api/social/media` só falam com o CDN do Instagram/Facebook (trava SSRF, sem seguir redirecionamentos). Todas as rotas exigem sessão (e o módulo Redes Sociais, que é só do administrador); o servidor escuta só em `127.0.0.1` e é publicado pelo túnel HTTPS do `publicar.sh` — não o exponha direto na rede.

---

## 🔑 API pública v1

Para integrar outros programas (n8n, site, scripts). A tela **API e Integrações**
(`/integracoes`, só admin) cria as chaves, configura o webhook, mostra as entregas e o
uso e traz um guia completo com exemplos em curl, Python e JavaScript. Referência
interativa: `/api/v1/docs` (Swagger) e `/api/v1/openapi.json`.

- **Autenticação:** `Authorization: Bearer wt_live_…`. A chave dá acesso total de admin,
  aparece **uma única vez** ao ser criada e pode ser revogada na hora. Chave na URL
  (`?api_key=`) é recusada. A chave não gerencia chaves, contas nem senhas
  (`/api/auth/*`, `/api/conta*`, `/api/contas/*` e `/api/integracoes/*` exigem a
  sessão do navegador). Só o hash da chave fica em disco
  (`.whisper_data/api_keys.json`, 0600).
- **Rotas** (`/api/v1`): `me`, `models`, `transcriptions` (criar por arquivo ou
  `from-url`, listar, consultar, `result`, `files/{fmt}`, `cancel`, apagar), `folders`
  e `knowledge-base`. Erros no formato `{"error": {code, message, status, request_id}}`.
- **Webhooks:** `transcription.completed` e `transcription.failed` (inclui cancelada),
  assinados com HMAC-SHA256 (`X-Transcritor-Signature: t=…,v1=…`, tolerância de 300 s),
  5 tentativas com recuo, log na tela e reenvio manual. O segredo é global, aparece uma
  vez e tem rotação com 24 h de convivência. O endereço precisa ser https e público
  (proteção SSRF); para desenvolvimento local, `WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL=1`
  libera `http://127.0.0.1`.
- **Limites** (por variável de ambiente): `WHISPER_API_RATE_PER_MIN` (300),
  `WHISPER_API_CREATE_PER_MIN` (30), `WHISPER_API_MAX_QUEUE` (50 em andamento) e
  `WHISPER_MAX_UPLOAD_MB`. Há `Idempotency-Key` nos dois POSTs de criação.

> **Acesso de fora:** use o endereço `https://….ts.net` do Tailscale Funnel
> (`./publicar.sh status`). O endereço antigo da Hostgator responde com redirect 302 e os
> clientes HTTP descartam o `Authorization` quando o redirect troca de host, então a
> chave não chega. Para arquivos grandes, prefira `from-url` ao upload (o túnel pode ter
> limite de tamanho/tempo; não testado aqui).

## 🤖 Modelos disponíveis

| Modelo | Tamanho | Velocidade | Precisão |
|--------|---------|-----------|----------|
| `tiny` | ~39 MB | ⚡⚡⚡⚡ | ⭐ |
| `base` | ~74 MB | ⚡⚡⚡ | ⭐⭐ |
| `small` | ~244 MB | ⚡⚡ | ⭐⭐⭐ |
| `medium` | ~769 MB | ⚡ | ⭐⭐⭐⭐ |
| `large-v3` | ~1.5 GB | 🐢 | ⭐⭐⭐⭐⭐ |
| `turbo` | ~809 MB | ⚡⚡⚡ | ⭐⭐⭐⭐⭐ ✅ recomendado |

---

## 📝 Notas

- As transcrições ficam salvas em `.whisper_data/` na pasta do projeto
- O histórico sobrevive a reinicializações do servidor
- Tamanho máximo de arquivo: limitado apenas pelo disco e RAM disponível
- Processamento 100% local — nenhum dado é enviado para servidores externos
