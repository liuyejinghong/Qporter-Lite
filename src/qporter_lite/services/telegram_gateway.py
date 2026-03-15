from __future__ import annotations

import json
import shlex
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from qporter_lite.logging.setup import JsonLineLogger, LogEvent
from qporter_lite.services.notifier import TelegramNotifier
from qporter_lite.services.runtime_status import assess_runtime_health, iso_now, stale_after_seconds


MAX_TELEGRAM_MESSAGE_LENGTH = 3500
APPROVAL_TTL_SECONDS = 300
VERIFICATION_TTL_SECONDS = 600
GLOBAL_VERIFICATION_SCOPE = "__global__"


@dataclass(slots=True)
class TelegramPendingApproval:
    approval_id: str
    command: str
    command_text: str
    cli_command: list[str]
    symbol: str | None
    requested_at: str
    expires_at: str


@dataclass(slots=True)
class TelegramVerificationRecord:
    status_at: str | None = None
    healthcheck_at: str | None = None
    reconcile_at: str | None = None
    healthcheck_ok: bool = False
    reconcile_ok: bool = False
    status_response: str | None = None
    healthcheck_response: str | None = None
    reconcile_response: str | None = None


@dataclass(slots=True)
class TelegramGatewayState:
    last_update_id: int | None
    last_command_at: str | None
    last_command_text: str | None
    last_fetch_at: str | None = None
    last_fetch_error_at: str | None = None
    last_fetch_error: str | None = None
    runtime_status: str | None = None
    runtime_run_id: str | None = None
    stale_after_seconds: int | None = None
    pending_approval: TelegramPendingApproval | None = None
    verification_records: dict[str, TelegramVerificationRecord] = field(default_factory=dict)


@dataclass(slots=True)
class TelegramGatewayResult:
    cycle_count: int
    processed_update_count: int
    responded_update_count: int
    blocked_update_count: int
    last_update_id: int | None
    runtime_health: str = "unknown"
    last_fetch_at: str | None = None
    last_fetch_error: str | None = None
    run_id: str | None = None


@dataclass(slots=True)
class TelegramIncomingMessage:
    update_id: int
    chat_id: str
    text: str
    username: str | None


@dataclass(slots=True)
class TelegramBlockedReason:
    category: str
    code: str
    detail: str
    next_step: str


def load_gateway_state(state_dir: Path) -> TelegramGatewayState:
    path = state_dir / "telegram_gateway_state.json"
    if not path.exists():
        return TelegramGatewayState(last_update_id=None, last_command_at=None, last_command_text=None)
    payload = json.loads(path.read_text(encoding="utf-8"))
    pending_payload = payload.get("pending_approval")
    verification_payload = payload.get("verification_records") or {}
    return TelegramGatewayState(
        last_update_id=payload.get("last_update_id"),
        last_command_at=payload.get("last_command_at"),
        last_command_text=payload.get("last_command_text"),
        last_fetch_at=_optional_string(payload.get("last_fetch_at")),
        last_fetch_error_at=_optional_string(payload.get("last_fetch_error_at")),
        last_fetch_error=_optional_string(payload.get("last_fetch_error")),
        runtime_status=_optional_string(payload.get("runtime_status")),
        runtime_run_id=_optional_string(payload.get("runtime_run_id")),
        stale_after_seconds=_optional_int(payload.get("stale_after_seconds")),
        pending_approval=(
            TelegramPendingApproval(
                approval_id=str(pending_payload.get("approval_id", "")),
                command=str(pending_payload.get("command", "")),
                command_text=str(pending_payload.get("command_text", "")),
                cli_command=[str(item) for item in pending_payload.get("cli_command", [])],
                symbol=_optional_string(pending_payload.get("symbol")),
                requested_at=str(pending_payload.get("requested_at", "")),
                expires_at=str(pending_payload.get("expires_at", "")),
            )
            if isinstance(pending_payload, dict)
            else None
        ),
        verification_records={
            str(scope): TelegramVerificationRecord(
                status_at=_optional_string(record.get("status_at")),
                healthcheck_at=_optional_string(record.get("healthcheck_at")),
                reconcile_at=_optional_string(record.get("reconcile_at")),
                healthcheck_ok=bool(record.get("healthcheck_ok", False)),
                reconcile_ok=bool(record.get("reconcile_ok", False)),
                status_response=_optional_string(record.get("status_response")),
                healthcheck_response=_optional_string(record.get("healthcheck_response")),
                reconcile_response=_optional_string(record.get("reconcile_response")),
            )
            for scope, record in verification_payload.items()
            if isinstance(record, dict)
        },
    )


