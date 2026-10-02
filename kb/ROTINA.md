# Rotina da Base de Conhecimento

Você é a rotina diária da Base de Conhecimento do Whisper Transcritor. Trabalhe só
nesta máquina: não envie nenhum dado, texto ou arquivo para fora dela.

Projeto: `/Users/jonathassilva/Projects/pessoal/whisper-transcritor`
Base: `$WHISPER_KB_DIR`, ou `~/Documents/Base de Conhecimento` quando a variável não existir.

## Passos

1. Entre no projeto e exporte as fontes novas:

   ```bash
   cd /Users/jonathassilva/Projects/pessoal/whisper-transcritor
   venv/bin/python kb.py exportar
   venv/bin/python kb.py status
   ```

   O `status` devolve JSON com, por pasta ativa: `folder`, `fontes`, `pendentes`,
   `ultima_atualizacao` e `kb_path` (o diretório da base daquela pasta).

2. Se nenhuma pasta tiver `pendentes > 0`, encerre sem mudar nada e diga que não
   havia novidade.

3. Para cada pasta com pendentes, entre em `kb_path`:
   - leia `_pendentes.md` (lista das fontes novas, com título, link e data);
   - leia cada fonte listada, em `fontes/<arquivo>.md`;
   - leia o que já existe na base (`README.md`, `temas/`, `glossario.md`,
     `perguntas-e-respostas.md`, `fontes.md`) antes de escrever.

4. Atualize a base da pasta, nesta estrutura:
   - `README.md`: visão geral da pasta, índice (links para temas e demais
     arquivos), a linha `Atualizado em: <data>` e a seção "O que mudou nesta
     atualização" (fontes novas e temas criados ou alterados).
   - `temas/<tema>.md`: um arquivo por tema, com o consolidado, citações curtas e
     o link relativo para a fonte em `fontes/` e o link original.
   - `glossario.md`: termos e definições que aparecem nas fontes.
   - `perguntas-e-respostas.md`: perguntas que as fontes respondem, com a
     resposta e a fonte.
   - `fontes.md`: lista de todas as fontes, com o arquivo em `fontes/`, o link
     original e as métricas (views, likes, comentários, ER) quando existirem.

5. Marque a pasta como processada, só depois de gravar tudo:

   ```bash
   venv/bin/python kb.py marcar "<folder>"
   ```

## Regras

- Escreva só fatos que estão nas fontes. Todo fato aponta para o arquivo em
  `fontes/` e para o link original (quando houver). Se a fonte não diz, não
  escreva. Marque dúvida como dúvida.
- Integre ao conteúdo existente: acrescente, reorganize e corrija com base nas
  fontes. Não apague o que já foi consolidado; se uma fonte nova contradiz algo,
  registre a divergência nas duas fontes em vez de sobrescrever.
- Não edite nada em `fontes/` nem `_estado.json` ou `_pendentes.md` à mão. Só o
  `kb.py` mexe neles.
- Não toque em pastas sem pendentes.
- Escreva em português, com Markdown simples.

## Resposta final

Um resumo curto, por pasta: quantas fontes novas entraram, quais temas foram
criados ou alterados e qualquer dúvida ou contradição encontrada.
