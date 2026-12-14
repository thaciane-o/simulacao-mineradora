import argparse
import csv
import os
import random
from dataclasses import dataclass
import simpy

#python simulacao-mineracao.py \
#  --seed 112323 \                        # Semente aleatória para reprodutibilidade dos resultados
#  --num_caminhoes 12 \                   # Quantidade total de caminhões na operação
#  --intervalo_geracao_patio 2.0 \        # Intervalo (em unidades de tempo) para chegada/geração no pátio
#  --tempo_limite_operacao 1440 \         # Duração total da simulação (ex.: 1440 min = 24h)
#  --combustivel_inicial 345 \            # Combustivel da maquina
#  --nivel_consumo severo \               # Perfil/intensidade de consumo de combustível (leve,medio,severo)
#  --intervalo_manutencao_preventiva 120 \# Intervalo entre manutenções preventivas programadas
#  --duracao_manutencao_preventiva 15 \   # Duração de cada manutenção preventiva
#  --exibir_logs true \                   # Habilita a exibição detalhada de logs durante a execução
#  --prob_manutencao_corretiva 0.01       # Probabilidade (1%) de ocorrência de manutenção corretiva
#  --output resultados.csv                # Planilha com resultados


# ==============================================================================
# DISTRIBUIÇÕES EMPÍRICAS MEDIDAS (tempos em minutos)
# ==============================================================================
DISTRIBUICOES = {
    "movimento_cheio":   ("normal", 15.55, 1.87),      # (tipo, média, desvio padrão)
    "movimento_vazio":   ("normal", 12.18, 2.09),      # (tipo, média, desvio padrão)
    "carregamento":      ("normal", 1.64, 0.51),       # (tipo, média, desvio padrão)
    "basculamento":      ("normal", 0.92, 0.22),       # (tipo, média, desvio padrão)
    "fila_carregamento": ("exponencial", 0.59, None),  # (tipo, lambda, None)
    "fila_basculamento": ("exponencial", 0.27, None),  # (tipo, lambda, None)
}

# Faixas de consumo da máquina em L/h por nível operacional
FAIXAS_CONSUMO_LH = {
    "leve":   (11.0, 14.0),
    "medio":  (15.0, 18.5),
    "severo": (20.0, 24.0),
}

TANQUE_PADRAO_LITROS = 345.0
DURACAO_MANUTENCAO_CORRETIVA = 30.0


@dataclass
class ConfigSimulacao:
    id: str ="C1"
    seed: int = 42
    num_caminhoes: int = 5
    intervalo_geracao_patio: float = 2.0
    tempo_limite_operacao: float = 480.0
    combustivel_inicial: float = TANQUE_PADRAO_LITROS
    nivel_consumo: str = "medio"
    intervalo_manutencao_preventiva: float = 120.0
    duracao_manutencao_preventiva: float = 15.0
    prob_manutencao_corretiva: float = 0.15
    exibir_logs: bool = True
    output: str | None = None


def sortear_tempo(etapa: str) -> float:
    tipo, param1, param2 = DISTRIBUICOES[etapa]
    if tipo == "normal":
        # Truncado em 0.0 para evitar tempos negativos na distribuição normal
        return max(0.0, random.gauss(param1, param2))
    if tipo == "exponencial":
        return random.expovariate(param1)
    raise ValueError(f"Distribuição desconhecida: {tipo}")


def registrar_log(env: simpy.Environment, mensagem: str, exibir_logs: bool) -> None:
    if exibir_logs:
        print(f"[{env.now:7.2f} min] {mensagem}")


