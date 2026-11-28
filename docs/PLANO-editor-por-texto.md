# PLANO · Editor de vídeo pelo texto, nativo no Transcritor

Estudo de 18/11/26. Para executar na branch `feat/editor-por-texto`.

## O que o usuário pediu

1. **O editor faz parte do Transcritor.** Ele não abre como outro sistema numa aba à parte, como faz hoje o Rescript em `/editor-texto`.
2. **A escolha acontece no envio.** Ao mandar o arquivo, a pessoa marca **"Só a transcrição"** ou **"Transcrever e editar o vídeo"**. Tudo fica organizado no mesmo lugar.
3. **Silêncios com inteligência.** O Rescript corta toda pausa acima de 0,3 s. Aqui, o sistema decide pausa por pausa. Ele corta a pausa vazia e mantém o respiro natural em momento sentimental.
4. **O conhecimento vale para a decupagem e os cortes.** A mesma base serve para decupar lives e aulas, montar cortes e entregar para o DaVinci.
5. **Os modelos ficam baixados no computador.** Nada depende de baixar na hora do uso.

## O que o estudo mostrou

**O que o Rescript faz de verdade** (v1.2.5, lido no código):
- **Transcrição no navegador:**
  - modelos Whisper Base ou Small em ONNX;
  - VAD Silero;
  - pyannote para separar quem fala;
  - um alinhador wav2vec2/MMS que acerta o tempo de cada palavra.
- **Silêncio:** corta qualquer intervalo entre palavras com mais de **0,3 s** e deixa **0,05 s** de folga. Ele não olha o volume do áudio nem o contexto.
- **Vícios de linguagem:** lista fixa ("hã", "ãh", "hum"…). Também marca trechos em que o VAD ouve voz e a transcrição não registrou palavra nenhuma.
- **Exportação:** um único comando ffmpeg com `trim` e `concat`, **sem suavizar o áudio no ponto do corte**, o que pode deixar estalos.
- **Licença:** PolyForm Noncommercial, que proíbe uso comercial. Usar com vídeo da ADIN ou de cliente exigiria licença do autor.

**Conclusão:** o que o Rescript tem de valioso é a ideia e a experiência de uso. Os algoritmos são simples, e o servidor do Transcritor roda modelos bem maiores do que o navegador aguenta. Reconstruímos do zero, sem copiar código, e o resultado fica melhor e sem problema de licença.

**O que o Transcritor tem hoje:**
- **Motor:** usa o openai-whisper e o MLX (turbo pela GPU do Mac), mas **sem o tempo de cada palavra** (`_transcribe_one` não passa `word_timestamps`). Este é o primeiro bloqueio.
- **O que fica salvo:** o JSON guarda só os trechos, o filtro de vícios mexe só no `.txt`, e a mídia pode já ter sido apagada (o selo "Original apagado").
- **Base para reaproveitar:**
  - `compressor.py`: renderização com o codificador de hardware do Mac, troca atômica do arquivo, progresso e cancelamento;
  - `videos/analyze.py` e `carousel/ai.py`: Claude com resposta estruturada e registro de custo;
  - `carousel/jobs.py`: tarefas em segundo plano;
  - o padrão de páginas `_PAGES`, testado automaticamente.

**O que você já sabe sobre edição** (skills e scripts em `~/Projects/conhecimento-edicao-video` e outros):
- **Padrão da Andreia:**
  - silêncio abaixo de **−46 dB**, medido a cada 10 ms;
  - pausas curtas, abaixo de 0,25 s, ficam dentro da fala;
  - o começo da palavra recua até 0,15 s e o final se estende até 0,25 s, para não engolir sílaba fraca;
  - cada corte cai no ponto mais silencioso num raio de ±0,15 s.
- **Outros padrões:** NAIE "seco" (−38 dB) e GC "justo" (corta todo silêncio acima de 0,10 s, com fade de 15 ms).
- **Regras de julgamento:**
  - pausa antes de uma revelação fica;
  - respiração antes de uma confissão fica;
  - gagueira antes de vulnerabilidade fica;
  - repetição que vai crescendo fica;
  - "né?" e "sabe?" ficam;
  - pausa longa encolhe (de 3 s para cerca de 1 s) em vez de sumir;
  - no CTA, nenhuma pausa sai se o cliente pedir;
  - nada de silêncio no começo de um corte;
  - na dúvida, mantém, porque "o editor pode cortar, não pode acrescentar".
