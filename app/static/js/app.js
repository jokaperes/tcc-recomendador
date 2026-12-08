// Comportamento da página: termo de uso, envio dos arquivos, prévia da IA e comparação entre versões.

"use strict";

var estadoPrivacidade = {
  aceito: document.body.dataset.aceito === "true",
  versao: document.body.dataset.versaoTermo
};
var consultaAtiva = null;
var temporizadorPrivacidade = null;
var consultasSalvas = {};
var revisaoArquivos = 0;
var copiasArquivos = new Map();
var termo = document.getElementById("termo-aceitacao");
var formularioTermo = document.getElementById("form-termo");

function mensagemPrivacidade(texto) {
  document.getElementById("status-privacidade").textContent = texto;
}

function limparAvisosConsulta() {
  var erro = document.getElementById("erro-consulta");
  var status = document.getElementById("status-consulta");
  if (erro) erro.hidden = true;
  if (status) status.hidden = true;
}

function mostrarStatusConsulta(texto) {
  var status = document.getElementById("status-consulta");
  if (!status) return;
  document.getElementById("mensagem-status-consulta").textContent = texto;
  status.hidden = false;
}

function mensagemFalha(falha, padrao) {
  if (falha instanceof TypeError) return "A conexão com o site falhou. Confira a internet e tente de novo. Se continuar, escolha o PDF do histórico de novo.";
  return falha.message || padrao;
}

// Copia o arquivo escolhido para a memória, para o envio não falhar se o original for movido ou alterado.
function copiarArquivos(campo) {
  var originais = Array.from(campo.files);
  var copias = Promise.all(originais.map(function (arquivo) {
    return arquivo.arrayBuffer().then(function (dados) { return new File([dados], arquivo.name, {type: arquivo.type, lastModified: arquivo.lastModified}); });
  }));
  copias.catch(function () {});
  copiasArquivos.set(campo, {originais: originais, copias: copias});
}

// Cancela a consulta em andamento e limpa formulário, avisos e resultados.
function limparConsulta() {
  if (consultaAtiva) consultaAtiva.abort();
  copiasArquivos.clear();
  var formulario = document.getElementById("form-consulta");
  if (formulario) formulario.reset();
  limparAvisosConsulta();
  atualizarOfertasExternas();
  mostrarOfertaCurso(false);
  document.querySelectorAll(".nome-arquivo").forEach(function (nome) { nome.textContent = "Nenhum arquivo"; });
  document.querySelectorAll(".arquivo.preenchido").forEach(function (rotulo) { rotulo.classList.remove("preenchido"); });
  descartarResultados();
  atualizarVariante();
}

// Libera ou bloqueia o formulário conforme o termo e limpa tudo quando a sessão expira.
function aplicarPrivacidade(estado) {
  estadoPrivacidade = estado;
  document.body.dataset.aceito = estado.aceito ? "true" : "false";
  var campos = document.getElementById("campos-consulta");
  if (campos) campos.disabled = !estado.aceito || consultaAtiva !== null;
  atualizarVariante();
  clearTimeout(temporizadorPrivacidade);
  if (estado.aceito && estado.expira_em) {
    temporizadorPrivacidade = setTimeout(function () {
      limparConsulta();
      aplicarPrivacidade({aceito: false, versao: estado.versao});
      mensagemPrivacidade("A sessão expirou.");
      if (document.body.dataset.pagina === "consulta") abrirTermo();
    }, Math.max(0, Date.parse(estado.expira_em) - Date.now()));
  }
}

// Abre a janela do termo de uso.
function abrirTermo() {
  document.getElementById("aceite-local").checked = !!estadoPrivacidade.aceito;
  document.getElementById("aceite-acerto").checked = !!estadoPrivacidade.registrar_acerto;
  document.getElementById("aceitar-termo").disabled = !estadoPrivacidade.aceito;
  document.getElementById("erro-termo").hidden = true;
  if (!termo.open) termo.showModal();
  var titulo = document.getElementById("titulo-termo");
  if (titulo) { titulo.setAttribute("tabindex", "-1"); titulo.focus(); }
}

// Pergunta ao servidor se o termo continua aceito.
async function atualizarPrivacidade() {
  var resposta = await fetch("/privacidade/estado", {cache: "no-store"});
  if (!resposta.ok) throw new Error("Não foi possível conferir a autorização.");
  var estado = await resposta.json();
  if (estadoPrivacidade.aceito && (!estado.aceito || (estadoPrivacidade.comprovante && estado.comprovante !== estadoPrivacidade.comprovante))) limparConsulta();
  aplicarPrivacidade(estado);
  return estado;
}

