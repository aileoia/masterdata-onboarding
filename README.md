# masterdata-onboarding

Self-service membership application for new families of an association. A
staff member creates a one-time invite (a link and its QR code), the parents
fill in a form on their phone, staff check and complete it, and on approval
the service creates the family in the association's master data. It never
changes or removes a record there.

The rules it follows are the OpenSpec capability `member-onboarding` in the
association's admin repository. This repository holds no secret and no real
data, in no commit.

## Configuration

Settings come from the environment. A setting ending in `_FILE` names a file
that holds the value.

| Variable | Meaning |
| --- | --- |
| `PUBLIC_URL` | required; the service's own address, for example `https://join.example.com` |
| `SESSION_SECRET_FILE` | the secret that signs the session cookie; default `/run/secrets/session_secret` |
| `OIDC_ISSUER_URL` | required; Authentik's address of the application, for example `https://auth.example.com/application/o/masterdata-onboarding/` |
| `OIDC_CLIENT_ID` | default `masterdata-onboarding` |
| `OIDC_CLIENT_SECRET_FILE` | default `/run/secrets/oidc_client_secret` |
| `ALLOWED_GROUPS` | the groups that may open the staff pages, comma-separated; default `vorstand,ag-technik` |
| `INVITE_DEFAULT_DAYS` | how long an invite is valid unless staff choose otherwise, 1 to 60; default `14` |
| `PRIVACY_POLICY_URL` | required; linked next to the consent on the form. `/static/privacy-demo.html` is a placeholder for a demo |
| `ASSOCIATION_NAME` | in page titles and mail subjects; default `Cocolores` |
| `SMTP_HOST` | required |
| `SMTP_PORT` | default `465` |
| `SMTP_SECURITY` | `ssl` (default), `starttls`, or `plain`: no encryption and no login, only for a mail catcher |
| `SMTP_USER` | required unless `plain` |
| `SMTP_PASSWORD_FILE` | default `/run/secrets/smtp_password`; not read with `plain` |
| `MAIL_FROM` | required; the sender of every mail |
| `NOTIFY_EMAIL` | who is told about a new application; nobody when it is empty |
| `AUTHENTIK_RECOVERY_URL` | required; where a new member sets the first password, for example `https://auth.example.com/if/flow/default-recovery-flow/` |
| `GRIST_URL` | required; the Grist server that holds master data |
| `GRIST_DOCUMENT` | the document's address in Grist; default `stammdaten` |
| `GRIST_API_KEY_FILE` | default `/run/secrets/grist_api_key`; a key that may read and create, never change or remove |
| `DATABASE_PATH` | the SQLite database; default `/data/onboarding.sqlite3` |
| `LOG_LEVEL` | default `INFO` |

## Commands

The image's entry point is `masterdata-onboarding`; its default command is
`serve`.

```sh
masterdata-onboarding serve          # upgrade the database, then serve port 8000
masterdata-onboarding health         # whether the running service answers
masterdata-onboarding housekeeping   # delete old invites now; serve does it hourly
masterdata-onboarding snapshot       # copy the database in use to snapshot.sqlite3 beside it
```

## Development

```sh
uv sync
uv run pybabel compile --directory onboarding/locale --domain messages
openssl rand -hex 32 > /tmp/onboarding-session-secret
openssl rand -hex 32 > /tmp/onboarding-oidc-client-secret
openssl rand -hex 32 > /tmp/onboarding-grist-api-key
PUBLIC_URL=http://localhost:8000 \
  OIDC_ISSUER_URL=https://auth.example.com/application/o/masterdata-onboarding/ \
  OIDC_CLIENT_SECRET_FILE=/tmp/onboarding-oidc-client-secret \
  PRIVACY_POLICY_URL=http://localhost:8000/static/privacy-demo.html \
  SMTP_HOST=localhost SMTP_PORT=1025 SMTP_SECURITY=plain \
  MAIL_FROM=onboarding@example.com \
  AUTHENTIK_RECOVERY_URL=https://auth.example.com/if/flow/default-recovery-flow/ \
  GRIST_URL=http://localhost:8484 GRIST_API_KEY_FILE=/tmp/onboarding-grist-api-key \
  DATABASE_PATH=/tmp/onboarding.sqlite3 \
  SESSION_SECRET_FILE=/tmp/onboarding-session-secret \
  uv run ./masterdata-onboarding serve
```

```sh
uv run pytest
uv run pre-commit install
```

`masterdata/` is a copy of part of the domain package in the admin
repository, with its source commit in `masterdata/SOURCE`. Change it there and
refresh the copy with `bin/vendor-masterdata copy`; never edit it here.

### Texts and translations

Templates and code name a text by an id such as `error.404.heading`; the
German and the English text are in `onboarding/locale/`. Python code marks an
id with `message_id("...")`. A test fails when a catalogue misses an id or
keeps one that is no longer used. To add new ids to both catalogues:

```sh
uv run pybabel extract --mapping-file babel.cfg --keywords message_id \
  --no-location --omit-header --output-file /tmp/messages.pot .
uv run pybabel update --input-file /tmp/messages.pot \
  --output-dir onboarding/locale --domain messages \
  --no-fuzzy-matching --ignore-obsolete
```

### Releasing

Set the version in `pyproject.toml` and push an annotated tag `v<version>`.
GitHub Actions runs the checks and publishes
`ghcr.io/aileoia/masterdata-onboarding:<version>`.
