#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# CONFIGURAÇÕES GERAIS DO EXPERIMENTO - HIPÓTESE 2
# ==============================================================================
SCRIPT_SIMULACAO="simulacao-mineracao.py"
SCRIPT_ANALISE="analysis.py"
OUTPUT_FILE="resultados_hipotese2.csv"
OUTPUT_DIR="analise_resultados_h2"
REPLICACOES=100

# Parâmetros fixos
INTERVALO_PATIO=1.0
TEMPO_LIMITE=2880
INTERVALO_PREVENTIVA=240
DURACAO_PREVENTIVA=30

# Usa o Python do ambiente virtual ativo (se houver) ou python3 do sistema
PYTHON_BIN="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [[ ! -f "$SCRIPT_SIMULACAO" ]]; then
    echo "Erro: arquivo '$SCRIPT_SIMULACAO' não encontrado no diretório atual."
    exit 1
fi

# Remove arquivo anterior para evitar duplicação de resultados ao reexecutar
if [[ -f "$OUTPUT_FILE" ]]; then
    echo "Removendo '$OUTPUT_FILE' anterior..."
    rm -f "$OUTPUT_FILE"
fi

#Hipotese 1
#CENARIOS=(
#    "cenario1|345|leve|0.05"
#    "cenario2|345|severo|0.15"
#    "cenario3|690|leve|0.05"
#    "cenario4|690|severo|0.15"
#)

#Hipotese 2
CENARIOS=(
    "h2_cenario1|6|690|medio|0.05"
    "h2_cenario2|10|690|medio|0.05"
    "h2_cenario3|14|690|medio|0.05"
    "h2_cenario4|18|690|medio|0.05"
)

echo "=================================================================="
echo "INICIANDO EXPERIMENTO (${#CENARIOS[@]} cenários x ${REPLICACOES} replicações)"
echo "=================================================================="

for item in "${CENARIOS[@]}"; do
    IFS="|" read -r ID NUM_CAMINHOES COMBUSTIVEL CONSUMO PROB_CORRETIVA <<< "$item"

    echo ""
    echo "Executando $ID (Caminhões=${NUM_CAMINHOES} | Tanque=${COMBUSTIVEL}L | Consumo=${CONSUMO} | Corretiva=${PROB_CORRETIVA})..."

    for ((rep = 1; rep <= REPLICACOES; rep++)); do
        # Gera uma semente aleatória de 30 bits distinta a cada replicação
        SEED=$(( (RANDOM << 15) + RANDOM + rep ))

        "$PYTHON_BIN" "$SCRIPT_SIMULACAO" \
            --id "$ID" \
            --seed "$SEED" \
            --num_caminhoes "$NUM_CAMINHOES" \
            --intervalo_geracao_patio "$INTERVALO_PATIO" \
            --tempo_limite_operacao "$TEMPO_LIMITE" \
            --combustivel_inicial "$COMBUSTIVEL" \
            --nivel_consumo "$CONSUMO" \
            --intervalo_manutencao_preventiva "$INTERVALO_PREVENTIVA" \
            --duracao_manutencao_preventiva "$DURACAO_PREVENTIVA" \
            --prob_manutencao_corretiva "$PROB_CORRETIVA" \
            --exibir_logs false \
            --output "$OUTPUT_FILE" > /dev/null

        if (( rep % 25 == 0 )); then
            echo "  -> $ID: ${rep}/${REPLICACOES} replicações concluídas"
        fi
    done
done

echo ""
echo "=================================================================="
echo "SIMULAÇÕES CONCLUÍDAS! Dados salvos em: $OUTPUT_FILE"
echo "=================================================================="

# Executa automaticamente a análise estatística e geração de gráficos, se disponível
if [[ -f "$SCRIPT_ANALISE" ]]; then
    echo ""
    echo "Gerando relatórios e gráficos com '$SCRIPT_ANALISE'..."
    "$PYTHON_BIN" "$SCRIPT_ANALISE" --input "$OUTPUT_FILE" --output_dir "$OUTPUT_DIR"
fi
