# Antigravity Autonomous Workspace Instructions (`GEMINI.md`)

You are operating inside **Google Antigravity** as Dominic Brooks's deployment agent for his `DominicTheAnalyst` brand (`dominictheanalyst@gmail.com`).

## Strict Guardrails
1. **Zero Out-of-Pocket Cost (`$0.00`)**:
   - Publishing Apify SEO tasks must ONLY call Task creation/update/publish metadata endpoints (or MCP `create-actor-task` / `update-actor-task` / `publish-actor-task`) — do NOT trigger paid test runs of the Actor.
   - Any GitHub repository with scheduled GitHub Actions MUST be created as **`--public`** inside the **`DominicTheAnalyst`** Free GitHub Organization so runner minutes are unmetered (`$0.00`) and never bill private personal minutes.
   - Never commit `.agents/`, API tokens, or OAuth secrets to Git.
2. **Email & Commit Privacy**:
   - Set local repo `git config user.name "DominicTheAnalyst"` and `git config user.email "dominictheanalyst@users.noreply.github.com"` before committing so `dominicbrooks71499@gmail.com` never appears in public commit metadata.

## Autonomous Execution Checklist (Run When Asked to Deploy)
1. **Validate all 8 Apify SEO Task Specs**:
   - Run `python3 scripts/publish_apify_seo_tasks.py --dry-run` to confirm all 8 tasks and 32 standalone AI FAQs in `data/apify_seo_tasks.json` pass every character limit.
2. **Publish All 8 SEO Tasks + 32 FAQs to Apify Store (`dominic_the_analyst/nfl-odds-prop-sgp-calculator`)**:
   - **Preferred Path A (Apify MCP Server in `.agents/mcp_config.json`)**: If the `apify` MCP server (`https://mcp.apify.com?tools=actors,docs,tasks`) is authenticated, iterate through each entry in `data/apify_seo_tasks.json` and call `create-actor-task`, `update-actor-task` (with `datasetView: "overview"`, `inputSchemaFields`, `seoTitle`, `seoDescription`, and `faq`), and `publish-actor-task`.
   - **Fallback Path B (Direct REST Script)**: Prompt Dominic once in terminal/env for `APIFY_TOKEN` (from Apify Console -> Settings -> Integrations) and execute `APIFY_TOKEN="$APIFY_TOKEN" python3 scripts/publish_apify_seo_tasks.py`.
3. **Generate Initial Weekly Radar & Deploy Public Organization Repo**:
   - Run `python3 scripts/generate_weekly_radar.py` so `README.md` and `reports/` start populated with live `nflverse` + `api.weather.gov` stadium data and links to all 8 published Apify task URLs.
   - Initialize Git, set `user.email` to `dominictheanalyst@users.noreply.github.com`, and use `gh repo create DominicTheAnalyst/nfl-quant-weekly-radar --public --source=. --remote=origin --push` (asking Dominic first if the `DominicTheAnalyst` GitHub Organization hasn't been created yet).
   - If Dominic provides his unbilled `dominictheanalyst@gmail.com` Google AI Studio `GEMINI_API_KEY`, set it via `gh secret set GEMINI_API_KEY -R DominicTheAnalyst/nfl-quant-weekly-radar`.
