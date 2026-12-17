"""Acesso à fonte de dados (ESPN) com novas tentativas e cache em disco."""
import gzip
import hashlib
import json
import time
from datetime import date
import urllib.error
import urllib.request
from pathlib import Path

PASTA = Path(__file__).resolve().parent
CACHE = PASTA / "cache"
SITE = "https://site.api.espn.com/apis/site/v2/sports/"
CORE = "https://sports.core.api.espn.com/v2/sports/"


class ErroFonte(Exception):
    pass


def baixar(url, tentativas=12):
    """Devolve os bytes da URL. Repete em falha de rede, 429 e 5xx."""
    erro = None
    for n in range(tentativas):
        try:
            pedido = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}
            )
            with urllib.request.urlopen(pedido, timeout=45) as r:
                dados = r.read()
            return gzip.decompress(dados) if dados[:2] == b"\x1f\x8b" else dados
        except urllib.error.HTTPError as e:
            erro = e
            if e.code != 429 and e.code < 500:
                break
        except (urllib.error.URLError, OSError, EOFError) as e:
            erro = e
        time.sleep(min(1.5 * (n + 1), 12))
    raise ErroFonte(f"{url}: {erro!r}")


def obter_json(url, guardar=False):
    """guardar=True só para dados que não mudam mais (jogos encerrados)."""
    arquivo = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".json.gz")
    if guardar and arquivo.exists():
        return json.loads(gzip.decompress(arquivo.read_bytes()))
    dados = json.loads(baixar(url))
    if guardar:
        CACHE.mkdir(exist_ok=True)
        arquivo.write_bytes(gzip.compress(json.dumps(dados).encode()))
    return dados


def jogos_do_mes(esporte, liga, ano, mes, limite=500):
    """Todos os jogos do mês. Se a resposta vier cheia, divide por dia."""
    base = f"{SITE}{esporte}/{liga}/scoreboard?limit={limite}&dates="
    hoje = date.today()
    antigo = (hoje.year - ano) * 12 + hoje.month - mes >= 2    # mês encerrado: não muda mais
    eventos = obter_json(f"{base}{ano}{mes:02d}", guardar=antigo).get("events", [])
    if len(eventos) < limite:
        return eventos
    eventos = []
    for dia in range(1, 32):
        try:
            eventos += obter_json(f"{base}{ano}{mes:02d}{dia:02d}").get("events", [])
        except ErroFonte:
            if dia <= 28:
                raise
    return eventos
