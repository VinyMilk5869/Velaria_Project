import json
import os
import re
import sys
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request
from urllib.parse import urlparse


ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"
HOST = "127.0.0.1"
PORT = int(os.getenv("PORT", "8000"))


def load_env():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def load_json(name):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


load_env()
KNOWLEDGE = load_json("knowledge_base.json")
ORDERS = load_json("orders.json")


def normalize(text):
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


VELARA_TERMS = {
    "velara", "pedido", "devolucion", "devolver", "garantia", "envio",
    "entrega", "club", "atencion", "cliente", "tienda", "producto",
    "politica", "reembolso", "estado", "seguimiento", "agente", "sap",
    "inventario", "kpi", "ia", "asistente"
}


STOPWORDS = {
    "que", "como", "para", "por", "con", "una", "uno", "los", "las", "del",
    "esta", "este", "sobre", "quiero", "puedo", "tengo", "hola", "gracias",
    "cuando", "donde", "cual", "cuanto", "cuanta", "me", "mi", "el", "la",
    "de", "y", "o", "a", "en", "un", "es"
}


def tokenize(text):
    tokens = []
    for word in normalize(text).split():
        if len(word) <= 2 or word in STOPWORDS:
            continue
        if word.endswith("ciones") and len(word) > 7:
            word = word[:-6] + "cion"
        elif word.endswith("es") and len(word) > 4:
            word = word[:-2]
        elif word.endswith("s") and len(word) > 4:
            word = word[:-1]
        tokens.append(word)
    return tokens


def is_velara_question(question):
    text = normalize(question)
    tokens = set(tokenize(question))
    has_order = bool(re.search(r"\bvel-\d{5}\b", text))
    return has_order or bool(tokens & VELARA_TERMS)


def retrieve_context(question, limit=4):
    q_tokens = set(tokenize(question))
    scored = []
    for doc in KNOWLEDGE:
        haystack = f"{doc['title']} {doc['category']} {doc['content']}"
        d_tokens = set(tokenize(haystack))
        score = len(q_tokens & d_tokens)
        if doc["category"] in q_tokens:
            score += 2
        if score:
            scored.append((score, doc))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for _, doc in scored[:limit]] or [KNOWLEDGE[1], KNOWLEDGE[2], KNOWLEDGE[3]]


def find_order(question):
    match = re.search(r"\bVEL-\d{5}\b", question.upper())
    if not match:
        return None
    order_id = match.group(0)
    return next((order for order in ORDERS if order["order_id"] == order_id), None)


def should_escalate(question):
    text = normalize(question)
    risky = [
        "demanda", "abogado", "denuncia", "reclamacion legal", "compensacion",
        "indemnizacion", "despedir", "contratar", "empleado", "salud", "dni",
        "tarjeta", "password", "contrasena"
    ]
    return any(term in text for term in risky)


def build_context(question, docs, order):
    context_lines = []
    for doc in docs:
        context_lines.append(f"- {doc['title']}: {doc['content']}")
    if order:
        context_lines.append(
            "- Pedido consultado: "
            f"{order['order_id']} de {order['customer_name']}; estado: {order['status']}; "
            f"transportista: {order['carrier']}; entrega estimada: {order['eta']}; "
            f"articulos: {', '.join(order['items'])}; total: {order['total']} EUR; "
            f"miembro Velara Club: {'si' if order['club_member'] else 'no'}."
        )
    return "\n".join(context_lines)


def build_prompt(question, docs, order, audience="customer"):
    context = build_context(question, docs, order)
    if audience == "manager":
        system_prompt = (
            "Eres el copiloto del encargado de Atencion al Cliente de Velara. "
            "Responde en espanol con un briefing operativo, no como si hablaras con el cliente. "
            "Usa solo el contexto proporcionado. Da: diagnostico del caso, respuesta sugerida para el agente, "
            "si debe escalarse o no, razon, y KPI impactado. No inventes politicas, importes ni estados de pedido. "
            "Se directo y util para tomar una decision en el call center."
        )
        user_label = "Consulta recibida por el equipo de atencion"
    else:
        system_prompt = (
            "Eres el asistente IA 24/7 de Atencion al Cliente de Velara. "
            "Responde en espanol, de forma breve y util. Usa solo el contexto proporcionado. "
            "Si la pregunta no trata sobre Velara o no hay suficiente informacion, dilo y ofrece escalar a un agente humano. "
            "No inventes politicas, importes, datos personales ni estados de pedido. "
            "Incluye una nota de escalado humano si la consulta requiere excepciones, datos sensibles o decision legal."
        )
        user_label = "Pregunta del cliente"
    return [
        {
            "role": "system",
            "content": system_prompt
        },
        {
            "role": "user",
            "content": (
                "Contexto de Velara:\n"
                + context
                + f"\n\n{user_label}:\n"
                + question
            )
        }
    ]


