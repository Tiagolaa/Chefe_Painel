"""Monta a pasta site/ com o que vai para a internet: só a página e o horário da versão."""
import json
import os
import re
import shutil
import subprocess
import sys

from fonte import PASTA
from odds_api import ler_chave

SITE = PASTA / "site"


def main():
    subprocess.run([sys.executable, str(PASTA / "painel.py")], cwd=PASTA, check=True, env={**os.environ, "PAINEL_PUBLICO": "1"})
    html = (PASTA / "painel.html").read_text(encoding="utf8")
    chave = ler_chave()
    if chave and chave in html:
        sys.exit("A chave apareceu na página. Parei sem publicar.")
    if '"publico": true' not in html:
        sys.exit("A página não saiu na versão de internet. Parei sem publicar.")
    shutil.rmtree(SITE, ignore_errors=True)
    SITE.mkdir()
    (SITE / "index.html").write_text(html, encoding="utf8")
    gerado = re.search(r'"gerado": "([^"]+)"', html)[1]
    (SITE / "versao.json").write_text(json.dumps({"gerado": gerado}), encoding="utf8")
    print("site pronto:", gerado)


if __name__ == "__main__":
    main()
