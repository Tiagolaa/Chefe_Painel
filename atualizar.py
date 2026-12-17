"""Baixa dados novos, recalibra com os jogos encerrados, confere os palpites e refaz o painel. Uso: python atualizar.py"""
import socket
import subprocess
import sys
import time
from fonte import PASTA

PORTA = 8766       # só uma atualização por vez segura esta porta; se o programa morrer, o Windows a solta sozinho


def travar():
    t = socket.socket()
    try:
        t.bind(("127.0.0.1", PORTA))
        return t
    except OSError:
        t.close()
        return None


def rodando():
    t = travar()
    if t:
        t.close()
    return t is None


def main():
    for _ in range(3):          # uma consulta de rodando() pode ocupar a porta por um instante
        trava = travar()
        if trava:
            break
        time.sleep(.3)
    else:
        print("Já há uma atualização em andamento. Espere uns minutos.")
        return 0
    try:
        for passo in ("coletar.py", "odds_api.py", "modelo.py", "painel.py"):
            r = subprocess.run([sys.executable, str(PASTA / passo)], cwd=PASTA).returncode
            if r:
                print(f"Parou em {passo}. O painel anterior continua valendo.")
                return r
        return 0
    finally:
        trava.close()


if __name__ == "__main__":
    sys.exit(main())