# ==============================================================================
# RECURSOS E ESTRUTURAS DO MODELO
# ==============================================================================
class Maquina:
    """Representa o recurso de carregamento com tanque, consumo por regime e manutenções."""

    def __init__(
        self,
        env: simpy.Environment,
        combustivel_inicial: float,
        nivel_consumo: str,
        duracao_preventiva: float,
    ):
        self.env = env
        # PriorityResource permite que manutenções assumam a máquina logo após o ciclo atual
        self.recurso = simpy.PriorityResource(env, capacity=1)
        self.combustivel = combustivel_inicial
        self.nivel_consumo = nivel_consumo
        self.duracao_preventiva = duracao_preventiva
        self.disponivel = combustivel_inicial > 0

        # Métricas de tempo e eventos
        self.tempo_ocioso = 0.0
        self.tempo_operando = 0.0
        self.tempo_manutencao_preventiva = 0.0
        self.tempo_manutencao_corretiva = 0.0
        self.qtd_manutencoes_preventivas = 0
        self.qtd_manutencoes_corretivas = 0

        self._inicio_ociosidade = 0.0
        self._ocupada = False

    def sortear_consumo_por_minuto(self) -> tuple[float, float]:
        min_lh, max_lh = FAIXAS_CONSUMO_LH[self.nivel_consumo]
        taxa_lh = random.uniform(min_lh, max_lh)
        return taxa_lh / 60.0, taxa_lh

    def iniciar_operacao(self) -> None:
        if not self._ocupada:
            self.tempo_ocioso += self.env.now - self._inicio_ociosidade
            self._ocupada = True

    def finalizar_operacao(self, duracao_real: float, taxa_por_minuto: float) -> None:
        self.tempo_operando += duracao_real
        self.combustivel = max(0.0, self.combustivel - duracao_real * taxa_por_minuto)
        if self.combustivel <= 0.0:
            self.disponivel = False
        self._ocupada = False
        self._inicio_ociosidade = self.env.now

    def encerrar_medicao(self) -> None:
        if not self._ocupada:
            self.tempo_ocioso += self.env.now - self._inicio_ociosidade

    def executar_manutencao_corretiva(self, exibir_logs: bool):
        # Prioridade 1 garante entrada imediata assim que o caminhão atual liberar o recurso
        with self.recurso.request(priority=1) as req:
            yield req
            if not self.disponivel:
                return
            self.qtd_manutencoes_corretivas += 1
            registrar_log(
                self.env,
                f"MANUTENÇÃO CORRETIVA iniciada ({DURACAO_MANUTENCAO_CORRETIVA:.2f} min) - máquina ociosa fora de operação.",
                exibir_logs,
            )
            yield self.env.timeout(DURACAO_MANUTENCAO_CORRETIVA)
            self.tempo_manutencao_corretiva += DURACAO_MANUTENCAO_CORRETIVA
            registrar_log(
                self.env,
                "MANUTENÇÃO CORRETIVA concluída - máquina liberada.",
                exibir_logs,
            )


# ==============================================================================
# PROCESSOS DO CICLO DE VIDA DO CAMINHÃO E MANUTENÇÃO PREVENTIVA
# ==============================================================================
def processo_manutencao_preventiva(
    env: simpy.Environment,
    maquina: Maquina,
    config: ConfigSimulacao,
):
    if config.intervalo_manutencao_preventiva <= 0:
        return

    try:
        while maquina.disponivel:
            yield env.timeout(config.intervalo_manutencao_preventiva)

            if not maquina.disponivel:
                break

            with maquina.recurso.request(priority=5) as req:
                yield req
                if not maquina.disponivel:
                    break
                maquina.qtd_manutencoes_preventivas += 1
                inicio_prev = env.now
                registrar_log(
                    env,
                    f"MANUTENÇÃO PREVENTIVA iniciada ({config.duracao_manutencao_preventiva:.2f} min) - máquina ociosa fora de operação.",
                    config.exibir_logs,
                )
                try:
                    yield env.timeout(config.duracao_manutencao_preventiva)
                    maquina.tempo_manutencao_preventiva += config.duracao_manutencao_preventiva
                    registrar_log(
                        env,
                        "MANUTENÇÃO PREVENTIVA concluída - máquina liberada.",
                        config.exibir_logs,
                    )
                except simpy.Interrupt:
                    maquina.tempo_manutencao_preventiva += env.now - inicio_prev
                    raise
    except simpy.Interrupt:
        pass


