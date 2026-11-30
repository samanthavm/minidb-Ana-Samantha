import json
import operator
import os
import struct

from M1 import Pager, TAMANHO_PAGINA, TAMANHO_CABECALHO
from M2 import Cache
from M5 import ArvoreBMaisM5, SQLParserM5, tokenize_m5

MAX_UINT32 = (2 ** 32) - 1
MAX_INT32 = (2 ** 31) - 1                # maior valor que cabe numa coluna INT (struct 'i')

OPS = {
    '=': operator.eq,
    '!=': operator.ne,
    '<>': operator.ne,
    '<': operator.lt,
    '<=': operator.le,
    '>': operator.gt,
    '>=': operator.ge,
}


class Tabela:
    """Liga o armazenamento em páginas (M1 + M2) ao índice Árvore B+ (M3 + M5)."""

    def __init__(self, pasta, nome, colunas, max_chaves=3, capacidade_cache=16):
        self.nome = nome
        self.colunas = colunas                  # [(nome, tipo, tamanho), ...]
        self.nomes_colunas = [c[0] for c in colunas]
        self.col_pk = colunas[0][0]             # 1.ª coluna (INT) é a chave do índice

        self.fmt = self._montar_formato(colunas)
        self.tam_reg = struct.calcsize(self.fmt)
        self.max_slots = (TAMANHO_PAGINA - TAMANHO_CABECALHO) // self.tam_reg

        caminho_dados = os.path.join(pasta, f"{nome}.db")
        caminho_indice = os.path.join(pasta, f"{nome}.idx")

        self.pager = Pager(caminho_dados)
        self.cache = Cache(self.pager, capacidade_cache)
        self.indice = ArvoreBMaisM5(caminho_indice, max_chaves=max_chaves, capacidade_cache=capacidade_cache)

    @staticmethod
    def _montar_formato(colunas):
        fmt = ">B"  # 1 byte: 1 = ativo, 0 = apagado
        for _, tipo, tam in colunas:
            if tipo == "INT":
                fmt += "i"
            elif tipo == "FLOAT":
                fmt += "d"
            elif tipo == "CHAR":
                if not tam or tam <= 0:
                    raise ValueError("CHAR precisa de tamanho positivo, ex.: CHAR(20)")
                fmt += f"{tam}s"
            else:
                raise ValueError(f"Tipo não suportado: {tipo}. Usa INT, FLOAT ou CHAR(n).")
        return fmt

    def serializar(self, valores, ativo=1) -> bytes:
        convertidos = []
        for (_, tipo, tam), val in zip(self.colunas, valores):
            if tipo == "INT":
                convertidos.append(int(val))
            elif tipo == "FLOAT":
                convertidos.append(float(val))
            elif tipo == "CHAR":
                convertidos.append(str(val).encode("utf-8")[:tam].ljust(tam, b"\x00"))
        return struct.pack(self.fmt, ativo, *convertidos)

    def desserializar(self, raw: bytes):
        itens = struct.unpack(self.fmt, raw)
        ativo = itens[0]
        reg = {}
        for (nome, tipo, _), val in zip(self.colunas, itens[1:]):
            if tipo == "CHAR":
                val = val.rstrip(b"\x00").decode("utf-8")
            reg[nome] = val
        return ativo, reg

    def inserir_registro(self, valores) -> tuple[int, int]:
        dados = self.serializar(valores, ativo=1)

        # Procura slot livre ou apagado nas páginas de dados existentes
        for pg in range(1, self.pager.n_paginas):
            frame = self.cache.fixa(pg)
            sujou = False
            try:
                n_slots = struct.unpack_from(">H", frame, 0)[0]
                for sl in range(n_slots):
                    off = TAMANHO_CABECALHO + sl * self.tam_reg
                    if frame[off] == 0:
                        frame[off: off + self.tam_reg] = dados
                        sujou = True
                        return (pg, sl)
                if n_slots < self.max_slots:
                    off = TAMANHO_CABECALHO + n_slots * self.tam_reg
                    frame[off: off + self.tam_reg] = dados
                    struct.pack_into(">H", frame, 0, n_slots + 1)
                    sujou = True
                    return (pg, n_slots)
            finally:
                self.cache.solta(pg, sujou=sujou)

        # Sem espaço: aloca uma nova página de dados
        pg = self.pager.aloca()
        frame = self.cache.fixa(pg)
        try:
            struct.pack_into(">HII6x", frame, 0, 1, self.tam_reg, pg)
            frame[TAMANHO_CABECALHO: TAMANHO_CABECALHO + self.tam_reg] = dados
        finally:
            self.cache.solta(pg, sujou=True)
        return (pg, 0)

    def ler_registro(self, pg: int, sl: int):
        frame = self.cache.fixa(pg)
        try:
            off = TAMANHO_CABECALHO + sl * self.tam_reg
            ativo, reg = self.desserializar(bytes(frame[off: off + self.tam_reg]))
        finally:
            self.cache.solta(pg)
        return reg if ativo else None

    def escrever_registro(self, pg: int, sl: int, valores) -> None:
        dados = self.serializar(valores, ativo=1)
        frame = self.cache.fixa(pg)
        try:
            off = TAMANHO_CABECALHO + sl * self.tam_reg
            frame[off: off + self.tam_reg] = dados
        finally:
            self.cache.solta(pg, sujou=True)

    def escrever_bytes(self, pg: int, sl: int, dados: bytes) -> None:
        frame = self.cache.fixa(pg)
        try:
            off = TAMANHO_CABECALHO + sl * self.tam_reg
            frame[off: off + self.tam_reg] = dados
        finally:
            self.cache.solta(pg, sujou=True)

    def apagar_registro(self, pg: int, sl: int) -> None:
        frame = self.cache.fixa(pg)
        try:
            off = TAMANHO_CABECALHO + sl * self.tam_reg
            frame[off] = 0  # marca slot como apagado
        finally:
            self.cache.solta(pg, sujou=True)

    def varrer(self):
        """Percorre todas as páginas de dados via Cache, devolvendo ((pg, sl), reg)."""
        resultado = []
        for pg in range(1, self.pager.n_paginas):
            frame = self.cache.fixa(pg)
            try:
                n_slots = struct.unpack_from(">H", frame, 0)[0]
                for sl in range(n_slots):
                    off = TAMANHO_CABECALHO + sl * self.tam_reg
                    ativo, reg = self.desserializar(bytes(frame[off: off + self.tam_reg]))
                    if ativo:
                        resultado.append(((pg, sl), reg))
            finally:
                self.cache.solta(pg)
        return resultado

    def fechar(self) -> None:
        self.cache.descarrega()
        self.pager.close()
        self.indice.fechar()


