# Agreement Workspace

A secure, responsive workspace for managing property agreements, commission splits, reporting, saved table views, and CSV exports. The application uses a React/Vite frontend and a FastAPI/SQLAlchemy backend. SQLite is convenient for local development; PostgreSQL is required for durable production storage.

## What it manages

The agreement record covers the landlord or seller, tenant or buyer, premises, agreement dates, authorised contacts, close period, rent/sale details, seller and buyer commission inputs, calculated receivables, Inland/agent splits, banking details, PBB/PBA, meter details, and alternate-owner details.

## Local development

### 1. Start the backend

Use Python 3.11 or 3.12. From the project root:

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The backend reads optional settings from `backend/.env`. SQLite is used automatically when `DATABASE_URL` is omitted. Set a stable local signing key so sessions survive backend restarts:

```dotenv
APP_SECRET_KEY=replace-with-a-random-local-key-at-least-32-characters
# DATABASE_URL=postgresql://agreement-app:password@127.0.0.1:5432/agreements
```

Then start the API:

```bash
uvicorn app.main:app --reload
```

- API: http://127.0.0.1:8000
- API documentation: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/api/health

If `APP_SECRET_KEY` is omitted locally, the app creates a temporary key and logs a warning. Existing login sessions will become invalid whenever that process restarts.

### 2. Start the frontend

In another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173. Vite proxies `/api` requests to the local backend.

### 3. Bootstrap the first account

Registration is disabled unless `ALLOW_REGISTRATION=true`, including on an empty database. Start a temporary bootstrap process with registration enabled:

```bash
cd backend
ALLOW_REGISTRATION=true uvicorn app.main:app --reload
```

In another terminal, create the trusted account:

```bash
curl --request POST http://127.0.0.1:8000/api/auth/register \
  --header "Content-Type: application/json" \
  --data '{"email":"admin@example.com","password":"replace-with-a-strong-password"}'
```

Stop that process and restart the backend normally so registration closes again. In production, keep the service private during bootstrap or temporarily restrict the Cloud Run invoker policy, then remove `ALLOW_REGISTRATION` from the revision. All authenticated users currently work with the same agreement dataset, so only trusted workspace members should be invited.

## Configuration

| Setting | Local default | Production guidance |
| --- | --- | --- |
| `APP_ENV` | Empty | Set to `production`. Cloud Run is also detected from `K_SERVICE`. |
| `DATABASE_URL` | `backend/agreements.db` via SQLite | Required. Use a durable PostgreSQL database. Startup fails if it is missing. |
| `APP_SECRET_KEY` | Temporary random key | Required and must contain at least 32 characters. Keep it in a secret manager. |
| `ALLOW_REGISTRATION` | `false` | Leave unset or `false`. Set to `true` only during a controlled registration window. |
| `CORS_ORIGINS` | Empty | Leave empty for the same-origin production build. For separate frontends, use comma-separated exact origins such as `https://app.example.com`. |
| `STATIC_DIR` | Empty | Set to the built frontend directory when FastAPI should serve the SPA. |
| `VITE_GOOGLE_MAPS_API_KEY` | Empty | Optional build-time frontend variable for address autocomplete. |

Do not use SQLite in Cloud Run: its container filesystem is ephemeral and data can disappear when an instance is replaced.

## Production build

Build the frontend, then let FastAPI serve it:

```bash
cd frontend
npm ci
npm run build
cd ../backend
source .venv/bin/activate
pip install -r requirements.txt
APP_ENV=production \
DATABASE_URL="postgresql://agreement-app:password@127.0.0.1:5432/agreements" \
APP_SECRET_KEY="replace-with-a-random-secret-at-least-32-characters" \
STATIC_DIR="../frontend/dist" \
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The included `Dockerfile` performs the same frontend build and serves the compiled SPA from the backend on port 8080.

## Google Maps address search

Address inputs continue to work as plain text without Google Maps. To enable Places autocomplete:

1. Create a restricted browser API key in Google Cloud Console.
2. Enable the Maps JavaScript API and Places API (New).
3. Restrict the key to the application’s permitted web origins and only those APIs.
4. Add this build-time variable to `frontend/.env.local`:

   ```dotenv
   VITE_GOOGLE_MAPS_API_KEY=your_restricted_browser_key
   ```

5. Restart the frontend development server or rebuild the frontend.

`VITE_GOOGLE_MAPS_API_KEY` is compiled into the browser bundle; it is not a server secret. Local `.env` files are excluded from Docker and Cloud Build. For Docker, pass the intended restricted key explicitly with `--build-arg MAPS_BROWSER_VALUE=...`. For Cloud Build, set the `_VITE_GOOGLE_MAPS_API_KEY` substitution. Continue to enforce browser-origin and API restrictions in Google Cloud.

## Google Cloud Run and Cloud SQL

### Create PostgreSQL

```bash
export PROJECT_ID=your-gcp-project-id
export REGION=your-gcp-region
export INSTANCE_NAME=agreement-db