function vincularAberturaTermo() {
  document.querySelectorAll("[data-abrir-termo]").forEach(function (botao) {
    botao.addEventListener("click", abrirTermo);
  });
}

// Cancela o aceite no servidor e limpa a consulta.
async function encerrarAutorizacao() {
  var resposta = await fetch("/privacidade/revogar", {method: "POST"});
  if (!resposta.ok) throw new Error("Não foi possível concluir. Tente novamente.");
  limparConsulta();
  aplicarPrivacidade(await resposta.json());
}

// Envia o aceite do termo.
formularioTermo.addEventListener("submit", async function (evento) {
  evento.preventDefault();
  var botao = document.getElementById("aceitar-termo");
  var erro = document.getElementById("erro-termo");
  botao.disabled = true;
  botao.dataset.enviando = "true";
  botao.textContent = "Registrando…";
  erro.hidden = true;
  try {
    var resposta = await fetch("/privacidade/consentimento", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        versao: document.body.dataset.versaoTermo,
        tratamento_local: document.getElementById("aceite-local").checked,
        registrar_acerto: document.getElementById("aceite-acerto").checked
      })
    });
    var estado = await resposta.json();
    if (!resposta.ok) throw new Error(estado.erro || "Não foi possível registrar a autorização.");
    limparConsulta();
    aplicarPrivacidade(estado);
    termo.close();
    mensagemPrivacidade("");
    var primeiroCampo = document.querySelector("input[name=historico]");
    if (primeiroCampo) primeiroCampo.focus();
  } catch (falha) {
    erro.textContent = mensagemFalha(falha, "Não foi possível concluir.");
    erro.hidden = false;
  } finally {
    delete botao.dataset.enviando;
    botao.textContent = "Aceitar e continuar";
    botao.disabled = !document.getElementById("aceite-local").checked;
  }
});

document.getElementById("aceite-local").addEventListener("change", function () {
  var botao = document.getElementById("aceitar-termo");
  botao.disabled = !this.checked || botao.dataset.enviando === "true";
});

// Recusar o termo apaga a autorização.
document.getElementById("recusar-termo").addEventListener("click", async function () {
  try {
    await encerrarAutorizacao();
    termo.close();
    mensagemPrivacidade("");
  } catch (falha) {
    var erro = document.getElementById("erro-termo");
    erro.textContent = mensagemFalha(falha, "Não foi possível concluir.");
    erro.hidden = false;
  }
});

// Ajusta o texto do botão e o aviso da IA conforme a versão escolhida (a V1 não usa IA).
function atualizarVariante() {
  var variante = document.querySelector("select[name=variante]");
  if (!variante) return;
  var externo = variante.value !== "v1";
  document.getElementById("consulta-privacidade").hidden = !externo;
  document.getElementById("autorizar-transferencia").value = externo ? "true" : "false";
  var botao = document.getElementById("btn-enviar");
  if (!consultaAtiva) botao.textContent = externo ? (consultasSalvas[variante.value] ? "Autorizar nova consulta com a IA" : "Autorizar e consultar a IA") : (consultasSalvas[variante.value] ? "Consultar novamente" : "Consultar sugestões");
  botao.disabled = !estadoPrivacidade.aceito || consultaAtiva !== null;
}

// Arquivos ou turnos mudaram: descarta os resultados guardados.
function descartarResultados() {
  consultasSalvas = {};
  revisaoArquivos += 1;
  var saida = document.getElementById("saida-consulta");
  if (saida) saida.replaceChildren();
  mostrarConsultasSalvas();
  compactarFormulario(false);
}

// Mostra os botões das versões já consultadas com os mesmos arquivos.
function mostrarConsultasSalvas() {
  var painel = document.getElementById("consultas-salvas");
  if (!painel) return;
  var versoes = Object.keys(consultasSalvas).sort();
  painel.hidden = versoes.length === 0;
  var botoes = document.getElementById("consultas-versoes");
  var atual = document.querySelector("select[name=variante]");
  botoes.replaceChildren();
  versoes.forEach(function (versao) {
    var botao = document.createElement("button");
    botao.type = "button";
    botao.className = "botao-versao";
    botao.textContent = versao.toUpperCase();
    botao.setAttribute("aria-label", "Abrir resultado salvo da " + versao.toUpperCase());
    botao.setAttribute("aria-pressed", atual && atual.value === versao ? "true" : "false");
    botao.addEventListener("click", function () {
      var seletor = document.querySelector("select[name=variante]");
      seletor.value = versao;
      seletor.dispatchEvent(new Event("change"));
    });
    botoes.append(botao);
  });
}