- **Precisão:**
  - o tempo do Whisper erra cerca de 0,1 s e deriva até 2 s em arquivos longos;
  - o corte é conferido no vale de volume e encaixado no quadro do vídeo;
  - fade de 12 a 15 ms em cada emenda;
  - a legenda reaproveita os tempos originais em vez de transcrever de novo;
  - a sincronia é conferida em 7 pontos.
- **Código pronto para virar módulo:**
  - `editar_andreia.py` (`cortes()`);
  - `perfil.py`, `borda.py` e `alinhar.py`;
  - `sincronia.py` e `conferir.py`;
  - `edl.py` (EDL CMX3600);
  - o formato de lista de cortes `cortes_tierA.json`.
  
  Hoje são três cópias do mesmo algoritmo com valores diferentes.

## Decisões de arquitetura (recomendadas)

1. **Editor nativo, no visual do Transcritor.** Uma página `/editor/<arquivo>` em Jinja e JS puro, como as outras. O Rescript sai quando o nativo cobrir o uso diário (Parte F). Até lá, continua como está.
2. **O servidor pensa e o navegador mostra.** Transcrição, alinhamento, análise de áudio, julgamento das pausas e renderização rodam no servidor, com os modelos grandes. O navegador cuida do texto, da prévia e das decisões. Assim não é preciso COOP/COEP nem baixar 300 MB de wasm em cada computador.
3. **A palavra é a fonte da verdade.** Cada palavra guarda `{texto, início, fim, quem fala, apagada}`. As pausas viram objetos `{início, fim, decisão: cortar|encurtar|manter, motivo, travada}`. A lista de cortes é **sempre calculada** a partir disso e nunca editada à mão. É a mesma ideia do Rescript, com as pausas como objetos de primeira classe.
4. **Um motor de cortes só, com perfis.**
   - O pacote `edicao/` junta as três cópias do algoritmo num motor parametrizado.
   - Perfis iniciais: **ADIN natural** (o padrão), **Seco (NAIE)**, **Justo (GC)** e **Personalizado**.
   - Cada perfil guarda: limiar em dB, pausa mínima, folgas, como encolher pausas longas e o fade.
5. **Inteligência em duas camadas.**
   - **Regras (grátis e instantâneas):**
     - classificam cada pausa pelo volume, pela duração e pelo que vem antes e depois (fim de frase, pergunta, palavra emocional, respiração audível);
     - resolvem cerca de 80% dos casos.
   - **Claude (só nas pausas duvidosas e nos trechos marcados como sentimentais):**
     - recebe o texto em volta e a lista de pausas, com as regras das skills como instrução;
     - devolve `cortar | encurtar para X s | manter` com um motivo curto;
     - usa `carousel/ai.py`, saída pydantic e registro de custo.
   - **Você vê tudo na tela:**
     - verde = vai sair;
     - âmbar = vai encolher;
     - azul com cadeado = respiro mantido;
     - cada uma com o motivo, e um clique troca.
   - **Na dúvida, mantém.**
6. **Precisão antes do corte.** Ao apagar uma palavra, a borda do corte é ajustada no vale de volume (±0,15 s). Depois é encaixada no quadro do vídeo: início para baixo, fim para cima. A emenda leva um fade de 12 ms. A legenda final reaproveita os tempos originais remapeados.
7. **Renderização no servidor**, no padrão do `compressor.py`:
   - roda por tarefa, com progresso;
   - usa `-filter_complex_script` (aguenta milhares de cortes);
   - usa o codificador de hardware do Mac quando existe;
   - nunca usa o demuxer `concat`, que já é bloqueado por segurança.
   - **Saídas:**
     - master MP4 na resolução original;
     - versão leve para WhatsApp;
     - SRT/VTT do vídeo editado;
     - **EDL CMX3600 e FCPXML para o DaVinci**, com a mídia original, para quem quer terminar lá.

## Partes, em ordem

