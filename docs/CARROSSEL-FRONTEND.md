# Carrosséis — frontend do CarrosselPronto e como reproduzir no Whisper Transcritor

Complemento de [CARROSSEL.md](CARROSSEL.md) (backend, fluxo e dados). Aqui: telas, rotas, design,
componentes, máquina de estados e **a regra exata de desenho dos slides**, com o mapeamento para o
front do nosso sistema (HTML + JS puro, abas `switchMainTab`, tema claro/escuro por variáveis CSS).

Fonte: bundle publicado em `carrosselpronto.com.br` (35 arquivos JS/CSS lidos), capturas de tela e
uma sessão real de uso. Confiança: ✅ visto no código/tela · 🛠️ proposta nossa.

> **Sobre cópia.** Os arquivos baixados estão minificados e ficaram só no diretório temporário da
> sessão — **não entraram no repositório**. O que se reaproveita é a **estrutura, as regras e os
> números de layout** (fatos funcionais). Texto de marketing, nome, logo e preços deles **não**
> devem ser copiados; no nosso sistema use identidade própria.

---

## 1. Mapa de rotas (✅)

| Rota deles | Tela | Equivalente no nosso sistema 🛠️ |
|---|---|---|
| `/` | Landing (hero, 3 passos, planos) | **não precisa** — a aba já é interna |
| `/auth` | Entrar / criar conta | **não precisa** — usa o login existente (`login.html`) |
| `/novo` | Formulário de criação | Sub-tela **Criar** da aba Carrosséis |
| `/carrosseis` | Meus carrosséis (grade + busca + ordenação) | Sub-tela **Meus carrosséis** |
| `/editor/$id` | Editor (3 painéis) | Sub-tela **Editor** |
| `/p/$token` | Link público de compartilhamento (abre cópia) | Fase 2 (opcional) |
| `/pagamento-confirmado` | Pós-compra | **não se aplica** |

No nosso app não há roteador: cada tela é um painel dentro de `#card-carousel` e a navegação é
`switchMainTab('carousel')` + um estado interno (`lista | criar | editor`).

---

## 2. Design system deles (✅ valores literais do CSS)

Tema **escuro único**, base shadcn/Tailwind v4, cores em `oklch`:

| Token | Valor |
|---|---|
| `--background` | `oklch(16% 0.012 60)` (quase preto quente) |
| `--foreground` | `oklch(97% 0.008 90)` |
| `--card` / `--popover` | `oklch(21% 0.014 62)` |
| `--primary` / `--ring` | `oklch(74% 0.19 55)` (laranja) |
| `--primary-foreground` | `oklch(17% 0.02 60)` |
| `--secondary` | `oklch(27% 0.016 62)` |
| `--muted` / `--muted-foreground` | `oklch(25% 0.012 62)` / `oklch(72% 0.014 80)` |
| `--accent` | `oklch(30% 0.02 62)` |
| `--destructive` | `oklch(60% 0.22 25)` |
| `--border` / `--input` | `oklch(32% 0.014 62)` |
| `--radius` | `0.75rem` |
| selo "verificado" | `oklch(70% 0.17 235)` |

Tipografia: **Manrope** 400/500/600/700/800 (Google Fonts); títulos de tela usam a mesma família.
Logo: texto `CARROSSEL` + `PRONTO` colorido em `--primary`.

🛠️ **No nosso sistema**: não copiar a paleta. Usar as variáveis já existentes (`--blue`, `--slate-*`,
`--surface*`, tema claro/escuro via `:root[data-theme="dark"]`) e a fonte **Plus Jakarta Sans** já
embarcada. Só os **slides** (o produto em si) usam as paletas da seção 6, porque são conteúdo, não UI.

---

## 3. Tela "Criar" (`/novo`) (✅)

Coluna única estreita, de cima para baixo:

