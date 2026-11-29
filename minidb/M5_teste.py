#rodar py -m pytest M5_teste.py -v
import operator, random, pytest
from M5 import ArvoreBMaisM5
from Main import MAX_UINT32, MiniDB

OPS = {"=": operator.eq, "!=": operator.ne, "<>": operator.ne, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
rid = lambda k: (k + 1, k % 7)
BASE = list(range(10, 110, 10))


def arv(pasta, chaves=(), mc=3):
    t = ArvoreBMaisM5(str(pasta / "a.idx"), max_chaves=mc)
    for k in chaves: t.inserir(k, *rid(k))
    return t


def valida(t, m):
#Invariantes da B+ e conteúdo (chaves e RIDs) igual ao do modelo m. Devolve (folhas, altura)
    dfs, prof = [], set()
    def visita(p, d, lo, hi, raiz):
        n = t._le(p); ch = list(n.chaves)
        assert ch == sorted(set(ch)) and len(ch) <= t.max_chaves
        assert all((lo is None or c >= lo) and (hi is None or c < hi) for c in ch)      # separadores válidos
        if n.eh_folha:
            prof.add(d); dfs.append(n)
            assert len(n.registros) == len(ch) and (raiz or len(ch) >= t.min_chaves_folha); return
        assert len(n.filhos) == len(ch) + 1 and len(ch) >= (1 if raiz else t.min_chaves_interno)
        lim = [lo] + ch + [hi]
        for i, f in enumerate(n.filhos): visita(f, d + 1, lim[i], lim[i + 1], False)
    visita(t.raiz, 0, None, None, True)
    assert prof == {t.altura() - 1} and t._get_raiz() == t.raiz
    assert {c: tuple(r) for f in dfs for c, r in zip(f.chaves, f.registros)} == m
    assert [c for c, _ in t.buscar_intervalo(0, MAX_UINT32)] == sorted(m)
    return [f.chaves for f in dfs], t.altura()


# (chaves inseridas, remoções, folhas esperadas, altura). Resultado exato só onde o algoritmo não tem escolha;
# com os dois irmãos no mínimo, fundir com qualquer lado é válido (esperado=None: só invariantes, nº de folhas e altura).
CASOS = [
    ([10, 20, 30, 40, 25], [30], [[10, 20], [25, 40]], 2),                              # redistribuição (só há irmão esquerdo)
    ([10, 20, 30, 40, 50], [10], [[20, 30], [40, 50]], 2),                              # redistribuição (só há irmão direito)
    (range(10, 70, 10), [30], None, 2),                                                 # fusão: irmãos no mínimo, qualquer lado
    (range(10, 70, 10), [10], [[20, 30, 40], [50, 60]], 2),                             # fusão (só há irmão direito)
    ([10, 20, 30, 40], [30], [[10, 20, 40]], 1),                                        # raiz colapsa
    (BASE, [100], [[10, 20], [30, 40], [50, 60], [70, 80, 90]], 3),                     # rotação de nós internos (esq.)
    (range(10, 130, 10), [10, 20, 30], [[40, 50, 60], [70, 80], [90, 100], [110, 120]], 3),  # rotação (dir.)
    (BASE, [10, 20, 30], [[40, 50, 60], [70, 80], [90, 100]], 2)]                       # fusão interna: altura diminui


@pytest.mark.parametrize("ins,rem,esperado,altura", CASOS)
def test_remocao_cenarios(tmp_path, ins, rem, esperado, altura):
    t = arv(tmp_path, ins); m = {k: rid(k) for k in ins}
    for k in rem: assert t.remover(k) is True; del m[k]; folhas, h = valida(t, m)
    assert h == altura and (folhas == esperado if esperado else len(folhas) == 2)


@pytest.mark.parametrize("seed,mc", [(s, m) for m in (3, 4, 5) for s in range(6)])
def test_aleatorio_contra_modelo(tmp_path, seed, mc):
    rng, t, m, hmax = random.Random(seed), arv(tmp_path, mc=mc), {}, 1
    for i in range(270):                                                                # 70 inserções, depois mistura
        k, d, op = rng.randint(0, 150), rng.randint(0, 150), "ins" if i < 70 else rng.choice(["ins", "rem", "rem", "rid", "chave"])
        if op == "ins" and k not in m: m[k] = rid(k); t.inserir(k, *rid(k))
        elif op == "rem": assert t.remover(k) is (k in m); m.pop(k, None)
        elif op == "rid" and k in m: assert t.atualizar(k, nova_pagina=7, novo_slot=1); m[k] = (7, 1)
        elif op == "chave" and k in m:
            if d in m and d != k:
                with pytest.raises(ValueError): t.atualizar(k, nova_chave=d)           # destino ocupado: nada muda
            else: assert t.atualizar(k, nova_chave=d); m[d] = m.pop(k)
        hmax = max(hmax, valida(t, m)[1])
    for k in rng.sample(sorted(m), len(m)): assert t.remover(k) is True; del m[k]; valida(t, m)   # esvaziar
    assert t.altura() == 1 and (mc != 3 or hmax >= 3)                                   # chegou a ter nós internos

@pytest.fixture
def db(tmp_path):
    d = MiniDB(str(tmp_path / "b"), max_chaves=3); d.executar("CREATE TABLE t (id INT, nome CHAR(12), nota FLOAT)")
    [d.executar(f"INSERT INTO t VALUES ({i}, 'n{i}', {i / 10})") for i in BASE]; return d


def consistente(db):# dados e índice contam a mesma história (mesmas chaves e RIDs) e a árvore é válida
    t = db.tabelas["t"]; ind = {c: tuple(r) for c, r in t.indice.buscar_intervalo(0, MAX_UINT32)}
    assert ind == {r["id"]: tuple(p) for p, r in t.varrer()}; valida(t.indice, ind)


def ids(db): return [l["id"] for l in db.executar("SELECT id FROM t WHERE id >= 0")[1]]    # via índice (ordem da árvore)


@pytest.mark.parametrize("c,op,v", [("id", o, v) for o in OPS for v in (0, 35, 100, 1000)] + [("nota", o, 5.5) for o in OPS])
def test_e2e_update_e_delete_por_filtro(db, c, op, v):
    alvo = [i for i in BASE if OPS[op](i if c == "id" else i / 10, v)]                  # modelo em Python puro
    assert int(db.executar(f"UPDATE t SET nome = 'x' WHERE {c} {op} {v}").split()[0]) == len(alvo)
    assert {l["id"]: l["nome"] for l in db.executar("SELECT * FROM t")[1]} == {i: "x" if i in alvo else f"n{i}" for i in BASE}
    assert int(db.executar(f"DELETE FROM t WHERE {c} {op} {v}").split()[0]) == len(alvo)
    assert ids(db) == [i for i in BASE if i not in alvo]; consistente(db)


PK = {"sem": "", "nova": "id = 99", "duplicada": "id = 40", "negativa": "id = -1", "fora do INT": "id = 3000000000"}
RESTO = {"sem": "", "válida": "nome = 'x'", "tipo errado": "nota = 'abc'", "coluna inexistente": "zz = 1"}


@pytest.mark.parametrize("pk,resto", [(p, r) for p in PK for r in RESTO if p != "sem" or r != "sem"])
def test_e2e_update_de_uma_linha_combinando_chave_e_outras_colunas(db, pk, resto):
    sets = ", ".join(x for x in (PK[pk], RESTO[resto]) if x)
    try: db.executar(f"UPDATE t SET {sets} WHERE id = 30"); ok = True
    except Exception: ok = False                                                        # qualquer erro = comando rejeitado
    esperado = {i: (f"n{i}", i / 10) for i in BASE}
    if ok: del esperado[30]; esperado[99 if pk == "nova" else 30] = ("x" if resto == "válida" else "n30", 3.0)
    assert {l["id"]: (l["nome"], l["nota"]) for l in db.executar("SELECT * FROM t")[1]} == esperado   # aplicou tudo ou nada
    consistente(db)                                                                     # índice e dados nunca divergem


def test_e2e_update_de_varias_linhas_na_chave_mantem_consistencia(db):
    try: db.executar("UPDATE t SET id = 500 WHERE id >= 90")                            # colide a partir da 2ª linha
    except ValueError: pass
    consistente(db)


def test_e2e_chave_reuso_de_slot_e_persistencia(db):
    db.executar("UPDATE t SET id = 99, nome = 'Carlos' WHERE id = 30")                  # troca de PK reposiciona no índice
    assert db.executar("SELECT * FROM t WHERE id = 30")[1] == [] and ids(db) == [10, 20, 40, 50, 60, 70, 80, 90, 99, 100]
    db.executar("DELETE FROM t WHERE id < 40"); db.executar("INSERT INTO t VALUES (25, 'novo', 2.5)")   # reaproveita slot livre
    assert db.executar("SELECT * FROM t WHERE id = 20")[1] == [] and ids(db)[0] == 25    # sem ponteiro velho
    consistente(db); db.fechar(); db2 = MiniDB(db.pasta, max_chaves=3)                  # durabilidade: reabre do disco
    assert ids(db2) == [25, 40, 50, 60, 70, 80, 90, 99, 100]; consistente(db2)
    assert db2.executar("DELETE FROM t").startswith("9") and ids(db2) == []; consistente(db2); db2.fechar()


@pytest.mark.parametrize("seed", range(6))
def test_e2e_sequencia_aleatoria_contra_modelo(tmp_path, seed):
    rng, db, m = random.Random(seed), MiniDB(str(tmp_path / "b"), max_chaves=3), {}
    db.executar("CREATE TABLE t (id INT, nome CHAR(12), nota FLOAT)")
    for i in range(200):
        k, v, o, op = rng.randint(0, 80), rng.randint(0, 80), rng.choice(list(OPS)), "ins" if i < 50 else rng.choice(["ins", "del", "upd", "pk"])
        if op == "ins" and k not in m: db.executar(f"INSERT INTO t VALUES ({k}, 'n{k}', {k / 2})"); m[k] = (f"n{k}", k / 2)
        elif op == "del": db.executar(f"DELETE FROM t WHERE id {o} {v}"); m = {x: y for x, y in m.items() if not OPS[o](x, v)}
        elif op == "upd": db.executar(f"UPDATE t SET nota = {k} WHERE id {o} {v}"); m = {x: (y[0], float(k) if OPS[o](x, v) else y[1]) for x, y in m.items()}
        elif op == "pk" and k in m and v not in m: db.executar(f"UPDATE t SET id = {v} WHERE id = {k}"); m[v] = m.pop(k)
        assert [(l["id"], l["nome"], l["nota"]) for l in db.executar("SELECT * FROM t WHERE id >= 0")[1]] == [(x, *y) for x, y in sorted(m.items())]
        consistente(db)
    db.fechar(); db = MiniDB(db.pasta, max_chaves=3); assert ids(db) == sorted(m); consistente(db); db.fechar()   # após reabrir