gcloud sql instances create "$INSTANCE_NAME" \
  --database-version=POSTGRES_15 \
  --tier=db-f1-micro \
  --region="$REGION"

# The prompt disables character echo; the password is not stored in shell
# history or exposed as a command-line argument.
gcloud sql users set-password postgres \
  --instance="$INSTANCE_NAME" \
  --prompt-for-password

gcloud sql databases create agreements --instance="$INSTANCE_NAME"
gcloud sql users create agreement-app --instance="$INSTANCE_NAME"
gcloud sql users set-password agreement-app \
  --instance="$INSTANCE_NAME" \
  --prompt-for-password

export CONNECTION_NAME="$PROJECT_ID:$REGION:$INSTANCE_NAME"
```

Use a larger instance tier and appropriate availability, backups, and point-in-time recovery for production.

### Store required secrets

The included `cloudbuild.yaml` expects these Secret Manager names by default:

- `agreement-database-url` for `DATABASE_URL`
- `agreement-app-secret` for `APP_SECRET_KEY`

Create them once:

```bash
# getpass reads from the terminal with echo disabled. quote(..., safe="")
# percent-encodes every URI-reserved character in the database password.
CONNECTION_NAME="$CONNECTION_NAME" python3 -c \
  'import getpass, os, urllib.parse; password=getpass.getpass("Database password: "); encoded=urllib.parse.quote(password, safe=""); connection=os.environ["CONNECTION_NAME"]; print(f"postgresql://agreement-app:{encoded}@/agreements?host=/cloudsql/{connection}", end="")' \
  | gcloud secrets create agreement-database-url --data-file=-

openssl rand -base64 48 \
  | gcloud secrets create agreement-app-secret --data-file=-
```

Grant the Cloud Run runtime service account access to both secret values before deploying. To add a new value later, use `gcloud secrets versions add SECRET_NAME --data-file=-` instead of recreating the secret.

### CI/CD with a locked production target

Production deployment is intentionally disabled until
[`deploy/production-target.env`](deploy/production-target.env) contains the
reviewed, non-secret target values. That file is the code-reviewed allowlist for
the GCP project, region, Cloud Run service, dedicated Artifact Registry
repository, Cloud Build source bucket, dedicated build service account, SQL
instance, Secret Manager entries, and runtime service account. A placeholder or
malformed value stops deployment before authentication or build submission.
Set `CLOUD_SQL_INSTANCE=none` only when the reviewed `DATABASE_URL` secret points
to an external PostgreSQL service; this prevents Cloud Build from attaching an
unrelated Cloud SQL instance.

The GitHub Actions flow is:

1. [`.github/workflows/ci.yml`](.github/workflows/ci.yml) builds and audits the
   frontend, audits Python dependencies, compiles the backend, and runs all
   regression tests on every pull request and `main` push.
2. [`.github/workflows/deploy-production.yml`](.github/workflows/deploy-production.yml)
   runs only after the `main` CI workflow succeeds.
3. The deployment job enters the protected GitHub `production` environment,
   validates the reviewed target against a separately administered target lock,
   and authenticates with short-lived Workload Identity Federation credentials.
4. Cloud Build independently verifies that its built-in `PROJECT_ID` exactly
   equals the reviewed project before it builds, pushes, or deploys anything.
5. Cloud Build checks `/api/health`; an unhealthy release restores traffic to
   the previously ready revision before reporting failure to GitHub.

All third-party workflow actions are pinned to immutable commit SHAs. Review
and update those pins deliberately when upgrading the actions.

Create a GitHub environment named `production`, restrict it to the `main`
branch, and configure required reviewers. Add these environment secrets:

- `DEPLOY_TARGET_LOCK`: the SHA-256 fingerprint of every reviewed target value.
  After replacing all placeholders, generate it with
  `python scripts/validate_deploy_target.py --target deploy/production-target.env --print-lock`
  and copy the reported value into the protected environment secret.
- `GCP_WORKLOAD_IDENTITY_PROVIDER`: the full Workload Identity Provider name.
- `GCP_DEPLOY_SERVICE_ACCOUNT`: the GitHub deployment service-account email.

Do not create or store a JSON service-account key. Bind the GitHub repository
and `main` branch to the deployment account through Workload Identity
Federation. Give that account only permission to submit and inspect Cloud
Build/Cloud Run releases. Branch protection should require the `CI / Test and
audit` check and at least one review for changes to the target file, workflows,
or `cloudbuild.yaml`.

Direct `gcloud builds submit` calls are fail-closed because every deployment
substitution defaults to `REPLACE_ME`. The GitHub workflow passes all targets
explicitly with `--project` and `--region`; it never inherits a developer's
active local gcloud project.

GitHub uploads each source archive only to the reviewed `BUILD_SOURCE_BUCKET`.
That bucket uses uniform access, public-access prevention, and a one-day object
lifecycle, so the deployer does not need access to unrelated Cloud Storage data.

### One-time GCP bootstrap

Enable the required services:

```bash
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
    sqladmin.googleapis.com
