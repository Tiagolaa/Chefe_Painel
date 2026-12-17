"""Placar ao vivo, pela ESPN, dos jogos em que o painel deu palpite."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from fonte import PASTA, SITE, ErroFonte, baixar
from modelo import FUT, valor
from revisao import NOMES_EST

JANELA = 72         # horas depois do início em que o jogo ainda aparece
MAXIMO = 12         # jogos no quadro
FORMATO = "%Y-%m-%dT%H:%MZ"


def ler(url):
    return json.loads(baixar(url, 2))


def andamento(ref, pc, pf, box):
    """Como o palpite está durante o jogo: (situação, texto). Situações: bateu, perdeu, sim (batendo agora), nao."""
    e = ref["e"]
    if "a" in ref:
        l = box.get(str(ref["a"]))
        if l is None:
            return "nao", "ainda sem números do jogador"
        v, mais = valor(l, e), ref["l"] == "mais"
        if e in ("dd", "td"):
            return ("bateu", "já bateu") if v else ("nao", f"{l['pts']} pts, {l['reb']} reb, {l['ast']} ast até agora")
        tem = f"tem {v}"
        if mais:
            return ("bateu", f"já bateu, {tem}") if v >= ref["m"] else ("nao", f"{tem}, falta{'m' if ref['m'] - v > 1 else ''} {ref['m'] - v:g}")
        return ("perdeu", f"não bateu, {tem}") if v >= ref["m"] else ("sim", f"batendo agora, {tem}")
    g = pc + pf
    if e == "vence":
        dif = (pc - pf) * (1 if ref["t"] == "casa" else -1)
        return ("sim", f"batendo agora, {dif} na frente") if dif > 0 else ("nao", f"{-dif} atrás" if dif else "jogo empatado")
    if e == "total":
        if ref["l"] == "mais":
            return ("bateu", f"já bateu, {g} pontos") if g > ref["m"] else ("nao", f"{g} pontos até agora")
        return ("perdeu", f"não bateu, {g} pontos") if g > ref["m"] else ("sim", f"{g} pontos até agora")
    meta = {"mais15": (g, 2), "mais25": (g, 3), "casa_marca": (pc, 1), "fora_marca": (pf, 1), "casa_2": (pc, 2), "fora_2": (pf, 2)}.get(e)
    if meta:
        n = meta[1] - meta[0]
        return ("bateu", "já bateu") if n <= 0 else ("nao", f"falta{'m' if n > 1 else ''} {n} gol{'s' if n > 1 else ''}")
    if e in ("menos25", "menos35"):
        return ("sim", "batendo agora") if FUT[e](pc, pf) else ("perdeu", "não bateu")
    if e in ("ambos", "nao_ambos"):
        os_dois = pc > 0 and pf > 0
        if e == "ambos":
            return ("bateu", "já bateu") if os_dois else ("nao", "falta um time marcar" if g else "ninguém marcou ainda")
        return ("perdeu", "não bateu") if os_dois else ("sim", "batendo agora")
    return ("sim", "batendo agora") if FUT[e](pc, pf) else ("nao", "não está batendo agora")


def box_nba(ler, jogo_id):
    """Números dos jogadores durante o jogo: {atleta_id: linha}."""
    from coletar import linhas_box
    campos = ("jogo_id", "atleta_id", "nome", "time_id", "titular", "min", "pts", "reb", "ast", "stl", "blk", "tres", "tov")
    d = ler(f"{SITE}basketball/nba/summary?event={jogo_id}")
    return {str(l[1]): dict(zip(campos, l)) for l in linhas_box(jogo_id, {"players": d.get("boxscore", {}).get("players", [])})}


def consultar(ler=ler, agora=None, banco=PASTA / "jogos.db"):
    """Devolve (jogos, terminou): terminou=True se algum acabou e o banco ainda não sabe."""
    agora = agora or datetime.now(timezone.utc)
    db = sqlite3.connect(f"file:{banco.as_posix()}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        linhas = db.execute("SELECT * FROM jogos WHERE data_utc BETWEEN ? AND ? AND id IN (SELECT jogo_id FROM palpites WHERE destaque=1)"
                            " ORDER BY data_utc DESC LIMIT " + str(MAXIMO), ((agora - timedelta(hours=JANELA)).strftime(FORMATO), agora.strftime(FORMATO))).fetchall()
        picks = {j["id"]: [{"rotulo": x["rotulo"], "p": x["p"], "r": x["resultado"], "ref": x["chave"], "obtido": x["obtido"]} for x in db.execute(
            "SELECT * FROM palpites WHERE jogo_id=? AND destaque=1 ORDER BY p DESC", (j["id"],))] for j in linhas}
    finally:
        db.close()
    vivos = {}
    # a ESPN organiza os jogos pelo dia de Nova York e só aceita um dia por pedido
    dia = lambda j: f"{datetime.strptime(j['data_utc'], FORMATO) - timedelta(hours=5):%Y%m%d}"
    for liga, d in {(j["liga"], dia(j)) for j in linhas if j["pc"] is None}:
        try:
            for e in ler(f"{SITE}{'basketball' if liga == 'nba' else 'soccer'}/{liga}/scoreboard?limit=300&dates={d}").get("events", []):
                vivos[e["id"]] = e["competitions"][0]
        except (ErroFonte, ValueError):
            pass            # fica sem placar até a próxima consulta
    saida, terminou = [], False
    for j in linhas:
        g = {"id": j["id"], "lc": j["liga"], "data": j["data_utc"], "casa": j["casa"], "fora": j["fora"], "pc": j["pc"], "pf": j["pf"],
             "estado": "fim" if j["pc"] is not None else "sem", "tempo": "Encerrado" if j["pc"] is not None else "Sem placar agora",
             "img": [f"nba{i}.png" if j["liga"] == "nba" else f"t{i}.png" for i in (j["casa_id"], j["fora_id"])], "palpites": picks[j["id"]]}
        c = vivos.get(j["id"])
        if c:
            st, lados = c["status"], {x["homeAway"]: x.get("score") for x in c["competitors"]}
            tipo = st["type"]
            if tipo["state"] == "pre":
                g["tempo"] = "Adiado" if "POSTPONED" in tipo["name"] else "Ainda não começou"
            else:
                g["pc"], g["pf"] = lados.get("home"), lados.get("away")
                fim = tipo["state"] == "post"
                g["estado"] = "fim" if fim else "vivo"
                g["tempo"] = "Encerrado" if fim else "Intervalo" if "HALFTIME" in tipo["name"] else \
                    f"{st.get('period')}º período, {st.get('displayClock')}" if j["liga"] == "nba" else st.get("displayClock") or ""
                if not fim:
                    box = {}
                    try:
                        box = box_nba(ler, j["id"]) if j["liga"] == "nba" else {}
                    except (ErroFonte, ValueError, KeyError, IndexError):
                        pass
                    for x in g["palpites"]:
                        x["agora"], x["texto"] = andamento(json.loads(x["ref"]), int(g["pc"] or 0), int(g["pf"] or 0), box)
                terminou |= fim and bool(tipo.get("completed"))
        g["img"] = [n if (PASTA / "img" / n).is_file() and (PASTA / "img" / n).stat().st_size else None for n in g["img"]]
        saida.append(g)
    return saida, terminou
