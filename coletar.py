"""Baixa jogos, estatísticas, lesões e odds para jogos.db.

Uso: python coletar.py            (tudo)
     python coletar.py nba        (só NBA)
     python coletar.py futebol    (só futebol)
     python coletar.py teste      (linhas antigas da NBA, para medir o acerto)
Cada execução acrescenta uma nova foto das odds, com o horário da coleta.
"""
import csv
import io
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fonte import CORE, PASTA, SITE, ErroFonte, baixar, jogos_do_mes, obter_json

BANCO = PASTA / "jogos.db"
DIAS_A_FRENTE = 7
INICIO = (2025, 1)          # futebol
INICIO_NBA = (2025, 10)     # temporadas 2025-26 e 2026-27

# código ESPN -> nome
LIGAS_ESPN = {
    "usa.1": "MLS (EUA)",
    "usa.usl.1": "USL Championship (EUA)",
    "usa.usl.l1": "USL League One (EUA)",
    "usa.usl.l1.cup": "USL Cup (EUA)",
    "usa.open": "US Open Cup (EUA)",
    "por.1": "Portugal - Primeira Liga",
    "por.taca.portugal": "Portugal - Taça",
    "nor.1": "Noruega - Eliteserien",
    "nor.1.promotion.relegation": "Noruega - Playoff de acesso",
    "swe.1": "Suécia - Allsvenskan",
    "den.1": "Dinamarca - Superliga",
    "gre.1": "Grécia - Super League",
    "tur.1": "Turquia - Süper Lig",
    "ned.2": "Holanda - 2ª divisão",
    "fra.2": "França - Ligue 2",
    "aut.1": "Áustria - Bundesliga",
    "eng.4": "Inglaterra - League Two",
    "ita.2": "Itália - Série B",
    "esp.2": "Espanha - 2ª divisão",
    "eng.2": "Inglaterra - Championship",
    "eng.3": "Inglaterra - League One",
    "ger.2": "Alemanha - 2. Bundesliga",
    "ned.1": "Holanda - Eredivisie",
    "bel.1": "Bélgica - Pro League",
    "sco.1": "Escócia - Premiership",
    "bra.1": "Brasil - Série A",
    "bra.2": "Brasil - Série B",
    "bra.3": "Brasil - Série C",
    "bra.copa_do_brazil": "Brasil - Copa do Brasil",
    "bra.copa_do_nordeste": "Brasil - Copa do Nordeste",
    "bra.camp.paulista": "Brasil - Paulista",
    "bra.camp.carioca": "Brasil - Carioca",
    "bra.camp.mineiro": "Brasil - Mineiro",
    "bra.camp.gaucho": "Brasil - Gaúcho",
}
# football-data.co.uk: média de várias casas. (arquivo, liga do banco)
FD_NOVAS = {"NOR": "nor.1", "SWE": "swe.1", "DNK": "den.1", "FIN": "fin.1", "ROU": "rou.1", "USA": "usa.1", "AUT": "aut.1", "BRA": "bra.1"}
FD_PRINCIPAIS = {"P1": "por.1", "G1": "gre.1", "T1": "tur.1",
                 "F2": "fra.2", "E3": "eng.4", "I2": "ita.2", "SP2": "esp.2",
                 "E1": "eng.2", "E2": "eng.3", "D2": "ger.2", "N1": "ned.1", "B1": "bel.1", "SC0": "sco.1"}
FD = "https://www.football-data.co.uk/"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS jogos(
  id TEXT PRIMARY KEY, liga TEXT, temporada INT, fase TEXT, data_utc TEXT, estado TEXT,
  situacao TEXT, casa_id TEXT, casa TEXT, fora_id TEXT, fora TEXT, pc INT, pf INT);
CREATE INDEX IF NOT EXISTS i_jogos ON jogos(liga, data_utc);
CREATE TABLE IF NOT EXISTS jogador_jogo(
  jogo_id TEXT, atleta_id TEXT, nome TEXT, time_id TEXT, titular INT, min INT, pts INT,
  reb INT, ast INT, stl INT, blk INT, tres INT, tov INT, PRIMARY KEY(jogo_id, atleta_id));
CREATE INDEX IF NOT EXISTS i_jj ON jogador_jogo(atleta_id);
CREATE TABLE IF NOT EXISTS lesoes(
  jogo_id TEXT, time_id TEXT, atleta_id TEXT, nome TEXT, situacao TEXT, detalhe TEXT,
  coletado_em TEXT, PRIMARY KEY(jogo_id, atleta_id));
