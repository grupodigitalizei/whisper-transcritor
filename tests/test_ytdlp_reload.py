"""O botão "Atualizar agora" precisa deixar o yt-dlp novo EM USO, sem reiniciar.

Antes o pip instalava a versão nova no venv, mas o módulo já importado no
processo continuava o velho — o banner voltava dizendo "desatualizado".
"""
import importlib
import importlib.metadata
import importlib.util
import os
import sys
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("wa_ytdlp_reload", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)


def test_recarrega_o_yt_dlp_instalado_no_venv(monkeypatch):
    velho = types.SimpleNamespace(version=types.SimpleNamespace(__version__="2000.01.01"))
    monkeypatch.setattr(wa, "yt_dlp", velho)
    monkeypatch.setitem(sys.modules, "yt_dlp", velho)

    versao = wa._reload_ytdlp()

    assert versao == importlib.metadata.version("yt-dlp")
    assert wa.yt_dlp is not velho
    assert wa._ytdlp_installed_version() == versao


def test_falha_na_recarga_mantem_o_modulo_que_estava_rodando(monkeypatch):
    rodando = wa.yt_dlp
    monkeypatch.setattr(wa, "_log_interno", lambda *a, **k: None)
    real = importlib.import_module

    def quebra(nome, *a, **k):
        if nome == "yt_dlp":
            raise ImportError("instalação pela metade")
        return real(nome, *a, **k)

    monkeypatch.setattr(importlib, "import_module", quebra)

    assert wa._reload_ytdlp() is None
    assert wa.yt_dlp is rodando
    assert sys.modules["yt_dlp"] is rodando


def test_arquivo_de_cookies_do_youtube_tem_prioridade(monkeypatch, tmp_path):
    arq = tmp_path / "youtube_cookies.txt"
    arq.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setattr(wa, "YOUTUBE_COOKIES_FILE", str(arq))

    opts = wa._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    assert opts["cookiefile"] == str(arq)
    assert "cookiesfrombrowser" not in opts

    # Host fora da lista nunca recebe os cookies.
    outro = wa._build_ydl_opts("https://vimeo.com/123", lambda d: None)
    assert "cookiefile" not in outro


def test_sem_arquivo_de_cookies_continua_no_chrome(monkeypatch, tmp_path):
    monkeypatch.setattr(wa, "YOUTUBE_COOKIES_FILE", str(tmp_path / "nao-existe.txt"))
    monkeypatch.setattr(wa, "_chrome_tem_cookies", lambda: True)

    opts = wa._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    assert opts["cookiesfrombrowser"] == ("chrome",)
    assert "cookiefile" not in opts


def test_cookies_do_ego_sao_relidos_antes_do_download(monkeypatch, tmp_path):
    import ego_cookies
    arq = tmp_path / "youtube_cookies.txt"
    chamadas = []

    def exportar(destino, sufixos):
        chamadas.append(sufixos)
        open(destino, "w").write("# Netscape HTTP Cookie File\n")
        return 1

    monkeypatch.setattr(wa, "YOUTUBE_COOKIES_FILE", str(arq))
    monkeypatch.setattr(wa, "_ego_cookies_at", 0.0)
    monkeypatch.setattr(ego_cookies, "disponivel", lambda: True)
    monkeypatch.setattr(ego_cookies, "exportar", exportar)

    opts = wa._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    assert opts["cookiefile"] == str(arq)
    wa._build_ydl_opts("https://www.youtube.com/watch?v=def", lambda d: None)
    assert len(chamadas) == 1  # dentro dos 10 min não relê
    assert chamadas[0] == wa.COOKIE_ALLOWED_SUFFIXES


def test_exportar_grava_so_os_dominios_permitidos(monkeypatch, tmp_path):
    import http.cookiejar
    import ego_cookies
    from yt_dlp import cookies as ytc

    def ck(dom, nome):
        return http.cookiejar.Cookie(0, nome, "v", None, False, dom, True, True, "/", True,
                                     True, 2_000_000_000, False, None, None, {})

    jar = http.cookiejar.CookieJar()
    for dom, nome in [(".youtube.com", "SAPISID"), (".google.com", "SID"), (".exemplo.com", "x")]:
        jar.set_cookie(ck(dom, nome))
    monkeypatch.setattr(ytc, "extract_cookies_from_browser", lambda *a, **k: jar)

    destino = tmp_path / "c.txt"
    assert ego_cookies.exportar(str(destino), ("youtube.com", "google.com")) == 2
    texto = destino.read_text()
    assert "SAPISID" in texto and "SID" in texto and "exemplo.com" not in texto
    assert (destino.stat().st_mode & 0o777) == 0o600
