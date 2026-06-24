const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const statusEl = document.querySelector("#status");
const quickActions = document.querySelectorAll("[data-prompt]");
const uxForm = document.querySelector("#ux-form");
const uxInput = document.querySelector("#ux-input");
const uxActions = document.querySelectorAll("[data-ux-prompt]");
const uxChat = document.querySelector("#ux-chat");
const uxQuestion = document.querySelector("#ux-question");
const uxAnswer = document.querySelector("#ux-answer");
const uxOrder = document.querySelector("#ux-order");
const uxStatus = document.querySelector("#ux-status");

const panels = {
  customer: {
    answer: document.querySelector("#customer-answer"),
    sources: document.querySelector("#customer-sources"),
    mode: document.querySelector("#customer-mode"),
    label: "Cliente",
    raw: "",
  },
  manager: {
    answer: document.querySelector("#manager-answer"),
    sources: document.querySelector("#manager-sources"),
    mode: document.querySelector("#manager-mode"),
    label: "Encargado",
    raw: "",
  },
};

function escapeHtml(text) {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function renderInlineMarkdown(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}

function renderMarkdown(markdown) {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const html = [];
  let listType = null;

  function closeList() {
    if (!listType) return;
    html.push(`</${listType}>`);
    listType = null;
  }

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }

    const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
    const ordered = trimmed.match(/^\d+\.\s+(.+)$/);
    const unordered = trimmed.match(/^[-*]\s+(.+)$/);

    if (heading) {
      closeList();
      const level = heading[1].length + 2;
      html.push(`<h${level}>${renderInlineMarkdown(heading[2])}</h${level}>`);
    } else if (ordered) {
      if (listType !== "ol") {
        closeList();
        listType = "ol";
        html.push("<ol>");
      }
      html.push(`<li>${renderInlineMarkdown(ordered[1])}</li>`);
    } else if (unordered) {
      if (listType !== "ul") {
        closeList();
        listType = "ul";
        html.push("<ul>");
      }
      html.push(`<li>${renderInlineMarkdown(unordered[1])}</li>`);
    } else {
      closeList();
      html.push(`<p>${renderInlineMarkdown(trimmed)}</p>`);
    }
  }

  closeList();
  return html.join("");
}

function setPanelState(audience, text, mode = "Esperando") {
  panels[audience].raw = text;
  panels[audience].answer.innerHTML = renderMarkdown(text);
  panels[audience].sources.replaceChildren();
  panels[audience].mode.textContent = mode;
  if (audience === "customer" && uxAnswer) {
    uxAnswer.innerHTML = renderMarkdown(text);
  }
}

function scrollUxChat() {
  if (uxChat) {
    uxChat.scrollTop = uxChat.scrollHeight;
  }
}

function renderSources(audience, sources = []) {
  const container = panels[audience].sources;
  container.replaceChildren();
  sources.forEach((source) => {
    const chip = document.createElement("small");
    chip.textContent = source.title;
    container.appendChild(chip);
  });
}

function modeLabel(mode) {
  if (mode === "ia_foundry") return "IA Foundry";
  if (mode === "fallback_local") return "Modo local";
  if (mode === "fuera_de_alcance") return "Fuera de alcance";
  return "Validacion";
}

function parseSse(buffer) {
  const events = [];
  const parts = buffer.split("\n\n");
  const rest = parts.pop();

  for (const part of parts) {
    let event = "message";
    const dataLines = [];
    for (const line of part.split("\n")) {
      if (line.startsWith("event:")) {
        event = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length) {
      events.push({ event, data: JSON.parse(dataLines.join("\n")) });
    }
  }

  return { events, rest };
}

async function refreshHealth() {
  try {
    const response = await fetch("/api/health");
    const health = await response.json();
    statusEl.textContent = health.foundry_configured ? "Foundry configurado" : "Modo local";
    statusEl.className = `status ${health.foundry_configured ? "ok" : "warn"}`;
  } catch {
    statusEl.textContent = "Sin conexion";
    statusEl.className = "status warn";
  }
}

async function streamAnswer(audience, text) {
  const panel = panels[audience];
  panel.raw = "";
  panel.answer.textContent = "";
  panel.sources.replaceChildren();
  panel.mode.textContent = "Generando...";

  const response = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: text, audience }),
  });

  if (!response.ok || !response.body) {
    throw new Error(`No se pudo generar la version ${panel.label.toLowerCase()}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSse(buffer);
    buffer = parsed.rest;

    for (const item of parsed.events) {
      if (item.event === "meta") {
        panel.mode.textContent = modeLabel(item.data.mode);
        renderSources(audience, item.data.sources);
        if (audience === "customer" && item.data.order && uxOrder && uxStatus) {
          uxOrder.textContent = item.data.order;
          uxStatus.textContent = "Pedido localizado con datos de seguimiento";
        }
      } else if (item.event === "chunk") {
        panel.raw += item.data.text;
        panel.answer.innerHTML = renderMarkdown(panel.raw);
        if (audience === "customer" && uxAnswer) {
          uxAnswer.innerHTML = renderMarkdown(panel.raw);
          scrollUxChat();
        }
      } else if (item.event === "done") {
        if (!panel.raw.trim()) {
          panel.raw = "No se ha generado contenido.";
          panel.answer.innerHTML = renderMarkdown(panel.raw);
          if (audience === "customer" && uxAnswer) {
            uxAnswer.innerHTML = renderMarkdown(panel.raw);
            scrollUxChat();
          }
        }
      }
    }
  }
}

async function sendMessage(text) {
  setPanelState("customer", "Generando respuesta para cliente...", "Generando...");
  setPanelState("manager", "Generando briefing para encargado...", "Generando...");
  if (uxQuestion) uxQuestion.textContent = text;
  if (uxAnswer) uxAnswer.innerHTML = renderMarkdown("Velara Assist esta preparando la respuesta...");
  const orderMatch = text.toUpperCase().match(/\bVEL-\d{5}\b/);
  if (orderMatch && uxOrder) {
    uxOrder.textContent = orderMatch[0];
  }
  if (orderMatch && uxStatus) {
    uxStatus.textContent = "Consultando estado y politicas asociadas";
  }
  scrollUxChat();
  form.querySelector("button").disabled = true;
  if (uxForm) uxForm.querySelector("button").disabled = true;

  try {
    await Promise.all([
      streamAnswer("customer", text),
      streamAnswer("manager", text),
    ]);
  } catch (error) {
    setPanelState("customer", `No he podido responder ahora mismo: ${error.message}`, "Error");
    setPanelState("manager", `No he podido generar el briefing: ${error.message}`, "Error");
  } finally {
    form.querySelector("button").disabled = false;
    if (uxForm) uxForm.querySelector("button").disabled = false;
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  sendMessage(text);
});

quickActions.forEach((button) => {
  button.addEventListener("click", () => {
    input.value = button.dataset.prompt;
    form.requestSubmit();
  });
});

uxActions.forEach((button) => {
  button.addEventListener("click", () => {
    sendMessage(button.dataset.uxPrompt);
  });
});

if (uxForm) {
  uxForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = uxInput.value.trim();
    if (!text) return;
    uxInput.value = "";
    sendMessage(text);
  });
}

refreshHealth();
