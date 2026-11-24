---
name: inspect-connector-readiness
description: Report which external accounts are connected and healthy, and identify exact remaining operator setup without changing connector state.
allowed-tools: [connector_list_accounts, connector_account_health]
---

# Inspect Connector Readiness

1. Call `connector_list_accounts` once without a provider filter. Do not call
   tool-discovery helpers; the two tools declared above are the complete tool
   surface for this read-only check.
2. Treat only returned connection records as connected credentials. A provider
   marked configured may merely require no separate app registration; it does
   not prove that an account or bot token is connected.
3. Run `connector_account_health` once for each ready canonical connection, up
   to ten connections. Report any additional connections as not health-checked.
4. Summarize connected accounts, health, permitted effects, and the exact
   provider setup still required. Mention superseded records only as retained
   local history; never claim the model can clean them up.
5. Never change policy, start authorization, import a token, disconnect an
   account, or invoke provider content tools during a readiness check.
6. Keep a routine readiness answer under 350 words. Do not enumerate a
   provider's full capability/tool catalog unless the user asks for it; group
   providers that need the same setup and lead with the actionable result.
