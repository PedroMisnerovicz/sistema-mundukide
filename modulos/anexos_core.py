"""
Anexos do Financiador — logica (sem Streamlit)
==============================================
Renomeia os comprovantes (PDF/imagem) das despesas no padrao exigido pelo
financiador:

    {Referencia} - {AAAA.MM.DD} - {descricao} {valor}.pdf
    ex.: 562 - 2026.12.02 - combustivel 150,00.pdf

- A data e o valor sao lidos do NOME do arquivo original (ex.:
  "2026-12-02 - Alimentação 33,50_carimbado.pdf") e cruzados com os
  lancamentos do sistema (data de emissao + valor).
- A descricao sai da categoria do lancamento (minuscula, sem acento).
- O numero de Referencia e sequencial e fica gravado no lancamento
  (ItemDespesa.referencia_financiador). A numeracao ate 575 veio da planilha
  de controle do financiador (dez/2026); dai em diante o sistema continua a
  contagem sozinho: 576, 577, ... Um numero atribuido nunca muda.

Este modulo trabalha com dicionarios simples para poder ser testado e usado
fora do Streamlit.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import PurePath

# Ultimo numero usado na planilha de controle do financiador: 603 (conferido em
# 16/12/2026). O sistema continua a numeracao a partir do seguinte (604).
# Atencao: os numeros 576 a 593 gravados em 14/12/2026 ficam como estao (decisao
# do Pedro), mesmo divergindo da planilha, que numerou essas despesas de 588 a 603.
REFERENCIA_INICIAL = 603

EXTENSOES_ANEXO = {".pdf", ".jpg", ".jpeg", ".png"}

# Categoria do sistema (normalizada) → descricao usada no nome do anexo.
# O que nao estiver aqui usa o proprio nome da categoria, sem acento.
DESCRICAO_POR_CATEGORIA = {
    "aluguel de carro": "aluguel de veiculo",
    "passagem de onibus": "onibus",
    "passagem aerea": "passagem aerea",
    "servicos externos de agroecologia": "assessoria",
    "encargos sociais": "encargos",
}

# Uber, taxi e similares NAO sao aceitos pelo financiador: o comprovante e
# sempre ignorado (procura no nome do arquivo e no nome da pasta).
_RE_NAO_ACEITO = re.compile(r"(?<![a-z])(ubers?|taxis?|99\s?pop|99\s?taxi|cabify)(?![a-z])")


def nao_aceito_pelo_financiador(nome_arquivo: str) -> bool:
    return bool(_RE_NAO_ACEITO.search(sem_acento(nome_arquivo)))


_RE_DATA = re.compile(r"(20\d{2})[.\-_/ ](\d{1,2})[.\-_/ ](\d{1,2})")
_RE_NUM_DECIMAL = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})(?!\d)")
_RE_NUM_INTEIRO = re.compile(r"(?<![\d.,])(\d+)(?![\d.,])")


def sem_acento(texto: str) -> str:
    s = unicodedata.normalize("NFD", texto or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.lower().strip()


def extrair_data_valor(nome_arquivo: str):
    """Le (data, valor) do nome de um arquivo. Qualquer um pode vir None."""
    stem = PurePath(nome_arquivo.replace("\\", "/")).stem
    stem = re.sub(r"_carimbado", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\(\d+\)", "", stem)  # "(2)" de arquivo duplicado

    data = None
    resto = stem
    m = _RE_DATA.search(stem)
    if m:
        try:
            data = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            resto = stem[m.end():]
        except ValueError:
            data = None

    valor = None
    decimais = _RE_NUM_DECIMAL.findall(resto)
    if decimais:
        inteiro, cent = decimais[-1]
        valor = Decimal(inteiro.replace(".", "") + "." + cent)
    else:
        inteiros = _RE_NUM_INTEIRO.findall(resto)
        if inteiros:
            try:
                valor = Decimal(inteiros[-1])
            except InvalidOperation:
                valor = None
    return data, valor


def descricao_padrao(categoria: str, fornecedor: str = "") -> str:
    chave = sem_acento(categoria)
    desc = DESCRICAO_POR_CATEGORIA.get(chave, chave)
    if desc == "assessoria" and fornecedor:
        primeiro_nome = sem_acento(fornecedor).split()[0]
        desc = f"assessoria {primeiro_nome}"
    # caracteres proibidos em nome de arquivo no Windows
    return re.sub(r'[\\/:*?"<>|]', " ", desc).strip()


def formatar_valor(valor) -> str:
    """150 → '150,00' ; 33250 → '33250,00' (sem ponto de milhar)."""
    return f"{Decimal(valor):.2f}".replace(".", ",")


def nome_base(data: date, descricao: str, valor, extensao: str = ".pdf") -> str:
    return f"{data.strftime('%Y.%m.%d')} - {descricao} {formatar_valor(valor)}{extensao}"


# ─── Proposta de renomeacao ────────────────────────────────────────────────

def montar_proposta(arquivos: list[str], itens: list[dict]) -> list[dict]:
    """Cruza arquivos com lancamentos e devolve a proposta de nomes.

    arquivos: nomes (ou caminhos) dos arquivos originais.
    itens:    [{id, data (emissao), data_pagamento, valor (Decimal), categoria,
                fornecedor, eh_reembolso, ref (int ou None)}]

    Retorna, na mesma ordem dos arquivos:
      {arquivo, item_id, novo_nome, ref, situacao, detalhe}
    situacao: "ok" | "sem_numero" | "nao_identificado" | "ignorado"
    """
    itens = [dict(i, valor=Decimal(i["valor"]).quantize(Decimal("0.01"))) for i in itens]

    livres = {i["id"]: i for i in itens}
    escolhido: dict[int, dict | None] = {}
    ignorados = {idx for idx, a in enumerate(arquivos) if nao_aceito_pelo_financiador(a)}
    # arquivo ignorado nao disputa lancamento com os demais
    lidos = [
        (None, None) if idx in ignorados else extrair_data_valor(a)
        for idx, a in enumerate(arquivos)
    ]

    def _pegar(idx, candidatos, chave_ordem=None):
        if not candidatos:
            return False
        candidatos = sorted(candidatos, key=chave_ordem or (lambda i: i["id"]))
        escolhido[idx] = candidatos[0]
        del livres[candidatos[0]["id"]]
        return True

    # 1a passada: data de emissao + valor identicos
    for idx, (dt, valor) in enumerate(lidos):
        if dt and valor is not None:
            _pegar(idx, [i for i in livres.values() if i["data"] == dt and i["valor"] == valor])

    # 2a passada: mesmo valor, data mais proxima (nome com data diferente da nota)
    for idx, (dt, valor) in enumerate(lidos):
        if idx in escolhido or valor is None:
            continue
        cands = [i for i in livres.values() if i["valor"] == valor]
        if dt:
            _pegar(idx, cands, lambda i: (abs((i["data"] - dt).days), i["id"]))
        elif len(cands) == 1:
            _pegar(idx, cands)

    # 3a passada: so a data bate, com um unico lancamento avulso naquele dia
    # (ex.: "2026-12-04-CARLOS PANSERA.pdf", sem valor no nome)
    for idx, (dt, valor) in enumerate(lidos):
        if idx in escolhido or not dt:
            continue
        cands = [
            i for i in livres.values()
            if not i.get("eh_reembolso")
            and dt in (i["data"], i.get("data_pagamento"))
        ]
        if len(cands) == 1:
            _pegar(idx, cands)

    proposta = []
    usados: dict[str, int] = {}
    for idx, arq in enumerate(arquivos):
        item = escolhido.get(idx)
        ext = PurePath(arq).suffix.lower() or ".pdf"
        if idx in ignorados:
            proposta.append({
                "arquivo": arq, "item_id": None, "novo_nome": "", "ref": "",
                "situacao": "ignorado",
                "detalhe": "Uber/taxi nao e aceito pelo financiador",
            })
            continue
        if item is None:
            proposta.append({
                "arquivo": arq, "item_id": None, "novo_nome": "", "ref": "",
                "situacao": "nao_identificado",
                "detalhe": "Nenhum lancamento com esta data/valor no periodo",
            })
            continue

        ref = item.get("ref")
        base = nome_base(
            item["data"],
            descricao_padrao(item["categoria"], item.get("fornecedor") or ""),
            item["valor"], ext,
        )
        novo = f"{ref} - {base}" if ref else base

        # dois arquivos nao podem sair com o mesmo nome
        chave = novo.lower()
        usados[chave] = usados.get(chave, 0) + 1
        if usados[chave] > 1:
            p = PurePath(novo)
            novo = f"{p.stem} ({usados[chave]}){p.suffix}"

        proposta.append({
            "arquivo": arq,
            "item_id": item["id"],
            "novo_nome": novo,
            "ref": ref or "",
            "situacao": "ok" if ref else "sem_numero",
            "detalhe": (
                f"{item['data'].strftime('%d/%m/%Y')} | R$ {formatar_valor(item['valor'])} | "
                f"{item['categoria']}"
                + (f" | {item['fornecedor']}" if item.get("fornecedor") else "")
            ),
        })
    return proposta


def itens_do_periodo(session, data_ini: date, data_fim: date) -> list[dict]:
    """Lancamentos pagos no periodo, no formato esperado por montar_proposta()."""
    from sqlalchemy import func as sqlfunc
    from models import ItemDespesa

    pag = sqlfunc.coalesce(ItemDespesa.data_pagamento, ItemDespesa.data)
    q = (
        session.query(ItemDespesa)
        .filter(pag >= data_ini, pag <= data_fim)
        .order_by(ItemDespesa.id)
    )
    return [
        {
            "id": i.id,
            "data": i.data_emissao or i.data,
            "data_pagamento": i.data_pagamento or i.data,
            "valor": i.valor_brl,
            "categoria": i.categoria_despesa.nome if i.categoria_despesa else "",
            "fornecedor": (i.fornecedor_cliente or "").strip(),
            "eh_reembolso": i.reembolso_id is not None,
            "ref": i.referencia_financiador,
            "atividade": i.atividade.codigo if i.atividade else "",
        }
        for i in q
    ]


def proximo_numero(session) -> int:
    """Proximo numero de Referencia livre (nunca abaixo de REFERENCIA_INICIAL + 1)."""
    from sqlalchemy import func as sqlfunc
    from models import ItemDespesa

    maior = session.query(sqlfunc.max(ItemDespesa.referencia_financiador)).scalar() or 0
    return max(maior, REFERENCIA_INICIAL) + 1


def atribuir_numeros(session, item_ids) -> dict:
    """Da o proximo numero de Referencia a cada lancamento que ainda nao tem.

    Ordem: data de emissao, depois ordem de lancamento. O numero fica gravado
    no lancamento e nunca mais muda. Retorna {item_id: numero} dos numerados agora.
    """
    from models import ItemDespesa

    ids = list(item_ids)
    if not ids:
        return {}
    itens = (
        session.query(ItemDespesa)
        .filter(ItemDespesa.id.in_(ids), ItemDespesa.referencia_financiador.is_(None))
        .all()
    )
    itens.sort(key=lambda i: (i.data_emissao or i.data, i.id))
    numero = proximo_numero(session)
    novos = {}
    for it in itens:
        it.referencia_financiador = numero
        novos[it.id] = numero
        numero += 1
    session.commit()
    return novos
