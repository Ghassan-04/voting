"""Command-line helpers:  flask --app vote_app:create_app create-admin --username alice --email a@example.com"""
import click
from flask import Flask

from . import repo, validators as v


def register(app: Flask) -> None:
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option(envvar="ADMIN_PASSWORD", help="Prompted (hidden) unless ADMIN_PASSWORD is set.")
    def create_admin(username, email, password):
        """Create the first administrator (sign-ups can only ever create normal users)."""
        from .context import db  # noqa: F401  (imported lazily: needs an app context)
        try:
            username = v.username(username)
            email = v.email(email)
            password = v.password(password, username_value=username, email_value=email)
        except v.ValidationError as exc:
            raise click.ClickException(str(exc))
        pw_hash = app.extensions["passwords"].hash(password)
        with app.extensions["db"].tx() as conn:
            user = repo.create_user(conn, username, email, pw_hash, role="admin")
        if user is None:
            raise click.ClickException("That username or e-mail already exists.")
        click.echo(f"Administrator '{username}' created.")
