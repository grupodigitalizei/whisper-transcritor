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

## ✂️ Editor de vídeo pelo texto

Menu **Criar → Editor de vídeo** (`/editor`), o selo "Pronto para editar" ou **Editar o
vídeo cortando o texto** no menu de cada transcrição. Vídeo e transcrição lado a lado:
apague palavras com Delete e o trecho sai do vídeo; as pausas vêm com decisão (cortar,
encurtar, manter) e o motivo; vícios e hesitações viram sugestões; desfazer/refazer,
prévia que pula os cortes e exportação. **Sugerir cortes virais** (administrador) pede
ao Claude os melhores trechos para Reels, com as regras das skills de decupagem; cada
corte vira uma edição própria e dá para exportar todos de uma vez. A IA (pausas e
cortes) precisa da chave da Anthropic em Configurações → IA. Plano e decisões em
[docs/PLANO-editor-por-texto.md](docs/PLANO-editor-por-texto.md).

Tudo roda no servidor do Transcritor: nada sai do computador além da chamada à IA
quando ela é usada. **Preparar para edição** acerta o tempo de cada palavra com um
alinhador de português (erro típico de 12 ms, contra 142 ms do Whisper sozinho) e acha
os sons de voz que a transcrição não escreveu. Não transcreve de novo: uma aula de 48 min
fica pronta em ~2 min 20 s.

```bash
./modelos/baixar.sh     # uma vez: baixa e confere os modelos (alinhador ~1,3 GB)
```

- `POST /api/edicao/{arquivo}/preparar` começa; `GET /api/edicao/{arquivo}` dá o
  estado (`?incluir_palavras=1` traz as palavras e os sons).
- O resultado fica ao lado da transcrição (`results/<base>/<base>_palavras.json`
  e `_volume.npy`) e some junto quando ela é apagada.
- Sem o modelo baixado, funciona do mesmo jeito, só que com o ajuste pelo
  volume (menos preciso). O app nunca baixa modelo sozinho.
- No envio dá para escolher "Só a transcrição" ou "Transcrever e editar o
  vídeo" (perfil Natural, Seco ou Justo e análise das pausas com IA); o
  arquivo já sai preparado e o original fica protegido das limpezas até a
  edição ser encerrada.
- **Plano de cortes** (`POST /api/edicao/{arquivo}/plano`): o motor de silêncio
  é o mesmo dos vídeos da Andreia já aprovados (bate quadro a quadro); cada
  pausa tem decisão (cortar, encurtar, manter) com o motivo, vícios e
  repetições viram sugestões, e a IA de texto decide só as pausas duvidosas
  (só o administrador; a decisão fica guardada).
- **Exportar** (`POST /api/edicao/{arquivo}/exportar`): MP4 com fade em cada
  emenda, versão WhatsApp (< 25 MB), legenda SRT/VTT, EDL e FCPXML para o
  DaVinci. Os arquivos ficam em `.whisper_data/edicao/<arquivo>/`.
- No Docker o editor funciona com o ajuste pelo volume; o alinhador fino precisa
  do modelo (`HF_HOME=/modelos/hf ./modelos/baixar.sh`) e de mais memória que os
  3,5 GB padrão.

---

## 🖥️ Requisitos

- macOS (testado) ou Linux
- Python 3.10+ (o `yt-dlp-ejs`, usado para baixar do YouTube, exige 3.10+) — `./install.sh` detecta e instala isso automaticamente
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

## 🔐 Acesso e Área Pública

O app pede senha. Existem **dois acessos**, cada um com sua senha:

| Acesso | Quem usa | O que vê |
|--------|----------|----------|
| **Admin** | você | **Tudo** — todo o acervo, privado e público, mais Configurações e Redes Sociais |
| **Equipe** | funcionários | **Só o que você marcou como Público** — sem Redes Sociais |

