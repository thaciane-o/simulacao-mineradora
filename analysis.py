import argparse
import os
import re
import matplotlib
import numpy as np
import pandas as pd

#exemplo de uso
#python analysis.py --input resultados_experimento.csv --output_dir analise_resultados


# Backend não-interativo para gerar e salvar gráficos sem abrir janelas
matplotlib.use("Agg")
import matplotlib.pyplot as plt

try:
    from scipy import stats as scipy_stats
except ImportError:
    scipy_stats = None


# ==============================================================================
# UTILITÁRIOS DE FORMATAÇÃO E ORDENAÇÃO
# ==============================================================================
def ordenacao_natural(texto: str) -> list:
    """Ordena IDs naturalmente (ex: C1, C2, ..., C10 em vez de C1, C10, C2)."""
    return [int(parte) if parte.isdigit() else parte.lower() for parte in re.split(r"(\d+)", str(texto))]


def sanitizar_nome_arquivo(nome: str) -> str:
    """Converte nomes de métricas em nomes seguros para arquivos PNG."""
    limpo = re.sub(r"[^\w\s-]", "", nome.lower())
    limpo = re.sub(r"[\s-]+", "_", limpo.strip())
    return limpo


def adicionar_metricas_derivadas(df: pd.DataFrame) -> pd.DataFrame:
    """Calcula indicadores percentuais e de produtividade a partir das colunas brutas."""
    df = df.copy()

    col_tempo_total = "Tempo total até retorno de todos ao pátio"
    col_ocioso = "Tempo ocioso total da máquina"
    col_operando = "Tempo operando da máquina"
    col_ciclos = "Ciclos completos realizados"
    col_prev = "Em manutenção preventiva (tempo)"
    col_corr = "Em manutenção corretiva (tempo)"

    if col_tempo_total in df.columns and col_ocioso in df.columns:
        df["Taxa de ociosidade total (%)"] = np.where(
            df[col_tempo_total] > 0,
            (df[col_ocioso] / df[col_tempo_total]) * 100.0,
            0.0,
        )

    if col_tempo_total in df.columns and col_operando in df.columns:
        df["Taxa de utilização operando (%)"] = np.where(
            df[col_tempo_total] > 0,
            (df[col_operando] / df[col_tempo_total]) * 100.0,
            0.0,
        )

    if col_tempo_total in df.columns and col_ciclos in df.columns:
        df["Produtividade (ciclos/hora)"] = np.where(
            df[col_tempo_total] > 0,
            df[col_ciclos] / (df[col_tempo_total] / 60.0),
            0.0,
        )

    if all(c in df.columns for c in [col_ocioso, col_prev, col_corr]):
        df["Ociosidade por espera de caminhões (min)"] = (
            df[col_ocioso] - df[col_prev] - df[col_corr]
        ).clip(lower=0.0)

    return df