// Resumo dos arquivos e turnos, mostrado com o formulário recolhido.
function resumoConsulta(formulario) {
  var nomes = function (seletor) { var campo = formulario.querySelector(seletor); return campo && !campo.disabled ? Array.from(campo.files).map(function (a) { return a.name; }) : []; };
  var historico = nomes("input[name=historico]");
  var ofertas = nomes("input[name=lod]").concat(nomes("input[name=lods_externas]"));
  var turnos = Array.from(formulario.querySelectorAll("input[name=turnos]:checked")).map(function (c) { return c.closest(".turno").querySelector("strong").textContent; });
  var partes = [historico.length ? historico[0] : "Histórico enviado"];
  if (ofertas.length) partes.push(ofertas.join(", "));
  if (formulario.querySelector("#incluir-outros-cursos").checked) partes.push("com outros cursos");
  return {arquivos: partes.join(" · "), turnos: turnos.join(", ")};
}

function compactarFormulario(compacto) {
  var formulario = document.getElementById("form-consulta");
  var resumo = document.getElementById("resumo-consulta");
  if (!formulario || !resumo) return;
  if (compacto) {
    var dados = resumoConsulta(formulario);
    var texto = document.getElementById("texto-resumo-consulta");
    var turnos = document.createElement("span");
    turnos.textContent = " · " + dados.turnos;
    texto.replaceChildren(document.createTextNode(dados.arquivos), turnos);
  }
  formulario.classList.toggle("compacta", compacto);
  resumo.hidden = !compacto;
}

function expandirFormulario(alvo) {
  compactarFormulario(false);
  var destino = document.querySelector(alvo || "#etapa-arquivos");
  if (!destino) return;
  destino.setAttribute("tabindex", "-1");
  destino.focus({preventScroll: true});
  destino.scrollIntoView({block: "center", behavior: "auto"});
}

// Guarda o resultado da versão para comparar com as outras.
function guardarResultado(variante) {
  var saida = document.getElementById("saida-consulta");
  var resultado = saida.querySelector(".resultado");
  if (!resultado || saida.querySelector(".erro") || resultado.dataset.variante !== variante) return;
  consultasSalvas[variante] = {conteudo: saida.cloneNode(true)};
  mostrarConsultasSalvas();
  compactarFormulario(true);
  marcarDiferencas();
}

// Marca as disciplinas que só aparecem nesta versão e lista as que aparecem só nas outras.
function marcarDiferencas() {
  var resultado = document.querySelector("#saida-consulta .resultado");
  var coluna = resultado && resultado.querySelector(".coluna-sugestoes");
  if (!coluna) return;
  var atual = resultado.dataset.variante;
  var nomes = function (raiz) { return Array.from(raiz.querySelectorAll(".coluna-sugestoes > article.disc[data-nome]")).map(function (card) { return card.dataset.nome; }); };
  var outras = Object.keys(consultasSalvas).filter(function (versao) { return versao !== atual; }).sort();
  if (!outras.length) return;
  var porVersao = {};
  outras.forEach(function (versao) { porVersao[versao] = nomes(consultasSalvas[versao].conteudo); });
  var aqui = nomes(resultado);
  coluna.querySelectorAll(":scope > article.disc[data-nome]").forEach(function (card) {
    if (outras.some(function (versao) { return porVersao[versao].includes(card.dataset.nome); })) return;
    var selo = document.createElement("span");
    selo.className = "so-nesta";
    selo.textContent = "só na " + atual.toUpperCase();
    card.querySelector("h4").append(" ", selo);
  });
  var faltam = {};
  outras.forEach(function (versao) {
    porVersao[versao].forEach(function (nome) { if (!aqui.includes(nome)) (faltam[nome] = faltam[nome] || []).push(versao.toUpperCase()); });
  });
  var ausentes = Object.keys(faltam);
  if (!ausentes.length) return;
  var nota = document.createElement("p");
  nota.className = "comparacao-versoes";
  nota.textContent = "Nas outras versões salvas, mas não nesta: " + ausentes.map(function (nome) { return nome + " (" + faltam[nome].join(", ") + ")"; }).join("; ") + ".";
  coluna.insertBefore(nota, coluna.querySelector(":scope > article.disc, :scope > .vazio"));
}

