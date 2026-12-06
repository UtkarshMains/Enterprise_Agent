# CoMind FieldOps — Expanded Hackathon Dataset (v2)

This expanded v2 package preserves the **exact same 14 files and table schemas** as v1 (zero extra files or tables added), while scaling up row counts across every dataset so your PostgreSQL queries, Qdrant RAG retrieval, and Hinglish benchmarks run at realistic enterprise scale. All original demo hero records (`pay-db-04`, `DT-904`, `OPS-214`, `INC-88390`..`INC-88411`, `WO-4088`, `INFRA-291`..`INFRA-307`) are preserved verbatim, and `INC-88412` / `INFRA-309` remain reserved for your live demo writes.

## Row Count Summary (Exact Same 14 Files)

| File | v1 Rows | v2 Rows | Notes |
| :--- | :---: | :---: | :--- |
| `servicenow_cmdb_ci.json` | 10 | **60** | Servers, switches, SANs, firewalls, PDUs, CRAC & regional branch routers across Mumbai, Gurugram, Bengaluru, Hyderabad, Pune, Noida, Jaipur, Chennai, Ahmedabad |
| `servicenow_incidents.json` | 7 | **120** | 24 active (New / In Progress) + 96 resolved/closed historical incidents with detailed `close_notes` for Qdrant RAG |
| `servicenow_work_orders.json` | 3 | **50** | Field Service hardware replacement work orders with part SKUs, cage/bin locations, stock levels & technician assignments |
| `dynatrace_alerts_metrics.json` | 7 | **60** | 25 `OPEN` + 35 `CLOSED` telemetry alerts with realistic 15-min spike metrics, root cause hints & runbook links |
| `jira_hardware_issues.json` | 5 | **60** | Hardware RMA, memory-leak, optic, PSU & kernel-panic bugs 100% cross-referenced to `servicenow_incidents.json` |
| `hinglish_eval_benchmark_25.csv` | 25 | **100** | Filename preserved for compatibility; expanded to 100 Hinglish prompts covering reads, barge-ins, read-backs, slot edits, retries & Saga rollbacks |
| `confluence_runbooks/*.md` | 6 files | **6 files** | Same 6 English Markdown SOPs (`OPS-214`, `OPS-308`, `OPS-412`, `OPS-519`, `OPS-604`, `OPS-715`), enriched with fleet coverage & threshold tables |
| `audio/server_room_fan_noise_16khz.wav` | 1 clip | **1 clip** | 15-second loopable 16 kHz mono server-room cooling-fan noise |

## Referential Integrity Guarantees
- 100% of `cmdb_ci` and `affectedEntity` references match valid records in `servicenow_cmdb_ci.json`.
- 100% of `linked_jira` / `servicenow_ref` pairs match bidirectionally between `servicenow_incidents.json` and `jira_hardware_issues.json`.
- 100% of `recommendedRunbook` codes map to the 6 Markdown SOPs in `confluence_runbooks/`.
