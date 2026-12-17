"""Gera painel.html com os próximos jogos. Uso: python painel.py"""
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import aovivo
import imagens
import odds_api
import revisao
from coletar import LIGAS_ESPN, agora, proximos
from fonte import PASTA
from modelo import (CALIB, DERIVADOS, abrir, final, gols_do_mercado, ler_props, placares, mapear_times, mercados_fut, percorrer_fut,
                    percorrer_nba, sem_margem, valor)

NOMES = {"pts": "pontos", "reb": "rebotes", "ast": "assistências", "tres": "cestas de 3", "stl": "roubos",
         "blk": "tocos", "pts+reb": "pontos + rebotes", "pts+ast": "pontos + assistências",
         "reb+ast": "rebotes + assistências", "pts+reb+ast": "pontos + reb. + assist.",
         "dd": "duplo-duplo", "td": "triplo-duplo"}


def pc(p):
    return f"{round(p * 100)}%"


def br(v, casas=1):
    return f"{v:.{casas}f}".replace(".", ",")


def quantos(n, est):
    """'1+ cesta de 3', '2+ cestas de 3'"""
    nome = NOMES[est]
    if n == 1:
        nome = {"cestas de 3": "cesta de 3", "tocos": "toco", "roubos": "roubo"}.get(nome, nome)
    return nome


