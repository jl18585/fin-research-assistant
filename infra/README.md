# The public demo on Azure

One container (API and web interface, 0 to 1 replica) and one PostgreSQL server with the 70 filings.
Visitors can ask and read without a key; uploads, stored answers and evaluation runs need the owner's key.

**State: written and checked with the Bicep compiler, not deployed yet.** Nothing here has run against Azure.

## Steps

1. Open [Azure Cloud Shell](https://shell.azure.com) (Bash), upload `infra/azure_setup.sh`, and run
   `bash azure_setup.sh jl18585/fin-research-assistant`. It lists the regions your subscription allows.
   Run it again with one of them: `bash azure_setup.sh jl18585/fin-research-assistant <region>`.
2. It prints four variables and two secrets. Add them in GitHub under Settings > Environments > `production`.
   While the repository is private the image is too: also add a secret `GHCR_READ_TOKEN`, a classic personal
   access token with only `read:packages`. Once the package is public, leave it out.
3. Actions > deploy > Run workflow. GitHub shows the button only when `deploy.yml` is on the default branch.
   The first run embeds the filings (one to three hours); later runs take minutes.

To remove everything: `az group delete --name fra-demo`.

## What it can cost

| | Limit |
|---|---|
| PostgreSQL B1ms, 32 GB | free for 12 months on Azure for Students (750 hours a month), then billed |
| Container App | sleeps when unused; free grant 180,000 vCPU-seconds a month, which is 100 hours awake at 0.5 vCPU |
| Model | visitors together at most about `publicBudgetUsd` (0.50 USD) per UTC day, 6 requests a minute each |

The model cap is checked before each question, so questions already running can go past it by their own
cost (0.003 to 0.005 USD each). The owner's key has no cap. Set a spending limit in the Anthropic console as well.

Free amounts as listed on [Azure for Students](https://azure.microsoft.com/free/students/), read 2027-01-01.

## Choices

- **No stored cloud password.** GitHub signs in with OpenID Connect; the identity can change one resource group.
- **No worker.** The demo's filings do not change, and a worker that waits for jobs never sleeps.
- **The filings are built with the image that serves them**, so passages and questions are embedded by the
  same model version, and are copied over in one transaction: the database has all of them or none.
- **The embedding model is in the image**, so a container that starts from zero does not download it.
- **One replica at most**, because the per-visitor limit is counted in memory. More would need a shared counter.
- **The database has a public address**, open to Azure's network and, during a deployment, to the runner; TLS
  and a 36-character password protect it. A private network would be the next step for anything but public data.
