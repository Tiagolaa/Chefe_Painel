"""Revisão pós-jogo: grava os palpites antes do jogo e confere depois.

Regra de honestidade: um palpite só é gravado ou trocado enquanto o jogo não começou.
"""
import json
import math
from collections import defaultdict
from datetime import datetime, timezone

from modelo import FUT, valor

ESQUEMA = """
CREATE TABLE IF NOT EXISTS palpites(
  jogo_id TEXT, chave TEXT, rotulo TEXT, esporte TEXT, p REAL, odd REAL, testada INT, destaque INT,
  registrado_em TEXT, resultado INT, obtido TEXT, motivo TEXT, PRIMARY KEY(jogo_id, chave));
CREATE TABLE IF NOT EXISTS mostrados(jogo_id TEXT, chave TEXT, PRIMARY KEY(jogo_id, chave));
CREATE TABLE IF NOT EXISTS primeira_odd(
  jogo_id TEXT, chave TEXT, odd REAL, quando TEXT, PRIMARY KEY(jogo_id, chave));
"""
# resultado: NULL = aguardando, 1 = bateu, 0 = não bateu, -1 = anulado ou impossível de conferir
NOMES_EST = {"pts": "pontos", "reb": "rebotes", "ast": "assistências", "tres": "cestas de 3", "stl": "roubos",
             "blk": "tocos", "pts+reb": "pontos + rebotes", "pts+ast": "pontos + assistências",
             "reb+ast": "rebotes + assistências", "pts+reb+ast": "pontos + rebotes + assistências",
             "dd": "duplo-duplo", "td": "triplo-duplo", "casa": "vitória do mandante", "empate": "empate",
             "fora": "vitória do visitante", "casa_empate": "mandante ou empate", "fora_empate": "visitante ou empate",
             "mais15": "mais de 1,5 gol", "mais25": "mais de 2,5 gols", "menos25": "menos de 2,5 gols",
             "ambos": "ambos marcam", "nao_ambos": "ambos não marcam", "menos35": "menos de 3,5 gols",
             "vence_um": "sem empate", "casa_marca": "mandante marca", "fora_marca": "visitante marca",
             "casa_2": "mandante marca 2+ gols", "fora_2": "visitante marca 2+ gols",
             "ce15": "mandante ou empate e mais de 1,5 gol", "fe15": "visitante ou empate e mais de 1,5 gol",
             "vence": "vencedor do jogo", "total": "total de pontos"}


def br(v, n=0):
    return f"{v:.{n}f}".replace(".", ",")