class MiniDB:
    """Executor SQL principal do SGBD."""

    def __init__(self, pasta="banco", max_chaves=3):
        self.pasta = pasta
        self.max_chaves = max_chaves
        os.makedirs(pasta, exist_ok=True)
        self.caminho_catalogo = os.path.join(pasta, "catalogo.json")
        self.catalogo = self._carregar_catalogo()
        self.tabelas = {}

        for nome, cols in self.catalogo.items():
            self.tabelas[nome] = Tabela(self.pasta, nome, cols, max_chaves=self.max_chaves)

    def _carregar_catalogo(self):
        if os.path.exists(self.caminho_catalogo):
            with open(self.caminho_catalogo, "r", encoding="utf-8") as f:
                dados = json.load(f)
            return {k: [tuple(c) for c in v] for k, v in dados.items()}
        return {}

    def _guardar_catalogo(self):
        with open(self.caminho_catalogo, "w", encoding="utf-8") as f:
            json.dump(self.catalogo, f, indent=2, ensure_ascii=False)

    def _obter_tabela(self, nome) -> Tabela:
        if nome not in self.tabelas:
            raise ValueError(f"Tabela '{nome}' não existe.")
        return self.tabelas[nome]

    def _buscar_rids(self, tabela: Tabela, condicao):
        if condicao is None:
            return [rid for rid, _ in tabela.varrer()]

        col, op, val = condicao
        if col not in tabela.nomes_colunas:
            raise ValueError(f"Coluna '{col}' não existe na tabela '{tabela.nome}'.")
        if op not in OPS:
            raise ValueError(f"Operador não suportado: '{op}'.")

        # Usa o índice B+ sempre que o filtro incide sobre a chave primária inteira
        if col == tabela.col_pk and isinstance(val, int):
            if op == '=':
                rid = tabela.indice.buscar(val)
                return [rid] if rid is not None else []
            if op == '>=':
                return [rid for _, rid in tabela.indice.buscar_intervalo(max(0, val), MAX_UINT32)]
            if op == '>':
                return [rid for _, rid in tabela.indice.buscar_intervalo(max(0, val + 1), MAX_UINT32)]
            if op == '<=':
                return [rid for _, rid in tabela.indice.buscar_intervalo(0, val)] if val >= 0 else []
            if op == '<':
                return [rid for _, rid in tabela.indice.buscar_intervalo(0, val - 1)] if val > 0 else []

        # Caso contrário, faz varredura completa pelos dados no Cache
        return [rid for rid, reg in tabela.varrer() if OPS[op](reg[col], val)]

    def executar(self, sql: str):
        tokens = tokenize_m5(sql)
        if not tokens:
            return None
        cmd = SQLParserM5(tokens).parse()
        tipo = cmd["tipo"]

        if tipo == "CREATE":
            return self._exec_create(cmd)
        if tipo == "INSERT":
            return self._exec_insert(cmd)
        if tipo == "SELECT":
            return self._exec_select(cmd)
        if tipo == "UPDATE":
            return self._exec_update(cmd)
        if tipo == "DELETE":
            return self._exec_delete(cmd)

    def _exec_create(self, cmd):
        nome = cmd["tabela"]
        colunas = cmd["colunas"]
        if nome in self.tabelas:
            raise ValueError(f"Tabela '{nome}' já existe.")
        if not colunas or colunas[0][1] != "INT":
            raise ValueError("A primeira coluna da tabela tem de ser INT (usada como chave no índice B+).")

        self.catalogo[nome] = colunas
        self._guardar_catalogo()
        self.tabelas[nome] = Tabela(self.pasta, nome, colunas, max_chaves=self.max_chaves)
        return f"Tabela '{nome}' criada com sucesso."

    def _exec_insert(self, cmd):
        tabela = self._obter_tabela(cmd["tabela"])
        valores = cmd["valores"]
        if len(valores) != len(tabela.colunas):
            raise ValueError(f"Esperados {len(tabela.colunas)} valores, recebidos {len(valores)}.")

        chave = valores[0]
        if not isinstance(chave, int) or chave < 0:
            raise ValueError("A chave primária (1.ª coluna) deve ser um inteiro >= 0.")
        if tabela.indice.buscar(chave) is not None:
            raise ValueError(f"Chave {chave} já existe na tabela '{tabela.nome}'.")

        pg, sl = tabela.inserir_registro(valores)
        tabela.indice.inserir(chave, pg, sl)
        return f"1 registo inserido em '{tabela.nome}' (página={pg}, slot={sl})."

    def _exec_select(self, cmd):
        tabela = self._obter_tabela(cmd["tabela"])
        colunas_pedidas = tabela.nomes_colunas if cmd["colunas"] == ['*'] else cmd["colunas"]
        for c in colunas_pedidas:
            if c not in tabela.nomes_colunas:
                raise ValueError(f"Coluna '{c}' não existe na tabela '{tabela.nome}'.")

        rids = self._buscar_rids(tabela, cmd["condicao"])
        linhas = []
        for pg, sl in rids:
            reg = tabela.ler_registro(pg, sl)
            if reg is not None:
                linhas.append({c: reg[c] for c in colunas_pedidas})
        return colunas_pedidas, linhas

    def _exec_update(self, cmd):
        tabela = self._obter_tabela(cmd["tabela"])
        alteracoes = cmd["alteracoes"]
        for c in alteracoes:
            if c not in tabela.nomes_colunas:
                raise ValueError(f"Coluna '{c}' não existe na tabela '{tabela.nome}'.")

        #validação 
        plano = []                              # (pg, sl, chave_antiga, chave_nova, bytes_serializados)
        for pg, sl in self._buscar_rids(tabela, cmd["condicao"]):
            reg = tabela.ler_registro(pg, sl)
            if reg is None:
                continue
            novo_reg = dict(reg)
            novo_reg.update(alteracoes)
            chave_antiga, chave_nova = reg[tabela.col_pk], novo_reg[tabela.col_pk]

            if chave_nova != chave_antiga:
                if not isinstance(chave_nova, int) or isinstance(chave_nova, bool) or chave_nova < 0:
                    raise ValueError("A nova chave primária deve ser um inteiro >= 0.")
                if chave_nova > MAX_INT32:
                    raise ValueError(f"A chave {chave_nova} excede o limite do tipo INT ({MAX_INT32}).")
            try:
                dados = tabela.serializar([novo_reg[c] for c in tabela.nomes_colunas])
            except (ValueError, TypeError, struct.error) as e:
                raise ValueError(f"Valor inválido no UPDATE: {e}") from e
            plano.append((pg, sl, chave_antiga, chave_nova, dados))

        mudam = [p for p in plano if p[3] != p[2]]
        antigas = {p[2] for p in mudam}
        novas = [p[3] for p in mudam]
        if len(set(novas)) != len(novas):
            raise ValueError("UPDATE geraria chaves primárias duplicadas.")
        for nova in novas:
            if nova not in antigas and tabela.indice.buscar(nova) is not None:
                raise ValueError(f"Chave {nova} já existe na tabela '{tabela.nome}'.")

        #aplicação depois da validação
        for _, _, antiga, _, _ in mudam:        # remove todas as chaves antigas primeiro
            tabela.indice.remover(antiga)
        for pg, sl, _, nova, _ in mudam:        # o RID (pg, sl) do registo não muda: só a chave
            tabela.indice.inserir(nova, pg, sl)
        for pg, sl, _, _, dados in plano:
            tabela.escrever_bytes(pg, sl, dados)
        return f"{len(plano)} registo(s) atualizado(s) em '{tabela.nome}'."

    def _exec_delete(self, cmd):
        tabela = self._obter_tabela(cmd["tabela"])
        rids = self._buscar_rids(tabela, cmd["condicao"])
        removidos = 0
        for pg, sl in rids:
            reg = tabela.ler_registro(pg, sl)
            if reg is None:
                continue
            tabela.apagar_registro(pg, sl)
            tabela.indice.remover(reg[tabela.col_pk])
            removidos += 1
        return f"{removidos} registo(s) removido(s) de '{tabela.nome}'."

    def info_indice(self, nome):
        tabela = self._obter_tabela(nome)
        idx = tabela.indice
        chaves = [c for c, _ in idx.buscar_intervalo(0, MAX_UINT32)]
        return (
            f"Índice '{nome}' | Altura: {idx.altura()} | Raiz: pág {idx.raiz} | "
            f"Cache (acertos/faltas): {idx.cache.acertos}/{idx.cache.faltas} | "
            f"Chaves ({len(chaves)}): {chaves}"
        )

    def fechar(self):
        for tabela in self.tabelas.values():
            tabela.fechar()