1. Título **Novo carrossel** + linha de cota ("3 de 3 carrosséis grátis restantes").
2. Descrição curta.
3. **Link do Reel ou carrossel** (input, opcional).
4. Dois botões lado a lado: **Gravar áudio da história** · **Escolher até 10 fotos**.
5. **Vídeo do Reel** — área de upload (clique para escolher).
6. **Conteúdo falado / anotações** — `textarea` (opcional).
7. Bloco **Identidade nos slides**: botão de foto de perfil (avatar redondo), **Nome**, **@ do Instagram**.
8. Select **Estilo visual** (7 opções).
9. Select **Imagens do carrossel** (`print | none | ai | manual`).
10. Botão primário **Criar meu carrossel**.

**Estado de progresso** (✅ textos): ao clicar, a tela vira uma lista de etapas com contador
"Ns decorridos" e botão **Cancelar criação**:

`Lendo o conteúdo → Preparando vídeo, áudio e fotos → Criando o roteiro e os slides → Salvando o carrossel → Abrindo o editor`

O cancelamento é uma flag (`cancelled.current`) checada **entre** etapas — não aborta a requisição em voo.
Gravação de áudio: botão alterna *gravar/parar*, `MediaRecorder`, vira `audio/webm` ou `audio/mp4`
e depois é convertido para WAV no navegador antes do envio (✅).

🛠️ Nossa versão reaproveita o padrão de **barra/lista de progresso por `task_id`** já usado em
transcrição (`/api/progress/{task_id}`) e acrescenta o cancelamento no servidor (flag na tarefa).

---

## 4. Tela "Meus carrosséis" (`/carrosseis`) (✅)

- Cabeçalho: logo · botão **Novo carrossel** · Sair.
- Título **Meus carrosséis** + linha de cota/plano.
- Barra: busca "Buscar pelo título…" + select de ordenação (**Mais recentes**…).
- Contador "N carrosséis".
- **Grade** de cartões altos (proporção 4:5):
  - 1º cartão tracejado **Criar novo carrossel — Reel, áudio ou texto**;
  - demais: miniatura (`thumbnail_url`, ou o título sobre fundo quando não há imagem), título,
    menu `⋮` (ações não inspecionadas — presumivelmente renomear/duplicar/excluir), data relativa ("Hoje, 22:46") e ação **Editar carrossel**.

🛠️ Nossa versão: grade CSS `repeat(auto-fill, minmax(220px, 1fr))`, mesma ordem de elementos.
A miniatura é o PNG do slide 1 renderizado pelo servidor.

---

## 5. Editor (`/editor/$id`) — 3 painéis (✅ capturas + código)

```
┌──────────────────────────── barra superior ─────────────────────────────┐
│ ← voltar │ [título editável] │ tipo(chip) │ [estilo ▾] │ [formato ▾]    │
│                          Score │ ↶ │ ↷ │ [Baixar tudo (.zip)] │ Mais…  │
├──────────┬──────────────────────────────────────────┬───────────────────┤
│ lista de │              palco central               │  painel direito   │
│ slides   │  faixa de aviso (ex.: "Buscando as       │  abas:            │
│ (miniat. │  fotos dos slides… 4 de 5")              │  Conteúdo/Design/ │
│ + tipo + │  slide ampliado (clique p/ editar texto) │  IA/Legenda       │
│ título)  │  barra: [Foto] [Texto] [Espaço ±] [Mais] │                   │
│ [+Slide] │  [Excluir slide]   "Objetivo: …"         │                   │
└──────────┴──────────────────────────────────────────┴───────────────────┘
```

**Barra superior**: título editável inline · chip com o tipo (`Reflexão`) · select de estilo (7) ·
select de formato (`1080×1350 Feed 4:5`, `1080×1080 Feed 1:1`, `1080×1920 Stories`) · **Score do
carrossel** · desfazer/refazer · **Baixar tudo (.zip)** · "Mais opções de download".