// Mostra o resultado salvo da versão escolhida, se houver.
function mostrarVersaoSelecionada() {
  var seletor = document.querySelector("select[name=variante]");
  var saida = document.getElementById("saida-consulta");
  if (!seletor || !saida) return;
  limparAvisosConsulta();
  var salva = consultasSalvas[seletor.value];
  saida.replaceChildren();
  var temSalvas = Object.keys(consultasSalvas).length > 0;
  if (salva) Array.from(salva.conteudo.childNodes).forEach(function (node) { saida.append(node.cloneNode(true)); });
  else if (temSalvas) {
    var aviso = document.createElement("p");
    aviso.className = "versao-pendente";
    aviso.textContent = seletor.options[seletor.selectedIndex].text.split(" · ")[0] + " ainda não foi consultada com estes arquivos.";
    saida.append(aviso);
  }
  marcarDiferencas();
  mostrarConsultasSalvas();
  compactarFormulario(temSalvas);
  atualizarVariante();
}

// Mostra o erro e leva o aluno ao campo que precisa revisar.
function mostrarErroConsulta(mensagem, destino) {
  var saida = document.getElementById("saida-consulta");
  saida.replaceChildren();
  compactarFormulario(false);
  var aviso = document.getElementById("erro-consulta");
  document.getElementById("mensagem-erro-consulta").textContent = mensagem.replace(/\bLOD\b/g, "lista de ofertas");
  document.getElementById("revisar-consulta").href = destino || "#etapa-arquivos";
  aviso.hidden = false;
  aviso.focus();
  aviso.scrollIntoView({block: "center", behavior: "auto"});
}

// Mostra o campo de LODs de outros cursos só quando a opção está marcada.
function atualizarOfertasExternas() {
  var opcao = document.getElementById("incluir-outros-cursos");
  var painel = document.getElementById("ofertas-adicionais");
  if (!opcao || !painel) return;
  var campo = painel.querySelector("input[type=file]");
  painel.hidden = !opcao.checked;
  campo.disabled = !opcao.checked;
  if (!opcao.checked) {
    campo.value = "";
    painel.querySelector(".nome-arquivo").textContent = "Nenhum arquivo";
    painel.querySelector(".arquivo").classList.remove("preenchido");
  }
}

// Abre ou fecha o campo para enviar a LOD do próprio curso.
function mostrarOfertaCurso(aberta) {
  var botao = document.getElementById("alternar-oferta-curso");
  var painel = document.getElementById("oferta-curso");
  if (!botao || !painel) return;
  var campo = painel.querySelector("input[type=file]");
  painel.hidden = !aberta;
  campo.disabled = !aberta;
  document.getElementById("texto-oferta-propria").hidden = !aberta;
  botao.setAttribute("aria-expanded", String(aberta));
  botao.textContent = aberta ? botao.dataset.fechar : botao.dataset.abrir;
  if (!aberta) {
    campo.value = "";
    painel.querySelector(".nome-arquivo").textContent = "Nenhum arquivo";
    painel.querySelector(".arquivo").classList.remove("preenchido");
  }
}