# ==============================================================================
# RELATÓRIOS E TESTES ESTATÍSTICOS
# ==============================================================================
def gerar_relatorio_estatistico(
    df: pd.DataFrame,
    ids_ordenados: list[str],
    metricas: list[str],
    pasta_saida: str,
) -> pd.DataFrame:
    """Calcula média, desvio padrão, mediana, IQR, mín, máx e teste de Kruskal-Wallis."""
    linhas_resumo = []

    for metrica in metricas:
        grupos_valores = [
            df.loc[df["ID"] == cenario_id, metrica].dropna().values
            for cenario_id in ids_ordenados
        ]

        # Teste não-paramétrico de Kruskal-Wallis entre cenários (se scipy estiver instalado)
        p_valor = np.nan
        if scipy_stats is not None and len(grupos_valores) >= 2:
            if all(len(g) >= 2 for g in grupos_valores):
                try:
                    _, p_valor = scipy_stats.kruskal(*grupos_valores)
                except ValueError:
                    p_valor = np.nan

        for cenario_id, valores in zip(ids_ordenados, grupos_valores):
            if len(valores) == 0:
                continue
            q25, q75 = np.percentile(valores, [25, 75])
            media = float(np.mean(valores))
            dp = float(np.std(valores, ddof=1)) if len(valores) > 1 else 0.0
            mediana = float(np.median(valores))

            linhas_resumo.append(
                {
                    "Metrica": metrica,
                    "ID": cenario_id,
                    "N_Replicacoes": len(valores),
                    "Media": round(media, 4),
                    "Desvio_Padrao": round(dp, 4),
                    "Media_DP_Formatado": f"{media:.2f} ± {dp:.2f}",
                    "Mediana": round(mediana, 4),
                    "IQR": round(float(q75 - q25), 4),
                    "Minimo": round(float(np.min(valores)), 4),
                    "Maximo": round(float(np.max(valores)), 4),
                    "Kruskal_p_valor": round(float(p_valor), 6) if not np.isnan(p_valor) else None,
                }
            )

    df_resumo = pd.DataFrame(linhas_resumo)

    # Salva CSV completo e tabela dinâmica (Média ± DP) pronta para colar no relatório
    caminho_csv = os.path.join(pasta_saida, "relatorio_estatistico_completo.csv")
    df_resumo.to_csv(caminho_csv, index=False, encoding="utf-8-sig")

    tabela_pivot = df_resumo.pivot(index="Metrica", columns="ID", values="Media_DP_Formatado")
    tabela_pivot = tabela_pivot.reindex(index=metricas, columns=ids_ordenados)
    caminho_pivot = os.path.join(pasta_saida, "tabela_comparativa_media_dp.csv")
    tabela_pivot.to_csv(caminho_pivot, encoding="utf-8-sig")

    print("\n" + "=" * 88)
    print("TABELA COMPARATIVA POR CENÁRIO (MÉDIA ± DESVIO PADRÃO)")
    print("=" * 88)
    print(tabela_pivot.to_string())
    print("=" * 88)

    if scipy_stats is not None:
        sig = (
            df_resumo[["Metrica", "Kruskal_p_valor"]]
            .drop_duplicates()
            .dropna()
        )
        if not sig.empty:
            print("\nSIGNIFICÂNCIA ESTATÍSTICA ENTRE CENÁRIOS (Teste de Kruskal-Wallis):")
            for _, row in sig.iterrows():
                status = "Diferença significativa (p < 0.05)" if row["Kruskal_p_valor"] < 0.05 else "Sem diferença significativa (p >= 0.05)"
                print(f"  - {row['Metrica']:<45} | p = {row['Kruskal_p_valor']:.4f} -> {status}")

    return df_resumo


# ==============================================================================
# GERAÇÃO DE GRÁFICOS
# ==============================================================================
def desenhar_boxplot_eixo(
    ax: plt.Axes,
    df: pd.DataFrame,
    ids_ordenados: list[str],
    metrica: str,
    cores: list,
    titulo: str | None = None,
) -> None:
    """Desenha boxplot estilizado com marcador de média e pontos individuais das seeds."""
    dados = [df.loc[df["ID"] == cid, metrica].dropna().values for cid in ids_ordenados]

    bp = ax.boxplot(
        dados,
        tick_labels=ids_ordenados,
        patch_artist=True,
        showmeans=True,
        meanprops=dict(marker="D", markeredgecolor="black", markerfacecolor="white", markersize=5),
        medianprops=dict(color="#111111", linewidth=1.8),
        whiskerprops=dict(color="#555555", linewidth=1.1),
        capprops=dict(color="#555555", linewidth=1.1),
        flierprops=dict(marker="o", markersize=4, alpha=0.5),
    )

    for patch, cor in zip(bp["boxes"], cores):
        patch.set_facecolor(cor)
        patch.set_alpha(0.75)
        patch.set_edgecolor("#333333")

    # Sobrepõe os pontos individuais de cada replicação (seed) com leve jitter horizontal
    rng = np.random.default_rng(42)
    for idx, valores in enumerate(dados, start=1):
        if len(valores) > 0:
            jitter = rng.uniform(-0.08, 0.08, size=len(valores))
            ax.scatter(
                np.repeat(idx, len(valores)) + jitter,
                valores,
                color="#1f1f1f",
                alpha=0.55,
                s=18,
                zorder=3,
            )

    ax.set_title(titulo or metrica, fontsize=10, fontweight="bold", pad=8)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(axis="x", rotation=15 if len(ids_ordenados) > 5 else 0)


def gerar_boxplots_individuais(
    df: pd.DataFrame,
    ids_ordenados: list[str],
    metricas: list[str],
    pasta_saida: str,
    cores: list,
) -> None:
    """Salva um arquivo PNG de boxplot para cada métrica avaliada."""
    pasta_boxplots = os.path.join(pasta_saida, "boxplots_individuais")
    os.makedirs(pasta_boxplots, exist_ok=True)

    for metrica in metricas:
        fig, ax = plt.subplots(figsize=(8, 5), dpi=150)
        desenhar_boxplot_eixo(ax, df, ids_ordenados, metrica, cores)
        ax.set_xlabel("Cenário (ID)", fontsize=10)
        ax.set_ylabel(metrica, fontsize=10)
        ax.text(
            0.99,
            0.01,
            "Linha = Mediana | Losango = Média | Pontos = Seeds",
            transform=ax.transAxes,
            ha="right",
            va="bottom",
            fontsize=8,
            color="#555555",
        )
        fig.tight_layout()
        nome_arq = f"boxplot_{sanitizar_nome_arquivo(metrica)}.png"
        fig.savefig(os.path.join(pasta_boxplots, nome_arq))
        plt.close(fig)