def save_gateway_state(state_dir: Path, state: TelegramGatewayState) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "telegram_gateway_state.json"
    path.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")
    return path


def run_project_cli(root_dir: Path, command: list[str]) -> tuple[int, str]:
    process = subprocess.run(
        [sys.executable, "-m", "qporter_lite.cli", *command],
        cwd=root_dir,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = (process.stdout or "").strip()
    error = (process.stderr or "").strip()
    combined = "\n".join(part for part in [output, error] if part).strip()
    return process.returncode, combined or "(no output)"


def serve_telegram_gateway(
    *,
    root_dir: Path,
    state_dir: Path,
    poll_seconds: int,
    fetch_timeout: int,
    max_cycles: int | None = None,
    notifier: TelegramNotifier | None = None,
    command_runner: Callable[[Path, list[str]], tuple[int, str]] = run_project_cli,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> TelegramGatewayResult:
    notifier = notifier or TelegramNotifier()
    state = load_gateway_state(state_dir)
    run_id = iso_now().replace(":", "").replace("-", "")
    state.runtime_run_id = f"telegram_gateway_{run_id}"
    state.stale_after_seconds = stale_after_seconds(max(poll_seconds, fetch_timeout))
    state.runtime_status = "running"
    state.last_fetch_error = None
    logger = JsonLineLogger(root_dir / "logs" / "telegram", "telegram")
    cycle_count = 0
    processed_update_count = 0
    responded_update_count = 0
    blocked_update_count = 0
    max_loop = max_cycles if max_cycles is not None and max_cycles > 0 else None

    while max_loop is None or cycle_count < max_loop:
        cycle_count += 1
        try:
            state.last_fetch_at = iso_now()
            updates = notifier.fetch_updates(
                offset=None if state.last_update_id is None else state.last_update_id + 1,
                timeout=fetch_timeout,
            )
            state.runtime_status = "ok"
            state.last_fetch_error = None
        except ValueError as exc:
            state.last_fetch_error_at = iso_now()
            state.last_fetch_error = str(exc)
            state.runtime_status = "degraded"
            logger.write(
                LogEvent.create(
                    level="ERROR",
                    event_type="telegram_gateway_fetch_error",
                    run_id="telegram_gateway",
                    mode="ops",
                    strategy_id="telegram_gateway",
                    symbol="TELEGRAM",
                    message=str(exc),
                    payload={"cycle": cycle_count},
                )
            )
            updates = []

        for update in updates:
            message = _extract_message(update)
            with suppress(Exception):
                state.last_update_id = max(state.last_update_id or 0, int(update.get("update_id", 0)))
            if message is None:
                continue
            processed_update_count += 1
            response_text, blocked = handle_telegram_command(
                root_dir=root_dir,
                gateway_state=state,
                message=message,
                notifier=notifier,
                command_runner=command_runner,
            )
            if blocked:
                blocked_update_count += 1
            send_result = notifier.send_to_chat(message.chat_id, response_text, dry_run=False)
            if send_result.ok:
                responded_update_count += 1
            state.last_command_at = datetime.now(tz=UTC).isoformat()
            state.last_command_text = message.text
            logger.write(
                LogEvent.create(
                    level="INFO" if send_result.ok else "WARNING",
                    event_type="telegram_gateway_command",
                    run_id="telegram_gateway",
                    mode="ops",
                    strategy_id="telegram_gateway",
                    symbol="TELEGRAM",
                    message=send_result.message,
                    payload={
                        "chat_id": message.chat_id,
                        "command": message.text,
                        "blocked": blocked,
                        "cycle": cycle_count,
                    },
                )
            )
        save_gateway_state(state_dir, state)
        if max_loop is not None and cycle_count >= max_loop:
            break
        if poll_seconds > 0:
            sleep_fn(poll_seconds)

    return TelegramGatewayResult(
        cycle_count=cycle_count,
        processed_update_count=processed_update_count,
        responded_update_count=responded_update_count,
        blocked_update_count=blocked_update_count,
        last_update_id=state.last_update_id,
        runtime_health=summarize_gateway_runtime(state)["health"],
        last_fetch_at=state.last_fetch_at,
        last_fetch_error=state.last_fetch_error,
        run_id=state.runtime_run_id,
    )


def render_telegram_gateway_summary(result: TelegramGatewayResult) -> str:
    return "\n".join(
        [
            "Telegram 网关摘要",
            f"run_id: {result.run_id or 'none'}",
            f"gateway_health: {result.runtime_health}",
            f"cycle_count: {result.cycle_count}",
            f"processed_update_count: {result.processed_update_count}",
            f"responded_update_count: {result.responded_update_count}",
            f"blocked_update_count: {result.blocked_update_count}",
            f"last_update_id: {result.last_update_id or 'none'}",
            f"last_fetch_at: {result.last_fetch_at or 'never'}",
            f"last_fetch_error: {result.last_fetch_error or 'none'}",
        ]
    )


def handle_telegram_command(
    *,
    root_dir: Path,
    gateway_state: TelegramGatewayState,
    message: TelegramIncomingMessage,
    notifier: TelegramNotifier,
    command_runner: Callable[[Path, list[str]], tuple[int, str]],
) -> tuple[str, bool]:
    now = datetime.now(tz=UTC)
    _expire_pending_approval(gateway_state, now)
    expected_chat_id = str(notifier.chat_id or "")
    if expected_chat_id and message.chat_id != expected_chat_id:
        return ("unauthorized_chat_id", True)

    tokens = shlex.split(message.text.strip())
    if not tokens:
        return (_help_text(), False)

    command = tokens[0].split("@", 1)[0].lower()
    args = tokens[1:]

    if command in {"/help", "help", "/start"}:
        return (_help_text(), False)
    if command in {"/ping", "ping"}:
        return ("pong", False)
    if command in {"/status"}:
        return _run_and_render(root_dir, ["status"], command_runner)
    if command in {"/onboard"}:
        return _run_and_render(root_dir, ["onboard"], command_runner)
    if command in {"/doctor"}:
        return _run_and_render(root_dir, ["doctor"], command_runner)
    if command in {"/report_latest"}:
        kind = args[0] if args else "all"
        return _run_and_render(root_dir, ["report", "latest", "--kind", kind], command_runner)
    if command in {"/strategy_list"}:
        return _run_and_render(root_dir, ["strategy", "list"], command_runner)
    if command in {"/strategy_show"}:
        if not args:
            return ("usage: /strategy_show <strategy_id>", True)
        return _run_and_render(root_dir, ["strategy", "show", args[0]], command_runner)
    if command in {"/exec_status"}:
        symbol = args[0] if args else "BTCUSDT"
        return _run_and_record_verification(
            root_dir,
            gateway_state,
            ["exec", "status", "--symbol", symbol],
            command_runner,
            scope=symbol.upper(),
            verification_kind="status",
            now=now,
        )
    if command in {"/exec_healthcheck"}:
        symbol = args[0] if args else "BTCUSDT"
        return _run_and_record_verification(
            root_dir,
            gateway_state,
            ["exec", "healthcheck", "--symbol", symbol],
            command_runner,
            scope=symbol.upper(),
            verification_kind="healthcheck",
            now=now,
        )
    if command in {"/exec_reconcile"}:
        symbol = args[0] if args else "BTCUSDT"
        return _run_and_record_verification(
            root_dir,
            gateway_state,
            ["exec", "reconcile", "--symbol", symbol],
            command_runner,
            scope=symbol.upper(),
            verification_kind="reconcile",
            now=now,
        )
    if command in {"/exec_cancel"}:
        if not args:
            return ("usage: /exec_cancel <symbol> [CONFIRM]", True)
        symbol = args[0].upper()
        return _handle_state_changing_command(
            root_dir=root_dir,
            gateway_state=gateway_state,
            command="/exec_cancel",
            command_text=message.text,
            symbol=symbol,
            cli_command=["exec", "cancel", "--symbol", symbol],
            requires_confirm=args[-1].upper() == "CONFIRM",
            command_runner=command_runner,
            now=now,
        )
    if command in {"/exec_flatten"}:
        if not args:
            return ("usage: /exec_flatten <symbol> [CONFIRM]", True)
        symbol = args[0].upper()
        return _handle_state_changing_command(
            root_dir=root_dir,
            gateway_state=gateway_state,
            command="/exec_flatten",
            command_text=message.text,
            symbol=symbol,
            cli_command=["exec", "flatten", "--symbol", symbol, "--no-dry-run"],
            requires_confirm=args[-1].upper() == "CONFIRM",
            command_runner=command_runner,
            now=now,
        )
    if command in {"/exec_stop"}:
        reason_tokens = args[:-1] if args and args[-1].upper() == "CONFIRM" else args
        reason = " ".join(reason_tokens).strip()
        if not reason:
            return ("usage: /exec_stop <reason...> [CONFIRM]", True)
        return _handle_state_changing_command(
            root_dir=root_dir,
            gateway_state=gateway_state,
            command="/exec_stop",
            command_text=message.text,
            symbol=None,
            cli_command=["exec", "stop", "--reason", reason],
            requires_confirm=bool(args) and args[-1].upper() == "CONFIRM",
            command_runner=command_runner,
            now=now,
        )

    return (f"unsupported_command: {command}\n\n{_help_text()}", True)


def _run_and_render(
    root_dir: Path,
    command: list[str],
    command_runner: Callable[[Path, list[str]], tuple[int, str]],
) -> tuple[str, bool]:
    code, output = command_runner(root_dir, command)
    header = f"$ qporter {' '.join(command)}"
    body = _truncate_message(output)
    return (f"{header}\n\n{body}", code != 0)


def _run_and_record_verification(
    root_dir: Path,
    gateway_state: TelegramGatewayState,
    command: list[str],
    command_runner: Callable[[Path, list[str]], tuple[int, str]],
    *,
    scope: str,
    verification_kind: str,
    now: datetime,
) -> tuple[str, bool]:
    response, blocked = _run_and_render(root_dir, command, command_runner)
    if blocked:
        return response, True
    _record_verification(
        gateway_state=gateway_state,
        scope=scope,
        verification_kind=verification_kind,
        response=response,
        now=now,
    )
    return response, False


def _handle_state_changing_command(
    *,
    root_dir: Path,
    gateway_state: TelegramGatewayState,
    command: str,
    command_text: str,
    symbol: str | None,
    cli_command: list[str],
    requires_confirm: bool,
    command_runner: Callable[[Path, list[str]], tuple[int, str]],
    now: datetime,
) -> tuple[str, bool]:
    normalized_command_text = _normalize_command_text(command_text)
    approval_command_text = _strip_confirm_suffix(normalized_command_text)
    pending = gateway_state.pending_approval
    approval_scope = symbol or GLOBAL_VERIFICATION_SCOPE
    if (
        pending is None
        or pending.command != command
        or pending.command_text != approval_command_text
        or pending.symbol != symbol
    ):
        gateway_state.pending_approval = TelegramPendingApproval(
            approval_id=f"tg_{now.strftime('%Y%m%dT%H%M%SZ')}",
            command=command,
            command_text=approval_command_text,
            cli_command=list(cli_command),
            symbol=symbol,
            requested_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=APPROVAL_TTL_SECONDS)).isoformat(),
        )
        next_step = f"{approval_command_text} CONFIRM"
        return (_render_pending_approval(gateway_state.pending_approval, next_step=next_step, scope=approval_scope), True)
    if not requires_confirm:
        next_step = f"{approval_command_text} CONFIRM"
        return (_render_pending_approval(pending, next_step=next_step, scope=approval_scope), True)
    verification_reasons = _verification_rejection_reasons(gateway_state, scope=approval_scope, now=now)
    if verification_reasons:
        return (_render_verification_rejection(pending, verification_reasons), True)
    gateway_state.pending_approval = None
    return _run_and_render(root_dir, cli_command, command_runner)


