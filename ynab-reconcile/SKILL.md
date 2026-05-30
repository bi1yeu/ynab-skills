---
name: ynab-reconcile
description: Guide the user through reconciling YNAB accounts account-by-account against bank balances using the local YNAB API helper. Use whenever the user wants to reconcile YNAB, compare bank balances to YNAB cleared balances, clear imported transactions, lock reconciled transactions, or work through account discrepancies. This skill should trigger even if the user says "balance my accounts", "my bank and YNAB don't match", or "help me reconcile checking/cards".
---

# YNAB Reconcile

Use `scripts/reconcile_accounts.py` to walk accounts one at a time:

1. List open YNAB accounts and choose the next account yourself unless the user specified one.
2. Compare bank balance against YNAB cleared balance.
3. If balances differ, inspect uncleared/recent transactions and guide user to clear, add, delete, or fix transactions.
4. If balances match, dry-run locking cleared transactions as `reconciled`, ask before applying, then verify.

YNAB reconciliation concept: bank balance should match YNAB cleared balance. Uncleared transactions are excluded until they appear at bank. When match is confirmed, reconciled transactions are locked so later edits are visible.

Requires `uv`. Run all Python commands and dependency installs through `uv`; do not call `python`, `pip`, or `./.venv/bin/python` directly. For one-off runs, use `uv run --with ynab --with python-dotenv python ...`. If installing dependencies into a project, use `uv add ynab python-dotenv`.

## Workflow

1. Start with `list-accounts`. Pick the next open account yourself unless the user specified account/order; do not ask them to choose first.
2. For selected account, inspect YNAB `cleared_balance`, `balance`, `uncleared_balance`, and `last_reconciled_at`.
3. If YNAB looks internally consistent, tell the user which external posted balance would make the account match: the bank posted balance must equal YNAB `cleared_balance`. Ask whether their true posted/current balance equals that value. If yes, proceed to reconciliation without requiring a separate `compare` first; if they provide a different value, run `compare` with it.
4. Ask for statement/as-of date if needed; default to today's date only after confirming that is the intended reconciliation date.
5. Run `compare` with bank balance. Show whether YNAB cleared balance matches.
6. If difference exists, run `uncleared` and investigate likely causes:
   - Bank-posted transaction still uncleared in YNAB.
   - Missing YNAB transaction.
   - Duplicate YNAB transaction.
   - Wrong amount, date, account, or transfer target.
   - Pending bank transaction included by mistake in bank balance.
7. If recent lookback does not explain the discrepancy, widen `uncleared --since-days` enough to catch old unreconciled transactions before declaring it unexplained.
8. Clear only transactions that user confirms have posted at bank. Delete transactions only after explicit confirmation of exact target; deletion is destructive.
9. Re-run `compare` after every change.
10. When diff is exactly zero, run `mark-reconciled` without `--apply` first. Summarize candidate transaction count and ask before applying.
11. After applying, re-run `compare` and report the final cleared, working, uncleared, and diff values.
12. Tell the user that the API marks transactions as `reconciled`, but the public YNAB API/SDK does not update the account-level `last_reconciled_at` timestamp/UI badge. To mark the account itself reconciled in the UI, they must use YNAB's Reconcile flow manually.
13. Move to next open account until user stops or all requested accounts are done.

## Discrepancy Escalation

- Prefer explaining every difference by matching bank-posted activity to YNAB transactions before making changes.
- Check older uncleared transactions, not only recent transactions. Old uncleared transactions can keep working balance away from cleared balance even after cleared balance matches bank.
- If a discrepancy cannot be explained from YNAB alone, ask the user to download a CSV/export of bank transactions for the relevant date range and provide it. Compare bank CSV rows against YNAB transactions to find missing, duplicate, stale, or wrong-account items.
- Do not create balance adjustments by default. Use them only if the user explicitly chooses an adjustment after the investigation is exhausted.

## Commands

List accounts:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py list-accounts
```

Compare one account to bank balance:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py compare \
  --account-contains "Checking" \
  --bank-balance 1234.56
```

Show uncleared and recent transactions:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py uncleared \
  --account-contains "Checking" \
  --since-days 45
```

Dry-run clearing posted transactions:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py mark-cleared \
  --transaction-id 11111111-1111-1111-1111-111111111111 \
  --transaction-id 22222222-2222-2222-2222-222222222222
```

Apply clearing posted transactions:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py mark-cleared \
  --transaction-id 11111111-1111-1111-1111-111111111111 \
  --transaction-id 22222222-2222-2222-2222-222222222222 \
  --apply
```

Dry-run locking cleared transactions as reconciled after balances match:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py mark-reconciled \
  --account-contains "Checking" \
  --bank-balance 1234.56 \
  --through-date YYYY-MM-DD
```

Apply locking cleared transactions as reconciled:

```sh
uv run --with ynab --with python-dotenv python .opencode/skills/ynab-reconcile/scripts/reconcile_accounts.py mark-reconciled \
  --account-contains "Checking" \
  --bank-balance 1234.56 \
  --through-date YYYY-MM-DD \
  --apply
```

## Guardrails

- Dry-run first. `--apply` is required for all writes.
- Do not mark transactions cleared unless user confirms they are posted at bank.
- Do not mark transactions reconciled unless `compare` shows exact zero difference.
- Do not create balance-adjustment transactions by default. Prefer finding missing, duplicate, or uncleared transactions.
- Do not assume a discrepancy is only recent; widen lookback before getting stuck.
- If stuck, request bank CSV/export and compare it with YNAB transactions.
- Stop and report if multiple accounts match `--account-contains`; ask user to choose exact account.
- For credit cards, use bank's current posted balance with same sign convention shown in YNAB. If unsure, run `compare`, explain diff direction, and ask user to confirm.
- Preserve each transaction's existing account, date, amount, payee, category, memo, approved, flag, and subtransactions when changing only cleared status.
- If making many YNAB changes, use bulk endpoints (for example `update_transactions`) rather than one request per transaction to avoid rate limits.

## API Notes

- `scripts/reconcile_accounts.py` loads `.env` via `python-dotenv`. Ensure `YNAB_API_KEY` is present in `.env` or exported. If the user needs an API key, direct them to https://api.ynab.com/.
- Use `uv add ynab python-dotenv` for persistent project installs, or `uv run --with ynab --with python-dotenv ...` for one-off runs.
- Current `ynab` SDK exposes budgets as plans: use `ynab.PlansApi(...).get_plans()` for budget selection, then pass the selected plan id as a string into accounts/transactions APIs.
- Current `ynab` SDK returns UUID objects for plan/account ids but validates API method ids as strings; convert ids with `str(...)` at every API boundary.
- YNAB API is rate limited (see https://support.ynab.com/en_us/the-ynab-api-an-overview-BJMgQ3zAq). Prefer bulk transaction APIs for batched clears/reconciles/deletes when many changes are needed; per-transaction loops can exhaust the request budget.
- YNAB amounts are milliunits internally; script accepts/display dollars.
- Account fields used: `balance`, `cleared_balance`, `uncleared_balance`, `last_reconciled_at`.
- Transaction cleared statuses are `uncleared`, `cleared`, and `reconciled`.
- Updating transactions to `reconciled` does not update `account.last_reconciled_at` or the UI's account-level reconciliation badge. The public API/SDK does not expose that account-level finish-reconciliation action; tell the user to finish in YNAB UI if they want the badge/timestamp updated.
