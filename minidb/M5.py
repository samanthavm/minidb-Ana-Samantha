import re
from bisect import bisect_left

from M3 import ArvoreBMais, No, MAX_CHAVES
from M4 import SQLParser


# ---------------- ÁRVORE B+ (REMOÇÃO E ATUALIZAÇÃO) ----------------

class ArvoreBMaisM5(ArvoreBMais):
    """Extensão da Árvore B+ (M3) com remoção (redistribuição/fusão) e atualização."""

    def __init__(self, caminho_indice, max_chaves=MAX_CHAVES, capacidade_cache=16):
        super().__init__(caminho_indice, max_chaves, capacidade_cache)
        self.min_chaves_folha = (self.max_chaves + 1) // 2
        self.min_chaves_interno = self.max_chaves // 2

    def _atualizar_separador(self, caminho, chave_antiga, chave_nova) -> None:
        """Atualiza num ancestral um separador que era igual à chave removida."""
        for anc in reversed(caminho):
            j = bisect_left(anc.chaves, chave_antiga)
            if j < len(anc.chaves) and anc.chaves[j] == chave_antiga:
                anc.chaves[j] = chave_nova
                self._grava(anc)
                return

    def remover(self, chave) -> bool:
        """Remove a chave do índice, aplicando redistribuição ou fusão em caso de underflow."""
        folha, caminho = self._descer(chave)
        i = bisect_left(folha.chaves, chave)
        if i >= len(folha.chaves) or folha.chaves[i] != chave:
            return False

        folha.chaves.pop(i)
        folha.registros.pop(i)

        # Caso 1: a folha é a própria raiz
        if not caminho:
            self._grava(folha)
            return True

        # Caso 2: sem underflow na folha
        if len(folha.chaves) >= self.min_chaves_folha:
            self._grava(folha)
            if i == 0:
                self._atualizar_separador(caminho, chave, folha.chaves[0])
            return True

        # Caso 3: underflow -> redistribui ou funde subindo pelo caminho
        self._corrigir_underflow(folha, caminho, chave_removida=chave)
        return True

    def _corrigir_underflow(self, no: No, caminho, chave_removida=None) -> None:
        while caminho:
            pai = caminho.pop()
            idx = pai.filhos.index(no.pagina)
            min_chaves = self.min_chaves_folha if no.eh_folha else self.min_chaves_interno

            # 1. Tenta REDISTRIBUIÇÃO com o irmão esquerdo
            irmao_esq = self._le(pai.filhos[idx - 1]) if idx > 0 else None
            if irmao_esq is not None and len(irmao_esq.chaves) > min_chaves:
                if no.eh_folha:
                    no.chaves.insert(0, irmao_esq.chaves.pop())
                    no.registros.insert(0, irmao_esq.registros.pop())
                    pai.chaves[idx - 1] = no.chaves[0]
                else:
                    no.chaves.insert(0, pai.chaves[idx - 1])
                    pai.chaves[idx - 1] = irmao_esq.chaves.pop()
                    no.filhos.insert(0, irmao_esq.filhos.pop())
                self._grava(irmao_esq)
                self._grava(no)
                self._grava(pai)
                return

            # 2. Tenta REDISTRIBUIÇÃO com o irmão direito
            irmao_dir = self._le(pai.filhos[idx + 1]) if idx < len(pai.filhos) - 1 else None
            if irmao_dir is not None and len(irmao_dir.chaves) > min_chaves:
                if no.eh_folha:
                    no.chaves.append(irmao_dir.chaves.pop(0))
                    no.registros.append(irmao_dir.registros.pop(0))
                    pai.chaves[idx] = irmao_dir.chaves[0]
                    if idx > 0:
                        pai.chaves[idx - 1] = no.chaves[0]
                    elif chave_removida is not None:
                        self._atualizar_separador(caminho, chave_removida, no.chaves[0])
                else:
                    no.chaves.append(pai.chaves[idx])
                    pai.chaves[idx] = irmao_dir.chaves.pop(0)
                    no.filhos.append(irmao_dir.filhos.pop(0))
                self._grava(no)
                self._grava(irmao_dir)
                self._grava(pai)
                return

            # 3. FUSÃO (absorve o nó da direita no da esquerda para manter pont_prox)
            if irmao_esq is not None:
                esq, dir_, idx_sep = irmao_esq, no, idx - 1
            else:
                esq, dir_, idx_sep = no, irmao_dir, idx

            if esq.eh_folha:
                esq.chaves.extend(dir_.chaves)
                esq.registros.extend(dir_.registros)
                esq.pont_prox = dir_.pont_prox
                pai.chaves.pop(idx_sep)
                pai.filhos.pop(idx_sep + 1)
                if idx_sep == 0 and chave_removida is not None:
                    self._atualizar_separador(caminho, chave_removida, esq.chaves[0])
            else:
                chave_sep = pai.chaves.pop(idx_sep)
                pai.filhos.pop(idx_sep + 1)
                esq.chaves.append(chave_sep)
                esq.chaves.extend(dir_.chaves)
                esq.filhos.extend(dir_.filhos)

            self._grava(esq)
            chave_removida = None

            # Se o pai era a raiz e ficou sem chaves, a altura da árvore diminui
            if not caminho:
                if len(pai.chaves) == 0:
                    self._set_raiz(esq.pagina)
                else:
                    self._grava(pai)
                return

            if len(pai.chaves) >= self.min_chaves_interno:
                self._grava(pai)
                return

            no = pai

    def atualizar(self, chave, nova_pagina=None, novo_slot=None, nova_chave=None) -> bool:
        """Atualiza o RID (pagina, slot) e/ou move a entrada para nova_chave."""
        folha, _ = self._descer(chave)
        i = bisect_left(folha.chaves, chave)
        if i >= len(folha.chaves) or folha.chaves[i] != chave:
            return False

        pg_atual, sl_atual = folha.registros[i]
        pg = pg_atual if nova_pagina is None else nova_pagina
        sl = sl_atual if novo_slot is None else novo_slot

        if nova_chave is None or nova_chave == chave:
            folha.registros[i] = (pg, sl)
            self._grava(folha)
            return True

        if self.buscar(nova_chave) is not None:
            raise ValueError(f"chave {nova_chave} já existe")

        self.remover(chave)
        self.inserir(nova_chave, pg, sl)
        return True