def gerar_painel_resumo(
    df: pd.DataFrame,
    ids_ordenados: list[str],
    pasta_saida: str,
    cores: list,
) -> None:
    """Gera uma grade 2x3 com os 6 principais KPIs para visão geral comparativa."""
    kpis = [
        "Ciclos completos realizados",
        "Tempo total até retorno de todos ao pátio",
        "Taxa de ociosidade total (%)",
        "Combustível restante no tanque",
        "Espera média por recurso (carregamento)",
        "Em manutenção corretiva (tempo)",
    ]
    kpis_disponiveis = [k for k in kpis if k in df.columns]
    if not kpis_disponiveis:
        return

    n_cols = 3
    n_rows = int(np.ceil(len(kpis_disponiveis) / n_cols))
    fig, axes = plt.subplots(n_rows, n_cols, figsize=(15, 4.5 * n_rows), dpi=150)
    axes = np.atleast_1d(axes).flatten()

    for ax, metrica in zip(axes, kpis_disponiveis):
        desenhar_boxplot_eixo(ax, df, ids_ordenados, metrica, cores)

    for ax_vazio in axes[len(kpis_disponiveis):]:
        ax_vazio.axis("off")

    fig.suptitle(
        "Comparação Geral entre Cenários (Mediana, Média e Dispersão das Replicações)",
        fontsize=13,
        fontweight="bold",
        y=1.01,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(pasta_saida, "painel_comparativo_kpis.png"), bbox_inches="tight")
    plt.close(fig)


def gerar_grafico_composicao_tempo(
    df: pd.DataFrame,
    ids_ordenados: list[str],
    pasta_saida: str,
) -> None:
    """Gráfico de barras empilhadas decompondo o tempo total da máquina por cenário."""
    colunas_nec = [
        "Tempo operando da máquina",
        "Ociosidade por espera de caminhões (min)",
        "Em manutenção preventiva (tempo)",
        "Em manutenção corretiva (tempo)",
    ]
    if not all(c in df.columns for c in colunas_nec):
        return

    medias = df.groupby("ID")[colunas_nec].mean().reindex(ids_ordenados)

    fig, ax = plt.subplots(figsize=(9, 5.5), dpi=150)
    x = np.arange(len(ids_ordenados))
    largura = 0.55

    componentes = [
        ("Tempo operando da máquina", "Operando (Carregamento)", "#2b8cbe"),
        ("Ociosidade por espera de caminhões (min)", "Ociosa (Aguardando Caminhão)", "#a6bddb"),
        ("Em manutenção preventiva (tempo)", "Ociosa (Manut. Preventiva)", "#fdb863"),
        ("Em manutenção corretiva (tempo)", "Ociosa (Manut. Corretiva)", "#e34a33"),
    ]

    base = np.zeros(len(ids_ordenados))
    for col, rotulo, cor in componentes:
        valores = medias[col].values
        barras = ax.bar(x, valores, width=largura, bottom=base, label=rotulo, color=cor, edgecolor="#333333", linewidth=0.6)
        for i, v in enumerate(valores):
            if v >= medias.sum(axis=1).max() * 0.05:
                ax.text(
                    x[i],
                    base[i] + v / 2,
                    f"{v:.0f}m",
                    ha="center",
                    va="center",
                    fontsize=8,
                    color="white" if col in ("Tempo operando da máquina", "Em manutenção corretiva (tempo)") else "#111111",
                    fontweight="bold",
                )
        base += valores

    ax.set_xticks(x)
    ax.set_xticklabels(ids_ordenados)
    ax.set_xlabel("Cenário (ID)", fontsize=10)
    ax.set_ylabel("Tempo Médio Acumulado (minutos)", fontsize=10)
    ax.set_title("Decomposição do Tempo da Máquina por Cenário", fontsize=12, fontweight="bold")
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), frameon=True)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    fig.tight_layout()
    fig.savefig(os.path.join(pasta_saida, "composicao_tempo_maquina.png"), bbox_inches="tight")
    plt.close(fig)


