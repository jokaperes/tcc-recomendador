# Estruturas de dados usadas em todo o sistema (histórico, LOD, PPC e resultado), conferidas com Pydantic.

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from assistente.limites import MAX_OFERTAS, MAX_ITENS_HISTORICO, MAX_HORARIOS

# Componentes do PPC que não dependem de turma na LOD.
ATIVIDADES_PPC = {"Atividade (PPC)", "Estágio (PPC)", "TCC (PPC)", "Extensão (PPC)"}


# Situações do histórico do SIGECAD, como AP (aprovado), RP (reprovado) e MA (matriculado).
class Situacao(str, Enum):
    AP = "AP"
    APE = "APE"
    RP = "RP"
    MA = "MA"
    LEG = "LEG"
    DS = "DS"
    DC = "DC"
    RF = "RF"
    RN = "RN"
    OUTRA = "OUTRA"


# Motivos pelos quais uma disciplina pode ou não entrar na sugestão.
class Motivo(str, Enum):
    OK = "ok"
    JA_APROVADA = "ja_aprovada"
    EM_ANDAMENTO = "em_andamento"
    PREREQ_FALTANDO = "prereq_faltando"
    SEM_OFERTA = "sem_oferta"
    CHOQUE = "choque"
    CARGA = "carga"
    SLOT_PREENCHIDO = "slot_preenchido"
    DUPLICADA = "duplicada"
    NAO_CONFIRMADA = "nao_confirmada"
    TURNO = "turno"
    HORARIO_NAO_CONFIRMADO = "horario_nao_confirmado"


# Uma linha do histórico: disciplina, período, carga, nota e situação.
class ItemHistorico(BaseModel):
    codigo: Optional[str] = None
    nome: str = Field(min_length=1, max_length=256)
    periodo: str
    ch: int = 0
    ch_contabilizada: Optional[int] = None
    nota: Optional[float] = None
    situacao: Situacao
    tipo: str = "OBR"


# Histórico lido do PDF: curso, ingresso e disciplinas cursadas.
class Historico(BaseModel):
    curso: str = Field(min_length=1, max_length=256)
    codigo_curso: Optional[str] = None
    faculdade: str
    ano_ingresso: int
    semestre_ingresso: int
    itens: list[ItemHistorico] = Field(default_factory=list, max_length=MAX_ITENS_HISTORICO)
    ch_eletivas_projetos: int = Field(default=0, ge=0, le=10000)
    avisos: list[str] = Field(default_factory=list)


# Um horário de aula: dia da semana (0 = segunda) e hora de início e de fim.
class Intervalo(BaseModel):
    dia: int = Field(ge=0, le=6)
    inicio: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    fim: str = Field(pattern=r"^(?:(?:[01]\d|2[0-3]):[0-5]\d|24:00)$")

    @model_validator(mode="after")
    def conferir_ordem(self):
        if self.inicio >= self.fim:
            raise ValueError("O fim do horário deve ser posterior ao início.")
        return self


# Uma turma da LOD: disciplina, código, turma, carga e horários.
class Oferta(BaseModel):
    nome: str = Field(min_length=1, max_length=256)
    curso: str = Field(default="", max_length=256)
    fonte: str = Field(default="", max_length=256)
    codigo: Optional[str] = Field(default=None, max_length=32)
    turma: str = Field(default="", max_length=48)
    ch: int = Field(default=0, ge=0, le=10000)
    ppc: str = Field(default="", max_length=80)
    horarios: list[Intervalo] = Field(default_factory=list, max_length=MAX_HORARIOS)
    horarios_incompletos: bool = False
    observacao: Optional[str] = Field(default=None, max_length=2048)
    equivale_a: list[str] = Field(default_factory=list)


# Lista de oferta do semestre, com os turnos que o aluno pode cursar.
class LOD(BaseModel):
    curso: str = Field(max_length=256)
    periodo: str = Field(max_length=32)
    ofertas: list[Oferta] = Field(default_factory=list, max_length=MAX_OFERTAS)
    turnos: list[Literal["manha", "tarde", "noite"]] = Field(default_factory=lambda: ["manha", "tarde", "noite"], min_length=1, max_length=3)
    incluir_outros_cursos: bool = False
    fontes: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def conferir_turnos(self):
        if len(set(self.turnos)) != len(self.turnos):
            raise ValueError("Não repita os turnos disponíveis.")
        self.turnos = [t for t in ("manha", "tarde", "noite") if t in self.turnos]
        return self