def _help_text() -> str:
    return "\n".join(
        [
            "可用命令：",
            "/ping",
            "/status",
            "/onboard",
            "/doctor",
            "/report_latest [all|backtest|optimize]",
            "/strategy_list",
            "/strategy_show <strategy_id>",
            "/exec_status [symbol]",
            "/exec_healthcheck [symbol]",
            "/exec_reconcile [symbol]",
            "/exec_cancel <symbol> [CONFIRM]",
            "/exec_flatten <symbol> [CONFIRM]",
            "/exec_stop <reason...> [CONFIRM]",
            "",
            "Class B 命令需要两步：先发送命令创建 pending approval，再在 TTL 内使用相同命令并追加 CONFIRM 执行。",
        ]
    )


def _truncate_message(text: str) -> str:
    normalized = text.strip() or "(no output)"
    if len(normalized) <= MAX_TELEGRAM_MESSAGE_LENGTH:
        return normalized
    return f"{normalized[: MAX_TELEGRAM_MESSAGE_LENGTH - 20]}\n\n...[truncated]"


def _extract_message(update: dict[str, Any]) -> TelegramIncomingMessage | None:
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    text = message.get("text")
    chat = message.get("chat")
    if not isinstance(text, str) or not isinstance(chat, dict):
        return None
    update_id = int(update.get("update_id", 0))
    chat_id = str(chat.get("id", ""))
    user = message.get("from") or {}
    username = user.get("username") if isinstance(user, dict) else None
    return TelegramIncomingMessage(update_id=update_id, chat_id=chat_id, text=text, username=username)


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _normalize_command_text(text: str) -> str:
    return " ".join(text.strip().split())