### A. Palavras com tempo certo (base de tudo)
- `word_timestamps=True` nos dois motores. **No MLX isso hoje não chega ao modelo:** o adaptador `_ModeloMLX.transcribe` descarta argumentos extras. Ele precisa repassar `word_timestamps` e `initial_prompt`, com um teste que confere se o JSON do MLX traz palavras.
- **Formato:**
  - o motor devolve `{"word": " Olá,", "start", "end", "probability"}`, com espaço na frente e pontuação colada;
  - um passo de normalização gera o formato do editor, mantendo `probability`, porque valor baixo indica vício ou palavra duvidosa;
  - a lista vai numa chave nova (`palavras`), porque `"words"` já é a contagem de palavras no resultado e no histórico.
- **Alinhamento fino:**
  - `jonatasgrosman/wav2vec2-large-xlsr-53-portuguese`, o alinhador padrão do WhisperX para português, corrige o tempo de cada palavra;
  - o `torchaudio` (que traz o alinhador) entra como dependência nova;
  - na falta do modelo, a borda é ajustada pelo perfil de volume (`perfil.py`).
- **Vícios de verdade: medir antes de escolher.** Não há prova de que o `large-v3` seja mais literal que o turbo, e ele inventa mais texto em silêncio longo. Teste em 3 vídeos da Andreia, comparando com a contagem à mão:
  - turbo;
  - turbo com `initial_prompt` cheio de vícios ("Hã, ãh, hum, né…");
  - large-v3 com o mesmo prompt.
  
  O modo "editar" usa o vencedor. A detecção de "voz sem palavra" pelo VAD cobre o que o modelo apagar.
- Arquivos antigos ganham o botão "Preparar para edição". Ele roda só o alinhamento e a prévia leve (Parte D) quando já existe transcrição e mídia.
- **Pronto quando:** em 50 palavras de vídeos da Andreia com as bordas marcadas à mão, a mediana do erro fica abaixo de 40 ms e 90% abaixo de 80 ms.

**Feito em 18/11/26 (Parte A):**
- **Código:** pacote `edicao/` (`palavras`, `audio`, `perfil`, `alinhar`, `preparar`) e as rotas `POST /api/edicao/{arquivo}/preparar` e `GET /api/edicao/{arquivo}`. O MLX agora repassa `word_timestamps` e `initial_prompt`, e `_transcribe_one(palavras=True)` devolve as palavras sem inchar o JSON.
- **Onde fica:** `results/<base>/<base>_palavras.json` e `_volume.npy`, ao lado da transcrição. Somem quando ela é apagada, então não precisa mexer em `storage.sobras()`. A pasta `edicao/` em `.whisper_data` fica para as renderizações (Parte D).
- **Precisão no áudio de teste**, com o tempo de cada palavra conhecido:

  | Método | Erro mediano | 90% abaixo de |
  |---|---|---|
  | Whisper puro | 142 ms | 284 ms |
  | Alinhador + volume | 12 ms | 37 ms |
- **Vieses corrigidos:** o alinhador marca o começo ~0,04 s tarde e o fim ~0,12 s cedo. Os dois foram compensados.
- **Aula real:**
  - comparado com uma segunda transcrição independente, a diferença mediana ficou em 40 ms, com 2% de palavras discordando por mais de 0,5 s;
  - a aula de 48 min ficou pronta em 2 min 22 s, e a de 64 min em 3 min 32 s;
  - nenhuma palavra fica sobreposta;
  - cerca de 1% fica marcada como `duvidosa` (espremida, cruzada ou com nota baixa) para conferir na tela.
- **O modelo do alinhador** está fixado num commit (`634ac65…`) e só é lido do disco (`modelos/baixar.sh`). O `transformers` entrou no `requirements.txt`.
- **Vícios:**
  - **nenhum modelo escreve "hã" ou "ãh":** turbo, turbo com prompt de vícios e large-v3 com prompt deram 0 em 9 min de 3 aulas. O large-v3 foi 4 vezes mais lento, sem ganho, então fica **descartado**;
  - os vícios são achados pelo som: `sons` lista os trechos com voz e nenhuma palavra (71 na aula de 48 min);
  - numa amostra ouvida pelo reconhecedor, esses trechos eram hesitações ("hã", "é…"), repetições que o Whisper juntou ("essa essa"), palavras perdidas e respirações fortes;
  - a Parte C classifica cada um.
