#!/usr/bin/env bash
# Run once, in Azure Cloud Shell (https://shell.azure.com, Bash). Nothing to install.
#
#   bash azure_setup.sh <github-owner/repository> <region>
#
# Creates a resource group and an identity that only this repository's `production` environment can
# use (OpenID Connect: no Azure password is stored in GitHub).  The identity may change this one
# resource group and nothing else.  Creates nothing that costs money.  Safe to run twice.
#
# Without a region it prints the ones this subscription allows: Azure for Students permits only a few.
set -euo pipefail
REPO="${1:?usage: azure_setup.sh <owner/repository> [region]}"
REGION="${2:-}"
GROUP="${GROUP:-fra-demo}"
IDENTITY="fra-demo-deploy"

if [ -z "$REGION" ]; then
  echo "Regions this subscription's policy allows (none listed = no restriction found):"
  az policy assignment list --query "[].parameters.listOfAllowedLocations.value[]" -o tsv | sort -u
  echo "Run again with one of them: bash azure_setup.sh $REPO <region>"
  exit 0
fi

for ns in Microsoft.App Microsoft.DBforPostgreSQL Microsoft.ManagedIdentity; do
  az provider register --namespace "$ns" --wait -o none
done
az group create --name "$GROUP" --location "$REGION" -o none
az identity create --name "$IDENTITY" --resource-group "$GROUP" -o none
CLIENT=$(az identity show -n "$IDENTITY" -g "$GROUP" --query clientId -o tsv)
PRINCIPAL=$(az identity show -n "$IDENTITY" -g "$GROUP" --query principalId -o tsv)
SUBSCRIPTION=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
az role assignment create --assignee-object-id "$PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "/subscriptions/$SUBSCRIPTION/resourceGroups/$GROUP" -o none
# GitHub names a repository in the token by name and permanent id (owner@id/repo@id), so that a
# deleted and re-registered name cannot inherit this access.  Repositories created before 2026-07-15
# may still send the short form: run with SUBJECT=repo:<owner>/<repository>:environment:production.
if [ -z "${SUBJECT:-}" ]; then
  SUBJECT=$(curl -fsS "https://api.github.com/repos/$REPO" | python3 -c '
import json, sys
r = json.load(sys.stdin)
print("repo:{}@{}/{}@{}:environment:production".format(r["owner"]["login"], r["owner"]["id"], r["name"], r["id"]))')
fi
az identity federated-credential create --name github --identity-name "$IDENTITY" --resource-group "$GROUP" \
  --issuer https://token.actions.githubusercontent.com --subject "$SUBJECT" \
  --audiences api://AzureADTokenExchange -o none

cat <<TXT

Done. In GitHub: $REPO > Settings > Environments > New environment > production, then add

Variables
  AZURE_CLIENT_ID        $CLIENT
  AZURE_TENANT_ID        $TENANT
  AZURE_SUBSCRIPTION_ID  $SUBSCRIPTION
  AZURE_RESOURCE_GROUP   $GROUP
Secrets
  DATABASE_PASSWORD      Fra1$(openssl rand -hex 16)
  OWNER_KEY              $(openssl rand -hex 24)
ANTHROPIC_API_KEY is already a secret of the repository.

Keep the two secrets in a password manager. To remove everything later: az group delete --name $GROUP
TXT
