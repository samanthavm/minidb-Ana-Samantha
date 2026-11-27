import re
import struct

# Definição dos tipos de token a partir das expressões regulares
# As expressões regulares (REGEX) lêem uma string de texto e dividem-na em pequenos tokens
REGEX_TOKENS = re.compile(
    r"""
    (?P<ESPACO_BRANCO>\s+) |
    (?P<PALAV_CHAVE>\b(?:SELECT|FROM|WHERE|AND|OR|CREATE|TABLE|INSERT|INTO|VALUES)\b) |
    (?P<IDENTIFICADOR>[a-zA-Z_][a-zA-Z0-9_]*) |  # Os identificadores começam obrigatoriamente com uma letra ou sublinhado
    (?P<NUMERO>-?\d+(\.\d+)?) | # Serve para validar números inteiros e números decimais
    (?P<STRING>'[^']*'|"[^"]*") |
    (?P<SIMBOLO><=|>=|!=|<>|[,\*=<>!()]|\S)
    """,
    re.VERBOSE | re.IGNORECASE
)

# re.VERBOSE é responsável por tornar as regex mais legíveis e fáceis de documentar, por exemplo, ignorando espaços em branco
# re.IGNORECASE serve para garantir que a busca não faça diferença entre letra minúscula e maiúscula

def tokenize(consulta: str):
    tokens = []
    for encontrado in REGEX_TOKENS.finditer(consulta.strip().rstrip(';')):
        # consulta.strip() remove espaços em branco, tabulações que estejam no início e no fim de uma string
        # finditer é um método que procura correspondências da expressão regular ao longo do código e retorna um iterador
        tipo = encontrado.lastgroup
        valor = encontrado.group(tipo)
        
        if tipo == 'ESPACO_BRANCO':
            continue
        if tipo == 'PALAV_CHAVE':
            valor = valor.upper()
        tokens.append((tipo, valor))
    return tokens


class SQLParser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.posicao = 0

    def _atual(self):
        if self.posicao < len(self.tokens):
            return self.tokens[self.posicao]
        return (None, None)

    def _consumir(self, esperado_tipo=None, esperado_valor=None):
        tipo, valor = self._atual()
        if tipo is None: # Verifica se a consulta SQL terminou antes do tempo
            raise SyntaxError("Fim inesperado da Consulta!")
        if esperado_tipo and tipo != esperado_tipo: # Valida se a categoria/tipo do token atual é exatamente a que o parser espera naquele momento
            raise SyntaxError(f"Esperado tipo {esperado_tipo}, obtido {tipo} ({valor})")
        if esperado_valor and valor.upper() != esperado_valor.upper(): # Valida se o conteúdo exato do token corresponde ao esperado
            raise SyntaxError(f"Esperado '{esperado_valor}', obtido '{valor}'")
        self.posicao += 1
        return valor

    def parse(self):
        tipo, valor = self._atual()
        if tipo == 'PALAV_CHAVE':
            if valor == 'SELECT':
                return self.parse_select()
            elif valor == 'CREATE':
                return self.parse_create()
            elif valor == 'INSERT':
                return self.parse_insert()
        raise SyntaxError(f"Comando SQL não reconhecido: {valor}")

    def parse_select(self):
        # Espera 'SELECT' (Exige que o 1º token seja a palavra select)
        self._consumir('PALAV_CHAVE', 'SELECT')

        # Extrai as colunas (Verifica se pediu as colunas usando * )
        colunas = []
        if self._atual() == ('SIMBOLO', '*'): # vê se o token atual é o asterisco, se for chama a função consumir e guarda o elemento '*'
            self._consumir('SIMBOLO', '*')
            colunas = ['*']
        else:
            # Se não houver o asterisco, entra no bloco else e pede obrigatoriamente um identificador, já que se escolhem por nome as colunas para consulta
            while True:
                colunas.append(self._consumir('IDENTIFICADOR'))
                if self._atual() == ('SIMBOLO', ','):
                    self._consumir('SIMBOLO', ',')
                else:
                    break

        # Espera 'FROM'
        self._consumir('PALAV_CHAVE', 'FROM')

        # Extrai Nome da Tabela
        tabela = self._consumir('IDENTIFICADOR')

        condicao = None
        # A variável condição é criada, mas é definida como vazia porque o uso de Where é opcional
        tipo, valor = self._atual()
        if tipo == 'PALAV_CHAVE' and valor == 'WHERE':
            self._consumir('PALAV_CHAVE', 'WHERE')
            colu_cond = self._consumir('IDENTIFICADOR') # consome a coluna do filtro
            operador = self._consumir('SIMBOLO') # consome operador da comparação, ex: =, <
            tipo_val, _ = self._atual()
            valor_cond = self._consumir() # consome valor a comparar
            if tipo_val == 'NUMERO':
                valor_cond = int(valor_cond) if '.' not in valor_cond else float(valor_cond)
            elif tipo_val == 'STRING':
                valor_cond = valor_cond[1:-1]
            condicao = (colu_cond, operador, valor_cond) # Junta estes três elementos num tuplo limpo (coluna, operador, valor)

        return {
            "tipo": "SELECT",
            "colunas": colunas,
            "tabela": tabela,
            "condicao": condicao
        }

    def parse_create(self):
        self._consumir('PALAV_CHAVE', 'CREATE')
        self._consumir('PALAV_CHAVE', 'TABLE')
        tabela = self._consumir('IDENTIFICADOR')
        self._consumir('SIMBOLO', '(')
        colunas = []
        while True:
            nome_col = self._consumir('IDENTIFICADOR')
            tipo_col = self._consumir('IDENTIFICADOR').upper()
            tamanho_col = None
            if tipo_col == 'CHAR':
                self._consumir('SIMBOLO', '(')
                tamanho_col = int(self._consumir('NUMERO'))
                self._consumir('SIMBOLO', ')')
            colunas.append((nome_col, tipo_col, tamanho_col))
            if self._atual() == ('SIMBOLO', ','):
                self._consumir('SIMBOLO', ',')
            else:
                break
        self._consumir('SIMBOLO', ')')
        return {
            "tipo": "CREATE",
            "tabela": tabela,
            "colunas": colunas
        }

    def parse_insert(self):
        self._consumir('PALAV_CHAVE', 'INSERT')
        self._consumir('PALAV_CHAVE', 'INTO')
        tabela = self._consumir('IDENTIFICADOR')
        self._consumir('PALAV_CHAVE', 'VALUES')
        self._consumir('SIMBOLO', '(')

        valores = []
        while True:
            tipo_val, val = self._atual()
            if tipo_val in ('NUMERO', 'STRING', 'IDENTIFICADOR'):
                v = self._consumir()
                if tipo_val == 'NUMERO':
                    v = int(v) if '.' not in v else float(v)
                elif tipo_val == 'STRING':
                    v = v[1:-1]
                valores.append(v)
            else:
                raise SyntaxError(f"Valor inválido no INSERT:{val}")
            if self._atual() == ('SIMBOLO', ','):
                self._consumir('SIMBOLO', ',')
            else:
                break
        self._consumir('SIMBOLO', ')')
        return {
            "tipo": "INSERT",
            "tabela": tabela,
            "valores": valores
        }