- **Pendente:**
  - números ("30", "80%") não são alinhados letra a letra e ficam com o tempo vizinho; escrever os números por extenso para alinhar fica para a Parte C;
  - a medição com bordas marcadas à mão em fala real ainda não foi feita (a conferência foi automática).

### B. A escolha no envio
- **Novo campo no formulário de Transcrever** (aba Arquivo, Lote e URL) e em `/enviar`: **"O que você quer?" → Só a transcrição | Transcrever e editar o vídeo**.
- Quando a pessoa escolhe editar:
  - aparece o **perfil de edição** (ADIN natural, Seco, Justo);
  - aparece a opção **"Analisar as pausas com IA"**, ligada por padrão;
  - o arquivo fica com o selo "Para editar" e protegido da limpeza de 7 dias enquanto a edição não terminar.
- O campo segue pelos endpoints (`/api/transcribe`, `-url`, `-batch`, `-existing`, `retry`), por `_save_to_history` e pela API v1. Na API v1, as palavras só aparecem com `?include=words`, porque o JSON fica cerca de 10 vezes maior. Atualizar a documentação e `test_api_v1.py`.
- **"Protegido da limpeza" vale nos três caminhos que apagam mídia:**
  - a limpeza de mídia antiga (`/api/media/cleanup`);
  - a retenção automática (`storage.apagar_uploads_antigos`);
  - o apagar manual da página Armazenamento.
  
  Hoje os três só respeitam o arquivo que está sendo transcrito naquele momento. Os três passam a checar a marca "edição em andamento".
- **Onde aparece:** no Docker, que tem 3,5 GB, a opção "editar" fica escondida até haver RAM para isso.
- **Pronto quando:** mandar um vídeo marcado "editar" gera transcrição, palavras alinhadas e a análise de pausas, e a lista mostra o atalho "Abrir no editor".

**Feito em 18/11/26 (Parte B):**
- **Onde aparece:**
  - modal Transcrever (abas Arquivo, URL e Lote): "O que você quer?" com dois cartões; em "editar", também o perfil (Natural/Seco/Justo) e "Analisar as pausas com IA";
  - página Enviar: "Também editar o vídeo";
  - Biblioteca: uma segunda pergunta ao transcrever;
  - API v1: `edit`, `edit_profile` e `edit_ai`, mais `?include=words` em `/result`.
- **O pedido** fica em `history.json` (`edicao: {perfil, ia, encerrada?}`) e é preservado nas gravações seguintes e no "tentar de novo".
- **A transcrição** pede tempo por palavra e, ao terminar, já prepara a edição na fila própria. Um erro na preparação não desfaz a transcrição.
- **Links do YouTube e outros (yt-dlp):** com "editar", baixam o vídeo (`bv*[height<=2160]+ba`, mp4) em vez de só o áudio. Google Drive e redes sociais já baixavam o vídeo.
- **Lista:**
  - selos "Para editar", "Preparando a edição…" (a lista se atualiza sozinha), "Pronto para editar" (abre o editor) e "Erro ao preparar · tentar de novo";
  - no menu, "Preparar para edição" (arquivos antigos) e "Encerrar a edição".
- **Proteção do original:**
  - enquanto a edição está aberta, a faxina de 7 dias não lista o arquivo, o apagar em lote pula, e a retenção automática e o Armazenamento o tratam como em uso;
  - o conjunto de arquivos em edição fica em cache pelo mtime do histórico;
  - encerrar a edição libera o arquivo, e preparar de novo reabre.
- **De quebra, corrigidos dois defeitos antigos do modal:**
  - os campos (modelo, idioma, pasta) ficavam colados, sem o espaço de 18 px;
  - o ícone do botão principal ficava grudado no texto.
- **Perfil e IA** ainda não mudam nada: são guardados para a Parte C.

### C. Motor de edição (`edicao/`)
- `perfil.py`: volume a cada 10 ms, com cache em disco por arquivo.
- `pausas.py`:
  - acha as pausas entre palavras;
  - mede o volume de cada uma;
  - aplica o perfil;
  - classifica cada pausa pelas regras.
- `vicios.py`: lista de vícios em português, repetição de 1 a 5 palavras seguidas e falso começo.
- `cortes.py`:
  - calcula a lista de cortes e a de trechos mantidos;
  - ajusta cada borda no vale de volume e no quadro;
  - mapeia o tempo original para o tempo editado.
