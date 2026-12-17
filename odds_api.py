"""Odds de várias casas (Pinnacle, Betfair etc.) pela The Odds API, plano grátis.
A chave fica em chave_odds.txt, só neste computador. Sem chave, o painel segue com a DraftKings."""
import json
import os
import re
import sqlite3
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from fonte import PASTA

BASE = "https://api.the-odds-api.com/v4/sports/"
CHAVE = PASTA / "chave_odds.txt"
MODELO_CHAVE = ("# Cole a sua chave da The Odds API na linha de baixo, salve e feche.\n"
                "# Não mande a chave por mensagem para ninguém.\n\n")
LIGAS = {
    "usa.1": "soccer_usa_mls", "por.1": "soccer_portugal_primeira_liga", "nor.1": "soccer_norway_eliteserien",
    "swe.1": "soccer_sweden_allsvenskan", "den.1": "soccer_denmark_superliga", "gre.1": "soccer_greece_super_league",
    "tur.1": "soccer_turkey_super_league", "fra.2": "soccer_france_ligue_two", "aut.1": "soccer_austria_bundesliga",
    "eng.4": "soccer_england_league2", "ita.2": "soccer_italy_serie_b", "esp.2": "soccer_spain_segunda_division",
    "eng.2": "soccer_efl_champ", "eng.3": "soccer_england_league1", "ger.2": "soccer_germany_bundesliga2",
    "ned.1": "soccer_netherlands_eredivisie", "bel.1": "soccer_belgium_first_div", "sco.1": "soccer_spl",
    "bra.1": "soccer_brazil_campeonato", "bra.2": "soccer_brazil_serie_b",
}
CUSTO = 2             # resultado + total de gols, uma região
POR_DIA = 16          # 500 créditos por mês
RESERVA = 10
ESQUEMA = """
CREATE TABLE IF NOT EXISTS odds_api(
  jogo_id TEXT, casa_aposta TEXT, mercado TEXT, lado TEXT, linha REAL, odd REAL, coletado_em TEXT,
  PRIMARY KEY(jogo_id, casa_aposta, mercado, lado));
CREATE TABLE IF NOT EXISTS uso_api(liga TEXT, quando TEXT, creditos INT, restantes INT);
"""
F = "%Y-%m-%dT%H:%MZ"


class ErroChave(Exception):
    pass


def ler_chave():
    if "ODDS_API_KEY" in os.environ:         # no GitHub a chave vem do cofre, não de um arquivo
        return os.environ["ODDS_API_KEY"].strip() or None
    if not CHAVE.exists():
        CHAVE.write_text(MODELO_CHAVE, encoding="utf8")
        return None
    for l in CHAVE.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        l = l.strip()
        if l and not l.startswith("#"):
            if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", l):
                raise ErroChave("o texto em chave_odds.txt não parece uma chave")
            return l
    return None


