# Deployment

The web demo, on your computer and on Azure. [Back to the README](../README.md)

## How a job runs

```
browser ──upload, reply──► api/server.py ──► queue ──► api/worker.py, one process per run
   ▲                                                      │
   └──────────────── polls progress ◄─────────────────────┘
```

When the graph stops for the review, its state is saved and the process ends. The reply starts another one that continues from there. Files are processed one at a time, with a limit of 10 minutes per run.

| | Local | Azure |
|---|---|---|
| Files and paused runs | `jobs/`, 24 hours | Blob Storage |
| Queue | In memory | Storage Queue |
| Limits and email | No | Yes |
| Corrections are learned | Yes, through [retrain](agent.md#retrain) | No |
| File content in traces | Yes | No |

## Public mode

`ETLAI_PUBLIC=1` turns on the limits, the email and the privacy rules of the right column; `ETLAI_TABLE_ENDPOINT` moves the files and the queue to Azure. The Docker image always uses it, and the server refuses to listen outside localhost without it.

| Variable | Default | |
|---|---|---|
| `ETLAI_FILES_PER_EMAIL` | 2 | The email isn't verified: a courtesy limit |
| `ETLAI_FILES_PER_DAY` | 5 | For the whole demo |
| `ETLAI_SAMPLES_PER_DAY` | 30 | Samples need no email and run on learned code |
| `ETLAI_FIXES_PER_FILE` | 3 | Corrections, which call the model |
| `ETLAI_FIXES_PER_DAY` | 15 | For the whole demo |
| `ETLAI_CONTACT` | | Shown in the privacy notice |
| `ETLAI_TABLE_ENDPOINT` | | `https://<account>.table.core.windows.net`. Empty: everything stays on the local disk |
| `ETLAI_ALLOWED_HOSTS` | | Extra host names. The Container Apps one is added by itself |
| `ETLAI_SEPARATE_WORKER` | | See [below](#separate-worker) |

A file that the learned code can't handle also calls the model, so set a spending limit in the OpenAI project too.

## Azure

1. **Storage account**, with a lifecycle rule that deletes blobs after one day and without soft delete.
2. **Container registry.** Build the image in the cloud:
   ```bash
   az acr build --registry <registry> --image etlai:v1 .
   ```
3. **User-assigned managed identity**, with the roles *Storage Table*, *Blob* and *Queue Data Contributor* on the storage account.
4. **Container App** with that image and identity:
   - external ingress on port 8000, HTTPS only
   - 1 CPU, 2 GB, **0 to 1 replicas**: the limits assume a single one
   - variables `ETLAI_TABLE_ENDPOINT`, `AZURE_CLIENT_ID` (of the identity), `ETLAI_CONTACT`, and the [model](agent.md#settings) and [Langfuse](tracing.md#langfuse) ones, with the keys as secrets

To update it, build a new tag and deploy it as a new revision. If the identity lacks a role, the new revision doesn't start.

Emails are deleted after 90 days.

### Separate worker

For more files, the work can move to a second Container App: same image and identity, no ingress, command `.venv/bin/python -m api.consumer`, and a scale rule on the `jobs` queue. Give it the model and Langfuse variables, remove them from the web app, and set `ETLAI_SEPARATE_WORKER=1` there. The public app then has no access to the model. This setup hasn't been deployed yet.
