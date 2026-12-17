"""Coleta as obras federais do estado de SP na API de dados abertos do ObrasGov.br
e gera os arquivos do mapa em data/.

  data/obras.json        uma linha por obra (só o que o mapa precisa para desenhar)
  data/mun/<ibge>.json   detalhes das obras de cada município (carregado no clique)
  data/meta.json         data da base, totais

Uso: python scripts/coletar.py
"""
import json, os, re, sys, time, unicodedata, urllib.parse, urllib.request
from collections import Counter, defaultdict

from shapely.geometry import shape, Point
from shapely.prepared import prep

API = "https://api-publica.obrasgov.gestao.gov.br/obras"
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(RAIZ, "data")
PADRAO = [(-46.6388, -23.5489), (-46.63331, -23.55052), (-46.6333, -23.5505)]
SIT = {"Cadastrada": "C", "Em execução": "E", "Concluída": "K",
       "Paralisada": "P", "Inacabada": "I", "Cancelada": "X"}


def get(caminho, **params):
    url = f"{API}/{caminho}?" + urllib.parse.urlencode(params)
    for tentativa in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dinheiro-publico-sp"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # a API oscila; espera e tenta de novo
            print(f"  erro {e} em {url}, tentativa {tentativa + 1}", file=sys.stderr)
            time.sleep(5 * (tentativa + 1))
    raise RuntimeError(f"falhou: {url}")


def paginar(caminho, **params):
    pagina, itens = 1, []
    while True:
        j = get(caminho, pagina=pagina, tamanho_da_pagina=200, **params)
        itens += j["data"]
        if pagina % 20 == 0:
            print(f"  {caminho}: página {pagina}/{j['total_pages']}")
        if pagina >= j["total_pages"]:
            return itens
        pagina += 1


HOJE = time.strftime("%Y-%m-%d")


def fonte_de(p):
    """F = federal, E = estadual, M = municipal, O = outra; várias juntas ex. "FM"."""
    f = set()
    for i in p.get("investimentos_previstos") or []:
        n = " ".join(norm(i.get("desc_nome_fonte_recurso")))
        f.add("F" if "FEDER" in n or "UNIAO" in n else "E" if "ESTAD" in n else "M" if "MUNIC" in n else "O")
    return "".join(c for c in "FEMO" if c in f) or "O"


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z ]", " ", s).split()