def processo_caminhao(
    env: simpy.Environment,
    caminhao_id: int,
    maquina: Maquina,
    recurso_manobra_basculamento: simpy.Resource,
    estatisticas: dict,
    config: ConfigSimulacao,
):
    nome = f"Caminhão {caminhao_id:02d}"
    registrar_log(env, f"{nome} gerado no [Pátio Vazio].", config.exibir_logs)

    try:
        while True:
            # 1. Movimento vazio
            t_mov_vazio = sortear_tempo("movimento_vazio")
            registrar_log(
                env,
                f"{nome} iniciou [Movimento Vazio] ({t_mov_vazio:.2f} min).",
                config.exibir_logs,
            )
            yield env.timeout(t_mov_vazio)

            # 2. Fila de carregamento (espera de recurso + tempo exponencial medido)
            entrada_fila = env.now
            registrar_log(env, f"{nome} chegou na [Fila de Carregamento].", config.exibir_logs)

            with maquina.recurso.request(priority=10) as req:
                yield req
                espera_recurso_carga = env.now - entrada_fila

                if not maquina.disponivel:
                    registrar_log(
                        env,
                        f"{nome} encontrou a máquina sem combustível e retornará ao [Pátio Vazio].",
                        config.exibir_logs,
                    )
                    break

                t_fila_carga = sortear_tempo("fila_carregamento")
                estatisticas["tempos_espera_recurso_carga"].append(espera_recurso_carga)
                estatisticas["tempos_fila_carregamento"].append(t_fila_carga)
                registrar_log(
                    env,
                    f"{nome} em [Fila/Manobra de Carregamento] ({t_fila_carga:.2f} min | espera recurso: {espera_recurso_carga:.2f} min).",
                    config.exibir_logs,
                )
                yield env.timeout(t_fila_carga)

                # 3. Carregamento
                t_carga_desejado = sortear_tempo("carregamento")
                taxa_min, taxa_lh = maquina.sortear_consumo_por_minuto()

                if taxa_min > 0:
                    tempo_max_combustivel = maquina.combustivel / taxa_min
                    t_carga_efetivo = min(t_carga_desejado, tempo_max_combustivel)
                else:
                    t_carga_efetivo = t_carga_desejado

                registrar_log(
                    env,
                    f"{nome} iniciou [Carregamento] ({t_carga_efetivo:.2f} min | consumo: {taxa_lh:.2f} L/h | comb.: {maquina.combustivel:.1f} L).",
                    config.exibir_logs,
                )
                maquina.iniciar_operacao()
                yield env.timeout(t_carga_efetivo)
                maquina.finalizar_operacao(t_carga_efetivo, taxa_min)

                if not maquina.disponivel:
                    registrar_log(
                        env,
                        "ALERTA: Combustível da máquina esgotado após o carregamento.",
                        config.exibir_logs,
                    )
                elif random.random() < config.prob_manutencao_corretiva:
                    # Agenda imediatamente com prioridade 1 para bloquear o próximo caminhão
                    env.process(maquina.executar_manutencao_corretiva(config.exibir_logs))

            # 4. Movimento cheio
            t_mov_cheio = sortear_tempo("movimento_cheio")
            registrar_log(
                env,
                f"{nome} iniciou [Movimento Cheio] ({t_mov_cheio:.2f} min).",
                config.exibir_logs,
            )
            yield env.timeout(t_mov_cheio)

            # 5. Fila / manobra de basculamento (1 caminhão por vez + tempo exponencial medido)
            entrada_fila_basc = env.now
            with recurso_manobra_basculamento.request() as req_basc:
                yield req_basc
                espera_recurso_basc = env.now - entrada_fila_basc
                t_fila_basc = sortear_tempo("fila_basculamento")

                estatisticas["tempos_espera_recurso_basc"].append(espera_recurso_basc)
                estatisticas["tempos_fila_basculamento"].append(t_fila_basc)
                registrar_log(
                    env,
                    f"{nome} em [Fila/Manobra de Basculamento] ({t_fila_basc:.2f} min | espera recurso: {espera_recurso_basc:.2f} min).",
                    config.exibir_logs,
                )
                yield env.timeout(t_fila_basc)

            # 6. Basculamento
            t_basculamento = sortear_tempo("basculamento")
            registrar_log(
                env,
                f"{nome} iniciou [Basculamento] ({t_basculamento:.2f} min).",
                config.exibir_logs,
            )
            yield env.timeout(t_basculamento)

            estatisticas["ciclos_concluidos"] += 1

            # 7. Critério de encerramento ou retorno ao movimento vazio
            if env.now >= config.tempo_limite_operacao or not maquina.disponivel:
                registrar_log(
                    env,
                    f"{nome} atingiu o critério de encerramento e retornou ao [Pátio Vazio].",
                    config.exibir_logs,
                )
                break
    finally:
        estatisticas["caminhoes_ativos"] -= 1
        if estatisticas["caminhoes_ativos"] == 0 and estatisticas["proc_preventiva"].is_alive:
            estatisticas["proc_preventiva"].interrupt()