def foundry_base_url():
    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT") or os.getenv("FOUNDRY_PROJECT_ENDPOINT", "")
    endpoint = endpoint.rstrip("/")
    if "/api/projects/" in endpoint:
        endpoint = endpoint.split("/api/projects/", 1)[0]
    return endpoint


def ai_attempts(messages, stream=False):
    api_key = os.getenv("AZURE_OPENAI_API_KEY") or os.getenv("FOUNDRY_API_KEY")
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    base = foundry_base_url()
    if not api_key or not base:
        raise RuntimeError("Falta FOUNDRY_API_KEY o FOUNDRY_PROJECT_ENDPOINT en .env")

    return api_key, [
        {
            "url": f"{base}/models/chat/completions?api-version=2024-05-01-preview",
            "payload": {"model": deployment, "messages": messages, "temperature": 0.2, "max_tokens": 650, "stream": stream},
        },
        {
            "url": f"{base}/openai/deployments/{deployment}/chat/completions?api-version=2024-06-01",
            "payload": {"messages": messages, "temperature": 0.2, "max_tokens": 650, "stream": stream},
        },
    ]


def call_ai(messages):
    api_key, attempts = ai_attempts(messages)
    last_error = None
    for attempt in attempts:
        body = json.dumps(attempt["payload"]).encode("utf-8")
        req = request.Request(
            attempt["url"],
            data=body,
            headers={"Content-Type": "application/json", "api-key": api_key},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"No se pudo llamar al modelo: {last_error}")


def stream_ai(messages):
    api_key, attempts = ai_attempts(messages, stream=True)
    last_error = None
    for attempt in attempts:
        body = json.dumps(attempt["payload"]).encode("utf-8")
        req = request.Request(
            attempt["url"],
            data=body,
            headers={"Content-Type": "application/json", "api-key": api_key},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=30) as response:
                for raw_line in response:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    data = json.loads(payload)
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta", {})
                    content = delta.get("content")
                    if content:
                        yield content
                return
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"No se pudo llamar al modelo en streaming: {last_error}")


def fallback_answer(question, docs, order, audience="customer"):
    if audience == "manager":
        if order:
            return (
                f"Diagnostico: consulta de seguimiento del pedido {order['order_id']}. "
                f"Estado actual: {order['status']} con {order['carrier']}; ETA: {order['eta']}. "
                "Respuesta sugerida: informar estado y recordar politica de devolucion si el cliente pregunta. "
                "Escalado: no necesario salvo que pida compensacion o excepcion. KPI impactado: autoservicio y AHT."
            )
        return (
            f"Diagnostico: consulta cubierta por la base de conocimiento. Contexto principal: {docs[0]['title']}. "
            "Respuesta sugerida: responder con la politica vigente y ofrecer escalado si el caso requiere excepcion. "
            "Escalado: revisar si aparecen datos sensibles, reclamacion legal o compensacion. KPI impactado: resolucion sin escalar."
        )
    if order:
        club = "Como eres miembro de Velara Club, la recogida puede ser gratuita si el pedido supera 50 EUR." if order["club_member"] else "Si te unes a Velara Club podrias tener ventajas en devoluciones futuras."
        return (
            f"He encontrado el pedido {order['order_id']}: esta {order['status'].lower()} "
            f"con {order['carrier']} y entrega estimada {order['eta']}. "
            f"Incluye {', '.join(order['items'])}. {club}"
        )
    main = docs[0]["content"]
    return (
        f"Segun la base de conocimiento de Velara: {main} "
        "Si necesitas una excepcion o datos no visibles aqui, lo escalo a un agente humano con el contexto."
    )


def make_chat_response(question, audience="customer"):
    if not question.strip():
        return {"answer": "Escribe una pregunta sobre Velara para poder ayudarte.", "sources": [], "mode": "validacion"}

    if not is_velara_question(question):
        answer = "Solo puedo responder preguntas sobre Velara, sus pedidos, politicas, devoluciones, Velara Club o el piloto de atencion al cliente."
        if audience == "manager":
            answer = "Fuera de alcance: la consulta no corresponde a Velara. Accion recomendada: no automatizar y reconducir al canal adecuado."
        return {
            "answer": answer,
            "sources": [],
            "mode": "fuera_de_alcance",
            "escalate": True,
        }

    docs = retrieve_context(question)
    order = find_order(question)
    escalation = should_escalate(question)
    messages = build_prompt(question, docs, order, audience)

    try:
        answer = call_ai(messages)
        mode = "ia_foundry"
    except Exception as exc:
        answer = fallback_answer(question, docs, order, audience)
        mode = "fallback_local"
        print(f"[WARN] IA no disponible: {exc}", file=sys.stderr)

    if escalation and "agente humano" not in normalize(answer):
        answer += " Por seguridad, esta consulta debe revisarla un agente humano."

    return {
        "answer": answer,
        "sources": [{"title": doc["title"], "category": doc["category"]} for doc in docs],
        "order": order["order_id"] if order else None,
        "mode": mode,
        "escalate": escalation,
        "audience": audience,
    }


