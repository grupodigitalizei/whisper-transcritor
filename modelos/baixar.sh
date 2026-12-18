#!/usr/bin/env bash
# Baixa, uma vez, os modelos que o Transcritor usa e confere cada um.
# Em uso, o editor de vídeo só LÊ do cache: nada é baixado na hora.
#
#   ./modelos/baixar.sh
#
# Onde ficam:
#   - modelos do Hugging Face (MLX e alinhador): $HF_HOME (padrão ~/.cache/huggingface).
#     No Docker, use HF_HOME=/modelos/hf para cair no volume de modelos.
#   - Whisper original (PyTorch): baixado pelo próprio app no primeiro uso
#     ($XDG_CACHE_HOME/whisper).
set -euo pipefail

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
PY="$AQUI/venv/bin/python"
[ -x "$PY" ] || PY="python3"

"$PY" - <<'PYEOF'
import platform, sys
from huggingface_hub import snapshot_download

modelos = [
    # (para quê, repositório, commit fixo ou None, arquivos)
    ("Alinhador de palavras em português (editor de vídeo)",
     "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese",
     "634ac655299bcdc46c83bc01da9bab52d2987e4f",
     ["config.json", "preprocessor_config.json", "vocab.json",
      "special_tokens_map.json", "pytorch_model.bin"]),
]
if sys.platform == "darwin" and platform.machine() == "arm64":
    modelos.append(("Transcrição rápida na GPU do Mac (mlx-turbo)",
                    "mlx-community/whisper-large-v3-turbo", None, None))

falhou = False
for nome, repo, revisao, arquivos in modelos:
    print(f"==> {nome}\n    {repo}")
    try:
        p = snapshot_download(repo, revision=revisao, allow_patterns=arquivos)
        print(f"    ok: {p}")
    except Exception as e:
        falhou = True
        print(f"    ERRO: {e}")

# Conferência: o alinhador carrega só do disco, como o app faz.
try:
    from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
    _, r, rev, _ = modelos[0]
    Wav2Vec2Processor.from_pretrained(r, revision=rev, local_files_only=True)
    Wav2Vec2ForCTC.from_pretrained(r, revision=rev, local_files_only=True)
    print("==> Alinhador carrega do disco: ok")
except Exception as e:
    falhou = True
    print(f"==> Alinhador NÃO carrega: {e}")
sys.exit(1 if falhou else 0)
PYEOF
