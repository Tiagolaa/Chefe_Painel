"""Abre o painel em http://localhost:8765 (só neste computador) e o atualiza sozinho a cada 2 horas e depois de cada jogo."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from aovivo import consultar
from atualizar import rodando
from fonte import PASTA

PAGINA = PASTA / "painel.html"
INTERVALO = 2 * 3600        # idade do painel que dispara uma atualização
ESPERA_FALHA = 20 * 60      # depois de uma falha, espera isto antes de tentar de novo
pedido, falhou = threading.Event(), False
placares = []


def versao():
    return PAGINA.stat().st_mtime if PAGINA.exists() else 0


def manter_atualizado():
    """Olha o relógio a cada minuto; assim também funciona depois que o computador dorme."""
    global falhou
    ultima = 0
    while True:
        if pedido.is_set() or (time.time() - versao() > INTERVALO and time.time() - ultima > ESPERA_FALHA):
            if not rodando():
                antes, ultima = versao(), time.time()
                with open(PASTA / "atualizacao.log", "w", encoding="utf8") as log:
                    r = subprocess.run([sys.executable, str(PASTA / "atualizar.py")], cwd=PASTA, stdout=log,
                                       env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                       stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                falhou = bool(r.returncode) or versao() == antes
            pedido.clear()
        pedido.wait(60)


def acompanhar():
    """Placar a cada minuto. Quando um jogo acaba, pede a atualização que confere os palpites."""
    global placares
    while True:
        try:
            placares, terminou = consultar()
            if terminou and time.time() - versao() > ESPERA_FALHA:
                pedido.set()
        except Exception as e:      # uma falha aqui não pode parar o acompanhamento
            print("placar:", repr(e), flush=True)
        time.sleep(60)


class Painel(BaseHTTPRequestHandler):
    def responder(self, corpo, tipo, cache="no-store"):
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        caminho = self.path.split("?")[0]
        if caminho == "/estado":
            e = {"versao": versao(), "rodando": rodando() or pedido.is_set(), "falhou": falhou, "placares": placares}
            return self.responder(json.dumps(e).encode(), "application/json")
        img = re.fullmatch(r"/img/([\w.-]+\.png)", caminho)
        arq = PASTA / "img" / img[1] if img else PAGINA
        if not (img or caminho == "/") or not arq.is_file():
            return self.send_error(404)
        self.responder(arq.read_bytes(), "image/png" if img else "text/html; charset=utf-8", "max-age=86400" if img else "no-store")

    def do_POST(self):
        # o cabeçalho próprio impede que outro site aberto no navegador dispare a atualização
        if self.path != "/atualizar" or self.headers.get("X-Painel") != "1":
            return self.send_error(404)
        pedido.set()
        self.responder(b"{}", "application/json")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("Painel em http://localhost:8765  (Ctrl+C para parar)")
    servidor = ThreadingHTTPServer(("127.0.0.1", 8765), Painel)
    threading.Thread(target=manter_atualizado, daemon=True).start()
    threading.Thread(target=acompanhar, daemon=True).start()
    servidor.serve_forever()