# ---------------- PARSER SQL (DELETE E UPDATE) ----------------
# ---------------- PARSER SQL (DELETE E UPDATE) ----------------

REGEX_TOKENS_M5 = re.compile(
    r"""
    (?P<ESPACO_BRANCO>\s+) |
    (?P<PALAV_CHAVE>\b(?:SELECT|FROM|WHERE|AND|OR|CREATE|TABLE|INSERT|INTO|VALUES|DELETE|UPDATE|SET)\b) |
    (?P<IDENTIFICADOR>[a-zA-Z_][a-zA-Z0-9_]*) |
    (?P<NUMERO>-?\d+(?:\.\d+)?) |
    (?P<STRING>'[^']*'|"[^"]*") |
    (?P<SIMBOLO><=|>=|!=|<>|[,\*=<>()!])
    """,
    re.VERBOSE | re.IGNORECASE
)


def tokenize_m5(consulta: str):
    tokens = []
    for encontrado in REGEX_TOKENS_M5.finditer(consulta.strip().rstrip(';')):
        tipo = encontrado.lastgroup
        valor = encontrado.group(tipo)
        if tipo == 'ESPACO_BRANCO':
            continue
        if tipo == 'PALAV_CHAVE':
            valor = valor.upper()
        tokens.append((tipo, valor))
    return tokens


class SQLParserM5(SQLParser):
    """Extensão do SQLParser (M4) com suporte para DELETE e UPDATE."""

    def _ler_valor(self):
        tipo, val = self._atual()
        if tipo == 'NUMERO':
            self._consumir('NUMERO')
            return int(val) if '.' not in val else float(val)
        if tipo == 'STRING':
            self._consumir('STRING')
            return val[1:-1]
        if tipo == 'IDENTIFICADOR':
            return self._consumir('IDENTIFICADOR')
        raise SyntaxError(f"Valor inválido: {val}")

    def _parse_where(self):
        tipo, valor = self._atual()
        if tipo == 'PALAV_CHAVE' and valor == 'WHERE':
            self._consumir('PALAV_CHAVE', 'WHERE')
            coluna = self._consumir('IDENTIFICADOR')
            operador = self._consumir('SIMBOLO')
            valor_cond = self._ler_valor()
            return (coluna, operador, valor_cond)
        return None

    def parse(self):
        tipo, valor = self._atual()
        if tipo == 'PALAV_CHAVE':
            if valor == 'DELETE':
                return self.parse_delete()
            if valor == 'UPDATE':
                return self.parse_update()
        return super().parse()

    def parse_delete(self):
        self._consumir('PALAV_CHAVE', 'DELETE')
        self._consumir('PALAV_CHAVE', 'FROM')
        tabela = self._consumir('IDENTIFICADOR')
        condicao = self._parse_where()
        return {
            "tipo": "DELETE",
            "tabela": tabela,
            "condicao": condicao
        }

    def parse_update(self):
        self._consumir('PALAV_CHAVE', 'UPDATE')
        tabela = self._consumir('IDENTIFICADOR')
        self._consumir('PALAV_CHAVE', 'SET')

        alteracoes = {}
        while True:
            col = self._consumir('IDENTIFICADOR')
            self._consumir('SIMBOLO', '=')
            alteracoes[col] = self._ler_valor()
            if self._atual() == ('SIMBOLO', ','):
                self._consumir('SIMBOLO', ',')
            else:
                break

        condicao = self._parse_where()
        return {
            "tipo": "UPDATE",
            "tabela": tabela,
            "alteracoes": alteracoes,
            "condicao": condicao
        }