def registrar(db, jogo, agora):
    """jogo: dict do painel com 'todas' e 'top'. Troca a versão anterior, se o jogo ainda não começou."""
    if jogo["data"] <= agora:
        return
    db.execute("DELETE FROM palpites WHERE jogo_id=?", (jogo["id"],))
    topo = {json.dumps(s["ref"], sort_keys=True) for s in jogo["top"]}
    for s in sorted(jogo["todas"], key=lambda s: not s["dois_lados"]):     # na repetição, vale o mercado completo
        ch = json.dumps(s["ref"], sort_keys=True)
        db.execute("INSERT OR IGNORE INTO palpites VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (jogo["id"], ch, s["rotulo"], jogo["esporte"], s["p"], s["odd"], int(s["testada"]), int(ch in topo), agora))
        if ch in topo and s["odd"]:       # odd da primeira vez em que o palpite foi mostrado em destaque
            db.execute("INSERT OR IGNORE INTO primeira_odd VALUES(?,?,?,?)", (jogo["id"], ch, s["odd"], agora))


UM = {"reb": "rebote", "pts": "ponto", "ast": "assistência", "tres": "cesta de 3", "stl": "roubo", "blk": "toco"}


def conferir_jogo_nba(j, ref):
    """Vencedor e total de pontos, com prorrogação."""
    c, f = j["pc"], j["pf"]
    placar = f"{j['casa']} {c} x {f} {j['fora']}"
    if ref["e"] == "vence":
        return int((c > f) == (ref["t"] == "casa")), placar, ""
    if c + f == ref["m"]:
        return -1, f"{c + f} pontos", "Deu exatamente a linha: aposta devolvida."
    return int((c + f > ref["m"]) == (ref["l"] == "mais")), f"{c + f} pontos", ""


def conferir_nba(db, j, ref):
    if "a" not in ref:
        return conferir_jogo_nba(j, ref)
    l = db.execute("SELECT * FROM jogador_jogo WHERE jogo_id=? AND atleta_id=?", (j["id"], ref["a"])).fetchone()
    if not l:
        return -1, "não jogou", "Palpite anulado: o jogador não entrou em quadra."
    v = valor(l, ref["e"])
    bateu = (v >= ref["m"]) == (ref["l"] == "mais")
    ant = db.execute("SELECT x.* FROM jogador_jogo x JOIN jogos g ON g.id=x.jogo_id WHERE x.atleta_id=? AND g.data_utc<?"
                     " ORDER BY g.data_utc DESC LIMIT 10", (ref["a"], j["data_utc"])).fetchall()
    dd = ref["e"] in ("dd", "td")
    obtido = (f"{l['pts']} pts, {l['reb']} reb, {l['ast']} ast" if dd else f"{v} {UM.get(ref['e'], NOMES_EST[ref['e']]) if v == 1 else NOMES_EST[ref['e']]}")
    obtido += f" em {l['min']} min"
    if not ant:
        return int(bateu), obtido, ""
    mm, mv = sum(x["min"] for x in ant) / len(ant), sum(valor(x, ref["e"]) for x in ant) / len(ant)
    if l["min"] < .75 * mm:
        mot = f"Jogou bem menos que o normal ({l['min']} min, média de {br(mm)})."
    elif l["min"] > 1.25 * mm:
        mot = f"Jogou bem mais que o normal ({l['min']} min, média de {br(mm)})."
    elif dd:
        mot = "Minutos dentro do normal."
    elif not bateu and abs(v - ref["m"]) <= 1:
        mot = "Errou por muito pouco, com minutos normais."
    else:
        mot = f"Minutos normais; a média recente era {br(mv, 1)}."
    return int(bateu), obtido, mot


def conferir_fut(db, j, ref):
    c, f, e = j["pc"], j["pf"], ref["e"]
    placar = f"{j['casa']} {c} x {f} {j['fora']}"
    if "AET" in (j["situacao"] or "") or "PEN" in (j["situacao"] or ""):
        # foi à prorrogação: em 90 minutos estava empatado, mas a fonte não dá os gols do tempo normal
        if e in ("casa", "fora", "empate", "casa_empate", "fora_empate", "vence_um"):
            return int("empate" in e), "empate em 90 minutos", "Decidido na prorrogação ou nos pênaltis."
        return -1, placar, "Foi à prorrogação; não dá para conferir os gols dos 90 minutos."
    r = FUT[e](c, f)
    verm = db.execute("SELECT nome FROM escalacoes WHERE jogo_id=? AND vermelhos>0", (j["id"],)).fetchall()
    return int(r), placar, ("Houve expulsão: " + ", ".join(x[0] for x in verm) + ".") if verm else ""


def mostrar(db, pares):
    """Guarda quais palpites apareceram na tela: são os que podem ir para o caderno."""
    db.executemany("INSERT OR IGNORE INTO mostrados VALUES(?,?)", pares)


def resultados(db):
    """{'jogo|chave': [resultado, o que aconteceu]} dos palpites mostrados, para o caderno se conferir sozinho.
    Vale mesmo que a linha tenha mudado depois e o palpite tenha saído do painel."""
    saida = {}
    for x in db.execute("SELECT m.* FROM mostrados m JOIN jogos j ON j.id=m.jogo_id WHERE j.pc IS NOT NULL"
                        " AND j.data_utc>=strftime('%Y-%m-%dT%H:%MZ','now','-60 days')").fetchall():
        j = db.execute("SELECT * FROM jogos WHERE id=?", (x["jogo_id"],)).fetchone()
        nba = j["liga"] == "nba"
        if nba and not db.execute("SELECT 1 FROM jogador_jogo WHERE jogo_id=?", (j["id"],)).fetchone():
            continue
        r = (conferir_nba if nba else conferir_fut)(db, j, json.loads(x["chave"]))
        saida[f"{j['id']}|{x['chave']}"] = [r[0], r[1]]
    return saida


def conferir(db):
    """Confere tudo o que já terminou. Devolve quantos palpites foram resolvidos."""
    n = 0
    for j in db.execute("SELECT * FROM jogos WHERE pc IS NOT NULL AND id IN (SELECT jogo_id FROM palpites WHERE resultado IS NULL)").fetchall():
        nba = j["liga"] == "nba"
        if nba and not db.execute("SELECT 1 FROM jogador_jogo WHERE jogo_id=?", (j["id"],)).fetchone():
            continue        # placar saiu, estatísticas ainda não
        for x in db.execute("SELECT chave FROM palpites WHERE jogo_id=? AND resultado IS NULL", (j["id"],)).fetchall():
            r = (conferir_nba if nba else conferir_fut)(db, j, json.loads(x["chave"]))
            db.execute("UPDATE palpites SET resultado=?, obtido=?, motivo=? WHERE jogo_id=? AND chave=?", (*r, j["id"], x["chave"]))
            n += 1
    db.execute("UPDATE palpites SET resultado=-1, motivo='Jogo adiado ou cancelado.' WHERE resultado IS NULL AND jogo_id IN"
               " (SELECT id FROM jogos WHERE situacao IN ('STATUS_POSTPONED','STATUS_CANCELED','STATUS_ABANDONED'))")
    db.commit()
    return n


def contra_fechamento(db):
    """A primeira odd mostrada era melhor que o preço justo da última coleta antes do jogo?
    Costuma ser um sinal mais rápido de qualidade do que o lucro, que depende muito da sorte."""
    v = db.execute("SELECT o.odd AS inicial, p.odd AS final, p.p FROM primeira_odd o JOIN palpites p USING(jogo_id, chave)"
                   " WHERE p.resultado IS NOT NULL AND p.odd IS NOT NULL AND p.registrado_em>o.quando").fetchall()
    if not v:
        return None
    return {"n": len(v), "melhor": sum(x["inicial"] > x["final"] for x in v), "igual": sum(x["inicial"] == x["final"] for x in v),
            "valor": round(sum(x["inicial"] * x["p"] - 1 for x in v) / len(v), 4)}


def licoes(xs):
    """Tipos de palpite em que o previsto e o acontecido diferem mais do que o acaso explica."""
    g = defaultdict(list)
    for x in xs:
        if x["testada"]:
            r = json.loads(x["chave"])
            g[(r["e"], r.get("l", "mais"))].append(x)
    saida = []
    for (e, lado), v in g.items():
        jogos = len({x["jogo_id"] for x in v})
        if len(v) < 40 or jogos < 8:
            continue
        prev, real = sum(x["p"] for x in v) / len(v), sum(x["resultado"] for x in v) / len(v)
        erro = math.sqrt(sum(x["p"] * (1 - x["p"]) for x in v)) / len(v)
        if abs(real - prev) > 2.5 * erro:
            saida.append(f"{'Menos em ' if lado == 'menos' else ''}{NOMES_EST[e]}: o painel previu {br(prev * 100)}% e aconteceu "
                         f"{br(real * 100)}%, em {len(v)} palpites de {jogos} jogos. Está {'otimista' if real < prev else 'pessimista'} demais.")
    return saida


def placar_geral(xs):
    com = [x for x in xs if x["odd"]]
    return {"n": len(xs), "certos": sum(x["resultado"] for x in xs), "esperado": round(sum(x["p"] for x in xs), 1),
            "com_odd": len(com), "lucro": round(sum(x["odd"] - 1 if x["resultado"] else -1 for x in com), 2)}


def resumo(db, max_jogos=40):
    """Dados da aba Revisão."""
    tudo = db.execute("SELECT * FROM palpites WHERE resultado IN (0,1)").fetchall()
    pend = db.execute("SELECT COUNT(DISTINCT jogo_id), SUM(destaque) FROM palpites WHERE resultado IS NULL").fetchone()
    por = defaultdict(list)
    for x in db.execute("SELECT * FROM palpites WHERE resultado IS NOT NULL"):
        por[x["jogo_id"]].append(x)
    jogos = []
    for jid, v in por.items():
        j = db.execute("SELECT * FROM jogos WHERE id=?", (jid,)).fetchone()
        if not j or j["pc"] is None:
            continue
        ok = [x for x in v if x["resultado"] in (0, 1)]
        dest = sorted((x for x in v if x["destaque"]), key=lambda x: -x["p"])
        # surpresas: o que o painel achava provável (ou improvável) e saiu ao contrário, um por jogador
        sur, vistos = [], {json.loads(x["chave"]).get("a", "jogo") for x in dest}
        for x in sorted(ok, key=lambda x: -abs(x["resultado"] - x["p"])):
            r = json.loads(x["chave"])
            ch = r.get("a", "jogo")
            if abs(x["resultado"] - x["p"]) < .6 or ch in vistos or x["destaque"]:
                continue
            vistos.add(ch)
            sur.append(x)
            if len(sur) == 4:
                break
        lin = lambda x: {"rotulo": x["rotulo"], "p": x["p"], "odd": x["odd"], "r": x["resultado"], "obtido": x["obtido"], "motivo": x["motivo"]}
        jogos.append({"id": jid, "data": j["data_utc"], "casa": j["casa"], "fora": j["fora"], "pc": j["pc"], "pf": j["pf"],
                      "n": len(ok), "certos": sum(x["resultado"] for x in ok), "esperado": round(sum(x["p"] for x in ok), 1),
                      "destaques": [lin(x) for x in dest], "surpresas": [lin(x) for x in sur]})
    jogos.sort(key=lambda x: x["data"], reverse=True)
    faixas = []
    for lo in range(0, 100, 10):
        s = [x for x in tudo if lo <= x["p"] * 100 < lo + 10 and x["testada"]]
        if s:
            faixas.append([lo, len(s), round(sum(x["p"] for x in s) / len(s), 3), round(sum(x["resultado"] for x in s) / len(s), 3)])
    d = [x for x in tudo if x["destaque"]]
    return {"pend_jogos": pend[0], "pend_destaques": pend[1] or 0, "jogos": jogos[:max_jogos], "n_jogos": len(jogos), "faixas": faixas,
            "geral": {e: placar_geral([x for x in d if x["esporte"] == e]) for e in ("NBA", "Futebol")}, "licoes": licoes(tudo),
            "fechamento": contra_fechamento(db)}