**Lista de slides (esquerda)**: miniatura renderizada com o mesmo componente do palco, numeração +
rótulo do `kind` ("1. Capa"), prévia do título; item ativo com contorno laranja; botão **+ Slide**.
Reordenação por "Mover para cima/baixo" no painel (✅) — arrastar não foi observado.

**Palco**: o slide é renderizado em tamanho real (1080×1350) e **escalado por CSS `transform: scale()`**
(componente `p`: `scale = largura / w`, `transform-origin: top left`, `overflow:hidden`, raio 12).
É o **mesmo componente** usado na miniatura, no palco e na exportação → garante WYSIWYG.

**Edição direta no slide** (✅): clique no título/texto → vira `contentEditable` com cursor no fim;
`Esc` confirma (no título o `Enter` quebra linha; no texto de uma linha confirma); clique em uma parte seleciona-a (contorno tracejado de 4 px na
cor de destaque, `outlineOffset:10`); partes **título / texto / autor / imagem** têm alça `↕`
para ajuste vertical (`titleOffsetY`, `bodyOffsetY`, `authorOffsetY`); a foto arrasta (zoom e `imageOffsetY`).

**Painel direito**

| Aba | Controles |
|---|---|
| **Conteúdo** | identidade da conta (foto, nome, @) · idioma (trocar reescreve tudo) · ordem/duplicar · colaboração (2 perfis) · compartilhar por link · tipo do slide · título · texto complementar · palavra em destaque · imagem sugerida (+ Escolher imagem / Gerar com IA / Enviar imagem / Remover) |
| **Design** | modo de imagem global (No topo / Tela cheia / Só texto) · cores fundo/texto/destaque · alinhamento (esq/centro/dir/justificar) · largura das caixas de título e texto · tamanho do título e do texto · espaçamento · **formato da foto** (Foto em cima / embaixo / Quadrado / Cartão / Tela cheia / Sem foto) + "Aplicar a todos" · zoom · posição vertical · tamanho · Reenquadrar · Recortar de novo |
| **IA** | Regenerar slide · Melhorar copy · Criar outro gancho · Encurtar texto · Deixar mais viral · 8 tons · Criar novas capas |
| **Legenda** | Gerar (Curta / História / Direta) · Copiar · Salvar (fica no carrossel) |

**Salvamento**: cada mudança faz `update` direto na linha do slide/carrossel (autosave, sem botão
"Salvar"); desfazer/refazer mantém pilha no cliente (✅ botões presentes). 🛠️ Nossa versão:
`PATCH /api/carousel/{id}/slide/{pos}` com *debounce* de ~600 ms e pilha de histórico em memória.

---

## 6. Regra de desenho do slide (✅ extraída de `SlideCanvas`)

Tela lógica: `W×H` do formato (4:5 = 1080×1350). Fonte `Manrope`. Fundo `design.bg ?? style.bg`,
texto `design.fg ?? style.fg`, destaque `design.accent ?? style.accent`.

Parâmetros por slide (`slides.design`, todos opcionais, com os padrões):

| Chave | Padrão | Faixa |
|---|---|---|
| `align` | `left` | left/center/right/justify |
| `titleSize` / `bodySize` | do estilo | — |
| `imageMode` | do estilo | `half`(topo) · `bottom` · `square` · `card` · `full` · `none` |
| `spacing` | 28 | px entre elementos |
| `imageZoom` | 1 | — |
| `imageOffsetY` | 70 | % (object-position vertical) |
| `imageHeight` | 1 | 0,4–2 (multiplicador) |
| `titleWidth` / `bodyWidth` | 1 | 0,4–1,15 |
| `titleOffsetY` / `bodyOffsetY` / `authorOffsetY` | 0 | px (translateY) |
| `showAuthorAvatar/Name/Handle`, `authorHidden` | visível | — |
| `titleHighlights` / `bodyHighlights` | [] | palavras extra a destacar |
| `titleTextStyles` | [] | `[{start,end,scale}]` — escala de trecho do título |

**Estrutura (estilos comuns — todos menos `twitter`)**