def pedir(base, esporte, chave, ini, fim):
    """(jogos, créditos restantes). A chave vai no cabeçalho e nunca entra em mensagem de erro."""
    q = urllib.parse.urlencode({"regions": "eu", "markets": "h2h,totals", "oddsFormat": "decimal",
                                "commenceTimeFrom": ini, "commenceTimeTo": fim})
    pedido = urllib.request.Request(f"{base}{esporte}/odds/?{q}", headers={"x-api-key": chave, "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            resta = r.headers.get("x-requests-remaining")
            return json.loads(r.read()), int(float(resta)) if resta else None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ErroChave("a chave foi recusada ou os créditos do mês acabaram") from None
        raise OSError(f"resposta {e.code}") from None


# ---------- ligar os jogos das duas fontes ----------
FORA = {"fc", "cf", "sc", "sk", "ac", "afc", "fk", "if", "bk", "as", "cd", "ud", "sd", "us", "ss", "de", "do", "da", "the", "1907"}


def limpar(nome):
    n = nome.lower().translate(str.maketrans({"ı": "i", "ø": "o", "ß": "ss", "æ": "ae", "ł": "l"}))
    n = "".join(c for c in unicodedata.normalize("NFKD", n) if not unicodedata.combining(c))
    p = [x for x in re.sub(r"[^a-z0-9 ]", " ", n).split()]
    return [x for x in p if x not in FORA] or p


def parecido(a, b):
    a, b = limpar(a), limpar(b)
    menor, maior = sorted((set(a), set(b)), key=len)
    if menor <= maior:
        return 1.0
    comum = len(menor & maior) / len(menor)
    return max(SequenceMatcher(None, " ".join(a), " ".join(b)).ratio(), .9 * comum)


def achar(evento, jogos):
    """Jogo do banco igual ao evento, ou None se houver dúvida."""
    t = datetime.fromisoformat(evento["commence_time"].replace("Z", "+00:00"))
    notas = []
    for j in jogos:
        if abs((datetime.fromisoformat(j["data_utc"].replace("Z", "+00:00")) - t).total_seconds()) > 3 * 3600:
            continue
        c, f = parecido(j["casa"], evento["home_team"]), parecido(j["fora"], evento["away_team"])
        if min(c, f) >= .5 and c + f >= 1.3:
            notas.append((c + f, j))
    notas.sort(key=lambda x: -x[0])
    if not notas or (len(notas) > 1 and notas[0][0] - notas[1][0] < .2):
        return None
    return notas[0][1]


def linhas(jogo_id, evento, quando):
    for b in evento.get("bookmakers", []):
        for m in b.get("markets", []):
            for o in m.get("outcomes", []):
                if m["key"] == "h2h":
                    lado = {evento["home_team"]: "casa", evento["away_team"]: "fora", "Draw": "empate"}.get(o["name"])
                    merc, linha = "vencedor", None
                elif m["key"] == "totals" and o.get("point") == 2.5:
                    lado, merc, linha = {"Over": "mais", "Under": "menos"}.get(o["name"]), "total", 2.5
                else:
                    continue
                if lado and o.get("price", 0) > 1:
                    yield (jogo_id, b["title"], merc, lado, linha, float(o["price"]), quando)


def coletar(db, base=BASE):
    """Busca as ligas com jogo nas próximas 48 horas, sem passar do limite diário. Devolve uma frase de situação."""
    db.executescript(ESQUEMA)
    chave = ler_chave()
    if not chave:
        return "The Odds API: sem chave em chave_odds.txt, seguindo só com a DraftKings"
    agora = datetime.now(timezone.utc)
    gasto = db.execute("SELECT COALESCE(SUM(creditos),0) FROM uso_api WHERE quando>=?", (agora.strftime("%Y-%m-%dT00:00Z"),)).fetchone()[0]
    fila = []
    for liga in LIGAS:
        if not db.execute("SELECT 1 FROM jogos WHERE liga=? AND estado='pre' AND data_utc BETWEEN ? AND ?",
                          (liga, agora.strftime(F), (agora + timedelta(hours=48)).strftime(F))).fetchone():
            continue
        ult = db.execute("SELECT MAX(quando) FROM uso_api WHERE liga=?", (liga,)).fetchone()[0] or ""
        if ult <= (agora - timedelta(hours=6)).strftime(F):
            fila.append((ult, liga))
    ligados = vistos = 0
    resta = None
    for _, liga in sorted(fila):
        if gasto + CUSTO > POR_DIA or (resta is not None and resta < RESERVA):
            break
        fim = agora + timedelta(days=4)
        eventos, resta = pedir(base, LIGAS[liga], chave, agora.strftime("%Y-%m-%dT%H:%M:%SZ"), fim.strftime("%Y-%m-%dT%H:%M:%SZ"))
        custo = CUSTO if eventos else 0        # resposta vazia não gasta crédito
        gasto += custo
        db.execute("INSERT INTO uso_api VALUES(?,?,?,?)", (liga, agora.strftime(F), custo, resta))
        jogos = db.execute("SELECT id, casa, fora, data_utc FROM jogos WHERE liga=? AND estado='pre'", (liga,)).fetchall()
        for ev in eventos:
            vistos += 1
            if j := achar(ev, jogos):
                ligados += 1
                db.execute("DELETE FROM odds_api WHERE jogo_id=?", (j["id"],))
                db.executemany("INSERT OR REPLACE INTO odds_api VALUES(?,?,?,?,?,?,?)", linhas(j["id"], ev, agora.strftime(F)))
            else:
                print("  sem par:", ev["home_team"], "x", ev["away_team"])
        db.commit()
    return f"The Odds API: {ligados} de {vistos} jogos ligados, {gasto} créditos usados hoje" + (f", {resta} restantes no mês" if resta is not None else "")


def casas_do_jogo(db, jogo_id):
    """{casa: {(mercado, lado): {'odd', 'linha'}}} das últimas 30 horas."""
    lim = (datetime.now(timezone.utc) - timedelta(hours=30)).strftime(F)
    saida = defaultdict(dict)
    for x in db.execute("SELECT * FROM odds_api WHERE jogo_id=? AND coletado_em>=?", (jogo_id, lim)):
        saida[x["casa_aposta"]][(x["mercado"], x["lado"])] = {"odd": x["odd"], "linha": x["linha"]}
    return saida


def tem_chave():
    try:
        return bool(ler_chave())
    except ErroChave:
        return False


def situacao(db):
    r = db.execute("SELECT quando, restantes FROM uso_api ORDER BY quando DESC, rowid DESC LIMIT 1").fetchone()
    return {"chave": tem_chave(),
            "ultima": r["quando"] if r else None, "restantes": r["restantes"] if r else None}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    db = sqlite3.connect(PASTA / "jogos.db")
    db.row_factory = sqlite3.Row
    try:
        print(coletar(db))
    except (ErroChave, OSError, ValueError, KeyError) as e:     # nunca derruba a atualização
        print(f"The Odds API: {e}. Seguindo só com a DraftKings")
