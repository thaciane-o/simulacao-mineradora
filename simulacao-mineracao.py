import argparse
import random
from dataclasses import dataclass
import simpy

#Exemplo de como executar o codigo:

#python main.py \
#  --seed 123 \
#  --num_caminhoes 8 \
#  --intervalo_geracao_patio 1.5 \
#  --tempo_limite_operacao 600 \
#  --combustivel_inicial 500 \
#  --consumo_por_minuto_carga 2.0 \
#  --exibir_logs true
#

# Distribuições triangulares (mínimo, moda, máximo) em minutos
TEMPOS = {
    "movimento_vazio":      (8.0, 10.0, 14.0),
    "manobra_carregamento": (1.0, 1.5, 2.5),
    "carregando":           (3.0, 4.0, 6.0),
    "movimento_cheio":      (10.0, 13.0, 18.0),
    "manobra_basculamento": (1.0, 2.0, 3.0),
    "basculamento":         (2.0, 3.0, 4.5),
}


@dataclass
class ConfigSimulacao:
    seed: int = 42
    num_caminhoes: int = 5
    intervalo_geracao_patio: float = 2.0
    tempo_limite_operacao: float = 480.0
    combustivel_inicial: float = 1000.0
    consumo_por_minuto_carga: float = 1.5
    exibir_logs: bool = True


def sortear_tempo(etapa: str) -> float:
    minimo, moda, maximo = TEMPOS[etapa]
    return random.triangular(minimo, maximo, moda)


def registrar_log(env: simpy.Environment, mensagem: str, exibir_logs: bool) -> None:
    if exibir_logs:
        print(f"[{env.now:7.2f} min] {mensagem}")


# ==============================================================================
# RECURSOS E ESTRUTURAS DO MODELO
# ==============================================================================
class Maquina:
    """Representa o recurso de carregamento com controle de combustível e ociosidade."""

    def __init__(
        self,
        env: simpy.Environment,
        combustivel_inicial: float,
        consumo_por_minuto_carga: float,
    ):
        self.env = env
        self.recurso = simpy.Resource(env, capacity=1)
        self.combustivel = combustivel_inicial
        self.consumo_por_minuto = consumo_por_minuto_carga
        self.disponivel = combustivel_inicial > 0

        # Métricas de tempo
        self.tempo_ocioso = 0.0
        self.tempo_operando = 0.0
        self._inicio_ociosidade = 0.0
        self._ocupada = False

    def iniciar_operacao(self) -> None:
        if not self._ocupada:
            self.tempo_ocioso += self.env.now - self._inicio_ociosidade
            self._ocupada = True

    def finalizar_operacao(self, duracao_real: float) -> None:
        self.tempo_operando += duracao_real
        self.combustivel = max(0.0, self.combustivel - duracao_real * self.consumo_por_minuto)
        if self.combustivel <= 0.0:
            self.disponivel = False
        self._ocupada = False
        self._inicio_ociosidade = self.env.now

    def encerrar_medicao(self) -> None:
        if not self._ocupada:
            self.tempo_ocioso += self.env.now - self._inicio_ociosidade


