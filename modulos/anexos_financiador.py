"""
Modulo Anexos do Financiador
============================
Tela Streamlit que renomeia os comprovantes das despesas no padrao exigido
pelo financiador ("{Referencia} - {AAAA.MM.DD} - {descricao} {valor}.pdf").

O usuario envia os comprovantes (soltos ou a pasta do mes compactada em .zip).
O sistema cruza com os lancamentos, da o proximo numero de Referencia as
despesas novas (576, 577, ... — gravado no lancamento, nunca muda), mostra a
proposta e gera um .zip com os arquivos renomeados. Os originais nunca sao
alterados.

A logica fica em modulos/anexos_core.py.
"""

import io
import zipfile
from datetime import date
from pathlib import PurePath

import pandas as pd
import streamlit as st

from database import get_session
from modulos.anexos_core import (
    EXTENSOES_ANEXO,
    atribuir_numeros,
    descricao_padrao,
    itens_do_periodo,
    montar_proposta,
    nome_base,
    proximo_numero,
)

_ROTULO = {
    "ok": "✅ Numerado",
    "sem_numero": "🟡 Aguardando numero",
    "nao_identificado": "⚪ Nao identificado",
    "ignorado": "🚫 Ignorado (Uber/taxi)",
}


def _coletar_arquivos(uploads) -> dict[str, bytes]:
    """Devolve {nome: bytes} dos comprovantes, abrindo os .zip enviados."""
    arquivos: dict[str, bytes] = {}

    def _guardar(nome: str, conteudo: bytes):
        chave, n = nome, 1
        while chave in arquivos:  # mesmo nome em pastas diferentes
            n += 1
            p = PurePath(nome)
            chave = str(p.with_name(f"{p.stem} [{n}]{p.suffix}"))
        arquivos[chave] = conteudo

    for uf in uploads:
        raw = uf.getvalue()
        if uf.name.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if PurePath(info.filename).suffix.lower() in EXTENSOES_ANEXO:
                        _guardar(info.filename, zf.read(info))
        elif PurePath(uf.name).suffix.lower() in EXTENSOES_ANEXO:
            _guardar(uf.name, raw)
    return arquivos


def gerar_xlsx_controle(itens: list[dict], cambio) -> bytes:
    """Planilha de controle das despesas do periodo, no formato da planilha do
    financiador: data, categoria, descricao, valor em R$ e EUR, numero de
    Referencia e nome do anexo."""
    from modulos.dashboard import MAPA_CATEGORIAS_FINANCIADOR, _normalizar_nome_categoria

    cambio_f = float(cambio) if cambio else 0.0
    # numeradas primeiro (em ordem de Referencia); as sem numero vao para o fim
    ordenados = sorted(
        itens, key=lambda i: (i["ref"] is None, i["ref"] or 0, i["data"], i["id"]),
    )
    linhas = []
    for i in ordenados:
        chave = _normalizar_nome_categoria(i["categoria"])
        base = i["categoria"]
        if i["fornecedor"] and chave == "salarios":
            base = f"{base} - {i['fornecedor']}"
        descricao = f"{base} // {i['atividade']}" if i["atividade"] else base
        valor = -float(i["valor"])
        anexo = ""
        if i["ref"]:
            anexo = f"{i['ref']} - " + nome_base(
                i["data"], descricao_padrao(i["categoria"], i["fornecedor"]), i["valor"],
            )
        linhas.append({
            "Date": i["data"],
            "Entidade": "FINAPOP @finapop",
            "ActivityFundDetails": "M349BN1-BR",
            "EMCategory": MAPA_CATEGORIAS_FINANCIADOR.get(chave, i["categoria"]),
            "Description": descricao,
            "Real": round(valor, 2),
            "Euro": round(valor / cambio_f, 2) if cambio_f else None,
            "Referencia": i["ref"],
            "Novo anexo": anexo,
        })

    df = pd.DataFrame(linhas, columns=[
        "Date", "Entidade", "ActivityFundDetails", "EMCategory", "Description",
        "Real", "Euro", "Referencia", "Novo anexo",
    ])
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl", date_format="DD/MM/YYYY") as writer:
        df.to_excel(writer, index=False, sheet_name="detalhado")
        ws = writer.sheets["detalhado"]
        for col, largura in zip("ABCDEFGHI", (12, 18, 20, 30, 45, 13, 12, 11, 50)):
            ws.column_dimensions[col].width = largura
        for celula in ws["F"][1:] + ws["G"][1:]:
            celula.number_format = "#,##0.00"
    return buffer.getvalue()


