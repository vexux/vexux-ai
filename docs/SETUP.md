# Local setup and reproducibility

This is the authoritative zero-budget setup path for Vexux-AI. It targets
Python 3.11+, local Neo4j Desktop, and a fraud-specific SQLite database.
Deterministic tests do not require either database or any model provider
service.

## 1. Create an environment and install dependencies

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

On Linux/macOS, activate with `source .venv/bin/activate` instead.

The pinned runtime file contains the existing provider, database, FastAPI, and
optional local ML dependencies. The development file contains test and
formatting tools. Heavy Qwen/Transformers imports remain lazy; selecting
`fake` does not load them.

## 2. Configure the environment

```powershell
Copy-Item .env.example .env
```

`.env` is local-only and ignored by Git. The loader reads it from the
repository root. Explicit process environment variables take precedence over
`.env`; for example:

```powershell
$env:MODEL_PROVIDER = "fake"
```

The local observability store is generated at
`data/observability/vexux_observability.db` by default and is ignored by Git.
It is runtime state, not a checked-in fixture; it is created when observability
is initialized. Set `OBSERVABILITY_DB_PATH` to use another local path. The
fraud demo SQLite fixture at `apps/fraud/data/sqlite/demo.sql` is separate and
is not covered by the runtime database ignore rule.

`MODEL_PROVIDER` is required and must be one of `fake`, `ollama`, `mistral`,
`qwen`, `qwen3`, or `llama_cpp`. Missing or invalid values produce a
configuration error; Vexux never falls back to another provider.
`FAKE_MODEL`, `MISTRAL_MODEL`, `OLLAMA_MODEL`, `QWEN_MODEL`,
`QWEN_ADAPTER_PATH`, `QWEN3_MODEL_PATH`, and the `LLAMA_CPP_*` settings are
also resolved by the same centralized loader.

`fake` is the deterministic, credential-free provider. The repository's local
development `.env` selects `ollama` with `OLLAMA_MODEL=phi3:latest`; this
requires an already-running local Ollama server and installed model. `mistral`
requires `MISTRAL_API_KEY` and remains an explicitly selected optional remote
provider, with no automatic fallback. `qwen` requires the existing local
adapter/model files and is optional.

## Local synthetic demo sign-in

The API is unauthenticated by demo mode unless it is explicitly enabled. To
use the synthetic local identities, add the following settings to the
repository-root `.env` (do not commit that file):

```dotenv
VEXUX_AUTH_MODE=demo
APP_ENV=development
VEXUX_AUTH_SESSION_TTL_SECONDS=1800
VEXUX_AUTH_COOKIE_SECURE=false
```

With no credential overrides, the local demo accounts are:

| Role | Username | Password |
| --- | --- | --- |
| Admin | `admin` | `admin123` |
| Support | `support` | `support123` |

These are synthetic proof-of-concept credentials only, not company accounts;
never use demo authentication for production. You can override each username
and password through `VEXUX_DEMO_ADMIN_USERNAME`,
`VEXUX_DEMO_ADMIN_PASSWORD`, `VEXUX_DEMO_SUPPORT_USERNAME`, and
`VEXUX_DEMO_SUPPORT_PASSWORD`. Keep private overrides in the ignored local
`.env` or process environment and do not commit real secrets. Passwords must
be at least 8 characters and at most 256 characters. The API derives salted
PBKDF2-SHA256 password hashes in memory and never returns password values or
hashes through authentication endpoints.

The login page does not display demo account shortcuts or credentials.
Enter the configured synthetic username and password manually; the API's
public authentication configuration never returns plaintext credentials.

`APP_ENV`/`ENVIRONMENT` values `prod` and `production` prohibit demo mode; other
non-local environment values are also rejected. Demo mode is not a production
identity integration and must not be used beyond a controlled local demo.

The accounts are synthetic:

- Admin: investigator role, global access to synthetic customer IDs, dashboard
  and audit-read scopes, plus private conversation history.
