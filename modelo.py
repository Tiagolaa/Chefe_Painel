"""Probabilidades (NBA por jogador e futebol) e teste contra jogos passados.

Uso: python modelo.py    -> mede o acerto e grava calibracao.json
Todo teste é feito em ordem cronológica: cada previsão só usa jogos anteriores.
"""
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from fonte import PASTA

BANCO = PASTA / "jogos.db"
CALIB = PASTA / "calibracao.json"

# mercado da fonte -> (estatística, tipo). 'par' = mais/menos; 'marco' = só "X ou mais"
MERCADOS = {}
for _nome_total, _nome_marco, _est in (
    ("Total Points", "Points Milestones", "pts"),
    ("Total Rebounds", "Rebounds Milestones", "reb"),
    ("Total Assists", "Assists Milestones", "ast"),
    ("Total 3-Point Field Goals", "3-Point Field Goals Milestones", "tres"),
    ("Total Steals", "Steals Milestones", "stl"),
    ("Total Blocks", "Blocks Milestones", "blk"),
    ("Total Points and Rebounds", "Points + Rebounds Milestones", "pts+reb"),
    ("Total Points and Assists", "Points + Assists Milestones", "pts+ast"),
    ("Total Assists and Rebounds", "Rebounds + Assists Milestones", "reb+ast"),
    ("Total Points, Rebounds, and Assists", "Points + Assists + Rebounds Milestones", "pts+reb+ast"),
):
    MERCADOS[_nome_total] = (_est, "par")
    MERCADOS[_nome_marco] = (_est, "marco")
MERCADOS["To Record a Double Double"] = ("dd", "marco")
MERCADOS["To Record a Triple Double"] = ("td", "marco")

CAMPOS = ("pts", "reb", "ast", "stl", "blk", "tres")


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sig(x):
    return 1 / (1 + math.exp(-max(min(x, 30), -30)))


def ajustar_logistica(X, y, reg=1.0):
    """Regressão logística por Newton, com leve regularização em direção a 'acreditar no mercado'."""
    k = len(X[0])
    alvo = [0.0, 1.0] + [0.0] * (k - 2)
    b = alvo[:]
    for _ in range(25):
        g = [-reg * (b[i] - alvo[i]) for i in range(k)]
        H = [[reg if i == j else 0.0 for j in range(k)] for i in range(k)]
        for x, t in zip(X, y):
            p = sig(sum(a * c for a, c in zip(b, x)))
            w = p * (1 - p)
            for i in range(k):
                g[i] += (t - p) * x[i]
                for j in range(k):
                    H[i][j] += w * x[i] * x[j]
        d = resolver(H, g)
        b = [a + c for a, c in zip(b, d)]
        if max(abs(c) for c in d) < 1e-7:
            break
    return b