# ==============================================================================
# PROCESSOS DO CICLO DE VIDA DO CAMINHÃO
# ==============================================================================
def processo_caminhao(
    env: simpy.Environment,
    caminhao_id: int,
    maquina: Maquina,
    recurso_manobra_basculamento: simpy.Resource,
    estatisticas: dict,
    config: ConfigSimulacao,
):
    nome = f"Caminhão {caminhao_id:02d}"

    # 1. Processo: Pátio vazio (geração)
    registrar_log(env, f"{nome} gerado no [Pátio Vazio].", config.exibir_logs)

    while True:
        # 2. Processo: Movimento vazio
        t_mov_vazio = sortear_tempo("movimento_vazio")
        registrar_log(env, f"{nome} iniciou [Movimento Vazio] ({t_mov_vazio:.2f} min).", config.exibir_logs)
        yield env.timeout(t_mov_vazio)

        # 3. Processo: Fila de carregamento
        entrada_fila = env.now
        registrar_log(env, f"{nome} entrou na [Fila de Carregamento].", config.exibir_logs)

        with maquina.recurso.request() as req:
            yield req
            tempo_espera = env.now - entrada_fila
            estatisticas["tempos_fila_carregamento"].append(tempo_espera)

            if not maquina.disponivel:
                registrar_log(
                    env,
                    f"{nome} encontrou a máquina sem combustível e retornará ao [Pátio Vazio].",
                    config.exibir_logs,
                )
                break

            # 4. Processo: Manobra de carregamento
            t_manobra_carga = sortear_tempo("manobra_carregamento")
            registrar_log(
                env,
                f"{nome} iniciou [Manobra de Carregamento] ({t_manobra_carga:.2f} min | fila: {tempo_espera:.2f} min).",
                config.exibir_logs,
            )
            yield env.timeout(t_manobra_carga)

            # 5. Processo/Recurso: Carregando (enquanto a máquina estiver disponível)
            t_carga_desejado = sortear_tempo("carregando")
            if maquina.consumo_por_minuto > 0:
                tempo_max_combustivel = maquina.combustivel / maquina.consumo_por_minuto
                t_carga_efetivo = min(t_carga_desejado, tempo_max_combustivel)
            else:
                t_carga_efetivo = t_carga_desejado

            registrar_log(
                env,
                f"{nome} iniciou [Carregando] ({t_carga_efetivo:.2f} min | comb. máquina: {maquina.combustivel:.1f} L).",
                config.exibir_logs,
            )
            maquina.iniciar_operacao()
            yield env.timeout(t_carga_efetivo)
            maquina.finalizar_operacao(t_carga_efetivo)

            if not maquina.disponivel:
                registrar_log(
                    env,
                    "ALERTA: Combustível da máquina esgotado após o carregamento.",
                    config.exibir_logs,
                )

        # 6. Processo: Movimento cheio
        t_mov_cheio = sortear_tempo("movimento_cheio")
        registrar_log(env, f"{nome} iniciou [Movimento Cheio] ({t_mov_cheio:.2f} min).", config.exibir_logs)
        yield env.timeout(t_mov_cheio)

        # 7. Processo/Recurso: Manobra basculamento (1 caminhão por vez)
        entrada_fila_basc = env.now
        with recurso_manobra_basculamento.request() as req_basc:
            yield req_basc
            espera_basc = env.now - entrada_fila_basc
            estatisticas["tempos_fila_basculamento"].append(espera_basc)

            t_manobra_basc = sortear_tempo("manobra_basculamento")
            registrar_log(
                env,
                f"{nome} iniciou [Manobra Basculamento] ({t_manobra_basc:.2f} min | fila: {espera_basc:.2f} min).",
                config.exibir_logs,
            )
            yield env.timeout(t_manobra_basc)

        # 8. Processo: Basculamento
        t_basculamento = sortear_tempo("basculamento")
        registrar_log(env, f"{nome} iniciou [Basculamento] ({t_basculamento:.2f} min).", config.exibir_logs)
        yield env.timeout(t_basculamento)

        estatisticas["ciclos_concluidos"] += 1

        # 9. Decisão de fim de ciclo: retorna ao movimento vazio ou encerra no pátio vazio
        if env.now >= config.tempo_limite_operacao or not maquina.disponivel:
            registrar_log(
                env,
                f"{nome} atingiu o critério de encerramento e retornou ao [Pátio Vazio].",
                config.exibir_logs,
            )
            break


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
# PARSING DE LINHA DE COMANDO E EXECUÇÃO
# ==============================================================================
def parse_bool(valor: str) -> bool:
    if isinstance(valor, bool):
        return valor
    v = valor.strip().lower()
    if v in ("true", "t", "1", "sim", "s", "yes", "y"):
        return True
    if v in ("false", "f", "0", "nao", "não", "n", "no"):
        return False
    raise argparse.ArgumentTypeError(f"Valor booleano inválido: '{valor}'. Use true ou false.")


