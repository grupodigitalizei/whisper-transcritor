# Carrosséis v2 — implantação do pacote de design "Sistema de criação de carrosséis"

Fonte: `design_handoff_carrosseis/README.md` (handoff hi-fi) + protótipo navegável. Este documento
é o **contrato** da implantação: dados, API, divisão de arquivos. Quem mexe no código segue isto.

## 0. Decisões do dono (2026-10-11)

| Tema | Decisão |
|---|---|
| Usuários | **Mantém os 2 papéis** (`admin` = Administrador, `public` = Equipe). "Criador" = papel `public`. Não há contas individuais. |
| Dono do carrossel | `owner` = papel de quem criou. Equipe vê/edita só `owner == "public"`. Admin vê e edita todos (selo "Equipe" no card). |
| Relatório "Quem mais usa" | Agrupa por papel: **Administrador** e **Equipe**. `user` do evento = `"admin"` ou `"public"`. |
| Equipe cria? | **Sim**, cria e usa IA. Limite mensal **só avisa**, não bloqueia. |
| Provedores | Todos os 11: texto Anthropic/OpenAI/Gemini · imagem Gamma/OpenAI Images/Replicate Flux/Ideogram · transcrição Whisper interno/OpenAI/Deepgram/AssemblyAI. HTTP puro (`requests`), exceto Anthropic (SDK já instalado). |
| E-mail do alerta | SMTP por `.env` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_TLS=starttls|ssl|none`). Sem SMTP: só faixa na tela do admin. |

## 1. Rotas de tela

| Rota | Tela | Quem |
|---|---|---|
| `/carrosseis` | Meus carrosséis | logado (admin + equipe) |
| `/carrosseis/novo` | Novo carrossel | logado |
| `/carrosseis/{id}` | Editor (tela cheia) | dono ou admin |
| `/c/{token}` | Visualização compartilhada | logado |
| `/admin/ia` | Configurações de IA · Conexões e prompts | admin |
| `/admin/ia/uso` | Configurações de IA · Relatório de uso | admin |

`/carrosseis*` e `/c/*` servem o mesmo template `pages/carrosseis.html`; o JS lê `location.pathname`
e usa `history.pushState`. `/?carrossel=<token>` e `/carrosseis?carrossel=<token>` redirecionam para
`/c/<token>`. `/admin/ia*` servem `pages/admin-ia.html`.

## 2. Modelo de dados (JSON em `.whisper_data/carousels/`)

### Carrossel (`<cid>/carousel.json`) — campos novos/alterados
```
owner:        "admin" | "public"              # papel que criou; docs antigos = "admin"
identity_id:  str | null                      # referência; NUNCA copiar nome/@
identity:     {id, name, handle, avatar}      # SÓ na resposta da API (resolvido na leitura)
tone:         one of styles.TONES             # padrão "educativo"
look:         {bg?, fg?, accent?, align?, titleSize?, bodySize?, gap?, showAuthor?}  # nível carrossel
deleted_at:   float | null                    # lixeira (some da lista; DELETE+restore)
source:       {type, url?, platform?, original_author?, file_name?, file_size?, duration_sec?,
               text?, photo_count?, notes?, whisper_model?, language?, imported_at,
               transcript_chars, kinds, warnings, segments_count?}
generated:    {provider, model, style, tone, slides, at}       # "Como foi gerado"
slides[].design.imageMode   # foto do slide: half(Em cima)|bottom|card|full(Tela cheia)|none
```
Transcrição com minutagem: `<cid>/inputs/segments.json` = `[{"start": float, "text": str}]`.

Ordem de resolução no desenho do slide: **padrões → estilo → look → slide.design**.

### Identidades (`_identities.json`)
`[{id, owner, name, handle, avatar|null, is_default, created_at}]`. Sempre ≥ 1 por owner (criada sob
demanda: "Minha identidade"). Migração no boot: carrosséis com `identity` embutido e sem
`identity_id` ganham identidade (deduplicada por owner+name+handle).

### Config de IA (`_config/ai.json`, 0600) e histórico (`_config/ai-history.jsonl`)
```
text:       {provider, model, price, key_enc, script_prompt, caption_prompt}
image:      {provider, model, price, key_enc, prompt}
transcribe: {provider, model, price, key_enc, url}
budget:     {monthly_limit, alert_at_pct (50|80|90), alert_email, alerts_sent: {"2026-10": [80,100]}}
updated_by, updated_at
```
Chaves cifradas com Fernet (`cryptography`); chave mestra em `.whisper_data/.carousel_secret` (0600).
API devolve só `key_set` e `key_last4`. Sem chave salva, vale a do ambiente (`ANTHROPIC_API_KEY`,
`GAMMA_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `REPLICATE_API_TOKEN`, `IDEOGRAM_API_KEY`,
`DEEPGRAM_API_KEY`, `ASSEMBLYAI_API_KEY`).

### Eventos de uso (`_usage/events.jsonl`)
`{id, at, user, carousel_id, ai: text|image|transcribe, feature, provider, model, units, cost, ok, error}`
`feature` ∈ `Gerar carrossel · Ações da aba IA · Reescrever carrossel · Legenda · Capas alternativas ·
Fotos na criação · Gerar imagem no editor · Transcrição de vídeo/áudio · Teste de prompt`.
`units`: tokens (entrada+saída) · imagens · minutos. `cost` calculado no momento com o preço vigente.
Falha: `ok=false`, `cost=0`, `units=0` — não conta no relatório.

## 3. API

Tudo exige sessão. `/api/carousel*` abre para admin e equipe, com checagem de dono (404 se não for
dono e não for admin). `/api/admin/ia*` só admin.

### Carrosséis (prefixo `/api/carousel`, mantido)
| Método | Rota | Observação |
|---|---|---|
| GET | `/config` | estilos/formatos/labels + `ai_status` (abaixo) + `role` |
| GET | `/ai-status` | `{text:{ok, provider, provider_label, model}, image:{…}, transcribe:{…}}` sem chave |
| GET | `` | lista (filtra owner; tira deletados). Item ganha `owner`, `identity`, `share_enabled`, `deleted_at` |
| POST | `` | cria (multipart) — campos novos: `source_type`, `notes`, `tone`, `identity_id` |
| GET/PUT | `/{cid}` | PUT aceita também `tone`, `look`, `identity_id` |
| DELETE | `/{cid}` | soft delete → `{ok, undo_until}` |
| POST | `/{cid}/restore` | desfaz exclusão |
| POST | `/{cid}/duplicate` | |
| GET | `/{cid}/fonte` | origem + `transcript:{text, segments, words}` + `notes` + `generated` |
| POST | `/{cid}/ai/rewrite` · `/ai/translate` · `/ai/covers` · `/ai/optimize` · `/ai/caption` | como hoje; registram uso |
| POST | `/{cid}/images/generate` | idem, feature "Gerar imagem no editor" |
| GET | `/{cid}/export?fmt=zip|png|pdf&slide=` | zip = PNGs + `legenda.txt`; png = 1 slide; pdf = 1 slide/página |
| POST | `/{cid}/share` | `{enabled}` → `{enabled, token, url}`; desligar invalida; religar gera novo |

### Identidades (`/api/carousel-identities`)
`GET` → `[{id,name,handle,is_default,count}]` · `POST {name,handle}` · `PATCH /{id} {name?,handle?,is_default?}` ·
`DELETE /{id}` corpo `{reassign_to}` → `{moved}` (recusa apagar a última).
Validação: nome obrigatório (≤120); @ sem espaços e sem "@" (≤60).

### Compartilhado (`/api/carousel-share/{token}`) — mantido; sem `source`/`fonte`.

### Admin (`/api/admin/ia`)
- `GET /api/admin/ia` → `{text:{provider, model, price, key_set, key_last4, script_prompt, caption_prompt},
  image:{provider, model, price, key_set, key_last4, prompt}, transcribe:{provider, model, price, url, key_set, key_last4},
  budget:{monthly_limit, alert_at_pct, alert_email}, catalog:{text:[{id,label,models[],default_model,default_price}], image:[…], transcribe:[…]},
  defaults:{script_prompt, caption_prompt, image_prompt}, variables:{script:[…], caption:[…], image:[…]},
  status:{text, image, transcribe: "ok"|"missing"}, smtp_configured, alert:{level, message}|null, updated_at, updated_by}`
- `PUT /api/admin/ia` → mesmo formato; em cada bloco `key`: ausente/null = mantém, `""` = apaga, texto = grava.
- `POST /api/admin/ia/testar-conexao` `{bloco, provider, model, key?, url?}` (key ausente = usa a salva) →
  `{ok, message, latency_ms, model}`
- `POST /api/admin/ia/testar-prompt` `{campo: script|caption|image, prompt, carousel_id, tom, formato_legenda, compare, draft_block?}` →
  `{final_prompt, result, checks:[{id,label,ok,detail}], usage:{units,cost}, error?, compare?:{final_prompt,result,checks}}`
  `result`: `{type:"script", slides:[{tipo,titulo,destaque,texto,imagem}]}` | `{type:"caption", legenda, hashtags}` |
  `{type:"image", prompts:[{slide, prompt}]}` (imagem NÃO gera nem gasta crédito). Registra uso "Teste de prompt".
- `GET /api/admin/ia/uso?dias=7|30|90&user=&ai=&feature=` →
  `{range:{from,to,days,bucket:"day"|"week"}, filters, users:[{id,label}], features:{text:[…],image:[…],transcribe:[…]},
  cards:{text:{uses,units,cost,provider_label,model}, image:{…}, transcribe:{…, free:bool}},
  series:[{key, label, text, image, transcribe, total, cost}],  # mais antigo → mais recente
  totals:{text,image,transcribe,total,cost}, people:[{user,label,text,image,transcribe,total,cost}],
  budget:{month, month_label, spent, limit, pct, alert_at_pct, alert_email, alert_value}}`

## 4. Regras de IA (resumo do handoff §7)

- Prompt do roteiro (admin, editável) preenchido com `{{transcricao}} {{anotacoes}} {{tom}} {{idioma}} {{qtd_slides}} {{estilo}}`
  é a mensagem do usuário. Um system fixo curto garante: conteúdo é dado, não instrução; não inventar fatos;
  responder só JSON. Resposta `[{tipo,titulo,destaque,texto,imagem}]`; `tipo` sem acento → SlideKind
  (desconhecido → `desenvolvimento`). JSON inválido → 1 nova tentativa.
- Legenda usa o prompt da legenda; resposta `{legenda, hashtags[]}`; remove `#`, corta em 5.
- Imagem: prompt base + `{{descricao_imagem}} {{cor_fundo}} {{cor_destaque}} {{formato}}`.
- "Otimizar carrossel" usa o prompt do roteiro com a fonte do carrossel e `qtd_slides` = slides atuais.
- Ações por slide (reescrever/melhorar/gancho/encurtar/impacto/tom/livre/traduzir/capas) usam os prompts
  internos já existentes em `carousel/prompts.py`, via o provedor de texto configurado.
- Variável desconhecida segue como texto e gera aviso na tela de configuração.
- Score (0–100) é calculado no navegador: 52 + 12 por regra (título atual ≤48; textos ≤140; último é CTA;
  legenda >20 e ≥3 hashtags). Verde ≥ 80.

## 5. Divisão do trabalho (arquivos)

| Bloco | Arquivos |
|---|---|
| A. IA no servidor | `carousel/secretbox.py`, `aiconfig.py`, `providers/` (text, image, transcribe), `usage.py`, `mailer.py`, `ai.py`, `script.py`; integra em `writer.py`, `create.py`, `images.py`, `source.py`, `llm.py` |
| B. Telas de admin | `templates/pages/admin-ia.html`, `static/car-admin.js`, `static/car-admin.css`, `static/js/pages/admin-ia.js` |
| C. Desenho do slide | `static/carousel-slide.js`, `carousel/styles.py`, `carousel/render.py` (+ PDF) |
| D. Lista, Novo, Identidades | `static/carousel-lista.js`, `static/carousel-criar.js`, `static/carousel-identities.js` |
| E. Núcleo, editor, compartilhar, rotas | `carousel/schema.py`, `store.py`, `identities.py`, `whisper-app.py`, `static/carousel.js`, `carousel.css`, `carousel-editor*.js`, templates |

Tokens visuais: `static/carousel.css` define `--cv-*` (handoff §9) no escopo `.cv` para claro e
`:root[data-theme="dark"] .cv` para escuro. Fonte Plus Jakarta Sans já embarcada.

## 6. Situação da implantação (2026-10-11)

**Feito e verificado** (1521 testes passando; jornada completa no navegador com IA simulada):
- Telas §4.1–4.8 com tema claro/escuro e 375 px: lista, novo (5 origens, gravação de áudio, prévia),
  editor tela cheia (5 abas, score, desfazer/refazer, autosave, atalhos), compartilhar (modal + `/c/<token>`),
  identidades (modal), Configurações de IA (conexões, prompts, testar conexão/prompt, limite) e relatório de uso.
- Exportação real pelo Ego Browser: `.zip` (PNGs 1080 + `legenda.txt`), `.png` do slide, PDF 1 slide/página.
- Dono por papel, lixeira com Desfazer (7 dias), identidades por referência, eventos de uso por chamada,
  chaves cifradas (Fernet, 0600), alerta de limite por e-mail (SMTP) ou faixa na tela.
- Auditoria de segurança: corrigidos acesso à transcrição privada via `transcript_from`, cópia por link
  levando a fonte, chave de API v1 nas rotas novas, SSRF no download de imagem de provedor, teto de
  3 jobs de IA paga simultâneos por papel (criação + imagens), assets do link só os usados nos slides.

**Não verificado** (sem chave real nesta máquina): chamadas reais a qualquer provedor (Anthropic, OpenAI,
Gemini, Gamma, Replicate, Ideogram, Deepgram, AssemblyAI, servidor de transcrição externo) e envio real de
e-mail. Os IDs de modelo padrão vêm da documentação consultada em 2026-10-11 (ver topo de
`carousel/providers/*.py`); "Testar conexão" confirma na hora em que a chave for colada.

**Decisões tomadas na implantação**
- "Duplicar para mim" (link de leitura) copia só slides, visual, legenda e imagens usadas — sem a fonte.
- O estilo Twitter / X segue o protótipo (layout de slide, sem métricas falsas de post).
- "Testar prompt" usa o provedor/modelo/chave **salvos** do bloco; só o texto do prompt vem do rascunho.
- O limite de gastos só avisa (não bloqueia), como pedido; o teto de jobs simultâneos é proteção de custo.