- Support: Support-only chat, owner-scoped dashboard overview, status-read,
  and private conversation history. The overview reports the current subject's
  conversation metadata and counts/activity for cases they created or are
  assigned, along with Support policy-library state. Support has no investigator scope; customer-specific fraud evidence,
  fraud dashboard data, and investigation workflows remain restricted.
  Support chat uses approved Support policy evidence only and returns a safe
  no-evidence response when the isolated library has no matching approved
  content. The repository has no approved Support corpus and grants no
  synthetic identity policy-management access.

Sessions are opaque, random, server-side in-memory records with a configurable
expiry. The session cookie is `HttpOnly`, `SameSite=Lax`, and not `Secure` by
default so it works over local HTTP; set `VEXUX_AUTH_COOKIE_SECURE=true` when
using local HTTPS. Authenticated state-changing requests require both the
session-bound CSRF cookie and `X-CSRF-Token` header, plus a local frontend
`Origin`. During development, the browser sends same-origin relative API
requests through the Vite proxy; set `VITE_API_URL` to the loopback backend
target rather than making browser requests directly to a different hostname.
Sessions are invalidated on logout and expire, but are not shared across
multiple API worker processes and are lost when the process restarts.

Conversations are stored in the existing SQLite file selected by
`OBSERVABILITY_DB_PATH`, keyed by a SHA-256 digest of the authenticated
username/subject. Admin and Support histories are isolated server-side and
persist across logout/login and backend restarts while that database file is
preserved. Existing unowned browser `localStorage` conversations are not
imported because they have no trustworthy owner identity. A conversation that
is deleted while a request is running cannot be recreated by that request's
later response.

Conversation access is role-specific: Support requires
`support:conversation:read` and `support:conversation:write`; investigators
require `fraud:conversation:read` and `fraud:conversation:write`. Both roles
continue to use the same authenticated-subject owner digest and per-owner
database filters; neither scope pair permits access to another subject's
history.

The Support overview is available at `GET /api/v1/support/overview` and
requires `fraud:support` plus `support:conversation:read`. It returns
subject-owned conversation metadata, owner/assignee-scoped case metrics, and
Support policy availability. Customer lookup is not enabled: do not connect it
to the synthetic fraud database or expose customer records until the
authoritative source, exact field allowlist, masking rules, and customer-level
authorization contract are approved.
Support currently retains `fraud:status:read`; access to the shared status
page has not been removed and requires business confirmation.

### Support policy library

The Support policy store is separate from the Investigator RAG folders and
uses `SUPPORT_POLICY_DB_PATH` (default
`data/support_policy/policy_library.sqlite3`). The service accepts explicit
`.md` and `.txt` uploads only, up to 256 KiB each and 100 documents total.
New uploads and replacements remain pending and are excluded from retrieval
until an authorized Support manager approves them. Only approved documents
are indexed, searched, and used to answer Support questions. The service
returns citations from retrieved sections and declines to answer when evidence
is missing or below threshold. No policy documents are included or approved
by default; do not populate this store with Investigator, demo, or unapproved
policy material.

Policy retrieval settings and defaults:

| Environment variable | Default | Validation |
|---|---:|---|
| `SUPPORT_POLICY_DB_PATH` | `data/support_policy/policy_library.sqlite3` | Dedicated local SQLite catalog path |
| `SUPPORT_POLICY_TOP_K` | `3` | Integer 1–10 |
| `SUPPORT_POLICY_RELEVANCE_THRESHOLD` | `0.5` | Finite number from -1 to 1 |
| `SUPPORT_POLICY_CHUNK_SIZE` | `600` | Integer 100–4000 characters |
| `SUPPORT_POLICY_CHUNK_OVERLAP` | `100` | Integer 0–3999 and less than chunk size |

`support:policy:manage` gates upload, replacement, approval, reindex, and
deletion. It is not granted to either synthetic identity. A trusted identity
provider must explicitly assign it to an authorized Support manager before
document lifecycle operations can be used. The policy database is local
runtime state; it is not seeded from repository documents.

The frontend login page lists configured usernames and synthetic permission
descriptions, but never contains or displays passwords. When demo mode is off,
the login endpoint remains disabled; the frontend does not bypass API
authentication. Health/readiness endpoints remain public, while protected API
endpoints continue to authorize through `get_authenticated_principal()`.