def resolver(A, b):
    n = len(b)
    M = [r[:] + [v] for r, v in zip(A, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(M[r][i]))
        M[i], M[p] = M[p], M[i]
        for r in range(n):
            if r != i:
                f = M[r][i] / M[i][i]
                M[r] = [a - f * c for a, c in zip(M[r], M[i])]
    return [M[i][n] / M[i][i] for i in range(n)]


def perda(ps, ys):
    return -sum(math.log(min(max(p if y else 1 - p, 1e-6), 1)) for p, y in zip(ps, ys)) / len(ys)


# ---------- NBA ----------
def valor(linha, est):
    if est in ("dd", "td"):
        n = sum(linha[c] >= 10 for c in ("pts", "reb", "ast", "stl", "blk"))
        return int(n >= (2 if est == "dd" else 3))
    return sum(linha[c] for c in est.split("+"))


def cauda_nb(media, var, minimo):
    """P(X >= minimo) numa binomial negativa (Poisson se a variância for baixa)."""
    if minimo <= 0:
        return 1.0
    media = max(media, 0.02)
    if var <= media * 1.02:
        p, soma = math.exp(-media), 0.0
        for k in range(minimo):
            soma += p
            p *= media / (k + 1)
    else:
        r = media * media / (var - media)
        q = media / (media + r)
        p, soma = (1 - q) ** r, 0.0
        for k in range(minimo):
            soma += p
            p *= (k + r) / (k + 1) * q
    return min(max(1 - soma, 0.0), 1.0)


class EstadoNBA:
    """Histórico acumulado até o momento, por jogador e por adversário."""

    def __init__(self):
        self.hist = defaultdict(list)      # atleta -> jogos, do mais antigo ao mais novo
        self.cedido = defaultdict(list)    # time -> totais cedidos por jogo
        self.liga = []

    def pesos(self, atleta, temporada):
        saida = []
        for k, l in enumerate(reversed(self.hist[atleta][-45:])):
            saida.append((l, 0.94 ** k * (1.0 if l["temporada"] == temporada else 0.5)))
        return saida

    def fator(self, rival, est, temporada):
        """Quanto o rival cede acima/abaixo da média, puxado para 1."""
        if est in ("dd", "td"):
            return 1.0
        meus = [x for x in self.cedido[rival] if x["temporada"] == temporada][-25:]
        todos = self.liga[-450:]
        if len(meus) < 5 or len(todos) < 60:
            return 1.0
        m = sum(valor(x, est) for x in meus) / len(meus)
        g = sum(valor(x, est) for x in todos) / len(todos)
        return 1 + (m / g - 1) * len(meus) / (len(meus) + 20) if g else 1.0

    def resumo(self, atleta, est, rival, temporada):
        ps = self.pesos(atleta, temporada)
        w = sum(p for _, p in ps)
        m = sum(valor(l, est) * p for l, p in ps) / w
        v = sum((valor(l, est) - m) ** 2 * p for l, p in ps) / w
        f = self.fator(rival, est, temporada)
        n_ef = w * w / sum(p * p for _, p in ps)
        return m * f, max(v * n_ef / max(n_ef - 1, 1), m * 1.05) * f * f * (1 + 1 / n_ef)

    def prob(self, atleta, est, minimo, rival, temporada):
        """P(estatística >= minimo). None se houver pouco histórico."""
        if len(self.hist[atleta]) < 8:
            return None
        if est in ("dd", "td"):
            c = [cauda_nb(*self.resumo(atleta, e, rival, temporada), 10) for e in ("pts", "reb", "ast")]
            a, b, d = c
            tres = a * b * d
            p0 = tres if est == "td" else a * b + a * d + b * d - 2 * tres
            ps = self.pesos(atleta, temporada)
            w = sum(p for _, p in ps)
            return (sum(valor(l, est) * p for l, p in ps) + 5 * p0) / (w + 5)
        return cauda_nb(*self.resumo(atleta, est, rival, temporada), minimo)

    def somar_jogo(self, linhas, temporada, casa, fora):
        tot = {casa: Counter(), fora: Counter()}
        for l in linhas:
            l["temporada"] = temporada
            l["em_casa"] = l["time_id"] == casa
            self.hist[l["atleta_id"]].append(l)
            rival = fora if l["time_id"] == casa else casa
            if rival in tot:
                tot[rival].update({c: l[c] for c in CAMPOS})
        for t, c in tot.items():
            x = {k: c[k] for k in CAMPOS} | {"temporada": temporada}
            self.cedido[t].append(x)
            self.liga.append(x)


def ler_props(db, jogo_id):
    """Última foto das linhas do jogo: {(atleta, est, minimo): {...}}"""
    r = db.execute("SELECT MAX(coletado_em) FROM props WHERE jogo_id=?", (jogo_id,)).fetchone()[0]
    grupos = defaultdict(dict)
    for x in db.execute("SELECT * FROM props WHERE jogo_id=? AND coletado_em=? ORDER BY rowid", (jogo_id, r)):
        if x["tipo"] in MERCADOS and x["odd"] and x["odd"] > 1:
            grupos[(x["atleta_id"], x["tipo"], x["linha"])][x["ordem"]] = x
    saida = []
    for (atleta, tipo, linha), g in grupos.items():
        est, modo = MERCADOS[tipo]
        a = g.get(0)
        if not a or (linha is None and est not in ("dd", "td")):
            continue
        minimo = 1 if est in ("dd", "td") else math.floor(linha) + 1 if modo == "par" else math.ceil(linha)
        p = dict(atleta=atleta, est=est, modo=modo, linha=linha, minimo=minimo, odd=a["odd"],
                 odd_ab=a["odd_abertura"], linha_ab=a["linha_abertura"], odd_menos=None)
        if modo == "par":
            b = g.get(1)
            if not b or set(g) != {0, 1}:
                continue
            p["odd_menos"], p["odd_menos_ab"] = b["odd"], b["odd_abertura"]
            p["mercado"] = (1 / a["odd"]) / (1 / a["odd"] + 1 / b["odd"])
            if a["odd_abertura"] and b["odd_abertura"]:
                p["mercado_ab"] = (1 / a["odd_abertura"]) / (1 / a["odd_abertura"] + 1 / b["odd_abertura"])
        else:
            p["mercado"] = 1 / a["odd"]
            p["mercado_ab"] = 1 / a["odd_abertura"] if a["odd_abertura"] else None
        saida.append(p)
    return saida


def percorrer_nba(db, testar=False):
    """Passa os jogos em ordem. Devolve o estado final e, se pedido, as previsões de teste."""
    linhas = defaultdict(list)
    for r in db.execute("SELECT * FROM jogador_jogo"):
        linhas[r["jogo_id"]].append({k: (r[k] or 0) if k in CAMPOS or k == "min" else r[k] for k in r.keys()})
    com_props = {r[0] for r in db.execute("SELECT DISTINCT jogo_id FROM props")}
    e, testes = EstadoNBA(), []
    jogos = db.execute("SELECT * FROM jogos WHERE liga='nba' AND pc IS NOT NULL AND fase!='preseason'"
                       " ORDER BY data_utc, id").fetchall()
    for j in jogos:
        ls = linhas.get(j["id"], [])
        if testar and j["id"] in com_props:
            real = {l["atleta_id"]: l for l in ls}
            for p in ler_props(db, j["id"]):
                l = real.get(p["atleta"])
                if not l:
                    continue       # não jogou: aposta anulada
                rival = j["fora_id"] if l["time_id"] == j["casa_id"] else j["casa_id"]
                q = e.prob(p["atleta"], p["est"], p["minimo"], rival, j["temporada"])
                if q is not None:
                    testes.append(p | {"modelo": q, "bateu": int(valor(l, p["est"]) >= p["minimo"]),
                                       "data": j["data_utc"], "jogo": j["id"]})
        e.somar_jogo(ls, j["temporada"], j["casa_id"], j["fora_id"])
    return e, testes


# ---------- futebol ----------
class EstadoFut:
    def __init__(self):
        self.t = defaultdict(list)      # time -> [(feitos rel., sofridos rel., liga)]
        self.l = defaultdict(list)      # liga -> [(gols casa, gols fora)]

    def media(self, liga):
        u = self.l[liga][-300:]
        # começa de um palpite comum e converge para a média da própria liga
        return ((sum(x[0] for x in u) + 1.50 * 30) / (len(u) + 30),
                (sum(x[1] for x in u) + 1.20 * 30) / (len(u) + 30))

    def forca(self, time):
        at = de = 5.0
        w = 5.0
        for k, (f, s) in enumerate(reversed(self.t[time][-40:])):
            p = 0.96 ** k
            at, de, w = at + f * p, de + s * p, w + p
        return at / w, de / w

    def lambdas(self, liga, casa, fora):
        mc, mf = self.media(liga)
        (ac, dc), (af, df) = self.forca(casa), self.forca(fora)
        return mc * ac * df, mf * af * dc

    def somar(self, liga, casa, fora, gc, gf):
        mc, mf = self.media(liga)
        (ac, dc), (af, df) = self.forca(casa), self.forca(fora)
        self.t[casa].append((gc / (mc * df), gf / (mf * af)))
        self.t[fora].append((gf / (mf * dc), gc / (mc * ac)))
        self.l[liga].append((gc, gf))


def placares(lc, lf, n=11):
    def pois(l):
        v = [math.exp(-l)]
        for k in range(1, n):
            v.append(v[-1] * l / k)
        return v
    a, b = pois(lc), pois(lf)
    m = {(i, j): a[i] * b[j] for i in range(n) for j in range(n)}
    rho = -0.06      # correção de Dixon-Coles para placares baixos
    for (i, j), f in {(0, 0): 1 - lc * lf * rho, (0, 1): 1 + lc * rho, (1, 0): 1 + lf * rho, (1, 1): 1 - rho}.items():
        m[i, j] *= f
    s = sum(m.values())
    return {k: v / s for k, v in m.items()}


# tipo de palpite -> acertou com o placar (gols do mandante, gols do visitante)?
FUT = {
    "casa": lambda c, f: c > f, "empate": lambda c, f: c == f, "fora": lambda c, f: c < f,
    "casa_empate": lambda c, f: c >= f, "fora_empate": lambda c, f: c <= f, "vence_um": lambda c, f: c != f,
    "mais15": lambda c, f: c + f >= 2, "mais25": lambda c, f: c + f >= 3, "menos25": lambda c, f: c + f <= 2,
    "menos35": lambda c, f: c + f <= 3, "ambos": lambda c, f: c > 0 and f > 0, "nao_ambos": lambda c, f: not (c > 0 and f > 0),
    "casa_marca": lambda c, f: c > 0, "fora_marca": lambda c, f: f > 0, "casa_2": lambda c, f: c >= 2, "fora_2": lambda c, f: f >= 2,
    "ce15": lambda c, f: c >= f and c + f >= 2, "fe15": lambda c, f: c <= f and c + f >= 2,
}
# tipos sem odd própria na fonte: saem das odds de resultado e de gols, ou do histórico se não houver odds
DERIVADOS = ("mais15", "menos35", "ambos", "casa_marca", "fora_marca", "casa_2", "fora_2", "ce15", "fe15", "vence_um")


def mercados_fut(lc, lf):
    m = placares(lc, lf)
    return {k: sum(v for (i, j), v in m.items() if f(i, j)) for k, f in FUT.items()}


def gols_do_mercado(r, p25, total):
    """Gols esperados de cada time que as odds embutem: r = chances de casa/empate/fora, p25 = mais de 2,5 gols.
    Sem odds de gols, usa o total esperado pelo histórico."""
    if p25 is not None:
        a, b = .3, 7.0
        for _ in range(30):
            total = (a + b) / 2
            a, b = (total, b) if 1 - math.exp(-total) * (1 + total + total * total / 2) < p25 else (a, total)
    a, b = .02, .98
    for _ in range(14):
        s = (a + b) / 2
        pc, pf, dif, ac, af = math.exp(-total * s), math.exp(-total * (1 - s)), 0.0, 0.0, 0.0
        for k in range(1, 12):
            dif += pc * af - pf * ac
            ac, af = ac + pc, af + pf
            pc, pf = pc * total * s / k, pf * total * (1 - s) / k
        a, b = (s, b) if dif < r[0] - r[2] else (a, s)
    return total * s, total * (1 - s)


def sem_margem(*odds):
    if not all(odds):
        return None
    s = sum(1 / o for o in odds)
    return [1 / o / s for o in odds]


def mapear_times(db):
    """(liga, nome na football-data) -> id ESPN, por coincidência de data e placar."""
    espn = defaultdict(list)
    for j in db.execute("SELECT * FROM jogos WHERE liga!='nba' AND pc IS NOT NULL"):
        espn[(j["liga"], j["data_utc"][:10], j["pc"], j["pf"])].append(j)
    votos, total = defaultdict(Counter), Counter()
    for r in db.execute("SELECT * FROM fd_jogos WHERE futuro=0"):
        d0 = datetime.strptime(r["data"], "%Y-%m-%d")
        c = [j for k in (-1, 0, 1) for j in
             espn[(r["liga"], (d0 + timedelta(days=k)).strftime("%Y-%m-%d"), r["gc"], r["gf"])]]
        for lado in ("casa", "fora"):
            ch = (r["liga"], r[lado])
            total[ch] += bool(c)
            for i in {j[lado + "_id"] for j in c}:
                votos[ch][i] += 1
    mapa = {}
    for ch, v in votos.items():
        (i, n), *resto = v.most_common(2)
        if n >= 3 and n >= 0.6 * total[ch] and (not resto or n > 1.5 * resto[0][1]):
            mapa[ch] = i
    return mapa


def jogos_futebol(db, mapa):
    """Une as duas fontes: resultado da ESPN + odds médias da football-data."""
    fd = {}
    so_fd = []
    for r in db.execute("SELECT * FROM fd_jogos WHERE futuro=0"):
        c, f = mapa.get((r["liga"], r["casa"])), mapa.get((r["liga"], r["fora"]))
        if c and f:
            fd.setdefault((c, f), []).append(r)
        if r["liga"] in ("fin.1", "rou.1"):
            so_fd.append((r["data"], r["liga"], "fd:" + r["casa"], "fd:" + r["fora"], r["gc"], r["gf"], r))
    saida = list(so_fd)
    for j in db.execute("SELECT * FROM jogos WHERE liga!='nba' AND pc IS NOT NULL"):
        d = datetime.strptime(j["data_utc"][:10], "%Y-%m-%d")
        o = next((r for r in fd.get((j["casa_id"], j["fora_id"]), [])
                  if abs((datetime.strptime(r["data"], "%Y-%m-%d") - d).days) <= 1), None)
        saida.append((j["data_utc"], j["liga"], j["casa_id"], j["fora_id"], j["pc"], j["pf"], o))
    return sorted(saida, key=lambda x: x[0])


def percorrer_fut(db, mapa, testar=False):
    e, testes = EstadoFut(), []
    for data, liga, c, f, gc, gf, o in jogos_futebol(db, mapa):
        if testar and o is not None and min(len(e.t[c]), len(e.t[f])) >= 10:
            lam = e.lambdas(liga, c, f)
            m = mercados_fut(*lam)
            v = sem_margem(o["med_c"], o["med_e"], o["med_f"])
            t = sem_margem(o["med_mais25"], o["med_menos25"])
            base = dict(data=data, liga=liga)
            if v:
                for k, q, y in zip(("casa", "empate", "fora"), v, (gc > gf, gc == gf, gc < gf)):
                    testes.append(base | dict(est=k, modelo=m[k], mercado=q, bateu=int(y)))
            testes.append(base | dict(est="mais25", modelo=m["mais25"], bateu=int(gc + gf >= 3), mercado=t[0] if t else None))
            emb = mercados_fut(*gols_do_mercado(v, t[0] if t else None, sum(lam))) if v else None
            for k in DERIVADOS:
                y = int(bool(FUT[k](gc, gf)))
                testes.append(base | dict(est=k, modelo=m[k], bateu=y, mercado=None))
                if emb:
                    testes.append(base | dict(est=k, modelo=emb[k], bateu=y, mercado=None, embutido=True))
        e.somar(liga, c, f, gc, gf)
    return e, testes


# ---------- avaliação ----------
def tabela(t):
    """Nome da calibração: com odd própria, com chance embutida nas odds (_mk) ou só com histórico (_sm)."""
    return grupo(t) + ("" if t.get("mercado") is not None else "_mk" if t.get("embutido") else "_sm")


def grupo(t):
    if "modo" in t:
        return "nba_dd" if t["est"] in ("dd", "td") else "nba_" + t["modo"]
    return "fut_1x2" if t["est"] in ("casa", "empate", "fora") else "fut_" + t["est"]


def vetor(t):
    """Entrada da calibração. Sem mercado, só o modelo."""
    if t.get("mercado") is None:
        return [1.0, logit(t["modelo"])]
    if t.get("modo") == "marco":
        # Nas marcas ("20+ pontos") e no duplo-duplo, somar o histórico criava "valor" que não existia:
        # no teste, palpites com lucro previsto de 0 a 8% deram prejuízo de 11 a 12%.
        return [1.0, logit(t["mercado"])]
    return [1.0, logit(t["mercado"]), logit(t["modelo"]) - logit(t["mercado"])]


def prever(b, t):
    """Probabilidade mostrada no painel. O teste não achou vantagem sobre o mercado, então:
    - com os dois (ou três) lados cotados, vale o mercado sem a margem da casa;
    - com um lado só, vale o mercado calibrado, descontando ao menos 5% de margem;
    - sem odd, vale o modelo calibrado."""
    q = t.get("mercado")
    if q is not None and t.get("modo") != "marco":
        return q
    p = sig(sum(a * c for a, c in zip(b, vetor(t))))
    return p if q is None else min(p, .95 * q)


def final(calib, t):
    return prever(calib[tabela(t)]["b"], t)


def avaliar(testes):
    g = defaultdict(list)
    for t in testes:
        g[tabela(t)].append(t)
        if t.get("mercado") is not None and grupo(t).startswith("fut"):
            g[grupo(t) + "_sm"].append(t | {"mercado": None})
    calib = {}
    for nome, ts in sorted(g.items()):
        ts.sort(key=lambda t: t["data"])
        corte = ts[int(len(ts) * 0.6)]["data"]
        tr, te = [t for t in ts if t["data"] < corte], [t for t in ts if t["data"] >= corte]
        b = ajustar_logistica([vetor(t) for t in tr], [t["bateu"] for t in tr])
        y = [t["bateu"] for t in te]
        pf = [prever(b, t) for t in te]
        faixas = []
        for lo in range(0, 100, 10):
            s = [(p, v) for p, v in zip(pf, y) if lo <= p * 100 < lo + 10]
            if len(s) >= 20:
                faixas.append([lo, len(s), round(sum(p for p, _ in s) / len(s), 3), round(sum(v for _, v in s) / len(s), 3)])
        r = {"n_teste": len(te), "perda_modelo": round(perda([t["modelo"] for t in te], y), 4),
             "perda_final": round(perda(pf, y), 4), "faixas": faixas}
        if te[0].get("mercado") is not None:
            r["perda_mercado"] = round(perda([t["mercado"] for t in te], y), 4)
        # versão usada no painel: ajustada com todos os jogos
        r["b"] = ajustar_logistica([vetor(t) for t in ts], [t["bateu"] for t in ts])
        calib[nome] = r
    return calib


def abrir():
    db = sqlite3.connect(BANCO)
    db.row_factory = sqlite3.Row
    return db


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    db = abrir()
    mapa = mapear_times(db)
    nomes = {(r[0], r[1]) for r in db.execute("SELECT DISTINCT liga, casa FROM fd_jogos WHERE liga NOT IN ('fin.1','rou.1')")}
    print("times ligados entre as fontes:", len(mapa), "de", len(nomes), "| sem par:", sorted(nomes - set(mapa))[:12])
    _, tn = percorrer_nba(db, True)
    _, tf = percorrer_fut(db, mapa, True)
    calib = avaliar(tn + tf)
    for k, r in calib.items():
        print(f"\n{k}: teste={r['n_teste']} | erro modelo={r['perda_modelo']} mercado={r.get('perda_mercado')} final={r['perda_final']} b={[round(x, 2) for x in r['b']]}")
        print("   faixa: previsto -> real (n):", "  ".join(f"{a[2]:.0%}->{a[3]:.0%} ({a[1]})" for a in r["faixas"]))
    CALIB.write_text(json.dumps(calib, indent=1), encoding="utf8")
