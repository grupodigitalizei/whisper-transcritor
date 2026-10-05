# Carrosséis — como o CarrosselPronto funciona e como fazer o mesmo no Whisper Transcritor

Análise feita em 2026-10-03/04 sobre `https://carrosselpronto.com.br/novo`, lendo o bundle
JS publicado, as chamadas de rede e rodando uma geração real (conta do usuário, plano
"Teste Grátis").

**Legenda de confiança** usada neste documento:

- ✅ **Confirmado** — visto no código do site ou numa resposta de rede real.
- 🔶 **Inferido** — deduzido do contrato de entrada/saída; o código de servidor deles não é público.
- 🛠️ **Proposta** — decisão de desenho para o *nosso* sistema.

---

## 1. Visão geral do produto

Entrada (qualquer uma, combináveis): link de Reel/carrossel do Instagram, upload de vídeo,
gravação de áudio no navegador, texto colado, até 10 fotos próprias.
Saída: um carrossel de ~7 slides (4:5, 1080×1350) editável, com score de qualidade,
legenda e exportação em `.zip` de JPG/PNG.

Formulário de criação (✅):

| Campo | Valores |
|---|---|
| Link do Reel/carrossel | URL (opcional) |
| Vídeo do Reel | upload de arquivo |
| Conteúdo falado / anotações | texto livre (vira `transcript`) |
| Gravar áudio da história | `MediaRecorder` → WAV |
| Identidade | nome, @ do Instagram, foto de perfil |
| Estilo visual | `editorial`, `dark`, `moderno`, `minimalista`, `viral`, `storytelling`, `twitter` |
| Imagens | `print` (quadros do vídeo), `none` (só texto), `ai` ("fotos reais", layouts variados), `manual` (até 10 fotos) |

---

## 2. Stack deles (✅ salvo indicação)

| Camada | Tecnologia |
|---|---|
| Borda/CDN | Cloudflare (`server: cloudflare`, POP GRU) |
| Plataforma de criação | Lovable (referência no bundle) + telemetria Web Vitals em `/~flock.js` |
| Front | React + Vite (rolldown), TanStack Start/Router, Tailwind, Radix, Sonner (toasts), lucide |
| Backend | **TanStack Start server functions** — `POST/GET /_serverFn/<sha256>`, serialização própria (`seroval`), middleware de auth |
| Auth | Supabase Auth (e-mail/senha); JWT enviado às server functions |
| Banco | Supabase Postgres, acesso direto do navegador via PostgREST (RLS por `user_id`) |
| Arquivos | Supabase Storage — buckets `reels` e `slide-images` |
| Render/exportação | **no navegador**: html2canvas → JPG/PNG; JSZip → `.zip` |
| Extração de quadros | **no navegador**: `<video>` + `<canvas>` + heurística própria |
| Cobrança | server function de plano/cota + checkout externo (não identificado) |
| IA do roteiro, transcrição, imagens, busca de fotos | 🔶 dentro das server functions; modelo/provedor **não** visíveis |

Ponto-chave de arquitetura: **o servidor deles só faz o que exige segredo ou rede
externa** (baixar do Instagram, chamar IA, cota). Todo o resto — banco, upload, render,
frames, zip — roda no navegador.

---

## 3. Fluxo de geração, passo a passo (✅)

Código em `assets/novo-*.js`. Sequência real ao clicar **Criar meu carrossel**:

1. **Cota** — `GET billing` → `{planId, planName, limit, used, remaining, active, bonus, trial, unlimited}`.
   Se `!active` ou `remaining <= 0`, aborta pedindo plano.
2. **Perfil** — `upsert` em `profiles` (`display_name`, `instagram_handle`, `avatar_path`).
3. **Link do Instagram** (só se não há vídeo/áudio enviados) — server function
   `resolverReel({reelUrl})` devolve `{videoPath}` (arquivo no bucket `reels`),
   ou `{imagePaths, caption}` (se for carrossel de fotos), ou `{error}`.
   - Se falhar e há texto colado → segue só com o texto.
   - Se falhar sem texto → toast e para.
   - ⚠️ Em 2026-10-04 **falhou duas vezes** com
     `/p/DbaiPjEO-Ll/` e `/reel/DbaiPjEO-Ll/`: *"O Instagram não liberou este conteúdo a tempo"*.
     O servidor deles não consegue puxar de forma confiável. Detalhe importante para o nosso
     desenho (seção 6): nós temos sessão logada via ego lite, eles não.