The live Mistral test is opt-in only:

```powershell
$env:RUN_LIVE_MISTRAL_TESTS = "1"
python -m pytest tests/live/test_mistral_recovery.py -q
```

Do not set that flag for normal offline validation.

## 3. Initialize the local fraud databases

Real fraud mode uses Neo4j database `neo4j` (or `NEO4J_DATABASE`) for graph
relationships and SQLite for transactions, alerts, investigations, and event
records. The default generated SQLite path is
`apps\fraud\data\generated\vexux_fraud.db`; it is ignored by Git. Set
`SQL_DATABASE_PATH` only when you want a different dedicated fraud database
file. The initializer refuses to use a non-empty SQLite file that is not
marked as Vexux fraud data.

Start Neo4j Desktop and configure its Bolt connection without placing a real
password in source control:

```powershell
$env:NEO4J_URI = "bolt://127.0.0.1:7687"
$env:NEO4J_USERNAME = "neo4j"
$env:NEO4J_PASSWORD = "<local Neo4j password>"
$env:NEO4J_DATABASE = "neo4j"
```

The CLI uses the configured local Neo4j connection and the same canonical
generator for both stores. First create the SQLite schema, then initialize the
Neo4j constraints and seed the dataset:

```powershell
python -m apps.fraud.data.cli init-sqlite
python -m apps.fraud.data.cli seed
```

The seed is idempotent and uses parameterized Neo4j writes. It contains
10 customers, 16 accounts, 50 transactions, 12 alerts, 6 investigations, and
the graph entities/relationships generated from the same records. The C1001 /
C1002 scenario is intentionally stable: Alice Smith has five transactions and
two open high-severity alerts; Bob Jones has four transactions and one closed
low-severity alert; both customers use the same device.

Reset is destructive only to Vexux fraud rows in the selected SQLite database
and graph relationships tagged by this application. It removes tagged graph
nodes only when no untagged relationships remain attached, preserving
unrelated graph data. It is intentionally separate from normal seeding and
requires an explicit confirmation flag:

```powershell
python -m apps.fraud.data.cli reset --confirm-reset
```

The two stores cannot participate in one atomic transaction. If a command
reports partial cross-store work, fix the reported store issue and rerun the
same `seed` or confirmed `reset` command; both operations are designed to be
safe to repeat. The small tracked demo SQL fixture at
`apps\fraud\data\sqlite\demo.sql` remains separate from real fraud data.

## 4. Run deterministic validation

```powershell
$env:MODEL_PROVIDER = "fake"
python -m pytest -q
python -m evaluation
python -m evaluation.fraud_quality
python -m evaluation.benchmark --json
```

The fraud-quality evaluation runs offline against the synthetic demo graph and
SQLite fixtures. It checks simple device counts, targeted transaction
retrieval, complex correlated operations, source attribution, and customer
provenance without calling a model provider or external database.

The benchmark uses one stable scenario set for each configured provider and
reports capability/intent, selected resources, structured-output validity,
authorization outcomes, latency, and error category. Model/planning failures
are distinct from deterministic authorization and identity rejection results.
For the Phase 2 local comparison, run:

```powershell
python -m evaluation.benchmark --models phi3:latest qwen3:4b `
  --repetitions 2 --json --output phase2-results.json
