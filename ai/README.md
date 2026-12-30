# Docvia AI

Standalone FastAPI doctor-search assistant using one LangGraph-backed LangChain
agent and two tools: `search_doctors` and `check_availability`. It does not book
appointments or access MongoDB directly.

## Structure

- `app/main.py`, `api.py`: application, public health and protected chat routes.
- `app/config.py`: Pydantic Settings loading `DOCVIA_AI_` variables and `ai/.env`.
- `app/schemas.py`: search data, bounded chat input and response models.
- `app/service.py`, `chatbot.py`: async chat handling and safe responses.
- `app/langgraph_llm_service.py`: lazy OpenAI model and agent initialization.
- `app/tools.py`: agent tools and backward-compatible `search_doctors` export.
- `app/availability_schemas.py`: validated availability requests and responses.
- `app/services/doctor_availability_service.py`: read-only availability orchestration.
- `app/services/doctor_search_service.py`: existing deterministic search logic.
- `app/services/docvia_api_service.py`: existing Express HTTP integration.
- `tests/`: offline search, agent and endpoint tests.

## Local setup (PowerShell)

Use Python 3.12 or newer. From the repository root:

```powershell
cd ai
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Configure the ignored `ai/.env` before starting:

- `DOCVIA_AI_BACKEND_API_BASE_URL`: trusted Express base URL including `/api`.
- `DOCVIA_AI_FRONTEND_ORIGIN`: frontend origin for relative portrait URLs.
- `DOCVIA_AI_OPENAI_API_KEY`: server-only OpenAI key; required only for chat.
- `DOCVIA_AI_OPENAI_MODEL`: configurable model, default `gpt-4.1-mini`.
- `DOCVIA_AI_OPENAI_TEMPERATURE`: default `0`.
- `DOCVIA_AI_CHAT_SERVICE_TOKEN`: independent server-only shared secret for chat.
- `DOCVIA_AI_CONNECT_TIMEOUT_SECONDS`: backend connection timeout, default 5.
- `DOCVIA_AI_READ_TIMEOUT_SECONDS`: backend read/write/pool timeout, default 15.

The example contains local URLs; configure deployment URLs explicitly. Never put
secrets into frontend variables or browser requests. Health and offline tests need
no OpenAI key. No provider is initialized at import time. Confirm model access in
your OpenAI project before live use.

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health: `GET http://127.0.0.1:8000/health`. Interactive API docs: `/docs`.
The reload flag is for development only.

## Chat contract

`POST /chat` requires `X-Docvia-Service-Token` from a trusted server-side caller.
It is currently enabled only when `DOCVIA_AI_ENVIRONMENT=development`; other
environments return 404 even with a valid token. Bind the local server to
`127.0.0.1`, as shown above. In `/docs`, expand `POST /chat`, select **Try it out**,
enter your local service token in the header field and submit the example below.
Express/frontend integration is not implemented here. A future gateway must
provide patient authentication and request rate limits before public exposure;
the shared service token does not identify a patient.

```json
{
  "message": "Find a neurologist in Karlsruhe who speaks German",
  "history": []
}
```

History entries contain `role` (`user` or `assistant`) and `content`. The caller
must isolate history per conversation/user. Supply conversational text only, not
system/tool messages or secrets. Limits: 12 history entries, 2,000 characters per
message and 12,000 characters total including the current message. No history is
persisted; every invocation has fresh execution state.

The response contains `message` (assistant text), `searches` (validated structured
search results), `availability` (structured availability results from this turn)
and `demonstration_data: true`. Greetings may have no
searches. Each search includes matching doctors, counts and the demo-data notice.
Backend/provider failures return a safe HTTP 503; invalid input returns 422 and
missing/incorrect service credentials return 401. Missing service-token
configuration fails closed with 503. Raw provider exceptions are not returned.

Each turn permits at most four model calls and three tool calls, with a 60-second
overall deadline and graph recursion limit of 16. Provider requests have a
20-second timeout and at most one retry. Output is limited to 700 tokens per
model call. These bounds do not replace gateway rate limits.

Before agent execution, a tool-free structured-output scope classifier uses the
configured OpenAI model and recent history. Only `in_scope` proceeds; `out_of_scope`,
`uncertain`, refusals, invalid output and errors return a fixed redirect. The guard
has an 8-second timeout, no retries and an 80-token output cap, within the existing
60-second overall deadline. This adds one model request per chat turn, including
rejected turns. No additional credentials, agent or tools are introduced.
Emergency medical questions remain in scope for urgent-care guidance. The main
agent retains its own scope restrictions. Mocked tests verify routing and fail-closed
behavior; they do not establish live-model accuracy against every adversarial phrasing.

The prompt supports English/German, requires tool-backed doctor facts and demo
disclosure, and excludes diagnosis, prescriptions, booking and invented slots.
Model-generated prose still needs manual review; structured search results are
returned separately rather than parsed from prose.

## Deterministic search

`await search_doctors(DoctorSearchFilters(...))` remains available from `app.tools`
or `app.services.doctor_search_service`, independently of the agent or API key.
Filters combine with AND, normalize case/whitespace, require all requested
languages and filter the full dataset before applying the limit (1-50, default 6).
Results sort by normalized full name then doctor ID. Missing values stay null.
Prices are hourly rates, not appointment fees; currency is not converted.

The backend URL is operator-configured, never accepted from tool arguments.
The existing client disables redirects and environment proxy inheritance. It uses
the public doctor listing without patient cookies or database access.

## Offline tests (run manually)

With the virtual environment activated, from `ai/`:

```powershell
python -m pytest -q
```

Tests use mocked HTTP responses, a scripted chat model and mocked search calls.
No real credentials, backend, database or external service is needed. They test
agent/tool wiring and limits, not the quality of live model responses.

## Check availability manually

Install the updated requirements first; Windows uses `tzdata` for Berlin timezone
rules. No dependencies or tests are run automatically by this change.

From `ai/`, with the environment activated:

```powershell
python -m pip install -r requirements.txt
python -m pytest tests/test_availability.py -q
python -m pytest -q
```

The following independent tool call reads the configured Express backend, without
calling OpenAI. Replace the slug with one from the current doctor directory:

```powershell
@'
import asyncio
from app.tools import check_availability
print(asyncio.run(check_availability.ainvoke({
    "doctor_slug": "ethan-roberts", "date": "tomorrow"
})))
'@ | python
```

Use `month: YYYY-MM` instead of `date` for a monthly calendar, or omit both for
the next available date in a 30-calendar-date window including today. The tool
accepts `today`, `tomorrow`, `heute`, and `morgen` and resolves them in Berlin.
Daily output preserves UTC timestamps, adds Berlin times (CET/CEST), and returns
the first 24 slots with `total_slots`. Monthly output includes all calendar dates.
Empty results are not backend errors. A doctor absent from the active directory
returns `doctor_not_found`; HTTP/validation failures use the existing safe error path.
The acceptance flag is true, false or null (unknown); even true is not a booking guarantee.

For chat, start FastAPI as above, open `/docs`, and submit `POST /chat` with your
local `X-Docvia-Service-Token` and:

```json
{
  "message": "Check Ethan Roberts's availability tomorrow in Berlin time.",
  "history": []
}
```

This chat request calls OpenAI and may incur charges. Inspect the `availability`
array as well as the assistant text. Existing React components do not yet render
dedicated availability cards; frontend integration is outside this step.