- **Respiros:** a aba "🫁 Respiros" (`/api/gaps`, pausas de 1 s ou mais entre trechos) passa a usar este motor, no nível da palavra. Assim não ficam duas análises de pausa que discordam.
- `ia.py`: o julgamento do Claude nas pausas duvidosas, com as regras das skills num arquivo de instrução versionado.
- `exportar.py`: plano do ffmpeg, SRT/VTT remapeados, EDL e FCPXML.
- `conferir.py`:
  - sincronia em 7 pontos;
  - sílaba vazando na emenda;
  - silêncio no começo;
  - áudio mudo (−91 dB) e taxa de quadros variável na entrada.
- Tudo testado sem rede e sem modelo, com áudio sintético e o Claude simulado.
- **Pronto quando:** os valores do `editar_andreia.py`, aplicados ao mesmo vídeo de referência, produzem os mesmos cortes (diferença ≤ 1 quadro).

**Feito em 18/11/26 (Parte C):**
- **`silencio.py`:**
  - porta o `cortes()` do `editar_andreia.py` com perfis;
  - reproduz **quadro a quadro** os 5 vídeos aprovados da Andreia (v2, v3, v4, v5 e v6b: 242 trechos, diferença zero), e isso é teste permanente;
  - o volume é calculado com soma acumulada: menos de 1 s por vídeo;
  - perfis: `adin` (−46 dB), `seco` (−38 dB, sem puxar sopro suave) e `justo` (toda pausa acima de 0,10 s sai, folgas 0,03/0,05 s, fade 15 ms).
- **`pausas.py`:** cada pausa entre trechos tem decisão (cortar, encurtar ou manter), motivo e se é duvidosa. As regras:
  - trecho sem cortes: manter;
  - pausa de 3 s ou mais: troca de tomada, sai (é o que o corte aprovado faz); perto de emoção, vai para a IA;
  - antes de revelação ou emoção: encurtar para 0,8 s, duvidosa;
  - depois de pergunta de verdade (não "tá bom?"): 0,5 s;
  - reticências: 0,6 s, duvidosa;
  - todas as outras: cortar.
  
  A escolha feita na tela vence as regras e a IA.
- **`vicios.py`:**
  - vício escrito ("hã", "é...");
  - repetição sem pontuação: sai a primeira cópia;
  - com vírgula: confira; com ênfase: fica;
  - frase nova não conta como repetição;
  - som de voz sem palavra forte: hesitação (sugestão); fraco: respiro (fica);
  - "né?" e "sabe?" ficam sempre;
  - no perfil ADIN só entra cortado o que tem certeza alta.
- **`ia.py`:**
  - só as pausas duvidosas vão para a IA, em lotes de 60;
  - instrução em `instrucoes_pausas.md`, e o texto vai como dado;
  - roda só para o administrador;
  - sem chave ou com erro, valem as regras.
  
  **A chave de IA não está configurada neste Mac, então a IA real ainda não foi testada**; o teste usou uma IA simulada.
- **`exportar.py`/`conferir.py`:**
  - MP4 com fade de 12 ms em cada emenda e versão WhatsApp pelo tamanho-alvo (< 25 MB);
  - SRT/VTT com o tempo original remapeado;
  - EDL CMX3600 e FCPXML 1.10 (DaVinci);
  - conferência de duração, sincronia, silêncio no começo e áudio mudo;
  - compatível com o ffmpeg 9 (`-/filter_complex`).
- **Rotas:**
  - `GET/POST /api/edicao/{arquivo}/plano` (o corpo atualiza o estado: perfil, apagadas, sugestões, decisões de pausa);
  - `POST/GET /api/edicao/{arquivo}/exportar` e `/exportar/cancelar`;
  - `GET /api/edicao/{arquivo}/arquivo/{nome}`.
  
  Os exportados ficam em `.whisper_data/edicao/<base>/` e saem junto quando a transcrição é apagada.
- **Teste real** (90 s do vídeo v3 da Andreia, 1080p):
  - plano em 0,3 s: 90 s viraram 83,4 s, com 11 pausas cortadas e 3 respiros mantidos;
  - exportação dos 6 formatos em 18 s, e a conferência não achou problema;
  - nenhum estalo nas 11 emendas (salto máximo de 0,71 do p99 local);
  - WhatsApp com 16,8 MB.