```

The deterministic demo composition supplies synthetic graph and SQLite
fixtures and uses the same RAG pipeline with the fraud reference corpus.
Use `--composition real` only after the local Neo4j and SQLite stores are
initialized and seeded.

The live database tests are separate and are skipped unless their local
credentials are configured:

```powershell
python -m pytest tests/live/test_fraud_databases.py -q
```

## 5. Fraud policy knowledge (local RAG)

The fraud reference corpus lives in `apps/fraud/knowledge/` and contains
project-authored guidance on investigation policy, alert handling, transaction
monitoring, and shared devices. These files are not official bank policy and
contain no customer records. The fraud application's composition selects this
corpus for both the deterministic demo and real fraud composition; generic
applications continue using `data/documents/`.

The loader reads local Markdown and text files in stable path order. Markdown
sections are chunked independently using a 600-character sliding window with
100 characters of overlap. Each chunk keeps its source path, document name,
section title, and zero-based chunk index. On first retrieval, the existing
`sentence-transformers` embedder loads the local-only
`BAAI/bge-small-en-v1.5` model on CPU, normalizes one vector per chunk, and
builds an in-memory FAISS flat inner-product index. Retrieval reuses that
embedder/index per pipeline. The index is reproducibly rebuilt from local
policy documents and is not saved or committed. It contains only the policy
reference corpus; customer records and fraud evidence stay in the operational
SQLite/graph workflow.

### Prepare the local embedding model

The existing requirements declare PyTorch 2.7.1, Sentence-Transformers 5.6.1,
FAISS CPU 1.15.0, and ModelScope 1.40.3. On Windows x64/CPython 3.12, use the
existing `.venv`; first use the approved CPU-only PyTorch wheel source, then
install the project requirements from the company's approved package source.
No packages are installed automatically by the application:

```powershell
.\.venv\Scripts\python.exe -m pip install `
  --index-url https://download.pytorch.org/whl/cpu `
  torch==2.7.1 torchvision==0.22.1 torchaudio==2.7.1
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The inspected environment had ModelScope 1.40.3, PyTorch 2.15.0 and FAISS
CPU 1.15.0, but did not have `sentence-transformers` or `torchvision`.
No dependency was installed during this implementation.

