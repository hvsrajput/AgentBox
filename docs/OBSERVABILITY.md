# AgentBox Observability Console

AgentBox records enough evidence to explain why a scripted agent was allowed, blocked or stopped. The console makes that evidence searchable and connects the same run to playback, policy comparison, live observation, an audit, and persistent terminal history.

## Start locally

From the repository root, use the Python environment prepared by `./setup.sh`.

```bash
./agentbox-console
./agentbox-console --port 8765 --trace trace.json
```

Open `http://127.0.0.1:8765`. The console binds to IPv4 loopback and exits on Ctrl+C. Historical analysis uses Python, existing PyYAML and a browser. Docker is needed to create real tool executions. No browser, console process, frontend build step or network download is needed for the assignment CLI.

Import JSON through the file picker, provide one or more explicit `--trace` startup files, or open a saved run from **Run History**. Browser imports stay in bounded server memory and disappear when the server exits. The raw JSON viewer previews large values and offers the original imported bytes for download.

## Architecture

```mermaid
flowchart LR
  CLI[AgentBox CLI] --> Recorder[Existing trace recorder]
  Recorder --> JSON[Original trace JSON]
  Recorder -->|Explicit opt-in| Queue[Bounded asynchronous queue]
  Queue --> DB[Private SQLite history and live events]
  JSON --> Import[Explicit local import]
  Import --> Adapter[Normalized execution evidence]
  DB --> Adapter
  Adapter --> API[Loopback HTTP API]
  API --> Browser[Six views in one browser app]
  Adapter --> Policy[Existing policy engine for hypothetical comparisons]
```

`src/observability/trace.py` indexes the existing trace format by run and call ID. Version 1.0 events use their combined sequence. Older traces use source-array order when a common order is unavailable. Missing times, task names, agent fields and cleanup data remain unknown. Terminal records use the runtime run ID and an independently stored task label. The viewer links request, approval, decision, dispatch and result evidence while retaining separate timeline entries.

`server.py` exposes fixed static assets and bounded JSON endpoints. The HTML shell, preview-derived stylesheet, shared DOM components and view modules run directly in the browser. Import parsing happens on the backend. Event pages load at most 100 rows in the trace UI, and replay loads groups of 20.

| View | Evidence and interaction |
|---|---|
| Trace viewer | Search and filter the ordered timeline. Inspect linked decisions, arguments, timing and results, then jump to playback, policy or audit. |
| Replay | Seek or play back the recorded events. Timing comes from adjacent recorded timestamps, with an option to compress idle time. Missing timing uses step-based pacing. The workspace panel displays successful recorded reads and writes through the selected event. A later shell operation marks earlier file observations as potentially changed. Initial data and deletions are unavailable in the current trace format. |
| Policy simulator | Uses the existing parser, tool registry and policy engine. Requests are charged in order, including invalid or denied calls. A zero call or time limit prevents processing. Recorded time estimates are used until authorization or approval introduces timing uncertainty. Later decisions are conditional. Approval requirements remain unresolved and no tool outcome is predicted. JSON policy exports can be read as YAML. |
| Live monitor | Polls a bounded monotonic event cursor with backoff. The display can pause while recording continues. The run ID identifies each observed agent. Budget bars show requests used, and CPU and memory appear as unavailable. The recent agent list shows terminal states separately from running ones. |
| Audit report | Deterministic findings link to recorded events. Counts and the chart derive from observed requests and policy decisions. Download JSON, Markdown or standalone HTML, or print to PDF in the browser. Downloaded reports omit raw payloads and free-text evidence by default. |
| Run History | Search by task or ID, filter by status, UTC date and tool, sort by start time or duration, and page through terminal records. Open a run in any analytical view, download its stored trace, or explicitly confirm record deletion. |

Replay and simulation use recorded evidence alone. No browser route dispatches a tool, changes a runtime policy, reads a workspace, or starts an agent.

## Opt-in recording

```bash
export AGENTBOX_RECORD=1
./agentbox run --task task.json --policy policy.yaml --out trace.json
```

The export applies to the current terminal and its children. Add it to the shell profile if you want recording enabled in future terminal sessions. Use `unset AGENTBOX_RECORD` to disable it. Each run retains its own UUID even if its original output path is reused. The recorder writes outside the agent workspace even while the browser and console server are closed. Concurrent terminal processes share SQLite. The runtime does no SQLite work when recording is disabled.