# Uma disciplina do PPC: tipo, semestre ideal, carga e pré-requisitos.
class DisciplinaPPC(BaseModel):
    nome: str
    codigo: Optional[str] = None
    tipo: str = "OBR"
    natureza: str = "DIS"
    semestre_ideal: int = 1
    ch_total: int = 72
    pre_requisitos: list[str] = Field(default_factory=list)
    pre_requisitos_divergentes: list[str] = Field(default_factory=list)
    slot_optativa: bool = False
    slot_eletiva: bool = False
    slot_eixo_universidade: bool = False
    semestre_minimo: int = 0


# Projeto Pedagógico do Curso lido do JSON: disciplinas, cargas exigidas, equivalências e regras.
class PPC(BaseModel):
    curso: str
    versao: str
    unidade: str = ""
    grau: str = ""
    habilitacao: str = ""
    modalidade: str = ""
    unidade_carga: str = "horas_aula"
    semestralizacao_confiavel: bool = True
    componentes_sem_semestralizacao: list[str] = Field(default_factory=list)
    vigencia: str = ""
    vigencia_ingresso_min: Optional[str] = None
    vigencia_ingresso_max: Optional[str] = None
    disciplinas: list[DisciplinaPPC] = Field(default_factory=list)
    optativas: list[str] = Field(default_factory=list)
    eletivas: list[str] = Field(default_factory=list)
    cargas_opcionais: dict[str, int] = Field(default_factory=dict)
    ch_total: int = 0
    ch_optativas: int = 0
    ch_eletivas: int = 0
    ch_eixo: int = 0
    ch_atividades: int = 0
    ch_estagio: int = 0
    ch_tcc: int = 0
    ch_extensao: int = 0
    integralizacao_min: int = 0
    integralizacao_max: int = 0
    equivalencias: list[dict] = Field(default_factory=list)
    transicao: dict = Field(default_factory=dict)
    ch_max_semestre: int = 0
    optativa_excedente_eletiva: bool = False
    arquivo: str = ""
    arquivo_origem: str = ""
    catalogo_ativo: bool = True


# Resultado da conferência de uma disciplina: motivo e explicação.
class Diagnostico(BaseModel):
    motivo: Motivo
    detalhe: str
    prereqs_faltando: list[str] = Field(default_factory=list)


# Uma disciplina sugerida, alternativa ou bloqueada, com turma, horários e justificativa.
class Recomendacao(BaseModel):
    nome: str
    origem: str
    ch: int
    turma: str
    curso_oferta: str = ""
    fonte_oferta: str = ""
    horarios: list[Intervalo] = Field(default_factory=list)
    diagnostico: Diagnostico
    justificativa: str = ""
    equivale_a: list[str] = Field(default_factory=list)
    previsao: str = ""
    substituto: str = ""
    exemplos: list[str] = Field(default_factory=list)
    dica: str = ""


# Quanto o aluno já cumpriu de cada categoria (obrigatórias, optativas, eletivas etc.).
class ResumoCategoria(BaseModel):
    categoria: str
    exigida: int
    cumprida: int
    andamento: int
    falta: int
    pendentes: list[str] = Field(default_factory=list)


# Indicador parcial do ENADE: carga cumprida em relação ao mínimo.
class Enade(BaseModel):
    percentual: float
    ch_cumprida: int
    ch_minima: int
    situacao: str
    detalhe: str


# Projeção do semestre de conclusão curricular.
class Colacao(BaseModel):
    periodo: str
    semestres_restantes: int
    pendentes: list[str] = Field(default_factory=list)
    detalhe: str


# Tudo o que a página mostra depois da consulta.
class Resultado(BaseModel):
    variante: str
    curso: str
    ppc_curso: str = ""
    ppc_versao: str
    ppc_vigencia: str = ""
    periodo_lod: str
    turnos: list[str] = Field(default_factory=list)
    fontes_oferta: list[str] = Field(default_factory=list)
    incluir_outros_cursos: bool = False
    recomendadas: list[Recomendacao]
    alternativas: list[Recomendacao] = Field(default_factory=list)
    a_confirmar: list[Recomendacao] = Field(default_factory=list)
    omissoes: list[Recomendacao] = Field(default_factory=list)
    ch_limite: int = 0
    pendencias: list[Recomendacao] = Field(default_factory=list)
    bloqueadas: list[Recomendacao]
    categorias: list[ResumoCategoria] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    ch_sugerida: int = 0
    enade: Optional[Enade] = None
    colacao: Optional[Colacao] = None
    modelo: str = ""
    provedor: str = ""

    @property
    def ch_atividades(self) -> int:
        return sum(d.ch for d in self.recomendadas if d.origem in ATIVIDADES_PPC)

    @property
    def ch_componentes_regulares(self) -> int:
        return self.ch_sugerida - self.ch_atividades