def formatar_tabela(colunas, linhas):
    if not linhas:
        return "(0 registos)"
    larguras = {c: max(len(c), *(len(str(l[c])) for l in linhas)) for c in colunas}
    sep = "+-" + "-+-".join("-" * larguras[c] for c in colunas) + "-+"
    cab = "| " + " | ".join(c.ljust(larguras[c]) for c in colunas) + " |"
    corpo = [
        "| " + " | ".join(str(l[c]).ljust(larguras[c]) for c in colunas) + " |"
        for l in linhas
    ]
    return "\n".join([sep, cab, sep, *corpo, sep])


def rodar_demo(db: MiniDB):
    comandos = [
        "CREATE TABLE alunos (id INT, nome CHAR(20), nota FLOAT)",
        "INSERT INTO alunos VALUES (10, 'Ana', 9.2)",
        "INSERT INTO alunos VALUES (20, 'Bia', 8.5)",
        "INSERT INTO alunos VALUES (30, 'Caio', 7.0)",
        "INSERT INTO alunos VALUES (40, 'Duda', 9.8)",
        "INSERT INTO alunos VALUES (50, 'Eva', 6.5)",
        "INSERT INTO alunos VALUES (60, 'Fabio', 8.0)",
        "INSERT INTO alunos VALUES (70, 'Gabi', 9.0)",
        "SELECT * FROM alunos",
        "SELECT nome, nota FROM alunos WHERE id >= 40",
        "UPDATE alunos SET nota = 10.0 WHERE id = 20",
        "UPDATE alunos SET id = 99, nome = 'Carlos' WHERE id = 30",
        "DELETE FROM alunos WHERE id < 50",
        "SELECT * FROM alunos",
    ]
    for sql in comandos:
        print(f"\n>>> {sql}")
        res = db.executar(sql)
        if isinstance(res, tuple):
            print(formatar_tabela(*res))
        else:
            print(res)
    print("\n" + db.info_indice("alunos"))


def main():
    db = MiniDB(pasta="banco", max_chaves=3)
    print("MiniDB pronto! Comandos especiais: .tabelas | .indice <tabela> | .demo | .sair")
    try:
        while True:
            sql = input("\nminidb> ").strip()
            if not sql:
                continue
            if sql == ".sair":
                break
            if sql == ".tabelas":
                print("Tabelas:", list(db.tabelas.keys()) or "(nenhuma)")
                continue
            if sql.startswith(".indice "):
                nome = sql.split(maxsplit=1)[1].strip()
                try:
                    print(db.info_indice(nome))
                except Exception as e:
                    print("Erro:", e)
                continue
            if sql == ".demo":
                try:
                    rodar_demo(db)
                except Exception as e:
                    print("Erro na demo:", e)
                continue

            try:
                res = db.executar(sql)
                if isinstance(res, tuple):
                    print(formatar_tabela(*res))
                elif res is not None:
                    print(res)
            except Exception as e:
                print("Erro:", e)
    finally:
        db.fechar()
        print("Alterações guardadas em disco. Até logo!")


if __name__ == "__main__":
    main()