```

Create the regional Artifact Registry repository named in the reviewed target file:

```bash
gcloud artifacts repositories create agreement-app \
  --repository-format=docker \
  --location="$REGION" \
  --description="Agreement Workspace container images"
```

Use a dedicated Cloud Build execution service account named in the reviewed
target. Give it `Artifact Registry Writer` on only the app's repository, `Cloud
Run Developer` on only the reviewed service, `Service Account User` on only the
reviewed runtime identity, read access to only the source bucket and configured
secret metadata, and `Logs Writer`. The GitHub deployment identity needs
permission to submit and inspect builds plus `Service Account User` on only this
dedicated build identity. It must not impersonate a default account with broad
`Editor` access and does not need database or application secret values.

The dedicated Cloud Run runtime service account needs `Cloud SQL Client` when a
Cloud SQL instance is configured, plus secret-level `Secret Manager Secret
Accessor` grants for only the two configured secrets.

Cloud Build runs the frontend build and backend test suite before producing an
image. Images are stored in the reviewed regional repository and tagged with
Cloud Build's always-available `BUILD_ID`. A reviewed Cloud SQL instance is
attached only when `CLOUD_SQL_INSTANCE` is not `none`; existing unrelated
runtime environment variables and secrets are preserved.

The repository cleanup policy in
[`deploy/artifact-cleanup-policy.json`](deploy/artifact-cleanup-policy.json)
applies only to the `agreement-dashboard` package. It keeps at least the ten
newest versions and deletes older matching versions only after 30 days, so
other applications sharing the repository are unaffected.

The deployment preserves the Cloud Run service's existing invoker policy instead
of changing public/private access on each release. The current service allows
unauthenticated network access so users can reach the login screen; agreement
APIs still require a valid bearer token. Apply your organisation's Cloud Run
access policy separately if the entire service should be private.

## Database migrations

Startup creates missing tables and applies the included additive migrations. Existing SQLite and PostgreSQL data is retained, and the legacy `closed_amount` value is backfilled into `seller_closed_amount` when needed.

To run migrations explicitly:

```bash
cd backend
source .venv/bin/activate
python run_migrate.py
```

Back up a production database before applying a new application release.

## CSV import

CSV files are intentionally excluded from application images and Cloud Build uploads. Pass the local export path to the importer. The legacy `Book1.csv` lacks agreement type and has many blank PBB values, so supply those defaults explicitly. Validate first:

```bash
cd backend
source .venv/bin/activate
python -m app.import_agreements Book1.csv \
  --default-rent-or-sale Rent \
  --default-pbb No \
  --skip-invalid \
  --dry-run