def _strip_confirm_suffix(text: str) -> str:
    if text.upper().endswith(" CONFIRM"):
        return text[:-8].rstrip()
    return text


def _expire_pending_approval(gateway_state: TelegramGatewayState, now: datetime) -> None:
    pending = gateway_state.pending_approval
    if pending is None:
        return
    try:
        expires_at = datetime.fromisoformat(pending.expires_at)
    except ValueError:
        gateway_state.pending_approval = None
        return
    if expires_at <= now:
        gateway_state.pending_approval = None


def _verification_record(
    gateway_state: TelegramGatewayState,
    scope: str,
) -> TelegramVerificationRecord:
    normalized_scope = _normalize_verification_scope(scope)
    if normalized_scope not in gateway_state.verification_records:
        gateway_state.verification_records[normalized_scope] = TelegramVerificationRecord()
    return gateway_state.verification_records[normalized_scope]


def _record_verification(
    *,
    gateway_state: TelegramGatewayState,
    scope: str,
    verification_kind: str,
    response: str,
    now: datetime,
) -> None:
    scopes = [_normalize_verification_scope(scope), GLOBAL_VERIFICATION_SCOPE]
    for target_scope in scopes:
        record = _verification_record(gateway_state, target_scope)
        if verification_kind == "status":
            record.status_at = now.isoformat()
            record.status_response = response
        elif verification_kind == "healthcheck":
            record.healthcheck_at = now.isoformat()
            record.healthcheck_ok = "health: ok" in response
            record.healthcheck_response = response
        elif verification_kind == "reconcile":
            record.reconcile_at = now.isoformat()
            record.reconcile_ok = "reconcile_status: clean" in response and "divergence: none" in response
            record.reconcile_response = response


