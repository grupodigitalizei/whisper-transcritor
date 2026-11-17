# Whisper Transcritor em contêiner (Linux, só CPU).
#
#   docker compose up -d        (usa o docker-compose.yml desta pasta)
#
# O que fica de fora em relação ao Mac:
#   - mlx-turbo (precisa do chip Apple): o requirements.txt já pula o mlx-whisper fora do macOS arm64;
#   - aba Redes Sociais e cookies do navegador (precisam do ego lite / Chrome logado na mesma máquina).
#
# Duas pastas devem ficar em volume, para sobreviver a uma imagem nova:
#   /app/.whisper_data   acervo, histórico, senhas, chaves de API, webhooks
#   /modelos             modelos do Whisper (baixados no primeiro uso; o small tem ~460 MB)

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Sao_Paulo \
    # O openai-whisper guarda os modelos em $XDG_CACHE_HOME/whisper.
    XDG_CACHE_HOME=/modelos \
    WHISPER_HOST=0.0.0.0 \
    WHISPER_PORT=7860 \
    # A Base de Conhecimento vai para dentro do volume de dados (no Mac ela fica em ~/Documents).
    WHISPER_KB_DIR=/app/.whisper_data/base-de-conhecimento

# ffmpeg: áudio e vídeo. git: o openai-whisper vem do GitHub (ver requirements.txt).
# Deno: o yt-dlp-ejs precisa dele para baixar do YouTube. Precisa ser 2.3.0 ou mais novo: com uma
# versão anterior o yt-dlp ignora o Deno SEM erro e o YouTube responde "No video formats found".
ARG DENO_VERSION=v2.9.8
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg git ca-certificates curl unzip tzdata \
 && curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s "$DENO_VERSION" \
 && apt-get purge -y unzip \
 && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# O PyTorch vem do índice "cpu": o pacote padrão do PyPI no Linux traz as bibliotecas da NVIDIA
# (vários GB) que um servidor sem placa de vídeo não usa. Instalado antes, o "torch==" do
# requirements.txt já fica satisfeito e não é baixado de novo.
COPY requirements.txt .
RUN TORCH=$(grep -E '^torch==' requirements.txt | cut -d= -f3) \
 && pip install "torch==${TORCH}" --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r requirements.txt

COPY . .

RUN useradd --create-home --uid 1000 app \
 && mkdir -p /app/.whisper_data /modelos \
 && chown -R app:app /app/.whisper_data /modelos
USER app

EXPOSE 7860
VOLUME ["/app/.whisper_data", "/modelos"]

# /api/auth/state é uma das rotas abertas (não pede login).
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=5 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/auth/state' % os.environ.get('WHISPER_PORT','7860'), timeout=8)" || exit 1

CMD ["python", "whisper-app.py"]
