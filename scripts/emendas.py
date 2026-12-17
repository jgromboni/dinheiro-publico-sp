"""Emendas parlamentares destinadas a municípios de SP (Portal da Transparência, CGU).

Baixa o arquivo único de emendas, filtra SP e gera data/emendas.json:
  {ibge: {"pago": R$, "empenhado": R$, "autores": [[nome, pago, empenhado], ...]}}

Uso: python scripts/emendas.py
"""
import csv, io, json, os, re, sys, unicodedata, urllib.request, zipfile
from collections import defaultdict

URL = "https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares/UNICO"
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(RAIZ, "data")


def chave(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def valor(s):
    s = (s or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 dinheiro-publico-sp"})
    with urllib.request.urlopen(req, timeout=600) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    nomes = z.namelist()
    print("arquivos:", nomes)
    for n in nomes:
        with z.open(n) as f:
            print(n, z.getinfo(n).file_size, f.readline().decode("latin-1").strip())
    nome = "EmendasParlamentares.csv" if "EmendasParlamentares.csv" in nomes else nomes[0]
    with z.open(nome) as f:
        texto = io.TextIOWrapper(f, encoding="latin-1", newline="")
        leitor = csv.reader(texto, delimiter=";")
        cab = next(leitor)
        k = [chave(c) for c in cab]
        print("colunas:", cab)

        def col(*palavras, evita=()):
            for i, c in enumerate(k):
                if all(p in c for p in palavras) and not any(e in c for e in evita):
                    return i
            sys.exit(f"coluna não encontrada: {palavras}")

        i_uf = col("uf", evita=("codigo",))
        i_ibge = col("municipio", "ibge")
        i_autor = col("nome", "autor")
        i_emp = col("valor", "empenhado")
        i_pago = col("valor", "pago", evita=("restos",))
        i_rp = col("restos", "pagos")
        i_ano = col("ano")
        por_mun = defaultdict(lambda: {"pago": 0.0, "empenhado": 0.0, "autores": defaultdict(lambda: [0.0, 0.0])})
        anos = set()
        for linha in leitor:
            if len(linha) < len(cab) or linha[i_uf].strip().upper() not in ("SP", "SAO PAULO", "SÃO PAULO"):
                continue
            cod = re.sub(r"\D", "", linha[i_ibge])
            if len(cod) != 7:
                continue
            pago = valor(linha[i_pago]) + valor(linha[i_rp])
            emp = valor(linha[i_emp])
            m = por_mun[cod]
            m["pago"] += pago
            m["empenhado"] += emp
            a = m["autores"][linha[i_autor].strip().title()]
            a[0] += pago
            a[1] += emp
            anos.add(linha[i_ano].strip())

    saida = {}
    for cod, m in por_mun.items():
        autores = sorted(([n, round(p), round(e)] for n, (p, e) in m["autores"].items() if p or e), key=lambda a: -a[1])
        saida[cod] = {"pago": round(m["pago"]), "empenhado": round(m["empenhado"]), "autores": autores[:15],
                      "n_autores": len(autores)}
    with open(os.path.join(DATA, "emendas.json"), "w", encoding="utf-8") as f:
        json.dump({"anos": sorted(anos), "municipios": saida}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(saida)} municípios, anos {min(anos)}–{max(anos)}, "
          f"R$ {sum(m['pago'] for m in saida.values()) / 1e9:.1f} bi pagos")


if __name__ == "__main__":
    main()