def _secao_excel(data_ini, data_fim) -> None:
    from modulos.dashboard import _cambio_medio

    session = get_session()
    try:
        itens = itens_do_periodo(session, data_ini, data_fim)
        cambio = _cambio_medio(session)
    finally:
        session.close()

    st.subheader("Planilha de controle (Excel)")
    if not itens:
        st.caption("Nenhuma despesa paga neste periodo.")
        return
    sem_numero = sum(1 for i in itens if i["ref"] is None)
    texto = (
        f"{len(itens)} despesa(s) pagas no periodo, com data, categoria, descricao, "
        "valor em R$ e EUR, numero de Referencia e nome do anexo."
    )
    if sem_numero:
        texto += (
            f" **{sem_numero} ainda sem numero** — saem com a Referencia em branco "
            "ate voce enviar o comprovante e numerar."
        )
    st.caption(texto)
    st.download_button(
        "⬇️ Baixar Excel das despesas com Referencia",
        data=gerar_xlsx_controle(itens, cambio),
        file_name=f"controle_anexos_{data_ini.strftime('%Y%m%d')}_{data_fim.strftime('%Y%m%d')}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="anexos_xlsx",
    )


def render() -> None:
    st.title("📎 Anexos do Financiador")
    st.caption(
        "Renomeia os comprovantes das despesas no padrao do financiador: "
        "**`Referencia - AAAA.MM.DD - descricao valor.pdf`**. "
        "Os arquivos originais nunca sao alterados."
    )

    with st.expander("Como funciona", expanded=False):
        st.markdown(
            "1. Cada comprovante precisa ser **um arquivo por despesa**, com a "
            "**data e o valor no nome** (ex.: `2026-12-02 - Alimentacao 33,50.pdf`).\n"
            "2. O sistema procura o lancamento com a mesma data de emissao e o mesmo valor "
            "e monta o nome padronizado a partir da categoria.\n"
            "3. O **numero de Referencia** e dado pelo proprio sistema, em sequencia. "
            "Despesa nova recebe o proximo numero livre quando voce clica em "
            "**Numerar**; depois disso o numero fica gravado no lancamento e nao muda mais, "
            "mesmo que voce envie o arquivo de novo.\n"
            "4. Arquivos sem data/valor no nome (ex.: `COMPROVANTE FULANO.pdf` ou o PDF "
            "unico com todas as paginas do reembolso) ficam como *Nao identificado* — "
            "voce pode digitar o nome na tabela ou deixa-los de fora.\n"
            "5. Comprovantes de **Uber e taxi sao sempre ignorados**: o financiador nao aceita."
        )

    hoje = date.today()
    c1, c2 = st.columns(2)
    data_ini = c1.date_input(
        "Despesas pagas de", value=hoje.replace(day=1), format="DD/MM/YYYY",
        key="anexos_data_ini",
    )
    data_fim = c2.date_input(
        "ate", value=hoje, format="DD/MM/YYYY", key="anexos_data_fim",
    )
    if data_ini > data_fim:
        st.error("A data inicial nao pode ser depois da data final.")
        return

    _secao_excel(data_ini, data_fim)

    st.subheader("Renomear comprovantes")
    uploads = st.file_uploader(
        "Comprovantes (PDF/imagem) — ou a pasta do mes compactada em .zip",
        type=["pdf", "jpg", "jpeg", "png", "zip"],
        accept_multiple_files=True,
        key="anexos_upload",
    )

    if not uploads:
        st.info("Envie os comprovantes para comecar.")
        return

    try:
        arquivos = _coletar_arquivos(uploads)
    except zipfile.BadZipFile:
        st.error("Nao consegui abrir o arquivo .zip enviado.")
        return
    if not arquivos:
        st.warning("Nenhum PDF ou imagem encontrado nos arquivos enviados.")
        return

    session = get_session()
    try:
        itens = itens_do_periodo(session, data_ini, data_fim)
        proximo = proximo_numero(session)
    finally:
        session.close()

    nomes = list(arquivos.keys())
    proposta = montar_proposta(nomes, itens)

    n_ok = sum(p["situacao"] == "ok" for p in proposta)
    pendentes = [p["item_id"] for p in proposta if p["situacao"] == "sem_numero"]
    n_nao = sum(p["situacao"] == "nao_identificado" for p in proposta)
    n_ign = sum(p["situacao"] == "ignorado" for p in proposta)
    usados = {p["item_id"] for p in proposta if p["item_id"]}
    faltando = [i for i in itens if i["id"] not in usados]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Numerados", n_ok)
    m2.metric("Aguardando numero", len(pendentes))
    m3.metric("Nao identificados", n_nao)
    m4.metric("Lancamentos sem comprovante", len(faltando))

    if n_ign:
        st.info(
            f"{n_ign} comprovante(s) de Uber/taxi ignorado(s): esse tipo de despesa "
            "nao e aceito pelo financiador."
        )

    if pendentes:
        ultimo = proximo + len(pendentes) - 1
        faixa = f"**{proximo}**" if ultimo == proximo else f"**{proximo} a {ultimo}**"
        st.warning(
            f"{len(pendentes)} despesa(s) ainda nao tem numero de Referencia. "
            f"Ao numerar, elas recebem {faixa}, em ordem de data de emissao. "
            "O numero fica gravado no lancamento e **nao muda mais** — confira a "
            "tabela abaixo antes de confirmar."
        )
        if st.button(
            f"Numerar {len(pendentes)} despesa(s)", type="primary", key="anexos_numerar",
        ):
            session = get_session()
            try:
                atribuir_numeros(session, pendentes)
            finally:
                session.close()
            st.rerun()

    st.subheader("Proposta de renomeacao")
    st.caption("Confira antes de baixar. A coluna **Novo nome** pode ser editada.")
    df = pd.DataFrame([
        {
            "Incluir": p["situacao"] in ("ok", "sem_numero"),
            "Arquivo original": p["arquivo"],
            "Novo nome": p["novo_nome"],
            "Situacao": _ROTULO[p["situacao"]],
            "Lancamento": p["detalhe"],
        }
        for p in proposta
    ])
    editado = st.data_editor(
        df,
        hide_index=True,
        use_container_width=True,
        disabled=["Arquivo original", "Situacao", "Lancamento"],
        key=f"anexos_editor_{len(nomes)}_{data_ini}_{data_fim}_{len(pendentes)}",
    )

    if faltando:
        with st.expander(f"Lancamentos do periodo sem comprovante ({len(faltando)})"):
            st.dataframe(
                pd.DataFrame([
                    {
                        "Emissao": i["data"].strftime("%d/%m/%Y"),
                        "Valor (R$)": float(i["valor"]),
                        "Categoria": i["categoria"],
                        "Fornecedor": i["fornecedor"],
                    }
                    for i in faltando
                ]),
                hide_index=True,
                use_container_width=True,
            )

    if pendentes:
        st.info("Numere as despesas acima para liberar o download dos arquivos renomeados.")
        return

    selecionados = editado[editado["Incluir"] & (editado["Novo nome"].fillna("").str.strip() != "")]
    if selecionados.empty:
        st.info("Nenhum arquivo marcado para incluir.")
        return

    buffer = io.BytesIO()
    vistos: dict[str, int] = {}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for _, lin in selecionados.iterrows():
            original = lin["Arquivo original"]
            novo = str(lin["Novo nome"]).strip()
            if not PurePath(novo).suffix:
                novo += PurePath(original).suffix.lower()
            chave = novo.lower()
            vistos[chave] = vistos.get(chave, 0) + 1
            if vistos[chave] > 1:
                p = PurePath(novo)
                novo = f"{p.stem} ({vistos[chave]}){p.suffix}"
            zf.writestr(novo, arquivos[original])

    st.download_button(
        f"⬇️ Baixar {len(selecionados)} arquivo(s) renomeado(s) (.zip)",
        data=buffer.getvalue(),
        file_name=f"anexos_financiador_{data_ini.strftime('%Y%m%d')}_{data_fim.strftime('%Y%m%d')}.zip",
        mime="application/zip",
        type="primary",
        key="anexos_download",
    )