CREATE TABLE IF NOT EXISTS odds_jogo(
  jogo_id TEXT, casa_aposta TEXT, mercado TEXT, lado TEXT, linha REAL, odd REAL,
  linha_abertura REAL, odd_abertura REAL, coletado_em TEXT);
CREATE INDEX IF NOT EXISTS i_oj ON odds_jogo(jogo_id, coletado_em);
CREATE TABLE IF NOT EXISTS props(
  jogo_id TEXT, atleta_id TEXT, tipo TEXT, ordem INT, linha REAL, odd REAL,
  linha_abertura REAL, odd_abertura REAL, atualizado TEXT, coletado_em TEXT);
CREATE INDEX IF NOT EXISTS i_props ON props(jogo_id, coletado_em);
CREATE TABLE IF NOT EXISTS escalacoes(
  jogo_id TEXT, time_id TEXT, atleta_id TEXT, nome TEXT, titular INT, jogou INT, gols INT,
  assist INT, amarelos INT, vermelhos INT, PRIMARY KEY(jogo_id, atleta_id));
CREATE TABLE IF NOT EXISTS fd_jogos(
  liga TEXT, temporada TEXT, data TEXT, hora TEXT, casa TEXT, fora TEXT, gc INT, gf INT,
  med_c REAL, med_e REAL, med_f REAL, max_c REAL, max_e REAL, max_f REAL,
  med_mais25 REAL, med_menos25 REAL, chutes_c INT, chutes_f INT, cantos_c INT, cantos_f INT,
  futuro INT, PRIMARY KEY(liga, data, casa, fora));