- Contêiner `W×H`, `display:flex; flex-direction:column`, fundo sólido.
- **Imagem `half` (topo)**: bloco de altura `min(H·0,38·imageHeight, H·0,72)`; `<img>` cobrindo
  (`object-fit:cover`, `object-position:center {offsetY}%`, `scale(zoom)`); *overlay* de degradê
  `linear-gradient(180deg, bg 0%, bg|cc 18%, bg|00 45%), linear-gradient(0deg, bg 0%, bg|00 20%)`.
- **`bottom`**: igual, no rodapé, altura `H·0,36·imageHeight`, degradê `bg 0% → bg|00 24%`.
- **`full`**: imagem absoluta cobrindo tudo + degradê `bg|22 0% → bg|dd 55% → bg 100%`.
- **`square`**: quadrado `min(620·imageHeight, W−140)` **entre** título e texto, raio 40.
- **`card`**: retângulo `min(880·min(1,2,imageHeight), W−140) × min(H·0,30·imageHeight, H·0,6)`
  **depois** do texto, raio 36.
- Área de texto: `flex:1`, centralizada na vertical, padding `60px 90px` (com imagem topo/baixo) ou `90px`,
  `gap = spacing`, `align-items` conforme `align`.
- **Autor** (opcional, acima do título): avatar redondo **94 px** com borda 3 px na cor de destaque
  (fallback = inicial maiúscula num círculo de destaque), nome 34 px/800 com selo de verificado,
  `@handle` 27 px/400 a 70 % de opacidade; colab: segundo avatar sobreposto (`margin-left:-34`),
  modos `two_names`/`two_handles`/`handle`/`avatar`, escopo `all|first_last|last`.
- **Título**: `fontSize = round(titleSize·0,86)`, peso **800**, `line-height 1,08`,
  `text-transform: uppercase` se o estilo pede, `maxWidth 900·titleWidth`, `white-space: pre-wrap`.
- **Texto**: `bodySize`, peso 400, `line-height 1,35`, `maxWidth 880·bodyWidth`; cada linha do `body`
  (separado por `\n`) é um parágrafo sem margem; `translateY = spacing·0,6` por padrão.
- **Destaque**: a(s) palavra(s) de `slide.highlight` + `titleHighlights/bodyHighlights` são localizadas
  **sem diferenciar maiúsculas**, preferindo o termo mais longo e a ocorrência mais à esquerda, e
  pintadas com a cor de destaque (`<span style="color:accent">`).
- **Paginação**: pílula no canto inferior direito — `position:absolute; bottom:44; left/right:90;
  font-size:20; opacity:.75`; contorno de 2 px e texto na cor de destaque, raio 999, padding `6×18`,
  texto `n/N`.

**Estilo `twitter`** (✅): layout de *post*, não de slide — padding `94px 76px 88px` (`150px 76px 112px`
se H>1400), conteúdo centralizado na vertical; cabeçalho com avatar **112 px**, nome, @; corpo com
**hashtags coloridas** (regex `#[\p{L}\p{N}_]+` → cor de destaque, peso 500); imagem opcional com
altura `min(H·0,52, (card 260 | square 500 | padrão 420)·imageHeight, H·0,31·imageHeight)`;
rodapé com **métricas falsas determinísticas** (resposta, repost, curtida, views) geradas a partir de um
hash FNV-1a de `id:index` (mesmo slide ⇒ mesmos números) e formatadas `K/M`; hora relativa (`12min`, `3h`, `1d`).

🛠️ **Implementação no nosso sistema** — duas camadas que precisam bater:
1. **Preview** no navegador: o mesmo desenho em HTML/CSS (um `<div>` 1080×1350 com `transform: scale`).
2. **Render final** no servidor (Pillow) seguindo **os mesmos números acima**; ou, para fidelidade
   total sem duplicar lógica, abrir esse mesmo HTML no ego-browser e capturar o screenshot de cada slide.
   Recomendo começar pela segunda opção (uma só implementação de layout) e migrar para Pillow só se a
   velocidade importar.