def lista(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " e " + xs[-1]


def selecao(rotulo, p, odd=None, odd_ab=None, apoio="", mercado=None, jogador=None, h=0, testada=True, dois_lados=True, ref=None, fam=None):
    """h = frequência recente, só para desempatar seleções com a mesma chance."""
    return {"justa": round(1 / p, 2) if mercado is not None and testada and p > 0 else None, "ref": ref, "fam": fam or ("jogador" if jogador else None), "h": h, "testada": testada, "dois_lados": dois_lados, "rotulo": rotulo, "p": round(p, 4), "odd": odd, "odd_ab": odd_ab, "apoio": apoio,
            "mercado": round(mercado, 4) if mercado is not None else None, "jogador": jogador}


def mais_e_menos(sel, n_mais=8, n_menos=6):
    """Mais chance: alta probabilidade sem odd irrisória. Menos chance: as mais improváveis ainda relevantes."""
    def escolher(cands, n, por_jogador):
        saida, vistos = [], Counter()
        for s in cands:
            ch = s["jogador"] or s["rotulo"]
            if vistos[ch] >= por_jogador:
                continue
            vistos[ch] += 1
            saida.append(s)
            if len(saida) == n:
                break
        return saida
    alta = sorted((s for s in sel if s["p"] >= .60 and (s["odd"] or 1 / s["p"]) >= (1.15 if s["odd"] else 1.12)), key=lambda s: (-round(s["p"], 2), -s["h"]))
    baixa = sorted((s for s in sel if .15 <= s["p"] <= .40), key=lambda s: s["p"])
    return escolher(alta, n_mais, 1), escolher(baixa, n_menos, 1)


# ---------- NBA ----------
def na_faixa(p):
    """O teste só teve volume de marcas com chance implícita de 30 a 70%; duplo-duplo, até 60%."""
    if p["modo"] == "par":
        return True
    return p["mercado"] <= .60 if p["est"] in ("dd", "td") else .30 <= p["mercado"] <= .70


def palpites_do_jogo_nba(db, j):
    """Vencedor e total de pontos, pelo mercado sem a margem da casa (testado em 1.600 jogos)."""
    o, saida = {}, []
    for x in ultimas_odds(db, j["id"]):
        o.setdefault((x["mercado"], x["lado"]), x)
    c, f = o.get(("vencedor", "casa")), o.get(("vencedor", "fora"))
    if c and f:
        for lado, x, p in zip(("casa", "fora"), (c, f), sem_margem(c["odd"], f["odd"])):
            saida.append(selecao(f"{j[lado]} vence", p, x["odd"], x["odd_abertura"], "", p, ref={"e": "vence", "t": lado}, fam="resultado"))
    a, b = o.get(("total", "mais")), o.get(("total", "menos"))
    if a and b and a["linha"]:
        for lado, nome, x, p in zip(("mais", "menos"), ("Mais", "Menos"), (a, b), sem_margem(a["odd"], b["odd"])):
            saida.append(selecao(f"{nome} de {br(a['linha'])} pontos no jogo", p, x["odd"], None, "", p, ref={"e": "total", "m": a["linha"], "l": lado}, fam="pontos"))
    return saida


def jogo_nba(db, e, calib, j):
    props = ler_props(db, j["id"])
    les = db.execute("SELECT * FROM lesoes WHERE jogo_id=? AND coletado_em="
                     "(SELECT MAX(coletado_em) FROM lesoes WHERE jogo_id=?)", (j["id"], j["id"])).fetchall()
    fora_de_jogo = {x["atleta_id"] for x in les if x["situacao"] == "Out"}
    duvida = {x["atleta_id"] for x in les if x["situacao"] != "Out"}
    times = {j["casa_id"]: j["casa"], j["fora_id"]: j["fora"]}
    sel, jogadores, linhas = [], defaultdict(dict), []
    jogos_nba = {x["id"]: ((x["casa_id"], x["casa"]), (x["fora_id"], x["fora"]), x["data_utc"][:10])
                 for x in db.execute("SELECT id, casa_id, casa, fora_id, fora, data_utc FROM jogos WHERE liga='nba'")} if props else {}
    for p in props:
        h = e.hist.get(p["atleta"])
        if not h or p["atleta"] in fora_de_jogo:
            continue
        time = h[-1]["time_id"]
        if time not in times:      # trocou de time e ainda não estreou: não dá para saber o lado
            continue
        rival = j["fora_id"] if time == j["casa_id"] else j["casa_id"]
        q = e.prob(p["atleta"], p["est"], p["minimo"], rival, j["temporada"])
        if q is None:
            continue
        pf = final(calib, p | {"modelo": q})
        u = h[-10:]
        bateu = sum(valor(l, p["est"]) >= p["minimo"] for l in u)
        nome = h[-1]["nome"]
        marca = " (dúvida)" if p["atleta"] in duvida else ""
        dd = p["est"] in ("dd", "td")
        alvo = NOMES[p["est"]] if dd else f"{p['minimo']}+ {quantos(p['minimo'], p['est'])}"
        sel.append(selecao(f"{nome}{marca}: {alvo}", pf, p["odd"], p["odd_ab"] if dd or p["modo"] == "par" and p["linha"] == p["linha_ab"] else None,
                           f"bateu em {bateu} dos últimos {len(u)}", p["mercado"], nome, bateu / len(u), na_faixa(p), p["modo"] == "par",
                           {"a": p["atleta"], "e": p["est"], "m": p["minimo"], "l": "mais"}))
        if p["modo"] == "par":
            sel.append(selecao(f"{nome}{marca}: menos de {p['minimo']} {quantos(p['minimo'], p['est'])}", 1 - pf, p["odd_menos"],
                               p["odd_menos_ab"] if p["linha"] == p["linha_ab"] else None, f"ficou abaixo em {len(u) - bateu} dos últimos {len(u)}",
                               1 - p["mercado"], nome, 1 - bateu / len(u),
                               ref={"a": p["atleta"], "e": p["est"], "m": p["minimo"], "l": "menos"}))
        if p["modo"] == "par" or p["est"] == "dd":
            ok = [valor(l, p["est"]) >= p["minimo"] for l in h[-20:]]
            em_casa = time == j["casa_id"]
            sp = [valor(l, p["est"]) >= p["minimo"] for l in h if l["em_casa"] == em_casa and l["temporada"] == j["temporada"]]
            f = e.fator(rival, p["est"], j["temporada"])
            contra = [valor(l, p["est"]) >= p["minimo"] for l in h if jogos_nba[l["jogo_id"]][1 if l["em_casa"] else 0][0] == rival]
            linhas.append(dict(atleta=p["atleta"], k=json.dumps({"a": p["atleta"], "e": p["est"], "m": p["minimo"], "l": "mais"}, sort_keys=True), nome=nome + marca, time=times[time], est=p["est"], linha=p["linha"] if p["modo"] == "par" else None,
                               linha_ab=p["linha_ab"], p=round(pf, 3), odd=p["odd"], justa=round(1 / pf, 2) if na_faixa(p) else None,
                               h5=sum(ok[-5:]), n5=len(ok[-5:]), h10=sum(ok[-10:]), n10=len(ok[-10:]), h20=sum(ok), n20=len(ok),
                               hs=sum(sp), ns=len(sp), onde="casa" if em_casa else "fora",
                               adv=None if p["est"] == "dd" else round(f - 1, 3), ultimos=[valor(l, p["est"]) for l in h[-5:]], min=p["minimo"], hc=sum(contra), nc=len(contra),
                               g=[(valor(l, p["est"]), jogos_nba[l["jogo_id"]][1 if l["em_casa"] else 0][1], jogos_nba[l["jogo_id"]][2], int(l["em_casa"])) for l in u]))
        d = jogadores[p["atleta"]]
        d.update(nome=nome + marca, time=times[time], min=round(sum(l["min"] for l in u) / len(u), 1))
        if p["est"] == "pts" and p["modo"] == "par":
            d.update(media=round(sum(l["pts"] for l in u) / len(u), 1), linha=p["linha"], linha_ab=p["linha_ab"],
                     p_mais=round(pf, 3), odd=p["odd"], odd_ab=p["odd_ab"], ultimos=[l["pts"] for l in u])
        if p["est"] == "dd":
            d.update(dd=round(pf, 3), dd_odd=p["odd"], dd_n=sum(valor(l, "dd") for l in u))
    sel += palpites_do_jogo_nba(db, j)
    tabela = sorted((d for d in jogadores.values() if "linha" in d), key=lambda d: -d["media"])

    # desfalques importantes: pela média recente de minutos e pontos
    desf = []
    for x in les:
        h = [l for l in e.hist.get(x["atleta_id"], []) if l["temporada"] == j["temporada"]][-15:]
        if len(h) < 3:
            continue
        m, pt = sum(l["min"] for l in h) / len(h), sum(l["pts"] for l in h) / len(h)
        if m >= 24 or pt >= 12:
            desf.append({"nome": x["nome"], "time": times.get(x["time_id"], ""), "peso": pt,
                         "texto": ("fora" if x["situacao"] == "Out" else "dúvida")
                         + f", média de {br(pt)} pontos em {round(m)} min"})
    desf.sort(key=lambda d: -d["peso"])

    forma = {}
    for t in times:
        u = db.execute("SELECT * FROM jogos WHERE liga='nba' AND pc IS NOT NULL AND fase!='preseason' AND (casa_id=? OR fora_id=?)"
                       " ORDER BY data_utc DESC LIMIT 10", (t, t)).fetchall()
        f = [(x["pc"], x["pf"]) if x["casa_id"] == t else (x["pf"], x["pc"]) for x in u]
        forma[t] = {"jogos": f, "v": sum(a > b for a, b in f), "n": len(f), "fez": sum(a for a, _ in f) / len(f),
                    "levou": sum(b for _, b in f) / len(f),
                    "ontem": (datetime.fromisoformat(j["data_utc"]) - datetime.fromisoformat(u[0]["data_utc"])) < timedelta(hours=34)}
    total = odds_total(db, j["id"])

    c, f = j["casa_id"], j["fora_id"]
    tx = []
    soma = (forma[c]["fez"] + forma[c]["levou"] + forma[f]["fez"] + forma[f]["levou"]) / 2
    s = f"Nos últimos 10 jogos, {j['casa']} faz {br(forma[c]['fez'])} pontos e leva {br(forma[c]['levou'])}; " \
        f"{j['fora']} faz {br(forma[f]['fez'])} e leva {br(forma[f]['levou'])}."
    if total:
        dif = soma - total["linha"]
        s += f" Esse ritmo aponta para cerca de {round(soma)} pontos, e a linha do mercado está em {br(total['linha'])}"
        s += ", ou seja, o mercado espera um jogo mais travado que o recente." if dif > 5 else \
            ", ou seja, o mercado espera mais pontos que o recente." if dif < -5 else ", bem alinhada."
    tx.append(s)
    for t, r in ((c, f), (f, c)):
        fx = {k: e.fator(t, k, j["temporada"]) for k in ("pts", "reb", "ast")}
        k, v = max(fx.items(), key=lambda kv: abs(kv[1] - 1))
        if abs(v - 1) >= .025:
            tx.append(f"{times[t]} cede {abs(v - 1) * 100:.0f}% {'mais' if v > 1 else 'menos'} {NOMES[k]} que a média da liga, "
                      f"o que {'ajuda' if v > 1 else 'atrapalha'} os jogadores de {times[r]}.")
    cans = [times[t] for t in times if forma[t]["ontem"]]
    if cans:
        tx.append(f"{lista(cans)} {'jogaram' if len(cans) > 1 else 'jogou'} na véspera; há risco de minutos reduzidos.")
    imp = [d for d in desf if d["texto"].startswith("fora")][:4]
    if imp:
        tx.append("Ausências que pesam: " + lista(f"{d['nome']} ({d['time']}, {br(d['peso'])} pontos por jogo)" for d in imp)
                  + ". Sem eles, sobram arremessos para os companheiros, e as médias antigas valem menos.")
    if tabela:
        a = tabela[0]
        tx.append(f"Maior pontuador em campo: {a['nome']}, média de {br(a['media'])}, linha de {br(a['linha'])}, "
                  f"{pc(a['p_mais'])} de chance de passar.")
    dds = sorted((d for d in jogadores.values() if d.get("dd", 0) >= .3), key=lambda d: -d["dd"])[:3]
    if dds:
        tx.append("Duplo-duplo mais provável: " + lista(f"{d['nome']} ({pc(d['dd'])}, fez {d['dd_n']} nos últimos 10)" for d in dds) + ".")
    elif props:
        tx.append("Nenhum jogador chega a 30% de chance de duplo-duplo.")
    if not props:
        tx.append("As casas ainda não abriram as linhas por jogador deste jogo; elas costumam sair na véspera.")
    mais, menos = mais_e_menos(sel)
    favo = [round(s["p"], 3) for s in sel if s["ref"]["e"] == "vence"]
    mov = [f"{d['nome']}: linha de pontos foi de {br(d['linha_ab'])} para {br(d['linha'])}"
           for d in tabela if d["linha_ab"] is not None and d["linha"] != d["linha_ab"]]
    return dict(tres=[favo[0], 0, favo[1]] if favo else None, total=round(total["linha"], 1) if total else None, ritmo=round(soma),
                forma=["".join("V" if a > b else "D" for a, b in forma[t]["jogos"][:6]) for t in (c, f)],
                medias=[[round(forma[t]["fez"], 1), round(forma[t]["levou"], 1)] for t in (c, f)],
                mais=mais, menos=menos, todas=sel, jogadores=tabela, linhas=sorted(linhas, key=lambda d: -d["p"]), desfalques=desf[:10], analise=tx,
                mercado=mercado_jogo(db, j) + mov[:8])


# ---------- odds comuns ----------
def ultimas_odds(db, jid):
    return db.execute("SELECT * FROM odds_jogo WHERE jogo_id=? AND coletado_em="
                      "(SELECT MAX(coletado_em) FROM odds_jogo WHERE jogo_id=?)", (jid, jid)).fetchall()


def odds_total(db, jid):
    r = [x for x in ultimas_odds(db, jid) if x["mercado"] == "total" and x["lado"] == "mais" and x["linha"]]
    return {"linha": sum(x["linha"] for x in r) / len(r)} if r else None


def mercado_jogo(db, j):
    """Frases sobre o movimento das odds entre a abertura e agora."""
    saida, vistos = [], set()
    for x in ultimas_odds(db, j["id"]):
        ch = (x["mercado"], x["lado"])
        if ch in vistos:
            continue
        if x["mercado"] == "vencedor" and x["odd_abertura"] and x["lado"] != "empate":
            vistos.add(ch)
            d = x["odd"] / x["odd_abertura"] - 1
            if abs(d) >= .03:
                saida.append(f"{j[x['lado']]}: odd {'caiu' if d < 0 else 'subiu'} de {br(x['odd_abertura'], 2)} para {br(x['odd'], 2)}"
                             f" ({'mercado mais confiante' if d < 0 else 'mercado menos confiante'})")
        if x["mercado"] == "total" and x["lado"] == "mais" and x["linha"] and x["linha_abertura"]:
            vistos.add(ch)
            if x["linha"] != x["linha_abertura"]:
                saida.append(f"Total do jogo: linha foi de {br(x['linha_abertura'])} para {br(x['linha'])}")
    return saida


# ---------- futebol ----------
# palpites da mesma família dizem quase a mesma coisa; em destaque vai só um de cada
FAMILIA = {k: "resultado" for k in ("casa", "empate", "fora", "casa_empate", "fora_empate", "vence_um", "ce15", "fe15")} \
    | {k: "gols" for k in ("mais15", "mais25", "menos25", "menos35", "ambos", "nao_ambos")} \
    | {k: "gols do time" for k in ("casa_marca", "fora_marca", "casa_2", "fora_2")}
# nas copas e nos estaduais há times de divisões diferentes: sem odd, o palpite é fraco
COPAS = {"bra.copa_do_brazil", "bra.copa_do_nordeste", "bra.camp.paulista", "bra.camp.carioca", "bra.camp.mineiro", "bra.camp.gaucho",
         "por.taca.portugal", "usa.open", "usa.usl.l1.cup", "nor.1.promotion.relegation"}


def desfalques_fut(db, time_id, nome):
    """Titulares e artilheiros ausentes dos últimos jogos, ou expulsos no último."""
    js = [r["id"] for r in db.execute(
        "SELECT id FROM jogos WHERE id IN (SELECT jogo_id FROM escalacoes WHERE time_id=?) ORDER BY data_utc DESC LIMIT 10", (time_id,))]
    if len(js) < 5:
        return []
    reg = defaultdict(dict)
    for x in db.execute(f"SELECT * FROM escalacoes WHERE time_id=? AND jogo_id IN ({','.join('?' * len(js))})", (time_id, *js)):
        reg[x["atleta_id"]][js.index(x["jogo_id"])] = x
    saida = []
    for a in reg.values():
        x = next(iter(a.values()))
        tit, gols, ass = (sum(v[k] for v in a.values()) for k in ("titular", "gols", "assist"))
        ausente = min(a)                        # há quantos jogos não é nem relacionado
        antes = len(js) - ausente
        importante = (antes >= 4 and sum(v["titular"] for v in a.values()) >= .65 * antes) or gols >= 3
        stats = f"titular em {tit} dos últimos {len(js)}" + (f", {gols} gol(s)" if gols else "") + (f", {ass} assist." if ass else "")
        if 0 in a and a[0]["vermelhos"]:
            saida.append({"nome": x["nome"], "time": nome, "peso": tit + 2 * gols + 5, "texto": f"expulso no último jogo, provável suspensão; {stats}"})
        elif importante and 1 <= ausente <= 5:
            saida.append({"nome": x["nome"], "time": nome, "peso": tit + 2 * gols, "texto":
                          f"não foi relacionado {'no último jogo' if ausente == 1 else f'nos últimos {ausente} jogos'}; {stats}"})
    return sorted(saida, key=lambda d: -d["peso"])[:5]


def forma_fut(db, t, n=6):
    u = db.execute("SELECT * FROM jogos WHERE liga!='nba' AND pc IS NOT NULL AND (casa_id=? OR fora_id=?) ORDER BY data_utc DESC LIMIT ?",
                   (t, t, n)).fetchall()
    g = [(x["pc"], x["pf"]) if x["casa_id"] == t else (x["pf"], x["pc"]) for x in u]
    return {"n": len(g), "seq": "".join("V" if a > b else "E" if a == b else "D" for a, b in g),
            "fez": sum(a for a, _ in g) / max(len(g), 1), "levou": sum(b for _, b in g) / max(len(g), 1),
            "mais25": sum(a + b > 2 for a, b in g), "ambos": sum(a > 0 and b > 0 for a, b in g)}


def jogo_antigo(x, t):
    """Um jogo passado visto pelo time t: data, liga, adversário, em casa?, gols feitos e sofridos."""
    em_casa = x["casa_id"] == t
    adv = "fora" if em_casa else "casa"
    g = (x["pc"], x["pf"]) if em_casa else (x["pf"], x["pc"])
    return {"d": x["data_utc"][:10], "lc": x["liga"], "adv": x[adv], "tm": (x["liga"], x[adv + "_id"]), "c": int(em_casa), "g": g}


def numeros_da_liga(db, liga):
    """Médias dos últimos 12 meses; com menos de 30 jogos não mostra."""
    g = db.execute("SELECT pc, pf FROM jogos WHERE liga=? AND pc IS NOT NULL AND fase!='preseason' AND data_utc>=date('now','-365 days')", (liga,)).fetchall()
    if len(g) < 30:
        return None
    m = lambda f: round(sum(f(*x) for x in g) / len(g), 4)
    return {"n": len(g), "gols": m(lambda c, f: c + f), "m25": m(lambda c, f: c + f > 2), "amb": m(lambda c, f: c > 0 and f > 0),
            "casa": m(lambda c, f: c > f), "emp": m(lambda c, f: c == f)}


def ultimos(db, j, n=5):
    """Últimos jogos de cada time e o confronto direto, para a página do jogo."""
    nba = "liga='nba' AND fase!='preseason'" if j["liga"] == "nba" else "liga!='nba'"
    c, f = j["casa_id"], j["fora_id"]
    ult = [[jogo_antigo(x, t) for x in db.execute(f"SELECT * FROM jogos WHERE {nba} AND pc IS NOT NULL AND (casa_id=? OR fora_id=?)"
                                                  " ORDER BY data_utc DESC LIMIT ?", (t, t, n))] for t in (c, f)]
    h2h = [{"d": x["data_utc"][:10], "casa": x["casa"], "fora": x["fora"], "g": (x["pc"], x["pf"])} for x in db.execute(
        f"SELECT * FROM jogos WHERE {nba} AND pc IS NOT NULL AND ((casa_id=? AND fora_id=?) OR (casa_id=? AND fora_id=?))"
        " ORDER BY data_utc DESC LIMIT 5", (c, f, f, c))]
    return ult, h2h


def sequencias(db, liga, t):
    """Sequências em aberto do time (3 jogos ou mais), contadas do último jogo para trás."""
    nba = liga == "nba"
    filtro = "liga='nba' AND fase!='preseason'" if nba else "liga!='nba'"
    g = [(x["pc"], x["pf"]) if x["casa_id"] == t else (x["pf"], x["pc"]) for x in db.execute(
        f"SELECT casa_id, pc, pf FROM jogos WHERE {filtro} AND pc IS NOT NULL AND (casa_id=? OR fora_id=?) ORDER BY data_utc DESC LIMIT 40", (t, t))]
    regras = {"v": lambda a, b: a > b, "d": lambda a, b: a < b}
    if not nba:
        regras |= {"i": lambda a, b: a >= b, "s": lambda a, b: a <= b, "m": lambda a, b: a + b > 2, "u": lambda a, b: a + b < 3,
                   "a": lambda a, b: a > 0 and b > 0, "g": lambda a, b: a > 0, "c": lambda a, b: b > 0}
    r = {}
    for k, f in regras.items():
        n = next((i for i, x in enumerate(g) if not f(*x)), len(g))
        if n >= 3:
            r[k] = n
    if r.get("i") == r.get("v"):
        r.pop("i", None)
    if r.get("s") == r.get("d"):
        r.pop("s", None)
    return r


def casa_fora(db, j):
    """O mandante só em casa e o visitante só fora, nos últimos 12 meses. None com menos de 5 jogos."""
    filtro = "liga='nba' AND fase!='preseason'" if j["liga"] == "nba" else "liga!='nba'"
    saida = []
    for lado, t in (("casa_id", j["casa_id"]), ("fora_id", j["fora_id"])):
        g = [(x["pc"], x["pf"]) if lado == "casa_id" else (x["pf"], x["pc"]) for x in db.execute(
            f"SELECT pc, pf FROM jogos WHERE {filtro} AND pc IS NOT NULL AND {lado}=? AND data_utc>=date('now','-365 days')", (t,))]
        if len(g) < 5:
            return None
        m = lambda f: round(sum(f(a, b) for a, b in g) / len(g), 3)
        saida.append({"n": len(g), "v": m(lambda a, b: a > b), "e": m(lambda a, b: a == b), "gf": m(lambda a, b: a), "gs": m(lambda a, b: b),
                      "m25": m(lambda a, b: a + b > 2), "amb": m(lambda a, b: a > 0 and b > 0)})
    return saida


def ranking(db, liga):
    """Cinco times à frente em cada número, na temporada mais recente com jogos; pelo menos 7 jogos por time."""
    copa = liga in COPAS
    r = db.execute("SELECT MAX(temporada) FROM jogos WHERE liga=? AND pc IS NOT NULL AND fase!='preseason'", (liga,)).fetchone()[0]
    if copa or r is None:
        return None
    t = defaultdict(list)
    for x in db.execute("SELECT * FROM jogos WHERE liga=? AND temporada=? AND pc IS NOT NULL AND fase!='preseason'", (liga, r)):
        t[(x["casa_id"], x["casa"])].append((x["pc"], x["pf"]))
        t[(x["fora_id"], x["fora"])].append((x["pf"], x["pc"]))
    t = {k: g for k, g in t.items() if len(g) >= 7}
    if len(t) < 8:
        return None
    regras = ({"v": (lambda a, b: a > b, 1), "gf": (lambda a, b: a, 1), "gs": (lambda a, b: b, -1)} if liga == "nba" else
              {"m25": (lambda a, b: a + b > 2, 1), "amb": (lambda a, b: a > 0 and b > 0, 1), "v": (lambda a, b: a > b, 1)})
    saida = {}
    for k, (f, sinal) in regras.items():
        xs = [(sum(f(a, b) for a, b in g) / len(g), len(g), nome, tid) for (tid, nome), g in t.items()]
        saida[k] = [{"t": nome, "tm": (liga, tid), "x": round(x, 3), "n": n} for x, n, nome, tid in sorted(xs, key=lambda y: (-sinal * y[0], -y[1]))[:5]]
    return saida


def contar(seq):
    if len(seq) == 1:
        return {"V": "uma vitória", "E": "um empate", "D": "uma derrota"}[seq]
    return f"{seq.count('V')}V {seq.count('E')}E {seq.count('D')}D"


def jogo_fut(db, e, calib, j, fd_fut):
    c, f, casa, fora = j["casa_id"], j["fora_id"], j["casa"], j["fora"]
    poucos = min(len(e.t[c]), len(e.t[f])) < 8
    lam = e.lambdas(j["liga"], c, f)
    m = mercados_fut(*lam)
    odds = defaultdict(dict)
    for x in ultimas_odds(db, j["id"]):
        odds[x["casa_aposta"]][(x["mercado"], x["lado"])] = x
    med, tot, nomes = [], [], []
    for nome, o in odds.items():
        v = [o.get(("vencedor", k)) for k in ("casa", "empate", "fora")]
        if all(v) and (s := sem_margem(*[x["odd"] for x in v])):
            med.append(s)
            nomes.append(nome)
        a, b = o.get(("total", "mais")), o.get(("total", "menos"))
        if a and b and a["linha"] == 2.5:
            tot.append(sem_margem(a["odd"], b["odd"]))
    x = fd_fut.get((c, f))
    if x:
        if s := sem_margem(x["med_c"], x["med_e"], x["med_f"]):
            med.append(s)
            nomes.append("média football-data")
        if s := sem_margem(x["med_mais25"], x["med_menos25"]):
            tot.append(s)
    mk = [sum(s[i] for s in med) / len(med) for i in range(3)] if med else [None] * 3
    mt = sum(s[0] for s in tot) / len(tot) if tot else None
    base = " e ".join(nomes)
    # outras casas: a Pinnacle é a referência; sem ela, a média de pelo menos 3 casas
    api = odds_api.casas_do_jogo(db, j["id"])
    justo = {n: s for n, o in api.items() if (s := sem_margem(*[o.get(("vencedor", k), {}).get("odd") for k in ("casa", "empate", "fora")]))}
    justo_t = {n: s for n, o in api.items() if (s := sem_margem(*[o.get(("total", k), {}).get("odd") for k in ("mais", "menos")]))}
    med_api = lambda d: d["Pinnacle"] if "Pinnacle" in d else [sum(v) / len(d) for v in zip(*d.values())] if len(d) >= 3 else None
    novo = med_api(justo)
    if novo and med and max(abs(a - b) for a, b in zip(novo, mk)) > .15:
        api, novo, justo_t = {}, None, {}         # longe demais da DraftKings: pode ser outro jogo
    if novo:
        mk, med = novo, med or [novo]
        base = "Pinnacle" if "Pinnacle" in justo else f"média de {len(justo)} casas"
        nomes += [n for n in api if n not in nomes]
    if novo_t := med_api(justo_t):
        mt = novo_t[0]
    prob = lambda est, mer: final(calib, {"est": est, "modelo": m[est], "mercado": mer})
    r = [prob(k, v) for k, v in zip(("casa", "empate", "fora"), mk)]
    r = [v / sum(r) for v in r]
    p25 = prob("mais25", mt)
    # os demais saem dos gols que as odds embutem; sem odds, do histórico dos times
    firme = bool(med) and mt is not None
    emb = mercados_fut(*gols_do_mercado(r, mt, sum(lam))) if med else None
    d = {k: final(calib, {"est": k, "modelo": emb[k], "embutido": True}) if med else prob(k, None) for k in DERIVADOS}
    # mantém os palpites coerentes entre si
    d["mais15"] = max(d["mais15"], min(p25 + .08, .97))
    d["menos35"] = max(d["menos35"], min(1 - p25 + .08, .97))
    d["vence_um"] = r[0] + r[2]
    d["ce15"], d["fe15"] = min(d["ce15"], r[0] + r[1], d["mais15"]), min(d["fe15"], r[2] + r[1], d["mais15"])
    d["casa_2"], d["fora_2"] = min(d["casa_2"], d["casa_marca"]), min(d["fora_2"], d["fora_marca"])
    p15, pam = d["mais15"], d["ambos"]

    def melhor(mercado, lado):
        v = [o[(mercado, lado)] for o in odds.values() if (mercado, lado) in o and (mercado != "total" or o[(mercado, lado)]["linha"] == 2.5)]
        if not v:
            v = [{"odd": o[(mercado, lado)]["odd"], "odd_abertura": None} for n, o in sorted(api.items(), key=lambda x: x[0] != "Pinnacle") if (mercado, lado) in o]
        return (v[0]["odd"], v[0]["odd_abertura"]) if v else (None, None)

    def outra_casa(mercado, lado):
        """Maior odd entre as casas, quando há mais de uma."""
        v = [(o[(mercado, lado)]["odd"], n) for n, o in odds.items() if (mercado, lado) in o
             and (mercado != "total" or o[(mercado, lado)]["linha"] == 2.5)]
        v += [(o[(mercado, lado)]["odd"], n) for n, o in api.items() if (mercado, lado) in o and not n.startswith(("Betfair", "Matchbook"))]  # bolsa cobra comissão à parte
        return max(v) if len(v) > 1 else None

    fc, ff = forma_fut(db, c), forma_fut(db, f)
    ap = lambda k: f"{fc[k]} de {fc['n']} ({casa}) e {ff[k]} de {ff['n']} ({fora})"
    sel = []
    for k, p, v, rot in zip(("casa", "empate", "fora"), r, mk, (f"{casa} vence", "Empate", f"{fora} vence")):
        sel.append(selecao(rot, p, *melhor("vencedor", k), "", v))
    dupla = lambda a, b: mk[a] + mk[b] if med else None
    sel.append(selecao(f"{casa} ou empate", r[0] + r[1], mercado=dupla(0, 1)))
    sel.append(selecao(f"{fora} ou empate", r[2] + r[1], mercado=dupla(2, 1)))
    sel.append(selecao("Mais de 1,5 gol", p15))
    sel.append(selecao("Mais de 2,5 gols", p25, *melhor("total", "mais"), "aconteceu em " + ap("mais25"), mt))
    sel.append(selecao("Menos de 2,5 gols", 1 - p25, *melhor("total", "menos"), "", 1 - mt if mt is not None else None))
    sel.append(selecao("Ambos marcam", pam, None, None, "aconteceu em " + ap("ambos")))
    sel.append(selecao("Ambos não marcam", 1 - pam))
    sel.append(selecao("Menos de 3,5 gols", d["menos35"]))
    sel.append(selecao("Alguém vence (sem empate)", d["vence_um"], mercado=mk[0] + mk[2] if med else None))
    for k, rot in (("casa_marca", f"{casa} marca gol"), ("fora_marca", f"{fora} marca gol"), ("casa_2", f"{casa} marca 2+ gols"), ("fora_2", f"{fora} marca 2+ gols"),
                   ("ce15", f"{casa} ou empate, e mais de 1,5 gol"), ("fe15", f"{fora} ou empate, e mais de 1,5 gol")):
        sel.append(selecao(rot, d[k]))
    for s, k in zip(sel, ("casa", "empate", "fora", "casa_empate", "fora_empate", "mais15", "mais25", "menos25", "ambos", "nao_ambos",
                       "menos35", "vence_um", "casa_marca", "fora_marca", "casa_2", "fora_2", "ce15", "fe15")):
        s["ref"], s["fam"] = {"e": k}, FAMILIA[k]
        mk_lado = {"casa": ("vencedor", "casa"), "empate": ("vencedor", "empate"), "fora": ("vencedor", "fora"),
                   "mais25": ("total", "mais"), "menos25": ("total", "menos")}.get(k)
        if mk_lado and (m2 := outra_casa(*mk_lado)):
            s["melhor_odd"], s["melhor_casa"] = m2
        # em copa os times vêm de divisões diferentes e o histórico não mede essa distância; sem odd, não é confiável
        if s["mercado"] is None and not firme and (poucos or j["liga"] in COPAS):
            s["testada"] = False
        s["emb"] = bool(med) and s["mercado"] is None
        if firme and s["justa"] is None:
            s["justa"] = round(1 / s["p"], 2)

    desf = desfalques_fut(db, c, casa) + desfalques_fut(db, f, fora)
    h2h = db.execute("SELECT * FROM jogos WHERE pc IS NOT NULL AND ((casa_id=? AND fora_id=?) OR (casa_id=? AND fora_id=?))"
                     " ORDER BY data_utc DESC LIMIT 5", (c, f, f, c)).fetchall()
    i = max(range(3), key=lambda k: r[k])
    tx = []
    nome_fav = (casa, "o empate", fora)[i]
    grau = "favorito claro" if r[i] >= .6 else "leve favorito" if r[i] >= .45 else None
    tx.append(f"{nome_fav} é {grau}, com {pc(r[i])} de chance de vitória." if grau and i != 1 else
              f"Jogo aberto: {casa} {pc(r[0])}, empate {pc(r[1])}, {fora} {pc(r[2])}.")
    tx.append(f"Retrospecto recente: {casa} tem {contar(fc['seq'])} em {fc['n']} jogo(s), com {br(fc['fez'])} gols feitos e "
              f"{br(fc['levou'])} sofridos por jogo; {fora} tem {contar(ff['seq'])}, com {br(ff['fez'])} e {br(ff['levou'])}.")
    if h2h:
        vc = sum((x["pc"] > x["pf"]) if x["casa_id"] == c else (x["pf"] > x["pc"]) for x in h2h)
        em = sum(x["pc"] == x["pf"] for x in h2h)
        tx.append(f"Confronto direto desde 2025: {casa} venceu {vc}, {fora} venceu {len(h2h) - vc - em}, {em} empate(s).")
    tx.append(("Tendência de gols: " if p25 >= .55 else "Tendência de poucos gols: " if p25 <= .45 else "Gols em equilíbrio: ")
              + f"{pc(p25)} de chance de passar de 2,5, e {pc(pam)} de os dois marcarem.")
    if mk[i] is not None and not poucos:
        d = m[("casa", "empate", "fora")[i]] - mk[i]
        if abs(d) >= .08:
            tx.append(f"O retrospecto sozinho daria {pc(m[('casa', 'empate', 'fora')[i]])} para {nome_fav}; o mercado dá {pc(mk[i])}. "
                      "Diferença assim costuma ser informação que o histórico não vê, como desfalque ou time poupado.")
    if desf:
        tx.append("Atenção a: " + lista(f"{d['nome']} ({d['time']})" for d in sorted(desf, key=lambda d: -d["peso"])[:4])
                  + ", ver desfalques.")
    if poucos:
        tx.append("Um dos times tem poucos jogos no banco, então a leitura aqui se apoia mais no mercado" + ("." if med else ", que também não tem odds. Trate como palpite fraco."))
    if not med and j["liga"] in COPAS:
        tx.append("Sem odds e com times de divisões diferentes, estas chances são fracas: o histórico não mede a distância entre as divisões.")
    if j["liga"] in ("por.taca.portugal", "usa.open", "bra.copa_do_brazil") or (j["liga"] == "usa.1" and j["fase"] != "regular-season"):
        tx.append("Jogo eliminatório: as chances valem para os 90 minutos, sem prorrogação nem pênaltis.")
    mais, menos = mais_e_menos(sel, 10, 5)
    gols = gols_do_mercado(r, mt, sum(lam)) if med else lam
    exatos = sorted(placares(*gols).items(), key=lambda kv: -kv[1])[:4]
    return dict(xg=[round(v, 1) for v in gols], exatos=[[a, b, round(p, 3)] for (a, b), p in exatos], p25=round(p25, 3), pam=round(pam, 3),
                mais=mais, menos=menos, todas=sel, desfalques=desf, analise=tx, jogadores=[], linhas=[], mercado=mercado_jogo(db, j),
                casas=nomes, base=base, gols=round(sum(gols), 1), tres=[round(v, 3) for v in r], forma=[fc["seq"], ff["seq"]])


# ---------- múltiplas ----------
def montar_pool(jogos):
    """Seleções com odd dos próximos 4 dias, só de mercados com todos os lados cotados:
    com um lado só, a margem da casa não pode ser medida."""
    limite = (datetime.now(timezone.utc) + timedelta(days=4)).strftime("%Y-%m-%dT%H:%MZ")
    pool = []
    for j in jogos:
        if j["data"] > limite:
            continue
        for s in j["todas"]:
            if s["odd"] and s["mercado"] is not None and s["dois_lados"] and "(dúvida)" not in s["rotulo"]:
                ev = s["p"] * s["odd"]
                # valor esperado alto demais quase sempre é notícia que o modelo não viu
                if ev <= 1.08:
                    pool.append({"jogo": j["casa"] + " x " + j["fora"], "id": j["id"], "data": j["data"], "ev": ev, **s})
    return pool


def melhores_do_jogo(j, n=2):
    """Os palpites de maior chance do jogo, só em faixa testada, sem jogador em dúvida e sem odd irrisória."""
    c = sorted((s for s in j["todas"] if s["testada"] and s["p"] >= .5 and (s["odd"] or 1 / s["p"]) >= (1.15 if s["odd"] else 1.12)
                and "(dúvida)" not in s["rotulo"]), key=lambda s: (s["ref"]["e"] == "vence_um", -round(s["p"], 2), -s["h"]))
    saida, vistos = [], set()
    for s in c:
        ch = s["jogador"] or s.get("fam") or s["ref"]["e"]
        if ch not in vistos:
            vistos.add(ch)
            saida.append(s)
    return saida[:n]


NIVEIS = (("Mais chance", .65, .90), ("Equilibrada", .45, .65), ("Menos chance", .30, .45))
PERDA_MAXIMA = -.13        # apostas com retorno esperado pior que isto não aparecem


def do_nivel(pool, lo, hi):
    return sorted((s for s in pool if lo <= s["p"] < hi and s["odd"] >= 1.15), key=lambda s: (-round(s["ev"], 3), -s["h"]))


def opcoes_banca(pool):
    """Tipos de aposta para o simulador: médias das 10 seleções de menor margem de cada nível."""
    saida = []
    for nome, n, (_, lo, hi) in (("Simples, mais chance", 1, NIVEIS[0]), ("Simples, equilibrada", 1, NIVEIS[1]),
                                 ("Dupla, mais chance", 2, NIVEIS[0]), ("Dupla, equilibrada", 2, NIVEIS[1]),
                                 ("Tripla, equilibrada", 3, NIVEIS[1])):
        c = do_nivel(pool, lo, hi)[:10]
        if c:
            p, ev = sum(s["p"] for s in c) / len(c), sum(s["ev"] for s in c) / len(c)
            saida.append({"nome": nome, "p": round(p ** n, 5), "odd": round((ev / p) ** n, 3), "base": len(c)})
    return saida


def melhores(pool):
    """Por nível: 3 simples e 2 duplas de menor perda. Triplas ou mais sempre passam do limite."""
    saida = []
    for nome, lo, hi in NIVEIS:
        c, por_jogo = [], Counter()
        for s in do_nivel(pool, lo, hi):      # no máximo um palpite por jogo: no mesmo jogo não são independentes
            if not por_jogo[s["id"]]:
                por_jogo[s["id"]] += 1
                c.append(s)
        for pernas in [[s] for s in c[:3]] + [c[i:i + 2] for i in (0, 2) if len(c) >= i + 2]:
            p = odd = 1.0
            for s in pernas:
                p, odd = p * s["p"], odd * s["odd"]
            if p * odd - 1 >= PERDA_MAXIMA:
                saida.append({"nivel": nome, "p": round(p, 4), "odd": round(odd, 2), "retorno": round(p * odd - 1, 3),
                              "pernas": [{k: s.get(k) for k in ("id", "ref", "jogo", "data", "rotulo", "p", "odd", "justa", "melhor_odd", "melhor_casa")} for s in pernas]})
    return saida


def cartao_link():
    """Título, texto e imagem que aparecem quando alguém manda o link por mensagem."""
    dono, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    base = f"https://{dono.lower()}.github.io/{repo}/" if repo else ""
    t = "Chances calculadas para NBA e futebol, com placar ao vivo e o preço justo de cada palpite."
    return "".join(f'<meta {a}="{n}" content="{v}">\n' for a, n, v in (
        ("name", "description", t), ("property", "og:type", "website"), ("property", "og:title", "Painel do Chefe"), ("property", "og:description", t),
        ("property", "og:image", base + "icone-512.png"), ("property", "og:url", base), ("name", "twitter:card", "summary")) if v)


def main():
    db = abrir()
    db.executescript(revisao.ESQUEMA)
    db.executescript(odds_api.ESQUEMA)
    calib = json.loads(CALIB.read_text(encoding="utf8"))
    mapa = mapear_times(db)
    en, _ = percorrer_nba(db)
    ef, _ = percorrer_fut(db, mapa)
    fd_fut = {(mapa.get((r["liga"], r["casa"])), mapa.get((r["liga"], r["fora"]))): r
              for r in db.execute("SELECT * FROM fd_jogos WHERE futuro=1")}
    arq = PASTA / "noticias.json"
    noticias = json.loads(arq.read_text(encoding="utf8")) if arq.exists() else []
    jogos = []
    for liga, nome in [("nba", "NBA"), *LIGAS_ESPN.items()]:
        for (jid,) in proximos(db, liga):
            j = db.execute("SELECT * FROM jogos WHERE id=?", (jid,)).fetchone()
            if "TBD" in j["casa"] + j["fora"]:
                continue
            d = jogo_nba(db, en, calib, j) if liga == "nba" else jogo_fut(db, ef, calib, j, fd_fut)
            d.update(id=jid, lc=liga, liga=nome, esporte="NBA" if liga == "nba" else "Futebol", data=j["data_utc"], casa=j["casa"],
                     fora=j["fora"], tm=[(liga, j["casa_id"]), (liga, j["fora_id"])], noticias=[n for n in noticias if str(n["jogo_id"]) == jid])
            d["ult"], d["h2h"] = ultimos(db, j)
            d["seq"], d["cf"] = [sequencias(db, liga, j["casa_id"]), sequencias(db, liga, j["fora_id"])], casa_fora(db, j)
            jogos.append(d)
    jogos.sort(key=lambda d: d["data"])
    ult = {}
    for liga, nome in LIGAS_ESPN.items():
        r = db.execute("SELECT COUNT(*), MAX(CASE WHEN pc IS NOT NULL THEN data_utc END),"
                       " MIN(CASE WHEN estado='pre' AND data_utc>? THEN data_utc END) FROM jogos WHERE liga=?", (agora(), liga)).fetchone()
        ult[nome] = {"n": r[0], "ultimo": r[1], "proximo": r[2]}
    for liga, nome in (("fin.1", "Finlândia - Veikkausliiga"), ("rou.1", "Romênia - Superliga")):
        r = db.execute("SELECT COUNT(*), MAX(data) FROM fd_jogos WHERE liga=? AND futuro=0", (liga,)).fetchone()
        ult[nome] = {"n": r[0], "ultimo": r[1], "proximo": None}
    r = db.execute("SELECT COUNT(*), MAX(CASE WHEN pc IS NOT NULL THEN data_utc END), MIN(CASE WHEN estado='pre' AND data_utc>? THEN data_utc END)"
                   " FROM jogos WHERE liga='nba' AND fase!='preseason'", (agora(),)).fetchone()
    ult = {"NBA": {"n": r[0], "ultimo": r[1], "proximo": r[2]}} | ult
    for liga, nome in [("nba", "NBA"), *LIGAS_ESPN.items()]:
        ult[nome]["st"], ult[nome]["rk"] = numeros_da_liga(db, liga), ranking(db, liga)
    pool = montar_pool(jogos)
    mult = melhores(pool)
    for j in jogos:
        j["top"] = melhores_do_jogo(j, 3)
        for s in j["todas"]:
            s["k"] = json.dumps(s["ref"], sort_keys=True)
        revisao.mostrar(db, [(j["id"], s["k"]) for s in j["top"] + j["mais"] + j["menos"]])
        revisao.registrar(db, j, agora())
        del j["todas"]
    for m in mult:
        for s in m["pernas"]:
            s["k"] = json.dumps(s.pop("ref"), sort_keys=True)
            revisao.mostrar(db, [(s["id"], s["k"])])
    db.commit()
    conferidos = revisao.conferir(db)
    rev = revisao.resumo(db)
    # escudos e fotos
    for j in rev["jogos"]:
        x = db.execute("SELECT liga, casa_id, fora_id FROM jogos WHERE id=?", (j["id"],)).fetchone()
        j["tm"], j["lc"] = [(x["liga"], x["casa_id"]), (x["liga"], x["fora_id"])], x["liga"]
    pernas = [s for m in mult for s in m["pernas"]]
    mostradas = [s for j in jogos for s in j["top"] + j["mais"] + j["menos"]] + pernas
    atleta = lambda s: json.loads(s["k"]).get("a")
    tem = imagens.preparar({t for j in jogos + rev["jogos"] for t in j["tm"]} | {u["tm"] for j in jogos for v in j["ult"] for u in v}
                           | {u["tm"] for l in ult.values() for v in (l.get("rk") or {}).values() for u in v},
                           {atleta(s) for s in mostradas} - {None} | {l["atleta"] for j in jogos for l in j["linhas"]},
                           ["nba", *LIGAS_ESPN])
    ok = lambda n: n if n in tem else None
    for j in jogos + rev["jogos"]:
        j["img"] = [ok(imagens.do_time(*t)) for t in j.pop("tm")]
    for j in jogos:
        for v in j["ult"]:
            for u in v:
                u["img"] = ok(imagens.do_time(*u.pop("tm")))
    for l in ult.values():
        for v in (l.get("rk") or {}).values():
            for u in v:
                u["img"] = ok(imagens.do_time(*u.pop("tm")))
    for s in mostradas:
        s.pop("ref", None)
        s["foto"] = ok(f"a{atleta(s)}.png")
    for j in jogos:
        for l in j["linhas"]:
            l["foto"] = ok(f"a{l.pop('atleta')}.png") if "atleta" in l else l.get("foto")
    for liga, nome in [("nba", "NBA"), *LIGAS_ESPN.items()]:
        generica = "default-team" in imagens.enderecos().get(f"l_{liga}.png", "")     # escudo cinzento da fonte: melhor a bandeira
        ult[nome]["logo"] = None if generica else ok(f"l_{liga}.png")
    dados = {"gerado": agora(), "nl": {"nba": "NBA", **LIGAS_ESPN}, "jogos": jogos, "multiplas": mult, "opcoes": opcoes_banca(pool), "ligas": ult,
             "revisao": rev, "resultados": revisao.resultados(db), "api": odds_api.situacao(db),
             "acerto": {k: {x: v.get(x) for x in ("n_teste", "perda_modelo", "perda_mercado", "perda_final", "faixas")} for k, v in calib.items()}}
    par = PASTA / "parceiros.json"       # links de afiliado; sem link, a área não aparece
    dados["parceiros"] = [x for x in json.loads(par.read_text(encoding="utf8")) if x["link"].startswith("https://")] if par.exists() else []
    html = (PASTA / "modelo_painel.html").read_text(encoding="utf8")
    if os.environ.get("PAINEL_PUBLICO"):       # versão de internet: sem servidor e sem cópia das imagens
        dados["publico"], dados["recentes"] = True, aovivo.consultar(lambda u: {})[0]
        url = imagens.enderecos()
        dados["imgs"] = {n: u for n, u in url.items() if n.startswith(("nba", "l_"))}     # os demais a página monta pelo número
        html = html.replace("<title>", '<meta name="robots" content="noindex,nofollow">\n<link rel="manifest" href="manifest.json">\n<link rel="apple-touch-icon" href="icone-180.png">\n' + cartao_link() + '<title>', 1)
    html = html.replace("/*DADOS*/null", json.dumps(dados, ensure_ascii=False).replace("</", "<\\/"))
    novo = PASTA / "painel.html.novo"      # troca de uma vez, para a página nunca ser lida pela metade
    novo.write_text(html, encoding="utf8")
    novo.replace(PASTA / "painel.html")
    print(f"painel.html: {len(jogos)} jogos, {len(mult)} apostas filtradas, {conferidos} palpites conferidos")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    main()