The default database is `.agentbox-observability/history.sqlite3` under the checkout and is ignored by Git. An alternative private directory can be set for both the CLI and console with `AGENTBOX_HISTORY_DIR`. The console also accepts `--history-dir`. The directory must be owned by the current user and accessible only to that user. A setting that points into the AgentBox workspace tree is rejected.

| Environment setting | Default | Meaning |
|---|---|---|
| `AGENTBOX_RECORD` | off | Set to `1` to opt in. |
| `AGENTBOX_HISTORY_RUNS` | 100 | Completed records retained, from 1 to 1,000. |
| `AGENTBOX_HISTORY_DAYS` | 30 | Age limit checked when a run is saved. |
| `AGENTBOX_HISTORY_MIB` | 64 | Logical stored trace bytes, from 1 to 512 MiB. SQLite pages and WAL overhead are separate. |

Recording uses a 128-event handoff queue and a bounded final flush outside timed execution. Storage failure or termination can leave an incomplete history entry or no entry. The original trace remains independent. The database retains 3,000 recent live events and reports detectable cursor gaps. The console caps a trace at 8 MiB and 12,000 events. Oversized terminal records can appear without a downloadable trace.

## Local security and troubleshooting

- The API validates the loopback Host and Origin, requires a per-server random session token for data endpoints, and supplies a restrictive Content Security Policy. The token is sent in a request header. There is no CORS, service-account access, Docker endpoint, or browser-supplied filesystem path.
- Recorded content is displayed as text. The application stores only the selected run key in browser session storage. Raw imports remain inspectable, so handle them as sensitive.
- History records AgentBox tool activity and the task label. It does not inspect host terminal commands, terminal passwords, environment credentials, or shell history. Known secret patterns and common credential-file evidence are redacted in stored copies. Automatic redaction cannot recognize every sensitive value in an arbitrary tool result. Use benign tasks for demonstrations and review downloads before sharing. History deletion applies to the local record and associated feed, with ordinary SQLite deletion semantics.
- For a port conflict, use `./agentbox-console --port 8766`. For an empty monitor, check the terminal's opt-in and confirm that the console and CLI use the same history directory. A trace import error identifies invalid, unsupported or oversized input. The independently stored history still works after restarting the server.

## Verification and demonstration

```bash
.venv/bin/python -m unittest tests.test_observability -v
AGENTBOX_INTEGRATION=1 .venv/bin/python -m unittest tests.test_observability -v
```

The integration suite uses harmless commands to check three and five concurrent CLI processes. The standard tests cover older and large synthetic traces, chronological replay, policy accounting, immutable evidence, audit exports, storage limits and persistence. HTTP tests cover host/origin validation, authorization, size limits and route boundaries. The Part B checker remains independent.

Prepare a real sample from one terminal. Choose a private temporary output directory accessible from your Docker context if you also place the repository there.

```bash
demo=$(mktemp -d)
export AGENTBOX_RECORD=1
./agentbox run --task task.json --policy policy.yaml --out "$demo/meeting.json"
.venv/bin/python -I scripts/validate_trace.py "$demo/meeting.json"
./agentbox-console --trace "$demo/meeting.json"
```

For the live section, use a second terminal from the checkout. The short wait gives the monitor time to show concurrent state.

```bash
live=$(mktemp -d)
cat > "$live/task.json" <<'JSON'
{"task":"Concurrent workspace check","script":[{"tool_call":{"name":"shell","args":{"command":"python3 -c \"import time; time.sleep(8)\""}}}]}
JSON
for i in 1 2 3 4 5; do
  AGENTBOX_RECORD=1 ./agentbox run --task "$live/task.json" --policy policy.yaml --out "$live/trace-$i.json" &
done
wait
```

| Time | Action and speaking cue |
|---|---|
| 0–10 s | Open the recorded meeting run. “This is the existing AgentBox CLI trace. Four tool requests were charged.” |
| 10–23 s | Select the denied shell request. “The inspector shows the recorded allowlist decision and the absence of dispatch.” |
| 23–35 s | Seek to the recorded write and result. “Playback uses saved events. The workspace panel reconstructs observations from successful tool results.” |
| 35–48 s | In Policy Simulator, toggle the hypothetical `date` permission. “The policy engine changes the authorization comparison. The running policy and trace stay the same.” |
| 48–62 s | Launch the prepared concurrent batch and open Live Monitor. “These are live opted-in AgentBox runs. The bars show calls consumed.” |
| 62–75 s | Return to the meeting run, open the audit and select the denial finding. “Each finding links to evidence. Reports export as JSON, Markdown, HTML or PDF.” |