A primeira execução gera as duas senhas e as imprime no terminal — **anote, elas
não podem ser recuperadas depois**, só trocadas em *Configurações → Área Pública*.
Para redefinir uma senha esquecida sem mexer em JSON:

```bash
WHISPER_ADMIN_PASSWORD='sua-nova-senha' ./venv/bin/python whisper-app.py
```

Para usar **no próprio computador sem digitar senha**, ligue o acesso local:

```bash
WHISPER_LOCAL_SEM_SENHA=1 ./venv/bin/python whisper-app.py
```

Quem abre `http://127.0.0.1:7860` (ou `localhost`) nesta máquina entra direto
como admin. Acessos por túnel/proxy continuam pedindo senha, mas **não ligue
isso se o app estiver publicado num túnel** (Tailscale Funnel, Cloudflare etc.):
por ali todo acesso chega como se fosse local.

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

As abas que a equipe **tem**: Transcrições, Biblioteca de Mídia e Download
Avançado, com todas as funções (enviar, transcrever, baixar em todos os
formatos, renomear, mover, excluir, tentar novamente).

### Revogar acesso

Trocar a senha da equipe **derruba todas as sessões abertas** daquele acesso — é
assim que se remove quem saiu da empresa. Há também *Desconectar todos os
funcionários agora*, que encerra as sessões mantendo a mesma senha.

O login tem freio de força-bruta: 10 tentativas erradas em 10 min bloqueiam
novas tentativas por 5 min.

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
`https://<nome>.<tailnet>.ts.net`. Mande esse link + a senha da equipe para os
funcionários.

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
├── auth.py          # Senhas (PBKDF2) + sessões dos dois acessos
├── templates/       # Frontend: layout.html + pages/<tela>.html (Jinja2)
├── login.html       # Tela de login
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
    ├── auth.json         # Hashes das senhas (0600) — NUNCA versionar
    ├── sessions.json     # Sessões ativas (0600) — NUNCA versionar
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

A equipe que abrir uma página de admin cai em `/transcricoes`. `/` redireciona (303)
para `/transcricoes` mantendo os filtros da URL; links antigos `/?aba=<tab>` e
`/?vis=public` levam à rota correspondente.

---

## 🔌 API REST

> Todas as rotas exigem sessão. O que cada uma devolve depende do acesso
> (admin vê tudo; equipe vê só o público) — ver *Acesso e Área Pública*.

### Autenticação e Área Pública

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| `POST` | `/api/auth/login` | Entra com a senha; descobre o papel pela senha |
| `POST` | `/api/auth/logout` | Encerra a sessão |
| `GET` | `/api/me` | Papel atual + nº de sessões ativas (admin) |
| `POST` | `/api/auth/password` | Troca a senha de `admin` ou `public` (admin) |
| `POST` | `/api/auth/revoke-public` | Desconecta todos os funcionários (admin) |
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

> **Segurança:** todos os endpoints com `{filename}` validam o nome contra path traversal (`..`, `/`, `\`, etc.). Os proxies `/api/social/thumb` e `/api/social/media` só falam com o CDN do Instagram/Facebook (trava SSRF, sem seguir redirecionamentos). Como o servidor escuta em `127.0.0.1`, não há autenticação — não exponha em rede sem proxy reverso.

---

## 🔑 API pública v1

Para integrar outros programas (n8n, site, scripts). A tela **API e Integrações**
(`/integracoes`, só admin) cria as chaves, configura o webhook, mostra as entregas e o
uso e traz um guia completo com exemplos em curl, Python e JavaScript. Referência
interativa: `/api/v1/docs` (Swagger) e `/api/v1/openapi.json`.

- **Autenticação:** `Authorization: Bearer wt_live_…`. A chave dá acesso total de admin,
  aparece **uma única vez** ao ser criada e pode ser revogada na hora. Chave na URL
  (`?api_key=`) é recusada. A chave não gerencia chaves nem senhas (`/api/auth/*` e
  `/api/integracoes/*` exigem a sessão do navegador). Só o hash da chave fica em disco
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
