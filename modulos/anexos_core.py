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
- O numero de Referencia NAO existe no sistema: ele vem da planilha de
  controle do financiador (colunas "Date", "Real", "Referencia", "Anexos").
  Sem a planilha — ou enquanto a linha ainda nao tem numero — o arquivo sai
  so com o nome base, sem o prefixo.

Este modulo trabalha com dicionarios simples para poder ser testado e usado
fora do Streamlit.
"""

import io
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePath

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


# ─── Planilha do financiador ───────────────────────────────────────────────

def ler_referencias(xlsx_bytes: bytes) -> list[dict]:
    """Le a planilha de controle do financiador.

    Retorna [{ref, data, valor, anexo}] das linhas que tem numero de
    Referencia, data e valor. Procura as colunas pelo titulo, em qualquer aba.
    Levanta ValueError se nao achar as colunas.
    """
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True, read_only=True)
    for ws in wb.worksheets:
        linhas = ws.iter_rows(values_only=True)
        try:
            cab = [sem_acento(str(c)) if c is not None else "" for c in next(linhas)]
        except StopIteration:
            continue
        if not {"date", "real", "referencia"} <= set(cab):
            continue
        i_data, i_valor, i_ref = cab.index("date"), cab.index("real"), cab.index("referencia")
        i_anexo = cab.index("anexos") if "anexos" in cab else None
        i_ent = cab.index("entidade") if "entidade" in cab else None

        saida = []
        for lin in linhas:
            if lin is None or len(lin) <= max(i_data, i_valor, i_ref):
                continue
            ref, dt, valor = lin[i_ref], lin[i_data], lin[i_valor]
            if ref in (None, "") or dt is None or valor in (None, ""):
                continue
            # a planilha junta varias entidades; os lancamentos do sistema sao FINAPOP
            if i_ent is not None and lin[i_ent] and "finapop" not in sem_acento(str(lin[i_ent])):
                continue
            if isinstance(dt, datetime):
                dt = dt.date()
            if not isinstance(dt, date):
                continue
            try:
                valor = abs(Decimal(str(valor))).quantize(Decimal("0.01"))
            except InvalidOperation:
                continue
            if isinstance(ref, float) and ref.is_integer():
                ref = int(ref)
            anexo = lin[i_anexo] if i_anexo is not None and len(lin) > i_anexo else None
            saida.append({
                "ref": str(ref).strip(),
                "data": dt,
                "valor": valor,
                "anexo": str(anexo).strip() if anexo else "",
            })
        return saida
    raise ValueError(
        'Nao encontrei as colunas "Date", "Real" e "Referencia" na planilha.'
    )


def _atribuir_referencias(itens: list[dict], refs: list[dict]) -> dict:
    """item_id → linha da planilha (mesma data + mesmo valor).
    Linhas repetidas (ex.: 3 pedagios de 12,80 no mesmo dia) sao distribuidas
    em ordem."""
    fila = {}
    for r in refs:
        fila.setdefault((r["data"], r["valor"]), []).append(r)
    resultado = {}
    for it in sorted(itens, key=lambda i: i["id"]):
        cand = fila.get((it["data"], it["valor"]))
        if cand:
            resultado[it["id"]] = cand.pop(0)
    return resultado


# ─── Proposta de renomeacao ────────────────────────────────────────────────

def montar_proposta(arquivos: list[str], itens: list[dict], refs: list[dict] | None = None) -> list[dict]:
    """Cruza arquivos com lancamentos e devolve a proposta de nomes.

    arquivos: nomes (ou caminhos) dos arquivos originais.
    itens:    [{id, data (emissao), data_pagamento, valor (Decimal), categoria,
                fornecedor, eh_reembolso}]
    refs:     saida de ler_referencias() ou None.

    Retorna, na mesma ordem dos arquivos:
      {arquivo, item_id, novo_nome, ref, situacao, detalhe}
    situacao: "ok" | "sem_referencia" | "nao_identificado"
    """
    refs = refs or []
    itens = [dict(i, valor=Decimal(i["valor"]).quantize(Decimal("0.01"))) for i in itens]
    ref_por_item = _atribuir_referencias(itens, refs)

    livres = {i["id"]: i for i in itens}
    escolhido: dict[int, dict | None] = {}
    lidos = [extrair_data_valor(a) for a in arquivos]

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
        if item is None:
            proposta.append({
                "arquivo": arq, "item_id": None, "novo_nome": "", "ref": "",
                "situacao": "nao_identificado",
                "detalhe": "Nenhum lancamento com esta data/valor no periodo",
            })
            continue

        linha = ref_por_item.get(item["id"])
        if linha and linha["anexo"]:
            # a planilha ja traz o nome do anexo: usa exatamente o que esta la
            base = PurePath(linha["anexo"]).stem + ext
        else:
            base = nome_base(
                item["data"],
                descricao_padrao(item["categoria"], item.get("fornecedor") or ""),
                item["valor"], ext,
            )
        novo = f"{linha['ref']} - {base}" if linha else base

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
            "ref": linha["ref"] if linha else "",
            "situacao": "ok" if linha else "sem_referencia",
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
        }
        for i in q
    ]
