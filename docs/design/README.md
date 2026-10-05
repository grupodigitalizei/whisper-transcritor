# Telas de Carrosséis em HTML (para redesenho)

Snapshots estáticos da aba **Carrosséis**, gerados do app rodando com dados de exemplo.
Abra [index.html](index.html) para navegar.

| Arquivo | Tela |
|---|---|
| `01-lista-*.html` | Meus carrosséis (grade, busca, ordenação, menu ⋮) |
| `02-criar-*.html` | Novo carrossel (formulário) |
| `03…06-editor-*.html` | Editor com as abas Conteúdo, Design, IA e Legenda |
| `07-compartilhado-*.html` | Vista compartilhada (somente leitura) |

Cada tela existe em `-light` e `-dark`. O tema vem do atributo `data-theme` em `<html>`.

## O que são
- **HTML estático, sem JavaScript.** Botões, abas e menus não reagem a cliques: servem para ver e redesenhar.
- **Autossuficientes.** CSS, fonte (Plus Jakarta Sans) e imagens estão embutidos (por isso ~1,8 MB cada).
- **Mesma estrutura do app real.** Classes `.car-*` são do módulo Carrosséis; o resto (menu lateral, cabeçalho) é o app.
- Conteúdo de exemplo: 4 carrosséis fictícios (autora "Ana Silva"), imagens de teste em cor sólida. Nenhum dado real.

## Onde o design vive no código
- `static/carousel.css` — todo o estilo da aba (usa os tokens de `static/style.css`).
- `static/carousel.js`, `carousel-lista.js`, `carousel-criar.js`, `carousel-editor.js`, `carousel-editor-panels.js` — comportamento e marcação.
- `static/carousel-slide.js` — **desenho do slide** (o produto em si). Tem regras exatas de layout (ver `docs/CARROSSEL-FRONTEND.md` §6); o redesenho da interface não deve alterar o resultado exportado dos slides.

## Ao redesenhar
Mantenha, para não quebrar o app: os `id` (`car-view-*`, `car-ptab-*`, `car-panel-root`, …), `role`/`aria-*`, `data-slide-part`/`data-drag-part`, e os tokens de tema (claro/escuro). Alvos de toque ≥ 44 px e fontes ≥ 16 px em campos (ver `AUDITORIA-UI-UX.md`).

## Sugestão de pedido ao Claude Design
> Redesenhe estas telas de “Carrosséis” mantendo a estrutura funcional (lista → criar → editor com 3 colunas: slides, palco, painel). Melhore hierarquia visual, espaçamento e consistência entre claro/escuro. Preserve ids, roles/aria e a legibilidade em 390 px. Não altere o desenho dos slides (miniaturas e palco).

## Como regenerar
Os arquivos saem de um script que abre o app de teste no Ego Browser e grava o DOM de cada tela. Se a interface mudar, peça para regenerar.