- **Pendente:** números escritos por extenso para o alinhador (ficam com o tempo vizinho).

### D. Página do editor
- **Rota própria:** `/editor/{arquivo}`, que reaproveita o layout comum. O `_PAGES` só aceita caminho fixo, então `test_paginas.py` ganha um caso para a página com parâmetro.
- **Acesso:** toda rota nova (estado, forma de onda, prévia, exportar) passa por `_require_file_access`. Na área pública, só visualizar. Exportar e "Analisar com IA" ficam com quem tem login, porque gastam máquina e dinheiro.
- **Prévia leve:**
  - o "Preparar para edição" cria uma cópia 720p H.264 com keyframe a cada 0,5 s, usando `compressor.py`, porque 4K HEVC ou ProRes muitas vezes não toca no Chrome;
  - a prévia pula os cortes com `requestVideoFrameCallback`, saltando um pouco antes do corte para não travar;
  - a forma de onda vem do perfil de volume em cache;
  - o arquivo final sempre sai do original.
- **Layout:** à esquerda, o vídeo (prévia que pula os trechos cortados); à direita, o texto com as palavras clicáveis. Embaixo, a linha do tempo com a forma de onda e os cortes.
- **Ações:**
  - selecionar e apagar palavras (Delete);
  - restaurar;
  - desfazer e refazer;
  - travar uma pausa;
  - "Aplicar perfil" e "Remover vícios";
  - "Pedir análise da IA de novo".
- Barra com o tempo original, o tempo editado e quanto foi cortado.
- **Exportar:** MP4 master, WhatsApp, legenda, EDL/FCPXML para o DaVinci. O andamento aparece na própria tela, e o resultado fica na Biblioteca ao lado do original.
- O estado é salvo sozinho no servidor (`.whisper_data/edicao/<arquivo>.json`), com versões.
- **Pronto quando:** cortar um vídeo de 10 min e exportar em 4K funciona do começo ao fim. Sem estalo nas emendas quer dizer: em cada emenda, o salto da amostra de áudio fica abaixo de um limite fixo, medido por script. A página também passa pela auditoria visual em 375/768/1024/1440 e pelos testes de `test_paginas.py`.

**Feito em 18/11/26 (Parte D):**
- **Rotas e menu:**
  - `/editor` lista os arquivos em edição (sem nenhum, explica como começar e oferece enviar);
  - `/editor/<arquivo>` abre o editor;
  - o item "Editor de vídeo" do menu Criar e o "Pronto para editar" e "Editar o vídeo cortando o texto" da lista abrem o editor nativo, na mesma aba;
  - o Rescript continua em `/editor-texto` até a Parte F.
- **Tela:**
  - vídeo à esquerda, transcrição à direita (empilha quando o cartão tem menos de 860 px);
  - palavras clicáveis (clique vai até a palavra, arraste ou Shift + clique seleciona, Delete tira e volta);
  - pausas no meio do texto com ícone, duração e cor (✂ corta, ◐ encurta, ● fica);
  - cada pausa abre uma janelinha com o motivo e Cortar/Encurtar/Manter;
  - vícios com sublinhado ondulado e "hã?" para som sem palavra;
  - "Tirar vícios", perfil de silêncio, "Analisar pausas com IA" (administrador);
  - desfazer e refazer (Cmd/Ctrl+Z);
  - números de duração (original, editado, quanto saiu).
- **Prévia:** 720p H.264 com keyframe a cada 0,5 s, gerada ao preparar, ou em segundo plano na primeira abertura (resposta 202). Tocando, ela pula os cortes; num corte de 3,3 s, só ~100 ms do salto caem dentro dele. A palavra falada fica destacada.
- **Linha do tempo:** forma de onda com os cortes e os respiros mantidos; clique ou setas (5 s) para andar.
- **Salvar:**
  - automático, 600 ms depois da última mudança;
  - um salvamento por vez, e o que chega no meio vira o próximo, sem perder o pedido de IA;
  - a exportação espera o último salvamento;
  - aviso ao sair com alteração pendente.