// Liga os eventos do formulário e faz o envio da consulta. Na V2 a V4, primeiro prepara a prévia
// no servidor e só depois envia a consulta com a IA.
function prepararFormulario() {
  var formulario = document.getElementById("form-consulta");
  if (!formulario) return;
  formulario.querySelector("select[name=variante]").addEventListener("change", mostrarVersaoSelecionada);
  document.getElementById("limpar-arquivos").addEventListener("click", limparConsulta);
  if (document.getElementById("alternar-oferta-curso")) document.getElementById("alternar-oferta-curso").addEventListener("click", function () {
    var aberta = this.getAttribute("aria-expanded") !== "true";
    mostrarOfertaCurso(aberta);
    descartarResultados();
    if (aberta) document.getElementById("oferta-curso").querySelector("input[type=file]").focus();
  });
  document.getElementById("alterar-consulta").addEventListener("click", function () { expandirFormulario("#etapa-arquivos"); });
  document.addEventListener("click", function (evento) {
    var link = evento.target.closest && evento.target.closest("#saida-consulta a[href='#etapa-arquivos']");
    if (!link) return;
    evento.preventDefault();
    expandirFormulario("#etapa-arquivos");
  });
  document.getElementById("revisar-consulta").addEventListener("click", function (evento) {
    var alvo = document.querySelector(this.getAttribute("href"));
    if (!alvo) return;
    evento.preventDefault();
    alvo.setAttribute("tabindex", "-1");
    alvo.focus();
    alvo.scrollIntoView({block: "center", behavior: "auto"});
  });
  formulario.querySelectorAll("input[name=turnos], input[name=incluir_outros_cursos]").forEach(function (campo) {
    campo.addEventListener("change", function () { atualizarOfertasExternas(); descartarResultados(); });
  });
  formulario.querySelectorAll("input[type=file]").forEach(function (campo) {
    campo.addEventListener("invalid", function () { campo.setCustomValidity("Selecione um arquivo."); });
    campo.addEventListener("change", function () {
      campo.setCustomValidity("");
      copiarArquivos(campo);
      campo.closest(".drop").querySelector(".nome-arquivo").textContent = campo.files.length ? Array.from(campo.files).map(function (arquivo) { return arquivo.name; }).join(", ") : "Nenhum arquivo";
      var rotulo = campo.closest(".arquivo");
      if (rotulo) rotulo.classList.toggle("preenchido", campo.files.length > 0);
      descartarResultados();
    });
  });
  // Confere turnos, quantidade e tamanho dos arquivos antes de enviar.
  formulario.addEventListener("submit", async function (evento) {
    evento.preventDefault();
    if (consultaAtiva) return;
    limparAvisosConsulta();
    if (!formulario.querySelector("input[name=turnos]:checked")) { mostrarErroConsulta("Selecione pelo menos um turno disponível.", "#etapa-turnos"); return; }
    var arquivos = Array.from(formulario.querySelectorAll("input[type=file]:not(:disabled)")).flatMap(function (campo) { return Array.from(campo.files); });
    var ofertas = arquivos.filter(function (arquivo) { return arquivo !== formulario.querySelector("input[name=historico]").files[0]; });
    var principais = formulario.querySelector("input[name=lod]").files.length;
    if (ofertas.length > 4) { mostrarErroConsulta("Selecione até quatro listas de oferta."); return; }
    if (!principais && !formulario.dataset.ofertasGuardadas) { mostrarErroConsulta("Selecione de uma a quatro listas de oferta."); return; }
    if (arquivos.some(function (a) { return a.size > 8 * 1024 * 1024; }) || arquivos.reduce(function (soma, a) { return soma + a.size; }, 0) > 16 * 1024 * 1024) { mostrarErroConsulta("Use até 8 MB por arquivo e até 16 MB no total."); return; }
    var variante = formulario.querySelector("select[name=variante]").value;
    var envio = new FormData(formulario);
    formulario.querySelectorAll("input[type=file]").forEach(function (campo) { if (!campo.files.length) envio.delete(campo.name); });
    var camposArquivo = Array.from(formulario.querySelectorAll("input[type=file]:not(:disabled)"));
    var revisao = revisaoArquivos;
    var controlador = new AbortController();
    consultaAtiva = controlador;
    aplicarPrivacidade(estadoPrivacidade);
    var botao = document.getElementById("btn-enviar");
    botao.disabled = true;
    botao.dataset.carregando = "true";
    botao.textContent = "Consultando " + variante.toUpperCase() + "…";
    mostrarStatusConsulta("Conferindo a autorização da consulta…");
    var saida = document.getElementById("saida-consulta");
    saida.setAttribute("aria-busy", "true");
    try {
      for (var campo of camposArquivo) {
        var copia = copiasArquivos.get(campo);
        var atuais = Array.from(campo.files);
        if (!atuais.length || !copia || copia.originais.length !== atuais.length || copia.originais.some(function (arquivo, i) { return arquivo !== atuais[i]; })) continue;
        var copias;
        try { copias = await copia.copias; }
        catch (erroLeitura) { throw new Error("Não foi possível ler " + atuais.map(function (arquivo) { return arquivo.name; }).join(", ") + ". Escolha o arquivo de novo."); }
        envio.delete(campo.name);
        copias.forEach(function (arquivo) { envio.append(campo.name, arquivo); });
      }
      var estado = await atualizarPrivacidade();
      if (!estado.aceito) { abrirTermo(); return; }
      if (variante !== "v1") {
        mostrarStatusConsulta("Lendo os arquivos e preparando a consulta…");
        var preparacao = await fetch("/consulta/preparar", {method: "POST", body: envio, signal: controlador.signal});
        var preparada = (preparacao.headers.get("content-type") || "").includes("application/json") ? await preparacao.json() : {};
        estado = await atualizarPrivacidade();
        if (!estado.aceito) { abrirTermo(); return; }
        if (controlador.signal.aborted || revisao !== revisaoArquivos) return;
        var mensagemPreparo = preparada.erro || preparada.detail;
        if (!preparacao.ok) throw new Error(typeof mensagemPreparo === "string" ? mensagemPreparo : "Não foi possível preparar a consulta.");
        if (typeof preparada.previa !== "string" || !preparada.previa) throw new Error("Não foi possível autorizar a consulta. Tente novamente.");
        envio.set("previa", preparada.previa);
      }
      var semIA = variante === "v1" || (preparada && preparada.consulta_ia === false);
      mostrarStatusConsulta(variante === "v1" ? "Analisando os arquivos e verificando as disciplinas…" : semIA ? "Nenhuma disciplina elegível nos turnos escolhidos. Montando o resultado sem consultar a IA…" : "Consultando a IA e verificando as sugestões. Aguarde nesta página…");
      var resposta = await fetch(formulario.action, {method: "POST", body: envio, signal: controlador.signal});
      if (!resposta.ok && resposta.status !== 403 && (resposta.headers.get("content-type") || "").includes("application/json")) {
        var erroResposta = await resposta.json();
        var mensagemResposta = erroResposta.erro || erroResposta.detail;
        throw new Error(typeof mensagemResposta === "string" ? mensagemResposta : "Não foi possível concluir a consulta.");
      }
      if (!resposta.ok && resposta.status !== 403) throw new Error("Não foi possível concluir a consulta. Tente novamente.");
      estado = await atualizarPrivacidade();
      if (!estado.aceito) { abrirTermo(); return; }
      if (revisao !== revisaoArquivos) return;
      var pagina = new DOMParser().parseFromString(await resposta.text(), "text/html");
      var novaSaida = pagina.getElementById("saida-consulta");
      if (!novaSaida) throw new Error("Não foi possível mostrar o resultado da consulta.");
      var erroServidor = novaSaida.querySelector(".erro");
      if (erroServidor) throw new Error(erroServidor.textContent.trim());
      saida.replaceChildren();
      Array.from(novaSaida.childNodes).forEach(function (node) { saida.append(node.cloneNode(true)); });
      guardarResultado(variante);
      var resultado = saida.querySelector(".resultado");
      if (resultado) {
        var reduzir = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        resultado.scrollIntoView({behavior: reduzir ? "auto" : "smooth", block: "start"});
        var titulo = resultado.querySelector(".resultado-titulo");
        if (titulo) titulo.focus({preventScroll: true});
      }
    } catch (falha) {
      if (falha.name !== "AbortError") mostrarErroConsulta(mensagemFalha(falha, "Não foi possível concluir a consulta."));
    } finally {
      if (consultaAtiva === controlador) consultaAtiva = null;
      delete botao.dataset.carregando;
      document.getElementById("status-consulta").hidden = true;
      saida.setAttribute("aria-busy", "false");
      aplicarPrivacidade(estadoPrivacidade);
    }
  });
}