def ler_argumentos() -> ConfigSimulacao:
    parser = argparse.ArgumentParser(
        description="Simulação discreta de ciclo de carregamento e basculamento de caminhões."
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Semente do gerador de números aleatórios (padrão: 42)",
    )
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
        help="Intervalo em minutos entre saídas iniciais do pátio vazio (padrão: 2.0)",
    )
    parser.add_argument(
        "--tempo_limite_operacao", "--tempo-limite-operacao",
        dest="tempo_limite_operacao",
        type=float,
        default=480.0,
        help="Tempo limite em minutos para retorno ao pátio vazio (padrão: 480.0)",
    )
    parser.add_argument(
        "--combustivel_inicial", "--combustivel-inicial",
        dest="combustivel_inicial",
        type=float,
        default=1000.0,
        help="Combustível inicial da máquina em litros (padrão: 1000.0)",
    )
    parser.add_argument(
        "--consumo_por_minuto_carga", "--consumo-por-minuto-carga",
        dest="consumo_por_minuto_carga",
        type=float,
        default=1.5,
        help="Consumo de combustível por minuto de carregamento em L/min (padrão: 1.5)",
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

    args = parser.parse_args()
    return ConfigSimulacao(**vars(args))


def executar_simulacao(config: ConfigSimulacao):
    random.seed(config.seed)
    env = simpy.Environment()

    maquina = Maquina(env, config.combustivel_inicial, config.consumo_por_minuto_carga)
    recurso_manobra_basculamento = simpy.Resource(env, capacity=1)

    estatisticas = {
        "ciclos_concluidos": 0,
        "tempos_fila_carregamento": [],
        "tempos_fila_basculamento": [],
    }

    env.process(
        patio_vazio_gerador(env, maquina, recurso_manobra_basculamento, estatisticas, config)
    )
    env.run()
    maquina.encerrar_medicao()

    filas_carga = estatisticas["tempos_fila_carregamento"]
    filas_basc = estatisticas["tempos_fila_basculamento"]

    print("\n" + "=" * 60)
    print("PARÂMETROS UTILIZADOS")
    print("=" * 60)
    print(f"seed={config.seed} | num_caminhoes={config.num_caminhoes} | intervalo_patio={config.intervalo_geracao_patio} min")
    print(f"tempo_limite={config.tempo_limite_operacao} min | combustivel={config.combustivel_inicial} L | consumo={config.consumo_por_minuto_carga} L/min")

    print("\n" + "=" * 60)
    print("RESUMO DA SIMULAÇÃO")
    print("=" * 60)
    print(f"Tempo total até retorno de todos ao pátio : {env.now:.2f} min")
    print(f"Ciclos completos realizados               : {estatisticas['ciclos_concluidos']}")
    print(f"Tempo médio em fila de carregamento       : {sum(filas_carga)/len(filas_carga):.2f} min" if filas_carga else "Tempo médio em fila de carregamento       : 0.00 min")
    print(f"Tempo médio em fila de manobra bascul.    : {sum(filas_basc)/len(filas_basc):.2f} min" if filas_basc else "Tempo médio em fila de manobra bascul.    : 0.00 min")
    print(f"Tempo operando da máquina                 : {maquina.tempo_operando:.2f} min")
    print(f"Tempo ocioso da máquina                   : {maquina.tempo_ocioso:.2f} min ({(maquina.tempo_ocioso / env.now) * 100:.1f}%)" if env.now > 0 else "Tempo ocioso da máquina                   : 0.00 min (0.0%)")
    print(f"Combustível restante na máquina           : {maquina.combustivel:.2f} L")
    print("=" * 60)


if __name__ == "__main__":
    configuracao = ler_argumentos()
    executar_simulacao(configuracao)
