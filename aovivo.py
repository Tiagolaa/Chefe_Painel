"""Placar ao vivo, pela ESPN, dos jogos em que o painel deu palpite."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from fonte import PASTA, SITE, ErroFonte, baixar
from modelo import valor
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
    if e in ("mais15", "mais25"):
        n = 2 if e == "mais15" else 3
        return ("bateu", "já bateu") if g >= n else ("nao", f"falta{'m' if n - g > 1 else ''} {n - g} gol{'s' if n - g > 1 else ''}")
    if e == "menos25":
        return ("perdeu", "não bateu") if g >= 3 else ("sim", "batendo agora")
    if e in ("ambos", "nao_ambos"):
        os_dois = pc > 0 and pf > 0
        if e == "ambos":
            return ("bateu", "já bateu") if os_dois else ("nao", "falta um time marcar" if g else "ninguém marcou ainda")
        return ("perdeu", "não bateu") if os_dois else ("sim", "batendo agora")
    ok = {"casa": pc > pf, "empate": pc == pf, "fora": pc < pf, "casa_empate": pc >= pf, "fora_empate": pc <= pf}[e]
    return ("sim", "batendo agora") if ok else ("nao", "não está batendo agora")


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
