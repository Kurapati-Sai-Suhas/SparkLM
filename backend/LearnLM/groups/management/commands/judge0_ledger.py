"""
Inspect and reconcile the durable Judge0 execution ledger (QP-G94, GR-148).

    python manage.py judge0_ledger show [--run RUN_ID] [--unfinished]
    python manage.py judge0_ledger reconcile --run RUN_ID \\
        --decision resubmit|abandon --operator alice --reason "..." --confirm
    python manage.py judge0_ledger abandon --run RUN_ID --operator alice \\
        --reason "..." --confirm

`show` reads only and never prints — or reads — a provider token: every
read here is token-free (GR-159, QP-G95), so a role holding
`LEDGER_OPERATOR_GRANTS` (every event column except `token`) can show,
reconcile and abandon.

A POST whose answer was lost (read timeout, connection dropped after
sending, a 5xx, an unreadable 2xx) may have created a billable submission;
the run that made it stops, and a resume refuses (SAFE STOP) until an
operator decides here. No command ever resubmits such a POST on its own.

  reconcile --decision resubmit   every UNKNOWN POST of the run is treated
      as spent and lost: it stays counted against the run's budget, and the
      next `--resume` may POST those executions again.
  reconcile --decision abandon / abandon
      the run is closed without evidence; a new run may then start.

Both are attributed to the operator, need a reason and `--confirm`, and are
append-only ledger events. Both are refused while ANY process is executing
the run (QP-G94 review G-02): stop or wait for that process first.

On a production database the decision passes the same gates as every other
writer (QP-G94 review G-08): the connected role must be one of
`ALLOWED_LEDGER_OPERATOR_ROLES` (learnlm_oracle_rw, learnlm_certify_rw),
hold `LEDGER_OPERATOR_PROBE` and none of `LEDGER_OPERATOR_FORBIDDEN`.
"""

from django.core.management.base import BaseCommand, CommandError

from groups import judge0_ledger as jl
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust


class Command(BaseCommand):
    help = "Show, reconcile or abandon Judge0 execution-ledger runs."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("show", "reconcile",
                                               "abandon"))
        parser.add_argument("--run", metavar="RUN_ID")
        parser.add_argument("--unfinished", action="store_true")
        parser.add_argument("--decision", choices=("resubmit", "abandon"))
        parser.add_argument("--operator", metavar="USERNAME")
        parser.add_argument("--reason", default="")
        parser.add_argument("--confirm", action="store_true")
        parser.add_argument("--alias", default="default")

    def handle(self, *args, **options):
        alias = options["alias"]
        action = options["action"]
        if action == "show":
            return self._show(options, alias)
        if not options["run"]:
            raise CommandError(f"{action} needs --run RUN_ID")
        if not options["confirm"]:
            raise CommandError(f"refusing: {action} is an attributed, "
                               f"append-only decision; pass --confirm")
        operator = trust.resolve_operator(options["operator"], alias)
        self._gate(alias, operator)
        try:
            run = jl.get_run(options["run"], alias)
            if action == "abandon":
                jl.abandon(run, operator=operator, reason=options["reason"],
                           using=alias)
                self.stdout.write(self.style.SUCCESS(
                    f"run {run.run_id} ABANDONED by {operator.username}"))
                return
            if not options["decision"]:
                raise CommandError("reconcile needs --decision "
                                   "resubmit|abandon")
            events = jl.reconcile(run, decision=options["decision"],
                                  operator=operator,
                                  reason=options["reason"], using=alias)
        except jl.LedgerError as exc:
            raise CommandError(f"refusing: {exc}") from exc
        self.stdout.write(self.style.SUCCESS(
            f"run {run.run_id}: {len(events)} event(s) recorded "
            f"({options['decision']}) by {operator.username}"))
        for line in jl.describe(run, alias):
            self.stdout.write(line)

    def _gate(self, alias, operator):
        """G-08: the writer gates, before anything is read for the
        decision or written."""
        identity = ops.describe_target(alias)
        if identity["is_production"]:
            ops.gate_writing_role(alias,
                                  allowed=ops.ALLOWED_LEDGER_OPERATOR_ROLES)
            ops.gate_write_privilege(
                alias, required=ops.LEDGER_OPERATOR_PROBE,
                forbidden=ops.LEDGER_OPERATOR_FORBIDDEN)
        else:
            ops.gate_write_privilege(alias,
                                     required=ops.LEDGER_OPERATOR_PROBE)
        ops.render_identity(self, identity, operator)

    def _show(self, options, alias):
        if options["run"]:
            try:
                runs = [jl.get_run(options["run"], alias)]
            except jl.LedgerError as exc:
                raise CommandError(str(exc)) from exc
        else:
            runs = list(jl.Judge0LedgerRun.objects.using(alias)
                        .order_by("-pk")[:50])
        for run in runs:
            try:
                ledger = jl.Ledger(run, alias, tokens=False)
                if options["unfinished"] and ledger.terminal_kind:
                    continue
                lines = jl.describe(run, alias)
            except jl.LedgerError as exc:
                raise CommandError(str(exc)) from exc
            for line in lines:
                self.stdout.write(line)