vincularAberturaTermo();
if (document.getElementById("form-consulta")) document.getElementById("form-consulta").addEventListener("click", function (evento) {
  if (estadoPrivacidade.aceito || consultaAtiva !== null || !evento.target.closest("#campos-consulta") || evento.target.closest("a")) return;
  evento.preventDefault();
  abrirTermo();
});
prepararFormulario();
atualizarOfertasExternas();
mostrarOfertaCurso(false);
aplicarPrivacidade(estadoPrivacidade);
if (!estadoPrivacidade.aceito && document.body.dataset.pagina === "consulta") abrirTermo();
atualizarPrivacidade().then(function (estado) {
  if (!estado.aceito && document.body.dataset.pagina === "consulta" && !termo.open) abrirTermo();
}).catch(function () {
  aplicarPrivacidade({aceito: false});
  mensagemPrivacidade("Não foi possível conferir a autorização. Recarregue a página antes de enviar arquivos.");
});

// Ao voltar para a página pelo histórico do navegador, limpa a consulta anterior.
window.addEventListener("pageshow", function (evento) {
  if (evento.persisted) limparConsulta();
});

// Ao voltar para a aba, confere se o termo ainda está aceito.
document.addEventListener("visibilitychange", function () {
  if (!document.hidden) atualizarPrivacidade().catch(function () {
    limparConsulta();
    aplicarPrivacidade({aceito: false});
  });
});