```

Review every rejected row, take a database backup, then rerun without `--dry-run`. By default any invalid row aborts the import before database writes. `--skip-invalid` explicitly opts into committing valid rows while reporting rejected row numbers; omit it when every row must succeed.

The importer is not idempotent and does not deduplicate existing agreements. Back up the database first and do not rerun a successful import unless duplicate records are intended.

## Mail merge

Authenticated users can upload macro-free Word `.docx` or legacy `.doc` formats, individually or in ZIP packs. Uploads automatically repair unambiguous field-quote errors, flatten native merge fields into placeholders, and remove stale mail-merge connections. Normal page and section counters remain live. The import summary lists repairs and per-file failures. Unsupported field logic, damaged XML, macros, encryption, and embedded objects require review; the app never guesses contract wording. Legacy conversion runs in a temporary profile with macros disabled, network sockets blocked, no application secrets in its environment, and CPU, memory, output-size, and time limits. ZIP packs accept up to three legacy files per request. Word formats may use tags such as `{{tenant_name}}` or safe Word `MERGEFIELD` fields; common legacy names are normalized automatically. Unknown `{{custom_field}}` tags become one-off inputs when a document is generated. Stale links to local Excel/ODC mail-merge sources are removed during import, cached sample values are masked, and native fields are flattened into ordinary text in generated copies.

Only Word files with at least one detected merge field appear in the Generate dialog. PDF upload and download are blocked because the service does not include a full PDF active-content sanitizer; keep reference PDFs outside the shared library. Uploaded archives and generated documents are checked for active field codes, damaged members, unsafe paths, cached merge data, and expansion limits. Legacy stored files are checked again before download or generation.

The shared library is capped at 250 files and 250 MB. Delete unused formats before importing another pack when either limit is reached. Keep originals in an independently backed-up document store; the database copy is intended for application use, not as the only archive.

## Validation before release

Run these checks from a clean checkout after installing dependencies:

```bash
source backend/.venv/bin/activate
npm test
python -m compileall backend/app backend/tests
cd backend
python run_migrate.py
```

`npm test` creates the production frontend bundle and runs the backend regression suite. With the backend running, verify database connectivity and security headers:

```bash
curl --fail --include http://127.0.0.1:8000/api/health
```

A successful health response confirms the API can query its configured database. Complete a browser smoke test as well: sign in, create/edit/delete a disposable agreement, apply filters, open Reports, and export a CSV.

## Troubleshooting

- **Backend exits with `DATABASE_URL must be configured in production`:** supply a PostgreSQL connection through Secret Manager.
- **Backend exits because `APP_SECRET_KEY` is missing or short:** supply a random secret containing at least 32 characters. Rotating it signs everyone out.
- **Cloud SQL connection fails:** confirm the Cloud SQL instance is attached to the Cloud Run service, the URL’s socket path uses the exact connection name, and the runtime service account has the Cloud SQL Client role.
- **Registration returns 403:** registration is disabled, including on an empty database. Enable `ALLOW_REGISTRATION=true` only during a controlled bootstrap/invite window, restart the service, create the trusted account, then disable it again.
- **Google address suggestions do not appear:** confirm the frontend was rebuilt with `VITE_GOOGLE_MAPS_API_KEY`, both APIs are enabled, and the key’s browser-origin restrictions include the current hostname.
- **Python dependency wheels fail to build:** use Python 3.11 or 3.12.

### Editing and auditing mail merge templates

Open **Mail merge**, choose a template, then click wording on the formatted
Word page to edit it. The side panel edits only the selected text and can insert
agreement details at the cursor. **Save changes** updates future documents.
**Preview** can fill a draft with any agreement ID, or **Use sample data**
for a fictional person/company example without saving records. Headers,
footers, tables, fonts, images, and spacing are displayed using `docx-preview`.
Browser pagination and unsupported Word features may differ from Word.

**Review fields** is optional and contains manual-tag mappings and probable
company/personal identity conflicts. The library-wide scan is collapsed under
**Check fields across the library**. Rename, download, reload, and delete are
under **More**. Unsaved changes have discard protection; concurrent saves use
revision checks. Draft previews do not write to the database.

The editor preserves existing Word styles and edits existing text sections.
Use Word for adding/restructuring paragraphs, tables, images, and page layout.
Download the saved Word file to verify exact print pagination. Template previews
run in a script-free sandbox with external resources blocked. Temporary preview
bookmarks are never saved into templates or generated downloads.

The audit identifies existing tags and probable identity conflicts; it cannot
infer required fields that were never tagged. Generate-document checks also
flag missing agreement values. Run the read-only local scanner:

```bash
backend/.venv/bin/python scripts/audit_mail_merge.py \
  --database backend/agreements-local.db \
  --output reports/mail-merge-field-audit
```

This writes Markdown and JSON reports for the selected local database and both
local source template packs, without updating any stored documents.