def patio_vazio_gerador(
    env: simpy.Environment,
    maquina: Maquina,
    recurso_manobra_basculamento: simpy.Resource,
    estatisticas: dict,
    config: ConfigSimulacao,
):
    for i in range(1, config.num_caminhoes + 1):
        env.process(
            processo_caminhao(env, i, maquina, recurso_manobra_basculamento, estatisticas, config)
        )
        if config.intervalo_geracao_patio > 0 and i < config.num_caminhoes:
            yield env.timeout(config.intervalo_geracao_patio)


# ==============================================================================
# EXPORTAÇÃO CSV E PARSING DE LINHA DE COMANDO
# ==============================================================================
def salvar_resultados_csv(nome_arquivo: str, linha_dados: dict) -> str:
    caminho = nome_arquivo if nome_arquivo.lower().endswith(".csv") else f"{nome_arquivo}.csv"
    diretorio = os.path.dirname(caminho)
    if diretorio:
        os.makedirs(diretorio, exist_ok=True)

    arquivo_novo = not os.path.exists(caminho) or os.path.getsize(caminho) == 0

    with open(caminho, mode="a", newline="", encoding="utf-8-sig") as arquivo_csv:
        writer = csv.DictWriter(arquivo_csv, fieldnames=list(linha_dados.keys()))
        if arquivo_novo:
            writer.writeheader()
        writer.writerow(linha_dados)

    return caminho


def parse_bool(valor: str) -> bool:
    if isinstance(valor, bool):
        return valor
    v = valor.strip().lower()
    if v in ("true", "t", "1", "sim", "s", "yes", "y"):
        return True
    if v in ("false", "f", "0", "nao", "não", "n", "no"):
        return False
    raise argparse.ArgumentTypeError(f"Valor booleano inválido: '{valor}'. Use true ou false.")


def parse_nivel_consumo(valor: str) -> str:
    v = valor.strip().lower().replace("é", "e")
    if v in FAIXAS_CONSUMO_LH:
        return v
    raise argparse.ArgumentTypeError(
        f"Nível de consumo inválido: '{valor}'. Escolha entre: leve, medio, severo."
    )


def parse_probabilidade(valor: str) -> float:
    try:
        prob = float(valor)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Probabilidade inválida: '{valor}'.") from exc
    if not (0.0 <= prob <= 1.0):
        raise argparse.ArgumentTypeError(
            f"Probabilidade fora do intervalo [0.0, 1.0]: {prob}. Exemplo: use 0.05 para 5%."
        )
    return prob