def _verification_rejection_reasons(
    gateway_state: TelegramGatewayState,
    *,
    scope: str,
    now: datetime,
) -> list[TelegramBlockedReason]:
    record = gateway_state.verification_records.get(_normalize_verification_scope(scope))
    if record is None:
        return [
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_status_missing",
                detail="missing recent /exec_status evidence for this scope",
                next_step=f"/exec_status {_render_scope_arg(scope)}",
            ),
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_healthcheck_missing",
                detail="missing recent /exec_healthcheck evidence for this scope",
                next_step=f"/exec_healthcheck {_render_scope_arg(scope)}",
            ),
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_reconcile_missing",
                detail="missing recent /exec_reconcile evidence for this scope",
                next_step=f"/exec_reconcile {_render_scope_arg(scope)}",
            ),
        ]
    reasons: list[TelegramBlockedReason] = []
    status_state = _verification_state(record.status_at, now)
    if status_state == "missing":
        reasons.append(
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_status_missing",
                detail="missing recent /exec_status evidence for this scope",
                next_step=f"/exec_status {_render_scope_arg(scope)}",
            )
        )
    elif status_state == "stale":
        reasons.append(
            TelegramBlockedReason(
                category="stale_verification",
                code="exec_status_stale",
                detail="the last /exec_status result is older than the verification TTL",
                next_step=f"/exec_status {_render_scope_arg(scope)}",
            )
        )

    healthcheck_state = _verification_state(record.healthcheck_at, now)
    if healthcheck_state == "missing":
        reasons.append(
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_healthcheck_missing",
                detail="missing recent /exec_healthcheck evidence for this scope",
                next_step=f"/exec_healthcheck {_render_scope_arg(scope)}",
            )
        )
    elif healthcheck_state == "stale":
        reasons.append(
            TelegramBlockedReason(
                category="stale_verification",
                code="exec_healthcheck_stale",
                detail="the last /exec_healthcheck result is older than the verification TTL",
                next_step=f"/exec_healthcheck {_render_scope_arg(scope)}",
            )
        )
    elif not record.healthcheck_ok:
        reasons.append(_classify_healthcheck_block(record, scope))

    reconcile_state = _verification_state(record.reconcile_at, now)
    if reconcile_state == "missing":
        reasons.append(
            TelegramBlockedReason(
                category="verification_missing",
                code="recent_exec_reconcile_missing",
                detail="missing recent /exec_reconcile evidence for this scope",
                next_step=f"/exec_reconcile {_render_scope_arg(scope)}",
            )
        )
    elif reconcile_state == "stale":
        reasons.append(
            TelegramBlockedReason(
                category="stale_verification",
                code="exec_reconcile_stale",
                detail="the last /exec_reconcile result is older than the verification TTL",
                next_step=f"/exec_reconcile {_render_scope_arg(scope)}",
            )
        )
    elif not record.reconcile_ok:
        reasons.append(_classify_reconcile_block(record, scope))
    return reasons