The verified ModelScope model identifier is `BAAI/bge-small-en-v1.5`
([ModelScope page](https://www.modelscope.cn/models/BAAI/bge-small-en-v1.5)).
ModelScope metadata lists an MIT license, a `model.safetensors` file of
133,466,304 bytes, Sentence-Transformers modules, tokenizer/configuration
files, and `1_Pooling/config.json`. The repository uploader is listed as
`Cherrytest`; the model is hosted under the BAAI namespace, but the upload is
not independently attested by BAAI. Review the model card and applicable
license before use.

Download only the required Sentence-Transformers model/config files from the
pinned ModelScope revision (the alternative duplicate `pytorch_model.bin` is
excluded). Run this command explicitly when network/model access is approved:

```powershell
.\.venv\Scripts\python.exe -m scripts.download_bge_embedding_model
```

The target directory is `models/embeddings/bge-small-en-v1.5/`, ignored by
Git. The downloader validates required files and the model weight's byte size
and SHA-256, and refuses to overwrite an existing model directory. It does
not use Hugging Face Hub or download anything during normal startup.

Set the local-only model configuration in `.env` or the current PowerShell
session:

```powershell
$env:RAG_EMBEDDING_MODEL_ID = "BAAI/bge-small-en-v1.5"
$env:RAG_EMBEDDING_MODEL_PATH = "models/embeddings/bge-small-en-v1.5"
```

RAG loads from that path with `local_files_only=True` and CPU execution. A
missing dependency or incomplete model directory is an actionable error; it
does not silently download or switch to another model.

### Retrieval-only test and diagnostics

The retrieval-only smoke command embeds the query, searches FAISS, applies the
0.5 similarity threshold, and prints similarity plus source/section/chunk
metadata. It does not call the generation model:

```powershell
.\.venv\Scripts\python.exe -m scripts.rag_smoke `
  "What should investigators consider when customers share a device?"
```

The diagnostics command reports dependency/model-file readiness, actual
initialization, dimensions, document/chunk/vector counts, top-k scores,
source attribution, and threshold filtering. It prints no document contents
and rejects customer IDs:

```powershell
.\.venv\Scripts\python.exe -m scripts.rag_diagnostics `
  --query "How should investigators assess a shared device?" --top-k 3
```

Run the separate no-network RAG evaluation:

```powershell
.\.venv\Scripts\python.exe -m evaluation.rag
```

The RAG evaluation uses a deterministic lexical stand-in for embeddings to
test corpus loading, FAISS indexing, relevance handling, and routing without
downloading a model. It does not replace the production BGE smoke test.

General policy questions may use RAG, with the retrieved document and section
shown as source attribution. Queries for a customer's transactions, alerts,
accounts, connections, investigations, or comparisons are routed to the
fraud workflow and its authoritative SQLite/Neo4j sources. RAG is not used to
create customer-specific evidence or determine a risk assessment. A mixed
request that explicitly asks for customer records runs the deterministic
operational workflow first, followed by policy retrieval only when a separate
policy clause is recognized. The policy retrieval depends on successful
operational execution, so authorization or workflow failure prevents the
supplemental RAG task from running.

### End-to-end grounded answer smoke test

The separate answer smoke test uses the configured provider through the
existing `ModelGateway`. Retrieval and generation status are printed
separately. A missing embedding model prevents generation; no relevant context
returns a fixed no-context answer without calling the LLM. This command can
run local model inference and should be invoked explicitly:

```powershell
$env:MODEL_PROVIDER = "qwen3"
.\.venv\Scripts\python.exe -m scripts.rag_answer_smoke `
  "What should investigators consider when customers share a device?"
```

Use `MODEL_PROVIDER=llama_cpp` with a valid local `LLAMA_CPP_MODEL_PATH` to
select the GGUF provider instead. The command uses temporary synthetic
SQLite/in-memory graph resources, no Neo4j or MySQL, and rejects customer IDs.
Retrieved policy text is presented as untrusted reference data; generated
answers cite only returned document and section metadata. Prompt instructions
are not a guarantee of factuality or valid JSON.

### Synthetic interactive terminal

Synthetic mode enables the same policy RAG corpus, keeps SQLite evidence
temporary and graph fixtures in memory, and does not initialize real database
connections. General questions use the model capability, policy questions use
RAG, customer-specific questions retain the existing actor authorization and
supported-customer restrictions, and mixed workflow/policy requests execute
operational evidence first:

```powershell
$env:MODEL_PROVIDER = "qwen3"
.\.venv\Scripts\python.exe -m scripts.manual.run_agent `
  --composition synthetic --provider qwen3
```

## 6. API authentication boundary

The local synthetic sign-in flow is described above. If demo mode is disabled,
protected routes fail closed unless an approved trusted upstream ASGI
authentication middleware populates `scope["user"]` with an authenticated
principal and `scope["auth"].scopes` with verified authorization scopes.
Running the API without demo mode or upstream identity exposes only public
health/readiness endpoints; protected routes return 401.

The API maps the trusted scopes `fraud:investigator` and `fraud:support` to
distinct actors. Investigator-only routes require both the investigator actor
and `fraud:investigator`; Support cannot satisfy those dependencies. General
Support chat uses `POST /api/v1/support/chat` and requires the Support actor
and `fraud:support`. It retrieves and answers from the isolated Support policy
library only. Answers include citations to approved content; without relevant
approved evidence, it returns a no-evidence response and does not invoke answer
generation. The repository does not include an approved Support corpus, and
the synthetic identities cannot upload or approve documents. Policy lifecycle
routes require `support:policy:manage` as described in the Support policy
library section above. No policy route accesses a database or capability used
for fraud investigations.
Customer-specific reads remain restricted to investigator paths and require
`fraud:customer:C####` for each requested customer, or the deliberately
privileged `fraud:customer:*` scope. The Orchestrator API requires the global
customer scope because its delegated execution boundary does not yet propagate
customer-scoped claims. Dashboard aggregates require investigator role plus
`fraud:dashboard:read`; orchestration traces require investigator role plus
`fraud:audit:read`. The legacy request-body `user_id` is ignored for
authorization. Do not copy caller-provided identity values into ASGI user or
scope fields.

The browser UI sends credentials only to the API's demo login endpoint, uses
the API-issued HttpOnly session cookie, and sends the CSRF token for
state-changing requests. No production identity provider or company SSO is
included. Never expose the local demo mode outside its controlled development
environment.

## 7. Start the application

Credential-free API smoke run:

```powershell
$env:MODEL_PROVIDER = "fake"
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Check process health and configuration readiness:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
```

`/health` reports process liveness. `/ready` validates provider
configuration; it does not prove that Mistral or Ollama is reachable and does
not replace database verification.

### AI Investigator web UI

Start the FastAPI backend from the repository root:

```powershell
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, install and start the React frontend:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. The AI Investigator sends customer investigations to
`POST /api/v1/fraud/investigate`, which executes the registered
`fraud_investigation` workflow through the real Neo4j/SQLite composition.
Set `VITE_API_URL` to the FastAPI origin if the backend is not served at
`http://127.0.0.1:8000`. In development, Vite proxies `/api` and `/health` to
that configured origin while the browser uses its frontend origin. This keeps
session cookies same-site even when Vite selects a different port because the
default port is occupied. Keep the backend bound to `127.0.0.1` and set the
proxy target to its local loopback URL. The browser only communicates with the
frontend origin, so the proxy prevents `localhost` versus `127.0.0.1` from
causing a cross-site session-cookie request.

The demo CSRF origin check and API CORS policy allow HTTP(S) origins only from
`localhost` and `127.0.0.1`, on any valid local development port. Other
hostnames and non-loopback origins remain rejected. Session cookies remain
HttpOnly, path `/`, SameSite=Lax, and non-Secure for local HTTP unless
`VEXUX_AUTH_COOKIE_SECURE=true` is explicitly configured for HTTPS.

For a production frontend bundle:

```powershell
cd frontend
npm run build
npm run preview
```

For the real fraud application after both databases are bootstrapped, set the
Neo4j variables and run:

```powershell
python -m scripts.manual.run_agent
```

The interactive runner uses the real Neo4j/SQLite composition and has no
synthetic database fallback.
Real startup requires configured Neo4j access, a successful connectivity
verification, the canonical seeded graph, and the canonical SQLite fraud
database. A connection or authentication failure stops startup with an
actionable Neo4j service error. If Neo4j becomes unavailable during an
investigation, the response is marked partial, identifies graph availability
separately from SQLite, and omits the final risk classification. The
deterministic risk policy is applied only when all required graph and SQLite
evidence has been read successfully.

Code that needs only the deterministic service or the registered workflow
should use the managed helpers so the shared Neo4j driver is closed when the
resource is no longer needed, including when the caller raises an exception:

```python
from apps.fraud import managed_real_investigation_service

with managed_real_investigation_service() as service:
    result = service.investigate("C1001", actor="investigator")
```

Use `managed_real_investigation_workflow()` in the same way when direct access
to the workflow is needed. The existing `create_real_investigation_service()`
and `create_real_investigation_workflow()` functions remain available for
compatibility, but they do not manage the Neo4j driver's lifetime; prefer the
managed context-manager helpers for new callers.

The same terminal also supports the bundled synthetic SQLite/in-memory
fixtures. It prints an explicit synthetic-mode banner, disables real SQLite
and Neo4j composition, persistent memory, and autonomous delegation, and uses
the bundled fraud policy corpus for policy RAG:

```powershell
python -m scripts.manual.run_agent --composition synthetic --provider fake
python -m scripts.manual.run_agent --composition synthetic --provider qwen3
```

The Qwen3 provider loads only local ModelScope snapshots and never downloads
model files. Its default primary is Qwen3-4B at
`%USERPROFILE%\.cache\modelscope\models\Qwen--Qwen3-4B\snapshots\master`;
if that snapshot is missing or fails to initialize, it attempts Qwen3-0.6B at
`%USERPROFILE%\.cache\modelscope\models\Qwen--Qwen3-0.6B\snapshots\master`.
Both snapshots must already be present and complete. Loading remains lazy, so
only one model is loaded.

The conservative defaults are 1024 input tokens and 128 generated tokens.
Override paths and limits in the current PowerShell process with
`QWEN3_MODEL_PATH`, `QWEN3_FALLBACK_MODEL_PATH`,
`QWEN3_MAX_INPUT_TOKENS`, and `QWEN3_MAX_NEW_TOKENS`. For example:

```powershell
$env:MODEL_PROVIDER = "qwen3"
$env:QWEN3_MODEL_PATH = Join-Path $env:USERPROFILE ".cache\modelscope\models\Qwen--Qwen3-4B\snapshots\master"
$env:QWEN3_FALLBACK_MODEL_PATH = Join-Path $env:USERPROFILE ".cache\modelscope\models\Qwen--Qwen3-0.6B\snapshots\master"
$env:QWEN3_MAX_INPUT_TOKENS = "1024"
$env:QWEN3_MAX_NEW_TOKENS = "128"
.\.venv\Scripts\python.exe -m scripts.manual.run_agent `
  --composition synthetic --provider qwen3
```

To explicitly run the smaller model without trying the 4B model if it fails,
point both model settings at the 0.6B snapshot:

```powershell
$small = Join-Path $env:USERPROFILE ".cache\modelscope\models\Qwen--Qwen3-0.6B\snapshots\master"
$env:QWEN3_MODEL_PATH = $small
$env:QWEN3_FALLBACK_MODEL_PATH = $small
```

The provider reports `model_selection=not_loaded` before the first generation,
then `primary` or `fallback` with the actual model name after loading. If the
4B initialization fails, a warning identifies the failure category and the
fallback selection; if both fail, the error reports both failure categories.
After both candidates fail, that provider instance caches the failure instead
of repeatedly attempting large model loads; restart the agent after correcting
the local model/runtime problem.
Model loading is CPU-only. Qwen3-4B has substantially higher memory demand
than Qwen3-0.6B; keep other memory-intensive applications in mind. A
process-level out-of-memory termination cannot be recovered by Python fallback.
Synthetic fraud risk remains deterministic and does not depend on Qwen3
generation.

### Optional local Llama GGUF provider

The optional `llama_cpp` provider runs an already-quantized GGUF model through
`llama-cpp-python`. It defaults to CPU-only execution (`n_gpu_layers=0`),
loads lazily, and does not download, quantize, or fall back to another model.
The default model path is `models/gguf/Qwen3-1.7B-Q4_K_M.gguf`.

The target ModelScope repository is
[QuantFactory/Qwen3-1.7B-GGUF](https://www.modelscope.cn/models/QuantFactory/Qwen3-1.7B-GGUF).
Its repository card identifies a Qwen3-1.7B quantization and declares
Apache-2.0. The exact file listed in ModelScope metadata is
`Qwen3-1.7B.Q4_K_M.gguf`, size 1,282,439,264 bytes, at pinned revision
`a9b8d97b86988145b4c3f52514dbb27b0bc1621b`; the listed SHA-256 is
`a7ea6195f912a6ae496b3c7b16c6f7594d72140eeea8eb16ac5fa7bec8964dfd`.
The ModelScope listing attributes the upload to `Cherrytest`; treat it as a
third-party quantization rather than an independently attested Qwen-produced
GGUF. Confirm company approval before downloading. The artifact is ignored by
Git through `*.gguf` and `/models/gguf/`.

With ModelScope already installed in the existing `.venv`, run the
repository-specific downloader from the repository root. It uses ModelScope
1.40.3's `snapshot_download(..., allow_file_pattern=...)`, pins the revision,
requests only the Q4_K_M filename, stages it under `models/gguf/`, verifies
the exact size and SHA-256, and refuses to replace an existing destination:

```powershell
.\.venv\Scripts\python.exe -m scripts.download_qwen3_1_7b_gguf
```

No model download is performed at application startup. `llama-cpp-python` is
not included in the repository requirements and was not present in the
inspected `.venv`; inference therefore requires an approved CPU runtime wheel
compatible with Windows x64 and the active Python version. No compatible
wheel/version was verified here. Do not use an unapproved package index or
build a wheel as a workaround.

Select the local GGUF and launch the existing synthetic terminal in the same
PowerShell session:

```powershell
$env:MODEL_PROVIDER = "llama_cpp"
$env:LLAMA_CPP_MODEL_PATH = "models/gguf/Qwen3-1.7B-Q4_K_M.gguf"
$env:LLAMA_CPP_N_CTX = "2048"
$env:LLAMA_CPP_N_THREADS = "4"
$env:LLAMA_CPP_MAX_NEW_TOKENS = "256"
.\.venv\Scripts\python.exe -m scripts.manual.run_agent `
  --composition synthetic --provider llama_cpp
```

The terminal also accepts `--llama-cpp-model-path`,
`--llama-cpp-n-ctx`, `--llama-cpp-n-threads`, and
`--llama-cpp-max-new-tokens`. Defaults are context 2048, four CPU threads,
zero GPU layers, and 256 output tokens; configured upper bounds are 8192, 16,
and 1024. Before generation, the provider applies the same GGUF chat handler
used by `create_chat_completion()` and counts its rendered prompt with the
loaded model tokenizer. It reserves the effective output-token limit inside
`LLAMA_CPP_N_CTX`; it never increases context size or silently truncates
operational findings. When a multi-task response is too large, lower-score
retrieved reference chunks may be removed first while retaining source
references. If required operational content and at least one retrieved
reference cannot fit, the request returns a recoverable context-limit failure.
The provider sends system and user messages, maps `do_sample` to temperature,
and removes a completed Qwen3 `<think>...</think>` block from displayed output.
The output-token cap bounds generation, but neither a prompt instruction nor
tag filtering guarantees the model will not produce unmarked reasoning.
`response_format="json"` remains prompt-based; JSON validity is not guaranteed
or grammar-constrained by this provider.

Synthetic mode uses the existing SQLite/in-memory fixtures, disables RAG, and
keeps fraud-risk assessment deterministic. The target GGUF was not available
locally during this implementation, and the installed environment did not
include `llama-cpp-python`; its embedded template and actual inference have not
been verified. A mocked unit test does not validate real model loading,
inference quality, memory use, or performance. The file is about 1.28 GB on
disk, while inference also needs runtime, context/KV-cache, and working memory.
Check available RAM before first loading it; keep other memory-intensive
applications in mind and do not increase context/thread settings until actual
inference has been measured.

To switch without changing the model configuration, select the provider
explicitly when starting a new terminal:

```powershell
.\.venv\Scripts\python.exe -m scripts.manual.run_agent `
  --composition synthetic --provider qwen3
.\.venv\Scripts\python.exe -m scripts.manual.run_agent `
  --composition synthetic --provider fake
```

`llama-cpp-python` and the GGUF model are optional and are not provided by
this repository. A successful mocked unit test does not validate actual model
loading, inference quality, memory use, or performance.

### Support cases, escalations, and Investigator referrals

Phase 3 Support operations use a separate SQLite store. Its default path is
`data/support_operations/support_operations.sqlite3`; override it with
`SUPPORT_OPERATIONS_DB_PATH` when a different local or managed persistent
volume is required. The store initializes a versioned schema and refuses to
open a database created by a newer unsupported schema version. Preserve this
file when retaining cases, notes, referrals, and audit history.

Referral and escalation configuration is intentionally empty by default:

| Environment variable | Purpose | Default |
|---|---|---|
| `SUPPORT_FRAUD_REFERRAL_CATEGORIES` | Comma-separated approved referral category identifiers | Empty; referral submission is unavailable |
| `SUPPORT_ESCALATION_RECIPIENTS` | Comma-separated approved recipient identity keys | Empty; escalation creation is unavailable |

Populate these values only from an approved business/identity configuration;
the application does not infer a supervisor, team, or referral taxonomy.
Assigning a case to another employee requires
`support:case:assign:<normalized-identity>`. Reassigning an accepted referral
requires `fraud:referral:assign:<normalized-identity>`. Do not grant these
scopes to a synthetic identity without an approved authorization decision.

Case access is limited to the authenticated Support subject that created or is
currently assigned the case. Internal notes and Support activity remain in the
Support case view. Investigator referral views contain only fields explicitly
submitted through the referral form and referral workflow history; creating a
referral does not create an investigation. Support has no route to Investigator
customer, transaction, account, balance, risk, alert, graph, or investigation
services. Do not put sensitive evidence into case descriptions or referral
summaries; customer-profile lookup remains blocked pending the separate
authoritative-source, field-allowlist, masking, and entitlement approvals.