def ler_argumentos() -> ConfigSimulacao:
    parser = argparse.ArgumentParser(
        description="Simulação discreta de ciclo de carregamento e basculamento de caminhões."
    )
    parser.add_argument(
        "--id", "--ID",
        dest="id",
        type=str,
        default="C1",
        help="Identificador do experimento/cenário para agrupamento no CSV (padrão: C1)",
    )
    parser.add_argument("--seed", type=int, default=42, help="Semente aleatória (padrão: 42)")
    parser.add_argument(
        "--num_caminhoes", "--num-caminhoes",
        dest="num_caminhoes",
        type=int,
        default=5,
        help="Quantidade de caminhões na frota (padrão: 5)",
    )
    parser.add_argument(
        "--intervalo_geracao_patio", "--intervalo-geracao-patio",
        dest="intervalo_geracao_patio",
        type=float,
        default=2.0,
        help="Intervalo (min) entre saídas iniciais do pátio vazio (padrão: 2.0)",
    )
    parser.add_argument(
        "--tempo_limite_operacao", "--tempo-limite-operacao",
        dest="tempo_limite_operacao",
        type=float,
        default=480.0,
        help="Tempo limite (min) para retorno ao pátio vazio (padrão: 480.0)",
    )
    parser.add_argument(
        "--combustivel_inicial", "--combustivel-inicial",
        dest="combustivel_inicial",
        type=float,
        default=TANQUE_PADRAO_LITROS,
        help="Capacidade/combustível inicial do tanque da máquina em litros (padrão: 345.0)",
    )
    parser.add_argument(
        "--nivel_consumo", "--nivel-consumo",
        dest="nivel_consumo",
        type=parse_nivel_consumo,
        default="medio",
        help="Nível de consumo da máquina: leve (11-14 L/h), medio (15-18.5 L/h) ou severo (20-24 L/h) (padrão: medio)",
    )
    parser.add_argument(
        "--intervalo_manutencao_preventiva", "--intervalo-manutencao-preventiva",
        dest="intervalo_manutencao_preventiva",
        type=float,
        default=120.0,
        help="Intervalo (min) entre manutenções preventivas da máquina (padrão: 120.0)",
    )
    parser.add_argument(
        "--duracao_manutencao_preventiva", "--duracao-manutencao-preventiva",
        dest="duracao_manutencao_preventiva",
        type=float,
        default=15.0,
        help="Duração (min) de cada manutenção preventiva da máquina (padrão: 15.0)",
    )
    parser.add_argument(
        "--prob_manutencao_corretiva", "--prob-manutencao-corretiva",
        dest="prob_manutencao_corretiva",
        type=parse_probabilidade,
        default=0.15,
        help="Probabilidade [0.0 a 1.0] de falha corretiva após cada carregamento (padrão: 0.15)",
    )
    parser.add_argument(
        "--exibir_logs", "--exibir-logs",
        dest="exibir_logs",
        type=parse_bool,
        nargs="?",
        const=True,
        default=True,
        help="Exibe logs evento a evento: true/false (padrão: true)",
    )
    parser.add_argument(
        "--output", "-o",
        dest="output",
        type=str,
        default=None,
        help="Nome do arquivo .csv para salvar/anexar as métricas da execução",
    )

    args = parser.parse_args()
    return ConfigSimulacao(**vars(args))