4. **Upload** do vídeo/áudio para `reels/<uid>/<uuid>.<ext>`. Se há vídeo e não há áudio, o
   navegador extrai o áudio e sobe como `audio/wav`.
5. **Roteiro** — server function `gerarCarrossel({videoPath, audioPath, reelUrl, transcript})`
   (🔶 transcreve o áudio/vídeo, analisa e escreve). Contrato de saída (✅, resposta real):

```json
{
  "titulo": "Além da primeira impressão",
  "idioma": "pt-BR",
  "tipo": "reflexao",
  "analise": {
    "assunto": "", "mensagem": "", "publico": "", "problema": "", "solucao": "",
    "argumentos": [], "exemplos": [], "dados": [], "frases": [],
    "cta_original": "", "tom": "", "objetivo": ""
  },
  "score": {"gancho": 89, "clareza": 94, "curiosidade": 87, "valor": 82, "cta": 88, "comentario": "…"},
  "slides": [
    {
      "kind": "capa",
      "title": "Parece um transtorno psiquiátrico.",
      "body": "Mas a origem dos sintomas pode surpreender...",
      "highlight": "Parece",
      "image_prompt": "Foto real de uma pessoa com expressão pensativa…",
      "image_query": "thoughtful person portrait",
      "video_timestamp": 0,
      "goal": "Abrir uma lacuna entre aparência e origem.",
      "image_layout": "full"
    }
  ]
}
```

   - `kind` ∈ `capa, contexto, desenvolvimento, cliffhanger, insight, virada, aplicacao, resumo, cta, conteudo`.
   - `tipo` ∈ `storytelling, educativo, lista, checklist, opiniao, case, curiosidade, passo_a_passo, alerta, reflexao`.
   - A estrutura que saiu na geração real (7 slides): Capa → Contexto → Curiosidade → Virada → Desenvolvimento → Insight → CTA.
   - Observação de qualidade: o roteiro **não inventou exemplos** que não estavam no texto
     (o `score.comentario` diz isso) — o prompt deles claramente proíbe acrescentar fatos.
6. **Persistência** — `insert` em `carousels` (status `pronto`) e `insert` em lote em `slides`.
7. **Imagens**, conforme o modo:
   - `print`: o navegador pega até **3 quadros** do vídeo (seção 5) e distribui nos slides
     (primeiro, meio, último). Slides sem quadro viram `imageMode: none`.
   - `ai`: marca o carrossel `gerando_imagens`, abre o editor e o editor busca as imagens
     slide a slide (seção 4).
   - `manual`: sobe as fotos do usuário e distribui pelos slides.
   - `none`: nada.
8. **Redireciona** para `/editor/<id>`.

---

## 4. Imagens "fotos reais" (✅ comportamento, 🔶 provedores)

Para cada slide com `image_prompt` e sem imagem, o editor roda um pipeline com fila:

1. `buscarFotoStock({query: image_prompt, fallbackQuery: título, exclude: [ids já usados]})`
   → `{id, dataUrl}` ou `null`. **Nos meus testes retornou sempre `null`** (prompt longo e
   descritivo não casa com busca de banco de fotos).
2. Fallback `gerarImagemIA({prompt})` → `{dataUrl: "data:image/png;base64,…"}`
   (PNG). Com **retry de 1 vez, após 3 s, se o erro for 429 ou 5xx**; teto de gerações por carrossel.
3. O navegador converte o dataURL em blob e envia a `slide-images/<uid>/<carouselId>/<uuid>.png`;
   grava `slides.image_url`; a primeira vira `carousels.thumbnail_url`.
4. Ao terminar: `carousels.status = 'pronto'`.

Lição: o rótulo "fotos reais" na prática foi **imagem gerada por IA** com prompt de estilo
fotográfico. `exclude` evita repetir a mesma foto de stock; só importa quando o stock responde.

---

## 5. Quadros do vídeo no navegador (✅ — `assets/frames-*.js`)

Heurística própria, sem servidor:

1. Carrega o vídeo num `<video>`, desenha em `<canvas>` de **360 px** de largura.
2. Amostra até **44 instantes** ao longo da duração (passo `max(0.75s, dur/44)`).
3. Em cada amostra calcula, por linha, **densidade de borda/texto** (gradiente + pixels
   claros/amarelos típicos de legenda) e **proporção de pele**.
4. Procura a **melhor janela do quadro com proporção alvo 2,05:1** (faixa horizontal, pensada para o layout
   "foto no topo") que **evite as faixas com legenda embutida** (`safe`); descarta amostras sem janela segura ou sem energia.
5. Ordena por score, escolhe `maxFrames` (3) com **diversidade temporal e de assinatura visual**
   (grade 4×4 de luminância, distância média) para não repetir cenas.
6. Recorta a janela escolhida em resolução até 1080 e exporta **JPEG 0.92**.

Distribuição nos slides (`distribuir(n_slides, n_imagens)`): 1 → `[0]`; 2 → `[0, último]`;
3+ → `[0, meio, último]`.

---

## 6. Banco de dados (✅ colunas vistas nas respostas)

**profiles**: `id`, `display_name`, `instagram_handle`, `avatar_path`.

**carousels**: `id`, `user_id`, `title`, `reel_url`, `video_path`, `style`, `language`,
`image_source`, `format` (`4:5|1:1|9:16`), `author_handle`, `carousel_type`, `analysis` (jsonb),
`score` (jsonb), `status` (`pronto|gerando_imagens`), `thumbnail_url`, `caption`,
`collab_handle`, `collab_avatar_path`, `collab_mode`, `collab_scope`, `collab_name`,
`share_token`, `share_enabled`, `share_copies`, `source_carousel_id`, `created_at`, `updated_at`.

**slides**: `id`, `carousel_id`, `user_id`, `position`, `kind`, `title`, `body`, `highlight`,
`image_prompt`, `image_url`, `video_timestamp`, `goal`, `design` (jsonb — `imageMode`,
`stockId`, tamanhos, alinhamento, zoom/posição da foto…).

Buckets: `reels` (privado, vídeo/áudio de entrada), `slide-images` (imagens e avatares).

---

## 7. Estilos (✅ valores literais do bundle)

| id | bg | texto | destaque | imagem | título/corpo px | MAIÚSC. |
|---|---|---|---|---|---|---|
| editorial | `#f4f1ea` | `#14110f` | `#c1440e` | half | 84 / 34 | sim |
| dark | `#0b0b0c` | `#f7f5f2` | `#ff5c2b` | half | 88 / 34 | sim |
| moderno | `#101820` | `#ffffff` | `#00e0a4` | half | 96 / 36 | sim |
| minimalista | `#ffffff` | `#111111` | `#111111` | none | 76 / 34 | não |
| viral | `#120b2e` | `#ffffff` | `#ffe14d` | half | 104 / 38 | sim |
| storytelling | `#0a0a0a` | `#ffffff` | `#ff9f1c` | full | 92 / 34 | sim |
| twitter | `#ffffff` | `#111111` | `#1d9bf0` | none | 58 / 42 | não |

Formatos: `4:5` 1080×1350 · `1:1` 1080×1080 · `9:16` 1080×1920.
A palavra em `highlight` é pintada com a cor de destaque dentro do título.

---

## 8. Editor (✅ rótulos vistos na tela)

- **Conteúdo**: identidade (nome, @, foto), idioma (trocar reescreve tudo via IA), ordem/duplicar slide,
  colaboração (2 perfis na identificação), compartilhar por link (outra pessoa abre uma cópia com o próprio @),
  tipo do slide, título, texto, destaque, imagem sugerida, **Escolher / Gerar com IA / Enviar / Remover**.
- **Design**: modo de imagem para todos os slides (topo / tela cheia / só texto), cores (fundo, texto, destaque),
  alinhamento, largura das caixas, tamanhos, espaçamento, formato da foto (cima/baixo/quadrado/cartão/tela cheia/sem foto),
  zoom, posição vertical, reenquadrar/recortar.
- **IA**: Regenerar slide · Melhorar copy · Criar outro gancho · Encurtar · Deixar mais viral;
  tons (viral, emocional, educativo, autoridade, curioso, direto, simples, persuasivo); **Criar novas capas**.