def _timestamp_recent(timestamp: str | None, now: datetime) -> bool:
    if timestamp is None:
        return False
    try:
        observed_at = datetime.fromisoformat(timestamp)
    except ValueError:
        return False
    return observed_at + timedelta(seconds=VERIFICATION_TTL_SECONDS) > now


def _verification_state(timestamp: str | None, now: datetime) -> str:
    if timestamp is None:
        return "missing"
    try:
        observed_at = datetime.fromisoformat(timestamp)
    except ValueError:
        return "missing"
    if observed_at + timedelta(seconds=VERIFICATION_TTL_SECONDS) > now:
        return "recent"
    return "stale"


def _normalize_verification_scope(scope: str) -> str:
    normalized = scope.upper()
    if normalized == GLOBAL_VERIFICATION_SCOPE.upper():
        return GLOBAL_VERIFICATION_SCOPE
    return normalized


def _render_pending_approval(
    pending: TelegramPendingApproval,
    *,
    next_step: str,
    scope: str,
) -> str:
    return "\n".join(
        [
            "approval: pending",
            f"approval_id: {pending.approval_id}",
            f"class: testnet_state_change_emergency_control",
            f"scope: {scope}",
            "blocked_category: approval_missing",
            "blocked_reason: operator_confirmation_required",
            f"requested_at: {pending.requested_at}",
            f"expires_at: {pending.expires_at}",
            "required_verification: /exec_status + /exec_healthcheck + /exec_reconcile within recent TTL",
            f"next_step: {next_step}",
        ]
    )