def num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def main():
    mun = json.load(open(os.path.join(DATA, "municipios.geojson"), encoding="utf-8"))
    poly, centro, nome_ibge, nome = {}, {}, {}, {}
    for f in mun["features"]:
        cod = int(f["properties"]["id"])
        g = shape(f["geometry"])
        if not g.is_valid:
            g = g.buffer(0)
        poly[cod] = prep(g.buffer(0.01))
        p = g.representative_point()
        centro[cod] = (round(p.x, 5), round(p.y, 5))
        nome[cod] = f["properties"]["name"]
        nome_ibge[" ".join(norm(nome[cod]))] = cod

    print("projetos de investimento…")
    projetos = paginar("projeto-investimento", uf_principal="SP")
    print(f"  {len(projetos)} projetos")
    print("geometrias (município de cada obra)…")
    geo = paginar("geometria", sg_uf="SP")
    ibge_de = {}
    for g in geo:
        if g.get("cod_ibge") and int(g["cod_ibge"]) in poly:
            ibge_de.setdefault(g["id_projeto_investimento"], int(g["cod_ibge"]))

    def municipio_pelo_executor(p):
        for org in [x.get("organizacao_executor") for x in p.get("executores") or []] + \
                   [x.get("organizacao_tomador") for x in p.get("tomadores") or []]:
            t = norm(org)
            for i in range(len(t)):  # "MUNICIPIO DE X", "FUNDO MUNICIPAL DE SAUDE DE X"
                if t[i] in ("DE", "DO", "DA") and i > 0:
                    cod = nome_ibge.get(" ".join(t[i + 1:]))
                    if cod:
                        return cod
        return None

    def municipio_pelo_ponto(x, y):
        pt = Point(x, y)
        for cod, pg in poly.items():
            if pg.contains(pt):
                return cod
        return None

    def municipio_no_nome(p):
        # "Creche X - Igarapava - SP", "Reforma ... no Município de Boituva/SP"
        t = p.get("desc_nome") or ""
        for m in re.finditer(r"(?:[-–]\s*|munic[ií]pio de\s+|em\s+)([A-Za-zÀ-ú' ]{3,40}?)\s*(?:[-–/]\s*SP\b|$)", t, re.I):
            cod = nome_ibge.get(" ".join(norm(m.group(1))))
            if cod:
                return cod
        return None

    MUNICIPAL = re.compile(r"^(MUNICIPIO|PREFEITURA|FUNDO MUNICIPAL|CAMARA MUNICIPAL|SERVICO AUTONOMO|SAAE|DAE)")
    obras, detalhes, sem_local = [], defaultdict(list), []
    sem_municipio = 0
    for p in projetos:
        s = SIT.get(p.get("situacao"), "C")
        pin = (p.get("pins") or [{}])[0]
        x, y = num(pin.get("longitude")), num(pin.get("latitude"))
        if (x is None or y is None) and pin.get("pin"):
            m = re.findall(r"-?\d+\.?\d*", pin["pin"])
            if len(m) >= 2:
                x, y = float(m[0]), float(m[1])
        cod_nome = municipio_no_nome(p)
        cod = cod_nome or ibge_de.get(p["id_projeto_investimento"]) or municipio_pelo_executor(p)
        aprox = 0
        if cod is None and x is not None:
            cod = municipio_pelo_ponto(x, y)
        if cod is None:
            sem_municipio += 1
            continue
        # ponto ausente ou fora do município declarado (ex.: obras do FNDE e DNIT
        # com coordenada padrão na Praça da Sé): vai para o centro do município
        valor = sum(num(i.get("vl_investimento_previsto")) or 0 for i in p.get("investimentos_previstos") or [])
        # coordenadas "padrão" usadas quando o órgão não informa o local (centro de SP)
        if x is not None and y is not None and any(abs(x - a) < 2e-4 and abs(y - b) < 2e-4 for a, b in PADRAO):
            x = y = None
        if x is not None and y is not None and not poly[cod].contains(Point(x, y)) and not cod_nome:
            outro = municipio_pelo_ponto(x, y)
            if outro:  # ponto válido em outro município: confia no ponto
                cod = outro
        if x is None or y is None or not poly[cod].contains(Point(x, y)):
            executor = " ".join(norm(((p.get("executores") or [{}])[0].get("organizacao_executor") or "")))
            if not cod_nome and not MUNICIPAL.match(executor):
                # obra de órgão estadual/federal sem local (ex.: DNIT com a coordenada
                # padrão na Praça da Sé): não dá para pôr no mapa nem somar a um município
                sem_local.append({"id": p["id_projeto_investimento"], "s": s, "nome": (p.get("desc_nome") or "").strip(),
                                  "valor": round(valor), "executor": executor})
                continue
            x, y = centro[cod]
            aprox = 1
        fonte = fonte_de(p)
        venc = int(s in "CE" and bool(p.get("dt_final_prevista")) and p["dt_final_prevista"] < HOJE)
        obras.append([round(x, 5), round(y, 5), s, round(valor), cod, aprox, p["id_projeto_investimento"], fonte, venc])
        eixo = (p.get("eixos_tipos") or [{}])[0]
        detalhes[cod].append({
            "id": p["id_projeto_investimento"],
            "s": s,
            "nome": (p.get("desc_nome") or "").strip(),
            "desc": (p.get("desc_projeto") or "").strip()[:400],
            "valor": round(valor),
            "tipo": eixo.get("tipo"),
            "especie": p.get("especie_intervencao"),
            "executor": ((p.get("executores") or [{}])[0].get("organizacao_executor") or ""),
            "repassador": ((p.get("repassadores") or [{}])[0].get("organizacao_repassador") or ""),
            "inicio": p.get("dt_inicial_prevista"),
            "fim": p.get("dt_final_prevista"),
            "cadastro": p.get("dt_cadastro"),
            "aprox": aprox,
            "fonte": fonte,
            "venc": venc,
            "sistema": p.get("sistema_resp"),
            "xy": [round(x, 5), round(y, 5)],
        })

    # % de execução física e motivo da paralisação, só para obras em andamento ou paradas
    alvo = [d for ds in detalhes.values() for d in ds if d["s"] in "EPI"]
    print(f"execução física e histórico de {len(alvo)} obras…")
    for k, d in enumerate(alvo):
        if k % 200 == 0:
            print(f"  {k}/{len(alvo)}")
        try:
            ef = get("execucao-fisica", id_projeto_investimento=d["id"], tamanho_da_pagina=50)["data"]
            ef = [e for e in ef if e.get("percentual_execucao_fisica") is not None]
            if ef:
                ult = max(ef, key=lambda e: e.get("dt_atualizacao_execucao") or "")
                d["fisico"] = round(float(ult["percentual_execucao_fisica"]), 1)
                d["fisico_em"] = ult.get("dt_atualizacao_execucao")
            if d["s"] in "PI":
                h = get("historico-situacao-cancelada-paralisada", id_projeto_investimento=d["id"],
                        tamanho_da_pagina=50)["data"]
                if h:
                    u = max(h, key=lambda e: e.get("data_historico_situacao_investimento") or "")
                    d["motivo"] = (u.get("justificativa_cancelada_paralisada") or "").strip()[:400]
                    d["parada_em"] = u.get("data_historico_situacao_investimento")
        except RuntimeError as e:
            print(e, file=sys.stderr)

    fis = {d["id"]: d.get("fisico") for ds in detalhes.values() for d in ds}
    for o in obras:
        o.append(fis.get(o[6]))  # índice 9

    os.makedirs(os.path.join(DATA, "mun"), exist_ok=True)
    for cod, ds in detalhes.items():
        ds.sort(key=lambda d: ("PIECKX".index(d["s"]), -d["valor"]))
        with open(os.path.join(DATA, "mun", f"{cod}.json"), "w", encoding="utf-8") as f:
            json.dump({"cod": cod, "nome": nome[cod], "obras": ds}, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(DATA, "obras.json"), "w", encoding="utf-8") as f:
        json.dump({"campos": ["lon", "lat", "sit", "valor", "ibge", "aprox", "id", "fonte", "venc", "fisico"], "obras": obras},
                  f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(DATA, "sem_local.json"), "w", encoding="utf-8") as f:
        json.dump(sorted(sem_local, key=lambda d: -d["valor"]), f, ensure_ascii=False, separators=(",", ":"))
    base = get("data-atualizacao").get("data_ultima_atualizacao")
    cont = Counter(o[2] for o in obras)
    meta = {"base": base, "coleta": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total": len(obras), "por_situacao": cont, "sem_municipio": sem_municipio,
            "aproximadas": sum(o[5] for o in obras), "sem_local": len(sem_local),
            "por_fonte": Counter(o[7] for o in obras), "vencidas": sum(o[8] for o in obras)}
    with open(os.path.join(DATA, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