- **Legenda**: Gerar (Curta / História / Direta) → legenda + até 5 hashtags; copiar; salvar no carrossel.
- **Score do carrossel**: gancho, clareza, curiosidade, valor, CTA + comentário; recalculável.
- **Exportar**: `Baixar tudo (.zip)` ou slides soltos, em JPG/PNG.

Server functions usadas pelo editor (✅ pelos inputs; 🔶 pela semântica):

| Função | Entrada | Saída |
|---|---|---|
| reescrever slide | `slide{kind,title,body,highlight}`, `instruction`, `context`, `language` | `{title, body, highlight}` |
| traduzir | `context`, `language`, `title` | `{slides[{position,…}]}` |
| capas | `context`, `language` | `{capas[]}` |
| score | `context`, `language` | `score` |
| otimizar | `context`, `language` | slides melhorados |
| legenda | `context`, `authorHandle`, `language`, `title`, `tone?` | `{caption, hashtags[]}` |
| foto de stock | `query`, `fallbackQuery`, `exclude[]` | `{id,dataUrl}` ou `null` |
| imagem IA | `prompt` | `{dataUrl}` |

`context` = texto montado dos slides: `Slide N (kind) — Título: … | Texto: …` (uma linha por slide).

### Exportação (✅)

Para cada slide, aguarda todas as `<img>` (timeout 6 s por imagem), renderiza com html2canvas na
resolução do formato, converte em blob (JPEG 0.95 / PNG). Nome: `<titulo>-01.jpg…`.
`.zip`: pasta `<titulo>/` com `<titulo>-01.jpg`, … via JSZip.

---

## 9. Cobrança (✅ superficial)

Um endpoint de cota (`planId, planName, limit, used, remaining, periodEnd, active, bonus, trial,
unlimited`) e um de iniciar compra. Teste grátis: **3 carrosséis**. Página `/pagamento-confirmado`
manda criar conta com o **mesmo e-mail da compra** (o plano casa por e-mail).
Não se aplica ao nosso sistema (uso pessoal) — ignorar.

---

## 10. Como fazer o mesmo no Whisper Transcritor 🛠️

O nosso sistema já tem o que eles **não** têm (e que mais pesa): download do Instagram com
sessão logada (`social/`, ego lite), `yt-dlp`, ffmpeg e **Whisper local** para transcrever.
Por isso a nossa entrada pelo link tende a funcionar onde a deles falha.

### 10.1 Arquitetura proposta

```
Aba "Carrosséis" (index.html + static/app.js)
        │  fetch /api/carousel/*
        ▼
FastAPI (whisper-app.py)  ──►  carousel/ (novo pacote, como social/)
   ├─ source.py     entrada → texto + frames (link, vídeo, áudio, texto)
   ├─ writer.py     LLM → roteiro JSON (contrato da seção 3.5)
   ├─ images.py     imagem por slide (print do vídeo | IA | upload)
   ├─ render.py     slide → PNG (Pillow) / zip
   ├─ styles.py     tabela da seção 7
   └─ store.py      persistência (SQLite ou JSON em disco)
```

Mantém o padrão do projeto: pacote próprio, rotas finas em `whisper-app.py`, front em JS puro, testes em `tests/`.

### 10.2 Etapas

1. **Entrada → texto.**
   - Link do Instagram → reutilizar `download_engine`/`social.downloader` para baixar o vídeo.
   - Vídeo/áudio → transcrever com o Whisper já carregado (mesma fila/progresso de `/api/transcribe`).
   - Texto colado → usa direto. Se houver as duas coisas, concatena (transcrição + legenda).
2. **Roteiro (LLM).** Chamar a API da Anthropic com saída estruturada (JSON validado por pydantic,
   que já está no projeto). Prompt de sistema, em português, com as regras observadas no concorrente:
   - estrutura 7±2 slides, ordem capa → contexto → desenvolvimento/curiosidade → virada → insight → CTA;
   - título curto (≤ ~8 palavras), `highlight` = 1 palavra do título;
   - **não inventar fatos, exemplos nem números**; só reorganizar o que está no conteúdo;
   - preservar cautelas (saúde, jurídico);
   - devolver `analise` e `score` com `comentario`;
   - `image_prompt` descritivo (foto real, enquadramento, espaço negativo para o título).
   Modelo configurável por variável de ambiente (`CARROSSEL_MODEL`) e chave em `ANTHROPIC_API_KEY`
   (`.env`, nunca no repositório).