- **Exportar:** janelinha com os formatos, progresso, cancelar e links para baixar.
- **Conferido no navegador:**
  - 1440, 1024 e 375 px sem rolagem lateral e sem alvo de toque menor que 24 px;
  - tema escuro;
  - apagar, decidir pausa, desfazer, tocar pulando os cortes e exportar pela tela;
  - a revisão independente achou 2 defeitos graves (seleção por arraste e um nome errado que impedia fechar as janelinhas), e eles foram corrigidos e testados de novo.
- **Pendente:**
  - redesenho do texto inteiro a cada resposta do servidor (aceitável até ~10 mil palavras; otimizar se ficar lento);
  - leitor de tela anuncia o texto como região, não como lista de palavras.

### E. Decupagem e cortes dentro do editor
- Ação **"Sugerir cortes virais"** em lives, aulas e sermões. O Claude usa as regras das skills de decupagem:
  - gancho nos primeiros 3 s;
  - nada de abrir com saudação;
  - fecho natural;
  - de 30 s a 2 min 30;
  - poucas emendas.
- Devolve a lista de cortes no formato de `cortes_tierA.json`.
- Cada corte vira uma **edição filha** do mesmo vídeo, que abre no editor já com os trechos escolhidos e as pausas tratadas.
- **Exportação em lote:** os cortes aprovados viram vários MP4, ou uma EDL com todos para o DaVinci.
- **Pronto quando:** numa live real, pelo menos 70% do tempo dos cortes sugeridos coincide com os cortes que a skill de decupagem entrega hoje à mão, e a exportação em lote funciona.

**Feito em 28/11/26 (Parte E):**
- **`decupagem.py` e `instrucoes_cortes.md`:**
  - a instrução resume as skills `decupagem-cortes-virais` e `decupagem-viral` (lidas inteiras): os 10 sinais, a dor sentida e não só mencionada, os 4 efeitos de gancho, as 5 aberturas proibidas, os 6 mecanismos de corpo, os 4 tipos de fechamento e o checklist de 8 itens + 7 extras;
  - blocos contínuos primeiro, no máximo 3 faixas e 0–1 emenda de preferência, níveis A/B/C, e nada reescrito;
  - na dúvida, nenhum corte;
  - para saúde mental, nada de promessa de cura.
- **Entrada e validação:**
  - a transcrição vai em frases numeradas com tempo; o Claude (Opus 5.5, esforço alto, saída estruturada) devolve faixas de frases;
  - o servidor valida: frases que existem; de 20 s a 3 min; sem repetir trecho entre cortes nem dentro do mesmo corte;
  - depois converte em faixas de tempo e ordena por nível e nota.
- **Cada corte é uma edição própria**, com o mesmo vídeo e as mesmas palavras:
  - estado e plano separados (`_edicao_cN`, `_plano_cN`);
  - pausas tratadas pelo motor, apagar palavras e exportar.
- **Ids que nunca se repetem:** uma nova sugestão começa depois do último id, e as edições dos cortes antigos saem.
- **Rotas:**
  - `GET/POST /api/edicao/{arquivo}/cortes` (sugerir só pelo administrador);
  - `DELETE /cortes/{id}` (administrador);
  - `?corte=N` no plano e na exportação;
  - `POST /cortes/exportar` (vários cortes numa fila, sem repetir).
- **Tela:**
  - seletor "Edição" (o vídeo inteiro ou cada corte) e "Sugerir cortes virais" com quantidade e contexto;
  - cartão do corte com nível, nota, gancho, fechamento, dor, motivo, legenda (com copiar) e hashtags;
  - o texto mostra só as palavras do corte, com a marca de emenda;
  - a seleção segue a ordem em que o corte toca;
  - "Exportar todos os cortes de uma vez".
- **Teste com 2 cortes simulados** no vídeo v3:
  - os planos saíram com 40,1 s e 25,5 s, e os vídeos exportados têm exatamente essas durações;
  - a legenda começa no tempo 0 do corte;
  - nomes dos arquivos: "<nome> - corte N - <título> - editado.mp4".
- **IA real:** não foi testada, porque falta a chave da Anthropic em Configurações → IA (`/admin/ia`). A chamada usa o mesmo caminho das pausas e dos Carrosséis.

