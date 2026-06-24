# MVP Velara Assist

Demo funcional del piloto prometido en la presentacion: un asistente IA 24/7 para Atencion al Cliente de Velara.

## Que demuestra

- Problema real: call center saturado, 68% de consultas repetitivas y +40% de volumen.
- Entrada: pregunta del cliente y, si aplica, un identificador de pedido simulado.
- Salida inteligente: dos versiones en el mismo dashboard:
  - respuesta para el cliente;
  - briefing para el encargado de servicio al cliente.
- Streaming: la respuesta se pinta en pantalla conforme llega del modelo.
- IA: llamada a Azure AI Foundry con el despliegue `gpt-4o-mini` cuando `.env` esta configurado.

## Ejecutar

```powershell
& "C:\Python313\python.exe" app.py
```

Abre:

```text
http://127.0.0.1:8000
```

## Preguntas de prueba

- `Donde esta mi pedido VEL-10458?`
- `Como hago una devolucion en Velara?`
- `Que KPIs medira el piloto de atencion al cliente?`
- `Quien gano el mundial de futbol?`

La ultima pregunta muestra la restriccion de alcance: el asistente solo responde sobre Velara.

## Datos usados

- `data/knowledge_base.json`: base de conocimiento de politicas, vision, KPIs, legal y escalado.
- `data/orders.json`: pedidos simulados coherentes con Velara.

## Configuracion IA

El archivo `.env` contiene:

```text
FOUNDRY_PROJECT_ENDPOINT=...
FOUNDRY_API_KEY=...
AZURE_OPENAI_DEPLOYMENT=gpt-4o-mini
```

Si la llamada a IA no esta disponible, la demo sigue funcionando con respuesta local para no bloquear la presentacion.