def _render_verification_rejection(
    pending: TelegramPendingApproval,
    reasons: list[TelegramBlockedReason],
) -> str:
    lines = [
        "approval: rejected",
        f"approval_id: {pending.approval_id}",
        "reason: state_verification_required",
    ]
    for reason in reasons:
        lines.append(f"blocked_category: {reason.category}")
        lines.append(f"rejection_reason: {reason.code}")
        lines.append(f"detail: {reason.detail}")
        lines.append(f"next_step: {reason.next_step}")
    lines.append(f"pending_expires_at: {pending.expires_at}")
    return "\n".join(lines)


def summarize_gateway_runtime(state: TelegramGatewayState) -> dict[str, str]:
    health = assess_runtime_health(
        last_seen_at=state.last_fetch_at,
        stale_after=state.stale_after_seconds,
        degraded=(state.runtime_status == "degraded"),
    )
    return {
        "health": health,
        "last_fetch_at": state.last_fetch_at or "never",
        "last_command_at": state.last_command_at or "never",
        "last_fetch_error": state.last_fetch_error or "none",
        "run_id": state.runtime_run_id or "none",
    }


def _classify_healthcheck_block(record: TelegramVerificationRecord, scope: str) -> TelegramBlockedReason:
    response = (record.healthcheck_response or "").lower()
    if (
        "snapshot_load_failed" in response
        or "snapshot_errors: 1" in response
        or "snapshot_errors: 2" in response
        or "snapshot_errors: 3" in response
        or "snapshot_source: unknown" in response
    ):
        return TelegramBlockedReason(
            category="runtime_connectivity_failure",
            code="exec_runtime_connectivity_failure",
            detail="the latest /exec_healthcheck shows snapshot or connectivity failure",
            next_step=f"/exec_healthcheck {_render_scope_arg(scope)}",
        )
    return TelegramBlockedReason(
        category="execution_state_unhealthy",
        code="exec_healthcheck_not_ok",
        detail="the latest /exec_healthcheck is not healthy enough for a Telegram state change",
        next_step=f"/exec_healthcheck {_render_scope_arg(scope)}",
    )


def _classify_reconcile_block(record: TelegramVerificationRecord, scope: str) -> TelegramBlockedReason:
    response = (record.reconcile_response or "").lower()
    if "reconcile_status: diverged" in response or "divergence: none" not in response:
        return TelegramBlockedReason(
            category="reconcile_divergence_active",
            code="exec_reconcile_not_clean",
            detail="the latest /exec_reconcile still shows active divergence",
            next_step=f"/exec_reconcile {_render_scope_arg(scope)}",
        )
    return TelegramBlockedReason(
        category="execution_state_unverified",
        code="exec_reconcile_not_clean",
        detail="the latest /exec_reconcile is not clean enough for a Telegram state change",
        next_step=f"/exec_reconcile {_render_scope_arg(scope)}",
    )


def _render_scope_arg(scope: str) -> str:
    return "BTCUSDT" if scope == GLOBAL_VERIFICATION_SCOPE else scope