### F. Saída do Rescript
- Saem `editor_texto/`, as rotas `/editor-texto`, `/_next` e `/vendor`, os cabeçalhos COOP/COEP, o item do menu, `tests/test_editor_texto.py` e a seção do README.
- O item "Editar o vídeo cortando o texto" passa a abrir `/editor/<arquivo>`.
- Só depois que D estiver em uso.

**Feito em 28/11/26 (Parte F):**
- **Removido:**
  - a pasta `editor_texto/` (instalador, ajustes e a construção de 277 MB);
  - as rotas `/editor-texto`, `/api/editor-texto/info`, `/_next` e `/vendor`;
  - os cabeçalhos COOP/COEP;
  - `tests/test_editor_texto.py`, as linhas do `.gitignore` e a seção do README.
- **Links antigos:** `/editor-texto?arquivo=X` agora redireciona (301) para `/editor/X`, e sem arquivo vai para `/editor`.
- **Resultado:** nenhuma linha do Rescript fica no Transcritor, e com isso acaba a questão da licença não comercial.

## Modelos para deixar baixados

O script `modelos/baixar.sh` baixa tudo uma vez e confere cada um. O openai-whisper usa a pasta `/modelos`. O MLX e os alinhadores usam o cache do Hugging Face, que passa a ficar em `HF_HOME=/modelos/hf`. No Linux, o script pula os modelos MLX.

Hoje, no Mac, só existem o `large-v3-turbo`, o `base` e um `faster-whisper-large-v3` que o app não usa. Nenhum `large-v3` do app está baixado.

| Para quê | Modelo | Tamanho aprox. |
|---|---|---|
| Transcrição rápida (já existe) | `mlx-community/whisper-large-v3-turbo` | 1,6 GB |
| ~~Transcrição literal~~ (descartado no teste da Parte A: não escreve vícios e é 4x mais lento) | `mlx-community/whisper-large-v3-mlx` | 3 GB |
| Alinhamento de palavras em português | `jonatasgrosman/wav2vec2-large-xlsr-53-portuguese` | 1,3 GB |
| Detecção de voz | Silero VAD | 2 MB |
| Quem fala (opcional) | `pyannote/speaker-diarization-community-1` (pyannote.audio 4) | ~30 MB, liberado no Hugging Face com token e aceite dos termos |

Os modelos do Rescript (Whisper Base/Small em ONNX, para navegador) **não precisam** ser baixados: o servidor usa versões maiores e melhores.

## Riscos e cuidados

- **Memória e fila:**
  - o Mac tem 24 GB, e o app guarda no máximo 2 modelos na memória;
  - turbo, large-v3 e alinhador se revezando ficariam carregando e descarregando sem parar;
  - **orçamento:** turbo 1,3 GB + alinhador ~1,5 GB, com o large-v3 só se ganhar o teste;
  - o alinhador fica fora do limite de 2 modelos e é descarregado depois de 10 min parado;
  - o MLX roda um trabalho por vez (`_mlx_lock`), então uma transcrição longa no modo "editar" atrasa as outras;
  - a análise e o alinhamento usam uma fila própria (`edit_concurrent`, 1 por padrão);
  - a renderização usa a fila de compressão que já existe (`_compress_sem`).
- **Disco:** `.whisper_data/edicao/` (estado, prévias e renderizações 4K) entra na lista de pastas do app em `storage.sobras()`. Sem isso, a página Armazenamento oferece apagar a pasta. Também ganha uma categoria própria no resumo de espaço.
- **Custo da IA:** o Claude vê só as pausas duvidosas, com o texto em volta. A estimativa é de centavos por vídeo de 10 min, e o custo aparece no relatório de uso.
- **Mídia apagada:** o editor exige o original. Sem ele, mostra "Original apagado" e oferece enviar de novo.
- **Licença:** nenhuma linha do Rescript entra no código novo. Os valores de referência dele (0,3 s e 0,05 s) são fatos, não código.

## Decisões em aberto (para o usuário)

1. **Onde o editor roda:** só no Mac (recomendado no começo, por causa da GPU e da RAM) ou também no servidor Docker.
2. **O perfil padrão de cada pasta ou cliente:** ADIN natural para a Andreia; definir os outros.
3. ~~O Rescript continua até a Parte F~~: saiu em 28/11/26.
4. **Quem fala (pyannote):** entra agora, para os cortes de atendimento com só a voz da host, ou depois.
