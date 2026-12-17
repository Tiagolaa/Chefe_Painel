"""Escudos, fotos e logos em img/. Baixa só o que falta; sem imagem, o painel mostra as iniciais."""
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from coletar import LIGAS_ESPN, SITE
from fonte import PASTA, ErroFonte, obter_json

IMG = PASTA / "img"
MINI = "https://a.espncdn.com/combiner/i?img=/i/"


def enderecos():
    """{arquivo: endereço na fonte}, para a versão de internet não hospedar cópias das imagens."""
    arq = IMG / "enderecos.json"
    return json.loads(arq.read_text(encoding="utf8")) if arq.exists() else {}


def baixar_um(nome, caminho, w, h):
    """True se a imagem existe no disco. Arquivo vazio = a fonte não tem; não pergunta de novo."""
    arq = IMG / nome
    if arq.exists():
        return arq.stat().st_size > 0
    if not caminho:
        return False
    try:
        pedido = urllib.request.Request(f"{MINI}{caminho}&w={w}&h={h}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(pedido, timeout=15) as r:
            dados = r.read()
        if dados[:8] != b"\x89PNG\r\n\x1a\n":
            return False
    except urllib.error.HTTPError as e:
        if e.code != 404:
            return False
        dados = b""
    except OSError:
        return False
    arq.write_bytes(dados)
    return bool(dados)


def preparar(times, atletas, ligas):
    """times: {(liga, id)}; atletas: {id}. Devolve o conjunto de nomes de arquivo disponíveis."""
    IMG.mkdir(exist_ok=True)
    pedidos, sabidos = {}, enderecos()
    siglas = {}
    if any(l == "nba" for l, _ in times):
        try:
            d = obter_json(f"{SITE}basketball/nba/teams", True)
            siglas = {t["team"]["id"]: t["team"]["abbreviation"].lower() for t in d["sports"][0]["leagues"][0]["teams"]}
        except (ErroFonte, KeyError, IndexError):
            pass
    for liga, i in times:
        if liga != "nba":
            pedidos[f"t{i}.png"] = (f"teamlogos/soccer/500/{i}.png", 144, 144)
        elif i in siglas:
            pedidos[f"nba{i}.png"] = (f"teamlogos/nba/500/{siglas[i]}.png", 144, 144)
    for a in atletas:
        pedidos[f"a{a}.png"] = (f"headshots/nba/players/full/{a}.png", 132, 96)
    for liga in ligas:
        nome = f"l_{liga}.png"
        if nome in sabidos and (IMG / nome).exists():
            continue
        elif liga == "nba":
            pedidos[nome] = ("teamlogos/leagues/500/nba.png", 96, 96)
        else:
            try:
                d = obter_json(f"{SITE}soccer/{liga}/scoreboard?dates=202610&limit=1")
                pedidos[nome] = (d["leagues"][0]["logos"][0]["href"].split("/i/", 1)[1], 96, 96)
            except (ErroFonte, KeyError, IndexError):
                pass
    sabidos |= {n: f"{MINI}{c}&w={w}&h={h}" for n, (c, w, h) in pedidos.items()}
    (IMG / "enderecos.json").write_text(json.dumps(sabidos), encoding="utf8")
    for liga in ligas:
        pedidos.setdefault(f"l_{liga}.png", ("", 0, 0))      # já no disco, ou sem logo
    with ThreadPoolExecutor(8) as ex:
        ok = ex.map(lambda x: (x[0], baixar_um(x[0], *x[1])), pedidos.items())
        return {n for n, tem in ok if tem}


def do_time(liga, i):
    return f"nba{i}.png" if liga == "nba" else f"t{i}.png"