---

## 7. Estado e dados no cliente (✅)

- Cache de consultas (TanStack Query): chaves `['carousel', id]`, lista de slides, perfil.
- Cache de imagens em `Map` por caminho (`slide-images/...`) → *dataURL*, para o preview/exportação não
  rebaterem o storage.
- Fila de geração de imagens (slide a slide; não verifiquei se há paralelismo), contador `{done,total}`, conjunto de
  slides "em andamento" (spinner na miniatura) e faixa de aviso no palco.
- Efeito de **retomada**: ao abrir o editor com `status = gerando_imagens`, dispara a geração apenas
  dos slides sem imagem e com `image_prompt`; ao terminar, `status = pronto`.

🛠️ Nossa versão: o servidor guarda o `status` e as imagens; o front faz *polling* leve de
`GET /api/carousel/{id}` enquanto `status != pronto` (mesmo padrão de `/api/progress`).

---

## 8. Exportação (✅)

1. Para cada slide: esperar todas as `<img>` (até 6 s cada, com `decode()`), renderizar com html2canvas na
   resolução do formato (JPEG 0,95 ou PNG) — **duas passadas** de render para evitar imagem em branco.
2. Nome `<titulo>-NN.<ext>`; `.zip` com pasta `<titulo>/` (JSZip) ou downloads individuais.
3. "Mais opções de download": formato (JPG/PNG), formatos de proporção, slide atual vs. todos.

🛠️ Nossa versão: `GET /api/carousel/{id}/export?fmt=png|jpg&format=4:5|1:1|9:16` devolve o `.zip`
(servidor renderiza — sem html2canvas no front).

---

## 9. Acessibilidade e qualidade (observações)

- ✅ Eles usam `aria-label` em alças e ícones (`Mover título`, `Conta verificada`); controles Radix têm foco/teclado.
- ⚠️ O texto dos slides é desenhado em tamanhos grandes porque o destino é o feed; o preview reduzido
  fica ilegível nas miniaturas — normal, mas a lista lateral deve mostrar também o **título em texto**
  (eles fazem isso).
- 🛠️ No nosso app seguir as regras já existentes de `AUDITORIA-UI-UX.md` (alvos de toque, contraste,
  `onTablistKey`, `role="tab"`).

---

## 10. Plano de implementação do frontend 🛠️

Ordem sugerida (cada passo é testável e entregável):

1. **Aba "Carrosséis"** em `index.html` (`#main-tab-carousel` + `#card-carousel`), com as 3 sub-telas
   escondidas/alternadas por `switchCarouselView('lista'|'criar'|'editor')`; JS em `static/carousel.js`
   (arquivo novo, não inflar `app.js`).
2. **Criar**: formulário da seção 3 + progresso por `task_id`.
3. **Lista**: grade + busca + ordenação (client-side).
4. **Componente de slide** (`renderSlide(slide, style, format, opts)`): HTML conforme a seção 6;
   usado na miniatura, no palco e (se escolhido) na captura.
5. **Editor mínimo**: lista lateral, palco com edição de título/texto/destaque, troca de estilo e formato,
   autosave, exportar `.zip`.
6. **Painéis Design/IA/Legenda** e extras (desfazer/refazer, colab, compartilhar).

Testes: o repositório já tem `tests/` em pytest; o lado servidor (estilos, contrato do roteiro, export)
entra lá. O desenho dos slides se valida comparando a captura do slide de teste nos 7 estilos × 3 formatos.

---

## 11. Não verificado

- Telas `/auth` e `/p/$token` (só li o código, não naveguei).
- Comportamento de arrastar/reordenar slides, desfazer/refazer e "Reenquadrar foto" na prática.
- Exportação real (`.zip`/PDF — a landing cita PDF; no editor vi só `.zip`/JPG/PNG).
- Tabelas de preço e fluxo de checkout (fora de escopo).
