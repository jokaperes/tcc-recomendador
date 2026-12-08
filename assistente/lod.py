# Regras sobre turmas da LOD: horários, turnos e choque de horário.

from __future__ import annotations

from assistente.limites import LimiteDocumento, MAX_HORARIOS
from assistente.modelos import Diagnostico, Intervalo, LOD, Motivo, Oferta
from assistente.nomes import chave

# Nomes de dias aceitos na LOD (0 = segunda).
DIA = {
    "seg": 0, "segunda": 0, "segunda-feira": 0,
    "ter": 1, "terca": 1, "terça": 1, "terça-feira": 1, "terca-feira": 1,
    "qua": 2, "quarta": 2, "quarta-feira": 2,
    "qui": 3, "quinta": 3, "quinta-feira": 3,
    "sex": 4, "sexta": 4, "sexta-feira": 4,
    "sab": 5, "sáb": 5, "sabado": 5, "sábado": 5,
    "dom": 6, "domingo": 6,
}

# Turnos em minutos: manhã antes das 12h, tarde das 12h às 18h, noite das 18h às 24h.
TURNOS = {"manha": (0, 12 * 60), "tarde": (12 * 60, 18 * 60), "noite": (18 * 60, 24 * 60)}


# "07:30" vira 450.
def minutos(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


# Duas turmas têm aula no mesmo dia e horário?
def oferta_choca(a: Oferta, b: Oferta) -> bool:
    return any(x.dia == y.dia and x.inicio < y.fim and y.inicio < x.fim for x in a.horarios for y in b.horarios)


# Bloqueia a turma se ela tiver aula fora dos turnos escolhidos pelo aluno
# ou se o horário estiver incompleto.
def conferir_turnos(oferta: Oferta, lod: LOD, *, atividade: bool = False) -> Diagnostico | None:
    if len(lod.turnos) == 3 or (atividade and not oferta.horarios):
        return None
    if oferta.horarios_incompletos:
        return Diagnostico(motivo=Motivo.HORARIO_NAO_CONFIRMADO,
                           detalhe="Parte dos horários desta turma não foi informada. Não foi possível confirmar a compatibilidade com seus turnos.")
    if not oferta.horarios:
        return Diagnostico(motivo=Motivo.HORARIO_NAO_CONFIRMADO,
                           detalhe="A turma não informa horários suficientes para confirmar sua disponibilidade.")
    for horario in oferta.horarios:
        inicio, fim = minutos(horario.inicio), minutos(horario.fim)
        coberto = sum(max(0, min(fim, TURNOS[t][1]) - max(inicio, TURNOS[t][0])) for t in lod.turnos)
        if coberto != fim - inicio:
            return Diagnostico(motivo=Motivo.TURNO, detalhe="A turma tem aulas fora dos turnos que você selecionou.")
    return None


def _diferem(a, b) -> bool:
    return bool(a and b and a != b)


# Compara códigos ignorando zeros à esquerda.
def codigos_diferem(a: str | None, b: str | None) -> bool:
    return bool(a and b and a.lstrip("0") != b.lstrip("0"))


# Junta as linhas da mesma turma. Recusa a LOD se a mesma turma tiver código,
# carga ou horário diferentes entre os arquivos.
def reunir_turmas(lod: LOD) -> LOD:
    turmas = {}
    for oferta in lod.ofertas:
        identificador = (chave(oferta.nome), oferta.turma, oferta.ppc, chave(oferta.curso), oferta.fonte)
        turma = turmas.get(identificador)
        if turma is None:
            turmas[identificador] = oferta.model_copy(deep=True)
            continue
        if codigos_diferem(turma.codigo, oferta.codigo):
            raise ValueError(f"A turma {oferta.turma} de {oferta.nome} tem códigos diferentes na LOD. Confira o arquivo.")
        turma.codigo = turma.codigo or oferta.codigo
        if _diferem(turma.ch, oferta.ch):
            raise ValueError(f"A turma {oferta.turma} de {oferta.nome} tem cargas diferentes na LOD.")
        turma.ch = turma.ch or oferta.ch
        turma.horarios_incompletos = (
            turma.horarios_incompletos or oferta.horarios_incompletos
            or bool(turma.horarios) != bool(oferta.horarios)
        )
        for horario in oferta.horarios:
            if horario not in turma.horarios:
                if len(turma.horarios) >= MAX_HORARIOS:
                    raise LimiteDocumento("A turma excede o limite de 24 intervalos de horário.")
                turma.horarios.append(horario)
    por_turma = {}
    for oferta in turmas.values():
        anteriores = por_turma.setdefault((chave(oferta.nome), oferta.turma, oferta.ppc, chave(oferta.curso)), [])
        for anterior in anteriores:
            if not anterior.fonte or not oferta.fonte or anterior.fonte == oferta.fonte:
                continue
            if codigos_diferem(anterior.codigo, oferta.codigo):
                raise ValueError(f"Os arquivos informam códigos diferentes para a turma {oferta.turma} de {oferta.nome}. Confira as ofertas.")
            if _diferem(anterior.ch, oferta.ch):
                raise ValueError(f"Os arquivos informam cargas diferentes para a turma {oferta.turma} de {oferta.nome}. Confira as ofertas.")
            if _diferem({(h.dia, h.inicio, h.fim) for h in anterior.horarios}, {(h.dia, h.inicio, h.fim) for h in oferta.horarios}):
                raise ValueError(f"Os arquivos informam horários diferentes para a turma {oferta.turma} de {oferta.nome}. Confira as ofertas.")
        anteriores.append(oferta)
    return lod.model_copy(update={"ofertas": list(turmas.values())})


def _aulas(horario: Intervalo) -> int:
    return int((minutos(horario.fim) - minutos(horario.inicio)) / 50 + 0.2)


# Quando a LOD não informa a turma e os horários somam mais aulas que a carga semanal
# (carga dividida por 18 semanas), separa os horários em turmas diferentes.
def separar_turmas(oferta: Oferta) -> list[Oferta]:
    if oferta.turma or oferta.ch <= 0 or oferta.horarios_incompletos or len(oferta.horarios) < 2:
        return [oferta]
    semanais = round(oferta.ch / 18)
    if semanais <= 0 or sum(_aulas(h) for h in oferta.horarios) <= semanais:
        return [oferta]
    grupos: dict[tuple[str, str], list[Intervalo]] = {}
    for horario in sorted(oferta.horarios, key=lambda h: (h.dia, h.inicio, h.fim)):
        grupos.setdefault((horario.inicio, horario.fim), []).append(horario)
    turmas, sobra = [], []
    for grupo in grupos.values():
        if all(_aulas(h) >= semanais for h in grupo):
            turmas.extend([h] for h in grupo)
        elif sum(_aulas(h) for h in grupo) == semanais:
            turmas.append(grupo)
        else:
            sobra.extend(grupo)
    if sobra:
        if sum(_aulas(h) for h in sobra) != semanais:
            return [oferta]
        turmas.append(sobra)
    if len(turmas) < 2:
        return [oferta]
    return [oferta.model_copy(update={"turma": str(numero), "horarios": horarios}) for numero, horarios in enumerate(turmas, 1)]