def executar_simulacao(config: ConfigSimulacao):
    random.seed(config.seed)
    env = simpy.Environment()

    maquina = Maquina(
        env=env,
        combustivel_inicial=config.combustivel_inicial,
        nivel_consumo=config.nivel_consumo,
        duracao_preventiva=config.duracao_manutencao_preventiva,
    )
    recurso_manobra_basculamento = simpy.Resource(env, capacity=1)

    estatisticas = {
        "ciclos_concluidos": 0,
        "caminhoes_ativos": config.num_caminhoes,
        "tempos_espera_recurso_carga": [],
        "tempos_fila_carregamento": [],
        "tempos_espera_recurso_basc": [],
        "tempos_fila_basculamento": [],
        "proc_preventiva": None,
    }

    estatisticas["proc_preventiva"] = env.process(
        processo_manutencao_preventiva(env, maquina, config)
    )
    env.process(
        patio_vazio_gerador(env, maquina, recurso_manobra_basculamento, estatisticas, config)
    )

    env.run()
    maquina.encerrar_medicao()

    esp_carga = estatisticas["tempos_espera_recurso_carga"]
    fila_carga = estatisticas["tempos_fila_carregamento"]
    esp_basc = estatisticas["tempos_espera_recurso_basc"]
    fila_basc = estatisticas["tempos_fila_basculamento"]

    media_esp_carga = sum(esp_carga) / len(esp_carga) if esp_carga else 0.0
    media_fila_carga = sum(fila_carga) / len(fila_carga) if fila_carga else 0.0
    media_esp_basc = sum(esp_basc) / len(esp_basc) if esp_basc else 0.0
    media_fila_basc = sum(fila_basc) / len(fila_basc) if fila_basc else 0.0

    print("\n" + "=" * 68)
    print("PARÂMETROS UTILIZADOS")
    print("=" * 68)
    print(
        f"seed={config.seed} | num_caminhoes={config.num_caminhoes} | "
        f"intervalo_patio={config.intervalo_geracao_patio} min | tempo_limite={config.tempo_limite_operacao} min"
    )
    print(
        f"tanque={config.combustivel_inicial} L | nivel_consumo={config.nivel_consumo} {FAIXAS_CONSUMO_LH[config.nivel_consumo]} L/h | "
        f"prob_corretiva={config.prob_manutencao_corretiva:.2f} ({config.prob_manutencao_corretiva * 100:.0f}%)"
    )
    print(
        f"preventiva=a cada {config.intervalo_manutencao_preventiva} min ({config.duracao_manutencao_preventiva} min)"
    )

    print("\n" + "=" * 68)
    print("RESUMO DA SIMULAÇÃO")
    print("=" * 68)
    print(f"Tempo total até retorno de todos ao pátio : {env.now:.2f} min")
    print(f"Ciclos completos realizados               : {estatisticas['ciclos_concluidos']}")
    print(f"Espera média por recurso (carregamento)   : {media_esp_carga:.2f} min")
    print(f"Tempo médio fila/manobra carregamento     : {media_fila_carga:.2f} min")
    print(f"Espera média por recurso (basculamento)   : {media_esp_basc:.2f} min")
    print(f"Tempo médio fila/manobra basculamento     : {media_fila_basc:.2f} min")
    print(f"Tempo operando da máquina                 : {maquina.tempo_operando:.2f} min")
    print(f"Tempo ocioso total da máquina             : {maquina.tempo_ocioso:.2f} min ({(maquina.tempo_ocioso / env.now) * 100:.1f}%)" if env.now > 0 else "Tempo ocioso total da máquina             : 0.00 min (0.0%)")
    print(f"  - Em manutenção preventiva ({maquina.qtd_manutencoes_preventivas:02d}x)       : {maquina.tempo_manutencao_preventiva:.2f} min")
    print(f"  - Em manutenção corretiva  ({maquina.qtd_manutencoes_corretivas:02d}x)       : {maquina.tempo_manutencao_corretiva:.2f} min")
    print(f"Combustível restante no tanque            : {maquina.combustivel:.2f} L")
    print("=" * 68)

    if config.output:
        linha_csv = {
            "ID": config.id,
            "Seed": config.seed,
            "Num_caminhoes": config.num_caminhoes,
            "Nivel_consumo": config.nivel_consumo,
            "Tempo total até retorno de todos ao pátio": round(env.now, 4),
            "Ciclos completos realizados": estatisticas["ciclos_concluidos"],
            "Espera média por recurso (carregamento)": round(media_esp_carga, 4),
            "Tempo médio fila/manobra carregamento": round(media_fila_carga, 4),
            "Espera média por recurso (basculamento)": round(media_esp_basc, 4),
            "Tempo médio fila/manobra basculamento": round(media_fila_basc, 4),
            "Tempo operando da máquina": round(maquina.tempo_operando, 4),
            "Tempo ocioso total da máquina": round(maquina.tempo_ocioso, 4),
            "Em manutenção preventiva (tempo)": round(maquina.tempo_manutencao_preventiva, 4),
            "Em manutenção corretiva (tempo)": round(maquina.tempo_manutencao_corretiva, 4),
            "Combustível restante no tanque": round(maquina.combustivel, 4),
        }
        caminho_salvo = salvar_resultados_csv(config.output, linha_csv)
        print(f"Resultados exportados para: {caminho_salvo}")


if __name__ == "__main__":
    configuracao = ler_argumentos()
    executar_simulacao(configuracao)