def gerar_grafico_tradeoff(
    df: pd.DataFrame,
    ids_ordenados: list[str],
    pasta_saida: str,
    cores: list,
) -> None:
    """Dispersão entre Ciclos Concluídos e Taxa de Ociosidade (%) por cenário."""
    col_x = "Taxa de ociosidade total (%)"
    col_y = "Ciclos completos realizados"
    if col_x not in df.columns or col_y not in df.columns:
        return

    fig, ax = plt.subplots(figsize=(8.5, 5.5), dpi=150)

    for cid, cor in zip(ids_ordenados, cores):
        sub = df[df["ID"] == cid]
        ax.scatter(
            sub[col_x],
            sub[col_y],
            label=f"{cid} (replicações)",
            color=cor,
            alpha=0.65,
            s=45,
            edgecolors="#333333",
            linewidth=0.6,
        )
        # Plota o centroide (média) de cada cenário em destaque
        ax.scatter(
            sub[col_x].mean(),
            sub[col_y].mean(),
            color=cor,
            marker="X",
            s=170,
            edgecolors="black",
            linewidth=1.2,
            zorder=5,
        )
        ax.annotate(
            f" {cid}",
            (sub[col_x].mean(), sub[col_y].mean()),
            fontsize=9,
            fontweight="bold",
            va="center",
        )

    ax.set_xlabel("Taxa de Ociosidade Total da Máquina (%)", fontsize=10)
    ax.set_ylabel("Ciclos Completos Realizados", fontsize=10)
    ax.set_title("Relação entre Ociosidade da Máquina e Produtividade (X = Média do Cenário)", fontsize=11, fontweight="bold")
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="best", fontsize=8)

    fig.tight_layout()
    fig.savefig(os.path.join(pasta_saida, "tradeoff_ciclos_vs_ociosidade.png"))
    plt.close(fig)


# ==============================================================================
# EXECUÇÃO PRINCIPAL
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Análise estatística e geração de gráficos comparativos a partir do CSV da simulação."
    )
    parser.add_argument(
        "--input", "-i",
        type=str,
        required=True,
        help="Caminho do arquivo .csv gerado pela simulação",
    )
    parser.add_argument(
        "--output_dir", "--output-dir", "-o",
        dest="output_dir",
        type=str,
        default="analise_resultados",
        help="Pasta onde os gráficos e relatórios serão salvos (padrão: analise_resultados)",
    )
    args = parser.parse_args()

    if not os.path.exists(args.input):
        raise FileNotFoundError(f"Arquivo não encontrado: {args.input}")

    os.makedirs(args.output_dir, exist_ok=True)

    df = pd.read_csv(args.input, encoding="utf-8-sig")
    if "ID" not in df.columns:
        raise ValueError("A coluna 'ID' não foi encontrada no CSV. Verifique se os dados foram gerados com o parâmetro --id.")

    df["ID"] = df["ID"].astype(str)
    df = adicionar_metricas_derivadas(df)

    ids_ordenados = sorted(df["ID"].unique(), key=ordenacao_natural)
    colunas_ignoradas = {"ID", "Seed", "Num_caminhoes", "Nivel_consumo"}
    metricas_numericas = [
        col for col in df.select_dtypes(include=[np.number]).columns
        if col not in colunas_ignoradas
    ]

    cmap = plt.get_cmap("tab10")
    cores = [cmap(i % 10) for i in range(len(ids_ordenados))]

    gerar_relatorio_estatistico(df, ids_ordenados, metricas_numericas, args.output_dir)
    gerar_boxplots_individuais(df, ids_ordenados, metricas_numericas, args.output_dir, cores)
    gerar_painel_resumo(df, ids_ordenados, args.output_dir, cores)
    gerar_grafico_composicao_tempo(df, ids_ordenados, args.output_dir)
    gerar_grafico_tradeoff(df, ids_ordenados, args.output_dir, cores)

    print(f"\nArquivos gerados com sucesso na pasta: '{args.output_dir}/'")
    print("  1. tabela_comparativa_media_dp.csv  (Tabela pronta com Média ± DP por cenário)")
    print("  2. relatorio_estatistico_completo.csv (Mediana, IQR, Mín, Máx e p-valor Kruskal-Wallis)")
    print("  3. painel_comparativo_kpis.png      (Grade 2x3 dos boxplots principais)")
    print("  4. composicao_tempo_maquina.png     (Barras empilhadas: operando vs. causas de ociosidade)")
    print("  5. tradeoff_ciclos_vs_ociosidade.png (Dispersão produtividade vs. ociosidade)")
    print("  6. boxplots_individuais/*.png       (1 boxplot individual para cada métrica)")


if __name__ == "__main__":
    main()