"""


def agora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def num(v, tipo=float):
    try:
        return tipo(float(v))
    except (TypeError, ValueError):
        return None


def meses(inicio, fim):
    a, m = inicio
    while (a, m) <= fim:
        yield a, m
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)


def linha_jogo(liga, e):
    c = e["competitions"][0]
    t = {x["homeAway"]: x for x in c["competitors"]}
    st = c["status"]["type"]
    feito = st["state"] == "post" and st.get("completed")
    placar = [num(t[k].get("score"), int) if feito else None for k in ("home", "away")]
    return (e["id"], liga, e["season"]["year"], e["season"].get("slug"), e["date"], st["state"],
            st["name"], t["home"]["team"]["id"], t["home"]["team"]["displayName"],
            t["away"]["team"]["id"], t["away"]["team"]["displayName"], *placar)


def baixar_calendario(db, esporte, liga, inicio):
    lim = datetime.now(timezone.utc) + timedelta(days=35)
    janelas = list(meses(inicio, (lim.year, lim.month)))
    with ThreadPoolExecutor(4) as ex:
        blocos = list(ex.map(lambda am: jogos_do_mes(esporte, liga, *am), janelas))
    linhas = {e["id"]: linha_jogo(liga, e) for b in blocos for e in b}
    db.executemany(f"INSERT OR REPLACE INTO jogos VALUES({','.join('?' * 13)})", linhas.values())
    db.commit()
    print(f"  {liga}: {len(linhas)} jogos", flush=True)


# ---------- NBA ----------
def resumo_nba(jogo_id, guardar):
    """Só o box score e as lesões; a resposta inteira é enorme."""
    import gzip
    import json

    from fonte import CACHE
    arq = CACHE / f"nba_{jogo_id}.json.gz"
    if guardar and arq.exists():
        return json.loads(gzip.decompress(arq.read_bytes()))
    d = obter_json(f"{SITE}basketball/nba/summary?event={jogo_id}")
    d = {"players": d.get("boxscore", {}).get("players", []), "injuries": d.get("injuries", [])}
    if guardar and d["players"]:
        CACHE.mkdir(exist_ok=True)
        arq.write_bytes(gzip.compress(json.dumps(d).encode()))
    return d


def linhas_box(jogo_id, d):
    for time in d["players"]:
        if not time.get("statistics"):
            continue
        s = time["statistics"][0]
        pos = {n: i for i, n in enumerate(s["names"])}
        for a in s["athletes"]:
            v = a.get("stats") or []
            if a.get("didNotPlay") or not v:
                continue
            g = lambda n: num(v[pos[n]], int)
            if not g("MIN"):
                continue
            yield (jogo_id, a["athlete"]["id"], a["athlete"]["displayName"], time["team"]["id"],
                   int(bool(a.get("starter"))), g("MIN"), g("PTS"), g("REB"), g("AST"), g("STL"),
                   g("BLK"), num(v[pos["3PT"]].split("-")[0], int), g("TO"))


def baixar_props(jogo_id):
    base = f"{CORE}basketball/leagues/nba/events/{jogo_id}/competitions/{jogo_id}/odds/100/propBets?limit=1000&page="
    itens, pag = [], 1
    while True:
        try:
            d = obter_json(base + str(pag))
        except ErroFonte as e:
            if "404" in str(e):
                return []
            raise
        itens += d.get("items", [])
        if pag >= d.get("pageCount", 1):
            break
        pag += 1
    linhas, vistos = [], {}
    for i in itens:
        if "athlete" not in i:
            continue
        atleta = re.search(r"athletes/(\d+)", i["athlete"]["$ref"])[1]
        tipo, o = i["type"]["name"], i["odds"]
        alvo = num(i.get("current", {}).get("target", {}).get("value"))
        alvo_ab = num(i.get("open", {}).get("target", {}).get("value"))
        # em mercados "Total ...", o par vem em sequência; 'ordem' guarda a posição no par
        ordem = vistos.get((atleta, tipo, alvo), 0)
        vistos[(atleta, tipo, alvo)] = ordem + 1
        dec = o.get("decimal", {})
        linhas.append((jogo_id, atleta, tipo, ordem, alvo, num(dec.get("value")), alvo_ab,
                       num(dec.get("open")), i.get("lastUpdated")))
    return linhas


def coletar_nba(db):
    print("NBA: calendário", flush=True)
    baixar_calendario(db, "basketball", "nba", INICIO_NBA)
    feitos = [r[0] for r in db.execute(
        "SELECT id FROM jogos WHERE liga='nba' AND estado='post' AND pc IS NOT NULL AND fase!='preseason'"
        " AND id NOT IN (SELECT jogo_id FROM jogador_jogo)")]
    print(f"NBA: estatísticas de {len(feitos)} jogos", flush=True)
    falhas = []

    def um(j):
        try:
            return j, list(linhas_box(j, resumo_nba(j, True)))
        except ErroFonte as e:
            falhas.append(str(e))
            return j, []

    with ThreadPoolExecutor(8) as ex:
        for n, (j, linhas) in enumerate(ex.map(um, feitos), 1):
            db.executemany(f"INSERT OR REPLACE INTO jogador_jogo VALUES({','.join('?' * 13)})", linhas)
            if n % 200 == 0:
                db.commit()
                print(f"  {n}/{len(feitos)}", flush=True)
    db.commit()
    if falhas:
        print(f"  ATENÇÃO: {len(falhas)} jogos falharam; rode de novo. Ex.: {falhas[0]}")

    quando = agora()
    js = [j for (j,) in proximos(db, "nba")]
    with ThreadPoolExecutor(8) as ex:
        props, resumos = ex.map(baixar_props, js), ex.map(lambda j: resumo_nba(j, False), js)
        odds = ex.map(lambda j: baixar_odds("basketball", "nba", j, quando), js)
        baixados = list(zip(js, props, resumos, odds))
    for j, linhas, resumo, o in baixados:
        db.executemany(f"INSERT INTO props VALUES({','.join('?' * 10)})", [l + (quando,) for l in linhas])
        db.executemany(INSERIR_ODDS, o)
        for t in resumo["injuries"]:
            for x in t.get("injuries", []):
                a = x.get("athlete", {})
                db.execute("INSERT OR REPLACE INTO lesoes VALUES(?,?,?,?,?,?,?)",
                           (j, t["team"]["id"], a.get("id"), a.get("displayName"), x.get("status"),
                            (x.get("details") or {}).get("type"), quando))
    db.commit()


# ---------- odds do jogo ----------
def proximos(db, liga):
    ini = datetime.now(timezone.utc)
    f = "%Y-%m-%dT%H:%MZ"
    return db.execute(
        "SELECT id FROM jogos WHERE liga=? AND estado='pre' AND data_utc BETWEEN ? AND ? ORDER BY data_utc",
        (liga, ini.strftime(f), (ini + timedelta(days=DIAS_A_FRENTE)).strftime(f))).fetchall()


def americano(v):
    v = num(v)
    if not v:
        return None
    return round(1 + (v / 100 if v > 0 else 100 / -v), 3)


INSERIR_ODDS = "INSERT INTO odds_jogo VALUES(?,?,?,?,?,?,?,?,?)"


def baixar_odds(esporte, liga, j, quando):
    linhas = []
    try:
        d = obter_json(f"{CORE}{esporte}/leagues/{liga}/events/{j}/competitions/{j}/odds?limit=50")
    except ErroFonte as e:
        if "404" in str(e):
            return []
        raise
    for i in d.get("items", []):
        casa = i.get("provider", {}).get("name", "?")
        if "live" in casa.lower():
            continue
        saida = []
        for lado, ch in (("casa", "homeTeamOdds"), ("fora", "awayTeamOdds")):
            o = i.get(ch) or {}
            ab = (o.get("open") or {}).get("moneyLine") or {}
            saida.append(("vencedor", lado, None, americano(o.get("moneyLine")), None, num(ab.get("decimal"))))
        saida.append(("vencedor", "empate", None, americano((i.get("drawOdds") or {}).get("moneyLine")), None, None))
        ab = i.get("open") or {}
        tot_ab = num(((ab.get("total") or {}).get("alternateDisplayValue")))
        for lado, ch in (("mais", "over"), ("menos", "under")):
            saida.append(("total", lado, num(i.get("overUnder")), americano(i.get(ch + "Odds")), tot_ab,
                          num((ab.get(ch) or {}).get("decimal"))))
        linhas += [(j, casa, *s, quando) for s in saida if s[3]]
    return linhas


def enxugar(db):
    """De cada jogo fica só a última coleta de cada dia; sem isso o banco cresceria sem parar."""
    for t in ("props", "odds_jogo", "lesoes"):
        db.execute(f"DELETE FROM {t} WHERE coletado_em!='historico' AND (jogo_id, coletado_em) NOT IN (SELECT jogo_id, MAX(coletado_em)"
                   f" FROM {t} WHERE coletado_em!='historico' GROUP BY jogo_id, substr(coletado_em, 1, 10))")
    db.commit()


# ---------- futebol ----------
def data_fd(s):
    for f in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, f).strftime("%Y-%m-%d")
        except ValueError:
            pass


def ler_csv(caminho):
    texto = baixar(FD + caminho).decode("utf-8-sig", "replace")
    return [r for r in csv.DictReader(io.StringIO(texto))]


def linha_fd(r, liga, temporada, futuro):
    casa, fora = r.get("HomeTeam") or r.get("Home"), r.get("AwayTeam") or r.get("Away")
    data = data_fd(r.get("Date") or "")
    if not (casa and fora and data):
        return None
    # fechamento quando existe; senão, a média pré-jogo
    def odd(pref, lado):
        return num(r.get(f"{pref}C{lado}")) or num(r.get(f"{pref}{lado}"))
    return (liga, temporada or r.get("Season"), data, r.get("Time"), casa.strip(), fora.strip(),
            num(r.get("FTHG") or r.get("HG"), int), num(r.get("FTAG") or r.get("AG"), int),
            *[odd("Avg", x) for x in "HDA"], *[odd("Max", x) for x in "HDA"],
            num(r.get("AvgC>2.5")) or num(r.get("Avg>2.5")), num(r.get("AvgC<2.5")) or num(r.get("Avg<2.5")),
            num(r.get("HS"), int), num(r.get("AS"), int), num(r.get("HC"), int), num(r.get("AC"), int), futuro)


def linhas_escalacao(liga, j):
    d = obter_json(f"{SITE}soccer/{liga}/summary?event={j}")
    for t in d.get("rosters", []):
        for a in t.get("roster", []):
            e = {x["name"]: int(x.get("value") or 0) for x in a.get("stats", [])}
            yield (j, t["team"]["id"], a["athlete"]["id"], a["athlete"]["displayName"],
                   int(bool(a.get("starter"))), int(bool(a.get("starter") or a.get("subbedIn"))),
                   e.get("totalGoals", 0), e.get("goalAssists", 0), e.get("yellowCards", 0),
                   e.get("redCards", 0))


def coletar_escalacoes(db, n_jogos=10):
    """Últimos jogos de cada time que joga nos próximos dias (base para achar desfalques)."""
    pares = set()
    for liga in LIGAS_ESPN:
        for (j,) in proximos(db, liga):
            for t in db.execute("SELECT casa_id, fora_id FROM jogos WHERE id=?", (j,)).fetchone():
                pares.update(db.execute(
                    "SELECT liga, id FROM jogos WHERE liga!='nba' AND pc IS NOT NULL AND (casa_id=? OR fora_id=?)"
                    " ORDER BY data_utc DESC LIMIT ?", (t, t, n_jogos)))
    ja = {x[0] for x in db.execute("SELECT DISTINCT jogo_id FROM escalacoes")}
    pares = [x for x in pares if x[1] not in ja]
    print(f"Futebol: escalações de {len(pares)} jogos", flush=True)
    with ThreadPoolExecutor(6) as ex:
        for linhas in ex.map(lambda x: list(linhas_escalacao(*x)), pares):
            db.executemany(f"INSERT OR REPLACE INTO escalacoes VALUES({','.join('?' * 10)})", linhas)
    db.commit()


def coletar_props_passadas(db, desde):
    """Linhas de jogadores de jogos encerrados, só para testar as probabilidades."""
    js = [x[0] for x in db.execute(
        "SELECT id FROM jogos WHERE liga='nba' AND pc IS NOT NULL AND fase='regular-season' AND data_utc>=?"
        " AND id NOT IN (SELECT jogo_id FROM props)", (desde,))]
    print(f"NBA: linhas antigas de {len(js)} jogos", flush=True)
    with ThreadPoolExecutor(6) as ex:
        for linhas in ex.map(baixar_props, js):
            db.executemany(f"INSERT INTO props VALUES({','.join('?' * 10)})",
                           [l + ("historico",) for l in linhas])
    db.commit()


def coletar_futebol(db):
    print("Futebol: calendários", flush=True)
    for liga in LIGAS_ESPN:
        baixar_calendario(db, "soccer", liga, INICIO)
    print("Futebol: média das casas", flush=True)
    linhas = []
    for arq, liga in FD_NOVAS.items():
        linhas += [l for r in ler_csv(f"new/{arq}.csv") if (l := linha_fd(r, liga, None, 0)) and l[2] >= "2024-07-01"]
    for arq, liga in FD_PRINCIPAIS.items():
        for t in ("2425", "2526", "2627"):
            linhas += [l for r in ler_csv(f"mmz4281/{t}/{arq}.csv") if (l := linha_fd(r, liga, t, 0))]
    linhas = [l for l in linhas if l[6] is not None]
    db.execute("DELETE FROM fd_jogos WHERE futuro=1")
    futuros = [l for r in ler_csv("fixtures.csv") if r.get("Div") in FD_PRINCIPAIS
               and (l := linha_fd(r, FD_PRINCIPAIS[r["Div"]], None, 1))]
    paises = {"Norway": "nor.1", "Sweden": "swe.1", "Denmark": "den.1", "Finland": "fin.1", "Romania": "rou.1", "USA": "usa.1",
              "Austria": "aut.1", "Brazil": "bra.1"}
    futuros += [l for r in ler_csv("new_league_fixtures.csv") if r.get("Country") in paises
                and (l := linha_fd(r, paises[r["Country"]], None, 1))]
    marca = f"VALUES({','.join('?' * 21)})"
    db.executemany(f"INSERT OR IGNORE INTO fd_jogos {marca}", futuros)
    db.executemany(f"INSERT OR REPLACE INTO fd_jogos {marca}", linhas)
    db.commit()
    print(f"  {len(linhas)} jogos com resultado, {len(futuros)} futuros", flush=True)
    quando = agora()
    pares = [(liga, j) for liga in LIGAS_ESPN for (j,) in proximos(db, liga)]
    with ThreadPoolExecutor(8) as ex:
        for linhas in ex.map(lambda x: baixar_odds("soccer", *x, quando), pares):
            db.executemany(INSERIR_ODDS, linhas)
    db.commit()
    coletar_escalacoes(db)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    alvo = sys.argv[1] if len(sys.argv) > 1 else "tudo"
    with sqlite3.connect(BANCO) as db:
        db.executescript(ESQUEMA)
        if alvo in ("tudo", "futebol"):
            coletar_futebol(db)
        if alvo in ("tudo", "nba"):
            coletar_nba(db)
        enxugar(db)
        if alvo == "teste":
            coletar_props_passadas(db, "2026-11-10")
        for t in ("jogos", "jogador_jogo", "lesoes", "odds_jogo", "props", "escalacoes", "fd_jogos"):
            print(t, db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
