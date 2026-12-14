"""
Modulo Anexos do Financiador
============================
Tela Streamlit que renomeia os comprovantes das despesas no padrao exigido
pelo financiador ("{Referencia} - {AAAA.MM.DD} - {descricao} {valor}.pdf").

O usuario envia os comprovantes (soltos ou a pasta do mes compactada em .zip)
e, opcionalmente, a planilha de controle do financiador (de onde sai o numero
de Referencia). O sistema cruza com os lancamentos, mostra a proposta e gera
um .zip com os arquivos renomeados. Os originais nunca sao alterados.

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
    itens_do_periodo,
    ler_referencias,
    montar_proposta,
)

_ROTULO = {
    "ok": "✅ Com referencia",
    "sem_referencia": "🟡 Sem numero de referencia",
    "nao_identificado": "⚪ Nao identificado",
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
            "3. O **numero de Referencia** vem da planilha de controle do financiador "
            "(colunas *Date*, *Real*, *Referencia*). Sem ela, o arquivo sai so com "
            "`AAAA.MM.DD - descricao valor.pdf`.\n"
            "4. Arquivos sem data/valor no nome (ex.: `COMPROVANTE FULANO.pdf` ou o PDF "
            "unico com todas as paginas do reembolso) ficam como *Nao identificado* — "
            "voce pode digitar o nome na tabela ou deixa-los de fora."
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

    uploads = st.file_uploader(
        "Comprovantes (PDF/imagem) — ou a pasta do mes compactada em .zip",
        type=["pdf", "jpg", "jpeg", "png", "zip"],
        accept_multiple_files=True,
        key="anexos_upload",
    )
    planilha = st.file_uploader(
        "Planilha de controle do financiador (opcional — traz o numero de Referencia)",
        type=["xlsx", "xlsm"],
        key="anexos_planilha",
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

    refs = None
    if planilha is not None:
        try:
            refs = ler_referencias(planilha.getvalue())
        except Exception as exc:
            st.error(f"Nao consegui ler a planilha: {exc}")
            return

    session = get_session()
    try:
        itens = itens_do_periodo(session, data_ini, data_fim)
    finally:
        session.close()

    nomes = list(arquivos.keys())
    proposta = montar_proposta(nomes, itens, refs)

    n_ok = sum(p["situacao"] == "ok" for p in proposta)
    n_sem = sum(p["situacao"] == "sem_referencia" for p in proposta)
    n_nao = sum(p["situacao"] == "nao_identificado" for p in proposta)
    usados = {p["item_id"] for p in proposta if p["item_id"]}
    faltando = [i for i in itens if i["id"] not in usados]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Com referencia", n_ok)
    m2.metric("Sem numero de referencia", n_sem)
    m3.metric("Nao identificados", n_nao)
    m4.metric("Lancamentos sem comprovante", len(faltando))

    if planilha is None:
        st.warning(
            "Sem a planilha do financiador os arquivos saem **sem o numero de "
            "Referencia** na frente do nome."
        )
    elif n_sem:
        st.warning(
            f"{n_sem} despesa(s) ainda nao tem numero de Referencia na planilha. "
            "Quando a planilha for atualizada, gere de novo para sair com o numero."
        )

    st.subheader("Proposta de renomeacao")
    st.caption("Confira antes de baixar. A coluna **Novo nome** pode ser editada.")
    df = pd.DataFrame([
        {
            "Incluir": p["situacao"] != "nao_identificado",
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
        key=f"anexos_editor_{len(nomes)}_{data_ini}_{data_fim}_{planilha is not None}",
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
