#!/usr/bin/env python3
"""Guide YNAB account reconciliation with safe dry-run defaults."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

import ynab
from dotenv import load_dotenv
from ynab.models.patch_transactions_wrapper import PatchTransactionsWrapper
from ynab.models.save_transaction_with_id_or_import_id import SaveTransactionWithIdOrImportId
from ynab.models.transaction_cleared_status import TransactionClearedStatus
from ynab.rest import ApiException


def money_to_mu(raw: str) -> int:
    normalized = raw.strip().replace("$", "").replace(",", "")
    return int((Decimal(normalized) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def mu_to_usd(mu: int | None) -> Decimal:
    return (Decimal(int(mu or 0)) / Decimal(1000)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cleared_value(raw) -> str:
    return getattr(raw, "value", raw) or ""


def configure_api():
    load_dotenv()
    api_key = os.getenv("YNAB_API_KEY")
    if not api_key:
        raise SystemExit("YNAB_API_KEY not set (ensure .env contains it)")
    return ynab.ApiClient(ynab.Configuration(access_token=api_key))


def choose_budget(api_client, budget_name: str | None):
    budgets = ynab.PlansApi(api_client).get_plans().data.plans
    if not budgets:
        raise SystemExit("No budgets returned by YNAB API")
    if not budget_name:
        return budgets[0]
    match = next((b for b in budgets if b.name == budget_name), None)
    if not match:
        available = ", ".join(b.name for b in budgets)
        raise SystemExit(f'Budget "{budget_name}" not found. Available: {available}')
    return match


def active_accounts(api_client, budget_id: str):
    accounts = ynab.AccountsApi(api_client).get_accounts(budget_id).data.accounts
    return [a for a in accounts if not getattr(a, "closed", False) and not getattr(a, "deleted", False)]


def find_account(api_client, budget_id: str, account_id: str | None, account_contains: str | None):
    accounts = active_accounts(api_client, budget_id)
    if account_id:
        match = next((a for a in accounts if str(a.id) == account_id), None)
        if not match:
            raise SystemExit(f"Account id not found or closed/deleted: {account_id}")
        return match
    if not account_contains:
        raise SystemExit("Provide --account-id or --account-contains")
    matches = [a for a in accounts if account_contains.lower() in (a.name or "").lower()]
    if not matches:
        raise SystemExit(f"No open account matches: {account_contains}")
    if len(matches) > 1:
        print(f"Multiple accounts match {account_contains!r}. Use --account-id.", file=sys.stderr)
        for a in matches:
            print(f"- id={a.id} name={a.name} cleared={mu_to_usd(a.cleared_balance)} balance={mu_to_usd(a.balance)}", file=sys.stderr)
        raise SystemExit(2)
    return matches[0]


def print_account(account) -> None:
    print(f"id: {account.id}")
    print(f"name: {account.name}")
    print(f"type: {account.type}")
    print(f"on_budget: {account.on_budget}")
    print(f"balance: {mu_to_usd(account.balance)} (mu={account.balance})")
    print(f"cleared_balance: {mu_to_usd(account.cleared_balance)} (mu={account.cleared_balance})")
    print(f"uncleared_balance: {mu_to_usd(account.uncleared_balance)} (mu={account.uncleared_balance})")
    print(f"last_reconciled_at: {getattr(account, 'last_reconciled_at', None) or ''}")


def print_txn(t) -> None:
    print(
        f"- id={getattr(t, 'id', '')} date={getattr(t, 'var_date', '')} "
        f"amount={mu_to_usd(getattr(t, 'amount', 0))} cleared={cleared_value(getattr(t, 'cleared', ''))} "
        f"approved={getattr(t, 'approved', '')} payee={getattr(t, 'payee_name', '')} "
        f"category={getattr(t, 'category_name', '')} memo={getattr(t, 'memo', '')}"
    )


def compare_account(account, bank_balance: str) -> int:
    bank_mu = money_to_mu(bank_balance)
    cleared_mu = int(account.cleared_balance or 0)
    diff_mu = bank_mu - cleared_mu
    print_account(account)
    print(f"bank_balance: {mu_to_usd(bank_mu)} (mu={bank_mu})")
    print(f"difference_bank_minus_ynab_cleared: {mu_to_usd(diff_mu)} (mu={diff_mu})")
    if diff_mu == 0:
        print("status: MATCH - account can be reconciled/locked after user confirms bank date")
    else:
        print("status: DIFFERENCE - inspect uncleared, missing, duplicate, or wrong-account transactions")
    return diff_mu


def update_cleared_status(tx_api, budget_id: str, txn, status: TransactionClearedStatus, apply: bool) -> None:
    payload = PatchTransactionsWrapper(transactions=[SaveTransactionWithIdOrImportId(id=getattr(txn, "id"), cleared=status)])
    print_txn(txn)
    print(f"  target_cleared: {status.value}")
    if not apply:
        print("  dry_run: not applying")
        return
    try:
        tx_api.update_transactions(budget_id, payload)
    except ApiException as e:
        raise SystemExit(f"YNAB API error updating transaction: status={e.status} reason={e.reason} body={e.body}")
    print("  updated: yes")


def command_list_accounts(api_client, budget) -> None:
    print(f"budget: {budget.name} ({budget.id})")
    for account in active_accounts(api_client, str(budget.id)):
        print(
            f"- id={account.id} name={account.name} type={account.type} "
            f"cleared={mu_to_usd(account.cleared_balance)} balance={mu_to_usd(account.balance)} "
            f"uncleared={mu_to_usd(account.uncleared_balance)} last_reconciled_at={getattr(account, 'last_reconciled_at', None) or ''}"
        )


def command_compare(api_client, budget, args) -> None:
    account = find_account(api_client, str(budget.id), args.account_id, args.account_contains)
    compare_account(account, args.bank_balance)


def command_uncleared(api_client, budget, args) -> None:
    budget_id = str(budget.id)
    account = find_account(api_client, budget_id, args.account_id, args.account_contains)
    since_date = date.today() - timedelta(days=args.since_days)
    txns = ynab.TransactionsApi(api_client).get_transactions_by_account(
        budget_id, str(account.id), since_date=since_date
    ).data.transactions
    print_account(account)
    print(f"transactions_since: {since_date.isoformat()}")
    shown = 0
    for txn in sorted(txns, key=lambda t: str(getattr(t, "var_date", "")), reverse=True):
        if args.all or cleared_value(getattr(txn, "cleared", "")) != "reconciled":
            print_txn(txn)
            shown += 1
    print(f"shown: {shown}")


def get_transactions_by_ids(tx_api, budget_id: str, ids: Iterable[str]):
    for txn_id in ids:
        yield tx_api.get_transaction_by_id(budget_id, txn_id).data.transaction


def command_mark_cleared(api_client, budget, args) -> None:
    tx_api = ynab.TransactionsApi(api_client)
    for txn in get_transactions_by_ids(tx_api, str(budget.id), args.transaction_id):
        if cleared_value(getattr(txn, "cleared", "")) == "reconciled":
            raise SystemExit(f"Refusing to change already reconciled transaction: {getattr(txn, 'id', '')}")
        update_cleared_status(tx_api, str(budget.id), txn, TransactionClearedStatus.CLEARED, args.apply)


def command_mark_reconciled(api_client, budget, args) -> None:
    budget_id = str(budget.id)
    account = find_account(api_client, budget_id, args.account_id, args.account_contains)
    diff_mu = compare_account(account, args.bank_balance)
    if diff_mu != 0:
        raise SystemExit("Refusing to mark reconciled: bank balance does not match YNAB cleared balance")
    through = date.fromisoformat(args.through_date)
    tx_api = ynab.TransactionsApi(api_client)
    txns = tx_api.get_transactions_by_account(budget_id, str(account.id)).data.transactions
    candidates = []
    for txn in txns:
        txn_date = date.fromisoformat(str(getattr(txn, "var_date", "")))
        if txn_date <= through and cleared_value(getattr(txn, "cleared", "")) == "cleared":
            candidates.append(txn)
    print(f"reconcile_through_date: {through.isoformat()}")
    print(f"candidate_cleared_transactions: {len(candidates)}")
    for txn in sorted(candidates, key=lambda t: str(getattr(t, "var_date", ""))):
        update_cleared_status(tx_api, budget_id, txn, TransactionClearedStatus.RECONCILED, args.apply)


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--budget-name", default=None, help="Budget name (default: first budget)")


def add_account_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--account-id", default=None, help="Exact YNAB account id")
    parser.add_argument("--account-contains", default=None, help="Case-insensitive substring match on account name")


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile YNAB accounts with bank balances.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list-accounts", help="List open accounts and balances")
    add_common(p)

    p = sub.add_parser("compare", help="Compare YNAB cleared balance to bank balance")
    add_common(p)
    add_account_args(p)
    p.add_argument("--bank-balance", required=True, help="Bank posted/current balance in dollars")

    p = sub.add_parser("uncleared", help="Show unreconciled/recent transactions for an account")
    add_common(p)
    add_account_args(p)
    p.add_argument("--since-days", type=int, default=45, help="Lookback window (default: 45)")
    p.add_argument("--all", action="store_true", help="Include reconciled transactions too")

    p = sub.add_parser("mark-cleared", help="Mark selected transactions cleared")
    add_common(p)
    p.add_argument("--transaction-id", action="append", required=True, help="Transaction id to mark cleared (repeatable)")
    p.add_argument("--apply", action="store_true", help="Write changes to YNAB")

    p = sub.add_parser("mark-reconciled", help="Mark cleared transactions reconciled after exact balance match")
    add_common(p)
    add_account_args(p)
    p.add_argument("--bank-balance", required=True, help="Bank posted/current balance in dollars")
    p.add_argument("--through-date", required=True, help="Statement/as-of date YYYY-MM-DD")
    p.add_argument("--apply", action="store_true", help="Write changes to YNAB")

    args = parser.parse_args()
    with configure_api() as api_client:
        budget = choose_budget(api_client, args.budget_name)
        if args.command == "list-accounts":
            command_list_accounts(api_client, budget)
        elif args.command == "compare":
            command_compare(api_client, budget, args)
        elif args.command == "uncleared":
            command_uncleared(api_client, budget, args)
        elif args.command == "mark-cleared":
            command_mark_cleared(api_client, budget, args)
        elif args.command == "mark-reconciled":
            command_mark_reconciled(api_client, budget, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
