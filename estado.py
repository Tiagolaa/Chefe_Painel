"""Guarda e devolve o histórico (banco, calibração, cache e imagens) entre as atualizações na internet.

Uso: python estado.py guardar ARQUIVO | python estado.py abrir ARQUIVO
O pacote vai cifrado com a chave da The Odds API, porque num repositório público qualquer um pode baixá-lo.
"""
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from fonte import PASTA
from odds_api import ler_chave

CIFRA = ["-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass", "env:SENHA_ESTADO"]


def openssl(*args):
    senha = ler_chave()
    if not senha:
        sys.exit("Falta a chave da The Odds API (no GitHub: segredo ODDS_API_KEY).")
    r = subprocess.run(["openssl", "enc", *args, *CIFRA], env={**os.environ, "SENHA_ESTADO": senha}, capture_output=True, text=True)
    if r.returncode:
        sys.exit("Não consegui cifrar ou abrir o histórico. A chave mudou?")


def conferir(banco):
    db = sqlite3.connect(banco)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError
        n = [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("jogos", "jogador_jogo", "palpites")]
    except sqlite3.Error:
        sys.exit("O banco do histórico está com defeito. Parei sem guardar nada.")
    finally:
        db.close()
    if n[0] < 10000 or n[1] < 30000:
        sys.exit(f"O histórico parece incompleto ({n}). Parei sem guardar nada.")
    print(f"histórico: {n[0]} jogos, {n[1]} atuações, {n[2]} palpites")


def guardar(destino):
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        a, b = sqlite3.connect(PASTA / "jogos.db"), sqlite3.connect(t / "jogos.db")
        a.backup(b)
        a.close(), b.close()
        conferir(t / "jogos.db")
        with tarfile.open(t / "e.tgz", "w:gz") as z:
            z.add(t / "jogos.db", "jogos.db")
            for n in ("calibracao.json", "cache", "img"):
                z.add(PASTA / n, n)
        openssl("-e", "-in", str(t / "e.tgz"), "-out", str(destino))
    print(f"guardado: {Path(destino).stat().st_size / 1e6:.0f} MB")


def abrir(origem):
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        openssl("-d", "-in", str(origem), "-out", str(t / "e.tgz"))
        with tarfile.open(t / "e.tgz") as z:
            z.extractall(PASTA, filter="data")
    conferir(PASTA / "jogos.db")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("guardar", "abrir"):
        sys.exit(__doc__)
    (guardar if sys.argv[1] == "guardar" else abrir)(Path(sys.argv[2]).resolve())
