"""Editor de vídeo pelo texto (nativo no Transcritor).

Parte A do docs/PLANO-editor-por-texto.md: o tempo exato de cada palavra.
  palavras.py  normaliza as palavras que o Whisper devolve
  audio.py     carrega o áudio da mídia (16 kHz, mono)
  perfil.py    volume em dB a cada 10 ms e ajuste de bordas pelo volume
  alinhar.py   alinhamento fino por CTC (wav2vec2 em português)
  preparar.py  junta tudo: transcrição existente + mídia -> palavras com tempo
"""
