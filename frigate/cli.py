"""
Argus CLI — headless management for the Argus NVR server.

Usage (when running inside the container or with the virtual env active):
    python -m frigate.cli [command]
    # or if installed as a script: argus [command]
"""

import datetime
import json
import os
import sys

import click

from frigate.const import DEFAULT_DB_PATH


def _bind_database(db_path: str) -> None:
    """Bind the ORM models to the SQLite database.

    Peewee models carry no database of their own (the server binds them in
    FrigateApp.bind_database), so every DB command must do this first. Uses the
    same pragmas the Rust services use so CLI writes coexist with the running
    server.
    """
    from peewee import SqliteDatabase

    from frigate.models import AuditLog, Event, User, WebAuthnCredential

    if not os.path.isfile(db_path):
        raise click.ClickException(f"Database not found: {db_path}")

    db = SqliteDatabase(
        db_path,
        pragmas={
            "journal_mode": "wal",
            "busy_timeout": 30000,
            "synchronous": "NORMAL",
        },
    )
    db.bind([AuditLog, Event, User, WebAuthnCredential])


@click.group()
@click.option(
    "--db",
    "db_path",
    default=lambda: os.environ.get("FRIGATE_DB_PATH") or DEFAULT_DB_PATH,
    show_default="$FRIGATE_DB_PATH or " + DEFAULT_DB_PATH,
    help="Path to the SQLite database",
)
@click.pass_context
def cli(ctx: click.Context, db_path: str) -> None:
    """Argus NVR command-line management tool."""
    ctx.ensure_object(dict)
    ctx.obj["db_path"] = db_path


def _db(ctx: click.Context) -> None:
    _bind_database(ctx.find_root().obj["db_path"])


@cli.group()
def users() -> None:
    """Manage user accounts."""
    pass


@users.command("list")
@click.pass_context
def users_list(ctx: click.Context) -> None:
    """List all user accounts."""
    # Import here to avoid loading the full app unless needed
    from frigate.models import User

    _db(ctx)

    for user in User.select():
        click.echo(
            f"{user.username}  role={user.role}  2fa={'on' if getattr(user, 'totp_enabled', False) else 'off'}"
        )


@users.command("add")
@click.argument("username")
@click.option(
    "--role", default="viewer", help="Role: admin, viewer, or custom role name"
)
@click.password_option()
@click.pass_context
def users_add(ctx: click.Context, username: str, role: str, password: str) -> None:
    """Create a new user."""
    from peewee import IntegrityError

    from frigate.api.auth import hash_password, validate_password_strength
    from frigate.models import User

    is_valid, error_message = validate_password_strength(password)
    if not is_valid:
        raise click.ClickException(error_message or "Password too weak")

    _db(ctx)
    try:
        User.insert(
            {
                User.username: username,
                User.password_hash: hash_password(password),
                User.role: role,
                User.notification_tokens: [],
            }
        ).execute()
    except IntegrityError:
        raise click.ClickException(f"User {username} already exists") from None
    click.echo(f"Created user {username} with role {role}")


@users.command("delete")
@click.argument("username")
@click.confirmation_option(prompt="Are you sure you want to delete this user?")
@click.pass_context
def users_delete(ctx: click.Context, username: str) -> None:
    """Delete a user account."""
    from frigate.models import User, WebAuthnCredential

    if username == "admin":
        raise click.ClickException("Cannot delete the built-in admin user")

    _db(ctx)
    deleted = User.delete().where(User.username == username).execute()
    if deleted:
        WebAuthnCredential.delete().where(
            WebAuthnCredential.username == username
        ).execute()
        click.echo(f"Deleted user {username}")
    else:
        click.echo(f"User {username} not found", err=True)
        sys.exit(1)


@cli.group()
def audit() -> None:
    """View audit log."""
    pass


@audit.command("tail")
@click.option("--lines", "-n", default=50, help="Number of recent entries to show")
@click.option("--user", default=None, help="Filter by username")
@click.option("--action", default=None, help="Filter by action type")
@click.pass_context
def audit_tail(
    ctx: click.Context, lines: int, user: str | None, action: str | None
) -> None:
    """Show recent audit log entries."""
    from frigate.models import AuditLog

    _db(ctx)
    q = AuditLog.select()
    if user:
        q = q.where(AuditLog.user == user)
    if action:
        q = q.where(AuditLog.action == action)
    q = q.order_by(AuditLog.timestamp.desc()).limit(lines)
    for entry in reversed(list(q)):
        ts = datetime.datetime.fromtimestamp(entry.timestamp).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        details = f"  {entry.details}" if entry.details else ""
        ip = f" from {entry.ip}" if entry.ip else ""
        click.echo(f"{ts}  {entry.user:<20} {entry.action}{ip}{details}")


@cli.command()
@click.option("--config", default="/config/config.yml", help="Path to config.yml")
def validate(config: str) -> None:
    """Validate the Argus configuration file."""
    from frigate.config.config import FrigateConfig

    try:
        # Same parser the server uses (ruamel YAML/JSON + model validation);
        # PyYAML is not a Frigate dependency.
        with open(config) as f:
            cfg = FrigateConfig.parse(f)
        click.echo(f"Config valid. {len(cfg.cameras)} camera(s) configured.")
    except Exception as e:
        click.echo(f"Config error: {e}", err=True)
        sys.exit(1)


@cli.group()
def export() -> None:
    """Export data."""
    pass


@export.command("events")
@click.option("--camera", default=None)
@click.option("--limit", default=100)
@click.option("--output", default="-", help="Output file or - for stdout")
@click.pass_context
def export_events(
    ctx: click.Context, camera: str | None, limit: int, output: str
) -> None:
    """Export events as JSON."""
    from frigate.models import Event

    _db(ctx)
    q = Event.select()
    if camera:
        q = q.where(Event.camera == camera)
    q = q.order_by(Event.start_time.desc()).limit(limit)
    data = [
        {
            "id": e.id,
            "camera": e.camera,
            "label": e.label,
            "confidence": e.data.get("score", 0) if e.data else 0,
            "start_time": e.start_time,
            "end_time": e.end_time,
        }
        for e in q
    ]
    out = json.dumps(data, indent=2)
    if output == "-":
        click.echo(out)
    else:
        with open(output, "w") as f:
            f.write(out)
        click.echo(f"Wrote {len(data)} events to {output}")


if __name__ == "__main__":
    cli()