3. **Imagens.** Três modos: `print` (frames do vídeo com ffmpeg + a mesma heurística anti-legenda,
   portada para numpy/Pillow, ou mais simples: `ffmpeg -vf select='gt(scene,0.3)'` e escolher 3 diversos),
   `upload` (fotos do usuário) e `none`. Imagem por IA fica como fase 2 (escolher provedor).
   Distribuição nos slides: `[0, meio, último]`.
4. **Render.** Pillow desenha o slide direto (fundo, imagem, título com palavra em destaque, corpo,
   paginação `n/N`, @ do perfil). Vantagem sobre html2canvas: determinístico e sem navegador.
   Fontes: reaproveitar `static/fonts/plus-jakarta-sans-variable.woff2` (converter/usar TTF equivalente).
   Alternativa: renderizar HTML+CSS num Page do ego-browser e capturar screenshot — mais fiel ao
   preview do editor, porém mais lento e acoplado.
5. **Editor.** Fase 1: lista de slides com título/corpo/destaque editáveis + preview ao vivo
   (o preview pode ser HTML/CSS no front, e o PNG final vem do servidor com os mesmos números da seção 7).
   Fase 2: reescrever com tom, traduzir, legenda, score, regenerar slide.
6. **Exportação.** `POST /api/carousel/{id}/export?fmt=jpg|png` → `.zip` (módulo `zipfile` já importado).

### 10.3 Endpoints propostos

| Método | Rota | Função |
|---|---|---|
| POST | `/api/carousel` | cria (link/arquivo/texto + estilo + modo de imagem) → devolve `id` e progresso |
| GET | `/api/carousel/{id}` | carrossel + slides + status |
| GET | `/api/carousel` | lista |
| PATCH | `/api/carousel/{id}/slide/{pos}` | edita slide |
| POST | `/api/carousel/{id}/slide/{pos}/rewrite` | reescrever (instrução/tom) |
| POST | `/api/carousel/{id}/translate`, `/caption`, `/score` | extras |
| GET | `/api/carousel/{id}/slide/{pos}.png` | render de um slide |
| GET | `/api/carousel/{id}/export` | `.zip` |

Geração é longa → seguir o padrão do projeto: tarefa em background + `GET /api/progress/{task_id}`.

### 10.4 Modelo de dados

Mesmas tabelas da seção 6, em SQLite (ou JSON por carrossel em `data/carousels/`, coerente com o
resto do projeto — a decidir). Imagens em disco, `data/carousels/<id>/slide-NN.png`.

### 10.5 Ordem de entrega sugerida

1. `carousel/styles.py` + `render.py` (renderizar um slide de teste nos 7 estilos).
2. `writer.py` com o contrato e testes (LLM simulado + validação do JSON).
3. Rotas + aba "Carrosséis" mínima: colar texto/link → gera → mostra slides → baixa `.zip`.
4. Frames do vídeo e Whisper na entrada.
5. Editor completo e extras (tons, tradução, legenda, score).

### 10.6 Riscos

- **Custo e chave de API** do LLM (e de imagens, se usar IA). Hoje o projeto é 100% local.
- **Qualidade do roteiro depende da transcrição**: legenda sozinha rende pouco (o teste com a
  legenda do Reel gerou 7 slides corretos, porém genéricos, porque a legenda tem 3 frases).
- **Direitos**: converter conteúdo de terceiros em carrossel com @ próprio é decisão editorial do usuário.
- Instagram muda com frequência; a entrada por link herda a fragilidade já existente em `social/`.

---

## 11. O que NÃO foi verificado

- Modelo de IA, provedor de imagens, provedor de busca de fotos e checkout (código de servidor fechado).
- Exportação `.zip` real (li o código; não baixei o arquivo).
- Geração **a partir do vídeo** do Reel `DbaiPjEO-Ll`: o servidor deles não conseguiu acessá-lo; o teste
  foi feito com a legenda do Reel colada como texto.
- Planos pagos, limites e preços.