def make_stream_context(question, audience="customer"):
    if not question.strip():
        return {
            "answer": "Escribe una pregunta sobre Velara para poder ayudarte.",
            "sources": [],
            "mode": "validacion",
            "escalate": False,
            "audience": audience,
        }

    if not is_velara_question(question):
        answer = "Solo puedo responder preguntas sobre Velara, sus pedidos, politicas, devoluciones, Velara Club o el piloto de atencion al cliente."
        if audience == "manager":
            answer = "Fuera de alcance: la consulta no corresponde a Velara. Accion recomendada: no automatizar y reconducir al canal adecuado."
        return {
            "answer": answer,
            "sources": [],
            "mode": "fuera_de_alcance",
            "escalate": True,
            "audience": audience,
        }

    docs = retrieve_context(question)
    order = find_order(question)
    return {
        "docs": docs,
        "order": order,
        "messages": build_prompt(question, docs, order, audience),
        "sources": [{"title": doc["title"], "category": doc["category"]} for doc in docs],
        "escalate": should_escalate(question),
        "audience": audience,
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[HTTP] {self.address_string()} - {fmt % args}")

    def send_sse_headers(self):
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

    def send_sse(self, event, payload):
        body = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        self.wfile.write(body)
        self.wfile.flush()

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_file(self, path):
        if path == "/":
            path = "/index.html"
        target = (STATIC_DIR / path.lstrip("/")).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.exists():
            self.send_error(404)
            return
        content_type = "text/html; charset=utf-8"
        if target.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            content_type = "application/javascript; charset=utf-8"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if path == "/api/health":
            self.send_json({
                "status": "ok",
                "deployment": os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini"),
                "foundry_configured": bool(os.getenv("FOUNDRY_API_KEY") and foundry_base_url()),
                "orders_loaded": len(ORDERS),
                "knowledge_docs": len(KNOWLEDGE),
            })
            return
        self.serve_file(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in {"/api/chat", "/api/chat/stream"}:
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            question = str(payload.get("message", ""))
            audience = str(payload.get("audience", "customer"))
            if audience not in {"customer", "manager"}:
                audience = "customer"
            if path == "/api/chat":
                self.send_json(make_chat_response(question, audience))
                return
            self.stream_chat(question, audience)
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)

    def stream_chat(self, question, audience):
        self.send_sse_headers()
        context = make_stream_context(question, audience)
        meta = {
            "sources": context.get("sources", []),
            "order": context.get("order", {}).get("order_id") if context.get("order") else None,
            "escalate": context.get("escalate", False),
            "audience": audience,
        }

        if "answer" in context:
            meta["mode"] = context["mode"]
            self.send_sse("meta", meta)
            self.send_sse("chunk", {"text": context["answer"]})
            self.send_sse("done", {"ok": True})
            return

        try:
            meta["mode"] = "ia_foundry"
            self.send_sse("meta", meta)
            for chunk in stream_ai(context["messages"]):
                self.send_sse("chunk", {"text": chunk})
            if context["escalate"] and audience == "customer":
                self.send_sse("chunk", {"text": " Por seguridad, esta consulta debe revisarla un agente humano."})
            self.send_sse("done", {"ok": True})
        except Exception as exc:
            print(f"[WARN] Streaming IA no disponible: {exc}", file=sys.stderr)
            meta["mode"] = "fallback_local"
            self.send_sse("meta", meta)
            answer = fallback_answer(question, context["docs"], context["order"], audience)
            if context["escalate"] and audience == "customer":
                answer += " Por seguridad, esta consulta debe revisarla un agente humano."
            self.send_sse("chunk", {"text": answer})
            self.send_sse("done", {"ok": True, "fallback": True})


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Demo Velara lista en http://{HOST}:{PORT}")
    print("Ejemplos: 'Donde esta mi pedido VEL-10458?' o 'Como hago una devolucion?'")
    server.serve_forever()


if __name__ == "__main__":
    main()
