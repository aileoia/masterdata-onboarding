"""masterdata-onboarding serve | health | housekeeping | snapshot"""

import argparse
import logging
import os
import sys
from functools import partial
from urllib.error import URLError
from urllib.request import urlopen

import uvicorn

from masterdata.grist import GristMasterData
from masterdata.grist_client import service_client
from masterdata.interface import MasterData
from onboarding.app import create_app
from onboarding.clock import utc_now
from onboarding.database import (
    database_url,
    open_engine,
    session_factory,
    upgrade_database,
    write_snapshot,
)
from onboarding.housekeeping import housekeeping
from onboarding.mail import SmtpMailer, SmtpSecurity
from onboarding.oidc import AuthentikProvider
from onboarding.settings import (
    Settings,
    SettingsError,
    database_path,
    load_settings,
)

PORT: int = 8000

logger: logging.Logger = logging.getLogger(__name__)


def health() -> int:
    """Ask the running service; reads no setting, so any container can."""
    try:
        with urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5) as answer:
            healthy = answer.status == 200
    except (URLError, TimeoutError):
        healthy = False
    print("ok" if healthy else "not reachable")
    return 0 if healthy else 1


def master_data(settings: Settings) -> MasterData:
    """A fresh view of master data, for one page or one approval."""
    return GristMasterData(
        service_client(
            settings.grist_url, settings.grist_api_key, settings.grist_document
        )
    )


def housekeeping_once(settings: Settings) -> None:
    upgrade_database(settings.database_path)
    engine = open_engine(database_url(settings.database_path))
    housekeeping(engine, session_factory(engine), utc_now)
    engine.dispose()


def serve(settings: Settings) -> None:
    upgrade_database(settings.database_path)
    if settings.smtp.security is SmtpSecurity.PLAIN:
        logger.warning("event=unprotected_mail setting=SMTP_SECURITY")
    identity_provider = AuthentikProvider(
        settings.oidc_issuer_url,
        settings.oidc_client_id,
        settings.oidc_client_secret,
        settings.public_url,
    )
    # One process only: SQLite and the housekeeping rely on it. No access log,
    # because the address of an invite contains its token.
    uvicorn.run(
        create_app(
            settings,
            identity_provider,
            SmtpMailer(settings.smtp),
            partial(master_data, settings),
            utc_now,
        ),
        host="0.0.0.0",
        port=PORT,
        access_log=False,
        server_header=False,
        log_config=None,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="masterdata-onboarding",
        description="Invite-only application form for new member families.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="upgrade the database and run the service")
    commands.add_parser("health", help="print the running service's health")
    commands.add_parser("housekeeping", help="delete what is past its time, once")
    commands.add_parser("snapshot", help="copy the database for a backup")
    arguments = parser.parse_args()
    command: str = arguments.command
    if command == "health":
        return health()
    if command == "snapshot":
        print(write_snapshot(database_path(os.environ)))
        return 0
    try:
        settings = load_settings(os.environ)
    except SettingsError as error:
        print(f"masterdata-onboarding: {error}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s"
    )
    if command == "housekeeping":
        housekeeping_once(settings)
    else:
        serve(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
