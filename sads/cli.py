"""Command-line entry point."""

import typer

from sads import __version__

app = typer.Typer(help="SADS - Sarakata Agentic Development System", no_args_is_help=True)


@app.callback()
def main() -> None:
    """SADS command group (keeps subcommands explicit even when only one exists)."""


@app.command()
def version() -> None:
    """Print the SADS version."""
    typer.echo(__version__)


if __name__ == "__main__":
    app()
