import simpy
from dataclasses import dataclass, field

# Configuração
CONFIG = {
    "tempo_simulacao_h": 8,
    "numero_caminhoes": 6,
    "numero_carregadeiras": 1,
    "numero_pontos_descarga": 1,
    "capacidade_caminhao_t": 30,
    "semente": 42,

    # Tempos em minutos: (mínimo, mais provável, máximo)
    "manobra_carregamento": (1, 2, 3),
    "carregamento": (4, 5, 7),
    "transporte_carregado": (8, 10, 13),
    "manobra_descarga": (1, 1.5, 2),
    "descarregamento": (2, 3, 4),
    "retorno_vazio": (6, 8, 10),
}

# Classe do caminhão
@dataclass
class Caminhao:
    id: int
    estaVazio: bool

# Início da operação: entrada dos equipamentos no processo.

# Formação de filas: controle da espera dos equipamentos.

# Carregamento: operação de escavação e carregamento do material.

# Transporte: deslocamento do material até o destino.

# Descarregamento: liberação do equipamento após a descarga.

# Retorno: deslocamento para um novo ciclo de carregamento.

# Encerramento: cálculo da produção e dos tempos operacionais.