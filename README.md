# Daily Claude Digest

[![test](https://github.com/Jamil1016/daily-claude-digest/actions/workflows/test.yml/badge.svg)](https://github.com/Jamil1016/daily-claude-digest/actions/workflows/test.yml)

A scheduled job that emails a short daily briefing about Claude and Anthropic to a
configured recipient.

It collects items from news feeds, community channels, the Anthropic usage API and git
history, asks Claude to pick and summarize the ones worth reading, checks Claude's answer
against what was actually collected, renders an HTML email, and sends it through the Gmail
API.

The design goal is that the email never contains something the pipeline did not fetch. If a
source is down, its section is left out. If the model returns an item that is not in the
fetched data, that item is deleted before rendering. If the model fails entirely, a plain
listing of the fetched items is sent instead.

## How it works

```mermaid
flowchart LR
    subgraph Collect
        A["RSS / Atom feeds"]
        B["HTML listing pages"]
        C["Hacker News, Reddit"]
        D["GitHub API / git log"]
        E["Anthropic Admin API<br/>usage + cost"]
    end
    A & B & C & D --> F["Recency filter<br/>drop items older than 26h<br/>drop empty sections"]
    F --> G["Claude<br/>returns a JSON plan:<br/>items, order, summaries"]
    G --> H{"Valid JSON<br/>and schema?"}
    H -- no, retry once --> G
    H -- still no --> I["Deterministic<br/>fallback plan"]
    H -- yes --> J["Ground against sources<br/>unknown URL: drop item<br/>empty section: drop section"]
    I --> J
    J --> K["Render HTML + plaintext<br/>in Python"]
    E --> K
    K --> L["Gmail API<br/>OAuth, gmail.send scope"]
```

1. **Fetch.** Each source in `config/sources.yaml` is fetched on its own. Any error returns
   an empty list and a log line.
2. **Filter.** Items older than 26 hours are dropped. Sections with no items are removed
   and are never shown to the model.
3. **Compose with Claude.** The model gets the items as JSON and returns a plan: which
   items to include, in what order, with a one or two sentence summary each. It does not
   write HTML.
4. **Validate against sources.** The reply is checked against a JSON Schema. Then every
   item URL is looked up in the fetched data for that section. Unknown URLs are dropped,
   sections left empty are dropped, and titles, links and source names are copied from the
   fetched item rather than from the model. Everything dropped is logged.
5. **Render and send.** Python renders the HTML and a plaintext alternative. Usage numbers
   and the tip of the day are rendered directly and never pass through the model.

## Quick start: offline demo

No network access, API key or Gmail account needed.

```bash
pip install -e .
python -m daily_digest --offline --dry-run --save out.html
```

This reads made-up items from `fixtures/fetched.json` and a saved sample model reply from
`fixtures/model_response.json`, runs the normal validate and render path, and writes
`out.html`. The sample reply deliberately contains one item and one section that are not in
the fetched data, so the log shows the validator removing them:

```
WARNING: dropped item [whats_new] https://news.example.com/2026/01/surprise-acquisition (...): url not in fetched input
WARNING: dropped section newsletters: no fetched items for section
```

The output of that command is committed as
[`samples/sample_digest.html`](samples/sample_digest.html), and a screenshot of it is at
[`samples/sample_digest.png`](samples/sample_digest.png). The sample model reply was
written by hand in the format the model is asked for; it is not a recording of a real API
call.

## Status

What is implemented, and how far each part has been checked.

| Part | Kind / module | Implemented | Automated tests | Checked live |
|---|---|---|---|---|
| RSS and Atom feeds | `rss` | yes | yes, saved feeds | yes: TechCrunch, Ars Technica, The Verge, Claude status, GitHub releases, Ben's Bites |
| HTML listing pages | `html_page` | yes | yes, saved page | yes: anthropic.com/news and /engineering. Depends on page markup and will need upkeep |
| Hacker News search | `hn_algolia` | yes | yes, saved JSON | yes |
| Reddit | `rss` (default) or `reddit_api` | yes | yes, saved JSON | no: Reddit answered 403 to both the feed and the JSON endpoint during development. The section is simply absent when that happens |
| Git history, GitHub | `git_history.github_commits` | yes | yes, saved API response | yes, unauthenticated against a public repo |
| Git history, local | `git_history.local_commits` | yes | yes, against a real temporary repo | yes |
| API usage and cost | `usage` | yes, **experimental** | parser and request window only, against fixtures built from the API reference | **no**: never run with a real admin key |
| Compose with Claude | `compose` | yes | yes, with a saved sample reply and failure cases | see note below |
| Output validation | `validate` | yes | yes | n/a |
| Fallback template | `validate.fallback_plan` | yes | yes | yes, by running without an API key |
| Gmail send | `send` | yes | token loading and message building only | see note below |
| Daily schedule | `.github/workflows/daily-digest.yml` | yes | n/a | runs only once the repository secrets are set |

Note: the live Claude call and the Gmail send need credentials, so they are not covered by
CI. The X/Twitter source from earlier versions was removed because it depended on a Nitter
mirror that no longer works.

Known limits:

- The validator checks that items exist. It cannot check that a model-written summary is a
  fair description of the article. Summaries are limited to 400 characters and the prompt
  tells the model to leave a summary empty when it has too little to go on.
- HTML listing pages only yield links that carry a readable date. Pages without dates
  need `keep_undated: true`, which will repeat items from day to day.
- There is no memory between runs, so an item that stays inside the 26 hour window across
  two runs can appear twice.

## Running it live

```bash
cp .env.example .env    # then fill in the values
python -m daily_digest --dry-run --save out.html     # fetch + compose, no email
python -m daily_digest --send                        # fetch + compose + send
```

Without `ANTHROPIC_API_KEY` the dry run still works and uses the fallback template.

### Gmail setup

The project uses its own Google OAuth client with the `gmail.send` scope only.

1. In Google Cloud Console create a project, enable the Gmail API, and create an OAuth
   client of type "Desktop app". Download the JSON as `gmail_credentials.json`.
2. Run `python -m daily_digest --authorize-gmail`. A browser window asks for consent and
   the token is written to `gmail_token.json` as JSON.
3. For CI, paste the contents of `gmail_token.json` into the `GMAIL_TOKEN_JSON` secret.

Both files are in `.gitignore`. Note that Google expires refresh tokens after 7 days while
an OAuth consent screen is in "Testing" status; publish the consent screen to avoid that.

### Schedule

`.github/workflows/daily-digest.yml` runs at `0 5 * * *` UTC (13:00 in Manila) and can also
be started by hand from the Actions tab, with a dry-run option. When the required secrets
are missing the job prints `Secrets not configured, skipping` and exits successfully, so a
fork or a fresh clone does not produce failing runs. GitHub pauses scheduled workflows in
repositories with no activity for 60 days.

| Name | Type | Required | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | secret | yes | Claude API key used to compose the digest |
| `GMAIL_TOKEN_JSON` | secret | yes | Contents of `gmail_token.json` (refresh token, client id, client secret) |
| `DIGEST_RECIPIENT` | secret | yes | Address the digest is sent to. Kept as a secret so it does not appear in logs |
| `ANTHROPIC_ADMIN_KEY` | secret | no | Admin API key. Enables the experimental usage section |
| `DIGEST_GITHUB_REPOS` | variable | no | Comma separated `owner/name` list for the commits section. Defaults to the list in `config/sources.yaml` |

`GITHUB_TOKEN` is provided by Actions. Other settings: `CLAUDE_DIGEST_MODEL` (default
`claude-sonnet-4-6`), `DIGEST_LOCAL_REPOS`, `GMAIL_TOKEN_PATH`, `GMAIL_CREDENTIALS_PATH`.

## Design decisions

**Fail-soft fetch.** A digest with four sections is more useful than no digest. Every
fetcher catches its own errors and returns an empty list, the dispatcher catches anything
a fetcher lets through, and a section only exists if something was fetched for it.

**The model plans, the code renders.** An earlier version asked the model for a finished
HTML document and told it in the prompt not to invent anything. That cannot be checked.
Asking for a small JSON plan instead means each item can be looked up by URL in the fetched
data, and every link and title in the email is copied from that data.

**Deterministic fallback.** A bad model reply should not cost a day's email. The reply is
parsed and schema-checked, retried once, and after that the pipeline builds the plan itself:
fetched items in fetch order with the source's own summary text. The email footer says
which path produced it.

**Numbers skip the model.** Token counts and cost come from the API and go straight to the
renderer.

**JSON token storage.** The Gmail token is stored with `Credentials.to_json()` and can be
supplied through an environment variable, so CI needs no files and nothing is unpickled.

## Layout

```
daily_digest/
  cli.py          entry point (python -m daily_digest)
  fetch.py        rss, html_page, reddit_api, hn_algolia fetchers + recency filter
  git_history.py  GitHub REST API and local git log collectors
  usage.py        Anthropic Admin API usage + cost collector (experimental)
  compose.py      model call, retry, fallback, tip rotation
  validate.py     JSON Schema, grounding against fetched items, fallback plan
  render.py       HTML and plaintext rendering
  send.py         Gmail OAuth (JSON token) and send
config/           sources.yaml, tips_pool.yaml
prompts/          system prompt for the model
fixtures/         offline demo input and sample model reply
samples/          rendered sample digest and screenshot
tests/            pytest suite and saved HTML / RSS / JSON fixtures
```

## Tests

```bash
pip install -e ".[dev]"
ruff check .
pytest
```

The suite makes no network calls (a fixture fails any test that tries). It covers the
fetchers against saved HTML, RSS, Atom and JSON, the recency filter, fail-soft behaviour
when a source raises, dropping of invented items and sections, the retry and fallback path,
composing with the saved sample reply, the offline CLI, and Gmail token handling.
`.github/workflows/test.yml` runs ruff, pytest and the offline demo on Python 3.12.

All fixture content is made up and uses `example.com` addresses.

## License

MIT. See [LICENSE](LICENSE).
