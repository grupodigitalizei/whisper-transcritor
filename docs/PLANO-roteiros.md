# PLANO · Módulo Roteiros (Mestre Viral com Claude)

Planejado e executado com Opus 5.5 na branch `feat/roteiros` (worktree `~/Projects/pessoal/whisper-transcritor-roteiros`).

## Decisões do usuário (fixas)

1. **Método carregado pela tela.** Nada do método da ADIN entra neste repositório. O admin carrega os arquivos (V7 e INICIAR_AQUI) nas configurações do módulo, ou importa direto de `~/Projects/adin/mestre-viral-roteiros/metodo`. Ficam em `.whisper_data/roteiros/metodo/`.
2. **Todos usam, só o admin escolhe modelo e esforço.** A equipe cria roteiros com o padrão do admin. O admin pode trocar modelo e esforço em cada mensagem.
3. **Três fontes de referência:** texto ou link colado, transcrição do próprio sistema (respeitando o que cada papel vê) e pesquisa na internet.
4. **Teste real só com chave e aprovação.** Tudo é testado com o modelo simulado. A chamada real acontece depois que o usuário colocar a chave e aprovar o gasto.

## Decisões de arquitetura (recomendadas, reversíveis)

- **Só Anthropic.** O módulo usa conversa de várias mensagens, busca na web do servidor, cache de prompt e streaming. OpenAI e Gemini do bloco de texto não servem aqui. A chave é a mesma das Configurações de IA (`aiconfig.key_for("text", "anthropic")`), com `ANTHROPIC_API_KEY` como alternativa.
- **Conversa = INICIAR_AQUI.** O sistema do prompt é o INICIAR_AQUI seguido do V7. O formulário vira a primeira mensagem do usuário com as respostas do Passo 1 e as escolhas de semente e CTA. O Claude responde com o Passo 2 (confirmação) e depois com a entrega. Os ajustes seguem no mesmo chat.
- **Fonte da referência:**
  - link: o Claude abre com `web_fetch`, ferramenta do servidor da Anthropic. Este servidor não busca nada, o que evita SSRF;
  - pesquisa: `web_search_20260209`;
  - transcrição: o texto do `.txt` entra na mensagem dentro de `<conteudo>`, tratado como dado.
- **Cache:** marcador explícito no fim do sistema, com TTL de 1 hora, e cache automático no histórico. Com isso, os ajustes custam pouco.
- **Streaming num job.** A geração roda num `carousel.jobs` (thread), com `messages.stream`. O texto parcial fica num registro em memória, e a tela consulta a cada segundo, no mesmo padrão dos outros módulos.
- **Histórico sem edição.** Cada resposta é salva com os blocos de conteúdo completos (texto, thinking e resultados de busca) e reenviada sem mudança. Isso cumpre a regra de "preserved thinking" das versões 5.x. Nunca editamos uma mensagem antiga.
- **`pause_turn`:** quando a busca pausa o turno, o loop continua sozinho, até 5 vezes.
- **Proteção contra recusa:** `fallbacks="default"` com o beta `server-side-fallback-2026-07-01`, como no `carousel/llm.py` (variável `CARROSSEL_FALLBACK`). Uma recusa vira uma mensagem clara.
- **Uso e custo:** um evento por chamada em `carousel.usage`, com os rótulos "Roteiros: criar" e "Roteiros: ajustar". Unidades = entrada + escrita em cache + saída + 10% da leitura em cache. É uma aproximação, porque o relatório usa um preço único por milhão. Os tokens exatos ficam salvos por mensagem.
- **Banco:** SQLite próprio (`.whisper_data/roteiros/roteiros.db`), no padrão de `videos/db.py`.
- **Limites:**
  - 3 gerações ao mesmo tempo por papel;
  - mensagem de até 20 mil caracteres;
  - referência de até 120 mil caracteres;
  - até 60 mensagens por conversa;
  - até 5 buscas na web por resposta (o admin pode mudar).

## Partes

- **A. Pacote `roteiros/`:**
  - `db.py` (esquema e migrações);
  - `repo.py` (SQL);
  - `metodo.py` (arquivos do método);
  - `settings.py` (modelo, esforço e busca padrão);
  - `claude.py` (chamada com streaming, ferramentas, cache, fallback e erros, mais o `FakeChat`);
  - `service.py` (monta a 1ª mensagem, roda o job e grava a resposta);
  - `live.py` (texto parcial em memória).
- **B. Rotas** `APIRouter(prefix="/api/roteiros")` em `whisper-app.py`:
  - o prefixo entra em `_BEARER_FORBIDDEN_PREFIXES`;
  - dono por papel, com 404 para quem não é dono;
  - as rotas de configuração e de método são só do admin.
- **C. Página** `/roteiros` no grupo "Criar": `templates/pages/roteiros.html`, `static/roteiros.js`, `static/roteiros.css` e `static/js/pages/roteiros.js`. Só `textContent`, nada de `innerHTML`.
- **D. Testes** `tests/test_roteiros.py`, sem rede:
  - banco;
  - chamada (cliente Anthropic simulado, conferindo os argumentos exatos);
  - service com `FakeChat`;
  - rotas por papel;
  - front sem `innerHTML`.
- **E. Documentação:** seção no README.

## Riscos e pendências

- **Sem chave configurada hoje.** O teste real depende do usuário.
- **Custo da busca na web:** US$ 10 por mil buscas, além dos tokens.
- **Haiku 4.5** não aceita `effort` e usa `budget_tokens`. O módulo trata cada modelo de acordo com o que ele aceita.
- **Publicar** (reiniciar o servidor que a equipe acessa pelo Tailscale) só com "pode subir".
